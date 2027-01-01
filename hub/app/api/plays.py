"""Listening data for mixes and «Моя волна»: player events and «Не нравится» (see app/plays.py)."""

from __future__ import annotations

from datetime import date
from zoneinfo import ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import plays, rate_limits
from app.api.schemas import (
    DislikeIn,
    DislikeOut,
    PlayEventRejected,
    PlayEventsIn,
    PlayEventsOut,
    ScrobbleIn,
    ScrobbleOut,
)
from app.auth import current_user
from app.db import get_session
from app.models import Dislike, User

router = APIRouter(tags=["plays"])


@router.post("/api/plays/events", response_model=PlayEventsOut)
async def events(
    body: PlayEventsIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    if body.expected_user_id is not None and body.expected_user_id != user.id:
        raise HTTPException(409, "Listening events belong to another account")
    from app.config import get_settings

    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"plays:{user.id}", cfg.listen_limit, cfg.listen_window_s)
    if len(body.events) > 200:
        raise HTTPException(422, "Слишком много событий в одном запросе")
    r = await plays.record_events(s, user.id, body.events)
    # a catalog track the app played from its precache never asked the stream as a listen: its `start` is one
    # (a track of an economy import is downloaded once listened to)
    refs = {e.get("ref") for e in body.events if isinstance(e, dict) and e.get("kind") == "start"}
    # catalog refs only: a `lib:<uid>` names a track the library already has
    if refs := sorted(r for r in refs if isinstance(r, str) and r and not r.startswith("lib:")):
        from app.imports.core import listened

        await s.commit()
        for ref in refs:
            await listened(user.id, ref)
    return PlayEventsOut(
        accepted=r.accepted, duplicates=r.duplicates, rejected=[PlayEventRejected(**x) for x in r.rejected]
    )


@router.post("/api/plays/scrobble", response_model=ScrobbleOut)
async def scrobble(
    body: ScrobbleIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    """A scrobble of a Hub client: a `finish` with `scrobble=true`; the Hub counts it in the listening summary."""
    try:
        event, duplicate = await plays.record_scrobble(s, user.id, body)
    except ValueError as e:
        raise HTTPException(400, "Скроббл не называет трек") from e
    return ScrobbleOut(duplicate=duplicate, counted=not event.superseded_scrobble)


@router.get("/api/plays/summary")
async def listening_summary(
    start: date,
    end: date,
    timezone: str = "UTC",
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    from app.listening_summary import summary

    if end < start or (end - start).days > 3660 or end == date.max:
        raise HTTPException(422, "Invalid listening period")
    try:
        return await summary(s, user.id, start, end, timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, "Unknown timezone") from None


def _out(d: Dislike) -> DislikeOut:
    return DislikeOut(
        id=d.id,
        ref=d.ref,
        artist_ref=d.artist_ref,
        artist=d.artist,
        title=d.title,
        source=d.source,
        created_at=d.created_at,
    )


@router.get("/api/dislikes", response_model=list[DislikeOut])
async def list_dislikes(user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")):
    rows = (
        await s.execute(
            select(Dislike).where(Dislike.user_id == user.id).order_by(Dislike.created_at.desc(), Dislike.id.desc())
        )
    ).scalars()
    return [_out(d) for d in rows]


@router.post("/api/dislikes", response_model=DislikeOut)
async def add(
    body: DislikeIn, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    d = await plays.add_dislike(
        s,
        user.id,
        ref=body.ref,
        artist_ref=body.artist_ref,
        artist=body.artist,
        title=body.title,
        source=plays.dislike_source(body.client),
    )
    assert d is not None
    await plays.dislike_event(
        s,
        user.id,
        "dislike",
        ref=d.artist_ref or d.ref,
        uid=None,
        client=body.client,
        context=body.context,
        target_type="artist" if d.artist_ref else "track",
    )
    return _out(d)


@router.delete("/api/dislikes")
async def remove(
    ref: str | None = None,
    uid: str | None = None,
    artist_ref: str | None = None,
    client: str = "pwa",
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    """«Не нравится» off: the track (`ref`/`uid`) or the artist (`artist_ref`)."""
    if not (ref or uid or artist_ref):
        raise HTTPException(400, "Укажите трек или исполнителя")
    n = await plays.remove_dislikes(s, user.id, ref=ref, uid=uid, artist_ref=artist_ref)
    if n:
        await plays.dislike_event(
            s,
            user.id,
            "undislike",
            ref=artist_ref or ref,
            uid=None,
            client=client[:32],
            target_type="artist" if artist_ref else "track",
        )
    return {"removed": n}


@router.delete("/api/dislikes/{dislike_id}")
async def remove_one(
    dislike_id: int, user: User = Depends(current_user), s: AsyncSession = Depends(get_session, scope="function")
):
    d = await s.get(Dislike, dislike_id)
    if d is None or d.user_id != user.id:
        raise HTTPException(404, "Не найдено")
    await plays.dislike_event(
        s,
        user.id,
        "undislike",
        ref=d.artist_ref or d.ref,
        uid=None,
        client="pwa",
        target_type="artist" if d.artist_ref else "track",
    )
    await s.delete(d)
    return {"removed": 1}
