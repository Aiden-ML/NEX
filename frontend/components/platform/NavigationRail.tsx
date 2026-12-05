'use client';

import { useState } from 'react';
import { Bell, CheckCheck, PanelLeftClose, PanelLeftOpen, Search } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { dateLabel, type PlatformState } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { AccountMenu } from './AccountMenu';
import { useBackend } from './BackendProvider';
import { ConnectedNotices } from './ConnectedNotices';
import { usePlatform } from './PlatformProvider';
import { PrimaryNavigation } from './PrimaryNavigation';
import styles from './sidebar.module.css';

type NoticeItem = PlatformState['notices'][number];

/** Fixed left icon rail below the top bar; first control toggles the push-layout contextual sidebar. */
export function NavigationRail({
  conversationOpen,
  onToggleConversations,
  onSearch,
  onNavigate,
  onStatus,
}: {
  conversationOpen: boolean;
  onToggleConversations: () => void;
  onSearch: () => void;
  onNavigate: () => void;
  onStatus: () => void;
}) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const { api } = useBackend();
  const [selectedNotice, setSelectedNotice] = useState<NoticeItem | null>(null);
  const unreadCount = state.notices.filter((notice) => !notice.read).length;

  const openNotice = async (notice: NoticeItem) => {
    setSelectedNotice({ ...notice, read: true });
    if (!notice.read) {
      await update((current) => ({
        ...current,
        notices: current.notices.map((item) =>
          item.id === notice.id ? { ...item, read: true } : item
        ),
      }));
    }
  };

  const markAllRead = async () => {
    if (!unreadCount) {
      return;
    }
    await update((current) => ({
      ...current,
      notices: current.notices.map((item) => ({ ...item, read: true })),
    }));
  };

  return (
    <nav className={styles.rail} aria-label={t('常驻功能栏')}>
      <div className={styles.railTop}>
        <Tooltip label={conversationOpen ? t('收起侧边栏') : t('展开侧边栏')} position="right">
          <button
            type="button"
            className={styles.railButton}
            data-active={conversationOpen}
            aria-label={conversationOpen ? t('收起对话栏') : t('展开对话栏')}
            aria-expanded={conversationOpen}
            aria-controls="nex-conversations"
            onClick={onToggleConversations}
          >
            {conversationOpen ? (
              <PanelLeftClose size={19} strokeWidth={1.7} />
            ) : (
              <PanelLeftOpen size={19} strokeWidth={1.7} />
            )}
          </button>
        </Tooltip>
        <Tooltip label={t('搜索 (Ctrl K)')} position="right">
          <button
            type="button"
            className={styles.railButton}
            aria-label={t('全局搜索')}
            aria-keyshortcuts="Control+K Meta+K"
            onClick={onSearch}
          >
            <Search size={18} strokeWidth={1.7} />
          </button>
        </Tooltip>
      </div>
      <div className={styles.railDivider} />
      <PrimaryNavigation onNavigate={onNavigate} />
      <button
        type="button"
        className={styles.railSpace}
        aria-label={conversationOpen ? t('收起对话栏（空白区域）') : t('展开对话栏（空白区域）')}
        aria-expanded={conversationOpen}
        aria-controls="nex-conversations"
        onClick={onToggleConversations}
      />
      <div className={styles.railBottom}>
        {api ? (
          <ConnectedNotices />
        ) : (
          <Menu position="right-end" width={340} offset={12}>
            <Menu.Target>
              <button
                type="button"
                className={styles.railButton}
                aria-label={
                  unreadCount > 0 ? t('通知（{count} 条未读）', { count: unreadCount }) : t('通知')
                }
              >
                <Bell size={18} strokeWidth={1.7} />
                {unreadCount > 0 && <span className={styles.noticeBadge} aria-hidden />}
              </button>
            </Menu.Target>
            <Menu.Dropdown className={styles.notificationPopup}>
              <div className={styles.noticeHeader}>
                <h3>{t('通知与公告')}</h3>
                {unreadCount > 0 && (
                  <button type="button" className={styles.noticeReadAll} onClick={markAllRead}>
                    <CheckCheck size={13} />
                    <span>{t('全部已读')}</span>
                  </button>
                )}
              </div>
              {state.notices.length ? (
                <div className={styles.noticeList}>
                  {state.notices.map((notice) => (
                    <button
                      key={notice.id}
                      type="button"
                      className={styles.noticeItem}
                      data-unread={!notice.read}
                      onClick={() => void openNotice(notice)}
                    >
                      <div className={styles.noticeItemTop}>
                        <span className={styles.noticeItemTitle}>
                          {!notice.read && <span className={styles.noticeItemDot} aria-hidden />}
                          <strong>{notice.title}</strong>
                        </span>
                        <span className={styles.noticeItemDate}>{dateLabel(notice.date)}</span>
                      </div>
                      <p>{notice.content}</p>
                    </button>
                  ))}
                </div>
              ) : (
                <p className={styles.noticeEmpty}>{t('暂无通知与公告')}</p>
              )}
            </Menu.Dropdown>
          </Menu>
        )}
        <AccountMenu onStatus={onStatus} onNavigate={onNavigate} />
      </div>

      <Modal
        opened={Boolean(selectedNotice)}
        onClose={() => setSelectedNotice(null)}
        title={selectedNotice?.title ?? t('通知详情')}
        centered
      >
        {selectedNotice && (
          <Stack gap="md">
            <Group gap="xs">
              <Badge
                size="xs"
                variant="light"
                color={selectedNotice.kind === 'announcement' ? 'blue' : 'gray'}
              >
                {selectedNotice.kind === 'announcement' ? t('系统公告') : t('消息通知')}
              </Badge>
              <Text size="xs" c="dimmed">
                {t('对象：')}
                {t(selectedNotice.audience)}
              </Text>
              <Text size="xs" c="dimmed" ml="auto">
                {dateLabel(selectedNotice.date)}
              </Text>
            </Group>
            <Text size="sm" lh={1.8} style={{ whiteSpace: 'pre-wrap' }}>
              {selectedNotice.content}
            </Text>
            <Group justify="flex-end" mt="xs">
              <Button size="sm" onClick={() => setSelectedNotice(null)}>
                {t('知道了')}
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </nav>
  );
}
