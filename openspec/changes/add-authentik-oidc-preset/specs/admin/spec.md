## ADDED Requirements

### Requirement: Пресет Authentik для OIDC-провайдеров в админке

Экран OIDC-провайдеров `/admin/#/oidc` SHALL предоставлять готовый пресет «Authentik» для нового и редактируемого OIDC-провайдера, который только заполняет поля формы и не выполняет сетевых запросов и не сохраняет провайдера самостоятельно. Пользователь MUST вводить базовый URL Authentik и Application slug; пресет MUST вычислять и заполнять `issuer` = `<base>/application/o/<slug>/`, `discovery_url` = `<base>/application/o/<slug>/.well-known/openid-configuration`, scopes `openid email profile` и title `Authentik`. Имя нового провайдера по умолчанию MUST быть `authentik` и MUST оставаться редактируемым; при редактировании существующего провайдера имя MUST NOT меняться. Пресет MUST нормализовать base URL (trim, добавление `https://` при отсутствии схемы, удаление хвостовых `/`) и slug (trim, удаление ведущих/хвостовых `/`, безопасное кодирование в пути) и MUST безопасно обрабатывать пустые и некорректные значения с русскими ошибками/подсказками. Все поля формы MUST оставаться редактируемыми; при ручной правке `issuer`/`discovery_url` пресет MUST NOT перезаписывать их автоматически. Пресет MUST NOT придумывать или подставлять Client ID/Secret: они остаются полями пользователя, а сохранение MUST идти существующим `PUT /api/admin/oidc/providers/{name}`. Backend, API, БД, схемы, существующая валидация, секреты и аудит MUST NOT меняться.

#### Scenario: Создание провайдера по пресету Authentik
- **WHEN** администратор открывает форму нового провайдера через «Пресет Authentik» и вводит базовый URL `https://auth.example.com/` и slug приложения `weaver`
- **THEN** форма заполняет `issuer` = `https://auth.example.com/application/o/weaver/`, `discovery_url` = `https://auth.example.com/application/o/weaver/.well-known/openid-configuration`, scopes `openid email profile`, title `Authentik` и имя `authentik`
- **AND** поля остаются редактируемыми, а Client ID/Secret пусты и вводятся пользователем отдельно

#### Scenario: Нормализация ввода
- **WHEN** администратор вводит base URL с пробелами, без схемы или с хвостовыми слэшами, а slug с ведущими/хвостовыми слэшами
- **THEN** пресет нормализует base URL (добавляет `https://` при отсутствии схемы, удаляет хвостовые `/`) и slug (trim, удаляет `/` по краям)
- **AND** для пустых или некорректных значений показывает русскую ошибку/подсказку и не заполняет `issuer`/`discovery_url` небезопасными значениями

#### Scenario: Редактирование существующего провайдера по пресету
- **WHEN** администратор открывает «Изменить» у существующего провайдера и применяет пресет Authentik
- **THEN** имя, `client_id` и Client secret сохраняются как в форме (секрет не очищается и не требуется повторно, если identity-поля не менялись)
- **AND** по шаблону меняются только `issuer`, `discovery_url`, scopes и title
- **AND** при изменении `issuer`/`discovery_url` действует существующее правило бэкенда о необходимости нового секрета или явной очистки

#### Scenario: Ручная правка и отсутствие автозаполнения секретов
- **WHEN** администратор вручную меняет `issuer` или `discovery_url` после применения пресета
- **THEN** пресет не перезаписывает изменённое поле автоматически
- **AND** Client ID/Secret не заполняются пресетом, а форма не отправляется автоматически

### Requirement: Redirect URI и инструкция Authentik

Экран OIDC-провайдеров SHALL при активном пресете Authentik показывать готовый Redirect URI вида `<PUBLIC_HUB_URL или origin>/api/auth/oidc/<name>/callback` с кнопкой копирования и краткую пошаговую инструкцию Authentik. `PUBLIC_HUB_URL` MUST браться из `me.public_hub_url`, при пустом значении MUST использоваться `window.location.origin`. Инструкция MUST описывать создание Application в Authentik, Provider type OAuth2/OpenID Provider, Client type Confidential, добавление Redirect URI, scopes `openid email profile`, копирование Client ID и Client Secret из Authentik в поля формы и выбор Signing Key. Redirect URI MUST пересчитываться при изменении имени провайдера. Секреты MUST NOT логироваться и MUST NOT отображаться в интерфейсе.

#### Scenario: Redirect URI по public_hub_url
- **WHEN** у администратора задан `public_hub_url = https://weaver.example.com` и имя провайдера `authentik`
- **THEN** блок пресета показывает Redirect URI `https://weaver.example.com/api/auth/oidc/authentik/callback`
- **AND** кнопка «Копировать» копирует это значение в буфер обмена и сообщает об успехе или ошибке

#### Scenario: Redirect URI без public_hub_url
- **WHEN** `public_hub_url` пуст
- **THEN** Redirect URI строится от `window.location.origin` (например, `http://localhost:8080/api/auth/oidc/authentik/callback`)
- **AND** при изменении имени провайдера показанный Redirect URI обновляется

#### Scenario: Инструкция и сохранение существующих сценариев
- **WHEN** администратор видит блок пресета Authentik
- **THEN** отображается пошаговая инструкция Applications → Create Application, Provider type OAuth2/OpenID Provider, Client type Confidential, Redirect URI, Scopes `openid email profile`, копирование Client ID/Secret и Signing Key
- **AND** валидация, сохранение, обработка конфликтов, история, включение/выключение и удаление провайдеров работают как раньше
