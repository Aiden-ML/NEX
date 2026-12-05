/** Server-owned personal settings; identity and permissions are intentionally excluded. */
import type { PlatformState } from './platform';

export const userSettingsPath = '/v1/workspace/settings';
export type UserSettingsSnapshot = {
  revision: number;
  username: string;
  profile: Pick<
    PlatformState['profile'],
    'name' | 'bio' | 'avatar' | 'status' | 'statusMessage' | 'position'
  >;
  preferences: Pick<
    PlatformState['preferences'],
    | 'notifications'
    | 'messageQueueMode'
    | 'executionPermission'
    | 'memory'
    | 'memoryContent'
    | 'prompt'
    | 'agentInstructions'
    | 'background'
    | 'language'
  >;
};

/** Keep device bindings and model selection separate from synchronized personal settings. */
export function settingsFields(state: PlatformState) {
  const { name, bio, avatar, status, statusMessage, position } = state.profile;
  const {
    notifications,
    messageQueueMode,
    executionPermission,
    memory,
    memoryContent,
    prompt,
    agentInstructions,
    background,
    language,
  } = state.preferences;
  return {
    profile: { name, bio, avatar, status, statusMessage, position: position ?? '' },
    preferences: {
      notifications,
      messageQueueMode: messageQueueMode ?? 'queue',
      executionPermission: executionPermission ?? 'confirm_write',
      memory,
      memoryContent: memoryContent ?? '',
      prompt,
      agentInstructions,
      background,
      language: language ?? 'zh-CN',
    },
  };
}

export function applyUserSettings(
  state: PlatformState,
  settings: UserSettingsSnapshot
): PlatformState {
  return {
    ...state,
    profile: { ...state.profile, ...settings.profile },
    preferences: { ...state.preferences, ...settings.preferences },
  };
}
