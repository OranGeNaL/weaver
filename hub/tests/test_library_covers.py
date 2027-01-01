"""Album cover contract: upload, resized JPEG, missing cover and the 20 MB limit."""

from __future__ import annotations

import io
import uuid
from collections.abc import AsyncIterator

import httpx
import pytest
from PIL import Image
from sqlalchemy import select

from app import db
from app.models import Album, Blob
from app.storage import blobs
from tests.support import app_client


@pytest.fixture
async def client(hub_env) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as c:
            yield c


async def _make_album(title: str = "Группа крови", artist: str = "Кино") -> str:
    uid = str(uuid.uuid4())
    async with db.session_scope() as s:
        s.add(Album(uid=uid, title=title, album_artist=artist))
    return uid


def _jpeg(size: tuple[int, int] = (80, 40), color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "JPEG")
    return buf.getvalue()


async def test_put_cover_stores_blob_and_returns_has_cover(client):
    album_uid = await _make_album()
    r = await client.put(
        f"/api/library/albums/{album_uid}/cover",
        files={"file": ("cover.jpg", _jpeg(), "image/jpeg")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["uid"] == album_uid and body["has_cover"] is True

    album_out = await client.get(f"/api/library/albums/{album_uid}")
    assert album_out.status_code == 200 and album_out.json()["has_cover"] is True

    async with db.session_scope() as s:
        album = (await s.execute(select(Album).where(Album.uid == album_uid))).scalar_one()
        assert album.cover_blob_id is not None
        blob = await s.get(Blob, album.cover_blob_id)
        assert blob is not None
        assert blob.kind == blobs.COVER_KIND and blob.status == blobs.COMMITTED

    cover = await client.get(f"/api/library/albums/{album_uid}/cover")
    assert cover.status_code == 200 and cover.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(cover.content)) as im:
        assert im.format == "JPEG" and im.size == (80, 40)


async def test_get_cover_with_size_returns_resized_jpeg(client):
    album_uid = await _make_album()
    r = await client.put(
        f"/api/library/albums/{album_uid}/cover",
        files={"file": ("cover.jpg", _jpeg((320, 160)), "image/jpeg")},
    )
    assert r.status_code == 200, r.text

    full = await client.get(f"/api/library/albums/{album_uid}/cover")
    assert full.status_code == 200

    small = await client.get(f"/api/library/albums/{album_uid}/cover", params={"size": 64})
    assert small.status_code == 200, small.text
    assert small.headers["content-type"] == "image/jpeg"
    with Image.open(io.BytesIO(small.content)) as im:
        assert im.format == "JPEG"
        assert im.size == (64, 32)


async def test_get_cover_without_cover_returns_404(client):
    album_uid = await _make_album()
    r = await client.get(f"/api/library/albums/{album_uid}/cover")
    assert r.status_code == 404 and r.json()["detail"] == "Нет обложки"
    sized = await client.get(f"/api/library/albums/{album_uid}/cover", params={"size": 64})
    assert sized.status_code == 404


async def test_put_cover_over_20_mb_returns_413_and_keeps_no_cover(client):
    album_uid = await _make_album()
    too_big = b"\x00" * (20 * 1024 * 1024 + 1)
    r = await client.put(
        f"/api/library/albums/{album_uid}/cover",
        files={"file": ("huge.jpg", too_big, "image/jpeg")},
    )
    assert r.status_code == 413 and r.json()["detail"] == "Картинка слишком большая"

    assert (await client.get(f"/api/library/albums/{album_uid}/cover")).status_code == 404
    album_out = await client.get(f"/api/library/albums/{album_uid}")
    assert album_out.json()["has_cover"] is False
