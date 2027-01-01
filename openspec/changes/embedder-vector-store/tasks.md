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
