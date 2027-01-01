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

import { resetAccountState } from './accountScope';

describe('accountScope', () => {
  beforeEach(() => {
    localStorage.clear();
    sessionStorage.clear();
  });

  it('clears per-account localStorage and sessionStorage keys', () => {
    localStorage.setItem('hm-play-event:1', 'x');
    localStorage.setItem('hm-open-play:tab', 'x');
    localStorage.setItem('hm-listen-session:x', 'x');
    localStorage.setItem('hm-listening-device', 'dev');
    localStorage.setItem('hm-wave-session:x', 'x');
    localStorage.setItem('hm-listen-volume', '0.5');
    sessionStorage.setItem('hm.chat.current', '5');
    resetAccountState();
    expect(localStorage.getItem('hm-play-event:1')).toBeNull();
    expect(localStorage.getItem('hm-open-play:tab')).toBeNull();
    expect(localStorage.getItem('hm-listen-session:x')).toBeNull();
    expect(localStorage.getItem('hm-listening-device')).toBeNull();
    expect(localStorage.getItem('hm-wave-session:x')).toBeNull();
    expect(sessionStorage.getItem('hm.chat.current')).toBeNull();
    expect(localStorage.getItem('hm-listen-volume')).toBe('0.5');
  });

  it('does not throw without indexedDB', () => {
    vi.stubGlobal('indexedDB', undefined);
    expect(() => resetAccountState()).not.toThrow();
    vi.unstubAllGlobals();
  });
});
