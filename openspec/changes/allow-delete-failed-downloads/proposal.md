## Why

Неуспешные загрузки (`failed`, `needs_review`) сейчас остаются в разделе «Загрузки» навсегда: очистка
`POST /api/downloads/clear` удаляет только `done`/`cancelled`, а у проблемных элементов в UI есть лишь
«Повторить». Пользователь не может убрать из списка загрузку, которая уже не нужна или которую невозможно
завершить, и список со временем засоряется.

## What Changes

- Добавляется удаление отдельной неуспешной загрузки: `DELETE /api/downloads/items/{item_id}` для статусов
  `failed`, `needs_review`, `cancelled` (только своя запись; активные и `done` отклоняются с `409` и русским
  сообщением, чужая/несуществующая — `404`).
- `POST /api/downloads/clear` получает опциональный JSON body `{"scope": "failed"}` для очистки всех
  неуспешных (`failed`/`needs_review`) текущего пользователя. Без тела/с default scope поведение прежнее:
  удаляются `done`/`cancelled`, кроме якорей `PendingPlaylistAdd`.
- Удаление затрагивает только запись загрузки и её очередь: удаляются незавершённые/повторные Job
  `download_item` с payload `item_id`, `PendingPlaylistAdd` удаляется каскадом/явно; `ImportItem`/`MixItem`
  сохраняются с `download_item_id = NULL`, библиотека и трек не трогаются. Схема БД и Alembic-миграция не
  меняются.
- В PWA раздел «Загрузки» получает кнопку-корзину «Удалить» у проблемных и отменённых записей, страница
  `/downloads/{id}` — кнопку «Удалить» с возвратом в список и toast, а блок фильтра — действие
  «Очистить неуспешные (N)» при наличии проблем.
- Контракт `DownloadItemOut`, SSE и существующие endpoint'ы/статусы не меняются; старые клиенты продолжают
  работать без нового endpoint'а.

## Capabilities

### Modified Capabilities

- `catalog-acquisition`: расширяется жизненный цикл загрузки — пользователь может удалять неуспешные записи
  по одной и очищать все неуспешные, не затрагивая библиотеку и связанные импорт/микс.

## Impact

- **API:** новый `DELETE /api/downloads/items/{id}` → `{"ok": true}`; `POST /api/downloads/clear` принимает
  опциональный `{"scope": "finished"|"failed"}`, возвращает `{"removed": N}` как раньше. Ошибки: `404`
  «Загрузка не найдена», `409` с русским сообщением для активных/`done`.
- **Код:** `hub/app/api/downloads.py`, `hub/app/api/schemas.py`, `hub/API.md`, `web/src/api/client.ts`,
  `web/src/pages/Downloads.tsx`, `web/src/pages/DownloadDetail.tsx`; тесты Hub и PWA.
- **БД:** без изменений схемы и без миграции (используются существующие `ON DELETE CASCADE` у
  `pending_playlist_adds` и `ON DELETE SET NULL` у `import_items`/`mix_items`).
- **Совместимость:** существующие поля/статусы/SSE и вызов `POST /api/downloads/clear` без тела не меняются.
  Capability в `/healthz` не требуется: PWA обновляется вместе с Hub, а старые Android/PWA просто не
  показывают новые действия.
