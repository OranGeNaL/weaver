"""Listening to catalog tracks before downloading them (see app/listen.py)."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app import listen, rate_limits
from app.api.schemas import ListenOut, ListenPrefetchIn, ListenPrefetchOut
from app.auth import current_user
from app.candidate_tokens import sign_candidate
from app.config import get_settings
from app.models import User

router = APIRouter(prefix="/api/listen", tags=["listen"])


async def _choose(ref: str) -> listen.Choice:
    try:
        return await listen.choose(ref)
    except listen.ListenError as e:
        raise HTTPException(e.status, str(e)) from e


@router.get("", response_model=ListenOut)
async def resolve(ref: str, user: User = Depends(current_user)):
    """Picks the file (may take a while: providers are searched), then the client plays `stream_url`."""
    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"listen:{user.id}", cfg.listen_limit, cfg.listen_window_s)
    c = await _choose(ref)
    cand = c.candidate
    return ListenOut(
        ref=c.ref,
        kind=c.kind,
        artist=c.artist,
        title=c.title,
        duration_s=c.duration_s,
        provider=cand.provider if cand else None,
        bitrate_kbps=cand.bitrate_kbps if cand else None,
        page_url=cand.page_url if cand else None,
        uid=c.uid,
        stream_url=f"/api/listen/stream?ref={quote(c.ref, safe='')}",
        candidate_token=sign_candidate(cand) if cand is not None else None,
    )


@router.post("/prefetch", response_model=ListenPrefetchOut)
async def prefetch(body: ListenPrefetchIn, user: User = Depends(current_user)):
    """The tracks on the user's screen, top first: the Hub picks their files in the background (replaces the
    previous list)."""
    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"prefetch:{user.id}", cfg.prefetch_limit, cfg.prefetch_window_s)
    return ListenPrefetchOut(queued=listen.prefetch(user.id, body.refs))


@router.get("/stream")
async def stream(
    ref: str, request: Request, q: str | None = None, full: bool = False, user: User = Depends(current_user)
):
    """Audio of the chosen file (Range → 206): the library file, the server copy of the picked file (read while
    it downloads), the copy of a file of a source without plain HTTP audio, or a preview proxied from its source.
    `q=mobile`: the light variant for a metered network (Opus copy of a heavy file, `app.light`); the answer says
    which variant it is in `X-Weaver-Variant`."""
    rng = request.headers.get("range") or ""
    cfg = get_settings().cfg.security
    await rate_limits.enforce(f"listen:{user.id}", cfg.listen_limit, cfg.listen_window_s)
    # the app loads the next tracks of its queue ahead (`X-Weaver-Prefetch`): that is no listen yet, its
    # `start` event is (app/api/plays.py), and its server copy waits for those of played tracks
    ahead = request.headers.get("x-weaver-prefetch") == "1"
    try:
        m = await listen.open_media(ref, rng or None, ahead=ahead, quality=q, full_only=full)
    except listen.ListenError as e:
        raise HTTPException(e.status, str(e)) from e
    variant = {"X-Weaver-Listen-Kind": m.choice.kind}
    if m.variant:
        variant["X-Weaver-Variant"] = m.variant
    if m.path is not None:
        return FileResponse(
            m.path, media_type=m.media_type, headers={"Cache-Control": "no-store", **m.headers, **variant}
        )
    headers = {**m.headers, "accept-ranges": "bytes", "cache-control": "no-store", **variant}
    if m.body is None:
        return Response(status_code=m.status, headers=headers)
    return StreamingResponse(
        m.body,
        status_code=m.status,
        headers=headers,
        media_type=m.media_type,
        background=BackgroundTask(m.close) if m.close else None,
    )


class ListenListenedIn(BaseModel):
    ref: str = Field(min_length=1, max_length=64)


@router.post("/listened")
async def mark_listened(body: ListenListenedIn, user: User = Depends(current_user)):
    """Explicit listen acknowledgement (the GET stream has no side effects any more)."""
    from app.imports.core import listened

    await listened(user.id, body.ref)
    return {"ok": True}
