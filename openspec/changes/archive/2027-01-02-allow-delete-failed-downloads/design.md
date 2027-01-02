## Context

Пользовательский запрос: «Добавь в раздел с загрузками возможность удалять неуспешный. Сейчас они бесконечно
висят, пока не станут успешными.»

### As-Is

- `POST /api/downloads/clear` (`hub/app/api/downloads.py`) удаляет только `done`/`cancelled` текущего
  пользователя и дополнительно исключает записи, на которые ссылается `PendingPlaylistAdd` (якоря порядка
  плейлиста). Записи `failed`/`needs_review` не удаляются никогда.
- В PWA (`web/src/pages/Downloads.tsx`) есть кнопка «Очистить готовые», а у проблемных записей только
  «Повторить»; `cancel` переводит активную загрузку в `cancelled`, но не удаляет её.
- Модель `DownloadItem` связана с загрузкой через `DownloadBatch` и `Job` (`kind="download_item"`,
  `payload_json.item_id`), с плейлистом — через `PendingPlaylistAdd` (`ON DELETE CASCADE`), с импортом/миксом —
  через `ImportItem.download_item_id` и `MixItem.download_item_id` (`ON DELETE SET NULL`).

## Goals / Non-Goals

**Goals:**
- Дать удалить отдельную неуспешную загрузку (`failed`, `needs_review`, `cancelled`) и очистить все
  неуспешные (`failed`, `needs_review`) из раздела «Загрузки».
- Не ломать обратную совместимость существующего `POST /api/downloads/clear` и контракта `DownloadItemOut`/SSE.
- Не трогать библиотеку/трек, сохранить импорт и микс читаемыми, убрать осиротевшие задачи очереди.

**Non-Goals:**
- Не удалять `done` через новый endpoint (для этого остаётся прежний clear).
- Не менять статусы/поля `DownloadItemOut`, не добавлять SSE-событие удаления (как и у текущего clear).
- Не менять схему БД и не добавлять Alembic-миграцию.
- Не добавлять capability в `/healthz`: PWA поставляется вместе с Hub, а старые клиенты не вызывают новый
  endpoint.

## Decisions

### 1. Контракт API

- `DELETE /api/downloads/items/{item_id}` → `{"ok": true}`.
  - Сначала `_own_item` ищет запись и проверяет владельца: несуществующая или чужая → `404` с русским
    сообщением «Загрузка не найдена» (не раскрывает существование чужой записи).
  - Разрешены только терминальные неуспешные статусы: `failed`, `needs_review`, `cancelled`.
  - Активный статус (`queued`, `searching`, `downloading`, `tagging`, `importing`) → `409`
    «Нельзя удалить активную загрузку».
  - `done` → `409` «Нельзя удалить успешную загрузку» (используйте очистку готовых).
  - Любой иной неожиданный статус → `409` «Эту загрузку нельзя удалить».
- `POST /api/downloads/clear` принимает опциональный JSON body `ClearDownloadsIn {"scope": "finished" |
  "failed"}` (default `"finished"`).
  - Без тела, с пустым телом или `scope="finished"` — прежнее поведение: удаляются `done`/`cancelled`, кроме
    якорей `PendingPlaylistAdd`; ответ `{"removed": N}`.
  - `scope="failed"` — удаляются только свои `failed`/`needs_review` (не `done`, не `cancelled`, не активные,
    не чужие); ответ `{"removed": N}`.
  - Некорректный scope отклоняется Pydantic `422`.
- `DownloadItemOut`, статусы, SSE-события `download` не меняются.

### 2. Побочные эффекты удаления

В одной транзакции с удалением `DownloadItem`:

1. Удаляются все `Job` c `kind="download_item"`, у которых `payload_json->>'item_id' == item_id` (любые
   статусы, включая queued/running и повторные), чтобы загрузка не была поднята/повторена после удаления.
   Задачи других видов и других элементов не затрагиваются.
2. Удаляются `PendingPlaylistAdd` с `download_item_id == item_id` (явно, дополнительно к FK `ON DELETE
   CASCADE`, поэтому результат не зависит от настроек FK в тестовой/локальной БД).
3. Удаляется сама запись `DownloadItem`. `ImportItem`/`MixItem` не удаляются: существующий FK
   `ON DELETE SET NULL` обнуляет их `download_item_id`, их собственные статусы сохраняются; `GET
   /api/imports/*` и `GET /api/mixes/*` корректно читают записи без связанной загрузки.
4. `DownloadBatch` не удаляется (batch может остаться без элементов — это нормально). Трек/библиотека,
   файлы на диске и `DownloadItem.track_id` не трогаются: удаляется только запись очереди загрузок.
5. ♥-инвариант уже обрабатывается `favorites.download_failed` при переходе в `failed`/`needs_review`/
   `cancelled` (в job и `cancel`), поэтому удаление не создаёт новых откатов ♥.

Атомарность и гонки: `_own_item(..., for_update=True)` блокирует строку `DownloadItem` через
`SELECT … FOR UPDATE` в `delete_item`, `retry` и `cancel`; проверки владельца/статуса выполняются после
блокировки, поэтому `DELETE`, `retry` и `cancel` сериализуются на одной строке. Параллельный `retry`, успевший
перевести `failed` в `queued` и закоммитить, заставляет `DELETE` вернуть `409` «Нельзя удалить активную
загрузку»; если `DELETE` заблокировал/удалил строку первым, `retry` получает `404`, а не `StaleDataError`/`500`.
`_delete_items` сначала удаляет `DownloadItem` (`WHERE id IN (...) AND user_id = ... RETURNING id`), затем по
фактически удалённым id удаляет `Job` и `PendingPlaylistAdd`, возвращая список удалённых id.

Для bulk clear `scope="failed"` выбираются id всех своих `failed`/`needs_review` с `FOR UPDATE` на строках
(Postgres перепроверяет status-predicate после ожидания блокировки), к ним применяется тот же helper удаления,
и считается только фактически удалённое. `scope="finished"` сохраняет прежний прямой `DELETE` с условиями
`done`/`cancelled` и исключением якорей `PendingPlaylistAdd`.

### 3. Схема БД и миграция

Схема не меняется, Alembic-миграция не нужна: новые запросы используют существующие таблицы и уже
объявленные внешние ключи (`pending_playlist_adds.download_item_id ON DELETE CASCADE`,
`import_items.download_item_id`/`mix_items.download_item_id ON DELETE SET NULL`). Явное удаление
`PendingPlaylistAdd` в helper делает поведение одинаковым независимо от того, включён ли каскад на уровне БД;
на PostgreSQL каскад также срабатывает. Индексы `ix_pending_playlist_adds_download_item_id`,
`ix_import_items_download_item_id`, `ix_mix_items_download_item_id`, `ix_jobs_payload_item_id` уже есть.

### 4. UI PWA

- `web/src/api/client.ts`:
  - `api.deleteDownload(id)` → `DELETE /api/downloads/items/{id}` (`OkOut`).
  - `api.clearDownloads(scope?)`: без аргумента отправляет прежний `POST /api/downloads/clear` без тела; при
    переданном scope — JSON `{"scope": ...}`.
- `web/src/pages/Downloads.tsx`:
  - у строки в статусах `failed`/`needs_review`/`cancelled` рядом с «Повторить» появляется `IconButton`
    `icon="trash"` с `aria-label`/`title` «Удалить»; `busy` блокирует действия строки;
  - после успешного удаления элемент убирается из `res.data`, показывается toast «Удалено»; ошибки
    показывает существующий `attempt`;
  - при `counts.problems > 0` над списком (рядом с фильтром) показывается кнопка «Очистить неуспешные (N)»:
    вызывает `api.clearDownloads('failed')`, показывает toast с количеством и убирает `failed`/`needs_review`
    из списка.
- `web/src/pages/DownloadDetail.tsx`:
  - для `failed`/`needs_review`/`cancelled` показывается кнопка «Удалить» (`variant="danger"`, иконка
    `trash`); после успеха — toast «Удалено» и переход на `/downloads`;
  - после успешного удаления SSE-обработчик больше не обновляет удалённый элемент (флаг/размонтирование при
    переходе), `DownloadItemOut` не меняется.
- Вёрстка мобильная: кнопки — существующие `IconButton`/`Button`, иконка `trash` уже есть в
  `web/src/components/Icon.tsx`; aria-label/тексты на русском.

### 5. Обратная совместимость и capabilities

- Старые Android/PWA не знают новый endpoint и не вызывают его; существующие поля `DownloadItemOut`, статусы,
  SSE и `POST /api/downloads/clear` без параметра работают как раньше.
- Capability в `/healthz.capabilities` не добавляется: PWA и Hub обновляются одним релизом (один origin), а
  старый клиент не должен получать новые контролы, которых нет на старом Hub; новый endpoint не является
  опциональной интеграцией с внешним сервисом. При необходимости старый клиент просто не показывает удаление.

### 6. Тесты, проверка и откат

- Hub: новые тесты в `hub/tests/test_downloads_delete.py`: удаление `failed`/`needs_review`/`cancelled`
  (200, запись исчезла, `GET` → 404, Job удалена, `PendingPlaylistAdd` удалён); удаление активной и `done` →
  `409` с русским detail; чужая/несуществующая → `404`; bulk `{"scope":"failed"}` удаляет только свои
  `failed`/`needs_review` и не трогает `done`/`cancelled`/активные/чужие; старый clear без тела удаляет
  `done`/`cancelled` как раньше; трек/библиотека сохраняются; `ImportItem`/`MixItem` получают
  `download_item_id = NULL`, импорт и микс читаются через API. Прогон существующих
  `test_security_downloads.py`, `test_flow.py`, `test_download_playlists.py`, `test_imports.py`,
  `test_mixes.py` и полный pytest.
- PWA: unit-тест в `web/src/api/client.test.ts` на `DELETE` и `clearDownloads` со scope/без scope;
  `npm run typecheck`, `npm run build`, `npm run test`.
- Гейты: `cd hub && uv run pyright`, `uv run ruff check`, `uv run ruff format --check`,
  `TEST_DATABASE_URL=... uv run pytest -q -n 4`, `openspec validate allow-delete-failed-downloads --strict`.
- Откат: изменения обратимы без миграции — достаточно вернуть прежние `hub/app/api/downloads.py`,
  `hub/app/api/schemas.py`, `web/src/api/client.ts`, `web/src/pages/Downloads.tsx`,
  `web/src/pages/DownloadDetail.tsx` и документацию. Удалённые записи восстановлению не подлежат (это
  осознанное удаление пользователем), но схема и данные библиотеки/импортов/миксов не меняются.
