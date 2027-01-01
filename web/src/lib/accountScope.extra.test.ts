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

describe('accountScope reset hooks', () => {
  it('is safe to call repeatedly and keeps unrelated keys', () => {
    localStorage.setItem('unrelated', 'keep');
    sessionStorage.setItem('unrelated', 'keep');
    resetAccountState();
    resetAccountState();
    expect(localStorage.getItem('unrelated')).toBe('keep');
    expect(sessionStorage.getItem('unrelated')).toBe('keep');
  });
});
