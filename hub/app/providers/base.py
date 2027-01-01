"""Download provider interface (PLAN.md 8.2)."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Protocol, runtime_checkable

import httpx
from pydantic import BaseModel


class TrackQuery(BaseModel):
    artist: str
    title: str
    album: str | None = None
    duration_s: int | None = None
    isrc: str | None = None
    explicit: bool | None = None
    version: str | None = None  # remix/live/... only if explicitly requested
    lang: str | None = None  # "ru" forces the Russian source order


class Candidate(BaseModel):
    provider: str
    provider_id: str
    artist: str
    title: str
    duration_s: int | None = None
    bitrate_kbps: int | None = None
    explicit: bool | None = None
    upload_date: date | None = None
    page_url: str
    download_url: str | None = None
    cover_url: str | None = None
    album: str | None = None
    year: int | None = None
    score: float = 0
    enriched: bool = False
    # free-form provider data (e.g. full h1 title with version, quality options)
    extra: dict = {}
    # signed server token attached in API responses (never trusted from a client)
    token: str | None = None


FILE_REF = "file"
PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def validate_provider_id(provider_id: str) -> str:
    if not isinstance(provider_id, str) or not PROVIDER_ID_RE.fullmatch(provider_id):
        raise ProviderError("Недопустимый идентификатор файла провайдера")
    return provider_id


def safe_staging_path(stage: Path, name: str) -> Path:
    """A path strictly inside `stage`; rejects separators, traversal and symlink escapes."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or Path(name).name != name:
        raise ProviderError("Недопустимое имя файла")
    root = Path(stage).resolve()
    dest = (root / name).resolve()
    if dest == root or not dest.is_relative_to(root):
        raise ProviderError("Путь вне каталога загрузки")
    return dest


def safe_unlink_inside(stage: Path, path: Path) -> bool:
    root = Path(stage).resolve()
    target = Path(path).resolve()
    if not target.is_relative_to(root):
        return False
    return Path(path).unlink(missing_ok=True) is None


def server_filename(prefix: str, ext: str = ".mp3", provider_id: str | None = None) -> str:
    """Server-generated staging file name (strict provider_id if it matches the safe pattern, else uuid)."""
    if provider_id and PROVIDER_ID_RE.fullmatch(provider_id):
        return f"{prefix}_{provider_id}{ext}"
    return f"{prefix}_{uuid.uuid4().hex}{ext}"


def file_ref(provider: str, provider_id: str) -> str:
    """A provider's file named like a catalog track ("file:hitmoz:123"): listened to and downloaded by this ref
    (the Files tab of the search, the app's player)."""
    return f"{FILE_REF}:{provider}:{provider_id}"


@dataclass
class StreamSource:
    """Where a candidate's audio can be streamed from (listening before download): GET `url` with `headers`."""

    url: str
    client: httpx.AsyncClient
    headers: dict[str, str] = field(default_factory=dict)
    media_type: str = "audio/mpeg"  # used when the upstream sends a generic content type


class ProviderError(Exception):
    """Provider failed (site down, layout changed, blocked). The resolver moves on to the next provider."""


class ProviderUnavailable(ProviderError):
    """No healthy domain / service unreachable."""


@runtime_checkable
class Provider(Protocol):
    name: str

    async def search(self, q: TrackQuery, limit: int = 10) -> list[Candidate]:
        """Find candidates for the query. Raw results: filtering/scoring is done by app.matching."""
        ...

    async def enrich(self, c: Candidate) -> Candidate:
        """Fetch extra details (e.g. hitmoz track page: h1 with Explicit, real bitrate). Returns a copy."""
        ...

    async def fetch(self, c: Candidate, dest_dir: Path, on_progress: Callable[[float], None] | None = None) -> Path:
        """Download the audio file into dest_dir (streaming) and return its path."""
        ...

    async def stream(self, c: Candidate) -> StreamSource:
        """Upstream of the file `fetch` would save, for listening through the Hub without downloading it."""
        ...

    async def aclose(self) -> None: ...
