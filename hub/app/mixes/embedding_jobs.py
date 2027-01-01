"""Hub queue of sound-vector backfill (`job kind embedding_backfill`).

The Hub owns the queue and the Postgres vector store; the embedder only computes a vector from audio/URL.
The handler batches keys (default 64), never holds a DB transaction during the slow HTTP compute, upserts each
successful batch in a short transaction and publishes `snapshot_digest` atomically only after all needed vectors
of the revision are written. A partial failure keeps the previous published revision active and leaves the
successful rows for the next idempotent attempt.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import numpy as np
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_scope
from app.jobs.queue import PRIORITY_IMPORT, PermanentError, enqueue, handler, notify
from app.mixes import embedder, geometry, vector_store
from app.models import Blob, Embedding, Job, Track, utcnow

log = logging.getLogger(__name__)

KIND = "embedding_backfill"
BATCH_KEYS = 64
PRIORITY_EMBEDDING = PRIORITY_IMPORT


async def _covered_keys(s: AsyncSession, space_id: str) -> set[str]:
    jobs = (await s.execute(select(Job).where(Job.kind == KIND, Job.status.in_(("queued", "running"))))).scalars()
    covered: set[str] = set()
    for job in jobs:
        payload = job.payload_json or {}
        if payload.get("space_id") == space_id:
            covered.update(str(k) for k in payload.get("keys") or [])
    return covered


async def enqueue_keys(
    s: AsyncSession,
    keys: Sequence[str],
    *,
    model: str | None = None,
    geometry_version: int | None = None,
    force: bool = False,
    batch_size: int = BATCH_KEYS,
) -> Job | None:
    """Queue a background backfill of missing keys (idempotent dedup by space/key while queued or running)."""
    wanted = list(dict.fromkeys(k for k in keys if k))
    if not wanted:
        return None
    if not await vector_store.store_available(s):
        return None
    model, version = vector_store.model_version(model, geometry_version)
    space = await vector_store.ensure_space(s, model, version)
    if not force:
        present = await vector_store.existing_keys(s, space.id, wanted)
        covered = await _covered_keys(s, space.id)
        wanted = [k for k in wanted if k not in present and k not in covered]
    else:
        covered = await _covered_keys(s, space.id)
        wanted = [k for k in wanted if k not in covered]
    if not wanted:
        return None
    return await enqueue(
        s,
        KIND,
        {
            "space_id": space.id,
            "model": model,
            "geometry_version": version,
            "keys": wanted,
            "batch_size": batch_size,
            "mode": "keys",
        },
        priority=PRIORITY_EMBEDDING,
    )


async def enqueue_keys_scope(
    keys: Sequence[str],
    *,
    model: str | None = None,
    geometry_version: int | None = None,
    force: bool = False,
) -> Job | None:
    try:
        async with session_scope() as s:
            job = await enqueue_keys(s, keys, model=model, geometry_version=geometry_version, force=force)
        if job is not None:
            notify()
        return job
    except Exception as exc:
        log.info("embedding_backfill enqueue skipped: %r", exc)
        return None


async def library_keys(s: AsyncSession) -> list[str]:
    rows = (
        await s.execute(
            select(Track.uid)
            .join(Blob, Blob.id == Track.blob_id)
            .where(Track.deleted_at.is_(None), Blob.status == "committed")
            .order_by(Track.uid)
        )
    ).scalars()
    return [f"lib:{uid}" for uid in rows]


async def library_missing_keys(s: AsyncSession, space_id: str, model: str, limit: int = BATCH_KEYS) -> list[str]:
    """Library keys with no vector, a changed blob or another model, deterministic order, at most `limit`."""
    cond = and_(
        Embedding.space_id == space_id,
        Embedding.key == func.concat("lib:", Track.uid),
    )
    rows = (
        await s.execute(
            select(Track.uid)
            .join(Blob, Blob.id == Track.blob_id)
            .outerjoin(Embedding, cond)
            .where(
                Track.deleted_at.is_(None),
                Blob.status == "committed",
                or_(
                    Embedding.key.is_(None),
                    Embedding.model != model,
                    Embedding.blob_sha256.is_distinct_from(Blob.sha256),
                ),
            )
            .order_by(Track.uid)
            .limit(limit)
        )
    ).scalars()
    return [f"lib:{uid}" for uid in rows]


async def enqueue_library_backfill(
    s: AsyncSession,
    *,
    model: str | None = None,
    geometry_version: int | None = None,
    batch_size: int = BATCH_KEYS,
) -> Job | None:
    """Queue the scan-missing backfill of the whole library (one queued/running scan per space)."""
    if not await vector_store.store_available(s):
        return None
    model, version = vector_store.model_version(model, geometry_version)
    space = await vector_store.ensure_space(s, model, version)
    pending = (
        await s.execute(select(Job).where(Job.kind == KIND, Job.status.in_(("queued", "running"))).order_by(Job.id))
    ).scalars()
    for job in pending:
        payload = job.payload_json or {}
        if payload.get("space_id") == space.id and payload.get("mode") == "missing":
            return None
    return await enqueue(
        s,
        KIND,
        {
            "space_id": space.id,
            "model": model,
            "geometry_version": version,
            "keys": [],
            "batch_size": batch_size,
            "mode": "missing",
        },
        priority=PRIORITY_EMBEDDING,
    )


async def enqueue_library_backfill_scope(
    *, model: str | None = None, geometry_version: int | None = None
) -> Job | None:
    try:
        async with session_scope() as s:
            job = await enqueue_library_backfill(s, model=model, geometry_version=geometry_version)
        if job is not None:
            notify()
        return job
    except Exception as exc:
        log.info("library embedding backfill enqueue skipped: %r", exc)
        return None


async def _blob_shas(s: AsyncSession, keys: Sequence[str]) -> dict[str, str | None]:
    uids = [k[4:] for k in keys if k.startswith("lib:")]
    out: dict[str, str | None] = {k: None for k in keys}
    if not uids:
        return out
    rows = (
        await s.execute(
            select(Track.uid, Blob.sha256)
            .join(Blob, Blob.id == Track.blob_id)
            .where(Track.uid.in_(uids), Track.deleted_at.is_(None), Blob.status == "committed")
        )
    ).all()
    for uid, sha in rows:
        out[f"lib:{uid}"] = str(sha) if sha else None
    return out


async def _resolve_sources(
    keys: Sequence[str],
) -> tuple[list[dict[str, str]], dict[str, str | None], dict[str, str]]:
    """Build `{key, url}` items and blob digests; HTTP presign/catalog calls happen outside any DB transaction."""
    lib_keys = [k for k in keys if k.startswith("lib:")]
    dz_keys = [k for k in keys if k.startswith("dz:")]
    errors: dict[str, str] = {}
    blob_shas: dict[str, str | None] = {k: None for k in keys}
    items: list[dict[str, str]] = []
    if lib_keys:
        async with session_scope() as s:
            shas = await _blob_shas(s, lib_keys)
        from app.storage import PresignUnavailable
        from app.storage import backend as storage_backend

        backend = storage_backend()
        fallback_base = vector_store.get_settings().hub_internal_url.rstrip("/")
        ttl = vector_store.get_settings().media_blob_ttl_s
        for key in lib_keys:
            sha = shas.get(key)
            if not sha:
                errors[key] = "файл трека не найден в хранилище"
                continue
            blob_shas[key] = sha
            try:
                url = await backend.presign_get(f"audio/{sha}", ttl)
            except PresignUnavailable:
                url = f"{fallback_base}/api/media/blob/{sha}"
            items.append({"key": key, "url": url})
    if dz_keys:
        from app.services import svc

        for key in dz_keys:
            ref_id = key.split(":", 1)[1] if ":" in key else ""
            if not ref_id or svc.deezer is None:
                errors[key] = "превью Deezer недоступно"
                continue
            try:
                url = await svc.deezer.preview_url(ref_id)
            except Exception:
                url = None
            if not url:
                errors[key] = "у трека нет превью Deezer"
                continue
            items.append({"key": key, "url": url})
    for key in keys:
        if not key.startswith(("lib:", "dz:")):
            errors[key] = "неизвестный формат ключа"
    return items, blob_shas, errors


def _valid_vector(values: Sequence[float]) -> bool:
    import math

    return bool(values) and all(math.isfinite(float(x)) for x in values)


async def _continuation(
    model: str,
    geometry_version: int,
    space_id: str,
    *,
    keys: Sequence[str] | None = None,
    mode: str = "keys",
    batch_size: int = BATCH_KEYS,
) -> None:
    async with session_scope() as s:
        await enqueue(
            s,
            KIND,
            {
                "space_id": space_id,
                "model": model,
                "geometry_version": geometry_version,
                "keys": list(keys or []),
                "batch_size": batch_size,
                "mode": mode,
            },
            priority=PRIORITY_EMBEDDING,
        )
    notify()


@handler(KIND)
async def handle_embedding_backfill(job: Job) -> None:
    payload = job.payload_json or {}
    model = str(payload.get("model") or vector_store.default_model())
    version = int(payload.get("geometry_version", vector_store.default_geometry_version()))
    batch_size = max(1, min(256, int(payload.get("batch_size") or BATCH_KEYS)))
    mode = str(payload.get("mode") or "keys")
    keys = [str(k) for k in payload.get("keys") or []]
    if not await vector_store.is_available():
        log.info("embedding_backfill: pgvector недоступен, задача пропущена")
        return
    if not embedder.configured():
        raise PermanentError("EMBEDDER_URL не настроен: вектор не вычислить")

    async with session_scope() as s:
        space = await vector_store.ensure_space(s, model, version)
        space_id = space.id

    rest: list[str] = []
    if mode == "missing" and not keys:
        async with session_scope() as s:
            batch = await library_missing_keys(s, space_id, model, batch_size)
        if not batch:
            await vector_store.publish_space_scope(space_id, model)
            return
    else:
        async with session_scope() as s:
            existing = await vector_store.existing_rows(s, space_id, keys)
            blob_shas = await _blob_shas(s, keys)
        work: list[str] = []
        for key in keys:
            row = existing.get(key)
            if row is not None and row.model == model:
                expected_sha = blob_shas.get(key)
                if key.startswith("lib:"):
                    if expected_sha is not None and row.blob_sha256 == expected_sha:
                        continue
                elif row.blob_sha256 is None:
                    continue
            work.append(key)
        batch, rest = work[:batch_size], work[batch_size:]
        if not batch:
            if rest:
                await _continuation(model, version, space_id, keys=rest, mode="keys", batch_size=batch_size)
            else:
                await vector_store.publish_space_scope(space_id, model)
            return

    items, blob_map, source_errors = await _resolve_sources(batch)
    if not items:
        raise RuntimeError(f"embedding_backfill: нет источников для {sorted(source_errors)[:5]}")
    # Slow HTTP/GPU compute: outside any DB session/transaction.
    async with embedder.EmbedderClient() as client:
        result = await client.compute(items)
    if result.model and result.model != model:
        raise PermanentError(f"модель embedder {result.model!r} не совпадает с пространством {model!r}")

    rows: list[dict[str, Any]] = []
    errors: dict[str, str] = dict(source_errors)
    errors.update({r.key: r.error for r in result.rejected})
    for item in items:
        key = item["key"]
        computed = result.results.get(key)
        if computed is None:
            errors.setdefault(key, "вектор не получен")
            continue
        values = computed.vector
        if not _valid_vector(values) or (result.dim > 0 and len(values) != result.dim):
            errors[key] = "некорректный вектор"
            continue
        rows.append(
            {
                "key": key,
                "vector": list(values),
                "model": model,
                "blob_sha256": blob_map.get(key),
                "track_uid": key[4:] if key.startswith("lib:") else None,
            }
        )
    if rows:
        async with session_scope() as s:
            await vector_store.upsert_embeddings(s, space_id, rows, updated_at=utcnow())
    if errors:
        # Commit successful rows above, publish nothing: the queue retries with backoff (idempotent resume).
        raise RuntimeError(f"embedding_backfill: частичный сбой {dict(sorted(errors.items())[:5])}"[:500])

    if rest:
        await _continuation(model, version, space_id, keys=rest, mode="keys", batch_size=batch_size)
        return
    if mode == "missing":
        async with session_scope() as s:
            more = await library_missing_keys(s, space_id, model, batch_size)
        if more:
            await _continuation(model, version, space_id, mode="missing", batch_size=batch_size)
            return
    await vector_store.publish_space_scope(space_id, model)


async def shadow_sound(
    *,
    candidates: Sequence[str],
    baseline: dict[str, float],
    positives: dict[str, float],
    negatives: Sequence[str],
    include_vectors: bool = False,
    model: str | None = None,
    geometry_version: int | None = None,
) -> embedder.ShadowSound:
    """Read-only v1/v2 shadow scores from one snapshot of the Postgres vector space."""
    async with session_scope() as s:
        space = await vector_store.load_space(s, model, geometry_version)
    raw = space.raw
    weights: dict[str, float] = {}
    for key, weight in baseline.items():
        weights[key] = weights.get(key, 0.0) + float(weight)
    base = {k: (raw[k], w) for k, w in weights.items() if k in raw and w != 0}
    positive_raw = [(v, w) for v, w in base.values() if w > 0]
    negative_raw = [(v, -w) for v, w in base.values() if w < 0]

    def center(group: list[tuple[Any, float]]) -> Any:
        if not group:
            return None
        return geometry.unit(
            sum(
                (np.asarray(v, dtype=np.float64) * w for v, w in group),
                np.zeros_like(np.asarray(group[0][0], dtype=np.float64)),
            )
        )

    pos_center, neg_center = center(positive_raw), center(negative_raw)
    cands = list(dict.fromkeys(candidates))
    valid_raw = {k: raw[k] for k in cands if k in raw}
    v1: dict[str, float] = {}
    if baseline:
        for k, v in valid_raw.items():
            pos = float(np.asarray(v, dtype=np.float64) @ pos_center) if pos_center is not None else 0.0
            neg = float(np.asarray(v, dtype=np.float64) @ neg_center) if neg_center is not None else 0.0
            v1[k] = pos - 0.5 * neg
    positive: dict[str, float] = {}
    for key, weight in positives.items():
        positive[key] = positive.get(key, 0.0) + float(weight)
    found = geometry.facets(space.vectors, positive)
    centered = {k: space.vectors[k] for k in cands if k in space.vectors}
    neg_vectors = {k: space.vectors[k] for k in dict.fromkeys(negatives) if k in space.vectors}
    v2_rows = geometry.similarity(centered, [f.center for f in found], neg_vectors)
    v2 = {str(r["key"]): float(r["score"]) for r in v2_rows}
    dim = space.dim or 0
    include = include_vectors and dim * len(cands) <= 512000
    return embedder.ShadowSound(
        model=space.model,
        space_id=space.space_id,
        dim=space.dim,
        v1=v1,
        v2=v2,
        missing_v1=[k for k in cands if k not in v1],
        missing_v2=[k for k in cands if k not in v2],
        missing_baseline=[k for k in weights if k not in raw],
        missing_positive=[k for k in positive if k not in space.vectors],
        missing_negative=[k for k in dict.fromkeys(negatives) if k not in space.vectors],
        raw_vectors={k: np.asarray(v, dtype=np.float64).tolist() for k, v in valid_raw.items()} if include else None,
        centered_vectors={k: v.tolist() for k, v in centered.items()} if include else None,
    )
