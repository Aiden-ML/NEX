'use client';

import { useState } from 'react';
import { FileUp } from 'lucide-react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { FileButton } from '@/components/ui/AppSurface';
import { mcpConfigDocument, parseMcpConfig, saveMcpConfig } from '@/lib/mcp-config';
import { notifications } from '@/lib/notifications';
import { canEditResource, type Resource } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from '../platform/PlatformProvider';

const httpExample =
  '{\n  "mcpServers": {\n    "docs": {\n      "url": "https://example.com/mcp"\n    }\n  }\n}';
const stdioExample =
  '{\n  "mcpServers": {\n    "local": {\n      "command": "python",\n      "args": ["server.py"]\n    }\n  }\n}';

/** Edit one saved MCP service or import a JSON document into the local catalogue. */
export function McpConfigEditor({
  resource,
  onClose,
}: {
  resource?: Resource;
  onClose: () => void;
}) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const [source, setSource] = useState(() => (resource ? mcpConfigDocument(resource) : ''));
  const [error, setError] = useState('');
  const isReadOnly = resource ? !canEditResource(state, resource) : false;
  const hasCustomConfig = !!source.trim() && source !== httpExample && source !== stdioExample;

  const setDocument = (value: string) => {
    setSource(value);
    setError('');
  };
  const importFile = async (file: File | null) => {
    if (!file) {
      return;
    }
    try {
      setDocument(await file.text());
    } catch {
      setError(t('无法读取该 JSON 文件。'));
    }
  };
  const save = async () => {
    if (isReadOnly) {
      return;
    }
    let servers: ReturnType<typeof parseMcpConfig>;
    try {
      servers = parseMcpConfig(source);
    } catch (failure) {
      setError((failure as Error).message);
      return;
    }
    if (await update((current) => saveMcpConfig(current, servers, resource?.id))) {
      notifications.show({
        message: resource
          ? t('MCP 配置已保存')
          : t('已保存 {value0} 个 MCP 服务', { value0: servers.length }),
      });
      onClose();
    }
  };

  return (
    <Modal
      opened
      onClose={onClose}
      title={resource ? (isReadOnly ? t('查看 MCP 服务') : t('编辑 MCP 服务')) : t('添加 MCP 服务')}
      size="xl"
      centered
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save();
        }}
      >
        <Stack gap="md">
          <Text size="sm" c="dimmed">
            {resource
              ? t('服务名是 mcpServers 下的键名。')
              : t('粘贴 mcpServers 配置，或导入 JSON 文件。可以一次添加多个服务。')}
          </Text>
          {!resource && (
            <Group gap="xs">
              <FileButton accept=".json,application/json" onChange={importFile}>
                {(props) => (
                  <Button {...props} size="xs" variant="default" leftSection={<FileUp size={14} />}>
                    {t('导入 JSON')}
                  </Button>
                )}
              </FileButton>
              <Button
                type="button"
                size="xs"
                variant="subtle"
                disabled={hasCustomConfig}
                onClick={() => setDocument(httpExample)}
              >
                {t('HTTP 示例')}
              </Button>
              <Button
                type="button"
                size="xs"
                variant="subtle"
                disabled={hasCustomConfig}
                onClick={() => setDocument(stdioExample)}
              >
                {t('stdio 示例')}
              </Button>
            </Group>
          )}
          <Textarea
            label="MCP JSON"
            placeholder={httpExample}
            value={source}
            onChange={(event) => setDocument(event.currentTarget.value)}
            readOnly={isReadOnly}
            spellCheck={false}
            autoCapitalize="off"
            error={error || undefined}
            rows={14}
            resize="vertical"
            styles={{
              input: {
                fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
                lineHeight: 1.65,
                tabSize: 2,
              },
            }}
          />
          <Text size="xs" c="dimmed">
            {t('配置保存在当前浏览器。认证可填写环境变量名，服务连接由后端处理。')}
          </Text>
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              {isReadOnly ? t('关闭') : t('取消')}
            </Button>
            {!isReadOnly && (
              <Button type="submit" disabled={!source.trim()}>
                {t('保存配置')}
              </Button>
            )}
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
