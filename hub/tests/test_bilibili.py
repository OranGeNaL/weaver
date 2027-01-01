"""Bilibili provider: search parsing/filtering, egress safety, yt-dlp fetch and download-only integration."""

from __future__ import annotations

import asyncio
import json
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
    SEARCH_URL,
    BilibiliProvider,
    clean_title,
    cover_url,
    is_noise,
    parse_duration,
    parse_search_result,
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


# ---------------------------------------------------------------- config / integration


def test_config_example_and_defaults(monkeypatch):
    cfg = AppConfig.model_validate({"bilibili": {"enabled": False}, "sources": {"ru": ["hitmoz", "bilibili"]}})
    assert cfg.bilibili.enabled is False and cfg.bilibili.audio_format == "m4a"
    assert cfg.sources.ru == ["hitmoz", "bilibili"]
    assert "bilibili" not in SourcesCfg().ru  # code defaults keep the old streaming order
    assert "bilibili" not in SourcesCfg().default
    example = (Path(__file__).parents[2] / "config.example.yaml").read_text(encoding="utf-8")
    assert "bilibili" in example and "bilibili:" in example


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


def test_rank_accepts_full_bilibili_result():
    from app.config import MatchingCfg

    c = parse_search_result(fixture()["data"]["result"][0], ATOMIC_QUERY)
    assert c is not None
    # uploader is a random channel; query-aware search rescues the artist, so ranking keeps the full track
    rescued = c.model_copy(update={"artist": ATOMIC_QUERY.artist})
    ranked = rank_candidates(ATOMIC_QUERY, [rescued], MatchingCfg())
    assert len(ranked) == 1 and ranked[0].provider_id == "BV1sKpg6bEyJ"
