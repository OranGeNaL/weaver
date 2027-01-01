"""Bilibili: бесплатный неофициальный источник пользовательских re-upload'ов (download-only).

Поиск идёт через публичный web API (`api.bilibili.com/x/web-interface/search/type?search_type=video`) с
egress-guard/allowlist, synthetic browser-cookies (`buvid3`/`b_nut`), User-Agent/Referer, rate limit и TTL-кэшем
на экземпляре. Аудио не стримится напрямую: `streams = False`, файл скачивается yt-dlp по строго проверенному
BV id в staging, а при risk-control/CDN-ошибке — fallback через `x/web-interface/view` + `x/player/playurl`
(DASH-аудио с Range-загрузкой по allowlist CDN хостов и remux/encode через ffmpeg), затем стримится через
локальную копию (`app.listen`). Источник неофициальный: это пользовательские загрузки, возможен ToS/правовой риск.
"""

from __future__ import annotations

import asyncio
import html
import inspect
import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from subprocess import DEVNULL, PIPE
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError, ExtractorError

from app.config import BilibiliCfg, get_settings
from app.matching.aliases import artist_aliases, title_aliases
from app.matching.normalize import _prep, normalize_artist, normalize_title
from app.matching.score import artist_sim, title_sim
from app.matching.select import rank_candidates
from app.net import RateLimiter, make_client
from app.net_guard import EgressError, ResponseTooLarge, read_limited, safe_request
from app.providers.base import (
    Candidate,
    ProviderError,
    ProviderUnavailable,
    StreamSource,
    TrackQuery,
    safe_staging_path,
    safe_unlink_inside,
    validate_provider_id,
)
from app.providers.reuploads import NOISE_RE as REUPLOAD_NOISE_RE
from app.providers.reuploads import as_reupload

log = logging.getLogger(__name__)

SEARCH_URL = "https://api.bilibili.com/x/web-interface/search/type"
VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
PLAYURL_URL = "https://api.bilibili.com/x/player/playurl"
VIDEO_URL = "https://www.bilibili.com/video/{bvid}"
REFERER = "https://www.bilibili.com/"
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
BV_RE = re.compile(r"^BV[0-9A-Za-z]{10}$")
_TAG_RE = re.compile(r"<[^>]+>")
_BV_IN_TEXT_RE = re.compile(r"BV[0-9A-Za-z]{10}")
_AUDIO_EXTS = {".m4a", ".mp3", ".mp4", ".aac", ".opus", ".ogg", ".flac", ".webm"}
_MAX_CACHE = 128
# Bilibili's playurl returns audio on `*.bilivideo.com` and on a few Akamai mirrors (the only Akamai host seen
# in playurl is `upos-hz-mirrorakam.akamaized.net`); do not allow the whole `*.akamaized.net` suffix.
_CDN_ALLOW_HOSTS = (
    "*.bilivideo.com",
    "upos-hz-mirrorakam.akamaized.net",
    "upos-sz-mirrorakam.akamaized.net",
)
_CDN_ALLOW_HOST_SUFFIXES = (".bilivideo.com",)
_CDN_ALLOW_EXACT_HOSTS = frozenset({"upos-hz-mirrorakam.akamaized.net", "upos-sz-mirrorakam.akamaized.net"})
_URL_RE = re.compile(r"https?://[^\s'\"<>]+")
_COOKIE_SECRET_RE = re.compile(r"(?i)(?:buvid3|b_nut|buvid4|sessdata|bili_jct|dedeuserid)\s*=\s*[^;\s]+")

# Шумовые ролики: клипы, тизеры, трейлеры, превью, PV/CM/OP/ED-нарезки. Слово ED/OP само по себе не шум:
# полные «ED完整版»/«完整版» должны проходить.
_EXTRA_NOISE = (
    r"клип\w*|clip|тизер\w*|teaser|трейлер\w*|trailer|shorts?|превью|preview|"
    r"opening|ending|op/ed|pv|cm"
)
NOISE_RE = re.compile(rf"(?:{REUPLOAD_NOISE_RE.pattern})|(?<!\w)(?:{_EXTRA_NOISE})(?!\w)", re.IGNORECASE)

ProgressCb = Callable[[float], Any]


def redact_secrets(text: str) -> str:
    """Strip signed URLs and cookie values from upstream messages before logging."""
    text = _URL_RE.sub("<url>", text)
    return _COOKIE_SECRET_RE.sub("<cookie>", text)


class _UrlRedactingFilter(logging.Filter):
    """Redact signed URLs/cookies from third-party HTTP client log records (httpx logs every request URL)."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            original = record.getMessage()
        except Exception:
            return True
        redacted = redact_secrets(original)
        if redacted != original:
            record.msg = redacted
            record.args = ()
        return True


def _install_http_log_redaction() -> None:
    for name in ("httpx", "httpcore"):
        lg = logging.getLogger(name)
        if not any(isinstance(f, _UrlRedactingFilter) for f in lg.filters):
            lg.addFilter(_UrlRedactingFilter())


_install_http_log_redaction()


class _RetryFallback(Exception):
    """yt-dlp did not produce a file; caller should try the playurl fallback."""


class _CdnStatusError(Exception):
    """Bilibili CDN responded with an unexpected HTTP status."""

    def __init__(self, status: int):
        super().__init__(f"CDN HTTP {status}")
        self.status = status


class _BiliLogger:
    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug]"):
            log.debug("%s", redact_secrets(msg))

    def info(self, msg: str) -> None:
        log.debug("%s", redact_secrets(msg))

    def warning(self, msg: str) -> None:
        log.warning("yt-dlp bilibili: %s", redact_secrets(msg))

    def error(self, msg: str) -> None:
        log.error("yt-dlp bilibili: %s", redact_secrets(msg))


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    """Terminate a subprocess and wait until it is really gone (no writer outliving the cancelled fetch)."""
    if proc.returncode is not None:
        return
    try:
        proc.terminate()
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), 2.0)
    except TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()


async def _extract_audio(raw: Path, out: Path, audio_format: str) -> None:
    """Remux AAC from DASH `.m4s` into `.m4a` (or transcode to mp3 when configured)."""
    if audio_format == "mp3":
        args = ["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-vn", "-c:a", "libmp3lame", "-b:a", "192k", str(out)]
    else:
        args = ["ffmpeg", "-y", "-v", "error", "-i", str(raw), "-vn", "-c:a", "copy", str(out)]
    proc = await asyncio.create_subprocess_exec(*args, stdout=DEVNULL, stderr=PIPE)
    try:
        await proc.communicate()
    except BaseException:
        await _stop_process(proc)
        await asyncio.to_thread(out.unlink, True)
        raise
    if proc.returncode != 0:
        await asyncio.to_thread(out.unlink, True)
        raise ProviderError("Bilibili: не удалось подготовить аудиофайл")

    def valid_output() -> bool:
        return out.is_file() and out.stat().st_size > 0

    if not await asyncio.to_thread(valid_output):
        await asyncio.to_thread(out.unlink, True)
        raise ProviderError("Bilibili: не удалось подготовить аудиофайл")


def parse_duration(value: object) -> int | None:
    """`MM:SS`, `HH:MM:SS`, `"208"` или число секунд -> секунды; мусор -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return round(value) if value > 0 else None
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.isdigit():
        n = int(s)
        return n if n > 0 else None
    parts = s.split(":")
    if not 2 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    total = 0
    for part in parts:
        total = total * 60 + int(part)
    return total if total > 0 else None


def clean_title(raw: object) -> str:
    s = html.unescape(str(raw or ""))
    s = _TAG_RE.sub("", s)
    s = html.unescape(s)
    return " ".join(s.split())


def cover_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.startswith("//"):
        s = "https:" + s
    elif s.startswith("http://"):
        s = "https://" + s[len("http://") :]
    if not s.startswith("https://"):
        return None
    return s


def _int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _upload_date(value: object) -> date | None:
    ts = _int(value)
    if ts is None or ts <= 0:
        return None
    try:
        return datetime.fromtimestamp(ts, tz=UTC).date()
    except (OverflowError, OSError, ValueError):
        return None


def parse_search_result(item: object, query: TrackQuery | None = None) -> Candidate | None:
    """Один элемент `data.result` Bilibili -> Candidate (или None для не-video/невалидного BV)."""
    if not isinstance(item, dict):
        return None
    kind = item.get("type")
    if kind not in (None, "video"):
        return None
    live = item.get("live_status")
    if live not in (None, 0, "0", ""):
        return None
    bvid = item.get("bvid")
    if not isinstance(bvid, str) or not BV_RE.fullmatch(bvid):
        return None
    raw = clean_title(item.get("title"))
    if not raw:
        return None
    author = str(item.get("author") or item.get("uploader") or "").strip()
    play = _int(item.get("play"))
    pubdate = _int(item.get("pubdate"))
    extra: dict[str, Any] = {
        "source": "bilibili",
        "bvid": bvid,
        "uploader": author or None,
        "channel": author or None,
        "play_count": play,
        "view_count": play,
        "pubdate": pubdate,
    }
    cand = Candidate(
        provider="bilibili",
        provider_id=bvid,
        artist=author,
        title=raw,
        duration_s=parse_duration(item.get("duration")),
        bitrate_kbps=None,
        explicit=None,
        upload_date=_upload_date(pubdate),
        page_url=VIDEO_URL.format(bvid=bvid),
        cover_url=cover_url(item.get("pic")),
        extra={k: v for k, v in extra.items() if v is not None},
    )
    q = query or TrackQuery(artist="", title="")
    return as_reupload(cand, raw, q, author, "bilibili")


def is_noise(
    raw_title: str,
    query_text: str,
    *,
    duration_s: int | None = None,
    query_duration_s: int | None = None,
    tolerance: int = 3,
) -> bool:
    text = _prep(raw_title)
    if not NOISE_RE.search(text):
        return False
    if NOISE_RE.search(_prep(query_text)):
        return False
    if query_duration_s and duration_s and abs(query_duration_s - duration_s) <= tolerance:
        return False
    return True


def _query_text(q: TrackQuery) -> str:
    return " ".join(p for p in (q.artist, q.title) if p).strip()


_MAX_ALIAS_QUERIES = 12


def _query_variants(q: TrackQuery) -> list[str]:
    """Search query variants: the full one, then a shorter main artist (Bilibili's search often misses a long
    "A & B" credit), then explicit alias combinations (e.g. Japanese artist/title aliases for a Latin catalog
    name). Empty results are retried with the next variant; the first non-empty wins."""
    out: list[str] = []
    if text := _query_text(q):
        out.append(text)
    if q.artist and q.title:
        short = re.split(r"\s*(?:&|,|;|\bfeat\.?\b|\bft\.?\b|\s+x\s+)\s*", q.artist, maxsplit=1, flags=re.I)[0].strip()
        if short and short != q.artist:
            out.append(f"{short} {q.title}")
    if q.artist and q.title:
        aliases_added = 0
        for title in title_aliases(q.title):
            for artist in artist_aliases(q.artist):
                out.append(f"{artist} {title}")
                aliases_added += 1
                if aliases_added >= _MAX_ALIAS_QUERIES:
                    break
            if aliases_added >= _MAX_ALIAS_QUERIES:
                break
    seen: set[str] = set()
    unique: list[str] = []
    for text in out:
        key = " ".join(text.split()).casefold()
        if key and key not in seen:
            seen.add(key)
            unique.append(" ".join(text.split()))
    return unique


def _artist_relevant(c: Candidate, q: TrackQuery, min_ratio: float) -> Candidate:
    """Если upload назван без «Artist - Title» и загружен случайным каналом, но в названии есть искомый трек,
    считаем исполнителем запрошенного артиста (загрузчик остаётся в extra.uploader/channel)."""
    if not q.artist or not q.title:
        return c
    if artist_sim(normalize_artist(q.artist), normalize_artist(c.artist)) >= min_ratio:
        return c
    raw = _prep(str(c.extra.get("original_title") or c.title))
    # Noisy bracketed re-uploads from random channels ("【中日字幕】...") are not "Artist - Title": if the asked
    # title is in them, credit the requested artist while keeping the uploader in extra.uploader/channel. A plain
    # no-dash upload still keeps its uploader as the artist (as_reupload).
    if not (raw.startswith(("【", "[")) or "】" in raw):
        return c
    qt_norm = normalize_title(q.title)
    qt = qt_norm.text
    ct_norm = normalize_title(c.title)
    ct = ct_norm.text
    if qt and (qt in ct or qt in raw.casefold() or title_sim(qt_norm, ct_norm) >= 0.9):
        return c.model_copy(update={"artist": q.artist})
    return c


class BilibiliProvider:
    name = "bilibili"
    streams = False

    def __init__(self, cfg: BilibiliCfg, client: httpx.AsyncClient | None = None):
        self.cfg = cfg
        self._own_client = client is None
        self.client = client or make_client(timeout=cfg.search_timeout_s)
        self.limiter = RateLimiter(cfg.rate_per_sec)
        self._cache: dict[tuple[str, int], tuple[float, list[Candidate]]] = {}
        self._cookie = self._fresh_cookie()

    @staticmethod
    def _fresh_cookie() -> str:
        """Synthetic browser-like cookie that Bilibili's risk control accepts for public API/yt-dlp."""
        return f"buvid3={uuid.uuid4()}infoc; b_nut={int(time.time())}"

    # ------------------------------------------------------------------ search

    def _cache_get(self, key: tuple[str, int]) -> list[Candidate] | None:
        hit = self._cache.get(key)
        if hit is None:
            return None
        if time.monotonic() - hit[0] > self.cfg.cache_ttl_s:
            self._cache.pop(key, None)
            return None
        return [c.model_copy(deep=True) for c in hit[1]]

    def _cache_put(self, key: tuple[str, int], cands: list[Candidate]) -> None:
        if self.cfg.cache_ttl_s <= 0:
            return
        now = time.monotonic()
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] <= self.cfg.cache_ttl_s}
        while len(self._cache) >= _MAX_CACHE:
            self._cache.pop(next(iter(self._cache)))
        self._cache[key] = (now, [c.model_copy(deep=True) for c in cands])

    async def _request(self, keyword: str) -> list[Any]:
        params = {"search_type": "video", "keyword": keyword, "page": "1"}
        for attempt in range(2):
            headers = {
                "User-Agent": BROWSER_UA,
                "Referer": REFERER,
                "Accept": "application/json",
                "Cookie": self._cookie,
            }
            try:
                await self.limiter.wait()
                async with asyncio.timeout(self.cfg.search_timeout_s):
                    resp = await safe_request(
                        self.client,
                        "GET",
                        SEARCH_URL,
                        params=params,
                        headers=headers,
                        allow_hosts=tuple(self.cfg.domains),
                        strict_hosts=True,
                        max_redirects=2,
                        stream=True,
                        timeout=self.cfg.search_timeout_s,
                    )
                    try:
                        status = resp.status_code
                        body = await read_limited(resp, self.cfg.max_response_bytes)
                    finally:
                        await resp.aclose()
            except TimeoutError as e:
                raise ProviderUnavailable("Bilibili: превышено время ожидания поиска") from e
            except ResponseTooLarge as e:
                raise ProviderError("Bilibili: ответ превышает допустимый размер") from e
            except EgressError as e:
                log.info("bilibili search rejected by egress guard: %s", redact_secrets(str(e)))
                raise ProviderUnavailable("Bilibili: запрос отклонён политикой безопасности") from None
            except httpx.HTTPError as e:
                log.info("bilibili search request failed: %r", redact_secrets(str(e)))
                raise ProviderUnavailable("Bilibili недоступен") from e
            if status != 200:
                if status == 412 and attempt == 0:
                    self._cookie = self._fresh_cookie()
                    log.info("bilibili search got HTTP 412, retrying once with fresh cookies")
                    continue
                if status in (412, 429):
                    raise ProviderUnavailable(f"Bilibili временно ограничил запросы (HTTP {status})")
                raise ProviderError(f"Bilibili: HTTP {status}")
            try:
                data = json.loads(body.decode("utf-8", errors="replace"))
            except ValueError as e:
                raise ProviderError("Bilibili вернул неверный JSON") from e
            if not isinstance(data, dict):
                raise ProviderError("Bilibili вернул неожиданный формат ответа")
            code = data.get("code")
            if code != 0:
                if code == -412 and attempt == 0:
                    self._cookie = self._fresh_cookie()
                    log.info("bilibili search got risk-control -412, retrying once with fresh cookies")
                    continue
                if code == -412:
                    raise ProviderUnavailable("Bilibili временно ограничил запросы (код -412)")
                if code == -400:
                    raise ProviderError("Bilibili отклонил запрос (код -400)")
                raise ProviderError(f"Bilibili вернул ошибку (код {code})")
            payload = data.get("data")
            if not isinstance(payload, dict):
                raise ProviderError("Bilibili вернул неожиданный формат ответа")
            result = payload.get("result")
            if result is None:
                return []
            if not isinstance(result, list):
                raise ProviderError("Bilibili вернул неожиданный формат ответа")
            return result
        raise ProviderUnavailable("Bilibili временно ограничил запросы (HTTP 412)")

    async def search(self, q: TrackQuery, limit: int = 10) -> list[Candidate]:
        variants = _query_variants(q)
        if not variants:
            return []
        cap = min(max(1, limit), self.cfg.max_search_results)
        matching = get_settings().cfg.matching
        tolerance = matching.duration_tolerance_s
        for text in variants:
            key = (" ".join(text.split()).casefold(), cap)
            if (cached := self._cache_get(key)) is not None:
                if cached:
                    return cached[:limit]
                continue
            raw_items = await self._request(text)
            seen: set[str] = set()
            parsed: list[Candidate] = []
            for item in raw_items:
                cand = parse_search_result(item, q)
                if cand is None or cand.provider_id in seen:
                    continue
                dur = cand.duration_s
                if dur is None or not (self.cfg.min_duration_s <= dur <= self.cfg.max_duration_s):
                    continue
                if q.duration_s and abs(q.duration_s - dur) > tolerance:
                    continue
                raw_title = str(cand.extra.get("original_title") or cand.title)
                if is_noise(
                    raw_title,
                    text,
                    duration_s=dur,
                    query_duration_s=q.duration_s,
                    tolerance=tolerance,
                ):
                    continue
                cand = _artist_relevant(cand, q, matching.artist_min_ratio)
                seen.add(cand.provider_id)
                parsed.append(cand)
            if q.artist and q.title:
                parsed = rank_candidates(q, parsed, matching)
            out = parsed[: min(limit, self.cfg.max_search_results)]
            self._cache_put(key, out)
            if out:
                return out[:limit]
        return []

    # ------------------------------------------------------------------ enrich / stream / fetch

    async def enrich(self, c: Candidate) -> Candidate:
        validate_provider_id(c.provider_id)
        if not BV_RE.fullmatch(c.provider_id):
            raise ProviderError("Недопустимый идентификатор видео Bilibili")
        if c.enriched:
            return c
        return c.model_copy(update={"enriched": True})

    def media_url(self, c: Candidate) -> str:
        bvid = validate_provider_id(c.provider_id)
        if not BV_RE.fullmatch(bvid):
            raise ProviderError("Недопустимый идентификатор видео Bilibili")
        parts = urlsplit(VIDEO_URL.format(bvid=bvid))
        if parts.scheme != "https" or parts.hostname != "www.bilibili.com" or not BV_RE.fullmatch(bvid):
            raise ProviderError("Недопустимая ссылка Bilibili")
        return VIDEO_URL.format(bvid=bvid)

    def _base_opts(self) -> dict[str, Any]:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": False,
            "noprogress": True,
            "noplaylist": True,
            "logger": _BiliLogger(),
            "socket_timeout": min(30, max(5, int(self.cfg.search_timeout_s))),
            "retries": 3,
            "fragment_retries": 3,
        }
        return opts

    @staticmethod
    def _cdn_allowed(url: str) -> bool:
        if not isinstance(url, str) or not url.strip():
            return False
        parts = urlsplit(url.strip())
        if parts.scheme != "https" or parts.username is not None or parts.password is not None:
            return False
        host = (parts.hostname or "").lower().rstrip(".")
        if host in _CDN_ALLOW_EXACT_HOSTS:
            return True
        return any(host.endswith(suffix) and len(host) > len(suffix) for suffix in _CDN_ALLOW_HOST_SUFFIXES)

    async def _api_json(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in range(2):
            headers = {
                "User-Agent": BROWSER_UA,
                "Referer": REFERER,
                "Accept": "application/json",
                "Cookie": self._cookie,
            }
            try:
                await self.limiter.wait()
                resp = await safe_request(
                    self.client,
                    "GET",
                    url,
                    params=params,
                    headers=headers,
                    allow_hosts=tuple(self.cfg.domains),
                    strict_hosts=True,
                    allow_ports=(443,),
                    max_redirects=2,
                    stream=True,
                    timeout=self.cfg.search_timeout_s,
                )
                try:
                    status = resp.status_code
                    body = await read_limited(resp, self.cfg.max_response_bytes)
                finally:
                    await resp.aclose()
            except TimeoutError as e:
                raise ProviderError("Bilibili: превышено время ожидания запроса") from e
            except ResponseTooLarge as e:
                raise ProviderError("Bilibili: ответ превышает допустимый размер") from e
            except EgressError as e:
                log.info("bilibili api rejected by egress guard: %s", redact_secrets(str(e)))
                raise ProviderError("Bilibili: запрос отклонён политикой безопасности") from None
            except httpx.HTTPError as e:
                log.info("bilibili api request failed: %s", redact_secrets(str(e)))
                raise ProviderError("Bilibili недоступен") from e
            if status != 200:
                if status in (403, 412) and attempt == 0:
                    self._cookie = self._fresh_cookie()
                    log.info("bilibili api got HTTP %s, retrying once with fresh cookies", status)
                    continue
                raise ProviderError(f"Bilibili: HTTP {status}")
            try:
                data = json.loads(body.decode("utf-8", errors="replace"))
            except ValueError as e:
                raise ProviderError("Bilibili вернул неверный JSON") from e
            if not isinstance(data, dict):
                raise ProviderError("Bilibili вернул неожиданный формат ответа")
            code = data.get("code")
            if code != 0:
                if code == -412 and attempt == 0:
                    self._cookie = self._fresh_cookie()
                    log.info("bilibili api got risk-control -412, retrying once with fresh cookies")
                    continue
                raise ProviderError(f"Bilibili вернул ошибку (код {code})")
            payload = data.get("data")
            if not isinstance(payload, dict):
                raise ProviderError("Bilibili вернул неожиданный формат ответа")
            return payload
        raise ProviderError("Bilibili временно ограничил запросы (HTTP 412)")

    async def _download_cdn_url(
        self,
        url: str,
        bvid: str,
        raw: Path,
        max_bytes: int,
        emit: Callable[[float], None],
    ) -> int:
        headers = {
            "User-Agent": BROWSER_UA,
            "Referer": VIDEO_URL.format(bvid=bvid),
            "Accept": "*/*",
            "Range": "bytes=0-",
            "Cookie": self._cookie,
        }
        resp = await safe_request(
            self.client,
            "GET",
            url,
            headers=headers,
            allow_hosts=_CDN_ALLOW_HOSTS,
            allow_ports=(443,),
            max_redirects=2,
            stream=True,
            timeout=min(60.0, self.cfg.download_timeout_s),
        )
        try:
            status = resp.status_code
            if status not in (200, 206):
                raise _CdnStatusError(status)
            declared = _int(resp.headers.get("content-length")) or 0
            total = declared
            content_range = resp.headers.get("content-range") or ""
            if "/" in content_range:
                parsed_total = _int(content_range.rsplit("/", 1)[-1])
                if parsed_total:
                    total = parsed_total
            if total > max_bytes:
                raise ProviderError("Bilibili: файл слишком большой")
            written = 0
            with raw.open("wb") as fh:
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    written += len(chunk)
                    if written > max_bytes:
                        raise ProviderError("Bilibili: файл слишком большой")
                    fh.write(chunk)
                    if total:
                        emit(min(0.9, 0.9 * written / total))
            if written <= 0:
                raise ProviderError("Bilibili: CDN вернул пустой файл")
            return written
        finally:
            await resp.aclose()

    def _best_audio_urls(self, payload: dict[str, Any]) -> list[str]:
        dash = payload.get("dash")
        if not isinstance(dash, dict):
            raise ProviderError("Bilibili: playurl не вернул DASH-аудио")
        audios = dash.get("audio")
        if not isinstance(audios, list):
            raise ProviderError("Bilibili: playurl не вернул DASH-аудио")
        valid = [a for a in audios if isinstance(a, dict) and isinstance(a.get("baseUrl") or a.get("base_url"), str)]
        if not valid:
            raise ProviderError("Bilibili: playurl не вернул аудиодорожку")

        def score(a: dict[str, Any]) -> tuple[bool, int]:
            aid = _int(a.get("id"))
            bandwidth = _int(a.get("bandwidth")) or 0
            return (aid == 30280, bandwidth)

        best = max(valid, key=score)
        urls: list[str] = []
        base = best.get("baseUrl") or best.get("base_url")
        backup = best.get("backupUrl") or best.get("backup_url")
        for item in [base, *(backup if isinstance(backup, list) else [])]:
            if isinstance(item, str) and item.strip() and self._cdn_allowed(item) and item not in urls:
                urls.append(item)
        if not urls:
            raise ProviderError("Bilibili: недопустимый адрес аудио")
        return urls

    async def _fetch_playurl(
        self,
        bvid: str,
        stage: Path,
        emit: Callable[[float], None],
    ) -> Path:
        view = await self._api_json(VIEW_URL, {"bvid": bvid})
        cid = _int(view.get("cid"))
        duration = _int(view.get("duration"))
        if cid is None or cid <= 0 or duration is None or duration <= 0:
            raise ProviderError("Bilibili: не удалось получить данные видео")
        play = await self._api_json(
            PLAYURL_URL,
            {"bvid": bvid, "cid": str(cid), "fnval": "16", "fnver": "0", "fourk": "1"},
        )
        urls = self._best_audio_urls(play)
        raw = safe_staging_path(stage, f"bilibili_{bvid}.raw.m4s")
        out = safe_staging_path(stage, f"bilibili_{bvid}.{self.cfg.audio_format}")
        max_bytes = self.cfg.max_file_mb * 1024**2
        safe_unlink_inside(stage, raw)
        safe_unlink_inside(stage, out)
        try:
            statuses: set[int] = set()
            downloaded = False
            for round_no in range(2):
                for url in urls:
                    try:
                        await self._download_cdn_url(url, bvid, raw, max_bytes, emit)
                        downloaded = True
                        break
                    except _CdnStatusError as e:
                        statuses.add(e.status)
                        log.info("bilibili cdn returned HTTP %s for %s (url redacted)", e.status, bvid)
                        safe_unlink_inside(stage, raw)
                    except (httpx.HTTPError, EgressError) as e:
                        log.info("bilibili cdn request failed for %s: %s", bvid, redact_secrets(str(e)))
                        safe_unlink_inside(stage, raw)
                if downloaded:
                    break
                if round_no == 0 and statuses & {403, 412, 567}:
                    self._cookie = self._fresh_cookie()
                    log.info("bilibili cdn blocked for %s, retrying once with fresh cookies", bvid)
                    statuses.clear()
                    continue
                break
            if not downloaded or not raw.is_file():
                raise ProviderError("Bilibili: не удалось скачать аудио с CDN")
            await _extract_audio(raw, out, self.cfg.audio_format)
            resolved = out.resolve()
            if not resolved.is_relative_to(stage) or not resolved.is_file():
                raise ProviderError("Путь вне каталога загрузки")
            emit(1.0)
            return resolved
        finally:
            safe_unlink_inside(stage, raw)

    async def fetch(self, c: Candidate, dest_dir: Path, on_progress: ProgressCb | None = None) -> Path:
        safe_bv = validate_provider_id(c.provider_id)
        if not BV_RE.fullmatch(safe_bv):
            raise ProviderError("Недопустимый идентификатор видео Bilibili")
        url = self.media_url(c)
        dest_dir = Path(dest_dir)
        await asyncio.to_thread(dest_dir.mkdir, parents=True, exist_ok=True)
        stage = dest_dir.resolve()
        template = safe_staging_path(stage, f"bilibili_{safe_bv}.%(ext)s")
        loop = asyncio.get_running_loop()
        cancelled = threading.Event()
        last = [-1.0]
        pending_tasks: set[asyncio.Task[Any]] = set()

        def emit(fraction: float) -> None:
            if on_progress is None or (fraction - last[0] < 0.01 and fraction < 1.0):
                return
            last[0] = fraction
            try:
                on_loop = asyncio.get_running_loop() is loop
            except RuntimeError:
                on_loop = False
            if inspect.iscoroutinefunction(on_progress):
                if on_loop:
                    task = loop.create_task(on_progress(fraction))
                    pending_tasks.add(task)
                    task.add_done_callback(pending_tasks.discard)
                else:
                    asyncio.run_coroutine_threadsafe(on_progress(fraction), loop)
            elif on_loop:
                on_progress(fraction)
            else:
                loop.call_soon_threadsafe(on_progress, fraction)

        def hook(d: dict) -> None:
            if cancelled.is_set():
                raise DownloadCancelled("cancelled")
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    emit(min(0.99, d.get("downloaded_bytes", 0) / total))
            elif d.get("status") == "finished":
                emit(1.0)

        if self.cfg.audio_format == "mp3":
            fmt = "bestaudio/best"
            pp: dict[str, Any] = {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        else:
            fmt = "bestaudio[ext=m4a]/bestaudio/best"
            pp = {"key": "FFmpegExtractAudio", "preferredcodec": "m4a"}
        opts = {
            **self._base_opts(),
            "format": fmt,
            "outtmpl": str(template),
            "postprocessors": [pp],
            "progress_hooks": [hook],
            "overwrites": True,
            "writethumbnail": False,
            "http_chunk_size": 10 * 1024 * 1024,  # Bilibili's DASH CDN answers 567 without a Range request
            "http_headers": {"User-Agent": BROWSER_UA, "Referer": REFERER},
        }

        def cleanup() -> None:
            for p in stage.glob(f"bilibili_{safe_bv}.*"):
                safe_unlink_inside(stage, p)

        def download() -> Path:
            info: Any = None
            # The canonical URL is always the fixed https://www.bilibili.com/video/{BV}; if Bilibili's page CDN
            # answers 412 (risk-control/cache), retry once with fresher cookies and a harmless cache-bypassing
            # query on the same page.
            for attempt, target in enumerate((url, f"{url}?spm_id_from=333.1007")):
                if cancelled.is_set():
                    raise DownloadCancelled("cancelled")
                opts["http_headers"] = {"User-Agent": BROWSER_UA, "Referer": REFERER, "Cookie": self._cookie}
                try:
                    with yt_dlp.YoutubeDL(cast(Any, opts)) as ydl:
                        info = ydl.extract_info(target, download=False, process=False)
                        if cancelled.is_set():
                            raise DownloadCancelled("cancelled")
                        info = ydl.process_ie_result(cast(Any, info), download=True)
                    break
                except (DownloadError, ExtractorError) as e:
                    msg = str(e).lower()
                    blocked = any(token in msg for token in ("412", "403", "567", "'html'", "extension ('html')"))
                    if attempt == 0 and blocked:
                        self._cookie = self._fresh_cookie()
                        log.info("bilibili %s: page/CDN blocked, retrying cache-bypass URL with fresh cookies", safe_bv)
                        continue
                    raise
            requested = (info or {}).get("requested_downloads") or []
            for rd in requested:
                fp = rd.get("filepath") if isinstance(rd, dict) else None
                if not fp:
                    continue
                candidate_path = Path(fp).resolve()
                if not candidate_path.is_relative_to(stage):
                    raise ProviderError("Путь вне каталога загрузки")
                if candidate_path.is_file():
                    return candidate_path
            files: list[Path] = []
            for p in stage.glob(f"bilibili_{safe_bv}.*"):
                resolved = p.resolve()
                if resolved.is_relative_to(stage) and resolved.suffix.lower() in _AUDIO_EXTS and resolved.is_file():
                    files.append(resolved)
            if not files:
                raise _RetryFallback("yt-dlp did not create an audio file")
            return max(files, key=lambda p: p.stat().st_mtime)

        async def fallback() -> Path:
            try:
                return await asyncio.wait_for(
                    self._fetch_playurl(safe_bv, stage, emit), timeout=self.cfg.download_timeout_s
                )
            except TimeoutError:
                await asyncio.to_thread(cleanup)
                raise ProviderError("Bilibili: превышено время ожидания загрузки") from None
            except asyncio.CancelledError:
                await asyncio.to_thread(cleanup)
                raise
            except ProviderError:
                await asyncio.to_thread(cleanup)
                raise
            except Exception as e:
                log.warning("bilibili playurl fallback failed for %s: %s", safe_bv, redact_secrets(str(e)))
                await asyncio.to_thread(cleanup)
                raise ProviderError("Bilibili: не удалось скачать видео") from e

        async def join_thread() -> asyncio.CancelledError | None:
            """Wait until the yt-dlp worker thread has really finished (without blocking the event loop), even if
            the caller is cancelled meanwhile, so cleanup never races with a still-writing thread."""
            join_fut = asyncio.ensure_future(asyncio.to_thread(thread.join))
            pending: asyncio.CancelledError | None = None
            while not join_fut.done():
                try:
                    await asyncio.shield(join_fut)
                except asyncio.CancelledError as e:
                    pending = pending or e
            return pending

        def start_download() -> tuple[threading.Thread, asyncio.Future[Path]]:
            fut: asyncio.Future[Path] = loop.create_future()

            def settle_result(res: Path) -> None:
                if not fut.done():
                    fut.set_result(res)

            def settle_exc(exc: BaseException) -> None:
                if not fut.done():
                    fut.set_exception(exc)

            def worker() -> None:
                try:
                    res = download()
                except BaseException as e:
                    try:
                        loop.call_soon_threadsafe(settle_exc, e)
                    except RuntimeError:
                        pass
                else:
                    try:
                        loop.call_soon_threadsafe(settle_result, res)
                    except RuntimeError:
                        pass

            t = threading.Thread(target=worker, name=f"bilibili-ytdlp-{safe_bv}", daemon=False)
            t.start()
            return t, fut

        thread, fut = start_download()
        path: Path | None = None
        pending_cancel: asyncio.CancelledError | None = None
        error: BaseException | None = None
        try:
            path = await asyncio.wait_for(asyncio.shield(fut), timeout=self.cfg.download_timeout_s)
        except TimeoutError:
            cancelled.set()
            error = ProviderError("Bilibili: превышено время ожидания загрузки")
        except asyncio.CancelledError as e:
            cancelled.set()
            pending_cancel = e
        except BaseException as e:
            error = e
        if path is not None:
            pending_cancel = await join_thread() or pending_cancel
            if pending_cancel is not None:
                await asyncio.to_thread(cleanup)
                raise pending_cancel
        else:
            pending_cancel = await join_thread() or pending_cancel
            if fut.done() and not fut.cancelled():
                fut.exception()  # consume a possible worker exception after timeout/cancel
            await asyncio.to_thread(cleanup)
            if pending_cancel is not None:
                raise pending_cancel
            if isinstance(error, ProviderError):
                raise error
            if isinstance(error, DownloadCancelled):
                raise ProviderError("Загрузка Bilibili отменена") from error
            if error is not None:
                log.warning(
                    "bilibili yt-dlp failed for %s, trying playurl fallback: %s",
                    safe_bv,
                    redact_secrets(str(error)),
                )
            path = await fallback()

        resolved = path.resolve()
        if not resolved.is_relative_to(stage):
            await asyncio.to_thread(cleanup)
            raise ProviderError("Путь вне каталога загрузки")
        if not resolved.is_file():
            await asyncio.to_thread(cleanup)
            raise ProviderError("Bilibili: файл не найден после загрузки")
        if resolved.suffix.lower() != f".{self.cfg.audio_format}":
            await asyncio.to_thread(cleanup)
            raise ProviderError("Bilibili: неожиданный формат файла")
        if resolved.stat().st_size > self.cfg.max_file_mb * 1024**2:
            safe_unlink_inside(stage, resolved)
            raise ProviderError("Bilibili: файл слишком большой")
        if resolved.stat().st_size <= 0:
            safe_unlink_inside(stage, resolved)
            raise ProviderError("Bilibili: файл пуст")
        if on_progress is not None:
            emit(1.0)
        return resolved

    async def stream(self, c: Candidate) -> StreamSource:
        raise ProviderError("Bilibili: звук только через загрузку файла")

    async def aclose(self) -> None:
        if self._own_client:
            await self.client.aclose()
