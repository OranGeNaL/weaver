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
