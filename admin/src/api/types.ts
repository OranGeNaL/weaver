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

export interface AdminSettingOut {
  key: string;
  group: string;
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
