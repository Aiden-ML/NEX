'use client';

import { Plus, ShieldCheck } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the evaluators preview using local state and callbacks only. */
export function EvaluationCenterEvaluatorsPreview({
  evaluators,
  setCreateEvalOpen,
  setEvaluators,
  t,
}: Pick<EvaluationCenterPreviewState, 'evaluators' | 'setCreateEvalOpen' | 'setEvaluators' | 't'>) {
  return (
    <div className={styles.panel}>
      <div className={styles.panelHeader}>
        <Group gap={6}>
          <ShieldCheck size={15} />
          <h2 className={styles.panelTitle}>{t('评估器引擎与发布质量门禁规则')}</h2>
        </Group>
        <Button
          size="compact-xs"
          leftSection={<Plus size={13} />}
          onClick={() => setCreateEvalOpen(true)}
        >
          {t('新建评估器')}
        </Button>
      </div>
      <div className={styles.panelBody}>
        <div className={styles.opList}>
          {evaluators.map((rule) => (
            <div key={rule.id} className={styles.opCard} data-enabled={rule.enabled}>
              <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
                <Group gap={6} wrap="wrap">
                  <Text size="sm" fw={600}>
                    {rule.name}
                  </Text>
                  <Badge size="xs" color="blue" variant="light">
                    {rule.category}
                  </Badge>
                  <Badge size="xs" color="gray" variant="outline">
                    {rule.method}
                  </Badge>
                  {rule.inGate && (
                    <Badge size="xs" color="teal" variant="light">
                      {t('阻断门禁 ≥')}
                      {rule.passThreshold.toFixed(2)}
                    </Badge>
                  )}
                </Group>
                <Text size="xs" c="dimmed">
                  {rule.description}
                </Text>
              </Stack>
              <Group gap="md" wrap="nowrap">
                <Switch
                  aria-label={t('加入发布门禁 {v0}', { v0: rule.name })}
                  label={t('门禁')}
                  checked={rule.inGate}
                  onCheckedChange={(checked) =>
                    setEvaluators((cur) =>
                      cur.map((item) => (item.id === rule.id ? { ...item, inGate: checked } : item))
                    )
                  }
                />
                <Switch
                  aria-label={t('启用评估器 {v0}', { v0: rule.name })}
                  checked={rule.enabled}
                  onCheckedChange={(checked) =>
                    setEvaluators((cur) =>
                      cur.map((item) =>
                        item.id === rule.id ? { ...item, enabled: checked } : item
                      )
                    )
                  }
                />
              </Group>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
