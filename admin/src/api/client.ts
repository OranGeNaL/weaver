import type {
  AdminSettingsHistoryOut,
  AdminSettingsOut,
  AdminSettingsRollbackIn,
  AdminSettingsUpdateIn,
  LoginIn,
  MeOut,
  OkOut,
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
  if (status === 403) return 'Нет доступа';
  if (status === 404) return 'Не найдено';
  if (status === 409) return 'Настройки уже изменены другим администратором, обновите страницу';
  if (status === 422) return 'Неверные данные';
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

async function refreshSession(): Promise<boolean> {
  try {
    const response = await fetch('/api/auth/refresh', {
      method: 'POST',
      headers: { Accept: 'application/json' },
      credentials: 'include',
    });
    return response.ok;
  } catch {
    return false;
  }
}

interface RequestOptions {
  body?: unknown;
  retried?: boolean;
}

export async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: 'application/json' };
  let body: BodyInit | undefined;
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(options.body);
  }
  const response = await fetch(path, { method, headers, body, credentials: 'include' });
  if (response.status === 401 && !options.retried && !NO_REFRESH.some((prefix) => path.startsWith(prefix))) {
    if (await refreshSession()) {
      return request<T>(method, path, { body: options.body, retried: true });
    }
  }
  if (!response.ok) throw await errorFromResponse(response);
  return (await response.json()) as T;
}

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
};

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error && error.message) return error.message;
  return 'Не удалось выполнить запрос';
}
