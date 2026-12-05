'use client';

import { useState } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { NativeSelect } from '@/components/ui/AppInputs';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { Alert } from '@/components/ui/AppSurface';
import { ClientValidationError, describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import {
  mcpPath,
  subagentsPath,
  type ConnectedMcp,
  type ConnectedSubagent,
} from '@/lib/workspace-tools';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading } from '../platform/Common';
import { ConnectedCapabilities } from './ConnectedCapabilities';
import { ConnectedToolEditor } from './ConnectedToolEditor';
import classes from '../platform/platform.module.css';

type Invocation =
  | { kind: 'mcp'; record: ConnectedMcp }
  | { kind: 'subagent'; record: ConnectedSubagent };

/** Real tool directory, connection discovery and caller-owned invocation results. */
export function ConnectedTools() {
  const t = useUiText();
  const { api } = useBackend();
  const mcps = useBackendQuery<ConnectedMcp[]>(mcpPath);
  const agents = useBackendQuery<ConnectedSubagent[]>(subagentsPath);
  const [filter, setFilter] = useState('all');
  const [editor, setEditor] = useState<{
    kind: 'mcp' | 'subagent';
    record?: ConnectedMcp | ConnectedSubagent;
  }>();
  const [invocation, setInvocation] = useState<Invocation>();
  const [tool, setTool] = useState('');
  const [input, setInput] = useState('{}');
  const [allowWrite, setAllowWrite] = useState(false);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState('');
  const [error, setError] = useState('');
  const [output, setOutput] = useState('');
  const reload = () => {
    mcps.reload();
    agents.reload();
  };

  async function connect(record: ConnectedMcp) {
    if (!api || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setFeedback('');
    try {
      const result = await api.post<NonNullable<ConnectedMcp['discovery']>>(
        `${mcpPath}/${record.id}/connect`,
        {}
      );
      setFeedback(
        t('{value0} 已真实连接，发现 {value1} 个工具，耗时 {value2} ms。', {
          value0: record.name,
          value1: result.tools.length,
          value2: result.latency_ms,
        })
      );
      reload();
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }
  function openInvocation(value: Invocation) {
    setInvocation(value);
    setTool(value.kind === 'mcp' ? (value.record.discovery?.tools[0]?.name ?? '') : '');
    setInput(value.kind === 'mcp' ? '{}' : '');
    setAllowWrite(false);
    setOutput('');
    setError('');
  }
  async function invoke() {
    if (!api || !invocation || busy) {
      return;
    }
    setBusy(true);
    setError('');
    setOutput('');
    try {
      if (invocation.kind === 'mcp') {
        let argumentsValue: unknown;
        try {
          argumentsValue = JSON.parse(input);
        } catch {
          throw new ClientValidationError(t('工具参数必须是有效 JSON。'));
        }
        if (
          !argumentsValue ||
          typeof argumentsValue !== 'object' ||
          Array.isArray(argumentsValue)
        ) {
          throw new ClientValidationError(t('工具参数必须是 JSON 对象。'));
        }
        const result = await api.post<{ status: string; result: unknown }>(
          `${mcpPath}/${invocation.record.id}/tools/${encodeURIComponent(tool)}/call`,
          { arguments: argumentsValue, allow_write: allowWrite }
        );
        setOutput(JSON.stringify(result, null, 2));
      } else {
        const result = await api.post<{
          status: string;
          error_code: string | null;
          result: { response: { answer: string } } | null;
        }>(`${subagentsPath}/${invocation.record.id}/runs`, { task: input });
        setOutput(`${result.status}\n${result.result?.response.answer ?? result.error_code ?? ''}`);
      }
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={classes.page}>
      <PageHeading
        title={t('工具')}
        description={t('连接 MCP 服务，创建并调用 Subagent。')}
        action={
          <Group>
            <Button onClick={() => setEditor({ kind: 'mcp' })}>{t('导入 MCP 配置')}</Button>
            <Button onClick={() => setEditor({ kind: 'subagent' })}>{t('创建 Subagent')}</Button>
          </Group>
        }
      />
      <Stack gap="lg">
        {editor ? (
          <ConnectedToolEditor
            key={editor.record?.id ?? editor.kind}
            {...editor}
            onClose={() => setEditor(undefined)}
            onSaved={() => {
              setEditor(undefined);
              reload();
              setFeedback(t('工具已保存到服务器。'));
            }}
          />
        ) : (
          <>
            <ConnectedCapabilities />
            <Group justify="space-between">
              <AppSegments
                aria-label={t('工具类型')}
                value={filter}
                onChange={setFilter}
                data={[
                  { value: 'all', label: t('全部') },
                  { value: 'mcp', label: 'MCP' },
                  { value: 'subagent', label: 'Subagent' },
                ]}
              />
              <Button variant="default" onClick={reload}>
                {t('刷新工具')}
              </Button>
            </Group>
            {(mcps.error || agents.error) && (
              <Alert color="red" title={t('工具目录读取失败')}>
                {mcps.error || agents.error}
              </Alert>
            )}
            {filter !== 'subagent' && (
              <section aria-label={t('MCP 服务')}>
                <h2>{t('MCP 服务')}</h2>
                <DataTable
                  records={mcps.data ?? []}
                  noRecordsText={mcps.loading ? t('正在读取…') : t('尚未添加 MCP 服务')}
                  columns={[
                    { accessor: 'name', title: t('服务') },
                    {
                      accessor: 'scope',
                      title: t('归属'),
                      render: (item) => (item.scope === 'enterprise' ? t('企业') : t('个人')),
                    },
                    {
                      accessor: 'state',
                      title: t('连接'),
                      render: (item) =>
                        !item.enabled
                          ? t('已停用')
                          : item.discovery
                            ? t('已连接 · {value0} 个工具', { value0: item.discovery.tools.length })
                            : t('尚未连接'),
                    },
                    {
                      accessor: 'actions',
                      title: t('操作'),
                      render: (item) => (
                        <Group gap="xs">
                          <Button
                            size="xs"
                            variant="subtle"
                            onClick={() => setEditor({ kind: 'mcp', record: item })}
                          >
                            {item.can_manage ? t('配置') : t('查看')} {item.name}
                          </Button>
                          <Button
                            size="xs"
                            variant="subtle"
                            disabled={busy || !item.enabled}
                            onClick={() => void connect(item)}
                          >
                            {t('连接 {name}', { name: item.name })}
                          </Button>
                          <Button
                            size="xs"
                            variant="subtle"
                            disabled={busy || !item.enabled || !item.discovery?.tools.length}
                            onClick={() => openInvocation({ kind: 'mcp', record: item })}
                          >
                            {t('调用 {name}', { name: item.name })}
                          </Button>
                        </Group>
                      ),
                    },
                  ]}
                />
              </section>
            )}
            {filter !== 'mcp' && (
              <section aria-label="Subagent">
                <h2>Subagent</h2>
                <DataTable
                  records={agents.data ?? []}
                  noRecordsText={agents.loading ? t('正在读取…') : t('尚未创建 Subagent')}
                  columns={[
                    { accessor: 'name', title: t('名称') },
                    { accessor: 'description', title: t('职责') },
                    {
                      accessor: 'scope',
                      title: t('归属'),
                      render: (item) => (item.scope === 'enterprise' ? t('企业') : t('个人')),
                    },
                    {
                      accessor: 'state',
                      title: t('状态'),
                      render: (item) =>
                        !item.enabled ? t('已停用') : item.can_run ? t('可运行') : t('模型未授权'),
                    },
                    {
                      accessor: 'actions',
                      title: t('操作'),
                      render: (item) => (
                        <Group gap="xs">
                          <Button
                            size="xs"
                            variant="subtle"
                            onClick={() => setEditor({ kind: 'subagent', record: item })}
                          >
                            {item.can_manage ? t('配置') : t('查看')} {item.name}
                          </Button>
                          <Button
                            size="xs"
                            variant="subtle"
                            disabled={busy || !item.can_run}
                            onClick={() => openInvocation({ kind: 'subagent', record: item })}
                          >
                            {t('运行 {name}', { name: item.name })}
                          </Button>
                        </Group>
                      ),
                    },
                  ]}
                />
              </section>
            )}
          </>
        )}
        {feedback && <Alert title={t('操作结果')}>{feedback}</Alert>}
        {invocation && !editor && (
          <section aria-label={t('工具调用')}>
            <Group justify="space-between">
              <h2>
                {t('调用')}
                {invocation.record.name}
              </h2>
              <Button variant="subtle" onClick={() => setInvocation(undefined)}>
                {t('关闭调用')}
              </Button>
            </Group>
            <Stack gap="md">
              {invocation.kind === 'mcp' && (
                <>
                  <NativeSelect
                    label={t('MCP 工具')}
                    value={tool}
                    onChange={(event) => {
                      setTool(event ?? '');
                      setAllowWrite(false);
                    }}
                    data={(invocation.record.discovery?.tools ?? []).map((item) => ({
                      value: item.name,
                      label: item.name,
                    }))}
                  />
                  <Text size="sm">
                    {
                      invocation.record.discovery?.tools.find((item) => item.name === tool)
                        ?.description
                    }
                  </Text>
                  <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                    {JSON.stringify(
                      invocation.record.discovery?.tools.find((item) => item.name === tool)
                        ?.inputSchema,
                      null,
                      2
                    )}
                  </pre>
                </>
              )}
              <Textarea
                label={invocation.kind === 'mcp' ? t('工具参数 JSON') : t('Subagent 任务')}
                value={input}
                onChange={(event) => setInput(event.currentTarget.value)}
                minRows={5}
              />
              {invocation.kind === 'mcp' && (
                <label>
                  <input
                    type="checkbox"
                    checked={allowWrite}
                    onChange={(event) => setAllowWrite(event.currentTarget.checked)}
                  />{' '}
                  {t('允许本次工具写入')}
                </label>
              )}
              <Button disabled={busy || !input.trim()} onClick={() => void invoke()}>
                {busy ? t('正在执行…') : t('执行工具')}
              </Button>
              {output && (
                <div role="status">
                  <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                    {output.slice(0, 2200)}
                  </pre>
                  {output.length > 2200 && (
                    <details>
                      <summary>{t('查看完整调用结果')}</summary>
                      <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
                        {output}
                      </pre>
                    </details>
                  )}
                </div>
              )}
            </Stack>
          </section>
        )}
        {error && (
          <Alert color="red" title={t('操作失败')}>
            {t(error)}
          </Alert>
        )}
      </Stack>
    </div>
  );
}
