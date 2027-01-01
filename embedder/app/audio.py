"""Getting audio: download a URL, resolve a library path, decode a fragment to mono float32 with ffmpeg."""

import asyncio
import ipaddress
import json
import socket
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpx
import numpy as np

MIN_SECONDS = 1.0


class AudioError(Exception):
    """Can't get audio for an item. `retry` — the error is transient (network, server) and worth repeating."""

    def __init__(self, message: str, *, retry: bool = False):
        super().__init__(message)
        self.retry = retry


def library_path(music_root: Path, path: str) -> Path:
    """A path relative to the library (or absolute inside it). Anything that leaves the library is refused."""
    root = music_root.resolve()
    p = Path(path)
    full = (p if p.is_absolute() else root / p).resolve()
    if not full.is_relative_to(root):
        raise AudioError(f"path outside the library: {path}")
    return full


_DEFAULT_PORTS = {"http": 80, "https": 443}


def is_hub_blob_url(url: str, hub_url: str) -> bool:
    """True only for the exact `<hub>/api/media/blob/<sha256>` template: token never leak elsewhere."""
    import re

    try:
        target, hub = urlsplit(url), urlsplit(hub_url)
    except ValueError:
        return False
    if target.scheme != hub.scheme or target.hostname != hub.hostname:
        return False
    if (target.port or _DEFAULT_PORTS.get(target.scheme)) != (hub.port or _DEFAULT_PORTS.get(hub.scheme)):
        return False
    base = hub.path.rstrip("/")
    prefix = base + "/api/media/blob/"
    if not target.path.startswith(prefix):
        return False
    rest = target.path[len(prefix) :]
    return bool(re.fullmatch(r"[0-9a-f]{64}", rest))


def _host_matches(host: str, patterns: str) -> bool:
    host = host.lower().rstrip(".")
    for raw in patterns.split(","):
        p = raw.strip().lower()
        if not p:
            continue
        if p == "*":
            return True
        if p.startswith("*."):
            if host.endswith(p[1:]) and len(host) > len(p) - 1:
                return True
        elif host == p or host.endswith("." + p):
            return True
    return False


def _internal_hosts(patterns: str, hub_host: str, s3_endpoint: str = "") -> set[str]:
    out = {"hub", "rustfs"}
    if hub_host:
        out.add(hub_host.lower())
    return out


def resolve_and_validate(url: str, settings: Any) -> None:
    """Validates URL scheme/host allowlist and resolved IPs (internal hosts allowed only via allowlist)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AudioError("недопустимый URL")
    if parts.username is not None or parts.password is not None:
        raise AudioError("URL с учётными данными запрещён")
    host = parts.hostname.lower()
    if not _host_matches(host, settings.allowed_url_hosts):
        raise AudioError(f"хост не разрешён: {host}")
    hub_host = urlsplit(settings.hub_internal_url).hostname or ""
    internal = host in {"hub", "rustfs"} or host == hub_host.lower()
    try:
        infos = socket.getaddrinfo(
            host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
        addrs = list({str(i[4][0]) for i in infos})
    except OSError:
        raise AudioError(f"не удалось разрешить хост: {host}") from None
    for addr in addrs:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            raise AudioError("некорректный адрес") from None
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        if not ip.is_global and not internal:
            raise AudioError("внутренний адрес запрещён")


async def download(
    client: httpx.AsyncClient,
    url: str,
    dest: Path,
    *,
    max_bytes: int,
    token: str = "",
    hub_url: str = "",
    settings: Any = None,
) -> None:
    if settings is not None:
        await asyncio.to_thread(resolve_and_validate, url, settings)
    current = url
    try:
        for hop in range(6):
            headers = {"Authorization": f"Bearer {token}"} if token and is_hub_blob_url(current, hub_url) else None
            async with client.stream("GET", current, headers=headers) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = r.headers.get("location")
                    if not loc:
                        raise AudioError("redirect without location")
                    current = urljoin(current, loc)
                    if hop >= 5:
                        raise AudioError("too many redirects")
                    if settings is not None:
                        await asyncio.to_thread(resolve_and_validate, current, settings)
                    continue
                if r.status_code >= 500 or r.status_code == 429:
                    raise AudioError(f"HTTP {r.status_code}", retry=True)
                if r.status_code >= 400:
                    raise AudioError(f"HTTP {r.status_code}")
                size = 0
                with dest.open("wb") as f:
                    async for chunk in r.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise AudioError(f"larger than {max_bytes // 2**20} MB")
                        f.write(chunk)
                return
        raise AudioError("too many redirects")
    except httpx.HTTPError as e:
        raise AudioError(f"download failed: {type(e).__name__}: {e}", retry=True) from e


async def _run(*args: str) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await proc.communicate()
    return proc.returncode or 0, out, err


async def duration(path: Path) -> float | None:
    code, out, _ = await _run("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path))
    if code != 0:
        return None
    try:
        return float(json.loads(out)["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        return None


async def decode(path: Path, *, sr: int, clip_s: float) -> np.ndarray:
    """`clip_s` seconds from the middle of the file (all of it if shorter), mono, `sr` Hz, float32."""
    total = await duration(path)
    start = max(0.0, (total - clip_s) / 2) if total else 0.0
    code, out, err = await _run(
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{clip_s:.3f}",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "-",
    )
    if code != 0:
        raise AudioError(f"decode failed: {err.decode(errors='replace').strip()[-300:]}")
    wav = np.frombuffer(out, dtype=np.float32)
    if wav.size < sr * MIN_SECONDS:
        raise AudioError(f"too short: {wav.size / sr:.1f} s")
    return wav


async def load(
    client: httpx.AsyncClient,
    kind: str,
    source: str,
    *,
    music_root: Path,
    sr: int,
    clip_s: float,
    max_bytes: int,
    token: str = "",
    hub_url: str = "",
    settings: Any = None,
) -> np.ndarray:
    if kind == "path":
        p = library_path(music_root, source)
        if not p.is_file():
            raise AudioError(f"no such file: {source}")
        return await decode(p, sr=sr, clip_s=clip_s)
    with tempfile.TemporaryDirectory(prefix="emb-") as tmp:
        f = Path(tmp) / "audio"
        await download(client, source, f, max_bytes=max_bytes, token=token, hub_url=hub_url, settings=settings)
        return await decode(f, sr=sr, clip_s=clip_s)
