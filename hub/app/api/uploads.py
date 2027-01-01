"""Uploads of own audio files from the phone (FR-5): stream to staging → edit tags → import into an album."""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import uuid
from datetime import UTC, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import playlists as playlists_lib
from app import rate_limits
from app.api.schemas import UploadCommitIn, UploadCommitOut, UploadOut
from app.auth import current_user
from app.config import get_settings
from app.db import get_session, session_scope
from app.events import bus
from app.jobs.queue import notify
from app.library import probe, tagger
from app.library.importer import ImportSpec, import_file
from app.models import Album, LibraryAudit, Playlist, Upload, User, utcnow

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/uploads", tags=["uploads"])

CHUNK = 1024 * 1024


def upload_out(u: Upload) -> UploadOut:
    return UploadOut(
        id=u.id,
        orig_name=u.orig_name,
        size=u.size,
        status=u.status,
        tags=u.probed_tags_json or {},
        error=u.error,
        created_at=u.created_at,
    )


def _upload_dir(user_id: int) -> Path:
    d = get_settings().staging_dir / "uploads" / str(user_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _abs(u: Upload) -> Path:
    return get_settings().staging_dir / Path(u.staging_path)


def _copy_limited(src, dest: Path, limit: int) -> int:
    n = 0
    with dest.open("wb") as out:
        while chunk := src.read(CHUNK):
            n += len(chunk)
            if n > limit:
                raise ValueError("too large")
            out.write(chunk)
    return n


@router.post("", response_model=list[UploadOut])
async def upload(
    request: Request,
    files: list[UploadFile] = File(...),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    settings = get_settings()
    cfg = settings.cfg.uploads
    sec = settings.cfg.security
    await rate_limits.enforce(
        f"uploads:{user.id}",
        sec.uploads_limit,
        sec.uploads_window_s,
        detail="Слишком много загрузок. Попробуйте позже.",
    )
    if len(files) > cfg.max_files_per_request:
        raise HTTPException(413, f"За один раз можно загрузить не более {cfg.max_files_per_request} файлов")
    limit = cfg.max_file_mb * 1024 * 1024
    request_limit = cfg.max_request_mb * 1024 * 1024
    quota_limit = cfg.staging_mb_per_user * 1024 * 1024
    # Serialize quota accounting per user so parallel uploads cannot both pass the same free-space check.
    await s.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"uploads-quota:{user.id}"},
    )
    used = int(
        (
            await s.execute(
                select(func.coalesce(func.sum(Upload.size), 0)).where(
                    Upload.user_id == user.id, Upload.status == "uploaded"
                )
            )
        ).scalar_one()
    )
    total = 0
    out = []
    created: list[Path] = []
    try:
        for f in files:
            if total > request_limit:
                raise HTTPException(413, "Суммарный размер загрузки превышает лимит")
            name = Path(f.filename or "file").name
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in cfg.extensions:
                raise HTTPException(415, f"Формат не поддерживается: {name}")
            rel = Path("uploads") / str(user.id) / f"{uuid.uuid4().hex}.{ext}"
            dest = settings.staging_dir / rel
            _upload_dir(user.id)
            root = (settings.staging_dir / "uploads" / str(user.id)).resolve()
            dest = dest.resolve()
            if not dest.is_relative_to(root):
                raise HTTPException(400, "Недопустимый путь загрузки")
            free = shutil.disk_usage(settings.staging_dir).free
            reserve = 64 * 1024 * 1024
            if free <= reserve or used + total >= quota_limit:
                raise HTTPException(413, "Недостаточно места или исчерпана квота незакоммиченных загрузок")
            try:
                size = await asyncio.to_thread(_copy_limited, f.file, dest, min(limit, request_limit - total))
            except ValueError:
                dest.unlink(missing_ok=True)
                raise HTTPException(413, f"Файл больше лимита: {name}") from None
            created.append(dest)
            total += size
            if used + total > quota_limit:
                raise HTTPException(413, "Исчерпана квота незакоммиченных загрузок")
            if free - size <= reserve:
                raise HTTPException(413, "Недостаточно свободного места")
            try:
                tags = await asyncio.to_thread(tagger.read_tags, dest)
            except Exception as e:
                dest.unlink(missing_ok=True)
                raise HTTPException(400, f"Не удалось прочитать файл {name}: {e}") from e
            if not tags.get("title"):
                tags["title"] = name.rsplit(".", 1)[0]
            u = Upload(
                user_id=user.id,
                staging_path=rel.as_posix(),
                orig_name=name,
                size=size,
                probed_tags_json=json.loads(json.dumps(tags, default=str)),
            )
            s.add(u)
            await s.flush()
            out.append(upload_out(u))
    except Exception:
        for p in created:
            p.unlink(missing_ok=True)
        raise
    return out


@router.get("", response_model=list[UploadOut])
async def list_uploads(
    status: str | None = "uploaded",
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    stmt = select(Upload).where(Upload.user_id == user.id)
    if status:
        stmt = stmt.where(Upload.status == status)
    return [upload_out(u) for u in (await s.execute(stmt.order_by(Upload.id.desc()).limit(200))).scalars()]


async def _own(s: AsyncSession, user: User, upload_id: int) -> Upload:
    u = await s.get(Upload, upload_id)
    if u is None or u.user_id != user.id:
        raise HTTPException(404, "Файл не найден")
    return u


@router.get("/{upload_id}/cover")
async def cover(
    upload_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    u = await _own(s, user, upload_id)
    p = _abs(u)
    data = await asyncio.to_thread(tagger.read_cover, p) if p.is_file() else None
    if not data:
        raise HTTPException(404, "Нет обложки")
    return Response(data, media_type="image/jpeg")


@router.delete("/{upload_id}")
async def remove(
    upload_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    u = await _own(s, user, upload_id)
    _abs(u).unlink(missing_ok=True)
    u.status = "discarded"
    return {"ok": True}


@router.post("/commit", response_model=UploadCommitOut)
async def commit(
    payload: str = Form(...),
    cover: UploadFile | None = File(None),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    try:
        body = UploadCommitIn.model_validate_json(payload)
    except ValidationError as e:
        raise HTTPException(422, f"Неверные данные формы: {e.errors()[:3]}") from e
    if not body.tracks:
        raise HTTPException(400, "Не выбраны файлы")
    cfg = get_settings().cfg.uploads
    cover_limit = cfg.cover_max_mb * 1024 * 1024
    cover_bytes: bytes | None = None
    if cover is not None:
        cover_bytes = await cover.read(cover_limit + 1)
        if len(cover_bytes) > cover_limit:
            raise HTTPException(413, "Картинка слишком большая")
    if body.album.mode == "existing" and not user.is_admin:
        raise HTTPException(403, "Добавление в существующий альбом доступно только администратору")

    playlist: Playlist | None = None
    if body.playlist_id:
        # owner check and row lock in one statement, before any import: a concurrent delete waits for this
        # transaction, and a playlist already gone yields None here instead of failing add_tracks after import
        playlist = await playlists_lib.get_owned(s, user.id, body.playlist_id, with_for_update=True)
        if playlist is None:
            raise HTTPException(404, "Плейлист не найден")

    if body.album.mode == "existing":
        album = await s.get(Album, body.album.album_id or 0)
        if album is None:
            raise HTTPException(404, "Альбом не найден")
    else:
        if not body.album.title or not body.album.album_artist:
            raise HTTPException(400, "Укажите название и исполнителя альбома")
        album = Album(
            uid=str(uuid.uuid4()),
            title=body.album.title.strip(),
            album_artist=body.album.album_artist.strip(),
            year=body.album.year,
            genre=body.album.genre,
            release_type=body.album.release_type or "album",
            created_by=user.id,
        )
        s.add(album)
        await s.flush()

    if not cover_bytes and body.cover_from_upload_id:
        cu = await _own(s, user, body.cover_from_upload_id)
        cover_bytes = await asyncio.to_thread(tagger.read_cover, _abs(cu))

    imported = 0
    imported_uids: list[str] = []
    for i, tr in enumerate(body.tracks):
        u = await _own(s, user, tr.upload_id)
        if u.status != "uploaded":
            continue
        src = _abs(u)
        if not src.is_file():
            u.status, u.error = "failed", "файл пропал из staging"
            continue
        try:
            info = await probe.probe(src)
        except Exception as e:
            log.warning("probe failed for upload %s: %r", u.id, e)
            info = None
        spec = ImportSpec(
            artist=tr.artist.strip() or album.album_artist,
            title=tr.title.strip() or u.orig_name,
            album_id=album.id,
            track_no=tr.track_no or (i + 1),
            disc_no=tr.disc_no or 1,
            genre=tr.genre or album.genre,
            explicit=tr.explicit,
            cover=cover_bytes if i == 0 or cover_bytes else None,
            source="upload",
            source_url=u.orig_name,
            duration_s=round(info.duration_s) if info and info.duration_s else None,
            bitrate_kbps=info.bitrate_kbps if info else None,
            codec=info.codec if info else None,
            added_by=user.id,
        )
        try:
            track = await import_file(s, src, spec)
        except Exception as e:
            log.exception("upload import failed")
            u.status, u.error = "failed", str(e)[:500]
            continue
        finally:
            # the bytes live in the object store now; staging keeps no copy of an upload
            src.unlink(missing_ok=True)
        u.status, u.track_id = "imported", track.id
        imported_uids.append(track.uid)
        imported += 1
    if playlist is not None and imported_uids:
        # one call keeps the request order; `uid` is known right after the synchronous import_file
        await playlists_lib.add_tracks(s, playlist, imported_uids, added_by=user.id)
    if body.album.mode == "existing":
        s.add(
            LibraryAudit(
                actor_id=user.id,
                action="upload_commit_existing",
                target_type="album",
                target_id=album.uid[:128],
                details_json={"album_id": album.id, "imported": imported},
            )
        )
    await s.commit()
    notify()
    bus.publish(user.id, "library", {"kind": "imported", "album_id": album.id, "uid": album.uid})
    return UploadCommitOut(album_id=album.id, imported=imported)


def purge_stale_uploads(hours: float | None = None) -> int:
    """Remove staged upload files older than TTL (called by the daily housekeeping)."""
    import time

    s = get_settings()
    ttl_hours = s.cfg.uploads.staging_ttl_hours if hours is None else hours
    root = s.staging_dir / "uploads"
    if not root.is_dir():
        return 0
    cutoff = time.time() - ttl_hours * 3600
    n = 0
    for p in root.rglob("*"):
        if p.is_file() and p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
            n += 1
    shutil.rmtree(root / "_tmp", ignore_errors=True)
    try:
        from datetime import datetime, timedelta

        import psycopg

        from app.db import database_url, sync_database_url

        if database_url():
            cutoff_dt = datetime.now(UTC) - timedelta(hours=ttl_hours)
            with psycopg.connect(sync_database_url()) as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE uploads SET status='discarded' WHERE status='uploaded' AND created_at < %s",
                        (cutoff_dt,),
                    )
                conn.commit()
    except Exception:
        pass
    return n


async def purge_stale_upload_rows(hours: float | None = None) -> int:
    """Mark/delete unfinished Upload rows older than TTL."""
    settings = get_settings()
    ttl_hours = settings.cfg.uploads.staging_ttl_hours if hours is None else hours
    async with session_scope() as s:
        cutoff = utcnow() - timedelta(hours=ttl_hours)
        rows = list(
            (await s.execute(select(Upload).where(Upload.status == "uploaded", Upload.created_at < cutoff))).scalars()
        )
        for u in rows:
            p = settings.staging_dir / Path(u.staging_path)
            p.unlink(missing_ok=True)
            u.status = "discarded"
        return len(rows)
