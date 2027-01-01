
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
      req.onblocked = () => resolve();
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

export function resetAccountState(): void {
  if (typeof window !== 'undefined') {
    void import('./stars').then((m) => m.resetStars()).catch(() => undefined);
    void import('./dislikes').then((m) => m.resetDislikes()).catch(() => undefined);
    try {
      void import('../pages/AssistantChat').then((m) => m.resetAssistant());
    } catch {
      /* ignore */
    }
  }
  void clearShareDb();
  purgeStorage(typeof sessionStorage !== 'undefined' ? sessionStorage : undefined, ['hm.chat.current'], ['hm.chat.current']);
  purgeStorage(
    typeof localStorage !== 'undefined' ? localStorage : undefined,
    ['hm-play-event:', 'hm-open-play:', 'hm-listen-session:', 'hm-wave-session:'],
    ['hm-listening-device'],
  );
  purgeStorage(
    typeof sessionStorage !== 'undefined' ? sessionStorage : undefined,
    ['hm-play-event:', 'hm-open-play:', 'hm-listen-session:', 'hm-wave-session:'],
    ['hm-listening-device'],
  );
}

export function resetAssistantState(): void {
  if (typeof window === 'undefined') return;
  try {
    void import('../pages/AssistantChat').then((m) => m.resetAssistant());
  } catch {
    /* ignore */
  }
}
