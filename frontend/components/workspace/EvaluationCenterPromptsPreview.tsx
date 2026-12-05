'use client';

import { Plus } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Stack, Text } from '@/components/ui/AppLayout';
import { notifications } from '@/lib/notifications';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the prompts preview using local state and callbacks only. */
export function EvaluationCenterPromptsPreview({
  activePrompt,
  prompts,
  setCreatePromptOpen,
  setPrompts,
  setSelectedPromptId,
  t,
}: Pick<
  EvaluationCenterPreviewState,
  'activePrompt' | 'prompts' | 'setCreatePromptOpen' | 'setPrompts' | 'setSelectedPromptId' | 't'
>) {
  return (
    <div className={styles.splitWorkbench}>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('Prompt 资产版本')}</h2>
          <Button
            size="compact-xs"
            leftSection={<Plus size={13} />}
            onClick={() => setCreatePromptOpen(true)}
          >
            {t('新建版本')}
          </Button>
        </div>
        <div className={styles.panelBody}>
          <Stack gap={6}>
            {prompts.map((item) => (
              <button
                key={item.id}
                type="button"
                className={styles.cubeHeaderBtn}
                data-active={item.id === activePrompt.id}
                onClick={() => setSelectedPromptId(item.id)}
              >
                <Stack gap={2} style={{ textAlign: 'left', minWidth: 0 }}>
                  <Text size="xs" fw={600} truncate>
                    {item.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {item.version} / Grounded {item.groundedness.toFixed(2)}
                  </Text>
                </Stack>
                <Badge
                  size="xs"
                  color={item.label === 'production' ? 'teal' : 'gray'}
                  variant="light"
                >
                  {item.label}
                </Badge>
              </button>
            ))}
          </Stack>
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <div>
            <h2 className={styles.panelTitle}>
              {activePrompt.name} ({activePrompt.version})
            </h2>
            <Text size="xs" c="dimmed">
              {t('更新时间：')}
              {activePrompt.updatedAt}
              {t('/ 关联忠实度')} {activePrompt.groundedness.toFixed(2)}
              {t('/ 正确性')} {activePrompt.correctness.toFixed(2)}
            </Text>
          </div>
          {activePrompt.label !== 'production' && (
            <Button
              size="compact-xs"
              onClick={() => {
                setPrompts((cur) =>
                  cur.map((item) =>
                    item.name === activePrompt.name
                      ? {
                          ...item,
                          label: item.id === activePrompt.id ? 'production' : 'staging',
                        }
                      : item
                  )
                );
                notifications.show({
                  message: t('已将 {v0} {v1} 提升为 production', {
                    v0: activePrompt.name,
                    v1: activePrompt.version,
                  }),
                });
              }}
            >
              {t('发布为 Production')}
            </Button>
          )}
        </div>
        <div className={styles.panelBody}>
          <pre className={styles.codeBlock}>{activePrompt.template}</pre>
        </div>
      </div>
    </div>
  );
}
