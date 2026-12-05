import { z } from 'zod';
import { WELCOME_NOTICE_TITLE } from './brand';

/** Browser preview contracts. These records are not credentials, server grants or connected services. */
const resourceSchema = z.object({
  id: z.string(),
  section: z.enum(['knowledge', 'databases', 'skills', 'tools']),
  name: z.string().min(1),
  description: z.string(),
  kind: z.string(),
  scope: z.enum(['personal', 'enterprise']),
  tags: z.array(z.string()),
  content: z.string(),
  endpoint: z.string(),
  updatedAt: z.string(),
  editableBy: z.array(z.string()).optional(),
  files: z.array(
    z.object({ id: z.string(), name: z.string(), size: z.number(), type: z.string() })
  ),
});
const messageSchema = z.object({
  id: z.string(),
  author: z.string(),
  content: z.string(),
  time: z.string(),
  references: z.array(z.object({ id: z.string(), name: z.string(), kind: z.string() })).optional(),
  model: z.object({ connectionId: z.string(), id: z.string() }).optional(),
});
const searchEngineSchema = z.object({
  id: z.string(),
  name: z.string().min(1),
  provider: z.enum(['searxng', 'brave', 'tavily']),
  endpoint: z.string().url(),
  credentialEnv: z.string().regex(/^(?:[A-Za-z_][A-Za-z0-9_]*)?$/),
  enabled: z.boolean(),
});
const stateSchema = z.object({
  version: z.literal(1),
  profile: z.object({
    id: z.string().optional(),
    name: z.string(),
    bio: z.string(),
    position: z.string().max(120).optional(),
    avatar: z.string(),
    status: z.string(),
    statusMessage: z.string().max(80).default(''),
    role: z.enum(['admin', 'member']),
  }),
  preferences: z.object({
    notifications: z.boolean(),
    language: z.enum(['zh-CN', 'en']).optional(),
    messageQueueMode: z.enum(['queue', 'immediate']).optional(),
    executionPermission: z.enum(['read_only', 'confirm_write', 'auto_write']).optional(),
    memory: z.boolean(),
    memoryContent: z.string().optional(),
    allowMemberCloudModels: z.boolean().optional(),
    prompt: z.string(),
    agentInstructions: z.string(),
    background: z.string(),
    modelConnectionId: z.string().optional(),
    personalSpaceMode: z.enum(['cloud', 'local']).optional(),
    localFolderName: z.string().optional(),
  }),
  webSearch: z
    .object({
      engines: z.array(searchEngineSchema),
      defaultId: z.string().nullable(),
    })
    .default({ engines: [], defaultId: null }),
  resources: z.array(resourceSchema),
  personalFiles: z
    .array(
      z.object({
        id: z.string(),
        name: z.string(),
        size: z.number(),
        type: z.string(),
        kind: z.enum(['file', 'folder']).default('file'),
        parentId: z.string().nullable().default(null),
        trashed: z.boolean().optional(),
        trashRoot: z.string().optional(),
        storageId: z.string().optional(),
        updatedAt: z.string().optional(),
      })
    )
    .default([]),
  groups: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      pinned: z.boolean().optional(),
      archived: z.boolean().optional(),
    })
  ),
  chats: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      groupId: z.string().nullable(),
      pinned: z.boolean().optional(),
      archived: z.boolean().optional(),
      messages: z.array(messageSchema),
      modelConnectionId: z.string().optional(),
    })
  ),
  services: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      kind: z.enum(['enterprise', 'cloud', 'agent']),
      templateId: z.string().optional(),
      roleKey: z.string().optional(),
      provider: z.string().optional(),
      credentialEnv: z.string().optional(),
      contextWindow: z.number().int().positive().optional(),
      supportsTools: z.boolean().optional(),
      supportsVision: z.boolean().optional(),
      supportsThinking: z.boolean().optional(),
      customProtocol: z.boolean().optional(),
      authorized: z.boolean().optional(),
      requestStatus: z.enum(['none', 'pending', 'approved']).optional(),
      limits: z
        .object({
          steps: z.number().int().min(1).max(200).optional(),
          seconds: z.number().int().min(1).max(3600).optional(),
          costUsd: z.number().positive().optional(),
        })
        .optional(),
      enabled: z.boolean().optional(),
      toolIds: z.array(z.string()).optional(),
      skillIds: z.array(z.string()).optional(),
      endpoint: z.string(),
      description: z.string(),
      model: z.string(),
      instructions: z.string(),
      temperature: z.number(),
      maxTokens: z.number(),
    })
  ),
  roles: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      description: z.string(),
      cloud: z.boolean(),
      web: z.boolean(),
      mcp: z.boolean(),
      quota: z.number(),
      storageQuotaMb: z.number().min(64).max(102400).optional(),
      knowledge: z.array(z.string()),
      databases: z.array(z.string()),
      services: z.array(z.string()),
    })
  ),
  members: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      email: z.string(),
      roleId: z.string(),
      department: z.string(),
      storageQuotaMb: z.number().min(64).max(102400).optional(),
    })
  ),
  requests: z.array(
    z.object({
      id: z.string(),
      member: z.string(),
      capabilities: z.array(z.string()),
      granted: z.array(z.string()),
      reason: z.string(),
      status: z.enum(['pending', 'approved', 'partial', 'rejected']),
      note: z.string(),
      createdAt: z.string(),
    })
  ),
  automations: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      prompt: z.string(),
      cycle: z.string(),
      time: z.string(),
      enabled: z.boolean(),
      schedule: z
        .object({
          frequency: z.enum([
            'once',
            'daily',
            'weekdays',
            'weekends',
            'weekly',
            'monthly',
            'interval',
          ]),
          weekdays: z.array(z.number().int().min(1).max(7)),
          monthDay: z.string(),
          everyHours: z.number().int().min(1).max(24),
          date: z.string().nullable(),
        })
        .optional(),
      timezone: z.string().optional(),
    })
  ),
  events: z.array(
    z.object({
      id: z.string(),
      title: z.string(),
      start: z.string(),
      end: z.string(),
      color: z.string(),
    })
  ),
  channels: z.array(
    z.object({
      id: z.string(),
      name: z.string(),
      kind: z.enum(['direct', 'group']),
      members: z.array(z.string()),
      messages: z.array(messageSchema),
    })
  ),
  notices: z.array(
    z.object({
      id: z.string(),
      title: z.string(),
      content: z.string(),
      kind: z.enum(['notification', 'announcement']),
      audience: z.string(),
      date: z.string(),
      read: z.boolean().optional(),
    })
  ),
});

export type PlatformState = z.infer<typeof stateSchema>;
export type SearchEngine = z.infer<typeof searchEngineSchema>;
export type Resource = z.infer<typeof resourceSchema>;
export type WorkspaceSection = Resource['section'];
export type Service = PlatformState['services'][number];
export type PersonalEntry = PlatformState['personalFiles'][number];
export type PermissionRequest = PlatformState['requests'][number];
export type RoleRule = PlatformState['roles'][number];
export type ExecutionPermission = 'read_only' | 'confirm_write' | 'auto_write';

export const EXECUTION_PERMISSIONS: {
  value: ExecutionPermission;
  label: string;
  shortLabel: string;
  brief: string;
  description: string;
  isDefault?: boolean;
}[] = [
  {
    value: 'read_only',
    label: '只读模式',
    shortLabel: '只读',
    brief: '仅读取，禁止写入修改',
    description: '仅读取个人空间与企业资料，禁止模型执行任何写入操作。',
  },
  {
    value: 'confirm_write',
    label: '写入前确认',
    shortLabel: '写入确认',
    brief: '写入或修改前询问确认',
    description: '向个人空间写入或修改文件前需经你确认；企业库始终只读。',
    isDefault: true,
  },
  {
    value: 'auto_write',
    label: '自动写入',
    shortLabel: '自动写入',
    brief: '直接读写，无需逐次确认',
    description: '允许模型直接向个人空间创建、修改或删除文件；企业库始终只读。',
  },
];
export const DEFAULT_STORAGE_QUOTA_MB = 1024;

export function formatStorageQuota(mb: number): string {
  if (mb >= 1024) {
    const gb = mb / 1024;
    return Number.isInteger(gb) ? `${gb} GB` : `${gb.toFixed(1)} GB`;
  }
  return `${Math.round(mb)} MB`;
}

export function resolveMemberStorageQuotaMb(
  state: PlatformState,
  memberId?: string
): { mb: number; custom: boolean } {
  const targetId = memberId ?? state.profile.id;
  const member =
    state.members.find((item) => item.id === targetId) ??
    state.members.find((item) => item.name === state.profile.name);
  if (member?.storageQuotaMb) {
    return { mb: member.storageQuotaMb, custom: true };
  }
  const role = state.roles.find((item) => item.id === member?.roleId);
  if (role?.storageQuotaMb) {
    return { mb: role.storageQuotaMb, custom: false };
  }
  return { mb: DEFAULT_STORAGE_QUOTA_MB, custom: false };
}

export const STORAGE_KEY = 'nex-platform.preview.v1';
export const sections = { knowledge: '知识库', databases: '数据库', skills: '技能', tools: '工具' };
export const capabilities = ['企业知识库', '企业数据库', '云端模型', '外部联网'];

/** Enterprise edits require an explicit user grant in the workspace, or the administrator management page. Backend enforcement is still required. */
export function canEditResource(
  state: PlatformState,
  resource: Resource,
  management = false
): boolean {
  return (
    resource.scope === 'personal' ||
    (management && state.profile.role === 'admin') ||
    !!resource.editableBy?.includes(state.profile.id ?? 'preview-user')
  );
}

/** Apply the member's assigned rule to enterprise catalogues and chat references in the local preview. */
export function canViewResource(state: PlatformState, resource: Resource): boolean {
  if (resource.scope === 'personal' || state.profile.role === 'admin') {
    return true;
  }
  if (resource.section !== 'knowledge' && resource.section !== 'databases') {
    return true;
  }
  const member = state.members.find((item) => item.id === state.profile.id);
  const rule = state.roles.find(
    (item) => item.id === (member?.roleId ?? (state.profile.id ? undefined : 'role-staff'))
  );
  return !!rule?.[resource.section].includes(resource.id) || canEditResource(state, resource);
}

/** LLM choices come from model connections, never Subagent presets. Cloud visibility follows admin policy or admin role. */
export function availableChatModels(state: PlatformState): Service[] {
  return state.services.filter(
    (service) =>
      service.kind !== 'agent' &&
      service.enabled !== false &&
      service.model.trim().length > 0 &&
      (service.kind !== 'cloud' ||
        state.profile.role === 'admin' ||
        Boolean(state.preferences.allowMemberCloudModels))
  );
}

/** Parse once at the boundary; a corrupt snapshot must never be silently overwritten. */
export function parsePlatformState(raw: string): PlatformState {
  const state = stateSchema.parse(JSON.parse(raw));
  const welcomeNotice = state.notices.find(
    (notice) => notice.id === 'notice-1' && notice.title === '欢迎使用 NEX 工作平台'
  );
  if (welcomeNotice) {
    welcomeNotice.title = WELCOME_NOTICE_TITLE;
  }
  return state;
}

/** Approval decisions describe UI state only. Production authorization must be enforced by a backend. */
export function reviewRequest(
  request: PermissionRequest,
  status: PermissionRequest['status'],
  granted: string[],
  note: string
): PermissionRequest {
  if (status === 'pending') {
    throw new Error('请选择审批结果');
  }
  if ((status === 'rejected' || status === 'partial') && !note.trim()) {
    throw new Error('请填写审批说明');
  }
  if (granted.some((value) => !request.capabilities.includes(value))) {
    throw new Error('授权不能超出申请范围');
  }
  if (
    status === 'partial' &&
    (granted.length === 0 || new Set(granted).size >= request.capabilities.length)
  ) {
    throw new Error('部分授权需要选择部分申请项');
  }
  return {
    ...request,
    status,
    note: note.trim(),
    granted:
      status === 'approved'
        ? [...request.capabilities]
        : status === 'rejected'
          ? []
          : [...new Set(granted)],
  };
}

/** Removing an organizational group preserves the conversations it contained. */
export function removeGroup(
  state: PlatformState,
  groupId: string,
  deleteChats = false
): PlatformState {
  return {
    ...state,
    groups: state.groups.filter((group) => group.id !== groupId),
    chats: (deleteChats ? state.chats.filter((chat) => chat.groupId !== groupId) : state.chats).map(
      (chat) => (chat.groupId === groupId ? { ...chat, groupId: null } : chat)
    ),
  };
}

export function canOpenAdmin(role: PlatformState['profile']['role']) {
  return role === 'admin';
}

/** Format a stored date in the requested UI locale; keep invalid values unchanged. */
export function dateLabel(value: string, locale = 'zh-CN') {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? value
    : new Intl.DateTimeFormat(locale, {
        month: 'long',
        day: 'numeric',
        timeZone: 'Asia/Shanghai',
      }).format(date);
}

export function fileSize(size: number) {
  return size < 1024
    ? `${size} B`
    : size < 1048576
      ? `${(size / 1024).toFixed(1)} KB`
      : `${(size / 1048576).toFixed(1)} MB`;
}
