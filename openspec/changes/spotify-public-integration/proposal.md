## Why

Spotify Web API и OAuth требуют Premium-аккаунт и недоступны владельцу, поэтому интеграция не может опираться на официальный API. При этом у пользователей есть публичные ссылки Spotify, которые можно разбирать через публичную embed-страницу без входа и без аудио, а экспорт аккаунта Spotify уже импортируется, но не умеет обновляться повторной загрузкой свежего экспорта. Нужно дать не-Premium сценарии: резолв ссылок Spotify в поиске PWA и синхронизацию импорта по новому экспорту, не нарушая безопасность, существующие контракты и запрет на аудио/стриминг Spotify.

## What Changes

### Текущее поведение (As-Is)

- `hub/app/ai/links.py` уже читает `__NEXT_DATA__` embed-страницы Spotify для ассистента (плейлист/альбом/трек), но только как внутренний экстрактор; в PWA поиск по ссылке Spotify не поддерживается.
- `POST /api/imports/spotify` создаёт новый `Import` (`source="spotify"`, `method="file"`) из `Playlist*.json`/`YourLibrary.json`; повторная загрузка создаёт новый импорт и новые плейлисты, `POST /api/imports/{id}/sync` для `method=file` отвечает `409`.
- Импортированные Spotify likes/playlists/albums/artists уже попадают в Hub и питают библиотеку/рекомендации; импортированные ♥ не считаются собственным выбором пользователя (`recommendations`).
- Spotify API/OAuth не используются; аудио и превью Spotify (`audioPreview`) нигде не отдаются и не используются.

### Предлагаемое изменение

- Новый публичный резолвер `hub/app/spotify_public.py` (общий парсер с `ai/links.py` без изменения поведения ассистента): разбор ссылок `open.spotify.com/{track,album,playlist}/<id>` (включая `/intl-xx/`, `/embed/`, query-параметры), `spotify:{track,album,playlist}:<id>`, short-links `spotify.link`/`spotify.app.link` через `net_guard.safe_request` и ручные редиректы; чтение embed-страницы `https://open.spotify.com/embed/{kind}/{id}` и нормализация метаданных без `audioPreview`.
- Новый endpoint `GET /api/search/spotify-link?url=...` под `current_user` с лимитом `search`, TTL-кэшем, лимитом размера ответа, таймаутом и русскими ошибками (`400`/`404`/`451`/`502`/`429`); нормализованный JSON `SpotifyLinkOut` (`kind`, `title`, `artists`, `cover_url`, `release_date?`, `explicit?`, `tracks[]`, `track_count`, `truncated?`, `source="spotify"`).
- PWA `Search.tsx`: распознавание Spotify-ссылки/URI, специальный результат резолвера вместо обычного каталога (карточка трека/альбома/плейлиста с кнопками «Скачать», «Скачать альбом», «Скачать все», «Скачать и создать плейлист», «Искать в каталоге»); placeholder «Исполнитель, альбом, трек или ссылка Spotify»; ссылка не пишется в историю поиска; обычный поиск и вкладки не ломаются.
- Синхронизация Spotify file-импорта: новый endpoint `POST /api/imports/{id}/spotify` с повторной загрузкой свежего экспорта; стабильные `external_id` плейлистов, сохранение `ImportCollection.playlist_uid`/`track_uids`/`selected` и маппингов `ImportItem`; новые элементы — `pending`, исчезнувшие — `skipped` с `removed: true`; `apply.sync_playlists` удаляет исчезнувшие треки из Hub-плейлиста, ♥ не снимаются; diff (добавлено/удалено/без изменений) в ответе и UI `Import.tsx` («Обновить экспорт»); для Яндекса поведение не меняется.
- Документация README/API.md: ссылки Spotify в поиске, лимиты/ошибки, обновление экспорта, отсутствие Premium/Spotify API/аудио.
- Тесты backend/web, проверки ruff/pyright/typecheck/build, `openspec validate --strict`, финальный `council-validate`.

## Capabilities

### New Capabilities
- нет: поведение относится к существующим доменам поиска/импорта и ассистента.

### Modified Capabilities
- `catalog-acquisition`: новый резолвер публичных ссылок Spotify в поиске (track/album/playlist), ошибки/недоступность, безопасность и запрет Premium/аудио; обновление импорта Spotify export повторной загрузкой (diff, сохранение плейлистов, удаление исчезнувших треков, лайки не снимаются).
- `assistant`: уточнение существующего требования извлечения треков из ссылок — Spotify-ссылка читается через общий публичный парсер/embed, без Spotify API/Premium и без `audioPreview`; поведение ассистента не меняется.

## Impact

- **Домены/спецификации**: `catalog-acquisition` (поиск, импорт/синк), `assistant` (общий парсер ссылок); `security` соблюдается через существующий `net_guard` без изменения требований; `recommendations`/`library` не меняют контракт (импортированные данные уже используются, ♥ из импорта по-прежнему не считаются собственным выбором).
- **Backend**: новый `app/spotify_public.py`, общий парсер ссылок/embed (рефакторинг `app/ai/links.py` без изменения внешнего поведения), новый роутер/endpoint в `app/api/search.py`, новый endpoint синка в `app/api/imports.py`, правки `app/imports/sources/spotify.py` (стабильные id) и `app/imports/core.py` (синк отсутствующих коллекций/элементов для Spotify), схемы `app/api/schemas.py`.
- **API**: аддитивно — `GET /api/search/spotify-link`, `POST /api/imports/{id}/spotify`; существующие `GET /api/search*`, `POST /api/imports/spotify`, `/api/imports/{id}/sync` и контракт `/app/*`/`WeaverAndroid` не ломаются.
- **БД**: схема не меняется, Alembic-миграция не требуется; используются существующие JSONB-поля/таблицы импорта. `StreamingHistory_music_*.json` в скоуп не входит (открытый вопрос: требует отдельной модели вкусового сигнала).
- **Фоновые задачи**: используются существующие `import_resolve`/`import_playlists`/`import_finish` после синка; новых job kinds нет.
- **Клиенты**: PWA (`web/src/pages/Search.tsx`, `Import.tsx`, `api/types.ts`, `client.ts`, новый компонент результата); Android-контракт не меняется.
- **Проверка**: backend pytest (парсинг ссылок/URI/short-link, embed track/album/playlist на фикстурах, 404/451/битый HTML/SSRF/размер/таймаут/rate limit, sync импорта с добавлением/удалением, сохранение `playlist_uid`, лайки не снимаются), web typecheck/build/тесты, `ruff check`, `ruff format --check`, `pyright`, `openspec validate spotify-public-integration --strict`, финальный `council-validate`.
