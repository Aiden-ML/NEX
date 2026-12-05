import { act, fireEvent, screen, waitFor, within } from '@testing-library/react';
import { PlatformProvider } from '@/components/platform/PlatformProvider';
import { PlatformShell } from '@/components/platform/PlatformShell';
import { SidebarSlot } from '@/components/platform/SidebarSlot';
import { TooltipProvider } from '@/components/ui/tooltip';
import { render } from '@/tests/helpers';

jest.mock('next/navigation', () => ({
  usePathname: () => '/channels',
  useRouter: () => ({ push: jest.fn(), replace: jest.fn() }),
}));

function renderShell(width: number) {
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: width });
  return render(
    <PlatformProvider>
      <TooltipProvider>
        <PlatformShell>
          <p>页面内容</p>
        </PlatformShell>
      </TooltipProvider>
    </PlatformProvider>
  );
}

describe('Conversation navigation integration', () => {
  beforeEach(() => localStorage.clear());

  it('repeatedly closes and reopens conversations while preserving search and app destinations', async () => {
    const view = renderShell(1280);
    const pane = view.container.querySelector('#nex-conversations')!;
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '收起对话栏' })).toHaveAttribute(
        'aria-expanded',
        'true'
      )
    );
    expect(within(pane as HTMLElement).getByRole('link', { name: '新建对话' })).toHaveAttribute(
      'href',
      '/'
    );
    expect(
      within(screen.getByRole('navigation', { name: '常驻功能栏' })).queryByRole('link', {
        name: '新建对话',
      })
    ).not.toBeInTheDocument();
    const rail = screen.getByRole('navigation', { name: '常驻功能栏' });
    expect(
      Array.from(rail.querySelectorAll('a,button')).map((control) =>
        control.getAttribute('aria-label')
      )
    ).toEqual([
      '收起对话栏',
      '全局搜索',
      '工作空间',
      '定时任务',
      '任务面板',
      '频道',
      '日历',
      '数据中台',
      '评测中台',
      '收起对话栏（空白区域）',
      '通知（1 条未读）',
      '账号菜单',
    ]);
    fireEvent.click(screen.getByRole('button', { name: '收起对话栏' }));
    expect(pane).toHaveAttribute('data-open', 'false');
    expect(pane).toHaveAttribute('inert');
    expect(screen.getByRole('link', { name: '任务面板' })).toHaveAttribute('href', '/tasks');
    expect(screen.getByRole('link', { name: '数据中台' })).toHaveAttribute('href', '/data-center');
    expect(screen.getByRole('link', { name: '评测中台' })).toHaveAttribute('href', '/evaluations');
    expect(screen.getByRole('button', { name: '全局搜索' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: '展开对话栏（空白区域）' }));
    expect(pane).toHaveAttribute('data-open', 'true');
    expect(pane).not.toHaveAttribute('inert');
    fireEvent.click(screen.getByRole('button', { name: '收起对话列表' }));
    expect(pane).toHaveAttribute('data-open', 'false');
    fireEvent.click(screen.getByRole('button', { name: '全局搜索' }));
    expect(await screen.findByRole('dialog', { name: '搜索' })).toBeVisible();
  });

  it('keeps the mobile rail reachable and returns focus after Escape', async () => {
    const view = renderShell(390);
    const toggle = await screen.findByRole('button', { name: '展开对话栏' });
    act(() => toggle.focus());
    fireEvent.click(toggle);
    await waitFor(() =>
      expect(view.container.querySelector('#nex-conversations')).toHaveAttribute(
        'data-open',
        'true'
      )
    );
    await waitFor(() => expect(screen.getByRole('button', { name: '收起对话列表' })).toHaveFocus());
    expect(screen.getByRole('main')).toHaveAttribute('inert');
    expect(screen.getByRole('navigation', { name: '常驻功能栏' })).not.toHaveAttribute('inert');
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(view.container.querySelector('#nex-conversations')).toHaveAttribute(
      'data-open',
      'false'
    );
    expect(screen.getByRole('main')).not.toHaveAttribute('inert');
    expect(toggle).toHaveFocus();
  });

  it('projects page-specific sidebar content into the unified left panel without render loops', async () => {
    Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1280 });
    const view = render(
      <PlatformProvider>
        <TooltipProvider>
          <PlatformShell>
            <SidebarSlot title="设置">
              <nav aria-label="设置菜单">
                <a href="/settings/general">通用</a>
              </nav>
            </SidebarSlot>
            <p>设置主体</p>
          </PlatformShell>
        </TooltipProvider>
      </PlatformProvider>
    );
    const pane = view.container.querySelector('#nex-conversations') as HTMLElement;
    await waitFor(() => expect(within(pane).getByText('设置')).toBeVisible());
    expect(within(pane).getByRole('link', { name: '通用' })).toHaveAttribute(
      'href',
      '/settings/general'
    );
    expect(within(pane).queryByRole('link', { name: '新建对话' })).not.toBeInTheDocument();
  });
});
