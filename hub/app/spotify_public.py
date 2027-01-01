"""Public Spotify metadata from embed pages — no Web API, OAuth, Premium, audio or previews.

The public embed page (`https://open.spotify.com/embed/{track|album|playlist}/<id>`) carries its metadata in
`__NEXT_DATA__` → `props.pageProps.state.data.entity`. This module parses links/URIs/short links and normalizes
that entity into `SpotifyLinkOut`. Audio fields (`audioPreview`, preview URLs) are never copied: the output schema
has an explicit allowlist of fields only.
"""

from __future__ import annotations

import json
import re
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

import httpx

from app.api.schemas import SpotifyLinkOut, SpotifyLinkTrackOut
from app.net import make_client
from app.net_guard import EgressError, EgressUnavailable, ResponseTooLarge, read_limited, safe_request

SpotifyKind = Literal["track", "album", "playlist"]
SPOTIFY_KINDS: tuple[SpotifyKind, ...] = ("track", "album", "playlist")
SPOTIFY_EMBED_HOSTS = ("open.spotify.com",)
SPOTIFY_SHORT_HOSTS = ("spotify.link", "spotify.app.link", "open.spotify.com")
SPOTIFY_EMBED_MAX_BYTES = 4 * 1024 * 1024
SPOTIFY_EMBED_PLAYLIST_LIMIT = 50
SPOTIFY_TIMEOUT_S = 15.0
SPOTIFY_CACHE_TTL_S = 600.0
SPOTIFY_CACHE_MAX_ENTRIES = 256
SPOTIFY_TIMEOUT = httpx.Timeout(SPOTIFY_TIMEOUT_S, connect=10.0, read=10.0)

_NEXT_DATA_RE = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)
_SPOTIFY_PATH_RE = re.compile(r"^/(?:intl-[a-z-]+/)?(?:embed/)?(track|album|playlist)/([A-Za-z0-9]{10,64})/?$", re.I)
_SPOTIFY_URI_RE = re.compile(r"^spotify:(track|album|playlist):([A-Za-z0-9]{10,64})$", re.I)
_ID_RE = re.compile(r"^[A-Za-z0-9]{10,64}$")


class SpotifyPublicError(Exception):
    """A public resolver failure with an HTTP status and a user-facing Russian message."""

    status_code = 502

    def __init__(self, message: str = "Spotify недоступен") -> None:
        super().__init__(message)


class UnsupportedSpotifyLink(SpotifyPublicError):
    status_code = 400


class SpotifyNotFound(SpotifyPublicError):
    status_code = 404


class SpotifyTooLarge(SpotifyPublicError):
    status_code = 413


class SpotifyGeoBlocked(SpotifyPublicError):
    status_code = 451


class SpotifyUnavailable(SpotifyPublicError):
    status_code = 502


@dataclass(frozen=True)
class SpotifyRef:
    kind: SpotifyKind
    id: str


@dataclass(frozen=True)
class SpotifyShortLink:
    url: str


SpotifyParsed = SpotifyRef | SpotifyShortLink


# --------------------------------------------------------------------------- parsing


def parse_spotify_ref(raw: str) -> SpotifyParsed:
    """Parse a Spotify link/URI (track/album/playlist) or a short link; raises UnsupportedSpotifyLink."""
    text = (raw or "").strip()
    if not text or len(text) > 2048:
        raise UnsupportedSpotifyLink("Некорректная ссылка Spotify")
    if m := _SPOTIFY_URI_RE.match(text):
        kind = m.group(1).lower()
        if kind not in SPOTIFY_KINDS:
            raise UnsupportedSpotifyLink("Ссылка Spotify не поддерживается")
        return SpotifyRef(_kind(kind), m.group(2))
    if text.lower().startswith("spotify:"):
        raise UnsupportedSpotifyLink("Ссылка Spotify не поддерживается: нужен трек, альбом или плейлист")
    try:
        p = urlparse(text)
    except ValueError as e:
        raise UnsupportedSpotifyLink("Некорректная ссылка Spotify") from e
    if p.scheme not in ("http", "https"):
        raise UnsupportedSpotifyLink("Некорректная ссылка Spotify: нужна http/https-ссылка или URI spotify:")
    if p.username is not None or p.password is not None or not p.hostname:
        raise UnsupportedSpotifyLink("Некорректная ссылка Spotify")
    host = p.hostname.lower().rstrip(".")
    if host in ("spotify.link", "spotify.app.link"):
        if not p.path or p.path == "/":
            raise UnsupportedSpotifyLink("Некорректная ссылка Spotify")
        return SpotifyShortLink(text)
    if host != "open.spotify.com":
        raise UnsupportedSpotifyLink("Ссылка не относится к Spotify: нужен open.spotify.com")
    m = _SPOTIFY_PATH_RE.match(p.path)
    if not m:
        raise UnsupportedSpotifyLink("Ссылка Spotify не поддерживается: нужен трек, альбом или плейлист")
    kind = m.group(1).lower()
    sid = m.group(2)
    if kind not in SPOTIFY_KINDS or not _ID_RE.match(sid):
        raise UnsupportedSpotifyLink("Ссылка Spotify не поддерживается")
    return SpotifyRef(_kind(kind), sid)


def _kind(value: str) -> SpotifyKind:
    if value == "track":
        return "track"
    if value == "album":
        return "album"
    return "playlist"


# --------------------------------------------------------------------------- HTML / entity


def spotify_next_data(html: str) -> dict[str, Any]:
    m = _NEXT_DATA_RE.search(html or "")
    if not m:
        raise SpotifyUnavailable("Spotify: не удалось прочитать страницу")
    try:
        data = json.loads(m.group(1))
    except (json.JSONDecodeError, ValueError, TypeError) as e:
        raise SpotifyUnavailable("Spotify: не удалось прочитать страницу") from e
    if not isinstance(data, dict):
        raise SpotifyUnavailable("Spotify: не удалось прочитать страницу")
    return data


def spotify_entity(data: dict[str, Any]) -> dict[str, Any]:
    """`props.pageProps.state.data.entity` of the `__NEXT_DATA__` object."""
    try:
        ent = data["props"]["pageProps"]["state"]["data"]["entity"]
    except (KeyError, TypeError) as e:
        raise SpotifyUnavailable("Spotify: страница не содержит треков (изменился формат?)") from e
    if not isinstance(ent, dict):
        raise SpotifyUnavailable("Spotify: страница не содержит треков (изменился формат?)")
    return ent


# --------------------------------------------------------------------------- normalization


def _txt(value: object, *, limit: int = 500) -> str:
    if isinstance(value, str):
        return value.strip()[:limit]
    return ""


def _bool(value: object) -> bool:
    return value if isinstance(value, bool) else bool(value) if isinstance(value, int) else False


def _as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _name_list(value: object) -> list[str]:
    out: list[str] = []
    if isinstance(value, str):
        for part in value.replace("\u00a0", " ").split(","):
            name = part.strip()[:500]
            if name:
                out.append(name)
        return out
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                name = _txt(item.get("name") or item.get("title") or item.get("displayName"))
            elif isinstance(item, str):
                name = item.strip()[:500]
            else:
                name = ""
            if name:
                out.append(name)
    elif isinstance(value, dict):
        name = _txt(value.get("name") or value.get("title"))
        if name:
            out.append(name)
    return out


def _entity_artists(entity: dict[str, Any], *, kind: SpotifyKind) -> list[str]:
    names = _name_list(entity.get("artists"))
    if not names:
        names = _name_list(entity.get("authors"))
    if not names:
        names = _name_list(entity.get("subtitle"))
    if not names and kind == "track":
        for track in _as_list(entity.get("trackList")):
            if isinstance(track, dict) and (names := _name_list(track.get("subtitle"))):
                break
    return names


def _track_artist(track: dict[str, Any]) -> str:
    names = _name_list(track.get("artists")) or _name_list(track.get("subtitle"))
    return ", ".join(names)


def _duration_s(ms: object) -> int | None:
    if isinstance(ms, (int, float)) and not isinstance(ms, bool) and ms > 0:
        return round(ms / 1000)
    return None


def _explicit(obj: dict[str, Any]) -> bool:
    if "isExplicit" in obj:
        return _bool(obj.get("isExplicit"))
    return _bool(obj.get("explicit"))


def _https_url(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        p = urlparse(text)
    except ValueError:
        return None
    if p.scheme != "https" or not p.hostname:
        return None
    return text


def _images_from(obj: object) -> list[dict[str, Any]]:
    if isinstance(obj, dict):
        if isinstance(obj.get("image"), list):
            return [x for x in obj["image"] if isinstance(x, dict)]
        if isinstance(obj.get("sources"), list):
            return [x for x in obj["sources"] if isinstance(x, dict)]
        if isinstance(obj.get("images"), list):
            return [x for x in obj["images"] if isinstance(x, dict)]
        if obj.get("url"):
            return [obj]
        return []
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    return []


def _cover_url(entity: dict[str, Any]) -> str | None:
    candidates: list[dict[str, Any]] = []
    visual = entity.get("visualIdentity")
    if isinstance(visual, dict):
        candidates.extend(_images_from(visual.get("image")))
    candidates.extend(_images_from(entity.get("images")))
    candidates.extend(_images_from(entity.get("coverArt")))
    candidates.extend(_images_from(entity.get("image")))
    best: str | None = None
    best_area = -1
    for item in candidates:
        url = _https_url(item.get("url"))
        if not url:
            continue
        w = item.get("width") or item.get("maxWidth") or 0
        h = item.get("height") or item.get("maxHeight") or 0
        area = (w if isinstance(w, (int, float)) else 0) * (h if isinstance(h, (int, float)) else 0)
        if area > best_area:
            best, best_area = url, area
    return best


def _release_date(entity: dict[str, Any]) -> str | None:
    rd = entity.get("releaseDate")
    if isinstance(rd, dict):
        value = rd.get("isoString") or rd.get("date") or rd.get("year")
        if isinstance(value, str) and value.strip():
            return value.strip()[:64]
        if isinstance(value, int):
            return str(value)
        return None
    if isinstance(rd, str) and rd.strip():
        return rd.strip()[:64]
    return None


def _spotify_uri(obj: dict[str, Any]) -> str | None:
    uri = _txt(obj.get("uri"), limit=128)
    if uri.startswith("spotify:"):
        return uri
    sid = _txt(obj.get("id"), limit=64)
    if sid:
        return f"spotify:track:{sid}"
    return None


def _track_out(obj: dict[str, Any], *, kind: SpotifyKind, album_title: str | None) -> SpotifyLinkTrackOut | None:
    title = _txt(obj.get("title") or obj.get("name"))
    if not title:
        return None
    if kind == "album":
        album = album_title
    else:
        raw_album = obj.get("album")
        album = _txt(raw_album) if isinstance(raw_album, str) else None
        if not album and isinstance(raw_album, dict):
            album = _txt(raw_album.get("name") or raw_album.get("title")) or None
    return SpotifyLinkTrackOut(
        artist=_track_artist(obj),
        title=title,
        album=album or None,
        duration_s=_duration_s(obj.get("duration")),
        explicit=_explicit(obj),
        spotify_uri=_spotify_uri(obj),
    )


def normalize_spotify_ref(kind: SpotifyKind, entity: dict[str, Any]) -> SpotifyLinkOut:
    """Normalize an embed entity to the public output model (explicit allowlist; no audio fields)."""
    title = _txt(entity.get("name") or entity.get("title"))
    artists = _entity_artists(entity, kind=kind)
    tracks: list[SpotifyLinkTrackOut] = []
    if kind == "track":
        track = _track_out(entity, kind=kind, album_title=None)
        if track is not None:
            tracks.append(track)
        declared = 1 if tracks else 0
        has_count = True
    else:
        raw_list = entity.get("trackList")
        for item in raw_list if isinstance(raw_list, list) else []:
            if not isinstance(item, dict):
                continue
            etype = item.get("entityType")
            if etype is not None and etype != "track":
                continue
            track = _track_out(item, kind=kind, album_title=title if kind == "album" else None)
            if track is not None:
                tracks.append(track)
        raw_count = entity.get("trackCount") or entity.get("totalTracks")
        has_count = isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count > 0
        declared = int(raw_count) if has_count and isinstance(raw_count, int) else len(tracks)
    # A real embed playlist has no trackCount/totalTracks; the page cuts the list at 50 tracks. Conservatively treat a
    # playlist that came back with the full embed page size as truncated (see design.md / API.md).
    truncated = declared > len(tracks) or (
        kind == "playlist" and not has_count and len(tracks) >= SPOTIFY_EMBED_PLAYLIST_LIMIT
    )
    release = _release_date(entity)
    explicit: bool | None = None
    if "isExplicit" in entity or "explicit" in entity:
        explicit = _explicit(entity)
    return SpotifyLinkOut(
        kind=kind,
        title=title,
        artists=artists,
        cover_url=_cover_url(entity),
        release_date=release,
        explicit=explicit,
        tracks=tracks,
        track_count=declared,
        truncated=truncated,
        source="spotify",
    )


# --------------------------------------------------------------------------- network


async def fetch_embed_page(
    client: httpx.AsyncClient,
    kind: SpotifyKind,
    sid: str,
    *,
    max_bytes: int = SPOTIFY_EMBED_MAX_BYTES,
) -> str:
    """GET the public embed page via the egress guard and return HTML. Network errors propagate to the caller."""
    if kind not in SPOTIFY_KINDS or not _ID_RE.match(sid):
        raise UnsupportedSpotifyLink("Ссылка Spotify не поддерживается")
    url = f"https://open.spotify.com/embed/{kind}/{sid}"
    try:
        resp = await safe_request(
            client,
            "GET",
            url,
            allow_hosts=SPOTIFY_EMBED_HOSTS,
            strict_hosts=True,
            max_redirects=3,
            stream=True,
            headers={"Accept-Language": "en", "Accept": "text/html,application/xhtml+xml"},
        )
    except EgressError:
        raise
    try:
        if resp.status_code == 404:
            raise SpotifyNotFound("Spotify: не найдено (ссылка устарела или плейлист закрыт)")
        if resp.status_code == 451:
            raise SpotifyGeoBlocked("Spotify недоступен в вашем регионе")
        if resp.status_code != 200:
            raise SpotifyUnavailable(f"Spotify ответил HTTP {resp.status_code}")
        try:
            body = await read_limited(resp, max_bytes)
        except ResponseTooLarge as e:
            raise SpotifyTooLarge("Ответ Spotify слишком большой") from e
        return body.decode("utf-8", errors="replace")
    finally:
        await resp.aclose()


async def resolve_short_link(client: httpx.AsyncClient, url: str) -> SpotifyRef:
    """Follow a short link manually through the egress guard and parse the final open.spotify.com URL."""
    try:
        resp = await safe_request(
            client,
            "GET",
            url,
            allow_hosts=SPOTIFY_SHORT_HOSTS,
            strict_hosts=True,
            max_redirects=3,
            stream=True,
            headers={"Accept-Language": "en"},
        )
    except EgressError:
        raise
    try:
        final_url = str(resp.url)
    finally:
        await resp.aclose()
    final = urlparse(final_url)
    if (final.hostname or "").lower().rstrip(".") != "open.spotify.com":
        raise UnsupportedSpotifyLink("Ссылка Spotify ведёт на недопустимый адрес")
    try:
        parsed = parse_spotify_ref(final_url)
    except UnsupportedSpotifyLink as e:
        raise UnsupportedSpotifyLink("Ссылка Spotify ведёт на недопустимый адрес") from e
    if isinstance(parsed, SpotifyShortLink):
        raise UnsupportedSpotifyLink("Ссылка Spotify ведёт на недопустимый адрес")
    return parsed


async def fetch_embed_entity(
    client: httpx.AsyncClient,
    kind: SpotifyKind,
    sid: str,
    *,
    max_bytes: int = SPOTIFY_EMBED_MAX_BYTES,
) -> dict[str, Any]:
    html = await fetch_embed_page(client, kind, sid, max_bytes=max_bytes)
    return spotify_entity(spotify_next_data(html))


# --------------------------------------------------------------------------- resolver with TTL cache


class SpotifyResolver:
    """Reads public embed pages and caches successful normalized results (TTL, bounded LRU)."""

    def __init__(
        self,
        *,
        ttl_s: float = SPOTIFY_CACHE_TTL_S,
        max_entries: int = SPOTIFY_CACHE_MAX_ENTRIES,
        clock: Any = time.monotonic,
        max_bytes: int = SPOTIFY_EMBED_MAX_BYTES,
        timeout: httpx.Timeout = SPOTIFY_TIMEOUT,
    ) -> None:
        self.ttl_s = ttl_s
        self.max_entries = max_entries
        self.clock = clock
        self.max_bytes = max_bytes
        self.timeout = timeout
        self._cache: OrderedDict[tuple[str, ...], tuple[float, Any]] = OrderedDict()

    def _cache_get(self, key: tuple[str, ...]) -> Any | None:
        entry = self._cache.get(key)
        if entry is None:
            return None
        ts, value = entry
        if self.clock() - ts > self.ttl_s:
            self._cache.pop(key, None)
            return None
        self._cache.move_to_end(key)
        return value

    def _cache_put(self, key: tuple[str, ...], value: Any) -> None:
        now = self.clock()
        self._cache[key] = (now, value)
        self._cache.move_to_end(key)
        for k in [k for k, (ts, _) in self._cache.items() if now - ts > self.ttl_s]:
            self._cache.pop(k, None)
        while len(self._cache) > self.max_entries:
            self._cache.popitem(last=False)

    def clear_cache(self) -> None:
        self._cache.clear()

    def _client(self) -> httpx.AsyncClient:
        return make_client(headers={"Accept-Language": "en"}, timeout=SPOTIFY_TIMEOUT_S, http2=False)

    async def resolve(self, raw: str) -> SpotifyLinkOut:
        text = (raw or "").strip()
        if not text or len(text) > 2048:
            raise UnsupportedSpotifyLink("Некорректная ссылка Spotify")
        parsed = parse_spotify_ref(text)
        try:
            if isinstance(parsed, SpotifyShortLink):
                short_key = ("short", parsed.url)
                cached_ref = self._cache_get(short_key)
                if isinstance(cached_ref, SpotifyRef):
                    ref = cached_ref
                else:
                    async with self._client() as client:
                        ref = await resolve_short_link(client, parsed.url)
                    self._cache_put(short_key, ref)
            else:
                ref = parsed
            key = ("entity", ref.kind, ref.id)
            cached = self._cache_get(key)
            if isinstance(cached, SpotifyLinkOut):
                return cached
            async with self._client() as client:
                entity = await fetch_embed_entity(client, ref.kind, ref.id, max_bytes=self.max_bytes)
            out = normalize_spotify_ref(ref.kind, entity)
        except EgressUnavailable as e:
            raise SpotifyUnavailable("Spotify недоступен") from e
        except EgressError as e:
            raise UnsupportedSpotifyLink("Ссылка Spotify ведёт на недопустимый адрес") from e
        except SpotifyPublicError:
            raise
        except httpx.TimeoutException as e:
            raise SpotifyUnavailable("Spotify не ответил вовремя") from e
        except Exception as e:
            raise SpotifyUnavailable("Spotify недоступен") from e
        self._cache_put(key, out)
        return out
