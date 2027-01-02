"""Weaver Hub: FastAPI app (API + PWA static files) with in-process job workers on a Linux host."""

from __future__ import annotations

import asyncio
import logging
import shutil
from contextlib import asynccontextmanager

from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import db
from app.config import Settings, get_settings
from app.http_security import (
    HSTS_HEADER,
    HSTS_VALUE,
    MULTIPART_PATHS,
    MUTATING_METHODS,
    body_limit_for,
    is_https,
    is_multipart_exempt,
    origin_allowed,
    security_headers_for,
    wants_json,
)
from app.logging_setup import setup_logging
from app.oidc import OidcError

log = logging.getLogger("app")


class TrustedProxyMiddleware:
    """Applies X-Forwarded-For/Proto only when the direct TCP peer is an explicitly trusted proxy IP.

    Runs before uvicorn/app routing (compose starts uvicorn without `--proxy-headers`), so the original peer
    address is still in `scope["client"]`; the derived client IP then feeds rate-limit buckets per real client.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from starlette.requests import Request

        settings = get_settings()
        request = Request(scope)
        peer = request.client.host if request.client is not None else "unknown"
        trusted = _trusted_proxy_peer(peer, settings)
        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state["peer_ip"] = peer
            state["proxy_trusted"] = trusted
        if trusted:
            forwarded_for = request.headers.get("x-forwarded-for") or ""
            hops = [h.strip() for h in forwarded_for.split(",") if h.strip()]
            if hops:
                trusted_ips = _trusted_proxy_set(settings)
                client_ip = hops[0]
                for hop in reversed(hops):
                    if not _ip_in_set(hop, trusted_ips):
                        client_ip = hop
                        break
                if _valid_ip(client_ip):
                    port = scope["client"][1] if scope.get("client") else 0
                    scope["client"] = (client_ip, port)
            forwarded_proto = request.headers.get("x-forwarded-proto") or ""
            proto = next((v.strip().lower() for v in reversed(forwarded_proto.split(",")) if v.strip()), "")
            if proto in ("http", "https"):
                scope["scheme"] = proto
        await self.app(scope, receive, send)


def _valid_ip(value: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _trusted_proxy_set(settings: Settings) -> set[str]:
    from app.http_security import _parse_ips

    return _parse_ips(settings.trusted_forwarded_ips)


def _ip_in_set(value: str, allowed: set[str]) -> bool:
    from app.http_security import _is_ip_in

    return _is_ip_in(value, allowed)


def _trusted_proxy_peer(peer: str, settings: Settings) -> bool:
    return _ip_in_set(peer, _trusted_proxy_set(settings))


class _BodyTooLarge(Exception):
    pass


class BodyLimitMiddleware:
    """Pure ASGI streaming body limit: enforces the limit on actual received bytes, not just Content-Length."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from starlette.requests import Request

        request = Request(scope, receive=receive)
        limit = body_limit_for(request, get_settings())
        if limit is None:
            await self.app(scope, receive, send)
            return
        declared = request.headers.get("content-length")
        if declared:
            try:
                if int(declared) > limit:
                    await JSONResponse({"detail": "Слишком большое тело запроса"}, status_code=413)(
                        scope, receive, send
                    )
                    return
            except ValueError:
                pass
        received = 0
        too_large = False
        response_started = False

        async def limited_receive():
            nonlocal received, too_large
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body") or b"")
                if received > limit:
                    too_large = True
                    raise _BodyTooLarge()
            return message

        async def guarded_send(message):
            nonlocal response_started
            # if the body limit tripped, discard whatever error response the route tried to emit
            if too_large:
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except _BodyTooLarge:
            pass
        except Exception:
            if not too_large:
                raise
        if too_large and not response_started:
            await JSONResponse({"detail": "Слишком большое тело запроса"}, status_code=413)(scope, receive, send)


def _import_handlers() -> None:
    # registering job handlers is a side effect of importing these modules
    import app.imports.core
    import app.jobs.downloads
    import app.mixes.core
    import app.mixes.embedding_jobs

    try:
        import app.ai.pipeline  # noqa: F401
    except ImportError:
        log.warning("assistant pipeline not available")


_WEAK_JWT_KEYS = {
    "test-jwt-signing-key",
    "change-me",
    "changeme",
    "secret",
    "dev",
    "development",
    "jwt-signing-key",
    "your-jwt-signing-key",
}
_PLACEHOLDER_VALUES = {"change-me", "change-me-storage", "hub", "admin", "password", "changeme", ""}


def _looks_placeholder(value: str) -> bool:
    v = (value or "").strip().lower()
    return v in _PLACEHOLDER_VALUES or "change-me" in v


def _validate_secrets(s: Settings) -> None:
    """The Hub never starts with an unsafe default: strong JWT key, valid Fernet key, production checks."""
    if any(item.strip() == "*" for item in (getattr(s, "trusted_forwarded_ips", "") or "").split(",")):
        raise RuntimeError("TRUSTED_FORWARDED_IPS не может содержать '*': перечислите только реальные IP/CIDR прокси.")
    jwt = s.jwt_signing_key or ""
    if not jwt:
        raise RuntimeError(
            "Не задан JWT_SIGNING_KEY. Hub не стартует без ключа подписи: сгенерируйте его "
            "(см. README, «Ключи и секреты»)."
        )
    if len(jwt.encode("utf-8")) < 32 or jwt.strip().lower() in _WEAK_JWT_KEYS or "change-me" in jwt.lower():
        raise RuntimeError(
            "JWT_SIGNING_KEY слишком короткий или примерный: нужен не менее 32 байт случайного значения "
            "(см. README, «Ключи и секреты»)."
        )
    if not s.hub_secret_key:
        raise RuntimeError(
            "Не задан HUB_SECRET_KEY. Hub не стартует без ключа Fernet: сгенерируйте его "
            "(см. README, «Ключи и секреты»)."
        )
    try:
        Fernet(s.hub_secret_key.encode())
    except Exception as e:
        raise RuntimeError(
            "HUB_SECRET_KEY не является корректным Fernet-ключом: сгенерируйте новый (см. README, «Ключи и секреты»)."
        ) from e
    if s.environment == "production":
        if not s.media_blob_token or _looks_placeholder(s.media_blob_token):
            raise RuntimeError("MEDIA_BLOB_TOKEN обязателен в production и не должен быть примерным значением.")
        if s.embedder_url and (not s.embedder_token or _looks_placeholder(s.embedder_token)):
            raise RuntimeError("EMBEDDER_TOKEN обязателен в production при настроенном EMBEDDER_URL.")
        if _looks_placeholder(s.admin_password) and s.admin_password:
            raise RuntimeError("ADMIN_PASSWORD имеет примерное значение: задайте сильный пароль.")
        if _looks_placeholder(s.s3_access_key) or _looks_placeholder(s.s3_secret_key):
            raise RuntimeError("S3_ACCESS_KEY/S3_SECRET_KEY имеют примерные значения: задайте свои ключи.")
        if "change-me" in (s.database_url or "").lower():
            raise RuntimeError("DATABASE_URL содержит примерный пароль: задайте сильный пароль Postgres.")
        if not s.allow_insecure_http and not s.public_hub_url.startswith("https://"):
            raise RuntimeError(
                "PUBLIC_HUB_URL должен использовать https:// в production "
                "(или явно задайте ALLOW_INSECURE_HTTP=true для доверенной локальной сети)."
            )
        if not getattr(s, "backup_age_recipient", ""):
            raise RuntimeError("BACKUP_AGE_RECIPIENT обязателен в production для шифрования бэкапов.")
        if not shutil.which("age"):
            raise RuntimeError(
                "BACKUP_AGE_RECIPIENT задан, но утилита age не найдена: установите age или уберите шифрование бэкапов."
            )


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    setup_logging(s.log_level)
    _validate_secrets(s)
    s.validate_storage()  # `fs` must not run as production
    for d in (s.staging_dir, s.backups_dir, s.cache_dir):
        d.mkdir(parents=True, exist_ok=True)
    if s.storage_backend == "fs":
        s.objects_dir.mkdir(parents=True, exist_ok=True)
    db.init_engine()  # fails with a clear error without DATABASE_URL
    await db.connect_with_retry()
    await db.ensure_search_locale()
    await asyncio.to_thread(db.run_migrations)

    from app import instance_settings, oidc_providers

    try:
        await instance_settings.refresh_settings_from_db(s)
        await oidc_providers.refresh_oidc_providers_from_db()
    except Exception:
        log.exception("не удалось загрузить настройки инстанса из БД")

    from app import bootstrap

    await bootstrap.bootstrap_from_env()
    from app import storage

    await storage.startup()

    from app import listen
    from app.housekeeping import scheduler_loop
    from app.jobs.downloads import playlist_adds_loop
    from app.jobs.queue import WorkerPool, recover_stale
    from app.mixes import embedding_jobs, smart, wave
    from app.mixes.core import schedule_loop
    from app.services import svc

    svc.start()
    _import_handlers()
    pool = WorkerPool(s.cfg.jobs.workers)
    tasks: list[asyncio.Task] = []
    if not s.disable_background:
        n = await recover_stale()
        if n:
            log.info("re-queued %s interrupted jobs", n)
        pool.start()
        tasks.append(asyncio.create_task(scheduler_loop(), name="scheduler"))
        tasks.append(asyncio.create_task(schedule_loop(), name="mixes"))
        # a downloaded track reaches its Hub playlist through the anchor of `pending_playlist_adds`
        tasks.append(asyncio.create_task(playlist_adds_loop(), name="playlist_adds"))
        await embedding_jobs.startup_backfill()
    log.info("hub started")
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        await pool.stop()
        await listen.reset()
        from app import storage as storage_layer

        storage_layer.reset()
        await wave.reset()
        await smart.reset()
        await svc.stop()
        await db.dispose()


def create_app() -> FastAPI:
    from app.api import (
        admin,
        admin_oidc,
        admin_settings,
        admin_storage,
        auth,
        catalog,
        downloads,
        events,
        imports,
        insights,
        library,
        listen,
        media,
        mixes,
        playlists,
        plays,
        search,
        smart_shuffle,
        system,
        uploads,
        wave,
    )

    settings = get_settings()
    docs_enabled = not (settings.environment == "production" and not settings.enable_api_docs)
    allowed_hosts = ["*"]
    if settings.environment == "production" and settings.public_hub_url:
        from urllib.parse import urlsplit

        hosts = ["localhost", "127.0.0.1"]
        for url in (settings.public_hub_url, settings.hub_internal_url):
            host = urlsplit(url).hostname if url else None
            if host and host not in hosts:
                hosts.insert(0, host)
        allowed_hosts = hosts

    app = FastAPI(
        title="Weaver Hub",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/api/docs" if docs_enabled else None,
        openapi_url="/api/openapi.json" if docs_enabled else None,
        redoc_url=None,
    )
    from starlette.middleware.trustedhost import TrustedHostMiddleware

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.exception_handler(OidcError)
    async def _oidc_error(_request: Request, exc: OidcError) -> JSONResponse:
        """An OIDC step failed: the provider's error becomes the API's Russian `detail` with its status."""
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})

    from app.mixes.embedder import EmbedderSpaceExpired

    @app.exception_handler(EmbedderSpaceExpired)
    async def _stale_space(_request: Request, exc: EmbedderSpaceExpired) -> JSONResponse:
        """An expired sound-vector space snapshot is a 409 `stale_space` with the current space identity."""
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        """Admin settings errors stay Russian `{"detail": "<строка>"}`; other endpoints keep their format."""
        if request.url.path.startswith(("/api/admin/settings", "/api/admin/oidc", "/api/admin/storage")):
            return JSONResponse(status_code=422, content={"detail": "Неверные данные запроса"})
        if request.url.path.startswith("/api/assistant/"):
            for err in exc.errors():
                if err.get("type") in ("string_too_long", "too_long"):
                    if "messages" in [str(x) for x in err.get("loc", ())]:
                        return JSONResponse(
                            status_code=400, content={"detail": "В одном сообщении не больше 5000 символов"}
                        )
                    return JSONResponse(status_code=400, content={"detail": "Слишком много сообщений или полей"})
        return await request_validation_exception_handler(request, exc)

    for r in (
        auth.router,
        search.router,
        catalog.router,
        downloads.router,
        listen.router,
        library.router,
        media.router,
        uploads.router,
        playlists.router,
        plays.router,
        mixes.router,
        wave.router,
        smart_shuffle.router,
        imports.router,
        events.router,
        system.router,
        admin.router,
        admin_settings.router,
        admin_oidc.router,
        admin_storage.router,
        insights.router,
    ):
        app.include_router(r)
    try:
        from app.api import assistant

        app.include_router(assistant.router)
    except ImportError:
        pass

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "Внутренняя ошибка сервера"}, status_code=500)

    @app.middleware("http")
    async def body_limit_and_csrf(request: Request, call_next):
        current = get_settings()
        limit = body_limit_for(request, current)
        if limit is not None:
            declared = request.headers.get("content-length")
            if declared:
                try:
                    if int(declared) > limit:
                        return JSONResponse({"detail": "Слишком большое тело запроса"}, status_code=413)
                except ValueError:
                    pass
        path = request.url.path
        if request.method in MUTATING_METHODS and path.startswith("/api/"):
            ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
            # cookie-authenticated state changes require a same-origin Origin/Referer
            if not origin_allowed(request, current):
                if request.cookies or path.startswith("/api/admin/"):
                    return JSONResponse({"detail": "Запрос с чужого сайта отклонён"}, status_code=403)
            multipart = ctype.startswith("multipart/form-data")
            exempt = is_multipart_exempt(path) and (multipart or request.method == "DELETE")
            if path in MULTIPART_PATHS or path.startswith("/api/library/albums/"):
                exempt = True
            if (
                not multipart
                and not exempt
                and ctype
                and not wants_json(request)
                and path
                not in (
                    "/api/auth/logout",
                    "/api/auth/refresh",
                )
            ):
                return JSONResponse({"detail": "Ожидается Content-Type: application/json"}, status_code=415)
        return await call_next(request)

    @app.middleware("http")
    async def security_headers_and_no_store(request: Request, call_next):
        response = await call_next(request)
        current = get_settings()
        path = request.url.path
        for k, v in security_headers_for(path).items():
            response.headers.setdefault(k, v)
        if is_https(request, current):
            response.headers.setdefault(HSTS_HEADER, HSTS_VALUE)
        if path.startswith(("/api/admin/", "/api/auth/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(TrustedProxyMiddleware)

    @app.get("/admin", include_in_schema=False)
    async def admin_root():
        if not (get_settings().admin_static_dir / "index.html").is_file():
            return JSONResponse({"detail": "Админ-панель не собрана"}, status_code=404)
        return RedirectResponse("/admin/", status_code=308)

    @app.get("/admin/assets/{path:path}", include_in_schema=False)
    async def admin_assets(path: str):
        admin_static = get_settings().admin_static_dir
        if not (admin_static / "index.html").is_file():
            return JSONResponse({"detail": "Админ-панель не собрана"}, status_code=404)
        root = (admin_static / "assets").resolve()
        f = (root / path).resolve()
        if not path or root not in f.parents or not f.is_file():
            return JSONResponse({"detail": "Файл не найден"}, status_code=404)
        return FileResponse(f)

    @app.get("/admin/{path:path}", include_in_schema=False)
    async def admin_spa(path: str):
        admin_static = get_settings().admin_static_dir
        index = admin_static / "index.html"
        if not index.is_file():
            return JSONResponse({"detail": "Админ-панель не собрана"}, status_code=404)
        if path:
            root = admin_static.resolve()
            f = (admin_static / path).resolve()
            if root in f.parents and f.is_file():
                return FileResponse(f)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    static = get_settings().static_dir
    if (static / "index.html").is_file():
        if (static / "assets").is_dir():
            app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Не найдено"}, status_code=404)
            f = (static / path).resolve()
            if path and f.is_file() and static.resolve() in f.parents:
                headers = {"Cache-Control": "no-cache"} if f.name in ("sw.js", "manifest.webmanifest") else None
                return FileResponse(f, headers=headers)
            return FileResponse(static / "index.html", headers={"Cache-Control": "no-cache"})

    return app


app = create_app()
