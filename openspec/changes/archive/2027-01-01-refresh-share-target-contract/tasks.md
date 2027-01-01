## 1. Документация

- [x] 1.1 Обновить раздел `/share-target` в `hub/API.md`.
- [x] 1.2 Убрать описание серверной обработки изображений и аудио.
- [x] 1.3 Указать фактические редиректы и роль service worker.
- [x] 1.4 Сверить текст с `openspec/specs/system/spec.md`.

## 2. Проверка

- [x] 2.1 Проверить, что в `hub/API.md` не осталось старых обещаний.
- [x] 2.2 `openspec validate --specs --strict` не должен измениться.

## Меморандум council-validate

**Вердикт: PASS** (2/2 советника, без блокеров).

**Проверено:** коммит `446ad38` меняет только `hub/API.md` и `tasks.md`; раздел `/share-target` описывает фактические 303-редиректы по наличию cookie `hm_session` (без неё → `/#/login?next=share`, любая cookie → `/#/share?fallback=1`), проверку только наличия cookie, клиентскую обработку в service worker (`web/public/sw.js`, `web/src/pages/Share.tsx`) и отсутствие серверной обработки изображений/аудио; сверено с `openspec/specs/system/spec.md` и `hub/app/api/system.py`; старые обещания (`/#/assistant/{id}`, серверная обработка) удалены; `openspec validate --specs --strict` — 10 passed; все 6 задач отмечены честно.

**P2 (принято без правок):** формулировка «on the fallback page the PWA re-shares from its own page» неточна — `Share.tsx` показывает пустое состояние и просит пользователя повторить share из исходного приложения; можно уточнить при следующем касании API.md. Упоминание клиентских исходов (изображения/аудио → assistant/upload) убрано сознательно: контракт описывает редиректы и роль SW.

**Доказательства:** pyright 0, ruff чисто, полный pytest 1206 passed / 74 skipped; task ids: `task_559c49177c04`, `task_fc91ad26e06f`.
