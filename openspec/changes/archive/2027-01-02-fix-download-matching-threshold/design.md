## Context

Запрос пользователя — разбор загрузки 231: трек `No buts!` / KISIDA KYODAN & THE AKEBOSHI ROCKETS, альбом
Melt Downer, 212 с. YouTube вернул 15 треков того же артиста, после `duration ±3` остался `コノハ - konoha`
(211 с, альбом LITERAL WORLD): `score 0.6311`, `title_sim 0.30`, `artist 0.9459`, `bonus 1.0`. Кандидат был
ниже `confirm_threshold 0.65`, но скачался/пытался скачаться и попал в `chosen`; падение на YouTube bot-check
дало общее сообщение «Ни один кандидат не подошёл (ytdlp: YouTube запросил проверку…)».

### As-Is

- `rank_candidates` (`hub/app/matching/select.py`) жёстко фильтрует по `artist_min_ratio`, длительности ±
  `duration_tolerance_s` и `reject_words`, сортирует по score, но не отсекает слабые совпадения по
  `confirm_threshold`/`title_sim`. `handle_download_item` (`hub/app/jobs/downloads.py`) пытается скачать первых
  кандидатов каждого провайдера/Soulseek/heard/reuploads без порога. `chosen_candidate_json` и `provider`
  записываются в `try_candidates` до `fetch`/postcheck.
- В конце `handle_download_item` одна и та же ветка `Ни один кандидат не подошёл ({last_reason})` используется и
  когда подходящего совпадения не было, и когда уверенный кандидат упал на скачивании/проверке.
- `_bonus` (`hub/app/matching/score.py`) при точной длительности (±3 с) возвращает `1.0` независимо от того,
  что оба известных альбома не совпадают.
- `hub/app/listen.py` (`_search`, `search_in_order`, `probe`, download-only ветки, `_still_fits`, `_repick`,
  `_remembered`, `listened_candidate`) берёт первого ranked-кандидата без проверки `confirm_threshold`/
  `title_min_ratio`.

## Goals / Non-Goals

**Goals:**
- Не скачивать и не проигрывать автоматически слабые совпадения; оставлять их в `candidates_json`/UI для
  ручного выбора.
- Разделить ошибки `needs_review`: нет уверенного совпадения vs уверенный файл не скачался/не прошёл проверку vs
  ручной retry не скачался.
- Сделать `bonus` честным при несовпадении известных альбомов.
- Добавить настраиваемый `matching.title_min_ratio` (default 0.5, 0..1) с allowlist/валидацией админки.
- Сохранить API/статусы/`DownloadItemOut`/`ListenOut`, импорт/плейлисты, гонки/идемпотентность и работу без
  миграции БД.

**Non-Goals:**
- Не менять `rank_candidates` так, чтобы слабые кандидаты исчезали из списка ручного выбора.
- Не менять схему БД, очередь задач, формат `candidates_json`/`chosen_candidate_json`, SSE и `candidate_token`.
- Не переписывать логику источников, `full_only`, алиасов, Bilibili/reuploads/Soulseek/uncensored guard.
- Не выполнять архивацию change'а и `council-validate` в рамках воркерской задачи.

## Decisions

### 1. Формула score и пороги уверенного совпадения

Базовая формула не меняется:
`total = max(0, 0.5 * title_sim + 0.35 * artist_sim + 0.15 * bonus - version_penalty)`, где
`version_penalty = 0.2` при несовпадении вида версии (`remix/live/slowed/...`), а `bonus`:
- длительность ±3 с → `1.0`, ±10 с → `0.5`, хуже → `0.0` (если обе длительности известны);
- совпадение известных альбомов (`title_sim` альбомов ≥ `0.85`, с учётом алиасов) добавляет `0.5` (cap `1.0`);
- **новое:** если оба альбома известны и не совпадают, `bonus` не превышает `0.5` (даже при точной длительности
  ±3 с); при неизвестном хотя бы одном альбоме действует прежняя логика.

Для примера из бага: `title=0.3`, `artist≈1.0`, `bonus` при разных альбомах теперь `0.5`, итог `≈0.575`
(в исходном отчёте с `artist 0.9459` — `≈0.556`), что ниже `confirm_threshold 0.65` и дополнительно ниже
`title_min_ratio 0.5`.

Уверенным считается кандидат, прошедший все условия:
1. `artist_sim >= matching.artist_min_ratio` (0.90);
2. известные длительности в пределах `matching.duration_tolerance_s` (3 с);
3. нет `reject_words` (кроме запрошенных версией);
4. `total >= matching.confirm_threshold` (0.65);
5. `title_sim >= matching.title_min_ratio` (0.5, новое поле `MatchingCfg.title_min_ratio`).

В `select.py` добавляются helpers `match_score(q, c)`, `is_confident_match(q, c, cfg)`,
`confident_matches(q, cands, cfg)`. `rank_candidates` использует `match_score` и по-прежнему возвращает
scored-копии всех кандидатов, прошедших жёсткие фильтры (включая слабых) — список нужен для ручного выбора.
Пороговое значение `title_min_ratio` применяется через `>=`; настройка доступна в админке как
`matching.title_min_ratio` («Минимальное совпадение названия») и валидируется в диапазоне 0..1 в существующем
цикле порогов `_validate_extra`.

### 2. Загрузка: автоматические попытки, `chosen`, ошибки

В `handle_download_item`:
- `all_cands` аккумулирует всех ranked-кандидатов всех этапов (Soulseek, обычные источники, reuploads) и
  сохраняется в `candidates_json` до попыток скачивания (как и раньше, с лимитами `MAX_SHOWN`/
  `MAX_SHOWN_REUPLOADS`).
- Для автоматических попыток используются только `confident_matches(q, cands, mcfg)`; `tries = confident[:MAX_TRIES_PER_PROVIDER]`.
  Слабые кандидаты не пытаются скачиваться, но остаются в `candidates_json`. Для `guard` (explicit Russian)
  разделение на trusted/held применяется уже к уверенным кандидатам; `held` не теряет уверенных.
- `listened_candidate` используется, только если кандидат уверенный (`is_confident_match` + guard); слабый старый
  кэш прослушивания игнорируется.
- Явный `chosen` (ручной retry с `candidate_index`/`url` или выбранный клиентом кандидат) идёт в
  `try_candidates` без проверки порога — пользователь выбирает сам.
- `had_confident` фиксирует, что хотя бы один уверенный кандидат был найден/попробован.
- `provider`/`chosen_candidate_json` по-прежнему пишутся в `try_candidates` перед попыткой, поэтому при провале
  уверенного кандидата `chosen` может отражать последнюю попытку; слабые кандидаты в эти поля не попадают.

Итоговые статусы/ошибки при `meta`:
- `chosen` и попытка не удалась → `needs_review`, «Не удалось скачать выбранный файл: {last_reason}».
- Кандидатов нет вообще → прежнее поведение (`Не найдено ни в одном источнике`/`все источники недоступны`).
- Кандидаты есть, но ни один не уверенный (`not had_confident`) → `needs_review`,
  «Нет подходящего файла: ни один кандидат не прошёл порог совпадения», `chosen_candidate_json=None`,
  `provider=None`, `candidates_json` сохранён.
- Уверенные кандидаты были, но все упали на `fetch`/postcheck → `needs_review`,
  «Файл не скачался или не прошёл проверку: {last_reason}»; `chosen`/`provider` — последняя попытка.
- Без `meta` поведение сбора кандидатов прежнее (`classify(all_cands)` для подсказки «подтвердите/выберите файл»),
  порог не блокирует ручной выбор.

Порог применяется к попыткам каждого этапа отдельно: слабые у одного источника не блокируют следующие
(reuploads/download-only/fallback), а `all_cands` продолжает аккумулировать всех. `DownloadItemOut` и SSE не
меняются.

### 3. Прослушивание

В `listen.py` helper `_choice_query`/`_choice_confident` извлекает `TrackQuery` из `query`/`pquery` выбора и
проверяет `is_confident_match`. Пороги применяются:
- в `_search` после `search_provider` (до среза `MAX_TRIES_PER_PROVIDER`) — покрывает `search_in_order`, `probe`,
  `_search_all` и все download-only ветки; слабые кандидаты не попадают в `full`, `accept_download_only`/open;
- `_still_fits` и `_repick` — track-page check и download-grade перевыбор используют `is_confident_match`/
  `confident_matches`, слабый `best` не сохраняется;
- `listened_candidate` — после проверки/ожидания track-page кэшированный кандидат проверяется теми же порогами и
  при несоответствии возвращает `None`;
- `_remembered` — старый кэшированный `full`-выбор с слабым кандидатом или устаревшими порогами игнорируется
  (перерезолвится), `alternates` фильтруются по порогу. Записи без `query`/`pquery` (file-ref, hitmoz-ref)
  сохраняют прежнее поведение.

Если у провайдера только слабые кандидаты, `_search` возвращает `[]` без добавления в `trouble`, поэтому
срабатывает обычный fallback: следующий провайдер, download-only, preview при наличии `preview_url`, иначе
прежние `404`/`502`. `ListenOut`, `candidate_token`, `full_only=1` и обработка ошибок не меняются.

### 4. Владение данными, транзакции и гонки

Владелец данных не меняется: состояние загрузки — `DownloadItem` (`candidates_json`, `chosen_candidate_json`,
`provider`, `status`, `error`), статусы обновляются существующими `update_item`/`session_scope`; listen-кэш —
`catalog_cache`/память процесса. Новых таблиц, блокировок и транзакционных границ нет. Обработка гонок и
идемпотентность не меняются: `retry`/`cancel`/`delete` уже сериализуются блокировкой строки, `update_item`
сливает пользовательские флаги `query_json`, а очередь доставляет `download_item` один раз на попытку. Порог —
чистая детерминированная проверка над кандидатом и конфигом на момент выполнения, поэтому повтор задачи с тем же
конфигом даёт тот же выбор; изменение `title_min_ratio` в админке применяется к следующим попыткам/резолвам без
миграции.

### 5. Влияние на импорт, плейлисты и совместимость

- Импорт/плейлисты/миксы не меняются: при отсутствии уверенных кандидатов элемент получает `needs_review`,
  `PendingPlaylistAdd` сохраняется как раньше, `process_playlist_adds` пропускает `needs_review` и не блокирует
  готовые треки; ручной retry после выбора кандидата доводит загрузку до `done` и вставляет трек на место.
- `expand_batch`, `create_items`, `catalog_commit`, `DownloadItemOut`, SSE-события и `/app/*` не меняются.
- Старые клиенты и конфиги: `MatchingCfg.title_min_ratio` имеет default `0.5`, поэтому отсутствие поля в
  `config.yaml` ничего не ломает; старый `chosen`-кэш/`listened_candidate` с слабым кандидатом теперь просто не
  используется. Pydantic-настройка `matching.title_min_ratio` появляется в `/api/admin/settings`; схема БД не
  меняется, Alembic-миграция не требуется. Capability в `/healthz` не добавляется — API и статусы стабильны.

### 6. Ошибки и формат ответов API

Форматы ошибок API не меняются: по-прежнему `DownloadItemOut.error` — русская строка, HTTP-статусы и поля
`candidates`/`chosen`/`provider` прежние. Различие формулировок:
- нет уверенного совпадения: «Нет подходящего файла: ни один кандидат не прошёл порог совпадения»;
- уверенный файл не скачался/не прошёл postcheck: «Файл не скачался или не прошёл проверку: {last_reason}»;
- ручной retry не скачался: «Не удалось скачать выбранный файл: {last_reason}».
Новых полей в API нет; `DownloadItemOut` не расширяется.

### 7. План тестов и откат

- Unit: `test_score.py` — кэп `bonus` 0.5 при несовпадении альбомов и точной длительности, 1.0 при совпадении
  альбомов, ±8 с и разные альбомы → 0.5, прежние проверки; `test_select.py` — точное совпадение, слабый пример
  `No buts!`/`コノハ - konoha` (title 0.3, total 0.575, отклонён, но остаётся в `rank_candidates`), границы
  title/score, алиас альбома `Melt Downer`/`原子崩し`, version penalty, ручной список не фильтруется.
- Админка: `EXPECTED_KEYS` + `matching.title_min_ratio`, валидация 0..1 (422 с русским сообщением).
- Интеграция загрузки (`test_flow.py`): слабый кандидат не скачивается (`fetched == 0`, `needs_review`, error про
  порог, `chosen`/`provider` пусты, `candidates` содержит слабого); уверенный скачивается; уверенный с падением
  fetch (`fetched == 1`, error про скачивание, `chosen` заполнен); ручной retry слабого кандидата скачивается.
- Прослушивание (`test_listen.py`): только слабый кандидат → preview или 404 (без preview), с preview_url —
  preview; download-only слабый кандидат не скачивается; кэшированный слабый `listened_candidate` игнорируется;
  существующие тесты на уверенных/Bilibili/alias проходят.
- Документация: `hub/API.md` и `README.md` описывают `title_min_ratio`, порог уверенности, различие ошибок
  `needs_review` и кэп `bonus`; `config.example.yaml` — поле с комментарием.
- Гейты: `cd hub && uv run pyright` (0), `uv run ruff check`, `uv run ruff format --check`,
  `TEST_DATABASE_URL=postgresql+asyncpg://hub:hub@localhost:5433/hub_test_match uv run pytest -q -n 4`,
  `cd web && npm run typecheck && npm run build && npm run test`, `openspec validate
  fix-download-matching-threshold --strict`.
- Откат: изменения обратимы без миграции БД — вернуть прежние `hub/app/{config.py,instance_settings.py,
  matching/score.py,matching/select.py,jobs/downloads.py,listen.py}`, `config.example.yaml`, документацию и
  тесты; новое поле в старом `config.yaml` можно оставить (оно игнорируется/не требуется) либо удалить. Данные
  БД и библиотека при откате не затрагиваются; уже полученные `needs_review` можно перевести ручным retry.
