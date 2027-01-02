## Why

Пользователь сообщил об ошибке «Не удалось скачать выбранный файл: ytdlp: YouTube запросил проверку «не робот»…».
Диагностика показала: закреплённые в Хабе `yt-dlp==2026.10.26` и `yt-dlp-ejs==0.8.0` несовместимы с текущим
JS-плеером YouTube. Встроенный EJS-решатель падает с `TypeError: a.addOnDisposeCallback is not a function`
и на Deno, и на Node, после чего клиент `mweb` не отдаёт пригодные форматы (SABR/only images) и/или yt-dlp
получает bot-check. В контейнере проверено, что связка `yt-dlp==2026.12.12` + `yt-dlp-ejs==0.9.0` с `mweb` и
`youtube-pot` успешно решает challenge и отдаёт формат для `https://www.youtube.com/watch?v=j0XwN7EuKvY` без cookies.

## What Changes

- **As-Is:** `hub/pyproject.toml` и `hub/uv.lock` фиксируют `yt-dlp==2026.10.26` и `yt-dlp-ejs==0.8.0`
  (плюс `bgutil-ytdlp-pot-provider==2.0.2`); `hub/app/providers/ytdlp.py` использует `player_client: mweb`,
  `js_runtimes` (Deno/Node/Bun) и локальный `yt_dlp_ejs` либо `remote_components=["ejs:github"]`, если пакет
  не установлен. На этих версиях JS-challenge YouTube падает, форматы не извлекаются, пользователь видит
  bot-check.
- **Новое:** поднять пины до `yt-dlp==2026.12.12` и `yt-dlp-ejs==0.9.0`, пересобрать `hub/uv.lock` через
  `uv lock` (остальные зависимости не менять, если lock сам не требует), пересобрать образ Хаба. Код
  `hub/app/providers/ytdlp.py` и `hub/app/providers/reuploads.py` менять не планируется, если новые версии
  сохраняют совместимость с текущими опциями (`js_runtimes`, `remote_components`, `extractor_args`, `mweb`,
  PO-провайдер). При обнаружении реальной несовместимости — минимальная правка и тест.
- Обновить `README.md`: при ошибке JS-challenge/SABR пересобрать образ с актуальными `yt-dlp`/`yt-dlp-ejs`
  (пины в `hub/pyproject.toml`, `uv lock`); cookies/`YTDLP_COOKIES_FILE`/прокси — следующий шаг, если YouTube
  всё равно требует вход, без обещания, что cookies всегда решают проблему.
- Добавить в `hub/tests/test_youtube_access.py` проверку установленных версий/локального EJS-решателя и
  сохранности настроек `js_runtimes`/PO-провайдера без сетевых запросов.

## Capabilities

### New Capabilities

Нет: change помечен `skip_specs: true` — это обновление закреплённых зависимостей, а не изменение контракта
или требований; поведение API/UI/каталога и базовые As-Is спецификации не меняются.

### Modified Capabilities

Нет.

## Impact

- **Зависимости:** `hub/pyproject.toml` (`yt-dlp==2026.12.12`, `yt-dlp-ejs==0.9.0`), `hub/uv.lock`
  (пересчитан `uv lock`; версии `yt-dlp`/`yt-dlp-ejs` и их артефакты, остальные пакеты без изменений).
  Dockerfile и `docker-compose.yml` не меняются: образ уже ставит зависимости через `uv sync --frozen`, а
  сервис `youtube-pot`/`bgutil-ytdlp-pot-provider==2.0.2` остаются прежними.
- **API и контракты:** без изменений; `DownloadItemOut`, `ListenOut`, SSE, `candidate_token`, тексты ошибок
  и `BOT_MESSAGE` остаются прежними. Новых полей и capability в `/healthz` нет.
- **БД:** схема и Alembic-миграции не меняются.
- **Фоновые задачи и клиенты:** очередь загрузок, идемпотентность, импорт/плейлисты и PWA/Android-клиенты не
  меняются; после пересборки образа YouTube-загрузки снова получают форматы через `mweb`/`youtube-pot`.
- **Тесты/документация:** `hub/tests/test_youtube_access.py`, `README.md`; проверки — `uv lock`,
  `pyright`, `ruff`, `pytest`, web-гейты и `openspec validate --strict`.
