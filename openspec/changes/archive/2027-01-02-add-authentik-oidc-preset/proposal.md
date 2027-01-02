## Why

Настройка OIDC-провайдера Authentik в админке сейчас требует вручную собирать issuer, discovery URL и Redirect URI и сверяться с документацией Authentik, что легко приводит к опечаткам в путях `/application/o/<slug>/` и неверному redirect URI. Нужен готовый клиентский пресет Authentik, который заполняет поля формы по базовому URL и Application slug, показывает готовый Redirect URI с инструкцией и при этом не меняет бэкенд, API и хранение секретов.

## What Changes

- В `admin/src/lib/oidcPresets.ts` добавляется чистый helper без React: данные пресета Authentik, нормализация Base URL и Application slug, построение `issuer`, `discovery_url`, Redirect URI и полей пресета (`scopes: openid email profile`, `title: Authentik`, имя по умолчанию `authentik`).
- В `/admin/#/oidc` (`admin/src/pages/OidcPage.tsx`) появляется кнопка «Пресет Authentik» для нового провайдера и применение пресета в форме при создании и редактировании: поля Base URL и Application slug, явное/автоматическое заполнение редактируемых полей, блок «Redirect URI для Authentik» с копированием и краткая пошаговая инструкция Authentik.
- `admin/src/App.tsx` передаёт `me.public_hub_url` в `OidcPage` для расчёта Redirect URI (при пустом значении используется `window.location.origin`).
- В `README.md` добавляется раздел про настройку Authentik (issuer/discovery/Redirect URI/scopes и использование пресета).
- Добавляется unit-тест `admin/test/oidcPresets.test.ts` на Node test runner без новых зависимостей.

### Текущее поведение (As-Is)

- Форма OIDC-провайдера в админке содержит только ручной ввод `name`, `title`, `issuer`, `client_id`, `scopes`, `discovery_url`, `client_secret`, `enabled`, `clear_secret` и комментария.
- Пользователь сам составляет URL Authentik и Redirect URI, копирует Client ID/Secret из Authentik и вручную переносит scopes.

### Предлагаемое изменение

- Пресет Authentik — чисто клиентский: он не отправляет сетевых запросов, не сохраняет провайдера и не подставляет Client ID/Secret; сохранение идёт существующим `PUT /api/admin/oidc/providers/{name}`.
- Пресет вычисляет `issuer = <base>/application/o/<slug>/`, `discovery_url = <base>/application/o/<slug>/.well-known/openid-configuration`, scopes `openid email profile`, title `Authentik`, имя нового провайдера по умолчанию `authentik` (редактируемо); при редактировании имя не меняется.
- Redirect URI показывается как `<PUBLIC_HUB_URL или origin>/api/auth/oidc/<name>/callback` и копируется кнопкой.
- Все поля остаются редактируемыми; при ручной правке issuer/discovery пресет не перезаписывает их автоматически. Client ID/Secret остаются полями пользователя, секрет write-only.

## Capabilities

### New Capabilities
- нет.

### Modified Capabilities
- `admin`: экран OIDC-провайдеров в `/admin/` получает требование о готовом пресете Authentik (заполнение полей по Base URL и Application slug, Redirect URI, инструкция, сохранение существующих контрактов API и секретов).

## Impact

- **Домены/спецификации**: `admin` (delta в `specs/admin/spec.md`).
- **Backend/API/БД**: не меняются; endpoint'ы `/api/admin/oidc/providers*`, валидация, шифрование секретов, аудит и конкурентность остаются прежними, миграции не нужны.
- **Клиенты**: `admin/src/lib/oidcPresets.ts` (новый), `admin/src/pages/OidcPage.tsx`, `admin/src/App.tsx`, `admin/test/oidcPresets.test.ts` (новый), `README.md`.
- **Безопасность**: пресет не содержит и не подставляет секреты, не логирует их, не отправляет запросов; Redirect URI строится из `public_hub_url` или origin браузера; slug валидируется и кодируется для пути.
- **Проверка**: unit-тест helper'а через Node test runner, `npm run typecheck && npm run build` в `admin/`, baseline-проверки `web/`, `openspec validate add-authentik-oidc-preset --strict`.
