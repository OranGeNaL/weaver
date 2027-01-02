import { describe, expect, it } from 'vitest';
import { parseHash, sectionOf, shouldHistoryBack } from './router';

describe('sectionOf', () => {
  it('groups catalog routes', () => {
    for (const p of ['/search', '/search?q=jazz', '/artist/dz:1', '/album/dz:1', '/mix/7', '/taste']) {
      expect(sectionOf(p)).toBe('catalog');
    }
  });

  it('groups downloads, library, assistant, import, upload, more, share, home and player', () => {
    expect(sectionOf('/downloads')).toBe('downloads');
    expect(sectionOf('/downloads/123')).toBe('downloads');
    expect(sectionOf('/library')).toBe('library');
    expect(sectionOf('/library?q=rock')).toBe('library');
    expect(sectionOf('/library/album/5')).toBe('library');
    expect(sectionOf('/liked')).toBe('library');
    expect(sectionOf('/artists')).toBe('library');
    expect(sectionOf('/lib/album/5')).toBe('library');
    expect(sectionOf('/lib/artist/5')).toBe('library');
    expect(sectionOf('/playlists')).toBe('library');
    expect(sectionOf('/playlist/5')).toBe('library');
    expect(sectionOf('/assistant')).toBe('assistant');
    expect(sectionOf('/assistant?chat=3')).toBe('assistant');
    expect(sectionOf('/assistant/12')).toBe('assistant');
    expect(sectionOf('/assistant/chats')).toBe('assistant');
    // admin lives in the separate /admin/ panel: these routes are unknown in the PWA
    expect(sectionOf('/admin')).toBe('other');
    expect(sectionOf('/admin/user/3?tab=taste')).toBe('other');
    expect(sectionOf('/admin/mix/4')).toBe('other');
    expect(sectionOf('/admin/wave/s1')).toBe('other');
    expect(sectionOf('/import')).toBe('import');
    expect(sectionOf('/import/9/items?c=2')).toBe('import');
    expect(sectionOf('/upload')).toBe('upload');
    expect(sectionOf('/more')).toBe('more');
    expect(sectionOf('/password')).toBe('more');
    expect(sectionOf('/share')).toBe('share');
    expect(sectionOf('/home')).toBe('home');
    expect(sectionOf('/player')).toBe('player');
    expect(sectionOf('/')).toBe('other');
    expect(sectionOf('/unknown')).toBe('other');
  });
});

describe('shouldHistoryBack', () => {
  it('uses history when the previous in-app entry is in the same section', () => {
    expect(
      shouldHistoryBack('/library/album/5', { idx: 3, from: '/library', fromSection: 'library' }),
    ).toBe(true);
    expect(
      shouldHistoryBack('/artist/dz:2?x=1', { idx: 5, from: '/album/dz:1?q=y', fromSection: 'catalog' }),
    ).toBe(true);
    expect(
      shouldHistoryBack('/library/album/4', { idx: 7, from: '/library', fromSection: 'library' }),
    ).toBe(true);
  });

  it('falls back when the previous in-app entry is in another section', () => {
    expect(
      shouldHistoryBack('/downloads/123', { idx: 4, from: '/search?q=x', fromSection: 'catalog' }),
    ).toBe(false);
    expect(
      shouldHistoryBack('/library/album/5', { idx: 2, from: '/search', fromSection: 'catalog' }),
    ).toBe(false);
    expect(
      shouldHistoryBack('/share', { idx: 2, from: '/upload', fromSection: 'upload' }),
    ).toBe(false);
  });

  it('falls back for a deep link without state or with idx = 0', () => {
    expect(shouldHistoryBack('/downloads/123', null)).toBe(false);
    expect(shouldHistoryBack('/downloads/123', {})).toBe(false);
    expect(shouldHistoryBack('/downloads/123', { idx: 0 })).toBe(false);
    expect(shouldHistoryBack('/search', { idx: 0, from: '/search', fromSection: 'catalog' })).toBe(false);
  });

  it('falls back for legacy state without `from`', () => {
    expect(shouldHistoryBack('/library/album/5', { idx: 3 })).toBe(false);
  });

  it('derives the previous section from `from` for legacy state without `fromSection`', () => {
    expect(shouldHistoryBack('/library/album/5', { idx: 2, from: '/library' })).toBe(true);
    expect(shouldHistoryBack('/library/album/5', { idx: 2, from: '/search' })).toBe(false);
    expect(shouldHistoryBack('/library/album/5', { idx: 2, from: '/search?q=a' })).toBe(false);
  });

  it('treats a query-only replace/redirect chain as the same route section', () => {
    // Search/Library sync their query with replaceState, which keeps `from`/`fromSection`.
    expect(
      shouldHistoryBack('/library/album/5?tab=taste', { idx: 4, from: '/library', fromSection: 'library' }),
    ).toBe(true);
    // parseHash accepts both a plain route and a hash string.
    expect(parseHash('#/search?q=x').full).toBe('/search?q=x');
    expect(sectionOf(parseHash('#/search?q=x').path)).toBe('catalog');
  });
});
