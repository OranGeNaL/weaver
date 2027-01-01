import { beforeEach, describe, expect, it, vi } from 'vitest';

class MemoryStorage implements Storage {
  private readonly m = new Map<string, string>();
  get length(): number { return this.m.size; }
  clear(): void { this.m.clear(); }
  getItem(k: string): string | null { return this.m.get(k) ?? null; }
  key(i: number): string | null { return [...this.m.keys()][i] ?? null; }
  removeItem(k: string): void { this.m.delete(k); }
  setItem(k: string, v: string): void { this.m.set(k, String(v)); }
}
beforeEach(() => {
  vi.stubGlobal('localStorage', new MemoryStorage());
  vi.stubGlobal('sessionStorage', new MemoryStorage());
});

import { clearShareDb, resetAccountState } from './accountScope';

describe('accountScope', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('clears per-account localStorage and sessionStorage keys', async () => {
    localStorage.setItem('hm-play-event:1', 'x');
    localStorage.setItem('hm-open-play:tab', 'x');
    localStorage.setItem('hm-listen-session:x', 'x');
    localStorage.setItem('hm-listening-device', 'dev');
    localStorage.setItem('hm-wave-session:x', 'x');
    localStorage.setItem('hm-listen-volume', '0.5');
    sessionStorage.setItem('hm.chat.current', '5');
    await resetAccountState();
    expect(localStorage.getItem('hm-play-event:1')).toBeNull();
    expect(localStorage.getItem('hm-open-play:tab')).toBeNull();
    expect(localStorage.getItem('hm-listen-session:x')).toBeNull();
    expect(localStorage.getItem('hm-listening-device')).toBeNull();
    expect(localStorage.getItem('hm-wave-session:x')).toBeNull();
    expect(sessionStorage.getItem('hm.chat.current')).toBeNull();
    expect(localStorage.getItem('hm-listen-volume')).toBe('0.5');
  });

  it('does not throw without indexedDB', async () => {
    vi.stubGlobal('indexedDB', undefined);
    await expect(resetAccountState()).resolves.toBeUndefined();
    vi.unstubAllGlobals();
  });

  it('waits for a blocked IndexedDB delete instead of resolving early', async () => {
    let request: { onsuccess?: () => void; onerror?: () => void; onblocked?: () => void } | undefined;
    vi.stubGlobal('indexedDB', {
      deleteDatabase: (name: string) => {
        expect(name).toBe('weaver-share');
        request = {};
        return request;
      },
    });
    let settled = false;
    const deleting = clearShareDb().then(() => {
      settled = true;
    });
    await Promise.resolve();
    request?.onblocked?.();
    await Promise.resolve();
    expect(settled).toBe(false);
    request?.onsuccess?.();
    await deleting;
    expect(settled).toBe(true);
    vi.unstubAllGlobals();
  });

});
