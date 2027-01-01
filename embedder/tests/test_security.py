"""Embedder security: required token, auth on all endpoints, URL guard, media token scope, limits."""

from __future__ import annotations

from typing import Any

import pytest

from app.audio import AudioError, is_hub_blob_url, resolve_and_validate
from app.config import Settings
from app.main import create_app
from tests.support import running


def _settings(**over: object) -> Settings:
    base: dict[str, Any] = dict(
        token="secret-token",
        model="fake",
        device="cpu",
        music_root="/tmp",
        idle_unload_s=0,
        poll_s=0.01,
        rate_per_min=120,
        max_items=500,
    )
    base.update(over)
    return Settings(**base)


def test_requires_token_startup_fail():
    with pytest.raises(RuntimeError):
        create_app(_settings(token=""))


async def test_all_endpoints_require_bearer_including_healthz():
    settings = _settings()
    async with running(settings) as authed:
        for method, path, body in (("GET", "/healthz", None), ("POST", "/text", {"text": "x"})):
            r = await authed.request(method, path, json=body, headers={"Authorization": ""})
            assert r.status_code == 401
    async with running(settings) as authed:
        assert (await authed.get("/healthz")).status_code == 200


def test_url_guard_blocks_private_and_redirect(monkeypatch):
    settings = _settings(allowed_url_hosts="hub,rustfs,*.dzcdn.net")
    with pytest.raises(AudioError):
        resolve_and_validate("http://169.254.169.254/latest/meta-data", settings)
    with pytest.raises(AudioError):
        resolve_and_validate("http://evil.test/x", settings)
    with pytest.raises(AudioError):
        resolve_and_validate("file:///etc/passwd", settings)


def test_media_blob_token_only_exact_hub_url():
    hub = "http://hub:8080"
    sha = "a" * 64
    assert is_hub_blob_url(f"{hub}/api/media/blob/{sha}", hub)
    assert not is_hub_blob_url(f"http://evil:8080/api/media/blob/{sha}", hub)
    assert not is_hub_blob_url(f"{hub}/api/media/blob/{sha}/extra", hub)
    assert not is_hub_blob_url(f"{hub}/api/media/blob/short", hub)


async def test_max_items_and_rate_limit_429():
    settings = _settings(max_items=1, rate_per_min=1000)
    async with running(settings) as c:
        r = await c.post(
            "/v2/compute",
            json={"items": [{"key": "a", "path": "x"}, {"key": "b", "path": "y"}]},
        )
        assert r.status_code in (413, 422)
    settings = _settings(rate_per_min=1)
    async with running(settings) as c:
        first = await c.get("/healthz")
        second = await c.get("/healthz")
        assert first.status_code == 200
        assert second.status_code == 429


async def test_download_redirect_hop_revalidated(tmp_path):
    import httpx

    from app.audio import AudioError, download

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if len(seen) == 1:
            return httpx.Response(302, headers={"location": "http://127.0.0.1/secret"})
        return httpx.Response(200, content=b"secret")

    settings = _settings()
    # public literal that resolves without DNS
    settings.allowed_url_hosts = "93.184.216.34"
    settings.hub_internal_url = "http://hub:8080"
    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(AudioError):
            await download(client, "http://93.184.216.34/start", tmp_path / "a", max_bytes=1024, settings=settings)
    assert seen == ["http://93.184.216.34/start"]
