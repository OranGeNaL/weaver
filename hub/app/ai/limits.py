"""Assistant message/token/cost budgets and image helpers."""

from __future__ import annotations

import io
import math
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import session_scope
from app.models import AssistantDailyUsage, User, utcnow

DAILY_MESSAGES = 5  # kept for compatibility with older imports
MAX_IMAGES = 15
MAX_MESSAGE_CHARS = 5000


def _day(now: datetime | None = None):
    now = now or utcnow().replace(tzinfo=UTC)
    return now.astimezone(ZoneInfo(get_settings().timezone)).date()


def _retry_after(day, now: datetime) -> int:
    zone = ZoneInfo(get_settings().timezone)
    reset = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC)
    return max(1, math.ceil((reset - now.astimezone(UTC)).total_seconds()))


def validate_message_text(text: str) -> None:
    limit = get_settings().cfg.assistant.max_message_chars
    if len(text) > limit:
        raise HTTPException(400, f"В одном сообщении не больше {limit} символов")


async def reserve_message(session: AsyncSession, user: User) -> None:
    """Atomically consume and commit an accepted request before model work starts."""
    cfg = get_settings().cfg.assistant
    if user.is_admin:
        return
    now = utcnow().replace(tzinfo=UTC)
    day = _day(now)
    usage = AssistantDailyUsage
    stmt = (
        insert(usage)
        .values(user_id=user.id, day=day, messages=1, tokens=0, cost_usd=0)
        .on_conflict_do_update(
            index_elements=[usage.user_id, usage.day],
            set_={"messages": usage.messages + 1},
            where=usage.messages < cfg.daily_messages,
        )
        .returning(usage.messages)
    )
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        raise HTTPException(
            429,
            f"Дневной лимит — {cfg.daily_messages} сообщений ассистенту. Попробуйте завтра: "
            f"лимит обновится в 00:00 ({get_settings().timezone}).",
            headers={"Retry-After": str(_retry_after(day, now))},
        )
    await session.commit()


async def reserve_ai_step(user: User, est_tokens: int = 2000, est_cost: float = 0.01) -> None:
    """Atomically reserves token/cost budget before an LLM or vision call (applies to admins too)."""
    cfg = get_settings().cfg.assistant
    now = utcnow().replace(tzinfo=UTC)
    day = _day(now)
    if est_tokens > cfg.daily_tokens or est_cost > cfg.daily_cost_usd:
        raise HTTPException(
            429,
            "Дневной бюджет ассистента исчерпан.",
            headers={"Retry-After": str(_retry_after(day, now))},
        )
    usage = AssistantDailyUsage
    async with session_scope() as s:
        stmt = (
            insert(usage)
            .values(user_id=user.id, day=day, messages=0, tokens=est_tokens, cost_usd=est_cost)
            .on_conflict_do_update(
                index_elements=[usage.user_id, usage.day],
                set_={"tokens": usage.tokens + est_tokens, "cost_usd": usage.cost_usd + est_cost},
                where=(usage.tokens + est_tokens <= cfg.daily_tokens)
                & (usage.cost_usd + est_cost <= cfg.daily_cost_usd),
            )
            .returning(usage.tokens)
        )
        if (await s.execute(stmt)).scalar_one_or_none() is None:
            raise HTTPException(
                429,
                "Дневной бюджет токенов/стоимости ассистента исчерпан.",
                headers={"Retry-After": str(_retry_after(day, now))},
            )


async def settle_ai_step(user: User, est_tokens: int, est_cost: float, actual_tokens: int, actual_cost: float) -> None:
    """Replaces the reserved estimate with actual usage after a completion."""
    day = _day()
    dt = actual_tokens - est_tokens
    dc = actual_cost - est_cost
    if dt == 0 and dc == 0:
        return
    async with session_scope() as s:
        row = await s.get(AssistantDailyUsage, (user.id, day), with_for_update=True)
        if row is not None:
            row.tokens = max(0, int(row.tokens or 0) + dt)
            row.cost_usd = max(0.0, float(row.cost_usd or 0) + dc)


def prepare_image(data: bytes, *, max_pixels: int, max_bytes: int) -> tuple[bytes, str]:
    """Validates and downscales/compresses a chat image so pixels and payload stay within limits."""
    from PIL import Image, UnidentifiedImageError

    Image.MAX_IMAGE_PIXELS = max_pixels
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                fmt = im.format or "PNG"
                im = im.convert("RGB")
                w, h = im.size
                if w * h > max_pixels:
                    scale = math.sqrt(max_pixels / float(w * h))
                    im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))))
                out = io.BytesIO()
                if len(data) <= max_bytes and fmt in ("PNG", "JPEG", "WEBP"):
                    # still re-encode if pixels were reduced
                    if im.size != (w, h):
                        im.save(out, format="JPEG", quality=85)
                    else:
                        return data, "image/png" if fmt == "PNG" else "image/jpeg"
                else:
                    im.save(out, format="JPEG", quality=85)
                if out.tell() <= max_bytes:
                    return out.getvalue(), "image/jpeg"
                for q in (70, 55, 40, 30):
                    out = io.BytesIO()
                    im.save(out, format="JPEG", quality=q)
                    if out.tell() <= max_bytes:
                        return out.getvalue(), "image/jpeg"
                return out.getvalue(), "image/jpeg"
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as e:
        raise HTTPException(400, f"Некорректное изображение: {e}") from e
