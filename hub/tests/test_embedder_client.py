"""Contract tests of the Hub's EmbedderClient against the stateless `POST /v2/compute` API (httpx.MockTransport)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from app.mixes import embedder

BASE = "http://embedder.test"


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(embedder, "get_settings", lambda: SimpleNamespace(embedder_url=BASE, embedder_token=""))


async def test_compute_posts_items_and_parses_results_and_rejected(settings):
    items = [
        {"key": "dz:1", "url": "https://cdn.test/1.mp3"},
        {"key": "lib:x", "path": "Artist/Album/x.mp3"},
        {"key": "dz:bad", "url": "https://cdn.test/gone.mp3"},
    ]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "model": "fake",
                "dim": 2,
                "results": {
                    "dz:1": {"vector": [0.6, 0.8], "seconds": 1.5},
                    "lib:x": {"vector": [1.0, 0.0], "seconds": 0.4},
                },
                "rejected": [{"key": "dz:bad", "error": "HTTP 404"}],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await embedder.EmbedderClient(http).compute(items)

    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST" and request.url.path == "/v2/compute"
    assert json.loads(request.content) == {"items": items}
    assert result.model == "fake" and result.dim == 2
    assert result.results["dz:1"].vector == [0.6, 0.8]
    assert result.results["dz:1"].seconds == pytest.approx(1.5)
    assert result.results["lib:x"].vector == [1.0, 0.0]
    assert [(r.key, r.error) for r in result.rejected] == [("dz:bad", "HTTP 404")]
    assert set(result.results) | {r.key for r in result.rejected} == {i["key"] for i in items}


async def test_compute_batches_items_and_merges_results_and_rejected(settings, monkeypatch):
    monkeypatch.setattr(embedder, "MAX_ITEMS", 2)
    calls: list[list[dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        batch = json.loads(request.content)["items"]
        calls.append(batch)
        results = {}
        rejected = []
        for item in batch:
            key = item["key"]
            if key == "dz:bad":
                rejected.append({"key": key, "error": "у трека нет превью Deezer"})
            else:
                results[key] = {"vector": [1.0, 0.0], "seconds": 0.5}
        return httpx.Response(200, json={"model": "fake", "dim": 2, "results": results, "rejected": rejected})

    items = [
        {"key": "dz:1", "url": "https://cdn.test/1.mp3"},
        {"key": "dz:bad", "url": "https://cdn.test/bad.mp3"},
        {"key": "lib:x", "path": "x.mp3"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await embedder.EmbedderClient(http).compute(items)

    assert calls == [items[:2], items[2:]]
    assert result.model == "fake" and result.dim == 2
    assert list(result.results) == ["dz:1", "lib:x"]
    assert [(r.key, r.error) for r in result.rejected] == [("dz:bad", "у трека нет превью Deezer")]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503),
        httpx.Response(200, json={"model": "fake", "dim": 2, "results": {}, "rejected": []}),
        httpx.Response(200, json={"model": "fake", "dim": 2, "results": {"a": {"vector": [1.0], "seconds": 1}}}),
        httpx.Response(200, json={"nonsense": True}),
    ],
    ids=["unavailable", "missing-item", "wrong-dimension", "malformed"],
)
async def test_compute_failures_and_malformed_replies_are_embedder_down(settings, response):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _request: response)) as http:
        with pytest.raises(embedder.EmbedderDown):
            await embedder.EmbedderClient(http).compute([{"key": "a", "url": "https://cdn.test/a.mp3"}])


async def test_compute_connect_error_is_embedder_down(settings):
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(embedder.EmbedderDown):
            await embedder.EmbedderClient(http).compute([{"key": "a", "path": "a.mp3"}])


async def test_compute_empty_requests_do_not_call_service(settings):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        raise AssertionError("no request expected")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await embedder.EmbedderClient(http).compute([])
    assert result.model == "" and result.dim == 0 and result.results == {} and result.rejected == []
    assert seen == []


async def test_compute_deduplicates_keys_and_rejects_empty_key(settings):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        keys = [item["key"] for item in body["items"]]
        return httpx.Response(
            200,
            json={
                "model": "fake",
                "dim": 2,
                "results": {key: {"vector": [1.0, 0.0], "seconds": 0.1} for key in keys},
                "rejected": [],
            },
        )

    items = [
        {"key": "dz:1", "url": "https://cdn.test/first.mp3"},
        {"key": "dz:1", "url": "https://cdn.test/duplicate.mp3"},
        {"key": "lib:x", "path": "x.mp3"},
    ]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        result = await embedder.EmbedderClient(http).compute(items)
    assert seen == [{"items": [items[0], items[2]]}]
    assert list(result.results) == ["dz:1", "lib:x"]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(embedder.EmbedderDown, match="key"):
            await embedder.EmbedderClient(http).compute([{"key": "", "url": "https://cdn.test/a.mp3"}])


async def test_compute_rejects_model_or_dim_change_between_batches(settings, monkeypatch):
    monkeypatch.setattr(embedder, "MAX_ITEMS", 1)
    bodies = iter(
        [
            {"model": "fake", "dim": 2, "results": {"a": {"vector": [1.0, 0.0], "seconds": 0.1}}, "rejected": []},
            {"model": "fake", "dim": 3, "results": {"b": {"vector": [1.0, 0.0, 0.0], "seconds": 0.1}}, "rejected": []},
        ]
    )

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=next(bodies))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(embedder.EmbedderDown, match="changed model or dim"):
            await embedder.EmbedderClient(http).compute(
                [{"key": "a", "url": "https://cdn.test/a.mp3"}, {"key": "b", "url": "https://cdn.test/b.mp3"}]
            )

    bodies = iter(
        [
            {"model": "one", "dim": 2, "results": {"a": {"vector": [1.0, 0.0], "seconds": 0.1}}, "rejected": []},
            {"model": "two", "dim": 2, "results": {"b": {"vector": [1.0, 0.0], "seconds": 0.1}}, "rejected": []},
        ]
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(embedder.EmbedderDown, match="changed model or dim"):
            await embedder.EmbedderClient(http).compute(
                [{"key": "a", "url": "https://cdn.test/a.mp3"}, {"key": "b", "url": "https://cdn.test/b.mp3"}]
            )


async def test_health_returns_state_and_maps_failures_to_embedder_down(settings):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _request: httpx.Response(200, json={"status": "ok", "model": "fake", "state": "ready", "dim": 2})
        )
    ) as http:
        got = await embedder.EmbedderClient(http).health()
    assert got["status"] == "ok" and got["model"] == "fake" and got["state"] == "ready"

    def broken(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with httpx.AsyncClient(transport=httpx.MockTransport(broken)) as http:
        with pytest.raises(embedder.EmbedderDown, match="/healthz"):
            await embedder.EmbedderClient(http).health()


async def test_text_vector_posts_text_and_validates_response(settings):
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/text"
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"model": "fake", "dim": 2, "vector": [0.6, 0.8]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        got = await embedder.EmbedderClient(http).text_vector("calm piano")
    assert seen == [{"text": "calm piano"}]
    assert got.model == "fake" and got.dim == 2 and got.vector == [0.6, 0.8]

    bad = httpx.Response(200, json={"model": "fake", "dim": 2, "vector": [1.0]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: bad)) as http:
        with pytest.raises(embedder.EmbedderDown, match="/text"):
            await embedder.EmbedderClient(http).text_vector("calm piano")
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503))) as http:
        with pytest.raises(embedder.EmbedderDown, match="/text"):
            await embedder.EmbedderClient(http).text_vector("calm piano")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(embedder.EmbedderDown, match="пустой текст"):
            await embedder.EmbedderClient(http).text_vector("   ")


def test_stale_space_exception_carries_409_contract():
    exc = embedder.EmbedderSpaceExpired("stale", space_id="sid", model="m")
    assert exc.status_code == 409 and exc.code == "stale_space"
    assert exc.detail == {"code": "stale_space", "space_id": "sid", "model": "m"}
