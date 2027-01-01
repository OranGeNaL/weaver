"""Settings from the environment (docker-compose.yml sets them; all have defaults)."""

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default).strip()


@dataclass(frozen=True)
class Settings:
    # weights (Hugging Face cache) live in their own volume, not in the image
    models_dir: Path = field(default_factory=lambda: Path(_env("MODELS_DIR", "/models")))
    # library folder, read-only: `path` items are relative to it
    music_root: Path = field(default_factory=lambda: Path(_env("MUSIC_ROOT", "/music")))
    # required: empty token fails startup (fail-closed)
    token: str = field(default_factory=lambda: _env("EMBEDDER_TOKEN", ""))
    # service token of the Hub's /api/media/blob/<sha256> fallback (no presigned URL, e.g. fs backend);
    # sent only to this Hub, never to catalog/preview hosts
    media_blob_token: str = field(default_factory=lambda: _env("MEDIA_BLOB_TOKEN", ""))
    hub_internal_url: str = field(default_factory=lambda: _env("HUB_INTERNAL_URL", "http://hub:8080"))
    # muq-mulan | fake (tests, a machine without a GPU)
    model: str = field(default_factory=lambda: _env("EMBEDDER_MODEL", "muq-mulan"))
    model_repo: str = field(default_factory=lambda: _env("EMBEDDER_MODEL_REPO", "OpenMuQ/MuQ-MuLan-large"))
    # cuda | cpu | auto: the GPU when it has min_free_gpu_mb free at load time, else the model waits for the card
    # (an error in /healthz); CPU only when set — ~6 GB of RAM, 50× slower
    device: str = field(default_factory=lambda: _env("EMBEDDER_DEVICE", "auto"))
    # threads for the model on CPU: half of the PC's 12, the rest stays for the Hub and the owner's jobs
    cpu_threads: int = field(default_factory=lambda: int(_env("EMBEDDER_CPU_THREADS", "6")))
    # the model takes ~4 GB of the card by nvidia-smi with clip_batch 4 (3.4 GB reserved by torch, MIXES.md 4.2)
    min_free_gpu_mb: int = field(default_factory=lambda: int(_env("EMBEDDER_MIN_FREE_GPU_MB", "5000")))
    # fp16 — the audio tower on the GPU under fp16 autocast (vectors as fp32 ones, MIXES.md 4.2); fp32 — off
    precision: str = field(default_factory=lambda: _env("EMBEDDER_PRECISION", "fp16"))
    # songs per GPU batch and 10-second clips per forward pass. Speed hardly depends on clip_batch (14.1 songs/s at 4,
    # 14.3 at 24), video memory does (3.4 vs 7.7 GB); a shared desktop GPU may spill into system memory
    batch: int = field(default_factory=lambda: int(_env("EMBEDDER_BATCH", "16")))
    clip_batch: int = field(default_factory=lambda: int(_env("EMBEDDER_CLIP_BATCH", "4")))
    # URL mode allowlist and resource limits
    allowed_url_hosts: str = field(default_factory=lambda: _env("EMBEDDER_ALLOWED_URL_HOSTS", "hub,rustfs,*.dzcdn.net"))
    max_items: int = field(default_factory=lambda: int(_env("EMBEDDER_MAX_ITEMS", "500")))
    max_total_mb: int = field(default_factory=lambda: int(_env("EMBEDDER_MAX_TOTAL_MB", "120")))
    rate_per_min: int = field(default_factory=lambda: int(_env("EMBEDDER_RATE_PER_MIN", "120")))
    # fragment of a song that is embedded: this many seconds from its middle (a preview is taken whole)
    clip_s: float = field(default_factory=lambda: float(_env("EMBEDDER_CLIP_S", "30")))
    downloads: int = field(default_factory=lambda: int(_env("EMBEDDER_DOWNLOADS", "8")))
    max_download_mb: int = field(default_factory=lambda: int(_env("EMBEDDER_MAX_DOWNLOAD_MB", "60")))
    download_timeout_s: float = field(default_factory=lambda: float(_env("EMBEDDER_DOWNLOAD_TIMEOUT_S", "60")))
    # the model leaves the GPU after this long without work (the card is shared); 0 — keep it loaded
    idle_unload_s: float = field(default_factory=lambda: float(_env("EMBEDDER_IDLE_UNLOAD_S", "300")))
    # idle unload poll interval
    poll_s: float = field(default_factory=lambda: float(_env("EMBEDDER_POLL_S", "5")))
