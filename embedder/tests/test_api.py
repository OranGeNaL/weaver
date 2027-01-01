import asyncio
from dataclasses import replace

import numpy as np
import pytest
import respx

from .support import running

LIB = "Artist/Album"
PREVIEW = "https://cdn.example/preview/450.mp3"


@pytest.fixture
def previews(tones):
    with respx.mock(assert_all_called=False) as mock:
        mock.get(PREVIEW).respond(200, content=tones["a450"])
        mock.get("https://cdn.example/gone.mp3").respond(404)
        mock.get("https://cdn.example/busy.mp3").respond(503)
        mock.get("https://cdn.example/huge.mp3").respond(200, content=b"\0" * (2 * 2**20))
        yield mock


async def compute(c, *items):
    r = await c.post("/v2/compute", json={"items": list(items)})
    assert r.status_code == 200, r.text
    return r.json()


async def test_compute_returns_vectors_for_path_and_url(client, previews):
    out = await compute(
        client,
        {"key": "lib:a440", "path": f"{LIB}/a440.wav"},
        {"key": "lib:a440q", "path": f"{client.app.state.engine.settings.music_root}/{LIB}/a440_quiet.wav"},
        {"key": "lib:c2000", "path": f"{LIB}/c2000.wav"},
        {"key": "dz:450", "url": PREVIEW},
    )
    assert out["model"] == "fake" and out["dim"] == 32 and out["rejected"] == []
    assert list(out["results"]) == ["lib:a440", "lib:a440q", "lib:c2000", "dz:450"]
    assert client.model.audio_calls == [4]  # one batch
    vecs = {k: np.asarray(v["vector"]) for k, v in out["results"].items()}
    for v in vecs.values():
        assert v.shape == (32,) and np.linalg.norm(v) == pytest.approx(1.0, abs=1e-4)
    assert out["results"]["lib:a440"]["seconds"] == pytest.approx(1.0, abs=0.01)  # clip_s from the middle
    assert vecs["lib:a440"] @ vecs["lib:a440q"] > vecs["lib:a440"] @ vecs["lib:c2000"]


async def test_compute_rejects_bad_items_but_returns_others(client, previews):
    out = await compute(
        client,
        {"key": "ok", "path": f"{LIB}/a440.wav"},
        {"key": "missing", "path": f"{LIB}/nope.flac"},
        {"key": "broken", "path": f"{LIB}/broken.mp3"},
        {"key": "gone", "url": "https://cdn.example/gone.mp3"},
        {"key": "busy", "url": "https://cdn.example/busy.mp3"},
        {"key": "huge", "url": "https://cdn.example/huge.mp3"},
        {"key": "escape", "path": "../../etc/passwd"},
        {"key": "ftp", "url": "ftp://x/y.mp3"},
    )
    assert list(out["results"]) == ["ok"] and len(out["results"]["ok"]["vector"]) == 32
    rejected = {r["key"]: r["error"] for r in out["rejected"]}
    assert [r["key"] for r in out["rejected"]] == [
        "missing",
        "broken",
        "gone",
        "busy",
        "huge",
        "escape",
        "ftp",
    ]
    for key, words in [
        ("missing", "no such file"),
        ("broken", "decode failed"),
        ("gone", "HTTP 404"),
        ("busy", "HTTP 503"),
        ("huge", "larger than"),
        ("escape", "outside the library"),
        ("ftp", "url must be http"),
    ]:
        assert words in rejected[key], (key, rejected[key])


async def test_compute_batches_by_batch_size(settings, library):
    async with running(replace(settings, batch=2)) as c:
        out = await compute(
            c,
            {"key": "a", "path": f"{LIB}/a440.wav"},
            {"key": "b", "path": f"{LIB}/c2000.wav"},
            {"key": "c", "path": f"{LIB}/a450.wav"},
        )
        assert set(out["results"]) == {"a", "b", "c"}
        assert c.model.audio_calls == [2, 1]


async def test_compute_all_rejected_does_not_load_the_model(client, previews):
    out = await compute(client, {"key": "gone", "url": "https://cdn.example/gone.mp3"})
    assert out == {
        "model": "fake",
        "dim": 32,
        "results": {},
        "rejected": [{"key": "gone", "error": "HTTP 404"}],
    }
    assert client.model.audio_calls == [] and client.app.state.engine.model is None


async def test_compute_validation(client):
    bad_bodies = [
        {"items": [{"key": "both", "url": PREVIEW, "path": "a.mp3"}]},
        {"items": [{"key": "neither"}]},
        {"items": [{"key": "", "path": "a.mp3"}]},
        {"items": [{"key": "dup", "path": "a.mp3"}, {"key": "dup", "path": "b.mp3"}]},
        {"items": [{"key": "a", "path": "a.mp3"}] * 5001},
    ]
    for body in bad_bodies:
        r = await client.post("/v2/compute", json=body)
        assert r.status_code == 422, (body, r.text)
    empty = await compute(client)
    assert empty["results"] == {} and empty["rejected"] == [] and empty["dim"] == 32


async def test_removed_store_routes_return_410_gone(client):
    requests = [
        ("post", "/embed", {"items": [{"key": "a", "path": f"{LIB}/a440.wav"}]}),
        ("get", "/embed/a", None),
        ("post", "/similarity", {"candidates": ["a"], "profile": [{"key": "a", "weight": 1}]}),
        ("post", "/vectors", {"keys": ["a"]}),
        ("post", "/v2/profile", {"positives": []}),
        ("post", "/v2/similarity", {"space_id": "old", "candidates": [], "facets": []}),
        ("post", "/v2/vectors", {"space_id": "old", "keys": []}),
        ("post", "/v2/project", {"space_id": "old", "keys": []}),
        ("post", "/v2/shadow", {"candidates": [], "baseline": [], "positives": []}),
    ]
    for method, path, body in requests:
        r = await getattr(client, method)(path, **({"json": body} if body is not None else {}))
        assert r.status_code == 410, (path, r.text)
        detail = r.json()["detail"]
        assert isinstance(detail, str) and "Hub" in detail
    schema = (await client.get("/openapi.json")).json()
    assert schema["paths"]["/embed"]["post"]["deprecated"] is True
    assert "/v2/compute" in schema["paths"] and "/text" in schema["paths"]


async def test_text_computes_a_vector_without_storage(client):
    r = await client.post("/text", json={"text": "calm piano"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["model"] == "fake" and body["dim"] == 32 and len(body["vector"]) == 32
    assert np.linalg.norm(body["vector"]) == pytest.approx(1.0, abs=1e-4)
    again = (await client.post("/text", json={"text": "calm piano"})).json()
    other = (await client.post("/text", json={"text": "heavy metal"})).json()
    assert again["vector"] == body["vector"] and other["vector"] != body["vector"]
    # old store-backed filters are ignored: stateless text -> vector only
    r = await client.post("/text", json={"text": "calm piano", "limit": 10, "prefix": "nd:"})
    assert r.status_code == 200 and r.json()["vector"] == body["vector"]


async def test_healthz_has_no_queue_and_no_sqlite_file_is_created(client, tmp_path):
    await compute(client, {"key": "a", "path": f"{LIB}/a440.wav"})
    h = (await client.get("/healthz")).json()
    assert h["status"] == "ok" and h["model"] == "fake" and h["state"] == "ready"
    assert h["loaded"] is True and h["device"] == "cpu" and h["dim"] == 32 and h["error"] is None
    assert h["songs_per_s"] and "queue" not in h
    assert list(tmp_path.rglob("*.sqlite*")) == []


async def test_model_load_failure_returns_503_with_russian_detail(settings, library):
    def broken(_settings):
        raise RuntimeError("CUDA out of memory")

    async with running(settings, factory=broken) as c:
        r = await c.post("/v2/compute", json={"items": [{"key": "a", "path": f"{LIB}/a440.wav"}]})
        assert r.status_code == 503 and "ошибка модели" in r.json()["detail"]
        r = await c.post("/text", json={"text": "calm piano"})
        assert r.status_code == 503 and "модель недоступна" in r.json()["detail"]
        h = (await c.get("/healthz")).json()
        assert h["state"] == "error" and "CUDA out of memory" in h["error"] and "queue" not in h


async def test_token_is_required_when_set(settings, library):
    async with running(replace(settings, token="s3cret")) as c:
        assert (await c.get("/healthz")).status_code == 200
        assert (await c.post("/v2/compute", json={"items": []})).status_code == 401
        assert (await c.post("/text", json={"text": "x"})).status_code == 401
        assert (await c.post("/embed", json={"items": []})).status_code == 401
        headers = {"Authorization": "Bearer s3cret"}
        r = await c.post("/v2/compute", json={"items": []}, headers=headers)
        assert r.status_code == 200, r.text
        assert (await c.post("/embed", json={"items": []}, headers=headers)).status_code == 410
        r = await c.post("/text", json={"text": "calm piano"}, headers=headers)
        assert r.status_code == 200, r.text


async def test_idle_unload_background_task(settings, library):
    s = replace(settings, idle_unload_s=0.02, poll_s=0.01)
    async with running(s) as c:
        await compute(c, {"key": "a", "path": f"{LIB}/a440.wav"})
        async with asyncio.timeout(5):
            while c.app.state.engine.state != "idle":  # noqa: ASYNC110
                await asyncio.sleep(0.01)
        assert c.app.state.engine.model is None
        h = (await c.get("/healthz")).json()
        assert h["state"] == "idle" and h["loaded"] is False


async def test_redirects_are_followed(client, tones):
    with respx.mock() as mock:
        mock.get("https://cdn.example/r").respond(302, headers={"Location": PREVIEW})
        target = mock.get(PREVIEW).respond(200, content=tones["a450"])
        out = await compute(client, {"key": "r", "url": "https://cdn.example/r"})
        assert target.called and set(out["results"]) == {"r"} and out["rejected"] == []
