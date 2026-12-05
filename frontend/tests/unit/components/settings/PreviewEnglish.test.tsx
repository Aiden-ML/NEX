import { fireEvent, screen } from '@testing-library/react';
import { useBackend } from '@/components/platform/BackendProvider';
import { PaneLayoutProvider } from '@/components/platform/PaneLayout';
import { usePlatform } from '@/components/platform/PlatformProvider';
import { AdminUsersPage } from '@/components/settings/AdminUsersPage';
import { ServicesPage } from '@/components/settings/ServicesPage';
import { WebSearchPage } from '@/components/settings/WebSearchPage';
import { PermissionsPage } from '@/components/workspace/PermissionsPage';
import { ResourcePage } from '@/components/workspace/ResourcePage';
import { createPreviewState } from '@/lib/preview-data';
import { UiLanguageProvider } from '@/lib/ui-text';
import { render } from '@/tests/helpers';

jest.mock('@/components/platform/BackendProvider', () => ({ useBackend: jest.fn() }));
jest.mock('@/components/platform/PlatformProvider', () => ({ usePlatform: jest.fn() }));

beforeEach(() => {
  jest.mocked(useBackend).mockReturnValue({ api: null, session: null, signOut: jest.fn() });
  jest.mocked(usePlatform).mockReturnValue({
    state: createPreviewState(),
    storageError: false,
    update: jest.fn().mockResolvedValue(true),
  });
});

const show = (content: React.ReactNode) =>
  render(
    <UiLanguageProvider language="en">
      <PaneLayoutProvider>{content}</PaneLayoutProvider>
    </UiLanguageProvider>
  );

it('translates preview model and service controls and the built-in service descriptions', () => {
  show(<ServicesPage />);
  expect(screen.getByRole('heading', { name: 'Models and services' })).toBeVisible();
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'Service configuration' }), { button: 0 });
  expect(screen.getByText('Enterprise knowledge retrieval engine')).toBeVisible();
  expect(screen.getByText('Public service catalog')).toBeVisible();
});

it('translates preview member management while preserving member records', () => {
  const state = createPreviewState();
  state.members[0].name = '中文成员姓名';
  jest.mocked(usePlatform).mockReturnValue({ state, storageError: false, update: jest.fn() });
  show(<AdminUsersPage />);
  expect(screen.getByRole('heading', { name: 'User management' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Search members' })).toBeVisible();
  expect(screen.getByText('中文成员姓名')).toBeVisible();
});

it('translates preview knowledge cards without translating their resource names', () => {
  const state = createPreviewState();
  const resource = state.resources.find(
    (item) => item.section === 'knowledge' && item.scope === 'enterprise'
  )!;
  resource.name = '中文知识库名称';
  jest.mocked(usePlatform).mockReturnValue({ state, storageError: false, update: jest.fn() });
  show(<ResourcePage section="knowledge" enterprise />);
  expect(screen.getByRole('heading', { name: 'Enterprise Knowledge bases' })).toBeVisible();
  expect(screen.queryByText('让资料有序沉淀，让知识随时可用。')).not.toBeInTheDocument();
  expect(screen.getByText('中文知识库名称')).toBeVisible();
});

it('translates the preview search configuration and access-request empty states', () => {
  const search = show(<WebSearchPage />);
  expect(screen.getByRole('heading', { name: 'Web search' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Add engine' })).toBeVisible();
  expect(screen.getByText('Search response preview')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Run simulated search' }));
  expect(screen.getByText('2 simulated results')).toBeVisible();
  expect(screen.getByText('https://example.com/nex-preview/rag-evaluation')).toBeVisible();
  expect(screen.queryByText(/\d+\s*ms/)).not.toBeInTheDocument();
  search.unmount();
  show(<PermissionsPage />);
  expect(screen.getByRole('heading', { name: 'Access approvals' })).toBeVisible();
});
