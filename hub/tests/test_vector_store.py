"""Hub Postgres/pgvector vector store: space identity, idempotent upsert, atomic publication, SQL similarity
parity (tolerance 1e-4), query plan, backfill idempotency/resume and queue dedup.

These tests need the `vector` extension (`pgvector/pgvector:pg17`); on a stock Postgres they skip.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import numpy as np
import pytest
from sqlalchemy import text

from app.db import dispose, init_engine, session_scope
from app.mixes import embedder, embedding_jobs, geometry, taste_select, vector_store
from app.mixes.embedding_jobs import KIND
from app.models import Embedding, EmbeddingFailure, EmbeddingRevision, EmbeddingSpace, Job, utcnow
from tests.support import FakeDeezer

MODEL = "fake"
VERSION = 1


@pytest.fixture
async def db(hub_env, db_url: str, monkeypatch: pytest.MonkeyPatch):
    from app import config

    monkeypatch.setenv("EMBEDDER_MODEL_REPO", MODEL)
    config.get_settings.cache_clear()
    init_engine(db_url)
    async with session_scope() as s:
        if not await vector_store.store_available(s):
            await dispose()
            pytest.skip("pgvector extension is unavailable in this Postgres")
    yield
    await dispose()
    config.get_settings.cache_clear()


def unit(values: list[float] | np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float64)
    return arr / np.linalg.norm(arr)


def random_vectors(n: int, dim: int = 8, seed: int = 42) -> dict[str, np.ndarray]:
    rng = np.random.default_rng(seed)
    out = {}
    for i in range(n):
        v = rng.normal(size=dim)
        out[f"dz:{i + 1}"] = unit(v)
    out["lib:u1"] = unit(rng.normal(size=dim))
    out["lib:u2"] = unit(rng.normal(size=dim))
    return out


async def seed_space(rows: Mapping[str, Any], *, model: str = MODEL, version: int = VERSION) -> str:
    async with session_scope() as s:
        space = await vector_store.ensure_space(s, model, version)
        revision = await vector_store.ensure_pending_revision(s, space.id)
        await vector_store.upsert_embeddings(
            s,
            revision.id,
            [{"key": k, "vector": np.asarray(v, dtype=float).tolist(), "model": model} for k, v in rows.items()],
        )
        await vector_store.publish_space(s, space.id, model)
    return space.id


# --- 2.1 / 3.2 schema and idempotent write -------------------------------------------------------------------------


async def test_space_identity_is_immutable_and_upsert_is_idempotent(db) -> None:
    async with session_scope() as s:
        a = await vector_store.ensure_space(s, MODEL, VERSION)
        b = await vector_store.ensure_space(s, MODEL, VERSION)
        other = await vector_store.ensure_space(s, MODEL, VERSION + 1)
        another = await vector_store.ensure_space(s, "other-model", VERSION)
    assert a.id == b.id == vector_store.space_id_for(MODEL, VERSION)
    assert len({a.id, other.id, another.id}) == 3
    async with session_scope() as s:
        assert await s.get(EmbeddingSpace, a.id) is not None

    vec = [0.6, 0.8]
    async with session_scope() as s:
        space = await vector_store.ensure_space(s, MODEL, VERSION)
        revision = await vector_store.ensure_pending_revision(s, space.id)
        await vector_store.upsert_embedding(s, revision.id, "lib:u1", vec, model=MODEL, blob_sha256="a" * 64)
        await vector_store.upsert_embedding(s, revision.id, "lib:u1", vec, model=MODEL, blob_sha256="a" * 64)
        await vector_store.upsert_embedding(s, revision.id, "dz:7", vec, model=MODEL)
        revision_id = revision.id
    async with session_scope() as s:
        spaces = (await s.execute(text("SELECT count(*) FROM embedding_spaces"))).scalar_one()
        rows = (
            await s.execute(text("SELECT count(*) FROM embeddings WHERE revision_id = :rev"), {"rev": revision_id})
        ).scalar_one()
        lib = await s.get(Embedding, (revision_id, "lib:u1"))
        dz = await s.get(Embedding, (revision_id, "dz:7"))
    assert spaces == 3  # the two extra spaces are still pending, no new one was created by the upserts
    assert rows == 2
    assert lib is not None and lib.track_uid == "u1" and lib.blob_sha256 == "a" * 64 and len(lib.vector) == 2
    assert dz is not None and dz.track_uid is None
    # an unpublished (pending) space is not visible to consumers
    async with session_scope() as s:
        with pytest.raises(vector_store.SpaceUnavailable):
            await vector_store.load_space(s, MODEL, VERSION)
        with pytest.raises(vector_store.SpaceUnavailable):
            await vector_store.vectors_v1(s, ["lib:u1"], model=MODEL)


async def test_publish_snapshot_digest_is_atomic_and_content_addressed(db) -> None:
    rows = {"dz:1": [1.0, 0.0], "dz:2": [0.0, 1.0]}
    sid = await seed_space(rows)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.state == "active" and space.snapshot_digest is not None
        digest = space.snapshot_digest
        assert digest == vector_store.snapshot_digest(MODEL, [("dz:1", [1.0, 0.0]), ("dz:2", [0.0, 1.0])])
        # order of rows does not matter, content does
        assert digest == vector_store.snapshot_digest(MODEL, [("dz:2", [0.0, 1.0]), ("dz:1", [1.0, 0.0])])
        assert digest != vector_store.snapshot_digest(MODEL, [("dz:1", [1.0, 0.0])])
        # a later batch goes to a pending revision: active rows/digest stay unchanged until publication
        await vector_store.append_embeddings(s, sid, [{"key": "dz:3", "vector": [0.5, 0.5], "model": MODEL}])
    async with session_scope() as s:
        still = await s.get(EmbeddingSpace, sid)
        assert still is not None and still.snapshot_digest == digest
        assert "dz:3" not in await vector_store.existing_keys(s, sid, ["dz:1", "dz:2", "dz:3"])
        assert set(await vector_store.vectors_v1(s, ["dz:1", "dz:2", "dz:3"], model=MODEL)) == {"dz:1", "dz:2"}
        new_digest = await vector_store.publish_space(s, sid, MODEL)
    assert new_digest != digest
    async with session_scope() as s:
        got = (
            await s.execute(text("SELECT count(*) FROM embedding_spaces WHERE model = :m"), {"m": MODEL})
        ).scalar_one()
    assert got == 1


async def test_exact_similarity_query_uses_the_space_key_btree_index(db) -> None:
    rows = random_vectors(50, dim=8)
    sid = await seed_space(rows)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.active_revision_id is not None
        await s.execute(text("SET LOCAL enable_seqscan = off"))
        plan = (
            await s.execute(
                text(
                    "EXPLAIN (FORMAT JSON) SELECT key, vector FROM embeddings "
                    "WHERE revision_id = :rev AND key = ANY(:keys)"
                ),
                {"rev": space.active_revision_id, "keys": ["dz:1", "dz:2", "lib:u1"]},
            )
        ).scalar_one()
    rendered = json.dumps(plan)
    assert "uq_embeddings_revision_key" in rendered
    assert "Index" in rendered


# --- 4.1 SQL similarity parity --------------------------------------------------------------------------------------


async def test_v1_sql_similarity_matches_reference_within_tolerance(db) -> None:
    vectors = random_vectors(15, dim=8)
    await seed_space(vectors)
    profile = {"dz:1": 2.0, "lib:u1": 1.0, "dz:3": -1.5, "lib:u2": -0.5}
    candidates = [*list(vectors)[:8], "dz:missing", "lib:absent"]
    async with session_scope() as s:
        got = await vector_store.similarity_v1(s, candidates, profile)
    pos = sum((vectors[k] * w for k, w in profile.items() if w > 0), np.zeros(8))
    neg = sum((vectors[k] * (-w) for k, w in profile.items() if w < 0), np.zeros(8))
    cp, cn = unit(pos), unit(neg)
    expected = {k: float(vectors[k] @ cp - 0.5 * (vectors[k] @ cn)) for k in candidates if k in vectors}
    assert got.missing == {"dz:missing", "lib:absent"}
    assert set(got.scores) == set(expected)
    for key, value in expected.items():
        assert got.scores[key] == pytest.approx(value, abs=1e-4), key
    # deterministic ordering by score difference > tolerance
    ranked = sorted(got.scores, key=lambda k: (-got.scores[k], k))
    assert ranked == sorted(expected, key=lambda k: (-expected[k], k))


async def test_v2_profile_similarity_vectors_and_projection_parity(db) -> None:
    vectors = random_vectors(40, dim=8)
    # one vector equal to the mean? make a zero-residual key deterministic: two vectors on opposites around one
    await seed_space(vectors)
    positives = {"dz:1": 2.0, "dz:2": 1.0, "dz:3": 1.0, "dz:4": 1.0, "dz:5": 3.0}
    negatives = ["dz:6", "dz:7", "dz:missing"]
    candidates = [*list(vectors)[:20], "dz:missing", "lib:absent"]
    async with session_scope() as s:
        profile = await vector_store.profile_v2(s, positives, negatives)
        sim = await vector_store.similarity_v2(s, candidates, profile)
        vecs = await vector_store.vectors_v2(s, candidates, profile)
        proj = await vector_store.project_v2(s, candidates[:10], profile)
    space = geometry.build_space(
        MODEL,
        vector_store.space_id_for(MODEL, VERSION),
        [(k, v.astype(np.float32).tolist()) for k, v in vectors.items()],
    )
    expected_facets = geometry.facets(space.vectors, positives)
    assert profile.model == MODEL and profile.space_id == space.space_id and profile.dim == 8
    assert [(f.id, f.members) for f in profile.facets] == [(f.id, f.members) for f in expected_facets]
    for f, e in zip(profile.facets, expected_facets, strict=True):
        assert f.weight == pytest.approx(e.weight, abs=1e-9)
        assert f.center == pytest.approx(e.center, abs=1e-9)
    assert profile.negatives == ["dz:6", "dz:7"]
    assert set(profile.missing) == {"dz:missing"}

    expected_rows = geometry.similarity(
        {k: space.vectors[k] for k in candidates if k in space.vectors},
        [f.center for f in profile.facets],
        {k: space.vectors[k] for k in profile.negatives if k in space.vectors},
    )
    expected = {str(r["key"]): (float(r["pos"]), float(r["neg"]), float(r["score"])) for r in expected_rows}
    assert sim.model == profile.model and sim.space_id == profile.space_id and sim.dim == 8
    assert set(sim.missing) == {"dz:missing", "lib:absent"}
    assert [r.key for r in sim.results] == [k for k in dict.fromkeys(candidates) if k in expected]
    for r in sim.results:
        epos, eneg, escore = expected[r.key]
        assert r.pos == pytest.approx(epos, abs=1e-4)
        assert r.neg == pytest.approx(eneg, abs=1e-4)
        assert r.score == pytest.approx(escore, abs=1e-4)

    expected_vecs = {k: space.vectors[k].tolist() for k in candidates if k in space.vectors}
    assert set(vecs.vectors) == set(expected_vecs) and set(vecs.missing) == {"dz:missing", "lib:absent"}
    for k, v in vecs.vectors.items():
        assert v == pytest.approx(expected_vecs[k], abs=1e-4)

    axes = geometry.fit_axes(space.vectors)
    found = {k: space.vectors[k] for k in candidates[:10] if k in space.vectors}
    assert proj.basis == "global" and proj.explained == pytest.approx(list(axes.explained), abs=1e-9)
    assert set(proj.points) == set(found)
    for k, xy in geometry.project(axes, found).items():
        assert proj.points[k] == pytest.approx(xy, abs=1e-6)
    assert proj.facet_cos == pytest.approx(geometry.facet_cosines(found, [f.center for f in profile.facets]), abs=1e-6)


async def test_v2_ignores_zero_residual_and_reports_it_as_missing_with_diagnostics(db) -> None:
    # v1..v4 have mean equal to v3: [1,0], [0,1], [1,1]? mean not equal to a vector with 3; use symmetric 4:
    rows = {"dz:1": [0.5, 0.0], "dz:2": [1.0, 0.0], "dz:3": [0.0, 0.0]}
    await seed_space(rows)
    async with session_scope() as s:
        profile = await vector_store.profile_v2(s, {"dz:2": 2.0, "dz:3": 1.0}, [])
        sim = await vector_store.similarity_v2(s, ["dz:1", "dz:3"], profile)
        vecs = await vector_store.vectors_v2(s, ["dz:1", "dz:3"], profile)
    assert "dz:1" in sim.missing and [r.key for r in sim.results] == ["dz:3"]
    assert "dz:1" in sim.diagnostics.zero_residual and sim.diagnostics.available == 2
    assert vecs.vectors.get("dz:1") is None and "dz:1" in vecs.missing
    assert "dz:1" in vecs.diagnostics.zero_residual


# --- 3.3 backfill queue and partial failure -------------------------------------------------------------------------


@pytest.fixture
def fake_embedder(monkeypatch: pytest.MonkeyPatch):
    from app import config

    monkeypatch.setenv("EMBEDDER_URL", "http://embedder.test")
    monkeypatch.setenv("EMBEDDER_MODEL_REPO", MODEL)
    config.get_settings.cache_clear()
    from app.services import svc

    deezer = FakeDeezer(preview="https://preview.test/p.mp3")
    monkeypatch.setattr(svc, "deezer", deezer)
    calls: list[dict[str, Any]] = []
    answers: dict[str, list[float] | Exception] = {}

    async def fake_compute(self, items):
        calls.append({"items": list(items)})
        results: dict[str, embedder.ComputedVector] = {}
        rejected: list[embedder.RejectedItem] = []
        dim = 2
        for item in items:
            key = item["key"]
            if key not in answers:
                continue
            answer = answers[key]
            if isinstance(answer, Exception):
                rejected.append(embedder.RejectedItem(key=key, error=str(answer)))
            else:
                results[key] = embedder.ComputedVector(vector=answer, seconds=1.0)
                dim = len(answer)
        return embedder.EmbedVectors(model=MODEL, dim=dim, results=results, rejected=rejected)

    monkeypatch.setattr(embedder.EmbedderClient, "compute", fake_compute)
    return {"calls": calls, "answers": answers, "deezer": deezer}


async def _job(payload: dict[str, Any]) -> Job:
    async with session_scope() as s:
        job = Job(
            kind=KIND,
            payload_json=payload,
            status="running",
            priority=embedding_jobs.PRIORITY_EMBEDDING,
            attempts=1,
            max_attempts=5,
            run_after=utcnow(),
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        s.add(job)
        await s.flush()
        s.expunge(job)
        return job


async def test_backfill_upserts_idempotently_and_publishes_atomically(db, fake_embedder) -> None:
    fake_embedder["answers"].update({"dz:1": [0.6, 0.8], "dz:2": [1.0, 0.0]})
    job = await _job(
        {"model": MODEL, "geometry_version": VERSION, "keys": ["dz:1", "dz:2"], "batch_size": 64, "mode": "keys"}
    )
    await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active" and space.snapshot_digest is not None
        rows = (await s.execute(text("SELECT count(*) FROM embeddings"))).scalar_one()
        assert rows == 2
        spaces = (await s.execute(text("SELECT count(*) FROM embedding_spaces"))).scalar_one()
        assert spaces == 1
        digest = space.snapshot_digest
    # repeated run: same (key, blob_sha256/model) is reused, no new space, same digest, no embedder call
    calls_before = len(fake_embedder["calls"])
    await embedding_jobs.handle_embedding_backfill(job)
    assert len(fake_embedder["calls"]) == calls_before
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.snapshot_digest == digest
        assert (await s.execute(text("SELECT count(*) FROM embedding_spaces"))).scalar_one() == 1


async def test_backfill_partial_failure_keeps_pending_and_resumes_with_written_rows(db, fake_embedder) -> None:
    fake_embedder["answers"].update({"dz:1": [0.6, 0.8], "dz:2": RuntimeError("embedder failed for dz:2")})
    payload = {"model": MODEL, "geometry_version": VERSION, "keys": ["dz:1", "dz:2"], "batch_size": 64, "mode": "keys"}
    job = await _job(payload)
    with pytest.raises(RuntimeError, match="частичный сбой"):
        await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "pending" and space.snapshot_digest is None
        pending = await vector_store.get_pending_revision(s, space.id)
        assert pending is not None
        assert set(await vector_store.existing_keys_in_revision(s, pending.id, ["dz:1", "dz:2"])) == {"dz:1"}
        assert await vector_store.existing_keys(s, space.id, ["dz:1", "dz:2"]) == set()
    # retry: the already committed dz:1 is reused, only dz:2 is sent to the embedder, then the revision publishes
    fake_embedder["answers"]["dz:2"] = [1.0, 0.0]
    calls_before = len(fake_embedder["calls"])
    await embedding_jobs.handle_embedding_backfill(job)
    sent = [item["key"] for call in fake_embedder["calls"][calls_before:] for item in call["items"]]
    assert sent == ["dz:2"]
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active" and space.snapshot_digest is not None
        assert set(await vector_store.existing_keys(s, space.id, ["dz:1", "dz:2"])) == {"dz:1", "dz:2"}


async def test_backfill_batches_keys_and_queues_a_continuation(db, fake_embedder) -> None:
    fake_embedder["answers"].update({"dz:1": [0.6, 0.8], "dz:2": [1.0, 0.0]})
    job = await _job(
        {"model": MODEL, "geometry_version": VERSION, "keys": ["dz:1", "dz:2"], "batch_size": 1, "mode": "keys"}
    )
    await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "pending" and space.snapshot_digest is None
        jobs = list(
            (
                await s.execute(
                    text("SELECT payload_json FROM jobs WHERE kind = :k AND status = 'queued'"), {"k": KIND}
                )
            ).scalars()
        )
    assert len(jobs) == 1 and jobs[0]["keys"] == ["dz:2"]
    async with session_scope() as s:
        queued = (
            await s.execute(
                text("SELECT payload_json, priority FROM jobs WHERE kind = :k AND status = 'queued'"), {"k": KIND}
            )
        ).all()
    assert len(queued) == 1
    assert queued[0][0]["keys"] == ["dz:2"] and queued[0][1] < 0
    continuation = await _job(queued[0][0])
    await embedding_jobs.handle_embedding_backfill(continuation)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active" and space.snapshot_digest is not None


async def test_partial_failure_of_an_active_space_keeps_the_old_digest(db, fake_embedder) -> None:
    fake_embedder["answers"].update({"dz:1": [0.6, 0.8]})
    sid = await seed_space({"dz:1": np.asarray([0.6, 0.8])})
    async with session_scope() as s:
        old = await s.get(EmbeddingSpace, sid)
        assert old is not None
        digest = old.snapshot_digest
    fake_embedder["answers"].update({"dz:2": RuntimeError("boom")})
    job = await _job({"model": MODEL, "geometry_version": VERSION, "keys": ["dz:2"], "batch_size": 64, "mode": "keys"})
    with pytest.raises(RuntimeError):
        await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.state == "active" and space.snapshot_digest == digest


async def test_library_scan_backfill_batches_and_publishes(db, fake_embedder) -> None:
    from app.models import Blob, Track

    async with session_scope() as s:
        s.add(Blob(id=1, sha256="b" * 64, size=10, kind="audio", status="committed"))
        s.add(Blob(id=2, sha256="c" * 64, size=10, kind="audio", status="committed"))
        s.add(Track(uid="u1", blob_id=1, artist="A", title="One", fingerprint="a|one", path="a.mp3"))
        s.add(Track(uid="u2", blob_id=2, artist="B", title="Two", fingerprint="b|two", path="b.mp3"))
    fake_embedder["answers"].update({"lib:u1": [0.6, 0.8], "lib:u2": [1.0, 0.0]})
    # storage presign in tests (fs backend may be absent -> fallback hub URL is fine)
    job = await _job({"model": MODEL, "geometry_version": VERSION, "keys": [], "batch_size": 1, "mode": "missing"})
    await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "pending"
        rows = (await s.execute(text("SELECT count(*) FROM embeddings"))).scalar_one()
        assert rows == 1
        queued = (
            await s.execute(
                text("SELECT payload_json FROM jobs WHERE kind = :k AND status = 'queued' ORDER BY id DESC LIMIT 1"),
                {"k": KIND},
            )
        ).scalar_one()
    assert queued["mode"] == "missing"
    await embedding_jobs.handle_embedding_backfill(await _job(queued))
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active"
        rows = (await s.execute(text("SELECT count(*) FROM embeddings"))).scalar_one()
        assert rows == 2


async def test_enqueue_keys_dedups_queued_jobs_by_space_and_key(db) -> None:
    async with session_scope() as s:
        first = await embedding_jobs.enqueue_keys(s, ["dz:1", "dz:2"], model=MODEL)
        second = await embedding_jobs.enqueue_keys(s, ["dz:1", "dz:2", "dz:3"], model=MODEL)
        assert first is not None and second is not None
        assert first.priority < 0 and (first.payload_json or {})["keys"] == ["dz:1", "dz:2"]
        assert (second.payload_json or {})["keys"] == ["dz:3"]
    async with session_scope() as s:
        assert await embedding_jobs.enqueue_keys(s, ["dz:1", "dz:3"], model=MODEL) is None
        count = (
            await s.execute(text("SELECT count(*) FROM jobs WHERE kind = :k AND status = 'queued'"), {"k": KIND})
        ).scalar_one()
    assert count == 2


async def test_enqueue_library_backfill_is_one_scan_per_space(db) -> None:
    async with session_scope() as s:
        first = await embedding_jobs.enqueue_library_backfill(s, model=MODEL)
        assert first is not None and (first.payload_json or {})["mode"] == "missing"
        assert first.priority < 0
        assert await embedding_jobs.enqueue_library_backfill(s, model=MODEL) is None


async def test_shadow_sound_from_store(db) -> None:
    vectors = random_vectors(12, dim=8)
    await seed_space(vectors)
    baseline = {"dz:1": 2.0, "lib:u1": 1.0, "dz:3": -1.5}
    positives = {"dz:1": 2.0, "dz:2": 1.0}
    negatives = ["dz:4", "dz:missing"]
    candidates = ["dz:1", "dz:2", "dz:3", "dz:4", "dz:missing"]
    sound = await embedding_jobs.shadow_sound(
        candidates=candidates,
        baseline=baseline,
        positives=positives,
        negatives=negatives,
        include_vectors=True,
        model=MODEL,
    )
    assert sound.model == MODEL and sound.space_id == vector_store.space_id_for(MODEL, VERSION)
    assert sound.missing_v1 == ["dz:missing"]
    assert sound.missing_baseline == [] and sound.missing_positive == []
    assert sound.missing_negative == ["dz:missing"]
    pos = sum((vectors[k] * w for k, w in baseline.items() if w > 0), np.zeros(8))
    neg = sum((vectors[k] * (-w) for k, w in baseline.items() if w < 0), np.zeros(8))
    cp, cn = unit(pos), unit(neg)
    for key in candidates[:4]:
        expected = float(vectors[key] @ cp - 0.5 * (vectors[key] @ cn))
        assert sound.v1[key] == pytest.approx(expected, abs=1e-4)
    assert "dz:missing" in sound.missing_v2
    assert sound.raw_vectors is not None and set(sound.raw_vectors) == set(candidates[:4])


async def test_build_v1_sound_reads_the_store_and_queues_missing_candidates(db, fake_embedder) -> None:
    from app.mixes import build as builder
    from tests.test_mix_build import cand, known, profile

    vectors = random_vectors(5, dim=8)
    vectors["lib:u_test"] = unit(np.asarray([0.3, 0.7] + [0.0] * 6))
    await seed_space(vectors)
    c_known = cand(1)
    c_missing = cand(99)
    p = profile(known(1, "Артист 1", played_days_ago=20))
    p.tracks["dz:1"].key = "dz:1"
    stats: dict[str, Any] = {}
    # candidate dz:1 exists in the store; dz:99 is missing and goes to the queue (keys payload)
    got = await builder.sound(p, [c_known, c_missing], stats)
    assert stats["embedder"]["scored"] == 1 and c_known.sim is not None and c_missing.sim is None
    assert got["dz:1"] == pytest.approx(vectors["dz:1"].tolist(), abs=1e-4)
    async with session_scope() as s:
        jobs = (await s.execute(text("SELECT payload_json FROM jobs WHERE kind = :k"), {"k": KIND})).scalars().all()
    assert any("dz:99" in (j or {}).get("keys", []) for j in jobs)


async def test_geometry_scores_leaves_sim_null_when_store_unavailable(db, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.mixes.taste_math import V2Profile
    from tests.test_mix_build import cand, profile

    monkeypatch.setenv("EMBEDDER_URL", "http://embedder.test")
    from app import config

    config.get_settings.cache_clear()

    async def unavailable(_s):
        return False

    monkeypatch.setattr(vector_store, "store_available", unavailable)
    p = profile()
    v2p = V2Profile(1, p.now, tracks=p.tracks, by_id=p.by_id, timezone="UTC", maturity=1)
    c = cand(1)
    c.sim = 0.9
    assert await taste_select.geometry_scores(v2p, [c]) == {}
    assert c.sim is None and v2p.geometry is None and v2p.geometry_reason == "pgvector_unavailable"


async def test_transitional_embed_status_and_text_nearest(db) -> None:
    vectors = random_vectors(10, dim=8)
    await seed_space(vectors)
    async with session_scope() as s:
        assert (await vector_store.embedding_status(s, "dz:1", model=MODEL))["has_vector"] is True
        assert (await vector_store.embedding_status(s, "dz:none", model=MODEL))["has_vector"] is False
        got = await vector_store.nearest_text_vector(s, vectors["dz:1"].tolist(), limit=3, model=MODEL)
        assert got[0][0] == "dz:1" and got[0][1] == pytest.approx(1.0, abs=1e-4)
        assert len(got) == 3
        only_lib = await vector_store.nearest_text_vector(
            s, vectors["dz:1"].tolist(), limit=5, keys=["dz:2", "dz:3"], model=MODEL
        )
        assert {k for k, _ in only_lib} == {"dz:2", "dz:3"}
        prefixed = await vector_store.nearest_text_vector(
            s, vectors["dz:1"].tolist(), limit=5, prefix="lib:", model=MODEL
        )
        assert {k for k, _ in prefixed} == {"lib:u1", "lib:u2"}


# --- blockers: pending revision atomicity, stale 409, permanent errors, near-mean, text wrapper -------------


async def test_pending_revision_partial_failure_keeps_previous_snapshot_and_switches_atomically(db, fake_embedder):
    old = unit(np.asarray([0.6, 0.8]))
    sid = await seed_space({"dz:1": old, "dz:keep": unit(np.asarray([0.0, 1.0]))})
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.active_revision_id is not None
        old_digest = space.snapshot_digest
        old_revision = space.active_revision_id
        profile = await vector_store.profile_v2(s, {"dz:1": 2.0}, [])
        old_vec = (await vector_store.vectors_v1(s, ["dz:1"], model=MODEL))["dz:1"]

    fake_embedder["answers"].update(
        {
            "dz:1": unit(np.asarray([1.0, 0.0])).tolist(),
            "dz:2": RuntimeError("HTTP 503 busy"),
        }
    )
    job = await _job(
        {"model": MODEL, "geometry_version": VERSION, "keys": ["dz:1", "dz:2"], "batch_size": 64, "mode": "keys"}
    )
    with pytest.raises(RuntimeError, match="частичный сбой"):
        await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None
        assert space.state == "active" and space.snapshot_digest == old_digest
        assert space.active_revision_id == old_revision
        # consumers still see the previous published values, not the pending write
        assert (await vector_store.vectors_v1(s, ["dz:1"], model=MODEL))["dz:1"] == pytest.approx(old_vec, abs=1e-6)
        assert (await vector_store.embedding_status(s, "dz:1", model=MODEL))["has_vector"] is True
        assert "dz:2" not in await vector_store.existing_keys(s, sid, ["dz:2"])
        pending = await vector_store.get_pending_revision(s, sid)
        assert pending is not None and pending.state == "pending"
        assert set(await vector_store.existing_keys_in_revision(s, pending.id, ["dz:1", "dz:2"])) == {"dz:1"}

    # retry succeeds: publication switches active revision and digest in one transaction
    fake_embedder["answers"]["dz:2"] = unit(np.asarray([0.0, 1.0])).tolist()
    await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.state == "active"
        assert space.snapshot_digest is not None and space.snapshot_digest != old_digest
        assert space.active_revision_id != old_revision
        old_rev = await s.get(EmbeddingRevision, old_revision)
        assert old_rev is not None and old_rev.state == "superseded"
        assert set(await vector_store.existing_keys(s, sid, ["dz:1", "dz:2", "dz:keep"])) == {
            "dz:1",
            "dz:2",
            "dz:keep",
        }
        # a profile pinned to the previous snapshot gets 409 stale_space
        with pytest.raises(embedder.EmbedderSpaceExpired) as exc:
            await vector_store.similarity_v2(s, ["dz:1"], profile)
        with pytest.raises(embedder.EmbedderSpaceExpired) as exc2:
            await vector_store.vectors_v2(s, ["dz:1"], profile)
    assert exc.value.status_code == 409 and exc.value.code == "stale_space"
    assert exc.value.detail == {"code": "stale_space", "space_id": sid, "model": MODEL}
    assert exc2.value.status_code == 409


async def test_concurrent_publication_is_serialized_and_stale_revision_is_rejected(db) -> None:
    import asyncio

    sid = await seed_space({"dz:1": unit(np.asarray([1.0, 0.0]))})
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.active_revision_id is not None
        old_revision = space.active_revision_id
        old_digest = space.snapshot_digest
        revision = await vector_store.ensure_pending_revision(s, sid)
        await vector_store.upsert_embedding(s, revision.id, "dz:2", unit(np.asarray([0.0, 1.0])).tolist(), model=MODEL)
        new_revision = revision.id

    first, second = await asyncio.gather(
        vector_store.publish_space_scope(sid, MODEL, revision_id=new_revision),
        vector_store.publish_space_scope(sid, MODEL, revision_id=new_revision),
    )
    assert first == second and first != old_digest
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, sid)
        assert space is not None and space.active_revision_id == new_revision
        active_count = (
            await s.execute(
                text("SELECT count(*) FROM embedding_revisions WHERE space_id = :sid AND state = 'active'"),
                {"sid": sid},
            )
        ).scalar_one()
        assert active_count == 1
        # consumers pinned to the superseded revision/digest are stale (409)
        with pytest.raises(embedder.EmbedderSpaceExpired) as exc:
            await vector_store.load_space(s, MODEL, VERSION, space_id=sid, snapshot_digest=old_digest)
        assert exc.value.status_code == 409 and exc.value.code == "stale_space"
        # publishing the already-superseded revision fails with stale_space instead of reviving it
        with pytest.raises(embedder.EmbedderSpaceExpired) as stale:
            await vector_store.publish_revision(s, sid, old_revision, MODEL)
        assert stale.value.status_code == 409
        space_after = await s.get(EmbeddingSpace, sid)
        assert space_after is not None and space_after.active_revision_id == new_revision


async def test_permanent_key_error_is_recorded_published_and_not_retried(db, fake_embedder) -> None:
    good_a = unit(np.asarray([1.0, 0.0])).tolist()
    good_b = unit(np.asarray([0.0, 1.0])).tolist()
    fake_embedder["answers"].update({"dz:1": good_a, "dz:bad": RuntimeError("HTTP 410 Gone"), "dz:2": good_b})
    job = await _job(
        {
            "model": MODEL,
            "geometry_version": VERSION,
            "keys": ["dz:1", "dz:bad", "dz:2"],
            "batch_size": 64,
            "mode": "keys",
        }
    )
    await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active" and space.snapshot_digest is not None
        assert set(await vector_store.existing_keys(s, space.id, ["dz:1", "dz:bad", "dz:2"])) == {
            "dz:1",
            "dz:2",
        }
        failure = await s.get(EmbeddingFailure, (space.id, "dz:bad"))
        assert failure is not None and "410" in failure.error
        assert await embedding_jobs.enqueue_keys(s, ["dz:bad"], model=MODEL) is None
    calls = len(fake_embedder["calls"])
    await embedding_jobs.handle_embedding_backfill(job)
    assert len(fake_embedder["calls"]) == calls  # the permanent key is not retried forever
    async with session_scope() as s:
        active = (await s.execute(text("SELECT count(*) FROM embedding_revisions WHERE state = 'active'"))).scalar_one()
        assert active == 1


async def test_transient_error_is_retried_after_permanent_key_is_skipped(db, fake_embedder) -> None:
    good = unit(np.asarray([1.0, 0.0])).tolist()
    fake_embedder["answers"].update(
        {"dz:good": good, "dz:bad": RuntimeError("HTTP 404 not found"), "dz:later": RuntimeError("HTTP 503 busy")}
    )
    job = await _job(
        {
            "model": MODEL,
            "geometry_version": VERSION,
            "keys": ["dz:good", "dz:bad", "dz:later"],
            "batch_size": 64,
            "mode": "keys",
        }
    )
    with pytest.raises(RuntimeError, match="частичный сбой"):
        await embedding_jobs.handle_embedding_backfill(job)
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "pending"
        assert await s.get(EmbeddingFailure, (space.id, "dz:bad")) is not None
        assert await s.get(EmbeddingFailure, (space.id, "dz:later")) is None
    fake_embedder["answers"]["dz:later"] = unit(np.asarray([0.0, 1.0])).tolist()
    calls_before = len(fake_embedder["calls"])
    await embedding_jobs.handle_embedding_backfill(job)
    sent = [item["key"] for call in fake_embedder["calls"][calls_before:] for item in call["items"]]
    assert sent == ["dz:later"]
    async with session_scope() as s:
        space = await s.get(EmbeddingSpace, vector_store.space_id_for(MODEL, VERSION))
        assert space is not None and space.state == "active"
        assert set(await vector_store.existing_keys(s, space.id, ["dz:good", "dz:bad", "dz:later"])) == {
            "dz:good",
            "dz:later",
        }


async def test_near_mean_vector_returns_missing_instead_of_nan_validation_error(db) -> None:
    base = np.float32(1.0)
    up = np.nextafter(base, np.float32(2.0))
    down = np.nextafter(base, np.float32(0.0))
    # all vectors sit within a few float32 ulps of the mean: geometry normalises them, SQL is near the mean
    rows = {
        "dz:a": [float(base), 0.0, 0.0, 0.0],
        "dz:b": [float(up), 0.0, 0.0, 0.0],
        "dz:c": [float(down), 0.0, 0.0, 0.0],
    }
    await seed_space(rows)
    async with session_scope() as s:
        profile = await vector_store.profile_v2(s, {"dz:a": 2.0, "dz:c": 1.0}, [])
        sim = await vector_store.similarity_v2(s, ["dz:a", "dz:b", "dz:c", "dz:missing"], profile)
        vecs = await vector_store.vectors_v2(s, ["dz:a", "dz:b", "dz:c"], profile)
    # near-mean residuals are reported as missing, never NaN ValidationError
    assert set(sim.missing) == {"dz:a", "dz:b", "dz:c", "dz:missing"}
    assert sim.results == []
    assert all(np.isfinite(r.pos) and np.isfinite(r.neg) and np.isfinite(r.score) for r in sim.results)
    assert set(sim.diagnostics.zero_residual) >= {"dz:a", "dz:b", "dz:c"}
    assert vecs.vectors == {}
    assert set(vecs.missing) == {"dz:a", "dz:b", "dz:c"}


async def test_text_nearest_wrapper_uses_stateless_text_endpoint(db, monkeypatch) -> None:
    vectors = random_vectors(6, dim=8)
    await seed_space(vectors)

    async def fake_text_vector(self, text):
        assert text == "calm piano"
        return embedder.TextVector(model=MODEL, dim=8, vector=vectors["dz:1"].tolist())

    monkeypatch.setattr(embedder.EmbedderClient, "text_vector", fake_text_vector)
    got = await vector_store.text_nearest("calm piano", limit=2, model=MODEL)
    assert got[0][0] == "dz:1" and got[0][1] == pytest.approx(1.0, abs=1e-4)
    assert len(got) == 2

    async def wrong_model(self, text):
        return embedder.TextVector(model="other", dim=8, vector=vectors["dz:1"].tolist())

    monkeypatch.setattr(embedder.EmbedderClient, "text_vector", wrong_model)
    with pytest.raises(embedder.EmbedderDown, match="модель embedder"):
        await vector_store.text_nearest("calm piano", model=MODEL)


async def test_startup_backfill_production_trigger_queues_once(db, monkeypatch) -> None:
    monkeypatch.setenv("EMBEDDER_URL", "http://embedder.test")
    from app import config

    config.get_settings.cache_clear()
    job = await embedding_jobs.startup_backfill(model=MODEL)
    assert job is not None and (job.payload_json or {})["mode"] == "missing"
    assert job.priority < 0
    assert await embedding_jobs.startup_backfill(model=MODEL) is None  # dedup one scan per space
    monkeypatch.setenv("EMBEDDER_URL", "")
    config.get_settings.cache_clear()
    assert await embedding_jobs.startup_backfill(model=MODEL) is None
