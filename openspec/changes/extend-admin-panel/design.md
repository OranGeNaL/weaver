## Context

См. `proposal.md` — «Why». Опорные точки текущего состояния:

- `admin/` — отдельный Vite/React/TS/Tailwind проект (`base: '/admin/'`), сейчас одна страница `admin/src/App.tsx`: заголовок, комментарий к изменению, группы настроек подряд (`GROUP_TITLES` в `admin/src/format.ts`), `HistoryPanel`; роутера нет. `Hub` раздаёт `admin_static/index.html` для любого `/admin/*` (кроме `/admin/assets/*`), поэтому hash-навигация не требует изменений серверной раздачи.
- API настроек: `hub/app/api/admin_settings.py` (`Depends(admin_user)`, `_no_store`, `_check_origin`, `_guard_state_change` с обязательным `application/json`) поверх `hub/app/instance_settings.py`. Allowlist задан `FieldSpec` (`key`, `group`, `title`, `description`, `applies`); `FIELDS`/`FIELD_BY_KEY` — явный список. История — `instance_settings_history` (append-only, `snapshot`, `changes`, актор), ревизия — `instance_settings_state` (singleton `id=1`), запись — одна транзакция с `SELECT ... FOR UPDATE` и проверкой ожидаемой `revision`.
- Пользователи/инвайты: `hub/app/api/admin.py` (`GET /api/admin/users`, `GET /api/admin/users/{id}`, `GET/POST /api/admin/invites`, `DELETE /api/admin/invites/{id}`), инсайты — `hub/app/api/insights.py` (`/api/admin/users/{id}/listening|taste|map|mixes|waves`, `/api/admin/mixes/{id}`, `/api/admin/waves/{sid}`, `/api/admin/taste/matrix`, `/api/admin/insights/overview`). Все требуют `admin_user`; ответы существующих схем уже покрывают PWA-экраны `web/src/pages/Admin.tsx`, `AdminUser.tsx`, `insights/*`.
- OIDC: `hub/app/oidc.py` читает `get_settings().cfg.oidc.providers` в `_providers()` **при каждом вызове** (не кэширует список); включённые провайдеры с непустыми `issuer`/`client_id` попадают в `/api/auth/options` и вход; `client_secret_enc` расшифровывается `app.security.decrypt` (Fernet, `HUB_SECRET_KEY`), при ошибке расшифровки провайдер пропускается с warning-логом. Встроенный Google (`GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`) добавляется первым и имеет имя `google`. Документы discovery (`_docs`) и JWKS (`_keys`) кэшируются в памяти по `issuer`/`uri`. `Settings.cfg` подменяется атомарно `instance_settings._apply_effective` при старте и после каждого коммита настроек, поэтому OIDC-overlay должен применяться в тех же точках.
- Шифрование: `hub/app/security.py` (`encrypt`/`decrypt`, Fernet из `HUB_SECRET_KEY`, `lru_cache`).
- Alembic head — `m4a7d2e9c1b3`; новая миграция идёт от него. В репозитории нет тестового стенда с реальным IdP: сеть в тестах подменяется `respx`/фейками.

## Goals / Non-Goals

**Goals:**

- Разделы настроек как источник метаданных на сервере (`section`, `sections`) при сохранении `group`; навигация, поиск и URL-hash в `admin/`, мобильная адаптация.
- Полный паритет экранов «Пользователи» с PWA в `admin/` без новых endpoint'ов и без изменений `web/`.
- Отдельный домен управления OIDC-провайдерами: собственные таблицы/API/история, write-only секреты, runtime-применение и приоритет DB > `config.yaml` > default, безопасная деградация при битых данных.
- Обратная совместимость всех существующих контрактов и отсутствие секретов в ответах, истории, логах и снапшотах.

**Non-Goals:**

- Не переносить/не удалять админские экраны PWA (`web/`) и не менять их поведение.
- Не давать редактировать `Settings`/`.env`, менять роль/пароль/удаление пользователей через админку (таких эндпоинтов нет и они не вводятся).
- Не добавлять в админку OIDC Google из env как редактируемого провайдера (он остаётся встроенным и только отображается справочно/не в списке редактируемых либо помечается `readonly`; см. решение C4).
- Не делать сетевой discovery-запрос обязательным при сохранении провайдера и не добавлять rollback для OIDC-провайдеров (только аудит-история).
- Не менять SSE, `/app/*`, `/healthz.capabilities`, схему существующих таблиц.

## Decisions

### A. Навигация и метаданные разделов настроек

**A1. Разделы задаются сервером и аддитивно отдаются API.**

В `instance_settings.FieldSpec` добавляется поле `section`; в `FIELDS` каждому ключу назначается раздел (порядок `FIELDS`/справочника разделов задаёт канонический порядок):

| `section` | Заголовок | Группы (`group`) |
|---|---|---|
| `sources` | Источники | `sources`, `hitmoz`, `hitmos_fm`, `soulseek`, `ytdlp` |
| `catalog` | Каталог | `catalog` |
| `matching` | Поиск и сопоставление | `matching` |
| `downloads` | Загрузки | `uploads`, `postcheck` |
| `library` | Библиотека | `library` |
| `mixes` | Миксы и рекомендации | `mixes` |
| `analytics` | Аналитика | `analytics` |
| `jobs` | Задачи | `jobs` |

`AdminSettingOut` получает `section: str`; `AdminSettingsOut` — `sections: list[{id: str, title: str}]` в порядке отображения. Оба поля аддитивны: старый клиент их игнорирует, `group`, `key`, `value`, `source`, `applies`, `updated_at`, `updated_by`, `revision` не меняются. Названия разделов и привязка ключей живут на сервере (один источник истины для API и UI), клиент не дублирует таблицу соответствий. История/откат в навигации — не серверный раздел настроек, а экран `#/settings/history` (данные из существующего `/api/admin/settings/history`).

**A2. Навигация в `admin/` через hash-роутер.**

Вводится лёгкий hash-роутер без новых зависимостей (обработчик `hashchange` + `window.location.hash`), маршруты:

- `#/settings/<section>` (по умолчанию — первый раздел; `#/settings/history` — история и откат);
- `#/users`, `#/users/<id>?tab=overview|listening|taste|map|mixes|waves`;
- `#/oidc`.

Неизвестный/пустой hash нормализуется на `#/settings/<первый>` (замена, а не новая запись истории браузера); активный раздел сохраняется при перезагрузке, работают back/forward и deep-link. Hash выбран вместо pathname, потому что сервер уже отдаёт `admin/index.html` на любой `/admin/*`, но hash не требует переписывания catch-all и исключает конфликты с `/admin/assets/*`; при этом URL остаётся shareable в рамках `/admin/`.

**A3. Раскладка и поиск.**

- Десктоп (`lg`+): левая колонка — навигация верхнего уровня (`Настройки`, `Пользователи`, `OIDC-провайдеры`), под ней список разделов настроек со счётчиками и ссылкой «История и откат»; правая — содержимое выбранного раздела. Узкие экраны: горизонтальная прокручиваемая лента разделов под заголовком (без дублирования «аккордеоном»), контент в одну колонку; форма комментария остаётся доступной в разделе настроек.
- Поиск — поле в шапке области настроек/в навигации; фильтрация на клиенте по `title`, `description`, `key`, `group`, `section` без учёта регистра; при непустом запросе показываются совпадения из всех разделов сгруппированными по разделам и счётчиком «Найдено N», пустой результат — сообщение; очистка возвращает текущий раздел. Поиск не меняет URL и не влияет на сохранение/ревью.
- Раздел из hash не влияет на загрузку данных: `GET /api/admin/settings` и история загружаются один раз, как сейчас; сохранение настройки, `409`-обработка и перезагрузка после конфликта остаются прежними.

### B. Раздел «Пользователи» в `admin/`

**B1. Только существующие API, без новых endpoint'ов.**

Экраны `admin/` используют уже существующие admin-эндпоинты: `GET /api/admin/users`, `GET /api/admin/users/{id}`, `GET/POST /api/admin/invites`, `DELETE /api/admin/invites/{id}`, `GET /api/admin/users/{id}/listening|taste|taste/tracks|taste/track|taste/map|mixes|waves`, `GET /api/admin/mixes/{id}`, `GET /api/admin/waves/{sid}`. Ответы уже `admin_user`-защищены; новые API не нужны, PWA-контракт не затрагивается. В `admin/src/api/types.ts` добавляются типизированные копии используемых схем (из `hub/app/api/schemas.py`/`web/src/api/types.ts`), в `client.ts` — методы `adminUsers`, `adminUser`, `invites`, `createInvite`, `deleteInvite`, а также методы инсайтов по мере вкладок.

**B2. Экраны.**

- `#/users`: сводные плитки (`ai_cost_30d_usd`, `ai_cost_usd`, `library_tracks`), блок «Приглашения» (активные/прошлые; форма создания: `note`, `days` 1/7/30; показ кода и копирование; отзыв с подтверждением; обработка `409` «Приглашение уже использовано»), список пользователей (статистика, бейджи админ/Google/почта, переход в карточку). Ссылки на инсайты остаются в PWA (внешняя ссылка `/`), в `admin/` доступны вкладки карточки пользователя.
- `#/users/<id>?tab=...`: вкладки «Обзор» (статистика, аккаунт, ИИ по месяцам/последние запросы, последние загрузки), «Прослушивания», «Вкус», «Карта», «Миксы», «Волна». Обзор и таблицы/списки — read-only; карта вкуса рендерится SVG-диаграммой по тем же точкам или показывает `available: false` с русской причиной (`embedder_off`, `pgvector_unavailable` и т. п.); детали микса/волны открываются в отдельной панели/экране по существующим endpoint'ам. Сложные визуализации не обязаны пиксельно совпадать с PWA — важно предоставить те же данные и действия чтения; никаких мутаций данных пользователей нет.
- Все тексты русские; ошибки `401` (сброс на форму входа), `403`, `404` («Нет такого пользователя»), `no-store` обеспечивается сервером. Состояние вкладки — в hash/query, как в PWA (`?tab=`).

### C. OIDC-провайдеры

**C1. Отдельные таблицы и домен, а не переиспользование `instance_settings_overrides`.**

Выбран отдельный набор таблиц (Alembic-ревизия от `m4a7d2e9c1b3`) и модуль `hub/app/oidc_providers.py`:

- `oidc_providers_state` — singleton `id smallint primary key` (`id=1`), `revision bigint not null default 0` (блокировка строки `FOR UPDATE` и оптимистичная ревизия, как у настроек).
- `oidc_providers` — `name text primary key` (slug), `title text not null default ''`, `issuer text not null`, `client_id text not null`, `client_secret_enc text null` (только Fernet-шифртекст), `scopes jsonb not null` (список строк), `enabled boolean not null default true`, `discovery_url text not null default ''`, `revision bigint not null`, `updated_at timestamptz not null`, `updated_by int null references users(id) on delete set null`.
- `oidc_provider_history` — `id bigint generated always as identity primary key`, `revision bigint not null unique`, `provider_name text not null`, `action text not null check (action in ('create','update','delete'))`, `changes jsonb not null` (только несекретные поля; факт работы с секретом — `secret_action: 'set'|'cleared'|'kept'`), `snapshot jsonb not null` (полный снимок провайдера **без секрета**, булево `has_secret`), `actor_id int null references users(id) on delete set null`, `actor_username varchar(128) not null`, `comment varchar(500) null`, `created_at timestamptz not null default now()`; индекс `(revision desc)`.

Причины: (1) существующее требование `admin` прямо запрещает ключи `oidc.*` и секреты в `/api/admin/settings`, истории и логах; смешивание с `instance_settings_overrides`/`snapshot` заставило бы переписать инварианты allowlist и рисковать утечкой шифртекста/секрета в общий `snapshot` и механизм rollback; (2) у провайдеров другая форма данных (набор полей с write-only секретом), отдельная валидация и отдельная история; (3) отдельные таблицы позволяют хранить только шифртекст (`client_secret_enc`), никогда не plaintext, и не класть секрет в JSONB-снапшот. Существующие таблицы и миграция настроек не меняются; `downgrade` удаляет три новые таблицы в обратном порядке.

**C2. Секреты write-only.**

- В БД хранится только `client_secret_enc = security.encrypt(plain)` (Fernet, `HUB_SECRET_KEY`). Plaintext `client_secret` не сохраняется в БД, не попадает в `config.yaml`, историю, снапшоты, ответы API и логи (логируется только имя провайдера, действие и список изменённых несекретных полей; факт секрета — `secret_changed=true`).
- `AdminOidcProviderOut` содержит `name`, `title`, `issuer`, `client_id`, `scopes`, `enabled`, `discovery_url`, `has_secret`, `source` (`override` — есть строка в БД; `config` — только из `config.yaml`), `updated_at`, `updated_by`, а также `valid`/`error` (см. C6). Секрет (ни plaintext, ни шифртекст) не возвращается никогда.
- Семантика записи (`PUT /api/admin/oidc/providers/{name}`, тело `AdminOidcProviderIn`): `client_secret` отсутствует/`null` → **сохранить прежний эффективный секрет**; непустая строка → заменить (шифруется); `clear_secret: true` → очистить (взаимно исключающе с непустым `client_secret`, иначе `422`). Пустая строка `client_secret: ""` трактуется как «не задан» (равна отсутствию) и не очищает секрет — очистка только явным флагом, чтобы случайное пустое поле формы не стирало секрет.
- При первом сохранении override поверх провайдера из `config.yaml` эффективный секрет копируется в строку БД: если в `config.yaml` задан `client_secret_enc`, шифртекст копируется как есть; если задан plaintext `client_secret`, он шифруется и сохраняется только шифртекстом. Так строка БД самодостаточна и «сохранить прежний» работает одинаково для override и для config-провайдера. При `clear_secret`/`has_secret=false` поле в БД остаётся `NULL`.
- `has_secret` вычисляется без расшифровки: `bool(row.client_secret_enc)` для override; для config-провайдера — `bool(cfg.client_secret_enc or cfg.client_secret)`. Если шифртекст не расшифровывается (сменился `HUB_SECRET_KEY`), админка показывает `has_secret: true`, а вход пропускает провайдера с warning-логом, как сейчас; администратор может заменить секрет через форму.

**C3. Приоритет и совместимость с `config.yaml`.**

- Эффективный набор провайдеров = провайдеры `config.yaml` (`AppConfig.oidc.providers`) + строки `oidc_providers` по имени: строка БД **полностью замещает** одноимённую запись из `config.yaml` (включая `enabled`, секрет и `discovery_url`); провайдер только из `config.yaml` остаётся доступен и виден в списке с `source="config"`. Встроенный Google из env остаётся отдельным и не переопределяется: имя `google` зарезервировано (см. C5).
- `DELETE /api/admin/oidc/providers/{name}` удаляет строку-переопределение из БД. Если одноимённый провайдер есть в `config.yaml`, он снова становится эффективным (UI до удаления предупреждает «вернётся провайдер из config.yaml»); если нет — провайдер исчезает. Удаление строки, которой нет в БД, → `404` «Провайдер не настроен через админку». Чтобы отключить провайдера из `config.yaml`, используется `PUT` с `enabled=false` (создаёт override). `config.yaml` и `.env` не изменяются.
- Пустые таблицы БД → эффективная конфигурация совпадает с текущей (`config.yaml`), поведение `/api/auth/options` и входа не меняется.

**C4. Runtime-применение без перезапуска.**

- `oidc._providers()` и так читает `get_settings().cfg.oidc.providers` при каждом вызове, поэтому достаточно поддерживать `settings.cfg` актуальным. Добавляется функция `oidc_providers.merge_into_cfg(session, cfg) -> AppConfig`, которая строит `OidcCfg` из `cfg.oidc.providers` (база `config.yaml`) и строк БД и возвращает `cfg.model_copy(update={"oidc": merged})` (без записи в файл).
- Точки применения: (1) старт Hub — после `instance_settings.refresh_settings_from_db(s)` в lifespan вызывается `oidc_providers.refresh_oidc_providers_from_db(s)`; (2) коммит `instance_settings.update_settings`/`rollback_settings`/`refresh_settings_from_db` — `instance_settings._apply_effective` заменяет `settings.cfg` на `after_cfg`; чтобы не потерять OIDC-overlay, `instance_settings` применяет `merge_into_cfg` перед присвоением `settings.cfg` (импорт `oidc_providers` локальный, чтобы избежать циклической зависимости); (3) коммит OIDC-провайдера — после `commit` вызывается `_apply_effective` с `merge_into_cfg`.
- После мутации провайдера сбрасываются кэши `oidc._docs` и `oidc._keys` (небольшие in-memory словари) или как минимум записи затронутого `issuer`/`discovery_url`, чтобы смена `issuer`/`discovery_url` не использовала устаревший discovery/JWKS. `/api/auth/options` и `oidc_start`/`callback` на следующем запросе видят новую конфигурацию без рестарта; уже начатые pending-сессии завершаются по своим state/nonce и новому discovery.
- Секрет читается при каждом входе через существующий `_secret_of` (расшифровка `client_secret_enc`). `HUB_SECRET_KEY` по-прежнему обязателен при старте.

**C5. API, валидация, ошибки, конкурентность.**

Все admin-endpoint'ы: `Depends(admin_user)` (cookie `hm_session`, `is_admin`, `must_change_password` → `403`), `Cache-Control: no-store`, JSON, ошибки `{"detail": "<русское сообщение>"}`; изменяющие запросы проходят `_check_origin` и требуют `Content-Type: application/json` (как в `admin_settings.py`) — DELETE также принимает JSON-тело с `revision`, чтобы использовать тот же guard.

- `GET /api/admin/oidc/providers` → `OidcProvidersOut {revision, providers: [AdminOidcProviderOut]}` (сортировка по `name`; config-only и override в одном списке).
- `PUT /api/admin/oidc/providers/{name}` — тело `AdminOidcProviderIn {revision: int, title?, issuer, client_id, scopes?, enabled?, discovery_url?, client_secret?, clear_secret?, comment?}`; создаёт override или обновляет существующий (upsert по имени в `path`). Возвращает `OidcProvidersOut` с новой ревизией.
- `DELETE /api/admin/oidc/providers/{name}` — тело `AdminOidcProviderDeleteIn {revision, comment?}`; удаляет override, возвращает `OidcProvidersOut`; `404` если override нет.
- `GET /api/admin/oidc/providers/history?limit=50&before=` → `[AdminOidcProviderHistoryOut]` по убыванию `revision`, `limit` 1…200; поля `revision`, `created_at`, `action`, `provider_name`, `changes`, `secret_action`, `actor`, `comment`; только несекретные данные.
- Валидация (до транзакции, `422` с русским `detail` и указанием поля):
  - имя (`name` в пути): slug `^[a-z0-9][a-z0-9_-]{0,31}$`, приводится к нижнему регистру? — решено: **не** нормализуется, требуется уже нижний регистр; `google` и зарезервированные имена (`_`-префикс?) запрещены (`422`); несовпадение с путём невозможно;
  - `issuer`: обязателен, абсолютный URL со схемой `http` или `https`, без пробелов, длина ≤ 512, `rstrip('/')` при сохранении? — решено: хранить как введено, обрезая хвостовые `/` (как в `oidc.py`); `discovery_url` — пустой или абсолютный `http(s)` URL, ≤ 512;
  - `client_id`: непустая строка ≤ 512; `title` ≤ 128; `scopes` — непустой список непустых строк без пробелов, по умолчанию `["openid", "email", "profile"]`, `openid` MUST присутствовать (иначе `422`); `enabled` bool; `comment` ≤ 500;
  - `client_secret`: ≤ 4096 символов, непустой после trim, если передан; `clear_secret` — bool; оба одновременно запрещены (`422`).
  - Сетевой вызов discovery/issuer при сохранении **не выполняется**: администратор может настроить провайдера до доступности сети/IdP, а сбой discovery и так обрабатывается при входе (`502` с русским `detail`). Опциональная кнопка «Проверить discovery» не вводится в этом change'е.
- Конкурентность и транзакции: каждая мутация в одной транзакции Postgres: `SELECT ... FROM oidc_providers_state WHERE id=1 FOR UPDATE` (строка создаётся миграцией), сверка `expected_revision` (несовпадение → `409` «Настройки OIDC уже изменены другим администратором, обновите страницу»), валидация, upsert/delete строки `oidc_providers` с `revision=new_revision`, запись `oidc_provider_history` с `snapshot` без секрета, инкремент ревизии, `commit`; только после успешного коммита — применение в `settings.cfg` и сброс кэшей. При ошибке валидации/БД не меняется ни провайдер, ни ревизия, ни история; повтор с той же ревизией после успеха → `409`; секрет не логируется даже при исключении (в логах только имя провайдера и действие).
- Идемпотентность: `PUT` с той же ожидаемой ревизией после успеха даёт `409` (не повторное применение); повторная отправка формы после сетевой ошибки требует перечитать `GET` и повторить с новой ревизией (UI обрабатывает `409` обновлением списка, как в настройках).

**C6. Невалидный/повреждённый конфиг.**

- `config.yaml` с невалидным `oidc.providers` по-прежнему валидируется `AppConfig` при старте (существующее поведение); админка не обязана «лечить» невалидный YAML.
- Строка `oidc_providers` может оказаться невалидной после ручной правки БД/отката схемы: при сборке эффективной конфигурации каждая строка валидируется отдельно (`OidcProviderCfg`); невалидная строка **пропускается** для входа/`/api/auth/options` с warning-логом (без секрета) и не роняет остальные провайдеры и `/api/auth/options`; в `GET /api/admin/oidc/providers` такая строка отображается с `valid: false` и русским `error`, чтобы администратор мог исправить или удалить её. Если не расшифровывается секрет — как сейчас: провайдер пропускается на входе (`warning`), в списке `has_secret: true`.
- Если конфигурация `OidcCfg` после merge не собирается (защита от неожиданного), применяется базовый `config.yaml`-набор без падения Hub; ошибка логируется без секретов.

### D. Безопасность, тесты, документация, обратная совместимость

- **Безопасность:** `admin_user` на всех новых endpoint'ах; `no-store` на роутере; Origin/Content-Type guard на PUT/DELETE; секреты не возвращаются в GET/истории/снапшотах и не пишутся в логи; `client_secret_enc` — единственная форма хранения; plaintext из формы не сохраняется; `comment` не содержит секрет по построению (пользовательский ввод, но в логи не пишется).
- **Тесты backend:** расширить `hub/tests/test_admin_settings.py` проверкой `section`/`sections` (аддитивность, отсутствие секретов, все ключи имеют известный section, `group` сохранён); новый `hub/tests/test_admin_oidc_providers.py`: доступ (`401`/`403`/must_change_password/чужой Origin/не-JSON `415`/`no-store`), список без секретов, CRUD, вкл/выкл, slug/поля/URL/дубликат `google`/`openid` → `422`, `client_secret` write-only (нет в GET/истории/логах), сохранение секрета при обновлении без нового, явная очистка, шифрование в БД (`client_secret_enc` не равен plaintext), приоритет override > `config.yaml`, удаление override → возврат к config, пустые таблицы = прежнее поведение, runtime-применение `GET /api/auth/options` и `oidc.provider()` после сохранения без рестарта, сброс кэшей discovery, повреждённая строка БД не ломает options/вход, `409` при устаревшей ревизии, атомарность при ошибке; тест миграции `upgrade head` → `downgrade -1` → `upgrade head`; регрессия `test_admin_routing.py`, тестов admin-users/invites/insights и OIDC-входа.
- **Тесты frontend:** в `admin/` нет тест-раннера (только `typecheck`/`build`); проверка — `cd admin && npm run typecheck && npm run build` и ручной сценарий/скриншот-чек навигации по разделам, поиска, hash deep-link, мобильной раскладки, экранов пользователей и OIDC; регрессия `cd web && npm run typecheck && npm run build` (и `cd web && npm test`), `web/` не изменяется.
- **Документация:** обновить `hub/API.md`: поля `section`/`sections` настроек, новые OIDC-endpoint'ы, семантика write-only секрета/очистки, приоритет и runtime-применение, коды ошибок; при необходимости — `README.md` (раздел OIDC/админка) и `config.example.yaml` (комментарий, что провайдеров можно задавать из админки).
- **Обратная совместимость:** `AdminSettingOut.group` и все существующие поля сохранены; новые поля аддитивны; `/api/admin/settings*` по-прежнему отклоняет `oidc.*` с `422` и не содержит секретов; `/api/admin/users*`, `/api/admin/invites*`, `/api/admin/insights/*` и PWA не изменяются; `/api/auth/options` сохраняет форму ответа; `/admin/*` раздача не меняется (hash-роуты попадают в существующий fallback `index.html`).

## Risks / Trade-offs

- **[Потеря OIDC-overlay при подмене `settings.cfg` из `instance_settings`]** → Явно применять `merge_into_cfg` во всех точках `_apply_effective` и покрыть тестом «изменить настройку инстанса → OIDC-провайдеры из БД всё ещё активны».
- **[Устаревший discovery/JWKS в памяти после смены провайдера]** → Сбрасывать кэши `oidc._docs`/`_keys` после каждого коммита провайдера; тест на смену `discovery_url` без рестарта.
- **[Утечка секрета через логи/историю/снапшот/ошибки]** → History `changes`/`snapshot` строятся из белого списка несекретных полей + `secret_action`; тесты сериализации, истории и `caplog` с проверкой отсутствия plaintext и шифртекста.
- **[Смена `HUB_SECRET_KEY` делает сохранённые секреты нечитаемыми]** → Существующее поведение (пропуск провайдера с warning), `has_secret: true` и возможность заменить секрет в админке; документировано в API.md.
- **[Дублирование UI-кода пользователей/инсайтов между `web/` и `admin/`]** → Осознанный компромисс: отдельные сборки по требованию, общего пакета нет; ограничиваемся данными и базовыми представлениями, не копируя пиксельно сложные визуализации; API-типы не дублируются внутри компонентов.
- **[Большой объём экранов пользователя]** → Вкладки можно реализовывать последовательно, начиная с «Обзор»/«Прослушивания»/«Вкус»/«Миксы»/«Волна»/«Карта»; задачи разбиты по вкладкам, каждая проверяется typecheck/build; при нехватке времени допустимо оставить карту как SVG-точки без интерактивных фильтров, если данные и причины недоступности отображаются.
- **[Миграция затрагивает новую схему, но не существующие таблицы]** → `downgrade` удаляет только новые таблицы; существующие данные и `config.yaml` не меняются.

## Migration Plan

1. Alembic-миграция `oidc providers and audit` от `m4a7d2e9c1b3`: создаёт `oidc_providers_state` (вставка `id=1, revision=0`), `oidc_providers`, `oidc_provider_history` с индексами/constraints; `downgrade` удаляет таблицы в обратном порядке. Проверка: `alembic upgrade head`, `alembic downgrade -1`, повторный `alembic upgrade head` на тестовой Postgres.
2. Деплой: при старте Hub миграция применяется существующим `run_migrations`; пустые таблицы дают прежнее поведение. Откат кода + `alembic downgrade -1` возвращает систему к состоянию до change'а (данные OIDC-overrides теряются, `config.yaml`-провайдеры остаются).
3. Обратная совместимость API: новые поля и endpoint'ы аддитивны; старые клиенты админки продолжают работать без обновления.

## Open Questions

Нет: все решения, влияющие на спецификацию и разбиение задач, приняты выше.
