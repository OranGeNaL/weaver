"""Economy-import listening: play events trigger listened() and queue the waiting import item."""

from __future__ import annotations

from datetime import UTC, datetime

from app.models import DownloadItem, Import, ImportCollection, ImportItem, User
from app.plays import record_events


async def test_play_event_triggers_economy_import_download(hub_env, db_url):
    from app import db

    db.init_engine(db_url)
    try:
        async with db.session_scope() as s:
            user = User(username="listener")
            s.add(user)
            await s.flush()
            imp = Import(user_id=user.id, source="yandex", method="token", status="done")
            s.add(imp)
            await s.flush()
            coll = ImportCollection(import_id=imp.id, kind="likes", external_id="likes", title="likes")
            s.add(coll)
            await s.flush()
            item = ImportItem(
                import_id=imp.id,
                collection_id=coll.id,
                external_id="1",
                ref="dz:123",
                raw_json={"artist": "A", "title": "B"},
                status="waiting",
            )
            s.add(item)
            await s.flush()
            user_id, item_id = user.id, item.id
        async with db.session_scope() as s:
            out = await record_events(
                s,
                user_id,
                [
                    {
                        "event_id": "play-1",
                        "ts": datetime.now(UTC).isoformat(),
                        "kind": "start",
                        "ref": "dz:123",
                        "target_type": "track",
                        "client": "pwa",
                    }
                ],
            )
            assert out.accepted == 1
        async with db.session_scope() as s:
            row = await s.get(ImportItem, item_id)
            assert row is not None and row.status == "queued" and row.download_item_id is not None
            assert await s.get(DownloadItem, row.download_item_id) is not None
    finally:
        await db.dispose()
