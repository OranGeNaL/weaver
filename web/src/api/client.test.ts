import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, isMetered, listenStreamUrl, request } from './client';

/** `q=mobile` (design §7, task 3.3): a metered or 2G/3G network asks the Hub for the light variant; a fast or unknown
 * network sends no `q` at all. */
describe('listenStreamUrl', () => {
  it('sends no q on a fast or unknown network', () => {
    expect(listenStreamUrl('lib:t-uid', undefined)).toBe('/api/listen/stream?ref=lib%3At-uid');
    expect(listenStreamUrl('lib:t-uid', {})).toBe('/api/listen/stream?ref=lib%3At-uid');
    expect(listenStreamUrl('dz:100', { effectiveType: '4g' })).toBe('/api/listen/stream?ref=dz%3A100');
  });

  it('asks for the mobile variant on saveData and 2G/3G', () => {
    expect(listenStreamUrl('lib:t-uid', { saveData: true })).toBe('/api/listen/stream?ref=lib%3At-uid&q=mobile');
    expect(listenStreamUrl('dz:100', { effectiveType: '3g' })).toBe('/api/listen/stream?ref=dz%3A100&q=mobile');
    expect(listenStreamUrl('dz:100', { effectiveType: '2g' })).toBe('/api/listen/stream?ref=dz%3A100&q=mobile');
  });

  it('reads the metered flag alone', () => {
    expect(isMetered(null)).toBe(false);
    expect(isMetered({ saveData: false, effectiveType: '4g' })).toBe(false);
    expect(isMetered({ saveData: true })).toBe(true);
  });
});

describe('API error messages', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('maps 413/429/403/409/422 when the server sends no detail', async () => {
    for (const [status, expected] of [
      [413, 'Слишком большой запрос или файл'],
      [429, 'Слишком много запросов — подождите и попробуйте снова'],
      [403, 'Недостаточно прав для этого действия'],
      [409, 'Состояние уже изменилось — обновите данные и повторите'],
      [422, 'Неверные данные'],
    ] as const) {
      vi.stubGlobal('fetch', async () => new Response('nope', { status }));
      await expect(request('GET', `/api/status-${status}`)).rejects.toMatchObject({
        status,
        message: expected,
      });
      await expect(request('GET', `/api/status-${status}`)).rejects.toBeInstanceOf(ApiError);
    }
  });
});
