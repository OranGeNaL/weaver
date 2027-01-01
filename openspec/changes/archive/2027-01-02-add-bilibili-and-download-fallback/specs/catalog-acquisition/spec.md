## MODIFIED Requirements

### Requirement: Выбор источника и порядок провайдеров

Hub SHALL выбирать источник по порядку из `config.yaml`. Для русских треков MUST использоваться русский порядок источников; для остальных — обычный. Явный русский трек MUST сначала искать копию, известную как «без цензуры», и только потом допускать возможную цензуру с предупреждением. Порядок streaming-провайдеров в `sources.default`/`sources.ru` MUST сохраняться; включение download-only провайдера (например, `bilibili`, `soulseek`) MUST NOT менять относительный порядок streaming-источников. Download-only провайдер (`streams=false`, включён и настроен) MAY использоваться загрузкой и прослушиванием только как fallback после обычных источников; для прослушивания он MUST NOT подменять streaming-источник, пока тот доступен.

#### Scenario: Русский трек
- **WHEN** запрос содержит кириллицу, CIS-релиз или `lang=ru`
- **THEN** Hub использует `sources.ru`
- **AND** для явного трека применяет правила uncensored/re-upload

#### Scenario: Обычный трек
- **WHEN** запрос не является русским
- **THEN** Hub использует `sources.default`
- **AND** после обычных источников MAY использовать `sources.download_fallback`

#### Scenario: Soulseek включён
- **WHEN** в `.env` заданы все параметры Soulseek
- **THEN** загрузка библиотеки сначала пробует Soulseek по правилам `soulseek.format`
- **AND** прослушивание использует Soulseek только как download-only fallback после streaming-источников, скачивая файл в локальный кэш, а не как обычный streaming-источник

#### Scenario: Download-only источник не ломает порядок streaming
- **WHEN** `sources.default`/`sources.ru` содержит обычные streaming-источники и `bilibili`, а streaming-источник вернул подходящий файл
- **THEN** загрузка и прослушивание выбирают streaming-источник согласно прежнему относительному порядку
- **AND** download-only провайдер не опрашивается, пока streaming-источник дал пригодный файл

## ADDED Requirements

### Requirement: Провайдер Bilibili

Hub SHALL поддерживать бесплатный источник `bilibili` через `Provider`-интерфейс (`search`, `enrich`, `fetch`, `stream`, `aclose`) и регистрировать его в `svc.providers["bilibili"]`, если источник включён в `sources`/конфигурации и заданы необходимые параметры. Провайдер MUST использовать публичный web API Bilibili для поиска видео (`search_type=video`), с egress-guard/allowlist хостов, User-Agent/Referer, rate limit и серверным кэшем результатов. Разбор MUST извлекать BV id, название, автора/загрузчика, длительность, обложку и число просмотров; `Candidate` MUST иметь `provider="bilibili"`, безопасный `provider_id="BV..."` и `page_url=https://www.bilibili.com/video/BV...`. Провайдер MUST отбрасывать короткие клипы, тизеры, нерелевантные/шумные ролики и результаты, не проходящие фильтрацию по artist/title/длительности; полный трек (например, ~208 с) MUST допускаться. `fetch` MUST скачивать аудио через существующий `yt-dlp` (поддерживаемый Bilibili) в формат, совместимый с postcheck/импортом, с проверкой пути внутри staging. Провайдер MUST быть download-only (`streams=false`): прослушивание Bilibili идёт через локальную копию и download-only fallback, без доверия нестабильным прямым DASH-URL с Referer. Провайдер MUST NOT принимать произвольные URL от клиента и MUST NOT ломать `ytdlp`/`reuploads`, `Candidate`/`candidate_token`, SSRF-guard, source order, `provider_order`, `download_fallback` и `reuploads`. Конфигурация `BilibiliCfg` MUST задавать rate/таймауты/формат/лимиты и признаки включения/домены; в `config.example.yaml` и локальном `config.yaml` `bilibili` MUST быть добавлен в `sources` с документированной пометкой о неофициальном контенте и ToS-риске. При отключённом или недоступном Bilibili остальные источники MUST работать как прежде.

#### Scenario: Поиск и разбор результатов Bilibili
- **WHEN** `search` получает `TrackQuery` для трека, найденного в публичном поиске Bilibili (например, «KISIDA KYODAN 原子崩し»)
- **THEN** провайдер возвращает кандидатов с `provider="bilibili"`, `provider_id="BV..."`, названием, автором, длительностью, обложкой, числом просмотров и `page_url=https://www.bilibili.com/video/BV...`
- **AND** запрос идёт через разрешённые хосты Bilibili с rate limit/кэшем и без произвольных URL от клиента

#### Scenario: Фильтрация длительности и названий
- **WHEN** в выдаче есть короткие клипы/тизеры (например, 12–90 с), нерелевантные ролики или полный трек ~208 с
- **THEN** короткие клипы/тизеры и нерелевантные ролики отбрасываются правилами длительности/идентификации
- **AND** полный трек, прошедший `artist`/`title`/длительность, допускается как кандидат

#### Scenario: Скачивание и стрим через локальную копию
- **WHEN** выбран кандидат Bilibili для загрузки или прослушивания
- **THEN** `fetch` скачивает аудио через `yt-dlp` в файл внутри staging, пригодный для postcheck и импорта
- **AND** прослушивание использует download-only fallback: файл скачивается в локальный кэш и стримится из него, а не через прямой нестабильный URL

#### Scenario: Безопасность и совместимость
- **WHEN** Bilibili недоступен, возвращает ошибку/неожиданный формат или в конфигурации отключён
- **THEN** провайдер возвращает русскую ошибку/пустой результат, не раскрывая внутренние адреса, и не блокирует другие источники
- **AND** `provider_order`, `download_fallback`, `reuploads`, `candidate_token` и существующий `ytdlp` продолжают работать без изменений

#### Scenario: Конфигурация и ToS-предупреждение
- **WHEN** администратор включает `bilibili` в `sources.default`/`sources.ru` и `config.yaml`
- **THEN** провайдер зарегистрирован в `svc.providers["bilibili"]` и доступен загрузке и прослушиванию
- **AND** `config.example.yaml`, локальный `config.yaml` и README/API docs явно указывают, что это неофициальный пользовательский контент и возможен ToS/правовой риск
