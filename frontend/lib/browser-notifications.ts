/** Retain fallback notification objects until their native window closes. */
const visibleNotifications = new Set<Notification>();

/** Submit a persistent OS notification; browser acceptance does not prove Windows displayed a banner. */
export async function sendBrowserNotification({
  title,
  body,
  tag,
  href,
}: {
  title: string;
  body: string;
  tag: string;
  href: string;
}) {
  if (typeof Notification === 'undefined' || Notification.permission !== 'granted') {
    throw new Error('Browser notification permission is required');
  }
  const destination = new URL(href, window.location.origin);
  if (destination.origin !== window.location.origin) {
    throw new Error('Notification destination must belong to this workspace');
  }
  if ('serviceWorker' in navigator) {
    const registration = await navigator.serviceWorker.register('/notification-worker.js', {
      scope: '/',
      updateViaCache: 'none',
    });
    if (!registration.active) {
      let timer: ReturnType<typeof setTimeout> | undefined;
      try {
        await Promise.race([
          navigator.serviceWorker.ready,
          new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error('Notification worker is unavailable')), 8000);
          }),
        ]);
      } finally {
        clearTimeout(timer);
      }
    }
    await registration.showNotification(title, {
      body,
      tag,
      icon: '/favicon.ico',
      data: { href: destination.pathname + destination.search },
      requireInteraction: true,
    });
    return;
  }
  const notification = new Notification(title, { body, tag, requireInteraction: true });
  visibleNotifications.add(notification);
  notification.onclose = () => visibleNotifications.delete(notification);
  notification.onerror = () => visibleNotifications.delete(notification);
  notification.onclick = () => {
    window.focus();
    window.location.assign(destination.href);
    notification.close();
    visibleNotifications.delete(notification);
  };
}

/** Observe browser permission without changing account preferences. */
export function observeBrowserNotificationPermission(
  onChange: (permission: NotificationPermission | 'unsupported') => void
): () => void {
  let active = true;
  let status: PermissionStatus | undefined;
  const refresh = () => {
    if (active) {
      onChange(typeof Notification === 'undefined' ? 'unsupported' : Notification.permission);
    }
  };
  refresh();
  window.addEventListener('focus', refresh);
  if (navigator.permissions?.query) {
    void navigator.permissions
      .query({ name: 'notifications' })
      .then((permission) => {
        if (active) {
          status = permission;
          status.addEventListener('change', refresh);
          refresh();
        }
      })
      .catch(() => {
        /* Browsers without permission observation still refresh on focus. */
      });
  }
  return () => {
    active = false;
    status?.removeEventListener('change', refresh);
    window.removeEventListener('focus', refresh);
  };
}

/** Request OS notification permission from a user gesture, with a bounded embedded-browser wait. */
export async function requestBrowserNotifications(): Promise<
  NotificationPermission | 'unsupported'
> {
  if (typeof Notification === 'undefined') {
    return 'unsupported';
  }
  if (Notification.permission !== 'default') {
    return Notification.permission;
  }
  let timeout: ReturnType<typeof setTimeout> | undefined;
  try {
    return await Promise.race([
      Notification.requestPermission(),
      new Promise<NotificationPermission>((resolve) => {
        timeout = setTimeout(() => resolve(Notification.permission), 8000);
      }),
    ]);
  } catch {
    return Notification.permission;
  } finally {
    clearTimeout(timeout);
  }
}
