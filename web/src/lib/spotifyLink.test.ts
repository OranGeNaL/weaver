import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SpotifyLinkOut, SpotifyLinkTrackOut } from '../api/types';
import { api } from '../api/client';
import {
  SPOTIFY_DOWNLOAD_LIMIT,
  spotifyDownloadPayload,
  spotifySearchQuery,
  spotifySlicedNotice,
  spotifyTruncatedNotice,
} from './spotifyLink';
import { canSyncSpotifyImport, initialPicked, reconcilePicked, syncDiffNotice } from './importSync';
import type { ImportCollectionOut } from '../api/types';

function track(i: number): SpotifyLinkTrackOut {
  return {
    artist: `Artist ${i}`,
    title: `Title ${i}`,
    album: null,
    duration_s: 200,
    explicit: false,
    spotify_uri: `spotify:track:${String(i).padStart(22, '0')}`,
  };
}

function playlist(n: number, extra: Partial<SpotifyLinkOut> = {}): SpotifyLinkOut {
  return {
    kind: 'playlist',
    title: 'Big playlist',
    artists: ['Owner'],
    cover_url: null,
    release_date: null,
    explicit: false,
    tracks: Array.from({ length: n }, (_, i) => track(i)),
    track_count: n,
    truncated: false,
    source: 'spotify',
    ...extra,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('SpotifyLinkResult payload', () => {
  it('builds track and album download items and the catalog query', () => {
    const album: SpotifyLinkOut = {
      kind: 'album',
      title: 'Discovery',
      artists: ['Daft Punk'],
      tracks: [{ artist: 'Daft Punk', title: 'One More Time', album: 'Discovery', duration_s: 320, explicit: false, spotify_uri: 'spotify:track:x' }],
      track_count: 1,
      truncated: false,
      explicit: false,
      source: 'spotify',
    };
    const payload = spotifyDownloadPayload(album);
    expect(payload).toMatchObject({ total: 1, sliced: false });
    expect(payload.items[0]).toEqual({
      artist: 'Daft Punk',
      title: 'One More Time',
      duration_s: 320,
      explicit: false,
      album: 'Discovery',
    });
    expect(spotifySearchQuery(album)).toBe('Daft Punk Discovery');

    const trackLink: SpotifyLinkOut = {
      kind: 'track',
      title: 'Осень',
      artists: ['ДДТ'],
      tracks: [],
      track_count: 1,
      truncated: false,
      explicit: false,
      source: 'spotify',
    };
    const single = spotifyDownloadPayload(trackLink);
    expect(single.items).toEqual([
      { artist: 'ДДТ', title: 'Осень', duration_s: undefined, explicit: false },
    ]);
    expect(spotifySearchQuery(trackLink)).toBe('ДДТ Осень');
    expect(spotifySearchQuery(playlist(2, { title: 'Мой плейлист' }))).toBe('Мой плейлист');
  });

  it('slices more than 100 tracks and explains the limit in Russian', () => {
    const data = playlist(105);
    const payload = spotifyDownloadPayload(data);
    expect(payload.total).toBe(105);
    expect(payload.sliced).toBe(true);
    expect(payload.items).toHaveLength(SPOTIFY_DOWNLOAD_LIMIT);
    expect(payload.items[0].title).toBe('Title 0');
    expect(payload.items[99].title).toBe('Title 99');
    expect(spotifySlicedNotice(payload.total)).toContain('100');
    expect(spotifySlicedNotice(payload.total)).toContain('105');
  });

  it('shows truncated notices for both declared and heuristic playlists', () => {
    const declared = playlist(10, { track_count: 80, truncated: true });
    expect(spotifyTruncatedNotice(declared, 10)).toBe(
      'Spotify отдал не все треки: доступно 10 из 80. Список в публичной странице ограничен.',
    );
    const heuristic = playlist(50, { track_count: 50, truncated: true });
    expect(spotifyTruncatedNotice(heuristic, 50)).toBe(
      'Spotify отдал только первые 50 треков: публичная страница ограничивает список.',
    );
    expect(spotifyTruncatedNotice(playlist(3), 3)).toBeUndefined();
  });

  it('never copies audioPreview fields from the response into downloads', () => {
    const trackWithAudio = { ...track(1), audioPreview: { url: 'https://p.scdn.co/mp3-preview/secret' } } as SpotifyLinkTrackOut;
    const data = playlist(1, { tracks: [trackWithAudio] });
    const dumped = JSON.stringify(spotifyDownloadPayload(data));
    expect(dumped).not.toContain('audioPreview');
    expect(dumped).not.toContain('p.scdn.co');
    // compile-time guard: the public types have no audio fields
    type Forbidden = 'audioPreview' | 'preview_url' | 'previews' | 'audio_url';
    const noAudioTrack: Forbidden extends keyof SpotifyLinkTrackOut ? false : true = true;
    const noAudioLink: Forbidden extends keyof SpotifyLinkOut ? false : true = true;
    expect([noAudioTrack, noAudioLink]).toEqual([true, true]);
  });

  it('surfaces the Russian resolver error from the API', async () => {
    vi.stubGlobal('window', { dispatchEvent: () => true });
    vi.stubGlobal('document', { cookie: '' });
    vi.stubGlobal('fetch', async () =>
      new Response(JSON.stringify({ detail: 'Spotify: не найдено (ссылка устарела или плейлист закрыт)' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }),
    );
    await expect(api.spotifyLink('https://open.spotify.com/track/2hhGjYncdykHxnxuqMURnN')).rejects.toMatchObject({
      status: 404,
      message: 'Spotify: не найдено (ссылка устарела или плейлист закрыт)',
    });
  });
});

describe('Import sync UI logic', () => {
  const coll = (id: number, selected: boolean, kind: ImportCollectionOut['kind'] = 'playlist'): ImportCollectionOut =>
    ({ id, selected, kind, title: `c${id}`, count: 1, owned: 0, position: id, cover_url: null }) as ImportCollectionOut;

  it('offers «Обновить экспорт» for preview and done Spotify file imports but not active ones', () => {
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'preview' })).toBe(true);
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'done' })).toBe(true);
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'cancelled' })).toBe(true);
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'running' })).toBe(false);
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'fetching' })).toBe(false);
    expect(canSyncSpotifyImport({ source: 'spotify', method: 'file', status: 'auth' })).toBe(false);
    expect(canSyncSpotifyImport({ source: 'yandex', method: 'profile', status: 'preview' })).toBe(false);
  });

  it('formats the diff notice in Russian', () => {
    expect(syncDiffNotice({ added: 3, removed: 1, unchanged: 10 })).toBe(
      'Экспорт обновлён. Добавлено: 3, удалено: 1, без изменений: 10',
    );
  });

  it('reconciles picked after sync: new selected collections picked, removed dropped, manual toggles kept', () => {
    const before = [coll(1, true), coll(2, true), coll(3, true, 'likes')];
    expect([...initialPicked(before)]).toEqual([1, 2, 3]);

    const known = new Set(before.map((c) => c.id));
    // user unselected collection 2 before the refresh; collection 1 disappears; 4 is new and selected;
    // 5 is new but unselected; a new dislike is never picked
    const after = [coll(2, true), coll(3, true, 'likes'), coll(4, true), coll(5, false), coll(6, true, 'dislikes')];
    const reconciled = reconcilePicked(new Set([1, 3]), after, known);
    expect([...reconciled.picked].sort()).toEqual([3, 4]);
    expect([...reconciled.known].sort()).toEqual([2, 3, 4, 5, 6]);
  });
});
