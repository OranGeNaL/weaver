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
