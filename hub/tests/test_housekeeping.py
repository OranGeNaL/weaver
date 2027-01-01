"""Housekeeping contract: trash purge, DB backup rotation and isolated daily cleanup errors."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select

from app import db, housekeeping
from app.config import get_settings
from app.library import editor
from app.models import Album, Track


async def test_purge_trash_deletes_only_tracks_older_than_window(db_url):
    db.init_engine(db_url)
    try:
        now = datetime.now(UTC)
        old_album_uid = str(uuid.uuid4())
        recent_album_uid = str(uuid.uuid4())
        mixed_album_uid = str(uuid.uuid4())
        recent_track_uid = str(uuid.uuid4())
        live_track_uid = str(uuid.uuid4())
        async with db.session_scope() as s:
            old_album = Album(uid=old_album_uid, title="Old", album_artist="A")
            recent_album = Album(uid=recent_album_uid, title="Recent", album_artist="A")
            mixed_album = Album(uid=mixed_album_uid, title="Mixed", album_artist="A")
            s.add_all([old_album, recent_album, mixed_album])
            await s.flush()
            s.add_all(
                [
                    Track(
                        uid=str(uuid.uuid4()),
                        album_id=old_album.id,
                        path="old/1.mp3",
                        artist="A",
                        title="Old 1",
                        fingerprint="a|old 1",
                        deleted_at=now - timedelta(days=31),
                    ),
                    Track(
                        uid=str(uuid.uuid4()),
                        album_id=mixed_album.id,
                        path="mixed/old.mp3",
                        artist="A",
                        title="Old mixed",
                        fingerprint="a|old mixed",
                        deleted_at=now - timedelta(days=31),
                    ),
                    Track(
                        uid=recent_track_uid,
                        album_id=recent_album.id,
                        path="recent/1.mp3",
                        artist="A",
                        title="Recent",
                        fingerprint="a|recent",
                        deleted_at=now - timedelta(days=2),
                    ),
                    Track(
                        uid=live_track_uid,
                        album_id=mixed_album.id,
                        path="mixed/live.mp3",
                        artist="A",
                        title="Live",
                        fingerprint="a|live",
                        deleted_at=None,
                    ),
                ]
            )

        assert await editor.purge_trash(30) == 2

        async with db.session_scope() as s:
            tracks = set((await s.execute(select(Track.uid))).scalars())
            albums = set((await s.execute(select(Album.uid))).scalars())
        assert tracks == {recent_track_uid, live_track_uid}
        assert albums == {recent_album_uid, mixed_album_uid}
        assert old_album_uid not in albums
    finally:
        await db.dispose()


def test_backup_hub_db_creates_dump_and_keeps_last_seven(hub_env, monkeypatch):
    backups = get_settings().backups_dir / "hub"
    backups.mkdir(parents=True)
    old = []
    for day in range(1, 10):
        path = backups / f"hub-200001{day:02d}T000000Z.dump"
        path.write_bytes(b"old")
        old.append(path)

    written: list[Path] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert args[0] == "pg_dump"
        out = Path(args[args.index("--file") + 1])
        written.append(out)
        out.write_bytes(b"dump-bytes")
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(housekeeping.subprocess, "run", fake_run)
    dest = housekeeping.backup_hub_db()
    assert dest is not None and dest.read_bytes() == b"dump-bytes"
    assert len(written) == 1
    assert written[0].name.startswith(".hub-") and written[0].suffix == ".part"
    assert not written[0].exists()

    dumps = sorted(backups.glob("hub-*.dump"))
    assert len(dumps) == housekeeping.KEEP_BACKUPS == 7
    assert set(dumps) == {*old[3:], dest}
    for path in old[:3]:
        assert not path.exists()
    assert not list(backups.glob("*.part"))


def test_backup_hub_db_failure_keeps_previous_copies(hub_env, monkeypatch, caplog):
    backups = get_settings().backups_dir / "hub"
    backups.mkdir(parents=True)
    existing = []
    for day in range(1, 9):
        path = backups / f"hub-200001{day:02d}T000000Z.dump"
        path.write_bytes(b"old")
        existing.append(path)

    def failing_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        out = Path(args[args.index("--file") + 1])
        out.write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(housekeeping.subprocess, "run", failing_run)
    with caplog.at_level(logging.ERROR, logger="app.housekeeping"), pytest.raises(subprocess.CalledProcessError):
        housekeeping.backup_hub_db()

    assert sorted(backups.glob("hub-*.dump")) == sorted(existing)
    assert not list(backups.glob("*.part"))
    assert any(
        record.levelno == logging.ERROR
        and record.getMessage() == "hub db backup failed"
        and record.exc_info is not None
        for record in caplog.records
    )


async def test_run_daily_runs_smoke_when_cleanup_fails(hub_env, monkeypatch, caplog):
    import app.accounts as accounts_mod
    import app.api.uploads as uploads_mod
    import app.catalog.cache as catalog_cache
    import app.storage.gc as gc_mod

    calls: list[str] = []

    async def failing_gc(_days: int) -> dict[str, int]:
        calls.append("gc")
        raise RuntimeError("trash purge failed")

    async def smoke() -> dict[str, str]:
        calls.append("smoke")
        return {}

    async def must_not_run(*args: Any, **kwargs: Any) -> Any:
        calls.append("unexpected")
        raise AssertionError("cleanups after a failed group must not run")

    monkeypatch.setattr(housekeeping, "backup_hub_db", lambda: None)
    monkeypatch.setattr(gc_mod, "gc_tracks_and_blobs", failing_gc)
    monkeypatch.setattr(uploads_mod, "purge_stale_uploads", must_not_run)
    monkeypatch.setattr(catalog_cache, "cache_purge_expired", must_not_run)
    monkeypatch.setattr(accounts_mod, "purge_email_codes", must_not_run)
    monkeypatch.setattr(housekeeping, "smoke_test_providers", smoke)

    with caplog.at_level(logging.INFO, logger="app.housekeeping"):
        await housekeeping.run_daily()

    assert calls == ["gc", "smoke"]
    assert any(
        record.levelno == logging.ERROR and record.getMessage() == "housekeeping failed" and record.exc_info is not None
        for record in caplog.records
    )
    assert not any("housekeeping: trash+gc" in record.getMessage() for record in caplog.records)


async def test_run_daily_backup_error_is_isolated_and_not_masked(hub_env, monkeypatch, caplog):
    import app.accounts as accounts_mod
    import app.api.uploads as uploads_mod
    import app.catalog.cache as catalog_cache
    import app.library.reconcile as reconcile_mod
    import app.storage as storage_mod
    import app.storage.gc as gc_mod
    import app.tokens as tokens_mod

    calls: list[str] = []

    def failing_backup() -> None:
        calls.append("backup")
        raise RuntimeError("pg_dump unavailable")

    async def ok_gc(_days: int) -> dict[str, int]:
        calls.append("gc")
        return {"objects": 0, "rows": 0, "keys": 0}

    def ok_uploads() -> int:
        calls.append("uploads")
        return 0

    async def ok_cache() -> int:
        calls.append("cache")
        return 0

    async def ok_email() -> int:
        calls.append("email")
        return 0

    class FakeCache:
        async def evict(self) -> int:
            calls.append("evict")
            return 0

    @asynccontextmanager
    async def fake_session_scope():
        calls.append("session")
        yield None

    async def ok_reconcile(_session: Any) -> dict[str, int]:
        calls.append("reconcile")
        return {}

    async def ok_tokens(_session: Any) -> int:
        calls.append("tokens")
        return 0

    async def smoke() -> dict[str, str]:
        calls.append("smoke")
        return {}

    monkeypatch.setattr(housekeeping, "backup_hub_db", failing_backup)
    monkeypatch.setattr(gc_mod, "gc_tracks_and_blobs", ok_gc)
    monkeypatch.setattr(uploads_mod, "purge_stale_uploads", ok_uploads)
    monkeypatch.setattr(catalog_cache, "cache_purge_expired", ok_cache)
    monkeypatch.setattr(accounts_mod, "purge_email_codes", ok_email)
    monkeypatch.setattr(storage_mod, "cache", lambda: FakeCache())
    monkeypatch.setattr(db, "session_scope", fake_session_scope)
    monkeypatch.setattr(reconcile_mod, "catalog_reconcile", ok_reconcile)
    monkeypatch.setattr(tokens_mod, "purge_expired", ok_tokens)
    monkeypatch.setattr(housekeeping, "smoke_test_providers", smoke)

    with caplog.at_level(logging.INFO, logger="app.housekeeping"):
        await housekeeping.run_daily()

    assert calls == ["backup", "gc", "uploads", "cache", "email", "evict", "session", "reconcile", "tokens", "smoke"]
    assert any(
        record.levelno == logging.ERROR
        and record.getMessage() == "hub db backup failed"
        and record.exc_info is not None
        for record in caplog.records
    )
    assert any(
        record.levelno == logging.INFO and record.getMessage().startswith("housekeeping: trash+gc")
        for record in caplog.records
    )


async def test_run_daily_safely_logs_and_swallows_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def boom() -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(housekeeping, "run_daily", boom)
    with caplog.at_level(logging.ERROR, logger=housekeeping.__name__):
        await housekeeping._run_daily_safely()
    assert "daily maintenance failed" in caplog.text
    assert "boom" in caplog.text


async def test_run_daily_safely_can_be_called_again_after_error(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def flaky() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(housekeeping, "run_daily", flaky)
    await housekeeping._run_daily_safely()
    await housekeeping._run_daily_safely()
    assert calls == 2


async def test_run_daily_safely_propagates_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()

    async def hang() -> None:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(housekeeping, "run_daily", hang)
    task = asyncio.create_task(housekeeping._run_daily_safely())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()


async def test_scheduler_loop_continues_after_error(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = 0
    second_call = asyncio.Event()

    async def flaky() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("boom")
        second_call.set()

    gate = asyncio.Event()

    async def fake_sleep(_delay: float) -> None:
        if calls >= 2:
            await gate.wait()

    monkeypatch.setattr(housekeeping, "run_daily", flaky)
    monkeypatch.setattr(housekeeping.asyncio, "sleep", fake_sleep)
    with caplog.at_level(logging.ERROR, logger=housekeeping.__name__):
        task = asyncio.create_task(housekeeping.scheduler_loop())
        await asyncio.wait_for(second_call.wait(), timeout=1)
        gate.set()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert calls == 2
    assert "daily maintenance failed" in caplog.text
