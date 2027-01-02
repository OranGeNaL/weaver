## 1. OpenSpec-артефакты

- [x] 1.1 Создать `openspec/changes/add-admin-storage-management/`: `.openspec.yaml` (spec-driven), `proposal.md`, `design.md`, `specs/admin/spec.md` (delta) и `tasks.md` на русском с английскими заголовками `### Requirement:`/`#### Scenario:`.
- [x] 1.2 Проверить change командой `openspec validate add-admin-storage-management --strict`.

## 2. Backend

- [x] 2.1 Добавить схемы `AdminStorage*` в `hub/app/api/schemas.py` (overview, track/album/blob списки, счётчики, action-ответы).
- [x] 2.2 Создать `hub/app/api/admin_storage.py` с router `/api/admin/storage`: overview, tracks, albums, blobs, content (GET/HEAD, Range, потоковый `iter_range`, `?download=true`), gc, trash/purge, permanent delete; все endpoint'ы admin-only, с аудитом destructive-операций.
- [x] 2.3 Зарегистрировать router в `hub/app/main.py` и добавить `/api/admin/storage` в русский обработчик ошибок валидации.
- [x] 2.4 Изменить `ADMIN_CSP` в `hub/app/http_security.py`: `media-src 'self'`; обновить тест заголовков `hub/tests/test_security_system.py`.
- [x] 2.5 Добавить тесты `hub/tests/test_admin_storage.py`: auth 401/403/200, no-store, overview counts/bytes/orphans/uploads, фильтры/пагинация треков/альбомов/blob'ов, content GET/HEAD/Range/416/404/attachment/пути, gc, purge trash, permanent delete (409 активный/200 из корзины), аудит.

## 3. Админ-панель

- [x] 3.1 Расширить `admin/src/api/client.ts` поддержкой `FormData` и добавить типы/методы storage + library-операций (`admin/src/api/storage.ts` или `client.ts`).
- [x] 3.2 Добавить маршрут `#/storage` в `admin/src/router.tsx` и пункт «Хранилище» в навигацию `admin/src/App.tsx`.
- [x] 3.3 Реализовать `admin/src/pages/StoragePage.tsx`: обзорные плитки, кнопки обновления/GC/очистки корзины, вкладки «Файлы»/«Альбомы»/«Объекты», поиск/фильтры/пагинация, предпросмотр/скачивание, редактирование трека/альбома, обложка, перемещение, объединение, корзина/восстановление/удаление навсегда, подтверждения, русские сообщения, адаптивность.
- [x] 3.4 В `admin/src/pages/DiagnosticsPage.tsx` добавить кнопку «Пересобрать микс дня» (`POST /api/mixes/rebuild`) с подтверждением и русским сообщением результата.

## 4. Документация

- [x] 4.1 Обновить `hub/API.md`: описать `/api/admin/storage/*`, семантику blob/orphan/GC/trash/аудита и CSP.
- [x] 4.2 Обновить `README.md`: раздел «Хранилище» в админке, как пользоваться, предупреждения (корзина/навсегда, GC/сироты, CSP).

## 5. Проверки и финал

- [x] 5.1 `cd hub && uv run pyright`.
- [x] 5.2 `cd hub && uv run ruff check && uv run ruff format --check`.
- [x] 5.3 `cd hub && TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_storage uv run pytest -q -n 4`.
- [x] 5.4 `cd admin && npm run typecheck && npm run build`.
- [x] 5.5 `cd web && npm run typecheck && npm run build && npm run test`.
- [x] 5.6 `openspec validate add-admin-storage-management --strict`.
- [x] 5.7 Закоммитить изменения в ветке worktree (без push/merge).

## Меморандум council-validate

**Вердикт: PASS.**

**Проверка (2 советника: backend/storage/security и frontend/spec/UX, read-only):**
- Backend: все `/api/admin/storage/*` закрыты `admin_user` (401/403), `Cache-Control: no-store` через middleware, Origin/CSRF/Content-Type проверяются общим middleware, ошибки валидации 422 на русском. `blob_content` работает только по строке `Blob` с regex `^[0-9a-f]{64}$`, читает через `storage.backend()` (Local/S3), не принимает произвольные ключи/пути, поддерживает GET/HEAD, Range/206/416, Content-Length/Content-Range/Accept-Ranges/Content-Disposition, потоковый `StreamingResponse` без чтения в память; `iter_range` inclusive-end корректен. Списки/обзор — агрегированные параметризованные SQL без N+1; orphans учитывают треки корзины и обложки; `gc`/`trash/purge`/`delete_track_permanent` с аудитом `LibraryAudit`, 409 для активного трека, пустые альбомы удаляются, shared blobs не удаляются напрямую; миграций нет; `ADMIN_CSP` `media-src 'self'` безопасен и покрыт тестом. Блокеров нет.
- Frontend/UX: PWA полностью очищена от администрирования; админ-панель получила `#/storage` с обзором, вкладками «Файлы»/«Альбомы»/«Объекты», поиском/фильтрами/пагинацией, предпросмотром/скачиванием, редактированием трека/альбома/обложки, move/merge, trash/restore, permanent delete только из корзины, purge/GC и подтверждениями; диагностика получила пересборку микса; формы шлют корректные JSON/multipart-запросы. Спеки/README/API/ARCHITECTURE согласованы. Блокеров нет.

**Решения владельца:** управление файлами доступно только администратору в `/admin/#/storage`; предпросмотр аудио разрешён только same-origin (`media-src 'self'`); удаление навсегда — только для треков в корзине; массовая очистка — через «Очистить корзину» (`purge_trash(0)`) и «Запустить очистку» (`gc`, с TTL-защитой свежих сирот); blob-объекты не удаляются вручную по одному, только GC; редактирование метаданных/обложки/перенос/объединение идут через существующие `/api/library/*` endpoint'ы; старые API/клиенты/Android и `library_admin_edit_v1` сохранены.

**Остаточные не-блокирующие риски:** TOCTOU-гонка `delete_track_permanent`/`purge_trash` с параллельным restore (удаление по id без условия `deleted_at`); `blob_content` доступен и для `pending` blob; отсутствие аудита при сбое после коммита `purge_trash`; StoragePage не синхронизирует tab/q/status в hash-query и не умеет очищать `genre`/`release_type` (backend игнорирует null в patch).

**Доказательства:** `hub`: pyright 0, `ruff check`/`format --check` чисто, полный pytest — **1557 passed / 109 skipped** (12 новых тестов storage/security); `admin`: typecheck/build; `web`: typecheck/build/test — **68 passed**; `openspec validate --strict` valid. Task ids: worker `task_e10132eec170`, council backend `task_754e443b1d91`, council frontend `task_51e9ed18cf3f`.

**Уверенность:** высокая.
