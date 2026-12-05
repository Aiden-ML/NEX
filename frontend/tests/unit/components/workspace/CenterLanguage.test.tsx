import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { AnalyticsPage } from '@/components/workspace/AnalyticsPage';
import { EvaluationTaskManager } from '@/components/workspace/EvaluationTaskManager';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/ui/AppChart', () => ({ AppChart: () => <div /> }));
jest.mock('@/components/platform/ResizableDrawer', () => ({
  ResizableDrawer: ({ opened, children }: { opened: boolean; children: React.ReactNode }) =>
    opened ? <aside>{children}</aside> : null,
}));
jest.mock('@/components/settings/ConnectedAnalytics', () => ({
  ConnectedAnalytics: () => <section>Connected analytics</section>,
}));

it('shows English analytics preview controls without rewriting sample model names', () => {
  jest.mocked(useBackend).mockReturnValue({ api: null } as ReturnType<typeof useBackend>);
  render(
    <UiLanguageProvider language="en">
      <AnalyticsPage />
    </UiLanguageProvider>
  );
  expect(
    screen.getByRole('heading', { name: 'Enterprise model and capability analytics' })
  ).toBeVisible();
  expect(screen.getByRole('combobox', { name: 'Department filter' })).toHaveTextContent(
    'All departments'
  );
  expect(screen.getByRole('tab', { name: 'Model usage and quality' })).toBeVisible();
  expect(screen.getByText('Qwen3-32B（内网）')).toBeVisible();
});

it('uses the real analytics component when a backend is connected', () => {
  jest.mocked(useBackend).mockReturnValue({ api: {} } as ReturnType<typeof useBackend>);
  render(<AnalyticsPage />);
  expect(screen.getByText('Connected analytics')).toBeVisible();
  expect(screen.queryByRole('heading', { name: '企业模型与能力分析' })).not.toBeInTheDocument();
});

it('keeps preview policy values and draft text when switching the interface language', () => {
  const datasets = [{ id: 'dataset-test', name: '中文数据集' }];
  const report = jest.fn();
  const panel = (language: string) => (
    <UiLanguageProvider language={language}>
      <EvaluationTaskManager datasets={datasets} onInspectReport={report} />
    </UiLanguageProvider>
  );
  const view = render(panel('en'));
  fireEvent.click(screen.getByRole('button', { name: 'New evaluation task' }));
  expect(screen.getByRole('combobox', { name: 'Execution policy' })).toHaveTextContent('Manual');
  expect(screen.getByRole('combobox', { name: 'Evaluation datasets' })).toHaveTextContent(
    '中文数据集'
  );
  fireEvent.change(screen.getByRole('textbox', { name: 'Task name' }), {
    target: { value: '中文任务草稿' },
  });
  view.rerender(panel('zh-CN'));
  expect(screen.getByRole('combobox', { name: '执行策略' })).toHaveTextContent('手动触发');
  expect(screen.getByRole('textbox', { name: '任务名称' })).toHaveValue('中文任务草稿');
});
