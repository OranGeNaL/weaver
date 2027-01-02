"""Download queue API (FR-3)."""

from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import Integer, cast, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app import listen, rate_limits
from app.api.schemas import ClearDownloadsIn, DownloadBatchOut, DownloadIn, DownloadItemOut, DownloadTrackIn, RetryIn
from app.auth import current_user
from app.candidate_tokens import CandidateTokenError, verify_candidate_token
from app.catalog.models import split_ref
from app.config import get_settings
from app.db import get_session
from app.events import bus
from app.jobs.downloads import create_items, item_out, item_playlists, item_ref
from app.jobs.queue import enqueue, notify
from app.library.owned import ACTIVE_STATUSES, find_existing, quiet
from app.models import DownloadBatch, DownloadItem, Job, PendingPlaylistAdd, User
from app.net_guard import EgressError, validate_url
from app.providers.base import PROVIDER_ID_RE, Candidate, TrackQuery, file_ref
from app.services import svc

router = APIRouter(prefix="/api/downloads", tags=["downloads"])


async def resolve_playlist(s: AsyncSession, user: User, playlist_id: str | None, new_name: str | None) -> str | None:
    """The Hub playlist uid the batch goes to: an existing one of the user, or a new Hub playlist by name."""
    from app.playlists import create, get_owned

    if playlist_id:
        found = await get_owned(s, user.id, playlist_id)
        if found is None:
            raise HTTPException(404, "Плейлист не найден")
        return found.uid
    if not new_name or not new_name.strip():
        return None
    return (await create(s, user.id, new_name)).uid


async def join_active(
    s: AsyncSession, user: User, refs: list[str], *, star: bool, favorite_event_id: str | None = None
) -> set[str]:
    """Catalog tracks this user is downloading already: no second download. ♥ marks the download to star the song
    after the import; an explicit download makes a quiet one (♥ only, an import's) a visible download, and one an
    import queued in the background goes first in the queue from then on. Returns the joined refs."""
    if not refs:
        return set()
    items = (
        (
            await s.execute(
                select(DownloadItem).where(DownloadItem.user_id == user.id, DownloadItem.status.in_(ACTIVE_STATUSES))
            )
        )
        .scalars()
        .all()
    )
    joined: set[str] = set()
    changed: list[DownloadItem] = []
    for item in items:
        qj = dict(item.query_json or {})
        ref = item_ref(item)
        if ref not in refs or ref in joined:
            continue
        joined.add(ref)
        if star and favorite_event_id:
            qj.update(star=True, star_event_id=favorite_event_id, star_cancelled=False, star_failed=False)
        elif star and not qj.get("star"):
            qj.update(star=True, requested=True)  # it was asked for explicitly: it stays a visible download
        elif not star and quiet(qj):
            qj["requested"] = True
        elif not (star and qj.get("import") and not qj.get("requested")):
            continue
        else:
            qj["requested"] = True  # ♥ on a track an import downloads quietly: the user wants it now
        item.query_json = qj
        if star and not favorite_event_id:
            from app.favorites import download_requested

            await download_requested(s, item)
        changed.append(item)
    if changed:
        await s.execute(
            update(Job)
            .where(
                Job.kind == "download_item",
                Job.status == "queued",
                Job.priority < 0,
                cast(Job.payload_json["item_id"].astext, Integer).in_([i.id for i in changed]),
            )
            .values(priority=0)
        )
        await s.flush()
        links = await item_playlists(s, changed)
        for item in changed:
            bus.publish(user.id, "download", item_out(item, playlist_id=links[item.id]).model_dump(mode="json"))
    return joined


async def create_batch(
    s: AsyncSession, user: User, body: DownloadIn, *, origin: str, title: str | None = None
) -> DownloadBatchOut:
    favorite_events = {}
    if body.favorite_event_id:
        from app.api.schemas import FavoriteTarget
        from app.favorites import record, snapshot

        ref = body.track_refs[0]
        # Acquire the SQLite write lock before checking the idempotency marker.
        await record(
            s,
            user.id,
            FavoriteTarget(ref=ref),
            True,
            event_id=body.favorite_event_id,
            ts=body.favorite_ts,
            client=body.favorite_client,
            context=body.favorite_context,
        )
        previous = (
            await s.execute(
                select(DownloadBatch).where(
                    DownloadBatch.user_id == user.id,
                    DownloadBatch.origin == "favorite-app",
                    DownloadBatch.title == body.favorite_event_id,
                )
            )
        ).scalar_one_or_none()
        if previous:
            return DownloadBatchOut(batch_id=previous.id, queued=0, already_owned=0)
        favorite_events[ref] = body.favorite_event_id
        states = await snapshot(s, user.id)
        current = next((x for x in states.values() if x.target_type == "track" and x.ref == ref), None)
        if current is None or not current.liked:
            batch = DownloadBatch(user_id=user.id, origin="favorite-app", title=body.favorite_event_id)
            s.add(batch)
            await s.flush()
            return DownloadBatchOut(batch_id=batch.id, queued=0, already_owned=0)
        origin, title = "favorite-app", body.favorite_event_id
    # ♥ downloads stay out of playlists: the song is in «Понравившиеся» anyway, and the app keeps a batch's playlist
    # on the phone
    playlist_id = None if body.star else await resolve_playlist(s, user, body.playlist_id, body.new_playlist_name)
    track_refs = list(body.track_refs)
    joined = (
        set()
        if body.force
        else await join_active(s, user, track_refs, star=body.star, favorite_event_id=body.favorite_event_id)
    )
    track_refs = [r for r in track_refs if r not in joined]
    items = list(body.items)
    # a provider's file listened to in the player (Files tab of the search): the file itself, as if picked there
    for ref in [r for r in track_refs if listen.is_file_ref(r)]:
        c = await listen.file_candidate(ref)
        if c is None:
            raise HTTPException(404, "Файл не найден: повторите поиск")
        items.append(
            DownloadTrackIn(artist=c.artist, title=c.title, duration_s=c.duration_s, explicit=c.explicit, candidate=c)
        )
    track_refs = [r for r in track_refs if not listen.is_file_ref(r)]
    batch = DownloadBatch(
        user_id=user.id, origin=origin, title=title or body.new_playlist_name, target_playlist_id=playlist_id
    )
    s.add(batch)
    await s.flush()

    entries = []
    owned = 0
    allowed_providers = set(svc.providers)
    for it in items:
        q = TrackQuery(
            artist=it.artist,
            title=it.title,
            album=it.album,
            duration_s=it.duration_s,
            isrc=it.isrc,
            explicit=it.explicit,
            version=it.version,
        )
        meta: dict = {}
        if it.catalog_ref:
            src, id_ = split_ref(it.catalog_ref)
            meta["track_ref"] = it.catalog_ref
            if src == "dz":
                meta["deezer_track_id"] = id_
        candidate: Candidate | None = None
        if it.candidate_token:
            try:
                candidate = verify_candidate_token(it.candidate_token)
            except CandidateTokenError as e:
                raise HTTPException(422, str(e)) from e
        elif it.candidate is not None:
            raw = it.candidate
            if raw.provider not in allowed_providers or not PROVIDER_ID_RE.fullmatch(raw.provider_id):
                raise HTTPException(422, "Недопустимый кандидат: выберите файл из результатов поиска")
            cached = await listen.file_candidate(file_ref(raw.provider, raw.provider_id))
            if cached is None:
                provider = svc.providers.get(raw.provider)
                if provider is not None:
                    try:
                        found = await provider.search(q, limit=15)
                    except Exception:
                        found = []
                    cached = next((c for c in found if c.provider_id == raw.provider_id), None)
                    if cached is not None:
                        await listen.remember_files([cached])
            if cached is None:
                raise HTTPException(422, "Кандидат не найден: повторите поиск")
            candidate = cached
        if candidate is not None:
            if candidate.provider not in allowed_providers or not PROVIDER_ID_RE.fullmatch(candidate.provider_id):
                raise HTTPException(422, "Недопустимый кандидат: выберите файл из результатов поиска")
            # client-supplied URLs are never trusted: canonical URLs come from the server candidate/cache
            candidate = candidate.model_copy(update={"token": None})
        have = (
            None
            if body.force
            else await find_existing(
                s,
                artist=q.artist,
                title=q.title,
                duration_s=q.duration_s,
                isrc=q.isrc,
                deezer_track_id=meta.get("deezer_track_id"),
            )
        )
        # a picked file the library has not got is downloaded next to the song's older version (`jobs.downloads`)
        if have and (candidate is None or have.source_url == candidate.page_url):
            owned += 1
        entries.append((q, meta, candidate))
    queued = await create_items(
        s,
        batch,
        entries,
        force=body.force,
        star=body.star,
        favorite_events=favorite_events,
        anchor_uid=body.playlist_anchor,
    )

    expanding = bool(track_refs or body.album_ref or body.artist_ref)
    if expanding:
        if body.star and not body.favorite_event_id:
            from app.api.schemas import FavoriteTarget
            from app.favorites import record

            for ref in track_refs:
                event = await record(
                    s,
                    user.id,
                    FavoriteTarget(ref=ref),
                    True,
                    client="assistant" if origin == "assistant" else "hub",
                    context="assistant:bulk" if origin == "assistant" else "download",
                )
                favorite_events[ref] = event.event_id
        await enqueue(
            s,
            "expand_batch",
            {
                "batch_id": batch.id,
                "track_refs": track_refs,
                "album_refs": [body.album_ref] if body.album_ref else [],
                "artist_ref": body.artist_ref,
                "record_types": body.record_types,
                "force": body.force,
                "star": body.star,
                "position": len(entries),
                "favorite_events": favorite_events,
                "anchor_uid": body.playlist_anchor,
            },
        )
    return DownloadBatchOut(
        batch_id=batch.id,
        queued=queued + len(joined),
        already_owned=owned,
        playlist_id=playlist_id,
        expanding=expanding,
    )


@router.post("", response_model=DownloadBatchOut)
async def create(
    body: DownloadIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    cfg = get_settings().cfg
    await rate_limits.enforce(f"downloads:{user.id}", cfg.security.downloads_limit, cfg.security.downloads_window_s)
    if not (body.items or body.track_refs or body.album_ref or body.artist_ref):
        raise HTTPException(400, "Нечего скачивать")
    if len(body.items) + len(body.track_refs) > cfg.security.max_download_items:
        raise HTTPException(422, f"Слишком много треков в одной загрузке: максимум {cfg.security.max_download_items}")
    active = (
        await s.execute(
            select(func.count(DownloadItem.id)).where(
                DownloadItem.user_id == user.id, DownloadItem.status.in_(ACTIVE_STATUSES)
            )
        )
    ).scalar_one()
    if active >= cfg.security.max_download_active:
        raise HTTPException(429, "Слишком много активных загрузок: дождитесь завершения")
    origin = "search" if body.items and all(i.candidate or i.candidate_token for i in body.items) else "catalog"
    out = await create_batch(s, user, body, origin=origin)
    await s.commit()
    notify()
    return out


@router.get("", response_model=list[DownloadItemOut])
async def list_items(
    status: str | None = None,
    limit: int = Query(100, le=500),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    statuses: tuple[str, ...] = tuple(x.strip() for x in status.split(",") if x.strip()) if status else ()
    stmt = select(DownloadItem).where(DownloadItem.user_id == user.id)
    if statuses:
        stmt = stmt.where(DownloadItem.status.in_(statuses))
    rows = (await s.execute(stmt.order_by(DownloadItem.id.desc()).limit(limit))).scalars().all()
    playlists = await item_playlists(s, list(rows))
    return [item_out(r, playlist_id=playlists[r.id]) for r in rows]


async def _own_item(s: AsyncSession, user: User, item_id: int, *, for_update: bool = False) -> DownloadItem:
    stmt = select(DownloadItem).where(DownloadItem.id == item_id)
    if for_update:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    item = (await s.execute(stmt)).scalar_one_or_none()
    if item is None or item.user_id != user.id:
        raise HTTPException(404, "Загрузка не найдена")
    return item


@router.get("/{item_id}", response_model=DownloadItemOut)
async def get_item(
    item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    item = await _own_item(s, user, item_id)
    return item_out(item, detail=True, playlist_id=(await item_playlists(s, [item]))[item.id])


HITMOZ_SONG = re.compile(r"https?://[^/]*hitm[a-z]*\.[a-z]+/song/(\d+)", re.I)
HITMOS_FM_SONG = re.compile(r"https?://[^/]*hitmos\.fm/song/([\w-]+)", re.I)
YOUTUBE = re.compile(
    r"(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/|music\.youtube\.com/watch\?v=)([\w-]{11})", re.I
)
SOUNDCLOUD = re.compile(r"^https?://(?:www\.|m\.)?soundcloud\.com/([\w-]+/[\w-]+)/?(?:[?#].*)?$", re.I)


async def candidate_from_url(url: str, q: TrackQuery) -> Candidate:
    url = url.strip()
    if m := HITMOS_FM_SONG.search(url):
        cand = Candidate(provider="hitmos_fm", provider_id=m.group(1), artist=q.artist, title=q.title, page_url=url)
    elif m := HITMOZ_SONG.search(url):
        cand = Candidate(provider="hitmoz", provider_id=m.group(1), artist=q.artist, title=q.title, page_url=url)
    elif m := YOUTUBE.search(url):
        cand = Candidate(
            provider="ytdlp",
            provider_id=m.group(1),
            artist=q.artist,
            title=q.title,
            page_url=f"https://www.youtube.com/watch?v={m.group(1)}",
        )
    elif m := SOUNDCLOUD.search(url):
        # the numeric track id comes with `enrich`; the id is a part of the downloaded file's name
        cand = Candidate(
            provider="soundcloud",
            provider_id=m.group(1).replace("/", "-"),
            artist=q.artist,
            title=q.title,
            page_url=f"https://soundcloud.com/{m.group(1)}",
        )
    else:
        raise HTTPException(
            400, "Ссылка не поддерживается: нужна страница трека hitmoz / hitmos.fm, YouTube или SoundCloud"
        )
    provider = svc.providers.get(cand.provider)
    if provider is None:
        raise HTTPException(400, "Источник отключён")
    try:
        enriched = await provider.enrich(cand)
        if cand.provider == "hitmos_fm" and not enriched.download_url:
            # the song page carries the file link in its RSC payload
            from app.providers.hitmos_fm import HitmosFmProvider, parse_rsc_tracks

            if not isinstance(provider, HitmosFmProvider):
                raise HTTPException(502, "Не удалось открыть ссылку: неверный провайдер")
            html, _ = await provider.fetch_page(f"/song/{cand.provider_id}")
            obj = parse_rsc_tracks(html).get(cand.provider_id) or {}
            enriched = enriched.model_copy(
                update={
                    "download_url": obj.get("download"),
                    "artist": obj.get("artist") or enriched.artist,
                    "title": obj.get("title") or enriched.title,
                }
            )
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(502, f"Не удалось открыть ссылку: {e}") from e
    if cand.provider not in ("ytdlp", "soundcloud") and not enriched.download_url:
        raise HTTPException(400, "На странице не нашлась ссылка на файл")
    return enriched


@router.post("/items/{item_id}/retry", response_model=DownloadItemOut)
async def retry(
    item_id: int,
    body: RetryIn,
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    item = await _own_item(s, user, item_id, for_update=True)
    if item.status in ("searching", "downloading", "tagging", "importing"):
        raise HTTPException(409, "Загрузка ещё идёт")
    qj = dict(item.query_json or {})
    if body.candidate_index is not None:
        cands = item.candidates_json or []
        if not 0 <= body.candidate_index < len(cands):
            raise HTTPException(400, "Нет такого варианта")
        item.chosen_candidate_json = cands[body.candidate_index]
        qj["manual_choice"] = True
    elif body.url:
        try:
            await validate_url(body.url)
        except EgressError as e:
            raise HTTPException(400, "Недопустимая ссылка на файл") from e
        q = TrackQuery(**item.query_json["query"])
        item.chosen_candidate_json = (await candidate_from_url(body.url, q)).model_dump(mode="json")
        qj["manual_choice"] = True
    else:
        item.chosen_candidate_json = None
        qj["manual_choice"] = False
    item.query_json = qj
    item.status = "queued"
    item.error = None
    item.progress = 0
    await enqueue(s, "download_item", {"item_id": item.id})
    await s.commit()
    notify()
    out = item_out(item)
    bus.publish(user.id, "download", out.model_dump(mode="json"))
    return out


@router.post("/items/{item_id}/cancel", response_model=DownloadItemOut)
async def cancel(
    item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    item = await _own_item(s, user, item_id, for_update=True)
    if item.status != "done":
        item.status = "cancelled"
        from app.favorites import download_failed

        await download_failed(s, item)
    await s.flush()
    out = item_out(item)
    bus.publish(user.id, "download", out.model_dump(mode="json"))
    return out


DELETABLE_STATUSES = ("failed", "needs_review", "cancelled")
UNSUCCESSFUL_STATUSES = ("failed", "needs_review")


async def _delete_items(s: AsyncSession, user_id: int, item_ids: list[int]) -> list[int]:
    """Delete a user's download queue records with their jobs and pending playlist adds.

    The item rows are deleted first and the returned ids drive the cleanup, so a job or playlist link of an item
    that was not actually deleted (wrong owner / already gone) is never touched."""
    if not item_ids:
        return []
    res = await s.execute(
        delete(DownloadItem)
        .where(DownloadItem.id.in_(item_ids), DownloadItem.user_id == user_id)
        .returning(DownloadItem.id)
    )
    deleted = list(res.scalars().all())
    if not deleted:
        return []
    await s.execute(
        delete(Job).where(
            Job.kind == "download_item",
            cast(Job.payload_json["item_id"].astext, Integer).in_(deleted),
        )
    )
    # The FK cascades too; deleting explicitly keeps the result independent of the database's FK settings.
    await s.execute(delete(PendingPlaylistAdd).where(PendingPlaylistAdd.download_item_id.in_(deleted)))
    return deleted


@router.delete("/items/{item_id}")
async def delete_item(
    item_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    item = await _own_item(s, user, item_id, for_update=True)
    if item.status in ACTIVE_STATUSES:
        raise HTTPException(409, "Нельзя удалить активную загрузку")
    if item.status == "done":
        raise HTTPException(409, "Нельзя удалить успешную загрузку")
    if item.status not in DELETABLE_STATUSES:
        raise HTTPException(409, "Эту загрузку нельзя удалить")
    deleted = await _delete_items(s, user.id, [item.id])
    if not deleted:
        current = await s.get(DownloadItem, item_id, populate_existing=True)
        if current is None:
            raise HTTPException(404, "Загрузка не найдена")
        if current.status in ACTIVE_STATUSES:
            raise HTTPException(409, "Нельзя удалить активную загрузку")
        raise HTTPException(409, "Эту загрузку нельзя удалить")
    return {"ok": True}


@router.post("/clear")
async def clear(
    body: ClearDownloadsIn | None = Body(default=None),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    scope = body.scope if body else "finished"
    if scope == "failed":
        ids = list(
            (
                await s.execute(
                    select(DownloadItem.id)
                    .where(DownloadItem.user_id == user.id, DownloadItem.status.in_(UNSUCCESSFUL_STATUSES))
                    .with_for_update()
                )
            )
            .scalars()
            .all()
        )
        removed = len(await _delete_items(s, user.id, ids))
    else:
        res = await s.execute(
            delete(DownloadItem)
            .where(DownloadItem.user_id == user.id, DownloadItem.status.in_(("done", "cancelled")))
            # Keep the anchors needed to put a reviewed song back in order. They can be cleared after it is resolved.
            .where(~DownloadItem.id.in_(select(PendingPlaylistAdd.download_item_id)))
            .returning(DownloadItem.id)
        )
        removed = len(res.all())
    return {"removed": removed}
