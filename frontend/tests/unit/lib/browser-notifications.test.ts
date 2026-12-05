import {
  observeBrowserNotificationPermission,
  requestBrowserNotifications,
  sendBrowserNotification,
} from '@/lib/browser-notifications';

describe('notification permission results', () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'Notification');
  afterEach(() => {
    jest.useRealTimers();
    if (original) {
      Object.defineProperty(globalThis, 'Notification', original);
    } else {
      Reflect.deleteProperty(globalThis, 'Notification');
    }
  });
  it('does not claim permission when an embedded browser never settles its prompt', async () => {
    jest.useFakeTimers();
    Object.defineProperty(globalThis, 'Notification', {
      configurable: true,
      value: { permission: 'default', requestPermission: () => new Promise(() => {}) },
    });
    const result = requestBrowserNotifications();
    await jest.advanceTimersByTimeAsync(8000);
    await expect(result).resolves.toBe('default');
  });
  it('preserves the actual denied state and does not prompt again', async () => {
    const prompt = jest.fn();
    Object.defineProperty(globalThis, 'Notification', {
      configurable: true,
      value: { permission: 'denied', requestPermission: prompt },
    });
    await expect(requestBrowserNotifications()).resolves.toBe('denied');
    expect(prompt).not.toHaveBeenCalled();
  });
  it('submits persistent desktop notifications with the exact same-origin destination and propagates OS submission errors', async () => {
    const previous = Object.getOwnPropertyDescriptor(navigator, 'serviceWorker');
    const showNotification = jest.fn().mockResolvedValue(undefined);
    const register = jest.fn().mockResolvedValue({ active: {}, showNotification });
    Object.defineProperty(globalThis, 'Notification', {
      configurable: true,
      value: { permission: 'granted' },
    });
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: { register } });
    try {
      const message = {
        title: 'Fixture reminder',
        body: 'Saved todo',
        tag: 'receipt-1',
        href: '/calendar?todo=todo-proof',
      };
      await sendBrowserNotification(message);
      expect(register).toHaveBeenCalledWith('/notification-worker.js', {
        scope: '/',
        updateViaCache: 'none',
      });
      expect(showNotification).toHaveBeenCalledWith(
        'Fixture reminder',
        expect.objectContaining({ data: { href: message.href }, requireInteraction: true })
      );
      await expect(
        sendBrowserNotification({ ...message, href: 'https://outside.invalid/' })
      ).rejects.toThrow('must belong');
      expect(showNotification).toHaveBeenCalledTimes(1);
      showNotification.mockRejectedValueOnce(new Error('OS refused'));
      await expect(sendBrowserNotification(message)).rejects.toThrow('OS refused');
    } finally {
      if (previous) {
        Object.defineProperty(navigator, 'serviceWorker', previous);
      } else {
        Reflect.deleteProperty(navigator, 'serviceWorker');
      }
    }
  });
  it('observes a late browser grant and stops observing after the settings view is closed', async () => {
    const originalPermissions = Object.getOwnPropertyDescriptor(navigator, 'permissions');
    const permission = new EventTarget();
    const notifications = { permission: 'default' };
    Object.defineProperty(globalThis, 'Notification', { configurable: true, value: notifications });
    Object.defineProperty(navigator, 'permissions', {
      configurable: true,
      value: { query: async () => permission },
    });
    const changed = jest.fn();
    try {
      const stop = observeBrowserNotificationPermission(changed);
      await Promise.resolve();
      notifications.permission = 'granted';
      permission.dispatchEvent(new Event('change'));
      expect(changed).toHaveBeenLastCalledWith('granted');
      stop();
      notifications.permission = 'denied';
      permission.dispatchEvent(new Event('change'));
      window.dispatchEvent(new Event('focus'));
      expect(changed).toHaveBeenLastCalledWith('granted');
    } finally {
      if (originalPermissions) {
        Object.defineProperty(navigator, 'permissions', originalPermissions);
      } else {
        Reflect.deleteProperty(navigator, 'permissions');
      }
    }
  });
});
