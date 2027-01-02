## Context

Жалоба пользователя: «Не удалось скачать выбранный файл: ytdlp: YouTube запросил проверку «не робот»…».
Причина — не сетевой сбой и не cookies, а несовместимость закреплённой пары `yt-dlp==2026.10.26` +
`yt-dlp-ejs==0.8.0` с текущим JS-плеером YouTube: EJS-решатель падает с
`TypeError: a.addOnDisposeCallback is not a function` на Deno и Node; после этого `mweb` не отдаёт форматы
(SABR/only images) и/или yt-dlp получает bot-check. В контейнере проверено, что `yt-dlp==2026.12.12` +
`yt-dlp-ejs==0.9.0` с `mweb` и `youtube-pot` решают challenge и отдают формат для
`https://www.youtube.com/watch?v=j0XwN7EuKvY` без cookies.

### As-Is

- `hub/pyproject.toml`: `yt-dlp==2026.10.26`, `yt-dlp-ejs==0.8.0`, `bgutil-ytdlp-pot-provider==2.0.2`;
  `hub/uv.lock` закрепляет те же версии и артефакты.
- `hub/app/providers/ytdlp.py` (`_base_opts`): для YouTube выбирает `extractor_args.youtube.player_client =
  ["mweb"]`, передаёт `js_runtimes` найденных Deno/Node/Bun, `youtubepot-bgutilhttp.base_url` из
  `YTDLP_POT_BASE_URL`, а `yt_dlp_ejs` использует локально (`importlib.util.find_spec("yt_dlp_ejs")`), иначе
  добавляет `remote_components=["ejs:github"]`.
- `hub/Dockerfile` ставит зависимости через `uv sync --frozen --no-dev` из `hub/uv.lock`; `youtube-pot` в
  `docker-compose.yml` закреплён отдельно и с `yt-dlp` не связан.
- На закреплённых версиях JS-challenge падает с `addOnDisposeCallback`, форматы не извлекаются, пользователь
  видит bot-check/SABR-only.

## Goals / Non-Goals

**Goals:**
- Поднять `yt-dlp` до `2026.12.12` и `yt-dlp-ejs` до `0.9.0`, обновить `hub/uv.lock` без лишних изменений
  других зависимостей.
- Сохранить текущие настройки `mweb`, `js_runtimes`, `youtube-pot`/PO-токенов и поведение провайдера без
  изменений кода, если новые версии совместимы.
- Подтвердить совместимость тестами без сети и обновить README сценарием диагностики/пересборки.
- Оформить change как `skip_specs: true`: контракт и требования не меняются.

**Non-Goals:**
- Не менять API, статусы, тексты ошибок, схему БД, очередь задач, импорт/плейлисты и клиентов.
- Не менять `bgutil-ytdlp-pot-provider`/тег `youtube-pot` и не добавлять cookies/прокси по умолчанию.
- Не включать сетевые (`network`) тесты и не выполнять `council-validate`/архивацию в рамках воркерской
  задачи (это шаг координатора).
- Не переписывать логику поиска/метаданных/стриминга и не менять формат ошибок.

## Decisions

### 1. Почему `skip_specs: true`

Изменение не добавляет и не меняет пользовательских требований или контрактов: API, схемы, статусы,
ошибки и поведение источников остаются прежними. Меняются только закреплённые версии библиотек, чтобы
восстановить уже заявленное поведение YouTube-провайдера. Домены `catalog-acquisition`/`listening`
сохраняют As-Is спецификации; delta-спека не требуется. Это техническое обновление зависимостей, а не
новая функциональность.

### 2. Обновление зависимостей и lock

- В `hub/pyproject.toml` заменить `yt-dlp==2026.10.26` → `yt-dlp==2026.12.12` и `yt-dlp-ejs==0.8.0` →
  `yt-dlp-ejs==0.9.0`. Остальные пины не трогать.
- В `hub/` выполнить `uv lock`; проверить diff `hub/uv.lock`: изменились только `yt-dlp`/`yt-dlp-ejs`
  (версии, sdist/wheel, хэши) и при необходимости позиция корневого пакета `weaver-hub`; версии остальных
  пакетов совпадают с `master`.
- `hub/Dockerfile` и `docker-compose.yml` не менять: `uv sync --frozen` подхватит новые версии из `uv.lock`
  при пересборке образа. Обновление среды на хосте — пересборка образа Хаба (`docker compose up -d --build
  hub`), а не правка Dockerfile.

### 3. Совместимость кода и настройки EJS/PO-токенов

Ожидается, что `hub/app/providers/ytdlp.py` не требует изменений: `js_runtimes`/`remote_components`/
`extractor_args` и PO-провайдер уже проверены в контейнере на новых версиях. Если после обновления
обнаружится реальная несовместимость API (например, изменилась схема `js_runtimes`/`remote_components`,
параметр `extractor_args` или поведение `mweb`), правка делается минимально в `ytdlp.py` (и, при
необходимости, в `reuploads.py`) с добавлением регрессионного теста в `hub/tests/test_youtube_access.py`
без сетевых запросов. Локальный пакет `yt_dlp_ejs` содержит `yt/solver/core.min.js` и `lib.min.js`, поэтому
`_remote_ejs` остаётся `False`; `remote_components=["ejs:github"]` не включается. PO-провайдер
`bgutil-ytdlp-pot-provider==2.0.2` и `youtubepot-bgutilhttp.base_url` не меняются.

### 4. Владение данными, транзакции, идемпотентность и частичные сбои

Владелец данных не меняется: метаданные/кэш — `YoutubeAccess` и `YtdlpProvider` в памяти процесса,
загрузки — существующие `download_items`/`storage`/`library`. Новых таблиц, транзакций, блокировок и
миграций нет. Обновление зависимостей детерминировано (пины + lock) и не влияет на идемпотентность
очереди, повторные попытки `retry`/`cancel`/`delete`, дедупликацию метаданных и cooldown после отказов.
Частичный сбой обновления (например, несовместимый формат ответа YouTube или отсутствие формата)
обрабатывается существующими ветками `_run`/`_refusal_message`: пользователь получает прежние русские
сообщения (`BOT_MESSAGE`, `COOKIES_MESSAGE`, `RATE_MESSAGE` или `yt-dlp: ...`), а не новое поведение API.

### 5. Ошибки, API и совместимость

Форматы ответов API не меняются: `DownloadItemOut`, `ListenOut`, SSE-события, `candidate_token`,
`/app/*` и тексты ошибок прежние. `BOT_MESSAGE` остаётся для реального bot-check; после обновления он не
должен срабатывать из-за падения EJS-решателя. Capability в `/healthz` не добавляется, новая конфигурация
не вводится; существующие `YTDLP_POT_BASE_URL`, `YTDLP_COOKIES_FILE`, `YTDLP_CACHE_DIR`, `FFMPEG_BIN` и
переменные прокси работают как раньше. Старые конфиги и клиенты совместимы без изменений.

### 6. Документация

В `README.md` в разделе «YouTube просит проверку «не робот»» (и при необходимости в «Обновлении») указать:
- ошибки JS-challenge/SABR (`addOnDisposeCallback`, SABR/only images) лечатся пересборкой образа Хаба с
  актуальными `yt-dlp`/`yt-dlp-ejs`; пины живут в `hub/pyproject.toml`, после изменения выполняется
  `uv lock` в `hub/` и пересборка образа;
- текущие версии на момент change'а: `yt-dlp 2026.12.12`, `yt-dlp-ejs 0.9.0`;
- cookies (`YTDLP_COOKIES_FILE`) и прокси — следующий шаг, если YouTube всё равно требует вход/ограничивает
  IP; явно не обещать, что cookies всегда снимают проверку.

### 7. План проверки и откат

- `cd hub && uv lock` → в `hub/uv.lock` ровно `yt-dlp 2026.12.12` и `yt-dlp-ejs 0.9.0`, остальные версии не
  изменились (сравнение с `master`).
- `hub/tests/test_youtube_access.py`: существующие тесты `mweb`/PO-провайдера/отказов проходят; новый тест
  проверяет установленные версии, наличие локального EJS-пакета/решателя и то, что `_base_opts` не включает
  `remote_components` при локальном `yt_dlp_ejs` и сохраняет `js_runtimes`/PO-настройки (без сети).
- Гейты: `cd hub && uv run pyright` (0), `uv run ruff check`, `uv run ruff format --check`;
  `cd web && npm run typecheck && npm run build && npm run test` (baseline 60);
  `cd hub && TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_ytdlp uv run pytest -q -n 4`
  (baseline 1543 passed / 103 skipped без ffmpeg; ffmpeg не устанавливать);
  `openspec validate fix-youtube-ejs-challenge --strict`.
- Откат: вернуть прежние пины `yt-dlp==2026.10.26`/`yt-dlp-ejs==0.8.0` в `hub/pyproject.toml`, выполнить
  `uv lock` (или `git revert` коммита), пересобрать образ Хаба. Миграций БД и изменений данных нет; откат
  не затрагивает библиотеку, загрузки и клиентов.
