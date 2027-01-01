"""Serving `/admin/` without touching PWA, API, `/app/*`, `/healthz` or `/share-target`, and the migration roundtrip."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.util.exc import CommandError
from sqlalchemy import inspect

HUB_ROOT = Path(__file__).resolve().parent.parent


def _libpq(url: str) -> str:
    return "postgresql://" + url.split("://", 1)[1]


@pytest.fixture
def static_dirs(tmp_path, monkeypatch):
    pwa = tmp_path / "pwa"
    (pwa / "assets").mkdir(parents=True)
    (pwa / "index.html").write_text("<html><body>PWA INDEX</body></html>", encoding="utf-8")
    (pwa / "assets" / "app.js").write_text("console.log('pwa')", encoding="utf-8")
    (pwa / "sw.js").write_text("self.addEventListener('fetch', () => {})", encoding="utf-8")
    (pwa / "manifest.webmanifest").write_text('{"name":"Weaver"}', encoding="utf-8")

    admin = tmp_path / "admin"
    (admin / "assets").mkdir(parents=True)
    (admin / "index.html").write_text("<html><body>ADMIN INDEX</body></html>", encoding="utf-8")
    (admin / "assets" / "main.js").write_text("console.log('admin')", encoding="utf-8")

    monkeypatch.setenv("STATIC_DIR", str(pwa))
    monkeypatch.setenv("ADMIN_STATIC_DIR", str(admin))
    from app import config

    config.get_settings.cache_clear()
    return pwa, admin


@pytest.fixture
async def client(hub_env, static_dirs) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://hub.test") as c:
            yield c


async def test_admin_routes_are_served_before_pwa_catch_all(client):
    r = await client.get("/admin", follow_redirects=False)
    assert r.status_code == 308 and r.headers["location"] == "/admin/"

    r = await client.get("/admin/")
    assert r.status_code == 200 and "ADMIN INDEX" in r.text
    r = await client.get("/admin/settings")
    assert r.status_code == 200 and "ADMIN INDEX" in r.text
    r = await client.get("/admin/settings/history")
    assert r.status_code == 200 and "ADMIN INDEX" in r.text

    r = await client.get("/admin/assets/main.js")
    assert r.status_code == 200 and r.text == "console.log('admin')"

    r = await client.get("/admin/assets/missing.js")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert "Файл не найден" in r.json()["detail"]
    assert "ADMIN INDEX" not in r.text

    # PWA and its assets/fallback are untouched
    r = await client.get("/")
    assert r.status_code == 200 and "PWA INDEX" in r.text
    r = await client.get("/some/client/route")
    assert r.status_code == 200 and "PWA INDEX" in r.text
    r = await client.get("/assets/app.js")
    assert r.status_code == 200 and "pwa" in r.text
    for name in ("sw.js", "manifest.webmanifest"):
        r = await client.get(f"/{name}")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"

    # API, health, Android contract and share target keep their behavior
    r = await client.get("/api/unknown")
    assert r.status_code == 404 and r.json()["detail"] == "Не найдено"
    r = await client.get("/api/admin/settings")
    assert r.status_code == 401 and isinstance(r.json()["detail"], str)
    r = await client.get("/api/admin/users")
    assert r.status_code == 401
    r = await client.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = await client.get("/app/latest.json")
    assert r.status_code == 404 and "сборки" in r.json()["detail"]
    r = await client.post("/share-target", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/#/login?next=share"


async def test_missing_admin_build_returns_404_and_keeps_pwa_working(client, tmp_path, monkeypatch):
    from app.config import get_settings

    empty = tmp_path / "no_admin_build"
    empty.mkdir()
    monkeypatch.setattr(get_settings(), "admin_static_dir", empty)

    for path in ("/admin", "/admin/", "/admin/settings", "/admin/assets/main.js"):
        r = await client.get(path, follow_redirects=False)
        assert r.status_code == 404, path
        assert "Админ-панель не собрана" in r.json()["detail"]
        assert "PWA INDEX" not in r.text

    r = await client.get("/")
    assert r.status_code == 200 and "PWA INDEX" in r.text
    r = await client.get("/healthz")
    assert r.status_code == 200 and r.json()["ok"] is True


async def test_migration_upgrade_downgrade_upgrade_roundtrip(db_url, tmp_path):
    from app import db

    url = db.sync_database_url(db_url)
    cfg = Config(str(HUB_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(HUB_ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False

    before_both = "k1a8f4e6c0b5"  # common base of embedding_vector_store and instance_settings
    engine = sa.create_engine(url)
    try:
        command.upgrade(cfg, "head")
        # The newest head is the security hardening migration; -1 drops its new objects only.
        command.downgrade(cfg, "-1")
        tables = set(inspect(engine).get_table_names())
        assert not {"rate_limits", "library_audit"} & tables
        assert {"oidc_providers", "oidc_providers_state", "oidc_provider_history"} <= tables
        assert {"instance_settings_state", "instance_settings_overrides", "instance_settings_history"} <= tables
        command.upgrade(cfg, "head")
        # The merge revision m4a7d2e9c1b3 has two parents; a relative -1 walk is ambiguous by design.
        command.downgrade(cfg, "m4a7d2e9c1b3")
        with pytest.raises(CommandError, match="Ambiguous walk"):
            command.downgrade(cfg, "-1")
        # The documented rollback command targets the common base explicitly and reverts both branches.
        ext_marker = None
        with engine.connect() as conn:
            ext_marker = conn.execute(
                sa.text("SELECT obj_description(oid, 'pg_extension') FROM pg_extension WHERE extname = 'vector'")
            ).scalar_one_or_none()
        if ext_marker == "weaver:created-by-l2b9a5f7d1c6":
            # an externally installed extension has no marker; downgrade must not drop it
            with engine.begin() as conn:
                conn.execute(sa.text("COMMENT ON EXTENSION vector IS 'external-install'"))
        command.downgrade(cfg, before_both)
        if ext_marker is not None:
            with engine.connect() as conn:
                assert (
                    conn.execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'vector'")).scalar_one_or_none()
                    == 1
                )
        tables = set(inspect(engine).get_table_names())
        assert (
            not {
                "instance_settings_state",
                "instance_settings_overrides",
                "instance_settings_history",
                "embedding_spaces",
                "embeddings",
            }
            & tables
        )
        assert {"users", "tracks", "play_events"} <= tables

        command.upgrade(cfg, "head")
        tables = set(inspect(engine).get_table_names())
        assert {"instance_settings_state", "instance_settings_overrides", "instance_settings_history"} <= tables
        assert {"oidc_providers", "oidc_providers_state", "oidc_provider_history"} <= tables
        with engine.connect() as conn:
            row = conn.execute(sa.text("SELECT id, revision FROM instance_settings_state ORDER BY id")).all()
        assert row == [(1, 0)]
        with engine.connect() as conn:
            oidc_row = conn.execute(sa.text("SELECT id, revision FROM oidc_providers_state ORDER BY id")).all()
        assert oidc_row == [(1, 0)]
        names = {index["name"] for index in inspect(engine).get_indexes("instance_settings_history")}
        assert "ix_instance_settings_history_revision" in names
        oidc_names = {index["name"] for index in inspect(engine).get_indexes("oidc_provider_history")}
        assert "ix_oidc_provider_history_revision" in oidc_names

        # existing tables are untouched: a repeated upgrade is a no-op
        command.upgrade(cfg, "head")
        command.downgrade(cfg, before_both)
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
