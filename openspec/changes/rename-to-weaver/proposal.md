## Why

Проект всё ещё использует прежний бренд (шаблон `[Hh]ome ?[Mm]usic`, регистр нечувствителен) в интерфейсе, конфигурации, Docker-инфраструктуре, тегах файлов, HTTP-заголовках, именах пакетов, Android-контракте и документации. Владелец принял решение о полном ребрендинге на `weaver` без legacy-алиасов: после изменения `rg -i '[Hh]ome ?[Mm]usic|[Hh]omemusic'` по отслеживаемым файлам репозитория (кроме `.git`, `node_modules`, `.venv`, `__pycache__`) должен давать ноль совпадений.

## What Changes

- Заменить отображаемый бренд (прежнее название вида `[Hh]ome ?[Mm]usic` и `[Hh]ome [Mm]usic`) на `Weaver` во всех UI-строках, письмах, промпте ассистента, FastAPI title, README/ARCHITECTURE, OpenSpec-документации, `config.example.yaml`, `hub/API.md`, web/admin/embedder и комментариях/докстрингах.
- Заменить идентификаторы в нижнем регистре (прежнее имя `[Hh]omemusic`) на `weaver`: Docker Compose project/container/image names (`weaver`, `weaver_*`, `weaver-hub:local`, `weaver-embedder:local`), S3 bucket default `weaver`, имена Python-пакетов `weaver-hub`/`weaver-embedder`, npm-пакеты `weaver-web`/`weaver-admin`, IndexedDB `weaver-share`, scratch DB `weaver_restore_check`, vite build id `weaver-build-id`, mock plugin id, временные каталоги/префиксы, ветка `weaver`, имена файлов Android-релиза `Weaver-*.apk`.
- **BREAKING** Заменить пользовательские теги вида `<ПРЕЖНИЙ_БРЕНД>_*` на `WEAVER_*` в экспортируемых файлах и ключи результата чтения тегов `<прежний_бренд>_track_id`/`<прежний_бренд>_album_id` на `weaver_track_id`/`weaver_album_id`; старые теги больше не читаются и не пишутся.
- **BREAKING** Заменить HTTP-заголовки прослушивания вида `X-<ПрежнийБренд>-Prefetch`, `X-<ПрежнийБренд>-Variant`, `X-<ПрежнийБренд>-Listen-Kind` на `X-Weaver-Prefetch`, `X-Weaver-Variant`, `X-Weaver-Listen-Kind` без поддержки старых имён.
- **BREAKING** Заменить Android-контракт: bridge `<ПрежнийБренд>Android` → `WeaverAndroid`, User-Agent `<ПрежнийБренд>Android/<version>` → `WeaverAndroid/<version>`, applicationId `app.<прежний_бренд>` → `app.weaver`, Gradle-варианты/задачи `<ПрежнийБренд>` → `Weaver` (`testWeaverDebugUnitTest`, `assembleWeaverRelease`, `weaverRelease`, `writeWeaverDeltaClasspath`), путь вывода APK и шаблон имени `Weaver-\d+\.\d+\.\d+-\d+\.apk`.
- **BREAKING** Заменить семена digest'ов: `<прежний_бренд>-centered-v2` → `weaver-centered-v2` в embedder и `<прежний_бренд>-embedding-snapshot-v1` → `weaver-embedding-snapshot-v1` в Hub, что инвалидирует существующие векторы/embedding-пространства и требует бэкфилла.
- Заменить строковый маркер расширения `<прежний_бренд>:created-by-l2b9a5f7d1c6` на `weaver:created-by-l2b9a5f7d1c6` в существующей Alembic-миграции без изменения схемы БД и без новой ревизии.
- Перегенерировать lock-файлы после переименования пакетов: `hub/uv.lock`, `embedder/uv.lock`, `web/package-lock.json`, `admin/package-lock.json`.
- Не трогать `.git`, `node_modules`, `.venv`, `__pycache__`, локальные gitignored `.env` и `config.yaml` (их обновляет координатор для локального инстанса).
- Не менять cookie `hm_session` и прочие не попадающие под шаблон `hm-*`/`hm_*` идентификаторы: это отдельная граница ребрендинга.

## Capabilities

### New Capabilities

Нет.

### Modified Capabilities

- `system`: меняется контракт Android-моста и User-Agent (`<ПрежнийБренд>Android` → `WeaverAndroid`), а также трактовка имени APK в раздаче обновлений; бренд в описании домена обновляется при архивации.
- `listening`: меняются имена HTTP-заголовков прослушивания (`X-<ПрежнийБренд>-Variant` → `X-Weaver-Variant`, `X-<ПрежнийБренд>-Prefetch` → `X-Weaver-Prefetch`, `X-<ПрежнийБренд>-Listen-Kind` → `X-Weaver-Listen-Kind`).
- `storage`: меняется имя заголовка в требовании о временных копиях (`X-<ПрежнийБренд>-Variant` → `X-Weaver-Variant`).

Остальные упоминания бренда в `openspec/specs/*`, `openspec/config.yaml`, `openspec/research/*` и `openspec/changes/archive/*` — документационные (Purpose и историческая справка), не меняют поведенческих требований и обновляются как документация в рамках этого change.

## Impact

- **Hub Python:** `hub/pyproject.toml`, `hub/uv.lock`, `hub/app/*` (config, main, api/listen, api/system, library/tagger, ai/agent, ai/llm, accounts, mailer, passwords, housekeeping, light, models, imports, providers, catalog/deezer, mixes/vector_store), `hub/migrations/versions/l2b9a5f7d1c6_embedding_vector_store.py`, `hub/tests/*`, `hub/API.md`.
- **Embedder:** `embedder/pyproject.toml`, `embedder/uv.lock`, `embedder/app/main.py`, `embedder/app/geometry.py`, тесты digest/заголовка.
- **Web/PWA:** `web/package.json`, `web/package-lock.json`, `web/index.html`, `web/vite.config.ts`, `web/mock/plugin.ts`, `web/public/manifest.webmanifest`, `web/public/sw.js`, `web/src/lib/{embedded,player,share,shareStore}.ts`, `web/src/lib/player.test.ts`, `web/src/pages/*`, UI-строки.
- **Admin:** `admin/package.json`, `admin/package-lock.json`, `admin/index.html`, `admin/src/App.tsx`, `admin/src/pages/LoginPage.tsx`.
- **Инфраструктура:** `docker-compose.yml`, `.env.example`, `config.example.yaml`, `scripts/release-android.ps1`, `README.md`, `ARCHITECTURE.md`.
- **OpenSpec:** `openspec/config.yaml`, `openspec/specs/*`, `openspec/research/music-sources.md`, `openspec/changes/archive/**`.
- **Ломающие последствия:** старое Android-приложение (bridge/UA/applicationId/APK-имена/ветка/Gradle-задачи), старые пользовательские теги (`<ПРЕЖНИЙ_БРЕНД>_*`) в ранее экспортированных файлах, digest'ы векторов и embedding-пространств (нужен бэкфилл), Docker project/volume'ы, локальные `.env`/`config.yaml` (S3_BUCKET, имена контейнеров), кэш/IndexedDB PWA. Подробный план и риски — в `design.md`.
- **Проверки:** обновление и полный прогон pytest Hub и embedder, `ruff check`/`ruff format --check`, `pyright`, `npm run typecheck`/`npm run build`/`npm test` для web и admin, перегенерация lock-файлов, `openspec validate --strict`, финальный `rg` на 0 совпадений и `council-validate` перед завершением реализации.
