import { WELCOME_NOTICE_TITLE } from './brand';
import type { PlatformState, Resource, WorkspaceSection } from './platform';

const anchor = '2026-11-26';
const file = (id: string, name: string, size: number) => ({
  id,
  name,
  size,
  type: name.endsWith('.pdf') ? 'application/pdf' : 'text/markdown',
});
const resource = (
  id: string,
  section: WorkspaceSection,
  name: string,
  description: string,
  kind: string,
  scope: Resource['scope'],
  tags: string[]
): Resource => ({
  id,
  section,
  name,
  description,
  kind,
  scope,
  tags,
  content: '',
  endpoint: '',
  updatedAt: anchor,
  files: [],
});

/** Clearly labelled, deterministic sample records make the complete interface reviewable without a backend. */
export function createPreviewState(): PlatformState {
  return {
    version: 1,
    webSearch: {
      engines: [
        {
          id: 'engine-tavily',
          name: 'Tavily 企业检索',
          provider: 'tavily',
          endpoint: 'https://api.tavily.com/search',
          credentialEnv: 'TAVILY_API_KEY',
          enabled: true,
        },
        {
          id: 'engine-searxng',
          name: 'SearXNG 内网聚合',
          provider: 'searxng',
          endpoint: 'http://search.intranet:8888/search',
          credentialEnv: '',
          enabled: true,
        },
        {
          id: 'engine-brave',
          name: 'Brave Web Search',
          provider: 'brave',
          endpoint: 'https://api.search.brave.com/res/v1/web/search',
          credentialEnv: 'BRAVE_SEARCH_KEY',
          enabled: false,
        },
      ],
      defaultId: 'engine-tavily',
    },
    personalFiles: [],
    profile: {
      name: '预览账号',
      bio: '把信息变成知识，让协作更加简单。',
      avatar: '',
      status: '在线',
      statusMessage: '',
      role: 'admin',
    },
    preferences: {
      notifications: false,
      memory: true,
      memoryContent:
        '# 长期记忆 (MEMORY.md)\n\n## 个人偏好\n- 输出报告优先使用中文结构化表格，关键数据附带来源引用。\n- 涉及指标口径时，优先对齐企业数据中台的 Cube 语义模型。\n\n## 当前项目背景\n- 正在推进 NEX 企业知识库与评测闭环建设。\n- 关注 RAG Triad 忠实度与幻觉率监控。',
      prompt:
        '请使用简体中文回答。\n回答保持清晰、准确，引用资料时注明来源。\n遇到不确定的信息，明确说明需要核实的部分。',
      agentInstructions:
        '# 工作约定\n\n- 开始任务前，先明确目标与约束。\n- 优先使用已授权的企业知识和服务。\n- 生成文件后提供下载入口。',
      background: '',
    },
    resources: [
      {
        ...resource(
          'kb-product',
          'knowledge',
          '产品与设计',
          '产品需求、交互规范和设计文档，保持团队理解一致。',
          '文件知识库',
          'personal',
          ['产品', '设计']
        ),
        files: [
          file('f1', '产品需求说明.pdf', 2841000),
          file('f2', '交互设计规范.pdf', 1524000),
          file('f3', '迭代计划.md', 24560),
        ],
      },
      {
        ...resource(
          'kb-research',
          'knowledge',
          '调研与灵感',
          '整理行业观察、研究笔记和有价值的参考资料。',
          '文件知识库',
          'personal',
          ['调研']
        ),
        files: [file('f4', '行业观察.md', 18400), file('f5', '用户访谈摘要.pdf', 834000)],
      },
      {
        ...resource(
          'kb-company',
          'knowledge',
          '企业制度与流程',
          '已授权的企业公共资料，可在许可范围内查阅。',
          '文件知识库',
          'enterprise',
          ['企业资料']
        ),
        files: [file('f6', '员工手册.pdf', 1256000), file('f7', '协作流程.pdf', 642000)],
      },
      {
        ...resource(
          'db-personal',
          'databases',
          '个人研究数据库',
          '用于整理调研记录与实验数据。',
          'PostgreSQL',
          'personal',
          ['研究']
        ),
        endpoint: '127.0.0.1:5432/research',
        content: 'research_notes\nexperiments',
      },
      {
        ...resource(
          'db-company',
          'databases',
          '企业业务数据',
          '授权查看的业务数据范围，原始数据保持只读。',
          'PostgreSQL',
          'enterprise',
          ['只读', '已授权']
        ),
        endpoint: 'data.intranet:5432/business',
        content: '公开业务视图\n月度汇总视图',
      },
      {
        ...resource(
          'skill-research',
          'skills',
          '资料调研',
          '检索、比对与归纳资料，输出有来源的调研结论。',
          'Markdown',
          'personal',
          ['研究']
        ),
        content:
          '# 资料调研\n\n## 目标\n围绕用户的问题收集资料，形成可追溯的结论。\n\n## 执行步骤\n1. 明确问题范围和时效要求。\n2. 检索已授权的知识来源。\n3. 比对不同来源，识别矛盾与缺口。\n4. 按主题归纳，并列出引用。\n\n## 输出要求\n- 区分事实与推断。\n- 无法核实的内容明确标注。',
      },
      {
        ...resource(
          'skill-report',
          'skills',
          '报告写作',
          '将结构化资料整理成层次清晰的工作报告。',
          'Markdown',
          'personal',
          ['写作']
        ),
        content: '# 报告写作\n\n先给出结论，再说明依据。\n使用简明的标题组织内容，保留引用来源。',
      },
      {
        ...resource(
          'tool-search',
          'tools',
          '企业资料检索',
          '检索当前账号获准访问的知识内容。',
          'HTTP',
          'enterprise',
          ['企业服务']
        ),
        endpoint: 'https://search.intranet/api/search',
        content: '{\n  "method": "POST",\n  "parameters": { "query": "string" }\n}',
      },
      {
        ...resource(
          'tool-python',
          'tools',
          '数据整理',
          '清洗和归纳结构化数据的工具定义。',
          'Python',
          'personal',
          ['数据']
        ),
        content:
          'def run(records):\n    """返回非空记录，仅为工具定义示例。"""\n    return [record for record in records if record]\n',
      },
    ],
    groups: [
      { id: 'g-product', name: '产品研发' },
      { id: 'g-personal', name: '个人整理' },
    ],
    chats: [
      {
        id: 'chat-research',
        name: '整理产品调研思路',
        groupId: 'g-product',
        messages: [
          { id: 'm1', author: '我', content: '帮我梳理产品调研的步骤。', time: '09:30' },
          {
            id: 'm2',
            author: '示例助手',
            content:
              '可以从目标、用户、竞品和结论四个部分展开。先明确本轮调研需要支持什么决策，再确定资料来源和访谈范围。\n\n这是一条展示排版的示例消息。新发送的内容不会触发模型调用。',
            time: '09:30',
          },
        ],
      },
      { id: 'chat-notes', name: '本周工作整理', groupId: 'g-personal', messages: [] },
    ],
    services: [
      {
        id: 'service-company',
        name: '企业通用助手',
        kind: 'enterprise',
        description: '管理员授权的内网模型服务',
        endpoint: 'http://llm.intranet/v1',
        model: 'Qwen3-32B',
        instructions: '',
        temperature: 0.7,
        maxTokens: 8192,
      },
      {
        id: 'service-research',
        name: '调研 Subagent',
        kind: 'agent',
        description: '围绕指定主题检索资料、整理引用',
        endpoint: '',
        model: '企业通用助手',
        instructions:
          '围绕用户给定的主题，使用获授权的知识和工具完成调研。\n优先核实来源，清楚区分事实与推断。',
        temperature: 0.4,
        maxTokens: 8192,
      },
    ],
    roles: [
      {
        id: 'role-staff',
        name: '基层员工',
        description: '使用企业公共知识和内网模型，不开放外部联网。',
        cloud: false,
        web: false,
        mcp: false,
        quota: 1000000,
        knowledge: ['kb-company'],
        databases: [],
        services: ['service-company'],
      },
      {
        id: 'role-engineer',
        name: '工程师',
        description: '可访问技术资料与授权业务视图，允许外部工具。',
        cloud: true,
        web: true,
        mcp: true,
        quota: 5000000,
        knowledge: ['kb-company'],
        databases: ['db-company'],
        services: ['service-company'],
      },
      {
        id: 'role-data',
        name: '数据维护师',
        description: '访问企业数据资源，限制云端模型和外部联网。',
        cloud: false,
        web: false,
        mcp: false,
        quota: 3000000,
        knowledge: ['kb-company'],
        databases: ['db-company'],
        services: ['service-company'],
      },
    ],
    members: [
      {
        id: 'member-chen',
        name: '陈序',
        email: 'chenxu@example.com',
        roleId: 'role-engineer',
        department: '产品研发',
      },
      {
        id: 'member-lin',
        name: '林禾',
        email: 'linhe@example.com',
        roleId: 'role-staff',
        department: '产品设计',
      },
      {
        id: 'member-zhou',
        name: '周然',
        email: 'zhouran@example.com',
        roleId: 'role-data',
        department: '数据平台',
      },
    ],
    requests: [
      {
        id: 'request-1',
        member: '陈序',
        capabilities: ['企业数据库', '外部联网'],
        granted: [],
        reason: '需要读取月度业务汇总视图，完成本轮产品调研。',
        status: 'pending',
        note: '',
        createdAt: anchor,
      },
      {
        id: 'request-2',
        member: '预览账号',
        capabilities: ['企业知识库'],
        granted: ['企业知识库'],
        reason: '查阅企业制度与流程。',
        status: 'approved',
        note: '已授权企业公共资料范围。',
        createdAt: '2026-11-24',
      },
    ],
    automations: [
      {
        id: 'auto-1',
        name: '每日工作简报',
        prompt: '整理今天的待办事项和需要关注的团队消息。',
        cycle: '每天',
        time: '09:00',
        enabled: true,
      },
      {
        id: 'auto-2',
        name: '每周资料整理',
        prompt: '汇总本周新增的资料，按主题归类并生成摘要。',
        cycle: '每周一',
        time: '17:30',
        enabled: false,
      },
    ],
    events: [
      {
        id: 'event-1',
        title: '产品方案讨论',
        start: `${anchor} 10:00:00`,
        end: `${anchor} 11:00:00`,
        color: 'indigo',
      },
      {
        id: 'event-2',
        title: '整理本周调研资料',
        start: `${anchor} 15:00:00`,
        end: `${anchor} 16:00:00`,
        color: 'teal',
      },
    ],
    channels: [
      {
        id: 'channel-product',
        name: '产品协作',
        kind: 'group',
        members: ['member-chen', 'member-lin', 'member-zhou'],
        messages: [
          {
            id: 'cm1',
            author: '陈序',
            content: '新的调研资料已经整理好了，下午一起讨论一下。',
            time: '10:24',
          },
          {
            id: 'cm2',
            author: '林禾',
            content: '好的，我会提前看一下产品需求部分。',
            time: '10:26',
          },
        ],
      },
      {
        id: 'channel-direct',
        name: '林禾',
        kind: 'direct',
        members: ['member-lin'],
        messages: [
          {
            id: 'cm3',
            author: '林禾',
            content: '交互规范已经更新，方便的时候一起过一下。',
            time: '昨天',
          },
        ],
      },
    ],
    notices: [
      {
        id: 'notice-1',
        title: WELCOME_NOTICE_TITLE,
        content: '这里可以管理知识、连接服务并与团队协作。当前展示的是前端示例数据。',
        kind: 'announcement',
        audience: '全体成员',
        date: anchor,
      },
    ],
  };
}

/** Example usage only; deterministic values are never presented as real account consumption. */
export function usageData() {
  const data: Record<string, number> = {};
  for (let index = 0; index < 365; index += 1) {
    const date = new Date(Date.UTC(2025, 10, 27 + index));
    data[date.toISOString().slice(0, 10)] =
      index % 7 === 0 || index % 11 === 0 ? 0 : (index * 37) % 125;
  }
  return data;
}
