"""Admin OIDC providers: access guards, validation, encrypted write-only secrets, priority, runtime apply, audit."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.support import app_client

CONFIG_SECRET = "CONFIG_OIDC_SECRET_123"
NEW_SECRET = "ADMIN_OIDC_SECRET_456"
OTHER_SECRET = "ADMIN_OIDC_SECRET_789"

CONFIG_YAML = f"""
oidc:
  providers:
    fake:
      issuer: https://idp.test
      client_id: hub-client
      client_secret: {CONFIG_SECRET}
      title: Fake
    disabled_cfg:
      issuer: https://disabled.test
      client_id: cid
      enabled: false
"""


def _body(revision: int = 0, **over: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "revision": revision,
        "title": "Corp",
        "issuer": "https://idp.corp.test",
        "client_id": "corp-client",
        "scopes": ["openid", "email", "profile"],
        "enabled": True,
        "discovery_url": "",
        "client_secret": None,
        "clear_secret": False,
        "comment": None,
    }
    data.update(over)
    return data


def _by_name(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in payload["providers"]}


@pytest.fixture
async def env(hub_env, monkeypatch, tmp_path) -> AsyncIterator[dict[str, Any]]:
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG_YAML, encoding="utf-8")
    monkeypatch.setenv("CONFIG_FILE", str(config))
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "")

    from app import config as app_config
    from app.main import create_app

    app_config.get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)

        def client() -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=transport, base_url="http://hub.test")

        async with app_client(app) as admin:
            yield {"admin": admin, "client": client, "app": app, "config": config}


async def _regular(env: dict[str, Any], username: str = "anna", password: str = "SecretPass-2027!") -> tuple[str, str]:
    inv = (await env["admin"].post("/api/admin/invites", json={"note": username})).json()
    async with env["client"]() as c:
        r = await c.post("/api/auth/register", json={"code": inv["code"], "username": username, "password": password})
        assert r.status_code == 200, r.text
    return username, password


def _options_names(payload: dict[str, Any]) -> list[str]:
    return [p["name"] for p in payload.get("oidc_providers", [])]


# --- access and guards -----------------------------------------------------------------------


async def test_auth_access_guards_and_no_store(env):
    async with env["client"]() as anon:
        for method, path, body in (
            ("GET", "/api/admin/oidc/providers", None),
            ("GET", "/api/admin/oidc/providers/history", None),
            ("PUT", "/api/admin/oidc/providers/corp", _body()),
            ("DELETE", "/api/admin/oidc/providers/corp", {"revision": 0}),
        ):
            r = await anon.request(method, path, json=body)
            assert r.status_code == 401, (method, path, r.text)
            assert isinstance(r.json()["detail"], str)
            assert r.headers["cache-control"] == "no-store"

    username, password = await _regular(env)
    async with env["client"]() as user:
        await user.post("/api/auth/login", json={"username": username, "password": password})
        r = await user.get("/api/admin/oidc/providers")
        assert r.status_code == 403 and isinstance(r.json()["detail"], str)
        r = await user.put("/api/admin/oidc/providers/corp", json=_body())
        assert r.status_code == 403
        r = await user.get("/api/admin/oidc/providers/history")
        assert r.status_code == 403

    from app.db import session_scope
    from app.models import User

    async with session_scope() as s:
        admin = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
        admin.must_change_password = True
    try:
        assert (await env["admin"].get("/api/admin/oidc/providers")).status_code == 403
        assert (await env["admin"].put("/api/admin/oidc/providers/corp", json=_body())).status_code == 403
        assert (
            await env["admin"].request("DELETE", "/api/admin/oidc/providers/corp", json={"revision": 0})
        ).status_code == 403
    finally:
        async with session_scope() as s:
            admin = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
            admin.must_change_password = False

    r = await env["admin"].get("/api/admin/oidc/providers")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"

    r = await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(), headers={"Origin": "https://evil.test"})
    assert r.status_code == 403 and isinstance(r.json()["detail"], str)
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp", content='{"revision": 0}', headers={"Content-Type": "text/plain"}
    )
    assert r.status_code == 415
    r = await env["admin"].request(
        "DELETE", "/api/admin/oidc/providers/corp", json={"revision": 0}, headers={"Origin": "https://evil.test"}
    )
    assert r.status_code == 403
    r = await env["admin"].request(
        "DELETE", "/api/admin/oidc/providers/corp", content='{"revision": 0}', headers={"Content-Type": "text/plain"}
    )
    assert r.status_code == 415
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(client_secret=NEW_SECRET),
        headers={"Origin": "http://hub.test"},
    )
    assert r.status_code == 200, r.text


# --- list, validation, secrets ---------------------------------------------------------------


async def test_list_providers_without_secrets_and_empty_tables(env):
    r = await env["admin"].get("/api/admin/oidc/providers")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 0
    providers = _by_name(body)
    assert sorted(providers) == ["disabled_cfg", "fake"]
    fake = providers["fake"]
    assert fake["source"] == "config"
    assert fake["has_secret"] is True
    assert fake["enabled"] is True
    assert fake["valid"] is True and fake["error"] is None
    assert fake["issuer"] == "https://idp.test" and fake["client_id"] == "hub-client"
    assert fake["scopes"] == ["openid", "email", "profile"]
    assert providers["disabled_cfg"]["has_secret"] is False and providers["disabled_cfg"]["enabled"] is False
    assert CONFIG_SECRET not in r.text
    assert "client_secret_enc" not in r.text and "client_secret" not in r.text

    async with env["client"]() as c:
        opts = (await c.get("/api/auth/options")).json()
    assert _options_names(opts) == ["fake"]


def test_domain_validation_units():
    from app import oidc_providers as op

    assert op.validate_name("corp_1-a") == "corp_1-a"
    for bad in ("Google", "google", "", "_bad", "a" * 33, "bad.name", " bad"):
        with pytest.raises(op.OidcValidationError):
            op.validate_name(bad)
    assert op.validate_issuer("https://idp.test/") == "https://idp.test"
    for bad in ("", "ftp://idp.test", "idp.test", "https://idp.test/a b", "https://" + "a" * 510):
        with pytest.raises(op.OidcValidationError):
            op.validate_issuer(bad)
    assert op.validate_discovery_url("") == ""
    with pytest.raises(op.OidcValidationError):
        op.validate_discovery_url("/relative")
    assert op.validate_scopes(None) == ["openid", "email", "profile"]
    for bad_scopes in ([], ["email"], ["openid", "bad scope"], "openid", [""]):
        with pytest.raises(op.OidcValidationError):
            op.validate_scopes(bad_scopes)  # type: ignore[arg-type]
    assert op.validate_secret("", False) is None
    assert op.validate_secret("   ", False) is None
    assert op.validate_secret("secret", False) == "secret"
    with pytest.raises(op.OidcValidationError):
        op.validate_secret("secret", True)
    assert op.validate_secret("", True) is None
    with pytest.raises(op.OidcValidationError):
        op.validate_secret("x" * 4097, False)


async def test_invalid_input_is_422_and_changes_nothing(env):
    before = (await env["admin"].get("/api/admin/oidc/providers")).json()
    bad_cases: list[tuple[str, dict[str, Any]]] = [
        ("corp", _body(issuer="")),
        ("corp", _body(issuer="not-a-url")),
        ("corp", _body(issuer="ftp://idp.test")),
        ("corp", _body(issuer="https://idp.test/a b")),
        ("corp", _body(discovery_url="not-a-url")),
        ("corp", _body(client_id="")),
        ("corp", _body(title="x" * 129)),
        ("corp", _body(scopes=[])),
        ("corp", _body(scopes=["email", "profile"])),
        ("corp", _body(scopes=["openid", "bad scope"])),
        ("corp", _body(client_secret="x" * 4097)),
        ("corp", _body(client_secret=NEW_SECRET, clear_secret=True)),
        ("corp", _body(comment="x" * 501)),
        ("Google", _body()),
        ("google", _body()),
        ("bad.name", _body()),
    ]
    for name, body in bad_cases:
        r = await env["admin"].put(f"/api/admin/oidc/providers/{name}", json=body)
        assert r.status_code == 422, (name, body, r.text)
        assert isinstance(r.json()["detail"], str) and (
            "Поле" in r.json()["detail"] or "Комментарий" in r.json()["detail"]
        ), r.text
        assert r.headers["cache-control"] == "no-store"
    after = (await env["admin"].get("/api/admin/oidc/providers")).json()
    assert after["revision"] == before["revision"] == 0
    assert _by_name(after) == _by_name(before)
    assert (await env["admin"].get("/api/admin/oidc/providers/history")).json() == []


async def test_create_encrypts_secret_and_applies_runtime_without_leaks(env, caplog):
    from cryptography.fernet import Fernet

    from app import oidc
    from app.db import session_scope
    from app.models import OidcProvider
    from app.security import decrypt

    with caplog.at_level(logging.DEBUG):
        r = await env["admin"].put(
            "/api/admin/oidc/providers/corp",
            json=_body(client_secret=NEW_SECRET, comment="первый провайдер"),
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["revision"] == 1
        corp = _by_name(body)["corp"]
        assert corp["source"] == "override" and corp["has_secret"] is True and corp["valid"] is True
        assert corp["title"] == "Corp" and corp["scopes"] == ["openid", "email", "profile"]
        assert corp["updated_by"] == "admin" and corp["updated_at"] is not None
        assert NEW_SECRET not in r.text
        assert "client_secret" not in r.text

        async with env["client"]() as c:
            opts = (await c.get("/api/auth/options")).json()
        assert "corp" in _options_names(opts)
        assert oidc.provider("corp").client_secret == NEW_SECRET

        async with session_scope() as s:
            row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "corp"))).scalar_one()
            ciphertext = row.client_secret_enc
            assert ciphertext and ciphertext != NEW_SECRET
            assert NEW_SECRET not in str(row.__dict__)
            assert decrypt(ciphertext) == NEW_SECRET
            assert isinstance(Fernet.decrypt, object)
        # an invalid token must not decrypt
        with pytest.raises(RuntimeError):
            decrypt("not-a-fernet-token")

        hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
        assert len(hist) == 1
        assert hist[0]["revision"] == 1 and hist[0]["action"] == "create"
        assert hist[0]["provider_name"] == "corp" and hist[0]["secret_action"] == "set"
        assert hist[0]["actor"]["username"] == "admin" and hist[0]["comment"] == "первый провайдер"
        assert NEW_SECRET not in str(hist) and ciphertext not in str(hist)
    assert NEW_SECRET not in caplog.text
    assert CONFIG_SECRET not in caplog.text


async def test_update_keeps_secret_then_explicit_clear_and_rotation(env):
    from app import oidc
    from app.db import session_scope
    from app.models import OidcProvider
    from app.security import decrypt

    r = await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(client_secret=NEW_SECRET))
    assert r.status_code == 200, r.text
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(revision=1, title="Corp 2", enabled=False, scopes=["openid", "profile"], client_secret=""),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 2
    corp = _by_name(body)["corp"]
    assert corp["title"] == "Corp 2" and corp["enabled"] is False and corp["has_secret"] is True
    assert _by_name(body)["corp"]["scopes"] == ["openid", "profile"]
    hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
    assert hist[0]["action"] == "update" and hist[0]["secret_action"] == "kept"
    assert "title" in hist[0]["changes"] and "client_id" not in hist[0]["changes"]
    async with session_scope() as s:
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "corp"))).scalar_one()
        assert row.client_secret_enc and decrypt(row.client_secret_enc) == NEW_SECRET

    # disabled provider is listed but not offered for sign-in
    async with env["client"]() as c:
        opts = (await c.get("/api/auth/options")).json()
    assert "corp" not in _options_names(opts)
    with pytest.raises(oidc.OidcError):
        oidc.provider("corp")

    # explicit clear removes the stored secret
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(revision=2, title="Corp 2", enabled=True, clear_secret=True),
    )
    assert r.status_code == 200, r.text
    assert _by_name(r.json())["corp"]["has_secret"] is False
    hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
    assert hist[0]["secret_action"] == "cleared"
    async with session_scope() as s:
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "corp"))).scalar_one()
        assert row.client_secret_enc is None

    # rotation replaces the secret
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(revision=3, title="Corp 2", client_secret=OTHER_SECRET),
    )
    assert r.status_code == 200 and _by_name(r.json())["corp"]["has_secret"] is True
    assert oidc.provider("corp").client_secret == OTHER_SECRET
    hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
    assert hist[0]["secret_action"] == "set"
    assert OTHER_SECRET not in str(hist)


async def test_override_priority_config_secret_copy_and_delete_returns_to_config(env):
    from app import oidc
    from app.db import session_scope
    from app.models import OidcProvider
    from app.security import decrypt

    # first override over config without a new secret copies the effective config secret encrypted
    r = await env["admin"].put(
        "/api/admin/oidc/providers/fake",
        json=_body(revision=0, title="Fake override", issuer="https://idp.test", client_id="hub-client"),
    )
    assert r.status_code == 200, r.text
    fake = _by_name(r.json())["fake"]
    assert fake["source"] == "override" and fake["title"] == "Fake override" and fake["has_secret"] is True
    async with session_scope() as s:
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "fake"))).scalar_one()
        assert row.client_secret_enc and CONFIG_SECRET not in row.client_secret_enc
        assert decrypt(row.client_secret_enc) == CONFIG_SECRET
    assert oidc.provider("fake").client_secret == CONFIG_SECRET

    # override secret wins over config secret
    r = await env["admin"].put(
        "/api/admin/oidc/providers/fake",
        json=_body(
            revision=1,
            title="Fake override",
            issuer="https://idp.test",
            client_id="hub-client",
            client_secret=NEW_SECRET,
        ),
    )
    assert r.status_code == 200
    assert oidc.provider("fake").client_secret == NEW_SECRET
    assert _by_name(r.json())["fake"]["title"] == "Fake override"

    # deleting override restores config provider and its secret
    r = await env["admin"].request("DELETE", "/api/admin/oidc/providers/fake", json={"revision": 2, "comment": "назад"})
    assert r.status_code == 200, r.text
    fake = _by_name(r.json())["fake"]
    assert fake["source"] == "config" and fake["title"] == "Fake" and fake["has_secret"] is True
    assert oidc.provider("fake").client_secret == CONFIG_SECRET
    async with session_scope() as s:
        assert (await s.execute(select(OidcProvider).where(OidcProvider.name == "fake"))).scalar_one_or_none() is None
    hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
    assert hist[0]["action"] == "delete" and hist[0]["provider_name"] == "fake"
    assert hist[0]["comment"] == "назад"

    # deleting a provider that has no override is 404 and changes nothing
    r = await env["admin"].request("DELETE", "/api/admin/oidc/providers/fake", json={"revision": 3})
    assert r.status_code == 404 and "не настроен" in r.json()["detail"]
    assert (await env["admin"].get("/api/admin/oidc/providers")).json()["revision"] == 3


async def test_config_enc_ciphertext_is_copied_as_is(env, monkeypatch):
    from app import oidc_providers as op
    from app.config import AppConfig, OidcCfg, OidcProviderCfg
    from app.db import session_scope
    from app.models import OidcProvider
    from app.security import encrypt

    enc = encrypt(CONFIG_SECRET)
    settings = __import__("app.config", fromlist=["get_settings"]).get_settings()
    base = AppConfig(
        oidc=OidcCfg(
            providers={"enc": OidcProviderCfg(issuer="https://enc.test", client_id="cid", client_secret_enc=enc)}
        )
    )
    # merge copies config ciphertext verbatim when creating the first override through the session helper
    async with session_scope() as s:
        # emulate the base config seen by domain helpers
        monkeypatch.setattr(op, "_base_config", lambda _settings: base)
        snapshot = await op.upsert_provider(
            s,
            name="enc",
            expected_revision=0,
            title="",
            issuer="https://enc.test",
            client_id="cid",
            scopes=None,
            enabled=True,
            discovery_url="",
            client_secret=None,
            clear_secret=False,
            comment=None,
            actor=(await s.execute(select(__import__("app.models", fromlist=["User"]).User).limit(1))).scalar_one(),
            settings=settings,
        )
        assert snapshot.revision == 1
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "enc"))).scalar_one()
        assert row.client_secret_enc == enc


# --- runtime, history, concurrency, corruption -----------------------------------------------


async def test_runtime_apply_settings_preserve_overlay_and_cache_reset(env):
    from app import oidc
    from app.config import get_settings
    from app.db import session_scope
    from app.models import InstanceSettingsState

    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(client_secret=NEW_SECRET, issuer="https://idp-a.test", client_id="cid-a"),
    )
    assert r.status_code == 200, r.text
    assert oidc.provider("corp").issuer == "https://idp-a.test"
    assert oidc.provider("corp").client_id == "cid-a"
    assert get_settings().cfg.oidc.providers["corp"].client_id == "cid-a"

    # seed discovery/JWKS caches: changing the provider must invalidate them
    oidc._docs["https://idp-a.test"] = ({"authorization_endpoint": "old"}, 10**12)
    oidc._keys["https://idp-a.test/jwks"] = ({}, 10**12)
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(
            revision=1,
            client_secret=NEW_SECRET,
            issuer="https://idp-b.test",
            client_id="cid-b",
            discovery_url="https://idp-b.test/.well-known/openid-configuration",
        ),
    )
    assert r.status_code == 200, r.text
    assert oidc._docs == {} and oidc._keys == {}
    assert oidc.provider("corp").issuer == "https://idp-b.test"
    assert oidc.provider("corp").discovery_url == "https://idp-b.test/.well-known/openid-configuration"

    # changing a normal instance setting does not lose the OIDC overlay
    async with session_scope() as s:
        state = await s.get(InstanceSettingsState, 1)
        if state is None:
            from app.models import InstanceSettingsState as State

            s.add(State(id=1, revision=0))
            await s.commit()
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.auto_threshold": 0.85}},
    )
    assert r.status_code == 200, r.text
    assert get_settings().cfg.oidc.providers["corp"].client_id == "cid-b"
    async with env["client"]() as c:
        opts = (await c.get("/api/auth/options")).json()
    assert "corp" in _options_names(opts)

    # disable and delete apply immediately
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(
            revision=2,
            title="Corp",
            issuer="https://idp-b.test",
            client_id="cid-b",
            enabled=False,
        ),
    )
    assert r.status_code == 200
    async with env["client"]() as c:
        opts = (await c.get("/api/auth/options")).json()
    assert "corp" not in _options_names(opts)
    r = await env["admin"].request("DELETE", "/api/admin/oidc/providers/corp", json={"revision": 3})
    assert r.status_code == 200
    async with env["client"]() as c:
        opts = (await c.get("/api/auth/options")).json()
    assert "corp" not in _options_names(opts)


async def test_history_pagination_and_no_secrets_in_db_or_logs(env, caplog):
    from app.db import session_scope
    from app.models import OidcProviderHistory

    with caplog.at_level(logging.DEBUG):
        assert (
            await env["admin"].put(
                "/api/admin/oidc/providers/corp", json=_body(client_secret=NEW_SECRET, comment="создан")
            )
        ).status_code == 200
        assert (
            await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(revision=1, title="Corp 2"))
        ).status_code == 200
        assert (
            await env["admin"].request(
                "DELETE", "/api/admin/oidc/providers/corp", json={"revision": 2, "comment": "удалён"}
            )
        ).status_code == 200
        hist_r = await env["admin"].get("/api/admin/oidc/providers/history")
        assert hist_r.status_code == 200 and hist_r.headers["cache-control"] == "no-store"
        hist = hist_r.json()
        assert [e["revision"] for e in hist] == [3, 2, 1]
        assert [e["action"] for e in hist] == ["delete", "update", "create"]
        assert hist[0]["comment"] == "удалён" and hist[0]["actor"]["username"] == "admin"
        assert hist[0]["secret_action"] == "cleared"
        assert hist[1]["secret_action"] == "kept"
        assert hist[2]["secret_action"] == "set"
        assert NEW_SECRET not in hist_r.text
        assert "client_secret_enc" not in hist_r.text

        page = (await env["admin"].get("/api/admin/oidc/providers/history?limit=1")).json()
        assert [e["revision"] for e in page] == [3]
        older = (await env["admin"].get("/api/admin/oidc/providers/history?limit=1&before=3")).json()
        assert [e["revision"] for e in older] == [2]
        assert (await env["admin"].get("/api/admin/oidc/providers/history?limit=0")).status_code == 422
        assert (await env["admin"].get("/api/admin/oidc/providers/history?limit=201")).status_code == 422
        assert (await env["admin"].get("/api/admin/oidc/providers/history?before=-1")).status_code == 422

    async with session_scope() as s:
        rows = list((await s.execute(select(OidcProviderHistory))).scalars())
        assert len(rows) == 3
        for row in rows:
            text = str(row.changes) + str(row.snapshot)
            assert NEW_SECRET not in text and CONFIG_SECRET not in text
            assert "client_secret_enc" not in text
            assert isinstance(row.snapshot["has_secret"], bool)
    assert NEW_SECRET not in caplog.text and CONFIG_SECRET not in caplog.text
    assert "corp" in caplog.text


async def test_concurrency_409_and_atomicity_on_error(env):
    c1 = env["client"]()
    c2 = env["client"]()
    async with c1, c2:
        for c in (c1, c2):
            assert (
                await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            ).status_code == 200
        r1, r2 = await asyncio.gather(
            c1.put("/api/admin/oidc/providers/corp", json=_body(revision=0, title="One", client_secret=NEW_SECRET)),
            c2.put("/api/admin/oidc/providers/corp", json=_body(revision=0, title="Two", client_secret=OTHER_SECRET)),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 409], (r1.text, r2.text)
        loser = r1 if r1.status_code == 409 else r2
        assert "обновите страницу" in loser.json()["detail"]

    body = (await env["admin"].get("/api/admin/oidc/providers")).json()
    assert body["revision"] == 1 and _by_name(body)["corp"]["title"] in ("One", "Two")
    hist = (await env["admin"].get("/api/admin/oidc/providers/history")).json()
    assert len(hist) == 1

    # repeating a used revision conflicts and changes nothing
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp", json=_body(revision=0, title="Three", client_secret=OTHER_SECRET)
    )
    assert r.status_code == 409
    # invalid update does not move revision, data or history
    r = await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(revision=1, issuer="bad"))
    assert r.status_code == 422
    after = (await env["admin"].get("/api/admin/oidc/providers")).json()
    assert after["revision"] == 1 and _by_name(after)["corp"]["title"] == _by_name(body)["corp"]["title"]
    assert len((await env["admin"].get("/api/admin/oidc/providers/history")).json()) == 1


async def test_corrupt_row_is_skipped_and_listed_invalid(env, caplog):
    from app import oidc_providers
    from app.db import session_scope
    from app.models import OidcProvider

    r1 = await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(client_secret=NEW_SECRET))
    r2 = await env["admin"].put(
        "/api/admin/oidc/providers/good",
        json=_body(
            revision=1, title="Good", issuer="https://good.test", client_id="good-cid", client_secret=OTHER_SECRET
        ),
    )
    assert r1.status_code == r2.status_code == 200
    async with session_scope() as s:
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "corp"))).scalar_one()
        row.issuer = "not-a-url"  # damaged row after a manual DB edit
    await oidc_providers.refresh_oidc_providers_from_db()
    with caplog.at_level(logging.WARNING):
        async with env["client"]() as c:
            r = await c.get("/api/auth/options")
            assert r.status_code == 200, r.text
            names = _options_names(r.json())
            assert "good" in names and "corp" not in names
            assert (await c.get("/api/auth/oidc/corp/start")).status_code == 404
    assert NEW_SECRET not in caplog.text
    listing = (await env["admin"].get("/api/admin/oidc/providers")).json()
    by = _by_name(listing)
    assert by["corp"]["valid"] is False and by["corp"]["error"] and "issuer" in by["corp"]["error"]
    assert by["corp"]["has_secret"] is True
    assert by["good"]["valid"] is True
    # the damaged row can be repaired or deleted
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(revision=2, issuer="https://corp-fixed.test", client_secret=NEW_SECRET),
    )
    assert r.status_code == 200 and _by_name(r.json())["corp"]["valid"] is True
    assert _by_name(r.json())["corp"]["has_secret"] is True


async def test_undecryptable_secret_skips_provider_but_keeps_options_working(env, caplog):
    from app import oidc_providers
    from app.db import session_scope
    from app.models import OidcProvider

    assert (
        await env["admin"].put("/api/admin/oidc/providers/corp", json=_body(client_secret=NEW_SECRET))
    ).status_code == 200
    async with session_scope() as s:
        row = (await s.execute(select(OidcProvider).where(OidcProvider.name == "corp"))).scalar_one()
        row.client_secret_enc = "not-a-fernet-token"
    await oidc_providers.refresh_oidc_providers_from_db()
    with caplog.at_level(logging.WARNING):
        async with env["client"]() as c:
            r = await c.get("/api/auth/options")
            assert r.status_code == 200
            assert "corp" not in _options_names(r.json())
            assert (await c.get("/api/auth/oidc/corp/start")).status_code == 404
    assert "HUB_SECRET_KEY" in caplog.text
    assert NEW_SECRET not in caplog.text and "not-a-fernet-token" not in caplog.text
    listing = (await env["admin"].get("/api/admin/oidc/providers")).json()
    assert _by_name(listing)["corp"]["has_secret"] is True
    # an administrator can replace the unreadable secret through the form
    r = await env["admin"].put(
        "/api/admin/oidc/providers/corp",
        json=_body(revision=1, client_secret=OTHER_SECRET),
    )
    assert r.status_code == 200
    async with env["client"]() as c:
        assert "corp" in _options_names((await c.get("/api/auth/options")).json())
