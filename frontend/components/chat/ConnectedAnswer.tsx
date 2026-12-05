'use client';

import { useState } from 'react';
import dynamic from 'next/dynamic';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { useUiText } from '@/lib/ui-text';
import type { WorkspaceRun } from '@/lib/workspace-api';

const MarkdownPreview = dynamic(() => import('../platform/MarkdownPreview'), {
  loading: LoadingAnswer,
  ssr: false,
});
type Evidence = NonNullable<WorkspaceRun['result']>['response']['evidence'][number];

/** Keep the deferred renderer's loading state in the selected interface language. */
function LoadingAnswer() {
  const t = useUiText();
  return <Text>{t('正在排版回复…')}</Text>;
}

/** Link only returned evidence IDs; source details always retain their actual tool-returned text. */
export function ConnectedAnswer({ turn }: { turn: WorkspaceRun }) {
  const t = useUiText();
  const [selected, setSelected] = useState<Evidence | null>(null);
  const evidence = turn.result?.response.evidence ?? [];
  const rawAnswer = turn.result?.response.answer;
  const isWithheld = turn.result?.response.trace?.some(
    (trace) => trace.tool_name === 'model_generation' && trace.metadata?.publication_code
  );
  // Translate server-owned refusal copy only; model answers and source text keep their language.
  const answer = rawAnswer && isWithheld ? t(rawAnswer) : rawAnswer;
  const value = answer?.replace(/\[证据:([^\]]+)\]/g, (literal, id: string) => {
    const index = evidence.findIndex((item) => item.id === id);
    return index < 0
      ? t('{value0}（未核验）', { value0: literal })
      : t('[来源 {value0}](#source-{value1})', { value0: index + 1, value1: index });
  });
  const safeUrl = (url: string | null) => {
    if (!url) {
      return undefined;
    }
    try {
      const parsed = new URL(url);
      return ['http:', 'https:'].includes(parsed.protocol) && !parsed.username && !parsed.password
        ? parsed.href
        : undefined;
    } catch {
      return undefined;
    }
  };
  return (
    <>
      {value ? (
        <MarkdownPreview
          value={value}
          onInternalLink={(href) => {
            const match = /^#source-(\d+)$/.exec(href);
            if (match && evidence[Number(match[1])]) {
              setSelected(evidence[Number(match[1])]);
            }
          }}
        />
      ) : (
        <Text>
          {turn.error_code === 'cancelled'
            ? t('你已停止此回复。')
            : turn.error_code || t('暂无回复')}
        </Text>
      )}
      {!!evidence.length && (
        <Group gap="xs" aria-label={t('返回的引用来源')}>
          {evidence.map((item, index) => (
            <Button key={item.id} variant="subtle" size="xs" onClick={() => setSelected(item)}>
              {t('来源')}
              {index + 1} · {item.title}
            </Button>
          ))}
        </Group>
      )}
      <Modal
        opened={!!selected}
        onClose={() => setSelected(null)}
        title={selected?.title ?? t('引用来源')}
      >
        {selected && (
          <Stack gap="md">
            <Text size="xs">
              {t('证据编号：')}
              {selected.id}
            </Text>
            {safeUrl(selected.source_url) && (
              <a href={safeUrl(selected.source_url)} target="_blank" rel="noopener noreferrer">
                {t('打开原始来源')}
              </a>
            )}
            <Text style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
              {selected.content || t('此次工具未返回正文。')}
            </Text>
            <Text size="xs" c="dimmed">
              {t('内容为该次执行返回的证据快照；搜索摘要不等于已抓取网页全文。')}
            </Text>
          </Stack>
        )}
      </Modal>
    </>
  );
}
