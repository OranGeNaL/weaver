## 1. Инвентаризация и политика замены

- [x] 1.1 Зафиксировать базовый список совпадений командой `rg -i -l '[Hh]ome ?[Mm]usic|[Hh]omemusic' --hidden -g '!.git' -g '!node_modules' -g '!.venv' -g '!__pycache__' | sort` (ожидается ~92 файла) и проверить отсутствие файлов/каталогов с прежним брендом в имени через `find . -path ./.git -prune -o -path '*/node_modules' -prune -o -path '*/.venv' -prune -o -path '*/__pycache__' -prune -o -iname '*[Hh]ome*[Mm]usic*' -print`.
- [x] 1.2 Применить замены по регистру (исходный бренд → `Weaver`, верхний регистр → `WEAVER`, PascalCase → `Weaver`, нижний регистр → `weaver`, написание с пробелом → `Weaver`/`weaver`; шаблон `[Hh]ome ?[Mm]usic`), не затрагивая `.git`, `node_modules`, `.venv`, `__pycache__` и локальные gitignored `.env`/`config.yaml`; проверить `git status --short` и `git diff --stat`.

## 2. Hub: Python-код и миграция

- [x] 2.1 Обновить `hub/pyproject.toml` (`name = "weaver-hub"`, description) и `hub/uv.lock` через `(cd hub && uv lock)`; проверить `(cd hub && uv lock --check)`.
- [x] 2.2 Обновить конфиг и системные строки: `hub/app/config.py` (`musicbrainz_user_agent = "Weaver/0.1 (personal music server)"`, `s3_bucket = "weaver"`), `hub/app/main.py` (`title="Weaver Hub"`), `hub/app/mailer.py` (`From`), `hub/app/accounts.py` (тексты и тема письма), `hub/app/passwords.py`, `hub/app/housekeeping.py` (`SCRATCH_DB = "weaver_restore_check"`), `hub/app/models.py` (комментарии тегов), `hub/app/imports/core.py` (device_id `weaver-{user_id}-{imp.id}`), `hub/app/imports/sources/yandex.py` (`device_name: "Weaver"`), `hub/app/catalog/deezer.py` (`USER_AGENT = "Weaver/0.1"`), `hub/app/providers/soulseek.py` (каталоги/назначения `weaver/...`), `hub/app/imports/apply.py` (докстринг).
- [x] 2.3 Обновить ассистента: `hub/app/ai/agent.py` (SYSTEM-промпт и `HTTP-Referer`/`X-Title`), `hub/app/ai/llm.py` (`OPENROUTER_HEADERS`); убедиться, что в `hub/tests/test_ai_extract.py` ожидания `http-referer == "https://github.com/weaver"` и `x-title == "Weaver"`.
- [x] 2.4 Обновить теги библиотеки: `hub/app/library/tagger.py` (`CUSTOM_FIELDS` на `WEAVER_TRACK_ID`/`WEAVER_ALBUM_ID`/`WEAVER_SOURCE`/`WEAVER_SOURCE_URL`/`WEAVER_SOURCE_DATE`/`WEAVER_ACQUIRED`, `read_tags` на `weaver_track_id`/`weaver_album_id`, докстринг); синхронно обновить `hub/tests/test_tagger.py`, `hub/tests/test_probe.py`, `hub/tests/test_flow.py`.
- [x] 2.5 Обновить потоковую отдачу: `hub/app/api/listen.py` (`x-weaver-prefetch`, `X-Weaver-Listen-Kind`, `X-Weaver-Variant`), `hub/app/light.py` (комментарий заголовка), `hub/app/listen.py` (докстринг); синхронно обновить `hub/tests/test_listen.py`, `hub/tests/test_light.py` (`VARIANT = "x-weaver-variant"`, докстринг, ожидания заголовков), `hub/tests/test_flow.py` (`X-Weaver-Prefetch`, путь `tmp_path / "weaver"`), `hub/tests/test_imports.py` (комментарий).
- [x] 2.6 Обновить системный контракт APK: `hub/app/api/system.py` (regex `Weaver-\d+\.\d+\.\d+-\d+\.apk` и комментарии), `hub/tests/test_app_updates.py` (имена `Weaver-*.apk`), `hub/tests/test_accounts.py`, `hub/tests/test_admin_routing.py` (manifest `Weaver`, маркер `weaver:created-by-l2b9a5f7d1c6`), `hub/tests/test_import_yandex.py`, `hub/tests/test_musicbrainz.py`, `hub/tests/test_storage.py`.
- [x] 2.7 Обновить строку маркера в `hub/migrations/versions/l2b9a5f7d1c6_embedding_vector_store.py` на `weaver:created-by-l2b9a5f7d1c6` без создания новой ревизии и без изменения схемы; проверить `alembic`-тесты (`hub/tests/test_admin_routing.py`, `hub/tests/test_storage.py`) и `git diff -- hub/migrations` (только строковый литерал).
- [x] 2.8 Проверить Hub: `(cd hub && uv run ruff check . && uv run ruff format --check . && uv run pyright && uv run pytest -q -p no:cacheprovider -n 6)` — все проверки зелёные, без пропусков новых ожиданий.

## 3. Embedder

- [x] 3.1 Обновить `embedder/pyproject.toml` (`name = "weaver-embedder"`, description), `embedder/app/main.py` (`FastAPI(title="Weaver embedder")`), `embedder/app/geometry.py` (`b"weaver-centered-v2\0"`) и тесты/докстринги embedder; перегенерировать `embedder/uv.lock` через `(cd embedder && uv lock)` и проверить `(cd embedder && uv lock --check)`.
- [x] 3.2 Проверить embedder: `(cd embedder && uv run ruff check . && uv run ruff format --check . && uv run pytest -q -p no:cacheprovider -n 6)` — зелёные.

## 4. Web/PWA и Admin

- [x] 4.1 Обновить `web/package.json` (`name = "weaver-web"`), `web/index.html`, `web/public/manifest.webmanifest` (`name`/`short_name = "Weaver"`), `web/public/sw.js` (комментарий, `SHARE_DB = 'weaver-share'`), `web/src/lib/shareStore.ts` (`DB = 'weaver-share'`), `web/src/lib/embedded.ts` (`WeaverAndroid`, UA `WeaverAndroid/`), `web/src/lib/player.ts` (bridge/докстринг), `web/src/lib/share.ts` (bridge), `web/vite.config.ts` (`name: 'weaver-build-id'`), `web/mock/plugin.ts` (`name: 'weaver-mock-api'`), страницы `web/src/pages/{Admin,AssistantChat,Login,More,Playlists,Share,Upload}.tsx`; обновить `web/src/lib/player.test.ts` (`WeaverAndroid`).
- [x] 4.2 Перегенерировать `web/package-lock.json` через `(cd web && npm install --package-lock-only)` и проверить diff: изменились только имена `<прежний_бренд>-web` → `weaver-web` (и связанные поля), версии зависимостей не изменились.
- [x] 4.3 Обновить `admin/package.json` (`name = "weaver-admin"`), `admin/index.html`, `admin/src/App.tsx`, `admin/src/pages/LoginPage.tsx`; перегенерировать `admin/package-lock.json` через `(cd admin && npm install --package-lock-only)` и проверить diff только по имени пакета.
- [x] 4.4 Проверить web и admin: `(cd web && npm run typecheck && npm run build && npm test)` и `(cd admin && npm run typecheck && npm run build)` — зелёные (учесть, что сборка web пишет в `hub/app/static`, не коммитить сгенерированные артефакты, если они gitignored/не отслеживаются; при необходимости очистить).

## 5. Инфраструктура, скрипты и документация

- [x] 5.1 Обновить `docker-compose.yml` (`name: weaver`, `container_name: weaver_*`, `image: weaver-hub:local`/`weaver-embedder:local`, `S3_BUCKET: ${S3_BUCKET:-weaver}`, комментарий), `.env.example` (`S3_BUCKET=weaver`), `config.example.yaml` (комментарий, `musicbrainz_user_agent`); проверить согласованность имён и `docker compose config` при доступном Docker (или статическую проверку YAML).
- [x] 5.2 Обновить `scripts/release-android.ps1`: ветка `weaver`, `$legacyName = '^Weaver-...'`, applicationId `app.weaver`, вариант `weaverRelease`, задачи `testWeaverDebugUnitTest`/`assembleWeaverRelease`/`:app:writeWeaverDeltaClasspath`, путь `app\build\outputs\apk\weaver\release`, `recordWeaverTestsPassed`/`weaver-tests-passed`, временные каталоги `weaver-release-*`, имя `Weaver-$VersionName-$code.apk`; проверить `rg -n -i '[Hh]ome ?[Mm]usic|[Hh]omemusic' scripts/` (0) и синтаксис PowerShell (`pwsh -NoProfile -Command "[void][scriptblock]::Create((Get-Content -Raw scripts/release-android.ps1))"` при наличии pwsh).
- [x] 5.3 Обновить `README.md`, `ARCHITECTURE.md`, `hub/API.md`: бренд, URL/имена репозиториев/примеры, контейнеры/образы/volume'ы, bucket, Android-инструкции, теги `WEAVER_*`, заголовки `X-Weaver-*`; проверить отсутствие старых совпадений.
- [x] 5.4 Обновить `openspec/config.yaml` (бренд и `WeaverAndroid` в правилах), `openspec/specs/*` (Purpose, бренд и имена контрактов `X-<ПрежнийБренд>-*`/`<ПрежнийБренд>Android` синхронно с delta-спеками), `openspec/research/music-sources.md` и все `openspec/changes/archive/**` (архивные прозу/спеки/design/tasks, включая `X-<ПрежнийБренд>-*`, `<ПрежнийБренд>Android`, `<прежний_бренд>:created-by-...`); проверить `rg -i -n '[Hh]ome ?[Mm]usic|[Hh]omemusic' openspec/specs openspec/config.yaml openspec/research openspec/changes/archive` (0) и `openspec validate --strict` (базовые спеки валидны). При архивации самого `rename-to-weaver` заменить в его архивной копии упоминания старого имени на нейтральные формулировки, чтобы `rg` по всему репозиторию остался нулевым.

## 6. Финальная верификация

- [x] 6.1 Запустить финальную проверку отсутствия старого имени: `! rg -i -n '[Hh]ome ?[Mm]usic|[Hh]omemusic' --hidden -g '!.git' -g '!node_modules' -g '!.venv' -g '!__pycache__'` — команда не находит совпадений (включая lock-файлы, docs, archived OpenSpec и `.env.example`); отдельно проверить `find` по именам файлов.
- [x] 6.2 Проверить, что не изменены `.git`, `node_modules`, `.venv`, `__pycache__`, локальные gitignored `.env`/`config.yaml`, а также cookie `hm_session`/идентификаторы `hm-*` (не входившие в шаблон); `git status --short` содержит только ожидаемые файлы.
- [x] 6.3 Проверить `openspec validate --strict --change rename-to-weaver` (0 ошибок) и повторно прогнать релевантные команды проверок после любых правок (pytest Hub/embedder, ruff, pyright, web/admin typecheck+build+npm test, `uv lock --check`).
- [x] 6.4 Запустить skill `council-validate` по change'у (два прохода read-only советников и cross-exam), приложить меморандум с вердиктом PASS или исправить блокеры; только после этого отмечать задачи выполненными.

## Меморандум council-validate

**Вердикт: PASS** (после исправления блокера).

**Круг 1 (2 советника, read-only):**
- Advisor B: FIX-FIRST — 1 блокер: в delta-спеке `system` был лишний сценарий «Старый Android-мост» со старыми именами, которого нет в main-спеке; при архивации он вернул бы старые имена в `openspec/specs/system/spec.md` и нарушил нулевой `rg`.
- Advisor A: PASS с тем же условием санитизации артефактов change'а перед архивацией.

**Остальные проверки совета:** полная замена по всем ~92 файлам (Hub, embedder, web, admin, compose, скрипт Android, lock-файлы, docs, OpenSpec specs/archive/research); политика `Weaver`/`weaver`/`WEAVER_*`, заголовки `X-Weaver-*`, bridge `WeaverAndroid`, APK-regex, теги `WEAVER_*`/`weaver_*_id`, digest-семена, маркер миграции `weaver:created-by-...`; `hm_session`/`hm-*`/`__HM_BUILD__` не затронуты; тесты обновлены без удаления/ослабления (21 assert заменён 21); lock-файлы изменили только имена корневых пакетов; лишних изменений схемы БД/API/логики нет; breaking-последствия без legacy-алиасов задокументированы.

**Исправление (коммит `560ed92`):** лишний сценарий удалён из delta `system`; все артефакты change'а санитизированы (старый бренд описывается нейтрально или char-class-паттерном), новые имена не тронуты; `openspec validate --strict` и `--specs --strict` зелёные; глобальный поиск прежнего имени даёт 0 совпадений по отслеживаемому дереву (кроме gitignored локальных `config.yaml`/сборок — обновляются координатором вне репозитория).

**Решения владельца:** приняты breaking-последствия без legacy-алиасов: старое Android-приложение, старые теги файлов, старые digest'ы (нужен бэкфилл), старые Docker volumes и локальные `.env`/`config.yaml`.

**Доказательства:** `pyright` 0, `ruff check`/`format --check` чисто; `pytest -q -n 4` на свежей БД → **1232 passed / 98 skipped**; `web typecheck+build+20 tests`, `admin typecheck+build`; `uv lock --check` hub/embedder; `openspec validate --strict`; поиск прежнего бренда = 0. Task ids: pass 1 — `task_3f1412f66121`, `task_8ccf46878434`; реализация — `task_df3ed643ae63`; санитизация — `task_951573f83dfa` (`560ed92`).

**Уверенность:** высокая по репозиторию; средняя по внешним артефактам (Android-репо, существующие теги/файлы, Docker volume'ы — вне репозитория, план миграции в design.md).

**Ростер:** oracle + reviewer (pass 1); фолбэков не было.
