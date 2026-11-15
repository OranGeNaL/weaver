"""The catalog album response keeps the `TrackOut` fields (owned/library/downloading/star) in JSON and OpenAPI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, cast

import pytest

from app.api.schemas import AlbumOut, TrackOut
from app.catalog.models import CatalogAlbum, CatalogTrack
from tests.support import FakeDeezer, app_client

TRACK_OUT_FIELDS = {"owned", "library_track_id", "uid", "downloading", "star_pending"}


@pytest.fixture
async def catalog_app(hub_env) -> AsyncIterator[tuple[Any, Any]]:
    from app.main import create_app
    from app.services import svc

    app = create_app()
    async with app.router.lifespan_context(app):
        svc.deezer = cast(Any, FakeDeezer())
        async with app_client(app) as c:
            yield app, c
        svc.deezer = None


async def test_catalog_album_response_carries_track_out_fields(catalog_app):
    _app, c = catalog_app
    r = await c.get("/api/catalog/album/dz:10")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ref"] == "dz:10" and body["title"] == "Группа крови"
    [track] = body["tracks"]
    assert TRACK_OUT_FIELDS <= track.keys()
    assert track["ref"] == "dz:100" and track["title"] == "Группа крови"
    assert track["owned"] is False and track["downloading"] is False and track["star_pending"] is False


def test_album_out_openapi_keeps_track_out_fields(catalog_app):
    app, _ = catalog_app
    schemas = app.openapi()["components"]["schemas"]
    album_props = schemas["AlbumOut"]["properties"]
    track_props = schemas["TrackOut"]["properties"]
    assert TRACK_OUT_FIELDS <= track_props.keys()
    # every domain album field survives in the response schema
    assert CatalogAlbum.model_fields.keys() <= album_props.keys()
    tracks = album_props["tracks"]["anyOf"][0]
    assert tracks["items"]["$ref"] == "#/components/schemas/TrackOut"


def test_album_out_validates_dict_tracks_as_track_out():
    d = CatalogAlbum[CatalogTrack](ref="dz:10", source="dz", id="10", title="Группа крови", artist="Кино").model_dump(
        exclude={"tracks"}
    )
    out = AlbumOut(
        **d,
        tracks=[TrackOut(ref="dz:100", source="dz", id="100", title="Группа крови", artist="Кино", owned=True)],
    )
    assert out.tracks is not None and isinstance(out.tracks[0], TrackOut)
    assert out.tracks[0].owned is True
