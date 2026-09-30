/* Service worker for the Nurse Roster web app (build-plan W4).
 *
 * Its job is installability + an app shell, NOT offline roster generation:
 * generating a week needs the server-side engine (OR-Tools), so that stays
 * online-only. Strategy: cache-first for static assets (CSS, icons, manifest);
 * network-first for page navigations, falling back to a cached offline page
 * when the network is unreachable.
 *
 * Rendered by the server (web.views.service_worker): stylesheet and script URLs
 * carry a content version (?v=), and CACHE_VERSION is derived from those same
 * versions, so any change ships a new worker that clears the old cache. Never
 * bump it by hand — see docs/decisions/011-static-assets-are-content-versioned.md. */
const CACHE_VERSION = {{ cache_version|tojson }};
const SHELL = {{ shell|tojson }};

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

  // Static assets: cache-first, filling the cache on the first good network hit.
  // A failed response (a 5xx mid-deploy, a 404) is passed through, never kept.
  event.respondWith(
    caches.match(request).then(
      (hit) =>
        hit ||
        fetch(request).then((response) => {
          if (response.ok) {
            const copy = response.clone();
            caches.open(CACHE_VERSION).then((cache) => cache.put(request, copy));
          }
          return response;
        })
    )
  );
});
