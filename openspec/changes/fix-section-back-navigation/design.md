## Context

Пользователь просит, чтобы кнопка «Назад» в веб-приложении работала в рамках текущего раздела, а не вызывала
слепо браузерный back, который уводит в другой раздел или в чужую историю. При этом «Свернуть» в плеере — это
не «Назад» раздела, и её прежнее поведение нужно сохранить.

### As-Is

- `web/src/lib/router.tsx`: `navigate(to, {replace})` пишет `history.state = {idx}` при push и
  `{idx: idx()}` при replace. `idx()` читает только число. `parseHash()` разбирает hash на `path`, `query`,
  `full`. `goBack(fallback)` делает `window.history.back()` при `idx() > 0`, иначе `navigate(fallback, {replace:
  true})`.
- `main.tsx` при отсутствии числового `history.state.idx` инициализирует `{idx: 0}` через `replaceState`.
- `lib/insights.ts` меняет только query через `replaceState(window.history.state, ...)` и сохраняет state.
- `PageHeader` (`components/ui.tsx`) и экранные кнопки в `pages/Album.tsx`, `pages/Artist.tsx`, `pages/Mix.tsx`
  вызывают `goBack(fallback)`. `Player.tsx` вызывает `goBack('/home')` для «Свернуть».
- Редиректы (`App.tsx` START, `Library`/`Search` sync query, `Assistant`, `Import`, `Mix`, `Upload`, `Share`)
  используют `navigate(..., {replace: true})`; браузерный back/forward восстанавливает `history.state`
  записи.

### Goals / Non-Goals

**Goals:**
- Возвращать по in-app истории только если предыдущая запись относится к тому же разделу.
- Иначе вести на переданный страницей родительский `fallback` в рамках раздела через `replace`.
- Сохранять multi-level навигацию внутри раздела (`search → album → artist`, `library → album`,
  `admin → user → track`).
- Прямой deep-link/прямой вход ведёт на родителя (`fallback`).
- Отдельная `goBackHistory(fallback)` для «Свернуть» плеера с прежней семантикой.
- Аддитивность и обратная совместимость `history.state`; не менять API/БД/Android-мост.

**Non-Goals:**
- Не менять таблицу маршрутов `App.tsx` и не вводить новые экраны/маршруты.
- Не менять `PageHeader` API и вызовы `goBack` на страницах, кроме плеера.
- Не добавлять jsdom/DOM-тесты; тестируются чистые функции.
- Не выполнять архивацию change'а и `council-validate` в рамках воркерской задачи.

## Decisions

### 1. Владелец состояния и формат `NavState`

Единственный владелец навигационного состояния — клиентский hash-роутер (`web/src/lib/router.tsx`), поверх
`window.history.state`. Сервер, БД и Android-мост не участвуют. Формат аддитивный:

```ts
interface NavState {
  idx?: number;
  from?: string;        // полный hash-маршрут предыдущей in-app записи ("/search?q=x")
  fromSection?: string; // раздел предыдущей in-app записи (sectionOf(prev.path))
}
```

`navigate(to, {replace: false})` (push): если hash уже равен target — no-op (как раньше); иначе
`pushState({ idx: idx() + 1, from: current.full, fromSection: sectionOf(current.path) }, '', '#" + to)`.
`navigate(to, {replace: true})` (query sync, редирект, fallback): сохраняет `idx` и прежние
`from`/`fromSection` текущей записи (не подменяет их на саму запись), потому что replace не создаёт новую запись
истории. `main.tsx` по-прежнему инициализирует `{idx: 0}`; отсутствие `from`/`fromSection` означает deep-link.

### 2. Разделы маршрутов

`sectionOf(path)` берёт путь до `?` и возвращает:

- `catalog`: `/search`, `/taste`, `/artist`, `/artist/*`, `/album`, `/album/*`, `/mix`, `/mix/*`;
- `downloads`: `/downloads`, `/downloads/*`;
- `library`: `/library`, `/library/*`, `/liked`, `/artists`, `/artists/*`, `/lib`, `/lib/*`, `/playlists`,
  `/playlist`, `/playlist/*`;
- `assistant`: `/assistant`, `/assistant/*`;
- `admin`: `/admin`, `/admin/*`;
- `import`: `/import`, `/import/*`;
- `upload`: `/upload`, `/upload/*`;
- `more`: `/more`, `/password`;
- `share`: `/share`, `/share/*`;
- `home`: `/home`;
- `player`: `/player`;
- `other`: всё остальное, включая `/` и неизвестные маршруты.

Порядок проверок не пересекает `/admin/mix/*` с каталогом `/mix/*`, так как проверяется префикс с ведущим
сегментом.

### 3. Решение «Назад» и переходы

Чистая функция `shouldHistoryBack(currentFull, state)`:
1. `typeof state.idx === 'number' && state.idx > 0`;
2. `typeof state.from === 'string' && state.from !== ''`;
3. `prevSection = state.fromSection || sectionOf(parseHash(state.from).path)`;
4. `prevSection === sectionOf(parseHash(currentFull).path)`.

`goBack(fallback)` читает текущий `full` и `history.state`; если `shouldHistoryBack(...)` истинно —
`window.history.back()`, иначе `navigate(fallback, {replace: true})`. Таким образом, переход через другой раздел
никогда не выполняется браузерным back; вместо него текущая запись заменяется на родителя раздела, и дальнейший
back снова оценивается по её state. `fallback` уже передаётся страницами как родитель в своём разделе
(`/downloads`, `/library`, `/search`, `/admin`, `/assistant`, `/import`, `/playlists`, `/artists`, `/more` и
т.п.); менять существующие fallback не требуется. `Player.tsx` меняет только импорт на
`goBackHistory('/home')`; `PageHeader`, `Album.tsx`, `Artist.tsx`, `Mix.tsx` продолжают вызывать `goBack`.

### 4. Идемпотентность, replace и частичные сбои

- Навигация идемпотентна по hash: повторный `navigate` на тот же target без `replace` — no-op; `replace`
  обновляет state и url текущей записи без роста истории. Сетевых/БД-транзакций нет, retry не требуется.
- `replaceState`/`pushState` синхронны; при их ошибке (например, ограничение браузера) state не меняется, а
  последующий `goBack` трактует запись как deep-link и ведёт на `fallback`.
- `lib/insights.ts` (`setQuery`) сохраняет весь `window.history.state`, поэтому `from`/`fromSection` не теряются.
- Редиректы (`App` START, `Library`/`Search`, `Assistant`, `Import`, `Mix`, `Upload`, `Share`,
  `LibraryAlbum`) используют `replace` и сохраняют происхождение записи.
- Ошибок API и формата ответов изменение не затрагивает.

### 5. Риски и обработка

- **Старый `history.state` без `from`/`fromSection`:** трактуется как deep-link → `fallback`; если есть только
  `from`, раздел вычисляется из него. Legacy `{idx: n}` никогда не вызывает `history.back()` в `goBack`.
- **Браузерный back/forward и reload:** браузер восстанавливает state каждой записи; после browser back
  предыдущая запись сохраняет свой `from`/`fromSection`, поэтому последующий section-back снова сравнивает её
  раздел. Reload сохраняет state текущей записи и не ломает fallback.
- **Плеер:** `PlayerPage` (`/player`) остаётся отдельным разделом, но «Свернуть» вызывает `goBackHistory`
  (прежний `idx()>0 ? history.back() : navigate('/home',{replace:true})`), поэтому сворачивание не зависит от
  правил раздела.
- **Deep-link на вложенный экран:** `idx=0`/нет `from` → replace на родительский `fallback`; чужие разделы не
  открываются.
- **Fallback вне раздела (например, `/share` → `/search`):** поведение страницы сохраняется; история
  используется только при совпадении раздела, поэтому из `/share` после `/upload` будет fallback `/search`, а не
  возврат в upload.

### 6. План миграции БД и обратной совместимости API

Миграция БД не требуется (Postgres/Alembic не затрагиваются). API и клиентские контракты не меняются;
`history.state` расширяется аддитивно, старые записи читаются безопасно. Android-приложение и `WeaverAndroid`
не затрагиваются.

## Test Plan

- `web/src/lib/router.test.ts` (vitest, environment `node`, без jsdom):
  - `sectionOf`: все ключевые пути разделов, вложенные маршруты, query-строка, `/`, неизвестный путь;
  - `shouldHistoryBack`: same-section previous → `true`; cross-section previous → `false`; `null`/пустой state/
    `idx=0`/deep-link → `false`; legacy state без `from` → `false`; legacy state с `from` без `fromSection` —
    раздел вычисляется из `from`; replace/redirect-цепочка с query остаётся в том же разделе.
- `cd web && npm run typecheck && npm run build && npm run test` (baseline 60 + новые router-тесты).
- `openspec validate fix-section-back-navigation --strict`.
- Backend pytest не запускается: backend-код не меняется.

## Rollback

Откат — revert коммита с изменением `web/src/lib/router.tsx`, `web/src/pages/Player.tsx`,
`web/src/lib/router.test.ts`, `ARCHITECTURE.md` и каталога change'а. Состояние в `localStorage`/БД не
меняется; пользовательские сессии и API не затрагиваются. Старые записи `history.state` совместимы с прежним
кодом (`idx` сохранён).
