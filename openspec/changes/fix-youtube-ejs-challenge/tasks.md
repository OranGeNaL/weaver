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

- [ ] 6.1 Запустить `council-validate` для change'а и принять решение об архивации (задача координатора, не
  выполняется воркером).
