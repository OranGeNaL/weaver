## Context

В Hub уже есть домены `storage` (immutable content-addressed blob'ы в S3/локальном backend, `storage.gc`, `storage.blobs`, `storage.cache`) и `library` (треки, альбомы, обложки, корзина, `editor`). Существующие `/api/library/*` уже предоставляют админские операции (cover/move/merge/trash/restore), но в PWA они убраны, а отдельного API для просмотра и обслуживания хранилища и раздела в `/admin/` нет. Админка использует hash-роутер, собственный API-клиент и CSP с `media-src 'none'`.

## Goals / Non-Goals

**Goals:**
- Дать администратору единый раздел `/admin/#/storage` для обзора и управления библиотекой/хранилищем.
- Добавить admin-only API `/api/admin/storage/*` для overview, списков, скачивания/стриминга blob, GC, очистки корзины и окончательного удаления треков.
- Сохранить инварианты: blob'ы иммутабельны, физические операции только через `storage.backend()`, метаданные и логические пути только через `library`/`editor`, destructive-операции пишутся в `library_audit`.
- Разрешить в админке `<audio>` предпросмотр с того же origin через `media-src 'self'`.

**Non-Goals:**
- Не менять схему БД и не добавлять миграции.
- Не менять PWA (`web/`), Android-контракт, `/app/*` и существующие публичные контракты `/api/library/*`.
- Не давать администратору редактировать или удалять blob-объекты напрямую (только GC/очистка сирот); не сканировать бакет для создания объектов.
- Не менять `library_admin_edit_v1` и логику прав обычного `PATCH` метаданных.

## Decisions

### A. Владелец данных и границы транзакций

- `admin_storage.py` — только API-слой: читает БД через SQLAlchemy-сессии (`get_session(scope="function")` для запросов, `session_scope()` для GC/очистки корзины), вызывает доменные функции `storage.status()`, `storage.backend()`, `storage.gc.gc()`, `library.editor.purge_trash()`.
- Метаданные треков/альбомов меняются существующими `library/editor.py` через `/api/library/*`; новых обходных путей записи метаданных нет. `DELETE /api/admin/storage/tracks/{ref}` удаляет строку трека только если она уже в корзине; опустевший альбом удаляется в той же транзакции, что и трек; blob не трогается.
- GC (`POST /api/admin/storage/gc`) вызывает `gc.gc(s)` в `session_scope`; `gc` сам делает `flush`, транзакция коммитится на выходе; аудит `storage_gc` пишется в той же сессии. GC соблюдает TTL (`PENDING_TTL_S`/`ORPHAN_TTL_S`), поэтому свежие объекты не удаляются сразу — это отражается в UI-подсказке.
- Очистка корзины (`POST /api/admin/storage/trash/purge`) вызывает `editor.purge_trash(0)` (удаляет все trashed-строки и опустевшие альбомы), затем пишет аудит `purge_trash`; объекты blob'ов не удаляются, чтобы не задеть общие blob'ы, их позже освобождает GC.

### B. Идемпотентность, retry и частичные сбои

- Чтение (overview/списки/content) — идемпотентно; `GET`/`HEAD` не меняют состояние.
- `POST gc` идемпотентен по смыслу (повторный запуск удаляет только то, что осталось); частичный сбой удаления объекта оставляет blob в `committed`, чтобы следующий GC повторил попытку. Ответ возвращает счётчики `objects`, `rows`, `keys`.
- `POST trash/purge` при повторном вызове вернёт `purged: 0`; окончательное удаление трека при повторе вернёт `404` (строки уже нет).
- Если `storage.status()`/`backend()` недоступны, `overview` не падает с 500: возвращает `available: false` и русское поле `error`, счётчики БД остаются доступны; `content` возвращает `404`, если объекта нет, и `502`/русскую ошибку при отказе backend'а без утечки деталей.

### C. Семантика статусов, корзины и GC

- Трек «в корзине» — `deleted_at IS NOT NULL`; «битый» — `integrity_issue = 'missing_blob'` или `blob_id IS NULL` (может пересекаться с корзиной).
- Сирота — blob со `status != 'deleted'`, на который не ссылается ни один `Track.blob_id` (включая треки в корзине), ни один `Album.cover_blob_id`.
- `overview.blobs.bytes` — сумма размеров не удалённых (`status != 'deleted'`) blob'ов; `orphan_bytes` — сумма размеров сирот.
- `overview.uploads` — `pending` = количество `Upload.status = 'uploaded'`, `bytes` = их суммарный размер, `count` = все строки загрузок.
- Окончательно удалить трек можно только из корзины; активный трек получает `409` «Сначала переместите трек в корзину». Blob после удаления трека остаётся до GC и может быть общим для других треков/обложек.

### D. Безопасность API и content endpoint

- Все endpoint'ы `/api/admin/storage/*` зависят от `admin_user` (401 без сессии, 403 не-админ/`must_change_password`), ответы получают `Cache-Control: no-store` существующим middleware; ошибки — русские `{"detail": "..."}`. Невалидные query-параметры дают русский `422` через обработчик `RequestValidationError`.
- Изменяющие запросы идут через общий middleware: same-origin проверка Origin/Referer/Sec-Fetch-Site (`403`), `Content-Type` не обязателен для POST/DELETE без тела; JSON-тела не требуются.
- `GET|HEAD /api/admin/storage/blobs/{sha256}/content`:
  - `sha256` проверяется regex `^[0-9a-f]{64}$`; иначе `404` «Файл не найден в хранилище». Произвольные ключи, `..`, пути и URL не принимаются.
  - Строка `Blob` ищется по `sha256`; отсутствует — `404` «Файл не найден в хранилище»; `status = 'deleted'` — `404` «Объект удалён в хранилище». Ключ объекта вычисляется только как `blobs.object_key(blob.sha256, blob.kind)`; прямых обращений к ФС нет, только `storage.backend()` (Local или S3).
  - `backend().head(key)` проверяет наличие объекта; `content_type` берётся из Blob/объекта, иначе `application/octet-stream`; файл не читается в память целиком — отдача через `backend().iter_range(key, start, end)`.
  - Поддерживаются `Range: bytes=start-end`, открытый диапазон `bytes=start-`, суффикс `bytes=-N` (разбор переиспользует проверенную логику `media._parse_range`); валидный диапазон → `206` с `Content-Range` и `Content-Length`, невалидный/вне границ → `416` с `Content-Range: bytes */<size>`. Всегда отдаются `Accept-Ranges: bytes`; `Content-Disposition` — `inline` либо `attachment` при `?download=true` с безопасным ASCII-именем `<sha[:12]>.<ext>`.
  - `HEAD` возвращает те же заголовки/статус без тела и без потокового чтения.
- CSP админки: `ADMIN_CSP` меняет только `media-src 'none'` на `media-src 'self'`; внешние источники не добавляются, `img-src 'self' data:` сохраняется. Это позволяет `<audio>`/`<img>` предпросмотр только с origin Hub.
- SSRF/path traversal: нет пользовательских URL и ключей; `object_key` строится из проверенного sha и kind из БД; `sha256` фиксированного формата. Секреты/пути вне storage не возвращаются (`object_key` — логический ключ вида `audio/<sha>`, без абсолютных путей ФС).

### E. Аудит

Destructive/обслуживающие операции пишут `LibraryAudit`: `storage_gc` (`target_type=storage`, `target_id=gc`, счётчики), `purge_trash` (`storage/trash`), `delete_track_permanent` (`track/<uid>`). Существующие операции `/api/library/*` уже пишут `delete_track`, `restore_track`, `move_tracks`, `merge_albums`, `set_cover`.

### F. UI админ-панели

- `admin/src/router.tsx`: маршрут `#/storage` (+ query `tab`, `q`, `status`, `album_id`), безопасный парсинг; `App.tsx`: пункт навигации «Хранилище» рядом с «Диагностика».
- `admin/src/api/storage.ts` (или методы в `client.ts`): типы и методы overview/tracks/albums/blobs/content URL/gc/purgeTrash/deleteTrackPermanent + существующие library-методы (patchTrack, patchAlbum, uploadAlbumCover multipart, moveTracks, mergeAlbums, deleteTrack, restoreTrack). `request` получает поддержку `FormData` без ручного `Content-Type`.
- `StoragePage.tsx`: плитки обзора, кнопки «Обновить», «Запустить очистку», «Очистить корзину» (с confirm), вкладки «Файлы»/«Альбомы»/«Объекты», поиск/фильтры/пагинация, модалки редактирования трека/альбома/обложки/перемещения/объединения, предпросмотр `<audio>`/обложки, скачивание, подтверждения destructive-действий, русские ошибки/успехи, адаптивная вёрстка.
- `DiagnosticsPage.tsx`: кнопка «Пересобрать микс дня» (`POST /api/mixes/rebuild {}`) с подтверждением и сообщением о постановке в очередь/уже идёт.

## Risks / Trade-offs

- **Большие библиотеки:** списки ограничены (`limit ≤ 100/200`), но подсчёт `total` и агрегаты по странице альбомов могут быть тяжёлыми на очень больших данных; индексы по `tracks.album_id`, `blobs.sha256/status`, `albums.updated_at` уже есть/достаточны для текущего масштаба.
- **GC во время импорта:** GC уважает TTL для свежих pending/сирот и не удаляет объекты с активными ссылками; ручной запуск из админки не форсирует TTL, поэтому «очистка» может вернуть нулевые счётчики — это ожидаемо и описано в UI.
- **Очистка корзины без GC:** после `purge` blob'ы остаются до GC; это защищает общие blob'ы, но требует отдельного шага/ожидания TTL.
- **Range/streaming:** отдача идёт через `backend().iter_range`; для S3 каждый Range — отдельный `get_object`; лимит размера не нужен, так как объекты уже в хранилище. Ошибка backend'а при стриминге может оборвать ответ — заголовки уже отправлены, это стандартное поведение стриминга.
- **CSP:** `media-src 'self'` расширяет только same-origin audio; внешние медиа по-прежнему запрещены.

## Migration Plan

Миграция БД не требуется (схема не меняется). Обратная совместимость: новые endpoint'ы аддитивны, существующие `/api/library/*`, `/api/admin/*`, `/healthz`, `/app/*` и PWA не меняются; `library_admin_edit_v1` сохраняется. Откат — revert коммита change'а; данные и схема не затрагиваются.

## Verification

- Backend: новые тесты `hub/tests/test_admin_storage.py` (auth 401/403/200, no-store, overview counts, фильтры/пагинация, content GET/HEAD/Range/416/404/download, gc/purge/permanent delete/audit); обновление `test_security_system.py` на `media-src 'self'`; существующие тесты не ломаются.
- `cd hub && uv run pyright` (0), `uv run ruff check`, `uv run ruff format --check`, `TEST_DATABASE_URL=... uv run pytest -q -n 4`.
- `cd admin && npm run typecheck && npm run build`; `cd web && npm run typecheck && npm run build && npm run test`.
- `openspec validate add-admin-storage-management --strict`.
