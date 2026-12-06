import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { TaskboardAutomation } from '@/components/tasks/TaskboardAutomation';
import { backendApi, type BackendSession } from '@/lib/backend';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));

describe('NEX board operations', () => {
  const request = jest.fn();
  const post = jest.fn();
  const put = jest.fn();
  const changed = jest.fn();
  const choose = jest.fn();
  beforeEach(() => {
    jest.clearAllMocks();
    request.mockImplementation(async (path: string) => {
      if (path.endsWith('/projects')) {
        return [{ id: 'fixture-project', name: 'Scoped project' }];
      }
      if (path.endsWith('/issues')) {
        return [
          {
            id: 'fixture-issue',
            identifier: 'QA-1',
            title: 'Waiting for review',
            status: 'in_review',
          },
        ];
      }
      if (path.endsWith('/policy')) {
        return { enabled: false, interval_minutes: 1, run_once: true, can_manage: true };
      }
      return [];
    });
    jest.mocked(useBackend).mockReturnValue({
      api: { ...backendApi, request, post, put },
      session: { role: 'member' } as BackendSession,
      signOut: jest.fn(),
    });
  });
  function show() {
    render(
      <TaskboardAutomation
        projectId="fixture-project"
        onProjectChange={choose}
        onChanged={changed}
      />
    );
  }
  it('does not mark extraction successful or reload the board when the server rejects it', async () => {
    post.mockRejectedValue(new Error('upstream failed'));
    show();
    fireEvent.click(await screen.findByRole('combobox', { name: '待处理议题' }));
    fireEvent.click(await screen.findByRole('option', { name: 'QA-1 · Waiting for review' }));
    expect(screen.getByRole('button', { name: '认领并执行此待办' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: '从议题提取子任务' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(changed).not.toHaveBeenCalled();
    expect(screen.queryByText(/已从议题提取/)).not.toBeInTheDocument();
  });
  it('persists an enabled queue policy before presenting it as running', async () => {
    put.mockRejectedValue(new Error('unavailable'));
    show();
    const enabled = await screen.findByRole('checkbox', { name: '自动从等待认领队列获取任务' });
    await waitFor(() => expect(enabled).not.toBeDisabled());
    fireEvent.click(enabled);
    fireEvent.click(screen.getByRole('button', { name: '保存自动处理' }));
    expect(await screen.findByText('无法连接 NEX，请检查连接后重试。')).toBeInTheDocument();
    expect(put).toHaveBeenCalledWith('/v1/workspace/taskboard/projects/fixture-project/policy', {
      enabled: true,
      interval_minutes: 1,
      run_once: true,
    });
    expect(screen.queryByText('自动处理运行中')).not.toBeInTheDocument();
    expect(changed).not.toHaveBeenCalled();
  });

  it('asks users to check existing subtasks after an incomplete extraction', async () => {
    const originalFetch = globalThis.fetch;
    const conflict = jest.fn().mockResolvedValue({
      ok: false,
      status: 409,
      headers: new Headers(),
      json: async () => ({ detail: 'Check the previous extraction and existing child issues' }),
    });
    globalThis.fetch = conflict;
    post.mockImplementationOnce(backendApi.post);
    try {
      show();
      fireEvent.click(await screen.findByRole('combobox', { name: '待处理议题' }));
      fireEvent.click(await screen.findByRole('option', { name: 'QA-1 · Waiting for review' }));
      fireEvent.click(screen.getByRole('button', { name: '从议题提取子任务' }));
      expect(
        await screen.findByText('上次提取未完成。请先核对执行记录和已有子任务。')
      ).toBeInTheDocument();
      expect(conflict).toHaveBeenCalledTimes(1);
      expect(changed).not.toHaveBeenCalled();
    } finally {
      globalThis.fetch = originalFetch;
    }
  });
});
