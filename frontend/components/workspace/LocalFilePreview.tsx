'use client';

import { useEffect, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { Alert } from '@/components/ui/AppSurface';
import { readLocalSpaceFile } from '@/lib/local-space';
import { useUiText } from '@/lib/ui-text';

/** Preview an authorized local text file without executing HTML or saving it to cloud storage. */
export function LocalFilePreview({
  file,
  onClose,
}: {
  file: { path: string; name: string };
  onClose: () => void;
}) {
  const t = useUiText();
  const [result, setResult] = useState<{ blob?: File; text?: string; error?: string }>();
  useEffect(() => {
    let active = true;
    void readLocalSpaceFile(file.path)
      .then(async (blob) => {
        const isText =
          blob.type.startsWith('text/') ||
          /\.(md|txt|json|csv|py|js|ts|tsx|jsx|css|html|xml|yaml|yml|toml|log|sql)$/i.test(
            file.name
          );
        if (!isText || blob.size > 2 * 1024 * 1024) {
          if (active) {
            setResult({ blob });
          }
          return;
        }
        const text = await blob.text();
        if (active) {
          setResult({ blob, text });
        }
      })
      .catch((error: unknown) => {
        if (active) {
          setResult({
            error: error instanceof Error ? error.message : t('本地文件读取失败，请重新授权目录。'),
          });
        }
      });
    return () => {
      active = false;
    };
  }, [file.path, file.name]);
  function download() {
    if (!result?.blob) {
      return;
    }
    const url = URL.createObjectURL(result.blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = file.name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <Modal
      opened
      onClose={onClose}
      title={t('{value0} · 本地文件预览', { value0: file.name })}
      size="xl"
    >
      <Stack>
        {!result && <Text role="status">{t('正在读取绑定目录中的文件…')}</Text>}
        {result?.error && (
          <Alert color="red" title={t('本地预览失败')}>
            {t(result.error)}
          </Alert>
        )}
        {result?.text !== undefined && (
          <pre className="whitespace-pre-wrap break-words font-sans text-sm leading-7">
            {result.text}
          </pre>
        )}
        {result?.blob && result.text === undefined && (
          <Text>{t('此格式或大小暂不支持文本预览，请下载查看。')}</Text>
        )}
        {result?.blob && (
          <Button variant="outline" onClick={download}>
            {t('下载本地原件')}
          </Button>
        )}
      </Stack>
    </Modal>
  );
}
