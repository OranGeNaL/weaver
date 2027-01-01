"""GET /api/search/spotify-link: auth, validation, errors, limits, cache and no audio fields."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx

from app.spotify_public import SpotifyResolver
from tests.support import app_client

FIX = Path(__file__).parent / "fixtures" / "links"
TRACK_ID = "2hhGjYncdykHxnxuqMURnN"


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def embed_html(data: dict) -> str:
    return (
        '<html><body><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(data, ensure_ascii=False)
        + "</script></body></html>"
    )


@pytest.fixture
async def env(hub_env, monkeypatch):
    from app.main import create_app
    from app.services import svc

    app = create_app()
    async with app.router.lifespan_context(app):
        svc.spotify = SpotifyResolver()
        with respx.mock(assert_all_called=False) as mock:
            async with app_client(app) as client:
                yield {"client": client, "mock": mock, "app": app}


async def test_spotify_link_requires_auth(env) -> None:
    async with app_client(env["app"], login=None) as anon:
        r = await anon.get("/api/search/spotify-link", params={"url": f"https://open.spotify.com/track/{TRACK_ID}"})
    assert r.status_code == 401
    assert not env["mock"].routes


async def test_spotify_link_success_no_audio_and_no_store(env) -> None:
    env["mock"].get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    url = (
        f"https://open.spotify.com/track/{TRACK_ID}?si=e1pnO-XUSrOPeUWA_5hFLQ&utm_source=copy-link"
        "&context=spotify%3Aplaylist%3A37i9dQZF1E8OQNWfeaKLtN&rowId=61323361366431343038373630636533"
    )
    r = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["source"] == "spotify" and body["kind"] == "track"
    assert body["title"] == "原子崩し" and body["artists"] == ["KISIDA KYODAN & THE AKEBOSI ROCKETS"]
    assert body["track_count"] == 1 and body["truncated"] is False
    assert body["tracks"][0]["duration_s"] == 208
    assert "audioPreview" not in r.text and "p.scdn.co" not in r.text
    assert "preview" not in r.text.lower()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "просто текст",
        "https://example.com/track/2hhGjYncdykHxnxuqMURnN",
        "javascript:alert(1)",
        "spotify:artist:2noRn2Aes5aoNVsU6iWThc",
        "https://open.spotify.com/artist/2noRn2Aes5aoNVsU6iWThc",
        "https://open.spotify.com/track/short",
    ],
)
async def test_spotify_link_invalid_returns_400_without_network(env, url: str) -> None:
    r = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert r.status_code == 400, r.text
    assert r.headers["cache-control"] == "no-store"
    assert "detail" in r.json()
    assert not env["mock"].routes


@pytest.mark.parametrize(("status", "expected"), [(404, 404), (451, 451), (500, 502)])
async def test_spotify_link_upstream_statuses(env, status: int, expected: int) -> None:
    sid = f"0000000000000000000{status:03d}"
    env["mock"].get(f"https://open.spotify.com/embed/track/{sid}").mock(return_value=httpx.Response(status))
    r = await env["client"].get("/api/search/spotify-link", params={"url": f"https://open.spotify.com/track/{sid}"})
    assert r.status_code == expected, r.text
    assert isinstance(r.json()["detail"], str)
    assert r.headers["cache-control"] == "no-store"


async def test_spotify_link_broken_html_and_413(env) -> None:
    sid = "0000000000000000000201"
    env["mock"].get(f"https://open.spotify.com/embed/track/{sid}").mock(
        return_value=httpx.Response(200, text="<html>nothing</html>")
    )
    r = await env["client"].get("/api/search/spotify-link", params={"url": f"https://open.spotify.com/track/{sid}"})
    assert r.status_code == 502

    from app.services import svc

    svc.spotify = SpotifyResolver(max_bytes=100)
    sid2 = "0000000000000000000202"
    env["mock"].get(f"https://open.spotify.com/embed/track/{sid2}").mock(
        return_value=httpx.Response(200, text="<html>" + "x" * 500 + "</html>")
    )
    r = await env["client"].get("/api/search/spotify-link", params={"url": f"https://open.spotify.com/track/{sid2}"})
    assert r.status_code == 413 and "большой" in r.json()["detail"]


async def test_spotify_link_rate_limit_429(env) -> None:
    from app.config import get_settings
    from app.services import svc

    svc.spotify = SpotifyResolver()
    get_settings().cfg.security.search_limit = 1
    env["mock"].get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    url = f"https://open.spotify.com/track/{TRACK_ID}"
    first = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert first.status_code == 200, first.text
    second = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert second.status_code == 429
    assert int(second.headers["retry-after"]) >= 1


async def test_spotify_link_cache_hit_and_error_not_cached(env) -> None:
    route = (
        env["mock"]
        .get(f"https://open.spotify.com/embed/track/{TRACK_ID}")
        .mock(return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json"))))
    )
    url = f"https://open.spotify.com/track/{TRACK_ID}"
    for _ in range(2):
        r = await env["client"].get("/api/search/spotify-link", params={"url": url})
        assert r.status_code == 200
    assert route.call_count == 1

    sid = "0000000000000000000203"
    err_route = env["mock"].get(f"https://open.spotify.com/embed/track/{sid}").mock(return_value=httpx.Response(404))
    for _ in range(2):
        r = await env["client"].get("/api/search/spotify-link", params={"url": f"https://open.spotify.com/track/{sid}"})
        assert r.status_code == 404
    assert err_route.call_count == 2


async def test_spotify_link_429_and_errors_are_no_store(env) -> None:
    from app.config import get_settings
    from app.services import svc

    svc.spotify = SpotifyResolver()
    get_settings().cfg.security.search_limit = 1
    env["mock"].get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    url = f"https://open.spotify.com/track/{TRACK_ID}"
    first = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert first.status_code == 200
    second = await env["client"].get("/api/search/spotify-link", params={"url": url})
    assert second.status_code == 429
    assert second.headers["cache-control"] == "no-store"


async def test_downloads_over_100_items_get_russian_422(env) -> None:
    items = [{"artist": "Artist", "title": f"Track {i}"} for i in range(101)]
    r = await env["client"].post("/api/downloads", json={"items": items})
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == "Слишком много треков в одной загрузке: максимум 100"


async def test_new_playlist_name_length_limit(env) -> None:
    from app.config import get_settings
    from app.services import svc

    get_settings().cfg.security.max_download_items = 100
    svc.deezer = None
    r = await env["client"].post(
        "/api/downloads",
        json={"items": [{"artist": "A", "title": "B"}], "new_playlist_name": "x" * 513},
    )
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], (str, list))
