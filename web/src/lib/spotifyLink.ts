import type { DownloadBatchOut, DownloadIn, DownloadTrackIn, SpotifyLinkOut, SpotifyLinkTrackOut } from '../api/types';
import { tracksWord } from './format';

/** Backend `DownloadIn.items` / `security.max_download_items` batch cap. */
export const SPOTIFY_DOWNLOAD_LIMIT = 100;

function downloadItem(t: SpotifyLinkTrackOut, album?: string | null): DownloadTrackIn {
  return {
    artist: t.artist,
    title: t.title,
    duration_s: t.duration_s ?? undefined,
    explicit: t.explicit,
    ...(t.album || album ? { album: t.album ?? album ?? undefined } : {}),
  };
}

/** A track link may come without a `tracks` list (old/partial entity); show the track itself as one row. */
export function spotifyTracks(data: SpotifyLinkOut): SpotifyLinkTrackOut[] {
  const artistLine = data.artists.join(', ');
  if (data.kind === 'track' && !data.tracks.length) {
    return [
      {
        artist: artistLine,
        title: data.title,
        duration_s: null,
        explicit: data.explicit ?? false,
        spotify_uri: null,
      },
    ];
  }
  return data.tracks;
}

export function spotifyDownloadPayload(data: SpotifyLinkOut): {
  items: DownloadTrackIn[];
  total: number;
  sliced: boolean;
} {
  const tracks = spotifyTracks(data);
  const albumTitle = data.kind === 'album' ? data.title : null;
  const all = tracks.map((t) => downloadItem(t, albumTitle));
  const sliced = all.length > SPOTIFY_DOWNLOAD_LIMIT;
  return {
    items: sliced ? all.slice(0, SPOTIFY_DOWNLOAD_LIMIT) : all,
    total: all.length,
    sliced,
  };
}

/** Split all tracks into batches that fit one `POST /api/downloads` request (≤ 100 items each). */
export function spotifyDownloadBatches(data: SpotifyLinkOut, batchSize: number = SPOTIFY_DOWNLOAD_LIMIT): DownloadTrackIn[][] {
  const tracks = spotifyTracks(data);
  const albumTitle = data.kind === 'album' ? data.title : null;
  const all = tracks.map((t) => downloadItem(t, albumTitle));
  const size = Math.max(1, Math.floor(batchSize));
  const batches: DownloadTrackIn[][] = [];
  for (let i = 0; i < all.length; i += size) batches.push(all.slice(i, i + size));
  return batches;
}

/** A whole Spotify link as sequential `DownloadIn` bodies; the first one optionally creates a Hub playlist. */
export function spotifyDownloadPlan(
  data: SpotifyLinkOut,
  opts: { newPlaylistName?: string | null; batchSize?: number } = {},
): { total: number; batchSize: number; batches: DownloadIn[] } {
  const batchSize = Math.max(1, Math.floor(opts.batchSize ?? SPOTIFY_DOWNLOAD_LIMIT));
  const chunks = spotifyDownloadBatches(data, batchSize);
  const batches: DownloadIn[] = chunks.map((items, i) =>
    i === 0 && opts.newPlaylistName ? { items, new_playlist_name: opts.newPlaylistName } : { items },
  );
  return { total: chunks.reduce((n, chunk) => n + chunk.length, 0), batchSize, batches };
}

export function spotifyBatchedNotice(total: number, batchSize: number = SPOTIFY_DOWNLOAD_LIMIT): string {
  return `Треков ${total}: скачаем частями по ${batchSize} — все попадут в одну очередь.`;
}

/** Kept as a friendly alias for callers that only need the notice for a sliced list. */
export function spotifySlicedNotice(total: number, sent: number = SPOTIFY_DOWNLOAD_LIMIT): string {
  return spotifyBatchedNotice(total, sent);
}

export interface SpotifyDownloadRunResult {
  ok: boolean;
  queued: number;
  alreadyOwned: number;
  playlistId: string | null;
  batchesSent: number;
  batchesTotal: number;
  error?: string;
  failedBatch?: number;
}

/** A 422 from the server for an oversized batch is shown in Russian; Pydantic's English error is replaced. */
export function spotifyDownloadErrorMessage(error: unknown, batchSize: number = SPOTIFY_DOWNLOAD_LIMIT): string {
  const status = error && typeof error === 'object' && 'status' in error ? Number((error as { status: unknown }).status) : undefined;
  const raw = error instanceof Error ? error.message : typeof error === 'string' ? error : '';
  if (status === 422) {
    if (/[А-Яа-яЁё]/.test(raw)) return raw;
    return `Слишком много треков в одной загрузке: уменьшите список или увеличьте лимит security.max_download_items (сейчас отправляем по ${batchSize}).`;
  }
  return raw || 'Не удалось начать загрузку';
}

/** Send the planned batches one after another, adding the rest to the playlist created by the first batch. */
export async function runSpotifyDownload(
  batches: DownloadIn[],
  send: (body: DownloadIn) => Promise<DownloadBatchOut>,
  onProgress?: (sent: number, total: number) => void,
): Promise<SpotifyDownloadRunResult> {
  let queued = 0;
  let alreadyOwned = 0;
  let playlistId: string | null = null;
  let batchesSent = 0;
  for (let i = 0; i < batches.length; i++) {
    const body: DownloadIn = { ...batches[i] };
    if (i > 0 && playlistId) body.playlist_id = playlistId;
    try {
      const r = await send(body);
      queued += r.queued ?? 0;
      alreadyOwned += r.already_owned ?? 0;
      if (!playlistId && r.playlist_id) playlistId = r.playlist_id;
      batchesSent = i + 1;
      onProgress?.(batchesSent, batches.length);
    } catch (e) {
      return {
        ok: false,
        queued,
        alreadyOwned,
        playlistId,
        batchesSent,
        batchesTotal: batches.length,
        failedBatch: i + 1,
        error: spotifyDownloadErrorMessage(e, batches[i].items?.length ?? SPOTIFY_DOWNLOAD_LIMIT),
      };
    }
  }
  return { ok: true, queued, alreadyOwned, playlistId, batchesSent, batchesTotal: batches.length };
}

/** Aggregated Russian toast for a batched Spotify download. */
export function spotifyDownloadToast(r: SpotifyDownloadRunResult): { text: string; kind: 'success' | 'info' | 'error' } {
  if (!r.ok) {
    const prefix = r.batchesSent > 0 ? `Отправлено ${r.batchesSent} из ${r.batchesTotal} частей, но дальше ошибка: ` : '';
    return { text: `${prefix}${r.error ?? 'Не удалось начать загрузку'}`, kind: 'error' };
  }
  const parts: string[] = [];
  if (r.queued > 0) parts.push(`В очереди: ${tracksWord(r.queued)}`);
  if (r.alreadyOwned > 0) parts.push(`уже есть: ${r.alreadyOwned}`);
  if (!parts.length) return { text: 'Нечего скачивать', kind: 'info' };
  const suffix = r.batchesSent > 1 ? ` (частями: ${r.batchesSent})` : '';
  return { text: parts.join(', ') + suffix, kind: r.queued > 0 ? 'success' : 'info' };
}

export function spotifyTruncatedNotice(data: SpotifyLinkOut, shown: number): string | undefined {
  if (!data.truncated) return undefined;
  if (data.track_count > shown) {
    return `Spotify отдал не все треки: доступно ${shown} из ${data.track_count}. Список в публичной странице ограничен.`;
  }
  return `Spotify отдал только первые ${shown} треков: публичная страница ограничивает список.`;
}

export function spotifySearchQuery(data: SpotifyLinkOut): string {
  const artistLine = data.artists.join(', ');
  if (data.kind === 'playlist') return data.title.trim();
  return [data.artists[0] ?? artistLine, data.title].filter(Boolean).join(' ').trim();
}
