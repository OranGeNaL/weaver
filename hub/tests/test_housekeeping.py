"""Robustness of the daily maintenance scheduler (NFR-5, NFR-6)."""

from __future__ import annotations

import asyncio
import logging

import pytest

from app import housekeeping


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
