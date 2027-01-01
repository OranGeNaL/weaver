"""Bilibili: бесплатный неофициальный источник пользовательских re-upload'ов (download-only).

Поиск идёт через публичный web API (`api.bilibili.com/x/web-interface/search/type?search_type=video`) с
egress-guard/allowlist, User-Agent/Referer, rate limit и TTL-кэшем на экземпляре. Аудио не стримится напрямую:
`streams = False`, файл скачивается yt-dlp по строго проверенному BV id в staging и затем стримится через
локальную копию (`app.listen`). Источник неофициальный: это пользовательские загрузки, возможен ToS/правовой риск.
"""

from __future__ import annotations

import asyncio
import html
import inspect
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError, ExtractorError

from app.config import BilibiliCfg, get_settings
from app.matching.normalize import _prep, normalize_artist, normalize_title
from app.matching.score import artist_sim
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

# Шумовые ролики: клипы, тизеры, трейлеры, превью, PV/CM/OP/ED-нарезки. Слово ED/OP само по себе не шум:
# полные «ED完整版»/«完整版» должны проходить.
_EXTRA_NOISE = (
    r"клип\w*|clip|тизер\w*|teaser|трейлер\w*|trailer|shorts?|превью|preview|"
    r"opening|ending|op/ed|pv|cm"
)
NOISE_RE = re.compile(rf"(?:{REUPLOAD_NOISE_RE.pattern})|(?<!\w)(?:{_EXTRA_NOISE})(?!\w)", re.IGNORECASE)

ProgressCb = Callable[[float], Any]


class _BiliLogger:
    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug]"):
            log.debug("%s", msg)

    def info(self, msg: str) -> None:
        log.debug("%s", msg)

    def warning(self, msg: str) -> None:
        log.warning("yt-dlp bilibili: %s", msg)

    def error(self, msg: str) -> None:
        log.error("yt-dlp bilibili: %s", msg)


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


def _query_variants(q: TrackQuery) -> list[str]:
    """Search query variants: the full one, then a shorter main artist (Bilibili's search often misses a long
    "A & B" credit) and the bare title. Empty results are retried with the next variant; the first non-empty wins."""
    out: list[str] = []
    if text := _query_text(q):
        out.append(text)
    if q.artist and q.title:
        short = re.split(r"\s*(?:&|,|;|\bfeat\.?\b|\bft\.?\b|\s+x\s+)\s*", q.artist, maxsplit=1, flags=re.I)[0].strip()
        if short and short != q.artist:
            out.append(f"{short} {q.title}")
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
    qt = normalize_title(q.title).text
    ct = normalize_title(c.title).text
    if qt and (qt in ct or qt in raw.casefold()):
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
        headers = {
            "User-Agent": BROWSER_UA,
            "Referer": REFERER,
            "Accept": "application/json",
        }
        params = {"search_type": "video", "keyword": keyword, "page": "1"}
        try:
            await self.limiter.wait()

            async def fetch() -> tuple[int, bytes]:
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
                    body = await read_limited(resp, self.cfg.max_response_bytes)
                    return resp.status_code, body
                finally:
                    await resp.aclose()

            status, body = await asyncio.wait_for(fetch(), self.cfg.search_timeout_s)
        except TimeoutError as e:
            raise ProviderUnavailable("Bilibili: превышено время ожидания поиска") from e
        except ResponseTooLarge as e:
            raise ProviderError("Bilibili: ответ превышает допустимый размер") from e
        except EgressError as e:
            log.info("bilibili search rejected by egress guard: %s", e)
            raise ProviderUnavailable("Bilibili: запрос отклонён политикой безопасности") from None
        except httpx.HTTPError as e:
            log.info("bilibili search request failed: %r", e)
            raise ProviderUnavailable("Bilibili недоступен") from e
        if status != 200:
            if status in (412, 429):
                raise ProviderUnavailable(f"Bilibili временно ограничил запросы (HTTP {status})")
            raise ProviderError(f"Bilibili: HTTP {status}")
        try:
            import json

            data = json.loads(body.decode("utf-8", errors="replace"))
        except ValueError as e:
            raise ProviderError("Bilibili вернул неверный JSON") from e
        if not isinstance(data, dict):
            raise ProviderError("Bilibili вернул неожиданный формат ответа")
        code = data.get("code")
        if code != 0:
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

        def emit(fraction: float) -> None:
            if on_progress is None or (fraction - last[0] < 0.01 and fraction < 1.0):
                return
            last[0] = fraction
            if inspect.iscoroutinefunction(on_progress):
                asyncio.run_coroutine_threadsafe(on_progress(fraction), loop)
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
            # answers 412 (risk-control/cache), retry once with a harmless cache-bypassing query on the same page.
            for attempt, target in enumerate((url, f"{url}?spm_id_from=333.1007")):
                try:
                    with yt_dlp.YoutubeDL(cast(Any, opts)) as ydl:
                        info = ydl.extract_info(target, download=False, process=False)
                        info = ydl.process_ie_result(cast(Any, info), download=True)
                    break
                except (DownloadError, ExtractorError) as e:
                    msg = str(e).lower()
                    blocked = "412" in msg or "'html'" in msg or "extension ('html')" in msg
                    if attempt == 0 and blocked:
                        log.info("bilibili %s: page blocked/challenged, retrying cache-bypass URL", safe_bv)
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
                raise ProviderError("Bilibili: файл не найден после загрузки")
            return max(files, key=lambda p: p.stat().st_mtime)

        try:
            path = await asyncio.wait_for(asyncio.to_thread(download), timeout=self.cfg.download_timeout_s)
        except TimeoutError:
            cancelled.set()
            await asyncio.to_thread(cleanup)
            raise ProviderError("Bilibili: превышено время ожидания загрузки") from None
        except asyncio.CancelledError:
            cancelled.set()
            raise
        except ProviderError:
            await asyncio.to_thread(cleanup)
            raise
        except DownloadCancelled as e:
            await asyncio.to_thread(cleanup)
            raise ProviderError("Загрузка Bilibili отменена") from e
        except (DownloadError, ExtractorError) as e:
            log.warning("bilibili yt-dlp failed for %s: %s", safe_bv, e)
            await asyncio.to_thread(cleanup)
            raise ProviderError("Bilibili: не удалось скачать видео") from e
        except Exception as e:
            log.warning("bilibili fetch failed for %s: %r", safe_bv, e)
            await asyncio.to_thread(cleanup)
            raise ProviderError("Bilibili: не удалось скачать файл") from e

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
