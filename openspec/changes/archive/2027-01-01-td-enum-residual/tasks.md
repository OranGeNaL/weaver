## 1. Инвентаризация

- [x] 1.1 Найти все записи `favorite_subjects.target_type` в `hub/app` и `hub/tests` (`grep -rn "target_type"`) и подтвердить, что значения берутся только из `TargetType`/`FavoriteTarget`. Проверка: список мест и вывод в отчёте.
- [x] 1.2 Зафиксировать текущий head (`uv run alembic heads` → `j0f7e3c5d9a4`) и набор `ck_*` в `models.metadata` (9 ограничений: 8 из миграции `j0f7e3c5d9a4` + `ck_artists_name_norm_not_empty` из миграции `d4e8b1c7a2f5`, `models.py:206`). Проверка: вывод команды.

## 2. Схема и модели

- [x] 2.1 `hub/app/models.py`: `CheckConstraint("target_type IN ('track', 'album', 'artist')", name="ck_favorite_subjects_target_type")` в `FavoriteSubject.__table_args__` рядом с `UniqueConstraint`. Проверка: `uv run pyright`.
- [x] 2.2 Alembic-миграция `favorite subjects target type check`: `down_revision = "j0f7e3c5d9a4"`, `create_check_constraint` в `upgrade`, `drop_constraint` в `downgrade` (только это ограничение). Проверка: `uv run alembic upgrade head`, `uv run alembic downgrade -1`, снова `upgrade head` на чистой БД.
- [x] 2.3 Проверить, что downgrade оставляет 9 прежних ограничений (8 из `j0f7e3c5d9a4` + `ck_artists_name_norm_not_empty` из `d4e8b1c7a2f5`) и удаляет только новое: после `upgrade head` их 10, после `downgrade -1` — снова 9. Проверка: `SELECT conname FROM pg_constraint WHERE conname LIKE 'ck_%'` до/после `downgrade -1`.

## 3. Тесты

- [x] 3.1 Добавить кейс `favorite_subjects.target_type` ← `TargetType` в параметризацию `hub/tests/test_enum_constraints.py` (каждое значение принимается на INSERT и UPDATE, чужое — `IntegrityError`, строка не сохраняется). Проверка: `uv run pytest -q tests/test_enum_constraints.py`.
- [x] 3.2 Тест паритета моделей и миграций: `{имя: выражение}` `CheckConstraint` из `models.metadata` совпадает с `pg_get_constraintdef` в БД; имена — строго, выражения — после нормализации; при расхождении сообщение называет таблицу и имя. Проверка: тест зелёный на текущей схеме.
- [x] 3.3 Проверить, что тест паритета ловит регресс: временно удалить `create_check_constraint` из миграции (в рабочей копии) и увидеть падение; откатить. Проверка: падение подтверждено в отчёте.
- [x] 3.4 Валидные пути записи не изменились: существующие тесты `favorites` (♥) и `insights`/библиотеки, пишущие `favorite_subjects`, зелёные. Проверка: `uv run pytest -q tests/test_favorites.py tests/test_insights.py`.

## 4. Проверка

- [x] 4.1 `TEST_DATABASE_URL=... uv run pytest -q -n 4` на тестовом Postgres: зелёный; число `passed`/`skipped` совпадает с baseline + новые кейсы. Проверка: вывод команды.
- [x] 4.2 `cd hub && uv run pyright` → 0 ошибок; `uv run ruff check` и `uv run ruff format --check` → без ошибок. Проверка: вывод команд.
- [x] 4.3 Прогнать `council-validate` по change'у и приложить меморандум с вердиктом; блокеры исправить до отметки задач выполненными.

## Меморандум council-validate

**Вопрос и scope:** корректен ли `td-enum-residual` (CHECK `ck_favorite_subjects_target_type`, паритет `models.metadata` ↔ `pg_constraint`, delta-спека `persistence`) до архивации.

**Вердикт: PASS** (после мелких правок документации).

**Круг 1 (2 советника, read-only):** оба — PASS без блокеров. Подтверждено: `FavoriteSubject.__table_args__` и миграция `k1a8f4e6c0b5` симметричны (`down_revision = j0f7e3c5d9a4`, create/drop только нового ограничения); до миграции `ck_*` девять (8 из `j0f7e3c5d9a4` + `ck_artists_name_norm_not_empty`), после — 10, `downgrade -1` возвращает 9; тест паритета сравнивает имена строго (set equality в обе стороны) и выражения после нормализации, ловит подмену набора `IN(a,b)` vs `IN(a,b,c)`; кейс `target_type` проверяет INSERT/UPDATE/`IntegrityError`/отсутствие строки; новых путей записи `target_type` вне `TargetType` нет.

**Замечания (P2, исправлены в `42f2c09`):** в tasks.md 1.2/2.3 был неверный счёт «8 прежних» → исправлено на 9/10; design.md уточнён: `FavoriteTarget` в `api/schemas.py:347` объявляет параллельный Literal, а не `TargetType`; синхронизированы ссылки на строки.

**Отклонено/понижено:** «нормализация скрывает разницу наборов» — опровергнуто (значения сравниваются отсортированными списками); «тест медленный/гоняет миграции» — одна выборка на сессионном шаблоне; «`_normalize_check_expression` делает `.lower()` по литералам» — остаётся P2-риском для регистрозависимых наборов, текущие наборы lowercase; «запрос `pg_constraint` без фильтра по schema» — P2 (тестовая БД публичная).

**Решения владельца:** принять P2 без изменений кода; при расширении enum-наборов учесть нормализацию регистра.

**Доказательства:** `pyright` → 0; `ruff` чисто; `alembic upgrade head`/`downgrade -1`/`upgrade head` (10 → 9 → 10 `ck_*`); полный `pytest -q -n 4` → 1206 passed, 74 skipped (на master); `openspec validate --strict` → valid. Task ids: pass 1 — `task_af330bf6f33f`, `task_e182cdce40e7`; docs fix — `task_35b555845b7b` (`42f2c09`).

**Уверенность:** высокая. Изменило бы решение: обнаруженный путь записи вне `TargetType` или расхождение delta-спеки с main после синка.

**Ростер:** oracle + reviewer (pass 1); фолбэков не было.
