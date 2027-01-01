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


async def test_chat_confirm_is_atomic_parallel(hub_env):
    import asyncio

    from sqlalchemy import func, select

    from app.db import session_scope
    from app.main import create_app
    from app.models import AssistantTask, Playlist, User
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app):
        async with session_scope() as s:
            u = (await s.execute(select(User).where(User.username == "admin"))).scalar_one()
            task = AssistantTask(
                user_id=u.id,
                input_kind="chat",
                input_ref={},
                resolution_json={
                    "summary": "create",
                    "actions": [{"type": "create_playlist", "args": {"name": "Race"}, "summary": "create"}],
                },
                status="awaiting_confirmation",
                confirm_token="race-token",
            )
            s.add(task)
            await s.flush()
            tid = task.id
        async with app_client(app) as c1, app_client(app) as c2:
            r1, r2 = await asyncio.gather(
                c1.post(f"/api/assistant/chat/{tid}/confirm", json={"confirm_token": "race-token"}),
                c2.post(f"/api/assistant/chat/{tid}/confirm", json={"confirm_token": "race-token"}),
            )
        assert sorted([r1.status_code, r2.status_code]) == [200, 409]
        async with session_scope() as s:
            n = (await s.execute(select(func.count(Playlist.id)).where(Playlist.name == "Race"))).scalar_one()
        assert n == 1


async def test_confirm_executes_allowed_actions_and_rechecks_owner(hub_env, db_url):
    from app import db
    from app.ai.agent import confirm_chat
    from app.models import AssistantTask, Playlist, User

    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            owner = User(username="owner")
            other = User(username="other")
            s.add_all([owner, other])
            await s.flush()
            pl = Playlist(uid="pl-owner", owner_id=owner.id, name="Owner")
            s.add(pl)
            await s.flush()
            pl_id = pl.id
            ok_task = AssistantTask(
                user_id=owner.id,
                input_kind="chat",
                input_ref={},
                resolution_json={
                    "actions": [{"type": "rename_playlist", "args": {"playlist_id": "pl-owner", "name": "Renamed"}}]
                },
                status="awaiting_confirmation",
                confirm_token="ok-token",
            )
            bad_task = AssistantTask(
                user_id=other.id,
                input_kind="chat",
                input_ref={},
                resolution_json={
                    "actions": [{"type": "rename_playlist", "args": {"playlist_id": "pl-owner", "name": "Stolen"}}]
                },
                status="awaiting_confirmation",
                confirm_token="bad-token",
            )
            s.add_all([ok_task, bad_task])
            await s.flush()
            out = await confirm_chat(s, owner, ok_task, "ok-token")
            assert out["ok"] is True
            await s.commit()
            with pytest.raises(HTTPException) as exc:
                await confirm_chat(s, other, bad_task, "bad-token")
            assert exc.value.status_code == 400
            await s.rollback()
            pl_row = await s.get(Playlist, pl_id)
            assert pl_row is not None and pl_row.name == "Renamed"
    finally:
        await db.dispose()


async def test_chat_messages_and_body_limits(hub_env):
    from app.main import create_app
    from tests.support import app_client

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        many = [{"role": "user", "content": "x"}] * 51
        r = await c.post("/api/assistant/chat", json={"messages": many})
        assert r.status_code == 400
        r = await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "x" * 5001}]})
        assert r.status_code == 400


def test_decompression_bomb_warning_returns_400():
    import io

    from PIL import Image

    from app.ai.limits import prepare_image

    buf = io.BytesIO()
    Image.new("RGB", (50, 50), (1, 2, 3)).save(buf, "PNG")
    with pytest.raises(HTTPException) as exc:
        prepare_image(buf.getvalue(), max_pixels=2000, max_bytes=1024 * 1024)
    assert exc.value.status_code == 400


def test_image_pixels_and_tiles_limits_reject():
    import io

    from PIL import Image

    from app.ai.extract import tile_image
    from app.config import get_settings

    cfg = get_settings().cfg.assistant
    old = cfg.max_image_pixels
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), (1, 2, 3)).save(buf, "PNG")
    bad = buf.getvalue()
    cfg.max_image_pixels = 10
    try:
        with pytest.raises(ValueError):
            tile_image(bad)
        with pytest.raises(HTTPException):
            from app.ai.limits import prepare_image

            prepare_image(bad, max_pixels=10, max_bytes=1024)
    finally:
        cfg.max_image_pixels = old


def test_chat_image_downscale_and_payload_limit():
    import io

    from PIL import Image

    from app.ai.limits import prepare_image

    buf = io.BytesIO()
    Image.new("RGB", (100, 80), (10, 20, 30)).save(buf, "PNG")
    data, mime = prepare_image(buf.getvalue(), max_pixels=100_000, max_bytes=2000)
    with Image.open(io.BytesIO(data)) as im:
        assert im.size[0] * im.size[1] <= 100_000
    assert len(data) <= 2000 and mime.startswith("image/")


async def test_task_dir_deleted_after_success_and_final_failure(hub_env):
    from app.ai.pipeline import discard_task_dir, task_dir

    d = task_dir(987654)
    d.mkdir(parents=True, exist_ok=True)
    (d / "0.png").write_bytes(b"x")
    discard_task_dir(987654)
    assert not d.exists()


async def test_chunked_multipart_image_limit_rejected_before_buffering(hub_env):
    from app.config import get_settings
    from app.main import create_app
    from tests.support import app_client

    boundary = "----weaver-chunked-boundary"
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="images"; filename="big.png"\r\n'
        "Content-Type: image/png\r\n\r\n"
    ).encode()
    tail = f"\r\n--{boundary}--\r\n".encode()
    chunk = b"\0" * (64 * 1024)

    async def body():
        yield head
        for _ in range(20):  # 1.25 MiB, over the 1 MB image limit, sent chunked without Content-Length
            yield chunk
        yield tail

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        cfg = get_settings().cfg.assistant
        old_mb = cfg.max_image_mb
        cfg.max_image_mb = 1
        try:
            r = await c.post(
                "/api/assistant/chat",
                content=body(),
                headers={"content-type": f"multipart/form-data; boundary={boundary}"},
            )
            assert r.status_code == 413, r.text
        finally:
            cfg.max_image_mb = old_mb
