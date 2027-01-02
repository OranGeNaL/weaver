"""Admin storage: overview/lists, blob content with Range, GC, trash purge, permanent delete, audit, access."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest
from sqlalchemy import select

from app import db
from app.models import Album, Blob, LibraryAudit, Track, Upload, User, utcnow
from app.storage import backend, blobs
from tests.support import app_client


@pytest.fixture
async def admin_app(hub_env) -> AsyncIterator[tuple[object, object]]:
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as admin:
            yield app, admin


async def _store_blob(data: bytes, *, kind: str = "audio", content_type: str = "audio/mpeg") -> tuple[str, int]:
    async with db.session_scope() as s:
        blob = await blobs.store(s, data, kind=kind, content_type=content_type)
        return blob.sha256, blob.size


async def _make_album(title: str = "Альбом", artist: str = "Артист") -> tuple[int, str]:
    uid = str(uuid.uuid4())
    async with db.session_scope() as s:
        album = Album(uid=uid, title=title, album_artist=artist)
        s.add(album)
        await s.flush()
        return album.id, album.uid


async def _make_track(
    *,
    title: str = "Трек",
    artist: str = "Артист",
    album_id: int | None = None,
    blob_id: int | None = None,
    deleted_at=None,
    integrity_issue: str | None = None,
    path: str | None = None,
) -> tuple[int, str]:
    uid = str(uuid.uuid4())
    async with db.session_scope() as s:
        track = Track(
            uid=uid,
            title=title,
            artist=artist,
            album_id=album_id,
            blob_id=blob_id,
            deleted_at=deleted_at,
            integrity_issue=integrity_issue,
            path=path,
            fingerprint=f"{artist.lower()}|{title.lower()}",
        )
        s.add(track)
        await s.flush()
        return track.id, track.uid


async def test_admin_storage_auth_no_store_and_origin(admin_app):
    app, admin = admin_app
    async with app_client(app, login=None) as anon:
        r = await anon.get("/api/admin/storage/overview")
        assert r.status_code == 401
        assert "detail" in r.json()
        r = await anon.get("/api/admin/storage/blobs/" + "0" * 64 + "/content")
        assert r.status_code == 401

    inv = (await admin.post("/api/admin/invites", json={"note": "storage user"})).json()
    async with app_client(app, login=None) as regular:
        reg = await regular.post(
            "/api/auth/register", json={"code": inv["code"], "username": "storageuser", "password": "SecretPass-2027!"}
        )
        assert reg.status_code == 200, reg.text
        for method, path in (
            ("GET", "/api/admin/storage/overview"),
            ("GET", "/api/admin/storage/tracks"),
            ("GET", "/api/admin/storage/albums"),
            ("GET", "/api/admin/storage/blobs"),
            ("POST", "/api/admin/storage/gc"),
            ("POST", "/api/admin/storage/trash/purge"),
            ("DELETE", "/api/admin/storage/tracks/1"),
        ):
            r = await regular.request(method, path)
            assert r.status_code == 403, (method, path, r.status_code, r.text)
            assert "detail" in r.json()

    for path in (
        "/api/admin/storage/overview",
        "/api/admin/storage/tracks",
        "/api/admin/storage/albums",
        "/api/admin/storage/blobs",
        "/api/admin/storage/blobs/" + "0" * 64 + "/content",
    ):
        r = await admin.get(path)
        assert r.status_code in (200, 404), (path, r.status_code, r.text)
        assert r.headers["cache-control"] == "no-store"

    r = await admin.get("/api/admin/storage/blobs/" + "0" * 64 + "/content")
    assert r.status_code == 404 and r.headers["cache-control"] == "no-store"

    r = await admin.post("/api/admin/storage/gc", headers={"origin": "https://evil.test"})
    assert r.status_code == 403
    assert r.json()["detail"] == "Запрос с чужого сайта отклонён"

    for path in (
        "/api/admin/storage/tracks?status=nope",
        "/api/admin/storage/blobs?kind=nope",
        "/api/admin/storage/tracks?limit=500",
    ):
        r = await admin.get(path)
        assert r.status_code == 422, (path, r.text)
        assert isinstance(r.json()["detail"], str)


async def test_overview_counts_and_bytes(admin_app):
    _, admin = admin_app
    sha_a1, _ = await _store_blob(b"audio-one" * 20)
    sha_a2, _ = await _store_blob(b"audio-two" * 30)
    sha_cover, _ = await _store_blob(b"cover-bytes" * 10, kind="cover", content_type="image/jpeg")
    sha_orphan, _ = await _store_blob(b"orphan-audio" * 10)

    async with db.session_scope() as s:
        album_id, _ = await _make_album_in(s, "Альбом 1", "Артист")
        blob_a1 = (await s.execute(select(Blob).where(Blob.sha256 == sha_a1))).scalar_one()
        blob_a2 = (await s.execute(select(Blob).where(Blob.sha256 == sha_a2))).scalar_one()
        blob_cover = (await s.execute(select(Blob).where(Blob.sha256 == sha_cover))).scalar_one()
        album = await s.get(Album, album_id)
        assert album is not None
        album.cover_blob_id = blob_cover.id
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Активный",
                artist="Артист",
                album_id=album_id,
                blob_id=blob_a1.id,
                fingerprint="артист|активный",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="В корзине",
                artist="Артист",
                album_id=album_id,
                blob_id=blob_a2.id,
                deleted_at=utcnow() - timedelta(hours=1),
                fingerprint="артист|в корзине",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Битый",
                artist="Артист",
                album_id=album_id,
                blob_id=None,
                integrity_issue="missing_blob",
                fingerprint="артист|битый",
            )
        )
        # deleted blob: not counted in bytes and not an orphan
        old = utcnow() - timedelta(days=5)
        s.add(
            Blob(
                sha256="d" * 64,
                size=70,
                content_type="audio/mpeg",
                kind="audio",
                status="deleted",
                created_at=old,
                committed_at=old,
            )
        )
        # pending blob without refs: an orphan
        s.add(
            Blob(
                sha256="p" * 64,
                size=20,
                content_type="audio/mpeg",
                kind="audio",
                status="pending",
            )
        )
        user_id = (await s.execute(select(User.id).limit(1))).scalar_one()
        s.add(Upload(user_id=user_id, staging_path="a.mp3", orig_name="a.mp3", size=123, status="uploaded"))
        s.add(Upload(user_id=user_id, staging_path="b.mp3", orig_name="b.mp3", size=456, status="imported"))

    r = await admin.get("/api/admin/storage/overview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["backend"] == "fs"
    assert body["available"] is True
    assert isinstance(body["cache_bytes"], int) and isinstance(body["cache_max_bytes"], int)
    assert body["tracks"] == {"total": 3, "active": 2, "trash": 1, "missing": 1}
    assert body["albums"] == {"total": 1}

    b = body["blobs"]
    assert b["total"] == 6
    assert b["audio"] == 5 and b["cover"] == 1
    assert b["committed"] == 4 and b["pending"] == 1 and b["deleted"] == 1
    assert (
        b["bytes"]
        == len(b"audio-one" * 20) + len(b"audio-two" * 30) + len(b"cover-bytes" * 10) + len(b"orphan-audio" * 10) + 20
    )
    expected_orphans = 2  # unreferenced committed orphan + unreferenced pending
    expected_orphan_bytes = len(b"orphan-audio" * 10) + 20
    assert b["orphans"] == expected_orphans
    assert b["orphan_bytes"] == expected_orphan_bytes
    assert sha_orphan  # referenced in blob list test below
    assert body["uploads"] == {"pending": 1, "count": 2, "bytes": 123}


async def _make_album_in(s, title: str, artist: str) -> tuple[int, str]:
    uid = str(uuid.uuid4())
    album = Album(uid=uid, title=title, album_artist=artist)
    s.add(album)
    await s.flush()
    return album.id, album.uid


async def test_overview_storage_unavailable_returns_200(admin_app, monkeypatch):
    _, admin = admin_app
    from app import storage

    async def broken_status():
        raise RuntimeError("backend down")

    monkeypatch.setattr(storage, "status", broken_status)
    r = await admin.get("/api/admin/storage/overview")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] is False
    assert body["error"]


async def test_tracks_filters_search_pagination(admin_app):
    _, admin = admin_app
    sha1, _ = await _store_blob(b"first-track")
    async with db.session_scope() as s:
        album_id, _ = await _make_album_in(s, "Группа крови", "Кино")
        blob1 = (await s.execute(select(Blob).where(Blob.sha256 == sha1))).scalar_one()
        for i, title in enumerate(("Группа крови", "Звезда по имени Солнце", "Песня в корзине")):
            s.add(
                Track(
                    uid=str(uuid.uuid4()),
                    title=title,
                    artist="Кино",
                    album="Группа крови",
                    album_id=album_id,
                    blob_id=blob1.id if i < 2 else None,
                    deleted_at=utcnow() - timedelta(hours=1) if i == 2 else None,
                    integrity_issue="missing_blob" if i == 2 else None,
                    path=f"kino/{title}.mp3",
                    fingerprint=f"кино|{title}",
                )
            )
        other_album, _ = await _make_album_in(s, "Другой", "Иной")
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Чужая песня",
                artist="Иной",
                album="Другой",
                album_id=other_album,
                fingerprint="иной|чужая песня",
            )
        )
    r = await admin.get("/api/admin/storage/tracks")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 4 and len(body["items"]) == 4
    # active first, stable order
    assert all(item["deleted_at"] is None for item in body["items"][:3])
    assert body["items"][-1]["deleted_at"] is not None

    r = await admin.get("/api/admin/storage/tracks", params={"status": "active"})
    assert r.json()["total"] == 3
    r = await admin.get("/api/admin/storage/tracks", params={"status": "trash"})
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["deleted_at"] is not None
    r = await admin.get("/api/admin/storage/tracks", params={"status": "missing"})
    assert r.json()["total"] == 2  # no blob_id track + missing_blob trashed track
    assert all(item["missing_blob"] for item in r.json()["items"])

    r = await admin.get("/api/admin/storage/tracks", params={"album_id": album_id})
    assert r.json()["total"] == 3
    r = await admin.get("/api/admin/storage/tracks", params={"q": "звезда"})
    assert r.json()["total"] == 1
    assert r.json()["items"][0]["title"] == "Звезда по имени Солнце"
    r = await admin.get("/api/admin/storage/tracks", params={"q": "кино звезда"})
    assert r.json()["total"] == 1
    r = await admin.get("/api/admin/storage/tracks", params={"q": sha1[:16]})
    assert r.json()["total"] == 2
    r = await admin.get("/api/admin/storage/tracks", params={"q": "kino"})
    assert r.json()["total"] == 3  # the path column
    r = await admin.get("/api/admin/storage/tracks", params={"q": "kino звезда"})
    assert r.json()["total"] == 1

    r = await admin.get("/api/admin/storage/tracks", params={"limit": 2, "offset": 1})
    body = r.json()
    assert body["total"] == 4 and len(body["items"]) == 2

    item = (await admin.get("/api/admin/storage/tracks", params={"q": "звезда"})).json()["items"][0]
    assert item["album_uid"] is not None and item["album_has_cover"] is False
    assert item["blob_sha256"] == sha1 and item["blob_status"] == "committed"
    assert item["size"] == len(b"first-track") and item["blob_size"] == len(b"first-track")
    assert item["path"] == "kino/Звезда по имени Солнце.mp3"


async def test_albums_counts_search_and_pagination(admin_app):
    _, admin = admin_app
    sha_audio, size_audio = await _store_blob(b"album-track-bytes")
    sha_cover, _ = await _store_blob(b"album-cover", kind="cover", content_type="image/jpeg")
    async with db.session_scope() as s:
        idle_id, _ = await _make_album_in(s, "Пустой", "Никто")
        _, _ = await _make_album_in(s, "Яблоко", "Сад")
        album_id, album_uid = await _make_album_in(s, "Группа крови", "Кино")
        blob_audio = (await s.execute(select(Blob).where(Blob.sha256 == sha_audio))).scalar_one()
        blob_cover = (await s.execute(select(Blob).where(Blob.sha256 == sha_cover))).scalar_one()
        album = await s.get(Album, album_id)
        assert album is not None
        album.cover_blob_id = blob_cover.id
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Активный 1",
                artist="Кино",
                album_id=album_id,
                blob_id=blob_audio.id,
                fingerprint="кино|активный 1",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Активный 2",
                artist="Кино",
                album_id=album_id,
                blob_id=blob_audio.id,
                fingerprint="кино|активный 2",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Удалённый",
                artist="Кино",
                album_id=album_id,
                blob_id=blob_audio.id,
                deleted_at=utcnow() - timedelta(hours=2),
                fingerprint="кино|удалённый",
            )
        )
    assert idle_id

    r = await admin.get("/api/admin/storage/albums")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3
    titles = {item["title"] for item in body["items"]}
    assert titles == {"Пустой", "Яблоко", "Группа крови"}
    item = next(x for x in body["items"] if x["uid"] == album_uid)
    assert item["has_cover"] is True and item["cover_sha256"] == sha_cover
    assert item["tracks_active"] == 2 and item["tracks_trash"] == 1
    assert item["bytes"] == size_audio * 2
    empty = next(x for x in body["items"] if x["title"] == "Пустой")
    assert empty["tracks_active"] == 0 and empty["tracks_trash"] == 0 and empty["bytes"] == 0
    assert empty["has_cover"] is False and empty["cover_sha256"] is None

    r = await admin.get("/api/admin/storage/albums", params={"q": "кино"})
    assert r.json()["total"] == 1 and r.json()["items"][0]["uid"] == album_uid
    r = await admin.get("/api/admin/storage/albums", params={"limit": 1, "offset": 1})
    assert r.json()["total"] == 3 and len(r.json()["items"]) == 1


async def test_blobs_filters_refs_and_orphans(admin_app):
    _, admin = admin_app
    sha_track, _ = await _store_blob(b"referenced-by-track")
    sha_cover, _ = await _store_blob(b"referenced-by-album", kind="cover", content_type="image/jpeg")
    sha_orphan, _ = await _store_blob(b"no-references")
    async with db.session_scope() as s:
        album_id, _ = await _make_album_in(s, "Альбом", "Артист")
        blob_track = (await s.execute(select(Blob).where(Blob.sha256 == sha_track))).scalar_one()
        blob_cover = (await s.execute(select(Blob).where(Blob.sha256 == sha_cover))).scalar_one()
        album = await s.get(Album, album_id)
        assert album is not None
        album.cover_blob_id = blob_cover.id
        # a trashed track still references its blob, so it is not an orphan
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="В корзине",
                artist="Артист",
                album_id=album_id,
                blob_id=blob_track.id,
                deleted_at=utcnow() - timedelta(hours=1),
                fingerprint="артист|в корзине",
            )
        )

    r = await admin.get("/api/admin/storage/blobs")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3
    by_sha = {item["sha256"]: item for item in body["items"]}
    assert by_sha[sha_track]["tracks_refs"] == 1 and by_sha[sha_track]["albums_refs"] == 0
    assert by_sha[sha_track]["orphan"] is False
    assert by_sha[sha_track]["object_key"] == f"audio/{sha_track}"
    assert by_sha[sha_cover]["albums_refs"] == 1 and by_sha[sha_cover]["tracks_refs"] == 0
    assert by_sha[sha_cover]["object_key"] == f"covers/{sha_cover}"
    assert by_sha[sha_orphan]["orphan"] is True
    assert by_sha[sha_orphan]["object_key"] == f"audio/{sha_orphan}"

    r = await admin.get("/api/admin/storage/blobs", params={"orphan": "true"})
    assert [x["sha256"] for x in r.json()["items"]] == [sha_orphan]
    r = await admin.get("/api/admin/storage/blobs", params={"orphan": "false"})
    assert r.json()["total"] == 2
    r = await admin.get("/api/admin/storage/blobs", params={"kind": "cover"})
    assert [x["sha256"] for x in r.json()["items"]] == [sha_cover]
    r = await admin.get("/api/admin/storage/blobs", params={"status": "committed"})
    assert r.json()["total"] == 3
    r = await admin.get("/api/admin/storage/blobs", params={"status": "pending"})
    assert r.json()["total"] == 0
    r = await admin.get("/api/admin/storage/blobs", params={"q": sha_orphan[:10]})
    assert r.json()["total"] == 1 and r.json()["items"][0]["sha256"] == sha_orphan
    r = await admin.get("/api/admin/storage/blobs", params={"limit": 1, "offset": 0})
    assert r.json()["total"] == 3 and len(r.json()["items"]) == 1


async def test_blob_content_get_head_range_and_download(admin_app):
    _, admin = admin_app
    data = b"0123456789"
    sha, _ = await _store_blob(data, kind="audio", content_type="audio/mpeg")
    url = f"/api/admin/storage/blobs/{sha}/content"

    r = await admin.get(url)
    assert r.status_code == 200, r.text
    assert r.content == data
    assert r.headers["content-length"] == "10"
    assert r.headers["content-type"].startswith("audio/mpeg")
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["cache-control"] == "no-store"
    assert r.headers["content-disposition"].startswith("inline;")

    r = await admin.head(url)
    assert r.status_code == 200
    assert r.content == b""
    assert r.headers["content-length"] == "10"
    assert r.headers["accept-ranges"] == "bytes"
    assert r.headers["cache-control"] == "no-store"

    r = await admin.get(url, headers={"range": "bytes=2-5"})
    assert r.status_code == 206
    assert r.content == b"2345"
    assert r.headers["content-range"] == "bytes 2-5/10"
    assert r.headers["content-length"] == "4"

    r = await admin.get(url, headers={"range": "bytes=7-"})
    assert r.status_code == 206 and r.content == b"789"
    assert r.headers["content-range"] == "bytes 7-9/10"

    r = await admin.get(url, headers={"range": "bytes=-3"})
    assert r.status_code == 206 and r.content == b"789"
    assert r.headers["content-range"] == "bytes 7-9/10"

    r = await admin.get(url, headers={"range": "bytes=50-60"})
    assert r.status_code == 416
    assert r.headers["content-range"] == "bytes */10"

    r = await admin.get(url, headers={"range": "bytes=5-2"})
    assert r.status_code == 416
    assert r.headers["content-range"] == "bytes */10"

    r = await admin.get(url, params={"download": "true"})
    assert r.status_code == 200
    assert r.headers["content-disposition"] == f'attachment; filename="{sha[:12]}.mp3"'

    r = await admin.get("/api/admin/storage/blobs/" + "0" * 64 + "/content")
    assert r.status_code == 404
    r = await admin.get("/api/admin/storage/blobs/not-a-sha/content")
    assert r.status_code == 404
    r = await admin.get("/api/admin/storage/blobs/..%2F..%2Fetc%2Fpasswd/content")
    assert r.status_code == 404

    async with db.session_scope() as s:
        row = (await s.execute(select(Blob).where(Blob.sha256 == sha))).scalar_one()
        row.status = "deleted"
    r = await admin.get(url)
    assert r.status_code == 404 and r.json()["detail"] == "Объект удалён в хранилище"
    assert (await admin.head(url)).status_code == 404

    missing_data = b"row-without-object"
    missing_sha = hashlib.sha256(missing_data).hexdigest()
    async with db.session_scope() as s:
        s.add(
            Blob(
                sha256=missing_sha,
                size=len(missing_data),
                content_type="audio/mpeg",
                kind="audio",
                status="committed",
                committed_at=utcnow(),
            )
        )
    r = await admin.get(f"/api/admin/storage/blobs/{missing_sha}/content")
    assert r.status_code == 404 and r.json()["detail"] == "Файл отсутствует в хранилище"


async def test_gc_endpoint_deletes_old_orphans_keeps_referenced_and_fresh(admin_app):
    _, admin = admin_app
    old_data = b"old-orphan-object"
    old_sha = hashlib.sha256(old_data).hexdigest()
    fresh_data = b"fresh-orphan-object"
    fresh_sha = hashlib.sha256(fresh_data).hexdigest()
    ref_data = b"referenced-object"
    ref_sha = hashlib.sha256(ref_data).hexdigest()
    b = backend()
    for sha, data in ((old_sha, old_data), (fresh_sha, fresh_data), (ref_sha, ref_data)):
        await b.put(blobs.object_key(sha, "audio"), data, content_type="audio/mpeg")
    old = utcnow() - timedelta(days=3)
    now = utcnow()
    async with db.session_scope() as s:
        s.add(
            Blob(
                sha256=old_sha,
                size=len(old_data),
                content_type="audio/mpeg",
                kind="audio",
                status="committed",
                created_at=old,
                committed_at=old,
                verified_at=old,
            )
        )
        s.add(
            Blob(
                sha256=fresh_sha,
                size=len(fresh_data),
                content_type="audio/mpeg",
                kind="audio",
                status="committed",
                created_at=now,
                committed_at=now,
                verified_at=now,
            )
        )
        ref_blob = Blob(
            sha256=ref_sha,
            size=len(ref_data),
            content_type="audio/mpeg",
            kind="audio",
            status="committed",
            created_at=old,
            committed_at=old,
            verified_at=old,
        )
        s.add(ref_blob)
        await s.flush()
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Активный",
                artist="Артист",
                blob_id=ref_blob.id,
                fingerprint="артист|активный",
            )
        )

    r = await admin.post("/api/admin/storage/gc")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["objects"] >= 1 and body["rows"] >= 1

    async with db.session_scope() as s:
        old_row = (await s.execute(select(Blob).where(Blob.sha256 == old_sha))).scalar_one()
        fresh_row = (await s.execute(select(Blob).where(Blob.sha256 == fresh_sha))).scalar_one()
        ref_row = (await s.execute(select(Blob).where(Blob.sha256 == ref_sha))).scalar_one()
        audit = (await s.execute(select(LibraryAudit).where(LibraryAudit.action == "storage_gc"))).scalar_one_or_none()
        assert old_row.status == "deleted"
        assert fresh_row.status == "committed"
        assert ref_row.status == "committed"
        assert audit is not None and audit.target_type == "storage" and audit.target_id == "gc"
        assert audit.details_json.get("objects") == body["objects"]

    assert await b.head(blobs.object_key(old_sha, "audio")) is None
    assert await b.head(blobs.object_key(fresh_sha, "audio")) is not None
    assert await b.head(blobs.object_key(ref_sha, "audio")) is not None


async def test_purge_trash_removes_trashed_and_empty_album_and_audits(admin_app):
    _, admin = admin_app
    async with db.session_scope() as s:
        album_a, _ = await _make_album_in(s, "С активным", "Артист")
        album_b, _ = await _make_album_in(s, "Только корзина", "Артист")
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Активный",
                artist="Артист",
                album_id=album_a,
                fingerprint="артист|активный",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Удалённый 1",
                artist="Артист",
                album_id=album_a,
                deleted_at=utcnow() - timedelta(minutes=5),
                fingerprint="артист|удалённый 1",
            )
        )
        s.add(
            Track(
                uid=str(uuid.uuid4()),
                title="Удалённый 2",
                artist="Артист",
                album_id=album_b,
                deleted_at=utcnow() - timedelta(minutes=5),
                fingerprint="артист|удалённый 2",
            )
        )

    r = await admin.post("/api/admin/storage/trash/purge")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "purged": 2}

    async with db.session_scope() as s:
        tracks = list((await s.execute(select(Track))).scalars())
        assert [t.title for t in tracks] == ["Активный"]
        albums = list((await s.execute(select(Album))).scalars())
        assert [a.id for a in albums] == [album_a]
        audit = (await s.execute(select(LibraryAudit).where(LibraryAudit.action == "purge_trash"))).scalar_one_or_none()
        assert audit is not None and audit.details_json.get("purged") == 2

    r = await admin.post("/api/admin/storage/trash/purge")
    assert r.status_code == 200 and r.json()["purged"] == 0


async def test_permanent_delete_only_from_trash_and_audits(admin_app):
    _, admin = admin_app
    data = b"permanent-delete-bytes"
    sha, _ = await _store_blob(data)
    b = backend()
    async with db.session_scope() as s:
        blob = (await s.execute(select(Blob).where(Blob.sha256 == sha))).scalar_one()
        album_with_active, _ = await _make_album_in(s, "С активным", "Артист")
        album_trash_only, _ = await _make_album_in(s, "Только корзина", "Артист")
        active_uid = str(uuid.uuid4())
        active_id = None
        s.add(
            Track(
                uid=active_uid,
                title="Активный",
                artist="Артист",
                album_id=album_with_active,
                blob_id=blob.id,
                fingerprint="артист|активный",
            )
        )
        trash_uid = str(uuid.uuid4())
        s.add(
            Track(
                uid=trash_uid,
                title="В корзине 1",
                artist="Артист",
                album_id=album_with_active,
                blob_id=blob.id,
                deleted_at=utcnow() - timedelta(minutes=1),
                fingerprint="артист|в корзине 1",
            )
        )
        trash_only_id = 0
        t = Track(
            uid=str(uuid.uuid4()),
            title="В корзине 2",
            artist="Артист",
            album_id=album_trash_only,
            deleted_at=utcnow() - timedelta(minutes=1),
            fingerprint="артист|в корзине 2",
        )
        s.add(t)
        await s.flush()
        trash_only_id = t.id
        active_id = (await s.execute(select(Track.id).where(Track.uid == active_uid))).scalar_one()
    assert active_id is not None and trash_only_id > 0

    r = await admin.delete(f"/api/admin/storage/tracks/{active_uid}")
    assert r.status_code == 409
    assert r.json()["detail"] == "Сначала переместите трек в корзину"

    r = await admin.delete(f"/api/admin/storage/tracks/{trash_uid}")
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True}
    async with db.session_scope() as s:
        assert (await s.execute(select(Track).where(Track.uid == trash_uid))).scalar_one_or_none() is None
        assert (await s.get(Album, album_with_active)) is not None
        blob_row = (await s.execute(select(Blob).where(Blob.sha256 == sha))).scalar_one()
        assert blob_row.status == "committed"
        audit = (
            await s.execute(select(LibraryAudit).where(LibraryAudit.action == "delete_track_permanent"))
        ).scalar_one_or_none()
        assert audit is not None and audit.details_json.get("track_id") is not None
    assert await b.head(blobs.object_key(sha, "audio")) is not None

    r = await admin.delete(f"/api/admin/storage/tracks/{trash_only_id}")
    assert r.status_code == 200
    async with db.session_scope() as s:
        assert (await s.get(Album, album_trash_only)) is None
        assert (await s.execute(select(Track).where(Track.id == trash_only_id))).scalar_one_or_none() is None

    r = await admin.delete("/api/admin/storage/tracks/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404


async def test_permanent_delete_accepts_uid_and_numeric_id(admin_app):
    _, admin = admin_app
    async with db.session_scope() as s:
        album_id, _ = await _make_album_in(s, "Альбом", "Артист")
        t1 = Track(
            uid=str(uuid.uuid4()),
            title="1",
            artist="А",
            album_id=album_id,
            deleted_at=utcnow() - timedelta(1),
            fingerprint="а|1",
        )
        t2 = Track(
            uid=str(uuid.uuid4()),
            title="2",
            artist="А",
            album_id=album_id,
            deleted_at=utcnow() - timedelta(1),
            fingerprint="а|2",
        )
        s.add_all([t1, t2])
        await s.flush()
        uid1, id2 = t1.uid, t2.id
    assert (await admin.delete(f"/api/admin/storage/tracks/{uid1}")).status_code == 200
    assert (await admin.delete(f"/api/admin/storage/tracks/{id2}")).status_code == 200
    async with db.session_scope() as s:
        assert (await s.execute(select(Track))).scalars().all() == []
        assert (await s.get(Album, album_id)) is None
