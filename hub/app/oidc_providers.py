"""Admin-managed OIDC providers: validation, encrypted secrets, Postgres overrides, audit and runtime merge.

Effective providers = same-name override rows in Postgres > `oidc.providers` from `config.yaml` > built-in Google
(`GOOGLE_CLIENT_ID`). A secret is write-only: only its Fernet ciphertext (`client_secret_enc`, `HUB_SECRET_KEY`)
is stored; plaintext never reaches the database, audit snapshots, API responses or logs.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import OidcCfg, OidcProviderCfg, Settings, get_settings
from app.models import OidcProvider, OidcProviderHistory, OidcProviderState, User, utcnow
from app.security import encrypt

log = logging.getLogger(__name__)

Source = Literal["config", "override"]
Action = Literal["create", "update", "delete"]
SecretAction = Literal["set", "cleared", "kept"]

NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
RESERVED_NAMES = frozenset({"google"})
DEFAULT_SCOPES = ["openid", "email", "profile"]
REVISION_CONFLICT = "Настройки OIDC уже изменены другим администратором, обновите страницу"


class OidcProviderError(Exception):
    """A domain error with the HTTP status and Russian message the API returns."""

    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class OidcValidationError(OidcProviderError):
    status_code = 422


class OidcConflictError(OidcProviderError):
    status_code = 409


class OidcNotFoundError(OidcProviderError):
    status_code = 404


@dataclass(frozen=True)
class ProviderView:
    name: str
    title: str
    issuer: str
    client_id: str
    scopes: list[str]
    enabled: bool
    discovery_url: str
    has_secret: bool
    source: Source
    valid: bool
    error: str | None
    updated_at: datetime | None
    updated_by: str | None


@dataclass(frozen=True)
class ProvidersSnapshot:
    revision: int
    providers: list[ProviderView]


@dataclass(frozen=True)
class ProviderHistoryView:
    revision: int
    created_at: datetime
    action: Action
    provider_name: str
    changes: dict[str, Any]
    secret_action: SecretAction
    actor_id: int | None
    actor_username: str
    comment: str | None


def _fail(field: str, reason: str) -> None:
    raise OidcValidationError(f"Поле «{field}»: {reason}")


def validate_name(name: Any) -> str:
    if not isinstance(name, str) or not name:
        _fail("name", "обязательное поле")
    if name in RESERVED_NAMES:
        _fail("name", "имя зарезервировано")
    if not NAME_PATTERN.fullmatch(name):
        _fail("name", "допустимы строчные латинские буквы, цифры, «_» и «-», до 32 символов")
    return name


def _allowed_oidc_hosts() -> set[str]:
    settings = get_settings()
    out = {item.strip().lower() for item in (settings.oidc_allowed_hosts or "").split(",") if item.strip()}
    if settings.google_client_id:
        out.update({"accounts.google.com", "www.googleapis.com"})
    return out


def _validate_url(value: Any, field: str, *, required: bool) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        _fail(field, "ожидается строка")
    text = value.strip()
    if not text:
        if required:
            _fail(field, "обязательное поле")
        return ""
    if len(text) > 512:
        _fail(field, "не длиннее 512 символов")
    if any(ch.isspace() for ch in text):
        _fail(field, "не должен содержать пробелы")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        _fail(field, "ожидается абсолютный http(s) URL")
    if parts.username is not None or parts.password is not None:
        _fail(field, "не должен содержать учётные данные")
    settings = get_settings()
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        _fail(field, "ожидается абсолютный http(s) URL")
    allowed = _allowed_oidc_hosts()
    loopback = host in {"localhost", "127.0.0.1", "::1"}
    if parts.scheme != "https":
        if not (settings.environment == "development" and settings.oidc_allow_http and loopback):
            _fail(field, "требуется HTTPS (HTTP допустим только в dev для loopback)")
    if host not in allowed:
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            ip = None
        if loopback or (ip is not None and not ip.is_global) or host.endswith(".local"):
            _fail(field, "адрес должен быть публичным (private/loopback/metadata запрещены)")
    port: int | None = None
    try:
        port = parts.port
    except ValueError:
        _fail(field, "недопустимый порт")
    if port not in (None, 80, 443):
        _fail(field, "недопустимый порт")
    return text.rstrip("/") if field == "issuer" else text


def _effective_discovery(issuer: str, discovery_url: str) -> str:
    if discovery_url:
        return discovery_url.rstrip("/")
    return f"{issuer.rstrip('/')}/.well-known/openid-configuration"


def validate_issuer(value: Any) -> str:
    return _validate_url(value, "issuer", required=True)


def validate_discovery_url(value: Any) -> str:
    return _validate_url(value, "discovery_url", required=False)


def validate_client_id(value: Any) -> str:
    if not isinstance(value, str):
        _fail("client_id", "ожидается строка")
    text = value.strip()
    if not text:
        _fail("client_id", "обязательное поле")
    if len(text) > 512:
        _fail("client_id", "не длиннее 512 символов")
    return text


def validate_title(value: Any) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        _fail("title", "ожидается строка")
    text = value.strip()
    if len(text) > 128:
        _fail("title", "не длиннее 128 символов")
    return text


def validate_scopes(value: Any) -> list[str]:
    if value is None:
        return list(DEFAULT_SCOPES)
    if not isinstance(value, list):
        _fail("scopes", "ожидается список")
    if not value:
        _fail("scopes", "список не может быть пустым")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            _fail("scopes", "каждый scope — непустая строка")
        if any(ch.isspace() for ch in item):
            _fail("scopes", "scope не может содержать пробелы")
        if len(item) > 128:
            _fail("scopes", "scope не длиннее 128 символов")
        out.append(item)
    if "openid" not in out:
        _fail("scopes", "обязателен scope openid")
    return out


def validate_secret(value: Any, clear_secret: bool) -> str | None:
    if value is not None and not isinstance(value, str):
        _fail("client_secret", "ожидается строка")
    if value is not None and len(value) > 4096:
        _fail("client_secret", "не длиннее 4096 символов")
    text = value.strip() if isinstance(value, str) else ""
    if clear_secret and text:
        _fail("clear_secret", "нельзя одновременно задать новый секрет и очистить его")
    if clear_secret:
        return None
    return text or None


def validate_comment(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        _fail("comment", "ожидается строка")
    text = value.strip()
    if not text:
        return None
    if len(text) > 500:
        raise OidcValidationError("Комментарий не может быть длиннее 500 символов")
    return text


@dataclass(frozen=True)
class ValidatedFields:
    title: str
    issuer: str
    client_id: str
    scopes: list[str]
    enabled: bool
    discovery_url: str


def validate_fields(
    *,
    title: Any,
    issuer: Any,
    client_id: Any,
    scopes: Any,
    enabled: Any,
    discovery_url: Any,
) -> ValidatedFields:
    return ValidatedFields(
        title=validate_title(title),
        issuer=validate_issuer(issuer),
        client_id=validate_client_id(client_id),
        scopes=validate_scopes(scopes),
        enabled=bool(enabled),
        discovery_url=validate_discovery_url(discovery_url),
    )


def _base_config(settings: Settings) -> Any:
    from app import instance_settings

    return instance_settings._base_config(settings)


async def _state_revision(s: AsyncSession) -> int:
    revision = (
        await s.execute(select(OidcProviderState.revision).where(OidcProviderState.id == 1))
    ).scalar_one_or_none()
    return int(revision or 0)


async def _lock_state(s: AsyncSession) -> OidcProviderState:
    state = (
        await s.execute(select(OidcProviderState).where(OidcProviderState.id == 1).with_for_update())
    ).scalar_one_or_none()
    if state is None:
        await s.execute(
            pg_insert(OidcProviderState).values(id=1, revision=0).on_conflict_do_nothing(index_elements=["id"])
        )
        state = (
            await s.execute(select(OidcProviderState).where(OidcProviderState.id == 1).with_for_update())
        ).scalar_one()
    return state


def _safe_scopes(value: Any) -> list[str]:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    return []


def _stored_fields_from_row(row: OidcProvider) -> tuple[bool, str | None, dict[str, Any]]:
    """Validate non-secret fields of a stored row; never decrypts or touches a secret."""

    try:
        name = validate_name(row.name)
        fields = validate_fields(
            title=row.title,
            issuer=row.issuer,
            client_id=row.client_id,
            scopes=row.scopes,
            enabled=row.enabled,
            discovery_url=row.discovery_url,
        )
    except OidcProviderError as exc:
        return (
            False,
            exc.detail,
            {
                "name": row.name,
                "title": row.title if isinstance(row.title, str) else "",
                "issuer": row.issuer if isinstance(row.issuer, str) else "",
                "client_id": row.client_id if isinstance(row.client_id, str) else "",
                "scopes": _safe_scopes(row.scopes),
                "enabled": bool(row.enabled),
                "discovery_url": row.discovery_url if isinstance(row.discovery_url, str) else "",
            },
        )
    return (
        True,
        None,
        {
            "name": name,
            "title": fields.title,
            "issuer": fields.issuer,
            "client_id": fields.client_id,
            "scopes": fields.scopes,
            "enabled": fields.enabled,
            "discovery_url": fields.discovery_url,
        },
    )


def _stored_fields_from_cfg(name: str, cfg: OidcProviderCfg) -> tuple[bool, str | None, dict[str, Any]]:
    try:
        valid_name = validate_name(name)
        fields = validate_fields(
            title=cfg.title,
            issuer=cfg.issuer,
            client_id=cfg.client_id,
            scopes=cfg.scopes,
            enabled=cfg.enabled,
            discovery_url=cfg.discovery_url,
        )
    except OidcProviderError as exc:
        return (
            False,
            exc.detail,
            {
                "name": name,
                "title": cfg.title if isinstance(cfg.title, str) else "",
                "issuer": cfg.issuer if isinstance(cfg.issuer, str) else "",
                "client_id": cfg.client_id if isinstance(cfg.client_id, str) else "",
                "scopes": _safe_scopes(cfg.scopes),
                "enabled": bool(cfg.enabled),
                "discovery_url": cfg.discovery_url if isinstance(cfg.discovery_url, str) else "",
            },
        )
    return (
        True,
        None,
        {
            "name": valid_name,
            "title": fields.title,
            "issuer": fields.issuer,
            "client_id": fields.client_id,
            "scopes": fields.scopes,
            "enabled": fields.enabled,
            "discovery_url": fields.discovery_url,
        },
    )


async def get_providers_snapshot(s: AsyncSession, settings: Settings | None = None) -> ProvidersSnapshot:
    settings = settings or get_settings()
    revision = await _state_revision(s)
    base = _base_config(settings)
    rows = list((await s.execute(select(OidcProvider).order_by(OidcProvider.name))).scalars())
    row_by_name = {row.name: row for row in rows}
    usernames: dict[int, str] = {}
    user_ids = {row.updated_by for row in rows if row.updated_by is not None}
    if user_ids:
        usernames = {
            int(uid): username
            for uid, username in (await s.execute(select(User.id, User.username).where(User.id.in_(user_ids)))).all()
        }
    out: list[ProviderView] = []
    for name in sorted(set(base.oidc.providers) | set(row_by_name)):
        row = row_by_name.get(name)
        if row is not None:
            valid, error, data = _stored_fields_from_row(row)
            out.append(
                ProviderView(
                    name=name,
                    title=str(data["title"]),
                    issuer=str(data["issuer"]),
                    client_id=str(data["client_id"]),
                    scopes=list(data["scopes"]),
                    enabled=bool(data["enabled"]),
                    discovery_url=str(data["discovery_url"]),
                    has_secret=bool(row.client_secret_enc),
                    source="override",
                    valid=valid,
                    error=error,
                    updated_at=row.updated_at,
                    updated_by=usernames.get(int(row.updated_by)) if row.updated_by is not None else None,
                )
            )
        else:
            cfg = base.oidc.providers[name]
            valid, error, data = _stored_fields_from_cfg(name, cfg)
            out.append(
                ProviderView(
                    name=name,
                    title=str(data["title"]),
                    issuer=str(data["issuer"]),
                    client_id=str(data["client_id"]),
                    scopes=list(data["scopes"]),
                    enabled=bool(data["enabled"]),
                    discovery_url=str(data["discovery_url"]),
                    has_secret=bool(cfg.client_secret_enc or cfg.client_secret),
                    source="config",
                    valid=valid,
                    error=error,
                    updated_at=None,
                    updated_by=None,
                )
            )
    return ProvidersSnapshot(revision=revision, providers=out)


async def merge_into_cfg(s: AsyncSession, cfg: Any) -> Any:
    """Overlay DB provider rows over `cfg.oidc.providers`; invalid rows are skipped with a warning."""

    rows = list((await s.execute(select(OidcProvider).order_by(OidcProvider.name))).scalars())
    providers: dict[str, OidcProviderCfg] = dict(cfg.oidc.providers)
    for row in rows:
        valid, error, data = _stored_fields_from_row(row)
        if not valid:
            providers.pop(row.name, None)
            log.warning("OIDC provider %s is skipped: %s", row.name, error)
            continue
        providers[row.name] = OidcProviderCfg(
            issuer=str(data["issuer"]),
            client_id=str(data["client_id"]),
            client_secret="",
            client_secret_enc=row.client_secret_enc or "",
            scopes=list(data["scopes"]),
            enabled=bool(data["enabled"]),
            discovery_url=str(data["discovery_url"]),
            title=str(data["title"]),
        )
    try:
        return cfg.model_copy(update={"oidc": OidcCfg(providers=providers)})
    except Exception:
        log.exception("не удалось собрать OIDC-конфигурацию из БД; используется config.yaml")
        return cfg


def reset_oidc_caches() -> None:
    from app import oidc

    oidc._docs.clear()
    oidc._keys.clear()


async def refresh_oidc_providers_from_db(s: AsyncSession | None = None, settings: Settings | None = None) -> Any:
    """Recompute effective OIDC providers from `config.yaml` + DB and replace `Settings.cfg` atomically."""

    settings = settings or get_settings()
    from app import instance_settings

    if s is not None:
        cfg, _rows = await instance_settings._effective_config_for_session(s, settings)
        merged = await merge_into_cfg(s, cfg)
        try:
            settings.cfg = merged
        except Exception:
            log.exception("не удалось применить OIDC-провайдеры")
        return merged
    from app.db import session_scope

    async with session_scope() as session:
        cfg, _rows = await instance_settings._effective_config_for_session(session, settings)
        merged = await merge_into_cfg(session, cfg)
        try:
            settings.cfg = merged
        except Exception:
            log.exception("не удалось применить OIDC-провайдеры")
        return merged


def _row_snapshot(name: str, fields: dict[str, Any], has_secret: bool) -> dict[str, Any]:
    return {
        "name": name,
        "title": str(fields.get("title", "")),
        "issuer": str(fields.get("issuer", "")),
        "client_id": str(fields.get("client_id", "")),
        "scopes": list(fields.get("scopes", [])),
        "enabled": bool(fields.get("enabled", True)),
        "discovery_url": str(fields.get("discovery_url", "")),
        "has_secret": bool(has_secret),
    }


def _safe_row_fields(row: OidcProvider) -> dict[str, Any]:
    return {
        "name": row.name,
        "title": row.title if isinstance(row.title, str) else "",
        "issuer": row.issuer if isinstance(row.issuer, str) else "",
        "client_id": row.client_id if isinstance(row.client_id, str) else "",
        "scopes": _safe_scopes(row.scopes),
        "enabled": bool(row.enabled),
        "discovery_url": row.discovery_url if isinstance(row.discovery_url, str) else "",
    }


async def upsert_provider(
    s: AsyncSession,
    *,
    name: str,
    expected_revision: int,
    title: Any,
    issuer: Any,
    client_id: Any,
    scopes: Any,
    enabled: Any,
    discovery_url: Any,
    client_secret: Any,
    clear_secret: bool,
    comment: Any,
    actor: User,
    settings: Settings | None = None,
) -> ProvidersSnapshot:
    """Create or update a provider override atomically; secret stays write-only and encrypted."""

    settings = settings or get_settings()
    cleaned_name = validate_name(name)
    cleaned_comment = validate_comment(comment)
    fields = validate_fields(
        title=title,
        issuer=issuer,
        client_id=client_id,
        scopes=scopes,
        enabled=enabled,
        discovery_url=discovery_url,
    )
    new_secret = validate_secret(client_secret, bool(clear_secret))

    state = await _lock_state(s)
    if int(state.revision) != expected_revision:
        raise OidcConflictError(REVISION_CONFLICT)
    existing = await s.get(OidcProvider, cleaned_name, with_for_update=True)
    base = _base_config(settings)
    base_cfg = base.oidc.providers.get(cleaned_name)
    base_issuer = base_cfg.issuer.rstrip("/") if base_cfg is not None else ""
    base_discovery = _effective_discovery(base_issuer, base_cfg.discovery_url) if base_cfg is not None else ""
    base_identity_changed = base_cfg is not None and (
        fields.issuer != base_issuer
        or fields.client_id != base_cfg.client_id
        or _effective_discovery(fields.issuer, fields.discovery_url) != base_discovery
    )
    identity_changed = False
    if existing is not None:
        identity_changed = (
            fields.issuer != existing.issuer.rstrip("/")
            or fields.client_id != existing.client_id
            or _effective_discovery(fields.issuer, fields.discovery_url)
            != _effective_discovery(existing.issuer.rstrip("/"), existing.discovery_url)
        )
        if identity_changed and new_secret is None and not clear_secret:
            raise OidcValidationError(
                "При смене issuer, client_id или discovery_url укажите новый client_secret или clear_secret"
            )
    if new_secret is not None:
        secret_enc: str | None = encrypt(new_secret)
        secret_action: SecretAction = "set"
    elif clear_secret:
        secret_enc = None
        secret_action = "cleared"
    else:
        if existing is not None:
            secret_enc = existing.client_secret_enc
            secret_action = "kept"
        else:
            if base_cfg is not None and not base_identity_changed:
                if base_cfg.client_secret_enc:
                    secret_enc = base_cfg.client_secret_enc
                elif base_cfg.client_secret:
                    secret_enc = encrypt(base_cfg.client_secret)
                else:
                    secret_enc = None
                secret_action = "kept"
            else:
                secret_enc = None
                secret_action = "cleared" if base_cfg is not None else "kept"

    new_fields = {
        "title": fields.title,
        "issuer": fields.issuer,
        "client_id": fields.client_id,
        "scopes": fields.scopes,
        "enabled": fields.enabled,
        "discovery_url": fields.discovery_url,
    }
    action: Action = "create" if existing is None else "update"
    old_fields = _safe_row_fields(existing) if existing is not None else {}
    field_changes: dict[str, Any] = {}
    if action == "create":
        for key, value in new_fields.items():
            field_changes[key] = {"old": None, "new": value}
    else:
        for key, value in new_fields.items():
            old = old_fields.get(key)
            if old != value:
                field_changes[key] = {"old": old, "new": value}

    new_revision = int(state.revision) + 1
    now = utcnow()
    if existing is None:
        s.add(
            OidcProvider(
                name=cleaned_name,
                title=fields.title,
                issuer=fields.issuer,
                client_id=fields.client_id,
                client_secret_enc=secret_enc,
                scopes=fields.scopes,
                enabled=fields.enabled,
                discovery_url=fields.discovery_url,
                revision=new_revision,
                updated_at=now,
                updated_by=int(actor.id),
            )
        )
    else:
        existing.title = fields.title
        existing.issuer = fields.issuer
        existing.client_id = fields.client_id
        existing.client_secret_enc = secret_enc
        existing.scopes = fields.scopes
        existing.enabled = fields.enabled
        existing.discovery_url = fields.discovery_url
        existing.revision = new_revision
        existing.updated_at = now
        existing.updated_by = int(actor.id)
    state.revision = new_revision
    history_changes: dict[str, Any] = dict(field_changes)
    history_changes["secret_action"] = secret_action
    s.add(
        OidcProviderHistory(
            revision=new_revision,
            provider_name=cleaned_name,
            action=action,
            changes=history_changes,
            snapshot=_row_snapshot(cleaned_name, new_fields, secret_enc is not None),
            actor_id=int(actor.id),
            actor_username=actor.username,
            comment=cleaned_comment,
            created_at=now,
        )
    )
    await s.flush()
    from app import instance_settings

    previous_cfg = settings.cfg
    async with instance_settings.apply_lock:
        await refresh_oidc_providers_from_db(s, settings)
        try:
            await s.commit()
        except BaseException:
            settings.cfg = previous_cfg
            raise
        reset_oidc_caches()
    log.info(
        "oidc provider %s %s: revision=%s actor=%s fields=%s secret_changed=%s",
        cleaned_name,
        action,
        new_revision,
        actor.username,
        sorted(field_changes),
        secret_action != "kept",
    )
    return await get_providers_snapshot(s, settings)


async def delete_provider(
    s: AsyncSession,
    *,
    name: str,
    expected_revision: int,
    comment: Any,
    actor: User,
    settings: Settings | None = None,
) -> ProvidersSnapshot:
    settings = settings or get_settings()
    cleaned_name = validate_name(name)
    cleaned_comment = validate_comment(comment)

    state = await _lock_state(s)
    if int(state.revision) != expected_revision:
        raise OidcConflictError(REVISION_CONFLICT)
    existing = await s.get(OidcProvider, cleaned_name, with_for_update=True)
    if existing is None:
        raise OidcNotFoundError("Провайдер не настроен через админку")

    old_fields = _safe_row_fields(existing)
    had_secret = bool(existing.client_secret_enc)
    new_revision = int(state.revision) + 1
    now = utcnow()
    field_changes = {key: {"old": value, "new": None} for key, value in old_fields.items() if key != "name"}
    history_changes: dict[str, Any] = dict(field_changes)
    history_changes["secret_action"] = "cleared" if had_secret else "kept"
    await s.execute(delete(OidcProvider).where(OidcProvider.name == cleaned_name))
    state.revision = new_revision
    s.add(
        OidcProviderHistory(
            revision=new_revision,
            provider_name=cleaned_name,
            action="delete",
            changes=history_changes,
            snapshot=_row_snapshot(cleaned_name, old_fields, had_secret),
            actor_id=int(actor.id),
            actor_username=actor.username,
            comment=cleaned_comment,
            created_at=now,
        )
    )
    await s.flush()
    from app import instance_settings

    previous_cfg = settings.cfg
    async with instance_settings.apply_lock:
        await refresh_oidc_providers_from_db(s, settings)
        try:
            await s.commit()
        except BaseException:
            settings.cfg = previous_cfg
            raise
        reset_oidc_caches()
    log.info(
        "oidc provider %s deleted: revision=%s actor=%s",
        cleaned_name,
        new_revision,
        actor.username,
    )
    return await get_providers_snapshot(s, settings)


async def get_history(s: AsyncSession, *, limit: int = 50, before: int | None = None) -> list[ProviderHistoryView]:
    stmt = select(OidcProviderHistory).order_by(OidcProviderHistory.revision.desc()).limit(limit)
    if before is not None:
        stmt = stmt.where(OidcProviderHistory.revision < before)
    rows = (await s.execute(stmt)).scalars()
    out: list[ProviderHistoryView] = []
    for row in rows:
        raw_changes = row.changes if isinstance(row.changes, dict) else {}
        raw_secret = raw_changes.get("secret_action")
        secret_action: SecretAction = raw_secret if raw_secret in ("set", "cleared", "kept") else "kept"
        changes = {key: value for key, value in raw_changes.items() if key != "secret_action"}
        action: Action = row.action if row.action in ("create", "update", "delete") else "update"
        out.append(
            ProviderHistoryView(
                revision=int(row.revision),
                created_at=row.created_at,
                action=action,
                provider_name=row.provider_name,
                changes=changes,
                secret_action=secret_action,
                actor_id=row.actor_id,
                actor_username=row.actor_username,
                comment=row.comment,
            )
        )
    return out
