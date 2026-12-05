import { fireEvent, screen } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { DocumentPreview } from '@/components/workspace/DocumentPreview';
import { render } from '@/tests/helpers';

// Regression: QA-KB-002 - published files had no content preview.
// Found by /qa on 2026-11-30. Report: docs/full-functional-acceptance.md
const originalFetch = globalThis.fetch;
const fetchBackend = jest.fn<Promise<Response>, Parameters<typeof fetch>>();
const version = {
  id: 'document/a b',
  name: 'fixture.txt',
  source_id: 'source',
  version: 1,
  status: 'published',
  quality_status: 'passed',
  job: null,
};
const path = '/api/nex-backend/v1/data/documents/document%2Fa%20b/preview';
const json = (data: unknown, status = 200) =>
  ({ ok: status < 400, status, headers: new Headers(), json: async () => data }) as Response;

function showPreview() {
  render(
    <BackendProvider>
      <DocumentPreview version={version} onClose={jest.fn()} />
    </BackendProvider>
  );
}

describe('document preview pages', () => {
  beforeEach(() => {
    sessionStorage.clear();
    globalThis.fetch = fetchBackend;
    fetchBackend.mockReset();
    fetchBackend.mockResolvedValueOnce(
      json({
        configured: true,
        session: { tenant_id: 'test', user_id: 'reader', role: 'member', capabilities: [] },
      })
    );
  });
  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  it('pages authenticated text and renders markup as text', async () => {
    const first = {
      id: version.id,
      name: version.name,
      text: '<script>example</script>',
      offset: 0,
      total_characters: 12000,
      next_offset: 10000,
    };
    fetchBackend.mockResolvedValueOnce(json(first)).mockResolvedValueOnce(
      json({
        ...first,
        text: '最后一页',
        offset: 10000,
        next_offset: null,
      })
    );
    showPreview();
    expect(await screen.findByText(first.text)).toBeInTheDocument();
    expect(document.querySelector('pre script')).toBeNull();
    expect(screen.getByRole('button', { name: '上一页' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    expect(await screen.findByText('最后一页')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '下一页' })).toBeDisabled();
    expect(fetchBackend.mock.calls[1][0]).toBe(`${path}?offset=0&limit=10000`);
    expect(fetchBackend.mock.calls[2][0]).toBe(`${path}?offset=10000&limit=10000`);
  });

  it('shows permission denial instead of a successful empty preview', async () => {
    fetchBackend.mockResolvedValueOnce(json({ error: 'permission denied' }, 403));
    showPreview();
    expect(await screen.findByText('当前账号没有执行此操作的权限。')).toBeInTheDocument();
    expect(screen.queryByText(/已处理的文本内容/)).not.toBeInTheDocument();
  });
});
