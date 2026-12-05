/** Local service examples and model draft defaults; not an enterprise service catalogue. */
import { findProvider, type ModelProviderId } from './ModelProviderIcons';

export type PlatformServiceEntry = {
  id: string;
  name: string;
  category: '企业授权' | '公共市场';
  protocol: 'MCP' | 'HTTP API' | '内置引擎';
  description: string;
  endpoint: string;
  authorized: boolean;
  selfConfigurable: boolean;
  enabled: boolean;
  requestStatus: 'none' | 'pending' | 'approved';
  tags: string[];
};

export const initialCatalogServices: PlatformServiceEntry[] = [
  {
    id: 'svc-rag-search',
    name: '企业知识库检索引擎',
    category: '企业授权',
    protocol: '内置引擎',
    description: '混合向量与 BM25 检索，自动继承知识库 ACL 权限',
    endpoint: 'internal://rag-retriever/v1',
    authorized: true,
    selfConfigurable: false,
    enabled: true,
    requestStatus: 'approved',
    tags: ['RAG'],
  },
  {
    id: 'svc-long-task',
    name: '长程任务编排服务 (/long-task)',
    category: '企业授权',
    protocol: '内置引擎',
    description: '多步自主规划、断点恢复与异步执行追踪',
    endpoint: 'internal://long-task-orchestrator/v1',
    authorized: true,
    selfConfigurable: false,
    enabled: true,
    requestStatus: 'approved',
    tags: ['LongTask'],
  },
  {
    id: 'svc-cube-semantic',
    name: 'Cube 语义指标查询服务',
    category: '企业授权',
    protocol: 'MCP',
    description: '直连数据中台语义层，确保经营指标口径一致',
    endpoint: 'http://cube.intranet:4000/cubejs-api/v1',
    authorized: true,
    selfConfigurable: false,
    enabled: true,
    requestStatus: 'approved',
    tags: ['Cube'],
  },
  {
    id: 'svc-web-search',
    name: '外部联网检索网关',
    category: '公共市场',
    protocol: 'HTTP API',
    description: '通过企业 Tavily / SearXNG 实时检索公开互联网信息',
    endpoint: 'https://api.tavily.com/search',
    authorized: false,
    selfConfigurable: true,
    enabled: false,
    requestStatus: 'none',
    tags: ['联网搜索'],
  },
  {
    id: 'svc-code-sandbox',
    name: 'Python 数据分析沙箱',
    category: '公共市场',
    protocol: 'MCP',
    description: '隔离容器执行 Pandas、图表与文档解析脚本',
    endpoint: 'http://sandbox.intranet:8090/mcp',
    authorized: false,
    selfConfigurable: false,
    enabled: false,
    requestStatus: 'none',
    tags: ['代码执行'],
  },
  {
    id: 'svc-feishu-mcp',
    name: '飞书 / 企业文档同步 MCP',
    category: '公共市场',
    protocol: 'MCP',
    description: '读取云文档、多维表格与日程，支持自助配置接入',
    endpoint: 'https://open.feishu.cn/mcp/v1',
    authorized: false,
    selfConfigurable: true,
    enabled: false,
    requestStatus: 'none',
    tags: ['协同办公'],
  },
];

export type AddModelDraft = {
  editingId: string | null;
  kind: 'enterprise' | 'cloud';
  provider: ModelProviderId;
  endpoint: string;
  apiKey: string;
  manualModel: string;
  fetchedModels: string[];
  selectedModels: string[];
  supportsTools: boolean;
  supportsVision: boolean;
  supportsThinking: boolean;
  customProtocol: boolean;
  inputContextK: string;
  outputMaxK: string;
};

export const emptyAddModelDraft = (kind: 'enterprise' | 'cloud'): AddModelDraft => ({
  editingId: null,
  kind,
  provider: 'deepseek',
  endpoint: findProvider('deepseek').endpoint,
  apiKey: '',
  manualModel: '',
  fetchedModels: [],
  selectedModels: [],
  supportsTools: true,
  supportsVision: false,
  supportsThinking: false,
  customProtocol: false,
  inputContextK: '',
  outputMaxK: '',
});
