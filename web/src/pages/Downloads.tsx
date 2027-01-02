import { useMemo, useRef, useState } from 'react';
import { api } from '../api/client';
import type { DownloadItemOut } from '../api/types';
import { Icon } from '../components/Icon';
import { Button, Cover, Empty, ErrorState, IconButton, PageHeader, ProgressBar, Segmented, SkeletonRows, StatusChip, cx } from '../components/ui';
import { useHubConnected, useHubEvent } from '../lib/events';
import { removeDownloads, upsertDownload } from '../lib/downloads';
import { DOWNLOAD_ACTIVE, fmtWhen, providerLabel, warningText } from '../lib/format';
import { useAsync, useInterval } from '../lib/hooks';
import { canPlayAll, playHubItems, type HubItem } from '../lib/player';
import { Link } from '../lib/router';
import { attempt, toast } from '../lib/ui';

type Filter = 'all' | 'active' | 'problems';

/** The finished downloads, as the app's player takes them: library songs by `lib:<uid>`. */
const doneItems = (items: DownloadItemOut[]): HubItem[] =>
  items
    .filter((x) => x.status === 'done' && x.uid)
    .map((x) => ({ ref: `lib:${x.uid}`, title: x.title, artist: x.artist, album: x.album, cover_url: x.chosen?.cover_url ?? null, duration_s: null }));

export function DownloadsPage() {
  const res = useAsync((s) => api.downloads(undefined, 200, s), []);
  const connected = useHubConnected();
  const [filter, setFilter] = useState<Filter>('all');
  const [clearing, setClearing] = useState<'finished' | 'failed' | null>(null);
  const [busy, setBusy] = useState<{ id: number; action: 'retry' | 'cancel' | 'delete' } | null>(null);
  // Ids deleted in this session: late `download` SSE events for them must not bring the row back.
  // Download ids are unique and never reused, so the set can live for the component's lifetime.
  const deletedIds = useRef(new Set<number>());

  // Live updates: upsert the item; unknown items (new batches) are prepended.
  useHubEvent('download', (d) => {
    res.setData((prev) => (prev ? upsertDownload(prev, d, deletedIds.current) : prev));
  });
  useHubEvent('reconnect', () => res.reload(true));

  // downloads queued only for ♥ or by an import are the Hub's own business: not shown (an import has its card); a ♥
  // download that failed comes with `star` false and is shown
  const imports = useAsync((s) => api.imports(s), []);
  useHubEvent('import', () => imports.reload(true));
  const running = (imports.data ?? []).filter((x) => x.status === 'running');
  useInterval(() => imports.reload(true), running.length ? 15_000 : null);
  const items = useMemo(() => (res.data ?? []).filter((x) => !x.star), [res.data]);
  const counts = useMemo(
    () => ({
      active: items.filter((x) => DOWNLOAD_ACTIVE.includes(x.status)).length,
      problems: items.filter((x) => x.status === 'failed' || x.status === 'needs_review').length,
      finished: items.filter((x) => x.status === 'done' || x.status === 'cancelled').length,
    }),
    [items],
  );
  const shown = items.filter((x) =>
    filter === 'active' ? DOWNLOAD_ACTIVE.includes(x.status) : filter === 'problems' ? x.status === 'failed' || x.status === 'needs_review' : true,
  );

  const clear = async (scope?: 'failed') => {
    setClearing(scope ?? 'finished');
    const r = await attempt(() => api.clearDownloads(scope));
    setClearing(null);
    if (r) {
      if (scope === 'failed') {
        toast(r.removed ? `Удалено неуспешных: ${r.removed}` : 'Нечего очищать', 'success');
        res.setData((prev) => removeDownloads(prev, (x) => x.status === 'failed' || x.status === 'needs_review', deletedIds.current));
      } else {
        toast(r.removed ? `Убрано из списка: ${r.removed}` : 'Нечего очищать', 'success');
        res.setData((prev) => removeDownloads(prev, (x) => x.status === 'done' || x.status === 'cancelled', deletedIds.current));
      }
    }
  };

  const act = async (item: DownloadItemOut, kind: 'retry' | 'cancel') => {
    setBusy({ id: item.id, action: kind });
    const r = await attempt(() => (kind === 'retry' ? api.retry(item.id) : api.cancel(item.id)));
    setBusy(null);
    if (r) res.setData((prev) => prev?.map((x) => (x.id === r.id ? { ...x, ...r } : x)));
  };

  const remove = async (item: DownloadItemOut) => {
    setBusy({ id: item.id, action: 'delete' });
    const r = await attempt(() => api.deleteDownload(item.id));
    setBusy(null);
    if (r) {
      toast('Удалено', 'success');
      res.setData((prev) => removeDownloads(prev, (x) => x.id === item.id, deletedIds.current));
    }
  };

  return (
    <div>
      <PageHeader
        title="Загрузки"
        sub={
          <span className="inline-flex items-center gap-1.5">
            <span className={cx('h-2 w-2 rounded-full', res.error ? 'bg-danger' : connected ? 'bg-accent' : 'bg-dim')} />
            {res.error ? 'нет связи' : connected ? 'онлайн' : 'переподключаюсь…'}
          </span>
        }
        right={
          <Button small variant="ghost" busy={clearing === 'finished'} disabled={clearing !== null || !counts.finished} onClick={() => clear()}>
            Очистить готовые
          </Button>
        }
      />
      {running.map((imp) => (
        <Link key={imp.id} to={`/import/${imp.id}`} className="card mx-4 mb-3 flex items-center gap-3 p-3 hover:bg-hover">
          <Icon name="transfer" size={22} className="shrink-0 text-accent" />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-semibold">{imp.source === 'spotify' ? 'Перенос из Spotify' : 'Перенос из Яндекс Музыки'}</span>
            <span className="block truncate text-xs text-muted">
              {imp.stats.pending ? `сопоставляем · осталось ${imp.stats.pending}` : `скачано ${imp.stats.done} · качается ${imp.stats.downloading}`}
            </span>
          </span>
          <Icon name="chevron" size={18} className="text-dim" />
        </Link>
      ))}
      <div className="px-4 pb-2">
        <Segmented<Filter>
          label="Фильтр"
          value={filter}
          onChange={setFilter}
          options={[
            { value: 'all', label: `Все ${items.length || ''}`.trim() },
            { value: 'active', label: `Активные ${counts.active || ''}`.trim() },
            { value: 'problems', label: `Проблемы ${counts.problems || ''}`.trim() },
          ]}
        />
      </div>
      {counts.problems > 0 && (
        <div className="flex justify-end px-4 pb-2">
          <Button small variant="ghost" icon="trash" busy={clearing === 'failed'} disabled={clearing !== null} onClick={() => clear('failed')}>
            Очистить неуспешные ({counts.problems})
          </Button>
        </div>
      )}

      {res.loading ? (
        <SkeletonRows />
      ) : res.error ? (
        <ErrorState text={res.error} onRetry={() => res.reload()} />
      ) : shown.length === 0 ? (
        <Empty icon="download" title={filter === 'all' ? 'Загрузок пока нет' : 'Здесь пусто'} text={filter === 'all' ? 'Найдите трек или альбом в поиске и нажмите «Скачать».' : undefined}>
          {filter === 'all' && (
            <Link to="/search" className="mt-2 rounded-full bg-fg px-5 py-2.5 font-semibold text-bg">
              Перейти к поиску
            </Link>
          )}
        </Empty>
      ) : (
        <ul className="divide-y divide-line/60">
          {shown.map((item) => (
            <DownloadRow
              key={item.id}
              item={item}
              busy={busy?.id === item.id ? busy.action : null}
              onRetry={() => act(item, 'retry')}
              onCancel={() => act(item, 'cancel')}
              onDelete={() => remove(item)}
              onPlay={
                canPlayAll() && item.status === 'done' && item.uid
                  ? () => playHubItems(doneItems(shown), doneItems(shown).findIndex((x) => x.ref === `lib:${item.uid}`))
                  : undefined
              }
            />
          ))}
        </ul>
      )}
    </div>
  );
}

function DownloadRow({
  item,
  busy,
  onRetry,
  onCancel,
  onDelete,
  onPlay,
}: {
  item: DownloadItemOut;
  busy: 'retry' | 'cancel' | 'delete' | null;
  onRetry: () => void;
  onCancel: () => void;
  onDelete: () => void;
  /** Done and in the library: plays it (and the finished ones around it) in the app's player. */
  onPlay?: () => void;
}) {
  const active = DOWNLOAD_ACTIVE.includes(item.status);
  const problem = item.status === 'failed' || item.status === 'needs_review';
  const warnings = (item.warnings ?? []).map(warningText);
  const cover = item.chosen?.cover_url;
  return (
    <li className="flex items-start gap-3 py-3 pl-4 pr-1">
      <Link to={`/downloads/${item.id}`} className="flex min-w-0 flex-1 gap-3" aria-label={`Подробности: ${item.artist} — ${item.title}`}>
        <div className="relative shrink-0">
          <Cover src={cover} size={48} alt="" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="truncate text-[15px]">{item.title}</div>
          <div className="truncate text-[13px] text-muted">{[item.artist, item.album].filter(Boolean).join(' · ')}</div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-dim">
            <StatusChip status={item.status} progress={item.progress} />
            {item.liked && item.status !== 'done' && <span className="text-accent">♥ после загрузки</span>}
            {item.provider && <span>{providerLabel(item.provider)}</span>}
            <span>{fmtWhen(item.updated_at)}</span>
          </div>
          {item.status === 'downloading' && <ProgressBar value={item.progress} className="mt-2" />}
          {warnings.map((w, i) => (
            <div key={i} className="mt-1 flex items-center gap-1 text-xs text-warn">
              <Icon name="alert" size={13} />
              {w}
            </div>
          ))}
          {problem && item.error && <div className="mt-1 line-clamp-2 text-xs text-danger">{item.error}</div>}
          {item.status === 'needs_review' && <div className="mt-1 text-xs font-medium text-warn">Нажмите, чтобы выбрать файл вручную</div>}
        </div>
      </Link>
      <div className="flex shrink-0 items-center">
        {active ? (
          <IconButton icon="x" label="Отменить" busy={busy === 'cancel'} onClick={onCancel} className="text-muted" />
        ) : problem || item.status === 'cancelled' ? (
          <>
            <IconButton icon="refresh" label="Повторить" busy={busy === 'retry'} disabled={busy !== null} onClick={onRetry} className="text-muted" />
            <IconButton icon="trash" label="Удалить" busy={busy === 'delete'} disabled={busy !== null} onClick={onDelete} className="text-muted" />
          </>
        ) : onPlay ? (
          <IconButton icon="play" label={`Слушать «${item.title}»`} onClick={onPlay} className="!text-accent" />
        ) : item.status === 'done' ? (
          <span className="flex h-11 w-11 items-center justify-center text-accent" aria-label="Готово">
            <Icon name="check" size={20} stroke={3} />
          </span>
        ) : null}
      </div>
    </li>
  );
}
