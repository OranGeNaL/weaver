## MODIFIED Requirements

### Requirement: Share Target

Hub SHALL принимать `POST /share-target` как fallback для Web Share Target. Без cookie `hm_session` запрос MUST перенаправляться на страницу входа; при наличии cookie — на страницу Share PWA, даже если сессия просрочена или поддельна. Обработчик Service Worker для `/share-target` MUST принимать только навигационные запросы с допустимым инициатором: запросы с `Sec-Fetch-Site: cross-site`/`same-site` (или эквивалентным чужим `Origin`/`Referer`) MUST отклоняться fail-closed без записи в хранилище; payload MUST ограничиваться по числу/размеру файлов и длине текста, храниться с отметкой времени/владельцем и очищаться при выходе/смене аккаунта.

#### Scenario: Нет cookie
- **WHEN** запрос приходит без cookie `hm_session`
- **THEN** Hub отвечает `303` на `/#/login?next=share`

#### Scenario: Cookie присутствует
- **WHEN** запрос приходит с любой cookie `hm_session`
- **THEN** Hub отвечает `303` на `/#/share?fallback=1`
- **AND** содержимое обрабатывает PWA через service worker

#### Scenario: Кросс-сайтовая форма в share-target
- **WHEN** сторонняя страница скрыто отправляет POST-форму на `/share-target`
- **THEN** Service Worker отклоняет запрос (`403`) и не пишет payload в IndexedDB

#### Scenario: Слишком большой share payload
- **WHEN** share содержит больше разрешённого числа/размера файлов или слишком длинный текст
- **THEN** Service Worker отклоняет/усекает payload по лимиту и не сохраняет его целиком

### Requirement: Housekeeping

Hub SHALL ежедневно выполнять обслуживание: логическую резервную копию БД Hub через `pg_dump`, очистку корзины, устаревших `staging/uploads`, истёкшего `catalog_cache`, старых email-кодов, `rate_limits`, скриншотов/каталогов ассистента по retention, GC осиротевших блобов и вытеснение hot-cache, а также smoke-тест провайдеров. Ежедневная очистка не обходит `staging/dl/*`; копии прослушивания живут в hot-cache и вытесняются по LRU. Бэкап и smoke-тест изолированы, а очистки выполняются одной группой: ошибка в очистке прекращает оставшиеся очистки, но не мешает smoke-тесту.

#### Scenario: Ежедневный запуск
- **WHEN** наступает `library.backup_hour` по времени контейнера (обычно UTC)
- **THEN** Hub выполняет ежедневные задачи
- **AND** пишет результат в лог

#### Scenario: Очистка корзины
- **WHEN** у трека `deleted_at` старше `trash_days`
- **THEN** Hub удаляет строку трека
- **AND** затем GC удаляет блоб, если ссылок не осталось

#### Scenario: Очистка uploads и кэша
- **WHEN** файлы uploads старше установленного срока или записи `catalog_cache` истекли
- **THEN** Hub удаляет их

#### Scenario: Копии прослушивания
- **WHEN** наступает ежедневная очистка
- **THEN** `staging/dl/*` не очищается housekeeping'ом
- **AND** копии прослушивания живут в hot-cache и вытесняются по LRU

#### Scenario: Сбой очистки
- **WHEN** одна из очисток (trash/GC, uploads, cache, email) завершилась ошибкой
- **THEN** Hub логирует ошибку
- **AND** оставшиеся очистки в этой группе не выполняются
- **AND** smoke-тест провайдеров всё равно запускается

#### Scenario: Бэкап БД
- **WHEN** наступает время бэкапа
- **THEN** Hub создаёт `pg_dump`-дамп Postgres
- **AND** сохраняет несколько последних копий
- **AND** не удаляет предыдущие копии при ошибке дампа

#### Scenario: Очистка скриншотов ассистента
- **WHEN** остались каталоги `data_dir/assistant/*` старше retention
- **THEN** housekeeping удаляет их и логирует количество

#### Scenario: Очистка rate-limit bucket'ов
- **WHEN** записи `rate_limits` старше окна хранения
- **THEN** housekeeping удаляет устаревшие записи без сброса активных окон

#### Scenario: GC блобов
- **WHEN** блоб не имеет ссылок дольше `trash_days` или объект в бакете отсутствует в БД дольше TTL
- **THEN** housekeeping удаляет объект из S3
- **AND** не трогает блобы, на которые есть ссылки

#### Scenario: Вытеснение hot-cache
- **WHEN** размер локального кэша превышает лимит
- **THEN** housekeeping удаляет записи, которые дольше всего не использовались

### Requirement: Health хранилища

Hub SHALL сообщать состояние S3-хранилища в публичном и административном health: доступность бакета и занятость локального кэша. Деградация хранилища MUST NOT делать `/healthz` недоступным. Публичный `/healthz` MUST NOT выполнять сетевой `head_bucket` на каждый запрос: статус MUST кэшироваться на короткий TTL (например 30–60 с) с единым обновлением/фоном, иметь таймауты/ограниченные retries у S3-клиента, а частые запросы MUST ограничиваться rate limit'ом. Детальная проверка доступна администратору.

#### Scenario: S3 доступен
- **WHEN** клиент вызывает `/healthz`, а бакет доступен
- **THEN** Hub возвращает `ok: true`
- **AND** сообщает закэшированный статус хранилища как доступный

#### Scenario: S3 недоступен
- **WHEN** бакет недоступен
- **THEN** `/healthz` всё равно возвращает `ok: true`
- **AND** статус хранилища равен `down` или `degraded`

#### Scenario: Флуд /healthz
- **WHEN** атакующий многократно вызывает `/healthz` при медленном S3
- **THEN** Hub не создаёт по потоку/сетевому вызову на каждый запрос
- **AND** частые запросы сверх лимита получают `429`
- **AND** остальные операции хранилища не блокируются

#### Scenario: Административная диагностика
- **WHEN** администратор запрашивает расширенный health
- **THEN** Hub возвращает объём библиотеки и занятость кэша
- **AND** не выполняет тяжёлых операций с бакетом

### Requirement: Публичный health и capabilities Hub

Hub SHALL отдавать `GET /healthz` без авторизации с признаком доступности, версией, идентификатором сборки PWA и списком capabilities. Capabilities MUST позволять клиентам выбирать поддерживаемые функции без угадывания версии Hub; в список MUST быть аддитивно добавлено `library_admin_edit_v1`. Ответ MUST быть лёгким: без обязательных сетевых вызовов на каждый запрос, с ограничением частоты для публичных запросов. Состав ответа MUST NOT зависеть от внешнего медиасервера.

#### Scenario: Hub доступен
- **WHEN** клиент вызывает `/healthz`
- **THEN** Hub возвращает `ok: true`
- **AND** возвращает `web_build` и список capabilities (включая `library_admin_edit_v1`)
- **AND** не сообщает признак внешнего медиасервера

#### Scenario: Внешний медиасервер отсутствует
- **WHEN** внешнего медиасервера в системе нет
- **THEN** `/healthz` возвращает `ok: true`
- **AND** состав ответа не зависит от внешнего медиасервера

#### Scenario: Новый клиент
- **WHEN** клиент видит `typed_favorites_v1`, `listening_checkpoints_v1`, `launch_events_v1`, `wave_origin_v1`, `smart_shuffle_v1`, `hub_library_v1`, `hub_liked_v1` или `library_admin_edit_v1`
- **THEN** он MAY использовать соответствующее расширение API
- **AND** старый клиент продолжает работать без него

## ADDED Requirements

### Requirement: Безопасные заголовки раздачи PWA и админки

Hub MUST отдавать HTML/статику PWA и админки с security-заголовками из capability `security` (CSP, `X-Content-Type-Options`, `X-Frame-Options`/`frame-ancestors`, `Referrer-Policy`, `Permissions-Policy`, HSTS при HTTPS), сохраняя `Cache-Control: no-cache` для `index.html`/`sw.js` и корректный 404 для отсутствующих ассетов. Service worker MUST NOT кэшировать `/admin/*` и `/api/*`.

#### Scenario: Раздача админки
- **WHEN** клиент открывает `/admin/`
- **THEN** ответ содержит строгий CSP и `X-Frame-Options: DENY`
- **AND** service worker PWA не перехватывает `/admin/*`

#### Scenario: Раздача PWA
- **WHEN** клиент открывает `/`
- **THEN** ответ содержит CSP и `nosniff`
- **AND** `sw.js`/`manifest` не кэшируются браузером бессрочно
