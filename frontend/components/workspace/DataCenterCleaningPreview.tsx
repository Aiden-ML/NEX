'use client';

import { Check, Code2, Copy, FileSpreadsheet, Filter, Play } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppChart } from '@/components/ui/AppChart';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { notifications } from '@/lib/notifications';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the cleaning preview using local state and callbacks only. */
export function DataCenterCleaningPreview({
  cleaningFunnel,
  copiedKey,
  copySnippet,
  locale,
  operators,
  recipeRunning,
  recipeYaml,
  retainedDocs,
  retainedRate,
  sampleDiffs,
  sampleKind,
  setOperators,
  setRecipeRunning,
  setSampleKind,
  t,
}: Pick<
  DataCenterPreviewState,
  | 'cleaningFunnel'
  | 'copiedKey'
  | 'copySnippet'
  | 'locale'
  | 'operators'
  | 'recipeRunning'
  | 'recipeYaml'
  | 'retainedDocs'
  | 'retainedRate'
  | 'sampleDiffs'
  | 'sampleKind'
  | 'setOperators'
  | 'setRecipeRunning'
  | 'setSampleKind'
  | 't'
>) {
  return (
    <div className={styles.splitWorkbench}>
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <Group gap={6}>
            <Filter size={14} />
            <h2 className={styles.panelTitle}>{t('算子流水线编排')}</h2>
          </Group>
          <Button
            size="compact-xs"
            loading={recipeRunning}
            leftSection={<Play size={12} />}
            onClick={() => {
              setRecipeRunning(true);
              setTimeout(() => {
                setRecipeRunning(false);
                notifications.show({
                  message: t('配方试运行完成：保留 {v0} 切片（{v1}%）', {
                    v0: retainedDocs.toLocaleString(locale),
                    v1: retainedRate,
                  }),
                });
              }, 400);
            }}
          >
            {t('试运行')}
          </Button>
        </div>
        <div className={styles.panelBody}>
          <div className={styles.opList}>
            {operators.map((op) => (
              <div key={op.id} className={styles.opCard} data-enabled={op.enabled}>
                <Stack gap={6} style={{ minWidth: 0, flex: 1 }}>
                  <Group gap={6}>
                    <Text size="xs" fw={600} truncate>
                      {op.name}
                    </Text>
                    <Badge
                      size="xs"
                      variant="light"
                      color={
                        op.stage === 'mapper' ? 'blue' : op.stage === 'filter' ? 'orange' : 'indigo'
                      }
                    >
                      {op.stage}
                    </Badge>
                  </Group>
                  <Text size="xs" c="dimmed" lh={1.55}>
                    {t(op.description)}
                  </Text>
                  <Group gap={6} align="center">
                    <Text size="xs" c="dimmed">
                      {op.paramLabel}
                    </Text>
                    <div style={{ width: 112 }}>
                      <Input
                        aria-label={t('{v0} 参数', { v0: op.name })}
                        value={op.paramValue}
                        onChange={(e) => {
                          const val = e.currentTarget.value;
                          setOperators((cur) =>
                            cur.map((item) =>
                              item.id === op.id ? { ...item, paramValue: val } : item
                            )
                          );
                        }}
                      />
                    </div>
                  </Group>
                </Stack>
                <Switch
                  aria-label={t('启用 {v0}', { v0: op.name })}
                  checked={op.enabled}
                  onCheckedChange={(checked) =>
                    setOperators((cur) =>
                      cur.map((item) => (item.id === op.id ? { ...item, enabled: checked } : item))
                    )
                  }
                />
              </div>
            ))}
          </div>
        </div>
      </div>

      <Stack gap="md">
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <h2 className={styles.panelTitle}>{t('清洗漏斗与质量留存分布')}</h2>
            <Badge size="xs" color="teal" variant="light">
              {t('留存率')}
              {retainedRate}%
            </Badge>
          </div>
          <div className={styles.panelBody}>
            <AppChart
              data={cleaningFunnel}
              dataKey="stage"
              metric="count"
              label={t('文档切片数')}
              variant="bar"
            />
          </div>
        </div>

        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Group gap={6}>
              <FileSpreadsheet size={14} />
              <h2 className={styles.panelTitle}>{t('清洗前后多场景样本对照')}</h2>
            </Group>
            <AppSegments
              aria-label={t('样本场景切换')}
              value={sampleKind}
              onChange={(next) => setSampleKind(next as typeof sampleKind)}
              data={[
                { value: 'finance', label: t('财报 PDF') },
                { value: 'web', label: t('网页去噪') },
                { value: 'pii', label: t('PII 脱敏') },
              ]}
            />
          </div>
          <div className={styles.panelBody}>
            <div className={styles.diffGrid}>
              <div>
                <Text size="xs" fw={600} c="dimmed" mb={6}>
                  {t('原始输入文本')}
                </Text>
                <div className={styles.diffBox}>{sampleDiffs[sampleKind].raw}</div>
              </div>
              <div>
                <Text size="xs" fw={600} c="dimmed" mb={6}>
                  {t('Data-Juicer 输出结果')}
                </Text>
                <div className={styles.diffBox}>{sampleDiffs[sampleKind].clean}</div>
              </div>
            </div>
          </div>
        </div>

        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Group gap={6}>
              <Code2 size={14} />
              <h2 className={styles.panelTitle}>{t('实时生成 Data-Juicer Recipe YAML')}</h2>
            </Group>
            <Button
              size="compact-xs"
              variant="default"
              leftSection={copiedKey === 'dj' ? <Check size={12} /> : <Copy size={12} />}
              onClick={() => void copySnippet('dj', recipeYaml)}
            >
              {t('复制配方')}
            </Button>
          </div>
          <div className={styles.panelBody}>
            <pre className={styles.codeBlock}>{recipeYaml}</pre>
          </div>
        </div>
      </Stack>
    </div>
  );
}
