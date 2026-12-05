import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedWebSearch } from '@/components/settings/ConnectedWebSearch';
import { backendApi, type BackendSession } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('real search settings', () => {
  const request = jest.fn();
  const post = jest.fn();
  beforeEach(() => {
    jest.clearAllMocks();
    request.mockImplementation(async (path: string) =>
      path.endsWith('member-profiles')
        ? []
        : {
            revision: 1,
            default_id: 'search_fixture',
            engines: [
              {
                id: 'search_fixture',
                name: 'Real engine',
                provider: 'searxng',
                endpoint: 'http://127.0.0.1:55440/search',
                enabled: true,
                recipients: [],
              },
            ],
          }
    );
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, request, post },
      session: { role: 'admin' } as BackendSession,
      signOut: jest.fn(),
    });
  });
  it('renders only provider-returned summaries with incomplete-engine warnings', async () => {
    post.mockResolvedValue({
      engine: 'Real engine',
      latency_ms: 233,
      hits: [
        {
          id: 'web_fixture',
          title: 'Provider source',
          url: 'https://example.test/source',
          snippet: 'Real response body',
        },
      ],
      warnings: ['Some upstream engines failed'],
    });
    render(<ConnectedWebSearch />);
    fireEvent.click(await screen.findByRole('button', { name: '执行真实检索' }));
    expect(await screen.findByRole('link', { name: 'Provider source' })).toHaveAttribute(
      'href',
      'https://example.test/source'
    );
    expect(screen.getByText('Real response body')).toBeVisible();
    expect(screen.getByRole('alert')).toHaveTextContent('Some upstream engines failed');
    expect(post).toHaveBeenCalledWith('/v1/workspace/web-search/search', {
      query: 'SearXNG search API JSON',
      engine_id: 'search_fixture',
      limit: 5,
    });
  });
  it('reports the failed real request without simulated search hits', async () => {
    post.mockRejectedValue(new Error('offline'));
    render(<ConnectedWebSearch />);
    fireEvent.click(await screen.findByRole('button', { name: '执行真实检索' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('操作未完成');
    expect(screen.queryByRole('region', { name: '真实搜索结果' })).not.toBeInTheDocument();
  });
});
