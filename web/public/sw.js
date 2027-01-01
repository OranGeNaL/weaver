/* Weaver service worker: app shell cache, Web Share Target, notification clicks.
   Never caches /api/*. BUILD_ID is stamped by vite.config.ts at build time. */
const BUILD_ID = '__BUILD_ID__';
const SHELL = `hm-shell-${BUILD_ID}`;
const ASSETS = 'hm-assets-v1'; // hashed file names: safe to keep across builds
const SHELL_URLS = ['/', '/manifest.webmanifest', '/icons/icon.svg', '/icons/icon-192.png', '/icons/badge-96.png'];

// Same layout as src/lib/shareStore.ts
const SHARE_DB = 'weaver-share';
const SHARE_STORE = 'shares';
const SHARE_KEY = 'pending';

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const shell = await caches.open(SHELL);
      await shell.addAll(SHELL_URLS);
      // Precache the hashed bundles referenced by index.html so the shell works offline right away.
      try {
        const html = await (await shell.match('/')).text();
        const urls = [...new Set([...html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)].map((m) => m[1]))];
        const assets = await caches.open(ASSETS);
        await assets.addAll(urls);
      } catch (e) {
        /* best effort */
      }
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keep = new Set([SHELL, ASSETS]);
      for (const key of await caches.keys()) if (!keep.has(key)) await caches.delete(key);
      await self.clients.claim();
    })(),
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return; // covers from Deezer etc.: browser cache
  if (isAdminPath(url.pathname)) return; // the admin panel is network-only and never part of the PWA shell

  if (req.method === 'POST' && url.pathname === '/share-target') {
    event.respondWith(handleShare(req));
    return;
  }
  if (req.method !== 'GET') return;
  if (url.pathname.startsWith('/api/') || url.pathname === '/healthz' || url.pathname.startsWith('/app/')) return;

  if (url.pathname.startsWith('/assets/')) {
    event.respondWith(cacheFirst(req, ASSETS));
    return;
  }
  if (req.mode === 'navigate' || url.pathname === '/' || url.pathname === '/index.html') {
    event.respondWith(networkFirstShell(req));
    return;
  }
  if (SHELL_URLS.includes(url.pathname) || url.pathname.startsWith('/icons/')) {
    event.respondWith(staleWhileRevalidate(req, SHELL));
  }
});

async function cacheFirst(req, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) cache.put(req, res.clone());
  return res;
}

function isAdminPath(pathname) {
  return pathname === '/admin' || pathname.startsWith('/admin/');
}

async function networkFirstShell(req) {
  if (isAdminPath(new URL(req.url).pathname)) return fetch(req);
  const cache = await caches.open(SHELL);
  try {
    const res = await fetch(req);
    if (res.ok && res.headers.get('content-type')?.includes('text/html')) cache.put('/', res.clone());
    return res;
  } catch (e) {
    const hit = (await cache.match('/')) || (await cache.match(req));
    if (hit) return hit;
    throw e;
  }
}

async function staleWhileRevalidate(req, cacheName) {
  const cache = await caches.open(cacheName);
  const hit = await cache.match(req);
  const net = fetch(req)
    .then((res) => {
      if (res.ok) cache.put(req, res.clone());
      return res;
    })
    .catch(() => hit);
  return hit || net;
}

// --- Web Share Target ------------------------------------------------------------------------------

function openShareDb() {
  return new Promise((resolve, reject) => {
    const r = indexedDB.open(SHARE_DB, 1);
    r.onupgradeneeded = () => r.result.createObjectStore(SHARE_STORE);
    r.onsuccess = () => resolve(r.result);
    r.onerror = () => reject(r.error);
  });
}

async function handleShare(req) {
  try {
    const site = (req.headers.get('sec-fetch-site') || '').trim().toLowerCase();
    const mode = (req.headers.get('sec-fetch-mode') || '').trim().toLowerCase();
    const origin = req.headers.get('origin');
    const originValue = origin === null ? null : origin.trim().toLowerCase();
    const expectedOrigin = self.location.origin.toLowerCase();
    const referer = req.headers.get('referer');

    if (site === 'cross-site') {
      return new Response('Cross-site share rejected', { status: 403 });
    }
    if (mode && mode !== 'navigate') {
      return new Response('Non-navigation share rejected', { status: 403 });
    }
    if (originValue !== null && originValue !== 'null' && originValue !== expectedOrigin) {
      return new Response('Foreign origin rejected', { status: 403 });
    }
    let refererOrigin = null;
    if (referer) {
      try {
        refererOrigin = new URL(referer).origin.toLowerCase();
      } catch (e) {
        return new Response('Bad referer', { status: 400 });
      }
      if (refererOrigin !== expectedOrigin) {
        return new Response('Foreign referer rejected', { status: 403 });
      }
    }

    // Android's Web Share Target may send an opaque `Origin: null`; a browser same-origin share can omit Origin.
    // Require a positive same-origin signal and fail closed when no provenance header is present at all.
    const sameOriginSignal =
      site === 'same-origin' || originValue === expectedOrigin || refererOrigin === expectedOrigin;
    if (originValue === 'null') {
      if (!sameOriginSignal) {
        return new Response('Null origin without same-origin signal rejected', { status: 403 });
      }
    } else if (originValue === null) {
      // `Sec-Fetch-Site: same-site` alone is not provenance: a sibling subdomain can send it without Origin.
      if (!sameOriginSignal) {
        return new Response('Share origin missing', { status: 403 });
      }
    } else if (!sameOriginSignal) {
      return new Response('Share verification failed', { status: 403 });
    }
    const form = await req.formData();
    const files = form.getAll('files').filter((f) => f && typeof f === 'object' && 'size' in f && f.size > 0);
    const title = String(form.get('title') || '');
    const text = String(form.get('text') || '');
    const url = String(form.get('url') || '');
    const MAX_FILES = 15;
    const MAX_BYTES = 200 * 1024 * 1024;
    const MAX_TEXT = 10000;
    if (files.length > MAX_FILES) {
      return new Response('Too many files', { status: 413 });
    }
    const total = files.reduce((sum, f) => sum + (Number(f.size) || 0), 0);
    if (total > MAX_BYTES) {
      return new Response('Share payload too large', { status: 413 });
    }
    if (title.length > MAX_TEXT || text.length > MAX_TEXT || url.length > MAX_TEXT) {
      return new Response('Share text too long', { status: 413 });
    }
    const payload = {
      id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
      files,
      title,
      text,
      url,
      ts: Date.now(),
    };
    const db = await openShareDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction(SHARE_STORE, 'readwrite');
      tx.objectStore(SHARE_STORE).put(payload, SHARE_KEY);
      tx.oncomplete = resolve;
      tx.onerror = () => reject(tx.error);
    });
    db.close();
    return Response.redirect(`${self.location.origin}/#/share`, 303);
  } catch (e) {
    // Could not store locally: let the server-side fallback handle it next time.
    return Response.redirect(`${self.location.origin}/#/assistant`, 303);
  }
}

// --- notifications -----------------------------------------------------------------------------------

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || '/#/downloads';
  event.waitUntil(
    (async () => {
      const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const c of all) {
        if (new URL(c.url).origin === self.location.origin) {
          await c.focus();
          if ('navigate' in c) return c.navigate(target);
          return;
        }
      }
      return self.clients.openWindow(target);
    })(),
  );
});
