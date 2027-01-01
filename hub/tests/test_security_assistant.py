"""Assistant security: proposals, untrusted results, budgets, retention."""

from __future__ import annotations

import os
import time

import pytest
from fastapi import HTTPException


def test_tool_results_mark_untrusted_and_truncate():
    from app.ai.agent import untrusted_payload

    out = untrusted_payload({"title": "x" * 1000 + "\x00\n"})
    assert len(out["title"]) <= 512 and "\x00" not in out["title"]


async def test_mutating_tools_require_confirmation_no_side_effect(hub_env, db_url):
    from sqlalchemy import select

    from app import db
    from app.ai.agent import ChatTools, confirm_chat
    from app.models import AssistantTask, Playlist, User

    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="assistant-test", is_admin=True)
            s.add(u)
            await s.flush()
            tools = ChatTools(s, u)
            res = await tools.propose("create_playlist", {"name": "Proposed"})
            assert res["status"] == "waiting_for_user_confirmation"
            assert (await s.execute(select(Playlist))).scalars().all() == []
            task = AssistantTask(
                user_id=u.id,
                input_kind="chat",
                input_ref={},
                resolution_json={"actions": tools.proposal, "summary": "x"},
                status="awaiting_confirmation",
                confirm_token="tok",
            )
            s.add(task)
            await s.flush()
            out = await confirm_chat(s, u, task, "tok")
            assert out["ok"] is True
            assert (await s.execute(select(Playlist))).scalars().all()[0].name == "Proposed"
    finally:
        await db.dispose()


async def test_delete_library_tracks_admin_only(hub_env, db_url):
    from app import db
    from app.ai.agent import ChatTools
    from app.models import User

    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="regular-assistant")
            s.add(u)
            await s.flush()
            tools = ChatTools(s, u)
            with pytest.raises(ValueError):
                await tools.propose("delete_library_tracks", {"track_ids": [1]})
    finally:
        await db.dispose()


async def test_budget_tokens_cost_stops_steps(hub_env, db_url):
    from app import db
    from app.ai.limits import reserve_ai_step
    from app.config import get_settings
    from app.models import User

    get_settings().cfg.assistant.daily_tokens = 100
    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            u = User(username="budget-user")
            s.add(u)
            await s.flush()
            with pytest.raises(HTTPException) as exc:
                await reserve_ai_step(u, 500, 0.0)
            assert exc.value.status_code == 429
    finally:
        await db.dispose()


def test_housekeeping_purges_orphan_assistant_dirs(hub_env):
    from app.config import get_settings
    from app.housekeeping import purge_assistant_files

    orphan = get_settings().data_dir / "assistant" / "999"
    orphan.mkdir(parents=True)
    os.utime(orphan, (time.time() - 48 * 3600, time.time() - 48 * 3600))
    assert purge_assistant_files(24) >= 1
    assert not orphan.exists()
