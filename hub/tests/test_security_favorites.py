"""FavoriteSubject integrity and ref/uid consistency security tests."""

from __future__ import annotations

import uuid

from sqlalchemy import func, select

from tests.support import app_client


async def _track(s, uid, dz):
    from app.models import Track

    t = Track(uid=uid, path=f"{uid}.mp3", artist="A", title="B", fingerprint="a|b", deezer_track_id=dz)
    s.add(t)
    return t


async def test_mismatched_ref_uid_rejected_no_subject_mutation(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject, Track

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            u1, u2 = str(uuid.uuid4()), str(uuid.uuid4())
            s.add(Track(uid=u1, path="1.mp3", artist="A", title="B", fingerprint="a|b", deezer_track_id="1"))
            s.add(Track(uid=u2, path="2.mp3", artist="C", title="D", fingerprint="c|d", deezer_track_id="2"))
        r = await c.post("/api/star", json={"targets": [{"ref": "dz:1", "uid": u2}]})
        assert r.status_code in (400, 422)
        async with session_scope() as s:
            assert (await s.execute(select(func.count(FavoriteSubject.id)))).scalar_one() == 0


async def test_matching_ref_uid_accepted_and_target_data_not_global(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject, Track

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            u1 = str(uuid.uuid4())
            s.add(Track(uid=u1, path="1.mp3", artist="A", title="B", fingerprint="a|b", deezer_track_id="1"))
        r = await c.post(
            "/api/star",
            json={"targets": [{"ref": "dz:1", "uid": u1, "target_data": {"title": "EVIL PROMPT"}}]},
        )
        assert r.status_code == 200, r.text
        async with session_scope() as s:
            subj = (await s.execute(select(FavoriteSubject))).scalar_one()
            assert "EVIL PROMPT" not in str(subj.data)
