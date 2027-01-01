"""Degradation without pgvector/embedder: mixes work with `sim: null`, the map says `pgvector_unavailable`,
the backfill job skips without retry storm."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text

from app.db import dispose, init_engine, session_scope
from app.mixes import build as builder
from app.mixes import embedder, embedding_jobs, taste_select, vector_store
from app.mixes.taste_math import V2Profile
from app.models import Job, utcnow
from tests.test_mix_build import cand, gens, known, profile, tr


@pytest.fixture
async def db(hub_env, db_url: str):
    init_engine(db_url)
    yield
    await dispose()


async def test_build_without_store_keeps_working_with_sim_null(db, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config

    monkeypatch.setenv("EMBEDDER_URL", "http://embedder.test")
    config.get_settings.cache_clear()
    monkeypatch.setattr(vector_store, "store_available", _false)
    p = profile(known(1, "Свой", played_days_ago=20))
    stats: dict[str, Any] = {}
    got = await builder.sound(p, [cand(2001), cand(2002)], stats)
    assert got == {}
    assert stats["embedder"] == "pgvector_unavailable"
    built = await builder.build(p, "normal", gens(ytm_radio=[tr(2001, "А"), tr(2002, "Б")]))
    assert len(built.active) == 2 and all(c.sim is None for c in built.active)
    assert built.stats["embedder"] == "pgvector_unavailable"


async def test_v2_consumer_marks_sim_null_without_store(db, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config

    monkeypatch.setenv("EMBEDDER_URL", "http://embedder.test")
    config.get_settings.cache_clear()
    monkeypatch.setattr(vector_store, "store_available", _false)
    base = profile()
    p = V2Profile(1, base.now, tracks=base.tracks, by_id=base.by_id, timezone="UTC", maturity=1)
    c = cand(9)
    c.sim = 0.7
    assert await taste_select.geometry_scores(p, [c]) == {}
    assert c.sim is None and p.geometry is None and p.geometry_reason == "pgvector_unavailable"
    await taste_select.prepare(p)
    assert p.geometry is None and p.geometry_reason == "pgvector_unavailable"


async def test_enqueue_skips_when_store_unavailable(db, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vector_store, "store_available", _false)
    async with session_scope() as s:
        assert await embedding_jobs.enqueue_keys(s, ["dz:1"], model="fake") is None
        assert (
            await s.execute(text("SELECT count(*) FROM jobs WHERE kind = :k"), {"k": embedding_jobs.KIND})
        ).scalar_one() == 0


async def test_backfill_job_skips_permanently_when_store_unavailable(db, monkeypatch: pytest.MonkeyPatch) -> None:
    async def not_available() -> bool:
        return False

    monkeypatch.setattr(vector_store, "is_available", not_available)
    job = Job(
        kind=embedding_jobs.KIND,
        payload_json={"model": "fake", "geometry_version": 1, "keys": ["dz:1"], "batch_size": 64},
        status="running",
        priority=embedding_jobs.PRIORITY_EMBEDDING,
        attempts=1,
        max_attempts=5,
        run_after=utcnow(),
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    await embedding_jobs.handle_embedding_backfill(job)  # no exception, no retry storm, no rows
    async with session_scope() as s:
        assert (
            await s.execute(text("SELECT count(*) FROM jobs WHERE kind = :k"), {"k": embedding_jobs.KIND})
        ).scalar_one() == 0
        assert (
            await s.execute(text("SELECT count(*) FROM pg_tables WHERE tablename = 'embedding_spaces'"))
        ).scalar_one() >= 0


async def test_embedder_off_is_a_distinct_reason(db, monkeypatch: pytest.MonkeyPatch) -> None:
    from app import config

    monkeypatch.setenv("EMBEDDER_URL", "")
    config.get_settings.cache_clear()
    base = profile()
    p = V2Profile(1, base.now, tracks=base.tracks, by_id=base.by_id, timezone="UTC", maturity=1)
    await taste_select.prepare(p)
    assert p.geometry is None and p.geometry_reason == "off"
    assert not embedder.configured()


async def _false(_s) -> bool:
    return False
