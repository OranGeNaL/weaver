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
- [ ] 4.4 Финальная валидация советниками `council-validate` по change и меморандум — выполняет координатор (не воркер).
