/** Recognizes a public Spotify link or URI (track/album/playlist, intl/embed prefixes, query, short links). */
const URI_RE = /^spotify:(?:track|album|playlist):[A-Za-z0-9]{10,64}$/i;
const SHORT_RE = /^https?:\/\/(?:spotify\.link|spotify\.app\.link)\/\S+$/i;
const PATH_RE = /^\/(?:intl-[a-z-]+\/)?(?:embed\/)?(?:track|album|playlist)\/[A-Za-z0-9]{10,64}\/?$/i;

export function isSpotifyLink(raw: string): boolean {
  const text = raw.trim();
  if (!text) return false;
  if (URI_RE.test(text)) return true;
  if (SHORT_RE.test(text)) return true;
  try {
    const u = new URL(text);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return false;
    if (u.username || u.password) return false;
    return u.hostname.toLowerCase() === 'open.spotify.com' && PATH_RE.test(u.pathname);
  } catch {
    return false;
  }
}
