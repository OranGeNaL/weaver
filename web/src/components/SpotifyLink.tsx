import { useState } from 'react';
import { api, withQuery } from '../api/client';
import type { SpotifyLinkOut, SpotifyLinkTrackOut } from '../api/types';
import { startDownload } from '../lib/actions';
import { fmtDuration } from '../lib/format';
import { useAsync } from '../lib/hooks';
import { navigate } from '../lib/router';
import { Button, Cover, ErrorState, ExplicitBadge, Notice, SectionTitle, SkeletonRows, cx } from './ui';

const KIND_LABEL: Record<SpotifyLinkOut['kind'], string> = {
  track: 'Трек',
  album: 'Альбом',
  playlist: 'Плейлист',
};

function downloadItem(t: SpotifyLinkTrackOut, album?: string | null) {
  return {
    artist: t.artist,
    title: t.title,
    duration_s: t.duration_s ?? undefined,
    explicit: t.explicit,
    ...(t.album || album ? { album: t.album ?? album ?? undefined } : {}),
  };
}

/** Special search result for a pasted public Spotify link: metadata + download buttons (no audio/preview). */
export function SpotifyLinkResult({ url }: { url: string }) {
  const res = useAsync((s) => api.spotifyLink(url, s), [url]);
  const [busy, setBusy] = useState<string | null>(null);

  if (res.loading && !res.data) return <SkeletonRows n={5} />;
  if (res.error) return <ErrorState text={res.error} onRetry={() => res.reload()} />;
  const data = res.data;
  if (!data) return null;

  const artistLine = data.artists.join(', ');
  const totalSeconds = data.tracks.reduce((n, t) => n + (t.duration_s ?? 0), 0);
  const tracks = data.kind === 'track' && !data.tracks.length
    ? [{ artist: artistLine, title: data.title, duration_s: null, explicit: data.explicit ?? false, spotify_uri: null }]
    : data.tracks;
  const albumTitle = data.kind === 'album' ? data.title : null;
  const items = tracks.map((t) => downloadItem(t, albumTitle));

  const run = async (key: string, body: Parameters<typeof startDownload>[0]) => {
    setBusy(key);
    try {
      await startDownload(body);
    } finally {
      setBusy(null);
    }
  };

  const searchQuery = data.kind === 'track'
    ? [data.artists[0] ?? artistLine, data.title].filter(Boolean).join(' ').trim()
    : data.kind === 'album'
      ? [data.artists[0] ?? artistLine, data.title].filter(Boolean).join(' ').trim()
      : data.title.trim();

  return (
    <div className="pb-6">
      <section className="card mx-4 mt-2 flex items-start gap-4 p-4" aria-label="Результат Spotify">
        <Cover src={data.cover_url} alt={data.title} size={96} icon="note" />
        <div className="min-w-0 flex-1">
          <div className="text-xs font-medium uppercase tracking-wide text-dim">{KIND_LABEL[data.kind]} · Spotify</div>
          <h2 className="mt-0.5 break-words text-xl font-bold">{data.title || 'Без названия'}</h2>
          {artistLine && <div className="mt-0.5 truncate text-sm text-muted">{artistLine}</div>}
          <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-dim">
            {data.explicit && <ExplicitBadge />}
            {data.release_date && <span>{data.release_date.slice(0, 4)}</span>}
            <span>{data.track_count} {data.kind === 'track' ? 'трек' : 'треков'}</span>
            {totalSeconds > 0 && <span>{fmtDuration(totalSeconds)}</span>}
          </div>
        </div>
      </section>

      {data.truncated && (
        <div className="px-4 pt-3">
          <Notice kind="info">
            Spotify отдал не все треки: доступно {tracks.length} из {data.track_count}. Список в публичной странице ограничен.
          </Notice>
        </div>
      )}

      <div className="flex flex-col gap-2 px-4 pt-4">
        {data.kind === 'track' && (
          <Button variant="primary" block icon="download" busy={busy === 'download'} disabled={!items.length}
            onClick={() => void run('download', { items })}>
            Скачать
          </Button>
        )}
        {data.kind === 'album' && (
          <Button variant="primary" block icon="download" busy={busy === 'download'} disabled={!items.length}
            onClick={() => void run('download', { items })}>
            Скачать альбом
          </Button>
        )}
        {data.kind === 'playlist' && (
          <>
            <Button variant="primary" block icon="download" busy={busy === 'download'} disabled={!items.length}
              onClick={() => void run('download', { items })}>
              Скачать все
            </Button>
            <Button block icon="playlist" busy={busy === 'playlist'} disabled={!items.length}
              onClick={() => void run('playlist', { items, new_playlist_name: data.title || 'Плейлист Spotify' })}>
              Скачать и создать плейлист
            </Button>
          </>
        )}
        <Button block variant="ghost" icon="search" disabled={!searchQuery}
          onClick={() => navigate(withQuery('/search', { q: searchQuery }))}>
          Искать в каталоге
        </Button>
      </div>

      {tracks.length > 0 && (
        <>
          <SectionTitle>Треки</SectionTitle>
          <ol className="mx-4 overflow-hidden rounded-xl bg-surface">
            {tracks.map((t, i) => (
              <li key={`${t.spotify_uri ?? t.title}-${i}`} className="flex min-h-14 items-center gap-3 border-b border-line/60 px-4 py-2 last:border-0">
                <span className="w-5 shrink-0 text-right text-xs tabular-nums text-dim">{i + 1}</span>
                <span className="min-w-0 flex-1">
                  <span className="flex min-w-0 items-center gap-1.5">
                    {t.explicit && <ExplicitBadge />}
                    <span className="truncate text-[15px]">{t.title}</span>
                  </span>
                  <span className="block truncate text-xs text-muted">{[t.artist, t.album].filter(Boolean).join(' · ')}</span>
                </span>
                <span className={cx('shrink-0 text-xs tabular-nums text-dim')}>{fmtDuration(t.duration_s)}</span>
              </li>
            ))}
          </ol>
        </>
      )}
    </div>
  );
}
