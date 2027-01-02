## 1. OpenSpec

- [x] 1.1 Создать change `manual-duration-warning` (`proposal.md`, `design.md`, `tasks.md`, delta `specs/catalog-acquisition/spec.md`, `.openspec.yaml` schema `spec-driven`) на русском с заголовками `### Requirement:` / `#### Scenario:`; описать As-Is/новое поведение, границу `chosen`, API/БД/клиенты, идемпотентность/ретраи, тесты и откат.
- [x] 1.2 Проверить `openspec validate manual-duration-warning --strict`.

## 2. Backend

- [x] 2.1 В `hub/app/library/probe.py` добавить `allow_duration_mismatch: bool = False` в `postcheck`; при mismatch и `True` возвращать `ok=True`, `reason=None`, добавлять русское предупреждение с фактической/ожидаемой длительностью, допуском и пометкой «файл сохранён по вашему выбору», затем продолжать проверку тишины; при `False` сохранить прежний отказ; битый/пустой файл и ошибка probe всегда `ok=False`.
- [x] 2.2 В `hub/app/jobs/downloads.py` добавить `allow_duration_mismatch: bool = False` в `try_candidates` и передавать в `probe.postcheck`; в `handle_download_item` ветка `if chosen:` передаёт `allow_duration_mismatch=True`, автоматические ветки — дефолт `False`; убедиться, что `url`, `candidate_index` и выбранный кандидат попадают в `chosen`, а `retry {}` оставляет `chosen=None` и строгий режим; проверить, что `check.warnings` попадают в `ImportSpec.warnings`, `item.warnings` и `Track.warnings`.
- [x] 2.3 Обновить `hub/API.md` и `README.md`: для явного выбора (прямая ссылка/ручной выбор) несовпадение длительности — предупреждение, не ошибка; для автоподбора — по-прежнему ошибка; порог `matching.duration_tolerance_s` не меняется.

## 3. Тесты

- [x] 3.1 В `hub/tests/test_probe.py` покрыть: строгий `postcheck` при mismatch (`ok=False`), `allow_duration_mismatch=True` (`ok=True`, `reason=None`, предупреждение про длительность/«сохранён по вашему выбору» и предупреждение о тишине), битый файл при `allow=True` всё равно `ok=False`.
- [x] 3.2 В `hub/tests/test_flow.py` добавить интеграционные тесты с fake `ytdlp` (файл 4 с, ожидаемая длительность каталога 20 с): прямой URL → `done`/`uid`/предупреждение в `warnings`; автоподбор с тем же несовпадением → `needs_review` с ошибкой про длительность; ручной `retry` с `candidate_index: 0` → `done` + предупреждение.
- [x] 3.3 Проверить, что существующие тесты postcheck/flow/listen не сломаны.

## 4. Гейты и финал

- [x] 4.1 `cd hub && uv run pyright` (0 ошибок), `uv run ruff check`, `uv run ruff format --check`.
- [x] 4.2 `cd web && npm run typecheck && npm run build && npm run test` (web-код не менялся).
- [x] 4.3 `cd hub && TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_dur uv run pytest -q -n 4` и `openspec validate manual-duration-warning --strict`; зафиксировать baseline/skip без ffmpeg и отдельно отметить ffmpeg-зависимые тесты для проверки координатором.
- [x] 4.4 Финальная валидация советниками `council-validate` по change и меморандум — выполняет координатор (не воркер).

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокера).

**Круг 1 (1 советник, read-only):** FIX-FIRST, 1 блокер — `try_candidates` сохраняет `chosen_candidate_json` для каждого автоматического кандидата, а `handle_download_item` считал любой непустой `chosen` явным выбором пользователя и включал `allow_duration_mismatch=True`. При повторном запуске job (retry очереди / восстановление после падения воркера) автоматический подбор обходил строгую проверку длительности. Остальное (postcheck с `allow_duration_mismatch=False` по умолчанию, предупреждение + проверка тишины, отклонение битых/пустых файлов, проброс warning в `item.warnings`/`Track`, документация, тесты direct URL и candidate_index) подтверждено.

**Исправление:** коммит `9389d8f`: явный пользовательский выбор отмечается флагом `manual_choice` в `query_json` (`retry` с `candidate_index`/`url` → `True`, `retry {}` → сброс, `create_items` с переданным `candidate`/токеном → `True`); `manual_choice` добавлен в `USER_FLAGS`; `handle_download_item` передаёт `allow_duration_mismatch = manual_choice and chosen is not None`, поэтому автоматически сохранённый `chosen` при resume/повторе job остаётся строгим. Обновлены design и delta-спека (сценарий про автоматический resume), добавлен регрессионный интеграционный тест `test_automatic_resume_with_saved_candidate_stays_strict`.

**Re-check (независимый советник):** PASS — блокер закрыт; обхода через другие пути установки `chosen` (candidate/token в create_batch, assistant, listen) нет; флаг не теряется при merge `query_json`.

**Решения владельца:** несовпадение длительности при явном выборе пользователя (прямая ссылка, `candidate_index`, выбранный кандидат из поиска) — не ошибка, а предупреждение «Длительность … не совпадает … — файл сохранён по вашему выбору»; файл импортируется, warning сохраняется в `item.warnings` и `Track.warnings`. Автоматический подбор и его resume/повтор остаются строгими (tolerance ±3 с). Битый/пустой файл отклоняется всегда; проверка тишины продолжает добавлять предупреждения. API/схемы/БД не менялись, миграции нет.

**Доказательства:** `pyright` 0; `ruff check`/`format --check` чисто; `pytest -q -n 4` без ffmpeg — **1545 passed / 109 skipped**; с ffmpeg (временно установлен и удалён после проверки) 3 интеграционных flow-теста прошли: direct URL mismatch → `done` + warning, автоматический mismatch → `needs_review` + ручной `candidate_index` → `done` + warning, автоматический resume с сохранённым `chosen` → снова `needs_review`; web `typecheck`/`build`/`test` — **60 passed**; `openspec validate manual-duration-warning --strict` valid. Task ids: worker pass 1 `task_78727a200531`, council `task_4349bebee47d`, fix `task_342fee5932ba`, re-check `task_4cdc9ed1eefd`.

**Уверенность:** высокая.
