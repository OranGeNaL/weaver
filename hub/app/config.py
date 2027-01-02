"""Settings: secrets and paths from env (.env), tunables from config.yaml."""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SourcesCfg(BaseModel):
    # Russian tracks: official YouTube Music copies are often edited since the 2026 law, so they come last,
    # after SoundCloud and re-uploads by small channels
    ru: list[str] = ["hitmoz", "hitmos_fm", "soundcloud", "yt_reupload", "ytdlp"]
    # hitmoz first: a YouTube file opens only after the ad before the video (`ytdlp.MAX_AD_WAIT_S`)
    default: list[str] = ["hitmoz", "ytdlp"]
    # Tried only by downloads, after regular sources fail; never part of page prefetch.
    download_fallback: list[str] = ["soundcloud"]
    # re-uploads by small channels: an explicit Russian track takes one when no copy above is known to be uncensored
    reuploads: list[str] = ["yt_reupload", "soundcloud"]
    # a source's files uploaded on or after the date are not taken by listening and downloads (the Files tab shows them)
    uploaded_before: dict[str, date] = {"soundcloud": date(2026, 5, 1)}


class HitmozCfg(BaseModel):
    domains: list[str] = ["ru.hitmoz.org", "ru.hitmox.net", "rus.hitmotop.com", "hitmos.me"]
    accept_language: str = "ru-RU,ru;q=0.9"
    rate_per_sec: float = 1.0
    max_parallel_downloads: int = 2


class HitmosFmCfg(BaseModel):
    domains: list[str] = ["rus.hitmos.fm"]
    rate_per_sec: float = 1.0


class SoulseekCfg(BaseModel):
    """Soulseek (slskd): tried first for library downloads (taking only files better than the regular sources
    give: FLAC by default). In listening it is an extra download-only fallback after streaming sources: the
    matching file is downloaded to the local cache under bounded time budgets (a peer's queue and the whole-file
    transfer may take a while)."""

    format: Literal["any", "flac", "mp3"] = "flac"
    min_mp3_bitrate_kbps: int = Field(default=320, ge=0, le=320)
    min_flac_bit_depth: int = Field(default=0, ge=0, le=32)
    min_flac_sample_rate_hz: int = Field(default=0, ge=0, le=384_000)
    max_file_mb: int = Field(default=200, ge=1, le=1000)
    search_timeout_s: float = Field(default=4, ge=1, le=15)  # per search variant
    transfer_timeout_s: float = Field(default=90, ge=5, le=600)  # includes the peer's queue
    parallel_transfers: int = Field(default=3, ge=1, le=12)


class BilibiliCfg(BaseModel):
    """Bilibili: бесплатный неофициальный источник пользовательских re-upload'ов. Только download-only
    (`streams=false`): поиск идёт через публичный web API, аудио скачивается через yt-dlp в локальную копию.
    Opt-in: выключен по умолчанию; чтобы включить, задайте enabled=true и добавьте `bilibili` в `sources`
    (или `sources.download_fallback`)."""

    enabled: bool = False
    domains: list[str] = ["api.bilibili.com", "www.bilibili.com"]
    rate_per_sec: float = Field(default=1.0, gt=0)
    search_timeout_s: float = Field(default=8.0, ge=1, le=30)
    download_timeout_s: float = Field(default=120.0, ge=5, le=600)
    cache_ttl_s: int = Field(default=600, ge=0, le=86400)
    max_search_results: int = Field(default=20, ge=1, le=50)
    max_response_bytes: int = Field(default=2 * 1024 * 1024, ge=1024)
    min_duration_s: int = Field(default=60, ge=0, le=600)
    max_duration_s: int = Field(default=15 * 60, ge=60, le=3600)
    audio_format: Literal["m4a", "mp3"] = "m4a"
    max_file_mb: int = Field(default=200, ge=1, le=1000)


class YtdlpCfg(BaseModel):
    prefer_original_codec: bool = True
    search_prefix: str = "ytsearch5:"
    max_parallel: int = Field(default=2, ge=1, le=4)
    sleep_requests_s: float = Field(default=1.0, ge=0)
    sleep_downloads_s: float = Field(default=5.0, ge=0)
    refusal_cooldown_s: float = Field(default=900, ge=0)


class MatchingCfg(BaseModel):
    artist_min_ratio: float = 0.90
    duration_tolerance_s: int = 3
    auto_threshold: float = 0.90
    auto_margin: float = 0.05
    confirm_threshold: float = 0.65
    title_min_ratio: float = 0.5
    enrich_top_n: int = 3
    original_before: date = date(2026, 3, 1)
    reject_words: list[str] = [
        "караоке",
        "минус",
        "минусовка",
        "instrumental",
        "инструментал",
        "кавер",
        "cover",
        "remix",
        "ремикс",
        "slowed",
        "speed up",
        "sped up",
        "nightcore",
        "8d",
    ]


class PostcheckCfg(BaseModel):
    silence_warn_s: float = 0.7


class RateCfg(BaseModel):
    requests: int = 45
    per_seconds: float = 5


class CatalogCfg(BaseModel):
    deezer_rate: RateCfg = RateCfg()
    ttl_artist_s: int = 7 * 86400
    ttl_album_s: int = 7 * 86400
    ttl_search_s: int = 86400
    musicbrainz_user_agent: str = "Weaver/0.1 (personal music server)"


class JobsCfg(BaseModel):
    workers: int = 3
    max_attempts: int = 5


class UploadsCfg(BaseModel):
    max_file_mb: int = 500
    extensions: list[str] = ["mp3", "m4a", "aac", "flac", "ogg", "opus", "wav"]
    max_files_per_request: int = 20
    max_request_mb: int = 2048
    staging_mb_per_user: int = 2048
    staging_ttl_hours: int = 24
    cover_max_mb: int = 20


class SecurityCfg(BaseModel):
    """Operational security limits (HTTP, rate limits, storage, headers)."""

    max_json_body_mb: int = 2
    max_image_pixels: int = 50_000_000
    healthz_cache_s: int = 30
    login_ip_limit: int = 20
    login_ip_window_s: int = 300
    login_account_limit: int = 30
    login_account_window_s: int = 900
    password_check_limit: int = 5
    password_check_window_s: int = 900
    register_ip_limit: int = 10
    register_ip_window_s: int = 3600
    register_invite_limit: int = 10
    register_invite_window_s: int = 3600
    email_ip_limit: int = 5
    email_ip_window_s: int = 3600
    email_ip_daily_limit: int = 20
    oidc_start_ip_limit: int = 20
    oidc_start_ip_window_s: int = 600
    uploads_limit: int = 30
    uploads_window_s: int = 3600
    downloads_limit: int = 30
    downloads_window_s: int = 60
    listen_limit: int = 120
    listen_window_s: int = 60
    prefetch_limit: int = 30
    prefetch_window_s: int = 60
    search_limit: int = 60
    search_window_s: int = 60
    healthz_limit: int = 60
    healthz_window_s: int = 60
    embedder_limit: int = 120
    embedder_window_s: int = 60
    max_download_items: int = 100
    max_download_active: int = 50
    max_expand_items: int = 200
    cover_max_bytes_mb: int = 20


class AssistantCfg(BaseModel):
    """Assistant message/token/cost/image limits and retention."""

    daily_messages: int = 5
    daily_tokens: int = 2_000_000
    daily_cost_usd: float = 2.0
    max_images: int = 15
    max_image_mb: int = 15
    max_image_pixels: int = 20_000_000
    max_tiles_per_image: int = 8
    max_tiles_total: int = 16
    max_message_chars: int = 5000
    max_history_messages: int = 20
    max_chat_messages: int = 50
    max_stored_messages: int = 100
    image_retention_hours: int = 24
    max_task_storage_mb: int = 200
    # hard limit for an assistant multipart/JSON request body (streamed before parsing)
    max_request_mb: int = 256


class LibraryCfg(BaseModel):
    trash_days: int = 30
    backup_hour: int = 4


class OidcProviderCfg(BaseModel):
    """An external OIDC Relying Party provider (generic). The Hub is never an OIDC Provider itself."""

    issuer: str
    client_id: str
    # either the plain secret or its Fernet form (`HUB_SECRET_KEY`), never both
    client_secret: str = ""
    client_secret_enc: str = ""
    scopes: list[str] = ["openid", "email", "profile"]
    enabled: bool = True
    # empty — the issuer's `/.well-known/openid-configuration`
    discovery_url: str = ""
    title: str = ""


class OidcCfg(BaseModel):
    """OIDC providers of the sign-in screen. Google is built in from `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`."""

    providers: dict[str, OidcProviderCfg] = {}


class MixesCfg(BaseModel):
    """«Микс дня» (MIXES.md 6)."""

    size: int = 50
    reserve: int = 20  # taken beyond `size`: a song that did not download is replaced by the next one
    default_hour: int = 5
    seeds: int = 8
    max_per_artist: int = 2
    min_duration_s: int = 90
    max_duration_s: int = 600
    taste_model: Literal["v1", "v2"] = "v1"
    taste_shadow: bool = False
    # bump only for an incompatible change of the centered geometry of vectors (embedding_spaces.geometry_version)
    geometry_version: int = 1
    # generator weights in the score (`app.mixes.build`)
    weights: dict[str, float] = {
        "favorites": 1.0,
        "stash": 0.8,
        "ytm_radio": 1.0,
        "lastfm_similar": 0.8,
        "deezer_radio": 0.7,
        "yandex_similar": 0.8,
        "similar_artists": 0.6,
        "new_releases": 0.7,
        "yandex_wave": 1.0,
    }


class AnalyticsCfg(BaseModel):
    """The admin's insights (INSIGHTS.md 7)."""

    # Hub user names left out of the totals and the taste matrix by default (a QA account)
    exclude_users: list[str] = []


class AppConfig(BaseModel):
    """Contents of config.yaml."""

    sources: SourcesCfg = SourcesCfg()
    hitmoz: HitmozCfg = HitmozCfg()
    hitmos_fm: HitmosFmCfg = HitmosFmCfg()
    soulseek: SoulseekCfg = SoulseekCfg()
    bilibili: BilibiliCfg = BilibiliCfg()
    ytdlp: YtdlpCfg = YtdlpCfg()
    matching: MatchingCfg = MatchingCfg()
    postcheck: PostcheckCfg = PostcheckCfg()
    catalog: CatalogCfg = CatalogCfg()
    jobs: JobsCfg = JobsCfg()
    uploads: UploadsCfg = UploadsCfg()
    security: SecurityCfg = SecurityCfg()
    assistant: AssistantCfg = AssistantCfg()
    library: LibraryCfg = LibraryCfg()
    mixes: MixesCfg = MixesCfg()
    analytics: AnalyticsCfg = AnalyticsCfg()
    oidc: OidcCfg = OidcCfg()


class Settings(BaseSettings):
    """Environment (.env). Paths are container paths."""

    model_config = SettingsConfigDict(env_file=None, extra="ignore")

    music_root: Path = Path("/music")
    data_dir: Path = Path("/data")
    config_file: Path = Path("/config/config.yaml")
    static_dir: Path = Path(__file__).parent / "static"
    admin_static_dir: Path = Path(__file__).parent / "admin_static"

    # Postgres connection string of the Hub: postgresql+asyncpg://user:password@host:5432/db.
    # Required: the Hub refuses to start without it, and SQLite is not supported. Tests use TEST_DATABASE_URL.
    database_url: str = ""

    public_hub_url: str = ""

    hub_secret_key: str = ""
    # signs the access JWTs: required, the Hub refuses to start without it (no unsafe default)
    jwt_signing_key: str = ""
    # the first administrator (stage 4). Without any of these and without a bootstrap token the Hub creates no
    # `admin/admin`, it only logs how to make one. `ADMIN_PASSWORD_HASH` must already be an argon2id hash.
    admin_username: str = ""
    admin_password: str = ""
    admin_password_hash: str = ""
    # the one-time token of `POST /api/auth/bootstrap`: a spent token never works again
    admin_bootstrap_token: str = ""
    # OAuth client id ("Web application" type) of the Google Cloud project for "Sign in with Google" in the app;
    # empty — no Google sign-in (README, «Вход через Google»)
    google_client_id: str = ""
    google_client_secret: str = ""
    invite_days: int = 7
    # Registration by email, without an invite: a code in a letter, sent over SMTP of any mailbox (Gmail with an
    # app password is free; README, «Регистрация по email»). Empty host — no email registration
    smtp_host: str = ""
    smtp_port: int = 587  # 465 — TLS from the start, otherwise STARTTLS
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""  # the sender's address; empty — SMTP_USER
    # letters a day at most (Gmail sends about 500): past it registration asks to try tomorrow
    email_daily_limit: int = 450
    email_code_minutes: int = 15
    log_level: str = "INFO"

    llm_base_url: str = "https://openrouter.ai/api/v1"
    llm_api_key: str = ""
    llm_model: str = "anthropic/claude-haiku-5.5"
    llm_price_in: float = 0.10
    llm_price_out: float = 0.50
    llm_timeout_s: float = 90

    # Last.fm API (similar tracks/artists, tags for mix names): https://www.last.fm/api/account/create
    lastfm_api_key: str = ""
    # the audio vector service (MIXES.md 4.2) in the compose network; empty, or it doesn't answer — mixes are built
    # without the audio term
    embedder_url: str = "http://embedder:8090"
    embedder_token: str = ""
    # the model name producing the vectors: identity of an embedding space with `mixes.geometry_version`
    # (never changes for one model; a new repo name creates a separate space)
    embedder_model: str = Field(default="OpenMuQ/MuQ-MuLan-large", validation_alias="EMBEDDER_MODEL_REPO")
    # how long a mix build waits for the embedder to embed new candidates, and how often it asks (tests set 0)
    mix_embed_wait_s: float = 180
    mix_poll_s: float = 5
    # «Моя волна»: how long a request waits for its sources (the first tracks, the radio of a liked track); what
    # comes later joins the pool in the background
    wave_wait_s: float = 8
    # local time of the users (the hour a mix is built at); the container itself runs in UTC
    timezone: str = "Europe/Moscow"

    outbound_proxy: str = ""
    outbound_proxy_hosts: str = ""

    # Soulseek through slskd (the `soulseek` Compose profile). Off unless the account (username and password,
    # which slskd itself reads) and the API key are all set.
    slskd_url: str = "http://slskd:5030"
    slskd_api_key: str = ""
    slskd_slsk_username: str = ""
    slskd_slsk_password: str = ""
    slskd_download_dir: Path = Path("/soulseek-downloads")

    @property
    def soulseek_enabled(self) -> bool:
        return bool(self.slskd_url and self.slskd_api_key and self.slskd_slsk_username and self.slskd_slsk_password)

    # --- storage (S3 primary; fs is dev/test only) ------------------------------------------------
    # `s3` stores library bytes in the bucket below, `fs` keeps them on the local disk (never production)
    storage_backend: Literal["fs", "s3"] = "s3"
    environment: Literal["development", "production"] = "development"
    s3_endpoint: str = ""  # e.g. http://rustfs:9000; empty — AWS
    s3_bucket: str = "weaver"
    s3_region: str = "us-east-1"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_path_style: bool = True  # RustFS/MinIO need path-style requests
    s3_create_bucket: bool = True
    s3_versioning: bool = True
    # local objects for `STORAGE_BACKEND=fs` and the hot cache of blobs (streaming, ffprobe, embedder)
    storage_local_dir: Path | None = None
    storage_cache_max_bytes: int = 10 * 1024**3
    # service token of `/api/media/blob/<sha256>` (the embedder's fallback when presign is unavailable)
    media_blob_token: str = ""
    media_blob_ttl_s: int = 3600
    # address the embedder uses for the blob fallback inside the compose network (PUBLIC_HUB_URL may be external)
    hub_internal_url: str = "http://hub:8080"

    # security / deployment knobs
    allow_insecure_http: bool = False
    trusted_forwarded_ips: str = "127.0.0.1"
    enable_api_docs: bool = False
    backup_age_recipient: str = ""
    backup_age_identity: str = ""
    embedder_allowed_url_hosts: str = "hub,rustfs,*.dzcdn.net"
    oidc_allow_http: bool = False
    oidc_allowed_hosts: str = ""
    # set by tests to skip background workers / scheduled tasks
    disable_background: bool = False
    backups_dir: Path = Path("")

    cfg: AppConfig = Field(default_factory=AppConfig)

    @property
    def library_dir(self) -> Path:
        """Legacy on-disk library root: from now on only logical paths and exports touch it."""
        return self.music_root / "library"

    @property
    def staging_dir(self) -> Path:
        return self.music_root / "staging"

    @property
    def trash_dir(self) -> Path:
        """Legacy trash folder; storage trash is `tracks.deleted_at` now."""
        return self.music_root / ".trash"

    @model_validator(mode="after")
    def _default_paths(self) -> Settings:
        if str(self.backups_dir) in ("", "."):
            self.backups_dir = self.music_root / ".backups"
        return self

    @property
    def objects_dir(self) -> Path:
        """Local object store root (fs backend)."""
        return self.storage_local_dir or (self.data_dir / "storage")

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache" / "blobs"

    def validate_storage(self) -> None:
        """`fs` is a dev/test backend: production must use the bucket."""
        if self.environment == "production" and self.storage_backend == "fs":
            raise RuntimeError(
                "STORAGE_BACKEND=fs недопустим в production: библиотека должна храниться в S3. "
                "Укажите STORAGE_BACKEND=s3 и параметры бакета"
            )

    @property
    def proxy_hosts(self) -> set[str]:
        return {h.strip().lower() for h in self.outbound_proxy_hosts.split(",") if h.strip()}


def load_app_config(path: Path) -> AppConfig:
    if path.is_file():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return AppConfig.model_validate(data)
    return AppConfig()


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    s.cfg = load_app_config(s.config_file)
    return s
