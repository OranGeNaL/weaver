import type { DownloadItemOut } from '../api/types';

/** Merge a live `download` event into the list. Rows whose id is tombstoned as deleted are ignored:
 * a late SSE event must not resurrect a deleted download or update a stale row. */
export function upsertDownload(prev: DownloadItemOut[], event: DownloadItemOut, deleted: ReadonlySet<number>): DownloadItemOut[] {
  if (deleted.has(event.id)) return prev;
  const i = prev.findIndex((x) => x.id === event.id);
  if (i < 0) return [event, ...prev];
  const next = prev.slice();
  next[i] = { ...prev[i], ...event, candidates: prev[i].candidates };
  return next;
}

/** Drop rows matching `predicate` and record their ids in `deleted` so late SSE events cannot re-add them. */
export function removeDownloads(
  prev: DownloadItemOut[] | undefined,
  predicate: (item: DownloadItemOut) => boolean,
  deleted: Set<number>,
): DownloadItemOut[] | undefined {
  if (!prev) return prev;
  const keep: DownloadItemOut[] = [];
  for (const x of prev) {
    if (predicate(x)) deleted.add(x.id);
    else keep.push(x);
  }
  return keep;
}
