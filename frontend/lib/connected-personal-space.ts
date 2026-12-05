/** Server-authoritative directories with revision checks and account-scoped local preferences. */
import type { backendApi } from './backend';
import { parsePlatformState, type PersonalEntry, type PlatformState } from './platform';
import {
  userSettingsPath,
  applyUserSettings,
  settingsFields,
  type UserSettingsSnapshot,
} from './user-settings';
import { personalSpacePath } from './workspace-api';

export type PersonalSpaceSnapshot = {
  revision: number;
  entries: PersonalEntry[];
  used_bytes: number;
  quota_bytes: number;
  settings?: UserSettingsSnapshot;
};

/**
 * Read the latest directory inside the browser lock, then commit to the server.
 * Cross-browser writers are protected by the server revision. Local legacy file
 * metadata remains intact; it is never treated as uploaded server content.
 * A cancelled account cannot submit a queued mutation or publish its result.
 */
export async function commitConnectedState(
  api: typeof backendApi,
  key: string,
  initialState: () => PlatformState,
  mutator: (current: PlatformState) => PlatformState,
  signal: AbortSignal,
  syncSettings = false
): Promise<PersonalSpaceSnapshot> {
  if (!navigator.locks?.request) {
    throw new Error('此浏览器不支持安全的跨标签页保存，请使用支持 Web Locks 的浏览器。');
  }
  return navigator.locks.request(key, { mode: 'exclusive' }, async () => {
    signal.throwIfAborted();
    const raw = localStorage.getItem(key);
    const local = raw ? parsePlatformState(raw) : initialState();
    let cloud = await api.request<PersonalSpaceSnapshot>(personalSpacePath, { signal });
    signal.throwIfAborted();
    let current = { ...local, personalFiles: cloud.entries };
    let settings = syncSettings
      ? await api.request<UserSettingsSnapshot>(userSettingsPath, { signal })
      : undefined;
    signal.throwIfAborted();
    if (settings) {
      current = applyUserSettings(current, settings);
    }
    // Normalize both sides so server JSON key order cannot create a directory write.
    current = parsePlatformState(JSON.stringify(current));
    let next = parsePlatformState(JSON.stringify(mutator(current)));
    if (
      settings &&
      JSON.stringify(settingsFields(next)) !== JSON.stringify(settingsFields(current))
    ) {
      settings = await api.request<UserSettingsSnapshot>(userSettingsPath, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: settings.revision, ...settingsFields(next) }),
        signal,
      });
      next = applyUserSettings(next, settings);
    }
    if (JSON.stringify(next.personalFiles) !== JSON.stringify(current.personalFiles)) {
      cloud = await api.request<PersonalSpaceSnapshot>(personalSpacePath, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: cloud.revision, entries: next.personalFiles }),
        signal,
      });
    }
    signal.throwIfAborted();
    localStorage.setItem(key, JSON.stringify({ ...next, personalFiles: local.personalFiles }));
    return { ...cloud, ...(settings ? { settings } : {}) };
  });
}
