// Tri Coach service worker.
//
// 1. Opens the app instantly. The page shell is kept in a cache on the device
//    and served from there at once, with no network in the way, while a fresh
//    copy is fetched behind it. When that copy differs (a deploy), it replaces
//    the cached one and the open page is told, so it can pick up the new
//    version straight away or on the next open. Only the shell is cached:
//    every /api/ request still goes to the server.
// 2. Receives push nudges and shows notifications.
const SHELL_CACHE = "tc-shell-v1";
const SHELL_URL = "/";

function isShellRequest(req) {
  if (req.method !== "GET" || req.mode !== "navigate") return false;
  const url = new URL(req.url);
  return url.origin === self.location.origin && url.pathname === "/";
}

// A copy worth keeping: the real page, not a proxy error from a machine that is
// still waking up.
function isGoodShell(res) {
  return !!res && res.ok && res.type === "basic" && res.status === 200
    && (res.headers.get("content-type") || "").includes("text/html");
}

async function fetchShell() {
  // `no-cache` revalidates with the server's ETag, so an unchanged shell costs
  // a 304 and the browser fills the body from its own HTTP cache.
  return fetch(SHELL_URL, { cache: "no-cache", credentials: "same-origin" });
}

async function tellPages(message) {
  const pages = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  for (const page of pages) page.postMessage(message);
}

async function refreshShell(cache, cached) {
  const res = await fetchShell();
  if (!isGoodShell(res)) return res;
  const before = cached && cached.headers.get("etag");
  const after = res.headers.get("etag");
  await cache.put(SHELL_URL, res.clone());
  if (cached && (!before || !after || before !== after)) {
    await tellPages({ type: "shell-updated" });
  }
  return res;
}

self.addEventListener("install", (event) => {
  // Keep a copy now, so the very next open is already instant.
  event.waitUntil((async () => {
    try {
      const res = await fetchShell();
      if (isGoodShell(res)) await (await caches.open(SHELL_CACHE)).put(SHELL_URL, res);
    } catch (e) { /* offline at install: the first open fills it */ }
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const names = await caches.keys();
    await Promise.all(names.filter((n) => n.startsWith("tc-shell-") && n !== SHELL_CACHE)
      .map((n) => caches.delete(n)));
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (!isShellRequest(req)) return;   // the network answers everything else, as before
  event.respondWith((async () => {
    const cache = await caches.open(SHELL_CACHE);
    const cached = await cache.match(SHELL_URL);
    const fresh = refreshShell(cache, cached);
    if (cached) {
      event.waitUntil(fresh.catch(() => {}));
      return cached;
    }
    return fresh;
  })());
});

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { title: "Tri Coach", body: event.data && event.data.text() }; }
  const title = data.title || "Tri Coach";
  const options = {
    body: data.body || "",
    tag: data.tag || "tricoach-nudge",
    icon: data.icon || "/static/icon.png",
    badge: "/static/icon.png",
    data: { url: "/" },
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const c of clients) { if ("focus" in c) return c.focus(); }
      if (self.clients.openWindow) return self.clients.openWindow("/");
    })
  );
});
