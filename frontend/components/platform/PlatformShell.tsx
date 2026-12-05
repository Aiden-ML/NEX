'use client';

import 'dayjs/locale/zh-cn';
import { useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import Image from 'next/image';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { PanelLeftClose, PenLine, X } from 'lucide-react';
import { AppActionIcon as ActionIcon } from '@/components/ui/AppButton';
import { Box, Group } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { PRODUCT_NAME } from '@/lib/brand';
import { CONVERSATION_PANE, NAVIGATION_RAIL_WIDTH } from '@/lib/navigation-layout';
import { useDisclosure, useHotkeys } from '@/lib/ui-hooks';
import { useUiText } from '@/lib/ui-text';
import { TemporaryChatsProvider } from '../chat/TemporaryChatsProvider';
import { NavigationRail } from './NavigationRail';
import { PageTabs } from './PageTabs';
import { PaneLayoutProvider, usePaneLayout, usePaneWidth } from './PaneLayout';
import { usePlatform } from './PlatformProvider';
import { PlatformSearch } from './PlatformSearch';
import { ResizeHandle } from './ResizeHandle';
import { RouteSurface } from './RouteSurface';
import { SidebarHistory } from './SidebarHistory';
import { SidebarSlotProvider, useSidebarSlot } from './SidebarSlot';
import { StatusSettings } from './StatusSettings';
import classes from './platform.module.css';
import styles from './sidebar.module.css';

/** Fixed top bar + permanent left icon rail + genuine push-layout contextual sidebar. */
export function PlatformShell({ children }: { children: ReactNode }) {
  return (
    <PaneLayoutProvider>
      <SidebarSlotProvider>
        <PlatformShellLayout>{children}</PlatformShellLayout>
      </SidebarSlotProvider>
    </PaneLayoutProvider>
  );
}

function PlatformShellLayout({ children }: { children: ReactNode }) {
  const t = useUiText();
  const pathname = usePathname();
  const router = useRouter();
  const { state, storageError } = usePlatform();
  const { collapsed, setCollapsed, viewport, navigationWidth } = usePaneLayout();
  const sidebarSlot = useSidebarSlot();
  const [mobileOpened, mobile] = useDisclosure(false);
  const [statusOpen, statusModal] = useDisclosure(false);
  const [searchKind, setSearchKind] = useState<'全部' | '对话' | null>(null);
  const conversationPanel = useRef<HTMLElement>(null);
  const { profile } = state;
  const screen = viewport || 1280;
  const isMobile = screen < 640;
  const navigation = usePaneWidth(
    CONVERSATION_PANE.id,
    CONVERSATION_PANE.defaultWidth,
    CONVERSATION_PANE.min,
    Math.min(
      CONVERSATION_PANE.max,
      Math.max(CONVERSATION_PANE.min, screen - NAVIGATION_RAIL_WIDTH - 280)
    ),
    0
  );
  const conversationOpen = isMobile
    ? mobileOpened
    : navigation.isResizing
      ? navigation.width > 0
      : !collapsed;
  const toggleConversations = () => (isMobile ? mobile.toggle() : setCollapsed(conversationOpen));
  const navigate = () => mobile.close();
  useHotkeys([
    ['mod+K', () => setSearchKind((current) => (current ? null : '全部'))],
    ['mod+shift+B', toggleConversations],
    ['mod+,', () => router.push('/settings/general')],
  ]);
  useEffect(() => {
    if (!isMobile || !mobileOpened) {
      return;
    }
    const opener = document.activeElement as HTMLElement | null;
    const closeOnEscape = (event: KeyboardEvent) => {
      if (
        event.key === 'Escape' &&
        !document.querySelector(
          '[data-slot="dialog-content"], [data-slot="dropdown-menu-content"][data-state="open"], [data-slot="select-content"][data-state="open"]'
        )
      ) {
        mobile.close();
        opener?.focus();
      }
    };
    const focusFrame = requestAnimationFrame(() => {
      conversationPanel.current
        ?.querySelector<HTMLElement>('button, a')
        ?.focus({ preventScroll: true });
    });
    document.addEventListener('keydown', closeOnEscape);
    return () => {
      cancelAnimationFrame(focusFrame);
      document.removeEventListener('keydown', closeOnEscape);
      if (opener?.isConnected) {
        opener.focus({ preventScroll: true });
      }
    };
  }, [isMobile, mobileOpened, mobile.close]);

  const discussion = usePaneWidth(
    'temporary-chat',
    440,
    360,
    Math.min(720, screen >= 1080 ? screen - navigationWidth - 360 : screen - 32),
    180
  );

  if (pathname === '/welcome') {
    return (
      <Box mih="100dvh" bg="var(--nex-surface)">
        {children}
      </Box>
    );
  }

  const sidebarWidth = isMobile ? 0 : conversationOpen ? navigation.width : 0;

  return (
    <div
      className="nex-workbench"
      style={
        {
          '--nex-navigation-width': `${navigationWidth}px`,
          '--nex-conversation-width': `${navigation.width}px`,
          '--nex-conversation-occupied': `${sidebarWidth}px`,
          '--nex-temporary-chat-width': `${discussion.width}px`,
        } as CSSProperties
      }
    >
      <header className={classes.topbar}>
        <Tooltip label={t('返回主界面')} position="bottom">
          <Link
            href="/"
            className={classes.topbarBrand}
            aria-label={`${PRODUCT_NAME} ${t('返回主界面')}`}
          >
            <Image
              src="/brand/nex-logo.svg"
              alt={PRODUCT_NAME}
              width={20}
              height={20}
              unoptimized
            />
          </Link>
        </Tooltip>
        <span className={classes.topbarDivider} aria-hidden />
        <PageTabs />
        <Group gap={10} wrap="nowrap" className={classes.topbarRight}>
          <span className={classes.topbarRightBrand}>{PRODUCT_NAME}</span>
        </Group>
      </header>

      <div className={styles.workspaceBody}>
        <div className={styles.navigation}>
          <NavigationRail
            conversationOpen={conversationOpen}
            onToggleConversations={toggleConversations}
            onSearch={() => setSearchKind('全部')}
            onNavigate={navigate}
            onStatus={statusModal.open}
          />
          {isMobile && mobileOpened && (
            <button
              type="button"
              className={styles.backdrop}
              aria-label={t('关闭对话栏遮罩')}
              onClick={mobile.close}
            />
          )}
          <aside
            ref={conversationPanel}
            className={styles.conversations}
            id="nex-conversations"
            aria-label={t('对话栏')}
            role={isMobile && conversationOpen ? 'dialog' : undefined}
            data-open={conversationOpen}
            data-resizing={navigation.isResizing}
            inert={!conversationOpen}
          >
            <div className={styles.conversationInner}>
              <header className={styles.conversationHeader}>
                <span>{sidebarSlot?.activeTitle ?? t('对话列表')}</span>
                <div>
                  <Tooltip label={t('收起侧边栏')} position="bottom">
                    <ActionIcon
                      variant="subtle"
                      aria-label={t('收起对话列表')}
                      className={styles.headerAction}
                      onClick={() => (isMobile ? mobile.close() : setCollapsed(true))}
                    >
                      {isMobile ? <X size={16} /> : <PanelLeftClose size={16} strokeWidth={1.65} />}
                    </ActionIcon>
                  </Tooltip>
                </div>
              </header>
              <div
                ref={sidebarSlot?.setHost}
                className={styles.slotHost}
                hidden={!sidebarSlot?.hasSlot}
              />
              {!sidebarSlot?.hasSlot && (
                <>
                  <Link
                    href="/"
                    aria-label={t('新建对话')}
                    className={styles.newConversation}
                    onClick={navigate}
                  >
                    <PenLine size={16} strokeWidth={1.7} aria-hidden />
                    <span>{t('新建对话')}</span>
                  </Link>
                  <SidebarHistory navigate={navigate} onSearch={() => setSearchKind('对话')} />
                </>
              )}
            </div>
            {!isMobile && (!collapsed || navigation.isResizing) && (
              <ResizeHandle
                {...navigation}
                collapseAt={CONVERSATION_PANE.collapseAt}
                collapseLabel={t('松开收起对话栏')}
                snapWidth={CONVERSATION_PANE.defaultWidth}
                onCollapse={() => {
                  setCollapsed(true);
                  navigation.onCancel();
                }}
                onCommit={(width) => {
                  setCollapsed(false);
                  navigation.onCommit(width);
                }}
                onReset={() => {
                  setCollapsed(false);
                  navigation.onReset();
                }}
                edge="right"
                label={t('调整对话栏宽度')}
                controls="nex-conversations"
              />
            )}
          </aside>
        </div>

        <main className={`${classes.main} nex-main`} inert={isMobile && mobileOpened}>
          {storageError && (
            <Alert color="red" m="md" title={t('本机预览数据无法读取')}>
              {t('已有内容未被覆盖。请检查浏览器存储，当前更改无法保存。')}
            </Alert>
          )}
          <div className={classes.content}>
            <TemporaryChatsProvider key={JSON.stringify([profile.id, profile.role])}>
              <RouteSurface>{children}</RouteSurface>
            </TemporaryChatsProvider>
          </div>
        </main>
      </div>

      {searchKind && (
        <PlatformSearch
          initialKind={searchKind}
          onClose={() => setSearchKind(null)}
          onNavigate={navigate}
        />
      )}
      {statusOpen && <StatusSettings onClose={statusModal.close} />}
    </div>
  );
}
