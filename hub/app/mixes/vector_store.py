"""Postgres/pgvector store of sound vectors (owned by the recommendations domain).

Tables `embedding_spaces`, `embedding_revisions`, `embeddings` and `embedding_failures` exist only when the optional
`vector` extension is available; every function that touches them checks availability first and degrades without
raising on a missing extension/table. The store is the single owner of vector writes, space revisions and exact SQL
similarity.

Writes go to a pending revision copied from the active one; consumers read only the active published revision, so a
partial failure never exposes partial data. Publication switches the active revision and `snapshot_digest` in one
short transaction; consumers pinned to an old snapshot get `EmbedderSpaceExpired` (HTTP 409 `stale_space`).
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Sequence
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import session_scope
from app.mixes import embedder, geometry
from app.models import Blob, Embedding, EmbeddingFailure, EmbeddingRevision, EmbeddingSpace, Track, utcnow

log = logging.getLogger(__name__)

MIN_RESIDUAL_NORM = 1e-6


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
    """Whether the vector schema can be used (extension installed and all tables present)."""
    try:
        row = (
            await s.execute(
                text(
                    "SELECT to_regclass('public.embedding_spaces') IS NOT NULL "
                    "AND to_regclass('public.embedding_revisions') IS NOT NULL "
                    "AND to_regclass('public.embeddings') IS NOT NULL "
                    "AND to_regclass('public.embedding_failures') IS NOT NULL "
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
    now = utcnow()
    await s.execute(
        pg_insert(EmbeddingSpace)
        .values(
            id=sid,
            model=model,
            geometry_version=geometry_version,
            active_revision_id=None,
            snapshot_digest=None,
            state="pending",
            created_at=now,
            updated_at=now,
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
                EmbeddingSpace.active_revision_id.is_not(None),
                EmbeddingSpace.snapshot_digest.is_not(None),
            )
        )
    ).scalar_one_or_none()


async def _active_for(s: AsyncSession, model: str | None, geometry_version: int | None) -> EmbeddingSpace:
    model, geometry_version = model_version(model, geometry_version)
    if not await store_available(s):
        raise VectorStoreUnavailable("pgvector недоступен")
    space = await active_space(s, model, geometry_version)
    if space is None or space.active_revision_id is None:
        raise SpaceUnavailable("звуковое пространство ещё не опубликовано")
    return space


async def _lock_space(s: AsyncSession, space_id: str) -> EmbeddingSpace:
    row = (
        await s.execute(select(EmbeddingSpace).where(EmbeddingSpace.id == space_id).with_for_update())
    ).scalar_one_or_none()
    if row is None:
        raise SpaceUnavailable("звуковое пространство не найдено")
    return row


async def get_pending_revision(s: AsyncSession, space_id: str) -> EmbeddingRevision | None:
    return (
        await s.execute(
            select(EmbeddingRevision)
            .where(EmbeddingRevision.space_id == space_id, EmbeddingRevision.state == "pending")
            .order_by(EmbeddingRevision.created_at.desc(), EmbeddingRevision.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def ensure_pending_revision(s: AsyncSession, space_id: str) -> EmbeddingRevision:
    """Get the space's pending revision or create one as a copy-on-write of the active revision."""
    space = await _lock_space(s, space_id)
    pending = await get_pending_revision(s, space_id)
    if pending is not None:
        return pending
    now = utcnow()
    revision = EmbeddingRevision(
        id=secrets.token_hex(16),
        space_id=space_id,
        state="pending",
        snapshot_digest=None,
        created_at=now,
        published_at=None,
    )
    s.add(revision)
    await s.flush()
    if space.active_revision_id is not None:
        await s.execute(
            text(
                "INSERT INTO embeddings (revision_id, key, track_uid, blob_sha256, model, vector, updated_at) "
                "SELECT :new_rev, key, track_uid, blob_sha256, model, vector, updated_at FROM embeddings "
                "WHERE revision_id = :old_rev"
            ),
            {"new_rev": revision.id, "old_rev": space.active_revision_id},
        )
    return revision


async def existing_rows(s: AsyncSession, revision_id: str, keys: Sequence[str]) -> dict[str, Embedding]:
    if not keys:
        return {}
    rows = (
        await s.execute(
            select(Embedding).where(Embedding.revision_id == revision_id, Embedding.key.in_(list(dict.fromkeys(keys))))
        )
    ).scalars()
    return {r.key: r for r in rows}


def _track_uid_of(key: str) -> str | None:
    return key[4:] if key.startswith("lib:") else None


async def upsert_embedding(
    s: AsyncSession,
    revision_id: str,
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
        revision_id,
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
    revision_id: str,
    rows: Sequence[dict[str, Any]],
    *,
    updated_at: datetime | None = None,
) -> None:
    """Idempotent upsert of a batch into a pending revision: one row per `(revision_id, key)`."""
    if not rows:
        return
    revision = (
        await s.execute(select(EmbeddingRevision).where(EmbeddingRevision.id == revision_id).with_for_update())
    ).scalar_one_or_none()
    if revision is None:
        raise SpaceUnavailable("ревизия звукового пространства не найдена")
    if revision.state != "pending":
        raise embedder.EmbedderSpaceExpired(
            "ревизия уже опубликована или устарела", space_id=revision.space_id, model=rows[0]["model"]
        )
    now = updated_at or utcnow()
    values = [
        {
            "revision_id": revision_id,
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
        index_elements=["revision_id", "key"],
        set_={
            "track_uid": stmt.excluded.track_uid,
            "blob_sha256": stmt.excluded.blob_sha256,
            "model": stmt.excluded.model,
            "vector": stmt.excluded.vector,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await s.execute(stmt)


async def append_embeddings(
    s: AsyncSession,
    space_id: str,
    rows: Sequence[dict[str, Any]],
    *,
    updated_at: datetime | None = None,
) -> str:
    """Write rows to the space's pending revision (creating it from the active one when absent); return its id."""
    revision = await ensure_pending_revision(s, space_id)
    await upsert_embeddings(s, revision.id, rows, updated_at=updated_at)
    return revision.id


async def rows_for_revision(s: AsyncSession, revision_id: str) -> list[tuple[str, list[float]]]:
    rows = (
        await s.execute(
            text("SELECT key, vector::text FROM embeddings WHERE revision_id = :rev ORDER BY key"),
            {"rev": revision_id},
        )
    ).all()
    return [(str(k), parse_vector(str(v))) for k, v in rows]


async def rows_for_space(s: AsyncSession, space_id: str) -> list[tuple[str, list[float]]]:
    """Rows of the active published revision of a space (empty when the space is not active)."""
    space = await s.get(EmbeddingSpace, space_id)
    if space is None or space.active_revision_id is None:
        return []
    return await rows_for_revision(s, space.active_revision_id)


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


async def _publish_locked(s: AsyncSession, space: EmbeddingSpace, revision_id: str, model: str) -> str:
    revision = (
        await s.execute(select(EmbeddingRevision).where(EmbeddingRevision.id == revision_id).with_for_update())
    ).scalar_one_or_none()
    if revision is None or revision.space_id != space.id:
        raise embedder.EmbedderSpaceExpired("ревизия не найдена", space_id=space.id, model=model)
    if revision.state == "active":
        if revision.snapshot_digest is None:
            raise SpaceUnavailable("активная ревизия без snapshot_digest")
        if space.active_revision_id != revision.id:
            raise embedder.EmbedderSpaceExpired(
                "ревизия устарела", space_id=space.id, model=model, snapshot_digest=space.snapshot_digest
            )
        return revision.snapshot_digest
    if revision.state != "pending":
        raise embedder.EmbedderSpaceExpired(
            "ревизия устарела", space_id=space.id, model=model, snapshot_digest=space.snapshot_digest
        )
    rows = await rows_for_revision(s, revision.id)
    digest = snapshot_digest(model, rows)
    now = utcnow()
    if space.active_revision_id is not None and space.active_revision_id != revision.id:
        await s.execute(
            text("UPDATE embedding_revisions SET state = 'superseded' WHERE id = :old AND state = 'active'"),
            {"old": space.active_revision_id},
        )
    revision.state = "active"
    revision.snapshot_digest = digest
    revision.published_at = now
    space.active_revision_id = revision.id
    space.snapshot_digest = digest
    space.state = "active"
    space.updated_at = now
    await s.flush()
    return digest


async def publish_revision(s: AsyncSession, space_id: str, revision_id: str, model: str) -> str:
    """Atomically publish one pending revision: switch active revision/digest and supersede the old one."""
    space = await _lock_space(s, space_id)
    return await _publish_locked(s, space, revision_id, model)


async def publish_space(s: AsyncSession, space_id: str, model: str, *, revision_id: str | None = None) -> str:
    """Publish the pending revision (explicit or the space's pending one); return the active snapshot digest."""
    space = await _lock_space(s, space_id)
    if revision_id is None:
        pending = await get_pending_revision(s, space_id)
        if pending is not None:
            revision_id = pending.id
        elif space.active_revision_id is not None and space.snapshot_digest is not None:
            return space.snapshot_digest
        else:
            revision = await ensure_pending_revision(s, space_id)
            revision_id = revision.id
    return await _publish_locked(s, space, revision_id, model)


async def publish_space_scope(space_id: str, model: str, *, revision_id: str | None = None) -> str:
    async with session_scope() as s:
        return await publish_space(s, space_id, model, revision_id=revision_id)


async def existing_keys(s: AsyncSession, space_id: str, keys: Sequence[str]) -> set[str]:
    """Published keys of the active revision (pending writes are invisible to consumers)."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return set()
    space = await s.get(EmbeddingSpace, space_id)
    if space is None or space.active_revision_id is None:
        return set()
    rows = (
        await s.execute(
            text("SELECT key FROM embeddings WHERE revision_id = :rev AND key = ANY(:keys)"),
            {"rev": space.active_revision_id, "keys": wanted},
        )
    ).all()
    return {str(r[0]) for r in rows}


async def existing_keys_in_revision(s: AsyncSession, revision_id: str, keys: Sequence[str]) -> set[str]:
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return set()
    rows = (
        await s.execute(
            text("SELECT key FROM embeddings WHERE revision_id = :rev AND key = ANY(:keys)"),
            {"rev": revision_id, "keys": wanted},
        )
    ).all()
    return {str(r[0]) for r in rows}


async def blob_shas_for_keys(s: AsyncSession, keys: Sequence[str]) -> dict[str, str | None]:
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


def _failure_matches(failure: EmbeddingFailure, model: str, blob_sha: str | None) -> bool:
    return failure.model == model and failure.blob_sha256 == blob_sha


async def failed_keys(
    s: AsyncSession,
    space_id: str,
    keys: Sequence[str],
    *,
    model: str,
    blob_shas: dict[str, str | None] | None = None,
) -> set[str]:
    """Keys permanently failed for the same model and blob content."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return set()
    rows = (
        await s.execute(
            select(EmbeddingFailure).where(EmbeddingFailure.space_id == space_id, EmbeddingFailure.key.in_(wanted))
        )
    ).scalars()
    return {row.key for row in rows if _failure_matches(row, model, (blob_shas or {}).get(row.key))}


async def record_failures(s: AsyncSession, space_id: str, failures: Sequence[dict[str, Any]]) -> None:
    if not failures:
        return
    now = utcnow()
    values = [
        {
            "space_id": space_id,
            "key": f["key"],
            "model": f["model"],
            "blob_sha256": f.get("blob_sha256"),
            "error": str(f["error"])[:2000],
            "created_at": now,
            "updated_at": now,
        }
        for f in failures
    ]
    stmt = pg_insert(EmbeddingFailure).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["space_id", "key"],
        set_={
            "model": stmt.excluded.model,
            "blob_sha256": stmt.excluded.blob_sha256,
            "error": stmt.excluded.error,
            "updated_at": stmt.excluded.updated_at,
        },
    )
    await s.execute(stmt)


async def clear_failures(s: AsyncSession, space_id: str, keys: Sequence[str]) -> None:
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return
    await s.execute(
        delete(EmbeddingFailure).where(EmbeddingFailure.space_id == space_id, EmbeddingFailure.key.in_(wanted))
    )


async def load_space(
    s: AsyncSession,
    model: str | None = None,
    geometry_version: int | None = None,
    *,
    space_id: str | None = None,
    snapshot_digest: str | None = None,
) -> geometry.Space:
    """Load the active published space as centered geometry; raises VectorStoreUnavailable/SpaceUnavailable."""
    space = await _active_for(s, model, geometry_version)
    if space_id is not None and space.id != space_id:
        raise embedder.EmbedderSpaceExpired("space changed; rebuild the profile", space_id=space.id, model=space.model)
    if snapshot_digest is not None and space.snapshot_digest != snapshot_digest:
        raise embedder.EmbedderSpaceExpired(
            "snapshot changed; rebuild the profile",
            space_id=space.id,
            model=space.model,
            snapshot_digest=space.snapshot_digest,
        )
    assert space.active_revision_id is not None
    rows = await rows_for_revision(s, space.active_revision_id)
    result = geometry.build_space(
        space.model,
        space.id,
        rows,
        revision_id=space.active_revision_id,
        snapshot_digest=space.snapshot_digest,
    )
    if not result.vectors:
        raise SpaceUnavailable("звуковое пространство пусто")
    return result


def _diagnostics(
    space: geometry.Space, wanted: Sequence[str], *, extra_zero: Sequence[str] | set[str] = ()
) -> embedder.GeometryDiagnostics:
    zero = set(space.zero) | set(extra_zero)
    return embedder.GeometryDiagnostics(
        available=len(space.vectors),
        zero_residual=[k for k in wanted if k in zero],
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
        snapshot_digest=space.snapshot_digest,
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
    assert space.active_revision_id is not None
    revision_id = space.active_revision_id
    candidates = list(dict.fromkeys(candidates))
    weights: dict[str, float] = {}
    for key, weight in profile.items():
        weights[key] = weights.get(key, 0.0) + float(weight)
    wanted = list(dict.fromkeys([*candidates, *weights]))
    present = await existing_keys_in_revision(s, revision_id, wanted)
    missing = {k for k in wanted if k not in present}
    profile_keys = [k for k in weights if k in present]
    vectors = await raw_vectors(s, revision_id, profile_keys)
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
        params: dict[str, Any] = {"rev": revision_id, "keys": candidates}
        if cp is not None:
            params["cp"] = vector_literal(cp)
        if cn is not None:
            params["cn"] = vector_literal(cn)
        rows = (
            await s.execute(
                text(
                    f"SELECT key, ({pos_expr}) AS pos, ({neg_expr}) AS neg FROM embeddings "
                    "WHERE revision_id = :rev AND key = ANY(:keys)"
                ),
                params,
            )
        ).all()
        scores = {str(k): float(p) - 0.5 * float(n) for k, p, n in rows}
    return embedder.Similarity(scores=scores, missing=missing)


async def raw_vectors(s: AsyncSession, revision_id: str, keys: Sequence[str]) -> dict[str, np.ndarray]:
    """Raw vectors (float64 numpy) of existing keys; one SQL exact select by key list."""
    wanted = list(dict.fromkeys(keys))
    if not wanted:
        return {}
    rows = (
        await s.execute(
            text("SELECT key, vector::text FROM embeddings WHERE revision_id = :rev AND key = ANY(:keys)"),
            {"rev": revision_id, "keys": wanted},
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
    assert space.active_revision_id is not None
    got = await raw_vectors(s, space.active_revision_id, keys)
    return {k: v.astype(np.float32).tolist() for k, v in got.items()}


def _finite(values: Sequence[float]) -> bool:
    return all(np.isfinite(x) for x in values)


async def similarity_v2(
    s: AsyncSession,
    candidates: Sequence[str],
    profile: embedder.GeometryProfile,
    *,
    space: geometry.Space | None = None,
) -> embedder.GeometrySimilarity:
    """Exact v2 similarity in SQL on centered residuals against the profile's facet centers and negatives."""
    active = space or await load_space(
        s, profile.model, space_id=profile.space_id, snapshot_digest=profile.snapshot_digest
    )
    if active.space_id != profile.space_id:
        raise embedder.EmbedderSpaceExpired(
            "space changed; rebuild the profile", space_id=active.space_id, model=profile.model
        )
    if profile.snapshot_digest is not None and active.snapshot_digest != profile.snapshot_digest:
        raise embedder.EmbedderSpaceExpired(
            "snapshot changed; rebuild the profile",
            space_id=active.space_id,
            model=profile.model,
            snapshot_digest=active.snapshot_digest,
        )
    if active.revision_id is None:
        raise SpaceUnavailable("звуковое пространство пусто")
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
    raw_scores: dict[str, tuple[float, float]] = {}
    if valid_candidates and active.mean is not None:
        mean_lit = vector_literal(active.mean)
        params: dict[str, Any] = {
            "rev": active.revision_id,
            "mean": mean_lit,
            "keys": valid_candidates,
            "min_norm_sq": MIN_RESIDUAL_NORM * MIN_RESIDUAL_NORM,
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
                "WHERE e.revision_id = :rev AND e.key = ANY(:neg_keys) "
                "AND (-((e.vector - CAST(:mean AS vector)) <#> (e.vector - CAST(:mean AS vector)))) "
                "> :min_norm_sq), 0.0::double precision))"
            )
        else:
            neg_expr = "0.0::double precision"
        rows = (
            await s.execute(
                text(
                    "SELECT c.key, (" + pos_expr + ") AS pos, (" + neg_expr + ") AS neg FROM ("
                    "SELECT key, l2_normalize(vector - CAST(:mean AS vector)) AS vec FROM embeddings "
                    "WHERE revision_id = :rev AND key = ANY(:keys) "
                    "AND (-((vector - CAST(:mean AS vector)) <#> (vector - CAST(:mean AS vector)))) "
                    "> :min_norm_sq) c"
                ),
                params,
            )
        ).all()
        raw_scores = {str(k): (float(p), float(n)) for k, p, n in rows}
    degenerate = {k for k in valid_candidates if k not in raw_scores} | {
        k for k, (p, n) in raw_scores.items() if not (np.isfinite(p) and np.isfinite(n))
    }
    scores = {k: v for k, v in raw_scores.items() if k not in degenerate}
    # A candidate whose residual is zero/too small (near the mean) is reported as missing, never as NaN.
    missing = list(dict.fromkeys([*missing, *(k for k in wanted if k in degenerate)]))
    results = [
        embedder.GeometryScore(
            key=k,
            pos=scores[k][0],
            neg=scores[k][1],
            score=scores[k][0] - 0.5 * scores[k][1],
        )
        for k in valid_candidates
        if k in scores
    ]
    return embedder.GeometrySimilarity(
        model=active.model,
        space_id=active.space_id,
        snapshot_digest=active.snapshot_digest,
        dim=active.dim,
        results=results,
        missing=missing,
        diagnostics=_diagnostics(active, wanted, extra_zero=degenerate),
    )


async def vectors_v2(
    s: AsyncSession, keys: Sequence[str], space_meta: embedder.GeometrySpace
) -> embedder.CenteredVectors:
    active = await load_space(
        s, space_meta.model, space_id=space_meta.space_id, snapshot_digest=space_meta.snapshot_digest
    )
    if active.space_id != space_meta.space_id or active.dim != space_meta.dim:
        raise embedder.EmbedderSpaceExpired(
            "space changed; rebuild the profile", space_id=active.space_id, model=space_meta.model
        )
    if space_meta.snapshot_digest is not None and active.snapshot_digest != space_meta.snapshot_digest:
        raise embedder.EmbedderSpaceExpired(
            "snapshot changed; rebuild the profile",
            space_id=active.space_id,
            model=space_meta.model,
            snapshot_digest=active.snapshot_digest,
        )
    if active.revision_id is None:
        raise SpaceUnavailable("звуковое пространство пусто")
    wanted = list(dict.fromkeys(keys))
    valid = [k for k in wanted if k in active.vectors]
    vectors: dict[str, list[float]] = {}
    if valid and active.mean is not None:
        rows = (
            await s.execute(
                text(
                    "SELECT key, l2_normalize(vector - CAST(:mean AS vector))::text FROM embeddings "
                    "WHERE revision_id = :rev AND key = ANY(:keys) "
                    "AND (-((vector - CAST(:mean AS vector)) <#> (vector - CAST(:mean AS vector)))) "
                    "> :min_norm_sq"
                ),
                {
                    "rev": active.revision_id,
                    "mean": vector_literal(active.mean),
                    "keys": valid,
                    "min_norm_sq": MIN_RESIDUAL_NORM * MIN_RESIDUAL_NORM,
                },
            )
        ).all()
        for k, v in rows:
            values = parse_vector(str(v))
            if _finite(values):
                vectors[str(k)] = values
    degenerate = [k for k in valid if k not in vectors]
    return embedder.CenteredVectors(
        model=active.model,
        space_id=active.space_id,
        snapshot_digest=active.snapshot_digest,
        dim=active.dim,
        vectors=vectors,
        missing=list(dict.fromkeys([*(k for k in wanted if k not in active.vectors), *degenerate])),
        diagnostics=_diagnostics(active, wanted, extra_zero=degenerate),
    )


async def project_v2(
    s: AsyncSession,
    keys: Sequence[str],
    profile: embedder.GeometryProfile,
    *,
    basis: str = "global",
    fit_keys: Sequence[str] | None = None,
) -> embedder.GeometryProjection:
    active = await load_space(s, profile.model, space_id=profile.space_id, snapshot_digest=profile.snapshot_digest)
    if active.space_id != profile.space_id or active.dim != profile.dim:
        raise embedder.EmbedderSpaceExpired(
            "space changed; rebuild the profile", space_id=active.space_id, model=profile.model
        )
    if profile.snapshot_digest is not None and active.snapshot_digest != profile.snapshot_digest:
        raise embedder.EmbedderSpaceExpired(
            "snapshot changed; rebuild the profile",
            space_id=active.space_id,
            model=profile.model,
            snapshot_digest=active.snapshot_digest,
        )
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
        snapshot_digest=active.snapshot_digest,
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
    """Transitional read-only `/embed/{key}` equivalent: whether a key is in the active published snapshot."""
    empty = {"key": key, "status": "unknown", "has_vector": False, "model": None, "updated_at": None}
    if not await store_available(s):
        return empty
    model, version = model_version(model, geometry_version)
    space = await active_space(s, model, version)
    if space is None or space.active_revision_id is None:
        return empty
    row = await s.get(Embedding, (space.active_revision_id, key))
    if row is None:
        return empty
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
    assert space.active_revision_id is not None
    params: dict[str, Any] = {
        "rev": space.active_revision_id,
        "q": vector_literal(query),
        "limit": int(limit),
    }
    clauses = ["revision_id = :rev"]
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


async def text_nearest(
    text_value: str,
    *,
    limit: int = 20,
    prefix: str | None = None,
    keys: Sequence[str] | None = None,
    model: str | None = None,
    geometry_version: int | None = None,
) -> list[tuple[str, float]]:
    """Hub wrapper around the stateless embedder `POST /text` and exact SQL nearest keys in the active space."""
    model, version = model_version(model, geometry_version)
    async with embedder.EmbedderClient() as client:
        computed = await client.text_vector(text_value)
    if computed.model and computed.model != model:
        raise embedder.EmbedderDown(f"модель embedder {computed.model!r} не совпадает с пространством {model!r}")
    if computed.dim != len(computed.vector):
        raise embedder.EmbedderDown("/text: размерность вектора не совпадает с dim")
    async with session_scope() as s:
        return await nearest_text_vector(
            s,
            computed.vector,
            limit=limit,
            prefix=prefix,
            keys=keys,
            model=model,
            geometry_version=version,
        )
