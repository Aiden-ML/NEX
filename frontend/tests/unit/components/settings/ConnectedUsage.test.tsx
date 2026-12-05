import { screen } from '@testing-library/react';
import { ConnectedUsage } from '@/components/settings/ConnectedUsage';
import { UiLanguageProvider } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { render } from '@/tests/helpers';

jest.mock('@/lib/use-backend-query', () => ({ useBackendQuery: jest.fn() }));

it('shows actual zero usage and explicitly distinguishes missing provider counts', () => {
  jest.mocked(useBackendQuery).mockReturnValue({
    data: {
      month: '2026-12',
      timezone: 'Asia/Shanghai',
      chats: 0,
      turns: 0,
      active_days: 0,
      model_attempts: 1,
      prompt_tokens: 0,
      completion_tokens: 0,
      unknown_usage: 1,
      metered_since: null,
      daily: { '2026-12-01': 0 },
    },
    error: '',
    loading: false,
    reload: jest.fn(),
  });
  render(<ConnectedUsage />);
  expect(screen.getByText('0 / 0')).toBeVisible();
  expect(screen.getByText(/1 次用量不完整/)).toBeVisible();
  expect(screen.queryByText(/342.8/)).not.toBeInTheDocument();
});

it('shows a failed backend read without substituting sample usage', () => {
  jest.mocked(useBackendQuery).mockReturnValue({
    data: undefined,
    error: 'Usage service unavailable',
    loading: false,
    reload: jest.fn(),
  });
  render(<ConnectedUsage />);
  expect(screen.getByRole('alert')).toHaveTextContent('Usage service unavailable');
  expect(screen.queryByLabelText('过去一年真实对话活动')).not.toBeInTheDocument();
});

it('translates a known backend read error and retains its request identifier in English', () => {
  jest.mocked(useBackendQuery).mockReturnValue({
    data: undefined,
    error: '当前账号没有执行此操作的权限。（请求编号 req-en-1201）',
    loading: false,
    reload: jest.fn(),
  });
  render(
    <UiLanguageProvider language="en">
      <ConnectedUsage />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Your account does not have permission for this action. (Request ID: req-en-1201)'
  );
});

it('renders English metering and accessible activity labels while keeping real counts and missing usage explicit', () => {
  jest.mocked(useBackendQuery).mockReturnValue({
    data: {
      month: '2026-12',
      timezone: 'Asia/Shanghai',
      chats: 2,
      turns: 3,
      active_days: 1,
      model_attempts: 4,
      prompt_tokens: 1234,
      completion_tokens: 6,
      unknown_usage: 1,
      metered_since: null,
      daily: { '2026-12-01': 3 },
    },
    error: '',
    loading: false,
    reload: jest.fn(),
  });
  render(
    <UiLanguageProvider language="en">
      <ConnectedUsage />
    </UiLanguageProvider>
  );
  expect(screen.getByRole('region', { name: 'Account usage' })).toBeVisible();
  expect(screen.getByText('2 / 3')).toBeVisible();
  expect(screen.getByText('1,240')).toBeVisible();
  expect(screen.getByText(/Usage is incomplete for 1 of 4 attempts/)).toBeVisible();
  expect(screen.getByRole('button', { name: '2026-12-01 · 3 activities' })).toBeInTheDocument();
  expect(screen.getByText('Dec')).toBeVisible();
  expect(screen.queryByText('本月活跃天数')).not.toBeInTheDocument();
});
