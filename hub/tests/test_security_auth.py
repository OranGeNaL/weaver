"""Auth/session/CSRF/password security regression tests."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import HTTPException

from app import tokens
from app.db import session_scope
from app.main import _validate_secrets
from app.models import User
from tests.support import app_client


async def test_old_access_without_fid_401_then_refresh_works(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as c:
            from sqlalchemy import select

            async with session_scope() as s:
                u = (await s.execute(select(User).limit(1))).scalar_one_or_none()
                assert u is not None
                old = tokens.issue_access(u)
            r = await c.get("/api/auth/me", cookies={"hm_session": old})
            assert r.status_code == 401
            r = await c.post("/api/auth/refresh")
            assert r.status_code == 200, r.text


async def test_logout_revokes_access_immediately(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app, login=None) as c:
            r = await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            assert r.status_code == 200
            access = c.cookies.get("hm_session")
            assert access
            assert (await c.post("/api/auth/logout")).status_code == 200
            r = await c.get("/api/auth/me", cookies={"hm_session": access})
            assert r.status_code == 401


async def test_revoke_device_revokes_access(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as phone, app_client(app, login=None) as laptop:
            assert (
                await laptop.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            ).status_code == 200
            access = laptop.cookies.get("hm_session")
            assert access
            listed = (await phone.get("/api/auth/sessions")).json()["sessions"]
            device = laptop.cookies.get("hm_device", path="/api/auth") or ""
            label = f"Устройство {device[:6]}"
            other = next(s for s in listed if s["device"] == label)
            assert (await phone.delete(f"/api/auth/sessions/{other['id']}")).status_code == 200
            r = await laptop.get("/api/auth/me", cookies={"hm_session": access})
            assert r.status_code == 401


async def test_password_change_revokes_all_families_and_sets_new_cookies(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as phone, app_client(app, login=None) as laptop:
            assert (
                await laptop.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            ).status_code == 200
            old_laptop = laptop.cookies.get("hm_session")
            assert old_laptop
            r = await phone.post(
                "/api/auth/password",
                json={"current_password": "AdminPass-2027!", "new_password": "NewAdminPass-2027!"},
            )
            assert r.status_code == 200, r.text
            assert phone.cookies.get("hm_session") and phone.cookies.get("hm_refresh")
            assert (await laptop.get("/api/auth/me", cookies={"hm_session": old_laptop})).status_code == 401


def test_password_policy_min12_and_weak():
    from app.passwords import check_password_policy, needs_rehash, verify_password_or_dummy

    for bad in ("short1A", "qwerty123456", "123456789012", "AdminPass-2027!"[:-20]):
        with pytest.raises(HTTPException):
            check_password_policy("admin", bad)
    check_password_policy("admin", "Strong-Pass-2027!")
    with pytest.raises(HTTPException):
        check_password_policy("admin", "admin")
    with pytest.raises(HTTPException):
        check_password_policy("admin", "Strong-Pass-2027!", "strong-pass-2027!@mail.test")
    assert verify_password_or_dummy(None, "anything-2027!") is False
    assert needs_rehash(None) is False


async def test_csrf_foreign_origin_403_and_json_content_type(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as c:
            r = await c.post("/api/star", json={"uids": ["x"]}, headers={"origin": "https://evil.test"})
            assert r.status_code == 403
            r = await c.post("/api/star", content="{}", headers={"content-type": "text/plain"})
            assert r.status_code in (403, 415)


def test_validate_secrets_weak_jwt_bad_fernet_defaults(monkeypatch):
    base = SimpleNamespace(
        jwt_signing_key="short",
        hub_secret_key="not-fernet",
        environment="development",
        media_blob_token="x",
        embedder_url="",
        embedder_token="",
        admin_password="",
        s3_access_key="",
        s3_secret_key="",
        database_url="",
        allow_insecure_http=False,
        public_hub_url="",
        backup_age_recipient="",
    )
    with pytest.raises(RuntimeError):
        _validate_secrets(cast(Any, base))
    from cryptography.fernet import Fernet

    base.jwt_signing_key = "x" * 40
    with pytest.raises(RuntimeError):
        _validate_secrets(cast(Any, base))
    base.hub_secret_key = Fernet.generate_key().decode()
    base.environment = "production"
    with pytest.raises(RuntimeError):
        _validate_secrets(cast(Any, base))
    base.media_blob_token = "long-random-token"
    base.backup_age_recipient = "age1test"
    base.public_hub_url = "http://hub.example"
    with pytest.raises(RuntimeError):
        _validate_secrets(cast(Any, base))
    base.public_hub_url = "https://hub.example"
    base.database_url = "postgresql+asyncpg://hub:strong@postgres/hub"
    base.s3_access_key = "real-key"
    base.s3_secret_key = "real-secret"
    monkeypatch.setattr("app.main.shutil.which", lambda name: "/usr/bin/age" if name == "age" else None)
    _validate_secrets(cast(Any, base))


async def test_email_code_uniform_response_for_existing(hub_env, monkeypatch):
    from app import accounts

    sent: list[str] = []

    async def fake_send(email: str, subject: str, text: str) -> None:
        sent.append(email)

    monkeypatch.setattr(accounts, "_check_email_signup", lambda: None)
    monkeypatch.setattr(accounts.mailer, "send", fake_send)
    async with session_scope() as s:
        s.add(User(username="existing", email="existing@mail.test"))
    r1 = await accounts.send_email_code("existing@mail.test", client_ip="10.0.0.1")
    r2 = await accounts.send_email_code("free@mail.test", client_ip="10.0.0.2")
    assert r1 == r2 == 60
    assert sent == ["free@mail.test"]


async def test_access_jwt_requires_live_family_fid(hub_env):
    from sqlalchemy import select

    from app.db import session_scope
    from app.main import create_app
    from app.models import User
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app, login=None) as c:
        assert (
            await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
        ).status_code == 200
        async with session_scope() as s:
            u = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
            ghost = tokens.issue_access(u, "no-such-family")
        r = await c.get("/api/auth/me", cookies={"hm_session": ghost})
        assert r.status_code == 401


async def test_revoke_clears_replacement_enc_and_replay_401(hub_env):
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.main import create_app
    from app.models import RefreshToken
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app, login=None) as c:
            assert (
                await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            ).status_code == 200
            old_refresh = c.cookies.get("hm_refresh")
            device = c.cookies.get("hm_device") or ""
            assert old_refresh
            r = await c.post("/api/auth/refresh")
            assert r.status_code == 200, r.text
            assert (await c.post("/api/auth/logout")).status_code == 200
        async with app_client(app, login=None) as replay:
            r = await replay.post(
                "/api/auth/refresh",
                cookies={"hm_refresh": old_refresh, "hm_device": device},
            )
            assert r.status_code == 401
        async with session_scope() as s:
            n = (
                await s.execute(select(func.count(RefreshToken.id)).where(RefreshToken.replacement_enc.is_not(None)))
            ).scalar_one()
        assert n == 0


async def test_change_password_rate_limited(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.security.password_check_limit = 1
        r = await c.post(
            "/api/auth/password",
            json={"current_password": "WrongPass-2027!", "new_password": "NewAdminPass-2027!"},
        )
        assert r.status_code == 401
        r = await c.post(
            "/api/auth/password",
            json={"current_password": "WrongPass-2027!", "new_password": "NewAdminPass-2027!"},
        )
        assert r.status_code == 429


async def test_login_rate_limit_per_ip_blocks_before_verify(hub_env, monkeypatch):
    from app import auth as auth_mod
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    calls = 0
    original = auth_mod.verify_password_or_dummy

    def spy(password_hash, password):
        nonlocal calls
        calls += 1
        return original(password_hash, password)

    monkeypatch.setattr(auth_mod, "verify_password_or_dummy", spy)
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app, login=None) as c:
        get_settings().cfg.security.login_ip_limit = 1
        get_settings().cfg.security.login_ip_window_s = 60
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "WrongPass-2027!"})
        assert r.status_code == 401
        assert calls == 1
        r = await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
        assert r.status_code == 429
        assert calls == 1


async def test_login_account_limit_does_not_lock_correct_password_from_other_ip(hub_env, db_url):
    from app import db
    from app.auth import password_login
    from app.config import get_settings
    from app.models import User
    from app.passwords import hash_password

    cfg = get_settings().cfg.security
    cfg.login_ip_limit = 100
    cfg.login_account_limit = 1
    cfg.login_account_window_s = 900
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="limituser", password_hash=hash_password("Strong-Pass-2027!"))
            s.add(u)
            await s.flush()
        async with db.session_scope() as s:
            with pytest.raises(HTTPException) as exc:
                await password_login(s, "limituser", "WrongPass-2027!", "dev-a", client_ip="10.0.0.1")
            assert exc.value.status_code == 401
        async with db.session_scope() as s:
            res = await password_login(s, "limituser", "Strong-Pass-2027!", "dev-b", client_ip="10.0.0.2")
            assert res.user.username == "limituser"
    finally:
        await db.dispose()


async def test_login_failures_atomic_parallel(hub_env, db_url):
    import asyncio

    from app import db
    from app.auth import password_login
    from app.config import get_settings
    from app.models import User
    from app.passwords import hash_password

    cfg = get_settings().cfg.security
    cfg.login_ip_limit = 100
    cfg.login_account_limit = 3
    cfg.login_account_window_s = 900
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            s.add(User(username="atomicuser", password_hash=hash_password("Strong-Pass-2027!")))

        async def attempt(i: int):
            async with db.session_scope() as s:
                try:
                    await password_login(s, "atomicuser", "WrongPass-2027!", f"dev-{i}", client_ip=f"10.1.0.{i}")
                    return "ok"
                except HTTPException as e:
                    return e.status_code

        results = await asyncio.gather(*(attempt(i) for i in range(8)))
        assert results.count(401) == 3 and results.count(429) == 5
    finally:
        await db.dispose()


async def test_register_limiter_per_ip_not_global(hub_env, db_url):
    from datetime import timedelta

    from sqlalchemy import select

    from app import accounts, db
    from app.config import get_settings
    from app.models import Invite, User, utcnow

    cfg = get_settings().cfg.security
    cfg.register_ip_limit = 2
    cfg.register_ip_window_s = 3600
    cfg.register_invite_limit = 100
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            admin = User(username="regadmin", is_admin=True)
            s.add(admin)
            await s.flush()
            inv = Invite(code="ABCDEFGH", note="n", created_by=admin.id, expires_at=utcnow() + timedelta(days=1))
            s.add(inv)
            await s.flush()
            admin_id = admin.id
        for _ in range(2):
            async with db.session_scope() as s:
                with pytest.raises(HTTPException) as exc:
                    await accounts.register(s, "WRONGCOD", "someuser", "Strong-Pass-2027!", "dev", client_ip="10.2.0.1")
                assert exc.value.status_code == 400
        async with db.session_scope() as s:
            with pytest.raises(HTTPException) as exc:
                await accounts.register(s, "ABCDEFGH", "userx", "Strong-Pass-2027!", "dev", client_ip="10.2.0.1")
            assert exc.value.status_code == 429
        async with db.session_scope() as s:
            res = await accounts.register(s, "ABCDEFGH", "usery", "Strong-Pass-2027!", "dev", client_ip="10.2.0.2")
            assert res.user.username == "usery"
        async with db.session_scope() as s:
            assert (await s.execute(select(User).where(User.username == "usery"))).scalar_one() is not None
            assert admin_id is not None
    finally:
        await db.dispose()


async def test_email_code_rate_limit_per_ip_and_parallel_atomic(hub_env, monkeypatch):
    import asyncio

    from app import accounts
    from app.config import get_settings

    sent: list[str] = []

    async def fake_send(email: str, subject: str, text: str) -> None:
        sent.append(email)
        await asyncio.sleep(0.05)

    monkeypatch.setattr(accounts, "_check_email_signup", lambda: None)
    monkeypatch.setattr(accounts.mailer, "send", fake_send)
    cfg = get_settings().cfg.security
    cfg.email_ip_limit = 100
    cfg.email_ip_daily_limit = 1000
    # per-IP rate limit
    await accounts.send_email_code("rate-a@mail.test", client_ip="10.3.0.1")
    cfg.email_ip_limit = 1
    with pytest.raises(HTTPException) as exc:
        await accounts.send_email_code("rate-b@mail.test", client_ip="10.3.0.1")
    assert exc.value.status_code == 429
    # parallel same-address requests: one letter only
    cfg.email_ip_limit = 100
    sent.clear()
    results = await asyncio.gather(
        accounts.send_email_code("parallel@mail.test", client_ip="10.3.1.1"),
        accounts.send_email_code("parallel@mail.test", client_ip="10.3.1.2"),
        return_exceptions=True,
    )
    assert results.count(60) == 1
    assert sum(isinstance(r, HTTPException) and r.status_code == 429 for r in results) == 1
    assert sent == ["parallel@mail.test"]


async def test_password_policy_min12_weak_and_rehash(hub_env, db_url):
    from argon2 import PasswordHasher

    from app import db
    from app.auth import password_login
    from app.models import User
    from app.passwords import needs_rehash

    old_hash = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("Strong-Pass-2027!")
    assert needs_rehash(old_hash) is True
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="rehashuser", password_hash=old_hash)
            s.add(u)
            await s.flush()
            uid = u.id
        async with db.session_scope() as s:
            await password_login(s, "rehashuser", "Strong-Pass-2027!", "dev")
        async with db.session_scope() as s:
            row = await s.get(User, uid)
            assert row is not None and row.password_hash != old_hash
            assert needs_rehash(row.password_hash) is False
    finally:
        await db.dispose()


def test_dummy_hash_timing_missing_and_oidc_only(monkeypatch):
    from app import passwords

    seen: list[str] = []

    class Spy:
        def verify(self, hash_, password):
            seen.append(hash_)
            raise passwords.VerificationError()

    monkeypatch.setattr(passwords, "_hasher", Spy())
    assert passwords.verify_password_or_dummy(None, "x") is False
    assert seen == [passwords.DUMMY_HASH]
    seen.clear()
    assert passwords.verify_password_or_dummy(None, "x") is False
    assert seen == [passwords.DUMMY_HASH]


async def test_secure_cookie_flags_in_production(monkeypatch):
    from cryptography.fernet import Fernet
    from starlette.requests import Request
    from starlette.responses import Response

    from app import auth as auth_mod
    from app import config

    monkeypatch.setenv("PUBLIC_HUB_URL", "https://hub.test")
    monkeypatch.setenv("JWT_SIGNING_KEY", "x" * 40)
    monkeypatch.setenv("HUB_SECRET_KEY", Fernet.generate_key().decode())
    config.get_settings.cache_clear()
    try:
        req = Request({"type": "http", "method": "POST", "path": "/api/auth/login", "headers": [], "scheme": "http"})
        resp = Response()
        auth_mod.set_auth_cookies(req, resp, "a", "r", "d", "f")
        cookies = resp.headers.getlist("set-cookie")
        assert len(cookies) == 3
        for value in cookies:
            assert "Secure" in value and "HttpOnly" in value and "SameSite=lax" in value
    finally:
        config.get_settings.cache_clear()


async def test_get_health_and_stream_no_side_effects(hub_env):
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        r = await c.get("/api/system/soulseek?search=true")
        assert r.status_code == 400
        r = await c.post("/api/system/soulseek/search")
        assert r.status_code == 200
        r = await c.post("/api/listen/listened", json={"ref": "dz:does-not-exist"})
        assert r.status_code == 200
        r = await c.get("/api/listen/stream", params={"ref": "dz:does-not-exist"})
        assert r.status_code >= 400


def test_oidc_azp_and_non_ascii_compare_returns_4xx():
    import pytest as _pytest

    from app.api.auth import secrets_compare
    from app.oidc import validate_audience

    assert secrets_compare("привет", "привет") is True
    assert secrets_compare("привет", "мир") is False
    from app.oidc import OidcError

    assert validate_audience({"aud": "cid", "azp": "cid"}, "cid") is None
    for bad in (
        {"aud": ["cid"], "azp": "other"},
        {"aud": ["cid"]},
        {"aud": "cid", "azp": "other"},
        {"aud": "other"},
        {"aud": ["cid", "other"], "azp": "cid2"},
    ):
        with _pytest.raises(OidcError):
            validate_audience(bad, "cid")


def test_oidc_rejects_token_endpoint_other_origin():
    from app import oidc
    from app.config import get_settings

    provider = oidc.Provider(
        name="corp",
        title="Corp",
        issuer="https://idp.test",
        client_id="cid",
        client_secret="s",
        scopes=("openid",),
        discovery_url="https://idp.test/.well-known/openid-configuration",
    )
    old = get_settings().oidc_allowed_hosts
    get_settings().oidc_allowed_hosts = "idp.test"
    try:
        with pytest.raises(oidc.OidcError):
            oidc._check_endpoint("https://other.test/token", provider, "token_endpoint")
        assert oidc._check_endpoint("https://idp.test/token", provider, "token_endpoint") == "https://idp.test/token"
    finally:
        get_settings().oidc_allowed_hosts = old


async def test_email_code_existing_same_rate_limit_as_free(hub_env, monkeypatch):
    from app import accounts
    from app.config import get_settings

    async def fake_send(email: str, subject: str, text: str) -> None:
        return None

    monkeypatch.setattr(accounts, "_check_email_signup", lambda: None)
    monkeypatch.setattr(accounts.mailer, "send", fake_send)
    cfg = get_settings().cfg.security
    cfg.email_ip_limit = 100
    cfg.email_ip_daily_limit = 1000
    async with session_scope() as s:
        s.add(User(username="existing2", email="existing2@mail.test"))
    assert await accounts.send_email_code("existing2@mail.test", client_ip="10.4.0.1") == 60
    assert await accounts.send_email_code("free2@mail.test", client_ip="10.4.0.2") == 60
    for email, ip in (("existing2@mail.test", "10.4.0.1"), ("free2@mail.test", "10.4.0.2")):
        with pytest.raises(HTTPException) as exc:
            await accounts.send_email_code(email, client_ip=ip)
        assert exc.value.status_code == 429
