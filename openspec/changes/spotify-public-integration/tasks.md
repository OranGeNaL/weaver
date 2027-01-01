## 1. Публичный резолвер Spotify и общий парсер

- [ ] 1.1 Вынести в `hub/app/spotify_public.py` разбор ссылок/URI/short-link (`open.spotify.com/{track,album,playlist}/<id>` с `/intl-xx/`, `/embed/`, query; `spotify:{kind}:{id}`; `spotify.link`/`spotify.app.link`), извлечение `__NEXT_DATA__` → `entity` и нормализацию `SpotifyLinkOut`/`SpotifyLinkTrackOut` без аудиополей (`audioPreview` запрещён); проверить unit-тестами все форматы и нормализацию track/album/playlist (включая `release_date`, `explicit`, `cover_url`, `track_count`, `truncated`, `spotify_uri`, `album` для альбома) на фикстурах.
- [ ] 1.2 Перевести `hub/app/ai/links.py` на общий парсер без изменения поведения ассистента и текстов его ошибок; убедиться, что существующие `test_ai_links.py` и тесты short-link проходят.
- [ ] 1.3 Реализовать сетевое чтение embed и short-link через `app.net.make_client` + `net_guard.safe_request` (`allow_hosts` только `open.spotify.com`, для short — `spotify.link`/`spotify.app.link`/`open.spotify.com`, `strict_hosts=True`, ручные редиректы), `validate_url`, `read_limited` с лимитом байт и таймаутом; проверить тестами на respx: 200, 404, 451, 500, битый HTML/`__NEXT_DATA__`, non-http/чужой хост/`spotify:artist`, SSRF-редирект на `169.254.169.254`/`127.0.0.1`, превышение размера, таймаут; проверить, что `audioPreview` из фикстуры не попадает в сериализованный ответ.
- [ ] 1.4 Добавить серверный TTL-кэш успешных результатов резолвера (10 мин, ограниченный размер, экземпляр на приложение/DI, без скрытого глобального синглтона) и проверить тестом, что повторный запрос в пределах TTL не делает новый внешний запрос, а ошибки не кэшируются.

## 2. API поиска Spotify и PWA

- [ ] 2.1 Добавить `GET /api/search/spotify-link?url=...` под `current_user` с ограничением длины/валидацией URL, rate limit `search:{user.id}` (`search_limit`/`search_window_s`), `Cache-Control: no-store` и русскими ошибками `400`/`404`/`413`/`429`/`451`/`502`; проверить тестами `401` без сессии, `400` на невалидные ссылки, `429` при превышении лимита, `404`/`451`/`502` для ответов embed и отсутствие `audioPreview`/аудиополей в JSON.
- [ ] 2.2 Добавить типы `SpotifyLinkOut`/`SpotifyLinkTrackOut` в `web/src/api/types.ts` и клиент `api.spotifyLink` в `web/src/api/client.ts`; проверить `npm run typecheck`.
- [ ] 2.3 Реализовать в `web/src/pages/Search.tsx` распознавание Spotify-ссылки/URI, показ специального результата вместо обычного каталога в табе «Каталог», сохранение работы вкладок «Файлы»/«Без цензуры» и обычного поиска, обновить placeholder на «Исполнитель, альбом, трек или ссылка Spotify», исключить Spotify-ссылку из записи в историю поиска; проверить web-тестом/typecheck.
- [ ] 2.4 Реализовать компонент результата Spotify: карточки трека/альбома/плейлиста (обложка, название, исполнители/владелец, длительность, треклист, `truncated`-подсказка), кнопки «Скачать» (`items:[{artist,title,duration_s,explicit}]`), «Скачать альбом» (`items` с `album`), «Скачать все»/«Скачать и создать плейлист» (`new_playlist_name`), «Искать в каталоге», русские состояния загрузки/ошибки; проверить web-тестом и `npm run build`.

## 3. Синхронизация Spotify export

- [ ] 3.1 Сделать `external_id` плейлистов в `hub/app/imports/sources/spotify.py` стабильными (hash по названию, не по `len(playlists)`), не меняя формат первого импорта и лимиты; проверить тестом, что добавление/удаление/перестановка файлов не меняет id существующих плейлистов.
- [ ] 3.2 Расширить `hub/app/imports/core.py::store_snapshot` (режим для file-синка Spotify, не ломая Яндекс) обработкой исчезнувших коллекций/элементов: новые — `pending`, исчезнувшие — `skipped` с `removed: true`, вернувшиеся — снова `pending`, сохранение `match`/`ref`/`track_id`/`download_item_id` и `playlist_uid`/`track_uids`/`selected`; проверить unit/интеграционными тестами.
- [ ] 3.3 Добавить `POST /api/imports/{id}/spotify` (multipart `files`) с проверкой владельца, `source="spotify"`, `method="file"`, отклонением активного импорта `409`, теми же лимитами 32 файла/8 МБ/10 000 записей и разбором через `spotify.parse`; после синка для `preview` оставлять `preview`, для запускавшегося импорта переводить в `running` и ставить `import_resolve`; возвращать `SpotifyImportSyncOut {import, added, removed, unchanged}`; проверить API-тестами первый импорт, повторный синк с добавлением/удалением треков и плейлистов, сохранение `playlist_uid`, удаление трека из Hub-плейлиста через `apply.sync_playlists`, сохранение ♥, `409` для активного/Яндекс-импорта.
- [ ] 3.4 Добавить в `web/src/api/types.ts`/`client.ts` тип и вызов синка Spotify; в `web/src/pages/Import.tsx` для Spotify file-импорта (не активного) добавить кнопку/загрузку «Обновить экспорт», показ русского результата diff (добавлено/удалено/без изменений) и обновление состояния; Яндекс-ветку не менять; проверить typecheck/build и тестом UI (если применимо).

## 4. Документация

- [ ] 4.1 Обновить `README.md` (раздел переноса музыки): как вставлять Spotify-ссылки в поиск, поддерживаемые форматы, кнопки скачивания/поиска в каталоге, как обновлять экспорт Spotify, что Premium и Spotify API не нужны и аудио/превью не используются, что импортированные данные используются рекомендациями, а `StreamingHistory` не импортируется.
- [ ] 4.2 Обновить `hub/API.md`: новые endpoint'ы `GET /api/search/spotify-link` и `POST /api/imports/{id}/spotify`, поля `SpotifyLinkOut`/`SpotifyImportSyncOut`, лимиты, коды ошибок (`400`/`404`/`413`/`429`/`451`/`502`, `409` для активного импорта), `Cache-Control: no-store`, отсутствие `audioPreview`/Spotify API/Premium.

## 5. Проверки и валидация

- [ ] 5.1 Запустить backend-тесты затронутых областей (`pytest hub/tests/test_ai_links.py hub/tests/test_security_net.py hub/tests/test_imports.py` и новые тесты резолвера/синка) и убедиться, что все проходят без реальной сети.
- [ ] 5.2 Запустить `ruff check`, `ruff format --check` и `pyright` в `hub`; устранить замечания.
- [ ] 5.3 Запустить `npm run typecheck` и `npm run build` в `web` (и релевантные web-тесты); убедиться, что обычный поиск/вкладки/Яндекс-импорт не сломаны.
- [ ] 5.4 Запустить `openspec validate spotify-public-integration --strict` и убедиться, что change валиден.
- [ ] 5.5 Провести финальную валидацию советниками через skill `council-validate` по реализованному change и приложить меморандум с вердиктом; исправить блокеры или вынести их в решения владельца до отметки задач выполненными.
