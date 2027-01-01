## Context

См. `proposal.md` — «Why». Текущее устройство конфигурации и раздачи:

- `hub/app/config.py`: `Settings` (Pydantic BaseSettings) читает `.env` — секреты, пути, URL, ключи, `google_*`, `smtp_*`, `llm_*`, `s3_*`, `slskd_*`, `storage_backend`, `database_url`, `embedder_url`, `timezone` и т. д. `AppConfig` — содержимое `config.yaml` (группы `sources`, `hitmoz`, `hitmos_fm`, `soulseek`, `ytdlp`, `matching`, `postcheck`, `catalog`, `jobs`, `uploads`, `library`, `mixes`, `analytics`, `oidc`). `get_settings()` кэширует `Settings` и загружает `config.yaml` один раз при старте (`load_app_config`). Большинство обработчиков читают `get_settings().cfg.*` в момент вызова, но часть объектов фиксирует копию конфигурации при старте: `Services.start()` создаёт провайдеров и каталоги с `cfg.*`-снимками, `WorkerPool` получает число воркеров, `scheduler_loop` вычисляет `backup_hour` один раз. Исключение — `matching`: `SoulseekProvider` читает `get_settings().cfg.matching` в момент подбора кандидатов (`_candidates`), поэтому runtime-изменения `matching.*` применяются без рестарта.
- В Compose `config.yaml` смонтирован read-only: `./config.yaml:/config/config.yaml:ro`. Секреты в `.env`; `config.yaml` и `.env` не должны редактироваться API.
- Админские endpoint'ы `/api/admin/*` и `/api/admin/insights/*` используют `Depends(admin_user)` (`hub/app/auth.py`): cookie `hm_session` (JWT) → пользователь из БД → `is_admin` из БД; при не-админе `403` с русским `detail`, без cookie/сессии `401`. `current_user` также блокирует всё, кроме смены пароля, при `must_change_password`.
- Статика PWA собирается `web/` в `hub/app/static` и раздаётся FastAPI: `/assets` mount и catch-all `GET /{path:path}`, который отдаёт `index.html` PWA (кроме `/api/*` → JSON `404`). `hub/Dockerfile` собирает PWA в стадии `web` и копирует статику в образ.
- Домены OpenSpec закреплены в `openspec/config.yaml`; новая capability `admin` вводится этим change'ем (в задаче реализации — добавить `admin` в перечень доменов `openspec/config.yaml`).

## Goals / Non-Goals

**Goals:**

- Отдельное админ-приложение `admin/` (React 19 + TypeScript + Vite + Tailwind, русский UI), собираемое в образ Hub и раздаваемое по `/admin/` на том же origin и порту `8080`.
- Безопасный API управления несекретными настройками `AppConfig` с существующей административной авторизацией.
- Postgres как источник истины для overrides; приоритет БД > `config.yaml` > значения по умолчанию; `config.yaml` и `.env` не изменяются.
- Явное разделение настроек, применяемых без рестарта, и требующих перезапуска Hub; валидация до применения; аудит, история, оптимистичная конкурентность, атомарность и откат.
- Полная обратная совместимость PWA, Android-контракта, существующих API, SSE и фоновых задач.

**Non-Goals:**

- Не редактировать `.env`, секреты, пути, ключи, OIDC-провайдеров и инфраструктурные параметры (`storage_backend`, `database_url`, `embedder_url`, `log_level`, `timezone` и т. п.).
- Не писать в `config.yaml` и не заменять файл конфигурации.
- Не переносить существующие админские экраны PWA (пользователи, приглашения, аналитика) в `admin/` и не менять их API; панель настроек — дополнение, а не замена.
- Не вводить новую систему аутентификации, роли, CORS, отдельный порт, reverse proxy или микросервис.
- Не менять механизм in-process очереди/EventBus и не проектировать многопроцессный режим Hub.
- Не давать администратору управлять секретами через веб-интерфейс (это остаётся задачей `.env` + рестарт).

## Decisions

### 1. Отдельное приложение `admin/` на том же origin по пути `/admin/`

- `admin/` — самостоятельный Vite/React/TypeScript/Tailwind проект со своим `package.json`, `vite.config.ts`, `tsconfig.json`, `src/`. Сборка `npm run build` кладёт статику в `hub/app/admin_static/` (`base: '/admin/'`). Service worker, manifest и Android-мост не добавляются; приложение не устанавливается как PWA.
- Раздача: в `hub/app/main.py` до PWA catch-all добавляются:
  - `GET /admin` → редирект `308` на `/admin/`;
  - `/admin/assets/*` → статика из `admin_static/assets` (отсутствующий файл → `404`, не HTML);
  - `GET /admin/{path:path}` → файл из `admin_static` или `admin/index.html` для клиентских маршрутов админки.
  - Существующие маршруты `/api/*` (включая JSON `404`), `/app/*`, `/healthz`, `/share-target`, `/assets/*`, `/` и остальные пути PWA не меняются.
- Альтернатива «отдельный порт/процесс» отклонена: в проекте нет reverse proxy, снаружи опубликован только `8080`, доступ через NetBird; второй порт потребовал бы новой публикации/маршрутизации и CORS. Same-origin даёт естественную передачу HttpOnly-cookie `hm_session` и сохраняет единый TLS/доступ.
- В `hub/Dockerfile` добавляется стадия сборки `admin` (node) и `COPY --from=admin /src/admin/dist /app/app/admin_static`. В `.gitignore` добавляется `hub/app/admin_static/`; при отсутствии статики (dev/test) маршруты `/admin*` отдают `404` с русским `detail`, как сейчас PWA при отсутствии сборки.
- Dev-режим: `admin/vite.config.ts` проксирует `/api` на `http://localhost:8080`; отдельный `dev:mock` не обязателен. Проверки: `cd admin && npm run typecheck && npm run build`.
- Вход в админку: экран входа в `admin/` отправляет `POST /api/auth/login` (существующий endpoint, выставляет cookie), затем `GET /api/auth/me`; если `is_admin` ложно — экран «Только для администратора» и ссылка на PWA. Выход — `POST /api/auth/logout`. Новых auth-endpoint'ов нет.

### 2. API настроек

Все маршруты под `/api/admin/settings`, `dependencies=[Depends(admin_user)]`, `Cache-Control: no-store`, JSON, ошибки `{"detail": "<русское сообщение>"}`; при `must_change_password` действует существующий `403` из `current_user`.

- `GET /api/admin/settings` — возвращает `revision` (глобальная ревизия) и список только разрешённых (allowlist) настроек: `key` (dotted path, например `matching.auto_threshold`), `group`, `title`/краткое описание (для UI), `value` (эффективное), `default_value`, `config_value` (из `config.yaml`/модели без overrides), `source` (`default` | `config` | `override`), `applies` (`runtime` | `restart`), `updated_at`, `updated_by` (username или null). Секреты и запрещённые ключи в ответ не попадают.
- `PUT /api/admin/settings` — тело `{"revision": <int>, "changes": {"<key>": <value | null>, ...}, "comment": "<optional string>"}`. `null` означает «сбросить override» (вернуть значение из `config.yaml`/модели). Тело проверяется: все ключи MUST быть в allowlist, иначе `422` «Настройка недоступна для изменения: <key>». Вся пачка применяется атомарно; при ошибке любого ключа не меняется ничего.
- `GET /api/admin/settings/history?limit=&before=` — страница истории по убыванию `revision` (по умолчанию 50, максимум 200): `revision`, `created_at`, `action` (`set` | `reset` | `rollback`), `changes` (`[{key, old_value, new_value}]`), `actor` `{id, username}` (снимок имени сохраняется), `comment`. Значения — только allowlist-поля.
- `POST /api/admin/settings/rollback` — тело `{"revision": <int>, "to_revision": <int>, "comment": "<optional>"}`. Восстанавливает состояние overrides на момент `to_revision` и записывает это новой ревизией и записью истории `action=rollback`; история не переписывается и не удаляется.
- Семантика ошибок: `401` — нет/просрочена сессия; `403` — не администратор или требуется смена пароля; `404` — неизвестный `to_revision`; `409` — `revision` не совпадает с текущей («Настройки уже изменены другим администратором, обновите страницу»); `422` — неизвестный/запрещённый ключ, неверный тип/диапазон/значение, некорректная пара настроек, некорректный `limit`; `500` — непредвиденная ошибка с русским `detail` (общий обработчик).
- Состоятельные запросы (`PUT`, `POST`) дополнительно требуют `Content-Type: application/json` и проверяют, что при наличии заголовка `Origin` он совпадает с origin Hub (иначе `403`), чтобы исключить cross-site запросы к cookie-аутентифицированному API.

### 3. Allowlist и метаданные применения

Разрешены только несекретные поля `AppConfig`, сгруппированные по существующим моделям. Каждому ключу сопоставлены тип/валидация и признак `applies`:

| Группа | Изменяемые поля | `applies` |
|---|---|---|
| `sources` | `ru`, `default`, `download_fallback`, `reuploads`, `uploaded_before` | `runtime` |
| `matching` | `artist_min_ratio`, `duration_tolerance_s`, `auto_threshold`, `auto_margin`, `confirm_threshold`, `enrich_top_n`, `original_before`, `reject_words` | `runtime` |
| `postcheck` | `silence_warn_s` | `runtime` |
| `uploads` | `max_file_mb`, `extensions` | `runtime` |
| `library` | `trash_days` (`runtime`), `backup_hour` (`restart`) | смешанный по ключам |
| `mixes` | все поля `MixesCfg`, включая `weights`, `taste_model`, `taste_shadow` | `runtime` |
| `analytics` | `exclude_users` | `runtime` |
| `jobs` | `max_attempts` (`runtime`), `workers` (`restart`) | смешанный по ключам |
| `hitmoz`, `hitmos_fm`, `ytdlp`, `soulseek`, `catalog` | пороги, лимиты, домены, TTL, rate, user-agent, `search_prefix`, `prefer_original_codec` и т. п. (без учётных данных; `soulseek` — только пороги, не `slskd_*` из env) | `restart` |

Правила:

- `oidc` (содержит `client_secret`/`client_secret_enc`) и все поля `Settings` (`.env`: секреты, пути, URL, `google_*`, `smtp_*`, `llm_*`, `lastfm_*`, `s3_*`, `slskd_*`, `embedder_*`, `media_blob_token`, `database_url`, `jwt_signing_key`, `hub_secret_key`, `timezone`, `storage_backend`, `log_level` и др.) MUST быть вне allowlist и NEVER возвращаться API. Неизвестные ключи и пути вне allowlist отклоняются `422`.
- `applies = runtime`: значение читается кодом через `get_settings().cfg` во время работы, поэтому применяется сразу после успешного коммита (для фоновых процессов — со следующего цикла/задачи). `applies = restart`: значение сохраняется и попадает в эффективную конфигурацию, но фактически начинает действовать только после перезапуска Hub, потому что объект создан/захватил конфигурацию при старте (`Services.start()` — провайдеры и каталоги, `WorkerPool` — `jobs.workers`, `scheduler_loop` — `library.backup_hour`). UI показывает предупреждение «Применится после перезапуска Hub».
- Консервативное правило: если поле не доказано как читаемое динамически, оно помечается `restart`; при добавлении новых полей `AppConfig` они не попадают в allowlist автоматически.
- Валидация значения: составление кандидата `AppConfig` = значения по умолчанию, поверх `config.yaml`, поверх всех overrides (включая новые) → `AppConfig.model_validate` (Pydantic сам проверяет типы, `ge/le`, `Literal`, даты, словари). Дополнительно: допустимые имена источников в `sources.*` — только известные провайдеры загрузки/поиска (`hitmoz`, `hitmos_fm`, `soundcloud`, `yt_reupload`, `ytdlp`), `soulseek` в списках `sources` запрещён (он подключается через env и только для загрузок в библиотеку); `matching.confirm_threshold <= matching.auto_threshold`, `mixes.min_duration_s <= mixes.max_duration_s`, непустые списки там, где пустой сломал бы выбор; допустимые расширения загрузок — непустой список допустимых строк. Ошибка → `422` с русским `detail`, указывающим ключ и причину.
- Валидация выполняется над полным кандидатом `AppConfig` до транзакции записи; это гарантирует, что сохранённые overrides всегда составляют валидную конфигурацию.

### 4. Хранение, приоритет и применение

- Владелец данных — доменный модуль `hub/app/instance_settings.py` (или `hub/app/settings_store.py`): allowlist/схема, сборка эффективного `AppConfig`, чтение/запись overrides, история, ревизия. API-слой (`hub/app/api/admin_settings.py`, Pydantic-схемы `*In`/`*Out` в `hub/app/api/schemas.py`) только вызывает модуль. Модуль работает с переданной `AsyncSession`, без собственных скрытых синглтонов.
- Таблицы Postgres (Alembic-миграция):
  - `instance_settings_state` — одна строка (`id smallint primary key = 1`, `revision bigint not null default 0`); используется для блокировки и выдачи глобальной ревизии (`SELECT ... FOR UPDATE`).
  - `instance_settings_overrides` — `key text primary key` (dotted path в allowlist), `value jsonb not null`, `revision bigint not null`, `updated_at timestamptz not null`, `updated_by integer references users(id) on delete set null`.
  - `instance_settings_history` — `id bigint generated always as identity primary key`, `revision bigint not null unique`, `action text not null check (action in ('set','reset','rollback'))`, `changes jsonb not null` (массив `{key, old_value, new_value}`), `snapshot jsonb not null` (полная карта overrides после изменения — для точного отката), `actor_id integer references users(id) on delete set null`, `actor_username varchar(128) not null`, `comment varchar(500)`, `created_at timestamptz not null default now()`. Индекс по `revision desc`.
- Приоритет эффективного значения: `overrides` из БД > `config.yaml` > значения по умолчанию Pydantic. `.env` (`Settings`) остаётся отдельным уровнем для своих полей и не перекрывается `AppConfig`; overrides никогда не меняют поля `Settings`.
- Загрузка и применение: после `run_migrations` и до старта `WorkerPool`/`Services` в lifespan читаются overrides и валидируется эффективный `AppConfig`; результат атомарно подменяет `Settings.cfg` (ссылка на неизменяемый Pydantic-объект; читатели видят либо старую, либо новую конфигурацию целиком). После каждого успешного коммита `PUT`/`rollback` в той же функции пересобирается и подменяется `Settings.cfg`. Если пересборка после коммита неожиданно не удалась (это не должно происходить, так как кандидат валидирован до коммита), ошибка логируется, БД остаётся источником истины, следующее чтение/рестарт восстановит конфигурацию. Периодических опросов БД и новых фоновых задач нет.
- Транзакции: чтение — обычная сессия запроса (`get_session`), без блокировок. Запись (`PUT`/`rollback`) — одна транзакция: `SELECT ... FROM instance_settings_state WHERE id=1 FOR UPDATE` → сравнение `revision` с переданной (несовпадение → `409` без изменений) → вычисление нового состояния overrides (`changes` или `snapshot` для rollback) → валидация полного кандидата `AppConfig` (`422` при ошибке, транзакция откатывается) → upsert/delete строк `instance_settings_overrides` с новым `revision`/`updated_at`/`updated_by` → `UPDATE instance_settings_state SET revision=:new` → `INSERT` в `instance_settings_history` → `COMMIT`. Только после успешного коммита обновляется `Settings.cfg`.
- Идемпотентность и retry: `revision` — оптимистичный токен. Повтор запроса с той же `revision` после успешного коммита получает `409` (без повторного применения), клиент перечитывает `GET` и показывает актуальные значения; повтор после сетевой ошибки, когда коммит не состоялся, применяется штатно. Частичное применение невозможно благодаря одной транзакции. `GET` и `history` идемпотентны. Откат идемпотентен по смыслу (повторная попытка с устаревшей `revision` → `409`), каждая успешная операция создаёт новую ревизию и запись аудита.
- Откат: `to_revision` ищется в `instance_settings_history`; берётся его `snapshot`, вычисляется разница с текущими overrides, выполняется та же проверка `revision`/валидация и запись новой ревизии с `action=rollback` и новым `snapshot`. Если `to_revision` выше/равна текущей — `422` или `409` (неизвестная/несохранённая ревизия → `404`/`422`). Удаление истории не предусмотрено; при необходимости очистки — отдельное решение вне этого change.
- Аудит: каждая запись содержит актора (`actor_id` + снимок `actor_username`), время UTC (`timestamptz`), действие, старые/новые значения только allowlist-полей и комментарий. Значения секретов в историю и логи не попадают (их нет в allowlist). Логи пишут ключи/ревизию/актора, но не cookies и не содержимое `.env`.

### 5. Безопасность

- Авторизация — только существующий механизм: локальные учётки + JWT в HttpOnly-cookie `hm_session` + `is_admin` из БД (`Depends(admin_user)`), без новых токенов, заголовков ролей и обхода DI. OIDC RP не меняется.
- Никаких секретов и инфраструктурных полей в allowlist, ответах, истории, логах и UI. Проверка allowlist — по белому списку ключей, а не по исключениям.
- Same-origin раздача исключает CORS; cookie остаётся `SameSite=Lax`, `HttpOnly`; состояние меняется только JSON-запросами, для `PUT`/`POST` проверяется `Origin` при его наличии.
- Ответы настроек и истории — `Cache-Control: no-store`; ошибки — русские `detail`, без стектрейсов и значений секретов.

### 6. Тестирование и проверка

- `hub/tests/test_admin_settings.py` (и расширение тестов маршрутизации/миграций):
  - авторизация: без cookie `401`, не-админ `403`, админ `200`; `must_change_password` → `403`;
  - allowlist: `GET` не содержит запрещённых ключей/значений; `PUT` с `oidc.*`, `database_url`, `smtp_password`, неизвестным ключом → `422`; в ответе/логах нет секретов;
  - валидация: неверный тип/диапазон/enum/дата, пустой/неизвестный источник, нарушение перекрёстных условий → `422`, БД и эффективная конфигурация не изменились;
  - применение: runtime-настройка (например, `matching.auto_threshold` или `analytics.exclude_users`) видна в `get_settings().cfg` сразу после `PUT` и влияет на соответствующий сценарий; `restart`-настройка (`jobs.workers`, `hitmoz.domains`) сохраняется, возвращает `applies: restart`, но не меняет уже созданный объект до перезапуска (проверка через повторную загрузку конфигурации на старте);
  - персистентность: после «рестарта» (повторная загрузка конфигурации из БД) overrides применяются; сброс `null` возвращает значение из `config.yaml`/модели;
  - аудит: `history` содержит актора, время, `old_value`/`new_value`, `action`, комментарий; история не переписывается; `actor_username` сохраняется после удаления пользователя;
  - конкурентность: два параллельных `PUT` с одной `revision` — один успешен, второй `409`; повтор после успеха — `409`; пачка с одним невалидным ключом не меняет ни одного override;
  - откат: `rollback` к предыдущей ревизии восстанавливает значения и создаёт новую ревизию/запись; неизвестный `to_revision` → `404`; устаревшая `revision` → `409`;
  - миграция: `alembic upgrade head` на тестовой БД и откат `downgrade -1` с повторным `upgrade head`; существующие тесты схемы/контрактов проходят;
  - маршрутизация: `/admin` → `308` на `/admin/`; `/admin/` и `/admin/settings` отдают `index.html` админки; `/admin/assets/...` отдаёт файл, отсутствующий — `404`; `/` и клиентские пути PWA по-прежнему отдают PWA; `/api/...` неизвестный — JSON `404`; `/app/*`, `/healthz`, `/share-target` не затронуты; при отсутствии сборки админки `/admin*` → `404`.
- `admin`: `npm run typecheck`, `npm run build`; при наличии тестов UI — `npm test`. В `web/` — регрессия `npm run typecheck` и `npm run build` (PWA не меняется).
- Python: `ruff check`, `ruff format --check`, `pytest` (маркеры по умолчанию, без сети). S3-smoke не требуется: блобы и `storage` не меняются.
- Завершение реализации — запуск `council-validate` и приложение меморандума с вердиктом; без PASS или исправленных блокеров задачи не отмечаются выполненными.

## Risks / Trade-offs

- **Администратор ошибётся в настройке и сломает поведение** → валидация полным `AppConfig`, allowlist без критических/секретных полей, аудит с историей и откат в один запрос; UI показывает значение по умолчанию, источник и предупреждение о рестарте.
- **Часть настроек читается из снимка при старте, и изменение «не работает»** → явный `applies: restart` в API/UI и консервативная маркировка; тест на перезагрузку конфигурации после рестарта.
- **Расхождение кэша `get_settings().cfg` и БД при сбое после коммита** → кандидат валидируется до коммита, подмена ссылки атомарна; при непредвиденной ошибке БД остаётся источником истины, перезагрузка/рестарт восстанавливает состояние; логируем ошибку.
- **Одновременные изменения двух администраторов** → строка `instance_settings_state` с `FOR UPDATE` + сравнение `revision`; второй получает `409` и перечитывает состояние, потери обновлений нет.
- **Новый маршрут `/admin/*` перехватит PWA/API** → явный порядок регистрации до PWA catch-all, отдельные префиксы `/admin/assets` и `/api/*`, тесты маршрутизации; `/admin` редиректит на `/admin/`, чтобы относительные пути ассетов работали.
- **Рост образа Hub** → `admin/` — небольшая отдельная сборка; статика копируется в образ, Node остаётся только в стадии сборки.
- **Секрет попадёт в allowlist при расширении `AppConfig`** → allowlist явный и по ключам; новые поля не попадают автоматически; тест проверяет отсутствие запрещённых ключей и секретов в ответах/истории.
- **История растёт без ограничения** → записи маленькие (только allowlist-значения), индексация по ревизии, пагинация; политика очистки — отдельное решение, не блокирует change.
- **Совместимость развёртывания** → `config.yaml` остаётся read-only и базой; при пустых таблицах поведение идентично текущему; откат — downgrade миграции и удаление маршрутов/сборки админки.

## Migration Plan

1. Alembic-миграция (одна ревизия, осмысленное сообщение, например `instance settings overrides and audit`): создать `instance_settings_state`, `instance_settings_overrides`, `instance_settings_history`, индексы и FK; вставить строку `instance_settings_state(id=1, revision=0)`; `downgrade` удаляет таблицы в обратном порядке. Проверить `alembic upgrade head`, `alembic downgrade -1`, повторный `upgrade head`.
2. Код: доменный модуль сборки/валидации/хранения настроек; загрузка overrides в lifespan после `run_migrations` и до `svc.start()`/`WorkerPool`; API `/api/admin/settings*` и `Depends(admin_user)`; раздача `admin/` в `main.py` до PWA catch-all; сборка `admin/` в `hub/Dockerfile`; `.gitignore` для `hub/app/admin_static/`; новые Pydantic-схемы `*In`/`*Out`; запись `admin` в перечень доменов `openspec/config.yaml`.
3. Данные: перенос данных не требуется — таблицы новые и пустые; существующие `config.yaml` и `.env` остаются источником значений по умолчанию. При первом запуске поведение не меняется.
4. Развёртывание: пересобрать образ Hub (`docker compose up --build -d hub`) и перезапустить контейнер; существующие клиенты продолжают работать. После появления overrides в БД они имеют приоритет над `config.yaml`; администратор может сбросить override через панель.
5. Откат: вернуть предыдущий образ/код и выполнить `alembic downgrade -1` (таблицы overrides/истории удаляются, `config.yaml` не менялся); маршруты `/admin*` исчезают, PWA/API/Android не затронуты. Резервные копии Postgres (`pg_dump`) автоматически включают новые таблицы.

## Open Questions

Нет: неопределённости, способные изменить спецификации, подход или разбиение задач, отсутствуют.
