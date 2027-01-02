"""Admin storage: overview, lists of tracks/albums/blobs, blob streaming, GC, trash purge and permanent delete.

All endpoints are admin-only (`is_admin`), answer `Cache-Control: no-store` via the `/api/admin/*` middleware and
keep storage invariants: blobs are immutable and read only through `storage.backend()`, metadata edits go through
the existing `/api/library/*` endpoints, and destructive operations are written to `library_audit`.
"""

from __future__ import annotations

import logging
import mimetypes
import re
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from sqlalchemy import and_, false, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app import storage as storage_layer
from app.api.media import InvalidRange, _parse_range
from app.api.schemas import (
    AdminStorageAlbumCountsOut,
    AdminStorageAlbumOut,
    AdminStorageAlbumsOut,
    AdminStorageBlobCountsOut,
    AdminStorageBlobOut,
    AdminStorageBlobsOut,
    AdminStorageGcOut,
    AdminStorageOverviewOut,
    AdminStoragePurgeOut,
    AdminStorageTrackCountsOut,
    AdminStorageTrackOut,
    AdminStorageTracksOut,
    AdminStorageUploadCountsOut,
)
from app.auth import admin_user
from app.config import get_settings
from app.db import get_session, session_scope
from app.library import editor
from app.library.search import search_tokens
from app.models import Album, Blob, LibraryAudit, Track, Upload, User
from app.storage import blobs as blob_keys
from app.storage import gc as blobs_gc

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/storage", tags=["admin storage"])

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_CTYPE_EXT = {
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
    "audio/flac": ".flac",
    "audio/x-flac": ".flac",
    "audio/ogg": ".ogg",
    "audio/opus": ".opus",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
TrackStatus = Literal["all", "active", "trash", "missing"]
BlobKind = Literal["audio", "cover"]
BlobStatus = Literal["committed", "pending", "deleted"]


def _like_pattern(token: str) -> str:
    escaped = token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _token_filter(columns: list[Any], q: str | None) -> ColumnElement[bool] | None:
    """Every normalized token must occur in at least one of the columns (OR across columns, AND across tokens)."""
    if not q or not q.strip():
        return None
    tokens = search_tokens(q)
    if not tokens:
        return false()
    parts = []
    for token in tokens:
        pattern = _like_pattern(token)
        parts.append(or_(*(column.ilike(pattern) for column in columns)))
    return and_(*parts)


async def _audit(
    s: AsyncSession, actor: User, action: str, target_type: str, target_id: str, details: dict | None = None
) -> None:
    s.add(
        LibraryAudit(
            actor_id=actor.id,
            action=action,
            target_type=target_type,
            target_id=str(target_id)[:128],
            details_json=details or {},
        )
    )


async def _find_track(s: AsyncSession, ref: str) -> Track:
    value = str(ref)
    try:
        legacy: int | None = int(value)
    except (TypeError, ValueError):
        legacy = None
    if legacy is not None:
        track = await s.get(Track, legacy)
    else:
        track = (await s.execute(select(Track).where(Track.uid == value))).scalar_one_or_none()
    if track is None:
        raise HTTPException(404, "Трек не найден")
    return track


async def _scalar_one(s: AsyncSession, stmt: Any) -> Any:
    # SQLAlchemy Core/ORM builds parameterized SQL; the scanner cannot see the AST bind params
    result = await s.execute(stmt)  # nosemgrep: python-sql-injection
    return result.scalar_one()


async def _all_rows(s: AsyncSession, stmt: Any) -> list[Any]:
    result = await s.execute(stmt)  # nosemgrep: python-sql-injection
    return list(result.all())


def _as_int(value: object) -> int:
    if isinstance(value, (int, str)):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _blob_ref_expressions():
    """Correlated reference counters of a Blob: every Track (including trash) and every Album cover."""
    tracks_refs = select(func.count(Track.id)).where(Track.blob_id == Blob.id).correlate(Blob).scalar_subquery()
    albums_refs = select(func.count(Album.id)).where(Album.cover_blob_id == Blob.id).correlate(Blob).scalar_subquery()
    return tracks_refs, albums_refs


@router.get("/overview", response_model=AdminStorageOverviewOut)
async def overview(_: User = Depends(admin_user), s: AsyncSession = Depends(get_session, scope="function")):
    try:
        st = await storage_layer.status()
        storage_error: str | None = None
    except Exception as e:  # a broken storage backend must never take the overview down
        log.warning("admin storage: status failed: %r", e)
        settings = get_settings()
        st = {
            "backend": settings.storage_backend,
            "available": False,
            "cache_bytes": 0,
            "cache_max_bytes": settings.storage_cache_max_bytes,
        }
        storage_error = "Не удалось получить состояние хранилища"

    track_row = (
        await s.execute(
            select(
                func.count(Track.id),
                func.count(Track.id).filter(Track.deleted_at.is_(None)),
                func.count(Track.id).filter(Track.deleted_at.is_not(None)),
                func.count(Track.id).filter(or_(Track.integrity_issue == "missing_blob", Track.blob_id.is_(None))),
            )
        )
    ).one()
    album_total = (await s.execute(select(func.count(Album.id)))).scalar_one()

    tracks_refs, albums_refs = _blob_ref_expressions()
    orphan_cond = and_(Blob.status != "deleted", tracks_refs == 0, albums_refs == 0)
    blob_row = (
        await s.execute(
            select(
                func.count(Blob.id),
                func.count(Blob.id).filter(Blob.kind == "audio"),
                func.count(Blob.id).filter(Blob.kind == "cover"),
                func.coalesce(func.sum(Blob.size).filter(Blob.status != "deleted"), 0),
                func.count(Blob.id).filter(Blob.status == "committed"),
                func.count(Blob.id).filter(Blob.status == "pending"),
                func.count(Blob.id).filter(Blob.status == "deleted"),
                func.count(Blob.id).filter(orphan_cond),
                func.coalesce(func.sum(Blob.size).filter(orphan_cond), 0),
            )
        )
    ).one()
    upload_row = (
        await s.execute(
            select(
                func.count(Upload.id).filter(Upload.status == "uploaded"),
                func.count(Upload.id),
                func.coalesce(func.sum(Upload.size).filter(Upload.status == "uploaded"), 0),
            )
        )
    ).one()

    return AdminStorageOverviewOut(
        backend=str(st.get("backend") or ""),
        available=bool(st.get("available")),
        cache_bytes=_as_int(st.get("cache_bytes")),
        cache_max_bytes=_as_int(st.get("cache_max_bytes")),
        error=storage_error,
        tracks=AdminStorageTrackCountsOut(
            total=int(track_row[0]),
            active=int(track_row[1]),
            trash=int(track_row[2]),
            missing=int(track_row[3]),
        ),
        albums=AdminStorageAlbumCountsOut(total=int(album_total)),
        blobs=AdminStorageBlobCountsOut(
            total=int(blob_row[0]),
            audio=int(blob_row[1]),
            cover=int(blob_row[2]),
            bytes=int(blob_row[3]),
            committed=int(blob_row[4]),
            pending=int(blob_row[5]),
            deleted=int(blob_row[6]),
            orphans=int(blob_row[7]),
            orphan_bytes=int(blob_row[8]),
        ),
        uploads=AdminStorageUploadCountsOut(
            pending=int(upload_row[0]),
            count=int(upload_row[1]),
            bytes=int(upload_row[2]),
        ),
    )


@router.get("/tracks", response_model=AdminStorageTracksOut)
async def tracks(
    q: str | None = Query(None, max_length=200),
    status: TrackStatus = "all",
    album_id: int | None = Query(None, ge=1),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    conditions: list[ColumnElement[bool]] = []
    token_cond = _token_filter([Track.title, Track.artist, Track.album, Track.path, Blob.sha256], q)
    if token_cond is not None:
        conditions.append(token_cond)
    if status == "active":
        conditions.append(Track.deleted_at.is_(None))
    elif status == "trash":
        conditions.append(Track.deleted_at.is_not(None))
    elif status == "missing":
        conditions.append(or_(Track.integrity_issue == "missing_blob", Track.blob_id.is_(None)))
    if album_id is not None:
        conditions.append(Track.album_id == album_id)

    joined = (
        select(Track, Blob, Album)
        .select_from(Track)
        .outerjoin(Blob, Track.blob_id == Blob.id)
        .outerjoin(Album, Track.album_id == Album.id)
    )
    count_stmt = (
        select(func.count(Track.id))
        .select_from(Track)
        .outerjoin(Blob, Track.blob_id == Blob.id)
        .outerjoin(Album, Track.album_id == Album.id)
    )
    if conditions:
        joined = joined.where(*conditions)
        count_stmt = count_stmt.where(*conditions)
    total = int(await _scalar_one(s, count_stmt))
    rows = await _all_rows(
        s,
        joined.order_by(Track.deleted_at.is_not(None), Track.acquired_at.desc(), Track.id.desc())
        .offset(offset)
        .limit(limit),
    )
    items = []
    for t, b, a in rows:
        missing = t.integrity_issue == "missing_blob" or t.blob_id is None
        items.append(
            AdminStorageTrackOut(
                id=t.id,
                uid=t.uid,
                title=t.title,
                artist=t.artist,
                album=t.album if t.album is not None else (a.title if a is not None else None),
                album_id=t.album_id,
                album_uid=a.uid if a is not None else None,
                album_has_cover=bool(a is not None and a.cover_blob_id is not None),
                track_no=t.track_no,
                disc_no=t.disc_no,
                genre=t.genre,
                path=t.path,
                size=b.size if b is not None else 0,
                duration_s=t.duration_s,
                codec=t.codec,
                bitrate_kbps=t.bitrate_kbps,
                source=t.source,
                source_url=t.source_url,
                blob_sha256=b.sha256 if b is not None else None,
                blob_status=b.status if b is not None else None,
                blob_size=b.size if b is not None else None,
                deleted_at=t.deleted_at,
                missing_blob=missing,
                locked=bool(t.locked),
                explicit=t.explicit,
                warnings=list(t.warnings or []),
                added_by=t.added_by,
            )
        )
    return AdminStorageTracksOut(total=total, items=items)


@router.get("/albums", response_model=AdminStorageAlbumsOut)
async def albums(
    q: str | None = Query(None, max_length=200),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    conditions: list[ColumnElement[bool]] = []
    token_cond = _token_filter([Album.title, Album.album_artist, Album.search_text], q)
    if token_cond is not None:
        conditions.append(token_cond)
    count_stmt = select(func.count(Album.id))
    stmt = select(Album, Blob).select_from(Album).outerjoin(Blob, Album.cover_blob_id == Blob.id)
    if conditions:
        count_stmt = count_stmt.where(*conditions)
        stmt = stmt.where(*conditions)
    total = int(await _scalar_one(s, count_stmt))
    rows = await _all_rows(s, stmt.order_by(Album.updated_at.desc(), Album.id.desc()).offset(offset).limit(limit))
    ids = [a.id for a, _ in rows]
    counts: dict[int, tuple[int, int, int]] = {}
    if ids:
        agg = (
            await s.execute(
                select(
                    Track.album_id,
                    func.count(Track.id).filter(Track.deleted_at.is_(None)),
                    func.count(Track.id).filter(Track.deleted_at.is_not(None)),
                    func.coalesce(func.sum(Blob.size).filter(Track.deleted_at.is_(None)), 0),
                )
                .select_from(Track)
                .outerjoin(Blob, Track.blob_id == Blob.id)
                .where(Track.album_id.in_(ids))
                .group_by(Track.album_id)
            )
        ).all()
        counts = {int(aid): (int(active), int(trash), int(size)) for aid, active, trash, size in agg if aid is not None}
    items = []
    for a, cover in rows:
        active, trash, size = counts.get(a.id, (0, 0, 0))
        items.append(
            AdminStorageAlbumOut(
                id=a.id,
                uid=a.uid,
                title=a.title,
                album_artist=a.album_artist,
                year=a.year,
                genre=a.genre,
                release_type=a.release_type,
                has_cover=a.cover_blob_id is not None,
                cover_sha256=cover.sha256 if cover is not None else None,
                tracks_active=active,
                tracks_trash=trash,
                bytes=size,
                created_at=a.created_at,
                updated_at=a.updated_at,
            )
        )
    return AdminStorageAlbumsOut(total=total, items=items)


@router.get("/blobs", response_model=AdminStorageBlobsOut)
async def blobs(
    q: str | None = Query(None, max_length=200),
    kind: BlobKind | None = None,
    status: BlobStatus | None = None,
    orphan: bool | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    tracks_refs, albums_refs = _blob_ref_expressions()
    orphan_cond = and_(Blob.status != "deleted", tracks_refs == 0, albums_refs == 0)
    conditions: list[ColumnElement[bool]] = []
    if q and q.strip():
        conditions.append(Blob.sha256.ilike(_like_pattern(q.strip().lower())))
    if kind is not None:
        conditions.append(Blob.kind == kind)
    if status is not None:
        conditions.append(Blob.status == status)
    if orphan is True:
        conditions.append(orphan_cond)
    elif orphan is False:
        conditions.append(not_(orphan_cond))

    count_stmt = select(func.count(Blob.id))
    stmt = select(Blob, tracks_refs.label("tracks_refs"), albums_refs.label("albums_refs"))
    if conditions:
        count_stmt = count_stmt.where(*conditions)
        stmt = stmt.where(*conditions)
    total = int(await _scalar_one(s, count_stmt))
    rows = await _all_rows(s, stmt.order_by(Blob.created_at.desc(), Blob.id.desc()).offset(offset).limit(limit))
    items = []
    for b, tcount, album_refs_count in rows:
        refs_t = int(tcount)
        refs_a = int(album_refs_count)
        items.append(
            AdminStorageBlobOut(
                sha256=b.sha256,
                kind=b.kind,
                status=b.status,
                size=b.size,
                content_type=b.content_type,
                created_at=b.created_at,
                committed_at=b.committed_at,
                verified_at=b.verified_at,
                object_key=blob_keys.object_key(b.sha256, b.kind),
                tracks_refs=refs_t,
                albums_refs=refs_a,
                orphan=b.status != "deleted" and refs_t == 0 and refs_a == 0,
                manifest_key=b.manifest_key,
            )
        )
    return AdminStorageBlobsOut(total=total, items=items)


def _download_filename(sha256: str, content_type: str) -> str:
    ctype = content_type.split(";", 1)[0].strip().lower()
    ext = _CTYPE_EXT.get(ctype)
    if ext is None:
        ext = mimetypes.guess_extension(ctype) or ".bin"
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", ext):
        ext = ".bin"
    return f"{sha256[:12]}{ext}"


@router.get("/blobs/{sha256}/content", operation_id="admin_storage_blob_content_get")
@router.head("/blobs/{sha256}/content", operation_id="admin_storage_blob_content_head")
async def blob_content(
    sha256: str,
    request: Request,
    download: bool = Query(False),
    _: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    if not _SHA_RE.fullmatch(sha256):
        raise HTTPException(404, "Файл не найден в хранилище")
    blob = (await s.execute(select(Blob).where(Blob.sha256 == sha256).limit(1))).scalar_one_or_none()
    if blob is None:
        raise HTTPException(404, "Файл не найден в хранилище")
    if blob.status == "deleted":
        raise HTTPException(404, "Объект удалён в хранилище")
    key = blob_keys.object_key(blob.sha256, blob.kind)
    try:
        b = storage_layer.backend()
        info = await b.head(key)
    except Exception as e:
        log.warning("admin storage: content head failed for %s: %r", sha256[:12], e)
        raise HTTPException(502, "Хранилище недоступно") from None
    if info is None:
        raise HTTPException(404, "Файл отсутствует в хранилище")
    size = int(info.size)
    content_type = blob.content_type or info.content_type or "application/octet-stream"

    base_headers = {
        "accept-ranges": "bytes",
        "content-disposition": (
            f'attachment; filename="{_download_filename(blob.sha256, content_type)}"'
            if download
            else f'inline; filename="{_download_filename(blob.sha256, content_type)}"'
        ),
    }
    range_header = request.headers.get("range")
    try:
        start, end, partial = _parse_range(range_header, size)
    except InvalidRange:
        headers = {**base_headers, "content-range": f"bytes */{size}", "content-length": "0"}
        return Response(status_code=416, headers=headers, media_type=content_type)
    length = size if end is None else end - start + 1
    headers = {**base_headers, "content-length": str(length)}
    status_code = 200
    if partial:
        status_code = 206
        headers["content-range"] = f"bytes {start}-{end if end is not None else size - 1}/{size}"
    if request.method == "HEAD":
        return Response(status_code=status_code, headers=headers, media_type=content_type)

    async def stream():
        async for chunk in b.iter_range(key, start, end):
            yield chunk

    return StreamingResponse(stream(), status_code=status_code, headers=headers, media_type=content_type)


@router.post("/gc", response_model=AdminStorageGcOut)
async def run_gc(admin: User = Depends(admin_user)):
    async with session_scope() as s:
        counters = await blobs_gc.gc(s)
        await _audit(s, admin, "storage_gc", "storage", "gc", dict(counters))
    return AdminStorageGcOut(
        ok=True,
        objects=int(counters.get("objects", 0)),
        rows=int(counters.get("rows", 0)),
        keys=int(counters.get("keys", 0)),
    )


@router.post("/trash/purge", response_model=AdminStoragePurgeOut)
async def purge_trash(admin: User = Depends(admin_user)):
    purged = await editor.purge_trash(0)
    async with session_scope() as s:
        await _audit(s, admin, "purge_trash", "storage", "trash", {"purged": purged})
    return AdminStoragePurgeOut(ok=True, purged=purged)


@router.delete("/tracks/{track_ref}")
async def delete_track_permanent(
    track_ref: str,
    admin: User = Depends(admin_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    track = await _find_track(s, track_ref)
    if track.deleted_at is None:
        raise HTTPException(409, "Сначала переместите трек в корзину")
    track_id = track.id
    track_uid = track.uid
    album_id = track.album_id
    await s.delete(track)
    await s.flush()
    if album_id is not None:
        left = (await s.execute(select(func.count(Track.id)).where(Track.album_id == album_id))).scalar_one()
        if not left:
            album = await s.get(Album, album_id)
            if album is not None:
                await s.delete(album)
    await _audit(s, admin, "delete_track_permanent", "track", track_uid, {"track_id": track_id, "album_id": album_id})
    return {"ok": True}
