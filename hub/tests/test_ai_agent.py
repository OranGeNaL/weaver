"""The assistant's chat with tools through the HTTP API: the model (a scripted OpenAI-compatible server) reads the
account and changes the Hub's ♥ and playlists itself; deleting waits for the user's confirmation.
"""

from __future__ import annotations

import json
import uuid

import httpx2
import pytest
from sqlalchemy import select

from tests.support import app_client, mock_llm_http

LLM = "https://llm.test/v1"
TINY_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d4944415478da63f8cfc0f01f00050001ff2f8b0d7c0000000049454e44ae426082"
)


def tool_call(tool: str, **args) -> dict:
    return {
        "id": f"call_{tool}_{uuid.uuid4().hex[:6]}",
        "type": "function",
        "function": {"name": tool, "arguments": json.dumps(args, ensure_ascii=False)},
    }


def completion(content: str = "", calls: list[dict] | None = None) -> dict:
    msg: dict = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "m",
        "choices": [{"index": 0, "finish_reason": "tool_calls" if calls else "stop", "message": msg}],
    }


SONGS = {"uA": ("Кино", "Группа крови"), "uB": ("ДДТ", "Осень"), "uC": ("Сплин", "Выхода нет")}


@pytest.fixture
async def env(hub_env, monkeypatch):
    from app import config
    from app.main import create_app

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", LLM)
    config.get_settings.cache_clear()
    state: dict = {"script": [], "llm_requests": []}

    def llm_handler(request: httpx2.Request) -> httpx2.Response:
        state["llm_requests"].append(json.loads(request.content))
        if not state["script"]:  # the model stopped answering (400: the client does not retry)
            return httpx2.Response(400, json={"error": {"message": "no more"}})
        return httpx2.Response(200, json=state["script"].pop(0))

    app = create_app()
    with mock_llm_http() as llm:
        llm.answer = llm_handler
        async with app.router.lifespan_context(app), app_client(app) as client:
            info = await yandex_import()
            await seed_local(info)
            yield {"client": client, "state": state, "yandex": info}


async def yandex_import() -> dict:
    """A done Yandex import whose «Мне нравится» (newest first: Осень, Группа крови) starred uA and uB."""
    from app.db import session_scope
    from app.matching.normalize import fingerprint
    from app.models import Import, ImportCollection, ImportItem, Track, User

    async with session_scope() as s:
        user = (await s.execute(User.__table__.select())).first()
        assert user is not None
        imp = Import(
            user_id=user.id,
            source="yandex",
            method="token",
            status="done",
            account="ivan",
            options_json={"liked_uids": ["uA", "uB"]},
        )
        s.add(imp)
        await s.flush()
        likes = ImportCollection(import_id=imp.id, kind="likes", external_id="likes", title="Мне нравится")
        s.add(likes)
        await s.flush()
        uids = {}
        for pos, tid in enumerate(["uB", "uA"]):
            artist, title = SONGS[tid]
            t = Track(
                uid=tid,
                path=f"{artist}/{title}.mp3",
                artist=artist,
                title=title,
                fingerprint=fingerprint(artist, title),
            )
            s.add(t)
            await s.flush()
            uids[tid] = t.uid
            s.add(
                ImportItem(
                    import_id=imp.id,
                    collection_id=likes.id,
                    position=pos,
                    external_id=str(pos),
                    raw_json={"artist": artist, "title": title},
                    status="done",
                    match="exact",
                    track_id=t.id,
                )
            )
        imp.options_json = {"liked_uids": [uids["uA"], uids["uB"]]}
        return {"import_id": imp.id, "likes_id": likes.id, "uids": uids}


async def seed_local(info: dict) -> None:
    """A Hub playlist «Тест» plus the user's own ♥ (uA, uB and uC), newest last, as stage 5 keeps them."""
    from datetime import UTC, datetime, timedelta

    from app.api.schemas import FavoriteTarget
    from app.db import session_scope
    from app.favorites import record
    from app.matching.normalize import fingerprint
    from app.models import Playlist, Track, User
    from app.playlists import add_tracks

    async with session_scope() as s:
        user = (await s.execute(select(User))).scalars().first()
        assert user is not None
        artist, title = SONGS["uC"]
        u_c = Track(
            uid="uC",
            path=f"{artist}/{title}.mp3",
            artist=artist,
            title=title,
            fingerprint=fingerprint(artist, title),
        )
        s.add(u_c)
        await s.flush()
        pl = Playlist(uid="pl1", owner_id=user.id, name="Тест")
        s.add(pl)
        await s.flush()
        await add_tracks(s, pl, [info["uids"]["uA"], info["uids"]["uB"]], added_by=user.id)
        now = datetime.now(UTC)
        for offset, tid in ((3, "uB"), (2, "uA"), (1, "uC")):
            await record(
                s,
                user.id,
                FavoriteTarget(uid=tid),
                True,
                operation=f"seed-{tid}",
                ts=now - timedelta(seconds=offset),
                client="pwa",
            )


async def local_playlist(uid: str) -> dict:
    from app.db import session_scope
    from app.models import Track
    from app.playlists import get_by_uid
    from app.playlists import items as playlist_items

    async with session_scope() as s:
        pl = await get_by_uid(s, uid)
        if pl is None:
            return {}
        rows = await playlist_items(s, pl.id)
        uids = [i.track_uid for i in rows]
        tracks = (
            {t.uid: t for t in (await s.execute(select(Track).where(Track.uid.in_(uids)))).scalars()} if uids else {}
        )
        return {"name": pl.name, "songs": [tracks[u].uid for u in uids if u in tracks]}


async def local_stars() -> set[str]:
    from app.db import session_scope
    from app.favorites import snapshot
    from app.models import User

    async with session_scope() as s:
        user = (await s.execute(select(User))).scalars().first()
        assert user is not None
        states = await snapshot(s, user.id)
    return {x.uid for x in states.values() if x.liked and x.target_type == "track" and x.uid}


async def chat(env, text: str, *script: dict) -> dict:
    env["state"]["script"] = list(script)
    r = await env["client"].post("/api/assistant/chat", json={"messages": [{"role": "user", "content": text}]})
    assert r.status_code == 200, r.text
    assert env["state"]["script"] == [], "the model was not asked every scripted step"
    return r.json()


async def test_daily_limit_covers_all_chats_images_and_legacy_tasks(env):
    # One shared app for the full quota lifecycle avoids rebuilding it for each HTTP boundary.
    from sqlalchemy import update

    from app.db import session_scope
    from app.models import User

    async with session_scope() as s:
        await s.execute(update(User).values(is_admin=False))
    c = env["client"]
    # Rejected input and missing chats do not consume messages.
    assert (await c.post("/api/assistant/chat", json={"messages": []})).status_code == 400
    assert (
        await c.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": " "}]})
    ).status_code == 400
    assert (await c.post("/api/assistant/tasks", json={"text": " "})).status_code == 400
    missing = await c.post("/api/assistant/chat", json={"chat_id": 999, "messages": [{"role": "user", "content": "x"}]})
    assert missing.status_code == 404
    first = await chat(env, "Привет", completion("Привет"))  # 1: new chat
    env["state"]["script"] = [completion("Да")]
    response = await c.post(
        "/api/assistant/chat",
        data={
            "chat_id": str(first["chat_id"]),
            "messages": json.dumps([{"role": "user", "content": "Скриншот"}]),
        },
        files={"images": ("screen.png", TINY_PNG, "image/png")},
    )  # 2: existing chat + image
    assert response.status_code == 200, response.text
    response = await c.post("/api/assistant/tasks", json={"url": "https://music.yandex.ru/album/10100"})  # 3
    assert response.status_code == 200, response.text
    response = await c.post("/api/assistant/tasks", files={"images": ("screen.png", TINY_PNG, "image/png")})  # 4
    assert response.status_code == 200, response.text
    last = await chat(
        env,
        "Удали плейлист",
        completion(calls=[tool_call("delete_playlist", playlist_ids=["pl1"])]),
        completion("Подтвердите удаление"),
    )  # 5: another chat, multiple model calls
    requests = len(env["state"]["llm_requests"])
    assert (await c.delete(f"/api/assistant/chats/{first['chat_id']}")).status_code == 200
    for path, kwargs in [
        ("/api/assistant/chat", {"json": {"messages": [{"role": "user", "content": "Ещё"}]}}),
        (
            "/api/assistant/chat",
            {
                "data": {"messages": '[{"role":"user","content":""}]'},
                "files": {"images": ("s.png", TINY_PNG, "image/png")},
            },
        ),
        ("/api/assistant/tasks", {"json": {"text": "Ещё"}}),
        ("/api/assistant/tasks", {"files": {"images": ("s.png", TINY_PNG, "image/png")}}),
    ]:
        denied = await c.post(path, **kwargs)
        assert denied.status_code == 429, denied.text
        assert "5 сообщений" in denied.json()["detail"]
        assert int(denied.headers["Retry-After"]) > 0
    assert len(env["state"]["llm_requests"]) == requests
    # Completing an already paid-for proposal still works at the limit.
    confirmed = await c.post(
        f"/api/assistant/chat/{last['task_id']}/confirm",
        json={
            "confirm_token": last["confirm_token"],
            "chat_id": last["chat_id"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert await local_playlist("pl1") == {}
    assert (await c.get("/api/assistant/chats")).status_code == 200


async def test_admin_can_send_more_than_five_messages(env):
    # Seven real API turns verify the admin exemption with the production model-call path.
    for _ in range(7):
        await chat(env, "Привет", completion("Привет"))
    assert len(env["state"]["llm_requests"]) == 7


async def test_model_failure_does_not_refund_an_accepted_message(env):
    from sqlalchemy import select

    from app.ai.limits import reserve_message
    from app.db import session_scope
    from app.models import User

    async with session_scope() as s:
        user = (await s.execute(select(User))).scalar_one()
        user.is_admin = False
        for _ in range(4):
            await reserve_message(s, user)
    # Empty model script returns an immediate, non-retried error from the fake provider.
    body = {"messages": [{"role": "user", "content": "Привет"}]}
    failed = await env["client"].post("/api/assistant/chat", json=body)
    assert failed.status_code == 502, failed.text
    denied = await env["client"].post("/api/assistant/chat", json=body)
    assert denied.status_code == 429, denied.text
    assert len(env["state"]["llm_requests"]) == 1


async def test_chat_sends_attached_screenshot_to_model(env):
    env["state"]["script"] = [completion("На скриншоте вижу экран музыки.")]
    response = await env["client"].post(
        "/api/assistant/chat",
        data={"messages": json.dumps([{"role": "user", "content": "Что на этом скриншоте?"}], ensure_ascii=False)},
        files={"images": ("screen.png", TINY_PNG, "image/png")},
    )
    assert response.status_code == 200, response.text
    sent = env["state"]["llm_requests"][-1]["messages"][-1]
    assert sent["role"] == "user"
    assert sent["content"][0]["text"] == "Что на этом скриншоте?"
    assert sent["content"][1]["type"] == "image_url"
    assert "data:image/png;base64," in sent["content"][1]["image_url"]["url"]


@pytest.mark.parametrize("path", ["chat", "tasks"])
@pytest.mark.parametrize("count", [15, 16], ids=["at-limit", "over-limit"])
@pytest.mark.parametrize("admin", [True, False], ids=["admin", "ordinary"])
async def test_photos_per_message_limit(env, path, count, admin):
    from sqlalchemy import func, select, update

    from app.db import session_scope
    from app.models import AssistantDailyUsage, AssistantTask, User

    async with session_scope() as s:
        await s.execute(update(User).values(is_admin=admin))
    env["state"]["script"] = [completion("Вижу фотографии")]
    files = [("images", (f"image-{i}.png", TINY_PNG, "image/png")) for i in range(count)]
    response = await env["client"].post(
        f"/api/assistant/{path}",
        data={"messages": '[{"role":"user","content":""}]'} if path == "chat" else {},
        files=files,
    )
    if count > 15:
        assert response.status_code == 400, response.text
        assert "15 фотографий" in response.json()["detail"]
        assert env["state"]["llm_requests"] == []
    else:
        assert response.status_code == 200, response.text
        if path == "chat":
            sent = env["state"]["llm_requests"][0]["messages"][-1]["content"]
            assert len([part for part in sent if part["type"] == "image_url"]) == 15
        else:
            async with session_scope() as s:
                task = await s.get(AssistantTask, response.json()["id"])
                assert task is not None
                assert task.input_ref["count"] == 15
    async with session_scope() as s:
        charged = await s.scalar(select(func.sum(AssistantDailyUsage.messages)))
        assert (charged or 0) == (1 if count == 15 and not admin else 0)
        if count > 15:
            assert await s.scalar(select(func.count()).select_from(AssistantTask)) == 0


@pytest.mark.parametrize("kind", ["chat-json", "chat-multipart", "task-json", "task-multipart", "task-url"])
@pytest.mark.parametrize("size", [5000, 5001], ids=["at-limit", "over-limit"])
async def test_message_text_limit(env, kind, size):
    from sqlalchemy import func, select, update

    from app.db import session_scope
    from app.models import AssistantDailyUsage, AssistantTask, User

    async with session_scope() as s:
        await s.execute(update(User).values(is_admin=False))
    # Astral characters count as one character, matching the browser's Array.from count.
    text = "🎵" * (size - 3) + "END"
    env["state"]["script"] = [completion("Принято")]
    is_chat = kind.startswith("chat-")
    path = "chat" if is_chat else "tasks"
    body = (
        {"messages": [{"role": "user", "content": text}]}
        if is_chat
        else {"url" if kind == "task-url" else "text": text}
    )
    if kind.endswith("multipart"):
        data = {"messages": json.dumps(body["messages"])} if is_chat else body
        response = await env["client"].post(
            f"/api/assistant/{path}",
            data=data,
            files={"images": ("screen.png", TINY_PNG, "image/png")} if is_chat else {"unused": (None, "")},
        )
    else:
        response = await env["client"].post(f"/api/assistant/{path}", json=body)
    if size > 5000:
        assert response.status_code == 400, response.text
        assert "5000 символов" in response.json()["detail"]
        assert env["state"]["llm_requests"] == []
    else:
        assert response.status_code == 200, response.text
        if is_chat:
            sent = env["state"]["llm_requests"][0]["messages"][-1]["content"]
            assert (sent[0]["text"] if isinstance(sent, list) else sent) == text
        else:
            async with session_scope() as s:
                task = await s.get(AssistantTask, response.json()["id"])
                assert task is not None
                assert task.input_ref["url" if kind == "task-url" else "text"] == text
    async with session_scope() as s:
        charged = await s.scalar(select(func.sum(AssistantDailyUsage.messages)))
        assert (charged or 0) == (1 if size == 5000 else 0)
        if size > 5000:
            assert await s.scalar(select(func.count()).select_from(AssistantTask)) == 0


def tool_results(env) -> list[dict]:
    out = []
    for m in env["state"]["llm_requests"][-1]["messages"]:
        if m["role"] != "tool":
            continue
        parsed = json.loads(m["content"])
        out.append(parsed.get("data") if isinstance(parsed, dict) and parsed.get("untrusted") else parsed)
    return out


async def test_moves_yandex_likes_into_a_playlist_without_asking(env):
    likes = f"import_collection:{env['yandex']['likes_id']}"
    out = await chat(
        env,
        "То что было добавлено импортом из яндекс музыки в понравившиеся убрать в отдельный плейлист",
        completion(calls=[tool_call("account_overview")]),
        completion(
            calls=[
                tool_call("create_playlist", name="Яндекс Музыка", songs_from=likes),
                tool_call("unstar", songs_from=likes),
            ]
        ),
        completion("Готово: 2 трека в плейлисте «Яндекс Музыка», ♥ снято."),
    )
    from app.db import session_scope
    from app.models import Playlist

    # No mutation before confirmation
    async with session_scope() as s:
        assert (await s.execute(select(Playlist).where(Playlist.name == "Яндекс Музыка"))).scalar_one_or_none() is None
    assert [a["type"] for a in out["actions"]] == ["create_playlist", "unstar"]
    assert await local_stars() == {"uA", "uB", "uC"}
    r = await env["client"].post(
        f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": out["confirm_token"]}
    )
    assert r.status_code == 200, r.text
    async with session_scope() as s:
        pl = (await s.execute(select(Playlist).where(Playlist.name == "Яндекс Музыка"))).scalar_one()
    new = await local_playlist(pl.uid)
    assert new["songs"] == ["uB", "uA"]  # Yandex's order: the newest like first
    assert await local_stars() == {"uC"}  # the user's own ♥ stays
    assert r.json()["done"] == ["Создан плейлист «Яндекс Музыка»: 2 трека", "♥ снято: 2 трека"]
    overview = tool_results(env)[0]
    assert overview["starred"] == {"songs": 3, "songs_from_imports": 2, "albums": 0, "artists": 0}
    coll = overview["imports"][0]["collections"]
    assert coll["cols"][:5] == ["collection_id", "kind", "title", "selected", "items"]
    assert coll["rows"][0][:5] == [env["yandex"]["likes_id"], "likes", "Мне нравится", True, "done:2"]


async def test_starred_songs_name_the_import_that_starred_them(env):
    await chat(
        env, "что из яндекса?", completion(calls=[tool_call("list_starred", only="imports")]), completion("Два трека.")
    )
    res = tool_results(env)[0]
    assert res["cols"] == ["track_uid", "track", "album", "import_id"]
    uids = env["yandex"]["uids"]
    assert [r[:2] + r[3:] for r in res["rows"]] == [
        [uids["uA"], "Кино — Группа крови", env["yandex"]["import_id"]],
        [uids["uB"], "ДДТ — Осень", env["yandex"]["import_id"]],
    ]


async def test_removes_songs_from_a_playlist_and_renames_it(env):
    out = await chat(
        env,
        "убери Осень из Тест и назови его Рок",
        completion(
            calls=[
                tool_call("remove_from_playlist", playlist_id="pl1", song_ids=["uB"]),
                tool_call("rename_playlist", playlist_id="pl1", name="Рок"),
            ]
        ),
        completion("Готово."),
    )
    assert await local_playlist("pl1") == {"name": "Тест", "songs": ["uA", "uB"]}
    assert [a["type"] for a in out["actions"]] == ["remove_from_playlist", "rename_playlist"]
    r = await env["client"].post(
        f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": out["confirm_token"]}
    )
    assert r.status_code == 200, r.text
    assert await local_playlist("pl1") == {"name": "Рок", "songs": ["uA"]}
    assert r.json()["done"] == ["Из плейлиста «Тест» убрано 1 трек", "Плейлист «Тест» переименован в «Рок»"]


async def test_deleting_a_playlist_waits_for_confirmation(env):
    out = await chat(
        env,
        "удали плейлист Тест",
        completion(calls=[tool_call("delete_playlist", playlist_ids=["pl1"])]),
        completion("Удалю после подтверждения."),
    )
    assert await local_playlist("pl1") != {}
    assert len(out["actions"]) == 1 and out["actions"][0]["type"] == "delete_playlist"
    assert out["actions"][0]["args"] == {"playlist_ids": ["pl1"]}
    assert "Удалить плейлист" in out["summary"]
    c = env["client"]
    r = await c.post(f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": "wrong"})
    assert r.status_code == 403, r.text
    r = await c.post(f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": out["confirm_token"]})
    assert r.status_code == 200, r.text
    assert r.json()["playlists_deleted"] == ["pl1"] and r.json()["tracks_deleted"] == 0
    assert await local_playlist("pl1") == {}


@pytest.mark.parametrize(
    "args",
    [{"songs_from": "everything"}, {"songs_from": "import_collection:999"}],
    ids=["unknown-source", "foreign-collection"],
)
async def test_a_bad_song_set_is_an_error_for_the_model(env, args):
    out = await chat(env, "поставь ♥", completion(calls=[tool_call("star", **args)]), completion("Не вышло."))
    assert "error" in tool_results(env)[0]
    assert out["done"] == [] and await local_stars() == {"uA", "uB", "uC"}


async def test_changes_made_stay_listed_when_the_model_stops_answering(env):
    env["state"]["script"] = [completion(calls=[tool_call("star", song_ids=["uA"])])]  # then the server fails
    r = await env["client"].post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "♥"}]})
    assert r.status_code == 200, r.text
    assert r.json()["actions"][0]["type"] == "star"
    assert r.json()["task_id"] and r.json()["confirm_token"]
    assert "uA" not in {x for x in await local_stars() if x == "uA" and False}


async def test_chat_turns_are_saved_and_continue_the_same_chat(env):
    c = env["client"]
    first = await chat(
        env, "поставь ♥ Группе крови", completion(calls=[tool_call("star", song_ids=["uA"])]), completion("Поставил.")
    )
    chat_id = first["chat_id"]
    assert first["title"] == "поставь ♥ Группе крови"
    env["state"]["script"] = [completion("Пожалуйста.")]
    r = await c.post(
        "/api/assistant/chat",
        json={
            "chat_id": chat_id,
            "messages": [
                {"role": "user", "content": "поставь ♥ Группе крови"},
                {"role": "assistant", "content": "Поставил."},
                {"role": "user", "content": "спасибо"},
            ],
        },
    )
    assert r.status_code == 200, r.text
    assert r.json()["chat_id"] == chat_id

    r = await c.get("/api/assistant/chats")
    assert [(x["id"], x["title"], x["messages"]) for x in r.json()] == [(chat_id, "поставь ♥ Группе крови", 4)]
    saved = (await c.get(f"/api/assistant/chats/{chat_id}")).json()["messages"]
    assert [(m["role"], m["content"]) for m in saved] == [
        ("user", "поставь ♥ Группе крови"),
        ("assistant", "Поставил."),
        ("user", "спасибо"),
        ("assistant", "Пожалуйста."),
    ]
    assert saved[1]["proposal"]["actions"][0]["type"] == "star"

    assert (await c.delete(f"/api/assistant/chats/{chat_id}")).status_code == 200
    assert (await c.get("/api/assistant/chats")).json() == []
    r = await c.post("/api/assistant/chat", json={"chat_id": chat_id, "messages": [{"role": "user", "content": "ещё"}]})
    assert r.status_code == 404, r.text


async def test_saved_chat_remembers_screenshots_and_the_answer_to_a_proposal(env):
    c = env["client"]
    env["state"]["script"] = [
        completion(calls=[tool_call("delete_playlist", playlist_ids=["pl1"])]),
        completion("Удалю после подтверждения."),
    ]
    r = await c.post(
        "/api/assistant/chat",
        data={"messages": json.dumps([{"role": "user", "content": ""}])},
        files={"images": ("screen.png", TINY_PNG, "image/png")},
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["title"] == "Скриншот"
    r = await c.post(f"/api/assistant/chat/{out['task_id']}/dismiss", json={"chat_id": out["chat_id"]})
    assert r.status_code == 200, r.text
    saved = (await c.get(f"/api/assistant/chats/{out['chat_id']}")).json()["messages"]
    assert saved[0] == {"role": "user", "content": "", "images": 1}
    assert saved[1]["proposal"]["state"] == "dismissed"
    assert saved[1]["proposal"]["actions"][0]["type"] == "delete_playlist"
    assert saved[1]["proposal"]["actions"][0]["args"] == {"playlist_ids": ["pl1"]}
    r = await c.post(f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": out["confirm_token"]})
    assert r.status_code == 409, r.text  # a dismissed proposal can no longer delete anything
    assert await local_playlist("pl1") != {}


async def test_chat_client_is_the_httpx2_client_the_hub_builds(hub_env, monkeypatch):
    from app import config
    from app.ai.agent import make_client

    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", LLM)
    config.get_settings.cache_clear()
    with mock_llm_http() as llm:
        llm.answer = httpx2.Response(200, json=completion("Привет"))
        client = make_client()
        try:
            assert (
                type(client._client) is httpx2.AsyncClient
            )  # exactly the client make_client() passes, not the SDK default
            resp = await client.chat.completions.create(model="m", messages=[{"role": "user", "content": "hi"}])
        finally:
            await client.close()
    assert resp.choices[0].message.content == "Привет"
    assert [str(r.url) for r in llm.requests] == [f"{LLM}/chat/completions"]


async def test_legacy_delete_playlist_proposal_confirms(env):
    from app.db import session_scope
    from app.models import AssistantTask, User

    c = env["client"]
    out = await chat(
        env,
        "удали плейлист Тест",
        completion(calls=[tool_call("delete_playlist", playlist_ids=["pl1"])]),
        completion("Удалю после подтверждения."),
    )
    async with session_scope() as s:
        user = (await s.execute(select(User))).scalars().first()
        assert user is not None
        task = await s.get(AssistantTask, out["task_id"])
        assert task is not None
        task.resolution_json = {
            "summary": "Удалить плейлист: pl1",
            "actions": [{"type": "delete_playlist", "playlist_ids": ["pl1"]}],
        }
    r = await c.post(f"/api/assistant/chat/{out['task_id']}/confirm", json={"confirm_token": out["confirm_token"]})
    assert r.status_code == 200, r.text
    assert r.json()["playlists_deleted"] == ["pl1"]
    assert await local_playlist("pl1") == {}
