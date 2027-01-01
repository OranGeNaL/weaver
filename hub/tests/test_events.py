"""SSE contract: immediate ping, periodic ping without events, slow-client drops in EventBus."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from types import SimpleNamespace
from typing import Any, cast

from fastapi import Request

from app.api import events as events_api
from app.events import EventBus
from app.models import User


class _ConnectedRequest:
    async def is_disconnected(self) -> bool:
        return False


async def _open_stream(user_id: int = 7) -> tuple[Any, AsyncGenerator[dict[str, str], None]]:
    user = User(id=user_id, username=f"user-{user_id}")
    response = await events_api.events(cast(Request, _ConnectedRequest()), user)
    stream = cast(AsyncGenerator[dict[str, str], None], cast(Any, response.body_iterator))
    return response, stream


async def test_sse_sends_ping_immediately_on_connect():
    response, stream = await _open_stream()
    try:
        assert response.media_type == "text/event-stream"
        assert response.headers["cache-control"] == "no-cache"
        assert await anext(stream) == {"event": "ping", "data": "{}"}
    finally:
        await stream.aclose()


async def test_sse_sends_periodic_ping_when_no_events(monkeypatch):
    def no_events(coro: Any, **kwargs: Any) -> Any:
        coro.close()
        raise TimeoutError

    monkeypatch.setattr(events_api, "asyncio", SimpleNamespace(wait_for=no_events))
    _response, stream = await _open_stream()
    try:
        assert await anext(stream) == {"event": "ping", "data": "{}"}
        assert await anext(stream) == {"event": "ping", "data": "{}"}
        assert await anext(stream) == {"event": "ping", "data": "{}"}
    finally:
        await stream.aclose()


def test_publish_drops_for_full_queue_and_still_delivers_to_other_subscribers():
    bus = EventBus()
    slow = bus.subscribe(1)
    for i in range(slow.maxsize):
        bus.publish(1, "fill", {"i": i})
    assert slow.qsize() == slow.maxsize

    fast = bus.subscribe(1)
    bus.publish(1, "drop-me", {"v": 1})

    assert slow.qsize() == slow.maxsize
    slow_events = [json.loads(slow.get_nowait()) for _ in range(slow.maxsize)]
    assert all(event["event"] == "fill" for event in slow_events)
    assert json.loads(fast.get_nowait()) == {"event": "drop-me", "data": {"v": 1}}
