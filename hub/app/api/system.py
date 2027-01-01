"""Health, share-target fallback."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Literal, cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import storage
from app.api.schemas import HealthOut, SoulseekStatusOut
from app.auth import admin_user
from app.config import get_settings
from app.db import get_session
from app.models import User
from app.providers.base import ProviderError
from app.providers.soulseek import SoulseekProvider
from app.services import svc

log = logging.getLogger(__name__)
router = APIRouter(tags=["system"])

SoulseekState = Literal["disabled", "unreachable", "auth_error", "connecting", "disconnected", "ready"]


_BUILD_META = re.compile(r'<meta\s+name="hm-build"\s+content="([^"]+)"')
_build_cache: tuple[tuple[str, int, int], str | None] | None = None


def web_build(static_dir: Path) -> str | None:
    """Build id of the PWA in `static_dir` (stamped into index.html by web/vite.config.ts); None without a build."""
    global _build_cache
    index = static_dir / "index.html"
    try:
        st = index.stat()
    except OSError:
        return None
    key = (str(index), st.st_mtime_ns, st.st_size)
    if _build_cache is None or _build_cache[0] != key:
        m = _BUILD_META.search(index.read_text(encoding="utf-8", errors="replace"))
        _build_cache = (key, m.group(1) if m else None)
    return _build_cache[1]


_storage_cache: tuple[float, dict] | None = None
_storage_lock: asyncio.Lock | None = None
_storage_last: dict = {"available": False}


def _storage_lock_obj() -> asyncio.Lock:
    global _storage_lock
    if _storage_lock is None:
        _storage_lock = asyncio.Lock()
    return _storage_lock


def reset_storage_health_cache() -> None:
    global _storage_cache, _storage_last
    _storage_cache = None
    _storage_last = {"available": False}


async def _storage_status(*, fresh: bool = False) -> dict:
    global _storage_cache, _storage_last
    import time

    from app.config import get_settings as app_settings

    ttl = app_settings().cfg.security.healthz_cache_s
    now = time.monotonic()
    if not fresh and _storage_cache is not None and now - _storage_cache[0] < ttl:
        return dict(_storage_cache[1])
    if not fresh and _storage_lock_obj().locked():
        # single-flight: return the last known value instead of starting another network call
        return dict(_storage_cache[1] if _storage_cache is not None else _storage_last)
    async with _storage_lock_obj():
        now = time.monotonic()
        if not fresh and _storage_cache is not None and now - _storage_cache[0] < ttl:
            return dict(_storage_cache[1])
        try:
            result = await asyncio.wait_for(storage.status(), timeout=5)
        except Exception as e:
            log.warning("storage health: %r", e)
            result = {"backend": app_settings().storage_backend, "available": False}
        _storage_cache = (time.monotonic(), result)
        _storage_last = result
        return dict(result)


async def _library_bytes() -> int:
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.models import Blob

    try:
        async with session_scope() as s:
            return int((await s.execute(select(func.coalesce(func.sum(Blob.size), 0)))).scalar_one())
    except Exception:
        return 0


@router.get("/healthz", response_model=HealthOut)
async def healthz(request: Request):
    from app import rate_limits
    from app.library.reconcile import last_result

    if request is not None:
        from app.config import get_settings as app_settings

        cfg = app_settings().cfg.security
        await rate_limits.enforce(
            f"healthz:{rate_limits.request_client_ip(request)}",
            cfg.healthz_limit,
            cfg.healthz_window_s,
            detail="Слишком много запросов /healthz. Попробуйте позже.",
        )
    # storage degradation is reported, never fatal: clients keep working with the rest of the Hub
    return HealthOut(
        ok=True,
        storage=await _storage_status(),
        catalog=dict(last_result),
        web_build=web_build(get_settings().static_dir),
    )


@router.get("/api/system/health", response_model=HealthOut)
async def health(user: User = Depends(admin_user)):
    from app.housekeeping import smoke_test_providers

    providers: dict = {}
    hitmoz = svc.providers.get("hitmoz")
    health_fn = getattr(hitmoz, "health", None)
    if health_fn is not None:
        try:
            providers["hitmoz_domain"] = await health_fn()
        except Exception as e:
            providers["hitmoz_domain"] = {"ok": False, "error": repr(e)}
    providers["search"] = await smoke_test_providers()
    status = await _storage_status(fresh=True)
    status["library_bytes"] = await _library_bytes()
    from app.library.reconcile import last_result

    return HealthOut(
        ok=True,
        providers=providers,
        storage=status,
        catalog=dict(last_result),
        web_build=web_build(get_settings().static_dir),
    )


@router.get("/api/system/soulseek", response_model=SoulseekStatusOut)
async def soulseek_status(search: bool = False, user: User = Depends(admin_user)):
    from fastapi import HTTPException

    if search:
        raise HTTPException(400, "Тестовый поиск выполняется через POST /api/system/soulseek/search")
    provider = svc.providers.get("soulseek")
    out = SoulseekStatusOut(state="disabled")
    if isinstance(provider, SoulseekProvider):
        out.state = cast(SoulseekState, await provider.health(force=True))
    return out


@router.post("/api/system/soulseek/search", response_model=SoulseekStatusOut)
async def soulseek_search(user: User = Depends(admin_user)):
    provider = svc.providers.get("soulseek")
    out = SoulseekStatusOut(state="disabled")
    if isinstance(provider, SoulseekProvider):
        out.state = cast(SoulseekState, await provider.health(force=True))
        if out.state == "ready":
            try:
                out.search_matches = await asyncio.wait_for(provider.probe_search(), 8)
            except (ProviderError, TimeoutError):
                out.search_error = True
                out.state = cast(SoulseekState, await provider.health(force=True))
    return out


@router.post("/share-target")
async def share_target(request: Request, s: AsyncSession = Depends(get_session, scope="function")):
    """Fallback when the service worker did not intercept the share (e.g. first launch before SW install)."""
    from app.auth import COOKIE

    if not request.cookies.get(COOKIE):
        return RedirectResponse("/#/login?next=share", status_code=303)
    # the PWA re-shares from its own page; nothing is stored server-side without the SW
    return RedirectResponse("/#/share?fallback=1", status_code=303)


# --- Android app updates (stage 4.6): files live in MUSIC_ROOT/.apk (latest.json + the APK) ---------------


def _apk_dir():
    from app.config import get_settings

    return get_settings().music_root / ".apk"


_ARTIFACT = re.compile(r"^(apk|patch)-([0-9a-f]{64})\.(apk|bsdiff)$")


def _read_release() -> dict:
    from fastapi import HTTPException

    try:
        data = json.loads((_apk_dir() / "latest.json").read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("manifest must be an object")
        return data
    except (OSError, ValueError):
        raise HTTPException(404, "Нет сборки приложения") from None


def _artifact(name: str, size: int | None = None, digest: str | None = None, verify: bool = False) -> Path | None:
    match = _ARTIFACT.fullmatch(name)
    if not match or (match[1], match[3]) not in (("apk", "apk"), ("patch", "bsdiff")):
        return None
    if digest is not None and match[2] != digest:
        return None
    path = _apk_dir() / "artifacts" / name
    try:
        if path.is_symlink() or not path.is_file() or path.resolve().parent != (_apk_dir() / "artifacts").resolve():
            return None
        if size is not None and (type(size) is not int or size <= 0 or path.stat().st_size != size):
            return None
        if verify:
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != match[2]:
                    return None
        return path
    except OSError:
        return None


def _valid_entry(entry: object, kind: str) -> bool:
    if not isinstance(entry, dict):
        return False
    url, size, digest = entry.get("url"), entry.get("size"), entry.get("sha256")
    prefix = "/app/artifacts/"
    if (
        not isinstance(url, str)
        or not url.startswith(prefix)
        or not isinstance(digest, str)
        or type(size) is not int
        or size <= 0
    ):
        return False
    name = url[len(prefix) :]
    if not name.startswith(kind + "-"):
        return False
    return _artifact(name, size, digest) is not None


@router.get("/app/latest.json")
async def apk_latest():
    data = _read_release()
    data["url"] = "/app/latest.apk"
    data.pop("file", None)
    full = data.get("full")
    if (
        not _valid_entry(full, "apk")
        or not isinstance(full, dict)
        or full.get("sha256") != data.get("sha256")
        or full.get("size") != data.get("size")
    ):
        data.pop("full", None)
        data.pop("patches", None)
    else:
        patches = data.get("patches")
        data["patches"] = (
            [
                p
                for p in patches
                if isinstance(p, dict)
                and p.get("format") == "bsdiff40-v1"
                and type(p.get("baseVersionCode")) is int
                and p["baseVersionCode"] > 0
                and type(data.get("versionCode")) is int
                and p["baseVersionCode"] < data["versionCode"]
                and type(p.get("size")) is int
                and p["size"] < full["size"]
                and isinstance(p.get("baseSha256"), str)
                and re.fullmatch(r"[0-9a-f]{64}", p["baseSha256"])
                and _valid_entry(p, "patch")
            ]
            if isinstance(patches, list)
            else []
        )
    return data


@router.get("/app/latest.apk")
async def apk_file():
    from fastapi import HTTPException
    from fastapi.responses import FileResponse

    data = _read_release()
    name = data.get("file", "")
    if not isinstance(name, str) or not re.fullmatch(r"Weaver-\d+\.\d+\.\d+-\d+\.apk", name):
        raise HTTPException(404, "Нет сборки приложения")
    root = _apk_dir().resolve()
    path = (root / name).resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(404, "Нет сборки приложения")
    return FileResponse(path, media_type="application/vnd.android.package-archive", filename=path.name)


@router.get("/app/artifacts/{name}")
async def apk_artifact(name: str):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from starlette.concurrency import run_in_threadpool

    path = await run_in_threadpool(_artifact, name, verify=True)
    if path is None:
        raise HTTPException(404, "Нет сборки приложения")
    media_type = "application/vnd.android.package-archive" if name.endswith(".apk") else "application/octet-stream"
    return FileResponse(
        path, media_type=media_type, filename=name, headers={"Cache-Control": "public, max-age=31536000, immutable"}
    )
