import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { ServicesPage } from '@/components/settings/ServicesPage';
import { ToolsPage } from '@/components/workspace/ToolsPage';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));

beforeEach(() => {
  jest
    .mocked(useBackend)
    .mockReturnValue({ api: null, session: null } as ReturnType<typeof useBackend>);
  jest.mocked(usePlatform).mockReturnValue({
    state: createPreviewState(),
    update: jest.fn(),
    storageError: false,
  });
});

it('manages subagents in the workspace while settings retain model and service tabs', () => {
  const page = (workspace: boolean) => (
    <UiLanguageProvider language="zh-CN">
      {workspace ? <ToolsPage /> : <ServicesPage />}
    </UiLanguageProvider>
  );
  const view = render(page(false));
  expect(screen.getByRole('tab', { name: '模型配置' })).toBeVisible();
  expect(screen.getByRole('tab', { name: '服务配置' })).toBeVisible();
  expect(screen.queryByRole('tab', { name: '创建 Subagent' })).not.toBeInTheDocument();
  view.rerender(page(true));
  expect(screen.getByText('调研 Subagent')).toBeVisible();
  fireEvent.keyDown(screen.getByRole('button', { name: '添加工具' }), { key: 'ArrowDown' });
  fireEvent.click(screen.getByRole('menuitem', { name: '创建 Subagent' }));
  expect(screen.getByRole('form', { name: '创建 Subagent' })).toBeVisible();
});

it('keeps the controlled model draft when the interface language changes', () => {
  const page = (language: string) => (
    <UiLanguageProvider language={language}>
      <ServicesPage />
    </UiLanguageProvider>
  );
  const view = render(page('zh-CN'));
  fireEvent.click(screen.getByRole('button', { name: '添加模型' }));
  fireEvent.change(screen.getByRole('textbox', { name: '模型名称' }), {
    target: { value: 'local-test-model' },
  });
  expect(screen.getByDisplayValue('local-test-model')).toBeVisible();
  view.rerender(page('en'));
  expect(screen.getByDisplayValue('local-test-model')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Close dialog' }));
  expect(screen.getByRole('textbox', { name: 'Filter models or services' })).toBeInTheDocument();
});
