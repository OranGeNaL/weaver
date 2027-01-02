## Context

- `hub/app/library/probe.py::postcheck(path, expected_duration_s, tolerance_s=3, silence_warn_s=0.7)` выполняет `probe` (ffprobe), проверяет длительность и тишину. Сейчас при несовпадении длительности сразу возвращает `PostcheckResult(ok=False, reason=...)`; иначе собирает `warnings` о тишине и возвращает `ok=True`.
- `hub/app/jobs/downloads.py::handle_download_item` загружает элемент, определяет `chosen = item.chosen_candidate_json`; если `chosen` задан, вызывает `try_candidates(..., [Candidate(**chosen)], ...)`, иначе перебирает автоматические этапы (Soulseek, услышанный файл, провайдеры по порядку, reuploads, held). `try_candidates` скачивает кандидатов, зовёт `probe.postcheck`, при успехе — `import_downloaded`, который кладёт `check.warnings` в `ImportSpec.warnings`, а затем в `DownloadItem.warnings` и `Track.warnings`.
- `RetryIn` (`hub/app/api/schemas.py`) содержит `candidate_index` и `url`; `POST /api/downloads/items/{id}/retry` пишет `item.chosen_candidate_json` для `candidate_index`/`url`, а без них очищает его. `create_batch`/`create_items` записывают `chosen_candidate_json` для выбранного клиентом `candidate`/`candidate_token`/`file:`-ref. `retry {}` без выбора даёт `chosen=None` и идёт по автоматическому пути.
- `postcheck` также вызывается в других местах? Нет: в загрузке через `try_candidates` и в тестах; внешних контрактов на него нет, это внутренняя функция домена `library`.
- Схема БД уже содержит `warnings` (JSONB) у `DownloadItem` и `Track`; UI отображает предупреждения; API `DownloadItemOut.warnings` уже существует.

## Goals / Non-Goals

**Goals:**
- Разрешить импорт выбранного пользователем файла при несовпадении длительности, сохранив предупреждение с фактической/ожидаемой длительностью, допуском и пометкой о выборе пользователя.
- Сохранить строгий отказ по длительности для автоматического подбора, а также всегда отклонять битый/пустой файл и ошибки probe.
- Сохранить проверку тишины и её предупреждения при разрешённом несовпадении.
- Не менять API, схемы БД, ranking-порог `matching.duration_tolerance_s`, очередь и клиентов.

**Non-Goals:**
- Не ослаблять ранжирование кандидатов и автоматический выбор.
- Не менять формат текста ошибки/предупреждения для других причин (битый файл, тишина).
- Не добавлять новые поля в API/БД, новые статусы, миграции или настройки.
- Не менять поведение прослушивания (`/api/listen`) и импорта пользовательских upload'ов.

## Decisions

### 1. Флаг `manual_choice` и `chosen` как граница послабления

Послабление привязано не к провайдеру и не к типу ссылки, а к факту явного пользовательского выбора. Сам по себе непустой `item.chosen_candidate_json` не является достаточным признаком: `try_candidates` сохраняет `chosen_candidate_json` последнего автоматического кандидата при каждой попытке (падение, `needs_review`), поэтому после сбоя/перезапуска job или восстановления после падения воркера поле остаётся заполненным без участия пользователя. Поэтому явный выбор дополнительно отмечается флагом `manual_choice` в `query_json`:

- `POST /api/downloads/items/{id}/retry` с `candidate_index` или `url` выставляет `query_json["manual_choice"] = True`; `retry {}` сбрасывает выбор (`chosen_candidate_json = None`) и ставит `manual_choice = False`.
- `create_items` выставляет `query_json["manual_choice"] = True`, если в запросе передан выбранный кандидат (`candidate`/`candidate_token`/`file:`-ref); при автоматическом подборе (`cand is None`) флаг не выставляется.
- `manual_choice` входит в `USER_FLAGS`, чтобы последующие обновления `query_json` из job не теряли флаг.

`handle_download_item` вычисляет `manual_choice = bool(qj.get("manual_choice")) and chosen is not None` и в ветке `if chosen:` передаёт `allow_duration_mismatch=manual_choice` (а не безусловно `True`). Таким образом, сам resume-путь с сохранённым `chosen` может продолжить попытку, но без флага остаётся строгим по длительности. Автоматические вызовы `try_candidates` (Soulseek, `listened_candidate`, провайдеры, reuploads, held) используют дефолт `False`.

Почему не другие признаки:
- «Источник = ytdlp/YouTube» — неверно: автоматический подбор тоже качает с YouTube, и там несовпадение должно отклоняться.
- «Пользователь нажал retry» — неверно: `retry {}` без выбора (`chosen=None`) запускает автоматический подбор и должен оставаться строгим.
- «Непустой `chosen_candidate_json`» — неверно: автоматический путь сохраняет туда последнего кандидата при попытке/падении/`needs_review`, и повторный запуск job (retry очереди, восстановление после падения воркера) видел бы непустой `chosen` и обходил строгий режим.
- «Любой `retry`/`needs_review`» — слишком широко: не даёт отличить повтор автоматического поиска от выбора конкретного файла.

Границы:
- Ветка `if chosen:` в `handle_download_item` вызывает `try_candidates(..., allow_duration_mismatch=manual_choice)`: послабление только при `manual_choice=True`. Повторный запуск/восстановление job с автоматически сохранённым кандидатом (без `manual_choice`) остаётся строгим.
- В `retry` без `candidate_index`/`url` поле `chosen_candidate_json` принудительно очищается (`None`), а `manual_choice` сбрасывается в `False` — строгий режим.
- `postcheck` получает `allow_duration_mismatch: bool = False`; при `True` и несовпадении длительности не делает ранний `return`, а добавляет предупреждение в `warnings` и продолжает проверку тишины. `probe`/`ProbeError` и `duration <= 0` проверяются до этого и всегда возвращают `ok=False`. При `False` поведение и текст `reason` не меняются.

### 2. Формат предупреждения и поток данных

Предупреждение: `f"{mismatch} — файл сохранён по вашему выбору"`, где `mismatch` — существующая строка «Длительность {фактическая} не совпадает с ожидаемой {ожидаемая} (допуск ±{tolerance} с)». Оно добавляется в `check.warnings`; `import_downloaded` уже формирует `ImportSpec.warnings = list(check.warnings or []) + ([warning] if warning else [])`, затем `update_item(item_id, warnings=spec.warnings)` и `Track.warnings` в импорте. Таким образом, предупреждение не теряется при импорте и доступно в API (`DownloadItemOut.warnings`) и UI через существующее отображение. Предупреждения о тишине добавляются после, порядок: сначала длительность, затем тишина.

### 3. Ошибки и API

Внешние API-схемы (`RetryIn`, `DownloadItemOut`, `Candidate`) не меняются. Ошибка `needs_review` для автоматического несовпадения длительности остаётся прежней («Файл не скачался или не прошёл проверку: {provider}: Длительность …»). Для ручного выбора при несовпадении длительности элемент становится `done`, `error=None`, `warnings` содержит предупреждение. Битый/пустой файл для ручного выбора по-прежнему даёт `needs_review` с ошибкой «Не удалось скачать выбранный файл: …» (или «Файл не открывается…»/«Файл пустой…» в `reason`). Ответы API остаются JSON с русскими сообщениями.

### 4. Владелец данных, транзакции, идемпотентность и ретраи

Владелец данных не меняется: `library`/`storage` выполняют импорт, `downloads` — оркестрацию. Изменение не добавляет транзакций и записей в БД: предупреждение проходит существующим путём `ImportSpec.warnings → DownloadItem.warnings/Track.warnings` в той же транзакции импорта/обновления элемента. Идемпотентность:
- Повторный `retry` с тем же выбором заново скачивает кандидата (как и раньше); повторный импорт того же blob'а идемпотентен по существующему `catalog_commit`/`blob_sha256`.
- `retry {}` после ручного выбора очищает `chosen` и переходит в строгий автоматический режим — это сохраняет возможность «перепроверить автоматически».
- При ошибке `fetch`/битом файле staging очищается существующим `safe_unlink_inside`; предупреждение не создаётся, элемент остаётся `needs_review`; повтор с тем же выбором снова попробует файл.
- Частичный сбой `silencedetect` уже логируется и не блокирует импорт; при разрешённом несовпадении длительности предупреждение о длительности сохраняется даже если silence detection упал.

### 5. БД и миграция

Схема Postgres не меняется: `DownloadItem.warnings` и `Track.warnings` существуют. Alembic-миграция не требуется, откат схемы не нужен. API обратно совместим: новые поля не добавляются, меняется только поведение postcheck для явного выбора.

### 6. Тесты и откат

- `hub/tests/test_probe.py`: дефолтный `postcheck` при mismatch остаётся `ok=False`; `allow_duration_mismatch=True` на `gap.flac` с ожидаемой 20 с даёт `ok=True`, `reason=None`, предупреждение про длительность/допуск/«сохранён по вашему выбору» и предупреждение о тишине; битый файл с `allow=True` по-прежнему `ok=False`.
- `hub/tests/test_flow.py`: fake `ytdlp` с файлом 4 с при ожидаемой длительности каталога 20 с: `retry` с YouTube `url` → `done`, `uid` есть, `warnings` содержит предупреждение о длительности и оно есть у `Track`; автоматический подбор с кандидатом `duration_s=None` (проходит ranking) → `needs_review` с ошибкой про длительность; затем `retry` с `candidate_index: 0` → `done` + предупреждение. Отдельный регрессионный тест: после автоматического `needs_review` элемент возвращается в `queued` (сохранённый автоматический `chosen`, `manual_choice` отсутствует) и job `download_item` запускается заново → снова `needs_review` с ошибкой про длительность и `uid is None` (строгий режим не обходится); после ручного `retry {"candidate_index": 0}` `manual_choice` в `query_json` равен `True` и элемент становится `done` с предупреждением, а `retry {}` сбрасывает `manual_choice`.
- Гейты: `cd hub && uv run pyright`, `uv run ruff check`, `uv run ruff format --check`; `cd web && npm run typecheck && npm run build && npm run test`; `cd hub && TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_dur uv run pytest -q -n 4`; `openspec validate manual-duration-warning --strict`. Тесты `test_probe`/`test_flow` с ffmpeg пропускаются без ffmpeg, но проверяются в окружении с ffmpeg.
- Откат: вернуть в ветке `chosen` вызов `try_candidates` без `allow_duration_mismatch=True` (дефолт `False`) и убрать ветку `allow_duration_mismatch` в `postcheck`; данные/схема не затрагиваются, миграций для отката нет.
