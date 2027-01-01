# Дополнительные источники музыкальных файлов для HomeMusic

Дата исследования и живой проверки: **2027-01-01 (UTC)**.
Код приложения не менялся; это только обзор вариантов и рекомендации.

## 1. Что уже умеет HomeMusic (модель источников)

Чтобы новый вариант было куда встроить, полезно держать в голове текущие контракты:

- **`Provider`** (`hub/app/providers/base.py`): `search(TrackQuery, limit) -> list[Candidate]`,
  `enrich(Candidate) -> Candidate`, `fetch(Candidate, dest_dir) -> Path`,
  `stream(Candidate) -> StreamSource`, `aclose()`.
  `TrackQuery` содержит `artist, title, album, duration_s, isrc, explicit, version, lang`;
  `Candidate` — `provider, provider_id, artist, title, duration_s, bitrate_kbps, explicit,
  upload_date, page_url, download_url, cover_url, album, year, score, enriched, extra`;
  `StreamSource` — URL + httpx-клиент + заголовки для прослушивания до скачивания.
- **Провайдеры файлов** (`hub/app/providers/`): `hitmoz` (HTML ru.hitmoz.org),
  `hitmos_fm` (Next.js RSC rus.hitmos.fm), `ytdlp` (YouTube Music через InnerTube + yt-dlp,
  отдельный `soundcloud`-режим), `reuploads` (`yt_reupload`, `soundcloud` — re-upload’ы
  маленьких каналов), опционально `soulseek` (slskd).
- **Каталоги** (`hub/app/catalog/`): `deezer` (публичный API без ключа, 30-секундные превью,
  обложки, артисты/альбомы/треки), `hitmoz_catalog` (`hm:...`), `musicbrainz` (MBID),
  `yandex` (анонимный API для оригинальных кириллических названий).
  `ref` в каталоге — `dz:<id>`, `hm:<id>`, `mb:<id>`, `lb:<uid>`, `file:<provider>:<id>`
  (`catalog/models.py`).
- **Last.fm** уже используется для похожих треков/тегов в миксах (`LASTFM_API_KEY`),
  **Deezer** и **MusicBrainz** — как каталог/метаданные.
- Порядок источников задаётся в `config.yaml -> sources` (`ru` / `default` / `reuploads` /
  `download_fallback`), провайдер регистрируется в `hub/app/services.py`.
- Следовательно, «источник» для HomeMusic — это одно из четырёх:
  1. **полный файл/поток** (кандидат для `fetch`/`stream`, т.е. `Provider`);
  2. **каталог/метаданные** (поиск артист+название, обложки, длительности, ISRC);
  3. **превью** (30-секундный фрагмент для прослушивания, не для скачивания);
  4. **внешняя библиотека** (Subsonic/OpenSubsonic, Funkwhale) — источник файлов,
     который пользователь сам контролирует.

## 2. Классификация и правовая рамка

| Класс | Что даёт | Примеры | Риск |
|---|---|---|---|
| Открытые/CC-каталоги | полные файлы и потоки, лицензия видна в метаданных | Internet Archive, Jamendo, ccMixter, Openverse, Wikimedia Commons, FMA, Audius | низкий, если соблюдать лицензию (атрибуция, NC/ND) |
| Официальные API стриминга | метаданные, поиск, иногда полный поток по подписке | SoundCloud API, Deezer API, Apple Music API, Spotify Web API | средний: ToS запрещает скачивание/stream-ripping; ключи и лимиты |
| Метаданные/обложки | поиск, MBID/ISRC, обложки, похожие | MusicBrainz, Cover Art Archive, Last.fm, Discogs, ListenBrainz, iTunes Search | низкий для метаданных; превью iTunes — только промо-использование |
| Самохостящиеся/федеративные | файлы с сервера пользователя/сообщества | Subsonic/OpenSubsonic (Navidrome), Funkwhale | зависит от сервера; пользователь сам отвечает за контент |
| yt-dlp-экстракторы | полный файл из множества сайтов | YouTube/YT Music, SoundCloud, Bandcamp, Mixcloud, Audiomack, VK, OK.ru, Yandex Music, Jamendo, archive.org | высокий: обход ToS/рекламы/DRM-подобных ограничений, нестабильность |
| «Серые» загрузчики | полный файл из платных каталогов | SpotDL, zotify, deemix, Qobuz/Tidal-скрипты | высокий: нарушение ToS/авторских прав, не рекомендуется |

Важно: HomeMusic — персональный сервис, но и он не должен встраивать явный обход DRM или
массовое скачивание из платных сервисов. Ниже для каждого варианта указано, что именно
разрешено API/лицензией.

## 3. Кандидаты подробно

### 3.1. Полные файлы и открытые каталоги

#### Internet Archive (archive.org)

- **Ссылки:** https://archive.org/developers/ , https://archive.org/developers/items.html ,
  https://archive.org/advancedsearch.php
- **Что даёт:** миллионы аудио-записей (netlabels, community audio, live-концерты,
  public domain, CC-музыка). Полные файлы MP3/FLAC/OGG/WAV; `advancedsearch` и
  `metadata/<identifier>` отдают метаданные, `download/<identifier>/<file>` — сам файл
  (поддерживает `Range`, проверено: `206 audio/mpeg`).
- **Лицензия/легальность:** у каждого item своя лицензия (`metadata.licenseurl`), много
  `creativecommons.org` и public domain, но есть и материалы с неясными правами.
  Нужно фильтровать `mediatype:audio` + `licenseurl:*creativecommons.org*` (проверено:
  **2 007 483** таких item на 2027-01-01) или конкретные коллекции (`netlabels`,
  `opensource_audio`), и показывать лицензию пользователю.
- **Ключи/лимиты:** ключ не нужен. Официального жёсткого rate limit нет, но нужен
  вежливый лимит и User-Agent; поиск через `advancedsearch.php?output=json`.
- **Технически:** `GET /advancedsearch.php?q=...&fl[]=identifier&fl[]=title&fl[]=creator&fl[]=licenseurl&rows=N&output=json`;
  `GET /metadata/<id>`; файлы — `https://archive.org/download/<id>/<name>`. Аудио-файлы
  лежат в `files[]` с `format` (`VBR MP3`, `Flac`, `Ogg Vorbis`, ...).
- **Плюсы:** без ключей, стабильный API, прямые файлы, хорошее покрытие «вне-мейнстрима»,
  лицензия и источник видны в метаданных.
- **Минусы:** это не поп-каталог; качество/теги разнородны; нужно фильтровать по правам
  и качеству; поиск по релевантности слабее, чем у Deezer/YouTube.
- **Пригодность для HomeMusic:** высокая. Отдельный `archive`-провайдер (поиск по
  `creator`/`title`, `enrich` — metadata, `fetch`/`stream` — download URL) + отображение
  лицензии. Идеален для легального «бесплатного» слоя и для радио/миксов.

#### Audius

- **Ссылки:** https://docs.audius.org/ , https://docs.audius.org/api/ ,
  https://docs.audius.org/guides/
- **Что даёт:** открытый музыкальный каталог на Open Audio Protocol; поиск треков,
  исполнителей, плейлистов, полные треки в потоке, метаданные, обложки. В документации
  прямо позиционируется как «free, open, Spotify-alternative API where the music is
  permissionless».
- **Лицензия/легальность:** контент загружают сами артисты; API открытый, не требует
  договора с лейблами. Это независимая музыка, а не мейнстрим-каталог.
- **Ключи/лимиты:** ключ не нужен (обычно `app_name` в query); есть REST API и JS SDK;
  discovery-ноды могут меняться, нужен список/фолбэк хостов.
- **Технически:** `GET https://api.audius.co/v1/tracks/search?query=...&app_name=...`
  (либо discovery provider), стрим через `/v1/tracks/{id}/stream`; в ответе —
  `id, title, user.name, duration, artwork, permalink` и т.п.
- **Плюсы:** бесплатно, без ключей, полноценный поток, открытая экосистема, хорошая
  лицензионная позиция для добавления независимой музыки.
- **Минусы:** каталог сильно меньше мейнстрима; discovery-ноды/Cloudflare могут
  блокировать отдельные сети (в проверке 2027-01-01 из этой сети API вернул **403
  Cloudflare**, документация — 200); нужен health-check хостов и, возможно, прокси.
- **Пригодность:** высокая как дополнительный «открытый» каталог + поток. Стоит проверить
  доступность с боевого сервера перед интеграцией.

#### Jamendo

- **Ссылки:** https://developer.jamendo.com/v3.0 , https://devportal.jamendo.com/ ,
  https://www.jamendo.com/
- **Что даёт:** сотни тысяч треков под Creative Commons; поиск, метаданные, обложки,
  полные потоки и скачивание; есть плейлисты/радио.
- **Лицензия:** контент CC (BY, BY-SA, BY-NC и т.д.), лицензия приходит в метаданных;
  API требует `client_id`. По документации для non-commercial приложений — до
  **35 000 запросов/мес**; коммерческое использование требует отдельного тарифа.
- **Ключи/лимиты:** обязателен `client_id` (проверено: без него ответ
  `{"headers":{"code":5,"error_message":"Jamendo Api Invalid Client Id Error..."}}`).
- **Технически:** `GET https://api.jamendo.com/v3.0/tracks/?client_id=...&format=json&search=...`;
  полноразмерный файл/стрим — по полям аудио-URL из ответа; также есть yt-dlp-экстрактор
  `Jamendo`.
- **Плюсы:** легально и прозрачно, хорошее качество и метаданные, полноценные файлы.
- **Минусы:** нужен ключ; лимит 35k/мес для бесплатного использования; каталог — только
  CC-артисты; часть треков NC/ND (нельзя использовать в коммерческих сценариях).
- **Пригодность:** высокая, если HomeMusic готов завести `client_id` и показывать
  лицензию; хорош как «легальный CC-провайдер» рядом с Internet Archive.

#### ccMixter

- **Ссылки:** https://ccmixter.org/ , http://ccmixter.org/api/query
- **Что даёт:** ремиксы/оригиналы под Creative Commons; API `query` отдаёт JSON с
  `upload_name`, `user_name`, `license_name`, `license_url`, `files[]` (mp3/wav/flac,
  ссылки на скачивание) и тегами.
- **Лицензия:** преимущественно CC BY-NC / BY (видно в `license_name`/`license_url`,
  проверено: `Attribution Noncommercial (4.0)`).
- **Ключи/лимиты:** ключ не нужен; лимиты не заявлены явно — нужен вежливый rate limit.
- **Технически:** `GET http://ccmixter.org/api/query?f=json&limit=N&search=...` (или
  `tags=...`), парсинг `files[].file_url`.
- **Плюсы:** без ключей, прямые файлы, явная лицензия, нишевый но интересный контент.
- **Минусы:** небольшой каталог, много ремиксов/сэмплов, качество разное, не мейнстрим.
- **Пригодность:** средняя/высокая как дополнительный CC-источник; проще всего
  подключить вместе с Openverse.

#### Openverse (агрегатор CC-аудио)

- **Ссылки:** https://api.openverse.org/v1/ , https://docs.openverse.org/api/ ,
  https://api.openverse.org/v1/audio/
- **Что даёт:** единый поиск по CC-аудио из трёх источников (по `/v1/audio/stats/` на
  2027-01-01): **Jamendo** (~644 711), **Wikimedia Commons** (~4 044 727), **Freesound**
  (~591 899). В ответе есть `title, creator, license, license_version, license_url,
  source, url, foreign_landing_url, duration`.
- **Лицензия:** фильтр по лицензиям (`license=cc0,by,...`); каждая запись сохраняет
  атрибуцию и ссылку на первоисточник.
- **Ключи/лимиты:** для анонимного доступа заголовки ответа на 2027-01-01:
  `anon_burst: 100/min`, `anon_sustained: 1000/day`, **`anon_search: 10/day`**.
  Это критично: анонимно поиск почти unusable для пользовательских запросов;
  регистрация приложения даёт отдельные (повышенные) лимиты — см. docs.
- **Технически:** `GET https://api.openverse.org/v1/audio/?q=...&license=...&source=...`;
  прямой URL файла в `results[].url` (проверено: ссылки на Jamendo mp3 и Freesound).
- **Плюсы:** без ключа для старта, единый формат, лицензии и источники, хорош как
  агрегатор для «легальной полки» и обогащения метаданных.
- **Минусы:** жёсткий лимит поиска анонимно (10/день), нет мейнстрима, качество/форматы
  разные, часть результатов — сэмплы (Freesound).
- **Пригодность:** высокая как слой поиска CC-музыки при наличии API-ключа/регистрации;
  без ключа — только как вспомогательный источник/фоновое обогащение.

#### Wikimedia Commons

- **Ссылки:** https://commons.wikimedia.org/w/api.php ,
  https://commons.wikimedia.org/wiki/Commons:Audio
- **Что даёт:** свободные аудиофайлы (классика, live, речь, собственные записи),
  оригинальные файлы OGG/FLAC/MP3; метаданные и лицензия через `extmetadata`.
- **Лицензия:** свободные лицензии (CC0/CC BY/CC BY-SA/public domain); проверено на
  `File:Jazz at the park.ogg` — `CC0`, ссылка на оригинал `upload.wikimedia.org/...`.
- **Ключи/лимиты:** без ключа, нужен осмысленный `User-Agent`; API может отвечать
  `cirrussearch-too-busy` — нужен retry. `action=query&prop=imageinfo&iiprop=url|extmetadata`
  работает стабильно.
- **Плюсы:** без ключей, чёткие лицензии, прямые файлы, огромный фонд.
- **Минусы:** поиск по музыке слабый, мало современных песен, качество/форматы разные.
- **Пригодность:** средняя; хорош как бесплатный «архивный» источник и для обложек/метаданных.

#### Free Music Archive (FMA)

- **Ссылки:** https://freemusicarchive.org/ , https://freemusicarchive.org/about
- **Что даёт:** курируемый каталог музыки под CC, скачивание файлов; сайт работает (200).
- **Лицензия:** Creative Commons, но конкретная лицензия у каждого трека; управляется
  Tribe of Noise.
- **Ключи/API:** официальный публичный API не обнаружен: `https://freemusicarchive.org/api`
  отдаёт **404** (2027-01-01). Интеграция возможна только скрейпингом HTML/внутренних
  JSON-запросов — хрупко и без гарантий.
- **Плюсы:** хороший каталог CC-музыки.
- **Минусы:** нет API, скрейпинг против ToS/нестабилен; нет явных лицензионных гарантий
  на автоматическое скачивание.
- **Пригодность:** низкая/средняя (только как ручная ссылка или через будущий API).

#### Freesound

- **Ссылки:** https://freesound.org/docs/api/
- **Что даёт:** звуки/сэмплы/эмбиент/полевые записи; поиск и превью mp3, лицензии CC.
- **Ключи/лимиты:** нужен API-токен/OAuth; не про полноформатные песни.
- **Пригодность:** низкая для треков; полезна для звуковых эффектов/интро, если появится.

#### Bandcamp

- **Ссылки:** https://bandcamp.com/ ; yt-dlp: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md
- **Что даёт:** инди-музыка, альбомы; yt-dlp поддерживает `Bandcamp`, `Bandcamp:album`,
  `Bandcamp:user`, `Bandcamp:weekly` и умеет извлекать аудио.
- **Лицензия/легальность:** публичного официального API для сторонних приложений нет
  (`bandcamp.com/developers` — 404; `bandcamp.com/api` — внутренний API с ответом
  `bad version`). Полные треки часто продаются; автоматическое скачивание через yt-dlp
  идёт вразрез с ToS/правами артистов.
- **Плюсы:** уникальный инди-контент.
- **Минусы:** нет легального API, скачивание платное/неоднозначное, нет поиска без
  скрейпинга.
- **Пригодность:** низкая как автоматический источник; разумно только как ссылка/
  прослушивание с соблюдением прав (например, купленные файлы пользователя).

#### Audiomack, Mixcloud

- **Ссылки:** https://audiomack.com/ , https://www.mixcloud.com/ ;
  yt-dlp поддерживает `audiomack`, `audiomack:album`, `mixcloud`, `mixcloud:playlist`,
  `mixcloud:user`.
- **Что даёт:** стриминговые платформы; Mixcloud — DJ-миксы/радио; Audiomack — хип-хоп/
  афробит/инди.
- **Ограничения:** официальный API Mixcloud требует OAuth и условий (dev-портал из сети
  проверки вернул 403); скачивание не предусмотрено; через yt-dlp — серая зона,
  нестабильно. Для HomeMusic — только как дополнительный yt-dlp-экстрактор, не приоритет.

#### VK, OK.ru, Yandex Music (через yt-dlp)

- yt-dlp поддерживает `vk`, `vk:wallpost`, `Odnoklassniki`, `yandexmusic:track/album/artist/playlist`.
- **Что даёт:** русские треки, которых нет в легальных API; но это неофициальный доступ,
  часто с cookies/аккаунтом, с риском блокировок и нарушения ToS. Официального публичного
  API для скачивания у Яндекса/VK нет; в HomeMusic Yandex API уже используется только для
  каталоговых названий (анонимно).
- **Пригодность:** как «серый» fallback только если владелец сознательно принимает риск;
  в рекомендации не выносится.

### 3.2. Метаданные, обложки, превью

#### Deezer API (уже есть)

- https://developers.deezer.com/api — публичный API без ключа: поиск треков/артистов/
  альбомов, обложки, `isrc`, `duration`, `rank`, **30-секундное превью** (`preview`).
- Проверено 2027-01-01: `GET /search/track?q=...` вернул 200; превью по `Range` —
  `206 audio/mpeg`.
- Ограничения: квоты (ошибка `code 4`/`700` в теле при HTTP 200), превью — только
  30 секунд, полный трек требует пользовательской авторизации Deezer и не предназначен
  для скачивания. В HomeMusic уже настроен лимитер `catalog.deezer_rate` (45 req/5 s).
- Вывод: оставить как основной каталог/превью; ничего менять не нужно.

#### iTunes Search API (Apple)

- Документация: https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/index.html
- **Что даёт:** поиск/`lookup` по Apple Music/iTunes Store без ключа: `artistName`,
  `trackName`, `collectionName`, `trackTimeMillis`, `releaseDate`, `primaryGenreName`,
  `artworkUrl100` (обрезается до нужного размера), **`previewUrl`** (30 с, AAC/m4a).
  Проверено 2027-01-01: поиск 200; превью отдаёт `200 audio/x-m4p` (~983 КБ).
- **Правовые ограничения (важно):** в документации Apple прямо сказано, что превью —
  «Promo Content»: их можно использовать только для продвижения контента, рядом с
  store-badge, **только потоково, без скачивания/сохранения/кеширования**, не для
  самостоятельного развлечения. Значит, `previewUrl` нельзя использовать как обычный
  проигрыватель/офлайн-кеш HomeMusic.
- **Ключи/лимиты:** ключ не нужен; неофициальный практический лимит ~20 запросов/мин
  (нужен троттлинг и кеш); для полноценного Apple Music API — developer token (MusicKit)
  + user token подписки, без права скачивания.
- **Пригодность:** высокая для **метаданных/обложек/поиска** и как быстрый источник
  `enrich` (ISRC обычно отсутствует, но есть длительность/год/обложка/название альбома);
  превью — только с оговоркой и без кеширования.

#### Spotify Web API

- https://developer.spotify.com/documentation/web-api/reference/get-track
- **Что даёт:** поиск, метаданные треков/альбомов/артистов, обложки, `external_ids.isrc`.
  Требует OAuth 2.0 (client credentials для каталога; authorization code для пользователя).
- **Ограничения:** в документации на 2027-01-01 в примере ответа `Get Track` поле
  `preview_url` отсутствует; главное — политика прямо запрещает скачивание контента и
  «stream ripping». Поэтому Spotify — только метаданные/ссылки/импорт плейлистов, не
  источник файлов и не надёжный источник превью.
- **Пригодность:** средняя как дополнительный каталог метаданных (ISRC, обложки), но
  HomeMusic уже импортирует Spotify-экспорт; ключи и лимиты — минус.

#### YouTube Data API v3 и YouTube Music

- https://developers.google.com/youtube/v3/docs/search/list
- **Что даёт:** официальный API только для метаданных/поиска (нужен API key/OAuth),
  **не отдаёт аудио-потоки**; YouTube ToS запрещает скачивание. YouTube Music не имеет
  официального публичного API (используется внутренний InnerTube — так уже работает
  `ytdlp` в HomeMusic; плюс yt-dlp).
- **Пригодность:** для метаданных — слабее Deezer/MusicBrainz; для файлов — только
  текущий неофициальный путь yt-dlp (уже есть). Ничего нового здесь нет.

#### MusicBrainz (уже есть) и Cover Art Archive

- https://musicbrainz.org/ws/2 , https://musicbrainz.org/doc/MusicBrainz_API ,
  https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting ,
  https://musicbrainz.org/doc/Cover_Art_Archive/API
- **MusicBrainz:** MBID, ISRC, треклисты, артисты; без ключа, обязательный User-Agent,
  **1 запрос/с** на IP; в HomeMusic уже подключён (`hub/app/catalog/musicbrainz.py`).
  В ходе проверки из текущей сети `musicbrainz.org` не отвечал (curl/webfetch: 000) —
  это сетевая особенность окружения, а не подтверждение недоступности сервиса; на боевом
  сервере стоит проверить отдельно.
- **Cover Art Archive:** обложки по MBID релиза/группы; без ключа; редиректит на
  `archive.org/download/mbid-<uuid>/index.json` (проверено: `307` с Location на archive.org).
  Лимиты как у MusicBrainz (вежливый 1 req/s).
- **Пригодность:** высокая для обогащения (обложки, MBID/ISRC, нормализация); уже
  используется, стоит добавить CAA для обложек при отсутствии Deezer-обложки.

#### Last.fm (уже есть)

- https://www.last.fm/api — ключ API (`api_key`), похожие треки/артисты, теги; аудио не
  отдаёт. Используется в `mixes` (`LASTFM_API_KEY`), ToS некоммерческий. Из текущей сети
  страница документации отдаёт 403 (Cloudflare), сам API в приложении уже работает с
  ключом. Ничего нового для файлов.

#### Discogs API

- https://www.discogs.com/developers — метаданные релизов, лейблы, годы, обложки;
  требует токен/ключ (без токена `401`); лимиты ~25 запросов/мин без авторизации;
  только метаданные, не аудио.
- **Пригодность:** средняя как источник обогащения (год/лейбл/каталожный номер), но
  HomeMusic уже покрывает основное через Deezer + MusicBrainz; не приоритет.

#### ListenBrainz

- https://listenbrainz.readthedocs.io/en/latest/users/api/ — открытый API (для пользовательских
  данных — токен), рекомендации/история/поиск; метаданные, не аудио. Может быть полезен
  для рекомендаций (похоже на Last.fm), но не для файлов. Пригодность низкая/средняя.

### 3.3. Самохостящиеся и федеративные источники

#### Subsonic / OpenSubsonic (Navidrome, Ampache, Funkwhale и др.)

- https://opensubsonic.netlify.app/ , https://www.subsonic.org/pages/api.jsp ,
  https://www.navidrome.org/docs/developers/subsonic-api/ ,
  https://opensubsonic.netlify.app/docs/endpoints/stream/
- **Что даёт:** доступ к музыкальной библиотеке пользователя/друзей на сервере
  (Navidrome, Ampache, gonic, Funkwhale и др.): поиск (`search3`), список, обложки
  (`getCoverArt`), поток (`stream`), скачивание (`download`). Формат ответа — XML или
  `f=json`; версия API 1.16.1 + расширения OpenSubsonic.
- **Лицензия/легальность:** это библиотека, которую пользователь сам контролирует/имеет
  доступ; HomeMusic не нарушает права, но должен уважать права на сервере.
- **Ключи/аутентификация:** без внешних ключей; в Navidrome — `apiKey` (рекомендуется),
  также `u`+`p`, `u`+`t`+`s` (`t = md5(password+salt)`). Заголовок `User-Agent` и
  параметр `c` (client name) важны для плееров/статистики.
- **Плюсы:** минимум кода (3–4 эндпоинта), полные файлы, обложки, поиск, без внешних
  ключей/лимитов; можно подключить свой или семейный сервер; работает на любом
  Subsonic-совместимом сервере.
- **Минусы:** нужен настроенный сервер и адрес/доступ; формат ответа различается деталями
  у серверов (XML/JSON, ошибки в HTTP 200); у разных серверов могут быть выключены
  `download`/`stream`.
- **Пригодность:** очень высокая как «личный/семейный источник» (особенно если у
  пользователя есть Navidrome/Funkwhale). Реализовать как `SubsonicProvider`
  (конфиг: `url`, `api_key`/`user+password`, `client`, опционально TLS-проверка),
  с `search` через `search3`, `fetch` через `download`, `stream` через `stream`.

#### Funkwhale

- https://docs.funkwhale.audio/ , https://docs.funkwhale.audio/api.html ,
  https://docs.funkwhale.audio/users/subsonic.html (Subsonic access)
- **Что даёт:** self-hosted аудио-платформа с федерацией через ActivityPub; API (REST),
  загрузки, библиотеки, плейлисты; у пользователей есть доступ по Subsonic API.
- **Лицензия/легальность:** контент на инстансе — ответственность владельца; много
  CC/свободной музыки; федеративные инстансы можно искать и использовать как источник,
  если открыт публичный доступ.
- **Ключи:** зависят от инстанса (OAuth/токен для приватных, публичные — открыто).
- **Плюсы:** децентрализованный каталог, сообщества, CC-музыка; можно поддержать
  подключение к Funkwhale-инстансам как к открытым библиотекам.
- **Минусы:** API/федерация сложнее, чем Subsonic; нестабильность конкретных инстансов;
  публичных инстансов с открытым потоком немного.
- **Пригодность:** средняя; проще начать с Subsonic-совместимого доступа Funkwhale
  (тот же коннектор, что Navidrome), а нативный API — позже.

### 3.4. Что уже умеет yt-dlp (напоминание)

По `supportedsites.md` (проверено 2027-01-01) среди аудио-ориентированных экстракторов:
`youtube`/`youtube:music` (через InnerTube), `soundcloud` (+ `scsearch:`), `Bandcamp`
(album/user/weekly), `archive.org`, `Jamendo`/`JamendoAlbum`, `mixcloud` (+playlist/user),
`audiomack` (+album), `vk` (+ wallpost), `Odnoklassniki`, `yandexmusic:track/album/artist/playlist`,
`bilibili` audio, подкасты (BBC/NPR/CNN) и др.
Это уже реализовано в `hub/app/providers/ytdlp.py` и `reuploads.py`; расширять имеет смысл
только точечно (например, `archive.org`/Jamendo через нативный API, а не yt-dlp, чтобы
получить нормальные метаданные и лицензии).

### 3.5. Чего избегать

- **SpotDL / zotify / deemix / librespot-ripping / Qobuz/Tidal-скрипты** — обход DRM и
  запретов сервисов; нарушение ToS и высокий юридический риск. Не интегрировать.
- **Парсинг FMA/ Bandcamp без API** — хрупко и против ToS; лучше дождаться/использовать
  официальные API или Openverse.
- **iTunes `previewUrl` как полноценный плеер/кеш** — Apple разрешает только промо-стрим
  без сохранения; для HomeMusic это годится максимум как короткое превью в UI, но не как
  «скачать/закешировать».

## 4. Сводная таблица кандидатов

Оценка «Лёгкость интеграции»: 5 — простой keyless REST/почти готовый `Provider`;
1 — сложно, нестабильно или требует инфраструктуры. «Покрытие» — широта/релевантность
для обычного пользователя HomeMusic.

| Кандидат | Что даёт | Ключ | Легальность/лицензия | Покрытие | Лёгкость | Пригодность |
|---|---|---|---|---|---|---|
| **Internet Archive** | полные MP3/FLAC/OGG, поток, метаданные | нет | public domain/CC у item; надо фильтровать `licenseurl` | среднее (архив/инди/CC) | **5** | **высокая** |
| **Audius** | полные потоки, поиск, метаданные | нет (`app_name`) | открытый каталог, контент артистов | среднее (независимые) | 4 | **высокая** |
| **ccMixter** | полные файлы, лицензия, теги | нет | CC (часто BY-NC) | низкое/среднее | **5** | средняя/высокая |
| **Jamendo** | полные файлы/поток, метаданные | `client_id` | CC, non-commercial 35k req/мес | среднее (CC) | 4 | высокая (с ключом) |
| **Openverse** | агрегатор CC-аудио (Jamendo/Wikimedia/Freesound) | нет (лимиты) / регистр. | CC, лицензия в ответе | среднее | 4 | средняя/высокая (нужен ключ из-за 10 поисков/день) |
| **Wikimedia Commons** | свободные аудиофайлы | нет | CC0/CC BY/PD | низкое/среднее | 4 | средняя |
| **Freesound** | сэмплы/звуки, превью | токен | CC | низкое (не песни) | 3 | низкая |
| **Free Music Archive** | CC-музыка, файлы | нет (API нет) | CC | среднее | 1 (скрейпинг) | низкая/средняя |
| **Bandcamp** | инди-треки (через yt-dlp) | нет | нет API; покупка/ToS | среднее | 2 | низкая (риск) |
| **SoundCloud API (офиц.)** | поиск, метаданные, поток | `client_id`+`secret` | ToS: атрибуция; скачивание не через API | высокое (инди/ремиксы) | 3 | **высокая для стрима/метаданных** |
| **Subsonic/OpenSubsonic (Navidrome)** | поиск, поток, download, обложки | свой `apiKey` | библиотека пользователя | зависит от сервера | **5** | **высокая (личная/семейная)** |
| **Funkwhale** | федеративные библиотеки, Subsonic-доступ | зависит от инстанса | контент инстанса/CC | низкое/среднее | 3 | средняя |
| **Deezer API** (уже есть) | каталог, обложки, 30с превью | нет | ToS Deezer; превью | высокое | уже готово | базовая |
| **iTunes Search API** | метаданные, обложки, 30с превью | нет | превью только промо-стрим, без сохранения | высокое | **5** | высокая для метаданных/обложек |
| **MusicBrainz + CAA** (уже есть) | MBID/ISRC, обложки | нет | открытые данные, 1 rps, UA | высокое | уже готово | базовая/обогащение |
| **Last.fm** (уже есть) | похожие, теги | `api_key` | некоммерческий ToS | высокое | уже готово | базовая |
| **Spotify Web API** | метаданные, ISRC, обложки | OAuth | запрет скачивания/ripping; превью ограничено | высокое | 3 | средняя (только метаданные) |
| **YouTube Data API v3** | метаданные поиска | `api_key` | нет аудио; ToS против скачивания | высокое | 3 | низкая (для файлов) |
| **Discogs** | метаданные релизов | токен | открытые данные, лимиты | высокое | 3 | низкая/средняя |
| **ListenBrainz** | рекомендации/метаданные | токен для user | открытый API | среднее | 3 | низкая (не файлы) |

## 5. Живая проверка (2027-01-01 UTC, из рабочего окружения)

| Проверка | Результат |
|---|---|
| Deezer `GET api.deezer.com/search/track?q=queen bohemian rhapsody` | **200**, есть `preview`, `isrc`, `duration`, `rank`; превью с `Range` — **206 audio/mpeg** |
| iTunes `GET itunes.apple.com/search?term=queen+bohemian+rhapsody&entity=song` | **200**, есть `previewUrl`, `artworkUrl100`, `trackTimeMillis`; превью — **200 `audio/x-m4p`**, 983 074 байта |
| Internet Archive `advancedsearch` (`mediatype:audio AND licenseurl:*creativecommons.org*`) | **200**, `numFound: 2 007 483`; `metadata/<id>` — 200; `download/...mp3` с `Range` — **206 audio/mpeg** |
| ccMixter `GET ccmixter.org/api/query?f=json&limit=1` | **200**, JSON с `license_name`, `license_url`, `files[]` (mp3) |
| Openverse `GET api.openverse.org/v1/audio/?q=...` | **200**, JSON; `stats`: Jamendo 644 711, Wikimedia 4 044 727, Freesound 591 899; заголовки: `anon_burst 100/min`, `anon_sustained 1000/day`, `anon_search 10/day` |
| Openverse фильтр `source=jamendo&license=by` | **200**, пример `Morning Blue — Josh Woodward — by 3.0 — prod-1.storage.jamendo.com/...mp32` |
| Jamendo без ключа (`client_id=test`) | **200** с `code: 5` «Invalid Client Id Error» (ключ обязателен) |
| Audius docs / API | docs **200**; `api.audius.co/v1/tracks/trending` из этой сети — **403 Cloudflare** (проверить с боевого хоста) |
| Wikimedia Commons `action=query&prop=imageinfo&iiprop=url|extmetadata` | **200** для `File:Jazz at the park.ogg` (`CC0`, прямой `upload.wikimedia.org` URL); поиск `list=search` иногда `cirrussearch-too-busy` — нужен retry |
| MusicBrainz / Cover Art Archive | MusicBrainz из этой сети — **000** (connect failure); CAA release — **307** на `archive.org/download/mbid-.../index.json` |
| SoundCloud developers docs | **200**; API — OAuth 2.1, client credentials, лимиты токенов 50/12 ч на приложение и 30/ч на IP; `access=playable/preview/blocked` |
| Spotify docs `Get Track` | **200**; в примере ответа нет `preview_url`; в политике — запрет скачивания и stream ripping |
| Apple iTunes Search API docs | **200**; Promo Content: только промо, потоково, без скачивания/кеша |
| OpenSubsonic / Subsonic / Navidrome docs | **200**; Navidrome: Subsonic 1.16.1 + OpenSubsonic, `search3`, `stream`, `download`, `getCoverArt`, `apiKey`/token+salt |
| Funkwhale docs / `api.html` | **200**; Subsonic access в пользовательской документации |
| Bandcamp / Mixcloud / Audiomack | bandcamp.com **200**, `/developers` **404**, `/api` — `bad version`; mixcloud developers **403**; audiomack **200** |
| yt-dlp `supportedsites.md` | **200**; подтверждены `archive.org`, `audiomack`, `Bandcamp`, `Jamendo`, `mixcloud`, `soundcloud`, `vk`, `yandexmusic`, `Odnoklassniki` |
| FMA | сайт/about **200**; `/api` — **404** |

> Примечание: 403/000 у части сайтов (Audius, MusicBrainz, Mixcloud, Last.fm docs)
> могут быть особенностью egress-сети этого окружения (Cloudflare/прокси), а не
> состоянием сервиса. Перед интеграцией нужна повторная проверка с хоста HomeMusic.

## 6. Рекомендации: что стоит попробовать первым

1. **Internet Archive (`archive` provider) — первый keyless-источник полных файлов.**
   Бесплатно, без ключей, API стабилен, файлы отдаются напрямую с поддержкой `Range`,
   лицензия видна в метаданных. Даёт HomeMusic легальный слой public domain/CC-музыки и
   закрывает нишу «редких» записей, которых нет в мейнстрим-каталогах. Реализация
   минимальна: `search` через `advancedsearch.php` (фильтр `mediatype:audio` +
   `licenseurl:*creativecommons.org*` или коллекции `netlabels`), `enrich` через
   `metadata/<id>`, `fetch`/`stream` — URL из `files[]`. Нужны вежливый rate limit,
   фильтр по правам и нормализация тегов.

2. **CC-слой: Openverse (поиск/лицензии) + ccMixter (файлы) + Jamendo (при наличии ключа).**
   Это самый «чистый» с точки зрения лицензий вариант для расширения библиотеки.
   ccMixter подключается без ключа и отдаёт готовые файлы + `license_url`; Openverse
   даёт единый поиск по Jamendo/Wikimedia/Freesound с фильтром по лицензии, но из-за
   лимита анонимного поиска **10 запросов/день** его нужно либо использовать с
   зарегистрированным ключом, либо как фоновый обогатитель/поиск по кнопке. Jamendo —
   если HomeMusic готов завести `client_id` (бесплатно до 35k запросов/мес,
   non-commercial). Все три стоит показывать как отдельную «открытую/CC» полку с
   атрибуцией и лицензией.

3. **Audius (`audius` provider) — keyless-каталог с полноценным стримом.**
   Открытый API, permissionless-контент, без ключей, независимые артисты. Хорошо
   дополняет CC-слой свежей музыкой и даёт поток без скачивания. Риск — доступность
   discovery-хостов (из текущей сети 403 Cloudflare), поэтому нужен список хостов с
   health-check/фолбэком. Проверить с боевого сервера в первую очередь; интеграция —
   `tracks/search` + `tracks/{id}/stream`, метаданные/обложки уже в ответе.

4. **Subsonic/OpenSubsonic-коннектор (`subsonic`) — источник «личной/семейной» фонотеки.**
   Не требует внешних ключей и лимитов, даёт полные файлы, поиск (`search3`), поток
   (`stream`), скачивание (`download`) и обложки (`getCoverArt`). В конфиге — URL,
   `apiKey` (Navidrome) или `user`/`password`, имя клиента. Это самый простой способ
   добавить уже существующие библиотеки Navidrome/Ampache/Funkwhale (в т.ч. Funkwhale
   через его Subsonic-доступ) и снять нагрузку с внешних источников. Плюс: HomeMusic
   исторически мигрировал с Navidrome, так что UX-сценарий знаком пользователям.

5. **SoundCloud официальный API (OAuth client credentials) — заменить/дополнить текущий
   `soundcloud`-режим yt-dlp для поиска/метаданных/прослушивания.**
   У SoundCloud теперь есть документированный OAuth 2.1 API с client credentials для
   публичного поиска и воспроизведения (`tracks?q=...&access=playable`, `stream_url`).
   Это снимет хрупкость скрейпинга yt-dlp и даст легальный слой метаданных/потока для
   инди/ремиксов. Ограничения: нужны `client_id`+`secret`, лимиты на токены
   (50/12 ч на приложение, 30/ч на IP), скачивание через API не предусмотрено (только
   поток), часть треков `blocked`/`preview`. Для `fetch` файлов остаётся текущий путь
   (если владелец принимает его риски) либо SoundCloud используется только для
   прослушивания/метаданных.

### Быстрые победы для метаданных (вторым эшелоном)

- **iTunes Search API** — keyless-поиск и обложки; можно добавить в `enrich` для
  недостающих обложек/года/длительности. Превью — только 30 с и только потоково, без
  кеширования (ограничение Apple); в UI можно показывать как «превью», не сохраняя.
- **Cover Art Archive** — обложки по MBID, если у Deezer/каталога их нет (без ключа,
  1 req/s).
- **MusicBrainz** уже есть; стоит проверить его доступность с боевого сервера (в этом
  окружении сеть не достучалась) и добавить CAA как fallback обложек.
- **Discogs/ListenBrainz** — только если понадобятся дополнительные метаданные/рекомендации;
  не приоритет.

## 7. Итоговый вывод

Наиболее выгодное сочетание «мало работы / легально / закрывает пробел»:
**Internet Archive** (полные файлы, без ключей), **ccMixter + Openverse + Jamendo**
(CC-музыка с прозрачной лицензией), **Audius** (открытый поток), **Subsonic/OpenSubsonic**
(личные библиотеки) и **SoundCloud API** (легальный слой для уже поддерживаемого
SoundCloud). Мейнстрим-каталоги (Spotify/Apple/YouTube) стоит использовать только для
метаданных/обложек/поиска, но не для скачивания; iTunes-превью — только как промо-стрим
без сохранения. «Серые» загрузчики и обход DRM в рекомендации не входят.

## 8. Ссылки на источники

- HomeMusic: `hub/app/providers/base.py`, `hub/app/providers/*`, `hub/app/catalog/*`,
  `hub/app/services.py`, `config.example.yaml`, `ARCHITECTURE.md`.
- Internet Archive: https://archive.org/developers/ ,
  https://archive.org/developers/items.html , https://archive.org/advancedsearch.php
- Audius: https://docs.audius.org/ , https://docs.audius.org/api/
- Jamendo: https://developer.jamendo.com/v3.0 , https://devportal.jamendo.com/
- ccMixter: https://ccmixter.org/ , http://ccmixter.org/api/query
- Openverse: https://api.openverse.org/v1/ , https://docs.openverse.org/api/
- Wikimedia Commons: https://commons.wikimedia.org/w/api.php ,
  https://commons.wikimedia.org/wiki/Commons:Audio
- FMA: https://freemusicarchive.org/ , https://freemusicarchive.org/about
- Freesound: https://freesound.org/docs/api/
- Bandcamp: https://bandcamp.com/ ;
  yt-dlp: https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md
- Mixcloud: https://www.mixcloud.com/ ; Audiomack: https://audiomack.com/
- SoundCloud API: https://developers.soundcloud.com/docs/api/guide
- Deezer API: https://developers.deezer.com/api
- iTunes Search API: https://developer.apple.com/library/archive/documentation/AudioVideo/Conceptual/iTuneSearchAPI/index.html
- Apple Music API: https://developer.apple.com/documentation/applemusicapi
- Spotify Web API: https://developer.spotify.com/documentation/web-api/reference/get-track
- YouTube Data API: https://developers.google.com/youtube/v3/docs/search/list
- MusicBrainz: https://musicbrainz.org/ws/2 ,
  https://musicbrainz.org/doc/MusicBrainz_API , https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
- Cover Art Archive: https://musicbrainz.org/doc/Cover_Art_Archive/API
- Last.fm: https://www.last.fm/api
- Discogs: https://www.discogs.com/developers
- ListenBrainz: https://listenbrainz.readthedocs.io/en/latest/users/api/
- OpenSubsonic: https://opensubsonic.netlify.app/ ,
  https://opensubsonic.netlify.app/docs/endpoints/stream/
- Subsonic API: https://www.subsonic.org/pages/api.jsp
- Navidrome Subsonic/OpenSubsonic: https://www.navidrome.org/docs/developers/subsonic-api/
- Funkwhale: https://docs.funkwhale.audio/ , https://docs.funkwhale.audio/api.html
