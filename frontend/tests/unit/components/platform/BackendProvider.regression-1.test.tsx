import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { BackendProvider, useBackend } from '@/components/platform/BackendProvider';
import { sessionVersionHeader } from '@/lib/backend';
import {
  bindLocalSpaceFolder,
  clearLocalSpaceBinding,
  getBoundLocalHandle,
  type LocalDirectoryHandle,
} from '@/lib/local-space';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/SignInRobot', () => ({ SignInRobot: () => null }));

// Regression: QA-SPACE-001 - signing out retained the previous account's local folder handle.
// Found by /qa on 2026-11-30. Report: docs/full-functional-acceptance.md
const originalFetch = globalThis.fetch;
const fetchBackend = jest.fn<Promise<Response>, Parameters<typeof fetch>>();
const pickerWindow = window as Window & {
  showDirectoryPicker?: () => Promise<LocalDirectoryHandle>;
};
const originalPicker = pickerWindow.showDirectoryPicker;
const connectedMember = {
  configured: true,
  session: { tenant_id: 'test', user_id: 'member', role: 'member', capabilities: [] },
  sessionVersion: 'fixture-session-version',
};
const json = (data: unknown, status = 200) =>
  ({
    ok: status < 400,
    status,
    headers: new Headers(),
    json: async () => data,
  }) as Response;

function Account() {
  const { api, session, signOut } = useBackend();
  return (
    <>
      <button type="button" onClick={() => void signOut()}>
        退出 {session?.user_id}
      </button>
      <button type="button" onClick={() => void api?.get('/v1/workspace/todos').catch(() => {})}>
        读取待办
      </button>
    </>
  );
}

function renderWorkbench() {
  return render(
    <BackendProvider>
      <Account />
    </BackendProvider>
  );
}

async function bindFixtureFolder() {
  const handle: LocalDirectoryHandle = {
    kind: 'directory',
    name: 'account-private-folder',
    entries: async function* () {},
    getDirectoryHandle: jest.fn(),
    getFileHandle: jest.fn(),
  };
  pickerWindow.showDirectoryPicker = jest.fn().mockResolvedValue(handle);
  await bindLocalSpaceFolder();
  expect(getBoundLocalHandle()).toBe(handle);
}

describe('authentication local folder cleanup', () => {
  beforeEach(() => {
    sessionStorage.clear();
    localStorage.clear();
    clearLocalSpaceBinding();
    globalThis.fetch = fetchBackend;
    fetchBackend.mockReset();
    fetchBackend.mockResolvedValueOnce(json(connectedMember));
  });
  afterEach(() => {
    clearLocalSpaceBinding();
    globalThis.fetch = originalFetch;
    pickerWindow.showDirectoryPicker = originalPicker;
  });

  it('disconnects the previous folder before displaying a loaded account', async () => {
    await bindFixtureFolder();
    renderWorkbench();
    expect(await screen.findByRole('button', { name: '退出 member' })).toBeInTheDocument();
    expect(getBoundLocalHandle()).toBeNull();
  });

  it('reloads the current account after a business request reports a changed session', async () => {
    renderWorkbench();
    const readTodos = await screen.findByRole('button', { name: '读取待办' });
    await bindFixtureFolder();
    fetchBackend
      .mockResolvedValueOnce(json({ error: 'Session changed' }, 412))
      .mockResolvedValueOnce(
        json({
          ...connectedMember,
          session: { ...connectedMember.session, user_id: 'another-member' },
          sessionVersion: 'another-version',
        })
      );

    fireEvent.click(readTodos);

    expect(await screen.findByRole('button', { name: '退出 another-member' })).toBeInTheDocument();
    expect(new Headers(fetchBackend.mock.calls[1][1]?.headers).get(sessionVersionHeader)).toBe(
      connectedMember.sessionVersion
    );
    expect(fetchBackend.mock.calls[2][0]).toBe('/api/nex-session');
    expect(getBoundLocalHandle()).toBeNull();
  });

  it('invalidates local folder access immediately when signing out', async () => {
    renderWorkbench();
    const signOut = await screen.findByRole('button', { name: '退出 member' });
    await bindFixtureFolder();
    fetchBackend.mockResolvedValueOnce(json(null, 204));
    fireEvent.click(signOut);
    expect(getBoundLocalHandle()).toBeNull();
    await waitFor(() =>
      expect(fetchBackend).toHaveBeenCalledWith(
        '/api/nex-session',
        expect.objectContaining({ method: 'DELETE' })
      )
    );
    expect(await screen.findByRole('heading', { name: '登录工作台' })).toBeInTheDocument();
    expect(localStorage.getItem('nex-session-change')).toBeTruthy();
  });

  it('returns to sign-in when a business request observes an expired session', async () => {
    renderWorkbench();
    const readTodos = await screen.findByRole('button', { name: '读取待办' });
    await bindFixtureFolder();
    fetchBackend
      .mockResolvedValueOnce(json({ error: 'Session expired' }, 401))
      .mockResolvedValueOnce(json({ configured: true, session: null }));

    fireEvent.click(readTodos);

    expect(await screen.findByRole('heading', { name: '登录工作台' })).toBeInTheDocument();
    expect(getBoundLocalHandle()).toBeNull();
    expect(fetchBackend.mock.calls.map(([url]) => url)).toEqual([
      '/api/nex-session',
      '/api/nex-backend/v1/workspace/todos',
      '/api/nex-session',
    ]);
  });

  it('notifies other tabs after a successful password login', async () => {
    fetchBackend
      .mockReset()
      .mockResolvedValueOnce(json({ configured: true, session: null }))
      .mockResolvedValueOnce(json(connectedMember));
    renderWorkbench();
    const signIn = await screen.findByRole('button', { name: '登录' });
    fireEvent.change(screen.getByRole('textbox', { name: '组织代码' }), {
      target: { value: 'fixture-org' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: '账号' }), {
      target: { value: 'member' },
    });
    fireEvent.change(screen.getByLabelText(/^密码/), { target: { value: 'fixture password' } });
    fireEvent.click(signIn);

    expect(await screen.findByRole('button', { name: '退出 member' })).toBeInTheDocument();
    const marker = localStorage.getItem('nex-session-change');
    expect(marker).toBeTruthy();
    expect(marker).not.toContain('fixture');
    expect(marker).not.toContain('member');
  });

  it('waits for a pending logout before another workbench sends its login request', async () => {
    const priorLocks = Object.getOwnPropertyDescriptor(navigator, 'locks');
    let tail = Promise.resolve();
    const request = jest.fn(
      (_name: string, _options: { mode: string }, operation: () => Promise<void>) => {
        const result = tail.then(operation);
        tail = result.catch(() => {});
        return result;
      }
    );
    Object.defineProperty(navigator, 'locks', { configurable: true, value: { request } });
    try {
      fetchBackend.mockResolvedValueOnce(json({ configured: true, session: null }));
      const firstTab = within(renderWorkbench().container);
      const secondTab = within(renderWorkbench().container);
      const signOut = await firstTab.findByRole('button', { name: '退出 member' });
      const signIn = await secondTab.findByRole('button', { name: '登录' });
      const pendingLogout = Promise.withResolvers<Response>();
      fetchBackend
        .mockReturnValueOnce(pendingLogout.promise)
        .mockResolvedValueOnce(json(connectedMember));

      fireEvent.click(signOut);
      await waitFor(() => expect(fetchBackend).toHaveBeenCalledTimes(3));
      fireEvent.change(secondTab.getByRole('textbox', { name: '组织代码' }), {
        target: { value: 'fixture-org' },
      });
      fireEvent.change(secondTab.getByRole('textbox', { name: '账号' }), {
        target: { value: 'member' },
      });
      fireEvent.change(secondTab.getByLabelText(/^密码/), {
        target: { value: 'fixture password' },
      });
      fireEvent.click(signIn);
      expect(request).toHaveBeenCalledTimes(2);
      expect(request.mock.calls[0][0]).toBe(request.mock.calls[1][0]);
      expect(fetchBackend).toHaveBeenCalledTimes(3);
      expect(new Headers(fetchBackend.mock.calls[2][1]?.headers).get(sessionVersionHeader)).toBe(
        connectedMember.sessionVersion
      );

      await act(async () => {
        pendingLogout.resolve(json(null, 204));
      });
      expect(await secondTab.findByRole('button', { name: '退出 member' })).toBeInTheDocument();
      expect(fetchBackend.mock.calls[3][1]?.method).toBe('POST');
    } finally {
      if (priorLocks) {
        Object.defineProperty(navigator, 'locks', priorLocks);
      } else {
        Reflect.deleteProperty(navigator, 'locks');
      }
    }
  });

  it('unmounts the current workbench until a session change in another tab is verified', async () => {
    renderWorkbench();
    await screen.findByRole('button', { name: '退出 member' });
    await bindFixtureFolder();
    fetchBackend.mockResolvedValueOnce(
      json({
        configured: true,
        session: { ...connectedMember.session, user_id: 'another-member' },
      })
    );

    fireEvent(
      window,
      new StorageEvent('storage', { key: 'nex-session-change', newValue: 'changed' })
    );

    expect(screen.queryByRole('button', { name: '退出 member' })).not.toBeInTheDocument();
    expect(getBoundLocalHandle()).toBeNull();
    expect(await screen.findByRole('button', { name: '退出 another-member' })).toBeInTheDocument();
  });

  it('keeps the selected folder when a focus recheck returns the same account', async () => {
    renderWorkbench();
    await screen.findByRole('button', { name: '退出 member' });
    await bindFixtureFolder();
    const boundFolder = getBoundLocalHandle();
    fetchBackend.mockResolvedValueOnce(json(connectedMember));

    await act(async () => {
      fireEvent.focus(window);
    });

    expect(fetchBackend).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('button', { name: '退出 member' })).toBeInTheDocument();
    expect(getBoundLocalHandle()).toBe(boundFolder);
  });

  it('leaves the workspace when the session no longer exists on focus', async () => {
    renderWorkbench();
    await screen.findByRole('button', { name: '退出 member' });
    await bindFixtureFolder();
    fetchBackend.mockResolvedValueOnce(json({ configured: true, session: null }));

    fireEvent.focus(window);

    expect(await screen.findByRole('heading', { name: '登录工作台' })).toBeInTheDocument();
    expect(getBoundLocalHandle()).toBeNull();
  });

  it('ignores a pending focus recheck superseded by a session change', async () => {
    renderWorkbench();
    await screen.findByRole('button', { name: '退出 member' });
    const earlierRecheck = Promise.withResolvers<Response>();
    fetchBackend
      .mockReturnValueOnce(earlierRecheck.promise)
      .mockResolvedValueOnce(json({ configured: true, session: null }));

    fireEvent.focus(window);
    fireEvent(
      window,
      new StorageEvent('storage', { key: 'nex-session-change', newValue: 'changed' })
    );
    await screen.findByRole('heading', { name: '登录工作台' });
    await act(async () => {
      earlierRecheck.resolve(json(connectedMember));
    });

    expect(screen.getByRole('heading', { name: '登录工作台' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '退出 member' })).not.toBeInTheDocument();
  });
});
