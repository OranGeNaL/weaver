"""Unified search: library + catalog (Deezer, fallback hitmoz), and raw provider search."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app import listen, rate_limits
from app.api.library import track_out
from app.api.schemas import (
    ProviderSearchOut,
    SearchHistoryIn,
    SearchHistoryOut,
    SearchOut,
    SearchTracksOut,
    SpotifyLinkOut,
)
from app.auth import current_user
from app.candidate_tokens import with_token
from app.catalog.models import CatalogTrack, SearchResults
from app.config import get_settings
from app.db import get_session
from app.events import bus
from app.library.owned import annotate_albums, annotate_tracks
from app.library.search import ilike_all
from app.matching.normalize import has_cyrillic
from app.matching.select import rank_candidates
from app.models import SearchHistory, Track, User, utcnow
from app.providers.base import TrackQuery
from app.services import svc
from app.spotify_public import SpotifyPublicError

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/search", tags=["search"])

ROW_LIMIT = 12  # artists and albums: one horizontal row each
TRACK_PAGE = 25  # tracks: the first page, then more as the list is scrolled (GET /api/search/tracks)
HISTORY_LIMIT = 30


def _recent_queries(user_id: int):
    return (
        select(SearchHistory)
        .where(SearchHistory.user_id == user_id)
        .order_by(SearchHistory.searched_at.desc(), SearchHistory.query_key)
        .limit(HISTORY_LIMIT)
    )


@router.get("/history", response_model=SearchHistoryOut)
async def search_history(
    response: Response,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session, scope="function"),
):
    response.headers["Cache-Control"] = "no-store"
    rows = (await session.execute(_recent_queries(user.id))).scalars()
    return SearchHistoryOut(queries=[row.query for row in rows])


@router.post("/history", response_model=dict[str, bool])
async def remember_search(
    body: SearchHistoryIn,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session, scope="function"),
):
    # Start with a write: concurrent devices serialize their upsert and pruning in SQLite.
    stmt = insert(SearchHistory).values(
        user_id=user.id, query_key=body.query.casefold(), query=body.query, searched_at=utcnow()
    )
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=[SearchHistory.user_id, SearchHistory.query_key],
            set_={"query": stmt.excluded.query, "searched_at": stmt.excluded.searched_at},
        )
    )
    keep = _recent_queries(user.id).with_only_columns(SearchHistory.query_key)
    await session.execute(
        delete(SearchHistory).where(SearchHistory.user_id == user.id, SearchHistory.query_key.not_in(keep))
    )
    await session.commit()
    bus.publish(user.id, "search_history", {})
    return {"ok": True}


@router.delete("/history", response_model=dict[str, bool])
async def clear_search_history(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session, scope="function")
):
    await session.execute(delete(SearchHistory).where(SearchHistory.user_id == user.id))
    await session.commit()
    bus.publish(user.id, "search_history", {})
    return {"ok": True}


async def search_library(s: AsyncSession, q: str, limit: int = 20) -> list[Track]:
    """Every normalized token must occur in `search_text`; Postgres does the work, no Python fallback."""
    cond = ilike_all(q)
    if cond is None:
        return []
    rows = (
        (await s.execute(select(Track).where(Track.search_text.ilike(cond), Track.deleted_at.is_(None)).limit(limit)))
        .scalars()
        .all()
    )
    return list(rows)


@router.get("", response_model=SearchOut)
async def search(
    q: str = Query(min_length=1),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)
    q = q.strip()
    out = SearchOut(library=[track_out(t) for t in await search_library(s, q)])
    res: SearchResults | None = None
    if svc.deezer is not None:
        try:
            res, (tracks, out.tracks_next) = await asyncio.gather(
                svc.deezer.search(q, kinds=("artist", "album"), limit=ROW_LIMIT),
                svc.deezer.search_track_page(q, 0, TRACK_PAGE),
            )
            res.tracks = tracks
        except Exception as e:
            log.warning("deezer search failed: %r", e)
            out.errors.append("Каталог Deezer недоступен")
    if (res is None or not (res.artists or res.tracks)) and has_cyrillic(q) and svc.hitmoz_catalog is not None:
        try:
            artists = await svc.hitmoz_catalog.search_artists(q)
            res = SearchResults(artists=artists, albums=res.albums if res else [], tracks=res.tracks if res else [])
        except Exception as e:
            log.warning("hitmoz catalog search failed: %r", e)
            out.errors.append("Каталог hitmoz недоступен")
    if res is not None:
        out.artists = res.artists
        out.albums = await annotate_albums(s, res.albums, user.id)
        out.tracks = await annotate_tracks(s, _unique(res.tracks), user.id)
    return out


def _unique(tracks: list[CatalogTrack]) -> list[CatalogTrack]:
    """Deezer may list a track twice; the PWA keys rows by ref."""
    seen: set[str] = set()
    return [t for t in tracks if not (t.ref in seen or seen.add(t.ref))]


@router.get("/tracks", response_model=SearchTracksOut)
async def search_tracks(
    q: str = Query(min_length=1),
    offset: int = Query(0, ge=0),
    limit: int = Query(TRACK_PAGE, ge=1, le=100),
    user: User = Depends(current_user),
    s: AsyncSession = Depends(get_session, scope="function"),
):
    """More catalog tracks for `/api/search` (Deezer only: the hitmoz fallback has no pages)."""
    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)
    if svc.deezer is None:
        return SearchTracksOut()
    try:
        tracks, nxt = await svc.deezer.search_track_page(q.strip(), offset, limit)
    except Exception as e:
        log.warning("deezer search page failed: %r", e)
        raise HTTPException(502, "Каталог Deezer недоступен") from e
    return SearchTracksOut(tracks=await annotate_tracks(s, _unique(tracks), user.id), next_offset=nxt)


@router.get("/spotify-link", response_model=SpotifyLinkOut)
async def search_spotify_link(
    response: Response,
    url: str = Query(default=""),
    user: User = Depends(current_user),
):
    """Public Spotify track/album/playlist link → normalized metadata (no Spotify API, no audio)."""
    cfg = get_settings().cfg.security
    try:
        await rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)
    except HTTPException as e:
        if e.status_code == 429:
            e.headers = {**(e.headers or {}), "Cache-Control": "no-store"}
        raise
    if not url or len(url) > 2048:
        return JSONResponse(
            {"detail": "Некорректная ссылка Spotify"}, status_code=400, headers={"Cache-Control": "no-store"}
        )
    resolver = svc.spotify
    if resolver is None:
        return JSONResponse({"detail": "Spotify недоступен"}, status_code=502, headers={"Cache-Control": "no-store"})
    try:
        out = await resolver.resolve(url)
    except SpotifyPublicError as e:
        return JSONResponse({"detail": str(e)}, status_code=e.status_code, headers={"Cache-Control": "no-store"})
    response.headers["Cache-Control"] = "no-store"
    return out


@router.get("/providers", response_model=ProviderSearchOut)
async def search_providers(
    q: str = Query(min_length=1),
    provider: str | None = None,
    group: Literal["sources", "reuploads"] | None = None,
    user: User = Depends(current_user),
):
    """Raw downloadable files. "Artist - Title" is split for ranking; otherwise results keep provider order.
    `group`: only the regular sources, or only re-uploads by small channels (slower: SoundCloud takes seconds).
    Each file can then be listened to and downloaded by its ref "file:<provider>:<provider_id>" (`app.listen`)."""
    artist, _, title = q.partition(" - ")
    tq = TrackQuery(artist=artist.strip() if title else q.strip(), title=title.strip() if title else "")
    reuploads = {p.name for p in svc.reupload_providers()}
    # Soulseek only when asked by name: a search there takes seconds, its files are for downloads
    names = (
        [provider]
        if provider
        else [
            n
            for n in svc.providers
            if n != "soulseek" and (group is None or (n in reuploads) == (group == "reuploads"))
        ]
    )
    out = ProviderSearchOut()

    async def one(name: str):
        p = svc.providers.get(name)
        if p is None:
            return []
        try:
            raw = await p.search(TrackQuery(artist=tq.artist, title=tq.title or ""), limit=15)
        except Exception as e:
            out.errors.append(f"{name}: {e}")
            return []
        if title:
            ranked = rank_candidates(tq, raw, get_settings().cfg.matching)
            return ranked or raw
        return raw

    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)
    for lst in await asyncio.gather(*(one(n) for n in names)):
        out.candidates.extend(lst)
    await listen.remember_files(out.candidates)
    out.candidates = [with_token(c) for c in out.candidates]
    return out
