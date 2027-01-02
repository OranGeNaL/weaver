## 1. OpenSpec

- [x] 1.1 Создать change `fix-youtube-ejs-challenge` (`proposal.md`, `design.md`, `tasks.md`,
  `.openspec.yaml` со `skip_specs: true`) с As-Is/решением, совместимостью, планом проверки и откатом.
- [x] 1.2 Проверить `openspec validate fix-youtube-ejs-challenge --strict`.

## 2. Зависимости

- [x] 2.1 В `hub/pyproject.toml` поднять `yt-dlp==2026.12.12` и `yt-dlp-ejs==0.9.0`, не меняя остальные
  зависимости.
- [x] 2.2 Выполнить `cd hub && uv lock`; проверить, что в `hub/uv.lock` ровно эти версии, а остальные
  пакеты не изменились. Убедиться, что `hub/Dockerfile` и `docker-compose.yml` правок не требуют.

## 3. Код и тесты

- [x] 3.1 Проверить совместимость `hub/app/providers/ytdlp.py` с новыми версиями (`mweb`, `js_runtimes`,
  `remote_components`, `extractor_args`, локальный `yt_dlp_ejs`, `youtube-pot`); при реальной несовместимости
  исправить минимально и добавить тест.
- [x] 3.2 Добавить в `hub/tests/test_youtube_access.py` тест установленных версий/локального EJS-решателя и
  настроек `js_runtimes`/PO-токенов без сетевых запросов; прогнать файл тестов.

## 4. Документация

- [x] 4.1 Обновить `README.md` (раздел YouTube/«не робот»): пересборка образа с актуальными
  `yt-dlp`/`yt-dlp-ejs` при JS-challenge/SABR, пины в `hub/pyproject.toml` и `uv lock`, текущие версии;
  cookies/`YTDLP_COOKIES_FILE`/прокси — следующий шаг без гарантии решения.

## 5. Гейты

- [x] 5.1 `cd hub && uv run pyright` (0), `uv run ruff check`, `uv run ruff format --check`.
- [x] 5.2 `cd web && npm run typecheck && npm run build && npm run test` (baseline 60).
- [x] 5.3 `cd hub && TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_ytdlp uv run pytest -q -n 4`
  (baseline 1543 passed / 103 skipped без ffmpeg; ffmpeg не устанавливать).
- [x] 5.4 `openspec validate fix-youtube-ejs-challenge --strict`.

## 6. Координатору

- [x] 6.1 Запустить `council-validate` для change'а и принять решение об архивации (задача координатора, не
  выполняется воркером).

## Меморандум council-validate

**Вердикт: PASS.**

**Проверка (1 советник, read-only):** пины `yt-dlp==2026.12.12` и `yt-dlp-ejs==0.9.0` согласованы между `hub/pyproject.toml` и `hub/uv.lock` (`uv lock --check` проходит, diff lock содержит только эти пакеты и их артефакты); `openspec validate fix-youtube-ejs-challenge --strict` valid. `hub/app/providers/ytdlp.py` совместим с новыми версиями: `mweb`, `js_runtimes`, `youtubepot-bgutilhttp` и локальный `yt_dlp_ejs` работают, `remote_components` не включается. Новый тест проверяет версии, наличие `core.min.js`/`lib.min.js` и настройки `_base_opts`, не тавтологичен. README корректно описывает пересборку и честно оговаривает, что cookies/прокси не гарантируют снятие проверки. Блокеров нет.

**Диагноз:** старые `yt-dlp 2026.10.26`/`yt-dlp-ejs 0.8.0` падали на текущем JS-плеере YouTube с `TypeError: a.addOnDisposeCallback is not a function` (и Deno, и Node), после чего `mweb` отдавал SABR-only/только изображения, а YouTube — bot-check. С `2026.12.12`/`0.9.0` в контейнере с `deno` + `mweb` + `youtube-pot` ролик `j0XwN7EuKvY` извлекается без cookies (формат 18); координатор подтверждает живой проверкой после пересборки образа.

**Решения владельца:** обновить закреплённые версии зависимостей и пересобрать образ; cookies (`YTDLP_COOKIES_FILE`) и прокси остаются следующим шагом, если YouTube всё равно требует вход/ограничивает запросы, без гарантии снятия проверки. Контракты/API/БД не меняются; `skip_specs: true` обоснован. Откат — вернуть прежние пины и `uv lock`/пересобрать образ.

**Доказательства:** `pyright` 0; `ruff check`/`format --check` чисто; полный pytest — **1545 passed / 105 skipped** (без ffmpeg, baseline + новый тест); web `typecheck`/`build`/`test` — **60 passed**; `openspec validate fix-youtube-ejs-challenge --strict` valid; `uv lock --check` ok. Task ids: worker `task_1f2eb5cdb9e0`; council `task_b5eb3c65d95e`.

**Уверенность:** высокая (проверено воспроизведением EJS-ошибки и успешным извлечением на новых версиях).
