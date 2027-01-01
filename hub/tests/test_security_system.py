"""System security: headers/CSP/HSTS/docsthur, health cache, backups, capability."""

from __future__ import annotations

import subprocess
from pathlib import Path

import httpx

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
            assert "img-src 'self' data:" in r.headers["Content-Security-Policy"]
            assert r.headers["Referrer-Policy"] == "no-referrer"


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
