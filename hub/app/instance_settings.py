"""Instance settings: allowlisted `AppConfig` overrides stored in Postgres with audit, revisions and rollback.

The domain owns the effective configuration: `default` -> `config.yaml` -> overrides in Postgres. `.env`
(`Settings`) is a separate level and is never writable through this module. Runtime values are read by the Hub
through `get_settings().cfg`; after a successful commit the immutable `AppConfig` reference is replaced atomically.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import yaml
from pydantic import ValidationError
from pydantic_core import to_jsonable_python
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import AppConfig, Settings, get_settings, load_app_config
from app.models import (
    InstanceSettingsHistory,
    InstanceSettingsOverride,
    InstanceSettingsState,
    User,
    utcnow,
)

log = logging.getLogger(__name__)

# serializes runtime config application so an older revision never overwrites a newer snapshot
apply_lock = asyncio.Lock()

Applies = Literal["runtime", "restart"]
Source = Literal["default", "config", "override"]
Action = Literal["set", "reset", "rollback"]

SOURCE_NAMES = frozenset({"hitmoz", "hitmos_fm", "soundcloud", "yt_reupload", "ytdlp", "bilibili"})
ALLOWED_EXTENSIONS = frozenset(
    {"mp3", "m4a", "aac", "flac", "ogg", "opus", "wav", "aiff", "aif", "ape", "wma", "alac", "m4b"}
)
REVISION_CONFLICT = "Настройки уже изменены другим администратором, обновите страницу"


class SettingsError(Exception):
    """A domain error with the HTTP status and Russian message the API returns."""

    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class SettingsValidationError(SettingsError):
    status_code = 422


class SettingsConflictError(SettingsError):
    status_code = 409


class SettingsNotFoundError(SettingsError):
    status_code = 404


@dataclass(frozen=True)
class SectionSpec:
    id: str
    title: str


@dataclass(frozen=True)
class FieldSpec:
    key: str
    group: str
    section: str
    title: str
    description: str
    applies: Applies


SECTIONS: tuple[SectionSpec, ...] = (
    SectionSpec("sources", "Источники"),
    SectionSpec("catalog", "Каталог"),
    SectionSpec("matching", "Поиск и сопоставление"),
    SectionSpec("downloads", "Загрузки"),
    SectionSpec("library", "Библиотека"),
    SectionSpec("mixes", "Миксы и рекомендации"),
    SectionSpec("analytics", "Аналитика"),
    SectionSpec("jobs", "Задачи"),
    SectionSpec("security", "Безопасность и лимиты"),
    SectionSpec("assistant", "Ассистент"),
)
SECTION_IDS = frozenset(section.id for section in SECTIONS)
GROUP_SECTION: dict[str, str] = {
    "sources": "sources",
    "hitmoz": "sources",
    "hitmos_fm": "sources",
    "soulseek": "sources",
    "ytdlp": "sources",
    "catalog": "catalog",
    "matching": "matching",
    "uploads": "downloads",
    "postcheck": "downloads",
    "library": "library",
    "mixes": "mixes",
    "analytics": "analytics",
    "jobs": "jobs",
    "security": "security",
    "assistant": "assistant",
}


def _field(key: str, group: str, title: str, description: str = "", applies: Applies = "runtime") -> FieldSpec:
    return FieldSpec(
        key=key,
        group=group,
        section=GROUP_SECTION[group],
        title=title,
        description=description,
        applies=applies,
    )


# Explicit allowlist: new `AppConfig` fields never become writable automatically. `oidc.*` and every `Settings`
# field (secrets, paths, URLs, keys) are deliberately absent.
FIELDS: tuple[FieldSpec, ...] = (
    _field("sources.ru", "sources", "Источники для русских треков", "Порядок провайдеров при поиске русской музыки"),
    _field("sources.default", "sources", "Источники по умолчанию", "Порядок провайдеров для остальных треков"),
    _field("sources.download_fallback", "sources", "Запасные источники загрузки", "Пробуются после основных"),
    _field("sources.reuploads", "sources", "Источники перезаливов", "Перезаливы для цензурированных треков"),
    _field(
        "sources.uploaded_before",
        "sources",
        "Не брать свежие файлы",
        "Дата, начиная с которой файлы источника не берутся",
    ),
    _field("hitmoz.domains", "hitmoz", "Домены hitmoz", "Применится после перезапуска Hub", "restart"),
    _field("hitmoz.accept_language", "hitmoz", "Accept-Language hitmoz", "Применится после перезапуска Hub", "restart"),
    _field(
        "hitmoz.rate_per_sec", "hitmoz", "Запросов в секунду (hitmoz)", "Применится после перезапуска Hub", "restart"
    ),
    _field(
        "hitmoz.max_parallel_downloads",
        "hitmoz",
        "Параллельных загрузок (hitmoz)",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("hitmos_fm.domains", "hitmos_fm", "Домены hitmos.fm", "Применится после перезапуска Hub", "restart"),
    _field(
        "hitmos_fm.rate_per_sec",
        "hitmos_fm",
        "Запросов в секунду (hitmos.fm)",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("soulseek.format", "soulseek", "Формат файлов Soulseek", "Применится после перезапуска Hub", "restart"),
    _field(
        "soulseek.min_mp3_bitrate_kbps",
        "soulseek",
        "Минимальный битрейт MP3",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field(
        "soulseek.min_flac_bit_depth",
        "soulseek",
        "Минимальная разрядность FLAC",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field(
        "soulseek.min_flac_sample_rate_hz",
        "soulseek",
        "Минимальная частота FLAC",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field(
        "soulseek.max_file_mb",
        "soulseek",
        "Максимальный размер файла, МБ",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("soulseek.search_timeout_s", "soulseek", "Таймаут поиска, с", "Применится после перезапуска Hub", "restart"),
    _field(
        "soulseek.transfer_timeout_s", "soulseek", "Таймаут передачи, с", "Применится после перезапуска Hub", "restart"
    ),
    _field(
        "soulseek.parallel_transfers",
        "soulseek",
        "Параллельных передач",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field(
        "ytdlp.prefer_original_codec",
        "ytdlp",
        "Предпочитать оригинальный кодек",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("ytdlp.search_prefix", "ytdlp", "Префикс поиска YouTube", "Применится после перезапуска Hub", "restart"),
    _field(
        "ytdlp.max_parallel", "ytdlp", "Параллельных загрузок (yt-dlp)", "Применится после перезапуска Hub", "restart"
    ),
    _field(
        "ytdlp.sleep_requests_s", "ytdlp", "Пауза между запросами, с", "Применится после перезапуска Hub", "restart"
    ),
    _field(
        "ytdlp.sleep_downloads_s", "ytdlp", "Пауза между загрузками, с", "Применится после перезапуска Hub", "restart"
    ),
    _field("ytdlp.refusal_cooldown_s", "ytdlp", "Пауза после отказа, с", "Применится после перезапуска Hub", "restart"),
    _field("matching.artist_min_ratio", "matching", "Минимальное совпадение исполнителя"),
    _field("matching.duration_tolerance_s", "matching", "Допуск по длительности, с"),
    _field("matching.auto_threshold", "matching", "Порог автоматического выбора"),
    _field("matching.auto_margin", "matching", "Отрыв от второго места"),
    _field("matching.confirm_threshold", "matching", "Порог подтверждения"),
    _field("matching.title_min_ratio", "matching", "Минимальное совпадение названия"),
    _field("matching.enrich_top_n", "matching", "Обогащать первых кандидатов"),
    _field("matching.original_before", "matching", "Оригинал до даты"),
    _field("matching.reject_words", "matching", "Стоп-слова"),
    _field("postcheck.silence_warn_s", "postcheck", "Предупреждать о тишине, с"),
    _field(
        "catalog.deezer_rate.requests",
        "catalog",
        "Запросов к Deezer за окно",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field(
        "catalog.deezer_rate.per_seconds",
        "catalog",
        "Окно лимита Deezer, с",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("catalog.ttl_artist_s", "catalog", "TTL артиста, с", "Применится после перезапуска Hub", "restart"),
    _field("catalog.ttl_album_s", "catalog", "TTL альбома, с", "Применится после перезапуска Hub", "restart"),
    _field("catalog.ttl_search_s", "catalog", "TTL поиска, с", "Применится после перезапуска Hub", "restart"),
    _field(
        "catalog.musicbrainz_user_agent",
        "catalog",
        "User-Agent MusicBrainz",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("jobs.workers", "jobs", "Число воркеров очереди", "Применится после перезапуска Hub", "restart"),
    _field("jobs.max_attempts", "jobs", "Попыток выполнения задачи"),
    _field("uploads.max_file_mb", "uploads", "Максимальный размер загрузки, МБ"),
    _field("uploads.extensions", "uploads", "Расширения загружаемых файлов"),
    _field("library.trash_days", "library", "Хранить в корзине, дней"),
    _field(
        "library.backup_hour",
        "library",
        "Час резервного копирования (местное время)",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("mixes.size", "mixes", "Треков в миксе дня"),
    _field("mixes.reserve", "mixes", "Резерв микса"),
    _field("mixes.default_hour", "mixes", "Час сборки микса по умолчанию"),
    _field("mixes.seeds", "mixes", "Стартовых треков"),
    _field("mixes.max_per_artist", "mixes", "Максимум треков одного исполнителя"),
    _field("mixes.min_duration_s", "mixes", "Минимальная длительность, с"),
    _field("mixes.max_duration_s", "mixes", "Максимальная длительность, с"),
    _field("mixes.taste_model", "mixes", "Модель вкуса"),
    _field("mixes.taste_shadow", "mixes", "Теневая модель вкуса"),
    _field("mixes.weights", "mixes", "Веса генераторов"),
    _field("analytics.exclude_users", "analytics", "Исключить пользователей из аналитики"),
    _field("uploads.max_files_per_request", "uploads", "Файлов в одном запросе"),
    _field("uploads.max_request_mb", "uploads", "Суммарный размер запроса, МБ"),
    _field("uploads.staging_mb_per_user", "uploads", "Квота staging на пользователя, МБ"),
    _field("uploads.staging_ttl_hours", "uploads", "Срок хранения uploads, ч"),
    _field("uploads.cover_max_mb", "uploads", "Максимальный размер обложки, МБ"),
    _field(
        "security.max_json_body_mb", "security", "Лимит JSON-тела, МБ", "Применится после перезапуска Hub", "restart"
    ),
    _field(
        "security.max_image_pixels",
        "security",
        "Максимум пикселей изображения",
        "Применится после перезапуска Hub",
        "restart",
    ),
    _field("security.healthz_cache_s", "security", "TTL кэша healthz, с"),
    _field("security.login_ip_limit", "security", "Лимит входов с IP"),
    _field("security.login_ip_window_s", "security", "Окно лимита входов с IP, с"),
    _field("security.login_account_limit", "security", "Лимит неудач входа по аккаунту"),
    _field("security.login_account_window_s", "security", "Окно лимита неудач входа, с"),
    _field("security.uploads_limit", "security", "Лимит загрузок на пользователя"),
    _field("security.uploads_window_s", "security", "Окно лимита загрузок, с"),
    _field("security.downloads_limit", "security", "Лимит загрузок в очередь на пользователя"),
    _field("security.downloads_window_s", "security", "Окно лимита загрузок, с"),
    _field("security.listen_limit", "security", "Лимит запросов прослушивания"),
    _field("security.listen_window_s", "security", "Окно лимита прослушивания, с"),
    _field("security.prefetch_limit", "security", "Лимит предзагрузки"),
    _field("security.prefetch_window_s", "security", "Окно лимита предзагрузки, с"),
    _field("security.search_limit", "security", "Лимит поиска"),
    _field("security.search_window_s", "security", "Окно лимита поиска, с"),
    _field("security.healthz_limit", "security", "Лимит /healthz с IP"),
    _field("security.healthz_window_s", "security", "Окно лимита /healthz, с"),
    _field("security.max_download_items", "security", "Максимум треков в загрузке"),
    _field("security.max_download_active", "security", "Максимум активных загрузок пользователя"),
    _field("security.max_expand_items", "security", "Максимум треков раскрытия альбома"),
    _field("assistant.daily_messages", "assistant", "Сообщений ассистенту в день", "Для неадминистраторов"),
    _field("assistant.daily_tokens", "assistant", "Токенов в день"),
    _field("assistant.daily_cost_usd", "assistant", "Бюджет стоимости в день, USD"),
    _field("assistant.max_images", "assistant", "Максимум изображений в сообщении"),
    _field("assistant.max_image_mb", "assistant", "Максимальный размер изображения, МБ"),
    _field("assistant.max_image_pixels", "assistant", "Максимум пикселей изображения ассистента"),
    _field("assistant.max_tiles_per_image", "assistant", "Максимум частей изображения"),
    _field("assistant.max_tiles_total", "assistant", "Максимум частей на запрос"),
    _field("assistant.max_message_chars", "assistant", "Максимум символов сообщения"),
    _field("assistant.max_history_messages", "assistant", "Сообщений истории в модель"),
    _field("assistant.max_chat_messages", "assistant", "Сообщений в запросе чата"),
    _field("assistant.max_stored_messages", "assistant", "Хранимых сообщений чата"),
    _field("assistant.image_retention_hours", "assistant", "Хранение скриншотов, ч"),
    _field("assistant.max_task_storage_mb", "assistant", "Квота хранилища задач, МБ"),
)

FIELD_BY_KEY: dict[str, FieldSpec] = {f.key: f for f in FIELDS}
ALLOWED_KEYS = frozenset(FIELD_BY_KEY)


@dataclass(frozen=True)
class SettingView:
    key: str
    group: str
    section: str
    title: str
    description: str
    value: Any
    default_value: Any
    config_value: Any
    source: Source
    applies: Applies
    updated_at: datetime | None
    updated_by: str | None


@dataclass(frozen=True)
class SettingsSnapshot:
    revision: int
    settings: list[SettingView]
    sections: list[SectionSpec]


@dataclass(frozen=True)
class HistoryView:
    revision: int
    created_at: datetime
    action: Action
    changes: list[dict[str, Any]]
    actor_id: int | None
    actor_username: str
    comment: str | None


_PYDANTIC_RU: dict[str, str] = {
    "missing": "обязательное поле",
    "list_type": "ожидается список",
    "string_type": "ожидается строка",
    "int_type": "ожидается целое число",
    "int_parsing": "ожидается целое число",
    "int_from_float": "ожидается целое число",
    "float_type": "ожидается число",
    "float_parsing": "ожидается число",
    "finite_number": "ожидается конечное число",
    "bool_type": "ожидается логическое значение",
    "bool_parsing": "ожидается логическое значение",
    "dict_type": "ожидается объект",
    "date_type": "ожидается дата",
    "date_parsing": "неверный формат даты",
    "date_from_datetime_parsing": "неверный формат даты",
    "literal_error": "недопустимое значение",
    "greater_than_equal": "значение вне допустимого диапазона",
    "less_than_equal": "значение вне допустимого диапазона",
    "greater_than": "значение вне допустимого диапазона",
    "less_than": "значение вне допустимого диапазона",
}


def _validation_detail(exc: ValidationError, key_hint: str | None = None) -> str:
    for error in exc.errors():
        loc = [str(part) for part in error.get("loc", ())]
        if loc and loc[0] == "__root__":
            loc = loc[1:]
        key = ".".join(loc) if loc else (key_hint or "настройка")
        reason = _PYDANTIC_RU.get(str(error.get("type", "")), "неверное значение")
        return f"Настройка «{key}»: {reason}"
    return f"Настройка «{key_hint or 'настройка'}»: неверное значение"


def _fail(key: str, reason: str) -> None:
    raise SettingsValidationError(f"Настройка «{key}»: {reason}")


def _parts(key: str) -> list[str]:
    return key.split(".")


def _get_path(root: Any, parts: Sequence[str]) -> Any:
    current = root
    for part in parts:
        if isinstance(current, Mapping):
            current = current[part]
        else:
            current = getattr(current, part)
    return current


def _set_path(data: dict[str, Any], parts: Sequence[str], value: Any) -> None:
    current = data
    for part in parts[:-1]:
        nxt = current.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            current[part] = nxt
        current = nxt
    current[parts[-1]] = value


def _config_data(settings: Settings) -> dict[str, Any]:
    path = settings.config_file
    if not path.is_file():
        return {}
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return loaded if isinstance(loaded, dict) else {}


def _has_path(data: Mapping[str, Any], parts: Sequence[str]) -> bool:
    current: Any = data
    for part in parts:
        if not isinstance(current, Mapping) or part not in current:
            return False
        current = current[part]
    return True


def _validate_extra(cfg: AppConfig) -> None:
    for name in ("ru", "default"):
        values = getattr(cfg.sources, name)
        if not values:
            _fail(f"sources.{name}", "список источников не может быть пустым")
    for name in ("ru", "default", "download_fallback", "reuploads"):
        values = getattr(cfg.sources, name)
        for provider in values:
            if provider == "soulseek":
                _fail(f"sources.{name}", "soulseek запрещён в списках источников")
            if provider not in SOURCE_NAMES:
                _fail(f"sources.{name}", f"неизвестный источник «{provider}»")
    for provider in cfg.sources.uploaded_before:
        if provider == "soulseek" or provider not in SOURCE_NAMES:
            _fail("sources.uploaded_before", f"неизвестный источник «{provider}»")
    for value in cfg.sources.uploaded_before.values():
        if not isinstance(value, date):
            _fail("sources.uploaded_before", "неверный формат даты")

    matching = cfg.matching
    for name in ("artist_min_ratio", "auto_threshold", "auto_margin", "confirm_threshold", "title_min_ratio"):
        value = getattr(matching, name)
        if not 0 <= value <= 1:
            _fail(f"matching.{name}", "значение должно быть от 0 до 1")
    if matching.duration_tolerance_s < 0:
        _fail("matching.duration_tolerance_s", "значение не может быть отрицательным")
    if matching.enrich_top_n < 0:
        _fail("matching.enrich_top_n", "значение не может быть отрицательным")
    if matching.confirm_threshold > matching.auto_threshold:
        _fail(
            "matching.confirm_threshold",
            "порог подтверждения не может превышать порог автоматического выбора",
        )

    if cfg.postcheck.silence_warn_s < 0:
        _fail("postcheck.silence_warn_s", "значение не может быть отрицательным")

    if cfg.uploads.max_file_mb < 1:
        _fail("uploads.max_file_mb", "значение должно быть не меньше 1")
    if not cfg.uploads.extensions:
        _fail("uploads.extensions", "список расширений не может быть пустым")
    for ext in cfg.uploads.extensions:
        if ext != ext.lower() or ext not in ALLOWED_EXTENSIONS:
            _fail("uploads.extensions", f"недопустимое расширение «{ext}»")

    if cfg.library.trash_days < 0:
        _fail("library.trash_days", "значение не может быть отрицательным")
    if not 0 <= cfg.library.backup_hour <= 23:
        _fail("library.backup_hour", "час должен быть от 0 до 23")

    if cfg.jobs.workers < 1:
        _fail("jobs.workers", "число воркеров должно быть не меньше 1")
    if cfg.jobs.max_attempts < 1:
        _fail("jobs.max_attempts", "число попыток должно быть не меньше 1")

    mixes = cfg.mixes
    if mixes.size < 1:
        _fail("mixes.size", "размер микса должен быть не меньше 1")
    if mixes.reserve < 0:
        _fail("mixes.reserve", "резерв не может быть отрицательным")
    if not 0 <= mixes.default_hour <= 23:
        _fail("mixes.default_hour", "час должен быть от 0 до 23")
    if mixes.seeds < 1:
        _fail("mixes.seeds", "число стартовых треков должно быть не меньше 1")
    if mixes.max_per_artist < 1:
        _fail("mixes.max_per_artist", "значение должно быть не меньше 1")
    if mixes.min_duration_s < 1:
        _fail("mixes.min_duration_s", "значение должно быть не меньше 1")
    if mixes.max_duration_s < 1:
        _fail("mixes.max_duration_s", "значение должно быть не меньше 1")
    if mixes.min_duration_s > mixes.max_duration_s:
        _fail("mixes.min_duration_s", "минимальная длительность не может превышать максимальную")
    if not mixes.weights:
        _fail("mixes.weights", "словарь весов не может быть пустым")
    for generator, weight in mixes.weights.items():
        if not generator:
            _fail("mixes.weights", "имя генератора не может быть пустым")
        if not math.isfinite(weight) or weight < 0:
            _fail("mixes.weights", f"недопустимый вес для «{generator}»")

    if not cfg.hitmoz.domains:
        _fail("hitmoz.domains", "список доменов не может быть пустым")
    if any(not d.strip() for d in cfg.hitmoz.domains):
        _fail("hitmoz.domains", "домен не может быть пустым")
    if not cfg.hitmoz.accept_language.strip():
        _fail("hitmoz.accept_language", "значение не может быть пустым")
    if cfg.hitmoz.rate_per_sec <= 0:
        _fail("hitmoz.rate_per_sec", "значение должно быть больше 0")
    if cfg.hitmoz.max_parallel_downloads < 1:
        _fail("hitmoz.max_parallel_downloads", "значение должно быть не меньше 1")

    if not cfg.hitmos_fm.domains:
        _fail("hitmos_fm.domains", "список доменов не может быть пустым")
    if any(not d.strip() for d in cfg.hitmos_fm.domains):
        _fail("hitmos_fm.domains", "домен не может быть пустым")
    if cfg.hitmos_fm.rate_per_sec <= 0:
        _fail("hitmos_fm.rate_per_sec", "значение должно быть больше 0")

    if not isinstance(cfg.ytdlp.search_prefix, str) or not cfg.ytdlp.search_prefix.strip():
        _fail("ytdlp.search_prefix", "значение не может быть пустым")

    catalog = cfg.catalog
    if catalog.deezer_rate.requests < 1:
        _fail("catalog.deezer_rate.requests", "значение должно быть не меньше 1")
    if catalog.deezer_rate.per_seconds <= 0:
        _fail("catalog.deezer_rate.per_seconds", "значение должно быть больше 0")
    for name in ("ttl_artist_s", "ttl_album_s", "ttl_search_s"):
        if getattr(catalog, name) < 0:
            _fail(f"catalog.{name}", "значение не может быть отрицательным")
    if not catalog.musicbrainz_user_agent.strip():
        _fail("catalog.musicbrainz_user_agent", "значение не может быть пустым")


def build_effective_config(base: AppConfig, overrides: Mapping[str, Any]) -> AppConfig:
    """Defaults of the models + `base` (`config.yaml`/model) + `overrides`, validated as a complete `AppConfig`."""
    for key in overrides:
        if key not in FIELD_BY_KEY:
            raise SettingsValidationError(f"Настройка недоступна для изменения: {key}")
    data = base.model_dump(mode="json")
    for key, value in overrides.items():
        _set_path(data, _parts(key), value)
    try:
        cfg = AppConfig.model_validate(data)
    except ValidationError as exc:
        raise SettingsValidationError(_validation_detail(exc)) from None
    _validate_extra(cfg)
    return cfg


def _base_config(settings: Settings) -> AppConfig:
    return load_app_config(settings.config_file)


async def _state_revision(s: AsyncSession) -> int:
    revision = (
        await s.execute(select(InstanceSettingsState.revision).where(InstanceSettingsState.id == 1))
    ).scalar_one_or_none()
    return int(revision or 0)


async def _override_rows(s: AsyncSession) -> list[InstanceSettingsOverride]:
    stmt = (
        select(InstanceSettingsOverride)
        .order_by(InstanceSettingsOverride.key)
        .execution_options(populate_existing=True)
    )
    return list((await s.execute(stmt)).scalars())


async def _effective_config_for_session(
    s: AsyncSession, settings: Settings
) -> tuple[AppConfig, list[InstanceSettingsOverride]]:
    rows = await _override_rows(s)
    overrides = {row.key: row.value for row in rows if row.key in FIELD_BY_KEY}
    return build_effective_config(_base_config(settings), overrides), rows


async def get_settings_snapshot(s: AsyncSession, settings: Settings | None = None) -> SettingsSnapshot:
    settings = settings or get_settings()
    revision = await _state_revision(s)
    rows = await _override_rows(s)
    by_key = {row.key: row for row in rows if row.key in FIELD_BY_KEY}
    overrides = {key: row.value for key, row in by_key.items()}
    base = _base_config(settings)
    default_cfg = AppConfig()
    effective = build_effective_config(base, overrides)
    raw = _config_data(settings)
    user_ids = {row.updated_by for row in by_key.values() if row.updated_by is not None}
    usernames: dict[int, str] = {}
    if user_ids:
        usernames = {
            int(uid): username
            for uid, username in (await s.execute(select(User.id, User.username).where(User.id.in_(user_ids)))).all()
        }
    items: list[SettingView] = []
    for field in FIELDS:
        parts = _parts(field.key)
        row = by_key.get(field.key)
        if row is not None:
            source: Source = "override"
        elif _has_path(raw, parts):
            source = "config"
        else:
            source = "default"
        items.append(
            SettingView(
                key=field.key,
                group=field.group,
                section=field.section,
                title=field.title,
                description=field.description,
                value=to_jsonable_python(_get_path(effective, parts)),
                default_value=to_jsonable_python(_get_path(default_cfg, parts)),
                config_value=to_jsonable_python(_get_path(base, parts)),
                source=source,
                applies=field.applies,
                updated_at=row.updated_at if row is not None else None,
                updated_by=usernames.get(row.updated_by) if row is not None and row.updated_by is not None else None,
            )
        )
    return SettingsSnapshot(revision=revision, settings=items, sections=list(SECTIONS))


async def get_history(s: AsyncSession, *, limit: int = 50, before: int | None = None) -> list[HistoryView]:
    stmt = select(InstanceSettingsHistory).order_by(InstanceSettingsHistory.revision.desc()).limit(limit)
    if before is not None:
        stmt = stmt.where(InstanceSettingsHistory.revision < before)
    rows = (await s.execute(stmt)).scalars()
    out: list[HistoryView] = []
    for row in rows:
        changes = [
            {
                "key": item.get("key"),
                "old_value": item.get("old_value"),
                "new_value": item.get("new_value"),
            }
            for item in (row.changes or [])
            if isinstance(item, dict) and item.get("key") in FIELD_BY_KEY
        ]
        action = row.action if row.action in ("set", "reset", "rollback") else "set"
        out.append(
            HistoryView(
                revision=int(row.revision),
                created_at=row.created_at,
                action=action,
                changes=changes,
                actor_id=row.actor_id,
                actor_username=row.actor_username,
                comment=row.comment,
            )
        )
    return out


async def _lock_state(s: AsyncSession) -> InstanceSettingsState:
    state = (
        await s.execute(select(InstanceSettingsState).where(InstanceSettingsState.id == 1).with_for_update())
    ).scalar_one_or_none()
    if state is None:
        await s.execute(
            pg_insert(InstanceSettingsState).values(id=1, revision=0).on_conflict_do_nothing(index_elements=["id"])
        )
        state = (
            await s.execute(select(InstanceSettingsState).where(InstanceSettingsState.id == 1).with_for_update())
        ).scalar_one()
    return state


async def _write_overrides(
    s: AsyncSession,
    *,
    rows: list[InstanceSettingsOverride],
    new_overrides: Mapping[str, Any],
    touched: set[str],
    revision: int,
    actor_id: int,
    now: datetime,
) -> None:
    old_keys = {row.key for row in rows}
    for key in sorted(old_keys - set(new_overrides)):
        if key in touched or key not in FIELD_BY_KEY:
            await s.execute(delete(InstanceSettingsOverride).where(InstanceSettingsOverride.key == key))
    for key in sorted(touched):
        if key not in new_overrides:
            await s.execute(delete(InstanceSettingsOverride).where(InstanceSettingsOverride.key == key))
            continue
        if key not in FIELD_BY_KEY:
            continue
        stmt = pg_insert(InstanceSettingsOverride).values(
            key=key,
            value=to_jsonable_python(new_overrides[key]),
            revision=revision,
            updated_at=now,
            updated_by=actor_id,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=["key"],
            set_={
                "value": stmt.excluded.value,
                "revision": stmt.excluded.revision,
                "updated_at": stmt.excluded.updated_at,
                "updated_by": stmt.excluded.updated_by,
            },
        )
        await s.execute(stmt)


def _clean_comment(comment: str | None) -> str | None:
    if comment is None:
        return None
    value = comment.strip()
    if not value:
        return None
    if len(value) > 500:
        raise SettingsValidationError("Комментарий не может быть длиннее 500 символов")
    return value


async def _apply_effective(cfg: AppConfig, settings: Settings, s: AsyncSession) -> AppConfig:
    """Apply `cfg` with the OIDC DB overlay (local import avoids a circular dependency)."""
    try:
        from app import oidc_providers

        effective = await oidc_providers.merge_into_cfg(s, cfg)
    except Exception:
        log.exception("не удалось применить OIDC-провайдеры; используются настройки из config.yaml")
        effective = cfg
    try:
        settings.cfg = effective
    except Exception:  # pragma: no cover - defensive: the assignment itself never raises
        log.exception("не удалось применить эффективные настройки инстанса")
    return effective


async def refresh_settings_from_db(settings: Settings | None = None, s: AsyncSession | None = None) -> AppConfig:
    """Load overrides and atomically replace `Settings.cfg` (called at startup and after every commit)."""
    settings = settings or get_settings()
    if s is not None:
        cfg, _rows = await _effective_config_for_session(s, settings)
        return await _apply_effective(cfg, settings, s)
    from app.db import session_scope

    async with session_scope() as session:
        cfg, _rows = await _effective_config_for_session(session, settings)
        return await _apply_effective(cfg, settings, session)


async def update_settings(
    s: AsyncSession,
    *,
    expected_revision: int,
    changes: Mapping[str, Any],
    comment: str | None,
    actor: User,
    settings: Settings | None = None,
) -> SettingsSnapshot:
    """Apply a batch of changes atomically: lock, revision check, full validation, write, audit, commit."""
    settings = settings or get_settings()
    if not changes:
        raise SettingsValidationError("Список изменений пуст")
    for key in changes:
        if key not in FIELD_BY_KEY:
            raise SettingsValidationError(f"Настройка недоступна для изменения: {key}")
    cleaned_comment = _clean_comment(comment)

    state = await _lock_state(s)
    if int(state.revision) != expected_revision:
        raise SettingsConflictError(REVISION_CONFLICT)

    rows = await _override_rows(s)
    current = {row.key: row.value for row in rows if row.key in FIELD_BY_KEY}
    base = _base_config(settings)
    before_cfg = build_effective_config(base, current)

    new_overrides = dict(current)
    has_set = False
    for key, value in changes.items():
        if value is None:
            new_overrides.pop(key, None)
        else:
            new_overrides[key] = to_jsonable_python(value)
            has_set = True
    action: Action = "set" if has_set else "reset"
    after_cfg = build_effective_config(base, new_overrides)

    new_revision = int(state.revision) + 1
    now = utcnow()
    history_changes = [
        {
            "key": key,
            "old_value": to_jsonable_python(_get_path(before_cfg, _parts(key))),
            "new_value": to_jsonable_python(_get_path(after_cfg, _parts(key))),
        }
        for key in changes
    ]
    await _write_overrides(
        s,
        rows=rows,
        new_overrides=new_overrides,
        touched=set(changes),
        revision=new_revision,
        actor_id=int(actor.id),
        now=now,
    )
    state.revision = new_revision
    s.add(
        InstanceSettingsHistory(
            revision=new_revision,
            action=action,
            changes=history_changes,
            snapshot=to_jsonable_python(new_overrides),
            actor_id=int(actor.id),
            actor_username=actor.username,
            comment=cleaned_comment,
            created_at=now,
        )
    )
    await s.flush()
    previous_cfg = settings.cfg
    async with apply_lock:
        await _apply_effective(after_cfg, settings, s)
        try:
            await s.commit()
        except BaseException:
            settings.cfg = previous_cfg
            raise
    log.info(
        "instance settings updated: revision=%s actor=%s action=%s keys=%s",
        new_revision,
        actor.username,
        action,
        sorted(changes),
    )
    return await get_settings_snapshot(s, settings)


async def rollback_settings(
    s: AsyncSession,
    *,
    expected_revision: int,
    to_revision: int,
    comment: str | None,
    actor: User,
    settings: Settings | None = None,
) -> SettingsSnapshot:
    """Restore overrides from the history snapshot as a new revision (`action=rollback`)."""
    settings = settings or get_settings()
    cleaned_comment = _clean_comment(comment)

    state = await _lock_state(s)
    if int(state.revision) != expected_revision:
        raise SettingsConflictError(REVISION_CONFLICT)

    target = (
        await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == to_revision))
    ).scalar_one_or_none()
    if target is None:
        raise SettingsNotFoundError(f"Ревизия {to_revision} не найдена")
    if to_revision >= int(state.revision):
        raise SettingsValidationError("Нельзя откатиться к текущей или будущей ревизии")

    rows = await _override_rows(s)
    current = {row.key: row.value for row in rows if row.key in FIELD_BY_KEY}
    snapshot = target.snapshot
    if not isinstance(snapshot, dict):
        raise SettingsValidationError("Снимок ревизии повреждён")
    new_overrides = {str(key): value for key, value in snapshot.items()}
    base = _base_config(settings)
    before_cfg = build_effective_config(base, current)
    after_cfg = build_effective_config(base, new_overrides)

    new_revision = int(state.revision) + 1
    now = utcnow()
    changed_keys = sorted(
        key for key in set(current) | set(new_overrides) if current.get(key) != new_overrides.get(key)
    )
    history_changes = [
        {
            "key": key,
            "old_value": to_jsonable_python(_get_path(before_cfg, _parts(key))),
            "new_value": to_jsonable_python(_get_path(after_cfg, _parts(key))),
        }
        for key in changed_keys
        if key in FIELD_BY_KEY
    ]
    await _write_overrides(
        s,
        rows=rows,
        new_overrides=new_overrides,
        touched=set(changed_keys),
        revision=new_revision,
        actor_id=int(actor.id),
        now=now,
    )
    state.revision = new_revision
    s.add(
        InstanceSettingsHistory(
            revision=new_revision,
            action="rollback",
            changes=history_changes,
            snapshot=to_jsonable_python(new_overrides),
            actor_id=int(actor.id),
            actor_username=actor.username,
            comment=cleaned_comment,
            created_at=now,
        )
    )
    await s.flush()
    previous_cfg = settings.cfg
    async with apply_lock:
        await _apply_effective(after_cfg, settings, s)
        try:
            await s.commit()
        except BaseException:
            settings.cfg = previous_cfg
            raise
    log.info(
        "instance settings rolled back: revision=%s to=%s actor=%s keys=%s",
        new_revision,
        to_revision,
        actor.username,
        changed_keys,
    )
    return await get_settings_snapshot(s, settings)
