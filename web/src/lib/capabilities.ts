import { useEffect, useState } from 'react';
import type { HealthOut, PlayEventIn } from '../api/types';

let supported = false;
let checkpointsSupported = false;
let libraryAdminEdit = false;
let checkedAt = 0;
let checking: Promise<boolean | null> | null = null;

/** One `/healthz` answers all the capability questions of a session; a later request checks again. */
async function check(signal?: AbortSignal): Promise<void> {
  if (checking) return checking.then(() => undefined);
  checking = (async () => {
    let result: boolean | null = null;
    try {
      const r = await fetch('/healthz', { cache: 'no-store', signal: signal ?? AbortSignal.timeout(5000) });
      if (!r.ok) throw new Error('health');
      const caps = ((await r.json()) as HealthOut).capabilities ?? [];
      supported = caps.includes('typed_favorites_v1');
      checkpointsSupported = caps.includes('listening_checkpoints_v1');
      libraryAdminEdit = caps.includes('library_admin_edit_v1');
      checkedAt = Date.now();
      result = supported;
    } catch {
      supported = false;
      checkpointsSupported = false;
      libraryAdminEdit = false;
      checkedAt = Date.now(); // a timed-out Hub is not asked again on every catalog call
    } finally {
      checking = null;
    }
    return result;
  })();
  await checking;
}

/** Unknown/offline servers are treated conservatively; a later request checks again. */
export async function typedFavoritesSupported(): Promise<boolean | null> {
  if (Date.now() - checkedAt < 30_000) return supported;
  await check();
  return supported;
}

/** The Hub's admin-only library editing (merge/move/delete/cover, upload into an existing album). */
export async function libraryAdminEditSupported(): Promise<boolean> {
  if (Date.now() - checkedAt < 30_000) return libraryAdminEdit;
  await check();
  return libraryAdminEdit;
}

/** Admin-only library actions also require the Hub capability: an old Hub without it gets no broken controls. */
export function useLibraryAdminEdit(isAdmin: boolean): boolean {
  const [supportedByHub, setSupportedByHub] = useState(false);
  useEffect(() => {
    let alive = true;
    if (!isAdmin) {
      setSupportedByHub(false);
      return;
    }
    void libraryAdminEditSupported().then((value) => {
      if (alive) setSupportedByHub(value);
    });
    return () => {
      alive = false;
    };
  }, [isAdmin]);
  return isAdmin && supportedByHub;
}

/** Tests and a re-login: forget what the last `/healthz` said. */
export function resetCapabilities() {
  checkedAt = 0;
  supported = false;
  checkpointsSupported = false;
  libraryAdminEdit = false;
}

export function canSendPlayEvent(event: PlayEventIn): boolean {
  if (['progress', 'interrupted', 'error'].includes(event.kind) && !checkpointsSupported) return false;
  return supported || ((!event.target_type || event.target_type === 'track') && !event.reverts_event_id);
}
