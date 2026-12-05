import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { runInNewContext } from 'node:vm';

/** Exercise the shipped worker script rather than duplicating its click implementation. */
it('opens and focuses the exact same-origin reminder and refuses external notification targets', async () => {
  const handlers: Record<string, (event: unknown) => void> = {};
  const focus = jest.fn().mockResolvedValue(undefined);
  const navigate = jest.fn().mockResolvedValue({ focus });
  const clients = {
    matchAll: jest
      .fn()
      .mockResolvedValue([{ url: 'http://localhost:3002/settings/general', navigate }]),
    openWindow: jest.fn().mockResolvedValue(undefined),
  };
  const source = readFileSync(join(process.cwd(), 'public/notification-worker.js'), 'utf8');
  runInNewContext(source, {
    URL,
    self: {
      location: { origin: 'http://localhost:3002' },
      clients,
      addEventListener: (name: string, callback: (event: unknown) => void) => {
        handlers[name] = callback;
      },
    },
  });
  const close = jest.fn();
  const click = async (href: string) => {
    let pending: Promise<unknown> | undefined;
    handlers.notificationclick({
      notification: { close, data: { href } },
      waitUntil: (result: Promise<unknown>) => {
        pending = result;
      },
    });
    await pending;
  };
  await click('/calendar?todo=owned-todo');
  expect(navigate).toHaveBeenCalledWith('http://localhost:3002/calendar?todo=owned-todo');
  expect(focus).toHaveBeenCalledTimes(1);
  clients.matchAll.mockResolvedValueOnce([]);
  await click('/calendar?todo=second-todo');
  expect(clients.openWindow).toHaveBeenCalledWith(
    'http://localhost:3002/calendar?todo=second-todo'
  );
  await click('https://outside.invalid/');
  expect(clients.matchAll).toHaveBeenCalledTimes(2);
  expect(clients.openWindow).toHaveBeenCalledTimes(1);
  expect(close).toHaveBeenCalledTimes(3);
});
