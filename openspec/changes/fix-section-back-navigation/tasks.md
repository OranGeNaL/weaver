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

- [ ] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).
