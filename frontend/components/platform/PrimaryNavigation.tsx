'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { BarChart3, CalendarDays, Clock3, Hash, Layers, LayoutGrid, ListTodo } from 'lucide-react';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { SelectionIndicator } from '@/components/ui/SelectionIndicator';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from './PlatformProvider';
import { useSelectionIndicator } from './useSelectionIndicator';
import styles from './sidebar.module.css';

const memberLinks = [
  { href: '/workspace/knowledge', match: '/workspace', label: '工作空间', icon: LayoutGrid },
  { href: '/automations', match: '/automations', label: '定时任务', icon: Clock3 },
  { href: '/tasks', match: '/tasks', label: '任务面板', icon: ListTodo },
  { href: '/channels', match: '/channels', label: '频道', icon: Hash },
  { href: '/calendar', match: '/calendar', label: '日历', icon: CalendarDays },
];

const adminLinks = [
  { href: '/data-center', match: '/data-center', label: '数据中台', icon: Layers },
  { href: '/evaluations', match: '/evaluations', label: '评测中台', icon: BarChart3 },
];

/** Compact destinations use fixed icon positions; admin centres appear in an isolated admin section. */
export function PrimaryNavigation({ onNavigate }: { onNavigate: () => void }) {
  const pathname = usePathname();
  const { state } = usePlatform();
  const t = useUiText();
  const isAdmin = state.profile.role === 'admin';
  const links = isAdmin ? [...memberLinks, ...adminLinks] : memberLinks;
  const active =
    links.find(({ match }) => pathname === match || pathname.startsWith(`${match}/`))?.href ?? '';
  const indicator = useSelectionIndicator(active);

  return (
    <div className={styles.destinations}>
      <div className={styles.destinationTrack} ref={indicator.parentRef}>
        <SelectionIndicator
          target={indicator.target}
          parent={indicator.parent}
          className={styles.railSelection}
        />
        {memberLinks.map(({ href, label, icon: Icon }) => (
          <Tooltip key={href} label={t(label)} position="right">
            <Link
              ref={indicator.controlRef(href)}
              href={href}
              onClick={onNavigate}
              className={styles.railButton}
              data-active={active === href}
              aria-current={active === href ? 'page' : undefined}
              aria-label={t(label)}
            >
              <Icon size={18} strokeWidth={1.7} />
            </Link>
          </Tooltip>
        ))}
        {isAdmin && <div className={styles.adminDivider} aria-hidden />}
        {isAdmin &&
          adminLinks.map(({ href, label, icon: Icon }) => (
            <Tooltip key={href} label={`${t(label)} (${t('管理员')})`} position="right">
              <Link
                ref={indicator.controlRef(href)}
                href={href}
                onClick={onNavigate}
                className={styles.railButton}
                data-active={active === href}
                aria-current={active === href ? 'page' : undefined}
                aria-label={t(label)}
              >
                <Icon size={18} strokeWidth={1.7} />
              </Link>
            </Tooltip>
          ))}
      </div>
    </div>
  );
}
