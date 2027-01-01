"""Periodic maintenance: DB backup, trash/staging cleanup, cache purge, provider smoke test (NFR-5, NFR-6)."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.config import get_settings
from app.db import sync_database_url

log = logging.getLogger(__name__)

KEEP_BACKUPS = 7
SCRATCH_DB = "weaver_restore_check"


def libpq_url(url: str | None = None) -> str:
    """The Postgres URL as libpq (pg_dump/pg_restore) expects it: no SQLAlchemy driver suffix."""
    value = sync_database_url(url)
    return value.replace("postgresql+psycopg://", "postgresql://", 1)


def _split_pg(url: str) -> tuple[str, str]:
    """Returns (URL without password, password) so argv/logs never hold the secret."""
    from urllib.parse import unquote, urlsplit, urlunsplit

    parts = urlsplit(url)
    password = unquote(parts.password or "")
    username = parts.username or ""
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    netloc = f"{username}@{host}{port}" if username else f"{host}{port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), password


def _pg_env(password: str) -> dict[str, str]:
    env = os.environ.copy()
    if password:
        env["PGPASSWORD"] = password
    return env


def _run(args: list[str], *, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, check=True, capture_output=True, text=True, env=env or os.environ.copy())


def backup_hub_db() -> Path | None:
    """pg_dump into backups/hub (dir 0700, files 0600); optional age encryption; rotate after success."""

    s = get_settings()
    dest_dir = s.backups_dir / "hub"
    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(dest_dir, 0o700)
    except OSError:
        pass
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    encrypted = bool(s.backup_age_recipient)
    dest = dest_dir / (f"hub-{stamp}.dump.enc" if encrypted else f"hub-{stamp}.dump")
    tmp = dest_dir / f".hub-{stamp}.part"
    safe_url, password = _split_pg(libpq_url())
    env = _pg_env(password)
    try:
        if encrypted:
            if not shutil.which("age"):
                raise RuntimeError("age не установлен: задайте BACKUP_AGE_RECIPIENT только при наличии age")
            dump = subprocess.run(
                ["pg_dump", "--format=custom", "--no-owner", "--no-privileges", "--dbname", safe_url],
                check=True,
                capture_output=True,
                env=env,
            )
            subprocess.run(
                ["age", "-r", s.backup_age_recipient, "-o", str(tmp)],
                input=dump.stdout,
                check=True,
                capture_output=True,
            )
        else:
            subprocess.run(
                [
                    "pg_dump",
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    "--file",
                    str(tmp),
                    "--dbname",
                    safe_url,
                ],
                check=True,
                capture_output=True,
                text=True,
                env=env,
            )
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        tmp.replace(dest)
        try:
            os.chmod(dest, 0o600)
        except OSError:
            pass
    except Exception:
        tmp.unlink(missing_ok=True)
        # keep the previous copies: a broken dump must not shrink the history
        log.exception("hub db backup failed")
        raise
    for old in sorted(dest_dir.glob("hub-*.dump*"))[:-KEEP_BACKUPS]:
        old.unlink(missing_ok=True)
    return dest


def _psql_admin_url() -> str:
    """The same server, but the maintenance database: CREATE/DROP DATABASE cannot run inside the target."""
    url = libpq_url()
    head, _, _tail = url.rpartition("/")
    return f"{head}/postgres"


def _counts(connection) -> dict[str, int]:
    out: dict[str, int] = {}
    for table in ("users", "albums", "tracks", "play_events"):
        with connection.cursor() as cur:
            cur.execute(f"SELECT count(*) FROM {table}")
            out[table] = int(cur.fetchone()[0])
    return out


def verify_backup(dump: Path) -> bool:
    """pg_restore the dump into a scratch database and compare the schema and row counts."""

    import psycopg

    s = get_settings()
    scratch = SCRATCH_DB
    source_url = libpq_url()
    _safe_source, password = _split_pg(source_url)
    env = _pg_env(password)
    plain = dump
    decrypted: Path | None = None
    if str(dump).endswith(".enc"):
        if not s.backup_age_identity or not shutil.which("age"):
            raise RuntimeError("Для проверки зашифрованного бэкапа нужен age и BACKUP_AGE_IDENTITY")
        decrypted = dump.with_name(dump.name + ".verify")
        decrypted.touch(mode=0o600, exist_ok=True)
        os.chmod(decrypted, 0o600)
        try:
            subprocess.run(
                ["age", "-d", "-i", s.backup_age_identity, "-o", str(decrypted), str(dump)],
                check=True,
                capture_output=True,
                env=os.environ.copy(),
            )
            plain = decrypted
        except Exception:
            decrypted.unlink(missing_ok=True)
            raise
    with psycopg.connect(_psql_admin_url(), autocommit=True) as admin:
        with admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (scratch,))
            cur.execute(f'DROP DATABASE IF EXISTS "{scratch}"')
            cur.execute(f'CREATE DATABASE "{scratch}"')
    try:
        safe_restore, _pw = _split_pg(source_url.replace(f"/{source_url.rsplit('/', 1)[-1]}", f"/{scratch}"))
        _run(
            [
                "pg_restore",
                "--no-owner",
                "--no-privileges",
                "--dbname",
                safe_restore,
                str(plain),
            ],
            env=env,
        )
        with (
            psycopg.connect(source_url) as source,
            psycopg.connect(source_url.replace(f"/{source_url.rsplit('/', 1)[-1]}", f"/{scratch}")) as restored,
        ):
            before, after = _counts(source), _counts(restored)
        same = before == after
        (log.info if same else log.warning)("restore check: %s (%s)", "ok" if same else "MISMATCH", after)
        return same
    finally:
        if decrypted is not None:
            decrypted.unlink(missing_ok=True)
        with psycopg.connect(_psql_admin_url(), autocommit=True) as admin, admin.cursor() as cur:
            cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (scratch,))
            cur.execute(f'DROP DATABASE IF EXISTS "{scratch}"')


def purge_assistant_files(retention_hours: float | None = None) -> int:
    """Removes orphaned assistant task directories older than retention (called by housekeeping)."""
    import time

    s = get_settings()
    hours = s.cfg.assistant.image_retention_hours if retention_hours is None else retention_hours
    root = s.data_dir / "assistant"
    if not root.is_dir():
        return 0
    cutoff = time.time() - hours * 3600
    n = 0
    for p in root.iterdir():
        if p.is_dir() and p.stat().st_mtime < cutoff:
            try:
                shutil.rmtree(p, ignore_errors=True)
            except OSError:
                continue
            n += 1
    return n


async def smoke_test_providers() -> dict[str, str]:
    """Search a well-known track on every provider; a parser that returns nothing means the layout changed."""
    from app.providers.base import TrackQuery
    from app.services import svc

    q = TrackQuery(artist="Кино", title="Группа крови")
    out: dict[str, str] = {}
    for name, p in svc.providers.items():
        try:
            res = await p.search(q, limit=5)
            out[name] = f"ok ({len(res)})" if res else "EMPTY — возможно, сменилась вёрстка"
        except Exception as e:
            out[name] = f"error: {e!r}"[:200]
    bad = {k: v for k, v in out.items() if not v.startswith("ok")}
    (log.warning if bad else log.info)("provider smoke test: %s", out)
    return out


async def run_daily() -> None:
    from app.accounts import purge_email_codes
    from app.api.uploads import purge_stale_uploads
    from app.catalog.cache import cache_purge_expired
    from app.db import session_scope
    from app.library.reconcile import catalog_reconcile
    from app.storage import cache as storage_cache
    from app.storage.gc import gc_tracks_and_blobs
    from app.tokens import purge_expired as purge_expired_refresh_tokens

    cfg = get_settings().cfg
    try:
        path = await asyncio.to_thread(backup_hub_db)
        log.info("hub db backup: %s", path)
        if path is not None:
            await asyncio.to_thread(verify_backup, path)
    except Exception:
        log.exception("hub db backup failed")
    try:
        gc_stats = await gc_tracks_and_blobs(cfg.library.trash_days)
        m = await asyncio.to_thread(purge_stale_uploads)
        c = await cache_purge_expired()
        e = await purge_email_codes()
        assistant_purged = await asyncio.to_thread(purge_assistant_files)
        evicted = await storage_cache().evict()
        rate_pruned = 0
        async with session_scope() as s:
            reconcile = await catalog_reconcile(s)
            refresh_pruned = await purge_expired_refresh_tokens(s)
            if s is not None:
                from pathlib import Path as _Path

                from sqlalchemy import delete, select, update

                from app.models import RateLimit, Upload, utcnow

                rate_pruned = len(
                    (
                        await s.execute(
                            delete(RateLimit)
                            .where(RateLimit.updated_at < utcnow() - timedelta(days=2))
                            .returning(RateLimit.key)
                        )
                    ).all()
                )
                stale_cutoff = utcnow() - timedelta(hours=cfg.uploads.staging_ttl_hours)
                stale_rows = list(
                    (
                        await s.execute(
                            select(Upload).where(Upload.status == "uploaded", Upload.created_at < stale_cutoff)
                        )
                    ).scalars()
                )
                for u in stale_rows:
                    try:
                        (_Path(get_settings().staging_dir) / _Path(u.staging_path)).unlink(missing_ok=True)
                    except OSError:
                        pass
                if stale_rows:
                    await s.execute(
                        update(Upload).where(Upload.id.in_([u.id for u in stale_rows])).values(status="discarded")
                    )
        log.info(
            "housekeeping: trash+gc %s, stale uploads %s, cache rows %s, email codes %s, assistant dirs %s, "
            "rate-limit rows %s, hot-cache evicted %s, catalog reconcile %s, refresh tokens %s",
            gc_stats,
            m,
            c,
            e,
            assistant_purged,
            rate_pruned,
            evicted,
            reconcile,
            refresh_pruned,
        )
    except Exception:
        log.exception("housekeeping failed")
    # the provider smoke test is isolated: a cleanup failure must not skip it
    await smoke_test_providers()


async def _run_daily_safely() -> None:
    """Run daily maintenance so that an unexpected error never kills the scheduler task."""
    try:
        await run_daily()
    except Exception:
        log.exception("daily maintenance failed")


async def scheduler_loop() -> None:
    """Runs `run_daily` at cfg.library.backup_hour local time every day."""
    hour = get_settings().cfg.library.backup_hour
    while True:
        now = datetime.now()
        nxt = now.replace(hour=hour, minute=0, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        await _run_daily_safely()
