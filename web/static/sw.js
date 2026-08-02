/* Service worker for the Nurse Roster web app (build-plan W4).
 *
 * Its job is installability + an app shell, NOT offline roster generation:
 * generating a week needs the server-side engine (OR-Tools), so that stays
 * online-only. Strategy: cache-first for static assets (CSS, icons, manifest);
 * network-first for page navigations, falling back to a cached offline page
 * when the network is unreachable. Bump CACHE_VERSION to retire an old cache. */
const CACHE_VERSION = "roster-v8"; // v8: landing review fixes — retire the cached landing.css/og-image
const SHELL = [
  "/static/style.css",
  "/static/fonts/source-serif-4-latin.woff2",
  "/manifest.webmanifest",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/offline",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_VERSION).then((cache) => cache.addAll(SHELL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((key) => key !== CACHE_VERSION).map((key) => caches.delete(key))
        )
      )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  // Page navigations: network-first, fall back to the offline page if offline.
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => caches.match("/offline")));
    return;
  }

  // Static assets: cache-first, filling the cache on the first network hit.
  event.respondWith(
    caches.match(request).then(
      (hit) =>
        hit ||
        fetch(request).then((response) => {
          const copy = response.clone();
          caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy));
          return response;
        })
    )
  );
});
