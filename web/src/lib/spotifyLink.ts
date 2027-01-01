import type { DownloadTrackIn, SpotifyLinkOut, SpotifyLinkTrackOut } from '../api/types';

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

export function spotifySlicedNotice(total: number, sent: number = SPOTIFY_DOWNLOAD_LIMIT): string {
  return `В одну загрузку попадают первые ${sent} из ${total} треков. Список можно скачать частями.`;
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
