# Живая проверка Bilibili (2027-01-02)

Окружение: egress из worktree, `yt-dlp 2026.10.26`, ffmpeg/ffprobe 5.1.9 (Docker-образ `weaver-hub:local`), медиа
скачивалось во временный каталог внутри worktree (`hub/.live-bili/`, после проверки удалён, в git не попало).

## 1. Поиск

Публичный web API: `GET https://api.bilibili.com/x/web-interface/search/type?search_type=video&keyword=...`
(header `User-Agent` браузера, `Referer: https://www.bilibili.com/`; при повторных запросах без browser-cookies
API отдаёт `-412` risk control — с cookies `buvid3`/`buvid4` из `x/frontend/finger/spi` запросы проходили, `code=0`).

Ключ `KISIDA KYODAN 原子崩し` (сырой API и `BilibiliProvider.search` с `duration_s=208`):

| BV | длительность | автор / загрузчик | просмотры | название |
|---|---|---|---|---|
| `BV1sKpg6bEyJ` | `3:29` (209 с) | `百億_光年` | 28399 | 【中日字幕/ED完整版】魔禁外传 某暗部的少女共栖 ED「原子崩し」/ 岸田教団&THE明星ロケッツ【无损音质】 |
| `BV1f3ph61EZA` | `3:27` (207 с) | `小千代字幕组` | 6805 | 【中日字幕/完整ED】某暗部的少女共栖「原子崩坏(熔毁者)/原子崩し(メルトダウナー)」岸田教団&THE明星ロケッツ |

Ключ `岸田教団`: провайдер вернул полные `BV1sKpg6bEyJ` (3:29), `BV1f3ph61EZA` (3:27), а также `BV1Y5po6zEjK`
(3:31), `BV1QznV61E5R` (3:29), `BV1uRsH6GExv` (3:29); короткие/шумные ролики не прошли фильтр.
Ключ `KISIDA KYODAN 原子崩し` без длительности в запросе: API также отдаёт `BV1CX2JzhE5b` (5:44, игра/разбор),
`BV1gmUPzqEE4` (1:33), `BV1ax411d7Fe` (10:24), `BV1qezjBrEon` (2:40) — они отсекаются правилами шума/длительности.

Ключ `Melt Downer` (как есть): в первых 20 результатах API нет полного ~208 с re-upload'а (0:39, 27:19, 4:31,
4:36, 3:04, 4:59, 3:09, 3:34, 2:02, 4:41, 3:09, 17:12, 61:04, 4:42, 1:45, 5:00, 41:13, 0:31, 5:19, 1:17).
Связанный запрос `岸田教団 Melt Downer` находит `BV1f3ph61EZA` (3:27, 表 6805) — то есть полный трек в выдаче
Bilibili есть, но для каталожного `Melt Downer` одного названия без исполнителя недостаточно; фильтр провайдера
корректно отбрасывает короткие/нерелевантные ролики.

Проверено тестами (`hub/tests/test_bilibili.py`): короткие 12–90 с и шум отбрасываются, полные 207/209 с проходят,
`<em>`-подсветка очищается, `//`-обложка становится `https://`, BV regex строгий.

## 2. Скачивание полного BV и ffprobe/postcheck

Выбран `BV1sKpg6bEyJ` (страница/API сообщают 208–209 с; `yt-dlp --simulate` вернул `duration=208.033`,
`ext=mp4`, `acodec=mp4a.40.2`, заголовок совпадает).

Команда проверки `yt-dlp` (host egress; фиксированный URL отвечал 412 risk control, поэтому для проверки
использован cache-bypass query на тот же ролик):

```sh
yt-dlp --simulate --user-agent '<Chrome 131>' --referer https://www.bilibili.com/ \
  --print '%(id)s | %(title)s | %(duration)s | %(ext)s | %(acodec)s' \
  'https://www.bilibili.com/video/BV1sKpg6bEyJ?spm_id_from=333.1007'
# BV1sKpg6bEyJ | ... | 208.033 | mp4 | mp4a.40.2
```

Полное скачивание через `BilibiliProvider.fetch` (yt-dlp) в этом egress столкнулось с двумя сетевыми
ограничениями Bilibili: страница `www.bilibili.com/video/BV1sKpg6bEyJ` периодически отвечает `412`
(провайдер делает один retry с cache-bypass query `?spm_id_from=333.1007`), а основной DASH-CDN
`upos-hz-mirrorakam.akamaized.net` из этой сети отдаёт `403`/`567` (в т.ч. с cookies/Referer/Range).
`BilibiliProvider.fetch` теперь передаёт `http_chunk_size=10 MiB`, чтобы yt-dlp запрашивал DASH-Range
(без `Range` CDN Bilibili отвечает `567`). Для проверки самого медиафайла использован резервный CDN из
`x/player/playurl` (`fnval=16`, аудио `30280`: `audio/mp4`, `mp4a.40.2`, 227 946 bps):

```sh
# backup URL из Bilibili playurl API, Range обязателен (иначе 567)
curl -H 'Range: bytes=0-' -A '<Chrome 131>' -e 'https://www.bilibili.com/video/BV1sKpg6bEyJ/' \
  "$BACKUP_AUDIO_URL" -o raw.m4s   # HTTP 206, 5 925 945 bytes
ffmpeg -y -i raw.m4s -vn -c:a copy fetched.m4a
ffprobe -v error -show_format -show_streams -of json fetched.m4a
```

Результат `ffprobe`: контейнер `mov,mp4,m4a,3gp,3g2,mj2`, длительность `207.958 s`, общий битрейт `227 774 bps`,
аудиопоток `aac` (`LC`), `48000 Hz`, stereo, `224 740 bps`, размер `5 920 944 bytes`.
`app.library.probe.postcheck(path, 208, 3, 0.7)`: `ok=True`, `duration_s=207.957`, `codec=aac`,
`bitrate_kbps=225`, `warnings=[]`; `mutagen.mp4.MP4` читает файл (207.957 s, 2 ch, 48000 Hz).
Вывод: дефолт `audio_format: m4a` подходит (AAC remux без перекодирования, совместим с postcheck/импортом/стримом);
менять его на `mp3` не нужно. Медиа в репозиторий не коммитилось.

## 3. Риски

- Bilibili API/CND нестабильны и чувствительны к IP/риск-контролю (`-412`, `403/567`); источник опционален
  (`bilibili.enabled`, `sources`), ошибки русские и не блокируют streaming/preview-откат.
- Для стабильного поиска/скачивания на боевом хосте может понадобиться egress IP, которому Bilibili не отдаёт
  risk control, либо cookies браузера; провайдер не принимает произвольные URL и работает только с BV id.

## 4. Совместимость и БД

Схема БД не менялась: новых таблиц/колонок/миграций Alembic нет. `Candidate`, `candidate_token`, `ListenOut`/
`ListenOut.kind`, `X-Weaver-Listen-Kind`, `/api/listen*`, `/api/search*`, `/api/downloads*` и `/app/*` сохраняют
прежние контракты; при `bilibili.enabled=false` и без Soulseek поведение и порядок streaming-источников прежние.
Web/UI не менялись, поэтому `npm run typecheck`/`build` не требовались.
