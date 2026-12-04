/* Kitwise offline support.
   The page itself is answered from the cache and refreshed in the background, so the app opens at once and
   picks up a new version on the following start. data.json and history.json are fetched fresh whenever the network allows. */
const PREFIX = 'kitwise-';
const CACHE = PREFIX + '3';
const SHELL = ['./', 'manifest.webmanifest', 'icons/icon-192.png', 'icons/icon-512.png', 'data.json', 'history.json'];

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key.startsWith(PREFIX) && key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  // only the app itself is kept offline; the camera pages, sitemap and the like go to the network as usual
  const scope = new URL(self.registration.scope).pathname;
  const inApp = url.pathname === scope || url.pathname === scope + 'index.html';
  if (request.mode === 'navigate' && !inApp) return;
  if (url.pathname.startsWith(scope + 'cameras/') || url.pathname.startsWith(scope + 'fonts/')) return;
  if (url.pathname.endsWith('/data.json')) event.respondWith(networkFirst(request, 'data.json'));
  else if (url.pathname.endsWith('/history.json')) event.respondWith(networkFirst(request, 'history.json'));
  else event.respondWith(cacheFirst(request, event));
});

async function networkFirst(request, name) {
  const cache = await caches.open(CACHE);
  try {
    const response = await fetch(request, { cache: 'no-store' });
    if (response.ok) await cache.put(name, response.clone());
    return response;
  } catch (error) {
    const kept = await cache.match(name);
    if (kept) return kept;
    throw error;
  }
}

async function cacheFirst(request, event) {
  const cache = await caches.open(CACHE);
  const key = request.mode === 'navigate' ? './' : request;
  const kept = await cache.match(key);
  const refresh = fetch(request).then((response) => {
    if (response.ok) cache.put(key, response.clone());
    return response;
  });
  if (!kept) return refresh;
  event.waitUntil(refresh.catch(() => {}));
  return kept;
}
