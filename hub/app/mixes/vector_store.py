"""Postgres/pgvector store of sound vectors (owned by the recommendations domain).

Tables `embedding_spaces` and `embeddings` exist only when the optional `vector` extension is available; every
function that touches them checks availability first and degrades without raising on a missing extension/table.
The store is the single owner of vector writes, space revisions and exact SQL similarity.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import session_scope
from app.mixes import embedder, geometry
from app.models import Embedding, EmbeddingSpace, utcnow

log = logging.getLogger(__name__)


class VectorStoreUnavailable(embedder.EmbedderDown):
    """The `vector` extension or the embedding tables are absent/unavailable: sound degrades to `sim: null`."""

    reason = "pgvector_unavailable"


class SpaceUnavailable(embedder.EmbedderDown):
    """No published (active) sound-vector space yet."""

    reason = "stale_space"


def default_model() -> str:
    return get_settings().embedder_model.strip() or "OpenMuQ/MuQ-MuLan-large"


def default_geometry_version() -> int:
    return int(get_settings().cfg.mixes.geometry_version)


def space_id_for(model: str, geometry_version: int) -> str:
    """Immutable identity of a space: the same model + geometry version always give the same id."""
    return hashlib.sha256(f"{model}\0{geometry_version}".encode()).hexdigest()[:32]


def model_version(model: str | None, geometry_version: int | None) -> tuple[str, int]:
    return (model or default_model(), default_geometry_version() if geometry_version is None else int(geometry_version))


def vector_literal(values: Sequence[float] | np.ndarray) -> str:
    arr = np.asarray(values, dtype=np.float32)
    if arr.ndim != 1 or not len(arr) or not np.isfinite(arr).all():
        raise ValueError("invalid vector")
    return "[" + ",".join(repr(float(x)) for x in arr) + "]"


def parse_vector(value: str) -> list[float]:
    return [float(x) for x in value.strip().strip("[]").split(",") if x.strip()]


async def store_available(s: AsyncSession) -> bool:
    """Whether the vector schema can be used (extension installed and both tables present)."""
    try:
        row = (
            await s.execute(
                text(
                    "SELECT to_regclass('public.embedding_spaces') IS NOT NULL "
                    "AND to_regclass('public.embeddings') IS NOT NULL "
                    "AND EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector')"
                )
            )
        ).scalar_one()
        return bool(row)
    except Exception:
        return False


async def is_available() -> bool:
    try:
        async with session_scope() as s:
            return await store_available(s)
    except Exception:
        return False


async def get_space(s: AsyncSession, model: str, geometry_version: int) -> EmbeddingSpace | None:
    return (
        await s.execute(
            select(EmbeddingSpace).where(
                EmbeddingSpace.model == model, EmbeddingSpace.geometry_version == geometry_version
            )
        )
    ).scalar_one_or_none()


async def ensure_space(s: AsyncSession, model: str, geometry_version: int) -> EmbeddingSpace:
    """Get or create the space row in the caller's short transaction. A new space starts pending."""
    sid = space_id_for(model, geometry_version)
    await s.execute(
        pg_insert(EmbeddingSpace)
        .values(
            id=sid,
            model=model,
            geometry_version=geometry_version,
            snapshot_digest=None,
            state="pending",
            created_at=utcnow(),
        )
        .on_conflict_do_nothing(index_elements=["model", "geometry_version"])
    )
    row = await get_space(s, model, geometry_version)
    assert row is not None
    return row


async def active_space(s: AsyncSession, model: str, geometry_version: int) -> EmbeddingSpace | None:
    return (
        await s.execute(
            select(EmbeddingSpace).where(
                EmbeddingSpace.model == model,
                EmbeddingSpace.geometry_version == geometry_version,
                EmbeddingSpace.state == "active",
                EmbeddingSpace.snapshot_digest.is_not(None),
            )
        )
    ).scalar_one_or_none()


async def _active_for(s: AsyncSession, model: str | None, geometry_version: int | None) -> EmbeddingSpace:
    model, geometry_version = model_version(model, geometry_version)
    if not await store_available(s):
        raise VectorStoreUnavailable("pgvector недоступен")
    space = await active_space(s, model, geometry_version)
    if space is None:
        raise SpaceUnavailable("звуковое пространство ещё не опубликовано")
    return space


async def existing_rows(s: AsyncSession, space_id: str, keys: Sequence[str]) -> dict[str, Embedding]:
    if not keys:
        return {}
    rows = (
        await s.execute(
            select(Embedding).where(Embedding.space_id == space_id, Embedding.key.in_(list(dict.fromkeys(keys))))
        )
    ).scalars()
    return {r.key: r for r in rows}


def _track_uid_of(key: str) -> str | None:
    return key[4:] if key.startswith("lib:") else None


async def upsert_embedding(
    s: AsyncSession,
    space_id: str,
    key: str,
    vector: Sequence[float],
    *,
    model: str,
    blob_sha256: str | None = None,
    track_uid: str | None = None,
    updated_at: datetime | None = None,
) -> None:
    await upsert_embeddings(
        s,
        space_id,
        [
            {
                "key": key,
                "vector": list(vector),
                "model": model,
                "blob_sha256": blob_sha256,
                "track_uid": track_uid if track_uid is not None else _track_uid_of(key),
            }
        ],
        updated_at=updated_at,
    )


async def upsert_embeddings(
    s: AsyncSession,
    space_id: str,
    rows: Sequence[dict[str, Any]],
    *,
    updated_at: datetime | None = None,
) -> None:
    """Idempotent upsert of a batch: one row per `(space_id, key)`, never a new space or a duplicate row."""
    if not rows:
        return
    now = updated_at or utcnow()
    values = [
        {
            "space_id": space_id,
            "key": r["key"],
            "track_uid": r.get("track_uid") if r.get("track_uid") is not None else _track_uid_of(r["key"]),
            "blob_sha256": r.get("blob_sha256"),
            "model": r["model"],
            "vector": list(r["vector"]),
            "updated_at": now,
        }
        for r in rows
    ]
    stmt = pg_insert(Embedding).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["space_id", "key"],
        set_={
            "track_uid": stmt.excluded.track_uid,
            "blob_sha256": stmt.excluded.blob_sha256,
            "model": stmt.excluded.model,
            "vector": stmt.excluded.vector,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await s.execute(stmt)


async def rows_for_space(s: AsyncSession, space_id: str) -> list[tuple[str, list[float]]]:
    rows = (
        await s.execute(
            text("SELECT key, vector::text FROM embeddings WHERE space_id = :sid ORDER BY key"), {"sid": space_id}
        )
    ).all()
    return [(str(k), parse_vector(str(v))) for k, v in rows]


def snapshot_digest(model: str, rows: Sequence[tuple[str, Sequence[float]]]) -> str:
    """Deterministic sha256 over sorted key lengths/keys and float32 vector payload lengths/bytes."""
    digest = hashlib.sha256()
    digest.update(b"homemusic-embedding-snapshot-v1\0")
    digest.update(model.encode())
    for key, values in sorted(rows, key=lambda r: r[0]):
        kb = key.encode()
        vb = np.asarray(values, dtype=np.float32).tobytes()
        digest.update(len(kb).to_bytes(4, "big"))
        digest.update(kb)
        digest.update(len(vb).to_bytes(4, "big"))
        digest.update(vb)
    return digest.hexdigest()


async def publish_space(s: AsyncSession, space_id: str, model: str) -> str:
    """Atomically publish the revision: the digest and state='active' update in one short transaction."""
    rows = await rows_for_space(s, space_id)
    digest = snapshot_digest(model, rows)
    await s.execute(
        update(EmbeddingSpace).where(EmbeddingSpace.id == space_id).values(snapshot_digest=digest, state="active")
    )
    return digest


async def publish_space_scope(space_id: str, model: str) -> str:
    async with session_scope() as s:
        return await publish_space(s, space_id, model)


async def existing_keys(s: AsyncSession, space_id: str, keys: Sequence[str]) -> set[str]:
    if not keys:
        return set()
    rows = (
        await s.execute(
            text("SELECT key FROM embeddings WHERE space_id = :sid AND key = ANY(:keys)"),
            {"sid": space_id, "keys": list(dict.fromkeys(keys))},
        )
    ).all()
    return {str(r[0]) for r in rows}


async def load_space(
    s: AsyncSession,
    model: str | None = None,
    geometry_version: int | None = None,
    *,
    space_id: str | None = None,
) -> geometry.Space:
    """Load the active published space as centered geometry; raises VectorStoreUnavailable/SpaceUnavailable."""
    space = await _active_for(s, model, geometry_version)
    if space_id is not None and space.id != space_id:
        raise embedder.EmbedderSpaceExpired("space changed; rebuild the profile")
    rows = await rows_for_space(s, space.id)
    result = geometry.build_space(space.model, space.id, rows)
    if not result.vectors:
        raise SpaceUnavailable("звуковое пространство пусто")
    return result


def _diagnostics(space: geometry.Space, wanted: Sequence[str]) -> embedder.GeometryDiagnostics:
    return embedder.GeometryDiagnostics(
        available=len(space.vectors),
        zero_residual=[k for k in wanted if k in space.zero],
        invalid=[k for k in wanted if k in space.invalid],
    )


async def profile_v2(
    s: AsyncSession,
    positives: dict[str, float],
    negatives: Sequence[str],
    *,
    model: str | None = None,
    geometry_version: int | None = None,
) -> embedder.GeometryProfile:
    """Facets and diagnostics of a weighted positive profile on the current published space."""
    space = await load_space(s, model, geometry_version)
    weights: dict[str, float] = {}
    for key, weight in positives.items():
        weights[key] = weights.get(key, 0.0) + float(weight)
    wanted = list(dict.fromkeys([*weights, *negatives]))
    found = geometry.facets(space.vectors, weights)
    return embedder.GeometryProfile(
        model=space.model,
        space_id=space.space_id,
        dim=space.dim,
        facets=[embedder.TasteFacet(id=f.id, weight=f.weight, members=f.members, center=f.center) for f in found],
        negatives=list(dict.fromkeys(k for k in negatives if k in space.vectors)),
        missing=[k for k in wanted if k not in space.vectors],
        diagnostics=_diagnostics(space, wanted),
    )


async def similarity_v1(
    s: AsyncSession,
    candidates: Sequence[str],
    profile: dict[str, float],
    *,
    model: str | None = None,
    geometry_version: int | None = None,
) -> embedder.Similarity:
    """Exact v1 similarity in SQL: `pos − 0.5·neg` against weighted centers on the active space."""
    space = await _active_for(s, model, geometry_version)
    candidates = list(dict.fromkeys(candidates))
    weights: dict[str, float] = {}
    for key, weight in profile.items():
        weights[key] = weights.get(key, 0.0) + float(weight)
    wanted = list(dict.fromkeys([*candidates, *weights]))
    present = await existing_keys(s, space.id, wanted)
    missing = {k for k in wanted if k not in present}
    profile_keys = [k for k in weights if k in present]
    vectors = await raw_vectors(s, space.id, profile_keys)
    pos: np.ndarray | None = None
    neg: np.ndarray | None = None
    for key, weight in weights.items():
        if key not in vectors or weight == 0:
            continue
        v = vectors[key].astype(np.float64)
        if weight > 0:
            pos = v * weight if pos is None else pos + v * weight
        else:
            neg = v * (-weight) if neg is None else neg + v * (-weight)
    cp = geometry.unit(pos) if pos is not None else None
    cn = geometry.unit(neg) if neg is not None else None
    scores: dict[str, float] = {}
    if candidates and present & set(candidates):
        pos_expr = "-(vector <#> CAST(:cp AS vector))" if cp is not None else "0.0::double precision"
        neg_expr = "-(vector <#> CAST(:cn AS vector))" if cn is not None else "0.0::double precision"
        params: dict[str, Any] = {"sid": space.id, "keys": candidates}
        if cp is not None:
            params["cp"] = vector_literal(cp)
        if cn is not None:
            params["cn"] = vector_literal(cn)
        rows = (
            await s.execute(
                text(
                    f"SELECT key, ({pos_expr}) AS pos, ({neg_expr}) AS neg FROM embeddings "
                    "WHERE space_id = :sid AND key = ANY(:keys)"
                ),
                params,
            )
        ).all()
        scores = {str(k): float(p) - 0.5 * float(n) for k, p, n in rows}
    return embedder.Similarity(scores=scores, missing=missing)


async def raw_vectors(s: AsyncSession, space_id: str, keys: Sequence[str]) -> dict[str, np.ndarray]:
    """Raw vectors (float64 numpy) of existing keys; one SQL exact select by key list."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    rows = (
        await s.execute(
            text("SELECT key, vector::text FROM embeddings WHERE space_id = :sid AND key = ANY(:keys)"),
            {"sid": space_id, "keys": wanted},
        )
    ).all()
    return {str(k): np.asarray(parse_vector(str(v)), dtype=np.float64) for k, v in rows}


async def vectors_v1(
    s: AsyncSession,
    keys: Sequence[str],
    *,
    model: str | None = None,
    geometry_version: int | None = None,
) -> dict[str, list[float]]:
    space = await _active_for(s, model, geometry_version)
    got = await raw_vectors(s, space.id, keys)
    return {k: v.astype(np.float32).tolist() for k, v in got.items()}


async def similarity_v2(
    s: AsyncSession,
    candidates: Sequence[str],
    profile: embedder.GeometryProfile,
    *,
    space: geometry.Space | None = None,
) -> embedder.GeometrySimilarity:
    """Exact v2 similarity in SQL on centered residuals against the profile's facet centers and negatives."""
    active = space or await load_space(s, profile.model, space_id=profile.space_id)
    if active.space_id != profile.space_id:
        raise embedder.EmbedderSpaceExpired("space changed; rebuild the profile")
    candidates_unique = list(dict.fromkeys(candidates))
    negatives_unique = list(dict.fromkeys(profile.negatives))
    wanted = list(dict.fromkeys([*candidates_unique, *negatives_unique]))
    missing = [k for k in wanted if k not in active.vectors]
    valid_candidates = [k for k in candidates_unique if k in active.vectors]
    valid_negatives = sorted({k for k in negatives_unique if k in active.vectors})
    centers: list[str] = []
    for facet in profile.facets:
        c = geometry.unit(np.asarray(facet.center, dtype=np.float64))
        if c is None:
            raise embedder.EmbedderDown("facet center must be nonzero")
        centers.append(vector_literal(c))
    scores: dict[str, tuple[float, float]] = {}
    if valid_candidates and active.mean is not None:
        mean_lit = vector_literal(active.mean)
        params: dict[str, Any] = {
            "sid": active.space_id,
            "mean": mean_lit,
            "keys": valid_candidates,
        }
        if centers:
            terms = []
            for i, lit in enumerate(centers):
                params[f"f{i}"] = lit
                terms.append(f"(1 - (c.vec <=> CAST(:f{i} AS vector)))")
            pos_expr = "GREATEST(" + ", ".join(terms) + ")"
        else:
            pos_expr = "0.0::double precision"
        if valid_negatives:
            params["neg_keys"] = valid_negatives
            neg_expr = (
                "GREATEST(0.0::double precision, COALESCE((SELECT MAX(1 - (c.vec <=> "
                "l2_normalize(e.vector - CAST(:mean AS vector)))) FROM embeddings e "
                "WHERE e.space_id = :sid AND e.key = ANY(:neg_keys)), 0.0::double precision))"
            )
        else:
            neg_expr = "0.0::double precision"
        rows = (
            await s.execute(
                text(
                    "SELECT c.key, (" + pos_expr + ") AS pos, (" + neg_expr + ") AS neg FROM ("
                    "SELECT key, l2_normalize(vector - CAST(:mean AS vector)) AS vec FROM embeddings "
                    "WHERE space_id = :sid AND key = ANY(:keys)) c"
                ),
                params,
            )
        ).all()
        scores = {str(k): (float(p), float(n)) for k, p, n in rows}
    results = [
        embedder.GeometryScore(
            key=k,
            pos=scores.get(k, (0.0, 0.0))[0],
            neg=scores.get(k, (0.0, 0.0))[1],
            score=scores.get(k, (0.0, 0.0))[0] - 0.5 * scores.get(k, (0.0, 0.0))[1],
        )
        for k in valid_candidates
        if k in scores
    ]
    return embedder.GeometrySimilarity(
        model=active.model,
        space_id=active.space_id,
        dim=active.dim,
        results=results,
        missing=missing,
        diagnostics=_diagnostics(active, wanted),
    )


async def vectors_v2(
    s: AsyncSession, keys: Sequence[str], space_meta: embedder.GeometrySpace
) -> embedder.CenteredVectors:
    active = await load_space(s, space_meta.model, space_id=space_meta.space_id)
    if active.space_id != space_meta.space_id or active.dim != space_meta.dim:
        raise embedder.EmbedderSpaceExpired("space changed; rebuild the profile")
    wanted = list(dict.fromkeys(keys))
    valid = [k for k in wanted if k in active.vectors]
    vectors: dict[str, list[float]] = {}
    if valid and active.mean is not None:
        rows = (
            await s.execute(
                text(
                    "SELECT key, l2_normalize(vector - CAST(:mean AS vector))::text FROM embeddings "
                    "WHERE space_id = :sid AND key = ANY(:keys)"
                ),
                {"sid": active.space_id, "mean": vector_literal(active.mean), "keys": valid},
            )
        ).all()
        vectors = {str(k): parse_vector(str(v)) for k, v in rows}
    return embedder.CenteredVectors(
        model=active.model,
        space_id=active.space_id,
        dim=active.dim,
        vectors=vectors,
        missing=[k for k in wanted if k not in active.vectors],
        diagnostics=_diagnostics(active, wanted),
    )


async def project_v2(
    s: AsyncSession,
    keys: Sequence[str],
    profile: embedder.GeometryProfile,
    *,
    basis: str = "global",
    fit_keys: Sequence[str] | None = None,
) -> embedder.GeometryProjection:
    active = await load_space(s, profile.model, space_id=profile.space_id)
    if active.space_id != profile.space_id or active.dim != profile.dim:
        raise embedder.EmbedderSpaceExpired("space changed; rebuild the profile")
    wanted = list(dict.fromkeys(keys))
    fit = list(dict.fromkeys(fit_keys or []))
    if basis == "keys":
        axes = geometry.fit_axes({k: active.vectors[k] for k in fit if k in active.vectors})
    else:
        axes = geometry.fit_axes(active.vectors)
    found = {k: active.vectors[k] for k in wanted if k in active.vectors}
    centers = {f.id: np.asarray(f.center, dtype=np.float64) for f in profile.facets}
    return embedder.GeometryProjection(
        model=active.model,
        space_id=active.space_id,
        dim=active.dim,
        basis=basis,
        explained=list(axes.explained),
        points=geometry.project(axes, found),
        facets=geometry.project(axes, centers),
        facet_cos=geometry.facet_cosines(found, [f.center for f in profile.facets]),
        missing=[k for k in wanted if k not in active.vectors],
        diagnostics=_diagnostics(active, wanted),
    )


async def embedding_status(
    s: AsyncSession,
    key: str,
    *,
    model: str | None = None,
    geometry_version: int | None = None,
) -> dict[str, Any]:
    """Transitional read-only `/embed/{key}` equivalent: whether a key has a vector in the space."""
    if not await store_available(s):
        return {"key": key, "status": "unknown", "has_vector": False, "model": None, "updated_at": None}
    model, version = model_version(model, geometry_version)
    space = await get_space(s, model, version)
    if space is None:
        return {"key": key, "status": "unknown", "has_vector": False, "model": None, "updated_at": None}
    row = await s.get(Embedding, (space.id, key))
    if row is None:
        return {"key": key, "status": "unknown", "has_vector": False, "model": None, "updated_at": None}
    return {
        "key": key,
        "status": "done",
        "has_vector": True,
        "model": row.model,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


async def nearest_text_vector(
    s: AsyncSession,
    query: Sequence[float],
    *,
    limit: int = 20,
    prefix: str | None = None,
    keys: Sequence[str] | None = None,
    model: str | None = None,
    geometry_version: int | None = None,
) -> list[tuple[str, float]]:
    """Exact whole-space nearest keys for a text vector (the Hub-side `/text` path; HNSW stays conditional)."""
    space = await _active_for(s, model, geometry_version)
    params: dict[str, Any] = {"sid": space.id, "q": vector_literal(query), "limit": int(limit)}
    clauses = ["space_id = :sid"]
    if prefix:
        clauses.append("key LIKE :prefix")
        params["prefix"] = prefix.replace("%", "\\%").replace("_", "\\_") + "%"
    if keys is not None:
        clauses.append("key = ANY(:keys)")
        params["keys"] = list(dict.fromkeys(keys))
    rows = (
        await s.execute(
            text(
                "SELECT key, 1 - (vector <=> CAST(:q AS vector)) AS sim FROM embeddings "
                f"WHERE {' AND '.join(clauses)} ORDER BY vector <=> CAST(:q AS vector) LIMIT :limit"
            ),
            params,
        )
    ).all()
    return [(str(k), float(sim)) for k, sim in rows]
