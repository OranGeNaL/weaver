"""The taste map (INSIGHTS.md 8.2): layers, the «Грани» layout and the Hub store's projection. The vector store is
mocked with an in-process stand-in; the data is the synthetic users of test_insights.py."""

from __future__ import annotations

import pytest

from app.config import get_settings
from app.insights.maps import anchors, facet_layout
from app.mixes import embedder
from tests.test_insights import add, hub, listeners, wave_item  # noqa: F401

BASE = "http://embedder.test"
SPACE = {"model": "fake", "space_id": "snap", "dim": 2}
DIAGNOSTICS = {"available": 3, "zero_residual": [], "invalid": []}
FACETS = [
    {"id": "fa", "weight": 0.6, "members": ["lib:uK"], "center": [1, 0]},
    {"id": "fb", "weight": 0.4, "members": ["lib:uM"], "center": [0, 1]},
]
COS = {"lib:uK": [0.9, 0.1], "lib:uM": [0.1, 0.8], "dz:300": [-0.2, -0.1]}
XY = {"lib:uK": [1.0, 0.5], "lib:uM": [-1.0, 0.25], "dz:300": [0.0, -1.0]}


def profile_body(space_id="snap"):
    return {**SPACE, "space_id": space_id, "facets": FACETS, "negatives": [], "missing": [], "diagnostics": DIAGNOSTICS}


class FakeStore:
    """In-process stand-in for vector_store calls used by the taste map tests."""

    def __init__(self) -> None:
        self.profile_calls: list[dict] = []
        self.project_calls: list[dict] = []
        self.profile_handler = lambda positives, negatives: embedder.GeometryProfile(**profile_body())
        self.project_handler = None

    async def profile(self, _s, positives, negatives, **_kw):
        self.profile_calls.append({"positives": dict(positives), "negatives": list(negatives)})
        result = self.profile_handler(positives, negatives)
        if isinstance(result, Exception):
            raise result
        return result

    async def project(self, _s, keys, profile, *, basis="global", fit_keys=None):
        self.project_calls.append({"keys": list(keys), "basis": basis, "fit_keys": fit_keys})
        result = (
            self.project_handler(keys, profile, basis=basis, fit_keys=fit_keys)
            if self.project_handler is not None
            else None
        )
        if isinstance(result, Exception):
            raise result
        if result is not None:
            return result
        body_keys = list(dict.fromkeys(keys))
        found = [k for k in body_keys if k in COS]
        return embedder.GeometryProjection(
            model=profile.model,
            space_id=profile.space_id,
            dim=profile.dim,
            basis=basis,
            explained=[0.4, 0.2],
            points={k: XY[k] for k in found},
            facets={"fa": [1.0, 0.0], "fb": [-1.0, 0.0]},
            facet_cos={k: COS[k] for k in found},
            missing=[k for k in body_keys if k not in COS],
            diagnostics=embedder.GeometryDiagnostics(**DIAGNOSTICS),
        )


@pytest.fixture
def embedder_up(hub, monkeypatch):  # noqa: F811
    from app.mixes import embedding_jobs, vector_store

    monkeypatch.setenv("EMBEDDER_URL", BASE)
    get_settings.cache_clear()
    fake = FakeStore()

    async def store_available(_s):
        return True

    async def enqueue_keys(*_a, **_kw):
        return None

    monkeypatch.setattr(vector_store, "store_available", store_available)
    monkeypatch.setattr(vector_store, "profile_v2", fake.profile)
    monkeypatch.setattr(vector_store, "project_v2", fake.project)
    monkeypatch.setattr(embedding_jobs, "enqueue_keys", enqueue_keys)
    return fake


async def get_map(hub, **params):  # noqa: F811
    u = hub["ids"]["anna"]
    return await hub["admin"].get(f"/api/admin/users/{u}/taste/map", params=params)


async def test_map_layers_layout_and_missing(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    await add(
        wave_item(
            hub["ids"]["anna"], "w1", 2, ref="dz:lost", generator="lastfm_similar", artist="Нет", title="Без звука"
        )
    )
    r = await get_map(hub)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] and body["reason"] is None and body["space_id"] == "snap"
    assert body["basis"] == "global" and body["explained"] == [0.4, 0.2]
    assert body["mix_id"] == 1 and body["wave_id"] == "w1"
    assert [(f["id"], f["color_index"], (f["x"], f["y"])) for f in body["facets"]] == [
        ("fa", 0, (1.0, 0.0)),
        ("fb", 1, (-1.0, 0.0)),
    ]
    assert (body["facets"][0]["fx"], body["facets"][0]["fy"]) == pytest.approx((0, 1))
    points = {x["key"]: x for x in body["points"]}
    assert set(points) == {"lib:uK", "lib:uM", "dz:300"}
    k = points["lib:uK"]
    assert k["layers"] == ["profile", "mix"] and (k["x"], k["y"]) == (1.0, 0.5)
    assert k["facet_id"] == "fa" and k["facet_cos"] == [0.9, 0.1] and k["liked"] and k["s"] > 0
    assert k["mix_position"] == 0 and k["generator"] == "ytm_radio" and k["outcome"] == "liked"
    assert k["fy"] > 0 and abs(k["fx"]) < k["fy"]  # pulled to the 12 o'clock anchor
    m = points["lib:uM"]
    assert m["layers"] == ["profile", "wave"] and m["wave_position"] == 0 and m["facet_id"] == "fb"
    a = points["dz:300"]  # a catalog track skipped early: negative, in the mix and the wave, far from both facets
    assert a["layers"] == ["profile", "mix", "wave"] and a["facet_cos"] == [-0.2, -0.1]
    assert (a["fx"], a["fy"]) == (0, 0) and a["artist"] == "Ария" and a["negative"] is True and a["s"] < 0
    assert body["missing"] == [{"key": "dz:lost", "artist": "Нет", "title": "Без звука", "layers": ["wave"]}]
    assert embedder_up.project_calls[-1]["basis"] == "global"
    assert embedder_up.project_calls[-1]["fit_keys"] is None


async def test_map_personal_basis_fits_on_the_profile_and_picks_the_requested_lists(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    r = await get_map(hub, basis="user", mix=1, wave="w1")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["available"] and body["basis"] == "user"
    call = embedder_up.project_calls[-1]
    assert call["basis"] == "keys" and "lib:uK" in (call["fit_keys"] or [])


async def test_map_limit_truncates_the_profile_layer(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    full = (await get_map(hub, limit=2000)).json()
    cut = (await get_map(hub, limit=1)).json()
    assert full["truncated"] is False and cut["truncated"] is True
    assert {x["key"] for x in cut["points"]} <= {x["key"] for x in full["points"]}
    assert any("profile" in x["layers"] for x in cut["points"])


async def test_map_is_unavailable_without_the_embedder_or_on_v1(hub):  # noqa: F811
    await listeners(hub["ids"])
    body = (await get_map(hub)).json()
    assert body["available"] is False and body["reason"] == "embedder_off" and body["points"] == []
    assert body["basis"] == "global" and body["layout_note"]
    assert (await get_map(hub, model="v1")).json()["reason"] == "model_v1"


async def test_map_reports_pgvector_unavailable(hub, monkeypatch):  # noqa: F811
    from app import config
    from app.mixes import vector_store

    await listeners(hub["ids"])
    monkeypatch.setenv("EMBEDDER_URL", BASE)
    config.get_settings.cache_clear()

    async def unavailable(_s):
        return False

    monkeypatch.setattr(vector_store, "store_available", unavailable)
    body = (await get_map(hub)).json()
    assert body["available"] is False and body["reason"] == "pgvector_unavailable" and body["points"] == []


@pytest.mark.parametrize("error", ["down", "expired"], ids=["down", "stale"])
async def test_map_is_unavailable_when_the_projection_fails(hub, embedder_up, error):  # noqa: F811
    await listeners(hub["ids"])
    if error == "down":
        embedder_up.project_handler = lambda *_a, **_kw: embedder.EmbedderDown("down")
    else:
        embedder_up.project_handler = lambda keys, profile, **_kw: _stale_run(profile)
    body = (await get_map(hub)).json()
    expected = "embedder_down" if error == "down" else "embedder_stale_space"
    assert body["available"] is False and body["reason"] == expected and body["points"] == []


def _stale_run(_profile):
    return embedder.EmbedderSpaceExpired("stale")


async def test_map_retries_once_with_a_new_profile_after_a_stale_space(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    profiles = iter(["old", "new"])
    embedder_up.profile_handler = lambda *_a: embedder.GeometryProfile(**profile_body(next(profiles)))
    calls = {"n": 0}

    def maybe_stale(keys, profile, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            return embedder.EmbedderSpaceExpired("stale")
        return None

    embedder_up.project_handler = maybe_stale
    body = (await get_map(hub)).json()
    assert body["available"] and body["space_id"] == "new"
    assert len(embedder_up.profile_calls) == 2 and calls["n"] == 2
    # twice stale: the map is unavailable, no third try
    embedder_up.profile_handler = lambda *_a: embedder.GeometryProfile(**profile_body("a"))
    embedder_up.project_handler = lambda *_a, **_kw: embedder.EmbedderSpaceExpired("stale")
    again = (await get_map(hub)).json()
    assert again["available"] is False and again["reason"] == "embedder_stale_space"


async def test_map_unknown_lists_users_and_non_admins(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    assert (await get_map(hub, mix=999)).status_code == 404
    assert (await get_map(hub, wave="nope")).status_code == 404
    boris = hub["ids"]["boris"]
    assert (await hub["admin"].get(f"/api/admin/users/{boris}/taste/map", params={"mix": 1})).status_code == 404
    assert (await hub["admin"].get("/api/admin/users/9999/taste/map")).status_code == 404
    assert (await hub["user"].get(f"/api/admin/users/{boris}/taste/map")).status_code == 403


async def test_track_breakdown_gets_facet_cos_from_the_projection(hub, embedder_up):  # noqa: F811
    await listeners(hub["ids"])
    u = hub["ids"]["anna"]
    r = await hub["admin"].get(f"/api/admin/users/{u}/taste/track", params={"key": "lib:uK"})
    assert r.status_code == 200, r.text
    assert r.json()["facet_cos"] == {"fa": 0.9, "fb": 0.1}
    assert embedder_up.project_calls[-1]["keys"] == ["lib:uK"]
    embedder_up.project_handler = lambda *_a, **_kw: embedder.EmbedderDown("down")
    r = await hub["admin"].get(f"/api/admin/users/{u}/taste/track", params={"key": "lib:uK"})
    assert r.status_code == 200 and r.json()["facet_cos"] is None


def test_facet_layout_anchors_and_center():
    ring = anchors(3)
    assert ring[0] == pytest.approx((0, 1)) and ring[1][0] > 0 > ring[1][1]  # clockwise from 12 o'clock
    # a point close to one facet only sits on its anchor
    assert facet_layout([0.9, 0, 0]) == pytest.approx(ring[0])
    assert facet_layout([0, 0, 0.6]) == pytest.approx(ring[2])
    # no positive cosine: the center; a weak match stays near it
    assert facet_layout([-0.2, -0.1, 0]) == (0, 0) and facet_layout([]) == (0, 0)
    near = facet_layout([0.15, 0, 0])
    assert 0 < near[1] < ring[0][1] / 2
    # two equally close facets: halfway between their anchors
    mid = facet_layout([0.7, 0.7, 0])
    assert mid == pytest.approx(((ring[0][0] + ring[1][0]) / 2, (ring[0][1] + ring[1][1]) / 2))


async def test_admin_taste_get_endpoints_are_read_only_with_available_store_and_missing_keys(hub, monkeypatch):  # noqa: F811
    from sqlalchemy import event as sa_event

    from app.db import engine
    from app.mixes import vector_store

    await listeners(hub["ids"])
    monkeypatch.setenv("EMBEDDER_URL", BASE)
    get_settings.cache_clear()

    async def store_available(_s):
        return True

    async def profile_v2(_s, positives, negatives, **_kw):
        return embedder.GeometryProfile(
            **{
                **profile_body(),
                "missing": ["dz:missing", "lib:missing"],
                "diagnostics": {"available": 1, "zero_residual": [], "invalid": []},
            }
        )

    async def project_v2(_s, keys, profile, *, basis="global", fit_keys=None):
        found = [k for k in keys if k in COS]
        return embedder.GeometryProjection(
            model=profile.model,
            space_id=profile.space_id,
            dim=profile.dim,
            basis=basis,
            explained=[0.4, 0.2],
            points={k: XY[k] for k in found},
            facets={"fa": [1.0, 0.0], "fb": [-1.0, 0.0]},
            facet_cos={k: COS[k] for k in found},
            missing=[k for k in keys if k not in COS],
            diagnostics=embedder.GeometryDiagnostics(**DIAGNOSTICS),
        )

    monkeypatch.setattr(vector_store, "store_available", store_available)
    monkeypatch.setattr(vector_store, "profile_v2", profile_v2)
    monkeypatch.setattr(vector_store, "project_v2", project_v2)
    writes: list[str] = []

    def spy(_conn, _cursor, statement, *_args):
        if statement.lstrip().split(" ", 1)[0].upper() in ("INSERT", "UPDATE", "DELETE", "REPLACE"):
            writes.append(statement)

    sa_event.listen(engine().sync_engine, "before_cursor_execute", spy)
    try:
        u = hub["ids"]["anna"]
        for url in (
            f"/api/admin/users/{u}/taste",
            f"/api/admin/users/{u}/taste/track?key=lib:uK",
            f"/api/admin/users/{u}/taste/tracks",
            f"/api/admin/users/{u}/taste/map",
            f"/api/admin/users/{u}/taste/map?basis=user",
        ):
            r = await hub["admin"].get(url)
            assert r.status_code == 200, (url, r.text)
        body = (await hub["admin"].get(f"/api/admin/users/{u}/taste/map")).json()
        assert body["available"] is True and body["space_id"] == "snap"
    finally:
        sa_event.remove(engine().sync_engine, "before_cursor_execute", spy)
    assert writes == []


async def test_admin_taste_get_on_stale_or_empty_space_does_not_enqueue(hub, monkeypatch):  # noqa: F811
    from sqlalchemy import event as sa_event

    from app.db import engine
    from app.mixes import vector_store

    await listeners(hub["ids"])
    monkeypatch.setenv("EMBEDDER_URL", BASE)
    get_settings.cache_clear()

    async def store_available(_s):
        return True

    async def space_unavailable(*_a, **_kw):
        raise vector_store.SpaceUnavailable("no active space")

    monkeypatch.setattr(vector_store, "store_available", store_available)
    monkeypatch.setattr(vector_store, "profile_v2", space_unavailable)
    writes: list[str] = []

    def spy(_conn, _cursor, statement, *_args):
        if statement.lstrip().split(" ", 1)[0].upper() in ("INSERT", "UPDATE", "DELETE", "REPLACE"):
            writes.append(statement)

    sa_event.listen(engine().sync_engine, "before_cursor_execute", spy)
    try:
        u = hub["ids"]["anna"]
        taste = (await hub["admin"].get(f"/api/admin/users/{u}/taste")).json()
        assert taste["facets"] is None and taste["embedder"] == "stale_space"
        body = (await hub["admin"].get(f"/api/admin/users/{u}/taste/map")).json()
        assert body["available"] is False and body["reason"] == "embedder_stale_space"
    finally:
        sa_event.remove(engine().sync_engine, "before_cursor_execute", spy)
    assert writes == []
