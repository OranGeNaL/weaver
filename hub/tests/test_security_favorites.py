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


async def test_mismatched_album_and_artist_ref_uid_rejected(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import Album, Artist, FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            a1 = Album(uid=str(uuid.uuid4()), title="One", album_artist="A", deezer_album_id="10")
            a2 = Album(uid=str(uuid.uuid4()), title="Two", album_artist="B", deezer_album_id="20")
            r1 = Artist(uid=str(uuid.uuid4()), name="Artist One", name_norm="artist one")
            r2 = Artist(uid=str(uuid.uuid4()), name="Artist Two", name_norm="artist two")
            s.add_all([a1, a2, r1, r2])
            await s.flush()
            s.add(
                FavoriteSubject(
                    target_type="artist",
                    canonical_key="ref:dz:1",
                    ref="dz:1",
                    uid=r1.uid,
                    aliases=["ref:dz:1", f"uid:{r1.uid}"],
                    data={},
                )
            )
            album_bad = a2.uid
            album_ok = a1.uid
            artist_bad = r2.uid
            artist_ok = r1.uid
        r = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "album", "ref": "dz:10", "uid": album_bad}]},
        )
        assert r.status_code == 422
        r = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "album", "ref": "dz:10", "uid": album_ok}]},
        )
        assert r.status_code == 200, r.text
        r = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "artist", "ref": "dz:1", "uid": artist_bad}]},
        )
        assert r.status_code == 422
        r = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "artist", "ref": "dz:1", "uid": artist_ok}]},
        )
        assert r.status_code == 200, r.text


async def test_events_do_not_merge_subjects(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            s.add_all(
                [
                    FavoriteSubject(
                        target_type="track",
                        canonical_key="ref:dz:1",
                        ref="dz:1",
                        uid=str(uuid.uuid4()),
                        aliases=["ref:dz:1"],
                        data={},
                    ),
                    FavoriteSubject(
                        target_type="track",
                        canonical_key="ref:dz:2",
                        ref="dz:2",
                        uid=str(uuid.uuid4()),
                        aliases=["ref:dz:2"],
                        data={},
                    ),
                ]
            )
        r = await c.post("/api/star", json={"targets": [{"ref": "dz:1"}], "event_id": "one"})
        assert r.status_code == 200, r.text
        async with session_scope() as s:
            rows = list((await s.execute(select(FavoriteSubject))).scalars())
        assert len(rows) == 2 and {r.ref for r in rows} == {"dz:1", "dz:2"}


async def test_user_target_data_not_written_to_global_subject(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        r = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "album", "ref": "dz:77", "target_data": {"title": "EVIL"}}]},
        )
        assert r.status_code == 200, r.text
        async with session_scope() as s:
            subj = (await s.execute(select(FavoriteSubject))).scalar_one()
            assert "EVIL" not in str(subj.data)


async def test_library_self_ref_like_unlike_reuses_canonical_subject(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject, PlayEvent, Track

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        uid = str(uuid.uuid4())
        async with session_scope() as s:
            s.add(Track(uid=uid, path="1.mp3", artist="A", title="B", fingerprint="a|b", deezer_track_id="1"))
            s.add(
                FavoriteSubject(
                    target_type="track",
                    canonical_key="ref:dz:1",
                    ref="dz:1",
                    uid=uid,
                    aliases=["ref:dz:1", f"uid:{uid}"],
                    data={"title": "Trusted"},
                )
            )
        for event_id, unstar in (("lib-like", False), ("lib-unlike", True)):
            r = await c.post(
                "/api/star",
                json={
                    "targets": [{"ref": f"lib:{uid}", "uid": uid}],
                    "event_id": event_id,
                    "unstar": unstar,
                },
            )
            assert r.status_code == 200, r.text
        async with session_scope() as s:
            subjects = list((await s.execute(select(FavoriteSubject))).scalars())
            events = list((await s.execute(select(PlayEvent).order_by(PlayEvent.id))).scalars())
        assert len(subjects) == 1
        subject = subjects[0]
        assert (subject.ref, subject.uid) == ("dz:1", uid)
        assert subject.aliases == ["ref:dz:1", f"uid:{uid}"]
        assert subject.data == {"title": "Trusted"}
        assert [(e.kind, e.ref, e.track_uid) for e in events] == [
            ("like", f"lib:{uid}", uid),
            ("unlike", f"lib:{uid}", uid),
        ]


async def test_library_self_ref_reuses_hm_canonical_subject(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        uid = str(uuid.uuid4())
        async with session_scope() as s:
            s.add(
                FavoriteSubject(
                    target_type="track",
                    canonical_key="ref:hm:42",
                    ref="hm:42",
                    uid=uid,
                    aliases=["ref:hm:42", f"uid:{uid}"],
                    data={},
                )
            )
        r = await c.post(
            "/api/star",
            json={"targets": [{"ref": f"lib:{uid}", "uid": uid}], "event_id": "hm-lib"},
        )
        assert r.status_code == 200, r.text
        async with session_scope() as s:
            rows = list((await s.execute(select(FavoriteSubject))).scalars())
        assert len(rows) == 1 and rows[0].ref == "hm:42" and rows[0].uid == uid


async def test_mismatched_track_pair_rejected_and_subject_not_mutated(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import FavoriteSubject, PlayEvent, Track

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        u1, u2 = str(uuid.uuid4()), str(uuid.uuid4())
        async with session_scope() as s:
            s.add(Track(uid=u1, path="1.mp3", artist="A", title="B", fingerprint="a|b", deezer_track_id="1"))
            s.add(Track(uid=u2, path="2.mp3", artist="C", title="D", fingerprint="c|d", deezer_track_id="2"))
            s.add(
                FavoriteSubject(
                    target_type="track",
                    canonical_key="ref:dz:1",
                    ref="dz:1",
                    uid=u1,
                    aliases=["ref:dz:1", f"uid:{u1}"],
                    data={"title": "Trusted"},
                )
            )
        r = await c.post("/api/star", json={"targets": [{"ref": "dz:1", "uid": u2}]})
        assert r.status_code == 422
        r = await c.post("/api/star", json={"targets": [{"ref": f"lib:{u2}", "uid": u1}]})
        assert r.status_code == 422
        async with session_scope() as s:
            subjects = list((await s.execute(select(FavoriteSubject))).scalars())
            events = list((await s.execute(select(PlayEvent))).scalars())
        assert len(subjects) == 1
        subject = subjects[0]
        assert (subject.ref, subject.uid, subject.aliases, subject.data) == (
            "dz:1",
            u1,
            ["ref:dz:1", f"uid:{u1}"],
            {"title": "Trusted"},
        )
        assert events == []


async def test_album_consistent_and_mismatched_pairs(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import Album, FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            a1 = Album(uid=str(uuid.uuid4()), title="One", album_artist="A", deezer_album_id="10")
            a2 = Album(uid=str(uuid.uuid4()), title="Two", album_artist="B", deezer_album_id="20")
            s.add_all([a1, a2])
            await s.flush()
            a1_uid, a2_uid = a1.uid, a2.uid
        ok = await c.post("/api/star", json={"targets": [{"target_type": "album", "ref": "dz:10", "uid": a1_uid}]})
        assert ok.status_code == 200, ok.text
        lib_ok = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "album", "ref": f"lib:{a1_uid}", "uid": a1_uid}], "event_id": "lib-a"},
        )
        assert lib_ok.status_code == 200, lib_ok.text
        bad = await c.post("/api/star", json={"targets": [{"target_type": "album", "ref": "dz:10", "uid": a2_uid}]})
        assert bad.status_code == 422
        missing = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "album", "ref": "dz:10", "uid": str(uuid.uuid4())}]},
        )
        assert missing.status_code == 422
        async with session_scope() as s:
            rows = list((await s.execute(select(FavoriteSubject))).scalars())
        assert len(rows) == 1 and (rows[0].ref, rows[0].uid) == ("dz:10", a1_uid)


async def test_artist_consistent_and_mismatched_pairs(hub_env):
    from app.db import session_scope
    from app.main import create_app
    from app.models import Artist, FavoriteSubject

    app = create_app()
    async with app.router.lifespan_context(app), app_client(app) as c:
        async with session_scope() as s:
            r1 = Artist(uid=str(uuid.uuid4()), name="Artist One", name_norm="artist one")
            r2 = Artist(uid=str(uuid.uuid4()), name="Artist Two", name_norm="artist two")
            s.add_all([r1, r2])
            await s.flush()
            r1_uid, r2_uid = r1.uid, r2.uid
            s.add(
                FavoriteSubject(
                    target_type="artist",
                    canonical_key="ref:dz:1",
                    ref="dz:1",
                    uid=r1.uid,
                    aliases=["ref:dz:1", f"uid:{r1.uid}"],
                    data={},
                )
            )
        ok = await c.post("/api/star", json={"targets": [{"target_type": "artist", "ref": "dz:1", "uid": r1_uid}]})
        assert ok.status_code == 200, ok.text
        lib_ok = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "artist", "ref": f"lib:{r1_uid}", "uid": r1_uid}], "event_id": "lib-art"},
        )
        assert lib_ok.status_code == 200, lib_ok.text
        # A catalog ref that no canonical row/alias maps to the artist must not be accepted.
        unmapped = await c.post(
            "/api/star", json={"targets": [{"target_type": "artist", "ref": "dz:9", "uid": r2_uid}]}
        )
        assert unmapped.status_code == 422
        bad = await c.post("/api/star", json={"targets": [{"target_type": "artist", "ref": "dz:1", "uid": r2_uid}]})
        assert bad.status_code == 422
        missing = await c.post(
            "/api/star",
            json={"targets": [{"target_type": "artist", "ref": f"lib:{r1_uid}", "uid": str(uuid.uuid4())}]},
        )
        assert missing.status_code == 422
        async with session_scope() as s:
            rows = list((await s.execute(select(FavoriteSubject))).scalars())
        assert len(rows) == 1 and (rows[0].ref, rows[0].uid) == ("dz:1", r1_uid)


async def test_remember_does_not_overwrite_global_subject_with_target_data(hub_env):
    from app.api.schemas import FavoriteTarget
    from app.db import session_scope
    from app.favorites import remember
    from app.models import FavoriteSubject

    async with session_scope() as s:
        uid = str(uuid.uuid4())
        s.add(
            FavoriteSubject(
                target_type="track",
                canonical_key="ref:dz:1",
                ref="dz:1",
                uid=uid,
                aliases=["ref:dz:1", f"uid:{uid}"],
                data={"title": "Trusted"},
            )
        )
        await s.flush()
        row = await remember(
            s,
            FavoriteTarget(
                ref=f"lib:{uid}",
                uid=uid,
                target_data={"title": "EVIL", "cover_url": "https://evil.test/x.jpg", "ref": "dz:999"},
            ),
        )
        assert (row.ref, row.uid, row.aliases, row.data) == (
            "dz:1",
            uid,
            ["ref:dz:1", f"uid:{uid}"],
            {"title": "Trusted"},
        )
