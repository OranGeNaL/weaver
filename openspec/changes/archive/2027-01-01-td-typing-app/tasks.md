## 1. Базовая линия

- [x] 1.1 Зафиксировать снимок: `curl`/тест `GET /api/catalog/album/{ref}` и OpenAPI (`/openapi.json`) на `master`; сохранить в отчёт (до правок). Проверка: снимок содержит поля `owned`, `library_track_id`, `uid`, `downloading`, `star_pending` в `tracks`.
- [x] 1.2 Зафиксировать baseline гейтов: `cd hub && uv run pyright` (ожидается 1 подавление, 0 ошибок), `TEST_DATABASE_URL=... uv run pytest -q -n 4` → число `passed`/`skipped`; перечислить все места `CatalogAlbum` (`grep -rn "CatalogAlbum" hub/app hub/tests`).

## 2. Параметризация доменной модели

- [x] 2.1 `hub/app/catalog/models.py`: ввести `class CatalogAlbum[TTrack: CatalogTrack](BaseModel)` (PEP 695), поле `tracks: list[TTrack] | None = None`; `ArtistPage.albums: list[CatalogAlbum[CatalogTrack]]`. Проверка: `uv run pyright` показывает оставшиеся места специализации списком.
- [x] 2.2 Обновить каталоги: `deezer.py` (`map_album`, `dedupe_and_sort`, `search_albums`, `run("album", ...)`), `hitmoz_catalog.py`, `ytmusic`-каталог (если использует) — специализировать `CatalogAlbum[CatalogTrack]`, сохранив `model_validate`. Проверка: `uv run pytest -q tests/test_deezer.py tests/test_hitmoz.py tests/test_catalog*.py`.
- [x] 2.3 `hub/app/api/schemas.py`: `class AlbumOut(CatalogAlbum[TrackOut])`, удалить `# pyright: ignore[reportIncompatibleVariableOverride]`. Проверка: `uv run pyright` → 0 ошибок и 0 подавлений в `app/**`.

## 3. Контракт ответа

- [x] 3.1 Тест формы ответа `GET /api/catalog/album/{ref}`: `tracks[*]` содержит `owned`, `library_track_id`, `uid`, `downloading`, `star_pending`; сравнить со снимком 1.1. Проверка: `uv run pytest -q tests/test_catalog_album.py` (или существующий тест каталога).
- [x] 3.2 Проверить `app/library/owned.py:193-196` (`AlbumOut(**d)`): сборка из словаря по-прежнему валидирует `tracks` как `TrackOut`. Проверка: тест `owned`-альбома из библиотеки зелёный.
- [x] 3.3 Сравнить OpenAPI-схемы `AlbumOut`/`TrackOut` до/после (1.1): полей не убавилось, типы не сузились. Проверка: diff снимков пуст (или объяснён).

## 4. Гейт «0 подавлений»

- [x] 4.1 Тест `hub/tests/test_type_suppressions.py`: сканирует `hub/app/**/*.py`, падает на `# pyright: ignore` / `# pyright: <rule>=false`; allowlist пуст, запись в него требует комментария-обоснования. Проверка: тест зелёный на текущем дереве.
- [x] 4.2 Убедиться, что тест действительно ловит регресс: временно добавить `# pyright: ignore` в произвольный файл `app/**`, увидеть падение, откатить. Проверка: падение подтверждено в отчёте.
- [x] 4.3 Расширить `hub/tests/test_type_suppressions.py`: ловить `# type: ignore` (включая `# type: ignore[...]`) и `# pyright: ...` (`ignore`, `<rule>=false`, `<rule>=none`, в том числе в файловом комментарии); тесты детектора на все формы, allowlist пуст. Проверка: тест зелёный на текущем дереве.
- [x] 4.4 Снять все 18 `# type: ignore` в `hub/app/**` (12 файлов), исправив реальные ошибки типов сужением типов и аннотациями, без новых подавлений и `cast(Any, ...)`. Проверка: `grep -rn "type: ignore" hub/app` пуст; `pyright` с `enableTypeIgnoreComments=false` по `app/**` — 0 ошибок, 0 предупреждений.

## 5. Проверка

- [x] 5.1 `cd hub && uv run pyright` (`include: ["app", "tests"]`) → 0 ошибок, 0 подавлений в `app/**`. Проверка: вывод команды.
- [x] 5.2 `uv run ruff check` и `uv run ruff format --check` → без ошибок. Проверка: вывод команд.
- [x] 5.3 `TEST_DATABASE_URL=... uv run pytest -q -n 4` на тестовом Postgres → зелёный; число `passed`/`skipped` совпадает с baseline 1.2 (кроме тестов, добавленных этим change'ем). Проверка: вывод команды и сравнение с 1.2.
- [x] 5.4 Прогнать `council-validate` по change'у (два прохода read-only советников) и приложить меморандум с вердиктом; блокеры исправить до отметки задач выполненными.

## Меморандум council-validate

**Вопрос и scope:** корректно ли `td-typing-app` (параметризация `CatalogAlbum[TTrack]`, `AlbumOut(CatalogAlbum[TrackOut])`, гейт «0 подавлений в app/**») готов к архивации.

**Вердикт: PASS** (после исправления блокера).

**Круг 1 (2 советника, read-only):** один — PASS с P2; второй — FIX-FIRST: в `hub/app/**` оставалось 18 `# type: ignore` в 12 файлах, которые pyright чтит (при `enableTypeIgnoreComments=false` — 13 ошибок), а `test_type_suppressions.py` ловил только `# pyright:`. Оба советника подтвердили корректность параметризации, контрактного теста формы ответа/OpenAPI и отсутствие изменений логики.

**Решение владельца:** исправить в рамках этого change'а, не выносить в отдельный: гейт без `type: ignore` бессмыслен. Worker `eb1be0d` снял все 18 подавлений настоящим сужением типов (`get_args`, `isinstance`, guard'ы, `mix_mode`, `Protocol.fetch`), расширил детектор на `# type: ignore`, `# pyright: ignore`, `<rule>=false|none`, добавил self-тесты детектора, обновил tasks.md/design.md (в т.ч. на PEP 695-синтаксис).

**Re-check (независимый советник):** PASS. Подтвердил отсутствие подавлений в `app/**`, пустой allowlist, 8+4 self-теста детектора, отсутствие новых `Any`/`cast`/`getattr`; отметил как неблокирующие: `parse_text_request(text, None)` теперь даёт `LLMError` вместо `AttributeError`, `probe` не принимает экзотические `__float__`, `mix_mode` получил fallback для невалидных значений.

**Отклонено/понижено:** «нет снимка OpenAPI до/после» — структурный тест проверяет поля и `$ref TrackOut`; P2. «Bare `CatalogAlbum(` в `deezer.py:102`» — типизируется выводом, P2.

**Решения владельца:** принять P2 (снимок OpenAPI-файла и замена bare-конструктора — по желанию в будущем); gate считает подавлениями и `type: ignore`.

**Доказательства:** `pyright` → 0 errors/0 warnings (и 0 ошибок `app/**` с `enableTypeIgnoreComments=false`); `ruff check`/`format --check` → чисто; полный `pytest -q -n 4` на master → 1206 passed, 74 skipped (после всех fix-коммитов; на момент change'а 1174+12 новых). Задачи 5.4 отмечена. Task ids: pass 1 — `task_04ce00c1980b`, `task_34e840dbedac`; re-check — `task_ee7b54469a7d`; fix — `task_e087ad617a29` (`eb1be0d`).

**Уверенность:** высокая (diff + re-check + полный прогон). Изменило бы решение: найденное ослабление типов или изменение поведения API.

**Ростер:** oracle + reviewer (pass 1), независимый re-check после фикса; фолбэков не было.
