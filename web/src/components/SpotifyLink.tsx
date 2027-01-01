import { useState } from 'react';
import { api, withQuery } from '../api/client';
import type { SpotifyLinkOut } from '../api/types';
import { startDownload } from '../lib/actions';
import { fmtDuration } from '../lib/format';
import { useAsync } from '../lib/hooks';
import { navigate } from '../lib/router';
import {
  SPOTIFY_DOWNLOAD_LIMIT,
  spotifyDownloadPayload,
  spotifySearchQuery,
  spotifySlicedNotice,
  spotifyTracks,
  spotifyTruncatedNotice,
} from '../lib/spotifyLink';
import { Button, Cover, ErrorState, ExplicitBadge, Notice, SectionTitle, SkeletonRows, cx } from './ui';

const KIND_LABEL: Record<SpotifyLinkOut['kind'], string> = {
  track: 'Трек',
  album: 'Альбом',
  playlist: 'Плейлист',
};

/** Special search result for a pasted public Spotify link: metadata + download buttons (no audio/preview). */
export function SpotifyLinkResult({ url }: { url: string }) {
  const res = useAsync((s) => api.spotifyLink(url, s), [url]);
  const [busy, setBusy] = useState<string | null>(null);

  if (res.loading && !res.data) return <SkeletonRows n={5} />;
  if (res.error) return <ErrorState text={res.error} onRetry={() => res.reload()} />;
  const data = res.data;
  if (!data) return null;

  const artistLine = data.artists.join(', ');
  const tracks = spotifyTracks(data);
  const totalSeconds = tracks.reduce((n, t) => n + (t.duration_s ?? 0), 0);
  const { items, total, sliced } = spotifyDownloadPayload(data);
  const truncatedNotice = spotifyTruncatedNotice(data, tracks.length);
  const searchQuery = spotifySearchQuery(data);

  const run = async (key: string, body: Parameters<typeof startDownload>[0]) => {
    setBusy(key);
    try {
      await startDownload(body);
    } finally {
      setBusy(null);
    }
  };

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

      {(truncatedNotice || sliced) && (
        <div className="space-y-2 px-4 pt-3">
          {truncatedNotice && <Notice kind="info">{truncatedNotice}</Notice>}
          {sliced && <Notice kind="info">{spotifySlicedNotice(total, SPOTIFY_DOWNLOAD_LIMIT)}</Notice>}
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
