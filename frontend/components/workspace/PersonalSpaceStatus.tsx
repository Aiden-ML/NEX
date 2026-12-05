'use client';

import { AppButton as Button } from '@/components/ui/AppButton';
import { Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from '../platform/PlatformProvider';

/** Show real server loading and failure states without replacing them with local files. */
export function PersonalSpaceStatus() {
  const t = useUiText();
  const { personalSpace } = usePlatform();
  if (!personalSpace) {
    return null;
  }
  if (personalSpace.error) {
    return (
      <Alert color="red" title={t('个人空间读取失败')}>
        {t(personalSpace.error)}
        <Button variant="subtle" onClick={personalSpace.reload}>
          {t('重新读取')}
        </Button>
      </Alert>
    );
  }
  return (
    <Text size="xs" c="dimmed" role={personalSpace.loading ? 'status' : undefined}>
      {personalSpace.loading
        ? t('正在读取服务器个人空间…')
        : t('文件与目录保存在服务器，容量包含回收站及历史文件。')}
    </Text>
  );
}
