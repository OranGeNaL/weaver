## Context

См. `proposal.md` — Why. Текущие точки интеграции:

- `hub/app/ai/links.py` содержит рабочий разбор Spotify: `_SPOTIFY_RE`, `_SPOTIFY_URI_RE`, `spotify_next_data`, `spotify_extraction`, `_spotify`, `_spotify_short`. Он используется только ассистентом и не ограничивает размер ответа/кэширует результаты.
- `hub/app/net_guard.py` даёт `validate_url`, `safe_request` (ручные редиректы с проверкой каждого хопа), `read_limited` (лимит байт), `EgressError`/`ResponseTooLarge`.
- `hub/app/api/search.py` уже применяет `rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)`; поиск PWA — `web/src/pages/Search.tsx`, типы — `web/src/api/types.ts`, клиент — `web/src/api/client.ts`.
- `hub/app/imports/core.py::store_snapshot` уже умеет сливать snapshot в существующий импорт по `ImportCollection.external_id`/`ImportItem.external_id`, но не трогает коллекции, отсутствующие в новом snapshot; `hub/app/imports/sources/spotify.py` строит `external_id` плейлиста как `sha256(f"{len(playlists)}:{title}")`, что нестабильно при добавлении/удалении плейлистов.
- `hub/app/imports/apply.py` уже умеет `sync_playlists` (с `replace_tracks`) и `sync_likes` (только добавляет ♥, не снимает), а `handle_fetch` для запущенного импорта переводит его в `running` и ставит `import_resolve`.
- `hub/app/imports/sources/spotify.py::parse` — чистая функция, возвращает `Snapshot`; `POST /api/imports/spotify` — загрузка multipart с лимитами 32 файла / 8 МБ / 10 000 записей.

## Goals / Non-Goals

**Goals:**
- Публичный резолвер Spotify (track/album/playlist) как единый источник метаданных для PWA-поиска и ассистента, без Spotify Web API/OAuth/Premium и без аудио/`audioPreview`.
- Безопасное сетевое чтение embed через существующий `net_guard`, с allowlist, лимитом размера/времени, TTL-кэшем и per-user rate limit.
- Идемпотентное обновление Spotify file-импорта повторной загрузкой экспорта с сохранением Hub-плейлистов (`playlist_uid`), маппингов и ♥.
- Аддитивные API и обратная совместимость существующих endpoint'ов и Яндекс-импорта.

**Non-Goals:**
- Spotify Web API, OAuth/PKCE, Premium-функции, стриминг, загрузка/проксирование аудио или превью.
- Создание новых таблиц/миграций БД; парсинг `StreamingHistory_music_*.json` как вкусового сигнала (см. Open Questions).
- Изменение логики рекомендаций/вкуса: импортированные данные уже попадают в библиотеку/историю/плейлисты и используются существующими механизмами; ♥ из импорта по-прежнему не считается собственным выбором.
- Развитие Android-контракта `/app/*`/`WeaverAndroid`.

## Decisions

### 1. Общий модуль разбора Spotify и нормализация метаданных

Новый `hub/app/spotify_public.py` содержит чистые функции и сервис резолвера:
- `parse_spotify_ref(raw: str)` → `SpotifyRef(kind, id)` или `UnsupportedSpotifyLink`/`SpotifyShortLink`; разбирает `https://open.spotify.com/{track,album,playlist}/<id>`, `/intl-xx/`, `/embed/`, отбрасывает query/fragment, `spotify:{kind}:{id}`, short-хосты `spotify.link`/`spotify.app.link`.
- `spotify_next_data(html)` и `spotify_entity(data)` — извлечение `props.pageProps.state.data.entity`; ошибки формата → доменное исключение с русским текстом.
- `normalize_spotify_ref(kind, entity)` → `SpotifyLinkOut`:
  - `kind`: `track|album|playlist`;
  - `title`: `entity.name` (для track допустим `title`), обрезка/`strip`;
  - `artists`: список имён из `entity.artists[].name`, для track fallback — `subtitle`/`trackList[].subtitle`; в `tracks[]` `artist` — строка `", "`;
  - `cover_url`: из `entity.visualIdentity.image` (выбирается изображение с максимальным `width*height`, либо первый `url`), только `https` URL;
  - `release_date`: `entity.releaseDate.isoString`/`releaseDate` (если присутствует);
  - `explicit`: `entity.isExplicit`/`explicit` (bool);
  - `tracks[]`: из `entity.trackList` только `entityType == "track"` (или отсутствует) с непустым `title`; поля `artist` (из `artists[].name` или `subtitle`), `title`, `album` (для альбома — название альбома; для playlist/трека — `null`, если не задано), `duration_s` (`duration` в мс / 1000, округление или float/int по контракту), `explicit`, `spotify_uri` (`uri` или `spotify:track:<id>`); при отсутствии id/uri — `null`;
  - `track_count`: число треков в `entity.trackCount`/`totalTracks` или `len(trackList)`; `truncated=true`, если объявленное число больше фактически отданного `trackList` (embed-плейлист может отдавать ограниченный список). У реальной embed-сущности Spotify `trackCount`/`totalTracks` вообще отсутствуют (проверено на live `37i9dQZF1E8OQNWfeaKLtN`: `trackList` ровно 50 элементов и никакого счётчика), поэтому для `playlist` действует консервативная эвристика: если счётчика нет и `len(tracks) >= 50` (размер страницы embed), то `truncated=true` и `track_count=len(tracks)`; для `album` — только по явному `trackCount`/`totalTracks` (если появится) или по превышению объявленного числа.
  - `source="spotify"`.
- **Явный allowlist полей**: `audioPreview`, `previews`, `preview_url` и любые аудио-URL никогда не копируются в модель. Pydantic-схема `SpotifyLinkOut`/`SpotifyLinkTrackOut` не содержит аудиополей; тест проверяет отсутствие `audioPreview` в сериализованном ответе даже если он есть во входной фикстуре.

`hub/app/ai/links.py` переиспользует `parse_spotify_ref`/`spotify_next_data`/нормализацию (сохраняя существующие сигнатуры `spotify_next_data`, `spotify_extraction` и тексты ошибок ассистента; адаптер `Extraction` строится поверх нормализованного результата). Альтернатива — дублировать парсер — отклонена из-за расхождений; поломка поведения ассистента покрывается существующими тестами `test_ai_links.py`.

### 2. Сетевое чтение, безопасность, кэш и лимиты

- Внешний запрос только `GET https://open.spotify.com/embed/{kind}/{id}` с `Accept-Language: en`, созданный через существующий `app.net.make_client`.
- `safe_request(..., allow_hosts=("open.spotify.com",), strict_hosts=True, max_redirects=3)`; для short-link: `allow_hosts=("spotify.link","spotify.app.link","open.spotify.com")`, `strict_hosts=True`, затем проверка итогового `urlparse(resp.url)` на точный `open.spotify.com` и `/(?:intl-xx/)?(?:embed/)?(track|album|playlist)/<id>`. Автоматические редиректы отключены (`safe_request` делает `follow_redirects=False`); каждый хоп проходит `validate_url` (private/loopback/link-local запрещены). Учётные данные не передаются.
- `read_limited(resp, SPOTIFY_EMBED_MAX_BYTES)` (предлагается 4 МиB; embed-плейлист на 50 треков меньше) с таймаутом клиента/запроса (предлагается 10 с connect/read, общий `timeout=15`). `ResponseTooLarge` → `413` (или `502` для апстрима? выбираем `413` с русским сообщением «Ответ Spotify слишком большой»).
- Не-200: `404` → 404 «Spotify: не найдено (ссылка устарела или плейлист закрыт)», `451` → 451 «Spotify недоступен в вашем регионе», прочие → 502 «Spotify ответил HTTP N»; сетевые ошибки/таймаут/нечитаемый `__NEXT_DATA__` → 502 с русским текстом. Ошибки не раскрывают внутренние адреса/ответы.
- Кэш: процессный TTL-кэш (10 минут, максимум 256 записей, LRU/очистка истёкших) ключ `(kind, id)` только для успешных нормализованных ответов; отрицательные ответы не кэшируются. Кэш принадлежит экземпляру сервиса/резолвера, создаваемому на старте приложения (по аналогии с `app.services.svc`/DI), а не скрытому глобальному синглтону; функции парсинга остаются чистыми. В multi-worker каждый процесс имеет свой кэш — допустимо, так как это только ускорение и не влияет на корректность.
- Rate limit: существующий `rate_limits.enforce(f"search:{user.id}", cfg.search_limit, cfg.search_window_s)` на endpoint'е (`search_limit=60` по умолчанию), `401` без сессии, `429` с `Retry-After`.
- Входная валидация: `url: str = Query(min_length=1, max_length=2048)`, только `http`/`https`/`spotify:` URI, хост-точное совпадение, kind только из allowlist; `id` по regex `^[A-Za-z0-9]{10,64}$`.

### 3. API контракт поиска и PWA

- `GET /api/search/spotify-link?url=...` → `SpotifyLinkOut`, `Cache-Control: no-store`, ошибки `{"detail": "<русское сообщение>"}`. Схемы в `app/api/schemas.py` (Pydantic `*Out`), роутер — в `app/api/search.py` или отдельный `app/api/spotify_links.py`, подключённый в `main.py`.
- PWA:
  - `web/src/api/types.ts`: `SpotifyLinkTrackOut`, `SpotifyLinkOut`; `client.ts`: `spotifyLink(url, signal)` (обычный запрос, без записи в историю; кэширование ответа можно не добавлять или использовать `cachedGet` с ключом URL — серверный TTL уже есть; выбираем `request` с `Cache-Control: no-store`-семантикой без кэша, чтобы не держать устаревшее).
  - `Search.tsx`: предикат `isSpotifyLink(q)` (URL/URI/short-link); при активном табе «Каталог» и распознанной ссылке вместо `CatalogResults` рендерится `SpotifyLinkResult`; вкладки «Файлы»/«Без цензуры» продолжают работать как раньше. `useEffect` записи истории пропускает Spotify-ссылки.
  - `SpotifyLinkResult`: загрузка/ошибка/`Notice`; карточка трека/альбома/плейлиста с обложкой, названием, исполнителями/владельцем, длительностью, треклистом; кнопки «Скачать», «Скачать альбом», «Скачать все», «Скачать и создать плейлист» (вызывает `startDownload` с `items` и `new_playlist_name`), «Искать в каталоге» (подставляет `artist title` / название в поиск). Русские тексты, `truncated`-подсказка, никаких аудио-кнопок/превью.
  - `placeholder` поля поиска: «Исполнитель, альбом, трек или ссылка Spotify».

### 4. Синхронизация Spotify export

- `POST /api/imports/{id}/spotify` (multipart `files`) — выбран вместо поля `import_id` в `POST /api/imports/spotify`, чтобы не менять контракт первой загрузки и явно отделить создание от обновления. Валидация: владелец (`_own`), `imp.source == "spotify"`, `imp.method == "file"`, иначе `404`/`400`; статус `auth/fetching/running` → `409` «Импорт ещё идёт». Те же лимиты чтения файлов и `spotify.parse` (ошибки → `400`/`413`). Транзакция: разбор вне транзакции, затем одна сессия БД на `store_snapshot` + фиксация статуса/очередей + коммит; при ошибке БД изменения откатываются, внешние файлы уже прочитаны в память (8 МБ).
- Стабильные `external_id` в `spotify.py`:
  - `likes`/`albums`/`artists` — без изменений;
  - плейлист — `playlist:<sha256(title)[:24]>`, а при совпадении названий внутри одного экспорта — детерминированный суффикс по порядку вхождения/содержимому? Для стабильности при перестановке файлов используем `sha256("playlist:" + title)`; дубликаты с одинаковым названием схлопываются в один external_id (как и раньше `_unique`/title-подход), это документируется. Текущий `len(playlists):title` заменяется, так как добавление плейлиста меняло id предыдущих. Старые импорты не переносятся (рабочих инстансов нет), первый импорт ведёт себя так же снаружи.
- `core.store_snapshot`: для Spotify-синка добавить режим/параметр (не ломая Яндекс), который после обработки `snap.collections` помечает элементы коллекций, отсутствующих в новом snapshot, как `skipped` с `raw_json.removed=true` (коллекцию не удаляет, `selected`/`playlist_uid`/`track_uids` сохраняются). Новые строки — `pending` (с `find_existing` для owned, как сейчас). Существующие строки сохраняют `match/ref/track_id/download_item_id` и обновляют `position/raw_json`. Вернувшиеся строки (`skipped` + `removed`) получают `pending` и новый `raw_json`.
- Подсчёт diff: `added` = новые `ImportItem` (ранее не существовавшие в коллекции), `removed` = впервые помеченные `skipped/removed` существующие строки, `unchanged` = остальные активные строки, присутствующие и в новом snapshot (для наглядности можно считать по всем коллекциям). Возвращается `SpotifyImportSyncOut {import: ImportOut, added, removed, unchanged}`; `ImportOut` не расширяется обязательными полями.
- После синка:
  - если `imp.started_at is None` (статус `preview`) — остаётся `preview`, пользователь видит обновлённый предпросмотр и запускает `/start`;
  - если импорт уже запускался (`started_at != None`, статус `done`/`cancelled`/`failed`) — `status="running"`, `finished_at=None`, `error=None`, `enqueue(s, "import_resolve", {"import_id": imp.id}, priority=PRIORITY_IMPORT)`, `notify()`, `core.publish(imp)`. Дальше существующие `import_resolve`/`import_playlists`/`import_finish` вызывают `apply.sync_playlists` (`replace_tracks` удалит исчезнувшие треки, `playlist_uid` переиспользуется) и `apply.sync_likes` (только добавляет ♥, никогда не снимает). `selected` коллекций не меняется; новые элементы наследуют участие коллекции.
- Идемпотентность/retry/частичный сбой: повторная загрузка того же экспорта даёт `added=0`, `removed=0`, не создаёт дублей и не меняет плейлисты; `store_snapshot` идемпотентен по `external_id`; при падении `import_resolve` работают существующие retry/очередь (`RetryLater`/`CatalogDown`), повторный синк безопасен. Ошибка парсинга не меняет существующий импорт (до записи в БД). Параллельные синки одного импорта сериализуются проверкой статуса + блокировкой строки импорта при обновлении (или повторной проверкой в транзакции; при гонке второй запрос получает `409`).
- UI `Import.tsx`: в `Progress` для `imp.source === 'spotify' && imp.method === 'file'` и не-активного статуса — скрытый `<input type=file multiple accept=".json,application/json">` + кнопка «Обновить экспорт», `busy`-состояние, вызов `api.importSpotifySync(imp.id, files)`, показ `Notice` с diff («Добавлено: X, удалено: Y, без изменений: Z»), обновление `ImportOut` в состоянии; для Яндекса существующие кнопки не меняются. После синка запущенного импорта SSE/интервал подхватят прогресс.
- Альтернатива — переиспользовать `/api/imports/{id}/sync` с `method=file` и предварительной загрузкой файлов — отклонена: существующий контракт `/sync` явно возвращает `409` для файлов (сохраняем обратную совместимость теста).

### 5. Метаданные, рекомендации и документация

- Резолвер отдаёт только метаданные для отображения/предзаполнения загрузок; сами загрузки идут существующим `POST /api/downloads` (поиск файлов у провайдеров, matching, library/storage). Никаких обращений к Spotify при скачивании.
- Импорт Spotify уже создаёт `ImportCollection`/`ImportItem`, сопоставляет их с каталогом и библиотекой, ставит локальные ♥, плейлисты Hub, ★ альбомов/артистов; скачанные треки попадают в `tracks` и учитываются рекомендациями/миксами/волной по существующим правилам (импортированные ♥ помечены как импортированные и не считаются собственным выбором). Изменений в `recommendations`/`library` не требуется.
- README (раздел «Перенос музыки…») и `hub/API.md` (таблицы поиска и импорта, ошибки/лимиты) обновляются: как вставлять ссылки Spotify в поиск, какие форматы поддерживаются, лимиты/ошибки, как обновлять экспорт Spotify, что Premium/Spotify API/аудио не используются, а `StreamingHistory` не импортируется.

### 6. БД, миграции и обратная совместимость

- Схема БД не меняется: новых таблиц/колонок нет, Alembic-миграция не требуется; `Import`/`ImportCollection`/`ImportItem` уже содержат `playlist_uid`, `track_uids`, `selected`, `raw_json`, `status`, `options_json`.
- API: новые endpoint'ы и типы аддитивны; существующие поля/статусы `GET /api/search*`, `POST /api/imports/spotify`, `POST /api/imports/{id}/sync` сохраняются. `/healthz.capabilities` не требуется для нового поведения PWA (оно не ломает старые клиенты; при желании можно не добавлять capability).
- Откат: удалить новые endpoint'ы/UI-блок и вернуть `ai/links.py` к прежнему парсеру; данные импорта остаются совместимыми, так как схема не менялась. Изменение `external_id` Spotify-плейлистов обратимо только для новых импортов (старые не переносятся).

## Risks / Trade-offs

- [Изменение формата embed-страницы Spotify] → Парсер изолирован в `spotify_public.py`, ошибки формата дают русский `502`, фикстуры и тесты легко обновить; кэш TTL ограничивает частоту запросов.
- [Spotify ограничивает embed-плейлист (например, 50 треками)] → Ответ отдаёт `track_count`/`truncated`, UI предупреждает; полный список без API невозможен — осознанное ограничение не-Premium подхода.
- [Региональные ограничения/451/404] → Отдельные русские сообщения и коды `451`/`404`; пользователь может искать треки в каталоге по названию.
- [SSRF через short-link/редирект] → Только `safe_request` с ручными редиректами, `strict_hosts`, проверка каждого хопа и финального URL; тест на редирект к `169.254.169.254`.
- [Утечка аудио/`audioPreview` в ответ] → Явная Pydantic-схема без аудиополей + тест сериализации.
- [Синк ломает существующие Hub-плейлисты/лайки] → Сохранение `playlist_uid`/`track_uids`/`selected` и маппингов, `replace_tracks` только для изменений, `sync_likes` не снимает ♥; тесты на повторный синк, удаление/возврат трека и плейлиста.
- [Нестабильные `external_id` плейлистов] → Стабильный hash по названию; дубликаты названий схлопываются (документируется).
- [Гонка двух синков] → Проверка статуса и сериализация обновления строки импорта; второй запрос получает `409`.
- [Процессный кэш в multi-worker не разделён] → Допустимо: кэш только снижает нагрузку, корректность не зависит; TTL небольшой.
- [Тесты без сети] → Все сценарии резолвера на respx/моках и фикстурах; реальная сеть не используется.

## Migration Plan

1. Миграций БД нет. Деплой — обычная замена кода Hub/PWA.
2. Проверить `alembic upgrade head` не требуется (нет изменений схемы); убедиться, что существующие тесты импорта/поиска/ассистента проходят.
3. Откат — revert коммита(ов) изменения; данные пользователей не затрагиваются.

## Open Questions

- `StreamingHistory_music_*.json` как вкусовой сигнал: формат содержит только `endTime`, `trackName`, `artistName`, `msPlayed` без стабильных id; текущая модель вкуса намеренно не считает импортированные ♥ собственным выбором, а добавление нового сигнала потребует решения о модели/весах/приватности и отдельного change. В этот change не включается; при необходимости оформить отдельно.
- Нужно ли в будущем добавлять capability в `/healthz` для новых PWA-функций: сейчас не требуется, так как изменения аддитивны и не ломают старые клиенты.
