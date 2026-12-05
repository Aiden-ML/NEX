'use client';

import { useEffect, useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { serverChatPath } from '@/lib/workspace-api';
import { useBackend } from '../platform/BackendProvider';
import { usePlatform } from '../platform/PlatformProvider';

type Operation = {
  id: string;
  kind: 'personal_text' | 'mcp_call';
  status: 'pending' | 'executing' | 'succeeded' | 'failed' | 'unknown' | 'rejected' | 'expired';
  arguments: Record<string, unknown>;
  result: Record<string, unknown> | null;
  error: string | null;
};
const statusLabels: Record<Operation['status'], string> = {
  pending: '等待确认',
  executing: '正在执行',
  succeeded: '已执行',
  failed: '执行未完成',
  unknown: '执行结果待核实',
  rejected: '已拒绝',
  expired: '已过期',
};

/** Review the exact server-retained payload; decisions never submit replacement arguments. */
export function ConnectedWriteOperations({
  chatId,
  version,
  busy,
  onResolved,
}: {
  chatId: string;
  version: string;
  busy: boolean;
  onResolved: (id: string) => void;
}) {
  const t = useUiText();
  const { api } = useBackend();
  const { personalSpace } = usePlatform();
  const path = `${serverChatPath(chatId)}/operations`;
  const operations = useBackendQuery<Operation[]>(path);
  const [deciding, setDeciding] = useState<string | null>(null);
  const [error, setError] = useState('');
  const reload = operations.reload;
  useEffect(() => {
    reload();
  }, [version, reload]);

  async function decide(id: string, approve: boolean) {
    if (!api || deciding || busy) {
      return;
    }
    setDeciding(id);
    setError('');
    try {
      const receipt = await api.post<Operation>(`${path}/${encodeURIComponent(id)}/decision`, {
        approve,
      });
      if (receipt.status === 'succeeded') {
        personalSpace?.reload();
      }
      if (!['pending', 'executing'].includes(receipt.status)) {
        onResolved(receipt.id);
      }
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      reload();
      setDeciding(null);
    }
  }

  const items = Array.isArray(operations.data) ? operations.data : [];
  if (!items.length && !operations.error && !error) {
    return null;
  }
  return (
    <Stack gap="sm" aria-label={t('写入操作确认')}>
      {(operations.error || error) && (
        <Alert color="red" title={t('操作回执读取失败')}>
          {error || operations.error}
          <Button size="xs" variant="subtle" onClick={reload}>
            {t('刷新操作回执')}
          </Button>
        </Alert>
      )}
      {items.map((operation) => (
        <Alert
          key={operation.id}
          title={`${t(statusLabels[operation.status])} · ${operation.kind === 'personal_text' ? String(operation.arguments.name) : String(operation.arguments.tool_name)}`}
        >
          {operation.status === 'pending' && (
            <Stack gap="xs">
              <Text size="sm">
                {operation.kind === 'personal_text'
                  ? operation.arguments.replace_entry_id
                    ? t('替换个人空间中的指定文件，旧原件仍保留。')
                    : t('在个人空间保存新文件。')
                  : t('调用 MCP 写入工具。请检查目标和完整参数。')}
              </Text>
              {operation.kind === 'personal_text' ? (
                <>
                  <Text size="sm">
                    {t('目标目录：')}
                    {operation.arguments.parent_id
                      ? String(operation.arguments.parent_id)
                      : t('个人空间根目录')}
                  </Text>
                  <pre
                    style={{
                      whiteSpace: 'pre-wrap',
                      overflowWrap: 'anywhere',
                      maxHeight: 240,
                      overflow: 'auto',
                    }}
                  >
                    {String(operation.arguments.content)}
                  </pre>
                </>
              ) : (
                <pre
                  style={{
                    whiteSpace: 'pre-wrap',
                    overflowWrap: 'anywhere',
                    maxHeight: 240,
                    overflow: 'auto',
                  }}
                >
                  {JSON.stringify(operation.arguments, null, 2)}
                </pre>
              )}
              <Group>
                <Button
                  size="xs"
                  loading={deciding === operation.id}
                  disabled={!!deciding || busy}
                  onClick={() => void decide(operation.id, true)}
                >
                  {t('确认执行')}
                </Button>
                <Button
                  size="xs"
                  variant="outline"
                  disabled={!!deciding || busy}
                  onClick={() => void decide(operation.id, false)}
                >
                  {t('拒绝')}
                </Button>
              </Group>
            </Stack>
          )}
          {operation.status === 'succeeded' && (
            <Text size="sm">
              {operation.kind === 'personal_text'
                ? t('文件已保存至个人空间，可在工作空间中预览。')
                : t('工具已返回执行回执。')}
            </Text>
          )}
          {operation.error && <Text size="sm">{t(operation.error)}</Text>}
          {operation.status === 'unknown' && (
            <Text size="sm">{t('请先核对目标系统，避免重复执行。')}</Text>
          )}
          {operation.status !== 'pending' && (
            <details>
              <summary>{t('查看操作详情')}</summary>
              <pre
                style={{
                  whiteSpace: 'pre-wrap',
                  overflowWrap: 'anywhere',
                  maxHeight: 240,
                  overflow: 'auto',
                }}
              >
                {JSON.stringify(
                  { request: operation.arguments, result: operation.result },
                  null,
                  2
                )}
              </pre>
            </details>
          )}
        </Alert>
      ))}
    </Stack>
  );
}
