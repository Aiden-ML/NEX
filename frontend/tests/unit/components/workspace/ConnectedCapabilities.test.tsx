import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { PlatformProvider } from '@/components/platform/PlatformProvider';
import { ToolsPage } from '@/components/workspace/ToolsPage';
import { createPreviewState } from '@/lib/preview-data';
import { settingsFields } from '@/lib/user-settings';
import { render } from '@/tests/helpers';

const sessionPath = '/api/nex-session';
const catalogPath = '/api/nex-backend/v1/capabilities';
const session = {
  configured: true,
  session: {
    tenant_id: 'test-tenant',
    user_id: 'researcher',
    role: 'member',
    agent_available: false,
    model_id: null,
    long_horizon_available: false,
    capabilities: ['local_mcp'],
  },
};
const catalog = [
  {
    name: 'rag_search',
    description: '检索当前用户有权访问的企业资料。',
    input_schema: {
      properties: {
        query: { type: 'string', minLength: 1, maxLength: 20000 },
        limit: { type: 'integer', minimum: 1, maximum: 100, default: 5 },
      },
      required: ['query'],
    },
  },
  {
    name: 'research',
    description: '围绕主题开展调研。',
    input_schema: {
      properties: {
        topic: { type: 'string' },
        questions: { type: 'array', items: { type: 'string' }, maxItems: 8, default: [] },
        scope: { type: 'string', enum: ['internal', 'web', 'all'], default: 'all' },
      },
      required: ['topic'],
    },
  },
  {
    name: 'financial_analysis',
    description: '查询财务三表和同行比较。',
    input_schema: {
      properties: {
        ticker: { type: 'string' },
        analysis: {
          type: 'string',
          enum: ['auto', 'financial_statements', 'peer_comparison'],
          default: 'auto',
        },
        report_date: {
          anyOf: [{ type: 'string', format: 'date' }, { type: 'null' }],
          default: null,
        },
        include_market_data: { type: 'boolean', default: false },
        peers: {
          anyOf: [{ type: 'array', items: { type: 'string' }, maxItems: 10 }, { type: 'null' }],
          default: null,
        },
      },
      required: ['ticker'],
    },
  },
];

const jsonResponse = (data: unknown, status = 200) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    json: async () => data,
  }) as Response;

const originalFetch = globalThis.fetch;
const fetchBackend = jest.fn<Promise<Response>, Parameters<typeof fetch>>();

function renderTools() {
  return render(
    <BackendProvider>
      <PlatformProvider>
        <ToolsPage />
      </PlatformProvider>
    </BackendProvider>
  );
}

function execution(
  capability: string,
  output: {
    status?: string;
    evidence?: unknown[];
    warnings?: string[];
    structured_data?: object;
  } = {}
) {
  return jsonResponse({
    run_id: `run_${capability}`,
    capability,
    output: {
      status: 'success',
      summary: '',
      warnings: [],
      evidence: [],
      structured_data: {},
      ...output,
    },
    trace: { tool_name: capability, latency_ms: 1500 },
  });
}

describe('Tools workspace business capabilities', () => {
  const filtersSchema = {
    type: 'object',
    additionalProperties: { type: 'string', maxLength: 512 },
    maxProperties: 20,
    propertyNames: { minLength: 1, maxLength: 128 },
  };
  beforeEach(() => {
    localStorage.clear();
    fetchBackend.mockReset();
    // Personal directory/settings are provider dependencies, not capability calls.
    globalThis.fetch = (url, init) =>
      url === '/api/nex-backend/v1/workspace/personal-space'
        ? Promise.resolve(
            jsonResponse({ revision: 0, entries: [], quota_bytes: 1024, used_bytes: 0 })
          )
        : url === '/api/nex-backend/v1/workspace/settings'
          ? Promise.resolve(
              jsonResponse({
                revision: 0,
                username: 'researcher',
                ...settingsFields(createPreviewState()),
              })
            )
          : fetchBackend(url, init);
    fetchBackend.mockResolvedValueOnce(jsonResponse(session));
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('selects authorized published report versions and preserves multiple source IDs for decisions', async () => {
    fetchBackend
      .mockResolvedValueOnce(
        jsonResponse([
          {
            name: 'decision_support',
            description: 'Evidence-based options',
            input_schema: {
              properties: {
                topic: { type: 'string' },
                document_version_ids: {
                  type: 'array',
                  items: { type: 'string' },
                  maxItems: 5,
                  default: [],
                },
                options: { type: 'array', items: { type: 'string' }, maxItems: 6, default: [] },
              },
              required: ['topic'],
            },
          },
        ])
      )
      .mockResolvedValueOnce(
        jsonResponse({
          items: [
            { id: 'docver_report', name: '中文完整财报', version: 2, status: 'published' },
            { id: 'docver_plan', name: '中文预算方案', version: 1, status: 'published' },
            { id: 'docver_draft', name: '未发布草稿', version: 1, status: 'draft' },
          ],
          next_after_key: null,
        })
      )
      .mockResolvedValueOnce(execution('decision_support'));
    renderTools();
    const documents = await screen.findByRole('listbox', { name: '已发布依据文档' });
    expect(screen.queryByRole('option', { name: '未发布草稿 · v1' })).not.toBeInTheDocument();
    expect(screen.getByRole('option', { name: '中文完整财报 · v2' })).toHaveValue('docver_report');
    for (const option of Array.from((documents as HTMLSelectElement).options)) {
      option.selected = ['docver_report', 'docver_plan'].includes(option.value);
    }
    fireEvent.change(documents);
    fireEvent.change(screen.getByRole('textbox', { name: '调研主题' }), {
      target: { value: '中文预算决策' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: '可选方案' }), {
      target: { value: '方案甲\n方案乙' },
    });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    await waitFor(() =>
      expect(fetchBackend).toHaveBeenCalledWith(
        `${catalogPath}/decision_support/execute`,
        expect.objectContaining({
          method: 'POST',
          body: JSON.stringify({
            arguments: {
              topic: '中文预算决策',
              document_version_ids: ['docver_report', 'docver_plan'],
              options: ['方案甲', '方案乙'],
            },
          }),
        })
      )
    );
  });

  it('queries an authorized named database using validated string filters, never sending invalid JSON values', async () => {
    fetchBackend
      .mockResolvedValueOnce(
        jsonResponse([
          ...catalog,
          {
            name: 'query_database',
            description: '只读查询',
            input_schema: {
              properties: {
                source_id: { type: 'string' },
                filters: filtersSchema,
                limit: { type: 'integer', default: 50 },
              },
              required: ['source_id'],
            },
          },
        ])
      )
      .mockResolvedValueOnce(
        jsonResponse([{ id: 'source-finance', name: 'Finance view', kind: 'database' }])
      )
      .mockResolvedValueOnce(
        execution('query_database', { structured_data: { rows: [['finance', '1440.00']] } })
      );
    renderTools();
    fireEvent.change(await screen.findByRole('combobox', { name: '选择业务能力' }), {
      target: { value: 'query_database' },
    });
    expect(await screen.findByRole('option', { name: 'Finance view' })).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: '数据源' }), {
      target: { value: 'source-finance' },
    });
    fireEvent.change(screen.getByRole('textbox', { name: '筛选条件' }), {
      target: { value: '{"department":7}' },
    });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(await screen.findByText('请检查筛选条件的格式或数量。')).toBeInTheDocument();
    expect(fetchBackend).toHaveBeenCalledTimes(3);
    fireEvent.change(screen.getByRole('textbox', { name: '筛选条件' }), {
      target: { value: '{"department":"finance"}' },
    });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(await screen.findByText(/run_query_database/)).toBeInTheDocument();
    expect(JSON.parse(String(fetchBackend.mock.calls[3][1]?.body))).toEqual({
      arguments: { source_id: 'source-finance', filters: { department: 'finance' }, limit: 50 },
    });
  });

  it('offers authorized enabled models by name and submits the refresh flag as a boolean', async () => {
    fetchBackend
      .mockResolvedValueOnce(
        jsonResponse([
          ...catalog,
          {
            name: 'query_semantic_model',
            description: '完整指标',
            input_schema: {
              properties: {
                model_id: { type: 'string' },
                filters: filtersSchema,
                refresh: { type: 'boolean', default: false },
              },
              required: ['model_id'],
            },
          },
        ])
      )
      .mockResolvedValueOnce(
        jsonResponse([
          { id: 'model-finance', enabled: true, definition: { name: 'Finance totals' } },
          { id: 'paused-model', enabled: false, definition: { name: 'Paused totals' } },
        ])
      )
      .mockResolvedValueOnce(execution('query_semantic_model'));
    renderTools();
    fireEvent.change(await screen.findByRole('combobox', { name: '选择业务能力' }), {
      target: { value: 'query_semantic_model' },
    });
    expect(await screen.findByRole('option', { name: 'Finance totals' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'Paused totals' })).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: '语义模型' }), {
      target: { value: 'model-finance' },
    });
    fireEvent.change(screen.getByRole('combobox', { name: '强制重新计算' }), {
      target: { value: 'true' },
    });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(await screen.findByText(/run_query_semantic_model/)).toBeInTheDocument();
    expect(JSON.parse(String(fetchBackend.mock.calls[3][1]?.body))).toEqual({
      arguments: { model_id: 'model-finance', refresh: true },
    });
  });

  it('uses the authenticated catalog and submits only the published RAG fields', async () => {
    fetchBackend.mockResolvedValueOnce(jsonResponse(catalog)).mockResolvedValueOnce(
      execution('rag_search', {
        status: 'partial',
        warnings: ['有一项来源不可用'],
        evidence: [
          {
            id: 'policy:1',
            title: '报销制度',
            content: '出差申请应提前提交。',
            source_url: 'https://example.test/policy',
          },
          {
            id: 'data:1',
            title: '资料摘录',
            content: '其他证据',
            source_url: 'file:///draft',
          },
        ],
      })
    );
    renderTools();
    const capability = await screen.findByRole('combobox', { name: '选择业务能力' });
    expect(within(capability).getAllByRole('option')).toHaveLength(3);
    expect(within(capability).queryByRole('option', { name: 'local_mcp' })).not.toBeInTheDocument();

    fireEvent.change(screen.getByRole('textbox', { name: '检索问题' }), {
      target: { value: '  差旅制度  ' },
    });
    const run = screen.getByRole('button', { name: '执行能力' });
    const form = run.closest('form')!;
    const extra = document.createElement('input');
    extra.name = 'tenant_id';
    extra.value = 'another-tenant';
    form.append(extra);
    fireEvent.click(run);
    fireEvent.submit(form);
    expect(capability).toBeDisabled();

    expect(await screen.findByRole('status')).toHaveTextContent('结果不完整');
    expect(screen.getByText('执行编号 run_rag_search · 1.50 秒')).toBeInTheDocument();
    expect(screen.getByText('有一项来源不可用')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '报销制度' })).toHaveAttribute(
      'href',
      'https://example.test/policy'
    );
    expect(screen.getByText('出差申请应提前提交。')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: '资料摘录' })).not.toBeInTheDocument();
    expect(fetchBackend).toHaveBeenCalledTimes(3);
    expect(fetchBackend).toHaveBeenNthCalledWith(
      2,
      catalogPath,
      expect.objectContaining({ cache: 'no-store' })
    );
    const [path, request] = fetchBackend.mock.calls[2];
    expect(path).toBe(`${catalogPath}/rag_search/execute`);
    expect(request?.method).toBe('POST');
    expect(new Headers(request?.headers).get('x-nex-rag-request')).toBe('1');
    expect(JSON.parse(String(request?.body))).toEqual({
      arguments: { query: '差旅制度', limit: 5 },
    });
  });

  it('serializes research lists, finance dates and booleans using each selected capability', async () => {
    fetchBackend
      .mockResolvedValueOnce(jsonResponse(catalog))
      .mockResolvedValueOnce(execution('research'))
      .mockResolvedValueOnce(
        execution('financial_analysis', { structured_data: { currency: 'CNY' } })
      );
    renderTools();
    const capability = await screen.findByRole('combobox', { name: '选择业务能力' });
    fireEvent.change(capability, { target: { value: 'research' } });
    fireEvent.change(screen.getByRole('textbox', { name: '调研主题' }), {
      target: { value: '电池产业链' },
    });
    fireEvent.change(screen.getByLabelText('重点问题'), { target: { value: '  上游\n\n下游  ' } });
    fireEvent.change(screen.getByLabelText('资料范围'), { target: { value: 'internal' } });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(await screen.findByText(/run_research/)).toBeInTheDocument();
    expect(fetchBackend.mock.calls[2][0]).toBe(`${catalogPath}/research/execute`);
    expect(JSON.parse(String(fetchBackend.mock.calls[2][1]?.body))).toEqual({
      arguments: { topic: '电池产业链', questions: ['上游', '下游'], scope: 'internal' },
    });

    fireEvent.change(capability, { target: { value: 'financial_analysis' } });
    expect(screen.queryByText(/run_research/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: '证券代码' }), {
      target: { value: '002594.SZ' },
    });
    fireEvent.change(screen.getByLabelText('分析方法'), { target: { value: 'peer_comparison' } });
    fireEvent.change(screen.getByLabelText('财报日期'), { target: { value: '2025-12-31' } });
    fireEvent.change(screen.getByLabelText('同行证券代码'), {
      target: { value: '300750.SZ\n600733.SH' },
    });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(await screen.findByText(/run_financial_analysis/)).toBeInTheDocument();
    expect(screen.getByText('结构化数据')).toBeInTheDocument();
    expect(screen.getByText(/"currency": "CNY"/)).toBeInTheDocument();
    expect(fetchBackend.mock.calls[3][0]).toBe(`${catalogPath}/financial_analysis/execute`);
    expect(JSON.parse(String(fetchBackend.mock.calls[3][1]?.body))).toEqual({
      arguments: {
        ticker: '002594.SZ',
        analysis: 'peer_comparison',
        report_date: '2025-12-31',
        include_market_data: false,
        peers: ['300750.SZ', '600733.SH'],
      },
    });
  });

  it('reports catalog and execution failures without retrying execution automatically', async () => {
    fetchBackend
      .mockResolvedValueOnce(jsonResponse({ error: '后端暂时不可用' }, 503))
      .mockResolvedValueOnce(jsonResponse([catalog[0]]))
      .mockResolvedValueOnce(
        jsonResponse({ error: 'Invalid capability arguments', request_id: 'request-test' }, 422)
      );
    renderTools();
    expect(await screen.findByText('后端暂时不可用')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '执行能力' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '重试加载' }));
    const query = await screen.findByRole('textbox', { name: '检索问题' });
    fireEvent.change(query, { target: { value: 'policy' } });
    fireEvent.click(screen.getByRole('button', { name: '执行能力' }));
    expect(
      await screen.findByText('Invalid capability arguments（请求编号 request-test）')
    ).toBeInTheDocument();
    expect(query).toHaveValue('policy');
    expect(screen.getByRole('button', { name: '执行能力' })).toBeEnabled();
    expect(fetchBackend).toHaveBeenCalledTimes(4);
  });

  it('shows an empty connected catalog and never requests it in preview', async () => {
    fetchBackend.mockResolvedValueOnce(jsonResponse([]));
    const connected = renderTools();
    expect(await screen.findByText('当前后端没有已注册的业务能力。')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '执行能力' })).not.toBeInTheDocument();
    connected.unmount();

    fetchBackend.mockReset();
    fetchBackend.mockResolvedValueOnce(jsonResponse({ configured: false, session: null }));
    renderTools();
    fireEvent.click(await screen.findByRole('button', { name: '管理员预览进入' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '添加工具' })).toBeInTheDocument()
    );
    expect(screen.queryByRole('heading', { name: '业务能力' })).not.toBeInTheDocument();
    expect(fetchBackend).toHaveBeenCalledTimes(1);
    expect(fetchBackend.mock.calls[0][0]).toBe(sessionPath);
  });
});
