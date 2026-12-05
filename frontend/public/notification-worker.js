/* Persistent desktop notifications only; this worker does not cache requests or subscribe to push. */
self.addEventListener('install', (event) => event.waitUntil(self.skipWaiting()));
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()));
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  event.waitUntil((async () => {
    const destination = new URL(event.notification.data?.href || '/calendar', self.location.origin);
    if (destination.origin !== self.location.origin) {
      return;
    }
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const existing = windows.find((client) => new URL(client.url).origin === destination.origin);
    if (existing) {
      const client = await existing.navigate(destination.href);
      await client?.focus();
    } else {
      await self.clients.openWindow(destination.href);
    }
  })());
});
