## Context

См. `proposal.md — Why`. Сейчас `embedder` хранит векторы и очередь в собственной SQLite-БД (`items`: статусы `queued`/`running`/`done`/`error`, `vector` как float32 BLOB), а Hub обращается к `/embed`, `/similarity`, `/vectors`, `/text` и `/v2/*` (`hub/app/mixes/embedder.py`). `docker-compose.yml` поднимает `postgres:17` и отдельный сервис `embedder` (порт 8090 только в compose-сети, GPU, volume `embedder-data` под SQLite). Модель `MuQ-MuLan-large` даёт вектор размерности 512 (`embedder/app/models.py`), `FakeModel` в тестах — 32; геометрия v2 — центрированные residuals, weighted facets до 5 и негативы (`embedder/app/geometry.py`).

Фаза 0–1 этого change'а выполнена: `skip_specs` снят, добавлены delta-спеки `recommendations` и `system`, зависимости/владелец и результаты исследования зафиксированы ниже. Код приложения, миграции и тесты в фазе 0–1 не менялись.

## Goals / Non-Goals

**Goals:**
- Долговременное хранение векторов в Postgres (pgvector), переживающее рестарт.
- Сделать embedder stateless по хранению (счётчик/энкодер остаётся).
- Сохранить смысл рекомендаций; изменить только место хранения.

**Non-Goals:**
- Не менять алгоритм вкуса по смыслу.
- Не блокировать `navidrome-migration-*`.
- Не строить новый сервис.
- Не мигрировать существующие векторы из SQLite: они пересчитываются бэкфиллом.

## Decisions

### 1. Владелец и зависимость (0.2)

Владелец звуковых векторов, таблиц `embedding_spaces`/`embeddings`, геометрии вкуса и SQL-запросов похожести — домен `recommendations` (`hub/app/mixes/*`, `taste_*`, `wave`, smart shuffle). Очередь наполнения векторов — Hub (`jobs`: Postgres-таблица `jobs`, `enqueue` + `@handler`, `job kind embedding_backfill`). `embedder` — stateless-вычислитель без БД, очереди и постоянного хранения векторов.

Зависимости change'а: `1-postgres` (инстанс Postgres и базовые миграции, Alembic; расширение `vector` создаёт этот change в задаче 2.1), `2-storage` (presigned URL/`/api/media/blob/<sha256>` и hot-cache для чтения аудио embedder'ом), `3-catalog` (`uid` трека и каталожные префиксы `dz:…`). Все три change'а из серии `navidrome-migration-*` уже заархивированы в `openspec/changes/archive/`; их зависимости считаются выполненными. Этот change не входит в серию и не блокирует этапы 0–7.

### 2. Схема

`embedding_spaces(id, model, geometry_version, active_revision_id, snapshot_digest, state, created_at, updated_at)` с `UNIQUE(model, geometry_version)`; `geometry_version` бампается только при несовместимом изменении геометрии (расширение `vector` создаётся нефатально: при недоступности таблицы не создаются, звуковой признак деградирует до `sim: null`). `space_id` — неизменяемая идентичность (model + geometry_version); `active_revision_id` указывает на опубликованный снимок, `snapshot_digest` — sha256 по длинам/ключам/float32-векторам активной ревизии, используется для 409 `stale_space`.

Ревизии и строки: `embedding_revisions(id PK, space_id FK→embedding_spaces.id, state, snapshot_digest, created_at, published_at)` (partial unique indexes: одна `active` и одна `pending` ревизия на пространство); `embeddings(revision_id FK→embedding_revisions.id, key, track_uid, blob_sha256, model, vector, updated_at)` с `PRIMARY KEY(revision_id, key)`, где `key` — сырой ключ embedder (`dz:…`, `lib:<uid>`), `track_uid` заполняется для `lib:<uid>`, NULL для `dz:`. Запись идёт в `pending`-ревизию (copy-on-write от активной), активная ревизия и её digest не меняются до публикации; потребители читают только строки `active_revision_id`. Публикация одной транзакцией переводит старую ревизию в `superseded`, pending → `active` и обновляет `embedding_spaces.active_revision_id/snapshot_digest/state`. `embedding_failures(space_id FK, key, model, blob_sha256, error, created_at, updated_at)` с PK `(space_id, key)` хранит permanent-ошибки ключа и исключает их из повторов, пока модель и содержимое blob не изменились. Индекс — btree `(revision_id, key)` для exact-выборок; HNSW/IVFFlat — только по решению из раздела 7 (для всего пространства, не для `sim` по списку кандидатов). Переключение активной ревизии/`snapshot_digest` атомарно в одной транзакции; частичный сбой оставляет активной предыдущую ревизию. При записи SQL-похожести и `vectors_v2` остаточные векторы около среднего (норма residual ≤ `1e-6`) считаются отсутствующими, а не отдают NaN в `FiniteFloat`-валидацию.

### 3. pgvector на целевой версии Postgres (1.1)

- Целевой Postgres — 17 (`docker-compose.yml`: `postgres:17`). Проверка локального `weaver-test-pg` (`postgres:17`, PostgreSQL 17.12, aarch64): `pg_available_extensions` **не содержит** `vector` — стоковый образ расширение не поставляет, `CREATE EXTENSION vector` без него невозможен.
- pgvector 1.0.0 (выпущен 2026-12-08) поддерживает Postgres 15+ (в 1.0.0 убрана поддержка PG 13/14); для PG 17 доступны образы `pgvector/pgvector:pg17` и `pgvector/pgvector:1.0.0-pg17` (Docker Hub, проверено). В изолированном временном контейнере `pgvector/pgvector:pg17` (PostgreSQL 17.12, aarch64, стенд не затрагивался) `CREATE EXTENSION vector` успешен, `extversion = 1.0.0`.
- Решение по установке: для `docker-compose` заменить образ Postgres на `pgvector/pgvector:pg17` (тот же major 17, данные совместимы) либо установить расширение в внешний Postgres; миграция фазы 2.1 создаёт `vector` нефатально (проверка `pg_available_extensions`/savepoint; если расширения нет — таблицы не создаются, рекомендации деградируют до `sim: null`, `alembic upgrade head` не падает).
- Лимиты размерности: тип `vector` хранит до 16 000 измерений, `halfvec` — до 16 000; индексы HNSW/IVFFlat для `vector` — до 2 000 измерений, для `halfvec` — до 4 000. Наша модель — 512 измерений, в лимиты индексов укладывается с запасом; `MAX_DIM=4096` в embedder не должен становиться размером индексируемой колонки без проверки (при размерности >2000 — `halfvec` или только exact scan).
- Хранение: `vector(512)` занимает `4*512+8 = 2056` байт; замер на 10 000 строк показал таблицу `embeddings` ~28 МБ (с ключами и первичным индексом), HNSW/IVFFlat-индекс при параметрах по умолчанию — ~26 МБ. Оценка: 10k строк ~21 МБ векторов (~28 МБ таблица), 50k ~104 МБ (~140 МБ таблица), 200k ~415 МБ. Для `vector` с косинусной дистанцией `NULL` и нулевые векторы не индексируются — нулевые residuals остаются вне индекса, как в текущей геометрии.
- Замечание по версии PG: pgvector 1.0.0 требует Postgres 17.3+ при сборке на старых 17.0–17.2 (у нас 17.12); в 1.0.0 включены iterative index scans по умолчанию и `probes = sqrt(lists)` для IVFFlat — это учитывается в замерах раздела 7.

### 4. Объём и скорость текущих запросов, целевые бюджеты (1.2)

Ограничения из кода:
- `embedder`: модель 512 (тестовая 32), `MAX_ITEMS = 5000` на запрос; stateless-контракт — `POST /v2/compute` (ранее `/embed`, `/similarity`, `/vectors`, `/v2/*`).
- «Микс дня»: в `similarity` отправляются `EMBED_CANDIDATES = 300` кандидатов (`build.py`), профиль ограничен `source_weights` — до 5000 positive и 5000 negative, facets до 5; ожидание новых векторов `mix_embed_wait_s = 180` с опросом раз в `mix_poll_s = 5`; на каждой сборке сейчас дополнительно отправляется `library_items()` (все треки библиотеки; лишнее — `Store.enqueue` пропускает известные).
- «Моя волна»: `EMBED_NEW = 60` новых превью за refill, `VECTORS_TOP = 80` для центров сессии; smart shuffle: `CENTER_MAX = 200`; `/text`: `limit <= 500`; `MAX_DIM = 4096` в геометрии.
- Очередь и векторы сейчас — одна SQLite-таблица `items` в сервисе embedder; ключ — `lib:<uid>` или `dz:<id>`, `vector` — float32 BLOB (2048 байт на 512-мерный вектор).

Замеры (синтетика 512 измерений, кластерная структура близкая к 5 facets, numpy 2.6.0 на aarch64; pgvector/pgvector:pg17 1.0.0, PostgreSQL 17.12; это ориентир, не продовый корпус):

| Операция | Замер |
|---|---|
| v2 similarity: 300 кандидатов × 3 facet-центра × 200 негативов (numpy, без HTTP/SQLite) | медиана 0.52 мс |
| v2 profile (k-means facets) | 500 позитивов — 6.6 мс; 1500 — 28 мс; 5000 — 96 мс |
| exact top-50 по всему пространству, 10k × 512 (numpy) | 1.8 мс |
| exact top-50 по всему пространству, 50k × 512 (numpy) | 7.2 мс |
| exact SQL `ORDER BY vec <=> q LIMIT 50`, 10k × 512, seq scan (pgvector) | 17.4 мс (прогрев) |
| HNSW (m=16, ef_construction=64), 10k: build / индекс / запрос | 3.9 с / 26 МБ / 1.6–1.8 мс |
| IVFFlat (lists=10), 10k: build / индекс / запрос | 0.25 с / 26 МБ / 0.5–17 мс |

Вывод: текущие запросы похожести ограничены списками ключей (≤5000), а не полным перебором всей библиотеки; на 10–50k векторов exact-выборка укладывается в десятки миллисекунд, узкое место — ожидание GPU/embedder и HTTP, а не SQL. Целевые бюджеты (сервер Hub, p95, без учёта холодного старта GPU):
- `similarity`/`vectors` по списку ключей (≤5000): server-side SQL ≤ 50 мс, API-вызов (включая сеть) ≤ 100 мс;
- `profile` (facets) при типичном профиле 500–1500 треков: ≤ 300 мс; при 5000: ≤ 500 мс;
- поиск top-K по всему пространству: exact ≤ 100 мс на 10k и ≤ 250 мс на 50k; при превышении — HNSW-путь ≤ 50 мс;
- сборка микса/волны: не хуже текущей, `mix_embed_wait_s` (180 с) и `wave_wait_s` (8 с) не увеличиваются; бэкфилл идёт фоном и не блокирует пользовательские запросы.
- Бэкфилл: ориентир производительности GPU-модели ~14 песен/с (комментарий `EMBEDDER_BATCH`/README); 10k треков — ~12 мин GPU-времени, 50k — ~1 ч; очередь Hub батчами (см. раздел 6) с фоновым приоритетом.

### 5. Деградация и fallback без pgvector (1.3)

Отдельного постоянного fallback-хранилища (вторая SQLite-БД, in-process store или dual-write) **не вводим**. Если расширение `vector`/таблицы отсутствуют или недоступны, звуковой признак отключается: `sim` остаётся `nullable`, рекомендации, «Микс дня», «Моя волна» и smart shuffle работают без звукового сходства (`sim: null`), ошибка не прерывает сборку; административная карта вкуса возвращает `available: false` с причиной `pgvector_unavailable`, остальные отчёты работают. Это уже соответствует базовому требованию `recommendations: Работа без embedder` и расширено delta-спекой (pgvector/пустое/устаревшее пространство). Причина решения: второе хранилище вернуло бы состояние вне Postgres и нарушило бы воспроизводимость и единственного владельца (`recommendations`); ценность звукового признака опциональна. `migration` с расширением нефатальна; `embedding_backfill` при недоступном pgvector завершается без шторма ретраев (PermanentError/пропуск), а на время перехода откат — вернуть код к in-process SQLite-хранилищу embedder и пересчитать векторы бэкфиллом (не runtime-fallback и не перенос данных).

### 6. Очередь векторов в Hub и граница транзакции записи (1.4)

- Очередь переносится в существующую очередь Hub: `jobs` (Postgres) + `enqueue()` + `@handler("embedding_backfill")`; обработчик регистрируется рядом с `mix_build`/`import_*` в домене `recommendations` (новый модуль, например `hub/app/mixes/embedding_store.py`/`embedding_jobs.py` — имя модуля не контракт). Job kind стабильный: `embedding_backfill`. Payload: пространство/модель/`geometry_version`, список ключей или режим сканирования отсутствующих, размер батча; задания батчируются (ориентир ≤64 ключей или ограничение по времени), чтобы не занимать воркер на минуты; если работа осталась — обработчик ставит следующее задание (continuation). Приоритет фоновый (`< 0`, рядом с `PRIORITY_IMPORT`), чтобы не отбирать последний слот у пользовательских запросов; дедупликация queued-заданий по kind/space/key — как у `mix_sync`/`download_item`.
- Пользовательские пути (`mix`, `wave`, `smart`, `taste_*`) не ждут бэкфилл: при отсутствии вектора кандидат получает `sim: null`, а недостающие ключи ставятся в `embedding_backfill` (для микса/волны/смарта — небольшие пачки, как сейчас `EMBED_NEW=60`/`CENTER_MAX=200`). `mix_build` сохраняет ограниченное ожидание `mix_embed_wait_s`.
- `embedder` **не хранит** ни очередь, ни векторы. Фактический stateless-контракт: `POST /v2/compute` (пачка `{"items": [{key, url|path}]}` → `{"model", "dim", "results": {key: {"vector", "seconds"}}, "rejected": [{key, error}]}`), `POST /text` (текст → вектор) и `GET /healthz`; store-backed маршруты (`POST /embed` deprecated, `GET /embed/{key}`, `/similarity`, `/vectors`, `/v2/profile|similarity|vectors|project|shadow`) возвращают 410. Семантику store-backed путей в Hub на время перехода сохраняют `mixes/vector_store.py` и `mixes/embedding_jobs.py` (`embedding_status`, `nearest_text_vector`, `profile_v2`/`similarity_v2`/`vectors_v2`/`project_v2`, `shadow_sound`). Проверка фазы 3 — отсутствие SQLite-файла/таблицы `items` в образе и отсутствие соединения embedder с Postgres.
- Граница транзакции записи:
  1. Очередь сама ведёт статусы job в своих коротких транзакциях (`_claim`, `_finish`).
  2. Вычисление вектора — HTTP-вызов embedder (скачивание/декодирование/GPU) **вне транзакции и вне сессии БД**: никаких открытых транзакций и блокировок на время медленного вызова; таймаут HTTP ограничен.
  3. Запись каждого готового вектора/батча — короткая отдельная транзакция в `pending`-ревизию пространства (`ensure_pending_revision` копирует активную ревизию при создании; `INSERT ... ON CONFLICT (revision_id, key) DO UPDATE`) с `blob_sha256`, `model`, `updated_at`. Идемпотентность — по `(key, blob_sha256, model)`, не по URL (presigned URL меняется) и не по `revision_id`/`space_id`; повторная запись не создаёт новое пространство и не плодит ряды. Активная ревизия до публикации не меняется, поэтому потребители не видят частичных записей.
  4. Создание/чтение `embedding_spaces` и `embedding_revisions` — короткие транзакции; `snapshot_digest` и переключение активной ревизии (`active_revision_id`, state ревизий) публикуются **атомарно одной транзакцией** только после успешной записи всех нужных векторов ревизии. Частичный сбой (транзиентная ошибка embedder/БД на части ключей) оставляет активной предыдущую ревизию и не публикует частичную; повторный запуск переиспользует `pending`-ревизию и закоммиченные ряды (upsert идемпотентен), незакоммиченное откатывается. Permanent-ошибка одного ключа (например HTTP 410/404, отсутствующий файл/превью, `url must be http(s)`) записывается в `embedding_failures`, не блокирует остальные ключи и не ретраится бесконечно (исключается из выбора работы/enqueue/сканирования, пока модель и `blob_sha256` те же); остальные векторы обрабатываются, публикуются, и при остатке ставится continuation. Транзиентные ошибки (например HTTP 5xx/429, сетевые) по-прежнему возвращают задачу в ретрай с backoff.
  5. Потребители пиннят `space_id` и `snapshot_digest` (профиль/сессия) на время расчёта и читают только строки активной ревизии; при смене снимка получают `EmbedderSpaceExpired` (409 `stale_space`, `{"detail": {"code": "stale_space", "space_id", "model"}}`), пересобирают профиль один раз и не смешивают координаты. Ошибки API — JSON `{"detail": "<русское сообщение>"}`; ошибки фоновой задачи ретраятся очередью с backoff до `max_attempts`, `PermanentError` — без ретраев; частичный сбой логируется.

### 7. Exact scan против ANN: выбор и tolerance parity (1.5)

Замеры pgvector 1.0.0 на 10k × 512 (точный seq scan vs индексы) и recall@50:

| Путь | Задержка запроса | recall@50 | Комментарий |
|---|---|---|---|
| exact seq scan | 17.4 мс | 1.00 | полный перебор 10k, без индекса |
| HNSW `ef_search=40` | 1.6 мс | 0.90 (45/50) | build 3.9 с, 26 МБ |
| HNSW `ef_search=100` | 1.8 мс | 0.98 (49/50) | build 3.9 с, 26 МБ |
| IVFFlat `lists=10, probes=1` | 0.5 мс | 0.38 (19/50) | build 0.25 с; нужны данные для обучения |
| IVFFlat `lists=10, probes=3` | 0.8 мс | 0.70 (35/50) | default probes в 1.0.0 = sqrt(lists) |
| IVFFlat `lists=10, probes=10` | 17.2 мс | 1.00 (50/50) | сканирует все списки, выгоды нет |

Сравнение float32-значений pgvector (`1 - (vec <=> q)`) с float64 numpy-косинусом на тех же top-50: max abs diff `2.9e-7`, среднее `7.6e-8`.

**Выбор:** основной путь `sim`, профилей и рекомендаций — **exact scan** в SQL по `space_id` и явному списку ключей (`key = ANY(...)`), с btree-индексом `(space_id, key)` и без ANN-индекса для этих запросов. Причины: запросы и так ограничены списками ключей (≤5000 кандидатов/профиля/негативов, facets ≤5), exact scan не зависит от размера всей библиотеки, даёт полный parity без потери recall и укладывается в бюджеты 1.2; ANN на таких выборках не даёт выигрыша, а на полном пространстве при 10k HNSW экономит ~15 мс, но теряет 2–10 % recall. HNSW (`m=16, ef_construction=64`, `ef_search=100`, при необходимости iterative scan) допускается только как отдельный путь для поиска по **всему** пространству без списка ключей (`/text`, подбор ближайших соседей) и только при превышении порога (ориентир: >100k векторов или p95 exact > 50 мс), с exact fallback. IVFFlat отклонён: требует данных для обучения, нестабильный recall при малом числе probes и фактически превращается в exact при `probes = lists`. Индекс HNSW создаётся после наполнения/на пустой таблице допустим (в отличие от IVFFlat); при размерности >2000 — `halfvec` или отказ от индекса.

**Tolerance parity-теста:**
- Exact SQL против прежнего in-process расчёта: абсолютная разница каждого `sim`/косинуса/`pos`/`neg` ≤ `1e-4` (наблюдаемое расхождение float32 против float64 — <3e-7, запас на центрирование, нормализацию и агрегацию). Порядок ключей с разницей score > `1e-4` должен совпадать детерминированно; пары с разницей ≤ `1e-4` считаются ничьей и могут переставляться. `missing`-множества MUST совпадать точно; `space_id`/`model`/`geometry_version` и `snapshot_digest` — точно (без tolerance).
- Если позже включается HNSW-путь для всего пространства: `recall@50 ≥ 0.95` при `ef_search ≥ 100` (на 10k получено 0.98), абсолютная разница score против exact ≤ `0.01`, p95 ≤ 50 мс; при невыполнении — поднять `ef_search`/включить iterative scan или вернуться на exact.
- Parity-тест на фикстурах: сравнивать top-k и scores для v1 и v2 (facets, negatives, отсутствующие ключи) с указанными допусками; тест деградации — при отсутствии `vector`/пространства `sim is None` и сборка не падает.

### 8. Stateless embedder

Embedder stateless: `POST /v2/compute` принимает пачку `{"items": [{key, url|path}]}` и возвращает `{"model", "dim", "results": {key: {"vector": [float], "seconds": float}}, "rejected": [{key, error}]}`; `POST /text` — stateless текст → вектор; `GET /healthz` — состояние. Hub-обёртка `vector_store.text_nearest` вызывает `EmbedderClient.text_vector` (`POST /text`) и ищет ближайшие ключи активной ревизии (`nearest_text_vector`); при старте Hub с настроенным embedder и доступным pgvector `embedding_jobs.startup_backfill()` ставит библиотечный `embedding_backfill` (режим `missing`). Запись/чтение векторов — в Postgres. Очередь — Hub job kind `embedding_backfill`; `/v2/profile|similarity|vectors|project` и `/v2/shadow`, `/similarity`, `/vectors`, `/text`, `/embed/{key}` — контракт Hub/store (`mixes/vector_store.py`, `mixes/embedding_jobs.py`); embedder на store-backed маршрутах (`POST /embed`, `GET /embed/{key}`, `/similarity`, `/vectors`, `/v2/*`, `/v2/shadow`) отвечает 410. Владелец store-backed путей на время перехода — Hub (`recommendations`); embedder не читает хранилище. Idempotency key — `(key, blob_sha256, model)`, не URL и не `space_id`: presigned URL меняется на каждый вызов, а digest зависит от самих записей. Ошибки — русский `detail`, ретрай с backoff, частичный сбой не публикует revision.

## Risks / Trade-offs

- [ANN меняет результаты] → основной путь exact scan; HNSW только для полного пространства с recall-порогом и exact fallback; tolerance зафиксирован в разделе 7.
- [Дублирование v1/v2] → переходный период ограничен; store-backed пути обслуживает Hub.
- [pgvector недоступен] → нефатальная миграция и деградация без звукового признака (`sim: null`).
- [Образ `postgres:17` без расширения] → перейти на `pgvector/pgvector:pg17` или установить расширение во внешнем Postgres; в тестовой среде расширение должно быть доступно (иначе тесты деградации/миграции проверяют ветку без `vector`).
- [Долгий GPU-бэкфилл] → батчи, фоновый приоритет, continuation-задания, идемпотентный upsert; пользовательские запросы не ждут бэкфилл.

## Migration Plan

1. (Выполнено) Снять `skip_specs`, добавить delta-спеки `recommendations` и `system`; зафиксировать зависимости/владельца и результаты исследования 1.1–1.5.
2. Добавить нефатальную миграцию `vector`/таблиц и btree-индекс; проверить `alembic upgrade head`/downgrade и ветку без расширения; при необходимости — образ `pgvector/pgvector:pg17`.
   - **Откат после merge-миграции:** голова `m4a7d2e9c1b3` — merge двух веток (`l2b9a5f7d1c6` и `l2b9c5f7d1e6`), поэтому `alembic downgrade -1` даёт `Ambiguous walk`. Линеаризовать историю нельзя (ветка `add-instance-settings-admin` уже в архиве). Точная команда полного отката обеих веток к общей базе: `cd hub && alembic downgrade k1a8f4e6c0b5` (затем `alembic upgrade head` для возврата). Branch labels у обеих веток не заданы, поэтому откат одной embedding-ветки без затрагивания instance-settings выполняется явным target-ревизией её down_revision (`alembic downgrade k1a8f4e6c0b5` затрагивает обе ветки; точечный шаг — только по явной ревизии с проверкой `alembic current`). На пустой БД проверяется `upgrade head` → `downgrade k1a8f4e6c0b5` → `upgrade head`. Это покрыто тестом `test_migration_upgrade_downgrade_upgrade_roundtrip`.
   - **Расширение `vector` при downgrade:** `DROP EXTENSION vector` в `l2b9a5f7d1c6` не выполняется безусловно: расширение может быть установлено внешним администратором и использоваться вне этого change. Миграция при создании расширения ставит маркер `COMMENT ON EXTENSION vector IS 'homemusic:created-by-l2b9a5f7d1c6'`; downgrade удаляет расширение только при наличии этого маркера (created-by-us), внешнее расширение остаётся на месте (таблицы `embedding_*` удаляются всегда).
3. Реализовать хранилище и `embedding_backfill` в Hub (`recommendations`): очередь `jobs`, идемпотентный upsert, атомарная публикация `snapshot_digest`, границы транзакций из раздела 6.
4. Перевести embedder в stateless-режим (удалить SQLite-очередь/хранение; фактические маршруты — `POST /v2/compute`, `POST /text`, `/healthz`; store-backed пути отвечают 410) и перевести профили/миксы/волну/смарт на SQL-похожесть; контракты `/v2/*` и переходных внутренних путей сохранить в Hub (`vector_store.py`/`embedding_jobs.py`).
5. Пересчитать векторы бэкфиллом (не миграция данных), прогнать parity-тесты с tolerance из раздела 7 и деградацию без pgvector.
6. Откат — вернуть код к in-process SQLite-хранилищу embedder; векторы пересчитываются бэкфиллом. Обратная совместимость контрактов проверена внутри Hub: `vector_store.py`/`embedding_jobs.py` сохраняют семантику `/v2/*` (`profile`, `similarity`, `vectors`, `project`, `shadow`) и внутренних `/text`, `/embed/{key}`, `/similarity`, `/vectors`; v1-похожесть считается точным SQL-сканом с tolerance 1e-4.

## Open Questions

Нет открытых вопросов по фазе 0–1: exact scan выбран основным, HNSW — условный путь для всего пространства, tolerance зафиксирован. Порог включения HNSW (>100k или p95 exact > 50 мс) уточняется по замерам на реальном корпусе в фазе 2–5.

### 9. Исправления по валидации (блокеры)

- **Атомарность ревизии:** `embedding_revisions` + pending copy-on-write, активная ревизия и `snapshot_digest` переключаются одной транзакцией; потребители (`similarity_v1/v2`, `profile_v2`, `vectors_v1/v2`, `project_v2`, `embedding_status`, `nearest_text_vector`, `shadow_sound`) читают только `active_revision_id`. Частичный сбой и незавершённая ревизия оставляют прежние значения и digest; после успеха переключение атомарно; устаревший профиль/ревизия получают `EmbedderSpaceExpired` (409 `stale_space`), параллельная публикация сериализуется блокировкой строки пространства/ревизии (`FOR UPDATE`) и partial unique index.
- **Permanent-ошибки бэкфилла:** `embedding_failures` (per space/key/model/blob) + классификация ошибок (`is_permanent_error`); permanent ключ помечается и исключается из выбора работы/enqueue/сканирования, не блокирует остальные ключи; успешные векторы публикуются, continuation ставится; транзиентные ошибки по-прежнему ретраятся.
- **Read-only GET:** `taste_select.prepare(..., read_only=True)` и `maps.project(..., read_only=True)` не вызывают `enqueue_keys`/`ensure_space`/`notify`/INSERT; `GET /api/admin/users/{id}/taste`, `/taste/track`, `/taste/tracks`, `/taste/map` при отсутствующем/устаревшем пространстве возвращают деградацию (`stale_space`/`pgvector_unavailable`) без записи в БД. `settings_of(create=False)` убирает скрытый INSERT и у GET рекомендаций (`/api/mixes/today`, `/api/mixes/settings`, `/api/taste/onboarding`).
- **Прод-триггер бэкфилла:** `embedding_jobs.startup_backfill()` вызывается в `lifespan` Hub при `EMBEDDER_URL` и доступном pgvector, ставит один `embedding_backfill` режима `missing` (дедуп по space); Hub-обёртка `vector_store.text_nearest` + `EmbedderClient.text_vector` (`POST /text`) даёт text→vector→ближайшие ключи активной ревизии.
- **Near-mean:** SQL-фильтр residual по норме и `FiniteFloat`-проверки возвращают такие ключи как `missing`/`zero_residual`, а не NaN/`ValidationError`.
- **Откат:** документированная команда `alembic downgrade k1a8f4e6c0b5`; условное удаление `vector` только для созданного этой миграцией расширения (маркер в `COMMENT ON EXTENSION`).

## Sources

- pgvector README (установка, Postgres 15+, HNSW/IVFFlat, лимиты размерности, типы, параметры): https://github.com/pgvector/pgvector
- pgvector CHANGELOG (1.0.0 от 2026-12-08, поддержка Postgres 15+, изменения defaults): https://github.com/pgvector/pgvector/blob/master/CHANGELOG.md
- Образы pgvector для Postgres 17 (`pg17`, `1.0.0-pg17`): https://hub.docker.com/r/pgvector/pgvector/tags
- Локальная проверка: `weaver-test-pg` (`postgres:17`, PostgreSQL 17.12) — расширения `vector` нет; временный контейнер `pgvector/pgvector:pg17` — PostgreSQL 17.12, `vector 1.0.0`; замеры выполнены на синтетике 10k × 512, стенд не изменялся.
