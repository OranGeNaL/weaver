## 1. config.example.yaml

- [x] 1.1 Исправить комментарий `library.backup_hour` на время контейнера (UTC).
- [x] 1.2 Добавить документированный блок `mixes` с реальными полями `MixesCfg`.
- [x] 1.3 Проверить, что пример остаётся валидным YAML и совпадает с `AppConfig`.

## 2. .env.example

- [x] 2.1 Удалить `LASTFM_SHARED_SECRET`, `LASTFM_APPLICATION_NAME`, `LASTFM_REGISTERED_TO`.
- [x] 2.2 Оставить `LASTFM_API_KEY` и пояснение, что он необязателен.
- [x] 2.3 Проверить README на ссылки на удалённые ключи.

## 3. Проверка

- [x] 3.1 `docker compose config` с тестовым `.env` проходит.
- [x] 3.2 `rg` не находит удалённые ключи в документации.

## Меморандум council-validate

**Вердикт: PASS** (2/2 советника, без блокеров).

**Проверено:** коммит `2d7fb99` меняет только `config.example.yaml`, `.env.example`, `tasks.md`; комментарий `library.backup_hour` исправлен на «время контейнера (обычно UTC)» и совпадает с `scheduler_loop` (`datetime.now()` без TZ при compose без TZ); блок `mixes` содержит все 10 полей `MixesCfg` (`hub/app/config.py:144-167`) и 9 ключей `weights` с одинаковыми значениями; YAML парсится и валидируется `AppConfig`; из `.env.example` удалены только три мёртвых `LASTFM_*`, `LASTFM_API_KEY` оставлен с пометкой «необязателен»; README не ссылается на удалённые ключи; `docker compose --env-file .env.example config` — exit 0; все 8 задач отмечены.

**P2 (принято без правок):** в примере `mixes.taste_model: v2`, хотя дефолт `MixesCfg` — `v1` (pre-existing, сохранено намеренно как rollback-комментарий; не менять в этом change'е). Docstring `housekeeping.py:185` всё ещё говорит «local time» — код вне scope change'а.

**Доказательства:** pyright 0, ruff чисто, pytest 1206 passed / 74 skipped; task ids: `task_b0cf784cb1ec`, `task_0c3ec13574c3`.
