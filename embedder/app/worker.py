"""The model on demand (loaded lazily, unloaded when idle); the same code runs on a CPU-only Linux host."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass

from .config import Settings
from .models import GpuBusy, Model

log = logging.getLogger("embedder.worker")


@dataclass
class Stats:
    songs: int = 0
    seconds_gpu: float = 0.0
    last_rate: float | None = None  # songs per second of model time, last request


class Engine:
    """One model at a time. `state`: idle (not loaded) | loading | ready | error."""

    def __init__(self, settings: Settings, factory: Callable[[Settings], Model], *, name: str):
        self.settings = settings
        self.factory = factory
        # vectors are compared under this name; it does not depend on the device
        self.name = name
        self.model: Model | None = None
        self.state = "idle"
        self.error: str | None = None
        self.last_used = time.monotonic()
        self.stats = Stats()
        self._lock = asyncio.Lock()
        # serializes model calls: requests share one model
        self.busy = asyncio.Lock()

    async def ensure(self) -> Model:
        self.last_used = time.monotonic()
        if self.model:
            return self.model
        async with self._lock:
            if self.model:
                return self.model
            self.state, self.error = "loading", None
            t = time.monotonic()
            try:
                self.model = await asyncio.to_thread(self.factory, self.settings)
            except GpuBusy as e:  # expected while the owner's job holds the card: no traceback every retry
                self.state, self.error = "error", f"{type(e).__name__}: {e}"
                log.warning("model not loaded: %s", e)
                raise
            except Exception as e:
                self.state, self.error = "error", f"{type(e).__name__}: {e}"
                log.exception("model load failed")
                raise
            self.state = "ready"
            self.last_used = time.monotonic()
            log.info("model %s loaded on %s in %.1f s", self.name, self.model.device, time.monotonic() - t)
            return self.model

    async def unload(self) -> None:
        async with self._lock, self.busy:
            if self.model:
                await asyncio.to_thread(self.model.close)
                self.model = None
                self.state = "idle"
                log.info("model unloaded (idle)")

    async def run(self, fn: Callable, *args):
        """A model call in a thread, one at a time."""
        model = await self.ensure()
        async with self.busy:
            self.last_used = time.monotonic()
            try:
                return await asyncio.to_thread(fn, model, *args)
            finally:
                self.last_used = time.monotonic()
