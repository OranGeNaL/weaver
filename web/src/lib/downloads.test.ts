import { describe, expect, it } from 'vitest';
import type { DownloadItemOut } from '../api/types';
import { removeDownloads, upsertDownload } from './downloads';

function item(id: number, status: string, extra: Partial<DownloadItemOut> = {}): DownloadItemOut {
  return {
    id,
    batch_id: 1,
    status,
    progress: 0,
    artist: 'Кино',
    title: `Трек ${id}`,
    warnings: [],
    created_at: '2027-01-01T00:00:00Z',
    updated_at: '2027-01-01T00:00:00Z',
    ...extra,
  };
}

describe('upsertDownload', () => {
  it('prepends a new download and merges updates into an existing one', () => {
    const prev = [item(1, 'downloading')];
    const added = upsertDownload(prev, item(2, 'queued'), new Set());
    expect(added.map((x) => x.id)).toEqual([2, 1]);

    const merged = upsertDownload(prev, item(1, 'done', { progress: 100 }), new Set());
    expect(merged[0].status).toBe('done');
    expect(merged[0].progress).toBe(100);
  });

  it('ignores a late event for a tombstoned id (neither adds nor updates)', () => {
    const prev = [item(1, 'downloading')];
    const deleted = new Set([1]);
    expect(upsertDownload(prev, item(1, 'done'), deleted)).toBe(prev);
    expect(upsertDownload(prev, item(2, 'failed'), new Set([2])).map((x) => x.id)).toEqual([1]);
  });

  it('does not block a different id', () => {
    const prev = [item(1, 'downloading')];
    const next = upsertDownload(prev, item(3, 'queued'), new Set([1]));
    expect(next.map((x) => x.id)).toEqual([3, 1]);
  });
});

describe('removeDownloads', () => {
  it('drops matching rows and records their ids in the tombstone set', () => {
    const deleted = new Set<number>();
    const prev = [item(1, 'done'), item(2, 'failed'), item(3, 'needs_review'), item(4, 'downloading')];
    const kept = removeDownloads(prev, (x) => x.status === 'failed' || x.status === 'needs_review', deleted);
    expect(kept?.map((x) => x.id)).toEqual([1, 4]);
    expect([...deleted].sort()).toEqual([2, 3]);

    const afterFinished = removeDownloads(kept, (x) => x.status === 'done' || x.status === 'cancelled', deleted);
    expect(afterFinished?.map((x) => x.id)).toEqual([4]);
    expect([...deleted].sort()).toEqual([1, 2, 3]);
  });

  it('records a single deleted id and tolerates a missing list', () => {
    const deleted = new Set<number>();
    const prev = [item(1, 'failed'), item(2, 'downloading')];
    expect(removeDownloads(prev, (x) => x.id === 1, deleted)?.map((x) => x.id)).toEqual([2]);
    expect([...deleted]).toEqual([1]);
    expect(removeDownloads(undefined, () => true, deleted)).toBeUndefined();
  });
});
