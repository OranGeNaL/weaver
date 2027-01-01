# Японские источники музыки: проверка трека «原子崩し» / «Melt Downer»

Дата живой проверки: **2027-01-02 (UTC)**. Код приложения не менялся — это исследовательский отчёт
в ветке `orangenal/research-jp-source`.

## 0. Краткий вывод

- Spotify-ссылка `2hhGjYncdykHxnxuqMURnN` резолвится в трек **«原子崩し»** исполнителя
  **KISIDA KYODAN & THE AKEBOSI ROCKETS** (в embed — именно `AKEBOSI`, без `H`; в других местах
  встречается `AKEBOSHI`), длительность **207 995 мс (~208 с)**, релиз **2026-10-17**, обложка из embed
  доступна. Официальное чтение названия — **«メルトダウナー / Melt Downer»** (подтверждено новостью OTOTOY).
- Трек **реально есть** в каталогах Apple Music/iTunes (JP-стор: `原子崩し`, US-стор: `Melt Downer`),
  Deezer (`Melt Downer`, ISRC `JPWP02671038`), mora, OTOTOY, NetEase Cloud Music (метаданные),
  Spotify (только embed/метаданные), официальном SoundCloud (но только 30-секундный preview `SNIP`),
  а также в виде неофициальных полных re-upload’ов на Bilibili.
- **Полного 208-секундного аудио нет** в доступных Weaver источниках: YouTube/YouTube Music отдают только
  90-секундный TV-size и тизеры 12–25 с; SoundCloud — 30-секундный `SNIP`; NetEase — метаданные без URL
  потока без аккаунта/VIP; Internet Archive/QQ/BOOTH — пусто. Существующий `ytdlp`-провайдер корректно не
  находит трек, а `matching` отклонит 90-секундную версию по длительности (±3 с).
- **Прямо сейчас Weaver-совместимо**: поиск/метаданные/обложка — через Apple iTunes Search API (JP) и
  существующий Deezer (но нужно сопоставление японского названия с чтением/английским `Melt Downer`);
  30-секундное превью — через Apple `previewUrl`/Deezer `preview` (с оговорками ToS).
  Полный файл легально — только **покупка** в mora / OTOTOY / iTunes Store и загрузка файла в библиотеку
  Weaver; серый вариант — Bilibili re-upload через yt-dlp (не рекомендуется) или Soulseek (в этом окружении
  не настроен/не проверялся).

## 1. Что подтверждено по Spotify embed

Запрос: `GET https://open.spotify.com/embed/track/2hhGjYncdykHxnxuqMURnN` → **HTTP 200**, 10 537 байт.

Из `__NEXT_DATA__`:

| Поле | Значение |
|---|---|
| title | `原子崩し` |
| artist | `KISIDA KYODAN & THE AKEBOSI ROCKETS` |
| duration | `207995` мс |
| releaseDate | `2026-10-17T00:00:00Z` |
| isPlayable | `true` |
| cover | `https://image-cdn-fa.spotifycdn.com/image/ab67616d00001e0261724ee84feda2e70b604e66` |

Аудио/preview Spotify не использовались и в рекомендации не входят (требование задачи и политика Spotify).

## 2. Критерии «подходящего источника» для Weaver

- **`Provider`** (`hub/app/providers/base.py`): `search(TrackQuery) -> list[Candidate]`,
  `enrich`, `fetch(Candidate, dest_dir)`, `stream(Candidate)`; `Candidate` содержит `provider_id`,
  `artist`, `title`, `duration_s`, `bitrate_kbps`, `page_url`, `cover_url`, `album`, `year`, `extra`.
- **Каталоги** (`hub/app/catalog/`): `CatalogTrack` (`ref`, `source`, `id`, `title`, `artist`,
  `duration_s`, `isrc`, `release_date`, `cover_url`, `preview_url`, ...). Сейчас `Source` — только
  `dz | hm | mb | lib | file`, `ref` — `dz:<id>`, `hm:<id>`, `mb:<id>`, `file:<provider>:<id>`.
- **Matching** (`hub/app/matching/score.py`, `select.py`): оценка
  `0.5 * title_sim + 0.35 * artist_sim + 0.15 * bonus - version_penalty`; жёсткий фильтр
  `artist >= 0.90` и `|query_duration - candidate_duration| <= 3 с`; пороги `auto >= 0.90`,
  `confirm >= 0.65`, иначе `not_found`.
- **Ключевая проблема этого трека**: японское название `原子崩し` и официальное чтение/английское
  название `メルトダウナー` / `Melt Downer` — разные строки. Даже при идеальном артисте и длительности
  кандидат с названием `Melt Downer` получает `0.5*0 + 0.35*1 + 0.15*1 = 0.50 < 0.65` и отбрасывается.
  При этом запрос `原子崩し` в Deezer уже находит `Melt Downer` первым результатом — проблема именно в
  сопоставлении названий, а не в поиске.
- **Написание артиста**: `AKEBOSI` (Spotify/Deezer) vs `AKEBOSHI` (часто в Apple/iTunes и старых
  каталогах) — `artist_sim` высокий (одна буква), порог `0.90` обычно проходит; в отчёте фиксируем оба
  варианта как алиасы.
- **Технические критерии**: keyless-доступ, стабильный API, лимиты, отсутствие Premium/DRM/обхода,
  пригодность для `stream`/`fetch`, поддержка японского/романдзи, обложки/ISRC/дата, SSRF-allowlist.

## 3. Результаты живой проверки

Ниже — фактические запросы/URL и результаты из рабочего окружения (2027-01-02 UTC). Если доступ
блокировался сетью/Cloudflare — это явно помечено как **unverified**, а не как «трека нет».

| Источник | Запрос / URL | HTTP / результат | Трек найден? | Детали |
|---|---|---|---|---|
| **Spotify embed** | `GET open.spotify.com/embed/track/2hhGjYncdykHxnxuqMURnN` | 200, 10 537 байт | ✅ метаданные | `原子崩し`, `AKEBOSI`, 207 995 мс, 2026-10-17, обложка; аудио не трогали |
| **Apple iTunes Search (JP)** | `GET itunes.apple.com/search?term=原子崩し&entity=song&country=jp&limit=25` | 200, count 25 | ✅ | `trackId 6819323107` и `6832671996`: `原子崩し`, `岸田教団&THE明星ロケッツ`, `207996` мс, `2026-10-17`, `原子崩し - Single` / альбом `原子崩し`; `trackViewUrl` на music.apple.com/jp |
| **Apple lookup (JP)** | `GET itunes.apple.com/lookup?id=6819323107&country=jp&entity=song` | 200 | ✅ | `previewUrl` отдаёт **200 `audio/x-m4p`**, `Content-Length: 1 043 828` (~30 с), `isrc` в ответе отсутствует |
| **Apple lookup (US)** | `GET itunes.apple.com/lookup?id=6819323107` | 200 | ✅ (EN-название) | тот же ID: `Melt Downer`, `Kishida Kyodan & The Akeboshi Rockets`, `Melt Downer - Single`; поиск `country=us` по японскому запросу ничего не находит, а `country=ru` — только посторонние треки |
| **Deezer API** | `GET api.deezer.com/search/track?q=原子崩し&limit=5` | 200, total 8 | ✅ | `4344725962` `Melt Downer`, `KISIDA KYODAN & THE AKEBOSI ROCKETS`, `208` с, `release_date 2026-10-17`, single `Melt Downer`, `isrc JPWP02671038`; также `4403133901` (альбом 2026-11-25) |
| **Deezer track/album** | `GET api.deezer.com/track/4344725962`, `/album/1120256622` | 200 | ✅ | label `WM Japan`, `readable: true`, `available_countries`: 207 стран, **России в списке нет**; `preview` — **200 `audio/mpeg`**, 479 827 байт (~30 с); полного аудио через API нет |
| **YouTube / yt-dlp** | `yt-dlp --flat-playlist "ytsearch8:KISIDA KYODAN & THE AKEBOSHI ROCKETS 原子崩し"`, варианты `AKEBOSI`, `岸田教団…`, `Melt Downer`, `メルトダウナー` | 200 (yt-dlp) | ❌ полного | Только официальный non-credit ED **90 с** `f5kBk9DgLqk` (upload 2026-10-16), тизеры 20/12/25 с (`qnBJDrZO8Z8`, `P7rRcuEJCXk`, `fwvRUnfgn2A`), неофициальные 90-секундные re-upload’ы, каверы/пианино. Официальный канал `@kisidakyoudan` в последних 40 видео **не имеет** полного MV. Новость OTOTOY от 2026-11-19 сообщает о публикации MV, но через поиск YouTube/YT Music в этой сети полный MV не найден (возможна региональная/временная недоступность — **не подтверждён** отдельным ID) |
| **YouTube Music InnerTube** | `POST music.youtube.com/youtubei/v1/search` (`WEB_REMIX`, `params=EgWKAQIIAWoKEAkQBRAKEAMQBA==` — Songs), запросы `原子崩し`, `岸田教団 原子崩し`, `KISIDA KYODAN…`, `Melt Downer 岸田教団` | 200 | ❌ этого трека | В выдаче только другие песни этого артиста (MAX 3:18–4:27) и посторонние треки; `原子崩し`/`Melt Downer` от KISIDA KYODAN отсутствуют. Это тот же путь, которым ищет `YtdlpProvider` |
| **SoundCloud** | `scsearch10:原子崩し` / `KISIDA KYODAN 原子崩し` / `Melt Downer`; страница `soundcloud.com/kisidakyodantheakebosirockets/melt-downer` | 200 страница; scsearch по `Melt Downer` находит официальный | ✅ только preview | `id 2413653270`, `title Melt Downer`, `full_duration: 207995`, `duration: 30000`, `policy: SNIP`, `downloadable: false`; `yt-dlp -F` даёт только `hls_mp3_1_0_preview` и `http_mp3_1_0_preview` ~128 kbps ~468 KiB (**30 с**). Официальный аккаунт также выложил instrumental/TV size (30 с). Полного потока анонимно нет |
| **NetEase Cloud Music** | `GET music.163.com/api/cloudsearch/pc?s=KISIDA KYODAN 原子崩し&type=1` | 200 | ✅ метаданные | `song id 3448057306`: `原子崩し`, `岸田教団＆THE明星ロケッツ`, `207995` мс, single `原子崩し`, лейбл Warner; `fee: 8`, privilege `st: -1`, `plLevel: none`, `cannotListenReason: 1`; `api/song/enhance/player/url` вернул `url: null`, `code: 404` для 320k и Hi-Res. Без аккаунта/VIP не играет; неофициальный API/ToS |
| **Bilibili** | `GET api.bilibili.com/x/web-interface/search/type?search_type=video&keyword=KISIDA KYODAN 原子崩し` | 200 | ⚠️ неофициальные полные | `BV1sKpg6bEyJ` «ED完整版» 3:29 (28 398 просмотров), `BV1f3ph61EZA` «完整ED» 3:27 (6 805); это пользовательские re-upload’ы, не официальный источник; yt-dlp поддерживает `BiliBili`/`BiliBiliSearch` |
| **NicoNico** | `GET snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search?q=原子崩し 岸田教団` | 200, total 3 | ❌ полного | Только официальный non-credit ED `sm46933453` (90 с), PV (115 с) и постороннее видео |
| **mora** | `GET mora.jp/artist/2111239/` | 200 (HTML) | ✅ | В дискографии: сингл `原子崩し` **2026-10-17**, 1 трек: AAC 320 kbps 261 ¥, FLAC 44.1/16 341 ¥, FLAC 48/24 (Hi-Res) 394 ¥; альбом `原子崩し` **2026-11-25**, 7 треков: 1 361 / 1 771 / 2 044 ¥. Страницы `mora.jp/package/...` отдают 200, но JS-оболочку без содержимого в curl. Официальная покупка, публичного API для скачивания нет |
| **OTOTOY** | `GET ototoy.jp/_/default/p/4336355` и `ototoy.jp/news/131894` | из этой сети **таймаут 000** (и home, и product) | ✅ по индексу (unverified direct) | В поисковом индексе подтверждены страницы: `4336355` (Hi-Res single, 2026-10-17, 03:27), `4336412` (lossless single), `4500299`/`4500413` (альбом 2026-11-25), новость `131894` с чтением `メルトダウナー` и датой 2026-10-17, новость `132881` о MV (2026-11-19). Покупка; API нет; нужен прокси/проверка с боевого хоста |
| **RecoChoku** | `GET recochoku.jp/` и `/search/all/?q=原子崩し` | **403** (Cloudflare), 713 байт | **unverified** | По содержанию не проверено |
| **Amazon Music** | `GET music.amazon.com/search/...`, `amazon.co.jp/s?...` | 200 JS-оболочка / 503 | **unverified** | Результаты не отрендерились без JS; наличие не подтверждено |
| **QQ Music** | `GET c.y.qq.com/soso/fcgi-bin/client_search_cp?w=KISIDA KYODAN 原子崩し&format=json&n=10` | 200 | ❌ | `{"code":0,...,"totalnum":0,"message":"no results"}` |
| **VK** | `GET vk.com/audio?q=KISIDA KYODAN 原子崩し` | 200, 946 КБ | **unverified** | Страница отдаёт login-wall/JS, результат поиска не извлечён |
| **Internet Archive** | `GET archive.org/advancedsearch.php?q=(原子崩し OR "Melt Downer") AND creator:(KISIDA OR Kishida)&output=json` | 200 | ❌ | `numFound: 0` |
| **MusicBrainz** | `GET musicbrainz.org/ws/2/recording?...`, `release-group?...` (3 попытки, свой UA) | **503** «web server currently busy» | **unverified** | Сервер не ответил; повторить с боевого хоста/позже |
| **Last.fm** | `ws.audioscrobbler.com/2.0` без ключа; `last.fm/music/...` | API: invalid key; web: Cloudflare challenge (3 КБ) | **unverified** | Нужен `LASTFM_API_KEY`; аудио не отдаёт в любом случае |
| **Bandcamp** | `GET bandcamp.com/search?q=KISIDA+KYODAN` | 200, но **Client Challenge** (3 038 байт) | **unverified** | SPA/Cloudflare; для мейджор-релиза ожидаемо отсутствует, но не подтверждено |
| **BOOTH** | `GET booth.pm/ja/search/原子崩し` | 200 | ❌ | «原子崩し»に一致する商品は0件 |
| **Soulseek (slskd)** | не настроен в этом окружении | — | **unverified** | По условию задачи существующий поиск трек не находил; отдельно не проверялся |

## 4. Сводная таблица кандидатов

| Источник | Есть именно трек | Японское покрытие | Поиск / романдзи | API / доступ | Легальность / ToS | Сложность интеграции | Вердикт |
|---|---|---|---|---|---|---|---|
| **Apple iTunes Search / Apple Music** | ✅ (JP: `原子崩し`, US: `Melt Downer`, 207 996 мс) | отличное (JP-стор) | `atom` по кандзи в JP-сторе; в US/RU — нет | keyless API, ~20 req/min, preview 30 с; полный трек только покупка/подписка | preview — Promo Content: только потоково, без скачивания/кеша; полный — покупка | средняя (новый каталог `catalog/apple.py`, `ref ap:`, `Source` literal, UI/матчинг) | **высокая для метаданных/обложек/превью** |
| **Deezer API** (уже есть) | ✅ (`Melt Downer`, 208 с, ISRC `JPWP02671038`, релиз 2026-10-17) | хорошее по запросу `原子崩し`, но title EN | поиск `原子崩し` находит; матчинг по title — нет | keyless, уже лимитер 45/5 с; 30 с preview; полного аудио нет; в `available_countries` нет RU | ToS Deezer, preview только 30 с | **низкая** (уже есть; нужен алиас/чтение в matching) | **высокая как каталог/превью; быстро внедрить** |
| **mora** | ✅ (сингл 1 трек, альбом 7 треков) | японский магазин | кандзи/кана | HTML/JS, публичного API нет; аккаунт/оплата JP | официальная покупка; автоматическое скачивание не предусмотрено | высокая (не Provider, только внешняя ссылка/ручная покупка) | **легальный путь для полного файла (покупка + upload)** |
| **OTOTOY** | ✅ (single 03:27, lossless/hi-res; альбом) | японский магазин | кандзи | HTML, API нет; из этой сети таймаут | официальная покупка | высокая (не Provider) | **легальный путь для полного файла (покупка + upload)** |
| **Apple iTunes Store (покупка)** | ✅ | JP/US | кандзи (JP) / `Melt Downer` (US) | покупка трека/альбома | официально | высокая (внешняя покупка) | **легальный путь для полного файла** |
| **YouTube Music / YouTube** | ❌ полного (только 90 с TV size + тизеры) | хорошее по артисту, но не по релизу | поиск находит TV size/тизеры, не 208 с | yt-dlp/InnerTube уже есть | ToS YouTube против скачивания; официального полного аудио нет | уже есть | **не подходит; не ослаблять duration-фильтр** |
| **SoundCloud** | ⚠️ только 30 с `SNIP` (full_duration 207 995) | официальный аккаунт | `Melt Downer` находится, `原子崩し` — нет | официальная страница; полный поток только при подписке/Go+ | ToS SoundCloud; анонимно только preview | уже есть (`soundcloud` provider) | **не подходит для полного файла** |
| **NetEase Cloud Music** | ✅ метаданные 207 995 мс; ❌ поток | китайский каталог, японский релиз есть | кандзи/романдзи | неофициальный API; URL потока `null` без аккаунта/VIP | ToS/авторские права; платный доступ | высокая/серая | **не рекомендуется** |
| **Bilibili** | ⚠️ неофициальные полные re-upload’ы 3:27–3:29 | пользовательские загрузки | кандзи/романдзи | поиск API 200; yt-dlp поддерживает Bilibili | неофициальный контент, нарушение прав, нестабильно | средняя (можно как opt-in fallback) | **не рекомендуется по умолчанию** |
| **NicoNico** | ❌ полного (только TV size 90 с) | японский | кандзи | snapshot API 200 | ToS; полного нет | средняя | низкая |
| **RecoChoku** | **unverified** (403) | японский | — | 403 Cloudflare | — | — | проверить позже |
| **Amazon Music** | **unverified** (JS/503) | японский | — | JS-оболочка | — | — | проверить позже |
| **QQ Music** | ❌ (0 результатов) | китайский | кандзи | API 200 | — | — | нет |
| **VK** | **unverified** (login-wall) | русский | — | нет публичного поиска без сессии | ToS VK | — | не приоритет |
| **Internet Archive** | ❌ (0) | — | — | keyless API | public domain/CC | уже обсуждался | нет |
| **MusicBrainz** | **unverified** (503) | метаданные | — | keyless, 1 rps | открытые данные | уже есть | проверить позже |
| **Last.fm** | **unverified** (нет ключа/Cloudflare) | метаданные | — | ключ API | некоммерческий ToS | уже есть | только метаданные |
| **Bandcamp** | **unverified** (Cloudflare) | инди | — | нет API | — | — | нет |
| **BOOTH** | ❌ (0 товаров) | доджин | кандзи | HTML | — | — | нет |
| **Soulseek** | **unverified** (не настроен) | зависит от пользователей | — | slskd, опционально | пользовательский контент | уже есть при `SLSKD_*` | опционально, не гарантия |

## 5. Топ-3 рекомендации и план внедрения

### Рекомендация 1. Каталог Apple/iTunes Search API (JP-стор) + алиасы названий в matching

**Почему**: это единственный проверенный keyless-API, который по японскому запросу `原子崩し` отдаёт
точные метаданные Spotify-релиза (`trackId 6819323107`, `207996` мс, `2026-10-17`, `岸田教団&THE明星ロケッツ`),
обложку и легальный 30-секундный `previewUrl`. Он закрывает пробел японских каталогов у Weaver (сейчас
есть Deezer/MusicBrainz/Yandex/hitmoz, но Deezer отдаёт английское `Melt Downer`, а Yandex — не про J-pop).

**План внедрения**:

1. Новый модуль `hub/app/catalog/apple.py` (клиент `AppleCatalogClient`):
   - `GET https://itunes.apple.com/search?term={quote(artist + " " + title)}&entity=song&country=jp&limit=10`;
   - `GET https://itunes.apple.com/lookup?id={collectionId}&entity=song&country=jp` для треклиста;
   - `country` выбирать по запросу: `jp` для японского/CJK или `lang=ja`, иначе `us`; сторона
     настраиваемая (конфиг `catalog.apple_country: jp`);
   - маппинг: `trackName`, `artistName`, `collectionName`, `collectionId`, `trackTimeMillis // 1000`,
     `releaseDate[:10]`, `artworkUrl100` → заменить `100x100bb` на `600x600bb`, `previewUrl`,
     `trackViewUrl`; `isrc` в ответе iTunes Search отсутствует — не выдумывать, брать ISRC из Deezer
     при связывании по артист+длительность+дата.
2. Модель/каталог:
   - расширить `Source` в `hub/app/catalog/models.py` (`"ap"`), `make_ref("ap", trackId)`;
   - добавить `ArtistPage`/`SearchResults`/`CatalogTrack` для Apple, клиент в `Services`
     (`self.apple`, `start/stop`), TTL-кеш через `catalog/cache.py`, лимитер ~1 req/s (практический
     лимит Apple ~20 req/min), `User-Agent: Weaver/0.1`;
   - маршруты `api/catalog.py` при необходимости (`ap:<id>`), не ломая существующие `dz:`/`mb:`.
3. Matching:
   - ввести поле `title_aliases: list[str]` (в `CatalogTrack`/`Candidate.extra`/`TrackQuery` или
     отдельный `matching/aliases.py`) и учитывать лучший `title_sim` по основному названию и алиасам;
   - для этого релиза алиасы: `原子崩し` ↔ `メルトダウナー` ↔ `Melt Downer` (чтение подтверждено OTOTOY);
     также нормализовать `AKEBOSI`/`AKEBOSHI`;
   - правило матчинга: если `ISRC` совпал — приоритет; иначе `artist >= 0.90` + `duration ±3 с` +
     совпадение по алиасу/дате релиза; не ослаблять глобальный `duration_tolerance_s`;
   - в `DeezerClient.search_tracks` при запросе CJK искать как сейчас (Deezer сам находит `Melt Downer`
     по `原子崩し`), а в результат подмешивать каноническое японское название/алиасы из Apple при
     наличии — тогда UI показывает `原子崩し`, а файл/превью берутся из Deezer.
4. UI/поток:
   - карточка трека показывает японское название, обложку Apple/Deezer, длительность, год;
   - превью 30 с — только потоково (`preview_url`), **не кешировать и не сохранять** (Promo Content
     Apple); в UI явно помечать «превью 30 с», не выдавать за полный трек;
   - для полного файла — кнопка/ссылка «Купить» (`trackViewUrl` Apple, ссылки mora/OTOTOY), затем
     существующий upload в библиотеку.
5. Тесты и лимиты:
   - фикстуры JSON iTunes (`tests/`), тесты маппинга, выбора сторфронта, TTL-кеша, лимитера;
   - тест `score`/`select`: запрос `原子崩し` + кандидат `Melt Downer` с алиасом проходит `auto`
     (или `confirm` с явным правилом), а `原子崩し (TVサイズ)` 89–90 с и тизеры 20–25 с отсекаются
     по длительности; `AKEBOSI`/`AKEBOSHI` не штрафуется ниже порога;
   - SSRF/egress: добавить в allowlist `itunes.apple.com`, `is1-ssl.mzstatic.com`,
     `audio-ssl.itunes.apple.com` (и CDN обложек), проверить через `net_guard.validate_url`;
     не принимать произвольные URL из ответа без проверки хоста; таймауты, лимит размера ответа,
     `country` только из белого списка.

**Ограничения**: Apple отдаёт только 30-секундное превью и метаданные; полный трек через Apple
не скачать. `previewUrl` нельзя кешировать/скачивать (ToS Apple). В RU-сторе трека нет; нужен JP-стор.
Лимит запросов ~20/мин — обязателен кеш и троттлинг.

### Рекомендация 2. Использовать существующий Deezer + исправить сопоставление японских названий

**Почему**: это самый быстрый путь без нового внешнего источника. `DeezerClient` уже есть, API
keyless, лимитер `catalog.deezer_rate` (45 req / 5 s) настроен, а поиск `q=原子崩し` уже возвращает
нужный трек (`4344725962`, `Melt Downer`, 208 с, ISRC `JPWP02671038`, релиз 2026-10-17) с обложкой,
альбомом и 30-секундным `preview`.

**План**:

1. Добавить в matching поддержку алиасов/чтений (см. п. 1) — без этого кандидат `Melt Downer` получает
   `0.50 < 0.65` и не находится. Для `原子崩し` добавить чтение `メルトダウナー`/`Melt Downer`
   (можно через небольшой curated-словарь японских чтений или через связку с Apple-каталогом выше).
2. В `DeezerClient`/`map_track` добавить (или в `Candidate.extra`) альтернативные названия, обложку,
   `isrc`, `release_date`; при выборе между синглом 2026-10-17 (`4344725962`) и альбомной версией
   2026-11-25 (`4403133901`) предпочитать совпадение даты/альбома/длительности — это один и тот же
   трек (одинаковый ISRC и длительность).
3. UI: показывать `preview` как 30-секундное прослушивание; для полного файла Deezer API не даёт
   аудио — только пометка «купить/загрузить».
4. Проверить с боевого хоста: `available_countries` для трека не содержит `RU`, хотя из этой сети
   API и preview-CDN отдали 200. Если продовый egress в RU — убедиться, что Deezer не геоблокирует
   каталог/превью; предусмотреть fallback на Apple JP.
5. Тесты: `search_tracks("岸田教団&THE明星ロケッツ", "原子崩し")` возвращает `Melt Downer` первым;
   `match_catalog` с алиасом даёт `auto`/`confirm`; `preview_url` не кешируется как файл.

### Рекомендация 3. Легальный полный файл: покупка в mora / OTOTOY / iTunes Store + существующий upload

**Почему**: ни один публичный keyless API не отдаёт полный 208-секундный трек легально. При этом
трек продаётся официально:

- **mora**: сингл `原子崩し` от 2026-10-17, 1 трек — AAC 261 ¥, FLAC 16/44.1 341 ¥, Hi-Res 48/24
  394 ¥; альбом 7 треков от 2026-11-25 — 1 361 / 1 771 / 2 044 ¥ (страница артиста `mora.jp/artist/2111239/`).
- **OTOTOY**: single Hi-Res `ototoy.jp/_/default/p/4336355` (2026-10-17, 03:27) и lossless
  `/4336412`, альбом `/4500299`, `/4500413`; из этой сети прямой curl таймаутил (проверить с боевого
  хоста/прокси).
- **iTunes Store**: `trackViewUrl` из JP-сторфронта (`music.apple.com/jp/album/.../6819323107`),
  покупка трека/альбома; в US-сторе тот же релиз под названием `Melt Downer`.

**План**:

- Не встраивать парсер/скрейпер магазинов и обход оплаты. Добавить в карточку трека/результаты
  внешние ссылки «Купить на mora/OTOTOY/iTunes» (если продукт хочет) и подсказку загрузить купленный
  файл через уже существующий upload (поддерживаются mp3/m4a/aac/flac/ogg/opus/wav).
- После загрузки метаданные/обложку можно взять из Apple/Deezer (или из тегов файла).
- Это закрывает сценарий «у меня есть этот трек легально» без нарушения ToS и без DRM-обхода.

### Дополнительно: почему не YouTube/yt-dlp и не «серые» источники

- **YouTube/yt-dlp**: полного трека нет; официальный канал выложил только тизеры и non-credit ED
  90 с, а YouTube Music поиск (тем же `WEB_REMIX`/`params`, что использует `YtdlpProvider`) не
  возвращает `原子崩し`/`Melt Downer` этого артиста. Существующий `ytdlp`-провайдер работать не будет;
  ослаблять `duration_tolerance_s` ради 90-секундной версии нельзя — это подменит трек TV-size’ом.
- **SoundCloud**: официальный трек есть, но `policy: SNIP`, `duration: 30000`, `full_duration: 207995`;
  `yt-dlp` видит только preview-форматы 128 kbps (~30 с). Как полный источник не годится.
- **NetEase**: полные метаданные есть, но поток `null` без аккаунта/VIP, неофициальный API; не
  рекомендовать.
- **Bilibili**: полные пользовательские re-upload’ы есть (`BV1sKpg6bEyJ`, `BV1f3ph61EZA`), yt-dlp
  поддерживает Bilibili, но это неофициальный контент с риском нарушения прав и нестабильностью.
  Допустим только как явно включаемый пользователем «серый» fallback с предупреждением, не по умолчанию.
- **Soulseek**: если `SLSKD_*` настроены, можно попробовать как ручной/библиотечный источник, но
  гарантии наличия и качества нет; в этом окружении не проверялся.

## 6. Где прямо сейчас получить именно этот трек в Weaver-совместимом виде

| Что нужно | Что уже есть / что сделать |
|---|---|
| **Метаданные, поиск, обложка** | Spotify embed (уже резолвится Weaver); **Deezer** уже находит `Melt Downer` по `原子崩し` (нужен алиас в matching); **Apple iTunes Search JP** даёт каноническое `原子崩し` (добавить каталог `ap:`) |
| **Прослушивание (превью 30 с)** | Deezer `preview` (200 `audio/mpeg`, ~480 КБ) и Apple `previewUrl` (200 `audio/x-m4p`, ~1 МБ); только потоково, без сохранения/кеша (особенно Apple Promo Content) |
| **Полный файл 208 с, легально** | Купить сингл/альбом в **mora** (261–394 ¥) / **OTOTOY** (lossless/Hi-Res) / **iTunes Store (JP/US)** и загрузить файл в библиотеку Weaver существующим upload; после этого Weaver сможет тегировать/играть/скачивать его как обычный библиотечный трек |
| **Полный файл через существующие провайдеры** | `hitmoz`, `hitmos.fm`, `ytdlp`, `soundcloud`, `yt_reupload`, `soulseek` — **не находят полный трек** (YouTube только 90 с/тизеры; SoundCloud только 30 с `SNIP`; остальные пусто/не настроены). Ничего включать в существующем конфиге не поможет |
| **Если владелец сознательно принимает серый fallback** | Bilibili re-upload через `yt-dlp` (нужен отдельный провайдер/поиск Bilibili и предупреждение о правах) либо Soulseek; не рекомендуется как штатный источник |

## 7. Воспроизводимые команды и результаты

Все команды выполнялись из корня worktree; для Python использовался `hub/.venv/bin/python`
(создан `uv run yt-dlp` в `hub/`; `.venv` в `.gitignore`, медиа не скачивалось).

```sh
# 1. Spotify embed (только метаданные, без аудио)
curl -sS -L -A 'Mozilla/5.0' \
  'https://open.spotify.com/embed/track/2hhGjYncdykHxnxuqMURnN' \
  | grep -o '"name":"[^"]*"\|"duration":[0-9]*\|"isoString":"[^"]*"'
# → "原子崩し", "KISIDA KYODAN & THE AKEBOSI ROCKETS", duration 207995, 2026-10-17

# 2. Deezer: поиск находит трек; превью 30 с
curl -sS -G 'https://api.deezer.com/search/track' \
  --data-urlencode 'q=原子崩し' --data-urlencode 'limit=5'
# → id 4344725962, title "Melt Downer", artist "KISIDA KYODAN & THE AKEBOSI ROCKETS",
#   duration 208, isrc JPWP02671038, release 2026-10-17, album "Melt Downer"
curl -sS 'https://api.deezer.com/track/4344725962'
# → readable true, preview https://cdnt-preview.dzcdn.net/...mp3 (HEAD: 200 audio/mpeg, 479827 bytes)

# 3. Apple iTunes Search JP: точные метаданные + preview
curl -sS -G 'https://itunes.apple.com/search' \
  --data-urlencode 'term=原子崩し' --data-urlencode 'entity=song' \
  --data-urlencode 'country=jp' --data-urlencode 'limit=25'
# → trackId 6819323107 / 6832671996: 原子崩し, 岸田教団&THE明星ロケッツ, 207996 ms, 2026-10-17
curl -sS -G 'https://itunes.apple.com/lookup' \
  --data-urlencode 'id=6819323107' --data-urlencode 'country=jp' --data-urlencode 'entity=song'
# → previewUrl (audio/x-m4p, 1043828 bytes, ~30 s), trackViewUrl music.apple.com/jp/...

# 4. YouTube / YouTube Music: полного трека нет
cd hub
.venv/bin/yt-dlp --no-warnings --flat-playlist \
  --print '%(id)s | %(title)s | %(channel)s | %(duration)s' \
  'ytsearch10:KISIDA KYODAN & THE AKEBOSHI ROCKETS 原子崩し'
# → f5kBk9DgLqk (90 s non-credit ED), тизеры 12/20/25 s, неофициальные 90 s/каверы; 208 s нет
.venv/bin/yt-dlp --no-warnings --flat-playlist --playlist-end 40 \
  --print '%(id)s | %(title)s | %(duration)s' \
  'https://www.youtube.com/@kisidakyoudan/videos'
# → полного MV «原子崩し» в последних 40 видео нет (только тизеры 20/12/25 s)

# 5. SoundCloud: официальный трек только SNIP 30 с
.venv/bin/yt-dlp --no-warnings --flat-playlist \
  --print '%(id)s | %(title)s | %(uploader)s | %(duration)s' \
  'scsearch8:Melt Downer'
# → 2413653270 | Melt Downer | KISIDA KYODAN & THE AKEBOSI ROCKETS | 30.0
curl -sS -L -A 'Mozilla/5.0' \
  'https://soundcloud.com/kisidakyodantheakebosirockets/melt-downer' \
  | grep -o '"duration":[0-9]*\|"full_duration":[0-9]*\|"policy":"[^"]*"'
# → duration 30000, full_duration 207995, policy "SNIP"
.venv/bin/yt-dlp --no-warnings --skip-download -F \
  'https://soundcloud.com/kisidakyodantheakebosirockets/melt-downer'
# → только hls_mp3_1_0_preview / http_mp3_1_0_preview (~468 KiB, 128 kbps, 30 s)

# 6. NetEase: метаданные есть, поток без аккаунта — null
curl -sS -G -A 'Mozilla/5.0' -e 'https://music.163.com/' \
  'https://music.163.com/api/cloudsearch/pc' \
  --data-urlencode 's=KISIDA KYODAN 原子崩し' --data-urlencode 'type=1'
# → id 3448057306, 原子崩し, 207995 ms, fee 8, privilege plLevel none, cannotListenReason 1
curl -sS -G -A 'Mozilla/5.0' -e 'https://music.163.com/' \
  'https://music.163.com/api/song/enhance/player/url' \
  --data-urlencode 'id=3448057306' --data-urlencode 'ids=[3448057306]' --data-urlencode 'br=320000'
# → url: null, code: 404

# 7. Bilibili: неофициальные полные re-upload’ы
curl -sS -G -A 'Mozilla/5.0' -e 'https://www.bilibili.com/' \
  'https://api.bilibili.com/x/web-interface/search/type' \
  --data-urlencode 'search_type=video' --data-urlencode 'keyword=KISIDA KYODAN 原子崩し'
# → BV1sKpg6bEyJ (3:29), BV1f3ph61EZA (3:27) — пользовательские загрузки

# 8. Прочие проверки
curl -sS -G 'https://archive.org/advancedsearch.php' \
  --data-urlencode 'q=("原子崩し" OR "Melt Downer") AND creator:(KISIDA OR Kishida)' \
  --data-urlencode 'fl[]=identifier' --data-urlencode 'output=json'
# → numFound: 0
curl -sS -G 'https://c.y.qq.com/soso/fcgi-bin/client_search_cp' \
  --data-urlencode 'w=KISIDA KYODAN 原子崩し' --data-urlencode 'format=json' --data-urlencode 'n=10'
# → totalnum: 0, "no results"
curl -sS -L -A 'Mozilla/5.0' 'https://booth.pm/ja/search/原子崩し'
# → 0 товаров
curl -sS -L -A 'Mozilla/5.0' 'https://mora.jp/artist/2111239/'
# → 200; сингл 2026-10-17 (1 трек) и альбом 2026-11-25 (7 треков) в дискографии
```

## 8. Ограничения и риски

- **Локация/сеть проверки**: замеры сделаны из egress-окружения worktree; для боевого хоста Weaver
  часть сервисов может вести себя иначе (Deezer `available_countries` не содержит RU; OTOTOY из этой
  сети таймаутил; RecoChoku/Cloudflare 403; Amazon Music рендерится JS; MusicBrainz 503; VK login-wall).
  Всё непроверенное помечено `unverified`.
- **Неоднозначность названий**: `原子崩し` (kanji), `メルトダウナー` (кана), `Melt Downer` (ромадзи/EN)
  — без явных алиасов/чтений Weaver будет отбрасывать корректный трек или, наоборот, путать с другими
  композициями. Нужен контролируемый словарь алиасов/ISRC-приоритет, а не глобальное смягчение порогов.
- **Длительности**: TV-size 89–90 с и тизеры 12–25 с не должны проходить как полный трек;
  `duration_tolerance_s: 3` уже защищает, но при добавлении новых источников это надо покрыть тестами.
- **Правовые ограничения**: полный файл нельзя легально получить из Deezer/Apple/Spotify/NetEase
  без покупки/подписки; Apple preview — только промо-стрим без сохранения и кеширования; Spotify
  Web API/Premium/аудио не используются; Bilibili re-upload — неофициальный контент; NetEase —
  неофициальный API и платный доступ; никакого обхода DRM/лицензий не предлагается.
- **Стабильность парсинга**: iTunes Search — стабильный JSON, но неофициально ограничен ~20 req/min;
  Deezer уже имеет ретраи/квоты; YouTube/YouTube Music нестабильны (бот-проверки, регион, JS-runtime);
  SoundCloud `SNIP` может меняться; Bilibili зависит от пользовательских загрузок.
- **SSRF/безопасность**: для нового Apple-каталога нужно явно разрешить только хосты Apple
  (`itunes.apple.com`, `is1-ssl.mzstatic.com`, `audio-ssl.itunes.apple.com`) в `net_guard`, проверять
  редиректы/размеры ответов и не сохранять `previewUrl` как файл.
- **Медиа не коммитилось**: в репозиторий добавлен только этот отчёт; аудио/обложки не скачивались.

## 9. Ссылки на источники

- Spotify embed (метаданные): https://open.spotify.com/embed/track/2hhGjYncdykHxnxuqMURnN
- Deezer API: https://api.deezer.com/search/track?q=原子崩し , https://api.deezer.com/track/4344725962 ,
  https://api.deezer.com/album/1120256622
- Apple iTunes Search API: https://itunes.apple.com/search?term=原子崩し&entity=song&country=jp ,
  https://itunes.apple.com/lookup?id=6819323107&country=jp&entity=song
- mora (исполнитель): https://mora.jp/artist/2111239/
- OTOTOY: https://ototoy.jp/news/131894 (чтение «メルトダウナー», релиз 2026-10-17),
  https://ototoy.jp/news/131894 , https://ototoy.jp/news/132881 (MV 2026-11-19),
  https://ototoy.jp/_/default/p/4336355 (single Hi-Res), https://ototoy.jp/_/default/p/4336412 (lossless),
  https://ototoy.jp/_/default/p/4500299 , https://ototoy.jp/_/default/p/4500413 (альбом)
- YouTube: https://www.youtube.com/watch?v=f5kBk9DgLqk (official non-credit ED, 90 s),
  https://www.youtube.com/@kisidakyoudan/videos
- SoundCloud: https://soundcloud.com/kisidakyodantheakebosirockets/melt-downer
- NetEase Cloud Music: https://music.163.com/api/cloudsearch/pc
- Bilibili: https://www.bilibili.com/video/BV1sKpg6bEyJ , https://www.bilibili.com/video/BV1f3ph61EZA
- NicoNico snapshot API: https://snapshot.search.nicovideo.jp/api/v2/snapshot/video/contents/search
- Internet Archive: https://archive.org/advancedsearch.php
- QQ Music: https://c.y.qq.com/soso/fcgi-bin/client_search_cp
- BOOTH: https://booth.pm/ja/search/原子崩し
- Weaver code: `hub/app/providers/base.py`, `hub/app/providers/ytdlp.py`,
  `hub/app/catalog/deezer.py`, `hub/app/catalog/models.py`, `hub/app/matching/score.py`,
  `hub/app/matching/select.py`, `hub/app/services.py`, `hub/app/net_guard.py`,
  `config.example.yaml`, `ARCHITECTURE.md`
