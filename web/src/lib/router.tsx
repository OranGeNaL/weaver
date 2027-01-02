// A tiny hash router: FastAPI only has to serve index.html, everything after "#" is client side.
import { useMemo, useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent } from 'react';

/** Fired by `navigate()` (pushState does not fire `hashchange`). */
export const ROUTE_EVENT = 'hm:route';

function subscribe(cb: () => void) {
  window.addEventListener('hashchange', cb);
  window.addEventListener(ROUTE_EVENT, cb);
  return () => {
    window.removeEventListener('hashchange', cb);
    window.removeEventListener(ROUTE_EVENT, cb);
  };
}

const getHash = () => window.location.hash;

export interface Route {
  /** Path without the leading "#", e.g. "/album/dz:123". */
  path: string;
  query: URLSearchParams;
  /** Full hash target ("/search?q=x"), usable as `navigate()` argument. */
  full: string;
}

export function parseHash(hash: string): Route {
  const raw = hash.replace(/^#/, '') || '/';
  const qi = raw.indexOf('?');
  const path = (qi >= 0 ? raw.slice(0, qi) : raw) || '/';
  const query = new URLSearchParams(qi >= 0 ? raw.slice(qi + 1) : '');
  return { path, query, full: raw };
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribe, getHash, getHash);
  return useMemo(() => parseHash(hash), [hash]);
}

// history.state is additive: `idx` counts in-app entries, `from`/`fromSection` remember the previous
// in-app entry and its section so the section "back" button never walks into another section.
export interface NavState {
  idx?: number;
  /** Full hash route of the previous in-app entry, e.g. "/search?q=x". */
  from?: string;
  /** Section of the previous in-app entry, see `sectionOf`. */
  fromSection?: string;
}

const state = (): NavState | null => window.history.state as NavState | null;

const idx = (): number => {
  const st = state();
  return typeof st?.idx === 'number' ? st.idx : 0;
};

/** Section of a route path (query ignored); unknown paths get their own "other" section. */
export function sectionOf(path: string): string {
  const p = path.split('?')[0] || '/';
  if (p === '/search' || p === '/taste' || p === '/artist' || p.startsWith('/artist/') || p === '/album' || p.startsWith('/album/') || p === '/mix' || p.startsWith('/mix/')) return 'catalog';
  if (p === '/downloads' || p.startsWith('/downloads/')) return 'downloads';
  if (p === '/library' || p.startsWith('/library/') || p === '/liked' || p === '/artists' || p.startsWith('/artists/') || p === '/lib' || p.startsWith('/lib/') || p === '/playlists' || p === '/playlist' || p.startsWith('/playlist/')) return 'library';
  if (p === '/assistant' || p.startsWith('/assistant/')) return 'assistant';
  if (p === '/admin' || p.startsWith('/admin/')) return 'admin';
  if (p === '/import' || p.startsWith('/import/')) return 'import';
  if (p === '/upload' || p.startsWith('/upload/')) return 'upload';
  if (p === '/more' || p === '/password') return 'more';
  if (p === '/share' || p.startsWith('/share/')) return 'share';
  if (p === '/home') return 'home';
  if (p === '/player') return 'player';
  return 'other';
}

/** Whether the section "back" button may use browser history: the previous in-app entry must exist and be in the same section. */
export function shouldHistoryBack(currentFull: string, st: NavState | null): boolean {
  if (typeof st?.idx !== 'number' || st.idx <= 0) return false;
  if (typeof st.from !== 'string' || !st.from) return false;
  const currentSection = sectionOf(parseHash(currentFull).path);
  const prevSection = typeof st.fromSection === 'string' && st.fromSection ? st.fromSection : sectionOf(parseHash(st.from).path);
  return prevSection === currentSection;
}

export function navigate(to: string, opts: { replace?: boolean } = {}) {
  const target = '#' + to;
  const st = state();
  if (opts.replace) {
    // A replace (query sync, redirect) stays on the same entry and keeps its origin.
    const next: NavState = { idx: idx() };
    if (typeof st?.from === 'string') next.from = st.from;
    if (typeof st?.fromSection === 'string') next.fromSection = st.fromSection;
    window.history.replaceState(next, '', target);
  } else if (window.location.hash !== target) {
    const current = parseHash(getHash());
    window.history.pushState({ idx: idx() + 1, from: current.full, fromSection: sectionOf(current.path) }, '', target);
  } else {
    return;
  }
  window.dispatchEvent(new Event(ROUTE_EVENT));
  window.scrollTo(0, 0);
}

/** Section back: history only within the current section, otherwise the parent `fallback` of this section. */
export function goBack(fallback: string) {
  const current = parseHash(getHash());
  if (shouldHistoryBack(current.full, state())) window.history.back();
  else navigate(fallback, { replace: true });
}

/** Browser history back regardless of section (player "collapse"), otherwise `fallback`. */
export function goBackHistory(fallback: string) {
  if (idx() > 0) window.history.back();
  else navigate(fallback, { replace: true });
}

/** Match "/album/:ref" against a path. Returns decoded params or null. */
export function matchPath(pattern: string, path: string): Record<string, string> | null {
  const ps = pattern.split('/').filter(Boolean);
  const xs = path.split('/').filter(Boolean);
  if (ps.length !== xs.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < ps.length; i++) {
    const p = ps[i];
    if (p.startsWith(':')) {
      try {
        params[p.slice(1)] = decodeURIComponent(xs[i]);
      } catch {
        params[p.slice(1)] = xs[i];
      }
    } else if (p !== xs[i]) {
      return null;
    }
  }
  return params;
}

type LinkProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> & { to: string; replace?: boolean };

export function Link({ to, replace, onClick, ...rest }: LinkProps) {
  const handle = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    navigate(to, { replace });
  };
  return <a href={'#' + to} onClick={handle} {...rest} />;
}

export const enc = encodeURIComponent;
