"""TTL cache for catalog/search responses in the `catalog_cache` table."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.db import session_scope
from app.models import CatalogCache, utcnow


async def cache_get(key: str) -> Any | None:
    async with session_scope() as s:
        row = await s.get(CatalogCache, key)
        if row is None:
            return None
        if row.fetched_at + timedelta(seconds=row.ttl_s) < utcnow():
            return None
        return row.payload_json.get("v")


async def cache_set(key: str, value: Any, ttl_s: int) -> None:
    # upsert: concurrent producers of the same key (e.g. gathered page fetches) must not collide
    row = {"key": key, "payload_json": {"v": value}, "ttl_s": ttl_s, "fetched_at": utcnow()}
    stmt = insert(CatalogCache).values(**row)
    stmt = stmt.on_conflict_do_update(
        index_elements=[CatalogCache.key], set_={k: stmt.excluded[k] for k in row if k != "key"}
    )
    async with session_scope() as session:
        await session.execute(stmt)


async def cache_set_many(values: dict[str, Any], ttl_s: int) -> None:
    """Several keys in one transaction (`cache_set` each)."""
    if not values:
        return
    now = utcnow()
    rows = [{"key": k, "payload_json": {"v": v}, "ttl_s": ttl_s, "fetched_at": now} for k, v in values.items()]
    stmt = insert(CatalogCache)
    stmt = stmt.on_conflict_do_update(
        index_elements=[CatalogCache.key], set_={k: stmt.excluded[k] for k in ("payload_json", "ttl_s", "fetched_at")}
    )
    async with session_scope() as session:
        await session.execute(stmt, rows)


async def cache_delete(key: str) -> None:
    async with session_scope() as s:
        await s.execute(delete(CatalogCache).where(CatalogCache.key == key))


def _is_empty(value: Any, is_empty: Callable[[Any], bool] | None) -> bool:
    return is_empty(value) if is_empty is not None else not value


async def cached(
    key: str,
    ttl_s: int,
    producer: Callable[[], Awaitable[Any]],
    *,
    cache_empty: bool = True,
    is_empty: Callable[[Any], bool] | None = None,
) -> Any:
    """Return the cached JSON-able value or produce, store and return it. None results are not cached.

    With `cache_empty=False` an empty result (by default falsy: `[]`/`{}`; or `is_empty(value)`) is not stored,
    and a previously cached empty value is treated as a miss and evicted — this self-heals old poisoned entries.
    Other callers keep the default `cache_empty=True` behaviour.
    """
    hit = await cache_get(key)
    if hit is not None:
        if cache_empty or not _is_empty(hit, is_empty):
            return hit
        await cache_delete(key)
    value = await producer()
    if value is not None and (cache_empty or not _is_empty(value, is_empty)):
        await cache_set(key, value, ttl_s)
    return value


async def cache_purge_expired() -> int:
    async with session_scope() as s:
        rows = (await s.execute(select(CatalogCache.key, CatalogCache.fetched_at, CatalogCache.ttl_s))).all()
        now = utcnow()
        dead = [k for k, at, ttl in rows if at + timedelta(seconds=ttl) < now]
        if dead:
            await s.execute(delete(CatalogCache).where(CatalogCache.key.in_(dead)))
        return len(dead)
