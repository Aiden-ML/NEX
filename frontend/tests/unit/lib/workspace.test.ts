import { automationSchedule, scheduleLabel, validateSchedule } from '@/lib/automation-schedule';
import {
  appendChatDraft,
  composerToken,
  referenceUrl,
  removeComposerToken,
} from '@/lib/chat-references';
import { mcpConfigDocument, parseMcpConfig, saveMcpConfig } from '@/lib/mcp-config';
import {
  checkPersonalName,
  movePersonalEntries,
  personalFilePath,
  restorePersonalEntry,
  trashPersonalEntry,
} from '@/lib/personal-space';
import {
  canEditResource,
  canViewResource,
  parsePlatformState,
  type PersonalEntry,
} from '@/lib/platform';
import { searchPlatform } from '@/lib/platform-search';
import { createPreviewState } from '@/lib/preview-data';
import { suggestSubagentRoleKey, validateSubagent } from '@/lib/subagent-config';

describe('Composer references', () => {
  it('appends an explicit temporary-chat handoff to the original draft and deduplicates references', () => {
    const file = { id: 'file-1', name: '草稿.md', kind: '个人文件' };
    const knowledge = { id: 'kb-company', name: '企业制度与流程', kind: '知识库' };
    const current = { input: '原来的问题', references: [file] };
    expect(
      appendChatDraft(current, { input: '确认后的方案', references: [knowledge, file] })
    ).toEqual({
      input: '原来的问题\n\n确认后的方案',
      references: [file, knowledge],
    });
    expect(current.input).toBe('原来的问题');
  });
  it('matches a typed reference at the cursor and removes only that token', () => {
    const input = '请核对 @报告/二月 里的数字';
    const token = composerToken(input, '请核对 @报告/二月'.length);
    expect(token?.query).toBe('报告/二月');
    expect(removeComposerToken(input, token ?? undefined)).toBe('请核对  里的数字');
    expect(composerToken('用 /报告', '用 /报告'.length)?.query).toBe('报告');
    expect(composerToken('demo@example.com', 'demo@example.com'.length)).toBeNull();
    expect(composerToken('https://example.com/a', 'https://example.com/a'.length)).toBeNull();
  });

  it('accepts ordinary web URLs without granting executable links', () => {
    expect(referenceUrl(' https://example.com/docs ')?.href).toBe('https://example.com/docs');
    expect(referenceUrl('file:///example.txt')).toBeNull();
    expect(referenceUrl('https://user:password@example.com/')).toBeNull();
  });
});

describe('Workspace search', () => {
  it('matches partial names, message content and files with direct destinations', () => {
    const state = createPreviewState();
    expect(searchPlatform(state, '产研')[0]).toMatchObject({
      kind: '对话',
      href: '/chat/chat-research',
    });
    expect(searchPlatform(state, '梳理产品调研的步骤')[0]).toMatchObject({ kind: '对话' });
    expect(searchPlatform(state, '员工手册')[0]).toMatchObject({
      kind: '文件',
      href: '/workspace/knowledge?resource=kb-company&file=f6',
    });
  });

  it('omits restricted enterprise files and entries in personal-space trash', () => {
    const state = createPreviewState();
    state.profile.role = 'member';
    state.profile.id = 'unassigned-member';
    state.personalFiles = [
      {
        id: 'removed',
        parentId: null,
        kind: 'file',
        name: '删除测试.md',
        size: 0,
        type: '',
        trashed: true,
      },
    ];
    expect(searchPlatform(state, '员工手册')).toEqual([]);
    expect(searchPlatform(state, '删除测试')).toEqual([]);
  });
});

describe('Subagent roles', () => {
  it('preserves older model selections and saves the role and limits alongside them', () => {
    const state = createPreviewState();
    const legacy = state.services.find((item) => item.kind === 'agent')!;
    expect(legacy.roleKey).toBeUndefined();
    const draft = {
      ...legacy,
      roleKey: suggestSubagentRoleKey(state.services, legacy.id),
      limits: { seconds: 240 },
    };
    expect(validateSubagent(draft)).toBe('');
    state.services = state.services.map((item) => (item.id === draft.id ? draft : item));
    const restored = parsePlatformState(JSON.stringify(state)).services.find(
      (item) => item.id === draft.id
    );
    expect(restored).toMatchObject({
      roleKey: draft.roleKey,
      model: legacy.model,
      limits: { seconds: 240 },
    });
  });

  it('suggests a distinct role for each template instance and flags invalid limits', () => {
    const state = createPreviewState();
    const original = state.services.find((item) => item.kind === 'agent')!;
    const saved = { ...original, roleKey: 'research' };
    expect(suggestSubagentRoleKey([saved], 'research')).toBe('research-2');
    expect(validateSubagent(saved)).toBe('');
    expect(validateSubagent({ ...saved, limits: { steps: 0 } })).toContain('最大步数');
  });
});

describe('MCP configuration editor', () => {
  it('imports remote and local entries and edits an existing entry in place', () => {
    const original = createPreviewState();
    const servers = parseMcpConfig(
      JSON.stringify({
        mcpServers: {
          docs: {
            type: 'streamable-http',
            url: 'https://example.com/mcp',
            description: '文档',
            headers: { Authorization: `Bearer \${DOCS_TOKEN}` },
            allow_tools: ['search'],
            read_only_tools: ['search'],
          },
          local: { command: 'python', args: ['server.py'] },
        },
      })
    );
    const imported = saveMcpConfig(original, servers);
    const docs = imported.resources.find((item) => item.name === 'docs')!;
    expect(docs).toMatchObject({ description: '文档', endpoint: 'https://example.com/mcp' });
    expect(JSON.parse(docs.content)).toMatchObject({
      transport: 'http',
      bearer_token_env: 'DOCS_TOKEN',
      read_only_tools: ['search'],
    });
    expect(servers[1].config.transport).toBe('stdio');
    const edited = saveMcpConfig(
      imported,
      parseMcpConfig(mcpConfigDocument(docs).replace('"docs"', '"docs-new"')),
      docs.id
    );
    expect(edited.resources.find((item) => item.id === docs.id)).toMatchObject({
      name: 'docs-new',
      description: '文档',
    });
    expect(edited.resources).toHaveLength(original.resources.length + 2);
  });

  it('rejects invalid transport and duplicate names without changing the existing state', () => {
    expect(() =>
      parseMcpConfig('{"mcpServers":{"bad":{"command":"python","url":"https://example.com/mcp"}}}')
    ).toThrow('传输方式');
    const original = createPreviewState();
    const servers = parseMcpConfig(
      '{"mcpServers":{"repeat":{"command":"python"},"REPEAT":{"command":"python"}}}'
    );
    expect(() => saveMcpConfig(original, servers)).toThrow('已存在');
    expect(original.resources.some((item) => item.name === 'repeat')).toBe(false);
  });
});

describe('Workspace resource edit grants', () => {
  it('keeps enterprise resources read-only in the workspace until explicitly granted', () => {
    const state = createPreviewState();
    const resource = state.resources.find((item) => item.id === 'kb-company')!;
    expect(canEditResource(state, resource)).toBe(false);
    expect(canEditResource(state, resource, true)).toBe(true);
    state.profile.role = 'member';
    state.profile.id = 'member-one';
    expect(canEditResource(state, resource, true)).toBe(false);
    resource.editableBy = ['member-one'];
    expect(canEditResource(state, resource)).toBe(true);
    state.profile.id = 'member-two';
    expect(canEditResource(state, resource)).toBe(false);
  });

  it('uses each member rule to decide which enterprise resources appear', () => {
    const state = createPreviewState();
    const database = state.resources.find((item) => item.id === 'db-company')!;
    const knowledge = state.resources.find((item) => item.id === 'kb-company')!;
    state.profile.role = 'member';
    state.profile.id = 'member-lin';
    expect(canViewResource(state, knowledge)).toBe(true);
    expect(canViewResource(state, database)).toBe(false);
    state.profile.id = 'member-chen';
    expect(canViewResource(state, database)).toBe(true);
    expect(canEditResource(state, database)).toBe(false);
  });
});

describe('Personal space hierarchy', () => {
  const entry = (
    id: string,
    name: string,
    kind: PersonalEntry['kind'],
    parentId: string | null
  ): PersonalEntry => ({ id, name, kind, parentId, size: 0, type: '' });
  const setup = () => ({
    ...createPreviewState(),
    personalFiles: [
      entry('folder', '资料', 'folder', null),
      entry('nested', '调研', 'folder', 'folder'),
      entry('file', '笔记.md', 'file', 'nested'),
      entry('loose', '下载.md', 'file', null),
    ],
  });
  it('preserves existing file metadata and assigns legacy files to the root', () => {
    const legacy = {
      ...createPreviewState(),
      personalFiles: [{ id: 'old', name: 'old.md', size: 20, type: 'text/plain' }],
    };
    const restored = parsePlatformState(JSON.stringify(legacy));
    expect(restored.personalFiles[0]).toMatchObject({ id: 'old', kind: 'file', parentId: null });
  });
  it('rejects folder cycles and duplicate names without changing the original', () => {
    const state = setup();
    expect(() => movePersonalEntries(state, ['folder'], 'nested')).toThrow('不能移动');
    expect(personalFilePath(state.personalFiles, 'file')).toBe('资料/调研/笔记.md');
    expect(() => checkPersonalName(state.personalFiles, '../bad', null)).toThrow();
    expect(() => checkPersonalName(state.personalFiles, '资料', null)).toThrow('同名');
    expect(state.personalFiles[0].parentId).toBeNull();
  });
  it('moves a file, and recovers a trashed folder together with its contents', () => {
    const state = setup();
    const moved = movePersonalEntries(state, ['loose'], 'nested');
    expect(personalFilePath(moved.personalFiles, 'loose')).toBe('资料/调研/下载.md');
    const removed = trashPersonalEntry(moved, 'folder');
    expect(removed.personalFiles.every((item) => item.trashed)).toBe(true);
    const restored = restorePersonalEntry(removed, 'folder');
    expect(restored.personalFiles.every((item) => !item.trashed)).toBe(true);
    expect(personalFilePath(restored.personalFiles, 'file')).toBe('资料/调研/笔记.md');
  });
});

describe('Selectable automation schedules', () => {
  it('retains old weekly selections and supports custom weekdays and month-end', () => {
    const old = createPreviewState().automations[1];
    const schedule = automationSchedule(old);
    expect(schedule.weekdays).toEqual([1]);
    expect(scheduleLabel({ ...schedule, weekdays: [7, 2, 4] })).toBe('每周 周二、周四、周日');
    expect(scheduleLabel({ ...schedule, frequency: 'monthly', monthDay: 'last' })).toBe(
      '每月最后一天'
    );
  });
  it('requires a date for single execution and at least one weekday for weekly schedules', () => {
    const schedule = automationSchedule(createPreviewState().automations[0]);
    expect(() => validateSchedule({ ...schedule, frequency: 'once', date: null })).toThrow();
    expect(() => validateSchedule({ ...schedule, frequency: 'weekly', weekdays: [] })).toThrow();
  });
});
