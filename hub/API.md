# Hub HTTP API

All JSON. Models are in `app/api/schemas.py` (pydantic): field names below match them exactly.
Auth: cookie `hm_session` (HttpOnly, set by login). Any endpoint except login/healthz returns `401` without it.
Errors: `{"detail": "<Russian message>"}` with 4xx/5xx.

## Auth
Accounts are local to the Hub (stage 4): `users.username` + an argon2id `password_hash`. The Hub issues its own
tokens: a 15-minute access JWT in the HttpOnly cookie `hm_session` and a rotating refresh token in `hm_refresh`
(path `/api/auth`); `hm_device` names the device (a session is a `family_id`). Sign-in never asks an external server.
`401` wrong credentials/expired token, `403` not an admin or `must_change_password` is set, `409` a taken
name/link conflict, `429` the attempt limiter of that name (with `Retry-After`). Every error is `{"detail": "<Russian>"}`.

| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/auth/login` | `LoginIn {username, password}` → `MeOut` (+ cookies). `username` may be the confirmed email of the account. `429` with `Retry-After` while the Postgres attempt limiter holds: 3 failures **of this name** per 30 s; other accounts' failures never throttle a name |
| POST | `/api/auth/refresh` | → `MeOut` (+ rotated cookies). Rotates the refresh token of this device; a replay of an already rotated token inside the 10 s idempotency window returns the same pair, outside it the whole session is revoked (`401`) |
| POST | `/api/auth/logout` | → `{ok}` — revokes this device's session and clears the cookies |
| GET | `/api/auth/sessions` | → `AuthSessionsOut {sessions: [AuthSessionOut {id, device, created_at, last_used_at, expires_at, current}]}` — live sessions only (a logged-out or revoked device is gone), `last_used_at` is the newest rotation of the session; never the tokens |
| DELETE | `/api/auth/sessions/{id}` | → `{ok}` — `id` is the session (`family_id`); every refresh token of it stops working. `404` unknown session |
| POST | `/api/auth/password` | `PasswordIn {current_password?, new_password}` → `MeOut`. The current password is required unless the account is OIDC-only. Revokes every other session; clears `must_change_password`. `401` wrong current password, `400` weak password |
| GET | `/api/auth/me` | → `MeOut` |
| POST | `/api/auth/bootstrap` | `BootstrapIn {token, username, password}` → `MeOut` (+ cookies) — the first administrator from the one-time `ADMIN_BOOTSTRAP_TOKEN`; sets `must_change_password`. `404` no token configured, `409` an admin exists/the token is spent, `401` wrong token, `400` weak password, `429` (`Retry-After`) after 3 wrong tokens in 30 s (the same Postgres limiter as sign-in) |
| GET | `/api/auth/options` | → `AuthOptionsOut` (no auth): `invites`, `email_signup` (SMTP configured), `google_client_id` (null — no Google), `oidc_providers: [OidcProviderOut {name, title}]` |
| POST | `/api/auth/register` | `RegisterIn {code, username, password}` → `MeOut` (+ cookies). A local account for an unused invite. `400` bad/used code or name/password, `409` name taken, `429` too many wrong codes |
| POST | `/api/auth/email/code` | `EmailCodeIn {email}` → `EmailCodeOut {resend_in}`. 6-digit code (valid `EMAIL_CODE_MINUTES`, 15); only the latest letter of an address counts. `400` not an address, `409` the address has an account, `429` less than a minute ago or 5 in an hour, `503` `EMAIL_DAILY_LIMIT` in 24 h, `502` the letter did not go out, `404` SMTP not configured |
| POST | `/api/auth/email/register` | `EmailRegisterIn {email, code, username, password}` → `MeOut` (+ cookies; `email` set). A local account, no invite. `400`/`409`/`429` as above |
| GET | `/api/auth/oidc/{provider}/start` | `?mode=login\|link&invite=<code>` → `302` to the provider (Authorization Code + PKCE, `state`/`nonce` in the encrypted HttpOnly `hm_oidc` cookie). `404` unknown/disabled provider, `502` discovery is unavailable, `401` `mode=link` without a session |
| GET | `/api/auth/oidc/{provider}/callback` | `?code&state` → `303` back to the PWA (+ cookies). Linked identity → session; a new identity needs a valid invite, otherwise `409`; `400` `state`/`nonce`/token error. Never links by email |
| POST | `/api/auth/oidc/link/{provider}` | `OidcLinkIn {code, state}` → `MeOut` — links `iss`+`sub` to the signed-in user (`409` linked to someone else) |
| DELETE | `/api/auth/oidc/link/{provider}` | → `MeOut` — unlinks; `409` when it is the only way into the account, `404` not linked |
| POST | `/api/auth/google` | `GoogleIn {id_token, code?, username?}` → `MeOut` (+ cookies) — the app's Credential Manager flow. `404` Google not configured, `401` token rejected, `409` not linked and no `code` |
| POST | `/api/auth/google/link` | `GoogleLinkIn {id_token}` → `MeOut` — links the Google identity (`409` linked to someone else) |
| DELETE | `/api/auth/google/link` | → `MeOut` — unlinks Google |

`MeOut`: `id`, `username`, `is_admin`, `public_hub_url`, `google_email`, `email`,
`must_change_password`, `oidc_links`. A set `must_change_password` makes every endpoint except login, refresh,
logout, `/api/auth/me` and `POST /api/auth/password` answer `403` (the OIDC start is not in that allowlist: a
signed-in account must change the password before it starts a new external sign-in or link).

The Hub is not an OIDC Provider: it serves no `/authorize`, `/token` or JWKS for third-party applications.
Google ID tokens are verified against Google's published keys (`app/google_auth.py`); generic providers are
described in `config.yaml` (`oidc.providers`: `issuer`, `client_id`, `client_secret`/`client_secret_enc`, `scopes`,
`title`, `enabled`).

## Admin (only `is_admin`, otherwise `403`)
| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/admin/users` | → `AdminUsersOut {users: [AdminUserOut], ai_cost_usd, ai_cost_30d_usd, library_tracks}` — the local Hub accounts: AI spending (all time, 30 days, requests), downloads, tracks added, uploads, `last_seen_at` from access/refresh, invite note. ♥ and playlist counts come from the Hub |
| GET | `/api/admin/users/{id}` | → `AdminUserDetailOut` (+ `ai_months`, `ai_recent`, `recent_downloads`) |
| GET | `/api/admin/invites` | → `[InviteOut]` (`code` as «ABCD-EFGH», `status` active/used/expired, `used_by`) |
| POST | `/api/admin/invites` | `InviteIn {note, days?}` → `InviteOut` (`days` 1–90, default `INVITE_DAYS`) |
| DELETE | `/api/admin/invites/{id}` | → `{ok}` |

AI spending: every paid call (chat turn, screenshot/link/text recognition) writes an `ai_usage` row with tokens and
`cost_usd` as the provider reported it.

## Instance settings admin (only `is_admin`, otherwise `403`)

Separate admin SPA at `/admin/` (same origin/port, no service worker, no Android bridge): `/admin` → `308` to
`/admin/`, `/admin/assets/*` serves static files (missing → `404`), `/admin/*` falls back to the admin `index.html`;
without a build `/admin*` returns `404` with a Russian `detail`. PWA, `/api/*`, `/app/*`, `/healthz` and
`/share-target` are unchanged.

All settings endpoints require the existing `hm_session` cookie + `is_admin` from the DB, answer JSON with
`Cache-Control: no-store`, and return `{"detail": "<русское сообщение>"}` on errors. `PUT`/`POST` require
`Content-Type: application/json` and reject a foreign `Origin` with `403`. Only an explicit allowlist of non-secret
`AppConfig` fields is exposed: no `oidc.*` and no `Settings`/`.env` fields (passwords, keys, paths, URLs,
`database_url`, `timezone`, etc.) ever appear in responses or history. Overrides live in Postgres and take priority
over `config.yaml` and model defaults; `config.yaml` and `.env` are never written.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/admin/settings` | → `AdminSettingsOut {revision, sections: [{id, title}], settings: [AdminSettingOut]}`. `sections` is the ordered list of settings sections (`sources` «Источники», `catalog` «Каталог», `matching` «Поиск и сопоставление», `downloads` «Загрузки», `library` «Библиотека», `mixes` «Миксы и рекомендации», `analytics` «Аналитика», `jobs` «Задачи»). Each item: `key`, `group`, `section`, `title`, `description`, `value` (effective), `default_value`, `config_value`, `source` (`default`/`config`/`override`), `applies` (`runtime`/`restart`), `updated_at`, `updated_by` |
| PUT | `/api/admin/settings` | `AdminSettingsUpdateIn {revision, changes: {key: value \| null}, comment?}` → `AdminSettingsOut`. `null` resets the override to `config.yaml`/model default. Atomic batch; unknown/forbidden key or invalid value → `422`; stale `revision` → `409` |
| GET | `/api/admin/settings/history?limit=50&before=` | → `[AdminSettingsHistoryOut]` newest first (`limit` 1…200): `revision`, `created_at`, `action` (`set`/`reset`/`rollback`), `changes [{key, old_value, new_value}]`, `actor {id, username}`, `comment`; history is append-only |
| POST | `/api/admin/settings/rollback` | `AdminSettingsRollbackIn {revision, to_revision, comment?}` → `AdminSettingsOut`. Restores the overrides snapshot of `to_revision` as a new revision (`action=rollback`); unknown `to_revision` → `404`, stale `revision` → `409`, invalid result → `422` |

`section` and `sections` are additive: existing fields (`group`, `key`, `value`, `source`, `applies`, `updated_at`,
`updated_by`, `revision`) are unchanged. The admin SPA at `/admin/` uses hash routes (`#/settings/<section>`,
`#/settings/history`, `#/users`, `#/users/<id>?tab=…`, `#/oidc`), shows one settings section at a time and filters
titles, descriptions, keys, groups and sections client-side; the settings screen and users/invites screens use the
existing `/api/admin/users*`, `/api/admin/invites*` and `/api/admin/insights/*` endpoints without new user APIs.

`applies = runtime` settings take effect immediately in `get_settings().cfg` after commit (background work reads
them on its next cycle). `applies = restart` settings (`jobs.workers`, `library.backup_hour`, provider/catalog
parameters such as `hitmoz.domains`, `ytdlp.*`, `soulseek.*`, `catalog.*`) are saved and returned with source
`override`, but actually apply only after restarting the Hub; the admin UI warns about this. Loaded overrides are
applied at startup after migrations and before services/workers start; the OIDC DB overlay is re-applied after every
settings commit/rollback so changing a normal setting never drops admin-managed OIDC providers.

## Admin OIDC providers (only `is_admin`, otherwise `403`)

Admin-managed OIDC providers live in separate Postgres tables (`oidc_providers`, `oidc_providers_state`,
`oidc_provider_history`) created by the Alembic migration `oidc providers and audit`. They require the existing
`hm_session` cookie + `is_admin` from the DB, answer JSON with `Cache-Control: no-store`, and `PUT`/`DELETE` require
`Content-Type: application/json` and reject a foreign `Origin` with `403`. `401` no session, `403` not an admin or
`must_change_password`, `415` non-JSON body, `404` deleting a provider with no override, `409` stale `revision`,
`422` validation error — all errors are `{"detail": "<русское сообщение>"}`.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/admin/oidc/providers` | → `OidcProvidersOut {revision, providers: [AdminOidcProviderOut]}` sorted by `name`. Each item: `name`, `title`, `issuer`, `client_id`, `scopes`, `enabled`, `discovery_url`, `has_secret`, `source` (`config` — only `config.yaml`, `override` — row in DB), `valid`, `error` (Russian reason for a damaged row), `updated_at`, `updated_by`. No secret material (neither plaintext nor ciphertext) is ever returned |
| PUT | `/api/admin/oidc/providers/{name}` | `AdminOidcProviderIn {revision, title?, issuer, client_id, scopes?, enabled?, discovery_url?, client_secret?, clear_secret?, comment?}` → `OidcProvidersOut` with the new revision. Creates an override (`create`) or updates it (`update`); `name` must match `^[a-z0-9][a-z0-9_-]{0,31}$`, `google` and reserved names are forbidden. Upsert is atomic with `SELECT … FOR UPDATE` on the singleton state row; stale `revision` → `409` with no changes |
| DELETE | `/api/admin/oidc/providers/{name}` | `AdminOidcProviderDeleteIn {revision, comment?}` → `OidcProvidersOut`. Removes the DB override; a same-name `config.yaml` provider becomes effective again, otherwise the provider disappears. Deleting a provider without an override → `404` |
| GET | `/api/admin/oidc/providers/history?limit=50&before=` | → `[AdminOidcProviderHistoryOut]` newest first (`limit` 1…200, `before` revision): `revision`, `created_at`, `action` (`create`/`update`/`delete`), `provider_name`, `changes` (only non-secret fields), `secret_action` (`set`/`cleared`/`kept`), `actor {id, username}`, `comment`. Append-only; no secrets or ciphertext in changes or snapshots |

**Write-only secret:** `client_secret` is accepted only on `PUT`; it is encrypted with Fernet (`HUB_SECRET_KEY`) and
stored only as `client_secret_enc`. It is never returned by `GET`, never written to history/snapshots/logs. Omitting
`client_secret`, passing `null` or an empty string keeps the previous effective secret (for a first override over a
`config.yaml` provider the effective secret is copied — ciphertext as-is, plaintext encrypted). `clear_secret: true`
explicitly clears the secret and is mutually exclusive with a non-empty `client_secret` (`422`). `has_secret` is
computed without decrypting; an undecryptable ciphertext (changed `HUB_SECRET_KEY`) keeps `has_secret: true`, skips
the provider at sign-in with a warning, and can be replaced through the form.

**Validation** is performed before saving without any network discovery call (`422`): `issuer` is a required absolute
`http(s)` URL ≤512 chars with no spaces (stored with trailing `/` trimmed); `discovery_url` is empty or a valid
absolute `http(s)` URL ≤512; `client_id` non-empty ≤512; `title` ≤128; `scopes` is a non-empty list of non-empty
whitespace-free strings (default `openid email profile`, `openid` required); `client_secret` ≤4096; `comment` ≤500.

**Priority and runtime:** effective providers = DB override > same-name `oidc.providers` from `config.yaml` >
built-in Google (`GOOGLE_CLIENT_ID`, name `google` reserved). A DB row fully replaces the same-name `config.yaml`
provider (including `enabled` and secret); `enabled = false` keeps it listed in admin but removes it from
`/api/auth/options` and OIDC sign-in. `config.yaml` and `.env` are never modified. After every successful commit the
effective `Settings.cfg` is refreshed and the in-memory discovery/JWKS caches are cleared, so `/api/auth/options` and
OIDC start/callback see the change without restarting the Hub; changed `issuer`/`discovery_url` never reuse stale
discovery endpoints. Empty tables preserve the current `config.yaml`/built-in behavior. A damaged DB row is skipped
for sign-in/options with a warning (no secret in the log) while other providers keep working; admin `GET` shows it
with `valid: false` and a Russian `error` so it can be fixed or deleted.

## Admin insights (INSIGHTS.md 7; only `is_admin`, otherwise `403`)

Read-only: no writes to the database, no network (taste geometry comes from the Hub's Postgres vector store), every
answer `Cache-Control: no-store`. Weights are the production taste code (`load_snapshot` + `calculate_profile`, model
`cfg.mixes.taste_model`); `model=v1` is the **local** v1 baseline (`calculate_baseline`, no catalog enrichment),
labelled in `model_note`. `from`/`to` — local dates (`Settings.timezone`), inclusive, default the last 30 days, at most
3 years; a reversed/too long period or a bad date → `422`. Unknown user/mix/wave/track → `404`. Times are UTC, naive.
Track keys (`lib:<uid>`, `dz:…`, `file:…`) go only in the query string (`key=`), URL-encoded. Test traffic (clients
`qa`, `import`, `*-debug`), imported ♥, `favorite:bootstrap/reconcile` and events after `now` are left out, as in the
profile.

| Method | Path | Response |
|---|---|---|
| GET | `/api/admin/insights/overview?from=&to=&include_excluded=` | `InsightsOverviewOut {period, users: [row], totals}` — a row per user: `counted_listens`, `heard_events`, `listened_ms`, `active_days`, `mixes_built`, `mix_launches`, `wave_launches`, `wave_restarts`, `likes`, `dislikes`, `new_tracks`, `new_artists`, `last_activity_at`, `app_version`, `last_seen_at`, `user {id, username, is_admin, excluded}`. Users of `config.yaml` `analytics.exclude_users` (default none) are left out unless `include_excluded=true`, and never in `totals` |
| GET | `/api/admin/users/{id}/listening?from=&to=` | `InsightsListeningOut` (below) |
| GET | `/api/admin/users/{id}/taste?model=` | `InsightsTasteOut`: `model`, `model_note`, `now`, `timezone`, `evidence`, `maturity`, `active_units`, `active_days`, `counts {total, positive (s>0), strong (s≥1), negative, liked, downloaded, album_liked, explicit_dislikes, disliked_artists}`, `facets` (`[{id, weight, artists[2], size, top_members[5]}]`; `null` when the embedder is off/down — `embedder` says `"off"`/`"down"`/`"timeout"`/`"v1"` or `{space_id, model}`), `seeds_today` (`select_profile_seeds`: no cold start, no network — what a mix really took is in the mix), `onboarding_reserve` (`round((1−m)·n)`), `onboarding_artists`, `seeds_note`, `top_artists` (50: `key, name, score` = `A_artist`, `listens, liked, disliked`), `limitations` |
| GET | `/api/admin/users/{id}/taste/tracks?model=&filter=&q=&sort=&limit=&offset=` | `{model, now, embedder, total, offset, rows}`; `filter` `all`/`positive`/`seed`/`negative`/`liked`/`disliked`/`downloaded`, `sort` `s`/`p`/`n`/`last_heard`/`plays`/`title` (descending; `title` ascending), `limit` ≤ 200. Row: `key, ref, uid, artist, title, owned, s, p` (`positive_raw`), `sat_p, n, liked, disliked, downloaded, album_liked, heard30, familiar, seed_eligible` (in the 30-day seed pool), `last_heard, last_positive, positive_age, plays` (finish / skip ≥ 30 s), `early_skips, facet_id` |
| GET | `/api/admin/users/{id}/taste/track?key=&model=` | `InsightsTasteTrackOut`: the row (any alias of the track as `key`) + `starts, finishes, late_skips`, `contributions` (newest first: `kind` finish/skip/start/like/dislike/dislike_legacy/download/album_like, `ts, event_id, side` P/N/0, `base` (M4 weight before decay), `age` (active units after the event's day), `w, value` (added to P, or to N as a positive amount: Σ P = `p`, Σ N = `n`), `context, client, position_s, duration_s, note` — why a row counts 0: «start — вес 0», «w < 0.01», «старше 3 лет», «импорт — не свой», «♥ снят — вклад 0», «загрузка — вес 0»…), `formula` with the numbers, `artist {key, name, score, positive_sum, negative_sum, tracks_part, likes_part, tracks, this_track, listens, liked, disliked, formula}`, `rest {recent_until, favorites_after, stash_after}` (3/7/60 days after `last_heard`), `facet_cos` (facet id → cosine of the track to the facet center, from the Hub vector store projection; `null` without v2 or pgvector), `mixes` (`mix_id, created_at, state, position, generator, generator_title, score` + outcome fields), `waves` (`session_id, first_handed_at, position, generator, score, value` + outcome fields) |
| GET | `/api/admin/users/{id}/taste/map?model=&basis=global\|user&mix=&wave=&limit=600` | `InsightsMapOut` — the taste map (INSIGHTS.md 8.2). `available` (`false` + `reason`: `model_v1`, `embedder_off`, `embedder_down`, `embedder_timeout`, `embedder_stale_space`, `pgvector_unavailable`; the lists are then empty), `space_id`, `basis` (`global` — the axes of the whole sound space, comparable between users; `user` — fitted on the user's positive tracks, falls back to `global` without any), `explained` (share of the variance of the two axes), `mix_id` / `wave_id` (the lists shown: default the newest active mix and the newest wave session that handed out tracks; a mix/session of the user that does not exist → `404`), `layout_note`, `facets [{id, weight, artists, x, y, fx, fy, color_index}]` (`x, y` the center on the PCA axes; `fx, fy` its anchor of the «Грани» layout; `color_index` the facet's rank by weight), `points [{key, artist, title, layers (profile/mix/wave), x, y, fx, fy, s, p, n, facet_id, facet_cos (in the order of facets), seed, liked, disliked, negative, familiar, generator, generator_title, mix_position, wave_position, outcome}]`, `missing [{key, artist, title, layers}]` (no sound vector: listed, not drawn), `truncated`. Layers: `profile` — songs with `s ≠ 0` or a ♥ / download / 👎, the first `limit` (1…2000) by \|s\| plus today's seeds and every explicit 👎 (`truncated` when more existed); `mix` — the active songs of the mix; `wave` — what the session handed out. `s, p, n` are `null` for a song outside the profile. «Грани» layout (`fx, fy`, x right, y up): the facets sit on the unit circle (heaviest at 12 o'clock, then clockwise), a point is the weighted mean of the anchors with weights `max(0, cos)²`, shrunk to the center by `min(1, max cos / 0.6)`; no positive cosine → `(0, 0)`. `facet_id` — the facet whose `members` hold the song, else the one with the largest cosine. `outcome` as in the mix/wave detail |
| GET | `/api/admin/taste/matrix?by=track\|artist&filter=&q=&sort=&limit=&offset=&model=&include_excluded=` | `{model, by, now, users [{id, username}], rows, total, offset}`. All profiles at one `now`. Track rows join only verified aliases (`ref` ↔ `lib:<uid>` that a profile unified), never by «artist\|title»; the key is `lib:<uid>`, else the ref. Row: `key, artist, title, owned, cells {"<user id>": {s, p, n, liked, disliked, heard}}, sum_pos, min, max, users_positive, users_negative`. `filter` `all`, `shared_liked` (s > 0 for ≥ 2), `conflict` (s ≥ 1 and s ≤ −1), `single` (one non-zero), `disliked`; `sort` `sum` (default), `spread`, `title`, `user:<id>`. `by=artist`: `A_artist` by `artist_key`, `heard` = the artist's listens, `p`/`n` null |
| GET | `/api/admin/users/{id}/mixes?limit=30` | `[InsightsMixRow]`: `id, created_at, closed_at, status, title, mode, mode_title, taste_model, size, downloaded, launches, started, heard, finished, early_skips, likes, dislikes, top_generators [{generator, title, songs}]` |
| GET | `/api/admin/mixes/{id}` | `InsightsMixOut`: the row + `description`, `funnel {generators [{generator, title, tracks, used, seconds, error, off}], candidates, rejected` (`null` for mixes before 2026-10-31), `kept, sound_scored, active, familiar, new, reserve, failed, launches, started, heard, finished, early_skips, liked, disliked}`, `seeds` (from `stats_json.seed_keys`, with names and `facet_id`), `seed_labels, facets, maturity, embedder, build_seconds`, `items` (active, reserve, failed: name fields + `position, state, familiar, generator, generator_title, gens, score, score_parts` (`null` for old mixes — never recounted), `sim, rank, profile, downloaded_for_mix, cleanup`, outcome fields, `heard_outside` — heard outside this mix while it was in effect), `launch_list`, `artists` |
| GET | `/api/admin/users/{id}/waves?from=&to=&origin=&seed_kind=&limit=&offset=` | `InsightsWavesOut {total, offset, rows, launches, restarts, by_origin, by_seed_kind}` (newest first; the summaries cover the filtered sessions, restarts are not launches). Row: `session_id, created_at, last_activity_at, origin, client, restart_of, restart, seed_kind, seed {title, artist, ref, song_uid, artist_ref, artist_uid}, mode, taste_model, next_calls, handed, tracks_started, started, heard, finished, early_skips, late_skips, likes, dislikes, listened_ms, downloads, cleared, reconstructed`. `origin=not_recorded` selects sessions without one |
| GET | `/api/admin/waves/{sid}` | `InsightsWaveOut`: the row + `gens` (generator → `{tracks, seconds, error?, off?, title}`), `seeds_used`, `items` (`wave_items` by `position`: name fields + `first_handed_at, last_handed_at, handed_count, generator, generator_title, gens, familiar, score, sim, value` + outcome fields), `events` (`ts, kind, track, position_s, client`) |

Name fields: `key, ref, uid, artist, title, owned` — local only (library, profile, the latest event metadata,
`catalog_cache`, mix and wave items), else «Неизвестный трек». Outcome fields: `outcome` — `not_played`, `started`,
`heard`, `finished`, `early_skip`, `liked`, `disliked` (the strongest, by that mix's/session's own launches),
`early_skip_at` (seconds), `listened_ms`.

Codes (labels are the PWA's):
- `source` (what a launch played): `mix`, `wave`, `smart` (the smart shuffle's recommendations), `playlist`, `album`, `artist`, `liked`, `search`, `queue`,
  `continuous`, `library`, `other`, `unknown` (no context); in listening blocks also `scrobble` (a client scrobble).
- `origin` (wave) — as `WaveStartIn.origin`; `not_recorded` — an old client sent none. `seed_kind`: `own`, `track`,
  `track_artist`, `artist`, `library_artist`, `file`, `unknown` (a session known only by its events).
- Launch `attribution`: `launch_id`, `wave_session`, `reconstructed` (wave events without a session row), `inferred`
  (old history: a new launch on another context or after 30 minutes on the same device/client). A launch belongs to a
  mix by `context` (`mix:<id>`), `playlist_id` (`playlist:<id>` = the mix's playlist, the mix in effect) or
  `inferred_playlist` (≥ 60 % of an old `playlist` launch's tracks are active songs of the mix in effect).

**`/listening`** — `period {from, to, timezone}`; `totals {counted_listens` (exactly `/api/plays/summary`: measured
`listened_ms` crossing 30 s / half a short track, plus client scrobbles), `heard_events` (finish or skip ≥ 30 s,
«по событиям»), `starts, finished, early_skips, late_skips` (player attempts started in the period), `listened_ms`
(checkpoint deltas in the period), `unique_tracks, unique_artists, new_tracks, new_artists` (first heard ever in the
period), `active_days, likes, unlikes, dislikes_track, dislikes_artist, downloads}`. A track is «heard» by the counted
rule; an attempt without checkpoints (old history) — by its events. `by_day [{date, heard, listened_ms, by_source}]`,
`by_source [{source, launches, starts, heard, finished, early_skips, listened_ms}]`, `heatmap` (7 local weekdays,
Monday first, × 24 local hours, counted listens), `clients [{client, devices, starts, heard, last_at}]`, `top_tracks`
(20: name fields + `heard, listened_ms`), `top_artists` (20: `artist, heard, tracks`), `discoveries` (50 newest: name
fields + `first_heard_at, source`), `recommendations {mix {built, launched_mixes, launches, started, heard, finished,
early_skips, likes, dislikes, familiar {started, heard}, new {started, heard}, by_generator [{generator, title,
offered, started, heard, finished, early_skips, liked}], adopted}, wave {launches, restarts, by_origin, by_seed_kind,
started, heard, finished, early_skips, likes, dislikes, by_generator, adopted}}` — `offered`: a mix generator's songs
among the active ones of mixes built in the period, a wave generator's handed-out tracks (`wave_items`); `adopted`:
tracks first heard from a mix/the wave in the period that later got an own ♥ or ≥ 2 listens in self-chosen contexts
(`album, playlist, search, artist, liked, library`); `quality {events_without_context, events_without_playback,
scrobbles, legacy_finishes, inferred_launches, inferred_playlist_mixes, reconstructed_waves, first_event_at}`.

## Search and catalog
History belongs to the authenticated Hub account and is shared by browser sessions and the app's embedded PWA.
It keeps the latest 30 distinct queries (case-insensitive Unicode comparison), newest first; repeating a query
moves it to the top and updates its spelling. The PWA records debounced queries independently of cached search
results and the selected search tab. It shows 8 initially; «Показать ещё» below the list expands the rest.
History reads bypass client caches (`Cache-Control: no-store`). Saving and clearing commit before emitting
`search_history` to that user's sessions; clients refetch on that event, reconnect and resume.
The old unscoped `hm.recentSearches` localStorage key is not imported into an account: its owner is unknown.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/search/history` | → `SearchHistoryOut {queries: [string]}` (at most 30) |
| POST | `/api/search/history` | `SearchHistoryIn {query}` → `{ok}`; trimmed, 2–512 characters, otherwise `422` |
| DELETE | `/api/search/history` | → `{ok}`; clears only the current account's recent queries on every device |

| Method | Path | Response |
|---|---|---|
| GET | `/api/search?q=` | `SearchOut`: library tracks + Deezer (fallback hitmoz) artists/albums (12 each) and the first 25 tracks with ownership; `tracks_next` — offset of the next page of tracks, `null` if there is none (the hitmoz fallback has no pages) |
| GET | `/api/search/tracks?q=&offset=&limit=25` | `SearchTracksOut` `{tracks, next_offset}` — further tracks of the same search from `offset` (`tracks_next`, then `next_offset`; `null` — the end). Offsets count Deezer's results, so a page may hold fewer tracks than `limit` (repeats are dropped) and may repeat a track of an earlier page: the client drops those by `ref`. `502` if Deezer fails |
| GET | `/api/search/spotify-link?url=` | `SpotifyLinkOut {kind: "track"\|"album"\|"playlist", title, artists, cover_url?, release_date?, explicit?, tracks: [{artist, title, album?, duration_s, explicit, spotify_uri}], track_count, truncated, source: "spotify"} — public Spotify link/URI/short-link (`open.spotify.com` with `/intl-xx/`/`/embed/` and query, `spotify:{track,album,playlist}:<id>`, `spotify.link`/`spotify.app.link`). Only the public embed page is read (`__NEXT_DATA__` → entity) via the egress guard (strict allowlist, manual redirects, private-IP block, timeout, 4 MiB limit); the embed and short-link responses are streamed (`stream=True`), redirect hops are closed without buffering, and the final body is read through `read_limited` (aborted at the limit). No Spotify API/OAuth/Premium, no audio/preview fields (`audioPreview` is never returned). Auth required; uses the `search` rate limit; success responses are cached in-process ~10 min (errors are not); `Cache-Control: no-store` also on errors/`429`. `truncated`: explicit `trackCount`/`totalTracks` > returned tracks, or for `playlist` without a counter the conservative embed-page heuristic `len(trackList) >= 50` (real embed entities have no track count; then `track_count == len(tracks)`). Errors with Russian `detail`: `400` invalid/unsupported link or unsafe redirect, `404` not found, `413` response too large, `429` rate limit (`Retry-After`), `451` unavailable in the region, `502` upstream HTTP/network/DNS/broken page |
| GET | `/api/search/providers?q=&provider=&group=` | `ProviderSearchOut`: raw downloadable files from hitmoz / hitmos_fm / ytdlp, download-only `bilibili` (when enabled and listed in `sources`/`download_fallback`; unofficial Bilibili user re-uploads — ToS/legal risk; `provider_id=BV…`, duration/noise filtered, `page_url=https://www.bilibili.com/video/BV…`) and re-uploads by small channels: `yt_reupload` (plain YouTube without official copies) and `soundcloud` (for a Russian track both are regular sources of downloads and listening, ahead of YouTube Music). `provider` — one source; `group=sources` — only the regular ones (including bilibili), `group=reuploads` — only re-uploads (slower: SoundCloud takes seconds, so the PWA asks for the two groups separately); no `group` — all but Soulseek (`provider=soulseek` only by name: seconds per search). A re-upload has `extra.reupload=true`, `extra.channel`, `extra.original_title` (its own title; `artist`/`title` are parsed from it, either order of "Artist - Title"), `extra.uncensored` — the uploader's word: `true` for "(без цензуры)"/"(правильная версия)", `false` for "(без мата)"/clean, absent otherwise; Bilibili also carries `extra.uploader`, `extra.view_count`/`play_count`, `extra.bvid`, `extra.source="bilibili"`. The Hub remembers every file it returns (30 days): it can be listened to (`/api/listen*`) and downloaded (`track_refs`) by its ref `file:<provider>:<provider_id>` (e.g. `file:bilibili:BV1sKpg6bEyJ`), `candidate_token` is signed as for any other provider |
| GET | `/api/catalog/artist/{ref}` | `ArtistPageOut` — `ref` like `dz:4505880` or `hm:123`; albums/singles/compilations sorted newest first |
| GET | `/api/catalog/album/{ref}` | `AlbumOut` with `tracks: TrackOut[]` (`owned`, `uid`, `downloading`, `star_pending`) |

`AlbumOut.owned_status`: `full` / `partial` / `none` (badge «в библиотеке» / «частично» / «нет»).
`TrackOut.explicit` → badge `E`. `TrackOut.cover_small_url` — the cover for lists (Deezer `cover_medium`, 250 px, ~10× fewer bytes than `cover_url`, the 1000 px `cover_xl`); null when the source has only one size, then `cover_url` is used. Same for `CatalogAlbum` (`cover_small_url`) and `CatalogArtist` (`picture_small_url`), the PWA shows `cover_url` only on the screen of the track or album itself. `TrackOut.downloading` — a download of the track is under way (not counting ones
queued only for ♥, `DownloadItemOut.star`); `star_pending` — the current user ♥ the track and a download that stars it
is under way: show the ♥ filled.

## Downloads
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/downloads` | `DownloadIn` → `DownloadBatchOut`. One of: `items[]` (artist/title or a picked `candidate`), `track_refs[]`, `album_ref`, `artist_ref` (+`record_types`). Optional `playlist_id` or `new_playlist_name`: tracks are added to that Hub playlist once imported. `star=true` (♥ on a track that isn't downloaded): the songs are ♥ in the Hub once imported (event `library` `{kind:"starred"}`); an owned track is starred at once; a ♥ request ignores `playlist_id`/`new_playlist_name` (the song is in «Понравившиеся» anyway). A file ref (`file:<provider>:<provider_id>`, a file the provider search showed) downloads that very file, as if picked in `items[].candidate`; `404` if the Hub doesn't know it. A picked file (or a file ref) of a song the library has from another file (an uncensored re-upload of a censored copy) is not «already owned»: it is downloaded next to the old version (`… [v2]`), with `star` the ♥ moves from the old version to it (event `library` `{kind:"unstarred"}`), and from then on the catalog track (`uid`, listening) is the newest version. A track ref this user is downloading already (an active item with the same `track_ref`) gets no second download unless `force`: ♥ makes that download star the song, a plain request makes a download queued only for ♥ a visible one (`star` → false; event `download`); such refs count in `queued`. Refs are expanded by a background job: then `expanding=true` and `queued` counts only `items[]`. `items[] + track_refs[]` are capped by `security.max_download_items` (default 100): a larger batch gets `422` with a Russian `detail` naming the actual limit (never Pydantic's English list-length error). A Spotify link with more tracks is sent by the PWA as sequential batches of ≤100 items; for «Скачать и создать плейлист» only the first batch carries `new_playlist_name`, the rest reuse the `playlist_id` returned in the first `DownloadBatchOut`, so every track lands in one Hub playlist |
| GET | `/api/downloads?status=&limit=100` | `DownloadItemOut[]` (newest first; `status` may be a comma list; `uid` once imported, `playlist_id` = the batch's target playlist, `track_ref` = the catalog track it came from, or the file ref of a picked file, `star` = queued only for ♥, by an import (`import_id`) or for a «Микс дня» and not asked for explicitly: the Hub's own business — clients don't show it as a download, don't notify about it, the app doesn't download it to the phone; it turns false if the track is then downloaded explicitly (an import's download then also goes first in the queue), the song is still starred, and when a download queued only for ♥ fails (`failed`/`needs_review`): from then on it is the user's download (listed, notified) that still stars the song once a file is picked; `liked` = queued with ♥, the song is starred once imported) |
| GET | `/api/downloads/{id}` | `DownloadItemOut` with `candidates` |
| POST | `/api/downloads/items/{id}/retry` | `RetryIn` (`candidate_index` from `candidates`, or a page `url`) → `DownloadItemOut` |

| POST | `/api/downloads/items/{id}/cancel` | → `DownloadItemOut` |
| DELETE | `/api/downloads/items/{id}` | removes one of the current user's unsuccessful terminal downloads (`failed`/`needs_review`/`cancelled`) → `{ok: true}`. The item row is locked with `SELECT … FOR UPDATE` before the owner/status checks, serialized with `retry`/`cancel`; a concurrent retry that already made the item active yields `409`, and a delete that won yields `404` on the later retry. Only the download queue record is removed: its `download_item` jobs and pending playlist additions are deleted by the ids actually deleted, while the library track, batch, import and mix stay (the import/mix link becomes `NULL`, their statuses are kept). Active downloads and `done` → `409` with a Russian `detail`; someone else's or a missing item → `404` «Загрузка не найдена». `DownloadItemOut`, statuses and SSE are unchanged |
| POST | `/api/downloads/clear` | optional JSON body `{"scope": "finished" \| "failed"}` (default `finished`, backwards compatible with no body, empty body or `{}`) → `{removed}`. `finished` removes `done`/`cancelled` items from the list (items still needed as playlist order anchors are kept until earlier pending additions are resolved). `failed` locks matching `failed`/`needs_review` rows with `SELECT … FOR UPDATE` and removes only those actually deleted, with their jobs/pending playlist additions; items that became active concurrently and foreign `done`/`cancelled`/active items are not touched |

With Soulseek on (README, «Soulseek»: off unless `SLSKD_API_KEY`, `SLSKD_SLSK_USERNAME`, `SLSKD_SLSK_PASSWORD` are set),
a download with a catalog record tries `provider=soulseek` first: only files of `soulseek.format` (FLAC by default),
checked against the remote file name and folders; nothing found, Soulseek offline or the transfer timing out —
the regular source order follows at once. Listening never uses it. Its candidates carry `extra.peer`,
`extra.filename`, `extra.format`, `extra.bit_depth`, `extra.sample_rate_hz`.

For a single catalog-track heart, a client that sees `catalog_favorite_download_v1` in `/healthz` can send
`star=true`, one `track_refs` entry, `favorite_event_id`, `favorite_ts`, `favorite_client`, and
`favorite_context`. The event id is shared with the listening event; retrying it returns the original batch
without queuing a second download. A later unlike or causal rollback cancels the quiet heart download, while an
independently requested download remains queued. These fields are optional for existing clients.

Playlist additions keep the request order, including songs already in the library. Active downloads wait for earlier
ones, but `needs_review` does not block later ready songs. The pending row and subsequent applied-song anchors are
kept so a reviewed song can be inserted back into its requested place after retry, including across restarts.
Pending additions are also processed at startup and every 30 seconds to recover old blocked batches and retry
failed downloads without requiring another download or scan. Separate batches follow submission order.

Statuses: `queued, searching, downloading, tagging, importing, done, failed, needs_review, cancelled`.
`needs_review`: show `candidates` so the user can pick one (retry with `candidate_index`) or paste a URL
(hitmoz / hitmos.fm song page, YouTube or SoundCloud track).

Automatic candidate selection for downloads and listening requires a confident match: `score >= matching.confirm_threshold`
AND `title_sim >= matching.title_min_ratio` (new config/admin setting, default `0.5`, range `0..1`), in addition to
`artist >= matching.artist_min_ratio`, duration within `matching.duration_tolerance_s` and `reject_words`. Weak candidates
stay in `candidates` for manual selection but are never fetched automatically and do not become `chosen`/`provider`.
With a catalog record, if no confident candidate was found, the item ends as `needs_review` with the distinct Russian
error «Нет подходящего файла: ни один кандидат не прошёл порог совпадения» (and no `chosen`/`provider`); if confident
candidates existed but all failed fetch/postcheck, it is `needs_review` with «Файл не скачался или не прошёл проверку:
…» while `chosen`/`provider` reflect the last attempt. A manual retry with `candidate_index` or `url` is not checked
against the threshold (and reports «Не удалось скачать выбранный файл: …» on failure). For an explicit user choice
(`url`, `candidate_index`, picked `candidate`/`candidates` → `chosen` is set) a post-download duration mismatch is
NOT a rejection: the file is imported and `warnings` gets «Длительность … не совпадает с ожидаемой … (допуск ±3 с) —
файл сохранён по вашему выбору»; silence warnings are added as usual. Automatic selection (no explicit choice)
still rejects a duration mismatch with `needs_review` and the duration error; a broken/empty file is rejected in
both cases, and `matching.duration_tolerance_s` for ranking is unchanged. A mismatching album caps the
duration/album `bonus` at `0.5` even for an exact duration match.

An explicit Russian catalog track takes only a copy known to be uncensored first: a file uploaded before 2026-03-01
that isn't a clean version (not an official YouTube Music copy: labels replace their audio in place), then a
re-upload titled "(без цензуры)" or uploaded before that date (`sources.reuploads`, its last few go to `candidates`).
A possibly censored copy is the last resort and gets the warning «Возможна цензура: копий без цензуры не нашлось».
A picked re-upload (`items[].candidate` with `extra.reupload`) is looked up in Deezer for its tags.

## Listening before download
| Method | Path | Response |
|---|---|---|
| GET | `/api/listen?ref=` | `ListenOut` — `ref` of a catalog track (`dz:…`, `hm:…`), of a library track (`lib:<uid>`, the only form: its own file, `kind` `library`, `uid` set; a legacy integer ref answers `404`, as does a uid the library lacks) or of a file the provider search showed (`file:<provider>:<provider_id>`: that file itself, no pick; `404` «повторите поиск» if unknown, `502` if it doesn't open). The remembered pick, or a new one: the way a download picks (Cyrillic original, source order, ranking) with a shorter search (4 results) and no track pages; all streaming sources are searched at once, the first in source order that has the track wins (their relative order is unchanged). If streaming fails/returns nothing, enabled download-only providers (`streams=false`: Soulseek, Bilibili, SoundCloud when configured) are tried with bounded budgets; a download-only candidate is accepted ONLY after its bounded download to the local cache succeeds, then `kind="full"` with that provider (preview is not requested). On error/timeout/unavailable it moves to the next provider, rechecks the library, and only then returns Deezer preview when `preview_url` exists; otherwise `404`/`502` with a Russian message. Download-only search is bounded (~8 s), foreground download budget ~20 s, background/prefetch ~8 s; a background download keeps running under the shared cache so a foreground tap can join it with raised priority. `full=1`/`full_only` never returns preview (`503`). `404` if nothing at all. Ready picks answer at once |
| POST | `/api/listen/prefetch` | `{refs: [...]}` → `{queued}` — the catalog tracks (and files) on the user's screen, top first (≤ 100); replaces the user's previous list (tracks that scrolled away are dropped). The Hub picks their files in the background (3 at a time, each opened once) and remembers them; this work yields to taps and downloads (hitmoz requests, yt-dlp slots). `queued` — how many were not ready yet |
| GET | `/api/listen/stream?ref=&q=` | audio, `Range` → `206` (unsatisfiable → `416`); the library file, or the server copy of the picked file: the Hub downloads the whole file from the source (googlevideo links are bound to the Hub's IP) to `DATA_DIR/cache/listen`, resuming a connection the source drops, and serves the request from the copy as it grows (a range more than 2 MB past what it has comes straight from the source); for a source without plain HTTP audio (SoundCloud HLS, Bilibili, Soulseek) — a local copy the Hub downloads first through the download-only fallback (the prefetch downloads it in the background; foreground budget is bounded and a foreground tap joins a background download at raised priority); copies are kept ~3 h, ≤ 500 MB. A preview is proxied. A request from the start (no `Range` or `bytes=0-`) counts as a listen (an economy import downloads the track) unless it carries `X-Weaver-Prefetch: 1` — the app loading the start of the next tracks of its queue ahead; the server copy of such a track downloads only while no copy of a played track does. **`q=mobile`** — the light variant for a metered network (`app/light.py`; without `q`, or with any other value, the stream is as above, so older apps are unaffected): a file above 192 kbps (mp3 320, flac, heavy aac) is answered with its Ogg Opus 160 kbps VBR copy (`audio/ogg`, ~half the bytes; `Content-Length` and `Range` as for any file, the copy is bit-exact so a re-made one has the same bytes), a file at or below 192 kbps (opus ~141, YouTube m4a ~128) as it is. Works for every ref: a catalog track (the copy is made from its server copy), a library song (`lib:<uid>`, also an owned catalog track) or a file ref. The copies are made ahead (a mix's songs when it syncs, a wave's tracks when handed out) and kept on disk (`DATA_DIR/cache/listen-light`, ≤ 2.5 GB, least recently used out, ≤ 3 ffmpeg at a time, background ones at low priority and yielding to users' requests). A request that finds no copy ready waits ~1.5 s (a track loaded ahead, `X-Weaver-Prefetch: 1`, up to 25 s), then serves the original while the copy is finished in the background. Header **`X-Weaver-Variant`** (only with `q=mobile`): `light` — the Opus copy; `original` — the file as it is because it is light already (always the same for that file); `original-pending` — the copy is not ready (or ffmpeg failed): the original, which a client must not keep in the cache of the light variant. For 10 min after such an answer the same source keeps getting the original (one cache entry never holds bytes of both variants) |

`ListenOut.kind`: `full` (the file a download takes: `provider`, `bitrate_kbps`, `page_url`), `preview` (no source has it —
Deezer's 30 s preview, show «превью 30 сек»), `library` (already owned: the own file; `uid` is its Hub track uid and
`uid` is the Hub track uid).
The PWA asks for the light variant itself: `lib/listen.ts` adds `q=mobile` when `navigator.connection` reports
`saveData` or `effectiveType` `2g`/`3g`, and sends no `q` on a fast or unknown network. `X-Weaver-Variant` in the
answer says which variant it got.
`GET /api/listen/stream?ref=…&full=1` requires a full recording: a remembered/cached preview is re-resolved,
the regular streaming sources are followed by `sources.download_fallback` and only then download-only fallback
(Bilibili when opt-in and listed, extra Soulseek; local copy), and a preview-only result returns `503` with a Russian explanation instead of preview audio (also when
`preview_url` is absent, a failed download-only attempt keeps the previous `404`/`502` reason distinction).
Without `full`, browser preview behavior is preserved.
Successful stream responses include `X-Weaver-Listen-Kind: full|library|preview`, independently of `q`.
Owned-file lookup precedes optional album/name enrichment. Playback bounds optional album lookup to 1.5 s,
original-name lookup to 3 s, each regular search to 6 s, fallback search to 8 s, and file probing to 25 s
(a YouTube file: ~8 s extraction, then its URL answers only after the ad before the video could be skipped —
the Hub waits up to 40 s for that, a longer ad counts as a file that does not open);
these are stage limits, not a guaranteed total startup time. Download matching itself keeps its normal budget.
Source order (`config.yaml`, `sources`): a Russian track (Cyrillic, a CIS release, or `lang=ru`) — hitmoz → hitmos_fm →
SoundCloud → YouTube re-uploads → YouTube Music → download-only fallback (`bilibili` opt-in: `bilibili.enabled: true`
and listed in `sources`/`download_fallback`, plus extra enabled Soulseek when healthy; official copies are often
edited since the 2026 law); other tracks — YouTube Music → hitmoz → download-only fallback. Streaming providers
(`streams != False`) are always queried first in source order; download-only providers are queried sequentially
only after streaming finds no usable candidate, so they cannot win over streaming in any `sources` permutation;
disabling Bilibili/Soulseek restores the old order and timing. Files a source uploaded on or after its cutoff (`sources.uploaded_before`: SoundCloud — 2026-05-01)
are not taken by listening and downloads; the provider search (Files tab) still shows them.
Picks are remembered per `ref` for 30 days (a preview for a day) and survive restarts; only the upstream link is renewed.
A pick from a source that a changed order now puts behind one not asked at the time is picked again.
A preview picked while a source failed (network, site down) is not remembered and is looked at again after a minute;
with no preview either, `502` instead of `404`.
After the first listen the Hub checks the file on its track page (hitmoz: Explicit/Clean, version); a download of that `ref`
(`track_refs`, `album_ref`…) tries the listened file first if the check passed and it passes the confident-match thresholds.
Listening itself filters provider candidates (including download-only ones) through the same `confirm_threshold` and
`title_min_ratio` gates; only weak candidates count as no candidates and fall back to preview/`404`, and a remembered pick or
`listened_candidate` that no longer meets the thresholds is ignored/re-resolved. A file that fails the track-page check (e.g.
the clean copy of an explicit track) is replaced, for the next listen, by a download-grade pick. Importing the track drops the
pick (not a file's: it stays that file).

## Listening data (mixes, «Моя волна»: MIXES.md 3)
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/plays/events` | `{events: PlayEventIn[], expected_user_id?: number}` (≤ 500); mismatch with the authenticated user → `409` → `PlayEventsOut` `{accepted, duplicates, rejected: [{index, event_id, detail}]}`. Always `200` for a well-formed body: a malformed event is rejected alone; clients retain rejected events with diagnostics; an `event_id` the user sent before counts as `duplicates` (send a batch again freely). A `start` with a catalog `ref` is a listen of it (an economy import downloads the track: the app may play it from its precache, which never asked the stream as a listen) |
| POST | `/api/plays/scrobble` | A scrobble of a Hub client: `{event_id, track_uid?, ref?, ts, duration_s?, position_s?, client, context?, track_metadata?}` → `ScrobbleOut {ok, duplicate, counted}`. Stored as `finish` with `scrobble=true`/`origin=client` and the Hub `track_uid`; a repeated `event_id` is `duplicate=true` (no second row). Near a measured app event of the same listen (`DEDUP_WINDOW + duration`) the scrobble is stored with `superseded_scrobble=true` and `counted=false`: the measured event wins. An un-superseded scrobble counts in `/api/plays/summary` |
| GET | `/api/plays/summary?start=YYYY-MM-DD&end=YYYY-MM-DD&timezone=Europe/Moscow` | Inclusive calendar dates in an IANA timezone → measured attempts, cumulative milliseconds, counted listens, scrobble and legacy evidence, track snapshots and coverage. Checkpoint deltas belong to the day they were recorded; `first_observed_at` is only the earliest stored evidence. Invalid period/timezone → `422` |
| GET | `/api/dislikes` | `DislikeOut[]` `{id, ref, artist_ref, artist, title, source, created_at}`, newest first; `source`: `app`, `pwa`, `yandex_import` |
| POST | `/api/dislikes` | `DislikeIn` `{ref?, artist_ref?, artist?, title?, context?, client?}` → `DislikeOut`. A track (`ref`) **or** an artist (`artist_ref`), else `422`; the same target again is the same row (missing ids filled in). A track also gets a `dislike` event |
| DELETE | `/api/dislikes?ref=&uid=&artist_ref=` | → `{removed}`; nothing named → `400`. A track also gets an `undislike` event |
| DELETE | `/api/dislikes/{id}` | → `{removed: 1}`; another user's or unknown → `404` |

`PlayEventIn` — the contract of every player (the app, T3; the PWA's own player):

| Field | |
|---|---|
| `event_id` | string ≤ 64, unique per user (a UUID): the key that makes resending harmless |
| `ts` | when it happened, ISO 8601 with a zone (`2026-10-22T12:00:00Z`; epoch seconds/ms are accepted too). More than 1 h in the future or older than three calendar years → the time it came in. Admitted future events do not affect state/profile before their timestamp |
| `kind` | `start` (sound began), `progress`, `interrupted`, `error`, `skip`, `finish`, `like`, `unlike`, `dislike`, `undislike` |
| `ref` / `uid` | the track: catalog ref (`dz:…`, `hm:…`, `file:…`) and/or `lib:<uid>`/a bare Hub track uid — at least one, else rejected. The Hub fills in the other where it knows it (the library file's Deezer id, the download or import that brought it) |
| `playback_id`, `device_id`, `listened_ms` | Optional pair of IDs identifies one attempt on one installation; cumulative measured milliseconds are never summed across checkpoints. `progress`/`interrupted`/`error` require all three. `listening_checkpoints_v1` advertises support |
| `track_metadata` | Optional snapshot of title, album, artist credit and explicit artists with IDs, duration, ISRC, year and genre. Hub fills missing values from library or catalog cache and records field-level provenance. `artists[].ref` preserves a catalog artist ref independently of a possibly composite credit. Unknown fields remain unknown |
| `position_s`, `duration_s` | seconds (0…86400): where the player was and the track's length (for `skip`/`finish`) |
| `context` | ≤ 128: `mix:<id>`, `wave:<session>`, `smart:<session>` (a recommendation of the smart shuffle), `album`, `playlist`, `search`, `liked`, `artist`, `queue`, `other` |
| `client` | 1…32 chars: `app/<versionName>`, `pwa` |
| `target_type` | `track` (default), `album`, `artist`; start/skip/finish require track; dislikes support track/artist |
| `ref` | catalog ref of the target; the target type comes from `target_type`. At least `ref` or `uid` is required |
| `target_data` | optional metadata snapshot (JSON object ≤8192 characters, e.g. name, artist, title); missing metadata does not discard a decision |
| `launch_id`, `launch_origin` | optional, analytics only (INSIGHTS.md 6.5; the taste profile, mixes and waves never read them): `launch_id` 1…64 — the same on every event of one launched list (a new one for every new list or queue; `wave:<session_id>` for a wave), `launch_origin` ≤ 32, `^[a-z][a-z0-9_]*$` — where it was launched (below); an unknown code is stored as sent, a malformed one rejects the event. Clients send them when `/healthz` has `launch_events_v1` |
| `reverts_event_id` | optional id ≤64 of the exact failed like/unlike decision. A compensation removes that decision, including when delivered first; with `favorite_compensation_chains_v1` it may also retract another compensation, restoring the original decision/date. Only same-user canonical typed targets match. Parallel active retractions all need retraction; unknown targets/cycles are inert. Chains cannot override a newer independent decision |

`launch_origin` codes: `mix_page` («Слушать всё» on a mix's page), `mix_page_track` (a tap on a mix's track),
`mix_card` (▶ of the «Микс дня» card), `mix_card` is the «Микс дня» card; `playlist` is a Hub playlist, `album`,
`artist`, `playlist`, `liked`, `search`, `queue`, `library` (a tap or «Слушать всё» on that screen), `wave` (a wave's
queue). The PWA sends them since 2026-10-31 (its own player and the `playQueue` items of the app bridge).

Favorite state folds the complete journal in `(ts, received_at, id)` order across verified aliases. Repeated likes
keep the start of their continuous series; unlike is neutral. Events duplicated by older players do not add another
contribution. State is permanent; the current v1 profile still uses its calendar scoring window. Artist actions
through all `/api/dislikes` routes, including deletion by id, are journaled too.

`finish` — the track played to its end by itself, or the user left it after ≥ 90 % of its length; `skip` — left
earlier (next, another track, the player closed); a skip «before 30 s» is `skip` with `position_s < 30`. Pause and
seeking are no events. `dislike`/`undislike` events also set/clear the track's row of `/api/dislikes` (`source` `app`
for `app/…` clients). Clients send their own scrobbles to `POST /api/plays/scrobble`; the Hub imports nothing from
Hub. A scrobble within 5 min + the track's length of the same track as a measured app/PWA attempt is the same
listen: the scrobble is marked superseded, whichever came first, and the raw row remains stored. Only a measured
attempt that crosses the listen threshold supersedes a scrobble; a shorter start/skip/checkpoint does not.

The summary counts an attempt when measured listening reaches 30 seconds, or half the track for tracks shorter
than one minute. A non-superseded client scrobble is separately labelled threshold evidence and contributes one
count, never measured milliseconds. Old clients and old scrobbles do not supply precise milliseconds; legacy finish
is reported separately. Stored events are not deleted after three years: the three-year rule above is an intake
clock-sanity check, not a retention period. Checkpoints are cumulative, so aggregate the maximum per `(user, device,
playback_id)`, never their sum. On a crash the last unsaved interval can be missing.

### Planned compatible extension: typed favorite events (not implemented)

The current `PlayEventIn`, `/api/star`, `/api/starred` and `/healthz` contracts above/below remain in force.
The taste v2 target contract (MIXES.md, taste v2) plans additive fields: `target_type` (`track` by default,
`album`, `artist`), `uid`, bounded `target_data` metadata and `reverts_event_id` for a causal
compensation. `ref` is interpreted by target type; `start`/`skip`/`finish` remain track-only. Existing track
payloads, per-user `event_id` deduplication, batch limits and `accepted`/`duplicates`/`rejected` semantics stay valid;
the same event schema will apply to `WaveNextIn.played`.

The planned `/api/star` extension will carry the decision id, timestamp, client and context; `/api/starred` will
add artist ids. A future `/healthz` capability will advertise support for the new schema. Until that capability
is present, new clients must retain unsupported non-track events for later delivery while continuing to send
compatible track batches. No capability name or new field is available to clients yet; the implementation stage
must publish the exact schema together with server support. This extension does not itself enable v2 scoring.

## «Микс дня» and the taste (MIXES.md 6)
| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/mixes/today` | `MixTodayOut` `{mix: MixOut \| null, building, settings: MixSettingsOut, onboarding}`. `mix` — the user's current mix (lives until the next one); `null` — none yet. `building` — a build is queued or running. `onboarding` — no history, no picked artists and no mix: show «Что вы слушаете?» |
| GET | `/api/mixes/{id}` | `MixOut`; another user's (not admin) or unknown → `404` |
| GET | `/api/mixes/settings` | `MixSettingsOut` `{mode, mix_hour, timezone, next_build_at, playlist_uid, artists}` |
| PUT | `/api/mixes/settings` | `MixSettingsIn` `{mode?: normal\|favorites\|discover, mix_hour?: 0…23}` → `MixSettingsOut` (else `422`). A new mode makes the next mix, a new hour — from the next day |
| POST | `/api/mixes/rebuild` | `{user_id?}` → `{queued}` — build the mix again now (admin only, else `403`; `user_id` — another user's). `queued: false` — a build is under way already. The new mix replaces the current one when ready |
| GET | `/api/taste/onboarding?q=` | `TasteOnboardingOut` `{needed, selected: [{ref, name}], suggestions: CatalogArtist[]}` — artists to pick: the library's most present ones and Deezer's chart, or found by `q` |
| POST | `/api/taste/artists` | `{artist_refs: ["dz:…"]}` (1…20) → `MixSettingsOut`; not a Deezer artist → `400`, unknown → `404`. The user's first pick queues the first build at once |

`MixOut`: `{id, title, description, mode, mode_title, created_at, playlist_uid, ready, total, tracks, generators}`.
`tracks` — the 50 songs in order, `MixTrackOut` = `TrackOut` (`ref` `dz:…`; a song only the library has: `source`
`lib`, `ref` `lib:<uid>`; `owned`/`uid` — in the library already, play it as `lib:<uid>`; `downloading`) +
`{position, generator, generator_title, generators, familiar, score, sim}`: `generator` — the strongest source of the
song (`favorites` «Любимое», `stash` «Тайник», `ytm_radio`, `lastfm_similar`, `deezer_radio`, `yandex_similar`,
`similar_artists`, `new_releases`, `yandex_wave`), `familiar` — familiar to the user or new, `sim` — closeness to
the taste by sound (`null` without the embedder). `ready` — songs in the library (the rest download quietly: not in
`/api/downloads` lists as visible, `star: true`). `generators` — per generator `{tracks, used, seconds, error?, off?}`.
`playlist_uid` — the user's Hub playlist «Микс дня» (the same uid every day; its songs are replaced).
Events of songs played from a mix: `context` `mix:<id>`.

## «Моя волна» (MIXES.md 7)
An endless stream for the user's taste: the Hub hands out 5 tracks at a time and picks again after every action.
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/wave/start` | `WaveStartIn` `{seed?: {ref? \| song_uid? \| artist_uid? \| artist_ref?}, mode?: normal\|favorites\|discover, origin?, client?, restart_of?}` → `WaveOut`. No `seed` — the user's own wave from the taste profile (no history and no picked artists → `409`); `seed.ref` (`dz:…` or `lib:<uid>`) / `seed.song_uid` — «Волна по треку»: that track is `tracks[0]`; `seed.artist_ref` (`dz:…`) — a wave by the artist; `seed.artist_uid` — a wave by a library artist (the app's «Радиостанции»): the artist's library songs (generator `artist_songs`) with the radios of its Deezer artist (found by a song's catalog record or the exact name; none — the radios of its songs). The artist of a wave by an artist plays at most once in 3 tracks. Unknown seed → `404`, none of them → `422`. `mode` — the familiar share as a mix's (default: the user's mix mode). May take up to ~10 s (the sources are asked; the profile is made) |
| POST | `/api/wave/{session_id}/next` | `WaveNextIn` `{played: PlayEventIn[] (≤ 500), queued: [ref] (≤ 50)}` → `WaveOut` with `recorded` (`PlayEventsOut` of `played`). Unknown session, another user's, or not asked for 24 h → `404` «Волна закончилась» (start a new one) |

`origin`, `client`, `restart_of` — optional, analytics only (INSIGHTS.md 6.3; the wave never reads them; clients send
them when `/healthz` has `wave_origin_v1`): `origin` ≤ 32, `^[a-z][a-z0-9_]*$` (else `422`; an unknown code is stored
as sent), `client` 1…32 (`pwa`, `pwa-app` — the PWA inside the app, `app/<versionName>`), `restart_of` ≤ 32 — the
session the app makes again after a `404`. The Hub keeps them with the session, with the body as it came
(`request_json`) and the taste model of the start.

| `origin` | Where it was started |
|---|---|
| `home_card` | the «Моя волна» card of «Главная» (the app's native one, `/home` in a browser) |
| `catalog_card` | the «Моя волна» card of the PWA's catalog (`/search` without a query; the app's «Хаб» tab) |
| `track_menu` | «Волна по треку» in a track's menu (lists, album, mix, search) |
| `artist_menu` | «Волна по исполнителю» in a track's menu |
| `player` | from a player: «Моя волна по треку» on `/player`, the menu of the mini player and the queue, the app's player menu |
| `artist_page` | «Волна по исполнителю» on an artist's page |
| `radio` | the app's «Радиостанции», the PWA's library artists (`artist_uid`) |
| `search_file` | the ⋯ menu of a Files search result (`file:<provider>:<id>`) |
| `restart` | the app made the session again after a `404` (with `restart_of`) |

A session's row is kept for the history: one not asked for 7 days has its state cleared to a summary (it answered
`404` after 24 h anyway); what it handed out stays in `wave_items` (MIXES.md 7.1).

`seed.ref` also accepts `file:<provider>:<id>` from the Files search. The Hub reads the candidate it remembered
when returning search results; arbitrary URLs or unknown/expired file refs are rejected with `404`
«Файл не найден: повторите поиск». The exact file is `tracks[0]` (`source: "file"`, `generator: "seed"`), with
its original ref, artist and title; radios use that metadata even when no catalog record exists. The file is not
substituted with a library or catalog version. `by_artist` is supported for `dz:` and `lib:` tracks.

`WaveOut`: `{session_id, title, mode, seed, tracks, pending, recorded}`. `title` — «Моя волна», «Волна по треку
«<название>»», «Волна: <исполнитель>»; `seed` — `{ref, artist, title}` or `{artist_ref?, artist, artist_uid?}`, `null` for the
user's own. `tracks` — up to 5 `WaveTrackOut` = `TrackOut` + `{generator, generator_title, familiar, sim}`: play a track
as `lib:<uid>` when `owned` (a library song), else stream its `ref` (`GET /api/listen/stream?ref=`; the Hub has started
picking these files already, `/api/listen/prefetch`). `generator` — as a mix's, plus `seed` (the wave's own track) and
`session_radio` (the radio of a track liked or played to its end in this session). `pending` — sources still answer
in the background: the pool grows; an empty `tracks` with `pending` — ask `next` again in a few seconds; empty without
`pending` — the wave ran out.

**How a player keeps a wave going** (the PWA's mini player; the app's player, T7):
- Play `tracks` in order with `context` `wave:<session_id>` in their events (the usual `/api/plays/events` events, sent
  as always).
- Call `next` when a wave track starts (after its `start` event), after a ♥ or «Не нравится» of a wave track, and in
  any case when ≤ 2 wave tracks are left ahead. `played` — the player's events of the wave's tracks since the last
  call (the same objects, the same `event_id`, as sent to `/api/plays/events`: the Hub stores an `event_id` once and
  gives the stored event the wave's context); a call that failed sends its events again with the next one.
  `queued` — the `ref`s (as in `tracks`) of the wave's tracks still ahead, not started, in order.
- **The answer replaces `queued`**: drop the wave's tracks after the current one and put `tracks` there. A queued
  track that still fits comes back (a small bonus keeps it from being swapped for a hair better one), so the next
  track rarely changes without a reason. An empty `queued` (none ahead) just appends.
- Nothing ahead and no answer (offline): the queue ends; the session waits up to 24 h.

What the Hub does with `played`: `start` makes the track played (never handed out again in this session; the last
50 played count for «an artist at most once in 8 tracks»); `skip` with `position_s < 30` or `dislike` — the artist goes
down in this session and so does what sounds like the track (the embedder's vectors); `finish` or `like` — its
YouTube Music radio joins the pool (`session_radio`), what sounds like it goes up; `finish` of a track the library
lacks — a quiet download (`query_json.wave`: not shown in «Загрузки», as a mix's). «Не нравится» set anywhere
(`/api/dislikes`) counts at the next call. A ♥ downloads the track the usual way (the client's ♥ download).

## «Умное перемешивание» (MIXES.md 8)
A playlist or «Понравившиеся» in the shuffle with recommendations "in the mood of the list" between its songs (Spotify's
Smart Shuffle). The Hub keeps the order and the picks; a client shows them and plays. Capability `smart_shuffle_v1` in
`/healthz`. The playlist itself is never changed.
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/smart-shuffle/start` | `SmartStartIn` `{context, songs, current?, title?, origin?, client?}` → `SmartOut`. `context` — `liked` or `playlist:<uid>` (else `422`). `songs` (1…5000) — the list's songs in its order (a playlist: new ones at the end; «Понравившиеся»: the newest first): a library track uid/`lib:<uid>`, or a catalog ref (it has a colon) for a ♥ that has no file yet. `current` — the song tapped or playing now: it is first in `own`. `title` — the playlist's name (kept for the analytics), `origin` ≤ 32 `^[a-z][a-z0-9_]*$` (`playlist_page`, `liked_page`, `player`), `client` ≤ 32. May take up to ~10 s (the sources are asked) |
| POST | `/api/smart-shuffle/{id}/next` | `SmartNextIn` `{played: PlayEventIn[] (≤ 500), at?}` → `SmartOut` with `recorded` and `own: []`. Unknown session, another user's, or not asked for 24 h → `404` «Умное перемешивание закончилось» |
| POST | `/api/smart-shuffle/{id}/hide` | `{ref? \| track_uid?}` (a library song as `lib:<uid>`) → `{ok}`. «−»: the track is not recommended in this context («Понравившиеся» or this playlist) any more — by its «artist — title» too, not only its id; it stays everywhere else (this is not `/api/dislikes`). The track must be one this session recommended (`404`) |
| POST | `/api/smart-shuffle/{id}/add` | `{ref? \| track_uid?}` (a library song as `lib:<uid>`) → `SmartAddOut` `{ok, status, playlist_id?}`. «+»: a playlist — `added` (a library song is put in the playlist) or `downloading` (a catalog track is downloaded and put in the playlist after the import: a visible download of the batch `origin` `smart-shuffle`, `POST /api/downloads` with `playlist_id`); «Понравившиеся» — `liked`: the Hub only notes it, the client puts the ♥ itself by its usual way (`/api/star`, the ♥ download for a catalog track). Either way the track counts as taken in the session (what sounds like it goes up) |

`SmartOut`: `{session_id, context, title, own, recs, pending, own_per_rec, recorded}`.
- `own` (start only) — the own songs in the order to play, as the ids the client sent, all of them. «Fewer repeats»: the
  freshest of 20 random, artist-spread orders; the staleness of an order is the sum over its songs of
  `1/(1+days since the user last heard it, in any context)` divided by `1 + position/12`.
- `recs` — `SmartRecOut` = `WaveTrackOut` (`TrackOut` + `generator, generator_title, familiar, sim`; `sim` — closeness by
  sound to the center of the list's songs) + `{after, slot}`: put the track right after the own song `after` (an id from
  `own`); `slot` — the number of its place among the recommendations. Play a track as `lib:<uid>` when `owned`, else stream its `ref`
  (`GET /api/listen/stream?ref=`, the Hub has started picking the files, `/api/listen/prefetch`).
  **Places:** one recommendation after every 3 own songs in a list of more than 15 songs, after every 2 in a list of up to
  15; a list of 1–2 songs has one (`own_per_rec` — 3 or 2). `start` fills the first 3 places; `next` fills the places not
  filled yet that are in the next 3 recommendations from `at`. A recommendation handed out is final (the client may have
  preloaded it): `next` brings new ones only.
- `pending` — sources still answer: ask `next` again in a few seconds for the missing places.

**How a player keeps it going** (the PWA's page player; the app's player):
- Play `own` with the `recs` put in; the events of an own song carry the list's usual context (`playlist`, `liked`), the
  events of a recommendation — **`smart:<session_id>`** (the Hub also gives it to an event of a recommendation that the client
  stored under another context). Send them to `/api/plays/events` as always.
- Call `next` when any song of the list starts (after its `start` event) and after a reaction to a recommendation
  (`skip`, `finish`, `like`, `dislike`); `played` — the events of the recommendations since the last call (the same
  objects and `event_id`s as in `/api/plays/events`), `at` — the own song the player is at or passed last. A failed call sends
  its events again with the next one.
- Turning the smart shuffle off drops the recommendations from the queue; turning it on again is a new `start` (a fresh set:
  what the last runs of this context recommended in the last 3 days is worth less).

What the Hub leaves out: the songs of the list, «Не нравится», what the user hid with «−» in this context, what was heard in
the last days (the mix's rule); an artist is recommended at most once in 8 recommendations and never next to a song of its
own artist. What it learns from `played`: as the wave does (MIXES.md 7.2) — an early skip lowers the artist and what sounds
like the track, a play to its end, a ♥ or «+» raises what sounds like it (a finished track is not downloaded for the session,
unlike the wave). The rows are kept for the analytics: `smart_sessions`, `smart_items` (`state` `handed`/`added`/`hidden`),
`smart_hidden`.

## The PWA on the Hub catalog
The browser PWA (and the WebView of the app) works on this section: `Home`, `MediaLibrary`, `Library`,
`LibraryAlbum`, `Playlists` and the player. `web/src/api/library.ts` talks to `/api/library/*` only: there is no
transitional proxy and no foreign shape to normalize (an album/track `uid`, `cover_url`, `song_count`/`track_count`,
`type`/`sort`, `track_uids`). The queue and the WebView bridge name a library track
`lib:<uid>`; the app is handed `{ref: "lib:<uid>"}`, so the app streams it through the Hub as
`/api/listen/stream` does.

## Admin storage (only `is_admin`, otherwise `403`)

Раздел `/admin/#/storage` использует эти admin-only endpoint'ы для просмотра и обслуживания библиотеки и хранилища. Все они требуют cookie `hm_session` + `is_admin` из БД, отвечают JSON с `Cache-Control: no-store`; ошибки — `{"detail": "<русское сообщение>"}`, невалидные query-параметры — русский `422`. Изменяющие запросы (`POST`/`DELETE`) проходят общую same-origin проверку `Origin`/`Referer`/`Sec-Fetch-Site` (`403` для чужого origin) и не требуют тела/`Content-Type`; `POST`/`DELETE` без тела допустимы. Никакие абсолютные пути ФС и секреты не раскрываются.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/admin/storage/overview` | → `AdminStorageOverviewOut`: `backend`, `available`, `cache_bytes`, `cache_max_bytes`, `error` (если `storage.status()` недоступен, ответ всё равно `200` с `available=false`), `tracks {total, active, trash, missing}` (`active` — без `deleted_at`, `missing` — `integrity_issue=missing_blob` или `blob_id IS NULL`, категории могут пересекаться), `albums {total}`, `blobs {total, audio, cover, bytes, committed, pending, deleted, orphans, orphan_bytes}` (`bytes` — сумма `size` не удалённых blob'ов; сирота — blob со статусом не `deleted` без ссылок треков/обложек), `uploads {pending, count, bytes}` (`pending` — `Upload.status=uploaded`) |
| GET | `/api/admin/storage/tracks?q=&status=all\|active\|trash\|missing&album_id=&limit=50&offset=0` | → `AdminStorageTracksOut {total, items: [AdminStorageTrackOut]}`. Поиск по `title`/`artist`/`album`/`path`/`sha256` (нормализованные токены, AND по токенам), `limit` 1–100, сортировка: активные первыми, затем `acquired_at`/`id` по убыванию. Поля: `id, uid, title, artist, album, album_id, album_uid, album_has_cover, track_no, disc_no, genre, path, size, duration_s, codec, bitrate_kbps, source, source_url, blob_sha256, blob_status, blob_size, deleted_at, missing_blob, locked, explicit, warnings, added_by` |
| GET | `/api/admin/storage/albums?q=&limit=50&offset=0` | → `AdminStorageAlbumsOut {total, items: [AdminStorageAlbumOut]}` — все альбомы, включая пустые и с треками в корзине; поиск по `title`/`album_artist`/`search_text`, сортировка `updated_at DESC, id DESC`. Поля: `id, uid, title, album_artist, year, genre, release_type, has_cover, cover_sha256, tracks_active, tracks_trash, bytes` (сумма `Blob.size` активных треков), `created_at, updated_at` |
| GET | `/api/admin/storage/blobs?q=&kind=audio\|cover&status=committed\|pending\|deleted&orphan=true\|false&limit=50&offset=0` | → `AdminStorageBlobsOut {total, items: [AdminStorageBlobOut]}`. Поиск по вхождению `sha256` (ILIKE), сортировка `created_at DESC, id DESC`. Поля: `sha256, kind, status, size, content_type, created_at, committed_at, verified_at, object_key` (`audio/<sha>` или `covers/<sha>`), `tracks_refs` (все треки, включая корзину), `albums_refs`, `orphan` (`status != deleted` и `refs == 0`), `manifest_key` |
| GET/HEAD | `/api/admin/storage/blobs/{sha256}/content?download=true` | Содержимое существующего blob'а только по `sha256` (`^[0-9a-f]{64}$`) из строки `Blob`, через `storage.backend()` (Local/S3), не из ФС. `404` — некорректный/неизвестный sha («Файл не найден в хранилище»), удалённый blob («Объект удалён в хранилище») или объект отсутствует в backend'е («Файл отсутствует в хранилище»); `502` — backend недоступен. Заголовки: `Accept-Ranges: bytes`, `Content-Length`, `Content-Type` (из Blob/объекта либо `application/octet-stream`), `Content-Disposition` (`inline`; `attachment` с безопасным ASCII-именем `<sha[:12]>.<ext>` при `download=true`), `Cache-Control: no-store`. `Range: bytes=start-end`, `bytes=start-`, `bytes=-N` → `206` с `Content-Range`; невалидный/вне границ → `416` с `Content-Range: bytes */<size>`. Тело потоковое (`iter_range`), целиком в память не читается; `HEAD` возвращает заголовки без тела |
| POST | `/api/admin/storage/gc` | Запускает `storage.gc.gc()` в транзакции (учитывает TTL свежих pending/сирот, не трогает объекты со ссылками); пишет `LibraryAudit` `action=storage_gc, target_type=storage, target_id=gc` со счётчиками → `AdminStorageGcOut {ok, objects, rows, keys}` |
| POST | `/api/admin/storage/trash/purge` | Удаляет все строки треков из корзины и опустевшие альбомы через `editor.purge_trash(0)`; пишет аудит `purge_trash` → `AdminStoragePurgeOut {ok, purged}`. Blob-объекты сразу не удаляются (их освобождает GC, чтобы не задеть общие) |
| DELETE | `/api/admin/storage/tracks/{ref}` | `ref` — `uid` или числовой `id`. Удаляет трек навсегда только из корзины: активный (`deleted_at IS NULL`) → `409` «Сначала переместите трек в корзину»; иначе удаляет строку трека, опустевший альбом и пишет аудит `delete_track_permanent` → `{ok: true}`. Blob остаётся до GC, общие blob'ы не затрагиваются |

Метаданные трека/альбома, обложка, перенос трека, объединение альбомов, корзина и восстановление в админке выполняются существующими endpoint'ами `PATCH /api/library/tracks/{ref}`, `PATCH /api/library/albums/{ref}`, `PUT /api/library/albums/{ref}/cover` (multipart), `POST /api/library/tracks/move`, `POST /api/library/albums/merge`, `DELETE /api/library/tracks/{ref}`, `POST /api/library/tracks/{ref}/restore` (деструктивные/курирующие требуют администратора и пишут `library_audit`). Админка не меняет blob-объекты напрямую. CSP админки содержит `media-src 'self'` (без внешних источников) для `<audio>` предпросмотра blob'ов с того же origin; `img-src 'self' data:` сохранён.

## Library (own files, albums, artists)
The Hub owns the catalog: `/api/library/*` is its public surface. The public identifier of an album, track and artist
is `uid` (UUID); the legacy `int` `id`/`album_id`/`track_id` fields and path values are deprecated legacy aliases
accepted and returned until stage 7 (`GET`, `PATCH`, `DELETE`, cover, merge and move accept either form). The
`hub_library_v1` capability in `/healthz` tells a client to use this section.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/library/home` | `LibHomeOut {recent, frequent, newest, starred: LibAlbumOut[], artists: LibArtistOut[]}` — `recent`/`frequent` from the playback journal (empty without data), `starred` from the like/unlike journal |
| GET | `/api/library/albums?q=&sort=&offset=0&limit=50` | `LibAlbumOut[]`; `sort` one of `updated_at` (default before stage 6), `recent`, `frequent`, `newest`, `starred`, `alphabeticalByName`, `alphabeticalByArtist`, `random` (else `422`); `limit` 1–200; deprecated `type` is an alias of `sort` |
| GET | `/api/library/artists?q=&offset=0&limit=200` | `LibArtistOut[]` |
| GET | `/api/library/artists/{uid}` | `LibArtistPageOut {artist, albums}` — albums by year, newest first, those without a year last; `404` unknown |
| POST | `/api/library/artists/{uid}/merge` | `ArtistMergeIn {target_uid}` → `LibArtistPageOut`; albums and matching track credits move to the target, the source row is deleted |
| POST | `/api/library/albums` | `AlbumCreateIn` → `LibAlbumOut` (empty custom album / compilation; lazily creates the artist) |
| GET | `/api/library/track-source?uid=` | `TrackSourceOut` `{source, source_url, acquired_at}` — where the file came from (`source`: `hitmoz`, `hitmos_fm`, `ytdlp`, `upload`, `manual`); `404` — not a Hub library track (the app's track info) |
| GET | `/api/library/albums/{uid}` | `LibAlbumOut` with `tracks` (order: disc, track number); `404` unknown |
| PATCH | `/api/library/albums/{uid}` | `AlbumPatchIn` → `LibAlbumOut` (rename, album artist, year, genre, type) |
| PUT | `/api/library/albums/{uid}/cover` | multipart `file` (image, ≤20 MB) → `LibAlbumOut` (`413` too big) |
| GET | `/api/library/albums/{uid}/cover?size=300` | image/jpeg: the cover blob or the first track's embedded cover, resized and cached per `(sha256, size)`; `404` no cover |
| POST | `/api/library/albums/merge` | `AlbumMergeIn {source_ids?, source_uids?, target_id?, target_uid?}` → `LibAlbumOut` (target) |
| POST | `/api/library/tracks/move` | `TracksMoveIn {track_ids?, track_uids?, album_id?, album_uid?}` → `LibAlbumOut` (target) |
| GET | `/api/library/tracks/{uid}` | `LibTrackOut`; `404` unknown |
| PATCH | `/api/library/tracks/{uid}` | `TrackPatchIn` → `LibTrackOut` |
| DELETE | `/api/library/tracks/{uid}` | → `{ok}` (sets `deleted_at`; kept `library.trash_days`, then GC frees the blob) |
| POST | `/api/library/tracks/{uid}/restore` | → `{ok}` (clears `deleted_at` within the trash period) |
| GET | `/api/library/tracks/{uid}/download` | tagged temp copy of the immutable blob (export/materialization) |
| POST | `/api/library/import` | admin only: `LibraryImportIn {paths: string[]}` — bootstrap import of files under `MUSIC_ROOT` through the shared importer and upload limits → `LibraryImportOut {imported, failed, tracks}`; `400` path outside `MUSIC_ROOT` |

`LibTrackOut` has `uid`, `album_uid`, `artist_uid` plus the deprecated `id`, `album_id`;
`LibAlbumOut` has `uid`, `artist_uid`, `track_count`, `has_cover`, `integrity_issue` plus the deprecated `id`.
`LibArtistOut {uid, name, sort_name, album_count, has_cover}`.

Artists are created lazily: `name_norm = normalize_artist(name).latin or .text` is unique
(`CHECK (name_norm <> '')`), created by an upsert, so parallel imports share one row. UNIQUE merges namesakes —
separating them is a manual operation; `tracks.artist` and `albums.album_artist` stay as credits.

`catalog_commit` (downloads, uploads, bootstrap) writes the blob, the track and the item's `done` with
`library_track_id`/`uid` in one transaction; `download_items.blob_sha256` with `(download_item_id, blob_sha256)` is
its idempotency key. The Hub-side `imports_done`/`mixes_done` effects run right after the commit
(`committed_effects`, best-effort: a failure never fails the job). `catalog_reconcile`
(housekeeping) sets/clears `tracks.integrity_issue = missing_blob` and `albums.integrity_issue = missing_cover`,
reports `orphan_blob` to the log and `/healthz.catalog`, does not index bucket objects and does not delete blobs —
the storage GC does.

`library` SSE events keep their names and payload keys: `kind`, `album_id`, `track_id`, `uid`. `album_id`/`track_id`
are deprecated ints; new consumers read `uid`.
| GET | `/api/media/blob/{sha256}` | service-only blob read: `Authorization: Bearer $MEDIA_BLOB_TOKEN`, supports `Range`; `401` without the token |
| POST | `/api/star` | `StarIn`: `uids` (Hub track uids), `targets: [{target_type, ref?, uid?, target_data?}]` (≤500), `catalog_album_ref`, `refs`, `unstar`, `event_id?`, `ts?`, `client?` (default pwa), `context?`. The Hub is the only owner of ♥: no external media server is called. Successful objects are journaled; response `{ok:true,event_ids:[…]}`. A retry with the same `event_id` is idempotent and does not replay an old decision. `refs + unstar` also clears own pending ♥; explicit/import/mix/wave downloads survive; refs without unstar →400. Typed album/artist targets need no download of their songs |
| GET | `/api/starred` | `StarredOut {track_uids, refs, subjects}` served by the Hub only (capability `hub_liked_v1`). `track_uids` are the Hub track uids of the liked tracks. `refs` also include own pending track likes and catalog-only likes. Subjects include `{target_type,key,ref,uid,liked,liked_since,event_id,aliases,target_data,provenance:"own"\|"import"}`. Use type plus aliases for button state |
| GET | `/api/library/liked` | `LibLikedOut {tracks: LibTrackOut[], albums: LibAlbumOut[], artists: LibArtistOut[]}`: own ♥ and imported provenance, own decision overrides the imported one, newest first. No external service is called |

An `/api/star` retry with the same event_id is journaled once and never replays an old decision. Delayed commands
older than the effective decision land in history without overwriting the live state. Successful chunks of a bulk
assistant/API operation remain journaled if a later chunk fails. For a wave buffer, reuse the returned per-object
event_id and the same typed target so `/api/plays/events` returns duplicate.

There is no reconciliation with an external server: the journal of `favorites` is the only source of ♥, imported likes keep
`provenance: "import"` and are not treated as the user's own choice for the taste profile.

## Uploads (FR-5)
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/uploads` | multipart `files` (repeat) → `UploadOut[]` with pre-filled `tags` (title, artist, album, album_artist, track_no, disc_no, year, genre, has_cover, duration_s) |
| GET | `/api/uploads?status=uploaded` | `UploadOut[]` |
| GET | `/api/uploads/{id}/cover` | embedded cover image (404 if none) |
| DELETE | `/api/uploads/{id}` | → `{ok}` |
| POST | `/api/uploads/commit` | multipart: field `payload` = JSON `UploadCommitIn` (`playlist_id` = `uid` of the user's Hub playlist: the imported tracks are added to it in the `tracks` order; `404` before any import when it is not theirs), optional file `cover` → `UploadCommitOut` |

## Playlists
| Method | Path | Body → Response |
|---|---|---|
Hub playlists (capability `hub_liked_v1` covers ♥ only; playlists are Hub-owned since stage 5). `id` is the playlist
`uid` — an opaque string. The list shows the user's own playlists and their `system` ones (a mix is `system=true` with
`owner_id` = the user); other users' playlists are never shown.

| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/playlists` | `PlaylistOut[] {id (uid), name, song_count, duration_s, cover_art}` |
| POST | `/api/playlists` | `PlaylistCreateIn {name}` → `PlaylistOut`; empty name → `400` |
| POST | `/api/playlists/{uid}/add` | `PlaylistAddIn {uids?, library_track_ids?, anchor_uid?}` → `{ok, added, uids}`. `uids` are Hub track uids; `library_track_ids` are resolved to them. `anchor_uid` is a playlist item uid: the track goes right after it (the end by default). No resolvable track → `400`. Duplicates are allowed |
| POST | `/api/playlists/{uid}/reorder` | `PlaylistReorderIn {item_uids}` → `{ok}`: the named items first in that order, then the rest |
| GET | `/api/playlists/{uid}` | → `PlaylistPageOut` (`PlaylistOut` + `tracks: PlaylistTrackOut[]` in playlist order, `uid` = the Hub track uid); `404` unknown or not the user's |
| POST | `/api/playlists/{uid}/remove` | `PlaylistRemoveIn {indexes}` (1–500 positions from 0; a song may be in a playlist twice) → `{ok, removed}`; `404` unknown |
| DELETE | `/api/playlists/{uid}` | → `{ok}`; `404` unknown |

## Assistant (FR-6)

Every message may contain up to **15 photos** (each up to 15 MB) and **5000 Unicode characters** of user text,
including whitespace. These per-message limits apply to admins too. They cover chat JSON/multipart and the
legacy task API (`text`/`url`, including multipart text alongside images). Exceeding either limit returns `400`
with a Russian `detail` before model calls, queuing tasks or consuming the daily allowance.
The current accepted message is sent to the model in full; only older chat context may be compacted.

Non-admin users may submit **5 messages per calendar day**, shared by `POST /api/assistant/chat`
(JSON and multipart) and `POST /api/assistant/tasks` (text, links and images). Each accepted request counts once,
regardless of model/tool calls or attached image count, including requests whose later processing fails.
Invalid input or a foreign/deleted chat is rejected before counting. Admins (`is_admin`) have no daily limit.
The persistent counter resets at midnight in `Settings.timezone` (default `Europe/Moscow`); creating/deleting chats,
signing in again or restarting the Hub does not reset it. Previous history is not charged retroactively.
At the limit these POST routes return `429` with a Russian `detail` and `Retry-After` in seconds until midnight,
before calling the model, saving images or queuing a task. History, confirmation and dismissal remain available
and do not count as messages.

| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/assistant/tasks` | multipart `images` (repeat) **or** JSON `AssistantTextIn` (`url` of a Yandex Music / YouTube playlist or album, or free `text`) → `AssistantTaskOut` |
| GET | `/api/assistant/tasks` | `AssistantTaskOut[]` (own tasks, newest first, rows omitted) |
| GET | `/api/assistant/tasks/{id}` | `AssistantTaskOut` |
| POST | `/api/assistant/tasks/{id}/confirm` | `AssistantConfirmIn` → `AssistantTaskOut` |

Task statuses: `queued, extracting, resolving, awaiting_confirmation, confirmed, done, failed`.
Row statuses: `owned` (already in library), `auto` (confident, pre-selected), `confirm` (pick one of `options`), `not_found` (manual input).

## Imports from music services («Перенести музыку»)
| Method | Path | Body → Response |
|---|---|---|
| GET | `/api/imports` | `ImportOut[]` — the user's imports, newest first |
| POST | `/api/imports/spotify` | multipart `files`: `Playlist*.json` and/or `YourLibrary.json` of a Spotify account-data export (1–32 files, 8 MB in all, 10 000 entries) → `ImportOut` (`source="spotify"`, `method="file"`, `status="preview"`); then `/start` as for Yandex. `/sync` → `409` (use `/api/imports/{id}/spotify` for a fresh export). `400` not a Spotify export / no music, `413` too large |
| POST | `/api/imports/{id}/spotify` | multipart `files` (same limits/parsing as the first export) → `SpotifyImportSyncOut {import: ImportOut, added, removed, unchanged}`. Refreshes an existing Spotify file import (owner only; `409` while active `auth`/`fetching`/`running`, or for a non-Spotify import). Stable playlist ids keep `ImportCollection.playlist_uid`/`track_uids`/`selected` and existing item `match`/`ref`/`track_id`/`download_item_id`; new rows are `pending`, disappeared rows become `skipped` with `removed: true` (and leave Hub playlists on the next `apply.sync_playlists`, which preserves the playlist `uid`), reappearing rows return to `pending`, and likes are never unstarred. A preview import stays `preview`; an already started import goes to `running` and enqueues `import_resolve`. `400` invalid export, `413` too large, `404` unknown/foreign import |
| POST | `/api/imports` | `ImportIn {source: "yandex", method, token?, url?}` → `ImportOut`. `method`: `device` — sign-in by code: `status="auth"`, `auth {user_code, verification_url, expires_at}` (the user enters the code at ya.ru/device; the Hub waits for it, ~5 min); `token` — a Yandex Music token pasted by hand; `profile` — `url` of an open profile (`music.yandex.ru/users/<login>/…`) or the login, no sign-in. `400` bad link / empty token / Yandex refused the code |
| GET | `/api/imports/{id}` | `ImportOut` |
| GET | `/api/imports/{id}/items?collection_id=&status=&match=&offset=0&limit=200` | `ImportItemsOut {items: [ImportItemOut], total}` — rows in the service's order; `status`, `match` — comma lists (the report: `match=probable`, `match=not_found`, `status=failed`) |
| POST | `/api/imports/{id}/start` | `ImportStartIn {collection_ids, mode, download_albums, keep_token}` → `ImportOut` (`409` unless `preview`) |
| POST | `/api/imports/{id}/download_all` | → `ImportOut`: economy → full, what waits for a listen is downloaded now in the background |
| POST | `/api/imports/{id}/sync` | → `ImportOut`: «Обновить» — reads the collection again (needs the kept sign-in or a profile); new rows go the way the first ones went, removed ones drop out of the playlists. `409` while it runs |
| DELETE | `/api/imports/{id}/token` | → `ImportOut`: the stored sign-in is removed |
| POST | `/api/imports/{id}/cancel` | → `ImportOut`: stops matching; its downloads that have not started are cancelled; done work stays |
| DELETE | `/api/imports/{id}` | → `{ok}`: forgets the import and its sign-in; music, ♥ and playlists stay |
| POST | `/api/imports/items/{id}/pick` | → `ImportPickOut {download_item_id}`: a not found (or wrongly matched) track becomes a visible download by its names without the catalog match; the user picks the file on its page (`/api/downloads/{id}`, `needs_review`) |
| POST | `/api/imports/items/{id}/skip` | → `{ok}`: the row is left out manually (`raw_json.manual_skip=true`); a Spotify export refresh never marks it `removed` or returns it to `pending`, and Yandex `/sync` leaves it untouched |

Spotify exports are read without Spotify Web API/OAuth/Premium and never include audio/preview fields; imported likes/playlists already feed the library and recommendations (imported likes keep `provenance: "import"`), while `StreamingHistory_music_*.json` is not imported.

`ImportOut.status`: `auth` (waiting for the code) → `fetching` → `preview` (choose what to move; `stats` counts distinct
tracks of the likes and playlists: `owned`, `to_download`, `est_bytes` at 320 kbps, `free_bytes` of the staging volume, `bucket_bytes` = committed blobs in the bucket) →
`running` → `done`; `failed` (`error`), `cancelled`. `collections[].kind`: `likes` («Мне нравится»), `playlist`,
`albums`, `artists`, `dislikes` (only kept). Without a sign-in (`profile`) there are no private playlists and no dislikes.

Matching (`ImportItemOut.match`): `owned` — in the library; `exact` — a confident catalog match; `probable` — weaker
(other duration or version; a track Deezer lacks may be matched on hitmoz, `ref` `hm:…`); `not_found`.
What a service id turned out to be is shared by all users (`source_map`); a miss is looked up again after 7 days.
Row `status`: `pending` (not matched yet), `waiting` (economy: matched, downloaded once listened to), `queued`
(`download_item_id`, `download_status`), `done`, `failed`, `not_found`, `skipped`.

Modes: `economy` — ♥ and Hub playlists at once from what the library has; the rest plays from the sources
(`ref` → `/api/listen/stream`, the app's `playQueue`), and a track is downloaded once it is listened to (the first
request of its stream); `full` — everything is downloaded in the background. Import downloads are quiet
(`DownloadItemOut.star`, `import_id`) and run below the user's work: queue `priority` < 0, they never take the last
worker and their catalog/source requests yield to the user's. Playlists are rewritten whole in the service's order
(at most every 30 s while downloads come in). ♥ follow the service's order too: the Hub orders «Понравившиеся» by
the time of the star, so the Hub stars an import's liked songs one by one from the oldest like, and a song that arrives
later is starred together with the likes newer than it again (likes are downloaded oldest first, so mostly it is one
star). Import downloads carry no ♥ of their own; a song the user has unstarred since is left alone. When the import is
over, liked albums and artists the library has get ★. The sign-in token is kept encrypted (Fernet) and removed at the end unless `keep_token`.

## Events (SSE)
`GET /api/events` — `text/event-stream`, named events, `data` is JSON:
- `download` → `DownloadItemOut` (without candidates) on every status/progress change
- `assistant` → `{id, status}`
- `library` → `{kind: "imported"|"changed", album_id, track_id?}`
- `import` → `{id, status}` when an import moves on (sign-in, fetched, a batch matched, done): refetch `/api/imports/{id}`
- `search_history` → `{}` after saving/clearing the account's recent queries: refetch `/api/search/history`
- `ping` → `{}` every 20 s

## Share target / system
| Method | Path | Notes |
|---|---|---|
| POST | `/share-target` | Fallback for Web Share Target if the service worker didn't handle it: the Hub only checks for the presence of the `hm_session` cookie (not its validity) and returns `303` — without the cookie to `/#/login?next=share`, with any `hm_session` cookie to `/#/share?fallback=1`. The server does not parse or store files/text and does no server-side image or audio processing; shared content is handled client-side by the PWA (the service worker intercepts `POST /share-target`, keeps the payload in the browser, and opens `/#/share`), and on the fallback page the PWA re-shares from its own page. See `openspec/specs/system/spec.md` (Share Target) |
| GET | `/healthz` | `HealthOut` (no auth). `capabilities` includes `typed_favorites_v1`: new clients may send typed events/targets and causal rollback only when present. `launch_events_v1` — the Hub stores `launch_id`/`launch_origin` of `PlayEventIn`; `wave_origin_v1` — it keeps `origin`/`client`/`restart_of` of `WaveStartIn` (an older Hub ignores them silently, clients gate on these anyway). `smart_shuffle_v1` — the smart shuffle's endpoints exist (`/api/smart-shuffle/*`). `favorite_compensation_chains_v1` additionally permits retraction of compensations (late accept); clients retain chain events until this separate capability is present. `web_build` — id of the PWA build the Hub serves (`<meta name="hm-build">` of `index.html`, `null` without a build): an open page with another id reloads itself (`web/src/lib/update.ts`) |
| GET | `/api/system/health` | `HealthOut` with provider health (admin) |
| GET | `/api/system/soulseek?search=false` | `SoulseekStatusOut {state, search_matches, search_error}` (admin): `state` `disabled` (no account in .env), `unreachable`, `auth_error` (API key), `connecting`, `disconnected`, `ready`. `search=true` and `ready`: a test search, `search_matches` — files found |

### Free chat (stage 3.8)
| Method | Path | Body → Response |
|---|---|---|
| POST | `/api/assistant/chat` | JSON `{messages: [...], chat_id?}` or multipart `messages` (JSON) + `chat_id?` + repeated `images` (PNG/JPEG/WebP/HEIC, up to 15 × 15 MB). The latest user message is limited to 5000 Unicode characters. Images are sent to the model with the latest user message. The turn (the latest user message and the reply) is saved into the chat `chat_id` (a foreign or deleted one → 404 before the model runs) or a new one. Response: `{reply, done: [str], cost_usd, actions: [...], task_id?, confirm_token?, summary?, chat_id, title}` |
| POST | `/api/assistant/chat/{task_id}/confirm` | `{confirm_token, chat_id?}` → `{ok, playlists_deleted: [id], tracks_deleted}`; the proposal in that saved chat becomes `confirmed`. A proposal of the old chat (other action types) or a dismissed one → 409 |
| POST | `/api/assistant/chat/{task_id}/dismiss` | `{chat_id?}` → `{ok}`: the proposal is cancelled (its token no longer works) and becomes `dismissed` in the saved chat |
| GET | `/api/assistant/chats` | the user's saved chats, latest first (up to 100): `[{id, title, messages (count), created_at, updated_at}]` |
| GET | `/api/assistant/chats/{id}` | `{id, title, created_at, updated_at, messages: [{role, content, images? (count), cost?, done?, proposal?: {task_id, token, summary, actions, state: pending/confirmed/dismissed}}]}` |
| DELETE | `/api/assistant/chats/{id}` | `{ok}` |

Saved chats (`assistant_chats`) keep the messages as the PWA shows them; screenshots are not stored, only their
count. The title is the first message (up to 80 characters) or «Скриншот(ы)». The client still sends the whole
visible history in `messages`.

Only deleting needs a confirmation. Action objects: `{type: "delete_playlist", playlist_id, name}` /
`{type: "delete_library_tracks", track_ids, titles}` (files go to the trash, for everyone).

Tools of the model (`app/ai/agent.py`, compact tables `{cols, rows}`): `account_overview` (library size, ♥ counts,
playlists, imports with collections, downloads, uploads, recently played, AI spending), catalog search, artist, album,
library search, `list_starred` (with the import that starred a song), `get_playlist`, `get_import_items`,
`get_downloads`; changes: `create_playlist`, `add_to_playlist`, `remove_from_playlist`, `rename_playlist`, `star`,
`unstar`, `enqueue_download`, `cancel_downloads`, `retry_downloads`. Many songs are named by a set (`songs_from`):
`starred`, `starred_from_imports`, `playlist:<id>`, `import_collection:<id>`. SSE `library` `{kind: "unstarred",
track_uids}` — the assistant took ♥ off.

### Internal embedder geometry v2 (stage E, 2026-10-26; vectors moved to Hub Postgres)

With `embedder-vector-store` the vector store and `embedding_backfill` queue belong to the Hub (`recommendations`):
vectors are stored in `embedding_spaces`/`embedding_revisions`/`embeddings`/`embedding_failures` (pgvector, pending
revision copy-on-write, atomic active revision/`snapshot_digest` publication, exact scan by active `(revision_id, key)`).
Permanent per-key backfill errors are stored in `embedding_failures` and skipped; `embedding_backfill` is also queued on
Hub startup when embedder and pgvector are configured. The compose-only
embedder is stateless and serves only `POST /v2/compute` (audio/URL batch → vectors), `POST /text` (text → vector) and
`GET /healthz`; the old store-backed routes (`POST /embed`, `GET /embed/{key}`, `/similarity`, `/vectors`,
`/v2/profile`, `/v2/similarity`, `/v2/vectors`, `/v2/project`, `/v2/shadow`) return `410 Gone`. The `/v2/profile`,
`/v2/similarity`, `/v2/vectors`, `/v2/project` and `/v2/shadow` contracts below are preserved inside the Hub
(`app/mixes/vector_store.py`, `embedding_jobs.py`), as are `/similarity`, `/vectors`, `/text` and `/embed/{key}`
semantics via the Hub store (`similarity_v1`, `vectors_v1`, `text_nearest`/`EmbedderClient.text_vector`,
`nearest_text_vector`, `embedding_status`); the Hub job `embedding_backfill` replaces the old enqueue. Consumers read
only the active published revision; an expired `space_id`/`snapshot_digest` raises `EmbedderSpaceExpired` (HTTP 409
`{"detail": {"code": "stale_space", "space_id": ..., "model": ...}}`). Near-mean (zero/tiny residual) vectors are
reported as missing, never NaN. If the `vector` extension/tables are missing the sound term degrades
to `sim: null` and the taste map reports `reason: pgvector_unavailable`.

The embedder's authenticated POST/GET routes are not public `/api` routes.

| Path | Body → response |
|---|---|
| `POST /v2/compute` | `{items: [{key, url\|path}]}` (≤5000, unique keys, one of `url`/`path`) → `{model, dim, results: {key: {vector: [float], seconds: float}}, rejected: [{key, error}]}` |
| `POST /text` | `{text}` → `{model, dim, vector: [float]}` |
| `/v2/profile` (Hub) | `{positives: [{key, weight}], negatives?: [key]}` → `{model, space_id, dim, facets: [{id, weight, members, center}], negatives, missing, diagnostics}` |
| `/v2/similarity` | `{space_id, candidates, facets, negatives?: [key]}` → `{model, space_id, dim, results: [{key, pos, neg, score}], missing, diagnostics}` |
| `/v2/vectors` | `{space_id, keys}` → `{model, space_id, dim, vectors: {key: [float]}, missing, diagnostics}` |
| `/v2/shadow` | `{candidates, baseline: [{key, weight}], positives: [{key, weight}], negatives}` → `{model, space_id, dim, v1: {key: score}, v2: {key: score}, missing_v1, missing_v2, missing_baseline, missing_positive, missing_negative}` |

Vectors are normalized after subtracting the mean of all valid done vectors of the current model.
Facet weights are positive-profile weight fractions; `score = max facet cosine − 0.5 * max(0, closest negative cosine)`.
An empty positive/negative set contributes zero. Missing vectors, zero residuals and invalid stored vectors are omitted;
`diagnostics` contains `{available, zero_residual: [key], invalid: [key]}` for the requested keys.
Each list is limited to 5000 keys (1–300 characters), positive weights to finite `[1, 1000000]`, facets to five,
centers to 4096 finite coordinates in `[-1, 1]` with nonzero norm and the snapshot dimension; invalid input → 422.
`space_id` identifies the model and vector snapshot. An expired id → 409
`{detail: {code: "stale_space", space_id, model}}`; rebuild the profile and session coordinates before retrying.
The Hub store retains only its current published geometry space. Hub store wrappers raise `EmbedderSpaceExpired` (an
`EmbedderDown`) on stale or changed space; HTTP failures and malformed replies use `EmbedderDown`.
`/v2/shadow` reads one atomic copy of already completed vectors and calculates v1 raw-center and v2 centered-facet
scores on that same snapshot. It creates no embedding jobs and does not require model inference. Candidates are limited
to 500; profile lists to 5000, baseline weights finite in `[-1000000, 1000000]`. Missing candidates and profile
vectors are reported separately. Optional `include_vectors: true` additionally returns `raw_vectors` and
`centered_vectors` for candidates from the same snapshot, or null if `dim × candidate_count` exceeds 512000.
Hub uses these transient coordinates only to replay select/order on a fully captured pool of at most 500 candidates;
coordinates are not stored in mix stats. Hub's optional diagnostic uses a five-second timeout and preserves the no-sound report if
the endpoint is absent or unavailable. This is not a complete policy comparison.
See `MIXES.md` 4.2 for deterministic clustering, snapshot invalidation and consumer rollout.


Волна по исполнителю трека: `seed` принимает `ref`, `song_uid` или `artist_uid` вместе с `by_artist: true`. Хаб разрешает исполнителя и сохраняет в ответе `artist_ref` / `artist_uid`; если исполнитель не найден, возвращает 404. Личная волна запускается без `seed`.


### Android application updates

`GET /app/latest.json` retains the historical `versionCode`, `versionName`, `notes`, `size`, `sha256`,
`url: /app/latest.apk` contract. Historical manifests are read with UTF-8 BOM support. `GET /app/latest.apk`
serves the current complete APK for first installs and old clients. New manifests can additionally contain `full`
(`url`, `size`, `sha256`) and `patches` entries (`baseVersionCode`, `baseSha256`, `format: bsdiff40-v1`,
`url`, `size`, `sha256`). The full APK and patches are addressed as
`/app/artifacts/apk-<sha256>.apk` and `/app/artifacts/patch-<sha256>.bsdiff`. These files are immutable;
the Hub checks paths and sizes when exposing metadata and verifies the file hash before download. Clients select
only a smaller patch with the exact installed base hash and version, then verify the reconstructed APK against `full`.
The metadata is optional: clients fall back to the historical full APK when absent.

## Security hardening: изменения контрактов

- **Новые/изменённые статусы:** `413` — превышен размер JSON/файла/обложки/изображения или квота; `415` — неверный `Content-Type`/формат; `422` — невалидный/просроченный кандидат, слишком большой батч, несогласованные `ref`/`uid`; `429` с `Retry-After` — rate limit (login/register/email/oidc/uploads/downloads/search/listen/prefetch/healthz/assistant); `403` — чужой Origin, не-администратор для деструктивных операций библиотеки, неверный `confirm_token`; `416` с `Content-Range: bytes */<size>` — некорректный `Range`.
- **Кандидаты загрузки:** в ответах поиска и элемента загрузки `Candidate` содержит подписанный `token`; `POST /api/downloads` принимает `items[].candidate_token` (новое поле) и/или сырой `candidate` только как селектор `provider`+`provider_id` (URL игнорируются, кандидат переразрешается сервером). Нераспознанный/просроченный кандидат — `422`. `RetryIn.url` принимает только URL известных провайдеров и публичные адреса.
- **Прослушивание:** `GET /api/listen/stream` не меняет состояние; добавлен `POST /api/listen/listened {"ref": "..."}`; прослушивание также фиксируется по play-событиям `start`/`finish` (`POST /api/plays/events`). `GET /api/system/soulseek?search=true` возвращает `400`; тестовый поиск — `POST /api/system/soulseek/search` (admin).
- **Auth:** access JWT содержит `fid`; старый access без `fid` → `401`, затем `POST /api/auth/refresh` выдаёт новый. Logout/revoke/смена пароля немедленно инвалидируют access. `POST /api/auth/password` отзывает все семьи, выпускает новую пару и устанавливает свежие cookies. `POST /api/auth/email/code` отвечает `200 {"resend_in": 60}` единообразно для существующего и свободного email (письмо существующему может не отправляться). Новые `429` для лимитов входа/регистрации/email/OIDC/смены пароля. Пароль ≥12 символов.
- **Библиотека:** деструктивные/курирующие endpoint'ы (`DELETE /api/library/tracks/{ref}`, `POST .../restore`, `.../albums/merge`, `.../tracks/move`, `.../artists/{uid}/merge`, `PUT .../albums/{ref}/cover`, `POST /api/uploads/commit` с `album.mode=existing`, ассистент `delete_library_tracks`) требуют администратора (`403` иначе) и пишут запись в `library_audit`. `PATCH` метаданных не изменён. `/healthz.capabilities` дополнен `library_admin_edit_v1`.
- **Ассистент:** все изменяющие инструменты возвращают proposal (`task_id`, `confirm_token`, `actions` — `{type, args, summary}`); до подтверждения мутаций нет. `POST /api/assistant/chat/{task_id}/confirm` исполняет только allowlist действий (≤20), перепроверяет владение/роль; `delete_library_tracks` только администратор. `POST .../dismiss` отменяет. Token/cost бюджеты и лимиты сообщений/изображений/истории — `429`/`400`/`413`.
- **Admin storage:** `/api/admin/storage/*` — только `is_admin` (`401`/`403`), `Cache-Control: no-store`, русские ошибки/`422`, same-origin для изменяющих запросов; blob content — только по `sha256` через `storage.backend()`, Range/`206`/`416`, потоково, `?download=true` → `attachment`; GC/purge/permanent-delete пишут `library_audit`. Схема БД не меняется. В `ADMIN_CSP` `media-src` заменён с `'none'` на `'self'`; внешние media по-прежнему запрещены.
- **Health/headers:** `GET /healthz` лёгкий (кэш статуса S3, rate limit), `HealthOut` совместим (добавлены capabilities). `/api/admin/*` и auth-ответы — `Cache-Control: no-store`. PWA/админка получают CSP и security-заголовки, HSTS при HTTPS. В production `/api/docs` и `/api/openapi.json` → `404` без `ENABLE_API_DOCS=true`.
- **Embedder:** `EMBEDDER_TOKEN` обязателен и требуется на всех endpoint'ах, включая `/healthz`; URL-режим ограничен allowlist/лимитами; `MEDIA_BLOB_TOKEN` только для точного Hub blob URL.
- **Совместимость:** имена cookies (`hm_session`, `hm_refresh`, `hm_device`), `/app/*` (Android-обновления), SSE и формат ошибок `{"detail": "..."}` сохранены; `library_admin_edit_v1` и `candidate_token` аддитивны.
