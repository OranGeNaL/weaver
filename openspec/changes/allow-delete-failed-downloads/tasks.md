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

- [ ] 5.1 Запустить `council-validate` для проверки change'а перед архивацией (задача координатора, не
  выполняется воркером).
