## 1. OpenSpec-артефакты

- [x] 1.1 Создать `openspec/changes/add-authentik-oidc-preset/`: `.openspec.yaml` (spec-driven), `proposal.md`, `design.md`, `specs/admin/spec.md` (delta) и `tasks.md` на русском с английскими заголовками требований/сценариев.
- [x] 1.2 Проверить `openspec validate add-authentik-oidc-preset --strict`.

## 2. Клиентский пресет Authentik

- [x] 2.1 Добавить `admin/src/lib/oidcPresets.ts` (без React): данные пресета, `normalizeAuthentikBaseUrl`, `normalizeAuthentikSlug`, `authentikIssuer`, `authentikDiscoveryUrl`, `oidcRedirectUri`, `buildAuthentikPreset`.
- [x] 2.2 Обеспечить устойчивость helper'а: пустой/некорректный ввод не бросает исключений, возвращает пустые поля и русские ошибки, переданное имя сохраняется, имя по умолчанию `authentik`.

## 3. Админ-интерфейс

- [x] 3.1 В `admin/src/pages/OidcPage.tsx` добавить кнопку «Пресет Authentik» в шапке и секцию пресета в форме (создание и редактирование): поля «Адрес Authentik» и «Slug приложения Authentik», автозаполнение/кнопка «Заполнить по пресету», ручные флаги для issuer/discovery, сохранение name/client_id/secret при редактировании.
- [x] 3.2 Добавить блок «Redirect URI для Authentik» с копированием (`navigator.clipboard` + fallback), пересчётом по имени и пошаговой инструкцией Authentik; русские подписи/aria и мобильная адаптивность.
- [x] 3.3 В `admin/src/App.tsx` передать `publicHubUrl={me.public_hub_url ?? ''}` в `OidcPage`.

## 4. Документация и тесты

- [x] 4.1 Обновить `README.md`: раздел OIDC с примером/инструкцией Authentik (issuer/discovery/Redirect URI/scopes и использование пресета в `/admin/#/oidc`).
- [x] 4.2 Добавить `admin/test/oidcPresets.test.ts` на Node test runner без новых зависимостей; покрыть нормализацию base URL/slug, issuer/discovery, Redirect URI с `public_hub_url` и fallback origin, пустые/некорректные входы, scopes/title/имя по умолчанию и сохранение переданного имени.

## 5. Проверки и финал

- [x] 5.1 Прогнать `cd admin && npm run typecheck && npm run build` и unit-тест helper'а.
- [x] 5.2 Прогнать baseline `cd web && npm run typecheck && npm run build && npm run test` (web не менялся) и `openspec validate add-authentik-oidc-preset --strict`.
- [x] 5.3 Закоммитить изменения (без push/merge) и сообщить SHA, использование пресета и результаты гейтов.
