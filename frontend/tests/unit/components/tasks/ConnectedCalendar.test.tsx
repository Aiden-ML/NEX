import { fireEvent, screen, waitFor } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { ConnectedCalendar } from '@/components/tasks/ConnectedCalendar';
import { backendApi } from '@/lib/backend';
import { useWorkspaceList } from '@/lib/use-workspace-list';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/lib/use-workspace-list', () => ({ useWorkspaceList: jest.fn() }));
jest.mock('@/components/tasks/CalendarSchedule', () => ({ CalendarSchedule: () => <div /> }));
const replace = jest.fn();
jest.mock('next/navigation', () => ({
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams('todo=outside-first-page'),
}));

it('opens an owned exact reminder target outside the first page and clears selection after closing', async () => {
  const get = jest.fn().mockResolvedValue({
    id: 'outside-first-page',
    payload: {
      title: 'Exact reminder target',
      notes: 'Saved description',
      completed: false,
      starts_at: 1796100000,
      ends_at: 1796103600,
    },
  });
  jest
    .mocked(useBackend)
    .mockReturnValue({ api: { ...backendApi, get }, session: null, signOut: jest.fn() });
  jest.mocked(useWorkspaceList).mockReturnValue({
    items: [],
    loading: false,
    hasMore: true,
    error: null,
    setItems: jest.fn(),
    reload: jest.fn(),
    retry: jest.fn(),
    loadMore: jest.fn(),
  });
  render(<ConnectedCalendar />);
  expect(await screen.findByRole('textbox', { name: '待办名称' })).toHaveValue(
    'Exact reminder target'
  );
  expect(get).toHaveBeenCalledWith('/v1/workspace/todos/outside-first-page');
  fireEvent.click(screen.getByRole('button', { name: '关闭弹窗' }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/calendar', { scroll: false }));
});
