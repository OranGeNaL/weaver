"""Atomic Postgres-backed fixed-window rate limits (shared by workers, survives restarts)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import HTTPException, Request
from sqlalchemy import case, func
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_scope
from app.models import RateLimit, utcnow


@dataclass(frozen=True)
class LimitResult:
    allowed: bool
    count: int
    window_started_at: datetime
    retry_after: int


async def consume_in_session(
    s: AsyncSession,
    key: str,
    limit: int,
    window_s: int,
    *,
    now: datetime | None = None,
) -> LimitResult:
    """Consumes one slot of `key` atomically in the caller's transaction."""
    now = now or utcnow()
    cutoff = now - timedelta(seconds=window_s)
    expired = RateLimit.window_started_at <= cutoff
    count, started = (
        await s.execute(
            pg_insert(RateLimit)
            .values(key=key, window_started_at=now, count=1, updated_at=now)
            .on_conflict_do_update(
                index_elements=[RateLimit.key],
                set_={
                    "count": case((expired, 1), else_=RateLimit.count + 1),
                    "window_started_at": case((expired, now), else_=RateLimit.window_started_at),
                    "updated_at": now,
                },
            )
            .returning(RateLimit.count, RateLimit.window_started_at)
        )
    ).one()
    elapsed = max(0.0, (now - started).total_seconds())
    retry_after = 0 if count <= limit else max(1, math.ceil(window_s - elapsed))
    return LimitResult(allowed=count <= limit, count=int(count), window_started_at=started, retry_after=retry_after)


async def consume(
    key: str,
    limit: int,
    window_s: int,
    *,
    now: datetime | None = None,
    session: AsyncSession | None = None,
) -> LimitResult:
    """Consumes one slot; in its own transaction unless `session` is given."""
    if session is not None:
        return await consume_in_session(session, key, limit, window_s, now=now)
    async with session_scope() as s:
        return await consume_in_session(s, key, limit, window_s, now=now)


def request_client_ip(request: Request | None) -> str:
    """The client IP after uvicorn's trusted-proxy middleware (no wildcard X-Forwarded trust here)."""
    if request is not None and request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


async def enforce(
    key: str,
    limit: int,
    window_s: int,
    *,
    detail: str = "Слишком много запросов. Попробуйте позже.",
    session: AsyncSession | None = None,
) -> LimitResult:
    result = await consume(key, limit, window_s, session=session)
    if not result.allowed:
        raise HTTPException(429, detail, headers={"Retry-After": str(result.retry_after)})
    return result


async def purge_old(days: int = 2) -> int:
    """Removes buckets whose windows are far in the past; active windows are untouched."""
    from sqlalchemy import delete

    async with session_scope() as s:
        res = await s.execute(
            delete(RateLimit).where(RateLimit.updated_at < utcnow() - timedelta(days=days)).returning(RateLimit.key)
        )
        return len(res.all())


# re-export for convenience in tests
__all__ = ["LimitResult", "consume", "consume_in_session", "enforce", "func", "purge_old", "request_client_ip"]
