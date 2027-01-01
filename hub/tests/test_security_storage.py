"""Storage/library security: upload limits, covers, admin-only destructive edits + audit."""

from __future__ import annotations

import io
import uuid

import pytest
from PIL import Image

from tests.support import app_client


async def test_upload_file_count_quota(hub_env):
    from app.config import get_settings
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.uploads.max_files_per_request = 1
        files = [("files", ("a.mp3", b"ID3" + b"\0" * 10, "audio/mpeg")), ("files", ("b.mp3", b"ID3", "audio/mpeg"))]
        r = await c.post("/api/uploads", files=files)
        assert r.status_code == 413


async def test_cover_decompression_bomb_returns_400_not_500(hub_env, monkeypatch):
    from app.config import get_settings
    from app.library import covers

    get_settings().cfg.security.max_image_pixels = 10
    buf = io.BytesIO()
    Image.new("RGB", (50, 50), (1, 2, 3)).save(buf, "PNG")
    with pytest.raises(ValueError):
        covers._resize(buf.getvalue(), 64)


async def test_media_range_malformed_416_local():
    from app.api import media

    with pytest.raises(media.InvalidRange):
        media._parse_range("bytes=10-5", 100)
    with pytest.raises(media.InvalidRange):
        media._parse_range("bytes=-0", 100)
    with pytest.raises(media.InvalidRange):
        media._parse_range("bytes=-10", 0)
    assert media._parse_range("bytes=-10", 100) == (90, 99, True)


async def test_library_destructive_admin_only_and_audit(hub_env):
    from sqlalchemy import func, select

    from app.db import session_scope
    from app.main import create_app
    from app.models import LibraryAudit, Track

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as admin:
        inv = (await admin.post("/api/admin/invites", json={"note": "user"})).json()
        async with app_client(app, login=None) as regular:
            r = await regular.post(
                "/api/auth/register",
                json={"code": inv["code"], "username": "anna", "password": "SecretPass-2027!"},
            )
            assert r.status_code == 200, r.text
            async with session_scope() as s:
                uid = str(uuid.uuid4())
                s.add(
                    Track(
                        uid=uid,
                        path="a/b.mp3",
                        artist="A",
                        title="B",
                        fingerprint="a|b",
                    )
                )
            r = await regular.delete(f"/api/library/tracks/{uid}")
            assert r.status_code == 403
        r = await admin.delete(f"/api/library/tracks/{uid}")
        assert r.status_code == 200
        async with session_scope() as s:
            n = (await s.execute(select(func.count(LibraryAudit.id)))).scalar_one()
        assert n >= 1
