import { fireEvent, screen, waitFor } from '@testing-library/react';
import { BackendProvider } from '@/components/platform/BackendProvider';
import { ResourceGrants } from '@/components/workspace/ResourceGrants';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

const originalFetch = globalThis.fetch;
const base = '/api/nex-backend/v1/data/sources/source-proof/permissions';
const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body }) as Response;
afterEach(() => {
  globalThis.fetch = originalFetch;
});

it.each(['zh-CN', 'en'])(
  'preserves member identity when granting access in %s',
  async (language) => {
    const request = jest.fn(async (url: RequestInfo | URL) => {
      if (url === '/api/nex-session') {
        return json({
          configured: true,
          session: { tenant_id: 'org', user_id: 'owner', role: 'admin' },
        });
      }
      if (url === '/api/nex-backend/v1/workspace/member-profiles') {
        return json([
          { id: 'owner', username: 'admin', name: '管理员' },
          {
            id: 'user-real-id',
            username: 'engineer',
            name: '工程师',
            position: '分析岗',
            bio: '仅访问授权财务视图',
          },
        ]);
      }
      if (url === base) {
        return json({
          policy: { owner_id: 'owner', inherit_from_source: false },
          grants: [],
          audit: [],
        });
      }
      if (url === `${base}/user-real-id`) {
        return json(null);
      }
      throw new Error(`Unexpected request ${String(url)}`);
    });
    globalThis.fetch = request;
    render(
      <UiLanguageProvider language={language}>
        <BackendProvider>
          <ResourceGrants
            resourceId="source-proof"
            resourceType="sources"
            name="财务视图"
            onClose={() => {}}
          />
        </BackendProvider>
      </UiLanguageProvider>
    );
    const selector = await screen.findByRole('combobox', {
      name: language === 'en' ? 'Grant member access' : '授权成员',
    });
    await screen.findByRole('option', { name: '工程师 · @engineer · 分析岗' });
    expect(screen.queryByRole('option', { name: '管理员 · @admin' })).not.toBeInTheDocument();
    fireEvent.change(selector, { target: { value: 'user-real-id' } });
    expect(screen.getByText('仅访问授权财务视图')).toBeInTheDocument();
    expect(screen.getByText('分析岗')).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole('button', {
        name: language === 'en' ? 'Save member permissions' : '保存成员权限',
      })
    );
    await waitFor(() =>
      expect(request).toHaveBeenCalledWith(
        `${base}/user-real-id`,
        expect.objectContaining({ method: 'PUT', body: JSON.stringify({ role: 'reader' }) })
      )
    );
  }
);
