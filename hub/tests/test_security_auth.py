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
            async with session_scope() as s:
                user = (await s.execute(User.__table__.select())).first()
                assert user is not None
                from app.models import User as UserModel

                u = await s.get(UserModel, user.id)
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


def test_validate_secrets_weak_jwt_bad_fernet_defaults():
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
