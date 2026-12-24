/* فقط یک کار: وقتی اینترنت قطع است، صفحه «اینترنت قطع است» را نشان بده.
   هیچ صفحه شخصی یا مالی ذخیره نمی‌شود تا داده کهنه یا متعلق به کاربر قبلی دیده نشود. */
const CACHE = 'setyar-v1';
self.addEventListener('install', (e) => {
  e.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    const page = await fetch('/offline', { credentials: 'omit' });
    const css = (await page.clone().text()).match(/\/static\/app\.css\?v=\w+/);
    await cache.put('/offline', page);
    if (css) await cache.add(css[0]);
    self.skipWaiting();
  })());
});
self.addEventListener('activate', (e) => e.waitUntil(clients.claim()));
self.addEventListener('fetch', (e) => {
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match('/offline')));
  } else if (new URL(e.request.url).pathname === '/static/app.css') {
    e.respondWith(fetch(e.request).catch(() => caches.match(e.request)));
  }
});
