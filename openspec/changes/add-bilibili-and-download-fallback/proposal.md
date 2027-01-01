## Why

Сейчас прослушивание (`GET /api/listen`) ищет полный файл только среди streaming-источников (`sources.default`/`ru` и `download_fallback`), а Soulseek (`streams=False`) в этот порядок не входит: если обычные источники ничего не дали, пользователь сразу получает 30-секундное превью Deezer, хотя тот же файл может быть доступен download-only провайдером и уже умеет скачиваться в локальный кэш. Одновременно для части японских/редких релизов (например, `KISIDA KYODAN — 原子崩し`, полная версия ~208 с) публичные streaming-источники не дают полного трека, а на Bilibili есть неофициальные полные re-upload'ы, которые пользователь согласен использовать как бесплатный источник.

## What Changes

- **As-Is (текущее поведение):** `_resolve_deezer` перебирает `svc.provider_order(pq)` (без `download_fallback`), затем источники из `download_fallback`, отсутствующие в основном порядке; Soulseek в `sources` не входит и при прослушивании не пробуется, поэтому при неудаче всех источников выбирается Deezer preview. В `jobs/downloads.py` Soulseek при включённом `settings.soulseek_enabled` пробуется первым. Провайдер `bilibili` отсутствует, в `sources.default`/`ru` его нет.
- **Предлагаемое изменение 1 — download-only fallback для прослушивания:** если streaming-источники не дали пригодного файла, прослушивание пробует включённые download-only провайдеры (`streams=False`, в т.ч. Soulseek и новый Bilibili): ищет кандидата, скачивает его существующим механизмом локального кэша (`_downloads_only`/`_predownload`/`_fetch_local`) с ограничением времени и приоритетами, и стримит уже локальную копию. Только если ни streaming, ни download-only источник не дал пригодного файла (или скачивание не удалось/не уложилось в разумный таймаут), выбирается Deezer preview — и только при наличии `preview_url`. Порядок streaming-провайдеров (`provider_order`) не меняется; download-only кандидаты рассматриваются только как fallback после streaming-источников. `prefetch`/фон, `full_only`, `catalog_cache` выборов, отмена и приоритеты сохраняются; недоступный/медленный download-only провайдер не блокирует надолго фон и не ломает ответ.
- **Предлагаемое изменение 2 — провайдер Bilibili:** новый `hub/app/providers/bilibili.py`, реализующий `Provider` (`search`, `enrich`, `fetch`, `stream`, `aclose`): поиск через публичный web API Bilibili с egress-guard/allowlist, User-Agent/Referer, rate limit и кэшем; разбор результатов (BV id, title, uploader/author, duration, thumbnail, play count) и фильтрация по artist/title/длительности/ограничениям (не брать короткие клипы и тизеры; полный трек ~208 с проходит); `Candidate` с `provider="bilibili"`, `provider_id="BV..."`, `page_url=https://www.bilibili.com/video/BV...`. `fetch` — через существующий `yt-dlp` (извлечение аудио в совместимый с postcheck/импортом формат); потоковая отдача — через download-only режим (`streams=False`) и локальный кэш, чтобы не зависеть от нестабильных прямых DASH-URL с Referer. Конфиг `BilibiliCfg` в `config.py` (rate/таймауты/формат/лимиты, `enabled`/домены), регистрация в `services.py`, добавление `bilibili` в `sources.default`/`ru` в `config.example.yaml` и локальном `config.yaml` с явной пометкой о неофициальном контенте и ToS-риске.
- **Документация и спецификации:** обновить README/API docs и delta-спеки `catalog-acquisition` и `listening`: сценарий «источник только для скачивания → локальный стрим», «Bilibili как источник», ограничения/ToS. Без изменения схемы БД и без ломающих изменений API.

## Capabilities

### New Capabilities

(нет)

### Modified Capabilities

- `catalog-acquisition`: порядок источников и провайдеры — добавление Bilibili как бесплатного источника с ограничениями/ToS, правилами поиска, фильтрации, fetch и безопасностью; уточнение, что download-only провайдеры не меняют порядок streaming-источников.
- `listening`: подбор файла и потоковая отдача — download-only fallback после streaming-источников (включая Soulseek и Bilibili), локальный кэш и таймауты, откат на Deezer preview только при отсутствии пригодного файла и наличии `preview_url`.

## Impact

- **Код:** `hub/app/listen.py` (`_resolve_deezer`, `choose`, `open_media`, `_downloads_only`, `_predownload`, `_opens_bounded`, `_warm`/prefetch), `hub/app/providers/bilibili.py` (новый), `hub/app/config.py` (`BilibiliCfg`), `hub/app/services.py` (регистрация провайдера, `provider_order`), `hub/app/jobs/downloads.py` (совместимость с Bilibili и существующими download-only), `config.example.yaml`, локальный `config.yaml`, `README.md`, `hub/API.md`.
- **API:** контракт `GET /api/listen`, `/api/listen/stream`, `/api/listen/prefetch` и `/api/search*` сохраняется; новых обязательных полей и статусов нет, меняется только поведение выбора (раньше preview, теперь локальный full из download-only источника). `candidate_token` и `file:<provider>:<id>` работают для Bilibili через существующий механизм.
- **БД:** схема не меняется, Alembic-миграция не требуется; используются существующие `catalog_cache` и локальный кэш `DATA_DIR/cache/listen`.
- **Фоновые задачи:** prefetch/фон и `_predownload`/`_copies` учитывают download-only fallback с приоритетами foreground/background и ограничением времени; без новых потоков.
- **Клиенты:** PWA/Android получают `kind: "full"` с `provider: "bilibili"` или `"soulseek"` вместо preview, когда download-only источник смог отдать файл; контракт ответа не ломается, UI-подписи/подсказки о ToS Bilibili обновляются в документации.
- **Проверка:** unit/integration тесты в `hub/tests` с фейковым download-only провайдером/моком Soulseek и моком Bilibili (без сети), тесты парсинга/фильтрации/fetch/stream; живые проверки Bilibili по запросам `KISIDA KYODAN 原子崩し`, `Melt Downer`, `岸田教団` — отдельным отчётом/в задачах с маркером `network`; `openspec validate --strict`, `ruff`, `pytest`, `council-validate`.
- **Обратная совместимость:** существующие streaming-источники и их порядок не меняются; при отключённом Bilibili/Soulseek поведение остаётся прежним; preview-откат сохраняется, если `preview_url` отсутствует — возвращаются прежние `404`/`502` по правилам.
