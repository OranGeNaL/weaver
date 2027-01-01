"""Download/candidate/SSRF/path-traversal security tests."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from fastapi import HTTPException

from app import candidate_tokens
from app.models import utcnow
from app.providers.base import ProviderError, safe_staging_path, validate_provider_id
from tests.support import app_client, cand


def test_signed_candidate_token_roundtrip_expired_rejected(hub_env):
    c = cand("123", "https://cdn.test/x.mp3")
    now = utcnow()
    token = candidate_tokens.sign_candidate(c, now=now)
    back = candidate_tokens.verify_candidate_token(token, now=now)
    assert back.provider == c.provider and back.provider_id == c.provider_id
    with pytest.raises(candidate_tokens.CandidateTokenError):
        candidate_tokens.verify_candidate_token(token, now=now + timedelta(hours=25))
    with pytest.raises(candidate_tokens.CandidateTokenError):
        candidate_tokens.verify_candidate_token(token[:-1] + ("0" if token[-1] != "0" else "1"), now=now)


def test_download_rejects_path_traversal_provider_id(tmp_path):
    with pytest.raises(ProviderError):
        validate_provider_id("../evil")
    with pytest.raises(ProviderError):
        safe_staging_path(tmp_path, "../evil.mp3")
    assert safe_staging_path(tmp_path, "ok.mp3").parent == tmp_path.resolve()


async def test_raw_candidate_unknown_rejected_422(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        r = await c.post(
            "/api/downloads",
            json={
                "items": [
                    {
                        "artist": "A",
                        "title": "B",
                        "candidate": {
                            "provider": "nope",
                            "provider_id": "1",
                            "artist": "A",
                            "title": "B",
                            "page_url": "https://evil.test/x",
                            "download_url": "http://169.254.169.254/x",
                        },
                    }
                ]
            },
        )
        assert r.status_code == 422


async def test_cover_fetch_blocks_internal_url_and_oversize(monkeypatch):
    from app.jobs import downloads

    async def fake_safe_request(client, method, url, **kwargs):
        return httpx.Response(200, headers={"content-type": "image/jpeg", "content-length": str(21 * 1024 * 1024)})

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

    monkeypatch.setattr(downloads, "make_client", lambda **kw: FakeClient())
    monkeypatch.setattr(downloads, "safe_request", fake_safe_request)
    assert await downloads.fetch_cover("https://cdn.test/cover.jpg") is None
    assert await downloads.fetch_cover("http://127.0.0.1/cover.jpg") is None


async def test_retry_url_requires_provider_allowlist():
    from app.api.downloads import candidate_from_url
    from app.providers.base import TrackQuery

    q = TrackQuery(artist="A", title="B")
    for url in ("http://127.0.0.1/x", "https://evil.test/x"):
        with pytest.raises(HTTPException):
            await candidate_from_url(url, q)


async def test_cover_fetch_rejects_internal_url_with_real_guard(monkeypatch):
    from app.jobs import downloads

    requested: list[str] = []

    class FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def request(self, method, url, **kwargs):
            requested.append(url)
            return httpx.Response(200, content=b"x")

    monkeypatch.setattr(downloads, "make_client", lambda **kw: FakeClient())
    assert await downloads.fetch_cover("http://127.0.0.1/cover.jpg") is None
    assert await downloads.fetch_cover("http://169.254.169.254/latest/meta-data") is None
    assert requested == []


async def test_cover_fetch_size_limit_stops_stream(monkeypatch):
    from app.jobs import downloads

    def handler(request: httpx.Request) -> httpx.Response:
        async def gen():
            for _ in range(8):
                yield b"x" * 512

        return httpx.Response(200, headers={"content-type": "image/jpeg"}, content=gen())

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(downloads, "make_client", lambda **kw: client)
    monkeypatch.setattr(downloads, "COVER_MAX_BYTES", 1024)
    assert await downloads.fetch_cover("https://93.184.216.34/cover.jpg") is None
    await client.aclose()


def test_download_generates_server_filename_inside_staging(tmp_path):
    from app.providers.base import server_filename

    name = server_filename("ytdlp", ".mp3", "abc_123")
    assert name == "ytdlp_abc_123.mp3"
    fallback = server_filename("ytdlp", ".mp3", "../evil")
    assert "/" not in fallback and ".." not in fallback and fallback.startswith("ytdlp_")
    assert safe_staging_path(tmp_path, name).parent == tmp_path.resolve()


def test_postcheck_unlink_only_inside_staging(tmp_path):
    from app.providers.base import safe_unlink_inside

    stage = tmp_path / "stage"
    stage.mkdir()
    inside = stage / "a.mp3"
    inside.write_bytes(b"x")
    outside = tmp_path / "outside.mp3"
    outside.write_bytes(b"x")
    assert safe_unlink_inside(stage, outside) is False and outside.exists()
    assert safe_unlink_inside(stage, inside) is True and not inside.exists()


def test_ytdlp_rejects_unsafe_provider_id_for_paths():
    from app.config import YtdlpCfg
    from app.providers.base import Candidate, ProviderError
    from app.providers.ytdlp import YtdlpProvider

    p = YtdlpProvider(YtdlpCfg())
    c = Candidate(
        provider="ytdlp",
        provider_id="../../evil",
        artist="A",
        title="B",
        page_url="https://youtube.com/watch?v=x",
    )
    with pytest.raises(ProviderError):
        p.media_url(c)


async def test_ytdlp_fetch_rejects_path_traversal_provider_id(tmp_path):
    from app.config import YtdlpCfg
    from app.providers.base import Candidate, ProviderError
    from app.providers.ytdlp import YtdlpProvider

    p = YtdlpProvider(YtdlpCfg())
    c = Candidate(
        provider="ytdlp",
        provider_id="../evil",
        artist="A",
        title="B",
        page_url="https://youtube.com/watch?v=x",
    )
    with pytest.raises(ProviderError):
        await p.fetch(c, tmp_path / "stage")
    assert not (tmp_path / "stage").exists()


async def test_download_quotas_and_rate_limit(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        get_settings().cfg.security.max_download_items = 1
        get_settings().cfg.security.downloads_limit = 2
        r = await c.post(
            "/api/downloads",
            json={"items": [{"artist": "A", "title": "B"}, {"artist": "C", "title": "D"}]},
        )
        assert r.status_code == 422
        assert r.json()["detail"] == "Слишком много треков в одной загрузке: максимум 1"
        get_settings().cfg.security.max_download_items = 100
        r = await c.post("/api/downloads", json={"items": [{"artist": "A", "title": "B"}]})
        assert r.status_code == 200, r.text
        r = await c.post("/api/downloads", json={"items": [{"artist": "C", "title": "D"}]})
        assert r.status_code == 429
