'use client';

import Link from 'next/link';
import { AppButton } from '@/components/ui/AppButton';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { PRODUCT_NAME } from '@/lib/brand';
import { useUiText } from '@/lib/ui-text';

/** A small reusable welcome surface for the component workshop. */
export function Welcome() {
  const t = useUiText();
  return (
    <Card style={{ maxWidth: 520, margin: '80px auto' }}>
      <CardHeader>
        <CardTitle>
          {t('欢迎使用')} {PRODUCT_NAME}
        </CardTitle>
        <CardDescription>{t('连接知识、服务与团队的工作空间')}</CardDescription>
      </CardHeader>
      <CardContent>
        <AppButton component={Link} href="/">
          {t('开始对话')}
        </AppButton>
      </CardContent>
    </Card>
  );
}
