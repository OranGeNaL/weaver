"""Egress/SSRF guard regression tests."""

from __future__ import annotations

import httpx
import pytest

from app.net_guard import EgressError, ResponseTooLarge, read_limited, safe_request, validate_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/x",
        "http://10.0.0.1/x",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://[fc00::1]/",
        "http://[fe80::1]/",
        "http://[::ffff:127.0.0.1]/",
    ],
)
async def test_validate_url_blocks_private_ipv4_ipv6(url):
    with pytest.raises(EgressError):
        await validate_url(url)


@pytest.mark.parametrize("url", ["file:///etc/passwd", "gopher://x/", "ftp://example.com/a", "http:///nohost"])
async def test_validate_url_blocks_non_http_schemes(url):
    with pytest.raises(EgressError):
        await validate_url(url)


async def test_validate_url_allows_public_literal_and_allowlist():
    ok = await validate_url("https://93.184.216.34/path", allow_hosts=["example.com", "93.184.216.34"])
    assert ok.host == "93.184.216.34"
    with pytest.raises(EgressError):
        await validate_url("https://93.184.216.34/", allow_hosts=["example.com"])
    with pytest.raises(EgressError):
        await validate_url("https://evil.com/", allow_hosts=["example.com", "not-example.com"])


async def test_safe_request_revalidates_redirect_hop(monkeypatch):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "93.184.216.34":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/secret"})
        return httpx.Response(200, text="secret")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(EgressError):
            await safe_request(client, "GET", "https://93.184.216.34/start")
    assert calls == ["https://93.184.216.34/start"]


async def test_safe_request_follows_allowed_redirect():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        return httpx.Response(200, text="ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        r = await safe_request(client, "GET", "https://93.184.216.34/a")
    assert r.text == "ok" and len(calls) == 2


async def test_read_limited_stops_oversize_stream():
    async def gen():
        for _ in range(100):
            yield b"x" * 1024

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=gen())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        r = await client.get("https://93.184.216.34/stream")
        with pytest.raises(ResponseTooLarge):
            await read_limited(r, 4096)


async def test_read_limited_rejects_large_content_length():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, headers={"content-length": "999999"}))
    ) as client:
        r = await client.get("https://93.184.216.34/x")
        with pytest.raises(ResponseTooLarge):
            await read_limited(r, 1024)


async def test_spotify_short_link_rejects_cross_host_redirect(monkeypatch):
    from app.ai import links

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if "spotify.link" in request.url.host:
            return httpx.Response(302, headers={"location": "http://169.254.169.254/internal"})
        return httpx.Response(200, text="should not happen")

    transport = httpx.MockTransport(handler)

    class _Client:
        async def __aenter__(self):
            self._c = httpx.AsyncClient(transport=transport)
            self._c.headers["Accept-Language"] = "en"
            return self._c

        async def __aexit__(self, *a):
            await self._c.aclose()

    monkeypatch.setattr(links, "_http_client", lambda: _Client())
    with pytest.raises(links.LinkFetchError):
        await links._spotify_short("https://spotify.link/abc")
    assert all("169.254.169.254" not in u for u in seen)
    assert len(seen) == 1


async def test_safe_request_strict_hosts_rejects_subdomain_redirect():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "idp.test":
            return httpx.Response(307, headers={"location": "https://evil.idp.test/token"})
        return httpx.Response(200, text="stolen")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(EgressError):
            await safe_request(
                client,
                "POST",
                "https://idp.test/token",
                allow_hosts=["idp.test"],
                strict_hosts=True,
                data={"client_secret": "TOP-SECRET"},
            )
    assert calls == ["https://idp.test/token"]


async def test_safe_request_strict_hosts_allows_exact_host_redirect():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.path == "/a":
            return httpx.Response(307, headers={"location": "https://idp.test/b"})
        return httpx.Response(200, text="ok")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        r = await safe_request(
            client, "POST", "https://idp.test/a", allow_hosts=["idp.test"], strict_hosts=True, data={"x": "1"}
        )
    assert r.text == "ok" and len(calls) == 2
