"""Instance settings admin API: auth, allowlist, validation, persistence, audit, concurrency, rollback."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from tests.support import app_client

OIDC_SECRET = "SUPER_SECRET_OIDC"
SMTP_SECRET = "SUPER_SECRET_SMTP"
LLM_SECRET = "SUPER_SECRET_LLM"

CONFIG_YAML = f"""
sources:
  default: [hitmoz, bilibili]
  ru: [hitmoz, hitmos_fm, bilibili]
matching:
  auto_threshold: 0.8
oidc:
  providers:
    fake:
      issuer: https://idp.test
      client_id: cid
      client_secret: {OIDC_SECRET}
"""

# Explicit list from design.md: no automatic expansion, no `oidc.*`, no `Settings` fields.
EXPECTED_KEYS = {
    "sources.ru",
    "sources.default",
    "sources.download_fallback",
    "sources.reuploads",
    "sources.uploaded_before",
    "hitmoz.domains",
    "hitmoz.accept_language",
    "hitmoz.rate_per_sec",
    "hitmoz.max_parallel_downloads",
    "hitmos_fm.domains",
    "hitmos_fm.rate_per_sec",
    "ytdlp.prefer_original_codec",
    "ytdlp.search_prefix",
    "ytdlp.max_parallel",
    "ytdlp.sleep_requests_s",
    "ytdlp.sleep_downloads_s",
    "ytdlp.refusal_cooldown_s",
    "matching.artist_min_ratio",
    "matching.duration_tolerance_s",
    "matching.auto_threshold",
    "matching.auto_margin",
    "matching.confirm_threshold",
    "matching.title_min_ratio",
    "matching.enrich_top_n",
    "matching.original_before",
    "matching.reject_words",
    "postcheck.silence_warn_s",
    "catalog.deezer_rate.requests",
    "catalog.deezer_rate.per_seconds",
    "catalog.ttl_artist_s",
    "catalog.ttl_album_s",
    "catalog.ttl_search_s",
    "catalog.musicbrainz_user_agent",
    "jobs.workers",
    "jobs.max_attempts",
    "uploads.max_file_mb",
    "uploads.extensions",
    "library.trash_days",
    "library.backup_hour",
    "mixes.size",
    "mixes.reserve",
    "mixes.default_hour",
    "mixes.seeds",
    "mixes.max_per_artist",
    "mixes.min_duration_s",
    "mixes.max_duration_s",
    "mixes.taste_model",
    "mixes.taste_shadow",
    "mixes.weights",
    "analytics.exclude_users",
    "soulseek.format",
    "soulseek.min_mp3_bitrate_kbps",
    "soulseek.min_flac_bit_depth",
    "soulseek.min_flac_sample_rate_hz",
    "soulseek.max_file_mb",
    "soulseek.search_timeout_s",
    "soulseek.transfer_timeout_s",
    "soulseek.parallel_transfers",
    "uploads.max_files_per_request",
    "uploads.max_request_mb",
    "uploads.staging_mb_per_user",
    "uploads.staging_ttl_hours",
    "uploads.cover_max_mb",
    "security.max_json_body_mb",
    "security.max_image_pixels",
    "security.healthz_cache_s",
    "security.login_ip_limit",
    "security.login_ip_window_s",
    "security.login_account_limit",
    "security.login_account_window_s",
    "security.uploads_limit",
    "security.uploads_window_s",
    "security.downloads_limit",
    "security.downloads_window_s",
    "security.listen_limit",
    "security.listen_window_s",
    "security.prefetch_limit",
    "security.prefetch_window_s",
    "security.search_limit",
    "security.search_window_s",
    "security.healthz_limit",
    "security.healthz_window_s",
    "security.max_download_items",
    "security.max_download_active",
    "security.max_expand_items",
    "assistant.daily_messages",
    "assistant.daily_tokens",
    "assistant.daily_cost_usd",
    "assistant.max_images",
    "assistant.max_image_mb",
    "assistant.max_image_pixels",
    "assistant.max_tiles_per_image",
    "assistant.max_tiles_total",
    "assistant.max_message_chars",
    "assistant.max_history_messages",
    "assistant.max_chat_messages",
    "assistant.max_stored_messages",
    "assistant.image_retention_hours",
    "assistant.max_task_storage_mb",
}


def by_key(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {item["key"]: item for item in payload["settings"]}


@pytest.fixture
async def env(hub_env, monkeypatch, tmp_path) -> AsyncIterator[dict[str, Any]]:
    config = tmp_path / "config.yaml"
    config.write_text(CONFIG_YAML, encoding="utf-8")
    monkeypatch.setenv("CONFIG_FILE", str(config))
    monkeypatch.setenv("SMTP_PASSWORD", SMTP_SECRET)
    monkeypatch.setenv("LLM_API_KEY", LLM_SECRET)

    from app import config as app_config
    from app.main import create_app

    app_config.get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)

        def client() -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=transport, base_url="http://hub.test")

        async with app_client(app) as admin:
            yield {"admin": admin, "client": client, "app": app, "config": config}


async def _regular(env: dict[str, Any], username: str = "anna", password: str = "SecretPass-2027!") -> tuple[str, str]:
    inv = (await env["admin"].post("/api/admin/invites", json={"note": username})).json()
    async with env["client"]() as c:
        r = await c.post("/api/auth/register", json={"code": inv["code"], "username": username, "password": password})
        assert r.status_code == 200, r.text
    return username, password


async def _create_admin(username: str = "boss", password: str = "BossPass-2027!1") -> None:
    from app.db import session_scope
    from app.models import User
    from app.passwords import hash_password

    async with session_scope() as s:
        s.add(User(username=username, password_hash=hash_password(password), is_admin=True))


def test_allowlist_is_explicit_and_excludes_secrets():
    from app import instance_settings
    from app.config import AppConfig

    assert set(instance_settings.ALLOWED_KEYS) == EXPECTED_KEYS
    for key in instance_settings.ALLOWED_KEYS:
        assert not key.startswith("oidc.")
        root = key.split(".")[0]
        assert root in AppConfig.model_fields
    for forbidden in (
        "oidc.providers",
        "database_url",
        "smtp_password",
        "jwt_signing_key",
        "hub_secret_key",
        "google_client_secret",
        "slskd_api_key",
        "timezone",
        "storage_backend",
        "media_blob_token",
    ):
        assert forbidden not in instance_settings.ALLOWED_KEYS


async def test_auth_requires_session_and_admin_and_password_change(env):
    from app.db import session_scope
    from app.models import User

    async with env["client"]() as anon:
        for method, path in (
            ("GET", "/api/admin/settings"),
            ("PUT", "/api/admin/settings"),
            ("GET", "/api/admin/settings/history"),
            ("POST", "/api/admin/settings/rollback"),
        ):
            r = await anon.request(method, path, json={"revision": 0, "changes": {}, "to_revision": 0})
            assert r.status_code == 401, (method, path, r.text)
            assert isinstance(r.json()["detail"], str)

    username, password = await _regular(env)
    async with env["client"]() as user:
        await user.post("/api/auth/login", json={"username": username, "password": password})
        r = await user.get("/api/admin/settings")
        assert r.status_code == 403 and "администратор" in r.json()["detail"]
        r = await user.put("/api/admin/settings", json={"revision": 0, "changes": {"jobs.workers": 2}})
        assert r.status_code == 403

    async with session_scope() as s:
        admin = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
        admin.must_change_password = True
    try:
        assert (await env["admin"].get("/api/admin/settings")).status_code == 403
        assert (
            await env["admin"].put("/api/admin/settings", json={"revision": 0, "changes": {"jobs.workers": 2}})
        ).status_code == 403
    finally:
        async with session_scope() as s:
            admin = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
            admin.must_change_password = False


async def test_get_returns_allowlist_with_sources_and_metadata(env):
    r = await env["admin"].get("/api/admin/settings")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["revision"] == 0
    items = by_key(body)
    assert set(items) == EXPECTED_KEYS

    threshold = items["matching.auto_threshold"]
    assert threshold["value"] == 0.8
    assert threshold["config_value"] == 0.8
    assert threshold["default_value"] == 0.9
    assert threshold["source"] == "config"
    assert threshold["applies"] == "runtime"
    assert threshold["updated_at"] is None and threshold["updated_by"] is None
    for field in ("key", "group", "title", "value", "default_value", "config_value", "source", "applies"):
        assert field in threshold

    assert items["jobs.workers"]["applies"] == "restart"
    assert items["hitmoz.domains"]["applies"] == "restart"
    assert items["library.backup_hour"]["applies"] == "restart"
    assert items["catalog.deezer_rate.requests"]["applies"] == "restart"
    assert items["library.trash_days"]["applies"] == "runtime"
    assert items["mixes.size"]["applies"] == "runtime"
    assert items["uploads.max_file_mb"]["source"] == "default"

    assert body["sections"] == [
        {"id": "sources", "title": "Источники"},
        {"id": "catalog", "title": "Каталог"},
        {"id": "matching", "title": "Поиск и сопоставление"},
        {"id": "downloads", "title": "Загрузки"},
        {"id": "library", "title": "Библиотека"},
        {"id": "mixes", "title": "Миксы и рекомендации"},
        {"id": "analytics", "title": "Аналитика"},
        {"id": "jobs", "title": "Задачи"},
        {"id": "security", "title": "Безопасность и лимиты"},
        {"id": "assistant", "title": "Ассистент"},
    ]
    section_ids = {section["id"] for section in body["sections"]}
    assert len(section_ids) == len(body["sections"])
    for item in body["settings"]:
        assert item["section"] in section_ids
        assert item["group"]
    assert items["sources.ru"]["section"] == "sources"
    assert items["sources.ru"]["value"] == ["hitmoz", "hitmos_fm", "bilibili"]
    assert items["sources.ru"]["source"] == "config"
    assert items["sources.default"]["value"] == ["hitmoz", "bilibili"]
    assert items["hitmoz.domains"]["section"] == "sources"
    assert items["soulseek.format"]["section"] == "sources"
    assert items["ytdlp.search_prefix"]["section"] == "sources"
    assert items["catalog.ttl_search_s"]["section"] == "catalog"
    assert items["matching.auto_threshold"]["section"] == "matching"
    assert items["uploads.max_file_mb"]["section"] == "downloads"
    assert items["postcheck.silence_warn_s"]["section"] == "downloads"
    assert items["library.trash_days"]["section"] == "library"
    assert items["mixes.size"]["section"] == "mixes"
    assert items["analytics.exclude_users"]["section"] == "analytics"
    assert items["jobs.workers"]["section"] == "jobs"
    assert items["matching.auto_threshold"]["group"] == "matching"

    text = r.text
    assert OIDC_SECRET not in text and SMTP_SECRET not in text and LLM_SECRET not in text
    assert "oidc.providers" not in text and "database_url" not in text


def test_all_fields_have_known_section_and_stable_order():
    from app import instance_settings

    section_ids = [section.id for section in instance_settings.SECTIONS]
    assert section_ids == [
        "sources",
        "catalog",
        "matching",
        "downloads",
        "library",
        "mixes",
        "analytics",
        "jobs",
        "security",
        "assistant",
    ]
    assert all(section.title for section in instance_settings.SECTIONS)
    for field in instance_settings.FIELDS:
        assert field.section in section_ids, field.key
        assert field.group in instance_settings.GROUP_SECTION


async def test_bilibili_source_is_allowed_and_editable_while_soulseek_is_rejected(env):
    r = await env["admin"].get("/api/admin/settings")
    assert r.status_code == 200, r.text

    r = await env["admin"].put(
        "/api/admin/settings",
        json={
            "revision": 0,
            "changes": {
                "sources.ru": ["hitmoz", "bilibili"],
                "sources.default": ["bilibili", "hitmoz"],
            },
        },
    )
    assert r.status_code == 200, r.text
    items = by_key(r.json())
    assert items["sources.ru"]["value"] == ["hitmoz", "bilibili"]
    assert items["sources.default"]["value"] == ["bilibili", "hitmoz"]

    for key in ("sources.ru", "sources.default", "sources.download_fallback", "sources.reuploads"):
        r = await env["admin"].put("/api/admin/settings", json={"revision": 1, "changes": {key: ["soulseek"]}})
        assert r.status_code == 422, (key, r.text)
        assert "soulseek" in r.json()["detail"]
    assert (await env["admin"].get("/api/admin/settings")).json()["revision"] == 1


async def test_put_rejects_forbidden_keys_and_preserves_state(env):
    before = (await env["admin"].get("/api/admin/settings")).json()
    for key in (
        "oidc.providers.fake.client_secret",
        "oidc.providers",
        "database_url",
        "smtp_password",
        "unknown.key",
    ):
        r = await env["admin"].put("/api/admin/settings", json={"revision": 0, "changes": {key: "x"}})
        assert r.status_code == 422, (key, r.text)
        assert "недоступна" in r.json()["detail"]
    after = (await env["admin"].get("/api/admin/settings")).json()
    assert after["revision"] == before["revision"]
    assert by_key(after)["matching.auto_threshold"]["value"] == 0.8


async def test_validation_errors_are_russian_and_atomic(env):
    bad_cases: list[dict[str, Any]] = [
        {"matching.auto_threshold": 1.5},
        {"matching.auto_threshold": {"bad": 1}},
        {"matching.duration_tolerance_s": "abc"},
        {"matching.original_before": "not-a-date"},
        {"matching.confirm_threshold": 0.95},
        {"matching.title_min_ratio": 1.5},
        {"matching.title_min_ratio": -0.1},
        {"mixes.taste_model": "v9"},
        {"mixes.min_duration_s": 1000, "mixes.max_duration_s": 600},
        {"uploads.extensions": []},
        {"uploads.extensions": ["exe"]},
        {"sources.ru": ["soulseek"]},
        {"sources.ru": ["unknown"]},
        {"sources.ru": []},
        {"jobs.workers": 0},
        {"library.backup_hour": 25},
    ]
    for changes in bad_cases:
        r = await env["admin"].put("/api/admin/settings", json={"revision": 0, "changes": changes})
        assert r.status_code == 422, (changes, r.text)
        detail = r.json()["detail"]
        assert isinstance(detail, str) and "Настройка" in detail, (changes, detail)
    # a batch with one valid and one invalid key stores neither
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.auto_threshold": 0.85, "uploads.max_file_mb": -1}},
    )
    assert r.status_code == 422
    body = (await env["admin"].get("/api/admin/settings")).json()
    assert body["revision"] == 0
    assert by_key(body)["matching.auto_threshold"]["value"] == 0.8
    assert by_key(body)["matching.auto_threshold"]["source"] == "config"
    assert by_key(body)["uploads.max_file_mb"]["value"] == 500


async def test_runtime_apply_reset_persistence_and_files_untouched(env, monkeypatch):
    from app.config import AppConfig, get_settings
    from app.instance_settings import refresh_settings_from_db

    original_file = env["config"].read_text(encoding="utf-8")
    r = await env["admin"].put(
        "/api/admin/settings",
        json={
            "revision": 0,
            "changes": {"matching.auto_threshold": 0.85, "analytics.exclude_users": ["qa"]},
            "comment": "первое изменение",
        },
    )
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["revision"] == 1
    assert [section["id"] for section in body["sections"]][:2] == ["sources", "catalog"]
    items = by_key(body)
    assert items["matching.auto_threshold"]["section"] == "matching"
    assert items["matching.auto_threshold"]["value"] == 0.85
    assert items["matching.auto_threshold"]["source"] == "override"
    assert items["matching.auto_threshold"]["updated_by"] == "admin"
    assert items["matching.auto_threshold"]["updated_at"] is not None
    assert items["analytics.exclude_users"]["value"] == ["qa"]
    assert get_settings().cfg.matching.auto_threshold == 0.85
    assert get_settings().cfg.analytics.exclude_users == ["qa"]
    assert env["config"].read_text(encoding="utf-8") == original_file

    # restart-like reload from the database restores overrides
    get_settings().cfg = AppConfig()
    await refresh_settings_from_db()
    assert get_settings().cfg.matching.auto_threshold == 0.85
    assert get_settings().cfg.analytics.exclude_users == ["qa"]

    # reset returns the config.yaml value (threshold) / default (exclude_users)
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 1, "changes": {"matching.auto_threshold": None, "analytics.exclude_users": None}},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 2
    items = by_key(body)
    assert items["matching.auto_threshold"]["value"] == 0.8
    assert items["matching.auto_threshold"]["source"] == "config"
    assert items["matching.auto_threshold"]["updated_at"] is None
    assert items["analytics.exclude_users"]["value"] == []
    assert items["analytics.exclude_users"]["source"] == "default"
    assert get_settings().cfg.matching.auto_threshold == 0.8
    assert get_settings().cfg.analytics.exclude_users == []
    assert env["config"].read_text(encoding="utf-8") == original_file


async def test_runtime_matching_change_applies_to_existing_soulseek_provider(env, tmp_path):
    from app.config import get_settings
    from app.providers.base import TrackQuery
    from app.providers.soulseek import SoulseekProvider

    settings = get_settings()
    provider = SoulseekProvider("http://slskd.test", "key", tmp_path, settings.cfg.soulseek)
    query = TrackQuery(artist="Кино", title="Группа крови", duration_s=240)
    near = [
        {
            "username": "peer",
            "files": [{"filename": r"@@music\1988 - Kino\01_Gruppa-Krovi.flac", "size": 4, "length": 242}],
        }
    ]
    fuzzy = [
        {"username": "peer", "files": [{"filename": r"Music\Киноо\01 Gruppa Krovi.flac", "size": 4, "length": 240}]}
    ]
    assert len(provider._candidates(query, near)) == 1
    assert provider._candidates(query, fuzzy) == []

    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.duration_tolerance_s": 0, "matching.artist_min_ratio": 0.85}},
    )
    assert r.status_code == 200, r.text
    assert by_key(r.json())["matching.duration_tolerance_s"]["value"] == 0
    assert by_key(r.json())["matching.artist_min_ratio"]["value"] == 0.85
    assert provider._candidates(query, near) == []
    assert len(provider._candidates(query, fuzzy)) == 1
    await provider.aclose()


async def test_rollback_with_non_dict_snapshot_is_422_and_changes_nothing(env):
    from app.db import session_scope
    from app.models import InstanceSettingsHistory

    assert (
        await env["admin"].put(
            "/api/admin/settings", json={"revision": 0, "changes": {"matching.auto_threshold": 0.85}}
        )
    ).status_code == 200
    assert (
        await env["admin"].put("/api/admin/settings", json={"revision": 1, "changes": {"matching.enrich_top_n": 4}})
    ).status_code == 200
    for broken in (["not", "a", "dict"], "broken", 42, None):
        async with session_scope() as s:
            row = (
                await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == 1))
            ).scalar_one()
            row.snapshot = broken  # pyright: ignore[reportAttributeAccessIssue]
        r = await env["admin"].post("/api/admin/settings/rollback", json={"revision": 2, "to_revision": 1})
        assert r.status_code == 422, (broken, r.text)
        assert isinstance(r.json()["detail"], str) and "поврежд" in r.json()["detail"]
        body = (await env["admin"].get("/api/admin/settings")).json()
        assert body["revision"] == 2
        items = by_key(body)
        assert items["matching.auto_threshold"]["value"] == 0.85
        assert items["matching.enrich_top_n"]["value"] == 4
        history = (await env["admin"].get("/api/admin/settings/history")).json()
        assert [entry["revision"] for entry in history] == [2, 1]


async def test_restart_setting_is_saved_and_applies_after_relaunch(hub_env, monkeypatch, tmp_path):
    from app.config import get_settings
    from app.main import create_app
    from app.services import svc

    config = tmp_path / "config.yaml"
    config.write_text(CONFIG_YAML, encoding="utf-8")
    monkeypatch.setenv("CONFIG_FILE", str(config))
    from app import config as app_config

    app_config.get_settings.cache_clear()
    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as admin:
            from app.providers.hitmoz import HitmozProvider

            provider = svc.providers["hitmoz"]
            assert isinstance(provider, HitmozProvider)
            old_domains = list(provider.cfg.domains)
            r = await admin.put(
                "/api/admin/settings",
                json={
                    "revision": 0,
                    "changes": {"hitmoz.domains": ["new.example.test"], "jobs.workers": 7},
                },
            )
            assert r.status_code == 200, r.text
            body = r.json()
            assert by_key(body)["hitmoz.domains"]["applies"] == "restart"
            assert by_key(body)["hitmoz.domains"]["value"] == ["new.example.test"]
            assert by_key(body)["hitmoz.domains"]["source"] == "override"
            # the effective config got the new value, the already created provider keeps its startup snapshot
            assert get_settings().cfg.hitmoz.domains == ["new.example.test"]
            assert get_settings().cfg.jobs.workers == 7
            assert list(provider.cfg.domains) == old_domains

    # a new lifespan loads overrides before services start
    async with app.router.lifespan_context(app):
        assert get_settings().cfg.hitmoz.domains == ["new.example.test"]
        assert get_settings().cfg.jobs.workers == 7
        restarted = svc.providers["hitmoz"]
        assert isinstance(restarted, HitmozProvider)
        assert list(restarted.cfg.domains) == ["new.example.test"]


async def test_history_audit_pagination_actor_snapshot_and_no_secrets(env, monkeypatch):
    from app.db import session_scope
    from app.models import InstanceSettingsHistory, User

    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.auto_threshold": 0.85}, "comment": "первая"},
    )
    assert r.status_code == 200, r.text
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 1, "changes": {"matching.enrich_top_n": 5}, "comment": "вторая"},
    )
    assert r.status_code == 200, r.text

    r = await env["admin"].get("/api/admin/settings/history")
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "no-store"
    history = r.json()
    assert [entry["revision"] for entry in history] == [2, 1]
    newest = history[0]
    assert newest["action"] == "set"
    assert newest["comment"] == "вторая"
    assert newest["actor"]["username"] == "admin" and newest["actor"]["id"] is not None
    assert newest["created_at"]
    assert newest["changes"] == [{"key": "matching.enrich_top_n", "old_value": 3, "new_value": 5}]
    first = history[1]
    assert first["changes"] == [{"key": "matching.auto_threshold", "old_value": 0.8, "new_value": 0.85}]
    assert "первая" in first["comment"]
    assert OIDC_SECRET not in r.text and SMTP_SECRET not in r.text

    page = (await env["admin"].get("/api/admin/settings/history?limit=1")).json()
    assert [entry["revision"] for entry in page] == [2]
    older = (await env["admin"].get("/api/admin/settings/history?limit=1&before=2")).json()
    assert [entry["revision"] for entry in older] == [1]
    assert (await env["admin"].get("/api/admin/settings/history?limit=0")).status_code == 422
    assert (await env["admin"].get("/api/admin/settings/history?limit=201")).status_code == 422

    async with session_scope() as s:
        row = (
            await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == 2))
        ).scalar_one()
        assert set(row.snapshot) <= EXPECTED_KEYS
        assert OIDC_SECRET not in str(row.changes) and OIDC_SECRET not in str(row.snapshot)

    # the actor's username snapshot survives deletion of the account
    await _create_admin("boss", "BossPass-2027!1")
    async with env["client"]() as boss:
        await boss.post("/api/auth/login", json={"username": "boss", "password": "BossPass-2027!1"})
        r = await boss.put(
            "/api/admin/settings",
            json={"revision": 2, "changes": {"postcheck.silence_warn_s": 1.0}, "comment": "от boss"},
        )
        assert r.status_code == 200, r.text
    async with session_scope() as s:
        boss_row = (await s.execute(select(User).where(User.username == "boss"))).scalar_one()
        await s.delete(boss_row)
    history = (await env["admin"].get("/api/admin/settings/history")).json()
    entry = history[0]
    assert entry["revision"] == 3 and entry["actor"]["username"] == "boss"
    assert entry["actor"]["id"] is None


async def test_concurrency_and_repeat_return_409(env):
    c1 = env["client"]()
    c2 = env["client"]()
    async with c1, c2:
        for c in (c1, c2):
            r = await c.post("/api/auth/login", json={"username": "admin", "password": "AdminPass-2027!"})
            assert r.status_code == 200, r.text
        r1, r2 = await asyncio.gather(
            c1.put(
                "/api/admin/settings",
                json={"revision": 0, "changes": {"matching.auto_threshold": 0.81}},
            ),
            c2.put(
                "/api/admin/settings",
                json={"revision": 0, "changes": {"matching.auto_threshold": 0.82}},
            ),
        )
        assert sorted([r1.status_code, r2.status_code]) == [200, 409], (r1.text, r2.text)
        loser = r1 if r1.status_code == 409 else r2
        assert "обновите страницу" in loser.json()["detail"]

    winner_value = by_key((await env["admin"].get("/api/admin/settings")).json())["matching.auto_threshold"]["value"]
    assert winner_value in (0.81, 0.82)
    # repeating a used revision is a conflict and changes nothing
    r = await env["admin"].put(
        "/api/admin/settings", json={"revision": 0, "changes": {"matching.auto_threshold": 0.83}}
    )
    assert r.status_code == 409
    history = (await env["admin"].get("/api/admin/settings/history")).json()
    assert len(history) == 1 and history[0]["revision"] == 1


async def test_rollback_restores_snapshot_creates_new_revision_and_keeps_history(env):
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.auto_threshold": 0.85}},
    )
    assert r.status_code == 200
    r = await env["admin"].put(
        "/api/admin/settings",
        json={
            "revision": 1,
            "changes": {"matching.auto_threshold": 0.75, "analytics.exclude_users": ["qa"]},
        },
    )
    assert r.status_code == 200

    r = await env["admin"].post(
        "/api/admin/settings/rollback",
        json={"revision": 2, "to_revision": 1, "comment": "назад"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["revision"] == 3
    items = by_key(body)
    assert items["matching.auto_threshold"]["value"] == 0.85
    assert items["analytics.exclude_users"]["value"] == []
    assert items["analytics.exclude_users"]["source"] == "default"

    history = (await env["admin"].get("/api/admin/settings/history")).json()
    assert [entry["revision"] for entry in history] == [3, 2, 1]
    assert history[0]["action"] == "rollback" and history[0]["comment"] == "назад"
    assert {c["key"] for c in history[0]["changes"]} == {
        "matching.auto_threshold",
        "analytics.exclude_users",
    }

    assert (
        await env["admin"].post("/api/admin/settings/rollback", json={"revision": 3, "to_revision": 99})
    ).status_code == 404
    assert (
        await env["admin"].post("/api/admin/settings/rollback", json={"revision": 1, "to_revision": 1})
    ).status_code == 409
    assert (
        await env["admin"].post("/api/admin/settings/rollback", json={"revision": 3, "to_revision": 3})
    ).status_code == 422
    # failed rollbacks changed nothing
    assert (await env["admin"].get("/api/admin/settings")).json()["revision"] == 3


async def test_rollback_with_invalid_snapshot_is_422_and_changes_nothing(env):
    from app.db import session_scope
    from app.models import InstanceSettingsHistory

    r = await env["admin"].put(
        "/api/admin/settings", json={"revision": 0, "changes": {"matching.auto_threshold": 0.85}}
    )
    assert r.status_code == 200
    async with session_scope() as s:
        row = (
            await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == 1))
        ).scalar_one()
        row.snapshot = {"matching.auto_threshold": 5}
    r = await env["admin"].post("/api/admin/settings/rollback", json={"revision": 1, "to_revision": 1})
    # to_revision == current is rejected before restoring; put an invalid config change directly instead
    assert r.status_code in (404, 422)
    async with session_scope() as s:
        row = (
            await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == 1))
        ).scalar_one()
        row.snapshot = {"matching.auto_threshold": 5}
    r = await env["admin"].put("/api/admin/settings", json={"revision": 1, "changes": {"matching.enrich_top_n": 4}})
    assert r.status_code == 200
    # revision 2 snapshot is valid; make target revision 1 invalid and rollback from 2 to 1
    async with session_scope() as s:
        row = (
            await s.execute(select(InstanceSettingsHistory).where(InstanceSettingsHistory.revision == 1))
        ).scalar_one()
        row.snapshot = {"matching.auto_threshold": 5}
    r = await env["admin"].post("/api/admin/settings/rollback", json={"revision": 2, "to_revision": 1})
    assert r.status_code == 422
    assert (await env["admin"].get("/api/admin/settings")).json()["revision"] == 2
    history = (await env["admin"].get("/api/admin/settings/history")).json()
    assert [e["revision"] for e in history] == [2, 1]


async def test_origin_and_content_type_guards(env):
    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.enrich_top_n": 4}},
        headers={"Origin": "https://evil.test"},
    )
    assert r.status_code == 403
    assert isinstance(r.json()["detail"], str)
    r = await env["admin"].post(
        "/api/admin/settings/rollback",
        json={"revision": 0, "to_revision": 0},
        headers={"Origin": "https://evil.test"},
    )
    assert r.status_code == 403

    r = await env["admin"].put(
        "/api/admin/settings",
        content='{"revision": 0, "changes": {"matching.enrich_top_n": 4}}',
        headers={"Content-Type": "text/plain"},
    )
    assert r.status_code == 415

    r = await env["admin"].put(
        "/api/admin/settings",
        json={"revision": 0, "changes": {"matching.enrich_top_n": 4}},
        headers={"Origin": "http://hub.test"},
    )
    assert r.status_code == 200, r.text

    assert (await env["admin"].put("/api/admin/settings", json={"revision": 1, "changes": {}})).status_code == 422


async def test_no_secrets_in_logs(env, caplog):
    with caplog.at_level(logging.DEBUG):
        r = await env["admin"].put(
            "/api/admin/settings",
            json={"revision": 0, "changes": {"analytics.exclude_users": ["qa"]}, "comment": "log test"},
        )
        assert r.status_code == 200, r.text
        await env["admin"].get("/api/admin/settings/history")
    assert OIDC_SECRET not in caplog.text
    assert SMTP_SECRET not in caplog.text
    assert LLM_SECRET not in caplog.text
    assert "analytics.exclude_users" in caplog.text
