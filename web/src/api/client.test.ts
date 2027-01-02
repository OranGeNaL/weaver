import { afterEach, describe, expect, it, vi } from 'vitest';

import { ApiError, api, isMetered, listenStreamUrl, request } from './client';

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

describe('download deletion API', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('deletes one download item', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    });
    await expect(api.deleteDownload(42)).resolves.toEqual({ ok: true });
    expect(calls).toHaveLength(1);
    expect(calls[0].url).toBe('/api/downloads/items/42');
    expect(calls[0].init?.method).toBe('DELETE');
    expect(calls[0].init?.body).toBeUndefined();
  });

  it('clears finished downloads without a body and failed ones with scope', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      return new Response(JSON.stringify({ removed: 1 }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    });
    await expect(api.clearDownloads()).resolves.toEqual({ removed: 1 });
    await expect(api.clearDownloads('failed')).resolves.toEqual({ removed: 1 });
    expect(calls.map((x) => [x.url, x.init?.method])).toEqual([
      ['/api/downloads/clear', 'POST'],
      ['/api/downloads/clear', 'POST'],
    ]);
    expect(calls[0].init?.body).toBeUndefined();
    expect(calls[1].init?.body).toBe(JSON.stringify({ scope: 'failed' }));
    expect((calls[1].init?.headers as Record<string, string>)['Content-Type']).toBe('application/json');
  });
});
