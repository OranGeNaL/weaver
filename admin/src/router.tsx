import { useEffect, useState, type AnchorHTMLAttributes, type MouseEvent } from 'react';

export const USER_TABS = [
  { value: 'overview', label: 'Обзор' },
  { value: 'listening', label: 'Прослушивания' },
  { value: 'taste', label: 'Вкус' },
  { value: 'map', label: 'Карта' },
  { value: 'mixes', label: 'Миксы' },
  { value: 'waves', label: 'Волна' },
] as const;

export type UserTab = (typeof USER_TABS)[number]['value'];

export type Route = { query: URLSearchParams } & (
  | { screen: 'settings'; section: string | null; history: boolean }
  | { screen: 'users' }
  | { screen: 'user'; id: number; tab: UserTab }
  | { screen: 'track'; id: number }
  | { screen: 'oidc' }
  | { screen: 'insights' }
  | { screen: 'taste' }
  | { screen: 'mix'; id: number }
  | { screen: 'wave'; sid: string }
  | { screen: 'storage' }
  | { screen: 'diagnostics' }
);

/** Fired by `navigate()` / `setQuery()` (`pushState`/`replaceState` do not fire `hashchange`). */
export const ROUTE_EVENT = 'hm:admin-route';

function tabOf(value: string | null): UserTab {
  return USER_TABS.find((tab) => tab.value === value)?.value ?? 'overview';
}

function safeDecode(value: string): string {
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

export function parseHash(raw: string): Route {
  const hash = raw.replace(/^#/, '');
  const [pathPart, queryPart] = hash.split('?', 2);
  const path = pathPart.replace(/^\/+/, '').replace(/\/+$/, '');
  const segments = path.split('/').filter(Boolean);
  const query = new URLSearchParams(queryPart ?? '');
  if (segments.length === 0) return { screen: 'settings', section: null, history: false, query };
  if (segments[0] === 'settings') {
    if (segments.length === 1) return { screen: 'settings', section: null, history: false, query };
    if (segments[1] === 'history') return { screen: 'settings', section: null, history: true, query };
    if (segments.length === 2) return { screen: 'settings', section: safeDecode(segments[1]), history: false, query };
    return { screen: 'settings', section: null, history: false, query };
  }
  if (segments[0] === 'users') {
    if (segments.length === 1) return { screen: 'users', query };
    if (segments.length === 2) {
      const id = Number(segments[1]);
      if (Number.isInteger(id) && id > 0) {
        return { screen: 'user', id, tab: tabOf(query.get('tab')), query };
      }
    }
    if (segments.length === 3 && segments[2] === 'track') {
      const id = Number(segments[1]);
      if (Number.isInteger(id) && id > 0) return { screen: 'track', id, query };
    }
    return { screen: 'settings', section: null, history: false, query };
  }
  if (segments.length === 1) {
    if (segments[0] === 'oidc') return { screen: 'oidc', query };
    if (segments[0] === 'insights') return { screen: 'insights', query };
    if (segments[0] === 'taste') return { screen: 'taste', query };
    if (segments[0] === 'diagnostics') return { screen: 'diagnostics', query };
    if (segments[0] === 'storage') return { screen: 'storage', query };
  }
  if (segments.length === 2 && segments[0] === 'mix') {
    const id = Number(segments[1]);
    if (Number.isInteger(id) && id > 0) return { screen: 'mix', id, query };
  }
  if (segments.length === 2 && segments[0] === 'wave') {
    return { screen: 'wave', sid: safeDecode(segments[1]), query };
  }
  return { screen: 'settings', section: null, history: false, query };
}

function currentHash(): string {
  return window.location.hash || '';
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(currentHash()));
  useEffect(() => {
    const sync = () => setRoute(parseHash(currentHash()));
    window.addEventListener('hashchange', sync);
    window.addEventListener(ROUTE_EVENT, sync);
    return () => {
      window.removeEventListener('hashchange', sync);
      window.removeEventListener(ROUTE_EVENT, sync);
    };
  }, []);
  return route;
}

export function navigateHash(hash: string, replace = false): void {
  const target = hash.startsWith('#') ? hash : `#${hash}`;
  if (currentHash() === target) return;
  if (replace) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${target}`);
    window.dispatchEvent(new Event(ROUTE_EVENT));
  } else {
    window.location.hash = target;
  }
}

/** Navigate to an in-panel path without `#`, e.g. `/users/3?tab=taste`. */
export function navigate(to: string, replace = false): void {
  navigateHash(`#${to.startsWith('/') ? to : `/${to}`}`, replace);
}

/** Back within the panel: the caller passes its parent route. */
export function goBack(fallback: string): void {
  navigate(fallback, true);
}

type LinkProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, 'href'> & { to: string; replace?: boolean };

/** In-panel hash link: `to` is a path without `#`, e.g. `/insights`. */
export function Link({ to, replace, onClick, ...rest }: LinkProps) {
  const handle = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    navigate(to, replace);
  };
  return <a href={`#${to.startsWith('/') ? to : `/${to}`}`} onClick={handle} {...rest} />;
}

export function userHash(id: number, tab: UserTab = 'overview'): string {
  return tab === 'overview' ? `#/users/${id}` : `#/users/${id}?tab=${tab}`;
}
