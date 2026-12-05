import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { DataCenterPage } from '@/components/workspace/DataCenterPage';
import { EvaluationCenterPage } from '@/components/workspace/EvaluationCenterPage';
import { backendApi } from '@/lib/backend';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));
jest.mock('@/components/ui/AppChart', () => ({ AppChart: () => <div /> }));
jest.mock('@/components/workspace/ConnectedDataCenter', () => ({
  ConnectedDataCenter: () => <section>Live data console</section>,
}));
jest.mock('@/components/workspace/ConnectedEvaluationCenter', () => ({
  ConnectedEvaluationCenter: () => <section>Live evaluation console</section>,
}));
jest.mock('@/components/platform/ResizableDrawer', () => ({
  ResizableDrawer: ({ opened, children }: { opened: boolean; children: React.ReactNode }) =>
    opened ? <aside>{children}</aside> : null,
}));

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

it('keeps a locally created asset across section and language changes', () => {
  const page = (language: string) => (
    <UiLanguageProvider language={language}>
      <DataCenterPage />
    </UiLanguageProvider>
  );
  const view = render(page('zh-CN'));
  fireEvent.click(screen.getByRole('button', { name: '入库文档' }));
  fireEvent.change(screen.getByRole('textbox', { name: '文档 / 资产名称' }), {
    target: { value: '本机预览资料.txt' },
  });
  fireEvent.click(screen.getByRole('button', { name: '提交清洗并入库' }));
  fireEvent.click(screen.getByRole('button', { name: '血缘目录' }));
  expect(screen.getByText('本机预览资料.txt')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '数据清洗' }));
  fireEvent.click(screen.getByRole('button', { name: '血缘目录' }));
  view.rerender(page('en'));
  expect(screen.getByText('本机预览资料.txt')).toBeVisible();
});

it('keeps dataset creation shared by the preview dialog and dataset panel', () => {
  render(
    <UiLanguageProvider language="zh-CN">
      <EvaluationCenterPage />
    </UiLanguageProvider>
  );
  fireEvent.click(screen.getByRole('button', { name: '新建数据集' }));
  fireEvent.change(screen.getByRole('textbox', { name: '数据集名称' }), {
    target: { value: '本机预览回归集' },
  });
  fireEvent.click(screen.getByRole('button', { name: '创建数据集' }));
  fireEvent.click(screen.getByRole('button', { name: '数据集管理' }));
  expect(screen.getByText('本机预览回归集')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '总览' }));
  fireEvent.click(screen.getByRole('button', { name: '数据集管理' }));
  expect(screen.getByText('本机预览回归集')).toBeVisible();
});

it('selects connected consoles without presenting synthetic controls', () => {
  jest.mocked(useBackend).mockReturnValue({ api: backendApi } as ReturnType<typeof useBackend>);
  const view = render(<DataCenterPage />);
  expect(screen.getByText('Live data console')).toBeVisible();
  expect(screen.queryByRole('button', { name: '入库文档' })).not.toBeInTheDocument();
  view.rerender(<EvaluationCenterPage />);
  expect(screen.getByText('Live evaluation console')).toBeVisible();
  expect(screen.queryByRole('button', { name: '新建数据集' })).not.toBeInTheDocument();
});
