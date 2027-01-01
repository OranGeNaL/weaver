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
