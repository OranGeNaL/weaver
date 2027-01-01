"""Client of the `embedder` service (MIXES.md 4.2): audio vectors of library songs and catalog candidates.

Keys: `lib:<uid>` for a library song (its file, `path` relative to the library), a catalog `ref` (`dz:…`) for a
track known by its Deezer preview. The service did not answer — `EmbedderDown`: mixes are built without the audio
term.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel, Field, FiniteFloat, ValidationError

from app.config import get_settings

MAX_ITEMS = 5000  # the service's limit per request


class EmbedderDown(Exception):
    pass


class EmbedderSpaceExpired(EmbedderDown):
    """Refresh the profile before retrying; cached centers must never cross spaces.

    Preserves the Hub internal `/v2/*` HTTP contract: expired space -> 409 `stale_space`.
    """

    status_code = 409
    code = "stale_space"

    def __init__(
        self,
        message: str = "space changed; rebuild the profile",
        *,
        space_id: str | None = None,
        model: str | None = None,
        snapshot_digest: str | None = None,
    ):
        super().__init__(message)
        self.space_id = space_id
        self.model = model
        self.snapshot_digest = snapshot_digest

    @property
    def detail(self) -> dict[str, str | None]:
        return {"code": self.code, "space_id": self.space_id, "model": self.model}


class GeometrySpace(BaseModel):
    model: str
    space_id: str = Field(min_length=1)
    snapshot_digest: str | None = None
    dim: int | None


class TasteFacet(BaseModel):
    id: str
    weight: FiniteFloat = Field(gt=0, le=1)
    members: list[str]
    center: list[FiniteFloat]


class GeometryDiagnostics(BaseModel):
    available: int
    zero_residual: list[str]
    invalid: list[str]


class GeometryProfile(GeometrySpace):
    facets: list[TasteFacet]
    negatives: list[str]
    missing: list[str]
    diagnostics: GeometryDiagnostics


class GeometryScore(BaseModel):
    key: str
    pos: FiniteFloat
    neg: FiniteFloat
    score: FiniteFloat


class GeometrySimilarity(GeometrySpace):
    results: list[GeometryScore]
    missing: list[str]
    diagnostics: GeometryDiagnostics

    @property
    def scores(self) -> dict[str, float]:
        return {r.key: r.score for r in self.results}


class ShadowSound(GeometrySpace):
    v1: dict[str, FiniteFloat]
    v2: dict[str, FiniteFloat]
    missing_v1: list[str]
    missing_v2: list[str]
    missing_baseline: list[str]
    missing_positive: list[str]
    missing_negative: list[str]
    raw_vectors: dict[str, list[FiniteFloat]] | None = None
    centered_vectors: dict[str, list[FiniteFloat]] | None = None


class CenteredVectors(GeometrySpace):
    vectors: dict[str, list[FiniteFloat]]
    missing: list[str]
    diagnostics: GeometryDiagnostics


class GeometryProjection(GeometrySpace):
    """Hub projection contract: 2D coordinates of centered vectors (PCA of the snapshot or of the given keys)."""

    basis: str
    explained: list[FiniteFloat]
    points: dict[str, list[FiniteFloat]]
    facets: dict[str, list[FiniteFloat]]
    facet_cos: dict[str, list[FiniteFloat]]
    missing: list[str]
    diagnostics: GeometryDiagnostics


def _validate_coverage(
    requested: list[str], found: list[str], missing: list[str], *, extra_missing: list[str] | None = None
) -> None:
    wanted, present, absent = set(requested), set(found), set(missing)
    # Similarity metadata also reports missing negative keys, which have no score of their own.
    allowed_missing = wanted | set(extra_missing or [])
    if (
        len(present) != len(found)
        or len(absent) != len(missing)
        or not present <= wanted
        or not absent <= allowed_missing
        or present & absent
        or not wanted <= present | absent
    ):
        raise ValueError("geometry response must cover each requested key exactly once as found or missing")


def configured() -> bool:
    return bool(get_settings().embedder_url.strip())


def song_key(uid: str) -> str:
    return f"lib:{uid}"


@dataclass
class Similarity:
    scores: dict[str, float] = field(default_factory=dict)  # key -> pos − 0.5·neg
    missing: set[str] = field(default_factory=set)


class ComputedVector(BaseModel):
    vector: list[FiniteFloat]
    seconds: FiniteFloat


class RejectedItem(BaseModel):
    key: str
    error: str


class EmbedVectors(BaseModel):
    """Stateless compute response of `POST /v2/compute`: model, dim, results and rejected items."""

    model: str
    dim: int
    results: dict[str, ComputedVector]
    rejected: list[RejectedItem]


class TextVector(BaseModel):
    """Stateless text-to-vector response of `POST /text`."""

    model: str = Field(min_length=1)
    dim: int = Field(gt=0)
    vector: list[FiniteFloat]


class EmbedderClient:
    def __init__(self, client: httpx.AsyncClient | None = None):
        s = get_settings()
        self.base_url = s.embedder_url.rstrip("/")
        headers = {"Authorization": f"Bearer {s.embedder_token}"} if s.embedder_token else {}
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5), headers=headers)
        self._own = client is None

    async def __aenter__(self) -> EmbedderClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._own:
            await self._client.aclose()

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            r = await self._client.post(f"{self.base_url}{path}", json=body)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise EmbedderDown(f"{path}: {e!r}") from e

    async def health(self) -> dict[str, Any]:
        try:
            r = await self._client.get(f"{self.base_url}/healthz")
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise EmbedderDown(f"/healthz: {e!r}") from e

    async def compute(self, items: list[dict[str, str]]) -> EmbedVectors:
        """Stateless audio/URL -> vector compute (`POST /v2/compute`); vectors live in the Hub's Postgres.

        Request: `{"items": [{key, url|path}]}`. Response: `{"model": str, "dim": int,
        "results": {key: {"vector": [float], "seconds": float}}, "rejected": [{key, error}]}`.
        Duplicate keys are sent once (the first item wins); every item needs a non-empty key.
        """
        unique: dict[str, dict[str, str]] = {}
        for item in items:
            key = str(item.get("key") or "")
            if not key:
                raise EmbedderDown("/v2/compute: item key must be non-empty")
            unique.setdefault(key, item)
        items = list(unique.values())
        if not items:
            return EmbedVectors(model="", dim=0, results={}, rejected=[])
        model = ""
        dim = 0
        results: dict[str, ComputedVector] = {}
        rejected: list[RejectedItem] = []
        for i in range(0, len(items), MAX_ITEMS):
            chunk = items[i : i + MAX_ITEMS]
            body = await self._post("/v2/compute", {"items": chunk})
            try:
                parsed = EmbedVectors.model_validate(body)
            except ValidationError as e:
                raise EmbedderDown(f"/v2/compute: {e!r}") from e
            if not model:
                model, dim = parsed.model, parsed.dim
            elif (parsed.model, parsed.dim) != (model, dim):
                raise EmbedderDown("/v2/compute: response changed model or dim across batches")
            requested = {item["key"] for item in chunk}
            found = set(parsed.results)
            failed = {r.key for r in parsed.rejected}
            if len(parsed.rejected) != len(failed) or found & failed or found | failed != requested:
                raise EmbedderDown("/v2/compute: response must cover each requested key once as result or rejected")
            if any(len(r.vector) != dim for r in parsed.results.values()):
                raise EmbedderDown("/v2/compute: vector dimension differs from response dim")
            results.update(parsed.results)
            rejected.extend(parsed.rejected)
        return EmbedVectors(model=model, dim=dim, results=results, rejected=rejected)

    async def text_vector(self, text: str) -> TextVector:
        """Stateless text -> vector (`POST /text`); nearest keys are computed by the Hub store."""
        if not text.strip():
            raise EmbedderDown("/text: пустой текст")
        body = await self._post("/text", {"text": text})
        try:
            parsed = TextVector.model_validate(body)
        except ValidationError as e:
            raise EmbedderDown(f"/text: {e!r}") from e
        if len(parsed.vector) != parsed.dim:
            raise EmbedderDown("/text: vector dimension differs from response dim")
        return parsed
