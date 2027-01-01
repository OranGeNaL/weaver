## MODIFIED Requirements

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
