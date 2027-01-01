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
