'use client';

import { useEffect, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Bell, CheckCheck } from 'lucide-react';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { describeBackendError } from '@/lib/backend';
import { sendBrowserNotification } from '@/lib/browser-notifications';
import { notifications } from '@/lib/notifications';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackend } from './BackendProvider';
import { usePlatform } from './PlatformProvider';
import styles from './sidebar.module.css';

type Notice = {
  id: string;
  title: string;
  content: string;
  href: string;
  created_at: number;
  read_at: number | null;
};
const path = '/v1/workspace/notices';

/** Read personal server receipts and show alerts only with existing browser permission. */
export function ConnectedNotices() {
  const t = useUiText();
  const language = useUiLanguage();
  const { api } = useBackend();
  const { state } = usePlatform();
  const browserAlerts = state.preferences.notifications;
  const router = useRouter();
  const [items, setItems] = useState<Notice[]>([]);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const unread = items.filter((item) => item.read_at === null).length;
  useEffect(() => {
    if (!api) {
      return;
    }
    const controller = new AbortController();
    const activeToasts = new Set<string | number>();
    let known: Set<string> | null = null;
    let running = false;
    async function load() {
      if (running) {
        return;
      }
      running = true;
      try {
        const records = await api!.request<Notice[]>(path, { signal: controller.signal });
        if (controller.signal.aborted) {
          return;
        }
        for (const notice of records) {
          if (known && !known.has(notice.id) && notice.read_at === null) {
            const toastId = notifications.show({
              title: notice.title,
              message: notice.content,
              onClick: () => void read(notice),
              actionLabel: t('查看详情'),
              onClose: () => activeToasts.delete(toastId),
            });
            activeToasts.add(toastId);
            if (
              browserAlerts &&
              typeof Notification !== 'undefined' &&
              Notification.permission === 'granted'
            ) {
              try {
                await sendBrowserNotification({
                  title: t('NEX 有新通知'),
                  body: t('打开工作台查看详情。'),
                  tag: notice.id,
                  href: notice.href,
                });
              } catch {
                // A browser/OS delivery failure must not discard the persisted inbox receipt.
                if (!controller.signal.aborted) {
                  notifications.show({
                    color: 'orange',
                    message: t('系统通知未能发送，提醒已保留在通知中心。'),
                  });
                }
              }
              if (controller.signal.aborted) {
                return;
              }
            }
          }
        }
        known = new Set(records.map((item) => item.id));
        setItems(records);
        setError('');
      } catch (failure) {
        if (!controller.signal.aborted) {
          setError(t(describeBackendError(failure)));
        }
      } finally {
        running = false;
      }
    }
    void load();
    const timer = setInterval(() => void load(), 3000);
    return () => {
      controller.abort();
      clearInterval(timer);
      for (const toastId of activeToasts) {
        notifications.dismiss(toastId);
      }
    };
  }, [api, browserAlerts, t]);
  async function read(notice?: Notice) {
    try {
      await api!.post(
        notice ? `${path}/${encodeURIComponent(notice.id)}/read` : `${path}/read-all`,
        {}
      );
      setItems((current) =>
        current.map((item) =>
          !notice || item.id === notice.id ? { ...item, read_at: Date.now() / 1000 } : item
        )
      );
      if (notice) {
        setOpen(false);
        router.push(notice.href);
      }
    } catch (failure) {
      setError(t(describeBackendError(failure)));
    }
  }
  return (
    <Menu position="right-end" width={340} offset={12} opened={open} onChange={setOpen}>
      <Menu.Target>
        <button
          type="button"
          className={styles.railButton}
          aria-label={unread ? t('通知（{count} 条未读）', { count: unread }) : t('通知')}
        >
          <Bell size={18} />
          {unread > 0 && <span className={styles.noticeBadge} aria-hidden />}
        </button>
      </Menu.Target>
      <Menu.Dropdown className={styles.notificationPopup}>
        <div className={styles.noticeHeader}>
          <h3>{t('通知与提醒')}</h3>
          {unread > 0 && (
            <button type="button" className={styles.noticeReadAll} onClick={() => void read()}>
              <CheckCheck size={13} />
              {t('全部已读')}
            </button>
          )}
        </div>
        {error && (
          <p role="alert" className={styles.noticeEmpty}>
            {error}
          </p>
        )}
        <div className={styles.noticeList}>
          {items.map((item) => (
            <button
              type="button"
              key={item.id}
              className={styles.noticeItem}
              data-unread={item.read_at === null}
              onClick={() => void read(item)}
            >
              <div className={styles.noticeItemTop}>
                <strong>{item.title}</strong>
                <span>{new Date(item.created_at * 1000).toLocaleString(language)}</span>
              </div>
              <p>{item.content}</p>
            </button>
          ))}
        </div>
        {!items.length && !error && <p className={styles.noticeEmpty}>{t('暂无通知与提醒')}</p>}
      </Menu.Dropdown>
    </Menu>
  );
}
