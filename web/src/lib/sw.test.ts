import { describe, expect, it } from 'vitest';

import swSource from '../../public/sw.js?raw';

type SwRequest = { url: string; method: string; mode: string; headers: Headers };
type SwEvent = { request: SwRequest; respondWith: (response: Response | Promise<Response>) => void };

class FakeCache {
  readonly entries = new Map<string, Response>();

  private key(req: string | { url: string }): string {
    const raw = typeof req === 'string' ? req : req.url;
    return new URL(raw, 'https://hub.test').pathname;
  }

  async addAll(urls: string[]): Promise<void> {
    for (const url of urls) {
      this.entries.set(
        this.key(url),
        new Response('<html>shell</html>', { status: 200, headers: { 'content-type': 'text/html' } }),
      );
    }
  }

  async put(req: string | { url: string }, res: Response): Promise<void> {
    this.entries.set(this.key(req), res.clone());
  }

  async match(req: string | { url: string }): Promise<Response | undefined> {
    return this.entries.get(this.key(req))?.clone();
  }
}

function loadSw() {
  const listeners: Record<string, (event: never) => void> = {};
  const stores = new Map<string, FakeCache>();
  const fetchCalls: string[] = [];
  let offline = false;

  const fetchMock = async (req: { url: string }) => {
    fetchCalls.push(req.url);
    if (offline) throw new TypeError('offline');
    return new Response('<html>shell</html>', { status: 200, headers: { 'content-type': 'text/html' } });
  };
  const caches = {
    open: async (name: string) => {
      let cache = stores.get(name);
      if (!cache) {
        cache = new FakeCache();
        stores.set(name, cache);
      }
      return cache;
    },
    keys: async () => [...stores.keys()],
    delete: async (name: string) => stores.delete(name),
  };
  const self = {
    location: { origin: 'https://hub.test' },
    addEventListener: (type: string, handler: (event: never) => void) => {
      listeners[type] = handler;
    },
    skipWaiting: async () => undefined,
    clients: { claim: async () => undefined },
  };

  const shareWrites: Array<{ key: string; value: unknown }> = [];
  const indexedDB = {
    open: () => {
      const request: {
        result?: { createObjectStore: () => void; transaction: () => unknown; close: () => void };
        onupgradeneeded?: () => void;
        onsuccess?: () => void;
        onerror?: () => void;
      } = {};
      queueMicrotask(() => {
        const db = {
          createObjectStore: () => undefined,
          close: () => undefined,
          transaction: () => {
            const tx: { oncomplete?: () => void; onerror?: () => void; objectStore: () => unknown } = {
              objectStore: () => ({
                put: (value: unknown, key: string) => {
                  shareWrites.push({ key, value });
                  queueMicrotask(() => tx.oncomplete?.());
                  return {};
                },
              }),
            };
            return tx;
          },
        };
        request.result = db;
        request.onupgradeneeded?.();
        request.onsuccess?.();
      });
      return request;
    },
  };

  const run = new Function('self', 'caches', 'fetch', 'indexedDB', swSource) as (
    swSelf: typeof self,
    swCaches: typeof caches,
    swFetch: typeof fetchMock,
    swIndexedDB: typeof indexedDB,
  ) => void;
  run(self, caches, fetchMock, indexedDB);

  async function navigate(url: string): Promise<Response | undefined> {
    let responded: Response | Promise<Response> | undefined;
    const request: SwRequest = { url, method: 'GET', mode: 'navigate', headers: new Headers() };
    const event: SwEvent = {
      request,
      respondWith: (response) => {
        responded = response;
      },
    };
    listeners.fetch(event as never);
    return responded === undefined ? undefined : await responded;
  }

  async function share(headers: Record<string, string>, form: FormData): Promise<Response | undefined> {
    let responded: Response | Promise<Response> | undefined;
    const request = new Request('https://hub.test/share-target', { method: 'POST', headers, body: form });
    const event: SwEvent = {
      request: request as unknown as SwRequest,
      respondWith: (response) => {
        responded = response;
      },
    };
    listeners.fetch(event as never);
    return responded === undefined ? undefined : await responded;
  }

  return {
    listeners,
    stores,
    fetchCalls,
    shareWrites,
    navigate,
    share,
    setOffline: (value: boolean) => {
      offline = value;
    },
  };
}

describe('PWA service worker', () => {
  it('never intercepts or caches /admin and /admin/*', async () => {
    const sw = loadSw();
    for (const path of ['/admin', '/admin/', '/admin/settings', '/admin/assets/main.js']) {
      expect(await sw.navigate(`https://hub.test${path}`)).toBeUndefined();
    }
    expect(sw.fetchCalls).toEqual([]);
    expect(sw.stores.size).toBe(0);
  });

  it('keeps offline navigation of the PWA shell and ignores admin offline', async () => {
    const sw = loadSw();
    const online = await sw.navigate('https://hub.test/library');
    expect(await online?.text()).toContain('shell');
    expect(sw.stores.get('hm-shell-__BUILD_ID__')?.entries.has('/')).toBe(true);

    sw.setOffline(true);
    expect(await sw.navigate('https://hub.test/admin/settings')).toBeUndefined();
    const cached = await sw.navigate('https://hub.test/other/route');
    expect(await cached?.text()).toContain('shell');
    expect(sw.fetchCalls).toEqual(['https://hub.test/library', 'https://hub.test/other/route']);
  });

  it('does not precache admin routes in the install shell', async () => {
    const sw = loadSw();
    let installed: Promise<unknown> | undefined;
    sw.listeners.install({
      waitUntil: (promise: Promise<unknown>) => {
        installed = promise;
      },
    } as never);
    await installed;
    const shell = sw.stores.get('hm-shell-__BUILD_ID__');
    expect(shell?.entries.has('/')).toBe(true);
    expect([...(shell?.entries.keys() ?? [])].filter((path) => path === '/admin' || path.startsWith('/admin/'))).toEqual(
      [],
    );
  });

  it('rejects cross-site and unverifiable share-target requests', async () => {
    const sw = loadSw();
    const makeForm = () => {
      const form = new FormData();
      form.set('title', 'hi');
      return form;
    };
    expect((await sw.share({ 'sec-fetch-site': 'cross-site' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({ 'sec-fetch-site': 'cross-site', origin: 'https://hub.test' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({ origin: 'https://evil.test' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({ referer: 'https://evil.test/page' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({}, makeForm()))?.status).toBe(403);
    expect((await sw.share({ origin: 'null' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({ origin: 'null', 'sec-fetch-site': 'same-site' }, makeForm()))?.status).toBe(403);
    expect((await sw.share({ 'sec-fetch-site': 'same-site' }, makeForm()))?.status).toBe(403);
    expect(sw.shareWrites).toEqual([]);
  });

  it('accepts same-origin share-target requests (including Android opaque Origin) and rejects oversized payloads', async () => {
    const sw = loadSw();
    const form = new FormData();
    form.set('title', 'same');
    const res = await sw.share({ 'sec-fetch-site': 'same-origin', origin: 'https://hub.test' }, form);
    expect(res?.status).toBe(303);
    expect(sw.shareWrites.length).toBe(1);

    const android = new FormData();
    android.set('title', 'android');
    const androidRes = await sw.share({ 'sec-fetch-site': 'same-origin', origin: 'null' }, android);
    expect(androidRes?.status).toBe(303);
    expect(sw.shareWrites.length).toBe(2);

    const refererForm = new FormData();
    refererForm.set('title', 'referer');
    expect((await sw.share({ referer: 'https://hub.test/share' }, refererForm))?.status).toBe(303);
    const sameSiteReferer = new FormData();
    sameSiteReferer.set('title', 'same-site-referer');
    expect(
      (await sw.share({ referer: 'https://hub.test/share', 'sec-fetch-site': 'same-site' }, sameSiteReferer))?.status,
    ).toBe(303);
    const sameSiteForm = new FormData();
    sameSiteForm.set('title', 'same-site');
    // `same-site` without Origin/Referer is a sibling subdomain, not proven same-origin.
    expect((await sw.share({ 'sec-fetch-site': 'same-site' }, sameSiteForm))?.status).toBe(403);
    const sameSiteWithOrigin = await sw.share(
      { 'sec-fetch-site': 'same-site', origin: 'https://hub.test' },
      sameSiteForm,
    );
    expect(sameSiteWithOrigin?.status).toBe(303);

    const big = new FormData();
    big.set('title', 'x'.repeat(20000));
    const rejected = await sw.share({ 'sec-fetch-site': 'same-origin' }, big);
    expect(rejected?.status).toBe(413);
  });
});
