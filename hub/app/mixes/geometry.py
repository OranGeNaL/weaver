"""Versioned, centered audio geometry owned by the recommendations domain (pgvector-backed vectors).

The math mirrors the former embedder geometry: raw vectors are centered by the mean of all valid vectors of a
space and normalized; facets are a bounded weighted k-means over the user's positive tracks; similarity is the best
cosine to the facet centers minus 0.5·max(0, best cosine to the negative tracks); the map projects onto two PCA
axes. No GPU and no per-user persistent state.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np

EPS = 1e-12
MAX_DIM = 4096


def unit(v: np.ndarray) -> np.ndarray | None:
    n = float(np.linalg.norm(v))
    return v / n if np.isfinite(n) and n > EPS else None


@dataclass(frozen=True)
class Space:
    """One published snapshot of a space: centered unit vectors plus raw vectors for v1/shadow."""

    model: str
    space_id: str
    dim: int | None
    vectors: dict[str, np.ndarray]
    raw: dict[str, np.ndarray]
    zero: frozenset[str]
    invalid: frozenset[str]
    mean: np.ndarray | None
    revision_id: str | None = None
    snapshot_digest: str | None = None


@dataclass(frozen=True)
class Axes:
    """Two principal axes of a set of centered vectors (for the 2D map)."""

    mean: np.ndarray
    axes: np.ndarray  # (dim, 2)
    explained: tuple[float, float]


@dataclass
class Facet:
    id: str
    weight: float
    members: list[str]
    center: list[float]


def build_space(
    model: str,
    space_id: str,
    rows: list[tuple[str, list[float]]],
    *,
    revision_id: str | None = None,
    snapshot_digest: str | None = None,
) -> Space:
    """Centered unit residuals of one space. Dimensions are selected deterministically by majority."""
    sizes: dict[int, int] = {}
    arrays: list[tuple[str, np.ndarray]] = []
    for key, values in rows:
        v = np.asarray(values, dtype=np.float32)
        arrays.append((key, v))
        if 0 < len(v) <= MAX_DIM and np.isfinite(v).all():
            sizes[len(v)] = sizes.get(len(v), 0) + 1
    dim = min(sizes, key=lambda d: (-sizes[d], d)) if sizes else None
    good = [(k, v.astype(np.float64)) for k, v in arrays if dim is not None and len(v) == dim and np.isfinite(v).all()]
    good_keys = {k for k, _ in good}
    invalid = frozenset(k for k, _ in arrays) - good_keys
    raw = {k: v for k, v in good}
    vectors: dict[str, np.ndarray] = {}
    zero: set[str] = set()
    mean = None
    if good:
        mean = np.mean(np.stack([v for _, v in good]), axis=0)
        for key, v in good:
            residual = unit(v - mean)
            if residual is None:
                zero.add(key)
            else:
                residual.setflags(write=False)
                vectors[key] = residual
    return Space(model, space_id, dim, vectors, raw, frozenset(zero), invalid, mean, revision_id, snapshot_digest)


def _fit(matrix: np.ndarray, weights: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray, float]:
    seeds = [int(np.argmax(weights))]
    while len(seeds) < k:
        distance = 1 - np.max(matrix @ matrix[seeds].T, axis=1)
        distance[seeds] = -1
        seeds.append(int(np.argmax(distance)))
    centers = matrix[seeds].copy()
    previous = None
    for _ in range(100):
        labels = np.argmax(matrix @ centers.T, axis=1)
        if previous is not None and np.array_equal(labels, previous):
            break
        previous = labels.copy()
        for j in range(k):
            mask = labels == j
            if mask.any():
                c = unit((matrix[mask] * weights[mask, None]).sum(axis=0))
                centers[j] = c if c is not None else matrix[np.flatnonzero(mask)[np.argmax(weights[mask])]]
    labels = np.argmax(matrix @ centers.T, axis=1)
    gain = float(np.sum(weights * np.sum(matrix * centers[labels], axis=1)) / weights.sum())
    return labels, centers, gain


def facets(vectors: dict[str, np.ndarray], weights: dict[str, float]) -> list[Facet]:
    keys = sorted(k for k, w in weights.items() if w >= 1 and k in vectors)
    if not keys:
        return []
    matrix = np.stack([vectors[k] for k in keys])
    w = np.array([weights[k] for k in keys], dtype=np.float64)
    labels, centers, objective = _fit(matrix, w, 1)
    for k in range(2, min(5, 1 + len(keys) // 15) + 1):
        proposed, cs, value = _fit(matrix, w, k)
        if value - objective < 0.03:
            break
        labels, centers, objective = proposed, cs, value
    groups = {j: list(np.flatnonzero(labels == j)) for j in range(len(centers)) if (labels == j).any()}
    while len(groups) > 1:
        small = [j for j, ids in groups.items() if w[ids].sum() / w.sum() < 0.08]
        if not small:
            break
        j = min(small, key=lambda j: (float(w[groups[j]].sum()), keys[groups[j][0]]))
        target = min((t for t in groups if t != j), key=lambda t: (-float(centers[j] @ centers[t]), keys[groups[t][0]]))
        groups[target] = sorted(groups[target] + groups.pop(j))
        ids = groups[target]
        c = unit((matrix[ids] * w[ids, None]).sum(axis=0))
        centers[target] = c if c is not None else matrix[ids[np.argmax(w[ids])]]
    out = []
    for j, ids in groups.items():
        members = [keys[i] for i in ids]
        digest = hashlib.sha256()
        for key in members:
            digest.update(len(key.encode()).to_bytes(4, "big"))
            digest.update(key.encode())
        identity = digest.hexdigest()[:20]
        out.append(Facet(identity, float(w[ids].sum() / w.sum()), members, centers[j].tolist()))
    return sorted(out, key=lambda f: (-f.weight, f.members))


def similarity(
    vectors: dict[str, np.ndarray], centers: list[list[float]], negatives: dict[str, np.ndarray]
) -> list[dict[str, float | str]]:
    """Reference in-process v2 similarity (also used by shadow/parity tests)."""
    positive = [u for c in centers if (u := unit(np.asarray(c, dtype=np.float64))) is not None]
    negative = [negatives[k] for k in sorted(negatives)]
    keys = list(vectors)
    p = np.stack(positive).T if positive else None
    n = np.stack(negative).T if negative else None
    out: list[dict[str, float | str]] = []
    for start in range(0, len(keys), 128):
        chunk = keys[start : start + 128]
        matrix = np.stack([vectors[k] for k in chunk])
        pos = np.max(matrix @ p, axis=1) if p is not None else np.zeros(len(chunk))
        neg = np.maximum(0.0, np.max(matrix @ n, axis=1)) if n is not None else np.zeros(len(chunk))
        for i, key in enumerate(chunk):
            out.append({"key": key, "pos": float(pos[i]), "neg": float(neg[i]), "score": float(pos[i] - 0.5 * neg[i])})
    return out


def fit_axes(vectors: dict[str, np.ndarray]) -> Axes:
    dim = len(next(iter(vectors.values()))) if vectors else 0
    if not vectors:
        return Axes(np.zeros(dim), np.zeros((dim, 2)), (0.0, 0.0))
    matrix = np.stack([vectors[k] for k in sorted(vectors)])
    mean = matrix.mean(axis=0)
    centered = matrix - mean
    values, directions = np.linalg.eigh(centered.T @ centered)
    total = float(values.clip(min=0).sum())
    axes = np.zeros((dim, 2))
    explained = [0.0, 0.0]
    for slot, j in enumerate((dim - 1, dim - 2)):
        if j < 0 or values[j] <= EPS * max(total, 1.0):
            continue
        axis = directions[:, j].copy()
        if axis[int(np.argmax(np.abs(axis)))] < 0:
            axis = -axis
        axes[:, slot] = axis
        explained[slot] = float(values[j] / total)
    return Axes(mean, axes, (explained[0], explained[1]))


def project(axes: Axes, points: dict[str, np.ndarray]) -> dict[str, list[float]]:
    return {k: [float(x) for x in (v - axes.mean) @ axes.axes] for k, v in points.items()}


def facet_cosines(vectors: dict[str, np.ndarray], centers: list[list[float]]) -> dict[str, list[float]]:
    units = [unit(np.asarray(c, dtype=np.float64)) for c in centers]
    if not vectors or not centers:
        return {k: [] for k in vectors}
    keys = list(vectors)
    matrix = np.stack([vectors[k] for k in keys])
    cos = matrix @ np.stack([u if u is not None else np.zeros(matrix.shape[1]) for u in units]).T
    return {k: [float(x) for x in cos[i]] for i, k in enumerate(keys)}
