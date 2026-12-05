'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { Alert } from '@/components/ui/AppSurface';
import type { CatalogVersion } from '@/lib/data-catalog';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';

type PreviewPage = {
  id: string;
  name: string;
  text: string;
  offset: number;
  total_characters: number;
  next_offset: number | null;
};

/** Display a bounded page of authorized, cleaned document text; never load raw HTML or remote assets. */
export function DocumentPreview({
  version,
  onClose,
}: {
  version: CatalogVersion;
  onClose: () => void;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const [offset, setOffset] = useState(0);
  const preview = useBackendQuery<PreviewPage>(
    `/v1/data/documents/${encodeURIComponent(version.id)}/preview?offset=${offset}&limit=10000`
  );

  return (
    <Modal
      opened
      onClose={onClose}
      title={t('{value0} · 文件预览', { value0: version.name })}
      size="xl"
    >
      <Stack gap="md">
        {preview.loading && <Text role="status">{t('正在读取文件内容…')}</Text>}
        {preview.error && (
          <Alert title={t('预览失败')} color="red">
            {t(preview.error)}
            <Button variant="subtle" onClick={preview.reload}>
              {t('重新读取')}
            </Button>
          </Alert>
        )}
        {preview.data && (
          <>
            <Text size="sm" c="dimmed">
              {t('已处理的文本内容 · 共')}
              {preview.data.total_characters.toLocaleString(language)}
              {t('字符')}
            </Text>
            <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7">
              {preview.data.text || t('此页没有可显示的文本。')}
            </pre>
            <Group justify="space-between">
              <Button
                variant="outline"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - 10000))}
              >
                {t('上一页')}
              </Button>
              <Text size="sm">
                {t('第')}
                {Math.floor(offset / 10000) + 1}
                {t('页')}
              </Text>
              <Button
                variant="outline"
                disabled={preview.data.next_offset === null}
                onClick={() => setOffset(preview.data!.next_offset!)}
              >
                {t('下一页')}
              </Button>
            </Group>
          </>
        )}
      </Stack>
    </Modal>
  );
}
