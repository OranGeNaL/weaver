## Context

См. `proposal.md`. Репозиторий содержит старое имя в прикладном коде Hub, embedder, PWA, админ-панели, Docker Compose, скрипте Android-релиза, lock-файлах и документации/OpenSpec. Владелец выбрал политику полной замены без legacy-алиасов: отображаемые строки → `Weaver`, идентификаторы → `weaver`, константы верхнего регистра → `WEAVER_*`, HTTP-заголовки `X-<ПрежнийБренд>-*` → `X-Weaver-*`, Android-контракт → `WeaverAndroid`/`app.weaver`. Рабочих инстансов в `openspec/config.yaml` нет, но локальные gitignored `.env`/`config.yaml` и Docker volume'ы существуют и обновляются координатором вне репозитория.

Ограничения дизайна: Hub остаётся источником истины для учёток, ♥, плейлистов, истории и каталога; S3-блобы и метаданные меняются только через `storage`/`library`; очередь задач и SSE остаются in-process; cookie `hm_session`, CSS/классы `hm-*`, имена файлов/переменных с `hm_` и прочие не входящие в шаблон `[Hh]ome ?[Mm]usic|[Hh]omemusic` идентификаторы не переименовываются. Адаптеры провайдеров и каталога сохраняют свои интерфейсы, меняются только строковые константы внутри.

## Goals / Non-Goals

**Goals:**
- Ноль совпадений `rg -i '[Hh]ome ?[Mm]usic|[Hh]omemusic'` по всем отслеживаемым файлам (включая lock-файлы, OpenSpec-спеки, research и архив change'ей), кроме `.git`, `node_modules`, `.venv`, `__pycache__`.
- Единая воспроизводимая политика замены по регистру и контексту, зафиксированная в `tasks.md`.
- Обновлённые тесты, ожидания которых явно фиксируют новые имена (теги, заголовки, digest'ы, bridge/UA, UI, письма, APK-имена, конфиг).
- Детерминированная перегенерация lock-файлов через `uv lock` и `npm install --package-lock-only`, а не ручную правку lock.
- Документированные breaking-последствия и план локальной миграции/обратимого отката.

**Non-Goals:**
- Совместимость со старым Android-приложением, старыми тегами `<ПРЕЖНИЙ_БРЕНД>_*`, старыми заголовками `X-<ПрежнийБренд>-*` и старыми digest'ами (решение владельца — без legacy-алиасов).
- Переименование cookie `hm_session`, классов/префиксов `hm-*`/`__HM_BUILD__`/`HM_*`, не содержащих старого бренда.
- Изменение схемы БД, API-путей, SSE-событий, доменных моделей, логики очередей и адаптеров провайдеров.
- Правка реального отдельного Android-репозитория: здесь меняются только серверный контракт, скрипт релиза и документация; синхронное обновление Android-репозитория — предпосылка релиза, вынесенная в риски.
- Правка локальных gitignored `.env`/`config.yaml`, удаление старых Docker volume'ов и переиндексация реальных данных (это делает координатор/оператор по плану миграции).

## Decisions

### 1. Политика текстовой замены по регистру
- Прежний бренд (шаблон `[Hh]ome ?[Mm]usic`) → `Weaver` (бренд, UI, title, письма, промпт, README/ARCHITECTURE, docs, комментарии, HTTP `X-Title`, MusicBrainz/Deezer UA с сохранением версии/суффикса: `<ПрежнийБренд>/0.1` → `Weaver/0.1`, `<ПрежнийБренд>Test/...` → `WeaverTest/...`).
- Прежнее написание с пробелом (`[Hh]ome [Mm]usic`) → `Weaver` / `weaver` (если встретится; в текущем срезе нет, проверяется финальным `rg`).
- Прежний бренд в верхнем регистре → `WEAVER` (`WEAVER_TRACK_ID`, `WEAVER_ALBUM_ID`, `WEAVER_SOURCE`, `WEAVER_SOURCE_URL`, `WEAVER_SOURCE_DATE`, `WEAVER_ACQUIRED`; probe-ключи в нижнем регистре `weaver_track_id`, `weaver_album_id`).
- Прежний бренд в PascalCase → `Weaver` (Gradle-варианты: `weaverRelease`, `testWeaverDebugUnitTest`, `assembleWeaverRelease`, `writeWeaverDeltaClasspath`, `recordWeaverTestsPassed`, путь `apk/weaver/release`).
- Прежнее имя в нижнем регистре → `weaver` (Docker project/containers/images, bucket default, Python/npm package names, IndexedDB `weaver-share`, `weaver-build-id`, scratch DB `weaver_restore_check`, пути `weaver/<batch>` в Soulseek, Yandex `device_id`, ветка, тестовые данные и URL-сегменты).
- Замены выполняются по упорядоченному списку (сначала исходный регистр прежнего бренда, затем верхний регистр, PascalCase и нижний регистр) с ручной проверкой каждого diff'а; для строк с внешними URL/идентификаторами (`github.com/<прежний_бренд>` → `github.com/weaver`, `<ПрежнийБренд>-public` → `weaver-public`, `<прежний_бренд>.noreply@...`, `<прежний_бренд>-release.jks`) применяется та же механическая замена; владелец при необходимости переименует внешние ресурсы отдельно.
- Файлов/каталогов с прежним именем в имени в текущем дереве нет (`find` по отслеживаемым путям); если появятся — переименовать и обновить ссылки.

### 2. Контрактные точки и их владельцы
- **HTTP-заголовки (`listening`, `storage`):** `hub/app/api/listen.py` читает `x-weaver-prefetch` и отвечает `X-Weaver-Listen-Kind`, `X-Weaver-Variant`; `hub/app/light.py` и комментарии обновляются синхронно. Старые заголовки не читаются. Формат ответа и коды ошибок не меняются (`{"detail": "..."}` на русском).
- **Теги файлов (`library`):** `hub/app/library/tagger.py` — единственный владелец `CUSTOM_FIELDS` и `read_tags`; меняются имена TXXX/MP4/Vorbis-ключей и ключи результата `read_tags`. Схема БД и `uid` не меняются; блобы в S3 иммутабельны и не переписываются. Старые теги `<ПРЕЖНИЙ_БРЕНД>_*` в экспортированных файлах остаются как есть, но игнорируются; для восстановления связи с каталогом нужен повторный теггинг/backfill.
- **Android-контракт (`system`):** `web/src/lib/{embedded,player,share}.ts` проверяют `window.WeaverAndroid` и UA `WeaverAndroid/`; `hub/app/api/system.py` принимает имя APK по regex `Weaver-\d+\.\d+\.\d+-\d+\.apk`; `scripts/release-android.ps1` проверяет `app.weaver`, варианты `weaverRelease`, ветку `weaver`, задачи `testWeaverDebugUnitTest`/`assembleWeaverRelease`, ключи кэша/тестов, имена `Weaver-*.apk` и staging-каталоги; `README.md` документирует новые имена. Ответы `/app/latest.json` и `/app/artifacts/*` по структуре не меняются.
- **Digest'ы (`recommendations`/embedder):** `embedder/app/geometry.py` использует `b"weaver-centered-v2\0"`, `hub/app/mixes/vector_store.py` — `b"weaver-embedding-snapshot-v1\0"`. Это намеренно создаёт новые `space_id`/snapshot-digest: старые векторы не смешиваются с новыми; Hub продолжает работать без embedder, а рекомендации теряют звуковой признак до бэкфилла.
- **Миграция:** `hub/migrations/versions/l2b9a5f7d1c6_embedding_vector_store.py` содержит только строковый маркер `_EXTENSION_MARKER`; меняется на `weaver:created-by-l2b9a5f7d1c6`. Новая Alembic-ревизия и изменение схемы не нужны; `test_admin_routing.py` обновляет ожидаемый маркер. Для существующей БД, созданной старой ревизией, downgrade не распознает маркер расширения и не удалит `vector` — допустимо, т.к. рабочих инстансов нет; rollback БД не меняет данные.
- **Инфраструктура:** `docker-compose.yml` меняет `name: weaver`, `container_name: weaver_*`, `image: weaver-hub:local`/`weaver-embedder:local`, default `S3_BUCKET: weaver`; `.env.example` и `config.example.yaml` синхронизируются. Сервисы, порты, тома, healthcheck'и и контракты запуска не меняются. Локальные `.env`/`config.yaml` не трогаются.
- **PWA/Admin:** бренд в `index.html`, manifest, страницах, письмах/приглашениях; `web/src/lib/shareStore.ts` и `web/public/sw.js` согласованно меняют имя IndexedDB на `weaver-share`; `vite.config.ts` — имя плагина `weaver-build-id` (значение `__HM_BUILD__` остаётся); `mock/plugin.ts` — `weaver-mock-api`. Service worker cache-префиксы `hm-shell`/`hm-assets` остаются в рамках границы `hm-*`.
- **Lock-файлы:** после правки `hub/pyproject.toml`, `embedder/pyproject.toml`, `web/package.json`, `admin/package.json` запускаются `uv lock` в `hub/` и `embedder/`, `npm install --package-lock-only` в `web/` и `admin/`; проверяется, что изменились только имена корневых пакетов и связанные метаданные, без обновления версий зависимостей (при необходимости фиксируется `--offline`/`--frozen`-режим и diff ревьюится).
- **Документация и OpenSpec:** механическая замена выполняется во всех отслеживаемых файлах, включая `openspec/specs/*`, `openspec/config.yaml`, `openspec/research/*` и `openspec/changes/archive/**`. Базовые спеки в части имён контрактов (`X-<ПрежнийБренд>-*`, `<ПрежнийБренд>Android`, бренд в Purpose) обновляются синхронно с delta-спеками, несмотря на общее правило As-Is до архивации, потому что владелец требует нулевого `rg` по всему репозиторию уже в этом change'е; при архивации delta-операции идемпотентно совпадут с уже переименованными требованиями. Сами артефакты `rename-to-weaver` по необходимости описывают старое имя словами/командами; при их архивации (отдельный шаг archive) архивная копия санитизируется или финальный `rg` выполняется до переноса, чтобы не нарушить критерий нуля — это фиксируется в задаче перед архивацией.

### 3. Владение данными и транзакции
- Изменение не вводит новых таблиц, транзакций и фоновых задач. Hub остаётся владельцем метаданных в Postgres и manifest; S3-блобы не переписываются и остаются адресуемыми по `sha256`.
- Все операции замены детерминированы и идемпотентны: повторный запуск `rg`/замен не создаёт дублей; повторный `uv lock`/`npm install --package-lock-only` идемпотентен.
- Частичный сбой реализации безопасен: приложение не запускается/тесты падают на несовпадающих ожиданиях, пока все слои не согласованы; коммит делается атомарно после зелёных проверок.

### 4. Проверка и совместимость
- Тесты обновляются вместе с кодом: `test_tagger.py`/`test_probe.py` (теги и probe-ключи), `test_flow.py` (scratch-путь, prefetch/заголовки, теги), `test_light.py`/`test_listen.py` (`x-weaver-variant`, `X-Weaver-*`, `X-Weaver-Listen-Kind`), `test_app_updates.py` (`Weaver-*.apk`), `test_accounts.py`/`test_admin_routing.py`/`test_ai_extract.py`/`test_import_yandex.py`/`test_musicbrainz.py`/`test_storage.py` (бренд, письма, маркер, заголовки LLM, device_id, UA, bucket), `web/src/lib/player.test.ts` (`WeaverAndroid`), тесты embedder на digest/заголовок.
- Полный набор проверок: Hub `ruff check`, `ruff format --check`, `pyright`, `pytest`; embedder `ruff`, `pytest`; web `npm run typecheck`, `npm run build`, `npm test`; admin `npm run typecheck`, `npm run build`; `uv lock --check`; `openspec validate --strict`; финальный `rg` на 0 и `council-validate`.
- Обратная совместимость явно объявлена ломающей: старый Android-клиент, старые заголовки/теги/digest'ы не поддерживаются. Rollback — revert коммита; данные, переиндексированные под новые digest'ы, после отката потребуют повторного бэкфилла под старые digest'ы.

## Risks / Trade-offs

- **[Старое Android-приложение перестаёт работать]** bridge/UA/applicationId/имена APK/Gradle-задачи/ветка переименованы → Mitigation: явное решение владельца без алиасов; синхронно обновить отдельный Android-репозиторий (ветка `weaver`, `app.weaver`, `WeaverAndroid`, `weaverRelease`, задачи и `Weaver-*.apk`); опубликовать новый APK до/вместе с выкаткой Hub; старый APK остаётся отдельной установкой и не обновляется.
- **[`/app/latest.apk` и релизный скрипт ломаются на старых APK]** regex `<ПрежнийБренд>-*` заменён на `Weaver-*`, `$legacyName` больше не находит старые базы патчей → Mitigation: выпустить сборку `Weaver-*` и новый `latest.json`; старые APK не используются как базы; проверить `test_app_updates.py` и rehearsal релиза.
- **[Потеря связи с уже экспортированными файлами]** старые теги `<ПРЕЖНИЙ_БРЕНД>_*` игнорируются, `read_tags` возвращает `weaver_track_id=None` для старых файлов → Mitigation: задокументировать; при необходимости — одноразовый re-tag/скрипт вне этого change (без legacy-чтения в коде по решению владельца).
- **[Инвалидация векторов и embedding-пространств]** смена семян digest'ов делает старые `space_id`/snapshots несовместимыми → Mitigation: ожидаемо создать новое пространство, запустить полный бэкфилл embedder; до завершения рекомендации работают без звукового признака (Hub не падает); проверить, что старые записи не смешиваются с новыми.
- **[Docker volume'ы и локальные конфиги]** project name `<прежний_бренд>` → `weaver` создаёт новые volume'ы; старые данные не подхватятся; локальные `.env`/`config.yaml` не обновлены этим change → Mitigation: координатор обновляет `.env` (`S3_BUCKET=weaver`) и `config.yaml` (bucket/имена контейнеров/UA), при необходимости переносит/пересоздаёт volume'ы (`<прежний_бренд>_*` → `weaver_*`) или поднимает новый инстанс; бэкап перед пересозданием; проверить `docker compose config`.
- **[Изменение поведения парольного blacklist и внешних идентификаторов]** прежнее имя удаляется из списка запрещённых паролей (`passwords.py`), `weaver` добавляется; Yandex `device_id`/Soulseek-пути меняются → Mitigation: зафиксировать в тестах; при необходимости заново пройти device-flow Yandex и перенастроить путь загрузок Soulseek.
- **[Потеря pending-шаринга PWA]** IndexedDB `<прежний_бренд>-share` → `weaver-share`, старое содержимое не читается; установленная PWA обновит manifest/имя после перезагрузки → Mitigation: принять как разовый эффект ребрендинга; service worker обновит shell; проверить share target в тестах/вручную.
- **[Alembic маркер расширения]** старая БД с маркером `<прежний_бренд>:created-by-...` не будет распознана downgrade'ом → Mitigation: рабочих инстансов нет, тестовая БД создаётся заново; в `test_admin_routing.py` проверяется новый маркер; схема и ревизии не меняются.
- **[Неполная замена из-за регистра/URL/архивов]** пропуск в архиве, lock-файле или комментарии нарушает критерий нуля → Mitigation: финальный `rg -i -n '[Hh]ome ?[Mm]usic|[Hh]omemusic' --hidden ...` и `find` по именам, ревью `git diff`, `openspec validate --strict`.

## Migration Plan

1. Реализовать задачи change'а в одном рабочем дереве: код Hub/embedder/web/admin → тесты → конфиги/compose/скрипт → документация и OpenSpec-архив → перегенерация lock-файлов.
2. Прогнать полный набор проверок (pytest/ruff/pyright/typecheck/build/npm test/uv lock check/openspec validate --strict) и добиться нуля совпадений `rg`.
3. Выполнить `council-validate` и приложить меморандум; исправить блокеры.
4. Локальный деплой (вне репозитория): обновить gitignored `.env`/`config.yaml` (S3 bucket `weaver`, имена контейнеров), пересоздать/перенести Docker volume'ы, пересобрать образы `weaver-hub:local`/`weaver-embedder:local`, перезапустить стек, переиндексировать embeddings и при необходимости перетеггировать библиотеку; выпустить Android-сборку `Weaver-*` из ветки `weaver`.
5. Откат: `git revert` коммита change'а; вернуть локальные `.env`/`config.yaml` и volume'ы; при откате после бэкфилла повторить индексацию под старые digest'ы. Схема БД отката не требует.
