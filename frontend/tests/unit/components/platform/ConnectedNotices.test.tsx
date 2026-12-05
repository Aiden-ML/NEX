import { act, fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedNotices } from '@/components/platform/ConnectedNotices';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { backendApi } from '@/lib/backend';
import { notifications } from '@/lib/notifications';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
const push = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));

it('keeps private details in the workbench even when the OS notification fails', async () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'Notification');
  jest.useFakeTimers();
  const notification = jest.fn(() => {
    throw new Error('Browser delivery unavailable');
  });
  Object.assign(notification, { permission: 'granted' });
  Object.defineProperty(globalThis, 'Notification', { configurable: true, value: notification });
  const show = jest.spyOn(notifications, 'show').mockReturnValue(0);
  const dismiss = jest.spyOn(notifications, 'dismiss').mockReturnValue(0);
  const request = jest
    .fn()
    .mockResolvedValueOnce([])
    .mockResolvedValue([
      {
        id: 'receipt-1',
        title: '待办提醒：NOTIFY1201',
        content: '合成提醒',
        href: '/calendar?todo=todo-proof',
        created_at: 100,
        read_at: null,
      },
    ]);
  const post = jest.fn().mockResolvedValue({});
  jest
    .mocked(useBackend)
    .mockReturnValue({ api: { ...backendApi, request, post }, session: null, signOut: jest.fn() });
  jest
    .mocked(usePlatform)
    .mockReturnValue({ state: { preferences: { notifications: true } } } as ReturnType<
      typeof usePlatform
    >);
  try {
    const view = render(
      <UiLanguageProvider language="en">
        <ConnectedNotices />
      </UiLanguageProvider>
    );
    await act(async () => {
      await Promise.resolve();
    });
    await act(async () => {
      await jest.advanceTimersByTimeAsync(3000);
    });
    expect(notification).toHaveBeenCalledTimes(1);
    expect(notification).toHaveBeenCalledWith('New NEX notification', {
      body: 'Open the workbench to view details.',
      tag: 'receipt-1',
      requireInteraction: true,
    });
    expect(show).toHaveBeenCalledWith(
      expect.objectContaining({
        message:
          'The system notification could not be sent. The reminder is retained in your inbox.',
      })
    );
    fireEvent.keyDown(screen.getByRole('button', { name: 'Notifications (1 unread)' }), {
      key: 'Enter',
    });
    fireEvent.click(await screen.findByRole('button', { name: /待办提醒：NOTIFY1201/ }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/v1/workspace/notices/receipt-1/read', {})
    );
    expect(push).toHaveBeenCalledWith('/calendar?todo=todo-proof');
    await waitFor(() =>
      expect(
        screen.queryByRole('heading', { name: 'Notifications and reminders' })
      ).not.toBeInTheDocument()
    );
    expect(screen.getByRole('button', { name: 'Notifications' })).toBeVisible();
    const popup = show.mock.calls.find(([options]) => options.title === '待办提醒：NOTIFY1201')![0];
    expect(popup.onClick).toBeDefined();
    expect(popup.actionLabel).toBe('View details');
    await act(async () => {
      popup.onClick!();
    });
    expect(push).toHaveBeenCalledTimes(2);
    view.unmount();
    expect(dismiss).toHaveBeenCalledWith(0);
  } finally {
    show.mockRestore();
    dismiss.mockRestore();
    jest.useRealTimers();
    if (original) {
      Object.defineProperty(globalThis, 'Notification', original);
    } else {
      Reflect.deleteProperty(globalThis, 'Notification');
    }
  }
});
