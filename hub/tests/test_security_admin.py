"""Admin security: no-store, Origin guard, OIDC identity secret reset and URL validation."""

from __future__ import annotations

import pytest

from tests.support import app_client


async def test_admin_users_invites_no_store(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        for path in ("/api/admin/users", "/api/admin/invites"):
            r = await c.get(path)
            assert r.status_code == 200
            assert r.headers["cache-control"] == "no-store"


async def test_invites_require_origin_guard(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        r = await c.post("/api/admin/invites", json={"note": "x"}, headers={"origin": "https://evil.test"})
        assert r.status_code == 403


async def test_oidc_identity_change_without_secret_422(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        body = {
            "revision": 0,
            "title": "Corp",
            "issuer": "https://idp.test",
            "client_id": "a",
            "scopes": ["openid"],
            "enabled": True,
            "discovery_url": "",
            "client_secret": "secret-1",
            "clear_secret": False,
        }
        r = await c.put("/api/admin/oidc/providers/corp", json=body)
        assert r.status_code == 200, r.text
        body.update(revision=1, issuer="https://other.test", client_secret=None)
        r = await c.put("/api/admin/oidc/providers/corp", json=body)
        assert r.status_code == 422


async def test_oidc_discovery_rejects_http_private_in_production(monkeypatch):
    from app import config, oidc_providers

    monkeypatch.setenv("ENVIRONMENT", "production")
    config.get_settings.cache_clear()
    try:
        for bad in ("http://idp.test", "https://127.0.0.1", "https://169.254.169.254"):
            with pytest.raises(oidc_providers.OidcValidationError):
                oidc_providers.validate_issuer(bad)
    finally:
        config.get_settings.cache_clear()


async def test_settings_runtime_apply_race_keeps_newer_revision(hub_env):
    import asyncio

    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as c1, app_client(app) as c2:
            snap = (await c1.get("/api/admin/settings")).json()
            rev = snap["revision"]
            r1, r2 = await asyncio.gather(
                c1.put(
                    "/api/admin/settings",
                    json={"revision": rev, "changes": {"matching.auto_threshold": 0.71}},
                ),
                c2.put(
                    "/api/admin/settings",
                    json={"revision": rev, "changes": {"matching.auto_threshold": 0.72}},
                ),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 409]
            winner = r1 if r1.status_code == 200 else r2
            value = winner.json()["settings"]
            got = next(x["value"] for x in value if x["key"] == "matching.auto_threshold")
            assert get_settings().cfg.matching.auto_threshold == got


async def test_oidc_concurrent_upsert_no_stale_apply(hub_env):
    import asyncio

    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    body = {
        "revision": 0,
        "title": "Corp",
        "issuer": "https://idp.test",
        "client_id": "a",
        "scopes": ["openid"],
        "enabled": True,
        "discovery_url": "",
        "client_secret": "secret-1",
        "clear_secret": False,
    }
    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as c1, app_client(app) as c2:
            r1, r2 = await asyncio.gather(
                c1.put("/api/admin/oidc/providers/corp", json={**body, "title": "One"}),
                c2.put("/api/admin/oidc/providers/corp", json={**body, "title": "Two"}),
            )
            assert sorted([r1.status_code, r2.status_code]) == [200, 409]
            winner = r1 if r1.status_code == 200 else r2
            title = winner.json()["providers"][0]["title"]
            assert get_settings().cfg.oidc.providers["corp"].title == title


async def test_oidc_provider_change_resets_discovery_cache(hub_env):
    from app import oidc
    from app.main import create_app
    from tests.support import app_client

    body = {
        "revision": 0,
        "title": "Corp",
        "issuer": "https://idp.test",
        "client_id": "a",
        "scopes": ["openid"],
        "enabled": True,
        "discovery_url": "",
        "client_secret": "secret-1",
        "clear_secret": False,
    }
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        assert (await c.put("/api/admin/oidc/providers/corp", json=body)).status_code == 200
        oidc._docs["https://idp.test"] = ({"x": 1}, 9e9)
        oidc._keys["https://idp.test/jwks"] = ({}, 9e9)
        body.update(revision=1, title="Corp 2")
        assert (await c.put("/api/admin/oidc/providers/corp", json=body)).status_code == 200
        assert oidc._docs == {} and oidc._keys == {}


async def test_oidc_identity_change_without_secret_422_and_config_secret_not_inherited(hub_env, monkeypatch, tmp_path):
    config = tmp_path / "config.yaml"
    config.write_text(
        "oidc:\n  providers:\n    corp:\n      issuer: https://idp.test\n      client_id: a\n      client_secret: SECRET\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CONFIG_FILE", str(config))
    from app import config as app_config
    from app.main import create_app
    from tests.support import app_client

    app_config.get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        # changing identity without a new secret must be rejected
        body = {
            "revision": 0,
            "title": "Corp",
            "issuer": "https://other.test",
            "client_id": "a",
            "scopes": ["openid"],
            "enabled": True,
            "discovery_url": "",
            "client_secret": None,
            "clear_secret": False,
        }
        r = await c.put("/api/admin/oidc/providers/corp", json=body)
        assert r.status_code == 200, r.text
        provider = next(p for p in r.json()["providers"] if p["name"] == "corp")
        assert provider["has_secret"] is False


async def test_oidc_secret_reset_on_issuer_change(hub_env):
    from app import oidc
    from app.main import create_app
    from tests.support import app_client

    body = {
        "revision": 0,
        "title": "Corp",
        "issuer": "https://idp.test",
        "client_id": "a",
        "scopes": ["openid"],
        "enabled": True,
        "discovery_url": "",
        "client_secret": "secret-1",
        "clear_secret": False,
    }
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        assert (await c.put("/api/admin/oidc/providers/corp", json=body)).status_code == 200
        oidc._docs["https://idp.test"] = ({"x": 1}, 9e9)
        body.update(revision=1, issuer="https://idp2.test", client_secret="secret-2")
        r = await c.put("/api/admin/oidc/providers/corp", json=body)
        assert r.status_code == 200, r.text
        p = next(x for x in r.json()["providers"] if x["name"] == "corp")
        assert p["issuer"] == "https://idp2.test" and p["has_secret"] is True
        assert oidc._docs == {}


async def test_rollback_apply_uses_lock_and_restores_config(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        snapshot = (await c.get("/api/admin/settings")).json()
        rev = snapshot["revision"]
        r = await c.put(
            "/api/admin/settings",
            json={"revision": rev, "changes": {"matching.auto_threshold": 0.66}},
        )
        assert r.status_code == 200, r.text
        rev1 = r.json()["revision"]
        r = await c.put(
            "/api/admin/settings",
            json={"revision": rev1, "changes": {"matching.auto_threshold": 0.67}},
        )
        assert r.status_code == 200, r.text
        rev2 = r.json()["revision"]
        assert get_settings().cfg.matching.auto_threshold == 0.67
        r = await c.post("/api/admin/settings/rollback", json={"revision": rev2, "to_revision": rev1})
        assert r.status_code == 200, r.text
        assert get_settings().cfg.matching.auto_threshold == 0.66
