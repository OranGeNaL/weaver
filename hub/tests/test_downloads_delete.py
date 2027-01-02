"""Deleting unsuccessful downloads: per-item DELETE and clear scope=failed, plus backwards compatibility."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app import db
from app.models import (
    DownloadBatch,
    DownloadItem,
    Import,
    ImportCollection,
    ImportItem,
    Job,
    Mix,
    MixItem,
    PendingPlaylistAdd,
    Track,
    User,
)
from tests.support import app_client


@pytest.fixture
async def env(hub_env):
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app) as client:
            me = (await client.get("/api/auth/me")).json()
            yield {"c": client, "user_id": me["id"]}


async def seed_item(
    user_id: int,
    status: str,
    *,
    with_pending: bool = False,
    track_id: int | None = None,
    extra_job: bool = False,
) -> int:
    async with db.session_scope() as s:
        batch = DownloadBatch(user_id=user_id, origin="search")
        s.add(batch)
        await s.flush()
        item = DownloadItem(
            batch_id=batch.id,
            user_id=user_id,
            status=status,
            query_json={"query": {"artist": "A", "title": f"T-{status}"}, "meta": {}},
            track_id=track_id,
        )
        s.add(item)
        await s.flush()
        if with_pending:
            s.add(PendingPlaylistAdd(playlist_uid="pl-test", user_id=user_id, download_item_id=item.id))
        s.add(Job(kind="download_item", payload_json={"item_id": item.id}, status="queued"))
        if extra_job:
            s.add(Job(kind="other", payload_json={"item_id": item.id}, status="queued"))
        await s.flush()
        return item.id


async def other_user_id() -> int:
    async with db.session_scope() as s:
        u = User(username=f"other-{uuid.uuid4().hex[:8]}")
        s.add(u)
        await s.flush()
        return u.id


async def item_status(item_id: int) -> str | None:
    async with db.session_scope() as s:
        item = await s.get(DownloadItem, item_id)
        return item.status if item is not None else None


async def jobs_count(item_id: int, kind: str | None = None) -> int:
    async with db.session_scope() as session:
        stmt = select(func.count(Job.id)).where(Job.payload_json["item_id"].astext == str(item_id))
        if kind is not None:
            stmt = stmt.where(Job.kind == kind)
        return (await session.execute(stmt)).scalar_one()


async def pending_count(item_id: int) -> int:
    async with db.session_scope() as s:
        return (
            await s.execute(
                select(func.count(PendingPlaylistAdd.id)).where(PendingPlaylistAdd.download_item_id == item_id)
            )
        ).scalar_one()


@pytest.mark.parametrize("status", ["failed", "needs_review", "cancelled"])
async def test_delete_unsuccessful_item(env, status: str):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], status, with_pending=True, extra_job=True)
    assert await jobs_count(item_id, "download_item") == 1
    assert await pending_count(item_id) == 1

    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 200 and r.json() == {"ok": True}, r.text
    assert await item_status(item_id) is None
    assert (await c.get(f"/api/downloads/{item_id}")).status_code == 404
    assert (await c.delete(f"/api/downloads/items/{item_id}")).status_code == 404
    assert await jobs_count(item_id, "download_item") == 0
    assert await jobs_count(item_id, "other") == 1
    assert await pending_count(item_id) == 0


@pytest.mark.parametrize("status", ["queued", "searching", "downloading", "tagging", "importing"])
async def test_delete_active_item_rejected_409(env, status: str):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], status)
    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 409
    assert r.json()["detail"] == "Нельзя удалить активную загрузку"
    assert await item_status(item_id) == status
    assert await jobs_count(item_id, "download_item") == 1


async def test_delete_done_item_rejected_409(env):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "done")
    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 409
    assert r.json()["detail"] == "Нельзя удалить успешную загрузку"
    assert await item_status(item_id) == "done"


async def test_delete_foreign_or_missing_item_404(env):
    c: httpx.AsyncClient = env["c"]
    foreign_owner = await other_user_id()
    foreign_id = await seed_item(foreign_owner, "failed")
    r = await c.delete(f"/api/downloads/items/{foreign_id}")
    assert r.status_code == 404
    assert r.json()["detail"] == "Загрузка не найдена"
    assert await item_status(foreign_id) == "failed"
    assert (await c.delete("/api/downloads/items/999999")).status_code == 404


async def test_clear_failed_scope_removes_only_failed_and_needs_review(env):
    c: httpx.AsyncClient = env["c"]
    uid = env["user_id"]
    foreign_owner = await other_user_id()
    ids = {
        "failed": await seed_item(uid, "failed", with_pending=True),
        "needs_review": await seed_item(uid, "needs_review"),
        "cancelled": await seed_item(uid, "cancelled"),
        "done": await seed_item(uid, "done"),
        "queued": await seed_item(uid, "queued"),
        "foreign": await seed_item(foreign_owner, "failed"),
    }
    r = await c.post("/api/downloads/clear", json={"scope": "failed"})
    assert r.status_code == 200 and r.json() == {"removed": 2}, r.text
    assert await item_status(ids["failed"]) is None
    assert await item_status(ids["needs_review"]) is None
    assert await pending_count(ids["failed"]) == 0
    assert await jobs_count(ids["failed"], "download_item") == 0
    for key in ("cancelled", "done", "queued", "foreign"):
        assert await item_status(ids[key]) is not None
    assert await item_status(ids["cancelled"]) == "cancelled"
    assert await item_status(ids["done"]) == "done"
    assert await item_status(ids["queued"]) == "queued"
    assert await item_status(ids["foreign"]) == "failed"
    assert await jobs_count(ids["cancelled"], "download_item") == 1
    # repeated call removes nothing
    r = await c.post("/api/downloads/clear", json={"scope": "failed"})
    assert r.status_code == 200 and r.json() == {"removed": 0}


async def test_clear_without_scope_is_backwards_compatible(env):
    c: httpx.AsyncClient = env["c"]
    uid = env["user_id"]
    done = await seed_item(uid, "done")
    cancelled = await seed_item(uid, "cancelled")
    anchored = await seed_item(uid, "done", with_pending=True)
    failed = await seed_item(uid, "failed")
    needs_review = await seed_item(uid, "needs_review")
    queued = await seed_item(uid, "queued")

    r = await c.post("/api/downloads/clear")
    assert r.status_code == 200 and r.json() == {"removed": 2}, r.text
    assert await item_status(done) is None
    assert await item_status(cancelled) is None
    # an item still needed as a playlist order anchor stays until its pending add is resolved
    assert await item_status(anchored) == "done"
    assert await item_status(failed) == "failed"
    assert await item_status(needs_review) == "needs_review"
    assert await item_status(queued) == "queued"


async def test_delete_does_not_touch_library_track(env):
    c: httpx.AsyncClient = env["c"]
    async with db.session_scope() as s:
        track = Track(uid=str(uuid.uuid4()), path="a/t.mp3", artist="A", title="T", fingerprint="a|t")
        s.add(track)
        await s.flush()
        track_id = track.id
    item_id = await seed_item(env["user_id"], "cancelled", track_id=track_id)
    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 200, r.text
    async with db.session_scope() as s:
        kept = await s.get(Track, track_id)
        assert kept is not None and kept.uid and kept.path == "a/t.mp3"
        assert await s.get(DownloadItem, item_id) is None


async def test_delete_keeps_import_and_mix_readable_with_null_links(env):
    c: httpx.AsyncClient = env["c"]
    uid = env["user_id"]
    item_id = await seed_item(uid, "failed")
    from app.catalog.models import CatalogTrack

    catalog = CatalogTrack(ref="dz:100", source="dz", id="100", title="T", artist="A")
    async with db.session_scope() as s:
        imp = Import(user_id=uid, source="yandex", method="token", status="preview", mode="economy")
        s.add(imp)
        await s.flush()
        coll = ImportCollection(import_id=imp.id, kind="likes", external_id="likes", title="Мне нравится", position=0)
        s.add(coll)
        await s.flush()
        imp_item = ImportItem(
            import_id=imp.id,
            collection_id=coll.id,
            position=0,
            external_id="1",
            raw_json={"artist": "A", "title": "T"},
            ref="dz:100",
            match="exact",
            status="failed",
            download_item_id=item_id,
        )
        s.add(imp_item)
        mix = Mix(user_id=uid, title="Микс", description="", mode="normal", status="active", stats_json={})
        s.add(mix)
        await s.flush()
        mix_item = MixItem(
            mix_id=mix.id,
            position=0,
            state="active",
            familiar=False,
            ref="dz:100",
            generator="favorites",
            score=0.5,
            features_json={"track": catalog.model_dump(mode="json"), "generators": {"favorites": 1}},
            download_item_id=item_id,
        )
        s.add(mix_item)
        await s.flush()
        import_id, mix_id = imp.id, mix.id
        imp_item_id, mix_item_id = imp_item.id, mix_item.id

    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 200, r.text

    async with db.session_scope() as s:
        it = await s.get(ImportItem, imp_item_id)
        mi = await s.get(MixItem, mix_item_id)
        assert it is not None and it.download_item_id is None and it.status == "failed"
        assert mi is not None and mi.download_item_id is None and mi.state == "active"

    r = await c.get(f"/api/imports/{import_id}")
    assert r.status_code == 200, r.text
    r = await c.get(f"/api/imports/{import_id}/items")
    assert r.status_code == 200, r.text
    rows = r.json()["items"]
    assert len(rows) == 1 and rows[0]["download_item_id"] is None and rows[0]["status"] == "failed"
    r = await c.get(f"/api/mixes/{mix_id}")
    assert r.status_code == 200, r.text
    assert r.json()["total"] == 1


async def test_clear_invalid_scope_rejected_422(env):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "failed")
    r = await c.post("/api/downloads/clear", json={"scope": "everything"})
    assert r.status_code == 422
    assert await item_status(item_id) == "failed"


@pytest.mark.parametrize(
    "body_kwargs", [{"json": {}}, {"content": b"", "headers": {"Content-Type": "application/json"}}]
)
async def test_clear_empty_body_is_backwards_compatible(env, body_kwargs: dict):
    c: httpx.AsyncClient = env["c"]
    uid = env["user_id"]
    done = await seed_item(uid, "done")
    cancelled = await seed_item(uid, "cancelled")
    failed = await seed_item(uid, "failed")

    r = await c.post("/api/downloads/clear", **body_kwargs)
    assert r.status_code == 200 and r.json() == {"removed": 2}, r.text
    assert await item_status(done) is None
    assert await item_status(cancelled) is None
    assert await item_status(failed) == "failed"


async def test_retry_then_delete_sees_active_item_409(env):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "failed")

    r = await c.post(f"/api/downloads/items/{item_id}/retry", json={})
    assert r.status_code == 200 and r.json()["status"] == "queued", r.text

    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 409
    assert r.json()["detail"] == "Нельзя удалить активную загрузку"
    assert await item_status(item_id) == "queued"
    assert await jobs_count(item_id, "download_item") >= 1


async def test_delete_then_retry_is_404_not_500(env):
    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "failed")

    r = await c.delete(f"/api/downloads/items/{item_id}")
    assert r.status_code == 200 and r.json() == {"ok": True}, r.text
    r = await c.post(f"/api/downloads/items/{item_id}/retry", json={})
    assert r.status_code == 404
    assert r.json()["detail"] == "Загрузка не найдена"
    assert await item_status(item_id) is None
    assert await jobs_count(item_id, "download_item") == 0


async def test_delete_waits_for_status_change_and_returns_409(env):
    """A concurrent retry commits `queued` while DELETE is waiting for the row lock."""
    import asyncio

    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "failed")
    async with db.session_scope() as s:
        item = (await s.execute(select(DownloadItem).where(DownloadItem.id == item_id).with_for_update())).scalar_one()
        task = asyncio.create_task(c.delete(f"/api/downloads/items/{item_id}"))
        await asyncio.sleep(0.15)
        item.status = "queued"
    r = await task
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Нельзя удалить активную загрузку"
    assert await item_status(item_id) == "queued"
    assert await jobs_count(item_id, "download_item") >= 1


async def test_retry_waits_for_delete_and_returns_404(env):
    """DELETE commits while retry is waiting for the row lock; retry must not update a missing row."""
    import asyncio

    c: httpx.AsyncClient = env["c"]
    item_id = await seed_item(env["user_id"], "failed")
    async with db.session_scope() as s:
        item = (await s.execute(select(DownloadItem).where(DownloadItem.id == item_id).with_for_update())).scalar_one()
        task = asyncio.create_task(c.post(f"/api/downloads/items/{item_id}/retry", json={}))
        await asyncio.sleep(0.15)
        await s.delete(item)
    r = await task
    assert r.status_code == 404, r.text
    assert r.json()["detail"] == "Загрузка не найдена"
    assert await item_status(item_id) is None


async def test_clear_failed_waits_and_skips_item_that_became_active(env):
    import asyncio

    c: httpx.AsyncClient = env["c"]
    uid = env["user_id"]
    race_id = await seed_item(uid, "failed", with_pending=True)
    other_failed = await seed_item(uid, "failed")
    active = await seed_item(uid, "queued")
    async with db.session_scope() as s:
        item = (await s.execute(select(DownloadItem).where(DownloadItem.id == race_id).with_for_update())).scalar_one()
        task = asyncio.create_task(c.post("/api/downloads/clear", json={"scope": "failed"}))
        await asyncio.sleep(0.15)
        item.status = "queued"
    r = await task
    assert r.status_code == 200 and r.json() == {"removed": 1}, r.text
    assert await item_status(race_id) == "queued"
    assert await jobs_count(race_id, "download_item") >= 1
    assert await pending_count(race_id) == 1
    assert await item_status(other_failed) is None
    assert await item_status(active) == "queued"
