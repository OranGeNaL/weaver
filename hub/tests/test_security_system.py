"""System security: headers/CSP/HSTS/docsthur, health cache, backups, capability."""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import httpx
import pytest

from tests.support import app_client


async def test_security_headers_csp_pwa_and_admin(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app, login=None) as c:
        r = await c.get("/")
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            assert "Content-Security-Policy" in r.headers
            assert r.headers["X-Content-Type-Options"] == "nosniff"
            assert r.headers["X-Frame-Options"] == "DENY"
        r = await c.get("/admin/")
        if r.status_code == 200 and "text/html" in r.headers.get("content-type", ""):
            assert "Content-Security-Policy" in r.headers
            csp = r.headers["Content-Security-Policy"]
            assert "img-src 'self' data:" in csp
            assert "media-src 'self'" in csp
            assert "media-src 'none'" not in csp
            assert r.headers["Referrer-Policy"] == "no-referrer"


def test_admin_csp_allows_only_self_media():
    from app.http_security import ADMIN_CSP

    assert "media-src 'self';" in ADMIN_CSP
    assert "media-src 'none'" not in ADMIN_CSP
    assert "img-src 'self' data:;" in ADMIN_CSP
    media_directive = next(part.strip() for part in ADMIN_CSP.split(";") if part.strip().startswith("media-src"))
    assert media_directive == "media-src 'self'"
    assert "http://" not in ADMIN_CSP and "https://" not in ADMIN_CSP


async def test_hsts_when_https(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("PUBLIC_HUB_URL", "https://hub.test")
    monkeypatch.setenv("JWT_SIGNING_KEY", "x" * 40)
    monkeypatch.setenv("HUB_SECRET_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("MUSIC_ROOT", str(tmp_path / "m"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "d"))
    monkeypatch.setenv("CONFIG_FILE", str(tmp_path / "none.yaml"))
    from app import config
    from app.main import create_app

    config.get_settings.cache_clear()
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://hub.test") as c:
        r = await c.get("/api/docs")
        assert r.headers.get("Strict-Transport-Security")
    config.get_settings.cache_clear()


async def test_docs_disabled_in_production(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    env = {
        "ENVIRONMENT": "production",
        "PUBLIC_HUB_URL": "https://hub.test",
        "MEDIA_BLOB_TOKEN": "random-media-token",
        "EMBEDDER_TOKEN": "random-embedder-token",
        "BACKUP_AGE_RECIPIENT": "age1test",
        "S3_ACCESS_KEY": "realaccess",
        "S3_SECRET_KEY": "realsecret",
        "DATABASE_URL": "postgresql+asyncpg://hub:strongpass@postgres:5432/hub",
        "JWT_SIGNING_KEY": "x" * 40,
        "HUB_SECRET_KEY": Fernet.generate_key().decode(),
        "MUSIC_ROOT": str(tmp_path / "m"),
        "DATA_DIR": str(tmp_path / "d"),
        "CONFIG_FILE": str(tmp_path / "none.yaml"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app import config
    from app.main import create_app

    config.get_settings.cache_clear()
    try:
        app = create_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub.test") as c:
            assert (await c.get("/api/docs")).status_code == 404
            assert (await c.get("/api/openapi.json")).status_code == 404
    finally:
        config.get_settings.cache_clear()


async def test_healthz_uses_cached_storage_no_head_bucket_per_request(hub_env, monkeypatch):
    from app.api import system

    system.reset_storage_health_cache()
    calls = 0

    async def fake_status() -> dict:
        nonlocal calls
        calls += 1
        return {"backend": "fs", "available": True}

    monkeypatch.setattr(system.storage, "status", fake_status)
    a = await system._storage_status()
    b = await system._storage_status()
    assert a == b and calls == 1
    await system._storage_status(fresh=True)
    assert calls == 2
    system.reset_storage_health_cache()


def test_healthz_capability_library_admin_edit_v1():
    from app.api.schemas import HealthOut

    assert "library_admin_edit_v1" in HealthOut(ok=True).capabilities


def test_backup_no_password_in_argv_or_logs(hub_env, monkeypatch):
    from app import housekeeping
    from app.config import get_settings

    backups = get_settings().backups_dir / "hub"
    backups.mkdir(parents=True, exist_ok=True)
    seen: list[tuple[list[str], dict]] = []

    def fake_run(args: list[str], **kwargs):
        seen.append((args, kwargs))
        out = Path(args[args.index("--file") + 1])
        out.write_bytes(b"dump")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(housekeeping.subprocess, "run", fake_run)
    dest = housekeeping.backup_hub_db()
    assert dest is not None and dest.exists()
    args, kwargs = seen[0]
    assert not any(":hub@" in a for a in args)
    assert kwargs["env"]["PGPASSWORD"] == "hub"
    assert (backups.stat().st_mode & 0o777) == 0o700
    assert (dest.stat().st_mode & 0o777) == 0o600


def test_backup_age_encrypt_decrypt_mock(hub_env, monkeypatch, tmp_path):
    from app import housekeeping
    from app.config import get_settings

    ident = tmp_path / "age.key"
    ident.write_text("AGE-SECRET-KEY-TEST")
    monkeypatch.setenv("BACKUP_AGE_RECIPIENT", "age1testrecipient")
    monkeypatch.setenv("BACKUP_AGE_IDENTITY", str(ident))
    get_settings.cache_clear()
    monkeypatch.setattr(housekeeping.shutil, "which", lambda name: "/usr/bin/age" if name == "age" else None)
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs):
        calls.append(args)
        if args[0] == "pg_dump":
            return subprocess.CompletedProcess(args, 0, stdout=b"PGDUMPDATA", stderr=b"")
        if args[0] == "age":
            out = Path(args[args.index("-o") + 1])
            out.write_bytes(b"ENCRYPTED")
            return subprocess.CompletedProcess(args, 0)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(housekeeping.subprocess, "run", fake_run)
    dest = housekeeping.backup_hub_db()
    assert dest is not None and dest.name.endswith(".dump.enc")
    assert dest.read_bytes() == b"ENCRYPTED"
    assert any(c[0] == "age" for c in calls)
    assert get_settings().backup_age_recipient == "age1testrecipient"
    get_settings.cache_clear()


async def test_json_body_limit_413(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.security.max_json_body_mb = 0
        r = await c.post("/api/star", json={"uids": ["x"]})
        assert r.status_code == 413

        async def chunks():
            yield b'{"uids": ["x"]}'

        r = await c.post("/api/star", content=chunks(), headers={"content-type": "application/json"})
        assert r.status_code == 413


async def test_multipart_stream_limit_413(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.assistant.max_request_mb = 0
        r = await c.post(
            "/api/assistant/tasks",
            files={"images": ("a.png", b"x" * 100, "image/png")},
            data={"text": "hi"},
        )
        assert r.status_code == 413


async def test_trusted_proxy_forwarded_proto_and_wildcard_rejected(hub_env):
    import httpx

    from app.config import get_settings
    from app.main import _validate_secrets, create_app

    app = create_app()
    untrusted = httpx.ASGITransport(app=app, client=("203.0.113.5", 1234))
    async with httpx.AsyncClient(transport=untrusted, base_url="http://hub.test") as c:
        r = await c.get("/api/auth/options", headers={"x-forwarded-proto": "https"})
        assert "strict-transport-security" not in {k.lower() for k in r.headers}
    trusted = httpx.ASGITransport(app=app, client=("127.0.0.1", 1234))
    async with httpx.AsyncClient(transport=trusted, base_url="http://hub.test") as c:
        r = await c.get("/api/auth/options", headers={"x-forwarded-proto": "https"})
        assert "strict-transport-security" in {k.lower() for k in r.headers}

    monkeypatch_settings = get_settings()
    monkeypatch_settings.trusted_forwarded_ips = "*"
    try:
        with pytest.raises(RuntimeError):
            _validate_secrets(monkeypatch_settings)
    finally:
        monkeypatch_settings.trusted_forwarded_ips = "127.0.0.1"


async def test_allowed_hosts_includes_hub_internal_url(monkeypatch, tmp_path):
    from cryptography.fernet import Fernet

    env = {
        "ENVIRONMENT": "production",
        "PUBLIC_HUB_URL": "https://hub.test",
        "HUB_INTERNAL_URL": "http://hub:8080",
        "MEDIA_BLOB_TOKEN": "random-media-token",
        "EMBEDDER_TOKEN": "random-embedder-token",
        "BACKUP_AGE_RECIPIENT": "age1test",
        "S3_ACCESS_KEY": "realaccess",
        "S3_SECRET_KEY": "realsecret",
        "DATABASE_URL": "postgresql+asyncpg://hub:strongpass@postgres:5432/hub",
        "JWT_SIGNING_KEY": "x" * 40,
        "HUB_SECRET_KEY": Fernet.generate_key().decode(),
        "MUSIC_ROOT": str(tmp_path / "m"),
        "DATA_DIR": str(tmp_path / "d"),
        "CONFIG_FILE": str(tmp_path / "none.yaml"),
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    from app import config
    from app.main import create_app

    config.get_settings.cache_clear()
    try:
        app = create_app()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub:8080") as c:
            assert (await c.get("/api/auth/options", headers={"host": "hub:8080"})).status_code == 200
            assert (await c.get("/api/auth/options", headers={"host": "evil.test"})).status_code == 400
    finally:
        config.get_settings.cache_clear()


async def test_healthz_rate_limit(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app, login=None) as c:
        get_settings().cfg.security.healthz_limit = 1
        assert (await c.get("/healthz")).status_code == 200
        r = await c.get("/healthz")
        assert r.status_code == 429


def test_backup_permissions_700_600(hub_env, monkeypatch):
    from app import housekeeping
    from app.config import get_settings

    def fake_run(args: list[str], **kwargs):
        out = Path(args[args.index("--file") + 1])
        out.write_bytes(b"dump")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(housekeeping.subprocess, "run", fake_run)
    dest = housekeeping.backup_hub_db()
    assert dest is not None
    assert ((get_settings().backups_dir / "hub").stat().st_mode & 0o777) == 0o700
    assert (dest.stat().st_mode & 0o777) == 0o600


def test_backup_error_log_hides_password(hub_env, monkeypatch, caplog):
    import logging

    from app import housekeeping
    from app.config import get_settings

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://hub:SUPERSECRETPW@localhost:5432/hub")
    get_settings.cache_clear()
    try:

        def fake_run(args: list[str], **kwargs):
            raise subprocess.CalledProcessError(1, args, stderr="boom")

        monkeypatch.setattr(housekeeping.subprocess, "run", fake_run)
        with caplog.at_level(logging.ERROR), pytest.raises(subprocess.CalledProcessError):
            housekeeping.backup_hub_db()
        assert "SUPERSECRETPW" not in caplog.text
    finally:
        get_settings.cache_clear()


async def test_housekeeping_cleans_rate_limits_and_assistant(hub_env, monkeypatch):
    from datetime import timedelta

    from app import housekeeping
    from app.config import get_settings
    from app.db import session_scope
    from app.models import RateLimit, utcnow

    old_dir = get_settings().data_dir / "assistant" / "777"
    old_dir.mkdir(parents=True, exist_ok=True)
    os.utime(old_dir, (time.time() - 48 * 3600, time.time() - 48 * 3600))
    async with session_scope() as s:
        s.add(
            RateLimit(
                key="old",
                window_started_at=utcnow() - timedelta(days=5),
                count=1,
                updated_at=utcnow() - timedelta(days=5),
            )
        )
    monkeypatch.setattr(housekeeping, "backup_hub_db", lambda: None)

    async def noop(*a, **k):
        return None

    monkeypatch.setattr(housekeeping, "smoke_test_providers", noop)
    from app import accounts as accounts_mod
    from app import storage as storage_mod
    from app import tokens as tokens_mod
    from app.api import uploads as uploads_api
    from app.library import reconcile
    from app.storage import gc as storage_gc

    async def fake_gc(_days):
        return {}

    monkeypatch.setattr(storage_gc, "gc_tracks_and_blobs", fake_gc)
    monkeypatch.setattr(uploads_api, "purge_stale_uploads", lambda *a, **k: 0)

    async def fake_purge():
        return 0

    monkeypatch.setattr(accounts_mod, "purge_email_codes", fake_purge)

    async def fake_pass(s):
        return 0

    monkeypatch.setattr(tokens_mod, "purge_expired", fake_pass)

    async def fake_reconcile(s):
        return {}

    monkeypatch.setattr(reconcile, "catalog_reconcile", fake_reconcile)

    class _Cache:
        async def evict(self):
            return 0

    monkeypatch.setattr(storage_mod, "cache", lambda: _Cache())
    await housekeeping.run_daily()
    async with session_scope() as s:
        assert (await s.get(RateLimit, "old")) is None
    assert not old_dir.exists()
