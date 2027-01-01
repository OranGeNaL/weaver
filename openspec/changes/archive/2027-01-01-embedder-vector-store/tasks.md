## 0. Рамки

- [x] 0.1 Снять `skip_specs` и добавить delta-спеки `recommendations` (деградация/`sim`) и `system` (карта вкуса) до начала реализации; проверить `openspec validate`.
- [x] 0.2 Зафиксировать зависимость от `1-postgres`/`2-storage`/`3-catalog` и владельца векторов — `recommendations`; проверить в proposal/design.

## 1. Исследование

- [x] 1.1 Проверить `pgvector` на целевой версии Postgres (установка, индексы, лимиты размерности); зафиксировать вывод в design.
- [x] 1.2 Замерить объём и скорость текущих запросов похожести embedder; определить целевые бюджеты.
- [x] 1.3 Решить, нужен ли fallback без pgvector; зафиксировать в design.
- [x] 1.4 Зафиксировать очередь векторов в Hub (`job kind` + `@handler`) и границу транзакции записи; проверить, что embedder не хранит очередь.
- [x] 1.5 Сравнить exact scan и ANN (HNSW/IVFFlat): recall, задержка, допустимая разница; зафиксировать tolerance для parity-теста.

## 2. Схема

- [x] 2.1 Добавить расширение `vector`, таблицы `embedding_spaces` (`model`, `geometry_version`, `snapshot_digest`, `UNIQUE(model, geometry_version)`) и `embeddings` (`space_id` FK, `key`, nullable `track_uid`, `blob_sha256`, `model`, `UNIQUE(space_id,key)`) и атомарную публикацию `snapshot_digest`; проверить `alembic upgrade head` и откат.
- [x] 2.2 Добавить индексы для поиска похожести; проверить план запроса.

## 3. Embedder и Hub

- [x] 3.1 Перевести embedder на stateless-режим: приём аудио/URL → возврат вектора (`POST /v2/compute`, пачка `items [{key, url|path}]`) и `POST /text`; store-backed маршруты отвечают 410; проверить контракт.
- [x] 3.2 (Hub/`recommendations`) Реализовать запись вектора и проверить, что повторная запись не создаёт новую `embedding_spaces` в Postgres и идемпотентность по `(key, blob_sha256, model)`; один ряд на `(space_id, key)`.
- [x] 3.3 (Hub/`recommendations`) Реализовать пересчёт/бэкфилл векторов (не миграцию) идемпотентно по `(key, blob_sha256, model)`; проверить возобновление после сбоя и частичный сбой.
- [x] 3.4 Сохранить `/v2/*` (`profile|similarity|vectors|project`) и внутренние `/text`, `/embed/{key}`, `/similarity`, `/vectors`, `/v2/shadow` внутри Hub (`vector_store.py`, `embedding_jobs.py`); владелец store-backed путей — Hub; embedder на `POST /embed`, `GET /embed/{key}`, `/similarity`, `/vectors`, `/v2/*`, `/v2/shadow` отвечает 410; Hub вызывает `POST /v2/compute`; проверить контракт Hub.

## 4. Рекомендации

- [x] 4.1 Перевести профили вкуса и похожесть на SQL-запросы; проверить parity на фикстурах с зафиксированным tolerance (exact или ANN).
- [x] 4.2 Проверить деградацию без embedder/pgvector: рекомендации работают без звукового признака.

## 5. Проверка

- [x] 5.1 Прогнать `pytest` и `ruff`; ожидается зелёный прогон.
- [x] 5.2 Проверить миграцию `upgrade`/`downgrade` и бэкфилл на тестовом наборе.
- [x] 5.3 Обновить README/ARCHITECTURE в части хранения векторов.
- [x] 5.4 Проверить обратную совместимость v1-endpoint'ов и откат на in-process-хранилище; зафиксировать в design.
- [x] 5.5 (Блокер 1) Pending-ревизии `embedding_revisions` + copy-on-write, атомарная публикация `snapshot_digest` одной транзакцией, чтение потребителями только активной ревизии, 409 `stale_space` для устаревшего профиля/ревизии; тесты частичного сбоя, атомарного переключения и параллельной публикации.
- [x] 5.6 (Блокер 2) Permanent-ошибки ключа в `embedding_failures`: плохой ключ не блокирует остальные, не крутит бесконечный retry, остальное публикуется/ставится continuation; транзиентные ошибки по-прежнему ретраятся; тесты.
- [x] 5.7 (Блокер 3) Read-only путь admin GET (`taste_select.prepare(..., read_only=True)`, `maps.project(..., read_only=True)`), без INSERT/UPDATE/enqueue при GET; `settings_of(create=False)` для GET рекомендаций; тесты со spy запросов.
- [x] 5.8 (Блокер 4) Документирована команда отката `alembic downgrade k1a8f4e6c0b5` (merge-голова `alembic downgrade -1` даёт Ambiguous walk), условное удаление `vector` только созданного миграцией расширения; тест миграционного roundtrip.
- [x] 5.9 (Доп.) Прод-триггер `embedding_jobs.startup_backfill()` в lifespan Hub и Hub-обёртка `vector_store.text_nearest` (`EmbedderClient.text_vector`, `POST /text`); тесты и описание в design/API.
- [x] 5.10 (Доп.) Защита `similarity_v2`/`vectors_v2` от NaN у вектора около среднего (missing/0 вместо `ValidationError`), восстановлены тесты геометрии/клиента/инсайтов и покрытие `health()`, смены model/dim между батчами, пустых/дублирующихся ключей.

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокеров).

**Круг 1 (2 советника, read-only):**
- Advisor A: FIX-FIRST — 1 блокер: admin GET (`/api/admin/users/{id}/taste`, `/taste/track`, `/taste/map`) через `taste_select/geometry_scores` вызывал `ensure_space` INSERT и `enqueue` INSERT, нарушая delta-спеку `system` «запросы MUST NOT изменять данные».
- Advisor B: FIX-FIRST — 2 блокера: (1) `upsert_embeddings` писал в тот же active `space_id`, `publish_space` обновлял только digest, поэтому при частичном сбое успешные строки становились видны в активном пространстве, а 409 `stale_space` не был реализован; (2) в бэкфилле постоянная ошибка одного ключа бросала RuntimeError без continuation и навсегда останавливала весь бэкфилл. Также отмечены: `alembic downgrade -1` с merge-головы падал Ambiguous walk и требовал точной команды; безусловный `DROP EXTENSION vector` в downgrade; отсутствие прод-триггера бэкфилла и Hub `POST /text`; near-mean NaN в `similarity_v2`; потеря части покрытия удалёнными тестами.

**Решение владельца:** исправить все четыре пункта в рамках change'а. Коммит `09080a9`:
- pending-revision copy-on-write: запись только в pending-ревизию, публикация одной блокируемой транзакцией переключает `active_revision_id`/`snapshot_digest`, читатели видят только опубликованное; `EmbedderSpaceExpired` → 409 `stale_space`; миграция `l2b9a5f7d1c6` дополнена таблицами ревизий/ошибок; тесты частичного сбоя/конкурентной публикации/переключения;
- `embedding_failures`: постоянные ошибки по ключу классифицируются и не блокируют остальные ключи/публикацию и не крутят бесконечный retry, транзиентные ретраятся, continuation/идемпотентность сохранены;
- read-only путь для insights/taste/map и GET рекомендаций (нет INSERT/UPDATE/enqueue), тесты со spy-проверкой отсутствия записей;
- задокументирована команда отката `alembic downgrade k1a8f4e6c0b5` (merge-голова не даёт `-1`), `DROP EXTENSION vector` условный;
- добавлены стартовый триггер бэкфилла, Hub-обёртка `POST /text`, защита от NaN при векторе ≈ mean, восстановлены/расширены тесты геометрии/клиента/insights.

**Re-check (независимый советник):** PASS. Подтверждено по цитатам: запись в pending-ревизию и атомарная публикация; 409 stale_space; permanent-ошибки в `embedding_failures` с дедупом и без бесконечного ретрая; GET-пути без записи (spy-тесты); миграция и документированный откат работают; гейты зелёные.

**Отклонено/понижено:** «удаление тестов старого HTTP-контракта — потеря покрытия» → заменено тестами `test_embedder_client.py` и SQL-тестами `test_vector_store.py` + восстановленным `test_embedder_geometry.py`; «merge-голова требует линеаризации» → линеаризация переписала бы архивную миграцию, вместо этого документирован точный target отката.

**Решения владельца:** (1) полный прогон с pgvector требует образа `pgvector/pgvector:pg17` — на стоковом Postgres 17 vector-тесты скипаются (98 skipped), в проверке воркера с pgvector-контейнером — 1242 passed / 74 skipped; CI/прод должен использовать pgvector-образ; (2) HNSW/ANN не вводится — exact scan достаточен по замерам (tolerance 1e-4), оптимизация полного скана на v2-запрос — P2; (3) очистка старых pending-ревизий/`embedding_failures` — P2 на будущее; (4) откат на in-process SQLite-хранилище embedder — план отката, не runtime-fallback.

**Доказательства:** `pyright` 0, `ruff check`/`format --check` чисто; на свежей БД без pgvector — **1218 passed / 98 skipped**; на `pgvector/pgvector:pg17` — **1242 passed / 74 skipped**; `alembic upgrade head` → `downgrade k1a8f4e6c0b5` → `upgrade head`; `openspec validate --strict` valid; embedder-тесты (stateless `/v2/compute`, 410 на store-backed) — 30 passed / 3 skipped в образе с ffmpeg (report воркера). Task ids: pass 1 — `task_e7a09d98010f`, `task_70d5579e1795`; fix — `task_dd212ec210cc` (`09080a9`); re-check — `task_4e250c9ec9b5`.

**Уверенность:** высокая. Изменило бы решение: скрытая мутация в GET или частично видимая pending-ревизия после публикации.

**Ростер:** oracle + reviewer (pass 1); независимый re-check после фикса; фолбэков не было.
