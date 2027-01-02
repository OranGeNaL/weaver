## Context

Сейчас PWA (`web/`) содержит админ-раздел в «Ещё» (`More.tsx`), маршруты `/admin`, `/admin/user/:id`, `/admin/insights`, `/admin/taste`, `/admin/user/:id/track`, `/admin/mix/:id`, `/admin/wave/:sid` в `App.tsx`, экраны `Admin.tsx`/`AdminUser.tsx`/`insights/*`, API-методы `adminUsers`/`adminUser`/`invites*` и Soulseek-статус в `client.ts`. В `LibraryAlbum.tsx` и `Upload.tsx` под capability `library_admin_edit_v1` и `me.is_admin` спрятаны админ-инструменты библиотеки. Отдельная сборка `admin/` уже имеет hash-роутер, разделы настроек, «Пользователи», карточку пользователя с базовыми вкладками, OIDC-провайдеров и собственные API-методы/типы; часть типов и методов инсайтов уже есть, но перенесённых экранов аналитики и диагностики нет.

## Goals / Non-Goals

**Goals:**

- Полностью убрать административные экраны, пункты меню, маршруты, API-вызовы и админ-инструменты из PWA (`web/`), сохранив обычные пользовательские сценарии.
- Перенести в `admin/` глобальную аналитику, веса песен, разложение веса, детали микса/волны, вкладки пользователя и диагностику (Soulseek, `/healthz`, `/api/system/health`) с русским интерфейсом, мобильной адаптацией и навигацией.
- Сохранить backend API, capability `library_admin_edit_v1`, Android-мост и старую совместимость без изменений.

**Non-Goals:**

- Не менять backend (`hub/`), схемы БД, миграции, `/app/*`, `/healthz.capabilities`.
- Не реализовывать в этом change'е новое админ-редактирование библиотеки в `admin/` — оно выносится в отдельный change `add-admin-storage-management`; серверные endpoint'ы и capability остаются.
- Не удалять `useLibraryAdminEdit`/`libraryAdminEditSupported` из `web/src/lib/capabilities.ts` (нужны тестам и совместимости), но страницы PWA их больше не используют.
- Не менять CSP админки без необходимости: графики только SVG/CSS-токены, без внешних ресурсов.

## Decisions

### A. PWA без администрирования

- В `web/src/pages/More.tsx` удаляются пункт «Пользователи и приглашения», компонент `SoulseekSettings` и связанные импорты/вызовы (`api.soulseekStatus`, `useAsync`, `Spinner`, `attempt`). Профиль и признак «Администратор» остаются.
- В `web/src/App.tsx` удаляются импорты и маршруты `/admin*`; широкий контейнер `wide` для `/admin/` удаляется. Неизвестные `/admin*` попадают в общий fallback `START` (`/home` в standalone, `/search` в остальных случаях).
- Удаляются файлы PWA-экранов `pages/Admin.tsx`, `pages/AdminUser.tsx`, `pages/insights/*`, `api/insights.ts`, `lib/insights.ts`, `components/charts/*`. Из `api/client.ts` удаляются admin-методы (`adminUsers`, `adminUser`, `invites`, `createInvite`, `deleteInvite`), `soulseekStatus` и ставшие ненужными методы админ-редактирования библиотеки (`setAlbumCover`, `mergeAlbums`, `moveTracks`, `deleteTrack`), из `types.ts` — `Admin*`/`Invite*`/`SoulseekStatusOut`; `OkOut`/`ClearOut` и `HealthOut` остаются. Из `lib/format.ts` удаляются неиспользуемые admin-insights хелперы.
- `lib/router.tsx`: раздел `admin` удаляется; `/admin*` определяется как `other`, тесты `router.test.ts` обновляются.
- `LibraryAlbum.tsx`: убираются гейтованные `canAdminEdit` элементы — merge, загрузка обложки, чекбоксы/выбор, нижняя панель переноса, `AlbumPicker`, удаление трека, `setAlbumCover`. Остаются прослушивание, лайки, меню трека, редактирование тегов альбома/трека (обычный `PATCH`).
- `Upload.tsx`: убирается режим `existing` (выбор существующего альбома, переключатель `mode`, `canAdminEdit`); остаётся загрузка нового альбома с обложкой/плейлистом.
- `lib/capabilities.ts` не меняется: `useLibraryAdminEdit` и `libraryAdminEditSupported` остаются, но в страницах PWA не используются.

### B. Админ-панель: навигация и перенесённые экраны

- Роутер `admin/src/router.tsx` расширяется безопасным парсингом hash и query: `#/insights`, `#/taste`, `#/users/:id/track?key=...`, `#/mix/:id`, `#/wave/:sid`, `#/diagnostics`; сохраняются `#/settings/*`, `#/users`, `#/users/:id?tab=...`, `#/oidc`. `Route` получает `query: URLSearchParams`, добавляются `navigate`, `Link`, событие `ROUTE_EVENT`; некорректные id/пути откатываются на настройки.
- В боковом меню `admin/src/App.tsx`: Настройки, Пользователи, Аналитика, Веса песен, Диагностика, OIDC-провайдеры; активный пункт определяется экраном (`user`/`users`, `insights`, `taste`/`track`, `diagnostics`, `oidc`, `settings`).
- Экраны аналитики переносятся в `admin/src/pages/insights/*` с самостоятельными API-клиентом `admin/src/api/insights.ts` (полные типы и `insightsApi`: overview, listening, taste, tracks, track, map, matrix, mixes, mix, waves, wave) и локальными хелперами (`admin/src/lib/insights.ts`, `insightsFormat.ts`, `hooks.ts`, `ui.ts`), без импортов из `web/`. Графики `admin/src/components/charts/*` — только SVG/CSS-токены, цвета facet добавлены в `admin/src/index.css`.
- Ссылки между экранами: строка пользователя в обзоре ведёт в `#/users/:id?tab=listening`; ячейка веса трека в `#/taste` — в `#/users/:id/track?key=...`; треки/сиды/карта — в разложение веса, микс и волну; в карточке пользователя добавлены ссылки на «Аналитика» и «Веса песен», вкладки сохранены и работают на перенесённых экранах.
- `UserDetailPage` переписывается на перенесённые вкладки (`ListeningTab`, `TasteTab`, `MapTab`, `MixesTab`, `WavesTab`) с прежним обзором (статистика, аккаунт, ИИ по месяцам/запросам, загрузки) и ссылками на разложение веса/миксы/волны.
- `UsersPage` получает ссылки/кнопки на «Аналитика» и «Веса песен» (как в PWA AdminPage).
- `DiagnosticsPage` (`#/diagnostics`): `GET /api/system/soulseek` и `POST /api/system/soulseek/search` (состояние, ошибка, число совпадений), `GET /healthz` (backend/available/cache_bytes/cache_max_bytes), кнопка проверки провайдеров `GET /api/system/health` (smoke search) с русскими подписями/ошибками. Все запросы выполняются только из админки.

### C. Граница админ-редактирования библиотеки

Серверные endpoint'ы редактирования библиотеки (`/api/library/albums/merge`, `/api/library/tracks/move`, `DELETE /api/library/tracks/{id}`, `PUT /api/library/albums/{id}/cover`, `uploads/commit mode=existing`) и capability `library_admin_edit_v1` не удаляются и не меняются. В этом change'е они только перестают вызываться из PWA. Новые админ-инструменты управления файлами/библиотекой в `admin/` не создаются; это отдельный change `add-admin-storage-management`, который заменит удалённые из PWA возможности в админ-панели. Такой разрез сохраняет обратимость и не смешивает перенос UI с новым доменом управления хранилищем.

## Risks / Trade-offs

- Пользователь PWA, ранее открывавший `/#/admin*`, после обновления попадёт на стартовый экран — ожидаемо; админские сценарии перенесены в `/admin/`.
- Удалённые из PWA методы клиента (`mergeAlbums`, `moveTracks`, `setAlbumCover`, `deleteTrack`) могут понадобиться будущему change'у админ-библиотеки, но backend-контракт сохранён и методы легко вернуть в `admin/`.
- Перенос графиков в `admin/` требует добавления CSS-токенов facet-цветов; внешние ресурсы и изменения CSP не нужны.
- Проверка `council-validate` выполняется координатором отдельно (воркер её не запускает).

## Migration Plan

Миграция БД не требуется (backend не меняется). Обратная совместимость API и старых клиентов сохраняется: endpoint'ы `/api/admin/*`, `/api/system/soulseek*`, `/api/system/health`, `/healthz` и `/app/*` остаются на месте, `/healthz.capabilities` не меняется. Откат — revert коммита change'а; данные и серверная схема не затрагиваются.

## Verification

- `cd web && npm run typecheck && npm run build && npm run test` (baseline 68 тестов, обновлён router.test).
- `cd admin && npm run typecheck && npm run build`.
- `openspec validate move-admin-ui-to-admin-panel --strict`.
- `rg` по `web/src`: отсутствие `/admin`-маршрутов/пунктов, вызовов `/api/admin/*`, `useLibraryAdminEdit`, `soulseekStatus`, `adminUsers`, `insightsApi`.
