import { useEffect, useState } from 'react';

export const USER_TABS = [
  { value: 'overview', label: 'Обзор' },
  { value: 'listening', label: 'Прослушивания' },
  { value: 'taste', label: 'Вкус' },
  { value: 'map', label: 'Карта' },
  { value: 'mixes', label: 'Миксы' },
  { value: 'waves', label: 'Волна' },
] as const;

export type UserTab = (typeof USER_TABS)[number]['value'];

export type Route =
  | { screen: 'settings'; section: string | null; history: boolean }
  | { screen: 'users' }
  | { screen: 'user'; id: number; tab: UserTab }
  | { screen: 'oidc' };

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
  if (segments.length === 0) return { screen: 'settings', section: null, history: false };
  if (segments[0] === 'settings') {
    if (segments.length === 1) return { screen: 'settings', section: null, history: false };
    if (segments[1] === 'history') return { screen: 'settings', section: null, history: true };
    if (segments.length === 2) return { screen: 'settings', section: safeDecode(segments[1]), history: false };
    return { screen: 'settings', section: null, history: false };
  }
  if (segments[0] === 'users') {
    if (segments.length === 1) return { screen: 'users' };
    if (segments.length === 2) {
      const id = Number(segments[1]);
      if (Number.isInteger(id) && id > 0) {
        const query = new URLSearchParams(queryPart ?? '');
        return { screen: 'user', id, tab: tabOf(query.get('tab')) };
      }
    }
    return { screen: 'settings', section: null, history: false };
  }
  if (segments[0] === 'oidc' && segments.length === 1) return { screen: 'oidc' };
  return { screen: 'settings', section: null, history: false };
}

function currentHash(): string {
  return window.location.hash || '';
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parseHash(currentHash()));
  useEffect(() => {
    const sync = () => setRoute(parseHash(currentHash()));
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);
  return route;
}

export function navigateHash(hash: string, replace = false): void {
  const target = hash.startsWith('#') ? hash : `#${hash}`;
  if (currentHash() === target) return;
  if (replace) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${target}`);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
  } else {
    window.location.hash = target;
  }
}

export function userHash(id: number, tab: UserTab = 'overview'): string {
  return tab === 'overview' ? `#/users/${id}` : `#/users/${id}?tab=${tab}`;
}
