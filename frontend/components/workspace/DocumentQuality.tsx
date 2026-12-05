'use client';

import { Stack, Text } from '@/components/ui/AppLayout';
import { useUiText } from '@/lib/ui-text';
import workbench from './workbench.module.css';

type SectionReport = {
  status?: string;
  policy_version?: string;
  input_chars?: number;
  output_chars?: number;
  redacted_chars?: number;
  duplicate_lines?: number;
  noise_lines?: number;
  section_number?: number;
  page_number?: number;
  findings?: { code: string; severity: string; count: number; message: string }[];
  preprocessors?: { engine: string; profile: string; operators: string[] }[];
};

export type CleaningReport = SectionReport & {
  sections?: SectionReport[];
  failed_section_number?: number;
};

const qualityLabels: Record<string, string> = {
  passed: '通过',
  rejected: '已拒绝',
  unknown: '未判定',
};

function SectionQuality({ report }: { report: SectionReport }) {
  const t = useUiText();
  const counts = [
    [t('输入字符'), report.input_chars],
    [t('输出字符'), report.output_chars],
    [t('脱敏字符'), report.redacted_chars],
    [t('重复行'), report.duplicate_lines],
    [t('噪声行'), report.noise_lines],
  ].filter(([, value]) => value != null);
  return (
    <Stack gap="xs">
      {counts.length > 0 && (
        <dl className={workbench.measurements}>
          {counts.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      {report.preprocessors?.map((processor) => (
        <Text size="sm" key={processor.engine + processor.profile}>
          {processor.engine} · {processor.profile} · {processor.operators.join('、')}
        </Text>
      ))}
      {report.findings?.map((finding, index) => (
        <Text
          key={finding.code + index}
          size="sm"
          c={finding.severity === 'error' ? 'red' : undefined}
        >
          {finding.message}（{finding.count}）
        </Text>
      ))}
    </Stack>
  );
}

/** Render authorized cleaning metadata, including policy findings and section-level counts. */
export function DocumentQuality({ report }: { report?: CleaningReport }) {
  const t = useUiText();
  return (
    <Stack gap="xs">
      <Text component="h3" fw={600}>
        {t('清洗报告')}
      </Text>
      {report?.status ? (
        <>
          <Text size="sm">
            {t(qualityLabels[report.status] ?? report.status)}
            {report.policy_version ? t(' · 策略 {value0}', { value0: report.policy_version }) : ''}
          </Text>
          {report.sections?.length ? (
            report.sections.map((section, index) => (
              <details
                key={section.section_number ?? index}
                open={
                  (report.failed_section_number != null &&
                    report.failed_section_number === section.section_number) ||
                  undefined
                }
              >
                <summary>
                  {t('第')}
                  {section.section_number ?? index + 1}
                  {t('节')}
                  {section.page_number != null &&
                    t(' · 第 {value0} 页', { value0: section.page_number })}
                  {section.status && ` · ${t(qualityLabels[section.status] ?? section.status)}`}
                </summary>
                <SectionQuality report={section} />
              </details>
            ))
          ) : (
            <SectionQuality report={report} />
          )}
        </>
      ) : (
        <Text size="sm">{t('暂无清洗报告')}</Text>
      )}
    </Stack>
  );
}
