"""HTTP API of the stateless embedder: audio/URL and text → vectors. No storage or queue lives here."""

import asyncio
import contextlib
import hmac
import logging
import os
import time
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager
from typing import Annotated
from urllib.parse import urlparse

import httpx
import numpy as np
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from . import audio
from .audio import AudioError, library_path
from .config import Settings
from .models import Model, MuQMuLan, load_model
from .worker import Engine

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")

MAX_ITEMS = 5000  # hard schema cap; runtime limit comes from settings.max_items
MOVED_TO_HUB = "эндпоинт перенесён в Hub"


class ComputeItem(BaseModel):
    key: str = Field(min_length=1, max_length=300)
    url: str | None = None
    path: str | None = None

    @model_validator(mode="after")
    def _one_source(self):
        if bool(self.url) == bool(self.path):
            raise ValueError("give exactly one of url, path")
        return self


class ComputeIn(BaseModel):
    items: list[ComputeItem] = Field(max_length=MAX_ITEMS)

    @model_validator(mode="after")
    def _unique_keys(self):
        keys = [it.key for it in self.items]
        if len(keys) != len(set(keys)):
            raise ValueError("item keys must be unique")
        return self


class Computed(BaseModel):
    vector: list[float]
    seconds: float


class Rejected(BaseModel):
    key: str
    error: str


class ComputeOut(BaseModel):
    model: str
    dim: int
    results: dict[str, Computed]
    rejected: list[Rejected]


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class TextOut(BaseModel):
    model: str
    dim: int
    vector: list[float]


def model_name(settings: Settings) -> str:
    return "fake" if settings.model == "fake" else settings.model_repo


def known_dim(settings: Settings) -> int:
    return 32 if settings.model == "fake" else MuQMuLan.dim


def create_app(settings: Settings | None = None, factory: Callable[[Settings], Model] = load_model) -> FastAPI:
    settings = settings or Settings()
    if not settings.token:
        raise RuntimeError("EMBEDDER_TOKEN is required")

    rate_hits: dict[str, deque[float]] = {}
    rate_lock = asyncio.Lock()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        engine = Engine(settings, factory, name=model_name(settings))
        client = httpx.AsyncClient(timeout=settings.download_timeout_s, follow_redirects=False)
        # the sample rate is the model's; known without loading it
        sr = 8000 if settings.model == "fake" else 24000
        app.state.engine, app.state.client, app.state.sr = engine, client, sr

        async def reap_idle() -> None:
            while True:
                await asyncio.sleep(settings.poll_s)
                idle = settings.idle_unload_s
                if (
                    idle
                    and engine.state == "ready"
                    and engine.model is not None
                    and time.monotonic() - engine.last_used >= idle
                    and not engine.busy.locked()
                ):
                    await engine.unload()

        task = asyncio.create_task(reap_idle()) if settings.idle_unload_s > 0 and settings.poll_s > 0 else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await client.aclose()
            if engine.model:
                engine.model.close()

    app = FastAPI(title="Weaver embedder", lifespan=lifespan)

    async def auth(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        expected = f"Bearer {settings.token}".encode()
        got = (authorization or "").encode()
        if not hmac.compare_digest(got, expected):
            raise HTTPException(401, "неверный токен", headers={"WWW-Authenticate": "Bearer"})
        key = authorization or "anon"
        now = time.monotonic()
        async with rate_lock:
            q = rate_hits.setdefault(key, deque())
            while q and now - q[0] >= 60:
                q.popleft()
            if len(q) >= settings.rate_per_min:
                raise HTTPException(429, "Слишком много запросов. Попробуйте позже.", headers={"Retry-After": "60"})
            q.append(now)

    def state():
        return app.state

    def moved() -> None:
        raise HTTPException(410, MOVED_TO_HUB)

    @app.get("/healthz", dependencies=[Depends(auth)])
    async def healthz(st=Depends(state)):
        e: Engine = st.engine
        return {
            "status": "ok",
            "model": e.name,
            # idle — not in memory, loading, ready, error
            "state": e.state,
            "loaded": e.model is not None,
            "device": e.model.device if e.model else None,
            "dim": e.model.dim if e.model else None,
            "error": e.error,
            "songs_per_s": round(e.stats.last_rate, 2) if e.stats.last_rate else None,
        }

    @app.post("/v2/compute", response_model=ComputeOut, dependencies=[Depends(auth)])
    async def compute(body: ComputeIn, st=Depends(state)):
        if len(body.items) > settings.max_items:
            raise HTTPException(413, f"Слишком много элементов: не более {settings.max_items}")
        e: Engine = st.engine
        outcomes: list[tuple[int, str, str | None, str | None]] = []
        # (index, key, kind/source or None, error)
        for i, it in enumerate(body.items):
            if it.path:
                try:
                    library_path(settings.music_root, it.path)
                except AudioError as ex:
                    outcomes.append((i, it.key, None, str(ex)))
                    continue
                outcomes.append((i, it.key, "path", it.path))
            else:
                assert it.url is not None
                if urlparse(it.url).scheme not in ("http", "https"):
                    outcomes.append((i, it.key, None, "url must be http(s)"))
                    continue
                outcomes.append((i, it.key, "url", it.url))

        wanted = [(i, key, kind, source) for i, key, kind, source in outcomes if kind is not None]
        sem = asyncio.Semaphore(settings.downloads)

        async def prepare(kind: str, source: str):
            async with sem:
                try:
                    return await audio.load(
                        st.client,
                        kind,
                        source,
                        music_root=settings.music_root,
                        sr=st.sr,
                        clip_s=settings.clip_s,
                        max_bytes=min(settings.max_download_mb, settings.max_total_mb) * 2**20,
                        token=settings.media_blob_token,
                        hub_url=settings.hub_internal_url,
                        settings=settings,
                    )
                except AudioError as ex:
                    return ex
                except Exception as ex:  # a bad item must not stop the batch
                    logging.getLogger("embedder").exception("prepare %s", source)
                    return AudioError(f"{type(ex).__name__}: {ex}")

        wavs = await asyncio.gather(*(prepare(kind, source) for _, _, kind, source in wanted))
        ready: list[tuple[str, str, np.ndarray]] = []
        errors: dict[int, str] = {}
        for (i, key, _, source), w in zip(wanted, wavs, strict=True):
            if isinstance(w, AudioError):
                errors[i] = str(w)
            else:
                ready.append((key, source, w))
        for i, _key, kind, source in outcomes:
            if kind is None:
                errors[i] = source or "ошибка"

        results: dict[str, Computed] = {}
        if ready:
            t0 = time.monotonic()
            for start in range(0, len(ready), settings.batch):
                chunk = ready[start : start + settings.batch]
                try:
                    vecs = await e.run(lambda m, w: m.embed_audio(w), [w for _, _, w in chunk])
                except Exception as ex:
                    logging.getLogger("embedder").exception("embedding a batch of %d failed", len(chunk))
                    raise HTTPException(503, f"ошибка модели: {type(ex).__name__}: {ex}") from ex
                for (key, _, w), v in zip(chunk, vecs, strict=True):
                    results[key] = Computed(vector=np.asarray(v, dtype=float).tolist(), seconds=len(w) / st.sr)
            dt = time.monotonic() - t0
            e.stats.songs += len(ready)
            e.stats.seconds_gpu += dt
            e.stats.last_rate = len(ready) / dt if dt > 0 else None

        rejected = [Rejected(key=body.items[i].key, error=err) for i, err in sorted(errors.items())]
        dim = len(next(iter(results.values())).vector) if results else known_dim(settings)
        return ComputeOut(model=e.name, dim=dim, results=results, rejected=rejected)

    @app.post("/text", response_model=TextOut, dependencies=[Depends(auth)])
    async def text(body: TextIn, st=Depends(state)):
        e: Engine = st.engine
        try:
            q = (await e.run(lambda m, t: m.embed_text(t), [body.text]))[0]
        except Exception as ex:
            raise HTTPException(503, f"модель недоступна: {e.error or ex}") from ex
        vector = np.asarray(q, dtype=float).tolist()
        return TextOut(model=e.name, dim=len(vector), vector=vector)

    @app.post("/embed", deprecated=True, dependencies=[Depends(auth)])
    async def embed_deprecated():
        raise HTTPException(410, "эндпоинт устарел и перенесён в Hub")

    @app.get("/embed/{key:path}", dependencies=[Depends(auth)])
    async def embed_status_deprecated(key: str):
        moved()

    @app.post("/similarity", dependencies=[Depends(auth)])
    async def similarity_deprecated():
        moved()

    @app.post("/vectors", dependencies=[Depends(auth)])
    async def vectors_deprecated():
        moved()

    @app.post("/v2/profile", dependencies=[Depends(auth)])
    async def profile_deprecated():
        moved()

    @app.post("/v2/similarity", dependencies=[Depends(auth)])
    async def similarity_v2_deprecated():
        moved()

    @app.post("/v2/vectors", dependencies=[Depends(auth)])
    async def vectors_v2_deprecated():
        moved()

    @app.post("/v2/project", dependencies=[Depends(auth)])
    async def project_v2_deprecated():
        moved()

    @app.post("/v2/shadow", dependencies=[Depends(auth)])
    async def shadow_v2_deprecated():
        moved()

    return app
