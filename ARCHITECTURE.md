# Архитектурная карта Weaver

> Составлено по состоянию репозитория `weaver` (ветка `master`, коммит `509bb43`).
> Основные источники: `docker-compose.yml`, `hub/app/**`, `embedder/app/**`, `web/src/**`,
> `hub/API.md`, `README.md`, `config.example.yaml`, `.env.example`.

---

## 0. Краткое резюме

Weaver — это персональный музыкальный сервис, развёрнутый на домашнем ПК в Docker Compose. Он объединяет две крупные подсистемы:

| Подсистема | Технологии | Назначение |
|---|---|---|
| **Hub** | Python 3.12, FastAPI, SQLAlchemy async, Postgres, Alembic | библиотека и каталог, стриминг, учётные записи, ♥, плейлисты, история, поиск, загрузки, импорт, теги, ИИ-ассистент, рекомендации, аналитика |
| **Embedder** | Python, FastAPI, PyTorch, MuQ-MuLan | аудио- и текстовые векторы для «Микса дня», «Моей волны», карт вкуса |

Доступ из интернета обеспечивает внешняя VPN/mesh-сеть — **NetBird** или аналог; собственного шлюза в проекте нет.

Плюс PWA на React, которая собирается внутрь образа Hub, и отдельное Android-приложение — форк Tempus (репозиторий `android/` в этот проект не входит).

Основные цифры:

- `hub/app` — около **28 000** строк Python;
- `hub/tests` — около **14 700** строк, **51** файл тестов;
- `embedder/app` — около **1 700** строк;
- `web/src` — около **16 000** строк TypeScript/TSX;
- **16** Alembic-миграций;
- точка входа Hub — `hub/app/main.py`, контракт API — `hub/API.md`.

---

## 1. Контекст системы

```text
┌──────────────────────┐
│ Android Weaver    │  форк Tempus + WebView с PWA
│ (Tempus-форк)        │
└──────────┬───────────┘
           │
           │ NetBird (или аналог)
           ▼
┌─────────────────────────────────────────────────────────────┐
│ Linux-хост, Docker Engine + Compose, docker compose          │
│                                                             │
│  hub:8080                                                    │
│         ├──► embedder                                        │
│         ├──► youtube-pot (PO tokens yt-dlp)                  │
│         ├──► slskd (опционально, Soulseek)                   │
│         └──► внешние сервисы                                 │
│                                                              │
│  MUSIC_ROOT = /srv/music (staging/, .backups/)              │
│  S3/RustFS = audio/ + covers/ (blobs sha256), версии        │
└─────────────────────────────────────────────────────────────┘
```

### Внешние зависимости

| Сервис | Используется для |
|---|---|
| NetBird / VPN/mesh | доступ к Hub из интернета |
| Deezer | каталог: исполнители, альбомы, треки, превью |
| hitmoz, hitmos.fm | русские треки, прямые файлы |
| YouTube / YouTube Music через yt-dlp | поиск и загрузка аудио |
| SoundCloud | fallback и re-upload’ы |
| Soulseek / slskd | опциональный lossless-источник для загрузок |
| Last.fm | похожие треки/исполнители, теги для названий миксов |
| Yandex Music | русские оригинальные названия, импорт коллекции, «Моя волна» Яндекса |
| MusicBrainz | MBID и метаданные |
| OpenRouter / любой OpenAI-совместимый LLM | ассистент, распознавание скриншотов, текстовые запросы |
| Google Identity | вход через Google |
| SMTP | регистрация по email |
| Hugging Face | загрузка весов MuQ-MuLan |
| NVIDIA GPU | инференс embedder |

---

## 2. Развёртывание и топология Docker Compose

Файл: `docker-compose.yml`.

| Сервис | Роль | Порты | Тома / особенности |
|---|---|---|---|
| `hub` | основной backend + PWA | `8080:8080` | `hub-data`, `MUSIC_ROOT`, `S3_*`, `config.yaml` read-only, `soulseek-downloads` |
| `rustfs` | S3-хранилище библиотеки (по умолчанию) | только `expose: 9000` | `rustfs-data`; внешний S3 — через `.env` |
| `youtube-pot` | выдача PO-токенов для yt-dlp | только `expose: 4416` | изолирован, без пользовательских данных |
| `slskd` | Soulseek-демон | только `expose: 5030` | профиль `soulseek`, включается вручную |
| `embedder` | векторы звука (stateless) | только `expose: 8090` | `embedder-models`, GPU reservation, `mem_limit: 4g` |

Важные архитектурные решения:

1. **Postgres лежит в именованном Docker-томе** на файловой системе Linux-хоста (внешний Postgres — через `DATABASE_URL`).
2. **Аудио и обложки библиотеки — S3-совместимый бакет** (RustFS в compose или внешний S3): иммутабельные
   content-addressed блобы `audio/<sha256>`, `covers/<sha256>`, `manifests/<sha256>/<uid>.json`. `/srv/music`
   (`MUSIC_ROOT`) — только staging, hot-cache и бэкапы.
3. **Hub — единственный источник истины** для каталога, учётных записей, ♥, плейлистов и истории; внешнего медиасервера нет.
4. **Публикуется только порт Hub** `8080`; embedder, slskd и youtube-pot доступны только внутри compose-сети.
5. **Внешний доступ — вне проекта**: туннель, reverse proxy, DNS и TLS обеспечивает NetBird или аналогичная VPN/mesh-сеть.
6. **PWA собирается в образ Hub**: `web/` → `hub/app/static/`, оттуда FastAPI отдаёт SPA.

---

## 3. Hub: слоистая архитектура

```text
┌──────────────────────────────────────────────────────────────┐
│ Presentation                                                  │
│  FastAPI routers: app/api/*.py                                │
│  Pydantic-схемы: app/api/schemas.py                           │
│  SPA fallback и статика: app/main.py                          │
│  SSE: app/api/events.py                                       │
└───────────────────────────┬──────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────┐
│ Application / domain services                                 │
│  downloads, library, listen, plays, favorites, mixes,        │
│  wave, smart, imports, ai, insights, accounts, admin         │
└───────────────────────────┬──────────────────────────────────┘
                            │
┌───────────────────────────▼──────────────────────────────────┐
│ Infrastructure / adapters                                     │
│  providers/*, catalog/*, net.py,                             │
│  jobs/queue.py, db.py, models.py, config.py, security.py,    │
│  events.py, mailer.py, google_auth.py, oidc.py, tokens.py,    │
│  passwords.py, bootstrap.py, housekeeping.py                  │
└──────────────────────────────────────────────────────────────┘
```

### 3.1. Точка входа и композиция приложения

Файл: `hub/app/main.py`.

- `create_app()` создаёт `FastAPI`, подключает роутеры.
- `lifespan()` — composition root:
  - инициализирует настройки и логирование;
  - создаёт каталоги `staging`, `.backups`, объектный root (`fs`-бэкенд) и hot-cache блобов;
  - прогоняет Alembic-миграции;
  - инициализирует SQLAlchemy engine;
  - запускает `Services` — глобальные клиенты провайдеров и каталогов;
  - импортирует модули, регистрирующие job-хендлеры;
  - запускает `WorkerPool` и фоновые циклы;
  - при остановке отменяет задачи, останавливает пул, закрывает клиентов и БД.
- Отдаёт `/api/docs` и `/api/openapi.json`.
- Раздаёт собранный PWA из `hub/app/static`, с fallback на `index.html` для hash-роутера.

### 3.2. API-слой

| Роутер | Префикс | Ответственность |
|---|---|---|
| `api/auth.py` | `/api/auth` | вход по локальному паролю, refresh/выход, `me`, смена пароля, устройства, регистрация по инвайту/email, OIDC-вход и привязка, bootstrap администратора |
| `api/admin.py` | `/api/admin` | пользователи, расходы ИИ, инвайты |
| `api/insights.py` | `/api/admin` | read-only аналитика: прослушивания, вкус, карта, миксы, волны |
| `api/search.py` | `/api/search` | история поиска, унифицированный поиск, провайдеры |
| `api/catalog.py` | `/api/catalog` | страницы артиста и альбома |
| `api/downloads.py` | `/api/downloads` | очередь загрузок, retry, cancel |
| `api/listen.py` | `/api/listen` | прослушивание до загрузки, prefetch, stream |
| `api/playlists.py` | `/api/playlists` | плейлисты Hub |
| `api/library.py` | `/api/library`, `/api/starred`, `/api/star` | собственная библиотека, редактор, звёзды |
| `api/uploads.py` | `/api/uploads` | загрузка своих файлов |
| `api/plays.py` | `/api/plays`, `/api/dislikes` | события прослушивания, сводка, дизлайки |
| `api/mixes.py` | `/api/mixes`, `/api/taste` | «Микс дня», настройки, онбординг |
| `api/wave.py` | `/api/wave` | «Моя волна» |
| `api/smart_shuffle.py` | `/api/smart-shuffle` | умное перемешивание |
| `api/imports.py` | `/api/imports` | перенос коллекции из сервисов |
| `api/assistant.py` | `/api/assistant` | задачи распознавания и чат |
| `api/events.py` | `/api/events` | SSE-поток |
| `api/system.py` | `/healthz`, `/api/system`, `/share-target`, `/app/*` | здоровье, Soulseek, share target, Android-обновления |

### 3.3. Сервисный слой

#### `services.py` — глобальные синглтоны

`Services` создаёт и хранит:

- `providers: dict[str, Provider]` — hitmoz, hitmos_fm, ytdlp, yt_reupload, soundcloud, опционально soulseek;
- `deezer`, `hitmoz_catalog`, `musicbrainz`;
- `provider_order(query, for_download)` — выбирает порядок источников по языку запроса и режиму;
- `reupload_providers()` — источники re-upload’ов.

#### Основные доменные модули

| Компонент | Модули | Что делает |
|---|---|---|
| **Аккаунты** | `accounts.py`, `auth.py`, `tokens.py`, `passwords.py`, `bootstrap.py`, `oidc.py`, `security.py`, `mailer.py`, `google_auth.py`, `api/auth.py` | локальные учётки (argon2id), access JWT + rotating refresh, bootstrap администратора, инвайты, email-коды, OIDC RP (`iss`+`sub`), Fernet-шифрование секретов |
| **Каталог** | `catalog/models.py`, `deezer.py`, `hitmoz_catalog.py`, `musicbrainz.py`, `yandex.py`, `cache.py` | единый `ref` вида `dz:…`, `hm:…`; TTL-кэш в `catalog_cache` |
| **Загрузки** | `jobs/downloads.py`, `providers/*`, `matching/*`, `library/*` | полный конвейер: каталог → дедупликация → поиск → выбор → скачивание → проверка → импорт (блобы; теги — только при экспорте) |
| **Библиотека** | `library/importer.py`, `editor.py`, `export.py`, `covers.py`, `owned.py`, `artists.py`, `catalog.py`, `reconcile.py`, `api/library.py`, `storage/*` | каталог Hub: блобы в S3, двуфазная запись, логические пути, теги только при экспорте, ленивые артисты, публичные `uid`, правки, сверка |
| **Хранилище** | `storage/base.py`, `local.py`, `s3.py`, `cache.py`, `blobs.py`, `gc.py` | контракт `StorageBackend`, hot-cache с LRU, дедупликация по `sha256`, GC осиротевших объектов |
| **Прослушивание** | `listen.py`, `light.py`, `api/listen.py` | выбор файла, серверные копии, Range-стриминг, лёгкий Opus-вариант |
| **История** | `plays.py`, `listening_summary.py`, `favorites.py`, `api/plays.py` | события, скробблы клиентов, дедупликация, звёзды, дизлайки |
| **Рекомендации** | `mixes/*`, `api/mixes.py`, `api/wave.py`, `api/smart_shuffle.py` | вкус, генераторы, отбор, порядок, волна, умный шаффл |
| **Импорт** | `imports/*`, `api/imports.py` | Yandex Music, Spotify export; snapshot → resolve → apply |
| **ИИ** | `ai/llm.py`, `extract.py`, `links.py`, `pipeline.py`, `agent.py`, `limits.py` | распознавание скриншотов/текста/ссылок, чат с инструментами |
| **Аналитика** | `insights/*` | read-only отчёты для администратора |
| **Обслуживание** | `housekeeping.py` | бэкапы, очистка, прогрев провайдеров |

### 3.4. Инфраструктурный слой

- `config.py` — двухуровневая конфигурация:
  - `Settings` из `.env` — секреты и пути;
  - `AppConfig` из `config.yaml` — источники, лимиты, веса, `matching`, `mixes`, `analytics`.
- `db.py` — async SQLAlchemy + Postgres (`asyncpg`), подключение из `DATABASE_URL`, миграции Alembic на старте.
- `models.py` — таблицы Hub, включая `embedding_spaces`/`embeddings` (pgvector, необязательное расширение).
- `net.py` — общие `httpx`-клиенты, rate limiter, retry/backoff, `Priority` для фоновых задач.
- `events.py` — in-process pub/sub для SSE.
- `security.py` — Fernet-шифрование секретов, хеширование токенов сессий.
- `logging_setup.py` — JSON-логи в stdout.
- `housekeeping.py` — ежедневные задачи и smoke-тест провайдеров.

---

## 4. Модель данных

Файл: `hub/app/models.py`, миграции: `hub/migrations/versions/`.

### Группы таблиц

| Группа | Таблицы | Назначение |
|---|---|---|
| Пользователи и доступ | `users`, `refresh_tokens`, `oauth_links`, `login_attempts`, `bootstrap_state`, `invites`, `email_codes` | локальные аккаунты, сессии (семьи refresh-токенов), внешние входы, лимитер попыток, одноразовый bootstrap |
| ИИ-учёт | `assistant_daily_usage`, `ai_usage` | лимиты и стоимость |
| Музыкальная библиотека | `albums`, `tracks`, `uploads` | собственные файлы и метаданные |
| Каталог | `catalog_cache` | TTL-кэш ответов Deezer/hitmoz/Last.fm и т. п. |
| Загрузки | `download_batches`, `download_items`, `pending_playlist_adds` | очередь и восстановление порядка плейлиста |
| Фоновые задачи | `jobs` | персистентная очередь |
| Ассистент | `assistant_tasks`, `assistant_chats` | задачи распознавания и сохранённые чаты |
| Импорт | `imports`, `import_collections`, `import_items`, `source_map` | перенос коллекций и общий кэш соответствий |
| История | `play_events`, `dislikes`, `favorite_subjects`, `search_history` | события, дизлайки, алиасы |
| Рекомендации | `mix_settings`, `mixes`, `mix_items`, `wave_sessions`, `wave_items`, `smart_sessions`, `smart_items`, `smart_hidden`, `embedding_spaces`, `embeddings` | состояние и аналитика рекомендаций, звуковые векторы (pgvector) |

### Ключевые идентификаторы

- **`ref`** — каталожный идентификатор: `dz:<id>`, `hm:<id>`, `file:<provider>:<id>`; библиотечный трек адресуется
  `lib:<uid>`.
- **`uid`** — UUID трека, альбома и артиста, публичный и единственный идентификатор каталога; в legacy-файлы и при
  экспорте/материализации пишется как `WEAVER_TRACK_ID` / `WEAVER_ALBUM_ID`.
- **`fingerprint`** — нормализованный `artist|title` для дедупликации.
- **`event_id`** — клиентский ID события; повторная отправка не создаёт дубль.
- **`mix_id` / `session_id`** — контекст рекомендаций.

### Важные инварианты

1. **Названия и ID не смешиваются без проверки**: `source_map` хранит подтверждённые соответствия внешних ID каталогу.
2. **Порядок плейлиста восстанавливается** через `pending_playlist_adds`, включая `needs_review` и рестарты.
3. **Клиентские скробблы дедуплицируются** с собственными событиями приложения.
4. **Импортированные ♥ не считаются «своими»** для профиля вкуса.
5. **Миксы и волны не читают аналитические поля** `origin`, `client`, `restart_of` — это только телеметрия.

---

## 5. Фоновая обработка

### 5.1. Очередь задач

Файл: `hub/app/jobs/queue.py`.

- Очередь хранится в таблице `jobs` Postgres.
- Атомарный claim через `SELECT ... FOR UPDATE SKIP LOCKED` и `UPDATE ... RETURNING` с повтором предиката.
- При старте «зависшие» `running` возвращаются в `queued`.
- Повтор с экспоненциальной задержкой, `PermanentError` завершает сразу.
- Приоритеты:
  - `priority >= 0` — пользовательские задачи;
  - `PRIORITY_IMPORT = -10` — импорт и миксы;
  - фоновые задачи занимают не все воркеры: `background_slots() = workers - 1`.
- `notify()` будит воркеры после коммита.
- `WorkerPool` — набор asyncio-задач.

### 5.2. Зарегистрированные job-хендлеры

| Kind | Модуль |
|---|---|
| `download_item` | `jobs/downloads.py` |
| `expand_batch` | `jobs/downloads.py` |
| `mix_build`, `mix_sync` | `mixes/core.py` |
| `embedding_backfill` | `mixes/embedding_jobs.py` (фон, `PRIORITY_IMPORT`, батчи ≤64 ключей, continuation) |
| `import_auth`, `import_fetch`, `import_resolve`, `import_playlists`, `import_finish` | `imports/core.py` |
| `assistant_task` | `ai/pipeline.py` |

### 5.3. Фоновые циклы

| Цикл | Модуль | Частота |
|---|---|---|
| `scheduler_loop` | `housekeeping.py` | раз в сутки, в `backup_hour` |
| `schedule_loop` | `mixes/core.py` | проверка пользователей, которым пора собрать микс |
| `playlist_adds_loop` | `jobs/downloads.py` | каждые 30 секунд |
| SSE keepalive | `api/events.py` | `ping` каждые 20 секунд |

---

## 6. Ключевые сквозные потоки

### 6.1. Аутентификация

```text
Login form
  → POST /api/auth/login
  → users.password_hash (argon2id, локальная учётка Hub)
  → access JWT (HS256, 15 мин) в HttpOnly hm_session
  → refresh-токен (30 дней, sha256 в refresh_tokens с family_id/device_id) в hm_refresh (path /api/auth)
  → hm_device (HttpOnly) — устройство сессии
```

Дополнительно:

- доступ проверяется по подписи и `exp` JWT; роль для админских endpoint'ов читается из БД, а не из токена;
- `POST /api/auth/refresh` ротирует refresh; строка читается `SELECT … FOR UPDATE`, поэтому одновременные запросы
  устройства сериализуются. Пара, выданная при ротации, лежит в `replacement_enc` (Fernet) окно идемпотентности
  (10 с), чтобы параллельный refresh того же устройства не разлогинивал; повтор старого токена вне окна отзывает
  всю семью;
- `GET /api/auth/sessions` и `DELETE /api/auth/sessions/{family_id}` — только живые сессии (`last_used_at` —
  последняя ротация), отзыв семьи;
- `must_change_password` (bootstrap-токен, CLI-сброс) закрывает всё, кроме входа, refresh, выхода, `me` и смены пароля;
- инвайты — `invites`; email-регистрация — `email_codes` + SMTP; лимит попыток входа — `login_attempts` в Postgres:
  3 неудачи **одного имени** за 30 с, тем же счётчиком ограничен перебор bootstrap-токена;
- OIDC — Relying Party (`oidc.py`): discovery, Authorization Code + PKCE, `state`/`nonce`; связь `iss`+`sub` в
  `oauth_links`, автопривязки по email нет; Hub не является OIDC Provider;
- любой запрос, кроме `/healthz` и логина, требует cookie;
- `current_user()` освобождает транзакцию аутентификации до входа в долгий endpoint.

### 6.2. Поиск и каталог

```text
GET /api/search
  → библиотека (локальные tracks)
  → Deezer (основной каталог)
  → fallback hitmoz
  → ownership annotation
```

Для «Файлов»:

```text
GET /api/search/providers
  → hitmoz / hitmos_fm / ytdlp / yt_reupload / soundcloud
  → опционально soulseek
  → Candidate + file_ref: "file:<provider>:<id>"
```

### 6.3. Загрузка трека

```text
POST /api/downloads
  → DownloadBatch + DownloadItem(status=queued)
  → job expand_batch (для альбомов/артистов)
  → job download_item
      1. resolve_catalog_meta
      2. find_existing — уже в библиотеке?
      3. russian_original — кириллический оригинал
      4. Soulseek (если включён)
      5. файл, который пользователь только что слушал
      6. provider_order: поиск → rank → fetch
      7. postcheck: ffprobe, длительность, тишина
      8. tagger + importer → staging → блоб
      9. catalog_commit в одной транзакции: блоб → track → download item `done` (+ `library_track_id`/`uid`)
     10. committed_effects (best-effort, побочные эффекты Hub)
          → imports_done / mixes_done: перезапись плейлистов импорта, синк микса
     11. catalog_reconcile в housekeeping: missing_blob/missing_cover, orphan_blob — без индексации бакета
```

Особые случаи:

- явный русский трек ищет «без цензуры»;
- выбранный re-upload может заменить цензурированную версию как `[v2]`;
- без каталожной записи элемент уходит в `needs_review`;
- `needs_review` не блокирует более поздние готовые песни;
- «тихие» загрузки (`star`, `import`, `mix`, `wave`) не показываются пользователю как обычные.

### 6.4. Прослушивание до загрузки

```text
GET /api/listen?ref=…
  → выбрать файл так же, как для загрузки
  → запомнить pick в catalog_cache на 30 дней

GET /api/listen/stream?ref=…
  → library file, server copy, preview или light-вариант
  → Range → 206
```

- Серверные копии лежат в `DATA_DIR/cache/listen`.
- Для источников без plain HTTP audio (SoundCloud/HLS) сначала скачивается копия.
- `q=mobile` → Ogg Opus 160 kbps, копии в `DATA_DIR/cache/listen-light`.
- `X-Weaver-Listen-Kind` и `X-Weaver-Variant` сообщают клиенту, что именно отдано.

### 6.5. История и вкус

```text
POST /api/plays/events
  → PlayEvent (start/skip/finish/like/unlike/dislike/undislike)
  → дедупликация по event_id
  → заполнение ref ↔ uid из каталога Hub
  → клиентские скробблы (POST /api/plays/scrobble)
```

Профиль вкуса:

- `mixes/taste.py` — v1;
- `mixes/taste_math.py` — v2;
- `mixes/taste_snapshot.py` — явный snapshot входных данных;
- `mixes/taste_select.py` — геометрия и выбор seeds.

### 6.6. «Микс дня»

```text
schedule_loop
  → due_users()
  → enqueue mix_build
  → build_for(user)
      → profile = build_profile(user)
      → generators: favorites, stash, ytm_radio,
        lastfm_similar, deezer_radio, yandex_similar,
        similar_artists, new_releases, yandex_wave
      → merge → keep → score
      → sound term: точный SQL-скан векторов в Postgres (pgvector); недостающие ключи — в `embedding_backfill`
      → select_songs (50 + reserve)
      → order
      → name_mix
      → save Mix + MixItem
      → quiet downloads
      → плейлист Hub «Микс дня»
  → mix_sync после завершения загрузок
      → замена неудачных песен резервом
      → обновление плейлиста
      → очистка старых ненужных файлов
```

Ключевые модули:

- `mixes/build.py` — генераторы, фильтры, скор, порядок, название;
- `mixes/core.py` — жизненный цикл микса, плейлист, загрузки, очистка;
- `mixes/resolve.py` — сопоставление «исполнитель — название» с каталогом;
- `mixes/sources.py` — Last.fm, YouTube Music radio, Yandex;
- `mixes/embedder.py` — клиент embedder (`POST /v2/compute`: пачка `items [{key, url|path}]` → `results {key: {vector, seconds}}` и `rejected [{key, error}]`; `POST /text` → вектор) и модели геометрии вкуса;
- `mixes/vector_store.py` — владелец таблиц `embedding_spaces`/`embedding_revisions`/`embeddings`/`embedding_failures`, запись в pending-ревизию, идемпотентный upsert, атомарная публикация `snapshot_digest`/активной ревизии, exact SQL similarity (v1/v2), text→vector обёртка, деградация без pgvector;
- `mixes/geometry.py` — центрированная геометрия v2, facets, PCA-проекция;
- `mixes/embedding_jobs.py` — очередь `embedding_backfill`, стартовый триггер бэкфилла, permanent-ошибки ключей и переходный read-only `/v2/shadow`.

### 6.7. «Моя волна»

Файл: `mixes/wave.py`.

- Сессия хранит пул кандидатов, выданные треки, последние 50 проигранных, скипы и лайки.
- `start` создаёт сессию:
  - без seed — от профиля вкуса;
  - по треку;
  - по исполнителю;
  - по артисту Hub («Радиостанции»).
- `next` принимает события с последнего вызова и выдаёт до 5 треков.
- Скип < 30 секунд или дизлайк понижают исполнителя и похожие по звуку треки.
- ♥ или дослушанный трек добавляют радио YouTube Music в пул.
- Исполнитель играет не чаще одного раза в 8 треков.
- `WaveItem` фиксирует выдачу для аналитики.

### 6.8. «Умное перемешивание»

Файл: `mixes/smart.py`, чистые правила — `mixes/smart_order.py`.

- Контекст: `liked` или `playlist:<id>`.
- Свои песни перемешиваются алгоритмом «fewer repeats».
- Рекомендации вставляются после каждых 2–3 своих песен.
- Кандидаты берутся из генераторов микса.
- Учитываются звуковая близость и поведение в сессии.
- `smart_hidden` — «не рекомендовать в этом плейлисте», не глобальный дизлайк.
- Плейлист никогда не меняется самим шаффлом.

### 6.9. Импорт коллекции

Модули: `imports/sources/*`, `imports/resolve.py`, `imports/apply.py`, `imports/core.py`.

```text
источник (Yandex / Spotify export)
  → Snapshot
  → ImportCollection + ImportItem
  → import_resolve: owned / exact / probable / not_found
  → apply:
      ♥ в порядке сервиса
      плейлисты Hub
      загрузки с низким приоритетом
  → import_finish
```

`source_map` общий для всех пользователей: повторный импорт тех же песен почти не ищет каталог.

### 6.10. ИИ-ассистент

Два режима:

1. **Задача распознавания** (`ai/pipeline.py`):
   - скриншоты → vision-модель;
   - ссылка → точные данные без LLM;
   - текст → LLM или быстрый путь «Artist - Title»;
   - результат → карточка подтверждения;
   - только после `confirm_task` создаются загрузки и плейлисты.

2. **Свободный чат** (`ai/agent.py`):
   - LLM с инструментами;
   - чтение аккаунта, библиотеки, плейлистов, импортов, загрузок;
   - изменения ♥, плейлистов, загрузок;
   - удаление плейлиста или файлов — только через proposal + подтверждение.

Лимиты: `assistant_daily_usage`, `ai_usage`, `ai/limits.py`.

### 6.11. Аналитика администратора

Модули: `insights/*`, `api/insights.py`.

Принципы:

- только чтение (никаких INSERT/UPDATE/enqueue при GET; `taste_select.prepare`/`maps.project` вызываются с `read_only=True`);
- без сети и без изменений (геометрия вкуса читается из Postgres; при недоступном pgvector — `pgvector_unavailable`, при отсутствии опубликованной ревизии — `stale_space`);
- `Cache-Control: no-store`;
- те же расчёты вкуса, что и в продакшене;
- исключение тестовых пользователей через `analytics.exclude_users`.

---

## 7. Embedder: архитектура сервиса

```text
┌─────────────────────────────────────────────────────┐
│ embedder (FastAPI, stateless)                       │
│                                                     │
│  /healthz                                           │
│  POST /v2/compute   — аудио/URL → векторы (пачка)   │
│  POST /text         — текст → вектор                │
│  /embed, /embed/{key}, /similarity, /vectors,       │
│  /v2/*               — 410 (перенесены в Hub)       │
│                                                     │
│  ┌────────────┐   ┌────────────┐                   │
│  │ audio      │──►│ Engine     │                   │
│  │ URL/ffmpeg │   │ + Model    │                   │
│  └────────────┘   │ MuQ-MuLan /│                   │
│                   │ FakeModel  │                   │
│                   └────────────┘                   │
└─────────────────────────────────────────────────────┘
```

### Компоненты

| Модуль | Роль |
|---|---|
| `app/main.py` | HTTP API: `POST /v2/compute`, `POST /text`, `/healthz`; store-backed маршруты отвечают 410; auth по токену |
| `app/config.py` | настройки из env (`EMBEDDER_MODEL_REPO` — имя модели/пространства) |
| `app/audio.py` | скачивание URL, путь в библиотеке, decode через ffmpeg |
| `app/models.py` | `Model` protocol, `MuQ-MuLan`, `FakeModel`, выбор GPU |
| `app/worker.py` | `Engine` — ленивая загрузка модели, выгрузка по idle, сериализация вызовов |
| `app/bench.py` | замер скорости |

### Ключевые особенности

- Модель загружается **по требованию** и выгружается после `idle_unload_s`.
- GPU общая: если свободно меньше `min_free_gpu_mb`, выбрасывается `GpuBusy`, воркер повторяет позже.
- Embedder stateless: `POST /v2/compute` принимает пачку `[{key, url|path}]` и возвращает `model`, `dim`, `results {key: {vector, seconds}}` и `rejected [{key, error}]`; `POST /text` — текст → вектор; очереди и постоянного хранилища нет.
- Векторы хранятся в Postgres (pgvector) под владением домена рекомендаций; `embedding_spaces`/`embedding_revisions`/`embeddings`/`embedding_failures`, пространство `(model, geometry_version)`.
- Запись идёт в pending-ревизию, активная ревизия и `snapshot_digest` переключаются атомарно одной транзакцией; потребители читают только опубликованную активную ревизию.
- `space_id` + `snapshot_digest` защищают от смешивания координат разных пространств/снимков; устаревший профиль/ревизия получает 409 `stale_space` (`EmbedderSpaceExpired`).
- Permanent-ошибки бэкфилла по ключу пишутся в `embedding_failures` и не блокируют остальные ключи; при старте Hub с embedder и pgvector ставится `embedding_backfill` библиотеки.
- v2-геометрия (facets, центрирование, PCA) и SQL-похожесть живут в Hub (`mixes/geometry.py`, `mixes/vector_store.py`); при недоступном `vector` звук деградирует до `sim: null`, карта — `pgvector_unavailable`.
- Тесты используют `FakeModel`; реальная модель — отдельный маркер `gpu`.

---

## 8. PWA: архитектура фронтенда

### 8.1. Слои

```text
web/src/
  main.tsx           — монтирование, service worker, update watcher
  App.tsx            — загрузка сессии, роутинг, layout, провайдеры
  api/
    client.ts        — fetch, cache, ошибки, upload, stream URL
    types.ts         — контракт API
  lib/               — состояние и поведение
  components/        — переиспользуемые UI-блоки
  pages/             — экраны
  public/            — manifest, иконки, service worker
  mock/              — Vite mock API
```

### 8.2. Роутинг

- Хэш-роутер собственной реализации: `lib/router.tsx`.
- `App.tsx` содержит таблицу маршрутов.
- `history.state` хранит `idx`, `from` и `fromSection` (источник перехода); раздел определяется по пути
  (`sectionOf`). Кнопка «Назад» (`goBack`) возвращает по истории только внутри текущего раздела, иначе делает
  `replace` на родительский `fallback`; «Свернуть» плеера использует `goBackHistory` с прежней логикой.
- `STANDALONE` и `EMBEDDED`:
  - в браузере доступны все экраны;
  - внутри Android WebView — только разделы Хаба, навигация нативная.
- Неизвестный маршрут ведёт на `/home` или `/search`.

### 8.3. Состояние и поведение

| Модуль | Роль |
|---|---|
| `lib/session.ts` | контекст текущего пользователя |
| `lib/listen.ts` | собственный браузерный плеер, очередь, отчёты о прослушивании |
| `lib/player.ts` | мост в Android-плеер через `WeaverAndroid` |
| `lib/wave.ts` | клиент «Моей волны» |
| `lib/smartShuffle.ts` | клиент умного шаффла |
| `lib/plays.ts` | отправка событий и launch-контекст |
| `lib/stars.ts` | типизированные ♥ |
| `lib/dislikes.ts` | дизлайки |
| `lib/events.ts` | единый SSE-клиент |
| `lib/actions.ts` | запуск загрузок |
| `lib/notify.ts` | уведомления и бейдж загрузок |
| `lib/capabilities.ts` | проверка `/healthz` на возможности сервера |
| `lib/update.ts` | перезагрузка при новом `web_build` |
| `lib/shareStore.ts` | чтение Share Target из IndexedDB |
| `lib/desktop.ts` | детект десктопа |
| `lib/waveAudio.ts`, `lib/waveGlow.ts` | визуализация волны |

### 8.4. Компоненты

- `TabBar`, `MiniPlayer`, `PlayerSpacer`;
- `Overlays` — тосты и диалоги;
- `TrackMenu`, `LikeButton`, `candidate`;
- `catalog`, `pickers`, `ui`;
- `Wave`, `WaveHero`, `WaveGlow`;

### 8.5. Админ-панель `/admin/`

Администрирование полностью вынесено из PWA в отдельную Vite-сборку `admin/` (раздаётся Hub по `/admin/`).
PWA не содержит маршрутов `/admin*`, раздела «Пользователи и приглашения», админ-аналитики, Soulseek-диагностики и
админ-инструментов библиотеки; в `web/src` нет вызовов `/api/admin/*`.

Экраны админ-панели (hash-роутер `admin/src/router.tsx`): настройки инстанса (`#/settings/*`), пользователи и
приглашения (`#/users`, `#/users/<id>?tab=...`), глобальная аналитика (`#/insights`), веса песен (`#/taste`),
разложение веса трека (`#/users/<id>/track?key=...`), детали микса/волны (`#/mix/<id>`, `#/wave/<sid>`),
диагностика (`#/diagnostics`: Soulseek, `/healthz`, smoke-проверка провайдеров) и OIDC-провайдеры (`#/oidc`).
Графики аналитики — SVG/CSS-токены (`admin/src/components/charts/*`), без внешних ресурсов. Управление
библиотекой/файлами (merge/move/delete/cover, загрузка в существующий альбом) перенесено из PWA в отдельный
change `add-admin-storage-management`; серверные endpoint'ы и capability `library_admin_edit_v1` сохранены.

### 8.6. Service worker

Файл: `web/public/sw.js`.

- Кэширует app shell и hashed assets.
- Никогда не кэширует `/api/*`.
- Обрабатывает `POST /share-target`.
- Хранит входящие файлы в IndexedDB.
- Обрабатывает клики по уведомлениям.
- BUILD_ID вставляется Vite при сборке.

### 8.7. Интеграция с Android

Через `window.WeaverAndroid`:

- `playQueue(itemsJson, index)`;
- `playWave(waveJson)`;
- `pauseNative()`;
- `webPlayer(visible)`;
- `shareText(...)`.

Правило: одновременно играет только один плеер — либо нативный, либо страничный.

---

## 9. Внешний доступ

В проекте **нет** собственного шлюза, обратного SSH-туннеля, reverse proxy или скриптов настройки VPS.
Компонент `gateway/` удалён. Доступ из интернета обеспечивает **NetBird** или аналогичная VPN/mesh-сеть:

- Hub слушает локальный порт `8080`;
- адрес клиентов задаётся в `.env`: `PUBLIC_HUB_URL`;
- этот адрес используется для приглашений и QR-кодов;
- DNS, TLS, маршрутизация и проверка доступа — на стороне выбранного VPN/mesh-решения.

Проверка после настройки: клиент VPN подключён, `http://<hub-host>:8080/healthz` отвечает.

---

## 10. Тестирование и инструменты

### Hub

- `pytest`, `pytest-asyncio`, `pytest-xdist`, `respx`.
- `hub/tests/conftest.py`:
  - один раз прогоняет Alembic-миграции в шаблон;
  - каждый тест получает копию БД;
  - поднимает приложение in-process через `httpx.ASGITransport`;
  - отключает фоновые задачи;
  - подменяет LLM, SMTP, embedder, Last.fm, внешние источники.
- `hub/tests/support.py` — `FakeProvider`, `FakeDeezer` и помощники.
- Отдельный маркер `network` для тестов с реальной сетью.
- `ruff` — линтер.

### Embedder

- `FakeModel` для детерминированных тестов.
- `tests/test_real_model.py` — отдельный прогон с настоящей моделью.
- `app/bench.py` — замер на файлах библиотеки.

### Eval

- `eval/run_eval.py` — precision/recall распознавания скриншотов.
- `eval/expected.example.json` — формат ожиданий.
- Требование: recall ≥ 0.90.

### Release

- `scripts/release-android.ps1` — сборка Android APK, bsdiff-патчи, проверка подписи и хэшей, публикация через Hub.
  Скрипт выпуска Android пока использует Windows/PowerShell-пути; это не относится к Linux-хосту сервера.

---

## 11. Архитектурные инварианты и сквозные решения

1. **Hub — источник истины для пользователей, ♥, плейлистов и каталога.**
   Отдельного медиасервера нет: учётные записи, ♥, плейлисты, история и файлы библиотеки принадлежат Hub.

2. **Стабильные ID важнее путей.**
   `WEAVER_TRACK_ID` и `WEAVER_ALBUM_ID` пишутся только при экспорте/материализации (и остаются в legacy-файлах), поэтому правка метаданных и логического пути не перезаписывает блоб.

3. **Двухуровневая конфигурация.**
   Секреты — только `.env`; поведение — `config.yaml`. `config.yaml` монтируется read-only.

4. **Фоновая работа не должна мешать пользователю.**
   `Priority` в `net.py` и отрицательные приоритеты задач отдают сеть и воркеры пользовательским действиям.

5. **Все внешние ответы кэшируются.**
   `catalog_cache` с TTL; пики прослушивания — до 30 дней; `source_map` — бессрочно.

6. **Идемпотентность.**
   `event_id`, уникальные ключи, `pending_playlist_adds`, повторная отправка батчей, восстановление после рестарта.

7. **Единый контракт API.**
   `app/api/schemas.py` — pydantic-модели; `hub/API.md` — документация; PWA и Android используют одни и те же endpoint’ы.

8. **Безопасность.**
   HttpOnly cookie, Fernet для секретов, SHA-256 для токенов сессий, ограничение попыток входа, изоляция embedder/slskd/youtube-pot.

9. **Аналитика не влияет на рекомендации.**
   Поля `launch_id`, `origin`, `client` читаются только `insights/*`.

---

## 12. Риски и ограничения архитектуры

1. **Один процесс Hub.**
   `EventBus` и часть runtime-состояния (`wave._rt`, `smart`-сессии) живут в памяти процесса. Запуск uvicorn с несколькими workers сломает SSE и часть состояния. Это осознанное решение для домашнего сервиса.

2. **Postgres как единственная БД.**
   Параллельная запись масштабируется, но требует обслуживания: миграции только через Alembic, бэкапы — `pg_dump --format=custom` с проверкой восстановления в отдельную базу.

3. **Единственный источник истины и единственная БД.**
   Собственного медиасервера нет, поэтому нет и расхождения состояний между Hub и внешним сервером;
   цена — Hub отвечает за каталог, стриминг и пользовательские данные целиком.

4. **Bind mount медиатеки и права доступа.**
   Каталоги `/srv/music` должны быть доступны контейнерам на чтение и запись; файлы, созданные Hub’ом,
   могут принадлежать root. Это стоит учитывать при ручной правке библиотеки.

5. **GPU разделяется с другими задачами.**
   Embedder может не загрузить модель при нехватке памяти; Hub должен продолжать работать без звукового признака.

6. **Внешние источники нестабильны.**
   Верстка hitmoz/hitmos.fm, поведение YouTube, SoundCloud и Soulseek могут меняться. Есть smoke-тест провайдеров и `needs_review`.

7. **Документация частично внешняя.**
   README ссылается на `PLAN.md`, `MIXES.md`, `INSIGHTS.md`, которых нет в репозитории. `hub/API.md` — самый полный внутренний контракт.

8. **Android-приложение вне репозитория.**
   `android/` — отдельный git-репозиторий; релизный скрипт пока зависит от Windows-путей (`B:\Music`, `B:\AndroidEmu`) и не входит в Linux-развёртывание сервера.

9. **Внешний доступ не входит в проект.**
   Нет встроенного шлюза и проверки состояния NetBird/VPN: если доступ снаружи не работает, это диагностируется
   средствами выбранной mesh-сети, а не Hub’а.

---

## 13. Точки расширения

| Что добавить | Куда |
|---|---|
| Новый источник загрузок | реализовать `Provider` из `hub/app/providers/base.py`, зарегистрировать в `hub/app/services.py`, добавить в `config.yaml → sources` |
| Новый каталог | модуль в `hub/app/catalog/`, свой `ref`-префикс, клиент в `Services`, маршруты в `api/catalog.py` |
| Новый источник импорта | модуль в `hub/app/imports/sources/`, возвращающий `Snapshot` |
| Новый генератор микса | функция в `hub/app/mixes/build.py`, вес в `MixesCfg.weights`, название в `GENERATOR_TITLES` |
| Новая модель эмбеддингов | реализовать `Model` protocol в `embedder/app/models.py` и выбрать её в `load_model` |
| Новая страница PWA | компонент в `web/src/pages/`, маршрут в `web/src/App.tsx` |
| Новая фоновая задача | `@handler("kind")` + `enqueue()` в транзакции |
| Новый тип события SSE | `EventBus.publish()` + обработчик в `web/src/lib/events.ts` |

---

## 14. Итоговая схема компонентов

```text
                         ┌─────────────────────────┐
                         │        Android          │
                         │  Tempus + WebView PWA   │
                         └───────────┬─────────────┘
                                     │
                          NetBird / аналог (VPN/mesh)
                                     │
        ┌────────────────────────────▼────────────────────────────┐
        │                    Docker Compose                       │
        │                                                        │
        │  ┌────────────────────────────────────────────────┐   │
        │  │                      Hub                       │   │
        │  │                                                │   │
        │  │  API routers                                   │   │
        │  │  Auth / Accounts                               │   │
        │  │  Catalog                                       │   │
        │  │  Providers + Matching                          │   │
        │  │  Downloads + Job queue                         │   │
        │  │  Library + Tagger                              │   │
        │  │  Listen + Light                                │   │
        │  │  Plays + Favorites                             │   │
        │  │  Mixes / Wave / Smart                          │   │
        │  │  Imports                                       │   │
        │  │  AI Assistant                                  │   │
        │  │  Insights                                      │   │
        │  │  SSE EventBus                                  │   │
        │  └────────────┬──────────────┬──────────────────┘   │
        │               │              │                       │
        │        ┌──────▼───┐   ┌──────▼───────┐               │
        │        │ Embedder │   │ youtube-pot  │               │
        │        │ MuQ-MuLan│   │ yt-dlp PO    │               │
        │        └──────────┘   └──────────────┘               │
        │                                                      │
        │  slskd (опционально)                                 │
        │                                                      │
        │  MUSIC_ROOT: staging/ .backups/                        │
        │  S3: audio/ covers/ manifests/ (blobs sha256)          │
        └────────────────────────────────────────────────────────┘
```

Ключевая идея архитектуры: **Hub — это и есть сервис**, который соединяет внешние источники музыки, собственный каталог, объектное хранилище библиотеки (S3/блобы), историю прослушивания, пользовательские данные и рекомендательную систему. Внешнего медиасервера нет: Hub отвечает и за воспроизведение, и за каталог, и за учётные записи. Embedder — за звуковую близость, PWA/Android — за интерфейс.

### S3 capability checklist (RustFS / external S3)

The `storage.backend` seam is written against the common S3 subset; the Hub does not rely on provider-specific
features. Verified on RustFS (`rustfs/rustfs:1.0.0-alpha.80`, the compose default) and exercised by the `s3`
test marker (`HUB_S3_TESTS=1`):

| Capability | Supported subset used by the Hub |
|---|---|
| `PUT` / `GET` / `HEAD` / `DELETE` | whole objects; a `Path` upload uses the SDK's multipart handling |
| Range reads | single `bytes=start-end` and suffix ranges (`get_range`, `iter_range`) |
| Multipart | provider-managed for large uploads; no explicit abort/list API used |
| Server-side copy | `CopyObject` for `pending/<uuid>` → `audio/<sha256>` promotion |
| Listing | `ListObjectsV2` by prefix, used by GC (`audio/`, `covers/`, `pending/`) |
| Presigned GET | `GET` with a short TTL; a backend without presign falls back to `/api/media/blob/<sha256>` |
| Versioning | enabled at startup when the provider supports it (RustFS does); absence is logged, not fatal |
| Conditional GET | `ETag` is the `sha256`; the Hub does not depend on `If-Match`/`If-None-Match` for correctness |
| Quotas | no standard S3 API: the Hub reports `bucket_bytes`; a quota is provider configuration or absent |

Objects are immutable after promotion, so conditional writes are not needed. A provider that lacks presign,
versioning or a quota still works: those paths are optional and degrade to the fallbacks above.
