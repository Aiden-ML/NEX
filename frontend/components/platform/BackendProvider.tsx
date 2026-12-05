'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import {
  browserRequest,
  createBackendApi,
  describeBackendError,
  sessionVersionHeader,
  type BackendSession,
  type SignInRequest,
} from '@/lib/backend';
import { clearLocalSpaceBinding } from '@/lib/local-space';
import { SignInPage } from './SignInPage';

type Connection = {
  configured: boolean;
  session: BackendSession | null;
  sessionVersion?: string;
};
type PreviewRole = 'admin' | 'member';
type BackendContext = {
  session: BackendSession | null;
  api: ReturnType<typeof createBackendApi> | null;
  previewRole?: PreviewRole | null;
  setPreviewRole?: (role: PreviewRole) => void;
  signOut: () => Promise<void>;
};

const PREVIEW_AUTH_KEY = 'nex-preview-auth';
const SESSION_CHANGE_KEY = 'nex-session-change';

/** Serialize requests that write the shared cookie in browsers that offer origin locks. */
function changeBrowserSession<T>(operation: () => Promise<T>): Promise<T> {
  if (navigator.locks?.request) {
    return navigator.locks.request(SESSION_CHANGE_KEY, { mode: 'exclusive' }, operation);
  }
  return operation();
}

function accountKey(session: BackendSession | null | undefined) {
  return session ? JSON.stringify([session.tenant_id, session.user_id]) : null;
}

function notifySessionChange() {
  try {
    // Other tabs use the signal to reload the shared cookie's session from the server.
    localStorage.setItem(SESSION_CHANGE_KEY, `${Date.now()}-${Math.random()}`);
  } catch {
    /* The focused tab can recheck its session when storage is restricted. */
  }
}

const Context = createContext<BackendContext>({
  session: null,
  api: null,
  previewRole: null,
  setPreviewRole: () => {},
  signOut: async () => {},
});

export function useBackend() {
  return useContext(Context);
}

/** Authenticate the connected workbench before mounting any workspace data views. */
export function BackendProvider({ children }: { children: ReactNode }) {
  const [connection, setConnection] = useState<Connection>();
  const currentConnection = useRef<Connection>(undefined);
  const sessionRequest = useRef<AbortController>(null);
  const [previewRole, setPreviewRoleState] = useState<PreviewRole | null>(null);
  const [previewHydrated, setPreviewHydrated] = useState(false);
  const [error, setError] = useState('');
  const [working, setWorking] = useState(false);

  useEffect(() => {
    try {
      const saved = sessionStorage.getItem(PREVIEW_AUTH_KEY);
      if (saved === 'admin' || saved === 'member') {
        setPreviewRoleState(saved);
      }
    } catch {
      /* Ignore restricted session storage. */
    } finally {
      setPreviewHydrated(true);
    }
  }, []);

  const setPreviewRole = useCallback((role: PreviewRole) => {
    clearLocalSpaceBinding();
    setPreviewRoleState(role);
    try {
      sessionStorage.setItem(PREVIEW_AUTH_KEY, role);
    } catch {
      /* Session storage is optional. */
    }
  }, []);

  const replaceConnection = useCallback((next?: Connection) => {
    const current = currentConnection.current;
    if (
      current?.configured !== next?.configured ||
      accountKey(current?.session) !== accountKey(next?.session)
    ) {
      clearLocalSpaceBinding();
    }
    currentConnection.current = next;
    setConnection(next);
  }, []);

  const load = useCallback(async () => {
    sessionRequest.current?.abort();
    const controller = new AbortController();
    sessionRequest.current = controller;
    setError('');
    try {
      const next = await browserRequest<Connection>('/api/nex-session', {
        signal: controller.signal,
      });
      if (!controller.signal.aborted) {
        replaceConnection(next);
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        replaceConnection();
        setError(describeBackendError(failure));
      }
    }
  }, [replaceConnection]);

  const version = connection?.sessionVersion;
  const api = useMemo(
    () =>
      createBackendApi(version, () => {
        if (currentConnection.current?.sessionVersion === version) {
          replaceConnection();
          void load();
        }
      }),
    [load, replaceConnection, version]
  );

  useEffect(() => {
    function handleSessionChange(event: StorageEvent) {
      if (
        event.key === SESSION_CHANGE_KEY &&
        event.newValue &&
        currentConnection.current?.configured !== false
      ) {
        replaceConnection();
        void load();
      }
    }
    function recheckActiveSession() {
      if (currentConnection.current?.configured) {
        void load();
      }
    }
    function handlePageShow(event: PageTransitionEvent) {
      if (event.persisted) {
        recheckActiveSession();
      }
    }

    window.addEventListener('storage', handleSessionChange);
    window.addEventListener('focus', recheckActiveSession);
    window.addEventListener('pageshow', handlePageShow);
    void load();
    return () => {
      sessionRequest.current?.abort();
      window.removeEventListener('storage', handleSessionChange);
      window.removeEventListener('focus', recheckActiveSession);
      window.removeEventListener('pageshow', handlePageShow);
    };
  }, [load, replaceConnection]);

  async function signIn(payload: SignInRequest) {
    if (connection && !connection.configured) {
      setPreviewRole('admin');
      return;
    }
    setWorking(true);
    setError('');
    try {
      await changeBrowserSession(async () => {
        const next = await browserRequest<Connection>('/api/nex-session', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        sessionRequest.current?.abort();
        replaceConnection(next);
        notifySessionChange();
      });
    } catch (failure) {
      setError(
        describeBackendError(
          failure,
          'token' in payload
            ? undefined
            : {
                401: '组织代码、账号或密码有误。',
                404: '当前后端未启用组织账号登录。',
                409: '该组织代码已被使用。',
              }
        )
      );
    } finally {
      setWorking(false);
    }
  }

  const signOut = useCallback(async () => {
    clearLocalSpaceBinding();
    if (connection && !connection.configured) {
      setPreviewRoleState(null);
      try {
        sessionStorage.removeItem(PREVIEW_AUTH_KEY);
      } catch {
        /* Session storage is optional. */
      }
      return;
    }
    try {
      await changeBrowserSession(async () => {
        await browserRequest<void>('/api/nex-session', {
          method: 'DELETE',
          headers: connection?.sessionVersion
            ? { [sessionVersionHeader]: connection.sessionVersion }
            : undefined,
        });
        sessionRequest.current?.abort();
        replaceConnection({ configured: true, session: null });
        notifySessionChange();
      });
    } catch (failure) {
      void load();
      throw failure;
    }
  }, [connection, load, replaceConnection]);

  if (connection && (connection.session || (!connection.configured && previewRole))) {
    const session = connection.session;
    return (
      <Context.Provider
        key={accountKey(session) ?? `preview-${previewRole}`}
        value={{
          session,
          api: session ? api : null,
          previewRole,
          setPreviewRole,
          signOut,
        }}
      >
        {children}
      </Context.Provider>
    );
  }

  const isPreview = Boolean(connection && !connection.configured && previewHydrated);

  return (
    <SignInPage
      canSignIn={Boolean(connection?.configured)}
      previewMode={isPreview}
      isSubmitting={working}
      error={error}
      onClearError={() => setError('')}
      onSignIn={signIn}
      onEnterPreview={setPreviewRole}
      onRetry={() => void load()}
    />
  );
}
