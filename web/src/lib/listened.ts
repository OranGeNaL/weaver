import { api } from '../api/client';

/** Tells the Hub the user actually listened to a catalog track (`POST /api/listen/listened`). The play-event batch
 * also does this on `start`, but this call is immediate and independent of the 3 s outbox delay. Library tracks
 * (`lib:<uid>`) are already owned; previews and background prefetches are not listens and never call this. */
export function reportListened(
  ref: string,
  send: (ref: string) => Promise<unknown> = (r) => api.listenListened(r),
): Promise<void> {
  if (!ref || ref.startsWith('lib:')) return Promise.resolve();
  return Promise.resolve(send(ref)).then(
    () => undefined,
    () => undefined,
  );
}
