import type { ImportCollectionOut, ImportOut, SpotifyImportSyncOut } from '../api/types';

export const IMPORT_ACTIVE = ['auth', 'fetching', 'running'] as const;

export function isActiveImportStatus(status: string): boolean {
  return (IMPORT_ACTIVE as readonly string[]).includes(status);
}

/** «Обновить экспорт» is offered for Spotify file imports in preview and in any non-active status (done/cancelled/failed). */
export function canSyncSpotifyImport(imp: Pick<ImportOut, 'source' | 'method' | 'status'>): boolean {
  return imp.source === 'spotify' && imp.method === 'file' && !isActiveImportStatus(imp.status);
}

export function syncDiffNotice(r: Pick<SpotifyImportSyncOut, 'added' | 'removed' | 'unchanged'>): string {
  return `Экспорт обновлён. Добавлено: ${r.added}, удалено: ${r.removed}, без изменений: ${r.unchanged}`;
}

export function initialPicked(collections: ImportCollectionOut[]): Set<number> {
  return new Set(collections.filter((c) => c.selected && c.kind !== 'dislikes').map((c) => c.id));
}

/** Reconcile the preview selection after an export refresh: new selected collections are picked by default,
 * disappeared collections leave `picked`, and manual toggles of still-present collections are kept. */
export function reconcilePicked(
  prev: Set<number>,
  collections: ImportCollectionOut[],
  known: Set<number>,
): { picked: Set<number>; known: Set<number> } {
  const nextKnown = new Set<number>();
  const picked = new Set<number>();
  for (const c of collections) {
    nextKnown.add(c.id);
    if (known.has(c.id)) {
      if (prev.has(c.id)) picked.add(c.id);
    } else if (c.selected && c.kind !== 'dislikes') {
      picked.add(c.id);
    }
  }
  return { picked, known: nextKnown };
}
