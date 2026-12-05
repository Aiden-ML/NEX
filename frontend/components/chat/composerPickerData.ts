/** Reference categories and standalone command examples; connected commands use granted services. */
import {
  BookOpen,
  Briefcase,
  Database,
  FileText,
  Layers,
  MessageSquare,
  Paperclip,
  Plug,
  Sparkles,
} from 'lucide-react';
import { type ChatReference } from '@/lib/chat-references';

export type PickerOption = ChatReference & {
  description?: string;
  syntax?: string;
  scope?: string;
  localPath?: string;
};

export const referenceGroups = [
  { value: 'files', label: '个人空间文件', icon: FileText, kind: '个人文件' },
  { value: 'knowledge', label: '知识库', icon: BookOpen, kind: '知识库' },
  { value: 'databases', label: '数据库', icon: Database, kind: '数据库' },
  { value: 'chats', label: '对话', icon: MessageSquare, kind: '对话' },
];

export const commandGroups = [
  { value: 'longtask', label: 'LongTask', icon: Layers, kind: 'LongTask' },
  { value: 'business', label: '业务能力', icon: Briefcase, kind: '业务能力' },
  { value: 'skill', label: 'Skill', icon: Sparkles, kind: 'Skill' },
  { value: 'mcp', label: 'MCP', icon: Plug, kind: 'MCP' },
  { value: 'subagent', label: 'Subagent', icon: Briefcase, kind: 'Subagent' },
];

export const longTaskCommands: PickerOption[] = [
  {
    id: 'cmd-long-task',
    name: '长程任务',
    kind: 'LongTask',
    syntax: '/long-task',
    description: '启动多步骤后台长程规划、异步执行与阶段进度追踪',
    scope: 'LongTask',
  },
];

export const businessCapabilityCommands: PickerOption[] = [
  {
    id: 'biz-financial-audit',
    name: '财报指标核对与归因',
    kind: '业务能力',
    syntax: '/biz:financial-audit',
    description: '对齐年报原文与 Cube 语义层口径，生成带引用核对报告',
    scope: '业务能力',
  },
  {
    id: 'biz-cube-query',
    name: '经营指标查询',
    kind: '业务能力',
    syntax: '/biz:cube-metrics',
    description: '直连数据中台 Cube 语义层，查询部门与周期经营指标',
    scope: '业务能力',
  },
  {
    id: 'biz-compliance',
    name: '制度与合同合规审查',
    kind: '业务能力',
    syntax: '/biz:compliance-check',
    description: '对照企业制度库逐条核查条款风险与缺失项',
    scope: '业务能力',
  },
  {
    id: 'biz-research-report',
    name: '行业研报深度撰写',
    kind: '业务能力',
    syntax: '/biz:research-report',
    description: '综合内部知识库与外部检索资料输出结构化研究报告',
    scope: '业务能力',
  },
];

export const connectedReferenceGroups = [
  { value: 'documents', label: '已发布文档', icon: BookOpen, kind: '文档' },
  { value: 'attachments', label: '会话附件', icon: Paperclip, kind: '附件' },
];
