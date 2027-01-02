## 1. OpenSpec-артефакты

- [x] 1.1 Создать `openspec/changes/move-admin-ui-to-admin-panel/`: `.openspec.yaml` (spec-driven), `proposal.md`, `design.md`, `specs/admin/spec.md` (delta) и `tasks.md` на русском с английскими заголовками требований/сценариев; описать границу с change'ом `add-admin-storage-management`.
- [x] 1.2 Проверить delta-спеку и артефакты командой `openspec validate move-admin-ui-to-admin-panel --strict`.

## 2. PWA (`web/`) без администрирования

- [x] 2.1 В `web/src/pages/More.tsx` удалить пункт «Пользователи и приглашения», компонент `SoulseekSettings` и связанные импорты/вызовы; оставить профиль, пароль/устройства, загрузки, плейлисты, импорт, Android, уведомления, установку и выход.
- [x] 2.2 В `web/src/App.tsx` удалить импорты и маршруты `/admin*`, логику `wide`; неизвестные `/admin*` должны вести на стартовый экран.
- [x] 2.3 Удалить PWA-файлы админ-экранов: `pages/Admin.tsx`, `pages/AdminUser.tsx`, `pages/insights/*`, `api/insights.ts`, `lib/insights.ts`, `components/charts/*`; убрать admin-методы и типы из `api/client.ts` и `api/types.ts`, неиспользуемые admin-insights хелперы из `lib/format.ts`; в `lib/router.tsx` убрать раздел `admin` и обновить `router.test.ts`.
- [x] 2.4 В `web/src/pages/LibraryAlbum.tsx` убрать `useLibraryAdminEdit`/`canAdminEdit`-элементы: merge, загрузку обложки, чекбоксы/выбор, нижнюю панель переноса, `AlbumPicker`, удаление трека и `setAlbumCover`; оставить прослушивание, лайки, меню трека и редактирование тегов.
- [x] 2.5 В `web/src/pages/Upload.tsx` убрать режим `existing` (выбор существующего альбома, переключатель `mode`, `canAdminEdit`), оставить загрузку нового альбома, обложку и плейлист.
- [x] 2.6 Убрать из `web/src/pages/Mix.tsx` админ-кнопку «Собрать заново» и зависящие от `is_admin` подсказки; сохранить `useLibraryAdminEdit`/`libraryAdminEditSupported` в `web/src/lib/capabilities.ts`; проверить `rg`, что в `web/src` нет вызовов `/api/admin/*`, `adminUsers`, `insightsApi`, `SoulseekSettings`, `useLibraryAdminEdit` на страницах и `/admin*`-маршрутов.

## 3. Админ-панель (`admin/`)

- [x] 3.1 Расширить `admin/src/router.tsx`: маршруты `#/insights`, `#/taste`, `#/users/:id/track?key=...`, `#/mix/:id`, `#/wave/:sid`, `#/diagnostics`, query-параметры, безопасный парсинг, `navigate`/`Link`/`ROUTE_EVENT`; сохранить `#/settings/*`, `#/users*`, `#/oidc`.
- [x] 3.2 Перенести в `admin/src` API/типы инсайтов (`api/insights.ts`), хелперы (`lib/insights.ts`, `lib/insightsFormat.ts`, `lib/hooks.ts`, `lib/ui.ts`), SVG-графики (`components/charts/*`) и базовые UI-компоненты без импортов из `web/`.
- [x] 3.3 Перенести экраны аналитики: глобальный обзор (`#/insights`), веса песен (`#/taste`), разложение веса трека (`#/users/:id/track`), детали микса (`#/mix/:id`) и волны (`#/wave/:sid`), вкладки пользователя (Прослушивания/Вкус/Карта/Миксы/Волна), сохранив переходы между ними и русские подписи.
- [x] 3.4 Переписать `UserDetailPage` на перенесённые вкладки с сохранением обзора; добавить ссылки на «Аналитика» и «Веса песен» в `UsersPage` и ссылки на разложение веса/микс/волну в карточке пользователя.
- [x] 3.5 Реализовать `DiagnosticsPage` (`#/diagnostics`): Soulseek-статус и пробный поиск, статус хранилища из `/healthz`, проверка провайдеров через `/api/system/health`, русские сообщения об ошибках.
- [x] 3.6 Обновить `admin/src/App.tsx`: отрисовка новых маршрутов и боковое меню (Настройки, Пользователи, Аналитика, Веса песен, Диагностика, OIDC-провайдеры) с активным пунктом.

## 4. Документация

- [x] 4.1 Обновить `README.md` и `ARCHITECTURE.md`: все админ-функции в `/admin/`, PWA без админ-раздела, перечень экранов админки, граница управления библиотекой (следующий change `add-admin-storage-management`).

## 5. Проверки и финал

- [x] 5.1 `cd web && npm run typecheck && npm run build && npm run test` (baseline 68 тестов; обновлён `router.test.ts`).
- [x] 5.2 `cd admin && npm run typecheck && npm run build`.
- [x] 5.3 `openspec validate move-admin-ui-to-admin-panel --strict`.
- [x] 5.4 `council-validate` по change'у `move-admin-ui-to-admin-panel` — выполняет координатор отдельно (воркер не запускает).

## Меморандум council-validate

**Вердикт: PASS.**

**Проверка (1 советник, read-only, вместе с `add-admin-storage-management`):** в `web/src` не осталось админ-маршрутов, вызовов `/api/admin/*`, `adminUsers`/`insightsApi`/`SoulseekSettings`/админ-контролов `LibraryAlbum`/`Upload` и `rebuildMix`; обычные пользовательские функции PWA (поиск, библиотека, прослушивание, загрузка нового альбома, метаданные, плейлисты) сохранены. Админ-панель покрывает перенесённое: пользователи/инвайты, глобальная аналитика `#/insights`, веса `#/taste`, разложение веса `#/users/:id/track`, детали микса `#/mix/:id` и волны `#/wave/:sid`, вкладки пользователя, диагностика Soulseek/health/хранилища и пересборка микса; маршруты/ссылки/формы согласованы, `admin` собирается, `web` 68 тестов. Delta-спека `admin` полна и непротиворечива; API/БД/Android-контракты и `library_admin_edit_v1` не сломаны.

**Решения владельца:** все административные экраны/действия — только в отдельной панели `/admin/`; PWA не показывает раздел «Пользователи и приглашения», инсайты, Soulseek-диагностику и админ-редактирование библиотеки; админ-управление файлами библиотеки реализовано в change `add-admin-storage-management`; старые PWA/Android-клиенты и серверные endpoint'ы не удаляются, неизвестный `/admin*` в PWA ведёт на старт.

**Остаточные не-блокирующие риски:** старые закэшированные PWA-клиенты могут временно показывать прежние экраны до обновления service worker; аудит/история PWA-админки перенесены в админ-панель без новых API.

**Доказательства:** `web`: typecheck/build/test — **68 passed**; `admin`: typecheck/build — успешно; `openspec validate --strict` valid. Task ids: worker `task_6c7c684d8c6e`, council `task_51e9ed18cf3f`.

**Уверенность:** высокая.
