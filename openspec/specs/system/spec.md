## Purpose

Домен описывает системные контракты Weaver: health и capabilities, SSE-события, Share Target, обновления Android-приложения, административную аналитику, housekeeping и раздачу PWA. Признак внешнего медиасервера в health отсутствует. iOS сейчас не поддерживается; клиентские возможности определяются через `/healthz`.

## Requirements

### Requirement: Capability избранного Hub

Hub SHALL сообщать в `/healthz.capabilities` возможность `hub_liked_v1`, означающую, что `/api/starred` и `/api/library/liked` обслуживаются Hub и содержат `track_uids`.

#### Scenario: Новый клиент
- **WHEN** клиент видит `hub_liked_v1`
- **THEN** он MAY использовать `track_uids` и `/api/library/liked`
- **AND** отсутствие `track_uids` не ломает старый клиент

#### Scenario: Старый клиент
- **WHEN** клиент не знает `hub_liked_v1`
- **THEN** он работает с полями `/api/starred`: `refs` и `subjects`

### Requirement: Capability каталога Hub

Hub SHALL сообщать в `/healthz.capabilities` возможность `hub_library_v1`, означающую, что каталог, обложки и библиотечное прослушивание доступны через `/api/library/*` и `/api/listen?ref=lib:<uid>`.

#### Scenario: Новый клиент
- **WHEN** клиент видит `hub_library_v1`
- **THEN** он MAY использовать `/api/library/*` и `lib:<uid>`
- **AND** использует только `/api/library/*`

#### Scenario: Старый клиент
- **WHEN** клиент не знает `hub_library_v1`
- **THEN** он продолжает работать без расширений каталога (остальной API доступен)

### Requirement: Административная диагностика

Hub SHALL отдавать администратору расширенный health с проверкой провайдеров и статусом Soulseek. Эти endpoint'ы MUST быть доступны только администратору.

#### Scenario: Проверка провайдеров
- **WHEN** администратор вызывает `GET /api/system/health`
- **THEN** Hub выполняет smoke-поиск по провайдерам
- **AND** возвращает результат по каждому источнику

#### Scenario: Статус Soulseek
- **WHEN** администратор вызывает `GET /api/system/soulseek`
- **THEN** Hub возвращает `disabled`, `unreachable`, `auth_error`, `connecting`, `disconnected` или `ready`

#### Scenario: Тестовый поиск Soulseek
- **WHEN** администратор передаёт `search=true` и Soulseek готов
- **THEN** Hub выполняет пробный поиск и возвращает число файлов или ошибку

#### Scenario: Неадминистратор
- **WHEN** обычный пользователь вызывает диагностический endpoint
- **THEN** Hub возвращает `403`

### Requirement: Server-Sent Events

Hub SHALL отдавать `GET /api/events` как `text/event-stream` с именованными событиями и JSON в `data`. Каждое событие MUST получать только его пользователь; при отсутствии событий Hub MUST отправлять `ping` каждые 20 секунд.

#### Scenario: Подключение к SSE
- **WHEN** авторизованный пользователь открывает `/api/events`
- **THEN** Hub создаёт очередь событий этого пользователя
- **AND** сразу отправляет `ping`

#### Scenario: Прогресс загрузки
- **WHEN** статус или прогресс загрузки меняется
- **THEN** Hub публикует событие `download` с `DownloadItemOut`
- **AND** только этому пользователю

#### Scenario: Статус ассистента
- **WHEN** задача ассистента меняет статус
- **THEN** Hub публикует `assistant` с `{id, status}`

#### Scenario: Изменение библиотеки
- **WHEN** библиотека изменена, импортирована или у трека снят ♥
- **THEN** Hub публикует `library` с типом изменения
- **AND** идентификаторы (`album_id`, `track_id`, `track_uids`) передаются только там, где они есть у публикатора; `starred`/`unstarred` могут быть без `track_uids`

#### Scenario: Медленный клиент
- **WHEN** очередь SSE заполнена
- **THEN** Hub отбрасывает новые сообщения для этого клиента
- **AND** не блокирует остальных подписчиков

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

### Requirement: Обновления Android-приложения

Hub SHALL раздавать манифест обновлений, полный APK и неизменяемые артефакты по адресам `/app/latest.json`, `/app/latest.apk`, `/app/artifacts/*`. Манифест MUST проверять размеры и SHA-256, а патчи MUST предлагаться только для корректной базовой версии.

#### Scenario: Манифест обновления
- **WHEN** клиент вызывает `/app/latest.json`
- **THEN** Hub возвращает `versionCode`, `versionName`, `notes`, `size`, `sha256` и `url`
- **AND** при наличии валидного `full` добавляет `full` и `patches`

#### Scenario: Полный APK
- **WHEN** клиент вызывает `/app/latest.apk`
- **THEN** Hub отдаёт текущий APK как `application/vnd.android.package-archive`

#### Scenario: Патч
- **WHEN** клиент скачивает `/app/artifacts/patch-<sha256>.bsdiff`
- **THEN** Hub отдаёт файл с `Cache-Control: immutable`
- **AND** проверяет, что имя, размер и SHA-256 соответствуют артефакту

#### Scenario: Нет сборки
- **WHEN** `latest.json` отсутствует или повреждён
- **THEN** Hub возвращает `404` «Нет сборки приложения»

### Requirement: Административная аналитика

Hub SHALL предоставлять администратору read-only аналитику прослушивания, вкуса, миксов, волн и матрицы пользователей. Все ответы MUST иметь `Cache-Control: no-store`; запросы MUST NOT изменять данные и MUST NOT ходить в сеть, кроме embedder facets на время перехода. Карта вкуса MUST отдавать причину недоступности звукового признака, включая недоступность pgvector.

#### Scenario: Обзор

- **WHEN** администратор вызывает `/api/admin/insights/overview`
- **THEN** Hub возвращает агрегаты по пользователям за период
- **AND** исключает пользователей из `analytics.exclude_users`, если не передан `include_excluded=true`

#### Scenario: Вкус пользователя

- **WHEN** администратор открывает taste-отчёт
- **THEN** Hub использует те же расчёты, что и рекомендации
- **AND** возвращает вклад событий и ограничения модели

#### Scenario: Карта вкуса

- **WHEN** администратор запрашивает карту
- **THEN** Hub возвращает точки в звуковом пространстве или `available: false` с причиной, если звуковой признак недоступен (`model_v1`, `embedder_off`, `embedder_down`, `embedder_timeout`, `embedder_stale_space` или `pgvector_unavailable`)

#### Scenario: Причина недоступности звукового признака

- **WHEN** расширение `vector` или таблицы хранилища векторов отсутствуют
- **THEN** карта вкуса возвращает `available: false` и `reason: pgvector_unavailable`
- **AND** остальные отчёты аналитики продолжают работать
- **AND** ошибка не возвращает `500`

#### Scenario: Неверный период

- **WHEN** даты периода перевёрнуты, слишком длинные или некорректны
- **THEN** Hub возвращает `422`

#### Scenario: Неизвестный пользователь

- **WHEN** запрошен несуществующий пользователь, микс, волна или трек
- **THEN** Hub возвращает `404`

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

### Requirement: Раздача PWA

Hub SHALL раздавать собранную PWA из `hub/app/static` и отдельное админ-приложение из `hub/app/admin_static` по пути `/admin/`, а также MUST отдавать `index.html` PWA для клиентских маршрутов PWA и `index.html` админ-приложения для клиентских маршрутов `/admin/*`. Запросы к несуществующим `/api/*` MUST возвращать JSON `404`, а не HTML. Маршруты `/admin` и `/admin/*` MUST NOT перехватывать `/api/*`, `/app/*`, `/healthz`, `/share-target` и маршруты PWA. Отсутствующие файлы статики админ-приложения по `/admin/assets/*` MUST возвращать `404`.

#### Scenario: Корневой маршрут
- **WHEN** клиент открывает `/`
- **THEN** Hub отдаёт `index.html` PWA

#### Scenario: Клиентский маршрут
- **WHEN** клиент открывает неизвестный путь без `/api/` и не `/admin`
- **THEN** Hub отдаёт `index.html` для hash-роутера PWA

#### Scenario: Неизвестный API
- **WHEN** клиент открывает несуществующий `/api/...`
- **THEN** Hub возвращает JSON `404`

#### Scenario: Service worker
- **WHEN** клиент запрашивает `sw.js` или `manifest.webmanifest`
- **THEN** Hub отдаёт файл с `Cache-Control: no-cache`

#### Scenario: Корень админ-приложения
- **WHEN** клиент открывает `/admin`
- **THEN** Hub отвечает редиректом `308` на `/admin/`

#### Scenario: Маршруты админ-приложения
- **WHEN** клиент открывает `/admin/` или клиентский маршрут `/admin/settings`
- **THEN** Hub отдаёт `index.html` админ-приложения

#### Scenario: Статика админ-приложения
- **WHEN** клиент запрашивает существующий файл `/admin/assets/...`
- **THEN** Hub отдаёт этот файл
- **AND** запрос отсутствующего файла `/admin/assets/...` возвращает `404`, а не HTML

#### Scenario: Нет сборки админ-приложения
- **WHEN** статика админ-приложения отсутствует в образе или окружении
- **THEN** запросы `/admin` и `/admin/*` возвращают `404` с русским `detail`
- **AND** PWA и остальные маршруты продолжают работать

#### Scenario: Существующие маршруты не перехвачены
- **WHEN** клиент запрашивает `/app/latest.json`, `/healthz`, `/share-target` или маршрут PWA
- **THEN** Hub отвечает по существующему контракту

### Requirement: Клиентские режимы и мост Android

Hub SHALL поддерживать PWA в браузере и PWA внутри Android WebView. Embedded-режим MUST определяться наличием параметра `embedded` (в том числе `embedded=0`), объектом `WeaverAndroid` или User-Agent `WeaverAndroid/<version>`; iOS сейчас не поддерживается.

#### Scenario: Обычный браузер
- **WHEN** PWA открыта без Android-моста
- **THEN** доступны экраны standalone-сервиса и страничный плеер

#### Scenario: Android WebView
- **WHEN** PWA открыта внутри приложения
- **THEN** навигация остаётся нативной, а PWA показывает только разделы Хаба

#### Scenario: Нативный плеер
- **WHEN** доступен `WeaverAndroid.playQueue` или `playWave`
- **THEN** PWA передаёт очередь или волну нативному плееру
- **AND** страничный плеер не играет одновременно

#### Scenario: iOS
- **WHEN** клиент не является PWA, Android WebView или Android-приложением
- **THEN** Hub не обещает отдельный iOS-контракт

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

### Requirement: Публичные адреса Hub

Hub SHALL удалить `public_music_url` из `MeOut`/`/api/auth/me`, `music_url` из `/api/auth/options`, а также `player_seen_at` из админских ответов. `public_hub_url` MUST остаться.

#### Scenario: Ответ входа
- **WHEN** клиент вызывает `/api/auth/me`
- **THEN** ответ содержит `public_hub_url`
- **AND** не содержит `public_music_url`/`music_url`

#### Scenario: Админский список
- **WHEN** администратор вызывает `/api/admin/users`
- **THEN** в ответе нет `player_seen_at`

### Requirement: Планировщик ежедневного обслуживания переживает ошибки

Hub SHALL продолжать планировщик ежедневного обслуживания после неожиданного исключения из `run_daily`. Ошибка MUST логироваться и MUST NOT завершать фоновую задачу.

#### Scenario: Ошибка run_daily
- **WHEN** `run_daily` завершается неожиданным исключением
- **THEN** Hub логирует ошибку
- **AND** не пробрасывает её из планировщика
- **AND** следующая плановая попытка всё равно выполняется

#### Scenario: Отмена задачи
- **WHEN** планировщик отменяют при остановке приложения
- **THEN** `CancelledError` не превращается в обычную ошибку
- **AND** задача завершается как отменённая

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

### Requirement: Навигация «Назад» в пределах раздела PWA

Hash-роутер PWA SHALL хранить в `history.state` аддитивные поля источника перехода: `idx` (счётчик in-app
записей), `from` (полный hash-маршрут предыдущей in-app записи) и `fromSection` (раздел предыдущей записи). При
push-переходе (`navigate(to, {replace: false})`) поля MUST заполняться текущим маршрутом и его разделом, при
`replace` (синхронизация query, редирект, fallback) MUST сохраняться прежние `from`/`fromSection` и `idx`
текущей записи. Повторный push на тот же hash MUST быть no-op. Старые записи без `from`/`fromSection` MUST
трактоваться как прямой вход (deep-link).

Раздел MUST определяться по пути маршрута без query: каталог (`/search`, `/taste`, `/artist`, `/album`,
`/mix` и их вложенные маршруты), загрузки (`/downloads*`), библиотека (`/library*`, `/liked`, `/artists`,
`/lib/*`, `/playlists`, `/playlist/*`), ассистент (`/assistant*`), админка (`/admin*`), импорт (`/import*`),
загрузка файлов (`/upload`), «Ещё» (`/more`, `/password`), share (`/share`), home (`/home`), player
(`/player`); неизвестные пути MUST попадать в отдельный раздел `other`.

Кнопка «Назад» (`PageHeader` и экранные back-кнопки `Album`, `Artist`, `Mix`) SHALL возвращать по browser
history только если `idx > 0`, присутствует `from` и раздел предыдущей in-app записи (из `fromSection` или
вычисленный из `from`) совпадает с разделом текущего маршрута. Если предыдущая запись относится к другому
разделу, `from` отсутствует или истории нет, MUST выполняться `replace`-переход на переданный страницей
родительский `fallback` в рамках текущего раздела без вызова `history.back()` через чужие разделы. Прямой
deep-link MUST вести на родительский `fallback`; multi-level переходы внутри одного раздела MUST сохраняться
через историю. Кнопка «Свернуть» плеера (`Player`) MUST сохранять прежнюю логику браузерной истории
(`idx > 0` → `history.back()`, иначе `/home` с `replace`) и MUST NOT использовать раздельное правило «Назад».

Изменение MUST NOT менять API, схему БД, фоновые задачи и контракт Android-моста; `history.state` MUST оставаться
обратно совместимым.

#### Scenario: Предыдущая запись того же раздела

- **WHEN** пользователь перешёл `search → album → artist` и нажимает «Назад» на экране исполнителя
- **THEN** кнопка возвращает на экран альбома по истории
- **AND** повторное нажатие «Назад» возвращает на экран поиска, сохраняя multi-level навигацию внутри раздела

#### Scenario: Предыдущая запись из другого раздела

- **WHEN** пользователь открыл `/downloads/123` из `/search` и нажимает «Назад»
- **THEN** router не вызывает браузерный back через каталог
- **AND** текущая запись заменяется на родительский `fallback` раздела загрузок (`/downloads`)

#### Scenario: Прямой вход или deep-link

- **WHEN** пользователь открыл `/library/album/42` напрямую без in-app истории или с legacy `history.state` без `from`
- **THEN** «Назад» выполняет `replace`-переход на `/library`
- **AND** браузерная история не уводит в другой раздел или за пределы приложения

#### Scenario: Вложенный экран админки

- **WHEN** пользователь перешёл `admin → user → track` и нажимает «Назад» на экране веса трека
- **THEN** кнопка возвращает к пользователю по истории
- **AND** прямой вход на тот же экран ведёт на переданный fallback в рамках раздела `admin`

#### Scenario: Сворачивание плеера

- **WHEN** пользователь нажимает «Свернуть» на экране плеера `/player`
- **THEN** используется прежняя логика браузерной истории: при наличии in-app истории выполняется `history.back()`
- **AND** при её отсутствии выполняется `replace`-переход на `/home`

#### Scenario: Replace и редиректы сохраняют происхождение

- **WHEN** экран синхронизирует query-параметры или выполняет редирект через `navigate(..., {replace: true})`
- **THEN** `idx`, `from` и `fromSection` текущей записи сохраняются
- **AND** последующая кнопка «Назад» принимает решение по тому же разделу
