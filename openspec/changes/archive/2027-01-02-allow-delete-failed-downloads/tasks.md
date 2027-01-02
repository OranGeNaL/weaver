## 1. OpenSpec

- [x] 1.1 Создать change `allow-delete-failed-downloads` (`proposal.md`, `design.md`, `tasks.md`, delta
  `specs/catalog-acquisition/spec.md`, `.openspec.yaml`), описать As-Is/новое поведение, API, побочные эффекты,
  отсутствие миграции и обратную совместимость.
- [x] 1.2 Проверить `openspec validate allow-delete-failed-downloads --strict`.

## 2. Backend

- [x] 2.1 Добавить схему `ClearDownloadsIn` (`scope: "finished" | "failed"`, default `"finished"`).
- [x] 2.2 Реализовать `DELETE /api/downloads/items/{item_id}`: проверка владельца, только
  `failed`/`needs_review`/`cancelled`, `409` с русским сообщением для активных и `done`, `404` для
  чужих/несуществующих; удаление Job `download_item` по `item_id`, `PendingPlaylistAdd` и `DownloadItem`.
- [x] 2.3 Расширить `POST /api/downloads/clear` опциональным телом `{"scope": "failed"}` (удаляет свои
  `failed`/`needs_review`, возвращает `{removed}`), сохранив прежнее поведение без тела/default scope.
- [x] 2.4 Обновить `hub/API.md` (новый endpoint, scope clear, ограничения и побочные эффекты).

## 3. Web (PWA)

- [x] 3.1 Добавить `api.deleteDownload(id)` и `api.clearDownloads(scope?)` в `web/src/api/client.ts`.
- [x] 3.2 В `web/src/pages/Downloads.tsx` добавить кнопку-корзину «Удалить» для проблемных/отменённых строк,
  удаление из локального списка и toast, а также bulk-кнопку «Очистить неуспешные (N)» при `counts.problems > 0`.
- [x] 3.3 В `web/src/pages/DownloadDetail.tsx` добавить кнопку «Удалить» для `failed`/`needs_review`/`cancelled`
  с toast и возвратом на `/downloads`, защитить SSE-обработчик от обновления удалённого элемента.

## 4. Тесты и гейты

- [x] 4.1 Добавить backend-тесты `hub/tests/test_downloads_delete.py` на удаление по одному, bulk clear failed,
  обратную совместимость clear, `409`/`404`, Job/PendingPlaylistAdd, сохранность трека и связей Import/Mix.
- [x] 4.2 Добавить web unit-тест на `deleteDownload`/`clearDownloads`; прогнать `npm run typecheck`,
  `npm run build`, `npm run test`.
- [x] 4.3 Прогнать backend-гейты (`pyright`, `ruff check`, `ruff format --check`, полный pytest с
  `TEST_DATABASE_URL=... -n 4`).
- [x] 4.4 Проверить `openspec validate allow-delete-failed-downloads --strict` и зафиксировать коммит.

## 5. Координатору

- [x] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокера и UI-риска).

**Круг 1 (2 советника: backend/API/данные/безопасность и PWA/UX/спека):**
- Backend: FIX-FIRST, 1 блокер — TOCTOU между проверкой статуса и удалением/clear failed и параллельным `retry`/`cancel`: retry мог выставить `queued`, а DELETE затем удалял уже активную запись и её новый Job; в обратном порядке retry получал `StaleDataError`/500. Остальное (ownership 404, 409 с русскими сообщениями, отсутствие миграции/FK, обратная совместимость clear без тела, security middleware, тесты) подтверждено; риски — удаление cancelled при работающем воркере, якоря PendingPlaylistAdd при bulk failed, пробелы тестов на 422/пустое тело/гонки.
- PWA/UX: PASS с некритичными рисками — запоздалый SSE `download` мог вернуть удалённую строку в список; в Detail кнопка «Отменить» не блокировалась общим busy. UX/контракт/спека/документация подтверждены.

**Исправления:** коммит `a7ed50c`: `_own_item(for_update=True)` с `SELECT ... FOR UPDATE` для `delete_item`/`retry`/`cancel`; `clear scope=failed` блокирует выбираемые строки; `_delete_items` сначала `DELETE download_items ... RETURNING id`, затем удаляет Job/PendingPlaylistAdd только по фактически удалённым id; проверки статуса после блокировки; добавлены тесты на 422, пустой JSON/тело без Content-Type, последовательности retry→delete→409 и delete→retry→404, реальные гонки на блокировках Postgres, bulk-изоляцию active/чужих. Коммит `e690bd8`: tombstone-набор удалённых id и чистые helpers `upsertDownload`/`removeDownloads` в `web/src/lib/downloads.ts`, SSE не воскрешает удалённые элементы; Detail блокирует «Отменить»/URL-форму во время любого busy; добавлен unit-тест.

**Re-check (независимый советник):** PASS — TOCTOU закрыт, код/design/API.md/тесты согласованы. Некритичные остаточные риски: `retry` держит блокировку строки во время сетевого `candidate_from_url`; multi-row `FOR UPDATE` в `clear` без `ORDER BY` теоретически может дать deadlock; удаление `cancelled` при работающем воркере не останавливает уже идущую задачу (как и прежний clear).

**Решения владельца:** удалять можно `failed`/`needs_review`/`cancelled` по одному (`DELETE /api/downloads/items/{id}` → `{"ok": true}`); bulk «Очистить неуспешные (N)» вызывает `POST /api/downloads/clear` с `{"scope":"failed"}` и удаляет только `failed`/`needs_review`; старый clear без тела по-прежнему удаляет `done`/`cancelled` с сохранением якорей; `done` через новый DELETE не удаляется (409); библиотека/трек не трогаются; `ImportItem`/`MixItem` остаются с `download_item_id=NULL`; SSE-событие удаления не вводится (как у clear); capability в `/healthz` не нужна — PWA обновляется вместе с Hub.

**Доказательства:** `pyright` 0; `ruff check`/`format --check` чисто; `pytest -q -n 4` → **1534 passed / 99 skipped**; web `typecheck`/`build`/`test` → **60 passed**; `openspec validate allow-delete-failed-downloads --strict` valid. Task ids: pass 1 — `task_bcdb1c83023c`, `task_8a7414d3c1b9` (первый советник B завис и заменён — `task_05bf1066e48a`); fix backend — `task_af663a12dbb7`; fix UI — `task_8587983c888c`; re-check — `task_6e44d0e22703`.

**Уверенность:** высокая. Остаточные риски не блокирующие (см. re-check), покрыты тестами/документацией.

**Ростер:** 2 советника в pass 1 (B заменён после зависания) + 1 re-check; фолбэков логики не было.
