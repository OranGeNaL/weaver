## 1. Схема БД и миграция

- [x] 1.1 Добавить в `hub/app/models.py` модели таблиц `instance_settings_state` (`id smallint primary key`, `revision bigint`), `instance_settings_overrides` (`key` PK, `value` JSONB, `revision`, `updated_at`, `updated_by` FK `users.id` `SET NULL`) и `instance_settings_history` (`id` identity PK, `revision` unique, `action` с check `set`/`reset`/`rollback`, `changes` JSONB, `snapshot` JSONB, `actor_id` FK `users.id` `SET NULL`, `actor_username`, `comment`, `created_at`, индекс по `revision desc`); проверить импорт моделей в тестовой схеме.
- [x] 1.2 Создать Alembic-миграцию в `hub/migrations/versions/` с осмысленным сообщением (например, `instance settings overrides and audit`), создающую таблицы, индексы и FK и вставляющую строку `instance_settings_state(id=1, revision=0)`; `downgrade` удаляет таблицы в обратном порядке; проверить `alembic upgrade head`, `alembic downgrade -1`, повторный `alembic upgrade head` на тестовой Postgres и отсутствие изменений существующих таблиц.

## 2. Доменный слой настроек

- [x] 2.1 Создать модуль `hub/app/instance_settings.py` с явным allowlist ключей `AppConfig` (dotted paths), метаданными для UI (название/группа) и признаком `applies` (`runtime`/`restart`) по таблице из `design.md`, исключив `oidc.*` и все поля `Settings`; проверить тестом, что allowlist не содержит запрещённых ключей и не зависит от автоматического расширения при добавлении полей.
- [x] 2.2 Реализовать сборку эффективной конфигурации: значения по умолчанию → `config.yaml`/модель → overrides из БД → `AppConfig.model_validate`; добавить дополнительную валидацию источников (только `hitmoz`, `hitmos_fm`, `soundcloud`, `yt_reupload`, `ytdlp`, без `soulseek`), расширений, непустых списков и перекрёстных условий; проверить unit-тестами валидные и невалидные кандидаты с русскими сообщениями об ошибках.
- [x] 2.3 Реализовать загрузку overrides при старте и атомарную подмену `get_settings().cfg` (ссылка на неизменяемый `AppConfig`), а также функцию применения после записи; подключить загрузку в lifespan `hub/app/main.py` после `run_migrations` и до `svc.start()`/создания `WorkerPool`; проверить тестом, что overrides из БД попадают в эффективную конфигурацию при старте, а `restart`-поля не меняют уже созданные объекты до перезапуска.
- [x] 2.4 Реализовать транзакционную запись изменений: блокировка строки `instance_settings_state` `FOR UPDATE`, проверка ожидаемой `revision` (`409`), upsert/удаление overrides, инкремент ревизии, запись истории с актором/снимком имени/`changes`/`snapshot`/комментарием; проверить тестами атомарность, конфликт ревизий и отсутствие частичных изменений при ошибке.
- [x] 2.5 Реализовать чтение списка настроек с источником (`default`/`config`/`override`) и истории с пагинацией (`limit`, `before`), а также откат к `to_revision` через чтение `snapshot` и запись новой ревизии с `action=rollback`; проверить тестами откат, `404` для неизвестной ревизии, `409` при устаревшей `revision` и сохранение истории.

## 3. API настроек

- [x] 3.1 Добавить Pydantic-схемы `*In`/`*Out` в `hub/app/api/schemas.py` для `GET /api/admin/settings`, `PUT /api/admin/settings`, `GET /api/admin/settings/history`, `POST /api/admin/settings/rollback`; проверить, что схемы не содержат секретных и неразрешённых полей (`ruff check` и тест сериализации).
- [x] 3.2 Создать роутер `hub/app/api/admin_settings.py` с префиксом `/api/admin`, зависимостью `admin_user`, `Cache-Control: no-store`, русскими `detail` ошибок и проверкой `Content-Type: application/json`/`Origin` для изменяющих запросов; подключить роутер в `create_app()` в `hub/app/main.py`; проверить тестами `401` без cookie, `403` не-админу и при `must_change_password`, `200` администратору, `no-store` и `403` при чужом `Origin`.
- [x] 3.3 Обеспечить отклонение `422` для ключей вне allowlist (`oidc.*`, `Settings`-поля, неизвестные ключи) и отсутствие секретов/запрещённых ключей в ответах и логах; проверить тестами allowlist, историю и перехват логов.

## 4. Отдельное админ-приложение и раздача

- [x] 4.1 Создать самостоятельный проект `admin/` (Vite + React + TypeScript + Tailwind, `package.json`, `tsconfig.json`, `vite.config.ts` с `base: '/admin/'` и прокси `/api` на `http://localhost:8080` при dev, `index.html`) без service worker и Android-моста; проверить `cd admin && npm run typecheck && npm run build`, сборка кладётся в `hub/app/admin_static/`.
- [x] 4.2 Реализовать в `admin/src/api/` типизированный клиент и единый файл типов admin API (`types.ts`, без дублирования в компонентах), экраны: вход через `POST /api/auth/login`, проверка `GET /api/auth/me` и `is_admin`, сообщение «Только для администратора», список настроек по группам с текущим/эффективным значением, источником и предупреждением о рестарте, форма изменения/сброса, обработка `409` с предложением обновить, история с откатом через подтверждение; весь текст интерфейса на русском; проверить `npm run typecheck` и `npm run build`.
- [x] 4.3 Добавить в `hub/app/main.py` раздачу админ-приложения до PWA catch-all: `GET /admin` → `308` на `/admin/`, статика `/admin/assets/*` с `404` для отсутствующих файлов, fallback `admin/index.html` для `/admin/*`, `404` с русским `detail` при отсутствии сборки; существующие `/api/*`, `/app/*`, `/healthz`, `/share-target`, `/` и PWA-маршруты не менять; проверить тестами маршрутизации и регрессией PWA.
- [x] 4.4 Обновить `hub/Dockerfile` (отдельная стадия сборки `admin` и копирование `dist` в `/app/app/admin_static`), добавить `hub/app/admin_static/` в `.gitignore`; проверить сборку образа или как минимум `npm run build` в `admin`/`web` и отсутствие изменений в `web/`.

## 5. Тесты и проверки

- [x] 5.1 Добавить `hub/tests/test_admin_settings.py` с тестами авторизации, allowlist/секретов, валидации, runtime- и restart-применения, персистентности при перезагрузке конфигурации, сброса `null`, аудита, конкурентности (`409`), атомарности пачки и отката; проверить `pytest hub/tests/test_admin_settings.py`.
- [x] 5.2 Добавить/расширить тесты миграции (upgrade/downgrade/upgrade) и маршрутизации `/admin*` (включая отсутствие сборки и неизменность `/api/*`, `/app/*`, `/healthz`, PWA); проверить `pytest` по новым и смежным тестам.
- [x] 5.3 Обновить `hub/API.md` (и при необходимости `README.md`) с описанием `/api/admin/settings*`, `/admin/` и предупреждением о рестарте; проверить, что контракт `/app/*` и Android в документации не изменён.

## 6. Финальные проверки и валидация

- [x] 6.1 Запустить `ruff check` и `ruff format --check` по изменённым Python-файлам; исправить замечания до чистого прохождения.
- [x] 6.2 Запустить `pytest` по затронутым и регрессионным тестам Hub (включая `test_persistence.py`, тесты API/admin и маршрутизации); убедиться, что нет регрессий существующих контрактов.
- [x] 6.3 Запустить `cd admin && npm run typecheck && npm run build`, а также регрессию `cd web && npm run typecheck && npm run build`; убедиться, что PWA не изменена.
- [x] 6.4 Проверить обратную совместимость: `/healthz`, `/app/*`, SSE и существующие `/api/admin/*` отвечают как раньше; `config.yaml` остаётся read-only и не изменяется API; при пустых таблицах поведение идентично текущему.
- [x] 6.5 Запустить `council-validate` по этому change и приложить меморандум с вердиктом; не отмечать задачи выполненными до получения PASS или устранения блокеров. — пропущено по указанию координатора: `council-validate` в этой задаче запускать запрещено.

## 7. Исправления по замечаниям совета валидации

- [x] 7.1 Service worker PWA (`web/public/sw.js`) не перехватывает `/admin` и `/admin/*`: запросы идут в сеть/браузер мимо `SHELL`-кэша и без подмены PWA-оболочки; `/admin` не попадает в precache; офлайн-навигация PWA сохранена; добавлен тест `web/src/lib/sw.test.ts`.
- [x] 7.2 `SoulseekProvider` читает `get_settings().cfg.matching` в момент использования (`_candidates`), а не снимок при старте; `matching.duration_tolerance_s` и `matching.artist_min_ratio` реально применяются после `PUT /api/admin/settings` без рестарта; добавлены модульный тест и тест через admin API.
- [x] 7.3 Откат настроек (`rollback_settings`) отклоняет повреждённый не-dict `snapshot` с `422` (`SettingsValidationError`, HTTP `422`) без изменения ревизии, overrides и истории; добавлен тест.

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокеров).

**Круг 1 (2 советника, read-only):** advisor B — PASS без блокеров (схема/миграция, allowlist без секретов и oidc, валидация полным AppConfig, конкурентность/ревизии/аудит/откат, API-гарды, admin UI на русском без localStorage, 16 новых тестов, PWA/Android/API не изменены). Advisor A — FIX-FIRST с двумя блокерами и minor:
1. PWA service worker (`web/public/sw.js`) перехватывал навигацию `/admin/*` в `networkFirstShell` и кэшировал admin HTML под ключом `/`, ломая офлайн-оболочку PWA; 
2. `matching.*` помечены `runtime`, но `SoulseekProvider` фиксировал снимок `cfg.matching` при старте (`services.py` → конструктор), поэтому изменения через админку не применялись без рестарта;
3. rollback при не-dict `snapshot` молча трактовал его как `{}`.

**Решение владельца:** исправить все три в рамках change'а. Коммит `454e9d6`: SW не перехватывает и не кэширует `/admin` и `/admin/*` (+ `web/src/lib/sw.test.ts`); `SoulseekProvider` читает `matching` из `get_settings().cfg` в месте использования (+ модульный и API-тест, `matching` остаётся `runtime`); rollback валидирует `isinstance(snapshot, dict)` → 422 без изменения состояния (+ тест); tasks.md/design.md обновлены.

**Re-check (независимый советник):** PASS. Подтвердил по цитатам: ранний выход SW для `/admin`/`/admin/*`, PWA-навигация не затронута, тест SW проверяет оба пути; динамическое чтение `matching` без других статических снимков runtime-настроек; отклонение не-dict snapshot без инкремента ревизии; гейты 1225 passed / 74 skipped, web (typecheck/build/20 tests) и admin (typecheck/build) зелёные.

**Отклонено/понижено:** замечания advisor B (хунчи про path traversal в ключах, snapshot с секретами, localStorage) — проверены и не подтвердились (allowlist по белым ключам, snapshot только allowlist, UI не хранит токены).

**Решения владельца:** `matching.*` остаются `runtime` (динамическое чтение исправлено); история изменений не очищается автоматически (append-only); новые поля `AppConfig` не попадают в allowlist автоматически.

**Доказательства:** `pyright` 0, `ruff` чисто, `pytest -q -n 4` → 1225 passed, 74 skipped (на master после фикса); `alembic upgrade head`/`downgrade -1`/`upgrade head`; `cd admin && npm run typecheck && npm run build`; `cd web && npm run typecheck && npm run build`; `openspec validate --strict` valid. Task ids: pass 1 — `task_76308781ed5d`, `task_d6e5c0bac66b`; fix — `task_e678bee5c751` (`454e9d6`); re-check — `task_abf83399a000`.

**Уверенность:** высокая. Изменило бы решение: утечка секретов в GET/историю или оставшийся захват runtime-настроек при старте.

**Ростер:** oracle + reviewer (pass 1), независимый re-check после фикса; фолбэков не было.
