// Local helper for the ported admin screens: run an action and surface its Russian error.
import { errorMessage } from '../api/client';

export async function attempt<R>(fn: () => Promise<R>, success?: string): Promise<R | undefined> {
  try {
    const r = await fn();
    if (success) console.info(success);
    return r;
  } catch (e) {
    window.alert(errorMessage(e));
    return undefined;
  }
}
