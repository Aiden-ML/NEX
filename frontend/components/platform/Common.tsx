'use client';

import type { ReactNode } from 'react';
import { Info, Inbox } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { Group } from '@/components/ui/AppLayout';
import { Alert, EmptyState } from '@/components/ui/AppSurface';
import { useUiText } from '@/lib/ui-text';
import { useBackend } from './BackendProvider';
import classes from './platform.module.css';

export function PageHeading({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: ReactNode;
}) {
  return (
    <Group justify="space-between" align="flex-start" className={classes.pageHeading}>
      <div>
        <h1 className={classes.title}>{title}</h1>
        <p className={classes.subtitle}>{description}</p>
      </div>
      {action}
    </Group>
  );
}
export function PreviewNotice({ children }: { children?: ReactNode }) {
  const t = useUiText();
  return (
    <div className={classes.notice}>
      <Group gap={8} wrap="nowrap">
        <Info size={14} style={{ flexShrink: 0 }} />
        <span>{children ?? t('当前为本机界面预览，使用示例数据。配置不会连接外部服务。')}</span>
      </Group>
    </div>
  );
}
export function SampleBadge() {
  const t = useUiText();
  return (
    <Badge color="gray" variant="light" size="sm" fw={400}>
      {t('示例数据')}
    </Badge>
  );
}
export function EmptyView({ title, description }: { title: string; description: string }) {
  return (
    <EmptyState
      title={title}
      description={description}
      icon={<Inbox size={30} strokeWidth={1.4} />}
      className={classes.empty}
      size="sm"
    />
  );
}
export function AdminRequired() {
  const t = useUiText();
  const { session } = useBackend();
  return (
    <div className={classes.page}>
      <Alert title={t('此页面仅供管理员使用')} color="gray">
        {session
          ? t('当前账号没有管理员权限。')
          : t('当前正在预览员工视图。可从账号菜单切换预览身份。')}
      </Alert>
    </div>
  );
}
