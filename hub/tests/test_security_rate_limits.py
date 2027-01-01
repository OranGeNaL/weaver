"""Atomic Postgres rate limits: consume, window reset and persistence."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app import db, rate_limits
from app.models import RateLimit, utcnow


async def test_rate_limits_atomic_consume(db_url):
    db.init_engine(db_url)
    try:
        now = utcnow()
        first = await rate_limits.consume("k:atomic", 2, 60, now=now)
        second = await rate_limits.consume("k:atomic", 2, 60, now=now)
        third = await rate_limits.consume("k:atomic", 2, 60, now=now)
        assert first.allowed and first.count == 1
        assert second.allowed and second.count == 2
        assert not third.allowed and third.count == 3 and third.retry_after >= 1
    finally:
        await db.dispose()


async def test_rate_limits_window_reset(db_url):
    db.init_engine(db_url)
    try:
        now = utcnow()
        for _ in range(3):
            await rate_limits.consume("k:reset", 2, 60, now=now)
        later = now + timedelta(seconds=61)
        res = await rate_limits.consume("k:reset", 2, 60, now=later)
        assert res.allowed and res.count == 1 and res.window_started_at == later
    finally:
        await db.dispose()


async def test_rate_limits_survives_reset(db_url):
    db.init_engine(db_url)
    try:
        now = utcnow()
        await rate_limits.consume("k:persist", 1, 60, now=now)
        await db.dispose()
        db.init_engine(db_url)
        res = await rate_limits.consume("k:persist", 1, 60, now=now + timedelta(seconds=1))
        assert not res.allowed and res.count == 2
        async with db.session_scope() as s:
            row = (await s.execute(select(RateLimit).where(RateLimit.key == "k:persist"))).scalar_one()
            assert row.count == 2
    finally:
        await db.dispose()
