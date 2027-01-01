## 1. Публичный резолвер Spotify и общий парсер

- [x] 1.1 Вынести в `hub/app/spotify_public.py` разбор ссылок/URI/short-link (`open.spotify.com/{track,album,playlist}/<id>` с `/intl-xx/`, `/embed/`, query; `spotify:{kind}:{id}`; `spotify.link`/`spotify.app.link`), извлечение `__NEXT_DATA__` → `entity` и нормализацию `SpotifyLinkOut`/`SpotifyLinkTrackOut` без аудиополей (`audioPreview` запрещён); проверить unit-тестами все форматы и нормализацию track/album/playlist (включая `release_date`, `explicit`, `cover_url`, `track_count`, `truncated`, `spotify_uri`, `album` для альбома) на фикстурах.
- [x] 1.2 Перевести `hub/app/ai/links.py` на общий парсер без изменения поведения ассистента и текстов его ошибок; убедиться, что существующие `test_ai_links.py` и тесты short-link проходят.
- [x] 1.3 Реализовать сетевое чтение embed и short-link через `app.net.make_client` + `net_guard.safe_request` (`allow_hosts` только `open.spotify.com`, для short — `spotify.link`/`spotify.app.link`/`open.spotify.com`, `strict_hosts=True`, ручные редиректы), `validate_url`, `read_limited` с лимитом байт и таймаутом; проверить тестами на respx: 200, 404, 451, 500, битый HTML/`__NEXT_DATA__`, non-http/чужой хост/`spotify:artist`, SSRF-редирект на `169.254.169.254`/`127.0.0.1`, превышение размера, таймаут; проверить, что `audioPreview` из фикстуры не попадает в сериализованный ответ.
- [x] 1.4 Добавить серверный TTL-кэш успешных результатов резолвера (10 мин, ограниченный размер, экземпляр на приложение/DI, без скрытого глобального синглтона) и проверить тестом, что повторный запрос в пределах TTL не делает новый внешний запрос, а ошибки не кэшируются.

## 2. API поиска Spotify и PWA

- [x] 2.1 Добавить `GET /api/search/spotify-link?url=...` под `current_user` с ограничением длины/валидацией URL, rate limit `search:{user.id}` (`search_limit`/`search_window_s`), `Cache-Control: no-store` и русскими ошибками `400`/`404`/`413`/`429`/`451`/`502`; проверить тестами `401` без сессии, `400` на невалидные ссылки, `429` при превышении лимита, `404`/`451`/`502` для ответов embed и отсутствие `audioPreview`/аудиополей в JSON.
- [x] 2.2 Добавить типы `SpotifyLinkOut`/`SpotifyLinkTrackOut` в `web/src/api/types.ts` и клиент `api.spotifyLink` в `web/src/api/client.ts`; проверить `npm run typecheck`.
- [x] 2.3 Реализовать в `web/src/pages/Search.tsx` распознавание Spotify-ссылки/URI, показ специального результата вместо обычного каталога в табе «Каталог», сохранение работы вкладок «Файлы»/«Без цензуры» и обычного поиска, обновить placeholder на «Исполнитель, альбом, трек или ссылка Spotify», исключить Spotify-ссылку из записи в историю поиска; проверить web-тестом/typecheck.
- [x] 2.4 Реализовать компонент результата Spotify: карточки трека/альбома/плейлиста (обложка, название, исполнители/владелец, длительность, треклист, `truncated`-подсказка), кнопки «Скачать» (`items:[{artist,title,duration_s,explicit}]`), «Скачать альбом» (`items` с `album`), «Скачать все»/«Скачать и создать плейлист» (`new_playlist_name`), «Искать в каталоге», русские состояния загрузки/ошибки; проверить web-тестом и `npm run build`.

## 3. Синхронизация Spotify export

- [x] 3.1 Сделать `external_id` плейлистов в `hub/app/imports/sources/spotify.py` стабильными (hash по названию, не по `len(playlists)`), не меняя формат первого импорта и лимиты; проверить тестом, что добавление/удаление/перестановка файлов не меняет id существующих плейлистов.
- [x] 3.2 Расширить `hub/app/imports/core.py::store_snapshot` (режим для file-синка Spotify, не ломая Яндекс) обработкой исчезнувших коллекций/элементов: новые — `pending`, исчезнувшие — `skipped` с `removed: true`, вернувшиеся — снова `pending`, сохранение `match`/`ref`/`track_id`/`download_item_id` и `playlist_uid`/`track_uids`/`selected`; проверить unit/интеграционными тестами.
- [x] 3.3 Добавить `POST /api/imports/{id}/spotify` (multipart `files`) с проверкой владельца, `source="spotify"`, `method="file"`, отклонением активного импорта `409`, теми же лимитами 32 файла/8 МБ/10 000 записей и разбором через `spotify.parse`; после синка для `preview` оставлять `preview`, для запускавшегося импорта переводить в `running` и ставить `import_resolve`; возвращать `SpotifyImportSyncOut {import, added, removed, unchanged}`; проверить API-тестами первый импорт, повторный синк с добавлением/удалением треков и плейлистов, сохранение `playlist_uid`, удаление трека из Hub-плейлиста через `apply.sync_playlists`, сохранение ♥, `409` для активного/Яндекс-импорта.
- [x] 3.4 Добавить в `web/src/api/types.ts`/`client.ts` тип и вызов синка Spotify; в `web/src/pages/Import.tsx` для Spotify file-импорта (не активного) добавить кнопку/загрузку «Обновить экспорт», показ русского результата diff (добавлено/удалено/без изменений) и обновление состояния; Яндекс-ветку не менять; проверить typecheck/build и тестом UI (если применимо).

## 4. Документация

- [x] 4.1 Обновить `README.md` (раздел переноса музыки): как вставлять Spotify-ссылки в поиск, поддерживаемые форматы, кнопки скачивания/поиска в каталоге, как обновлять экспорт Spotify, что Premium и Spotify API не нужны и аудио/превью не используются, что импортированные данные используются рекомендациями, а `StreamingHistory` не импортируется.
- [x] 4.2 Обновить `hub/API.md`: новые endpoint'ы `GET /api/search/spotify-link` и `POST /api/imports/{id}/spotify`, поля `SpotifyLinkOut`/`SpotifyImportSyncOut`, лимиты, коды ошибок (`400`/`404`/`413`/`429`/`451`/`502`, `409` для активного импорта), `Cache-Control: no-store`, отсутствие `audioPreview`/Spotify API/Premium.

## 5. Проверки и валидация

- [x] 5.1 Запустить backend-тесты затронутых областей (`pytest hub/tests/test_ai_links.py hub/tests/test_security_net.py hub/tests/test_imports.py` и новые тесты резолвера/синка) и убедиться, что все проходят без реальной сети.
- [x] 5.2 Запустить `ruff check`, `ruff format --check` и `pyright` в `hub`; устранить замечания.
- [x] 5.3 Запустить `npm run typecheck` и `npm run build` в `web` (и релевантные web-тесты); убедиться, что обычный поиск/вкладки/Яндекс-импорт не сломаны.
- [x] 5.4 Запустить `openspec validate spotify-public-integration --strict` и убедиться, что change валиден.
- [x] 5.5 Провести финальную валидацию советниками через skill `council-validate` по реализованному change и приложить меморандум с вердиктом; исправить блокеры или вынести их в решения владельца до отметки задач выполненными.

## Меморандум council-validate

**Вердикт: PASS** (после двух раундов исправлений).

**Круг 1 (2 советника: backend/security/sync, frontend/UX):** FIX-FIRST.
- **Backend/security/sync (3 блокера + P2):**
  1. `store_snapshot` ломал ручной `/items/{id}/skip` и Яндекс-импорт (`already_removed`/возврат в pending); removed-логика должна применяться только к Spotify-синку и не трогать ручные skip.
  2. `net_guard`/`spotify_public`: `client.request` без `stream=True` буферизовал весь ответ до `read_limited`; редиректы и short-link не проходили лимит чтения.
  3. `truncated` не срабатывал на реальном embed-плейлисте (нет `trackCount`; 50-трековый лимит считался полным списком).
  P2: `trackList` не-list у track-сущности ронял ассистента; сетевой DNS/EgressError мапился в 400 вместо 502; 429 без no-store; `new_playlist_name` без max_length; тесты лимитов/не-владельца.
- **Frontend (1 P1 + P2/P3):**
  1. «Обновить экспорт» отсутствовала в `preview` (рендер только `<Preview>`, кнопка в `<Progress>`) — preview-синк из спеки/README был недоступен.
  2. Плейлист >100 треков ломал `DownloadIn.items max_length=100` английским 422, не учитывался `max_download_items`; нет web-тестов нового UI; `picked` после синка не пересчитывался.

**Исправления (раунд 1):** коммиты `4f529e2` (manual-skip/Яндекс регрессия, потоковое чтение/лимиты на всех хопах и short-link, эвристика `truncated` для playlist ≥50/по признакам, устойчивый парсер, 502 на сетевые ошибки, no-store 429, max_length, тесты) и `ccf5c1b` (sync-блок вынесен в ImportPage для preview/неактивных, слайс/батчи >100 с русским сообщением, пересчёт picked, web-тесты). Backend re-check — **PASS**.

**Круг 2 (2 верификатора):** найден 1 дефект: после синка запущенного импорта (`status=running`) блок синка/notice скрывался, diff не показывался; `reconcilePicked` мутировал `knownCollections` внутри setState-апдейтера (StrictMode); фронт жёстко резал на 100 вместо батчей.
**Исправление:** коммит `1c0a15d`: notice вынесен в ImportPage и виден после running/done; `reconcilePicked` сделан чистым (picked+known в одном state), StrictMode-safe; >100 треков скачиваются последовательными батчами по 100, первый с `new_playlist_name`, следующие с `playlist_id` из ответа первого; при 422 (меньший `max_download_items`) сервер отдаёт русский detail с фактическим лимитом; тесты/README/API обновлены. Финальный re-check — **PASS**.

**Решения владельца/принятые ограничения:** (1) embed-плейлист Spotify ограничен ~50 треками — отдаётся `truncated=true`; (2) `external_id` плейлиста по названию: переименование создаёт новый плейлист (старые импорты без данных — рабочих инстансов нет); (3) пустой экспорт → 400 (очистка через удаление импорта/плейлиста); (4) `StreamingHistory` не импортируется (Open Question в design), рекомендации уже получают лайки/плейлисты/альбомы/артистов из импорта; (5) резолвер использует общий search-bucket; (6) при недоступности embed (404/451/502) показывается русская ошибка, без Premium/Web API/аудио.

**Доказательства:** `pyright` 0; `ruff check`/`format --check` чисто; Hub `pytest -q -n 4` → **1423 passed / 99 skipped**; web **53 tests** + typecheck/build; `openspec validate spotify-public-integration --strict` valid; живые проверки: `open.spotify.com/track/2hhGjYncdykHxnxuqMURnN` → «原子崩し» / «KISIDA KYODAN & THE AKEBOSHI ROCKETS» / 208 c (audioPreview отсутствует), embed-плейлист `37i9dQZF1E8OQNWfeaKLtN` → 50 треков, `truncated=true`. Task ids: pass 1 — `task_2e31905a8a82`, `task_1f8c7f49117a`; fix — `task_6f487e19530f`, `task_ec2c038b1e4d`; финальный re-check — `task_87773a3f4c31`.

**Уверенность:** высокая (код/тесты/живой резолвер). Остаточный риск: формат embed-страницы Spotify может измениться (ошибки обрабатываются русским 502), geo-блокировки (451), лимит 50 треков embed.

**Ростер:** 2 советника (pass 1) + 2 верификатора (re-check) + финальный re-check; фолбэков не было.
