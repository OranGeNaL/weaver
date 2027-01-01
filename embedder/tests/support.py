"""Shared helpers of the embedder tests: synthetic audio and the app with its lifespan."""

import io
import wave
from contextlib import asynccontextmanager

import httpx
import numpy as np

from app.config import Settings
from app.main import create_app
from app.models import FakeModel

SR = 8000


def tone(freq: float, seconds: float = 2.0, amp: float = 0.5, sr: int = SR) -> bytes:
    """A sine as 16-bit mono WAV bytes (no ffmpeg needed to make it; the app decodes it with ffmpeg)."""
    t = np.arange(int(seconds * sr)) / sr
    pcm = (amp * np.sin(2 * np.pi * freq * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


@asynccontextmanager
async def running(settings: Settings, factory=None):
    """The app with its lifespan, an ASGI client and the fake model the factory returns."""
    model = FakeModel()
    app = create_app(settings, factory or (lambda s: model))
    async with app.router.lifespan_context(app):
        headers = {"Authorization": f"Bearer {settings.token}"} if settings.token else {}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://embedder", headers=headers
        ) as c:
            c.app, c.model = app, model
            yield c
