import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { ConnectedData } from '@/components/workspace/ConnectedData';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

// Regression: QA-KB-001 - connected enterprise settings and database pages lacked source creation.
// Found by /qa on 2026-11-30. Report: docs/full-functional-acceptance.md
const originalFetch = globalThis.fetch;
const fetchBackend = jest.fn<Promise<Response>, Parameters<typeof fetch>>();
let role: 'admin' | 'member';
let sources: { id: string; name: string; kind: string; scope: string; access_role: string }[];

const json = (data: unknown, status = 200) =>
  ({
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    json: async () => data,
  }) as Response;

function renderWorkspace(mode: 'knowledge' | 'databases', embedded = false, language = 'zh-CN') {
  return render(
    <BackendProvider>
      <UiLanguageProvider language={language}>
        <ConnectedData mode={mode} embedded={embedded} />
      </UiLanguageProvider>
    </BackendProvider>
  );
}

describe('connected workspace creation and source actions', () => {
  beforeEach(() => {
    sessionStorage.clear();
    role = 'admin';
    sources = [];
    fetchBackend.mockReset();
    globalThis.fetch = fetchBackend;
    fetchBackend.mockImplementation(async (url, init) => {
      if (url === '/api/nex-session') {
        return json({
          configured: true,
          session: { tenant_id: 'test', user_id: 'user', role, capabilities: [] },
        });
      }
      if (url === '/api/nex-backend/v1/data/sources') {
        if (init?.method === 'POST') {
          const fields = JSON.parse(String(init.body));
          const source = { id: 'created-source', access_role: 'manager', ...fields };
          sources = [...sources, source];
          return json(source, 201);
        }
        return json(sources);
      }
      if (String(url).startsWith('/api/nex-backend/v1/data/documents?')) {
        return json({ items: [], next_after_key: null });
      }
      return json({ error: `Unexpected request: ${url}` }, 500);
    });
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('creates an enterprise knowledge source from administrator settings in one request', async () => {
    renderWorkspace('knowledge', true);
    fireEvent.click(await screen.findByRole('button', { name: '新建知识库' }));
    expect(screen.getByLabelText('资源归属')).toHaveValue('enterprise');
    fireEvent.change(screen.getByRole('textbox', { name: '知识库名称' }), {
      target: { value: '  验收企业知识库  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: '创建知识库' }));
    expect(
      await screen.findByText('企业资源已创建，可在成员授权中下发，也可由员工申请访问。')
    ).toBeInTheDocument();
    const writes = fetchBackend.mock.calls.filter(([, init]) => init?.method === 'POST');
    expect(writes).toHaveLength(1);
    expect(JSON.parse(String(writes[0][1]?.body))).toEqual({
      name: '验收企业知识库',
      kind: 'file',
      scope: 'enterprise',
    });
    fireEvent.click(screen.getByRole('button', { name: '返回知识库' }));
    fireEvent.keyDown(await screen.findByRole('button', { name: '管理 验收企业知识库' }), {
      key: 'Enter',
    });
    expect(await screen.findByRole('menuitem', { name: '成员授权' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: '关闭企业申请' })).toBeInTheDocument();
  });

  it('lets a member create a personal database without an enterprise scope control', async () => {
    role = 'member';
    renderWorkspace('databases');
    fireEvent.click(await screen.findByRole('button', { name: '添加数据库' }));
    expect(screen.queryByLabelText('资源归属')).not.toBeInTheDocument();
    fireEvent.change(screen.getByRole('textbox', { name: '数据库名称' }), {
      target: { value: '个人数据' },
    });
    fireEvent.click(screen.getByRole('button', { name: '创建数据库' }));
    await waitFor(() => expect(sources).toHaveLength(1));
    expect(sources[0]).toMatchObject({ kind: 'database', scope: 'personal' });
    expect(screen.queryByRole('button', { name: '开放企业申请' })).not.toBeInTheDocument();
  });
  it('keeps Chinese resource names while creating and filtering knowledge bases in English', async () => {
    renderWorkspace('knowledge', true, 'en');
    fireEvent.click(await screen.findByRole('button', { name: 'New knowledge base' }));
    expect(screen.getByLabelText('Resource scope')).toHaveValue('enterprise');
    fireEvent.change(screen.getByRole('textbox', { name: 'Knowledge base name' }), {
      target: { value: '英语验收原名' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Create knowledge base' }));
    expect(
      await screen.findByText(
        'Enterprise resource created. Assign members or let employees request access.'
      )
    ).toBeVisible();
    expect(sources[0]).toMatchObject({ name: '英语验收原名', kind: 'file', scope: 'enterprise' });
    expect(screen.getByRole('heading', { name: '英语验收原名 · Files' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Back to knowledge bases' }));
    expect(screen.getByRole('button', { name: '英语验收原名' })).toBeVisible();
    expect(screen.getByRole('tab', { name: 'Enterprise knowledge' })).toBeVisible();
  });

  it('separates library scopes and opens one library before showing its documents', async () => {
    sources = [
      {
        id: 'enterprise',
        name: '企业资料',
        kind: 'file',
        scope: 'enterprise',
        access_role: 'manager',
      },
      { id: 'personal', name: '我的资料', kind: 'file', scope: 'personal', access_role: 'manager' },
    ];
    renderWorkspace('knowledge', true);
    await screen.findByRole('button', { name: '企业资料' });
    expect(screen.queryByRole('button', { name: '刷新目录' })).not.toBeInTheDocument();
    fireEvent.mouseDown(screen.getByRole('tab', { name: '企业知识库' }), {
      button: 0,
      ctrlKey: false,
    });
    expect(screen.queryByRole('button', { name: '我的资料' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '企业资料' }));
    expect(screen.getByRole('heading', { name: '企业资料 · 文件' })).toBeInTheDocument();
    expect(screen.queryByRole('tab', { name: '企业知识库' })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(
        fetchBackend.mock.calls.some(([url]) => String(url).includes('source_id=enterprise'))
      ).toBe(true)
    );
    fireEvent.click(screen.getByRole('button', { name: '返回知识库' }));
    fireEvent.mouseDown(screen.getByRole('tab', { name: '个人知识库' }), {
      button: 0,
      ctrlKey: false,
    });
    expect(screen.getByRole('button', { name: '我的资料' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '企业资料' })).not.toBeInTheDocument();
  });

  it('refreshes open document details when processing from the catalog publishes that version', async () => {
    sources = [
      { id: 'db', name: '财务库', kind: 'database', scope: 'enterprise', access_role: 'manager' },
    ];
    let published = false;
    const version = () => ({
      id: 'document',
      name: '财务.csv',
      source_id: 'db',
      version: 1,
      status: published ? 'published' : 'draft',
      quality_status: published ? 'passed' : null,
      access_role: 'manager',
      can_edit: true,
      job: { id: 'job', status: published ? 'succeeded' : 'queued', attempt: 0 },
    });
    const fallback = fetchBackend.getMockImplementation()!;
    fetchBackend.mockImplementation(async (url, init) => {
      const path = String(url).replace('/api/nex-backend', '');
      if (path.startsWith('/v1/data/documents?')) {
        return json({ items: [version()], next_after_key: null });
      }
      if (path === '/v1/data/documents/document/process') {
        published = true;
        return json(version());
      }
      if (path.startsWith('/v1/data/documents/document/versions?')) {
        return json({ items: [version()], next_before_version: null });
      }
      if (path === '/v1/data/documents/document/publication') {
        return json({ publication: null });
      }
      if (path === '/v1/data/documents/document/lineage') {
        return json([]);
      }
      if (path === '/v1/data/documents/document') {
        return json(version());
      }
      if (path === '/v1/data/jobs/job') {
        return json(version().job);
      }
      return fallback(url, init);
    });
    renderWorkspace('databases');
    fireEvent.click(await screen.findByRole('button', { name: '查看 财务.csv 的处理详情' }));
    await screen.findByRole('button', { name: '执行当前版本处理' });
    fireEvent.click(screen.getByRole('button', { name: /^处理文档$/ }));
    expect(await screen.findByText(/文档 · 已发布/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '执行当前版本处理' })).not.toBeInTheDocument();
    expect(await screen.findByRole('button', { name: '重建文档' })).toBeInTheDocument();
  });

  it('refreshes a failed processing attempt without losing its error or retrying before another click', async () => {
    // Regression: a rejected process request still changes the server-side job to failed.
    // Found by browser QA on 2026-12-01. Report: docs/acceptance/2026-11-30-progress.md.
    sources = [
      {
        id: 'source',
        name: '重试验收',
        kind: 'database',
        scope: 'personal',
        access_role: 'manager',
      },
    ];
    let status = 'queued';
    let attempt = 0;
    let processCalls = 0;
    const version = () => ({
      id: 'document',
      name: '无效编码.txt',
      source_id: 'source',
      version: 1,
      status: 'draft',
      quality_status: null,
      access_role: 'manager',
      can_edit: true,
      job: { id: 'job', status, attempt },
    });
    const fallback = fetchBackend.getMockImplementation()!;
    fetchBackend.mockImplementation(async (url, init) => {
      const path = String(url).replace('/api/nex-backend', '');
      if (path.startsWith('/v1/data/documents?')) {
        return json({ items: [version()], next_after_key: null });
      }
      if (path === '/v1/data/documents/document/process') {
        processCalls += 1;
        if (status === 'failed') {
          return json({ error: 'Retry the failed job before processing' }, 409);
        }
        status = 'failed';
        return json(
          { error: 'Text file must use UTF-8 encoding', request_id: 'qa-invalid-encoding' },
          422
        );
      }
      if (path === '/v1/data/jobs/job/retry') {
        attempt += 1;
        status = 'queued';
        return json(version().job);
      }
      if (path.startsWith('/v1/data/documents/document/versions?')) {
        return json({ items: [version()], next_before_version: null });
      }
      if (path === '/v1/data/documents/document/publication') {
        return json({ publication: null });
      }
      if (path === '/v1/data/documents/document/lineage') {
        return status === 'failed' ? json({ error: 'Inspection unavailable' }, 500) : json([]);
      }
      if (path === '/v1/data/documents/document') {
        return json(version());
      }
      if (path === '/v1/data/jobs/job') {
        return json(version().job);
      }
      return fallback(url, init);
    });
    renderWorkspace('databases');
    fireEvent.click(await screen.findByRole('button', { name: '查看 无效编码.txt 的处理详情' }));
    fireEvent.click(await screen.findByRole('button', { name: '执行当前版本处理' }));
    await screen.findByText(/任务 ·失败· 重试0次/);
    expect(
      screen.getByText('Text file must use UTF-8 encoding（请求编号 qa-invalid-encoding）')
    ).toBeVisible();
    expect(await screen.findByText('Inspection unavailable')).toBeVisible();
    expect(await screen.findByRole('button', { name: '重试处理' })).toBeVisible();
    expect(processCalls).toBe(1);
    expect(fetchBackend.mock.calls.filter(([url]) => String(url).endsWith('/retry'))).toHaveLength(
      0
    );

    fireEvent.click(screen.getByRole('button', { name: '执行当前版本处理' }));
    await screen.findByText(/任务 ·失败· 重试1次/);
    expect(
      screen.getByText('Text file must use UTF-8 encoding（请求编号 qa-invalid-encoding）')
    ).toBeVisible();
    expect(
      fetchBackend.mock.calls
        .filter(([, init]) => init?.method === 'POST')
        .map(([url]) => String(url).replace('/api/nex-backend/v1/data', ''))
    ).toEqual(['/documents/document/process', '/jobs/job/retry', '/documents/document/process']);
  });

  it('uses the document permission for catalog processing across source roles', async () => {
    sources = [
      {
        id: 'editable-source',
        name: '数据源',
        kind: 'database',
        scope: 'personal',
        access_role: 'editor',
      },
    ];
    const catalog = [
      { id: 'readonly', name: '关闭继承的只读文档', source_id: 'editable-source', can_edit: false },
      { id: 'editable', name: '直接编辑授权的文档', source_id: 'hidden-source', can_edit: true },
      { id: 'legacy', name: '缺少文档权限的旧回执', source_id: 'editable-source' },
    ];
    const fallback = fetchBackend.getMockImplementation()!;
    fetchBackend.mockImplementation(async (url, init) => {
      if (String(url).startsWith('/api/nex-backend/v1/data/documents?')) {
        return json({
          items: catalog.map((entry) => ({
            ...entry,
            version: 1,
            status: 'draft',
            job: { id: entry.id, status: 'queued', attempt: 0 },
          })),
          next_after_key: null,
        });
      }
      return fallback(url, init);
    });

    renderWorkspace('databases');
    const readOnly = await screen.findByRole('row', { name: /关闭继承的只读文档/ });
    const editable = screen.getByRole('row', { name: /直接编辑授权的文档/ });
    const legacy = screen.getByRole('row', { name: /缺少文档权限的旧回执/ });
    expect(within(readOnly).queryByRole('button', { name: '处理文档' })).not.toBeInTheDocument();
    expect(within(editable).getByRole('button', { name: '处理文档' })).toBeVisible();
    expect(within(legacy).queryByRole('button', { name: '处理文档' })).not.toBeInTheDocument();
  });
});
