"""Share Target fallback redirects: no `hm_session` cookie goes to login, any cookie goes to the PWA share page."""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from tests.support import app_client


@pytest.fixture
async def anon(hub_env) -> AsyncIterator[httpx.AsyncClient]:
    from app.main import create_app

    app = create_app()
    async with app.router.lifespan_context(app):
        async with app_client(app, login=None) as c:
            yield c


async def test_share_target_without_cookie_redirects_to_login(anon):
    r = await anon.post("/share-target", data={"url": "https://example.test/song"}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/#/login?next=share"


async def test_share_target_with_any_hm_session_cookie_redirects_to_share(anon):
    for value in ("definitely.forged.token", "expired-or-broken-session"):
        anon.cookies.set("hm_session", value)
        r = await anon.post("/share-target", follow_redirects=False)
        assert r.status_code == 303
        assert r.headers["location"] == "/#/share?fallback=1"
