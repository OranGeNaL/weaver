## 1. OpenSpec

- [x] 1.1 Создать change `fix-download-matching-threshold` (`proposal.md`, `design.md`, `tasks.md`, delta
  `specs/catalog-acquisition/spec.md`, `.openspec.yaml`) с As-Is/новым поведением, формулой score/порогами,
  совместимостью, планом тестов и откатом.
- [x] 1.2 Проверить `openspec validate fix-download-matching-threshold --strict`.

## 2. Backend / matching

- [x] 2.1 Добавить `MatchingCfg.title_min_ratio: float = 0.5` в `hub/app/config.py`.
- [x] 2.2 Добавить `matching.title_min_ratio` в allowlist и валидацию 0..1 в `hub/app/instance_settings.py`,
  обновить `hub/tests/test_admin_settings.py`, `config.example.yaml`.
- [x] 2.3 Исправить `_bonus` в `hub/app/matching/score.py` (несовпадение известных альбомов ограничивает bonus
  значением 0.5 даже при точной длительности) и добавить unit-тесты в `hub/tests/test_score.py`.
- [x] 2.4 Добавить `match_score`/`is_confident_match`/`confident_matches` в `hub/app/matching/select.py`, не
  убирая слабых кандидатов из `rank_candidates`, и тесты в `hub/tests/test_select.py`.

## 3. Загрузки и прослушивание

- [x] 3.1 В `hub/app/jobs/downloads.py` использовать для автоматических попыток только уверенных кандидатов,
  сохранять всех в `candidates_json`, различать ошибки порога/скачивания/ручного retry, не проверять порог для
  явного `chosen`, сохранить fallback reuploads/download-only/guard и аккумуляцию `all_cands`.
- [x] 3.2 В `hub/app/listen.py` фильтровать кандидатов через `confident_matches`/`is_confident_match` в
  `_search`, `_still_fits`, `_repick`, download-only ветках, проверять кэшированный `listened_candidate` и
  `_remembered`.
- [x] 3.3 Обновить `hub/API.md` и `README.md` (порог уверенности, `title_min_ratio`, различие ошибок
  `needs_review`, кэп bonus).

## 4. Тесты и гейты

- [x] 4.1 Добавить unit-тесты score/select/admin settings и интеграционные тесты загрузки/прослушивания
  (`hub/tests/test_flow.py`, `hub/tests/test_listen.py`).
- [x] 4.2 Прогнать `cd hub && uv run pyright` (0), `uv run ruff check`, `uv run ruff format --check`.
- [x] 4.3 Прогнать полный backend pytest с
  `TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_match uv run pytest -q -n 4`.
- [x] 4.4 Прогнать web гейты (`npm run typecheck && npm run build && npm run test`) и
  `openspec validate fix-download-matching-threshold --strict`.

## 5. Координатору

- [x] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокера).

**Круг 1 (2 советника: backend/matching/listen и спека/контракты/UX):**
- Backend: FIX-FIRST, 1 блокер — проверка уверенности кандидатов в `hub/app/jobs/downloads.py` использовала tag-запрос `q`, тогда как поиск/ранжирование шли по provider-запросу `pq`. Для `russian_original` (Deezer-транслит → кириллица) `is_confident_match(q, c)` давала artist 0 и отклоняла уверенного кандидата, принятого `rank_candidates(pq)`, → ложный `needs_review`. Дополнительно: при `guard`/Soulseek без trusted-кандидатов `had_confident` мог дать сообщение о скачивании с пустой причиной. Остальное (формула `_bonus` с кэпом 0.5 при несовпадении известных альбомов, пороги `total >= confirm_threshold` и `title >= title_min_ratio`, `title_min_ratio=0.5` в config/admin settings, сохранение слабых кандидатов в `candidates_json`, ручной retry в обход порога, разделение ошибок, fallback listen/preview, алиасы Bilibili, отсутствие миграции) подтверждено.
- Спека/UX: PASS — delta-спека, design/proposal, `hub/API.md`, `README.md`, `config.example.yaml`, admin-настройки и контракты `DownloadItemOut`/`ListenOut`/SSE согласованы; слабые кандидаты остаются в списке с кнопкой «Скачать этот», `chosen`/`provider` пусты при несовпадении порога; старые клиенты и конфиги без нового поля совместимы (default 0.5).

**Исправление:** коммит `9ace71a`: все проверки `confident_matches`/`is_confident_match` для Soulseek, `heard`, провайдеров и reuploads переведены на `pq` (теги/импорт по-прежнему получают `q`); `had_confident` для Soulseek выставляется только при непустых `tries`; для сообщения о неудачном скачивании добавлен fallback «причина не указана». Добавлены регрессионные интеграционные тесты: `russian_original` (Oxxxymiron/Gde nas net → Оксимирон/Где нас нет) доводит загрузку до `done` с `fetched == 1`; Soulseek guard без trusted-кандидатов даёт корректное сообщение о пороге без пустой причины.

**Re-check (независимый советник):** PASS — блокер закрыт. Остаточные не-блокирующие риски: preview-кэш listen не перепроверяет новый `title_min_ratio` до истечения TTL; старые записи `chosen_candidate_json`/кэша без query/pquery трактуются как ручной/legacy-выбор; известные падения части старых ffmpeg-зависимых тестов на хосте (tagger/flow) не связаны с изменением (в окружении без ffmpeg они пропускаются, как в базовой линии).

**Решения владельца:** автоматическая загрузка/прослушивание требуют `score >= matching.confirm_threshold` и `title_sim >= matching.title_min_ratio` (0.5) при прежних artist/duration/reject_words фильтрах; слабые кандидаты не скачиваются и не выбираются в `chosen`, но остаются для ручного выбора; ручной retry `candidate_index`/`url` и явный `chosen` порог обходят; при несовпадении известных альбомов `bonus` ограничен 0.5; ошибки `needs_review` различают «порог совпадения» и «файл не скачался/не прошёл проверку»; `DownloadItemOut`, `ListenOut`, SSE и схема БД не меняются, миграция не требуется; `matching.title_min_ratio` добавлен в allowlist/валидацию admin settings.

**Доказательства:** `pyright` 0; `ruff check`/`format --check` чисто; целевые тесты `test_score.py`, `test_select.py`, `test_admin_settings.py`, `test_downloads_delete.py`, `test_listen.py`, новые `test_flow.py` — зелёные (новые 6 flow-тестов с ffmpeg: 6 passed); полный pytest в окружении без ffmpeg — **1543 passed / 103 skipped**; с установленным ffmpeg новые/целевые тесты проходят, а старые ffmpeg-зависимые падения (`test_tagger`, `test_probe`, `test_flow` с устаревшими ожиданиями `pl1` и частью xdist-тестов) к change'у не относятся; web `typecheck`/`build`/`test` — **60 passed**; `openspec validate fix-download-matching-threshold --strict` valid. Task ids: pass 1 — `task_dc61ff7592c5`, `task_92d42530e419`; fix — `task_13c74f5a7f4a`; re-check — `task_fc7f37624ba5`. Пример из жалобы: `No buts!` vs `コノハ - konoha` теперь `score≈0.556`, `title_sim=0.30` → отклонён порогом, `candidates` сохранены, ошибка «Нет подходящего файла: ни один кандидат не прошёл порог совпадения».

**Ростер:** 2 советника (pass 1) + 1 re-check; первый состав советников заменён после зависания, логических фолбэков не было.

**Уверенность:** высокая.
