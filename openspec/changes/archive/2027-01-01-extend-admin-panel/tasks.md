## 1. Метаданные разделов настроек и API

- [x] 1.1 Расширить `FieldSpec`/`FIELDS` в `hub/app/instance_settings.py` полем `section` и справочником разделов (`sources`, `catalog`, `matching`, `downloads`, `library`, `mixes`, `analytics`, `jobs` с русскими названиями и порядком); назначить раздел каждому ключу allowlist, сохранив `group`, `applies`, валидацию и allowlist без `oidc.*`; проверить тестом, что все `FIELDS` имеют известный раздел, а порядок разделов стабилен.
- [x] 1.2 Аддитивно расширить `SettingView`/`SettingsSnapshot` в `hub/app/instance_settings.py` и схемы `AdminSettingOut`/`AdminSettingsOut` в `hub/app/api/schemas.py` полями `section` и `sections: [{id, title}]`; обновить `_settings_out` в `hub/app/api/admin_settings.py`; проверить `GET /api/admin/settings`, что новые поля присутствуют, `group`/`revision` и остальные поля не изменились, ключи `oidc.*` и секреты отсутствуют.
- [x] 1.3 Проверить обратную совместимость `PUT /api/admin/settings` и `POST /api/admin/settings/rollback` (ответы с новыми полями, отклонение `oidc.*` с `422`, `no-store`, конфликт `409`); запустить `pytest hub/tests/test_admin_settings.py` до зелёного прохождения.

## 2. Навигация и поиск в admin/

- [x] 2.1 Добавить в `admin/src/` лёгкий hash-роутер (`#/settings/<section>`, `#/settings/history`, `#/users`, `#/users/<id>?tab=...`, `#/oidc`) с обработкой `hashchange`, нормализацией неизвестного/пустого hash на первый раздел и поддержкой back/forward; типы маршрутов добавить в `admin/src/api/types.ts`/отдельный модуль типов; проверить `cd admin && npm run typecheck`.
- [x] 2.2 Реализовать навигацию по разделам настроек: боковое меню на десктопе, горизонтальную прокручиваемую ленту разделов на мобильном, счётчики и ссылку «История и откат»; показывать только настройки активного раздела, используя `section`/`sections` из API (без дублирования таблицы на сервере), сохранить форму комментария, сохранение/сброс, обработку `409` и историю/откат; проверить `cd admin && npm run typecheck && npm run build`.
- [x] 2.3 Реализовать поиск/фильтр по настройкам по `title`, `description`, `key`, `group`, `section` без учёта регистра: показ совпадений из всех разделов с группировкой и счётчиком, пустой результат, очистка с возвратом к активному разделу; проверить `cd admin && npm run typecheck && npm run build` и вручную сценарий поиска на dev-сервере (`cd admin && npm run dev`).
- [x] 2.4 Проверить мобильную раскладку (`width <= 390px`): отсутствие горизонтального переполнения страницы, доступность навигации, поиска и форм сохранения; проверить `cd admin && npm run typecheck && npm run build`.

## 3. Раздел «Пользователи» в admin/

- [x] 3.1 Расширить `admin/src/api/types.ts` и `admin/src/api/client.ts` типами и методами существующих admin-эндпоинтов пользователей/инвайтов (`adminUsers`, `adminUser`, `invites`, `createInvite`, `deleteInvite`) без изменения контрактов и без новых серверных endpoint'ов; проверить `cd admin && npm run typecheck`.
- [x] 3.2 Реализовать экран `#/users`: сводные плитки (`ai_cost_30d_usd`, `ai_cost_usd`, `library_tracks`), список пользователей с бейджами и переходом в карточку, блок приглашений (активные/прошлые, создание с `note` и `days`, показ и копирование кода, отзыв с подтверждением и обработкой `409`); проверить `cd admin && npm run typecheck && npm run build`.
- [x] 3.3 Реализовать карточку пользователя `#/users/<id>?tab=...`: вкладки «Обзор» (статистика, аккаунт, ИИ по месяцам/последние запросы, последние загрузки) и read-only «Прослушивания», «Вкус», «Карта», «Миксы», «Волна» на существующих `/api/admin/users/{id}/*`, `/api/admin/mixes/{id}`, `/api/admin/waves/{sid}`; карта вкуса отображает точки или `available: false` с русской причиной; ошибки `404`/`401`/`403` показываются русскими сообщениями; проверить `cd admin && npm run typecheck && npm run build`.
- [x] 3.4 Убедиться, что `web/` (PWA) не изменён и его экраны `/#/admin`, `/#/admin/user/:id` работают как раньше; запустить регрессию `cd web && npm run typecheck && npm run build && npm test`.

## 4. Схема БД и миграция OIDC-провайдеров

- [x] 4.1 Добавить в `hub/app/models.py` модели `OidcProviderState` (`oidc_providers_state`: singleton `id`, `revision`), `OidcProvider` (`oidc_providers`: `name` PK, `title`, `issuer`, `client_id`, `client_secret_enc` nullable, `scopes` JSONB, `enabled`, `discovery_url`, `revision`, `updated_at`, `updated_by` FK `users.id` `SET NULL`) и `OidcProviderHistory` (`oidc_provider_history`: identity `id`, уникальная `revision`, `provider_name`, `action` с check `create`/`update`/`delete`, `changes` JSONB, `snapshot` JSONB без секрета, `actor_id` FK `SET NULL`, `actor_username`, `comment`, `created_at`, индекс по `revision desc`); проверить импорт моделей тестовой схемой.
- [x] 4.2 Создать Alembic-миграцию в `hub/migrations/versions/` от `m4a7d2e9c1b3` с осмысленным сообщением (`oidc providers and audit`), создающую три таблицы, индексы, constraints и строку `oidc_providers_state(id=1, revision=0)`; `downgrade` MUST удалять таблицы в обратном порядке и не трогать существующие таблицы; проверить `alembic upgrade head`, `alembic downgrade -1`, повторный `alembic upgrade head` на тестовой Postgres и отсутствие изменений существующих таблиц.

## 5. Доменный слой OIDC-провайдеров

- [x] 5.1 Создать модуль `hub/app/oidc_providers.py`: модели представлений, белый список несекретных полей, валидация slug (`^[a-z0-9][a-z0-9_-]{0,31}$`, запрет `google` и зарезервированных), `issuer`/`discovery_url` (абсолютный `http(s)` URL, ≤512), `client_id`/`title`, `scopes` (непустой список без пробелов, обязателен `openid`), `client_secret` (≤4096, непустой после trim, взаимоисключение с `clear_secret`), `comment` ≤500; ошибки — русские `SettingsError`-подобные с `422`; проверить unit-тестами валидные и невалидные значения без сетевых вызовов.
- [x] 5.2 Реализовать хранение секрета: шифрование `security.encrypt` в `client_secret_enc`, запрет plaintext в БД/снапшотах, `has_secret` без расшифровки, сохранение прежнего секрета при обновлении без `client_secret`, явную очистку `clear_secret`, копирование эффективного секрета из `config.yaml` (шифртекст как есть либо шифрование plaintext) при первом override; проверить тестами, что в БД нет plaintext, а GET/история/логи не содержат ни plaintext, ни шифртекста (включая `caplog`).
- [x] 5.3 Реализовать список провайдеров (`config.yaml` + строки БД, `source` = `config`/`override`, сортировка по имени), upsert/delete override, `enabled=false` поверх config, удаление override с возвратом к `config.yaml` или исчезновением провайдера, `404` при удалении отсутствующего override; проверить тестами приоритет override > `config.yaml` и поведение пустых таблиц.
- [x] 5.4 Реализовать транзакционные мутации с блокировкой `oidc_providers_state FOR UPDATE`, проверкой ожидаемой `revision` (`409`), инкрементом ревизии, записью append-only истории (снапшот без секрета, `secret_action` `set`/`cleared`/`kept`), пагинацией истории `limit`/`before`; проверить тестами конкурентность, повтор после успеха, атомарность при ошибке и отсутствие удаления истории.
- [x] 5.5 Реализовать эффективную конфигурацию `merge_into_cfg(session, cfg)` (DB override замещает одноимённого из `config.yaml`, встроенный Google не переопределяется) и применение в `settings.cfg` в точках: старт Hub после `refresh_settings_from_db`, коммит настроек/откат настроек, коммит OIDC-провайдера; добавить сброс кэшей `oidc._docs`/`_keys` после мутации провайдера; проверить тестами, что `/api/auth/options` и `oidc.provider()` видят изменения без рестарта, смена discovery не использует старый кэш, а `PUT /api/admin/settings` не теряет OIDC-overlay.
- [x] 5.6 Обеспечить устойчивость к невалидной/повреждённой строке БД и нерасшифровываемому секрету: пропуск провайдера с warning-логом без секрета, сохранение остальных провайдеров и работоспособности `/api/auth/options`, отображение `valid: false`/русской причины в списке админки; проверить тестами.

## 6. API и UI OIDC-провайдеров

- [x] 6.1 Добавить Pydantic-схемы в `hub/app/api/schemas.py`: `AdminOidcProviderOut`, `OidcProvidersOut {revision, providers}`, `AdminOidcProviderIn`, `AdminOidcProviderDeleteIn`, `AdminOidcProviderHistoryOut` (поля истории без секретов); проверить сериализацию тестом, что секретных полей нет.
- [x] 6.2 Создать роутер `hub/app/api/admin_oidc.py` с префиксом `/api/admin/oidc`: `GET /providers`, `PUT /providers/{name}`, `DELETE /providers/{name}`, `GET /providers/history`; зависимости `admin_user`, `no-store`, проверка `Origin` и `Content-Type: application/json` для `PUT`/`DELETE`, русские `detail`; подключить роутер в `create_app()` (`hub/app/main.py`); проверить тестами `401`, `403`, `must_change_password`, `415`, чужой `Origin`, `no-store`.
- [x] 6.3 Добавить в `admin/src/api/types.ts`/`client.ts` типы и методы OIDC-провайдеров и истории, реализовать экран `#/oidc`: список с `has_secret`/`source`/`enabled`/`valid`, кнопки вкл/выкл, форма создания/редактирования (`client_secret` write-only с подсказкой «оставьте пустым, чтобы сохранить текущий» и отдельным флажком/подтверждением явной очистки), удаление с подтверждением и предупреждением о возврате к `config.yaml`, блок истории без секретов, обработка `409` обновлением списка; проверить `cd admin && npm run typecheck && npm run build`.

## 7. Тесты backend и регрессия

- [x] 7.1 Расширить `hub/tests/test_admin_settings.py` проверками `section`/`sections` (аддитивность, все ключи имеют раздел, `group` сохранён, секреты отсутствуют) и регрессией существующих сценариев; запустить `pytest hub/tests/test_admin_settings.py`.
- [x] 7.2 Добавить `hub/tests/test_admin_oidc_providers.py` с тестами доступа/гардов, списка без секретов, CRUD, вкл/выкл, валидации slug/полей/URL/`google`/`openid`, write-only секрета (GET/история/логи), сохранения секрета без нового, явной очистки, шифрования в БД, приоритета и совместимости с `config.yaml`, runtime-применения без рестарта и сброса кэшей discovery, устойчивости к повреждённой строке, конкурентности `409`, атомарности и истории; запустить `pytest hub/tests/test_admin_oidc_providers.py`.
- [x] 7.3 Добавить/расширить тест миграции (upgrade/downgrade/upgrade, отсутствие изменений существующих таблиц, пустая схема = прежнее поведение `/api/auth/options`) и прогнать регрессию `pytest hub/tests/test_admin_routing.py hub/tests/test_insights.py hub/tests/test_insights_map.py hub/tests/test_accounts.py` (OIDC-вход и инвайты) и тесты миграций (`hub/tests/test_persistence.py` / новые проверки); исправить регрессии.
- [x] 7.4 Запустить полный backend-набор `pytest` (или релевантную подвыборку по согласованию с координатором) и убедиться в отсутствии регрессий существующих контрактов `/api/admin/*`, `/api/auth/options`, `/healthz`, `/app/*`, SSE; проверить `ruff check` и `ruff format --check` по изменённым Python-файлам.

## 8. Документация и обратная совместимость

- [x] 8.1 Обновить `hub/API.md`: поля `section`/`sections` у настроек, раздел `Admin OIDC providers` (endpoint'ы, тела, коды ошибок, write-only секрет и `clear_secret`, приоритет override > `config.yaml`, runtime-применение, история без секретов) и при необходимости `README.md`/`config.example.yaml`; проверить, что существующие разделы про `/app/*`, `/healthz`, PWA и настройки не изменены.
- [x] 8.2 Проверить обратную совместимость: `GET /api/admin/settings` и `PUT/rollback` отвечают с прежними полями и статусами; `AdminUserOut` не содержит `player_seen_at`; `/api/admin/users*`, `/api/admin/invites*`, `/api/admin/insights/*` не изменены; `config.yaml` и `.env` не изменяются API; PWA/Android не затронуты; `/admin/*` раздача и 404 без сборки работают как раньше.

## 9. Финальные проверки и валидация

- [x] 9.1 Запустить `cd admin && npm run typecheck && npm run build` и `cd web && npm run typecheck && npm run build && npm test`; убедиться в чистом прохождении и отсутствии изменений в `web/`.
- [x] 9.2 Запустить `ruff check` и `ruff format --check` по изменённым Python-файлам, затем `pytest` по затронутым и регрессионным тестам; приложить результаты.
- [x] 9.3 Запустить skill `council-validate` по change `extend-admin-panel` и приложить меморандум с вердиктом; не отмечать задачи выполненными до получения PASS или устранения блокеров. — завершающий шаг перед архивацией/завершением change'а.

## Меморандум council-validate

**Вердикт: PASS** (2/2 советника, без блокеров).

**Проверено советом:**
- **Разделы настроек:** `FieldSpec.section`/справочник разделов покрывают все ключи allowlist, порядок стабилен; API аддитивно отдаёт `section` и `sections`, старые поля/статусы `GET/PUT/rollback` сохранены, `oidc.*` и секреты вне allowlist.
- **Навигация и поиск:** hash-роутер (`#/settings/<section>`, `#/settings/history`, `#/users`, `#/users/<id>?tab=`, `#/oidc`), нормализация неизвестного hash, back/forward, поиск по `title/description/key/group/section`, мобильные ленты `overflow-x-auto` без переполнения; XSS-векторов нет (`innerHTML`/`dangerouslySetInnerHTML` отсутствуют).
- **Пользователи:** список/статистика/карточка с вкладками/инвайты на существующих `/api/admin/users*`, `/api/admin/invites*`, `/api/admin/insights/*`; `web/` не изменён; PWA-регрессия зелёная.
- **OIDC-провайдеры:** отдельные таблицы + миграция `n5c1e8a3b7d4` с обратимым downgrade; валидация slug/URL/scopes/секрета; секрет шифруется Fernet в `client_secret_enc`, plaintext отсутствует в БД/истории/GET/логах (тесты с `caplog`); `has_secret` без расшифровки; сохранение секрета без нового, явный `clear_secret`; приоритет override > `config.yaml`, встроенный `google` защищён; runtime-мерж и сброс кэшей `oidc._docs/_keys`; повреждённые строки пропускаются с warning, остальные провайдеры работают; API под `admin_user`, `no-store`, проверка `Origin`/`Content-Type`, русские `detail`; независимые ревизии/409/атомарность/история без секретов.

**P2 (принято, не блокирует архив):** `PUT` провайдера — полная замена (опущенные `enabled`/`scopes` берут дефолты — ок для UI и документировано как PUT); имя со `/` даёт 404 вместо 422 (безопасно, клиент кодирует); невалидный override скрывает одноимённого провайдера из `config.yaml` (соответствует семантике skip, отмечено владельцу); ручной визуальный смоук поиска/мобильной раскладки не приложен артефактом (код и сборка проверены).

**Решения владельца:** принять семантику полной замены `PUT` и skip невалидных override без fallback на `config.yaml`; `/` в имени не критично (404); ручной визуальный смоук выполняется при выкатке (локальный инстанс пересобран).

**Доказательства:** `pyright` 0, `ruff check`/`format --check` чисто; `pytest -q -n 4` на свежей БД → **1232 passed / 98 skipped**; `alembic upgrade head` → `n5c1e8a3b7d4` → `downgrade -1` → `upgrade head`; `cd admin && npm run typecheck && npm run build`; `cd web && npm run typecheck && npm run build && npm test` (20 tests); `openspec validate --strict` valid. Task ids: pass 1 — `task_e82291d7a351`, `task_4015a8947d6f`; реализация — `task_c4a0f65f478d`.

**Уверенность:** высокая по коду/спекам; средняя по ручному визуальному смоуку (не выполнялся воркером, проверен при выкатке).

**Ростер:** oracle + reviewer (pass 1); фолбэков не было.
