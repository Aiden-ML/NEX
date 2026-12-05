'use client';

import { DataTable } from '@/components/ui/AppDataTable';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { notifications } from '@/lib/notifications';
import { auditEvents } from './dataCenterPreviewData';
import type { DataCenterPreviewState } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Present the governance preview using local state and callbacks only. */
export function DataCenterGovernancePreview({
  piiPolicies,
  setPiiPolicies,
  t,
}: Pick<DataCenterPreviewState, 'piiPolicies' | 'setPiiPolicies' | 't'>) {
  return (
    <Stack gap="md">
      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('企业 PII 自动脱敏与行级隔离策略')}</h2>
        </div>
        <div className={styles.panelBody}>
          <Stack gap="sm">
            {[
              {
                key: 'rowLevelAcl' as const,
                label: t('强制启用多租户与部门行级隔离 (Row-Level Security)'),
                desc: t('所有 Cube 查询与向量检索自动注入 tenant_id 与授权集合白名单。'),
              },
              {
                key: 'phone' as const,
                label: t('入库前脱敏手机号与座机号'),
                desc: t('由 Data-Juicer 清洗网关在切片落库前替换为 [PHONE_REDACTED]。'),
              },
              {
                key: 'idCard' as const,
                label: t('入库前脱敏身份证与银行卡号'),
                desc: t('防止敏感个人证照信息进入共享向量库。'),
              },
              {
                key: 'apiSecret' as const,
                label: t('拦截并遮蔽 API Key / 数据库凭据串'),
                desc: t('自动识别 sk-、Bearer、postgres:// 等敏感凭据模式。'),
              },
            ].map((policy) => (
              <Group
                key={policy.key}
                justify="space-between"
                py={8}
                style={{ borderBottom: '1px solid var(--nex-border)' }}
              >
                <div>
                  <Text size="sm" fw={550}>
                    {policy.label}
                  </Text>
                  <Text size="xs" c="dimmed" mt={2}>
                    {policy.desc}
                  </Text>
                </div>
                <Switch
                  aria-label={policy.label}
                  checked={piiPolicies[policy.key]}
                  onCheckedChange={(checked) => {
                    setPiiPolicies((cur) => ({ ...cur, [policy.key]: checked }));
                    notifications.show({
                      message: t('已更新策略「{v0}」', { v0: policy.label }),
                    });
                  }}
                />
              </Group>
            ))}
          </Stack>
        </div>
      </div>

      <div className={styles.panel}>
        <div className={styles.panelHeader}>
          <h2 className={styles.panelTitle}>{t('数据治理与权限变更审计日志')}</h2>
        </div>
        <div className={styles.panelBody}>
          <DataTable
            records={auditEvents}
            columns={[
              { accessor: 'time', title: t('时间'), width: 150 },
              { accessor: 'actor', title: t('操作者'), width: 130 },
              { accessor: 'action', title: t('事件类型'), width: 150 },
              { accessor: 'target', title: t('影响对象') },
              { accessor: 'detail', title: t('详情说明') },
            ]}
          />
        </div>
      </div>
    </Stack>
  );
}
