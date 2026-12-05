'use client';

import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, SimpleGrid, Text } from '@/components/ui/AppLayout';
import { Alert } from '@/components/ui/AppSurface';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { UsageHeatmap } from './UsageHeatmap';

type Usage = {
  timezone: string;
  month: string;
  chats: number;
  turns: number;
  active_days: number;
  model_attempts: number;
  prompt_tokens: number;
  completion_tokens: number;
  unknown_usage: number;
  metered_since: string | null;
  daily: Record<string, number>;
};

/** Show persisted account activity and observed tokens, with explicit measurement coverage. */
export function ConnectedUsage() {
  const t = useUiText();
  const language = useUiLanguage();
  const query = useBackendQuery<Usage>('/v1/workspace/usage');
  const data = query.data;
  return (
    <section aria-label={t('真实账号用量')}>
      <Group justify="space-between">
        <Text fw={600}>{t('用量')}</Text>
        <Button size="xs" variant="subtle" onClick={query.reload}>
          {t('刷新用量')}
        </Button>
      </Group>
      {query.error && <Alert color="red">{t(query.error)}</Alert>}
      {query.loading && !data && <Text>{t('正在读取真实用量…')}</Text>}
      {data && (
        <>
          <Text size="xs" c="dimmed" mt="sm" mb="lg">
            {data.month} · {data.timezone} · {t('当前账号')}
          </Text>
          <SimpleGrid cols={3} mb="lg">
            <div>
              <Text size="xs" c="dimmed">
                {t('本月对话 / 消息')}
              </Text>
              <Text fw={600}>
                {data.chats} / {data.turns}
              </Text>
            </div>
            <div>
              <Text size="xs" c="dimmed">
                {t('已记录模型Token')}
              </Text>
              <Text fw={600}>
                {(data.prompt_tokens + data.completion_tokens).toLocaleString(language)}
              </Text>
              <Text size="xs">
                {t('输入 {input} · 输出 {output}', {
                  input: data.prompt_tokens,
                  output: data.completion_tokens,
                })}
              </Text>
            </div>
            <div>
              <Text size="xs" c="dimmed">
                {t('本月活跃天数')}
              </Text>
              <Text fw={600}>
                {data.active_days} {t('天')}
              </Text>
            </div>
          </SimpleGrid>
          <div style={{ overflowX: 'auto' }}>
            <UsageHeatmap daily={data.daily} />
          </div>
          <Text size="xs" c="dimmed" mt="md">
            {t(
              '活动按已留存对话消息统计。模型计量包含启用后根模型及子代理执行，{attempts} 次执行中 {unknown} 次用量不完整；未返回的 Token 不计作零用量。',
              { attempts: data.model_attempts, unknown: data.unknown_usage }
            )}
          </Text>
          <Text size="xs" c="dimmed" mt="xs">
            {data.metered_since
              ? t('当前账号最早计量记录：{date}。', {
                  date: new Date(data.metered_since).toLocaleString(language),
                })
              : t('当前账号尚无模型计量记录。')}{' '}
            {t('启用前历史模型调用和连接测试未回填；此处为服务端观测，费用以供应商账单为准。')}
          </Text>
        </>
      )}
    </section>
  );
}
