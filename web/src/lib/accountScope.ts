import { invalidateCache } from '../api/client';

/** Clears all per-user client state on logout, 401 and account switches. */
export function clearShareDb(): Promise<void> {
  return new Promise((resolve) => {
    try {
      if (typeof indexedDB === 'undefined') {
        resolve();
        return;
      }
      const req = indexedDB.deleteDatabase('weaver-share');
      req.onsuccess = () => resolve();
      req.onerror = () => resolve();
      // onblocked means another context still holds the database: wait for success/error instead of pretending done.
    } catch {
      resolve();
    }
  });
}

function purgeStorage(storage: Storage | undefined, prefixes: string[], exact: string[]): void {
  if (!storage) return;
  try {
    const keys: string[] = [];
    for (let i = 0; i < storage.length; i += 1) {
      const key = storage.key(i);
      if (!key) continue;
      if (exact.includes(key) || prefixes.some((p) => key.startsWith(p))) keys.push(key);
    }
    for (const key of keys) storage.removeItem(key);
  } catch {
    /* storage unavailable */
  }
}

/** Full awaited cleanup of per-account modules, chat/draft, IDB, storage keys and the GET cache. */
export async function resetAccountState(): Promise<void> {
  await Promise.all([
    import('./stars').then((m) => m.resetStars()).catch(() => undefined),
    import('./dislikes').then((m) => m.resetDislikes()).catch(() => undefined),
    import('../pages/AssistantChat').then((m) => m.resetAssistant()).catch(() => undefined),
    import('../pages/Share').then((m) => m.resetShare()).catch(() => undefined),
  ]);
  purgeStorage(typeof sessionStorage !== 'undefined' ? sessionStorage : undefined, ['hm.chat.current'], ['hm.chat.current']);
  purgeStorage(
    typeof localStorage !== 'undefined' ? localStorage : undefined,
    ['hm-play-event:', 'hm-open-play:', 'hm-listen-session:', 'hm-wave-session:'],
    ['hm-listening-device'],
  );
  purgeStorage(
    typeof sessionStorage !== 'undefined' ? sessionStorage : undefined,
    ['hm-play-event:', 'hm-open-play:', 'hm-listen-session:', 'hm-wave-session:'],
    ['hm-listening-device', 'hm-listening-tab'],
  );
  invalidateCache();
  await clearShareDb();
}

export function resetAssistantState(): Promise<void> {
  return import('../pages/AssistantChat')
    .then((m) => m.resetAssistant())
    .catch(() => undefined);
}
