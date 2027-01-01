## MODIFIED Requirements

### Requirement: Извлечение треков из ссылок

Hub SHALL извлекать треки из ссылок Yandex Music, YouTube/YouTube Music и Spotify без LLM. Данные ссылки MUST считаться точными; неподдерживаемая ссылка MUST завершать задачу ошибкой. Для Spotify MUST использоваться общий публичный разбор embed-страницы без Spotify Web API, OAuth, Premium, стриминга и без использования или возврата `audioPreview`/аудиополей.

#### Scenario: Ссылка Yandex Music
- **WHEN** пользователь отправляет ссылку на плейлист, альбом или трек Yandex Music
- **THEN** Hub получает точный список через Yandex Music API

#### Scenario: Ссылка YouTube
- **WHEN** пользователь отправляет ссылку YouTube или YouTube Music
- **THEN** Hub извлекает список через yt-dlp без скачивания аудио

#### Scenario: Ссылка Spotify
- **WHEN** пользователь отправляет публичную ссылку Spotify
- **THEN** Hub читает embed-страницу и извлекает доступные треки
- **AND** использует тот же публичный парсер, что и поиск, без Spotify API/Premium и без `audioPreview`

#### Scenario: Неподдерживаемая ссылка
- **WHEN** ссылка не относится к поддерживаемым сервисам
- **THEN** задача завершается с `PermanentError`
