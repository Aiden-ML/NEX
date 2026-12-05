'use client';

import { useEffect, useRef, useState } from 'react';
import { usePathname, useRouter } from 'next/navigation';
import { MessageSquare, PenLine, Plus, X } from 'lucide-react';
import { AppActionIcon as ActionIcon } from '@/components/ui/AppButton';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { isConversationTabPath, pageTabKey, rememberTabPath } from '@/lib/page-tabs';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from './PlatformProvider';
import classes from './platform.module.css';

/** Conversation-only top bar tabs: allows instant switching back to any open chat from any page. */
export function PageTabs() {
  const t = useUiText();
  const pathname = usePathname();
  const router = useRouter();
  const { state } = usePlatform();
  const tabsViewport = useRef<HTMLDivElement>(null);
  const activeKey = pageTabKey(pathname);
  const [paths, setPaths] = useState(() => rememberTabPath([], pathname));

  useEffect(() => {
    setPaths((current) => rememberTabPath(current, pathname));
  }, [pathname]);

  useEffect(() => {
    const viewport = tabsViewport.current;
    if (!viewport || !activeKey) {
      return;
    }
    const reveal = () => {
      const active = viewport.querySelector<HTMLElement>('[data-active="true"]');
      if (!active) {
        return;
      }
      const bounds = active.getBoundingClientRect();
      const visible = viewport.getBoundingClientRect();
      if (bounds.right > visible.right) {
        viewport.scrollLeft += bounds.right - visible.right;
      } else if (bounds.left < visible.left) {
        viewport.scrollLeft -= visible.left - bounds.left;
      }
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(viewport);
    return () => observer.disconnect();
  }, [activeKey, paths]);

  const visiblePaths = paths.filter((path) => {
    if (!isConversationTabPath(path)) {
      return false;
    }
    if (path === '/') {
      return true;
    }
    const id = path.slice('/chat/'.length);
    const previewChat = state.chats.find((chat) => chat.id === id);
    return !previewChat || !previewChat.archived;
  });

  const title = (path: string) => {
    if (path === '/') {
      return t('新对话');
    }
    const id = path.slice('/chat/'.length);
    return state.chats.find((chat) => chat.id === id)?.name ?? t('对话');
  };

  const close = (targetPath: string) => {
    const remaining = visiblePaths.filter((item) => item !== targetPath);
    setPaths((current) => current.filter((item) => item !== targetPath));
    if (targetPath === activeKey) {
      router.push(remaining.at(-1) ?? '/');
    }
  };

  return (
    <div className={classes.pageTabs}>
      <div
        ref={tabsViewport}
        role="tablist"
        aria-label={t('已打开的对话标签页')}
        className={classes.routeTabs}
      >
        <div className={classes.pageTabList}>
          {visiblePaths.map((path) => {
            const isHome = path === '/';
            const isActive = path === activeKey;
            const Icon = isHome ? PenLine : MessageSquare;
            const label = title(path);
            return (
              <div key={path} className={classes.pageTab} data-active={isActive}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  title={label}
                  onClick={() => {
                    if (path !== pathname) {
                      router.push(path);
                    }
                  }}
                >
                  <Icon
                    size={13}
                    strokeWidth={1.65}
                    className={classes.pageTabSection}
                    aria-hidden
                  />
                  <span className={classes.pageTabLabel}>{label}</span>
                </button>
                {!isHome && (
                  <ActionIcon
                    variant="subtle"
                    color="gray"
                    size={16}
                    radius="sm"
                    className={classes.tabClose}
                    aria-label={t('关闭{label}标签页', { label })}
                    onClick={(event) => {
                      event.stopPropagation();
                      close(path);
                    }}
                  >
                    <X size={11} />
                  </ActionIcon>
                )}
              </div>
            );
          })}
        </div>
      </div>
      <Tooltip label={t('新建对话')} position="bottom">
        <button
          type="button"
          className={classes.tabAdd}
          aria-label={t('新建对话标签页')}
          onClick={() => router.push('/')}
        >
          <Plus size={14} strokeWidth={1.75} />
        </button>
      </Tooltip>
    </div>
  );
}
