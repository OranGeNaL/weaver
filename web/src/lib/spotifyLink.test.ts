import { afterEach, describe, expect, it, vi } from 'vitest';

import type { SpotifyLinkOut, SpotifyLinkTrackOut } from '../api/types';
import { api } from '../api/client';
import {
  SPOTIFY_DOWNLOAD_LIMIT,
  runSpotifyDownload,
  spotifyBatchedNotice,
  spotifyDownloadErrorMessage,
  spotifyDownloadPayload,
  spotifyDownloadPlan,
  spotifyDownloadToast,
  spotifySearchQuery,
  spotifySlicedNotice,
  spotifyTruncatedNotice,
} from './spotifyLink';
import type { DownloadBatchOut, DownloadIn } from '../api/types';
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
    expect(spotifyBatchedNotice(payload.total)).toContain('частями по 100');
  });

  it('splits a >100 link into sequential batches of ≤100 and keeps every track', () => {
    const data = playlist(250);
    const plan = spotifyDownloadPlan(data);
    expect(plan.total).toBe(250);
    expect(plan.batches).toHaveLength(3);
    expect(plan.batches.map((b) => b.items?.length)).toEqual([100, 100, 50]);
    expect(plan.batches.flatMap((b) => b.items ?? [])).toHaveLength(250);
    expect(plan.batches[0].items?.[0].title).toBe('Title 0');
    expect(plan.batches[2].items?.[49].title).toBe('Title 249');
    expect(plan.batches[0].new_playlist_name).toBeUndefined();

    const named = spotifyDownloadPlan(data, { newPlaylistName: 'Big playlist' });
    expect(named.batches[0].new_playlist_name).toBe('Big playlist');
    expect(named.batches[1].new_playlist_name).toBeUndefined();

    const exact = spotifyDownloadPlan(playlist(100));
    expect(exact.batches).toHaveLength(1);
    const under = spotifyDownloadPlan(playlist(3));
    expect(under.batches).toHaveLength(1);
  });

  it('sends batches one by one and adds every next batch to the playlist from the first response', async () => {
    const data = playlist(205);
    const plan = spotifyDownloadPlan(data, { newPlaylistName: 'Big playlist' });
    const sent: DownloadIn[] = [];
    const progress: Array<[number, number]> = [];
    const responses: DownloadBatchOut[] = [
      { batch_id: 1, queued: 100, already_owned: 0, playlist_id: 'pl-42' },
      { batch_id: 2, queued: 100, already_owned: 0, playlist_id: 'pl-42' },
      { batch_id: 3, queued: 5, already_owned: 0, playlist_id: 'pl-42' },
    ];
    const result = await runSpotifyDownload(
      plan.batches,
      async (body) => {
        sent.push(body);
        return responses[sent.length - 1];
      },
      (done, total) => progress.push([done, total]),
    );
    expect(result).toMatchObject({ ok: true, queued: 205, alreadyOwned: 0, playlistId: 'pl-42', batchesSent: 3, batchesTotal: 3 });
    expect(sent).toHaveLength(3);
    expect(sent[0].new_playlist_name).toBe('Big playlist');
    expect(sent[0].playlist_id).toBeUndefined();
    expect(sent[1].playlist_id).toBe('pl-42');
    expect(sent[2].playlist_id).toBe('pl-42');
    expect(sent[1].new_playlist_name).toBeUndefined();
    expect(sent.map((b) => b.items?.length)).toEqual([100, 100, 5]);
    expect(progress).toEqual([[1, 3], [2, 3], [3, 3]]);
    const summary = spotifyDownloadToast(result);
    expect(summary.kind).toBe('success');
    expect(summary.text).toContain('205');
    expect(summary.text).toContain('частями: 3');
  });

  it('downloads all batches without a playlist when «Скачать все» is chosen', async () => {
    const plan = spotifyDownloadPlan(playlist(150));
    const sent: DownloadIn[] = [];
    const result = await runSpotifyDownload(plan.batches, async (body) => {
      sent.push(body);
      return { batch_id: sent.length, queued: body.items?.length ?? 0, already_owned: 0, playlist_id: null };
    });
    expect(result).toMatchObject({ ok: true, queued: 150, playlistId: null, batchesSent: 2 });
    expect(sent.every((b) => !b.new_playlist_name && !b.playlist_id)).toBe(true);
    expect(spotifyDownloadToast(result).text).toContain('частями: 2');
  });

  it('stops on a 422 limit error and shows Russian instead of Pydantic English', async () => {
    const plan = spotifyDownloadPlan(playlist(150));
    const calls: DownloadIn[] = [];
    const result = await runSpotifyDownload(plan.batches, async (body) => {
      calls.push(body);
      throw Object.assign(new Error('List should have at most 100 items after validation, not 150'), { status: 422 });
    });
    expect(calls).toHaveLength(1);
    expect(result.ok).toBe(false);
    expect(result.batchesSent).toBe(0);
    expect(result.error).toMatch(/[А-Яа-яЁё]/);
    expect(result.error).not.toContain('List should have');
    const summary = spotifyDownloadToast(result);
    expect(summary.kind).toBe('error');
    expect(summary.text).toBe(result.error);
  });

  it('keeps the server Russian 422 detail with the actual limit and stops the batch loop', async () => {
    const plan = spotifyDownloadPlan(playlist(250));
    const calls: DownloadIn[] = [];
    let n = 0;
    const result = await runSpotifyDownload(plan.batches, async (body) => {
      calls.push(body);
      n += 1;
      if (n === 1) return { batch_id: 1, queued: 100, already_owned: 0, playlist_id: 'pl-1' };
      throw Object.assign(new Error('Слишком много треков в одной загрузке: максимум 50'), { status: 422 });
    });
    expect(calls).toHaveLength(2);
    expect(result.ok).toBe(false);
    expect(result.batchesSent).toBe(1);
    expect(result.queued).toBe(100);
    expect(result.error).toBe('Слишком много треков в одной загрузке: максимум 50');
    expect(spotifyDownloadErrorMessage({ status: 422, message: 'Too many items' })).toContain('100');
    const summary = spotifyDownloadToast(result);
    expect(summary.text).toContain('Отправлено 1 из 3 частей');
    expect(summary.text).toContain('максимум 50');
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

  it('reconciles purely, so a double setState updater call (React StrictMode) keeps new collections', () => {
    const before = [coll(1, true), coll(2, true)];
    const after = [coll(2, true), coll(3, true), coll(4, true)];
    const initial = { picked: initialPicked(before), known: new Set(before.map((c) => c.id)) };
    // StrictMode calls the updater twice with the same previous state; the result must be identical and keep 3 and 4.
    const run = (prev: { picked: Set<number>; known: Set<number> }) => reconcilePicked(prev.picked, after, prev.known);
    const first = run(initial);
    const second = run(initial);
    expect([...first.picked].sort()).toEqual([2, 3, 4]);
    expect([...second.picked].sort()).toEqual([2, 3, 4]);
    expect([...second.known].sort()).toEqual([2, 3, 4]);
    // And applying the result again is idempotent (a real second invocation on the updated state).
    const again = run(first);
    expect([...again.picked].sort()).toEqual([2, 3, 4]);
  });
});
