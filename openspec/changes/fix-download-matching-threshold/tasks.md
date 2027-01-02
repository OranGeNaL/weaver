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

- [ ] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).
