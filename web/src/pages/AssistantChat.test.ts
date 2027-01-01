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

import { buildChatHistory, legacyPlaylistIds, resetAssistant, setAssistantOwner } from './AssistantChat';

beforeEach(() => {
  vi.stubGlobal('sessionStorage', new MemoryStorage());
});

afterEach(() => {
  resetAssistant();
  vi.unstubAllGlobals();
});

describe('AssistantChat history', () => {
  it('sends only the latest 50 messages and keeps the current user turn', () => {
    const entries = Array.from({ length: 60 }, (_, i) => ({
      role: (i % 2 === 0 ? 'user' : 'assistant') as 'user' | 'assistant',
      content: `m${i}`,
    }));
    const history = buildChatHistory(entries, { role: 'user', content: 'latest' });
    expect(history).toHaveLength(50);
    expect(history[0].content).toBe('m11');
    expect(history[history.length - 1]).toEqual({ role: 'user', content: 'latest' });
  });

  it('drops error turns, appends done notes and clamps content to 5000 chars', () => {
    const history = buildChatHistory(
      [
        { role: 'assistant', content: 'ignored', error: true },
        { role: 'assistant', content: 'ok', done: ['добавлено'] },
        { role: 'assistant', content: 'x'.repeat(6000) },
      ],
      { role: 'user', content: 'hi' },
    );
    expect(history).toEqual([
      { role: 'assistant', content: 'ok\n\n[Сделано: добавлено]' },
      { role: 'assistant', content: 'x'.repeat(5000) },
      { role: 'user', content: 'hi' },
    ]);
  });

  it('clears chat keys when the account changes', () => {
    setAssistantOwner(1);
    sessionStorage.setItem('hm.chat.current:1', '10');
    sessionStorage.setItem('hm.chat.current:2', '20');
    setAssistantOwner(2);
    expect(sessionStorage.getItem('hm.chat.current:1')).toBeNull();
    expect(sessionStorage.getItem('hm.chat.current:2')).toBeNull();
    setAssistantOwner(null);
  });
});

describe('AssistantChat legacy delete_playlist proposals', () => {
  it('finishes bare playlist_id legacy actions, but leaves backend-executed playlist_ids alone', () => {
    expect(legacyPlaylistIds([{ type: 'delete_playlist', playlist_id: 'pl1', name: 'One' }])).toEqual(['pl1']);
    expect(legacyPlaylistIds([{ type: 'delete_playlist', playlist_ids: ['pl1', 'pl2'] }])).toEqual([]);
    expect(
      legacyPlaylistIds([{ type: 'delete_playlist', args: { playlist_ids: ['pl1'] } }, { type: 'star' }]),
    ).toEqual([]);
    expect(
      legacyPlaylistIds([
        { type: 'delete_playlist', playlist_id: 'pl1' },
        { type: 'delete_playlist', playlist_id: 'pl2' },
      ]),
    ).toEqual(['pl1', 'pl2']);
  });
});
