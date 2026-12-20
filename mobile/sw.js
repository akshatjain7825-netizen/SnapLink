const SHELL_CACHE = "snaplink-shell-v2-m6";
const STATIC_ASSETS = [
  "/",
  "/manifest.webmanifest",
  "/css/styles.css",
  "/js/app.js",
  "/js/camera.js",
  "/js/editor.js",
  "/js/share.js",
  "/js/inbox.js",
  "/js/history.js",
  "/js/scanner.js",
  "/js/studio.js",
  "/js/uploader.js",
  "/assets/icon-192.png",
  "/assets/icon-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(SHELL_CACHE).then((cache) => cache.addAll(STATIC_ASSETS)).then(() => self.skipWaiting())
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key.startsWith("snaplink-shell-") && key !== SHELL_CACHE)
            .map((key) => caches.delete(key))
        )
      )
      .then(() => self.clients.claim())
  );
});

function isPublicStaticShellRequest(url, method) {
  if (method !== "GET") return false;
  if (url.origin !== self.location.origin) return false;
  if (url.searchParams.has("token")) return false;
  if (url.pathname.startsWith("/api/")) return false;
  if (url.pathname === "/pair" || url.pathname === "/ca.crt") return false;
  return (
    url.pathname === "/" ||
    url.pathname === "/manifest.webmanifest" ||
    url.pathname.startsWith("/css/") ||
    url.pathname.startsWith("/js/") ||
    url.pathname.startsWith("/assets/")
  );
}

self.addEventListener("fetch", (event) => {
  const reqUrl = new URL(event.request.url);
  if (!isPublicStaticShellRequest(reqUrl, event.request.method)) {
    // Strictly never cache API calls, pairing tokens, certs, downloads, or uploads
    return;
  }

  // Network-first for shell files so upgrades apply immediately when receiver is reachable,
  // falling back cleanly to the static shell cache when disconnected.
  event.respondWith(
    fetch(event.request)
      .then((netResp) => {
        if (netResp && netResp.ok && netResp.type === "basic") {
          const clone = netResp.clone();
          caches.open(SHELL_CACHE).then((cache) => cache.put(event.request, clone));
        }
        return netResp;
      })
      .catch(() => caches.match(event.request))
  );
});
