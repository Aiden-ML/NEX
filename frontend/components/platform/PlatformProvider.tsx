'use client';

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';
import { describeBackendError, type BackendSession } from '@/lib/backend';
import { commitConnectedState, type PersonalSpaceSnapshot } from '@/lib/connected-personal-space';
import { notifications } from '@/lib/notifications';
import { parsePlatformState, STORAGE_KEY, type PlatformState } from '@/lib/platform';
import { commitPlatformState } from '@/lib/platform-storage';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import {
  applyUserSettings,
  userSettingsPath,
  type UserSettingsSnapshot,
} from '@/lib/user-settings';
import { personalSpacePath } from '@/lib/workspace-api';
import { useBackend } from './BackendProvider';

const changeEvent = 'nex-platform-change';
const emptySnapshot = () => null;
function snapshot(key: string) {
  try {
    return localStorage.getItem(key);
  } catch {
    return 'unavailable';
  }
}
function subscribe(callback: () => void) {
  window.addEventListener('storage', callback);
  window.addEventListener(changeEvent, callback);
  return () => {
    window.removeEventListener('storage', callback);
    window.removeEventListener(changeEvent, callback);
  };
}
type PlatformContext = {
  state: PlatformState;
  storageError: boolean;
  settingsError?: string;
  personalSpace?: {
    loading: boolean;
    error: string;
    reload: () => void;
    snapshot?: PersonalSpaceSnapshot;
  };
  /** Resolve true only after the locked commit; failures notify and resolve false. */
  update: (mutator: (current: PlatformState) => PlatformState) => Promise<boolean>;
};
const Context = createContext<PlatformContext | null>(null);

function accountState(session: BackendSession): PlatformState {
  const defaults = createPreviewState();
  return {
    ...defaults,
    profile: {
      id: session.user_id,
      role: session.role,
      name: session.username ?? session.user_id,
      avatar: '',
      bio: '',
      status: '在线',
      statusMessage: '',
    },
    preferences: {
      notifications: true,
      memory: true,
      prompt: '',
      agentInstructions: '',
      background: '',
    },
    webSearch: { engines: [], defaultId: null },
    resources: [],
    personalFiles: [],
    groups: [],
    chats: [],
    services: [],
    roles: [],
    members: [],
    requests: [],
    automations: [],
    events: [],
    channels: [],
    notices: [],
  };
}

/** Keep local-only preferences per authenticated account, isolated from preview records. */
export function PlatformProvider({ children }: { children: ReactNode }) {
  const { session, previewRole, api } = useBackend();
  const [cloud, setCloud] = useState<PersonalSpaceSnapshot>();
  const [cloudError, setCloudError] = useState('');
  const [cloudRevision, setCloudRevision] = useState(0);
  const [settings, setSettings] = useState<{ key: string; snapshot: UserSettingsSnapshot }>();
  const [settingsError, setSettingsError] = useState('');
  const accountController = useRef<AbortController | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    accountController.current = controller;
    return () => controller.abort();
  }, []);
  useEffect(() => {
    if (!api) {
      return;
    }
    const controller = new AbortController();
    setCloudError('');
    void api
      .request<PersonalSpaceSnapshot>(personalSpacePath, { signal: controller.signal })
      .then((snapshot) => {
        if (!controller.signal.aborted) {
          setCloud((current) =>
            !current || snapshot.revision > current.revision
              ? snapshot
              : snapshot.revision === current.revision
                ? { ...snapshot, used_bytes: Math.max(snapshot.used_bytes, current.used_bytes) }
                : current
          );
        }
      })
      .catch((error: unknown) => {
        if (!controller.signal.aborted) {
          setCloudError(describeBackendError(error));
        }
      });
    return () => controller.abort();
  }, [api, cloudRevision]);
  const key = session
    ? `${STORAGE_KEY}.${encodeURIComponent(JSON.stringify([session.tenant_id, session.user_id]))}`
    : STORAGE_KEY;
  useEffect(() => {
    if (!api) {
      return;
    }
    const controller = new AbortController();
    void api
      .request<UserSettingsSnapshot>(userSettingsPath, { signal: controller.signal })
      .then((snapshot) => {
        if (!controller.signal.aborted) {
          setSettings((current) =>
            current?.key === key && current.snapshot.revision > snapshot.revision
              ? current
              : { key, snapshot }
          );
          setSettingsError('');
        }
      })
      .catch((failure: unknown) => {
        if (!controller.signal.aborted) {
          setSettingsError(describeBackendError(failure));
        }
      });
    return () => controller.abort();
  }, [api, key, cloudRevision]);
  useEffect(() => {
    if (!api) {
      return;
    }
    const reload = (event: StorageEvent) => {
      if (event.key === key) {
        setCloudRevision((revision) => revision + 1);
      }
    };
    window.addEventListener('storage', reload);
    return () => window.removeEventListener('storage', reload);
  }, [api, key]);
  const readSnapshot = useCallback(() => snapshot(key), [key]);
  const initialState = useCallback(
    () => (session ? accountState(session) : createPreviewState()),
    [session]
  );
  const raw = useSyncExternalStore(subscribe, readSnapshot, emptySnapshot);
  const parsed = useMemo(() => {
    try {
      const state = raw ? parsePlatformState(raw) : initialState();
      if (session) {
        state.profile = { ...state.profile, id: session.user_id, role: session.role };
      } else if (previewRole) {
        state.profile = { ...state.profile, role: previewRole };
      }
      return { state, storageError: false };
    } catch {
      return { state: initialState(), storageError: true };
    }
  }, [initialState, previewRole, raw, session]);
  const update = useCallback(
    async (mutator: (current: PlatformState) => PlatformState) => {
      try {
        if (api) {
          const signal = accountController.current?.signal;
          if (!signal) {
            throw new Error('账号尚未准备好，请稍后重试。');
          }
          const committed = await commitConnectedState(
            api,
            key,
            initialState,
            mutator,
            signal,
            true
          );
          setCloud(committed);
          if (committed.settings) {
            setSettings({ key, snapshot: committed.settings });
            setSettingsError('');
          }
          setCloudError('');
        } else {
          await commitPlatformState(mutator, key, initialState);
        }
        window.dispatchEvent(new Event(changeEvent));
        return true;
      } catch (error) {
        notifications.show({
          title: '未能保存',
          message:
            error instanceof Error && !error.message.includes('[')
              ? error.message
              : '请检查浏览器存储。已有内容未被覆盖。',
          color: 'red',
        });
        return false;
      }
    },
    [api, initialState, key]
  );
  const value = api
    ? {
        ...parsed,
        state: {
          ...(settings?.key === key
            ? applyUserSettings(parsed.state, settings.snapshot)
            : parsed.state),
          personalFiles: cloud?.entries ?? [],
        },
        settingsError,
        personalSpace: {
          loading: !cloud && !cloudError,
          error: cloudError,
          snapshot: cloud,
          reload: () => setCloudRevision((revision) => revision + 1),
        },
        update,
      }
    : { ...parsed, update };
  const language = value.state.preferences.language ?? 'zh-CN';
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);
  return (
    <Context.Provider value={value}>
      <UiLanguageProvider language={language}>{children}</UiLanguageProvider>
    </Context.Provider>
  );
}

export function usePlatform() {
  const context = useContext(Context);
  if (!context) {
    throw new Error('usePlatform must be used within PlatformProvider');
  }
  return context;
}
