export type Applies = 'runtime' | 'restart';
export type SettingSource = 'default' | 'config' | 'override';
export type HistoryAction = 'set' | 'reset' | 'rollback';

export interface MeOut {
  id: number;
  username: string;
  is_admin: boolean;
  must_change_password: boolean;
  public_hub_url?: string;
}

export interface LoginIn {
  username: string;
  password: string;
}

export interface AdminSectionOut {
  id: string;
  title: string;
}

export interface AdminSettingOut {
  key: string;
  group: string;
  section: string;
  title: string;
  description: string;
  value: unknown;
  default_value: unknown;
  config_value: unknown;
  source: SettingSource;
  applies: Applies;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AdminSettingsOut {
  revision: number;
  sections: AdminSectionOut[];
  settings: AdminSettingOut[];
}

export interface AdminSettingsUpdateIn {
  revision: number;
  changes: Record<string, unknown>;
  comment?: string | null;
}

export interface AdminSettingsRollbackIn {
  revision: number;
  to_revision: number;
  comment?: string | null;
}

export interface AdminSettingsChangeOut {
  key: string;
  old_value: unknown;
  new_value: unknown;
}

export interface AdminSettingsActorOut {
  id: number | null;
  username: string;
}

export interface AdminSettingsHistoryOut {
  revision: number;
  created_at: string;
  action: HistoryAction;
  changes: AdminSettingsChangeOut[];
  actor: AdminSettingsActorOut;
  comment: string | null;
}

export interface OkOut {
  ok: boolean;
}


// --- admin users and invites -----------------------------------------------------------------

export interface InviteIn {
  note: string;
  days?: number | null;
}

export interface InviteOut {
  id: number;
  code: string;
  note: string;
  status: 'active' | 'used' | 'expired';
  created_at: string;
  expires_at: string;
  used_at: string | null;
  used_by: string | null;
}

export interface AdminUserOut {
  id: number | null;
  username: string;
  name: string;
  is_admin: boolean;
  in_hub: boolean;
  created_at: string | null;
  last_seen_at: string | null;
  google_email: string | null;
  email?: string | null;
  invite_note: string | null;
  ai_cost_usd: number;
  ai_cost_30d_usd: number;
  ai_requests: number;
  ai_last_at: string | null;
  downloads_done: number;
  downloads_failed: number;
  downloads_active: number;
  tracks_added: number;
  uploads: number;
  starred_songs: number | null;
  playlists: number | null;
}

export interface AdminUsersOut {
  users: AdminUserOut[];
  ai_cost_usd: number;
  ai_cost_30d_usd: number;
  library_tracks: number;
}

export interface AdminUserDetailOut extends AdminUserOut {
  ai_months: Array<{ month: string; cost_usd: number; requests: number }>;
  ai_recent: Array<{ kind: string; tokens_in: number; tokens_out: number; cost_usd: number; created_at: string }>;
  recent_downloads: Array<{ artist: string; title: string; status: string; created_at: string }>;
}

// --- admin insights (read-only) ---------------------------------------------------------------

export type TasteModel = 'v1' | 'v2';
export type MapLayer = 'profile' | 'mix' | 'wave';

export interface InsightsName {
  key: string | null;
  ref: string | null;
  uid: string | null;
  artist: string;
  title: string;
  owned: boolean;
}

export interface Period {
  from: string;
  to: string;
  timezone: string;
}

export interface InsightsListeningOut {
  user_id: number;
  period: Period;
  totals: Record<string, number>;
  by_day: Array<{ date: string; heard: number; listened_ms: number; by_source: Record<string, number> }>;
  by_source: Array<{ source: string; launches: number; starts: number; heard: number; finished: number; early_skips: number; listened_ms: number }>;
  heatmap: number[][];
  clients: Array<{ client: string; devices: number; starts: number; heard: number; last_at: string | null }>;
  top_tracks: Array<InsightsName & { heard: number; listened_ms: number }>;
  top_artists: Array<{ artist: string; heard: number; tracks: number }>;
  discoveries: Array<InsightsName & { first_heard_at: string; source: string }>;
  recommendations: Record<string, unknown>;
  quality: Record<string, unknown>;
}

export interface TasteFacet {
  id: string;
  weight: number;
  artists: string[];
  size: number;
  top_members: Array<InsightsName & { key: string; s: number }>;
}

export interface InsightsTasteOut {
  user_id: number;
  model: TasteModel;
  model_note: string | null;
  now: string;
  timezone: string;
  evidence: number;
  maturity: number | null;
  active_units: number | null;
  active_days: number | null;
  counts: Record<string, number>;
  facets: TasteFacet[] | null;
  embedder: unknown;
  seeds_today: Array<InsightsName & { key: string; s: number; facet_id: string | null }>;
  onboarding_reserve: number;
  onboarding_artists: Array<{ ref: string; name: string }>;
  seeds_note: string;
  top_artists: Array<{ key: string; name: string; score: number; listens: number; liked: boolean; disliked: boolean }>;
  limitations: string[];
}

export interface TasteTrackRow extends InsightsName {
  s: number;
  p: number;
  sat_p: number;
  n: number;
  liked: boolean;
  disliked: boolean;
  downloaded: boolean;
  album_liked: boolean;
  heard30: boolean;
  familiar: boolean;
  seed_eligible: boolean;
  last_heard: string | null;
  last_positive: string | null;
  positive_age: number | null;
  plays: number;
  early_skips: number;
  facet_id: string | null;
}

export interface InsightsTasteTracksOut {
  model: TasteModel;
  now: string;
  embedder: unknown;
  total: number;
  offset: number;
  rows: TasteTrackRow[];
}

export interface MapFacet {
  id: string;
  weight: number;
  artists: string[];
  x: number;
  y: number;
  fx: number;
  fy: number;
  color_index: number;
}

export interface MapPoint {
  key: string;
  artist: string;
  title: string;
  layers: MapLayer[];
  x: number;
  y: number;
  fx: number;
  fy: number;
  s: number | null;
  p: number | null;
  n: number | null;
  facet_id: string | null;
  facet_cos: number[];
  seed: boolean;
  liked: boolean;
  disliked: boolean;
  negative: boolean;
  familiar: boolean | null;
  generator: string | null;
  generator_title: string | null;
  mix_position: number | null;
  wave_position: number | null;
  outcome: string | null;
}

export interface InsightsMapOut {
  available: boolean;
  reason: string | null;
  space_id: string | null;
  basis: 'global' | 'user';
  explained: number[];
  facets: MapFacet[];
  points: MapPoint[];
  missing: Array<{ key: string; artist: string; title: string; layers: string[] }>;
  truncated: boolean;
  mix_id: number | null;
  wave_id: string | null;
  layout_note: string;
}

export interface InsightsMixRow {
  id: number;
  created_at: string;
  closed_at: string | null;
  status: string;
  title: string;
  mode: string;
  mode_title: string;
  taste_model: string | null;
  size: number;
  downloaded: number;
  launches: number;
  started: number;
  heard: number;
  finished: number;
  early_skips: number;
  likes: number;
  dislikes: number;
  top_generators: Array<{ generator: string; title: string; songs: number }>;
}

export interface InsightsMixOut extends InsightsMixRow {
  description: string;
  playlist_uid: string | null;
  funnel: Record<string, unknown>;
  seeds: Array<InsightsName & { key: string; facet_id: string | null }>;
  seed_labels: string[] | null;
  facets: Array<{ id: string; weight: number; artists: string[]; size: number }> | null;
  maturity: number | null;
  embedder: unknown;
  build_seconds: number | null;
  items: Array<InsightsName & Record<string, unknown>>;
  launch_list: Array<Record<string, unknown>>;
  artists: number;
}

export interface InsightsWaveRow {
  session_id: string;
  created_at: string;
  last_activity_at: string;
  origin: string | null;
  client: string | null;
  restart_of: string | null;
  restart: boolean;
  seed_kind: string;
  seed: { title: string | null; artist: string | null; ref: string | null; uid: string | null; artist_ref: string | null; artist_uid: string | null } | null;
  mode: string | null;
  taste_model: string | null;
  next_calls: number | null;
  handed: number | null;
  tracks_started: number;
  started: number;
  heard: number;
  finished: number;
  early_skips: number;
  late_skips: number;
  likes: number;
  dislikes: number;
  listened_ms: number;
  downloads: number | null;
  cleared: boolean;
  reconstructed: boolean;
}

export interface InsightsWavesOut {
  total: number;
  offset: number;
  rows: InsightsWaveRow[];
  launches: number;
  restarts: number;
  by_origin: Record<string, number>;
  by_seed_kind: Record<string, number>;
}

export interface InsightsWaveOut extends InsightsWaveRow {
  gens: Record<string, { tracks?: number; seconds?: number; error?: string | null; off?: boolean; title: string }>;
  seeds_used: string[] | null;
  items: Array<InsightsName & Record<string, unknown>>;
  events: Array<{ ts: string; kind: string; track: InsightsName; position_s: number | null; client: string | null }>;
}

// --- admin OIDC providers ---------------------------------------------------------------------

export interface AdminOidcProviderOut {
  name: string;
  title: string;
  issuer: string;
  client_id: string;
  scopes: string[];
  enabled: boolean;
  discovery_url: string;
  has_secret: boolean;
  source: 'config' | 'override';
  valid: boolean;
  error: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface OidcProvidersOut {
  revision: number;
  providers: AdminOidcProviderOut[];
}

export interface AdminOidcProviderIn {
  revision: number;
  title?: string | null;
  issuer: string;
  client_id: string;
  scopes?: string[] | null;
  enabled?: boolean;
  discovery_url?: string | null;
  client_secret?: string | null;
  clear_secret?: boolean;
  comment?: string | null;
}

export interface AdminOidcProviderDeleteIn {
  revision: number;
  comment?: string | null;
}

export interface AdminOidcProviderHistoryOut {
  revision: number;
  created_at: string;
  action: 'create' | 'update' | 'delete';
  provider_name: string;
  changes: Record<string, unknown>;
  secret_action: 'set' | 'cleared' | 'kept';
  actor: AdminSettingsActorOut;
  comment: string | null;
}


// --- diagnostics ------------------------------------------------------------------------------

export interface SoulseekStatusOut {
  state: 'disabled' | 'unreachable' | 'auth_error' | 'connecting' | 'disconnected' | 'ready';
  search_matches: number | null;
  search_error: boolean;
}

export interface HealthzOut {
  ok: boolean;
  version?: string;
  capabilities?: string[];
  storage?: Record<string, unknown>;
  providers?: Record<string, unknown>;
  today?: string | null;
}

export interface SystemHealthOut extends HealthzOut {
  storage: Record<string, unknown>;
  providers: Record<string, unknown>;
  catalog?: Record<string, unknown>;
  web_build?: string | null;
}
