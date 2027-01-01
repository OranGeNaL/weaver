import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage implements Storage {
  private readonly m = new Map<string, string>();
  get length(): number { return this.m.size; }
  clear(): void { this.m.clear(); }
  getItem(k: string): string | null { return this.m.get(k) ?? null; }
  key(i: number): string | null { return [...this.m.keys()][i] ?? null; }
  removeItem(k: string): void { this.m.delete(k); }
  setItem(k: string, v: string): void { this.m.set(k, String(v)); }
}

import { resetAccountState } from './accountScope';

beforeEach(() => {
  vi.stubGlobal('localStorage', new MemoryStorage());
  vi.stubGlobal('sessionStorage', new MemoryStorage());
  vi.stubGlobal('setInterval', () => 0);
  const noop = () => undefined;
  vi.stubGlobal('window', { addEventListener: noop, removeEventListener: noop, location: { href: 'https://hub.test/#/', hash: '#/' } });
  vi.stubGlobal('document', { addEventListener: noop, removeEventListener: noop, visibilityState: 'visible' });
  vi.stubGlobal('navigator', { locks: undefined });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('accountScope awaited resets', () => {
  it('invalidates the GET cache and clears the share IndexedDB', async () => {
    const deletes: string[] = [];
    vi.stubGlobal('indexedDB', {
      deleteDatabase: (name: string) => {
        deletes.push(name);
        const req: { onsuccess?: () => void; onerror?: () => void } = {};
        queueMicrotask(() => req.onsuccess?.());
        return req;
      },
    });
    let calls = 0;
    vi.stubGlobal('fetch', async () => {
      calls += 1;
      return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'content-type': 'application/json' } });
    });
    const client = await import('../api/client');
    await client.cachedGet('/api/test-cache');
    expect(client.peekCache('/api/test-cache')).toEqual({ ok: true });
    await resetAccountState();
    expect(client.peekCache('/api/test-cache')).toBeUndefined();
    await client.cachedGet('/api/test-cache');
    expect(calls).toBe(2);
    expect(deletes).toEqual(['weaver-share']);
  });

  it('resets stars/dislikes and clears chat keys and localStorage keys', async () => {
    const stars = await import('./stars');
    const dislikes = await import('./dislikes');
    stars.markLikePending('dz:1');
    expect(stars.isLiked({ targetType: 'track', ref: 'dz:1' })).toBe(true);
    localStorage.setItem('hm-play-event:1', 'x');
    localStorage.setItem('hm-listen-volume', '0.5');
    sessionStorage.setItem('hm.chat.current:7', '42');
    sessionStorage.setItem('hm-listening-tab', 'tab');
    await resetAccountState();
    expect(stars.isLiked({ targetType: 'track', ref: 'dz:1' })).toBe(false);
    expect(dislikes.isDisliked({ ref: 'dz:1' })).toBe(false);
    expect(localStorage.getItem('hm-play-event:1')).toBeNull();
    expect(localStorage.getItem('hm-listen-volume')).toBe('0.5');
    expect(sessionStorage.getItem('hm.chat.current:7')).toBeNull();
    expect(sessionStorage.getItem('hm-listening-tab')).toBeNull();
  });
});
