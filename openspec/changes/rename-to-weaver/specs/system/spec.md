## MODIFIED Requirements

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

#### Scenario: Старый Android-мост
- **WHEN** PWA открыта в старом Android-приложении с объектом `HomeMusicAndroid` или User-Agent `HomeMusicAndroid/<version>`
- **THEN** Hub и PWA не обязаны определять embedded-режим по старому имени
- **AND** legacy-алиас не поддерживается

#### Scenario: iOS
- **WHEN** клиент не является PWA, Android WebView или Android-приложением
- **THEN** Hub не обещает отдельный iOS-контракт
