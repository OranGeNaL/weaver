## ADDED Requirements

### Requirement: Обязательная аутентификация и изоляция embedder

Сервис `embedder` MUST требовать валидный `EMBEDDER_TOKEN` (constant-time Bearer) для всех endpoint'ов, включая `/healthz`; при пустом `EMBEDDER_TOKEN` сервис MUST не стартовать (fail-closed). Compose MUST передавать непустой `EMBEDDER_TOKEN` в оба сервиса, а healthcheck — отправлять его. Hub MUST отправлять токен и MUST отклонять/не считать доступным embedder с пустым токеном при настроенном `EMBEDDER_URL` в production. Токен MUST NOT логироваться.

#### Scenario: Пустой токен
- **WHEN** `EMBEDDER_TOKEN` не задан
- **THEN** embedder не запускается с понятной ошибкой
- **AND** Hub в production не стартует с настроенным `EMBEDDER_URL` без токена

#### Scenario: Запрос без токена
- **WHEN** клиент вызывает `/v2/compute`, `/text` или `/healthz` без корректного `Authorization: Bearer`
- **THEN** embedder возвращает `401`

#### Scenario: Healthcheck с токеном
- **WHEN** Docker healthcheck обращается к `/healthz`
- **THEN** он передаёт `EMBEDDER_TOKEN` и получает ограниченный статус без секретов

### Requirement: Ограничение URL-режима и ресурсов embedder

`embedder` MUST принимать в URL-режиме только `http(s)` URL, чей хост входит в настроенный allowlist (внутренние Hub/S3 и известные CDN превью), MUST запрещать private/loopback/link-local/metadata IP после DNS-резолва (кроме явно разрешённых сервисных хостов), MUST отключать автоматические редиректы с проверкой каждого хопа, MUST ограничивать число items, суммарные байты, таймауты и частоту запросов (`429`), а также не подставлять `MEDIA_BLOB_TOKEN` для произвольных URL — только для точного шаблона `<hub_internal_url>/api/media/blob/<sha256>`. `path`-режим MUST оставаться ограниченным `MUSIC_ROOT`.

#### Scenario: Внутренний URL из запроса
- **WHEN** аутентифицированный клиент передаёт в `/v2/compute` URL на `169.254.169.254`, `127.0.0.1` или произвольный внутренний хост вне allowlist
- **THEN** embedder отклоняет item без выполнения запроса

#### Scenario: Чужой редирект
- **WHEN** разрешённый URL отвечает редиректом на внутренний/запрещённый адрес
- **THEN** embedder прекращает обработку item

#### Scenario: Токен Hub не утекает
- **WHEN** item URL похож на Hub-адрес, но содержит другой хост/порт/путь
- **THEN** `MEDIA_BLOB_TOKEN` не отправляется

#### Scenario: Превышение лимитов
- **WHEN** запрос превышает лимит items/байт/частоты
- **THEN** embedder возвращает `413`/`422`/`429` с русским сообщением и не запускает бесконтрольную загрузку/GPU-батч

#### Scenario: Hub без embedder
- **WHEN** embedder не настроен или недоступен
- **THEN** Hub продолжает строить миксы/волну/smart shuffle без звукового признака
