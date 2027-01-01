"""Public Spotify resolver: link parsing, embed normalization, egress safety, limits and cache (no real network)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import httpx
import pytest
import respx

from app import spotify_public as sp
from app.spotify_public import (
    SpotifyGeoBlocked,
    SpotifyNotFound,
    SpotifyResolver,
    SpotifyTooLarge,
    SpotifyUnavailable,
    UnsupportedSpotifyLink,
    normalize_spotify_ref,
    parse_spotify_ref,
)

FIX = Path(__file__).parent / "fixtures" / "links"
TRACK_ID = "2hhGjYncdykHxnxuqMURnN"
ALBUM_ID = "2noRn2Aes5aoNVsU6iWThc"
PLAYLIST_ID = "37i9dQZF1DXcBWIGoYBM5M"


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def embed_html(data: dict) -> str:
    return (
        '<html><body><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(data, ensure_ascii=False)
        + "</script></body></html>"
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            f"https://open.spotify.com/track/{TRACK_ID}?si=x&utm_source=copy-link&context=spotify%3Aplaylist%3Ax",
            ("track", TRACK_ID),
        ),
        (f"https://open.spotify.com/intl-de/album/{ALBUM_ID}?si=1", ("album", ALBUM_ID)),
        (f"https://open.spotify.com/embed/playlist/{PLAYLIST_ID}", ("playlist", PLAYLIST_ID)),
        (f"spotify:track:{TRACK_ID}", ("track", TRACK_ID)),
        (f"spotify:album:{ALBUM_ID}", ("album", ALBUM_ID)),
        (f"spotify:playlist:{PLAYLIST_ID}", ("playlist", PLAYLIST_ID)),
        (f"http://open.spotify.com/track/{TRACK_ID}", ("track", TRACK_ID)),
    ],
)
def test_parse_spotify_ref_formats(raw: str, expected: tuple[str, str]) -> None:
    parsed = parse_spotify_ref(raw)
    assert isinstance(parsed, sp.SpotifyRef)
    assert (parsed.kind, parsed.id) == expected


def test_parse_spotify_short_link() -> None:
    assert parse_spotify_ref("https://spotify.link/abc") == sp.SpotifyShortLink("https://spotify.link/abc")
    assert parse_spotify_ref("https://spotify.app.link/abc") == sp.SpotifyShortLink("https://spotify.app.link/abc")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "просто текст",
        "https://example.com/track/2hhGjYncdykHxnxuqMURnN",
        "javascript:alert(1)",
        "spotify:artist:2noRn2Aes5aoNVsU6iWThc",
        f"https://open.spotify.com/artist/{ALBUM_ID}",
        "https://open.spotify.com/track/short",
        "https://open.spotify.com/track/",
        "ftp://open.spotify.com/track/2hhGjYncdykHxnxuqMURnN",
        "https://user:pass@open.spotify.com/track/2hhGjYncdykHxnxuqMURnN",
        "https://open.spotify.com/track/" + "a" * 65,
        "https://spotify.link/",
        "x" * 2049,
    ],
)
def test_parse_spotify_ref_rejects_unsupported(raw: str) -> None:
    with pytest.raises(UnsupportedSpotifyLink):
        parse_spotify_ref(raw)


def test_normalize_track_real_fixture() -> None:
    data = load("spotify_embed_track.json")
    entity = data["props"]["pageProps"]["state"]["data"]["entity"]
    out = normalize_spotify_ref("track", entity)
    assert out.kind == "track" and out.title == "原子崩し"
    assert out.artists == ["KISIDA KYODAN & THE AKEBOSI ROCKETS"]
    assert out.cover_url is not None and out.cover_url.startswith("https://")
    assert out.release_date == "2026-10-17T00:00:00Z"
    assert out.explicit is False
    assert out.track_count == 1 and out.truncated is False and out.source == "spotify"
    assert len(out.tracks) == 1
    t = out.tracks[0]
    assert (t.artist, t.title, t.duration_s, t.album) == (
        "KISIDA KYODAN & THE AKEBOSI ROCKETS",
        "原子崩し",
        208,
        None,
    )
    assert t.spotify_uri == f"spotify:track:{TRACK_ID}"
    assert "audioPreview" not in out.model_dump_json()
    assert "p.scdn.co" not in out.model_dump_json()


def test_normalize_album_fixture() -> None:
    data = load("spotify_embed_album.json")
    entity = data["props"]["pageProps"]["state"]["data"]["entity"]
    out = normalize_spotify_ref("album", entity)
    assert out.kind == "album" and out.title == "Discovery"
    assert out.artists == ["Daft Punk"]
    assert out.explicit is False
    assert len(out.tracks) == 6 and out.track_count == 6 and out.truncated is False
    first = out.tracks[0]
    assert (first.artist, first.title, first.album, first.duration_s) == (
        "Daft Punk",
        "One More Time",
        "Discovery",
        320,
    )
    assert first.spotify_uri == "spotify:track:0DiWol3AO6WpXZgp0goxAV"


def test_normalize_playlist_fixture_and_truncated() -> None:
    data = load("spotify_embed_playlist.json")
    entity = data["props"]["pageProps"]["state"]["data"]["entity"]
    out = normalize_spotify_ref("playlist", entity)
    assert out.kind == "playlist" and out.title == "Today’s Top Hits"
    assert out.artists == ["Spotify"]
    assert out.track_count == len(out.tracks) and out.truncated is False
    assert out.tracks[0].artist == "Olivia Rodrigo, Chappell Roan"
    assert out.tracks[0].title == "expectations (feat. Chappell Roan)"
    assert out.tracks[0].duration_s == 224 and out.tracks[0].album is None
    assert out.tracks[1].explicit is True

    cut = copy.deepcopy(entity)
    cut["trackList"] = cut["trackList"][:2]
    cut["trackCount"] = 50
    out2 = normalize_spotify_ref("playlist", cut)
    assert out2.track_count == 50 and out2.truncated is True and len(out2.tracks) == 2


@pytest.mark.asyncio
@respx.mock
async def test_resolver_success_and_audio_preview_never_exposed() -> None:
    route = respx.get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    resolver = SpotifyResolver()
    out = await resolver.resolve(f"https://open.spotify.com/intl-ru/track/{TRACK_ID}?si=x")
    assert route.called
    assert out.title == "原子崩し" and out.tracks[0].duration_s == 208
    dumped = out.model_dump_json()
    assert "audioPreview" not in dumped and "p.scdn.co" not in dumped


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "exc", "status_code", "fragment"),
    [
        (404, SpotifyNotFound, 404, "не найдено"),
        (451, SpotifyGeoBlocked, 451, "регион"),
        (500, SpotifyUnavailable, 502, "HTTP 500"),
    ],
)
@respx.mock
async def test_resolver_status_errors(
    status: int, exc: type[sp.SpotifyPublicError], status_code: int, fragment: str
) -> None:
    sid = "0000000000000000000001"
    respx.get(f"https://open.spotify.com/embed/track/{sid}").mock(return_value=httpx.Response(status))
    resolver = SpotifyResolver()
    with pytest.raises(exc) as e:
        await resolver.resolve(f"https://open.spotify.com/track/{sid}")
    assert e.value.status_code == status_code
    assert fragment in str(e.value)


@pytest.mark.asyncio
@respx.mock
async def test_resolver_broken_html_and_format() -> None:
    sid = "0000000000000000000002"
    respx.get(f"https://open.spotify.com/embed/album/{sid}").mock(
        return_value=httpx.Response(200, text="<html>nothing</html>")
    )
    with pytest.raises(SpotifyUnavailable) as e:
        await SpotifyResolver().resolve(f"https://open.spotify.com/album/{sid}")
    assert e.value.status_code == 502 and "не удалось прочитать" in str(e.value)

    bad = {"props": {"pageProps": {"state": {"data": {}}}}}
    respx.get(f"https://open.spotify.com/embed/album/{sid}").mock(
        return_value=httpx.Response(200, text=embed_html(bad))
    )
    with pytest.raises(SpotifyUnavailable) as e2:
        await SpotifyResolver().resolve(f"https://open.spotify.com/album/{sid}")
    assert e2.value.status_code == 502 and "не содержит" in str(e2.value)


@pytest.mark.asyncio
@respx.mock
async def test_resolver_short_link_redirect_and_ssrf() -> None:
    respx.get("https://spotify.link/ok").mock(
        return_value=httpx.Response(302, headers={"location": f"https://open.spotify.com/track/{TRACK_ID}?si=1"})
    )
    respx.get(f"https://open.spotify.com/track/{TRACK_ID}").mock(return_value=httpx.Response(200, text="<html></html>"))
    embed = respx.get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    out = await SpotifyResolver().resolve("https://spotify.link/ok")
    assert out.title == "原子崩し" and embed.called

    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "spotify.link":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
        return httpx.Response(200, text="secret")

    transport = httpx.MockTransport(handler)
    original = sp.make_client

    def client_factory(**kwargs):
        return httpx.AsyncClient(transport=transport, headers=kwargs.get("headers"))

    sp.make_client = client_factory  # type: ignore[assignment]
    try:
        with pytest.raises(UnsupportedSpotifyLink):
            await SpotifyResolver().resolve("https://spotify.link/evil")
    finally:
        sp.make_client = original
    assert seen == ["https://spotify.link/evil"]
    assert all("169.254.169.254" not in u for u in seen)


@pytest.mark.asyncio
@respx.mock
async def test_resolver_too_large_and_timeout() -> None:
    sid = "0000000000000000000003"
    respx.get(f"https://open.spotify.com/embed/track/{sid}").mock(return_value=httpx.Response(200, text="x" * 500))
    with pytest.raises(SpotifyTooLarge) as e:
        await SpotifyResolver(max_bytes=100).resolve(f"https://open.spotify.com/track/{sid}")
    assert e.value.status_code == 413

    sid2 = "0000000000000000000004"
    respx.get(f"https://open.spotify.com/embed/track/{sid2}").mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(SpotifyUnavailable) as e2:
        await SpotifyResolver().resolve(f"https://open.spotify.com/track/{sid2}")
    assert e2.value.status_code == 502 and "вовремя" in str(e2.value)


@pytest.mark.asyncio
@respx.mock
async def test_resolver_cache_ttl_and_errors_not_cached() -> None:
    clock = [1000.0]
    resolver = SpotifyResolver(ttl_s=600, clock=lambda: clock[0])
    route = respx.get(f"https://open.spotify.com/embed/track/{TRACK_ID}").mock(
        return_value=httpx.Response(200, text=embed_html(load("spotify_embed_track.json")))
    )
    await resolver.resolve(f"https://open.spotify.com/track/{TRACK_ID}")
    await resolver.resolve(f"https://open.spotify.com/track/{TRACK_ID}")
    assert route.call_count == 1
    clock[0] += 601
    await resolver.resolve(f"https://open.spotify.com/track/{TRACK_ID}")
    assert route.call_count == 2

    sid = "0000000000000000000005"
    err_route = respx.get(f"https://open.spotify.com/embed/track/{sid}").mock(return_value=httpx.Response(404))
    for _ in range(2):
        with pytest.raises(SpotifyNotFound):
            await resolver.resolve(f"https://open.spotify.com/track/{sid}")
    assert err_route.call_count == 2
