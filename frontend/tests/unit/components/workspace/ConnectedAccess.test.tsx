import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedAccess } from '@/components/workspace/ConnectedAccess';
import { backendApi, type BackendSession } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

/** Reusing the role editor must preserve the employee application and immediate approval contracts. */
describe('enterprise source applications', () => {
  const get = jest.fn();
  const request = jest.fn();
  const post = jest.fn();
  let applications: unknown[];
  beforeEach(() => {
    jest.clearAllMocks();
    applications = [];
    get.mockImplementation(async (path: string) =>
      path.includes('/sources')
        ? [
            { id: 'knowledge-id', name: '财务知识', category: 'knowledge' },
            { id: 'database-id', name: '业务数据库', category: 'databases' },
          ]
        : applications
    );
    request.mockResolvedValue([{ id: 'employee', name: '真实成员名', username: 'employee' }]);
    post.mockResolvedValue({});
  });

  it('submits the selected source IDs without requesting the admin service inventory', async () => {
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, get, request, post },
      session: { role: 'member', user_id: 'employee' } as BackendSession,
      signOut: jest.fn(),
    });
    render(<ConnectedAccess />);
    fireEvent.click(await screen.findByRole('checkbox', { name: '财务知识（知识库）' }));
    fireEvent.change(screen.getByRole('textbox', { name: '申请理由' }), {
      target: { value: '用于岗位工作' },
    });
    fireEvent.click(screen.getByRole('button', { name: '提交权限申请' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/v1/workspace/access/requests', {
        source_ids: ['knowledge-id'],
        reason: '用于岗位工作',
      })
    );
    expect(request.mock.calls.some(([path]) => path.endsWith('/services'))).toBe(false);
  });

  it('keeps partial approval source IDs and named applicants intact', async () => {
    applications = [
      {
        id: 'application',
        applicant_id: 'employee',
        status: 'pending',
        source_ids: ['knowledge-id', 'database-id'],
        reason: '用于岗位工作',
        note: null,
        granted_source_ids: [],
        reviewer_id: null,
      },
    ];
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, get, request, post },
      session: { role: 'admin', user_id: 'admin' } as BackendSession,
      signOut: jest.fn(),
    });
    render(<ConnectedAccess />);
    expect(await screen.findByText(/真实成员名 · @employee/)).toBeVisible();
    fireEvent.click(await screen.findByRole('button', { name: '部分批准' }));
    fireEvent.click(screen.getByRole('checkbox', { name: '财务知识（知识库）' }));
    fireEvent.change(screen.getByRole('textbox', { name: '审批说明' }), {
      target: { value: '先开放知识库' },
    });
    fireEvent.click(screen.getByRole('button', { name: '确认审批' }));
    await waitFor(() =>
      expect(post).toHaveBeenCalledWith('/v1/workspace/access/requests/application/decision', {
        status: 'partial',
        granted_source_ids: ['knowledge-id'],
        note: '先开放知识库',
      })
    );
  });
});
