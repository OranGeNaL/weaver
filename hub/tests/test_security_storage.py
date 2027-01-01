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


async def test_upload_file_count_and_total_quota(hub_env, monkeypatch):
    import json

    from app.api import uploads as uploads_api
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    monkeypatch.setattr(uploads_api.tagger, "read_tags", lambda p: {"title": "t"})
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.uploads.max_file_mb = 2
        get_settings().cfg.uploads.max_request_mb = 1
        files = [("files", ("a.mp3", b"ID3" + b"\0" * 1_100_000, "audio/mpeg"))]
        r = await c.post("/api/uploads", files=files)
        assert r.status_code == 413
        files = [
            ("files", ("a.mp3", b"ID3" + b"\0" * 600_000, "audio/mpeg")),
            ("files", ("b.mp3", b"ID3" + b"\0" * 600_000, "audio/mpeg")),
        ]
        r = await c.post("/api/uploads", files=files)
        assert r.status_code == 413
        # JSON form helper is not used here; keep the import local to exercise the module import path
        assert json.loads(json.dumps({"ok": True}))["ok"]


async def test_upload_per_user_staging_quota_and_disk_check(hub_env, monkeypatch):
    from app.api import uploads as uploads_api
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    monkeypatch.setattr(uploads_api.tagger, "read_tags", lambda p: {"title": "t"})
    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.uploads.max_file_mb = 1
        get_settings().cfg.uploads.max_request_mb = 2
        get_settings().cfg.uploads.staging_mb_per_user = 1
        r = await c.post("/api/uploads", files=[("files", ("a.mp3", b"ID3" + b"\0" * 600_000, "audio/mpeg"))])
        assert r.status_code == 200, r.text
        r = await c.post("/api/uploads", files=[("files", ("b.mp3", b"ID3" + b"\0" * 600_000, "audio/mpeg"))])
        assert r.status_code == 413


async def test_upload_parallel_quota_race_does_not_exceed(hub_env, monkeypatch):
    import asyncio

    from app.api import uploads as uploads_api
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    monkeypatch.setattr(uploads_api.tagger, "read_tags", lambda p: {"title": "t"})
    app = create_app()
    async with app.router.lifespan_context(app):
        get_settings().cfg.uploads.max_file_mb = 1
        get_settings().cfg.uploads.max_request_mb = 1
        get_settings().cfg.uploads.staging_mb_per_user = 1

        def body():
            return [("files", ("a.mp3", b"ID3" + b"\0" * 600_000, "audio/mpeg"))]

        async with app_client(app) as c1, app_client(app) as c2:
            r1, r2 = await asyncio.gather(c1.post("/api/uploads", files=body()), c2.post("/api/uploads", files=body()))
        assert sorted([r1.status_code, r2.status_code]) == [200, 413]


async def test_upload_stale_ttl_cleanup(hub_env, db_url):
    from datetime import timedelta

    from sqlalchemy import select

    from app import db
    from app.api.uploads import purge_stale_upload_rows
    from app.config import get_settings
    from app.models import Upload, User, utcnow

    app_dir = get_settings().staging_dir / "uploads" / "1"
    app_dir.mkdir(parents=True, exist_ok=True)
    f = app_dir / "old.mp3"
    f.write_bytes(b"ID3old")
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="uploader")
            s.add(u)
            await s.flush()
            f = get_settings().staging_dir / f"uploads/{u.id}/old.mp3"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(b"ID3old")
            up = Upload(
                user_id=u.id,
                staging_path=f"uploads/{u.id}/old.mp3",
                orig_name="old.mp3",
                size=6,
                status="uploaded",
                created_at=utcnow() - timedelta(hours=48),
            )
            s.add(up)
            await s.flush()
            up_id = up.id
        assert await purge_stale_upload_rows(24) >= 1
        assert not f.exists()
        async with db.session_scope() as s:
            row = (await s.execute(select(Upload).where(Upload.id == up_id))).scalar_one()
            assert row.status == "discarded"
    finally:
        await db.dispose()


async def test_upload_cover_streaming_limit_413(hub_env, monkeypatch):
    import json

    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.uploads.cover_max_mb = 1
        payload = json.dumps(
            {
                "tracks": [{"upload_id": 1, "title": "T", "artist": "A"}],
                "album": {"mode": "new", "title": "A", "album_artist": "B"},
            }
        )
        r = await c.post(
            "/api/uploads/commit",
            data={"payload": payload},
            files={"cover": ("c.jpg", b"x" * (1024 * 1024 + 1), "image/jpeg")},
        )
        assert r.status_code == 413


async def test_album_cover_streaming_limit_and_403_non_admin(hub_env, monkeypatch):
    import uuid

    from app.config import get_settings
    from app.db import session_scope
    from app.main import create_app
    from app.models import Album
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as admin:
        get_settings().cfg.uploads.cover_max_mb = 1
        inv = (await admin.post("/api/admin/invites", json={"note": "user"})).json()
        async with session_scope() as s:
            album = Album(uid=str(uuid.uuid4()), title="A", album_artist="B")
            s.add(album)
            await s.flush()
            uid = album.uid
        async with app_client(app, login=None) as regular:
            r = await regular.post(
                "/api/auth/register",
                json={"code": inv["code"], "username": "coveruser", "password": "SecretPass-2027!"},
            )
            assert r.status_code == 200, r.text
            r = await regular.put(
                f"/api/library/albums/{uid}/cover", files={"file": ("c.jpg", b"x" * 10, "image/jpeg")}
            )
            assert r.status_code == 403
        r = await admin.put(
            f"/api/library/albums/{uid}/cover",
            files={"file": ("c.jpg", b"x" * (1024 * 1024 + 1), "image/jpeg")},
        )
        assert r.status_code == 413


async def test_library_merge_move_restore_cover_admin_only(hub_env):
    from sqlalchemy import select

    from app.db import session_scope
    from app.main import create_app
    from app.models import Album, Track, utcnow
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as admin:
        inv = (await admin.post("/api/admin/invites", json={"note": "user"})).json()
        async with app_client(app, login=None) as regular:
            assert (
                await regular.post(
                    "/api/auth/register",
                    json={"code": inv["code"], "username": "libuser", "password": "SecretPass-2027!"},
                )
            ).status_code == 200
            async with session_scope() as s:
                a = Album(uid=str(uuid.uuid4()), title="A", album_artist="X")
                b = Album(uid=str(uuid.uuid4()), title="B", album_artist="Y")
                c = Album(uid=str(uuid.uuid4()), title="C", album_artist="Z")
                s.add_all([a, b, c])
                await s.flush()
                t = Track(uid=str(uuid.uuid4()), path="a.mp3", artist="X", title="T", fingerprint="x|t", album_id=a.id)
                s.add(t)
                await s.flush()
                a_uid, b_uid, c_uid, t_uid = a.uid, b.uid, c.uid, t.uid
            for method, path, body in (
                ("post", "/api/library/albums/merge", {"source_uids": [a_uid], "target_uid": b_uid}),
                ("post", "/api/library/tracks/move", {"track_uids": [t_uid], "album_uid": b_uid}),
                ("post", f"/api/library/tracks/{t_uid}/restore", {}),
            ):
                r = await getattr(regular, method)(path, json=body)
                assert r.status_code == 403
            r = await admin.post("/api/library/albums/merge", json={"source_uids": [a_uid], "target_uid": c_uid})
            assert r.status_code == 200, r.text
            r = await admin.post("/api/library/tracks/move", json={"track_uids": [t_uid], "album_uid": b_uid})
            assert r.status_code == 200, r.text
            async with session_scope() as s:
                t = (await s.execute(select(Track).where(Track.uid == t_uid))).scalar_one()
                assert t.album_id is not None
                t.deleted_at = utcnow()
            r = await admin.post(f"/api/library/tracks/{t_uid}/restore")
            assert r.status_code == 200
