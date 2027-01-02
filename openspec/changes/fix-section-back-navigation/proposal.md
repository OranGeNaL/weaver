## Why

Кнопка «Назад» во всех разделах PWA сейчас опирается на глобальную браузерную историю: `goBack(fallback)` в
`web/src/lib/router.tsx` вызывает `window.history.back()` при `history.state.idx > 0`. Из-за этого переход
возвращает в чужой раздел или в предыдущую страницу вне текущего сценария: например, из `/downloads/123`
пользователь попадает в `/search`, из `/library/album/x` — в каталог, а прямой deep-link после нескольких
переходов может увести в неожиданный экран. Кнопка «Свернуть» в плеере, наоборот, должна сохранять прежнее
поведение браузерной истории, поэтому её нельзя смешивать с раздельной кнопкой «Назад».

## What Changes

- **As-Is:** `navigate()` хранит в `history.state` только `idx`; `replace` пишет `{idx}` и теряет любое
  происхождение записи. `goBack(fallback)` при `idx > 0` вызывает `window.history.back()` независимо от того, к
  какому разделу относится предыдущая запись; `fallback` используется только при `idx == 0`. `PageHeader` и
  экранные кнопки `Album.tsx`, `Artist.tsx`, `Mix.tsx` вызывают `goBack(back)`, `Player.tsx` вызывает тот же
  `goBack('/home')` для «Свернуть». Базовый маршрут `/` и неизвестные маршруты обрабатывает `App.tsx`.
- **Новое:** `history.state` аддитивно хранит `idx`, `from` (полный hash-маршрут предыдущей in-app записи) и
  `fromSection` (её раздел). `sectionOf(path)` определяет раздел по пути (без query): каталог
  (`/search`, `/artist*`, `/album*`, `/mix*`, `/taste`), загрузки (`/downloads*`), библиотека (`/library*`,
  `/liked`, `/artists*`, `/lib/*`, `/playlists`, `/playlist/*`), ассистент (`/assistant*`), админка
  (`/admin*`), импорт (`/import*`), загрузка файлов (`/upload`), «Ещё» (`/more`, `/password`), share
  (`/share`), дом (`/home`) и плеер (`/player`); неизвестные пути получают `other`. Кнопка «Назад» (`goBack`)
  возвращает по истории только если `idx > 0`, есть `from` и раздел предыдущей записи совпадает с текущим;
  иначе выполняется `replace`-переход на переданный страницей родительский `fallback` в рамках раздела, без
  `history.back()` через чужие разделы. Multi-level внутри одного раздела сохраняется. Для «Свернуть» плеера
  добавлена отдельная `goBackHistory(fallback)` с прежней логикой (`idx > 0 ? history.back() : fallback`), и
  `Player.tsx` использует её.
- **Совместимость:** API, схема БД, фоновые задачи и Android-мост не меняются; `history.state` только
  расширяется, старые записи без `from`/`fromSection` трактуются как deep-link и ведут на `fallback`. Поведение
  браузерных back/forward, reload и `replace`-редиректов сохраняется.

## Capabilities

### Modified Capabilities

- `system`: hash-роутер PWA хранит источник перехода в `history.state`, определяет раздел по маршруту и
  ограничивает кнопку «Назад» текущим разделом; «Свернуть» плеера сохраняет прежнюю логику браузерной истории.

## Impact

- **API:** без изменений; новых endpoint'ов и полей ответов нет, capability в `/healthz` не требуется.
- **БД:** без изменений схемы и без Alembic-миграции.
- **Фоновые задачи:** не затрагиваются.
- **Клиенты (PWA):** `web/src/lib/router.tsx` (тип `NavState`, `sectionOf`, `shouldHistoryBack`, `navigate`,
  `goBack`, `goBackHistory`), `web/src/pages/Player.tsx` (импорт и вызовы «Свернуть»), новый
  `web/src/lib/router.test.ts`. `PageHeader`, `Album.tsx`, `Artist.tsx`, `Mix.tsx` продолжают вызывать
  `goBack` с уже корректными родительскими `fallback`; Android-приложение и мост `WeaverAndroid` не меняются.
- **Документация:** краткое уточнение раздела роутинга в `ARCHITECTURE.md`; change в
  `openspec/changes/fix-section-back-navigation/`.
- **План проверки:** unit-тесты чистых `sectionOf`/`shouldHistoryBack` (node, без DOM/jsdom), `npm run
  typecheck`, `npm run build`, `npm run test`, `openspec validate fix-section-back-navigation --strict`;
  обратная совместимость состояния проверяется сценариями legacy-state без `from`/`fromSection`.
