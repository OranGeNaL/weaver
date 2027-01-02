import type {
  AdminOidcProviderDeleteIn,
  AdminOidcProviderHistoryOut,
  AdminOidcProviderIn,
  AdminSettingsHistoryOut,
  AdminSettingsOut,
  AdminSettingsRollbackIn,
  AdminSettingsUpdateIn,
  AdminUserDetailOut,
  AdminUsersOut,
  InsightsListeningOut,
  InsightsMapOut,
  InsightsMixOut,
  InsightsMixRow,
  InsightsTasteOut,
  InsightsTasteTracksOut,
  InsightsWaveOut,
  InsightsWavesOut,
  InviteIn,
  InviteOut,
  HealthzOut,
  LoginIn,
  MeOut,
  OidcProvidersOut,
  OkOut,
  SoulseekStatusOut,
  SystemHealthOut,
  TasteModel,
} from './types';

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.status = status;
    this.name = 'ApiError';
  }
}

function detailToMessage(detail: unknown, status: number): string {
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => (item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : ''))
      .filter(Boolean);
    if (messages.length) return `Неверные данные: ${messages.join('; ')}`;
  }
  if (status === 401) return 'Требуется вход';
  if (status === 403) return 'Недостаточно прав для этого действия';
  if (status === 404) return 'Не найдено';
  if (status === 409) return 'Настройки уже изменены другим администратором, обновите страницу';
  if (status === 413) return 'Слишком большой запрос';
  if (status === 422) return 'Неверные данные';
  if (status === 429) return 'Слишком много запросов — подождите и попробуйте снова';
  if (status >= 500) return 'Ошибка сервера';
  return `Ошибка ${status}`;
}

async function errorFromResponse(response: Response): Promise<ApiError> {
  let detail: unknown;
  try {
    detail = ((await response.json()) as { detail?: unknown }).detail;
  } catch {
    /* not JSON */
  }
  return new ApiError(response.status, detailToMessage(detail, response.status));
}

const NO_REFRESH = ['/api/auth/login', '/api/auth/refresh', '/api/auth/logout'];

export const UNAUTHORIZED_EVENT = 'hm:admin-unauthorized';

async function refreshSession(): Promise<boolean> {
  try {
    const response = await fetch('/api/auth/refresh', {
      method: 'POST',
      headers: { Accept: 'application/json' },
      credentials: 'include',
      cache: 'no-store',
    });
    return response.ok;
  } catch {
    return false;
  }
}

interface RequestOptions {
  body?: unknown;
  retried?: boolean;
  signal?: AbortSignal;
}

export async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  let body: BodyInit | undefined;
  if (options.body !== undefined) {
    if (options.body instanceof FormData) {
      // the browser sets the multipart boundary itself
      body = options.body;
    } else {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.body);
    }
  }
  const response = await fetch(path, { method, headers, body, credentials: 'include', cache: 'no-store', signal: options.signal });
  if (response.status === 401 && !options.retried && !NO_REFRESH.some((prefix) => path.startsWith(prefix))) {
    if (await refreshSession()) {
      return request<T>(method, path, { body: options.body, retried: true, signal: options.signal });
    }
  }
  if (response.status === 401 && !NO_REFRESH.some((prefix) => path.startsWith(prefix))) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  }
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as T;
}

export function withQuery(path: string, params: Record<string, string | number | boolean | undefined | null>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') query.set(key, String(value));
  }
  const text = query.toString();
  return text ? `${path}?${text}` : path;
}

export const isAbort = (e: unknown) => e instanceof DOMException && e.name === 'AbortError';

export const api = {
  login: (body: LoginIn) => request<MeOut>('POST', '/api/auth/login', { body }),
  me: () => request<MeOut>('GET', '/api/auth/me'),
  logout: () => request<OkOut>('POST', '/api/auth/logout'),
  getSettings: () => request<AdminSettingsOut>('GET', '/api/admin/settings'),
  updateSettings: (body: AdminSettingsUpdateIn) =>
    request<AdminSettingsOut>('PUT', '/api/admin/settings', { body }),
  getHistory: (limit = 50, before?: number) => {
    const query = new URLSearchParams({ limit: String(limit) });
    if (before !== undefined) query.set('before', String(before));
    return request<AdminSettingsHistoryOut[]>('GET', `/api/admin/settings/history?${query.toString()}`);
  },
  rollback: (body: AdminSettingsRollbackIn) =>
    request<AdminSettingsOut>('POST', '/api/admin/settings/rollback', { body }),
  adminUsers: (signal?: AbortSignal) => request<AdminUsersOut>('GET', '/api/admin/users', { signal }),
  adminUser: (id: number, signal?: AbortSignal) => request<AdminUserDetailOut>('GET', `/api/admin/users/${id}`, { signal }),
  invites: () => request<InviteOut[]>('GET', '/api/admin/invites'),
  createInvite: (body: InviteIn) => request<InviteOut>('POST', '/api/admin/invites', { body }),
  deleteInvite: (id: number) => request<OkOut>('DELETE', `/api/admin/invites/${id}`),
  getUserListening: (id: number, params: { from?: string; to?: string } = {}) =>
    request<InsightsListeningOut>('GET', withQuery(`/api/admin/users/${id}/listening`, params)),
  getUserTaste: (id: number, model: TasteModel = 'v2') =>
    request<InsightsTasteOut>('GET', withQuery(`/api/admin/users/${id}/taste`, { model })),
  getUserTasteTracks: (
    id: number,
    params: { model?: TasteModel; filter?: string; q?: string; sort?: string; limit?: number; offset?: number } = {},
  ) => request<InsightsTasteTracksOut>('GET', withQuery(`/api/admin/users/${id}/taste/tracks`, params)),
  getUserMap: (
    id: number,
    params: { model?: TasteModel; basis?: string; mix?: string | number; wave?: string } = {},
  ) => request<InsightsMapOut>('GET', withQuery(`/api/admin/users/${id}/taste/map`, params)),
  getUserMixes: (id: number) => request<InsightsMixRow[]>('GET', withQuery(`/api/admin/users/${id}/mixes`, { limit: 30 })),
  getMix: (id: number) => request<InsightsMixOut>('GET', `/api/admin/mixes/${id}`),
  getUserWaves: (id: number, params: { limit?: number; offset?: number } = {}) =>
    request<InsightsWavesOut>('GET', withQuery(`/api/admin/users/${id}/waves`, params)),
  getWave: (sessionId: string) => request<InsightsWaveOut>('GET', `/api/admin/waves/${encodeURIComponent(sessionId)}`),
  getOidcProviders: () => request<OidcProvidersOut>('GET', '/api/admin/oidc/providers'),
  putOidcProvider: (name: string, body: AdminOidcProviderIn) =>
    request<OidcProvidersOut>('PUT', `/api/admin/oidc/providers/${encodeURIComponent(name)}`, { body }),
  deleteOidcProvider: (name: string, body: AdminOidcProviderDeleteIn) =>
    request<OidcProvidersOut>('DELETE', `/api/admin/oidc/providers/${encodeURIComponent(name)}`, { body }),
  getOidcHistory: (limit = 50, before?: number) =>
    request<AdminOidcProviderHistoryOut[]>(
      'GET',
      withQuery('/api/admin/oidc/providers/history', { limit, before }),
    ),
  soulseekStatus: (search = false, signal?: AbortSignal) =>
    search
      ? request<SoulseekStatusOut>('POST', '/api/system/soulseek/search', { body: {}, signal })
      : request<SoulseekStatusOut>('GET', '/api/system/soulseek', { signal }),
  health: () => request<SystemHealthOut>('GET', '/api/system/health'),
  healthz: () => request<HealthzOut>('GET', '/healthz'),
  rebuildMix: () => request<{ queued: boolean }>('POST', '/api/mixes/rebuild', { body: {} }),
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) return error.message;
  return 'Не удалось выполнить запрос';
}
