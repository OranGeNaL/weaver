## Why

Предыдущий change `move-admin-ui-to-admin-panel` убрал админ-инструменты управления библиотекой из PWA, но не дал им замены в `/admin/`: администратор не может посмотреть, какие файлы, альбомы и blob-объекты реально хранятся, найти битые или осиротевшие объекты, почистить корзину/запустить GC, отредактировать метаданные, обложку, перенести трек или объединить альбомы. Кроме того, CSP админки запрещает `media-src`, поэтому предпросмотр аудио из хранилища в браузере невозможен.

## What Changes

- **Backend API `/api/admin/storage/*` (admin-only):**
  - `GET /api/admin/storage/overview` — состояние backend'а (`storage.status`: backend, available, cache_bytes, cache_max_bytes) и сводные счётчики БД: треки (всего/активные/в корзине/битые), альбомы, blob'ы (по kind/status/размеру/сиротам), незавершённые загрузки.
  - `GET /api/admin/storage/tracks` — список треков с поиском, фильтром `status=all|active|trash|missing`, фильтром `album_id`, пагинацией и полями blob/missing/trash.
  - `GET /api/admin/storage/albums` — список всех альбомов, включая пустые и с треками в корзине, со счётчиками активных/удалённых треков, байтами и sha обложки.
  - `GET /api/admin/storage/blobs` — список blob-объектов с фильтрами kind/status/orphan/поиском по sha, ссылками треков/альбомов и `object_key`.
  - `GET|HEAD /api/admin/storage/blobs/{sha256}/content` — скачивание/стриминг blob только по существующему sha256 через `storage.backend()`, с Range/206/416, `Accept-Ranges`, `Content-Disposition` (inline/attachment), без прямого доступа к файловой системе и без произвольных ключей.
  - `POST /api/admin/storage/gc` — запуск `storage.gc.gc()` с аудитом `storage_gc`; `POST /api/admin/storage/trash/purge` — окончательная очистка корзины (`editor.purge_trash(0)`) с аудитом `purge_trash`; `DELETE /api/admin/storage/tracks/{ref}` — удаление навсегда только трека из корзины (иначе `409`) с аудитом `delete_track_permanent` и удалением опустевшего альбома; blob'ы не удаляются, их освобождает GC.
  - Все ответы JSON с русскими ошибками и `Cache-Control: no-store`; изменяющие запросы требуют same-origin `Origin`/CSRF (существующий middleware).
- **Админ-панель `/admin/`:**
  - Новый раздел «Хранилище» (`#/storage`) с обзорными плитками, вкладками «Файлы» / «Альбомы» / «Объекты», поиском, фильтрами, пагинацией/догрузкой.
  - Просмотр метаданных, предпросмотр аудио/обложки, скачивание; редактирование трека и альбома, загрузка обложки, перемещение трека в альбом, объединение альбомов, корзина/восстановление, удаление навсегда только из корзины, очистка корзины и запуск GC с подтверждениями.
  - В «Диагностику» (`#/diagnostics`) переносится кнопка «Пересобрать микс дня» (`POST /api/mixes/rebuild`) с подтверждением.
- **CSP админки:** `media-src 'self'` вместо `'none'` — разрешает `<audio>` предпросмотра blob только с того же origin, без внешних источников; `img-src 'self' data:` сохраняется.
- **Документация:** `hub/API.md` описывает новые endpoint'ы и semantics; `README.md` — раздел «Хранилище» и предупреждения.

## Impact

- **OpenSpec-домены:** `admin` (delta-спека). `storage`, `library`, `system` затрагиваются только на уровне использования существующих контрактов без изменения их поведения.
- **API:** только аддитивные endpoint'ы `/api/admin/storage/*`; существующие `/api/library/*` (включая `library_admin_edit_v1`), `/api/mixes/rebuild`, `/api/admin/*`, PWA и Android-контракт не меняются. Ошибки валидации `/api/admin/storage/*` возвращаются в русском формате.
- **БД:** схема не меняется, Alembic-миграция не требуется. Используются существующие таблицы `tracks`, `albums`, `blobs`, `uploads`, `library_audit`.
- **Клиенты:** PWA (`web/`) и Android не меняются; новая функциональность только в `admin/`. CSP админки расширяется точечно (`media-src 'self'`).
- **Безопасность:** только `is_admin`; blob content доступен только по `sha256` существующей строки Blob через `storage.backend()` (Local/S3), без раскрытия путей и произвольных ключей; аудит destructive-операций.
- **Проверка:** `openspec validate add-admin-storage-management --strict`; `cd hub && uv run pyright && uv run ruff check && uv run ruff format --check && pytest`; `cd admin && npm run typecheck && npm run build`; `cd web && npm run typecheck && npm run build && npm run test`.
