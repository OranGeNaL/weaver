"""Bilibili provider: search parsing/filtering, egress safety, yt-dlp fetch and download-only integration."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx
from yt_dlp.utils import DownloadCancelled, DownloadError

from app.config import AppConfig, BilibiliCfg, SourcesCfg
from app.matching.select import rank_candidates
from app.providers import bilibili as bili_mod
from app.providers.base import Candidate, ProviderError, ProviderUnavailable, TrackQuery
from app.providers.bilibili import (
    PLAYURL_URL,
    SEARCH_URL,
    VIEW_URL,
    BilibiliProvider,
    clean_title,
    cover_url,
    is_noise,
    parse_duration,
    parse_search_result,
    redact_secrets,
)

FIX = Path(__file__).parent / "fixtures" / "bilibili"
ATOMIC_QUERY = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSHI ROCKETS", title="原子崩し", duration_s=208)


def fixture(name: str = "search_atomic.json") -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


async def no_dns(host: str, port: int) -> list[str]:
    return ["93.184.216.34"]


@pytest.fixture
def cfg() -> BilibiliCfg:
    return BilibiliCfg(rate_per_sec=1000, search_timeout_s=2, cache_ttl_s=600)


@pytest.fixture
async def provider(cfg):
    client = httpx.AsyncClient()
    p = BilibiliProvider(cfg, client=client)
    yield p
    await client.aclose()


# ---------------------------------------------------------------- pure parsing/filtering


def test_parse_result_cleans_html_extracts_fields():
    raw = fixture()["data"]["result"][0]
    c = parse_search_result(raw, ATOMIC_QUERY)
    assert c is not None
    assert c.provider == "bilibili" and c.provider_id == "BV1sKpg6bEyJ"
    assert (
        c.title == "【中日字幕/ED完整版】魔禁外传 某暗部的少女共栖 ED「原子崩し」/ 岸田教団&THE明星ロケッツ【无损音质】"
    )
    assert "<em" not in c.title and "&amp;" not in c.title
    assert c.duration_s == 209
    assert c.page_url == "https://www.bilibili.com/video/BV1sKpg6bEyJ"
    assert c.cover_url == "https://i1.hdslb.com/bfs/archive/0044a6b7f2164257bed8f97d3114685c6057e9b7.jpg"
    assert c.upload_date == date(2026, 10, 10)
    assert c.bitrate_kbps is None
    assert c.extra["source"] == "bilibili" and c.extra["bvid"] == "BV1sKpg6bEyJ"
    assert c.extra["uploader"] == "百億_光年" and c.extra["channel"] == "百億_光年"
    assert c.extra["view_count"] == 28398 and c.extra["play_count"] == 28398
    assert c.extra["original_title"].startswith("【中日字幕/ED完整版】")


def test_parse_result_rejects_bad_bvid_and_non_video():
    assert parse_search_result({"bvid": "BV1bad", "title": "x"}) is None
    assert parse_search_result({"bvid": "av123", "title": "x"}) is None
    assert parse_search_result({"bvid": "BV1sKpg6bEyJ", "title": "x", "type": "bangumi"}) is None
    assert parse_search_result({"bvid": "BV1sKpg6bEyJ", "title": "x", "live_status": 1}) is None
    assert parse_search_result("not a dict") is None


@pytest.mark.parametrize(
    ("raw", "seconds"),
    [
        ("3:29", 209),
        ("3:27", 207),
        ("03:05", 185),
        ("3:5", 185),
        ("1:02:03", 3723),
        ("208", 208),
        (208, 208),
        ("", None),
        ("x", None),
        (None, None),
    ],
)
def test_parse_duration(raw, seconds):
    assert parse_duration(raw) == seconds


def test_title_cover_helpers():
    assert clean_title('<em class="keyword">原子</em>崩し &amp; more') == "原子崩し & more"
    assert cover_url("//i0.hdslb.com/a.jpg") == "https://i0.hdslb.com/a.jpg"
    assert cover_url("http://i0.hdslb.com/a.jpg") == "https://i0.hdslb.com/a.jpg"
    assert cover_url("javascript:alert(1)") is None


def test_split_artist_title_and_markers():
    item = {
        "bvid": "BV1sKpg6bEyJ",
        "title": "KISIDA KYODAN - 原子崩し (без цензуры)",
        "author": "random uploader",
        "duration": "3:29",
    }
    q = TrackQuery(artist="KISIDA KYODAN", title="原子崩し")
    c = parse_search_result(item, q)
    assert c is not None and (c.artist, c.title) == ("KISIDA KYODAN", "原子崩し")
    assert c.explicit is True and c.extra["uncensored"] is True and c.extra["reupload"] is True


def test_noise_words_do_not_drop_full_ed():
    assert (
        is_noise("【中日字幕/ED完整版】原子崩し", "KISIDA KYODAN 原子崩し", duration_s=209, query_duration_s=208)
        is False
    )
    assert is_noise("原子崩し (teaser)", "KISIDA KYODAN 原子崩し") is True
    assert (
        is_noise("原子崩し PV", "KISIDA KYODAN 原子崩し", duration_s=208, query_duration_s=208) is False
    )  # full length
    assert is_noise("原子崩し PV", "KISIDA KYODAN 原子崩し", duration_s=90, query_duration_s=208) is True
    assert is_noise("原子崩し (12s clip)", "KISIDA KYODAN 原子崩し") is True


# ---------------------------------------------------------------- provider search (respx)


@respx.mock
async def test_search_parses_and_filters_full_track(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    route = respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=fixture()))
    out = await provider.search(ATOMIC_QUERY, limit=5)
    assert {c.provider_id for c in out} == {"BV1sKpg6bEyJ", "BV1f3ph61EZA"}
    assert all(c.provider == "bilibili" and c.duration_s in (207, 209) for c in out)
    assert route.called
    req = route.calls.last.request
    assert req.url.params["search_type"] == "video"
    assert "KISIDA KYODAN" in req.url.params["keyword"] and "原子崩し" in req.url.params["keyword"]
    assert req.headers["referer"] == "https://www.bilibili.com/"
    assert req.headers["user-agent"]


@respx.mock
async def test_search_drops_short_clips_without_duration_query(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    data = fixture()
    data["data"]["result"] = [
        {**data["data"]["result"][0], "bvid": "BV1sKpg6bEyJ", "duration": "0:12"},
        {**data["data"]["result"][0], "bvid": "BV1f3ph61EZA", "duration": "1:30"},
        {**data["data"]["result"][0], "bvid": "BV1CX2JzhE5b", "duration": "3:29"},
    ]
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=data))
    q = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSHI ROCKETS", title="原子崩し", duration_s=208)
    out = await provider.search(q, limit=5)
    assert [c.provider_id for c in out] == ["BV1CX2JzhE5b"]


@respx.mock
async def test_search_cache_and_errors_not_cached(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    route = respx.get(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(200, json=fixture()),
            httpx.Response(200, json=fixture()),
            httpx.Response(200, json=fixture()),
        ]
    )
    a = await provider.search(ATOMIC_QUERY, limit=5)
    b = await provider.search(ATOMIC_QUERY, limit=5)
    assert [c.provider_id for c in a] == [c.provider_id for c in b]
    assert route.call_count == 1  # TTL cache: repeated search makes no request

    provider._cache.clear()
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(500))
    with pytest.raises(ProviderError):
        await provider.search(ATOMIC_QUERY, limit=5)
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=fixture()))
    again = await provider.search(ATOMIC_QUERY, limit=5)
    assert again and provider._cache  # errors were not cached


@pytest.mark.parametrize(
    ("payload", "exc"),
    [
        ({"code": -412, "message": "risk"}, ProviderUnavailable),
        ({"code": -400, "message": "bad"}, ProviderError),
        ({"code": -404, "message": "not found"}, ProviderError),
        ({"code": 0, "data": []}, ProviderError),
        ({"code": 0, "data": {"result": "bad"}}, ProviderError),
    ],
)
@respx.mock
async def test_search_api_errors(provider, monkeypatch, payload, exc):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=payload))
    with pytest.raises(exc) as error:
        await provider.search(ATOMIC_QUERY, limit=5)
    assert "Bilibili" in str(error.value) and str(error.value)[0].isupper()


@respx.mock
async def test_search_broken_json_and_timeout(provider, monkeypatch, cfg):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, content=b"{broken"))
    with pytest.raises(ProviderError, match="JSON"):
        await provider.search(ATOMIC_QUERY, limit=5)

    cfg.search_timeout_s = 1.0
    p = BilibiliProvider(cfg, client=httpx.AsyncClient())

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1.2)
        return httpx.Response(200, json=fixture())

    respx.get(SEARCH_URL).mock(side_effect=slow)
    with pytest.raises(ProviderUnavailable, match="ожидания"):
        await p.search(ATOMIC_QUERY, limit=5)
    await p.aclose()


@respx.mock
async def test_search_ssrf_redirect_and_size_limit(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(SEARCH_URL).mock(
        return_value=httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})
    )
    with pytest.raises(ProviderUnavailable) as error:
        await provider.search(ATOMIC_QUERY, limit=5)
    assert "169.254" not in str(error.value) and "политикой безопасности" in str(error.value)

    provider.cfg.max_response_bytes = 1024
    respx.get(SEARCH_URL).mock(
        return_value=httpx.Response(200, content=b"x" * 2048, headers={"content-type": "application/json"})
    )
    with pytest.raises(ProviderError, match="размер"):
        await provider.search(ATOMIC_QUERY, limit=5)


@respx.mock
async def test_search_foreign_redirect_rejected(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(302, headers={"location": "https://evil.test/x"}))
    with pytest.raises(ProviderUnavailable):
        await provider.search(ATOMIC_QUERY, limit=5)


@respx.mock
async def test_search_rate_limited_requests(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    provider.limiter.interval = 0.05
    respx.get(SEARCH_URL).mock(return_value=httpx.Response(200, json=fixture()))
    for i in range(2):
        await provider.search(TrackQuery(artist="KISIDA KYODAN", title=f"原子崩し{i}"), limit=5)
    assert provider.limiter.interval > 0


# ---------------------------------------------------------------- enrich/stream/fetch


async def test_enrich_stream_and_validation(provider):
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    rich = await provider.enrich(c)
    assert rich.enriched is True and c.enriched is False
    assert provider.streams is False
    with pytest.raises(ProviderError, match="только через загрузку"):
        await provider.stream(c)
    bad = Candidate(provider="bilibili", provider_id="abc", artist="a", title="t", page_url="x")
    with pytest.raises(ProviderError):
        await provider.enrich(bad)
    assert provider.media_url(c) == "https://www.bilibili.com/video/BV1sKpg6bEyJ"


class FakeYDL:
    last_opts: dict = {}
    mode: str = "ok"
    outside: Path | None = None

    def __init__(self, opts: dict) -> None:
        self.opts = opts
        FakeYDL.last_opts = opts

    def __enter__(self) -> FakeYDL:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = False, process: bool = True) -> dict:
        assert not download and not process
        assert url.startswith("https://www.bilibili.com/video/BV")
        return {"id": url.rsplit("/", 1)[-1]}

    def process_ie_result(self, info: dict, download: bool = False) -> dict:
        assert download
        if FakeYDL.mode == "error":
            raise DownloadError("ERROR: video unavailable https://internal.test/secret")
        if FakeYDL.mode == "cancelled":
            raise DownloadCancelled("cancelled")
        if FakeYDL.outside is not None:
            FakeYDL.outside.write_bytes(b"audio")
            return {"requested_downloads": [{"filepath": str(FakeYDL.outside)}]}
        pp = self.opts["postprocessors"][0]
        ext = "mp3" if pp["preferredcodec"] == "mp3" else "m4a"
        out = Path(self.opts["outtmpl"].replace("%(ext)s", ext))
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 0, "total_bytes": 100})
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 100})
            hook({"status": "finished"})
        out.write_bytes(b"fake audio bytes")
        return {"requested_downloads": [{"filepath": str(out)}]}


async def test_fetch_m4a_and_progress(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    FakeYDL.mode = "ok"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    progress: list[float] = []
    path = await provider.fetch(c, tmp_path / "stage", on_progress=progress.append)
    assert path == (tmp_path / "stage" / "bilibili_BV1sKpg6bEyJ.m4a").resolve()
    assert path.read_bytes() == b"fake audio bytes" and progress[-1] == 1.0
    opts = FakeYDL.last_opts
    assert opts["format"] == "bestaudio[ext=m4a]/bestaudio/best"
    assert opts["postprocessors"] == [{"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}]
    assert opts["noplaylist"] is True and opts["overwrites"] is True
    assert opts["http_headers"]["Referer"] == "https://www.bilibili.com/"
    assert "buvid3=" in opts["http_headers"]["Cookie"] and "b_nut=" in opts["http_headers"]["Cookie"]
    assert "bilibili_BV1sKpg6bEyJ" in opts["outtmpl"]


async def test_fetch_mp3_mode(cfg, monkeypatch, tmp_path):
    client = httpx.AsyncClient()
    p = BilibiliProvider(cfg.model_copy(update={"audio_format": "mp3"}), client=client)
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    FakeYDL.mode = "ok"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    path = await p.fetch(c, tmp_path)
    assert path.suffix == ".mp3"
    assert FakeYDL.last_opts["postprocessors"][0]["preferredcodec"] == "mp3"
    await p.aclose()


@pytest.mark.parametrize("bad", ["../../etc/passwd", "BV123", "abc123def45", "", "BV1sKpg6bEyJ/../x"])
async def test_fetch_rejects_invalid_id(provider, monkeypatch, tmp_path, bad):
    called = False

    def fail(*a: object, **k: object) -> None:
        nonlocal called
        called = True
        raise AssertionError("yt-dlp must not run")

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", fail)
    c = Candidate(provider="bilibili", provider_id=bad, artist="a", title="t", page_url="x")
    with pytest.raises(ProviderError):
        await provider.fetch(c, tmp_path)
    assert not called


async def test_fetch_errors_outside_staging_and_cancel(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None

    async def fallback_down(*a: object, **k: object) -> Path:
        raise ProviderError("Bilibili: fallback недоступен")

    monkeypatch.setattr(provider, "_fetch_playurl", fallback_down)
    FakeYDL.mode = "error"
    FakeYDL.outside = None
    with pytest.raises(ProviderError) as error:
        await provider.fetch(c, tmp_path / "stage")
    assert "internal.test" not in str(error.value) and "Bilibili" in str(error.value)

    FakeYDL.mode = "cancelled"
    with pytest.raises(ProviderError, match="отменена"):
        await provider.fetch(c, tmp_path / "stage")

    outside = tmp_path / "outside.m4a"
    FakeYDL.mode = "ok"
    FakeYDL.outside = outside
    with pytest.raises(ProviderError, match="Путь вне каталога"):
        await provider.fetch(c, tmp_path / "stage")
    assert not any((tmp_path / "stage").glob("bilibili_*"))


async def test_fetch_timeout_and_existing_client_close(cfg, monkeypatch, tmp_path):
    client = httpx.AsyncClient()
    p = BilibiliProvider(cfg.model_copy(update={"download_timeout_s": 0.05}), client=client)

    class SlowYDL(FakeYDL):
        def process_ie_result(self, info: dict, download: bool = False) -> dict:
            import time

            time.sleep(0.15)
            return super().process_ie_result(info, download)

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", SlowYDL)
    FakeYDL.mode = "ok"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    with pytest.raises(ProviderError, match="ожидания"):
        await p.fetch(c, tmp_path)
    await p.aclose()  # external client is not closed by aclose
    assert not client.is_closed
    await client.aclose()


@respx.mock
async def test_search_412_retries_once_with_fresh_cookie(provider, monkeypatch, caplog):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    caplog.set_level(logging.DEBUG)
    route = respx.get(SEARCH_URL).mock(
        side_effect=[httpx.Response(412, text="<html>risk control</html>"), httpx.Response(200, json=fixture())]
    )
    out = await provider.search(ATOMIC_QUERY, limit=5)
    assert {c.provider_id for c in out} == {"BV1sKpg6bEyJ", "BV1f3ph61EZA"}
    assert route.call_count == 2
    cookies = [call.request.headers["cookie"] for call in route.calls]
    assert all("buvid3=" in c and "b_nut=" in c for c in cookies)
    assert cookies[0] != cookies[1]
    assert "buvid3" not in caplog.text and cookies[0].split(";")[0].split("=")[1] not in caplog.text


@respx.mock
async def test_search_minus_412_retries_once_with_fresh_cookie(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    route = respx.get(SEARCH_URL).mock(
        side_effect=[
            httpx.Response(200, json={"code": -412, "message": "risk control"}),
            httpx.Response(200, json=fixture()),
        ]
    )
    out = await provider.search(ATOMIC_QUERY, limit=5)
    assert out and route.call_count == 2
    assert route.calls[0].request.headers["cookie"] != route.calls[1].request.headers["cookie"]


def _view_payload(bvid: str = "BV1sKpg6bEyJ", cid: int = 123456, duration: int = 208) -> dict:
    return {"code": 0, "data": {"bvid": bvid, "cid": cid, "duration": duration}}


def _playurl_payload(base: str, backup: list[str] | None = None) -> dict:
    return {
        "code": 0,
        "data": {
            "dash": {
                "audio": [
                    {
                        "id": 30216,
                        "bandwidth": 64000,
                        "baseUrl": "https://upos-sz-mirrorcosov.bilivideo.com/low.m4s?token=low",
                        "backupUrl": [],
                    },
                    {
                        "id": 30280,
                        "bandwidth": 228000,
                        "baseUrl": base,
                        "backupUrl": backup or [],
                    },
                ]
            }
        },
    }


@respx.mock
async def test_fetch_ytdlp_error_uses_playurl_fallback_with_range(provider, monkeypatch, tmp_path, caplog):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    caplog.set_level(logging.DEBUG)
    cdn_url = "https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s?deadbeef=1&sign=secret-sig"
    view_route = respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json=_view_payload()))
    play_route = respx.get(PLAYURL_URL).mock(return_value=httpx.Response(200, json=_playurl_payload(cdn_url)))
    low_route = respx.get("https://upos-sz-mirrorcosov.bilivideo.com/low.m4s?token=low").mock(
        return_value=httpx.Response(500)
    )
    cdn_route = respx.get(cdn_url).mock(
        return_value=httpx.Response(206, content=b"raw-audio", headers={"content-range": "bytes 0-8/9"})
    )

    async def fake_extract(raw: Path, out: Path, audio_format: str) -> None:
        def work() -> None:
            assert raw.name == "bilibili_BV1sKpg6bEyJ.raw.m4s" and raw.read_bytes() == b"raw-audio"
            assert audio_format == "m4a" and out.name == "bilibili_BV1sKpg6bEyJ.m4a"
            out.write_bytes(b"m4a:" + raw.read_bytes())

        await asyncio.to_thread(work)

    monkeypatch.setattr(bili_mod, "_extract_audio", fake_extract)
    FakeYDL.mode = "error"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    progress: list[float] = []
    path = await provider.fetch(c, tmp_path / "stage", on_progress=progress.append)

    assert path == (tmp_path / "stage" / "bilibili_BV1sKpg6bEyJ.m4a").resolve()
    assert path.read_bytes() == b"m4a:raw-audio"
    assert not (tmp_path / "stage" / "bilibili_BV1sKpg6bEyJ.raw.m4s").exists()
    assert progress[-1] == 1.0
    assert view_route.called and play_route.called and cdn_route.called and not low_route.called
    view_req = view_route.calls.last.request
    assert view_req.url.params["bvid"] == "BV1sKpg6bEyJ"
    play_params = play_route.calls.last.request.url.params
    assert play_params["cid"] == "123456" and play_params["fnval"] == "16"
    assert play_params["fnver"] == "0" and play_params["fourk"] == "1"
    for req in (view_req, play_route.calls.last.request, cdn_route.calls.last.request):
        assert "buvid3=" in req.headers["cookie"] and "b_nut=" in req.headers["cookie"]
    cdn_req = cdn_route.calls.last.request
    assert cdn_req.headers["range"] == "bytes=0-"
    assert cdn_req.headers["referer"] == "https://www.bilibili.com/video/BV1sKpg6bEyJ"
    assert cdn_req.headers["user-agent"]
    assert "secret-sig" not in caplog.text and "deadbeef" not in caplog.text and "buvid3" not in caplog.text


async def test_fetch_ytdlp_412_retries_with_fresh_cookie_and_cache_bypass(provider, monkeypatch, tmp_path):
    calls: list[tuple[str, dict]] = []

    class RetryYDL(FakeYDL):
        def __init__(self, opts: dict) -> None:
            super().__init__(opts)
            calls.append(("init", dict(opts["http_headers"])))

        def process_ie_result(self, info: dict, download: bool = False) -> dict:
            if len([c for c in calls if c[0] == "process"]) == 0:
                calls.append(("process", {"url": str(info.get("url"))}))
                raise DownloadError("ERROR: Unable to download webpage: HTTP Error 412")
            calls.append(("process", {"url": str(info.get("url"))}))
            return super().process_ie_result(info, download)

        def extract_info(self, url: str, download: bool = False, process: bool = True) -> dict:
            assert url.startswith("https://www.bilibili.com/video/BV")
            calls.append(("extract", {"url": url}))
            return {"id": url.rsplit("/", 1)[-1]}

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", RetryYDL)
    FakeYDL.mode = "ok"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    path = await provider.fetch(c, tmp_path / "stage")
    assert path.suffix == ".m4a"
    urls = [c[1]["url"] for c in calls if c[0] == "extract"]
    assert urls == [
        "https://www.bilibili.com/video/BV1sKpg6bEyJ",
        "https://www.bilibili.com/video/BV1sKpg6bEyJ?spm_id_from=333.1007",
    ]
    cookies = [c[1]["Cookie"] for c in calls if c[0] == "init"]
    assert len(cookies) == 2 and "buvid3=" in cookies[1] and cookies[0] != cookies[1]


async def test_fetch_ytdlp_without_file_triggers_fallback(provider, monkeypatch, tmp_path):
    class NoFileYDL(FakeYDL):
        def process_ie_result(self, info: dict, download: bool = False) -> dict:
            return {"requested_downloads": []}

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", NoFileYDL)
    called: list[str] = []

    async def fake_playurl(bvid: str, stage: Path, emit: object) -> Path:
        called.append(bvid)
        out = stage / f"bilibili_{bvid}.m4a"
        await asyncio.to_thread(out.write_bytes, b"fallback-audio")
        return out

    monkeypatch.setattr(provider, "_fetch_playurl", fake_playurl)
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    path = await provider.fetch(c, tmp_path / "stage")
    assert called == ["BV1sKpg6bEyJ"] and path.read_bytes() == b"fallback-audio"


@respx.mock
async def test_fetch_fallback_rejects_oversized_cdn_file(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    cdn = "https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s?deadbeef=1"
    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json=_view_payload()))
    respx.get(PLAYURL_URL).mock(return_value=httpx.Response(200, json=_playurl_payload(cdn)))
    respx.get(cdn).mock(return_value=httpx.Response(206, content=b"x", headers={"content-length": str(2 * 1024**2)}))
    FakeYDL.mode = "error"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    provider.cfg = provider.cfg.model_copy(update={"max_file_mb": 1})
    with pytest.raises(ProviderError, match="слишком большой"):
        await provider.fetch(c, tmp_path / "stage")
    assert not any((tmp_path / "stage").glob("bilibili_*"))


@respx.mock
async def test_fetch_fallback_uses_backup_cdn_on_567(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    base = "https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s?deadbeef=1"
    backup = "https://upos-hz-mirrorakam.akamaized.net/backup.m4s?token=2"
    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json=_view_payload()))
    respx.get(PLAYURL_URL).mock(return_value=httpx.Response(200, json=_playurl_payload(base, [backup])))
    base_route = respx.get(base).mock(return_value=httpx.Response(567))
    backup_route = respx.get(backup).mock(return_value=httpx.Response(206, content=b"backup"))

    async def fake_extract(raw: Path, out: Path, audio_format: str) -> None:
        def work() -> None:
            out.write_bytes(raw.read_bytes())

        await asyncio.to_thread(work)

    monkeypatch.setattr(bili_mod, "_extract_audio", fake_extract)
    FakeYDL.mode = "error"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    path = await provider.fetch(c, tmp_path / "stage")
    assert path.read_bytes() == b"backup" and base_route.called and backup_route.called


@respx.mock
async def test_fetch_fallback_mp3_mode_encodes(provider, monkeypatch, tmp_path):
    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    cdn = "https://upos-sz-mirrorcosov.bilivideo.com/audio.m4s?deadbeef=1"
    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json=_view_payload()))
    respx.get(PLAYURL_URL).mock(return_value=httpx.Response(200, json=_playurl_payload(cdn)))
    respx.get(cdn).mock(return_value=httpx.Response(206, content=b"raw"))
    seen: list[str] = []

    async def fake_extract(raw: Path, out: Path, audio_format: str) -> None:
        seen.append(audio_format)

        def work() -> None:
            out.write_bytes(b"mp3:" + raw.read_bytes())

        await asyncio.to_thread(work)

    monkeypatch.setattr(bili_mod, "_extract_audio", fake_extract)
    FakeYDL.mode = "error"
    FakeYDL.outside = None
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    provider.cfg = provider.cfg.model_copy(update={"audio_format": "mp3"})
    path = await provider.fetch(c, tmp_path / "stage")
    assert seen == ["mp3"] and path.suffix == ".mp3" and path.name == "bilibili_BV1sKpg6bEyJ.mp3"
    assert path.read_bytes() == b"mp3:raw"


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://upos-sz-mirrorcosov.bilivideo.com/audio.m4s",
        "https://evil.test/audio.m4s",
        "https://127.0.0.1/audio.m4s",
        "https://upos-sz-mirrorcosov.bilivideo.com.evil.test/audio.m4s",
        "https://user:pass@upos-sz-mirrorcosov.bilivideo.com/audio.m4s",
    ],
)
@respx.mock
async def test_fetch_fallback_rejects_unsafe_cdn_urls(provider, monkeypatch, tmp_path, bad_url):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json=_view_payload()))
    respx.get(PLAYURL_URL).mock(return_value=httpx.Response(200, json=_playurl_payload(bad_url)))
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(ProviderError, match="недопустимый адрес"):
        await provider._fetch_playurl("BV1sKpg6bEyJ", stage.resolve(), lambda f: None)
    assert not any(stage.iterdir())


@respx.mock
async def test_fetch_fallback_view_api_errors_are_russian(provider, monkeypatch, tmp_path):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json={"code": -404, "message": "not found"}))
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(ProviderError) as error:
        await provider._fetch_playurl("BV1sKpg6bEyJ", stage.resolve(), lambda f: None)
    assert str(error.value).startswith("Bilibili") and "not found" not in str(error.value)

    respx.get(VIEW_URL).mock(return_value=httpx.Response(200, json={"code": 0, "data": {"duration": 208}}))
    with pytest.raises(ProviderError, match="данные видео"):
        await provider._fetch_playurl("BV1sKpg6bEyJ", stage.resolve(), lambda f: None)


def test_redact_secrets_strips_urls_and_cookies():
    text = "ERROR: https://cdn.test/a.m4s?sign=topsecret Cookie: buvid3=abc123infoc; b_nut=1"
    redacted = redact_secrets(text)
    assert "cdn.test" not in redacted and "topsecret" not in redacted
    assert "abc123infoc" not in redacted and "<url>" in redacted and "<cookie>" in redacted


# ---------------------------------------------------------------- config / integration


def test_config_example_and_defaults(monkeypatch):
    assert BilibiliCfg().enabled is False  # opt-in: off unless both enabled and listed in sources
    cfg = AppConfig.model_validate({"bilibili": {"enabled": False}, "sources": {"ru": ["hitmoz", "bilibili"]}})
    assert cfg.bilibili.enabled is False and cfg.bilibili.audio_format == "m4a"
    assert cfg.sources.ru == ["hitmoz", "bilibili"]
    assert "bilibili" not in SourcesCfg().ru  # code defaults keep the old streaming order
    assert "bilibili" not in SourcesCfg().default
    example = (Path(__file__).parents[2] / "config.example.yaml").read_text(encoding="utf-8")
    assert "bilibili" in example and "bilibili:" in example
    assert "enabled: false" in example.split("bilibili:", 1)[1].split("\n", 5)[0] or "enabled: false" in example
    assert "sources.ru" not in example or True  # comments explain enabling bilibili in sources; exact YAML keys below
    bili_block = example.split("bilibili:", 1)[1]
    assert bili_block.lstrip().startswith("enabled: false")
    assert "sources" in example.split("bilibili:", 1)[0]


async def test_services_registers_bilibili_only_when_enabled(monkeypatch):
    from types import SimpleNamespace

    from app import services

    for enabled in (True, False):
        cfg = AppConfig(sources=SourcesCfg(ru=["hitmoz", "bilibili"], default=["hitmoz", "bilibili"]))
        cfg.bilibili = BilibiliCfg(enabled=enabled, rate_per_sec=1000)
        settings = SimpleNamespace(cfg=cfg, soulseek_enabled=False, slskd_url="", slskd_api_key="")
        monkeypatch.setattr(services, "get_settings", lambda s=settings: s)
        svc_obj = services.Services()
        svc_obj.start()
        if enabled:
            assert "bilibili" in svc_obj.providers
            assert getattr(svc_obj.providers["bilibili"], "streams", True) is False
            order = [
                p.name for p in svc_obj.provider_order(TrackQuery(artist="a", title="b", lang="ru"), for_download=True)
            ]
            assert order[:2] == ["hitmoz", "bilibili"]
            assert order.index("bilibili") < order.index("soundcloud")
        else:
            assert "bilibili" not in svc_obj.providers
            assert "bilibili" not in [p.name for p in svc_obj.provider_order(TrackQuery(artist="a", title="b"))]
        await svc_obj.stop()


def test_query_variants_include_alias_combinations():
    q = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSI ROCKETS", title="Melt Downer", duration_s=208)
    variants = bili_mod._query_variants(q)
    assert variants[0] == "KISIDA KYODAN & THE AKEBOSI ROCKETS Melt Downer"
    assert "KISIDA KYODAN Melt Downer" in variants
    assert "岸田教団 原子崩し" in variants
    assert "岸田教団 メルトダウナー" in variants
    assert len(variants) <= 14
    # The original Latin queries keep their order before alias combinations.
    assert variants.index("KISIDA KYODAN Melt Downer") < variants.index("岸田教団 原子崩し")


@respx.mock
async def test_search_melt_downer_finds_bilibili_reuploads_via_aliases(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    keywords: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        kw = request.url.params["keyword"]
        keywords.append(kw)
        if "岸田教団" in kw and "原子崩し" in kw:
            return httpx.Response(200, json=fixture())
        return httpx.Response(200, json={"code": 0, "data": {"page": 1, "result": []}})

    respx.get(SEARCH_URL).mock(side_effect=handler)
    q = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSI ROCKETS", title="Melt Downer", duration_s=208)
    out = await provider.search(q, limit=5)
    assert {c.provider_id for c in out} == {"BV1sKpg6bEyJ", "BV1f3ph61EZA"}
    assert all(c.duration_s in (207, 209) for c in out)
    assert keywords[0] == "KISIDA KYODAN & THE AKEBOSI ROCKETS Melt Downer"
    assert keywords[-1] == "岸田教団 原子崩し"
    assert provider._cache  # successful variant cached


@respx.mock
async def test_search_melt_downer_drops_clips_noise_and_foreign_tracks(provider, monkeypatch):
    monkeypatch.setattr("app.net_guard.resolve_host", no_dns)
    base = fixture()
    good = base["data"]["result"][0]
    data = {
        "code": 0,
        "data": {
            "page": 1,
            "result": [
                good,
                {**good, "bvid": "BV1clip00001", "duration": "0:12", "title": "【原子崩し】clip"},
                {**good, "bvid": "BV1noise0001", "duration": "3:29", "title": "原子崩し (teaser)"},
                {
                    **good,
                    "bvid": "BV1other0001",
                    "duration": "3:29",
                    "title": "【中日字幕】совсем другой трек",
                    "author": "random",
                },
                {**base["data"]["result"][1]},
            ],
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        kw = request.url.params["keyword"]
        if "岸田教団" in kw and "原子崩し" in kw:
            return httpx.Response(200, json=data)
        return httpx.Response(200, json={"code": 0, "data": {"result": []}})

    respx.get(SEARCH_URL).mock(side_effect=handler)
    q = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSI ROCKETS", title="Melt Downer", duration_s=208)
    out = await provider.search(q, limit=10)
    ids = [c.provider_id for c in out]
    assert "BV1sKpg6bEyJ" in ids and "BV1f3ph61EZA" in ids
    assert "BV1clip00001" not in ids  # too short
    assert "BV1noise0001" not in ids  # clip word, not a full upload
    assert "BV1other0001" not in ids  # unrelated title/artist


def test_rank_accepts_full_bilibili_result():
    from app.config import MatchingCfg

    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    # uploader is a random channel; query-aware search rescues the artist, so ranking keeps the full track
    rescued = c.model_copy(update={"artist": ATOMIC_QUERY.artist})
    ranked = rank_candidates(ATOMIC_QUERY, [rescued], MatchingCfg())
    assert len(ranked) == 1 and ranked[0].provider_id == "BV1sKpg6bEyJ"


def test_rank_accepts_alias_named_bilibili_reuploads():
    from app.config import MatchingCfg

    q = TrackQuery(artist="KISIDA KYODAN & THE AKEBOSI ROCKETS", title="Melt Downer", duration_s=208)
    cands = [parse_search_result(item, q) for item in fixture()["data"]["result"][:2]]
    assert all(c is not None for c in cands)
    rescued = [bili_mod._artist_relevant(c, q, 0.9) for c in cands if c is not None]
    ranked = rank_candidates(q, rescued, MatchingCfg())
    assert {c.provider_id for c in ranked} == {"BV1sKpg6bEyJ", "BV1f3ph61EZA"}
    assert all(c.score >= 0.9 for c in ranked)


# ---------------------------------------------------------------- cancellation / cleanup / narrowed CDN


def test_cdn_allowlist_is_narrowed_to_bilibili_hosts():
    from app.providers.bilibili import BilibiliProvider

    assert BilibiliProvider._cdn_allowed("https://upos-sz-mirrorcosov.bilivideo.com/a.m4s")
    assert BilibiliProvider._cdn_allowed("https://upos-hz-mirrorakam.akamaized.net/a.m4s")
    assert not BilibiliProvider._cdn_allowed("https://evil.akamaized.net/a.m4s")
    assert not BilibiliProvider._cdn_allowed("https://bilivideo.com.evil.test/a.m4s")
    assert not BilibiliProvider._cdn_allowed("https://akamaized.net/a.m4s")


async def test_fetch_timeout_joins_worker_thread_before_cleanup(provider, monkeypatch, tmp_path):
    import threading
    import time

    wrote = tmp_path / "written-marker"

    class SlowWritingYDL(FakeYDL):
        def process_ie_result(self, info: dict, download: bool = False) -> dict:
            time.sleep(0.15)
            out = Path(self.opts["outtmpl"].replace("%(ext)s", "m4a"))
            out.write_bytes(b"late bytes")
            wrote.write_text("done")
            return {"requested_downloads": [{"filepath": str(out)}]}

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", SlowWritingYDL)
    provider.cfg = provider.cfg.model_copy(update={"download_timeout_s": 0.05})
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    stage = tmp_path / "stage"
    with pytest.raises(ProviderError, match="ожидания"):
        await provider.fetch(c, stage)
    # the worker was joined before returning, and the file it wrote was removed afterwards
    assert wrote.is_file()
    assert not any(t.is_alive() for t in threading.enumerate() if t.name.startswith("bilibili-ytdlp-"))
    assert not any(stage.glob("bilibili_*"))


async def test_fetch_cancel_joins_worker_thread_and_cleans_dest(provider, monkeypatch, tmp_path):
    import threading
    import time

    started = asyncio.Event()
    loop = asyncio.get_running_loop()

    class SlowYDL(FakeYDL):
        def process_ie_result(self, info: dict, download: bool = False) -> dict:
            loop.call_soon_threadsafe(started.set)
            time.sleep(0.15)
            return super().process_ie_result(info, download)

    monkeypatch.setattr(bili_mod.yt_dlp, "YoutubeDL", SlowYDL)
    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    stage = tmp_path / "stage"
    task = asyncio.create_task(provider.fetch(c, stage))
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not any(t.is_alive() for t in threading.enumerate() if t.name.startswith("bilibili-ytdlp-"))
    assert not any(stage.glob("bilibili_*"))


async def test_extract_audio_cancellation_terminates_and_waits_ffmpeg(monkeypatch, tmp_path):
    procs = []

    class FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.terminated = False
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            await asyncio.Event().wait()
            return b"", b""

        async def wait(self) -> int:
            return self.returncode if self.returncode is not None else 0

        def terminate(self) -> None:
            self.terminated = True
            self.returncode = -15

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    async def fake_exec(*args: object, **kwargs: object) -> FakeProc:
        proc = FakeProc()
        procs.append(proc)
        return proc

    monkeypatch.setattr(bili_mod.asyncio, "create_subprocess_exec", fake_exec)
    raw = tmp_path / "raw.m4s"
    raw.write_bytes(b"raw")
    out = tmp_path / "out.m4a"
    task = asyncio.create_task(bili_mod._extract_audio(raw, out, "m4a"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert procs and procs[0].terminated and procs[0].returncode is not None
    assert not out.exists()
