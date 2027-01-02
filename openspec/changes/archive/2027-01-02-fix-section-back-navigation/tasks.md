## 1. OpenSpec

- [x] 1.1 Создать change `fix-section-back-navigation` (`proposal.md`, `design.md`, `tasks.md`, delta
  `specs/system/spec.md`, `.openspec.yaml` schema `spec-driven`) с As-Is/новым поведением, разделами
  маршрутов, совместимостью, рисками, планом тестов и откатом.
- [x] 1.2 Проверить `openspec validate fix-section-back-navigation --strict`.

## 2. Web / router

- [x] 2.1 Расширить `web/src/lib/router.tsx`: тип `NavState` (`idx`, `from`, `fromSection`), запись
  `from`/`fromSection` при push, сохранение прежних `from`/`fromSection`/`idx` при replace, no-op при
  совпадении hash.
- [x] 2.2 Добавить и экспортировать `sectionOf(path)` (путь без query → раздел) и чистую
  `shouldHistoryBack(currentFull, state)` (same-section previous → history; иначе fallback).
- [x] 2.3 Изменить `goBack(fallback)` на «history только в рамках раздела, иначе `replace` на fallback» и
  добавить `goBackHistory(fallback)` с прежней логикой для плеера.
- [x] 2.4 Перевести `web/src/pages/Player.tsx` («Свернуть», два вызова) на `goBackHistory('/home')`;
  проверить, что `PageHeader`, `Album.tsx`, `Artist.tsx`, `Mix.tsx` и остальные страницы передают корректные
  родительские `fallback` и продолжают вызывать `goBack`.

## 3. Тесты и документация

- [x] 3.1 Добавить `web/src/lib/router.test.ts` (vitest node, без jsdom): `sectionOf` для всех ключевых путей и
  query; `shouldHistoryBack` для same-section, cross-section, deep-link/без state/`idx=0`, legacy state без
  `from` и без `fromSection`, replace/redirect-цепочки.
- [x] 3.2 Кратко уточнить навигацию/разделы в `ARCHITECTURE.md`.

## 4. Гейты

- [x] 4.1 Прогнать `cd web && npm run typecheck && npm run build && npm run test` (baseline 60 + новые
  router-тесты).
- [x] 4.2 Прогнать `openspec validate fix-section-back-navigation --strict`; backend-код не менялся, поэтому
  полный pytest не запускается.

## 5. Координатору

- [x] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).

## Меморандум council-validate

**Вердикт: PASS.**

**Проверка (1 советник, read-only):** проверены `web/src/lib/router.tsx` (push/replace state с `idx`/`from`/`fromSection`, `shouldHistoryBack`, `sectionOf`, `goBack`/`goBackHistory`), все call sites `PageHeader back=` и экранные back-кнопки в `Album`/`Artist`/`Mix`, замены `replace` в редиректах, `Player`, delta-спека/design и `router.test.ts`. Блокеров нет: section-scoped history корректен (same-section → `history.back()`, cross-section/deep-link → `replace` на fallback), `replace`-редиректы сохраняют происхождение, «Свернуть» плеера сохраняет прежнюю семантику. Остаточные не-блокирующие риски: fallback у `admin`/`upload`/`share`/embedded `import`/`playlists` ведёт в родительский раздел (`/more`, `/search`, `/library`) — это осознанный переход к родителю при прямом входе/чужом разделе; `notify.ts` местами пишет `location.hash` напрямую (без state) — такие переходы трактуются как deep-link и ведут на fallback; DOM-теста `navigate` нет (покрыта чистая логика и build/typecheck).

**Решения владельца:** кнопка «Назад» (`goBack`) использует браузерную историю только если предыдущая in-app запись относится к тому же разделу; иначе выполняет `replace`-переход на родительский `fallback`, переданный страницей. Внутри раздела сохраняются multi-level переходы (`search → album → artist`, `admin → user → track`, `library → album`). Прямой deep-link/старый `history.state` без `from` ведёт на fallback. «Свернуть» в плеере (`goBackHistory`) по-прежнему использует браузерную историю, иначе `/home`. API/БД/Android-мост не менялись; `history.state` аддитивен и обратно совместим.

**Доказательства:** `cd web && npm run typecheck && npm run test` — **68 passed** (baseline 60 + 8 router-тестов); `npm run build` в воркере прошёл; `openspec validate fix-section-back-navigation --strict` valid. Task ids: worker `task_c2eac1627bd6`, council `task_a8f49eb3814e`.

**Уверенность:** высокая.
