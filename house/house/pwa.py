from django.http import HttpResponse, JsonResponse


SERVICE_WORKER_SOURCE = """
const CACHE_NAME = "propertyempire-assets-v1";
const LOGO_URL = "/media/logopp.png";

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE_NAME).then((cache) => cache.add(LOGO_URL)));
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  const url = new URL(request.url);
  const cacheable = ["image", "style", "script", "font"].includes(request.destination);
  if (request.method !== "GET" || url.origin !== self.location.origin || !cacheable) {
    return;
  }
  event.respondWith(
    caches.match(request).then((cached) => cached || fetch(request).then((response) => {
      const copy = response.clone();
      caches.open(CACHE_NAME).then((cache) => cache.put(request, copy));
      return response;
    }))
  );
});
""".strip()


def service_worker(request):
    return HttpResponse(SERVICE_WORKER_SOURCE, content_type="application/javascript")


def manifest(request):
    return JsonResponse({
        "name": "PropertyEmpire",
        "short_name": "PropertyEmpire",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#f4f7fb",
        "theme_color": "#1877f2",
        "icons": [{
            "src": "/media/logopp.png",
            "sizes": "1254x1254",
            "type": "image/png",
            "purpose": "any maskable",
        }],
    }, content_type="application/manifest+json")
