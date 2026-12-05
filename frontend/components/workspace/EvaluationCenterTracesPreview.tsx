'use client';

import { CheckCircle2, Layers, Search } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppSegments } from '@/components/ui/AppSegments';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { evaluationScoreLevel as scoreLevel } from './evaluationScore';
import { EvaluationScoreBadge as ScoreBadge } from './EvaluationScoreBadge';
import type { EvaluationCenterPreviewState } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Present the traces preview using local state and callbacks only. */
export function EvaluationCenterTracesPreview({
  detailTab,
  reviewComment,
  reviewLabel,
  reviews,
  selectedRecord,
  selectedSpan,
  setDetailTab,
  setReviewComment,
  setReviewLabel,
  setSelectedRecordId,
  setSelectedSpanId,
  setTraceQuery,
  setTraceStatusFilter,
  setTraceViewMode,
  submitReview,
  t,
  traceQuery,
  traceStatusFilter,
  traceViewMode,
  visibleTraces,
}: Pick<
  EvaluationCenterPreviewState,
  | 'detailTab'
  | 'reviewComment'
  | 'reviewLabel'
  | 'reviews'
  | 'selectedRecord'
  | 'selectedSpan'
  | 'setDetailTab'
  | 'setReviewComment'
  | 'setReviewLabel'
  | 'setSelectedRecordId'
  | 'setSelectedSpanId'
  | 'setTraceQuery'
  | 'setTraceStatusFilter'
  | 'setTraceViewMode'
  | 'submitReview'
  | 't'
  | 'traceQuery'
  | 'traceStatusFilter'
  | 'traceViewMode'
  | 'visibleTraces'
>) {
  return (
    <Stack gap="md">
      <Group gap="sm" wrap="wrap">
        <div style={{ minWidth: 240, flex: 1, maxWidth: 380 }}>
          <Input
            aria-label={t('搜索 Trace 样本')}
            placeholder={t('搜索问题关键词、版本号或领域')}
            leftSection={<Search size={14} />}
            value={traceQuery}
            onChange={(e) => setTraceQuery(e.currentTarget.value)}
          />
        </div>
        <div style={{ width: 150 }}>
          <Select
            aria-label={t('筛选执行状态')}
            value={traceStatusFilter}
            onChange={(v) => setTraceStatusFilter(v ?? 'all')}
            data={[
              { value: 'all', label: t('全部状态') },
              { value: 'success', label: t('通过') },
              { value: 'warning', label: t('预警') },
              { value: 'failed', label: t('失败') },
            ]}
          />
        </div>
      </Group>

      <div className={styles.panel}>
        <div className={styles.panelBody}>
          <DataTable
            records={visibleTraces}
            highlightOnHover
            onRowClick={({ record }) => {
              setSelectedRecordId(record.id);
              setSelectedSpanId(record.spans[0].id);
            }}
            columns={[
              {
                accessor: 'prompt',
                title: t('评测问题'),
                render: (row) => (
                  <Stack gap={2}>
                    <Text size="sm" fw={row.id === selectedRecord.id ? 600 : 450}>
                      {row.prompt}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {row.version} / {row.domain}
                    </Text>
                  </Stack>
                ),
              },
              {
                accessor: 'groundedness',
                title: t('忠实度'),
                width: 96,
                render: (row) => <ScoreBadge value={row.scores.groundedness} />,
              },
              {
                accessor: 'citation_precision',
                title: t('引用精度'),
                width: 96,
                render: (row) => <ScoreBadge value={row.scores.citation_precision} />,
              },
              {
                accessor: 'latencyMs',
                title: t('耗时'),
                width: 90,
                render: (row) => `${row.latencyMs} ms`,
              },
              {
                accessor: 'status',
                title: t('状态'),
                width: 90,
                render: (row) => (
                  <Badge
                    color={
                      row.status === 'success' ? 'teal' : row.status === 'failed' ? 'red' : 'orange'
                    }
                    variant="light"
                  >
                    {row.status === 'success'
                      ? t('通过')
                      : row.status === 'failed'
                        ? t('失败')
                        : t('预警')}
                  </Badge>
                ),
              },
            ]}
          />
        </div>
      </div>

      <div className={styles.traceSplit}>
        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Group gap={6}>
              <Layers size={14} />
              <h2 className={styles.panelTitle}>
                {t('调用链路 (')}
                {selectedRecord.spans.length} Spans)
              </h2>
            </Group>
            <AppSegments
              aria-label={t('Trace 展示模式')}
              value={traceViewMode}
              onChange={(v) => setTraceViewMode(v as 'timeline' | 'tree')}
              data={[
                { value: 'timeline', label: t('甘特瀑布流') },
                { value: 'tree', label: t('调用树') },
              ]}
            />
          </div>
          <div className={styles.panelBody}>
            <Stack gap={4}>
              {selectedRecord.spans.map((span) => {
                const leftPct = (span.startMs / Math.max(1, selectedRecord.latencyMs)) * 100;
                const widthPct = Math.max(
                  4,
                  (span.durationMs / Math.max(1, selectedRecord.latencyMs)) * 100
                );
                return (
                  <button
                    key={span.id}
                    type="button"
                    className={styles.spanRow}
                    data-active={span.id === selectedSpan.id}
                    style={{ paddingLeft: span.parentId ? 20 : 10 }}
                    onClick={() => setSelectedSpanId(span.id)}
                  >
                    <Group gap={5} wrap="nowrap" style={{ minWidth: 0 }}>
                      <Badge
                        size="xs"
                        color={span.kind === 'error' ? 'red' : 'gray'}
                        variant="light"
                      >
                        {span.kind}
                      </Badge>
                      <Text size="xs" fw={550} truncate>
                        {span.name}
                      </Text>
                    </Group>
                    {traceViewMode === 'timeline' ? (
                      <div className={styles.ganttTrack} aria-hidden>
                        <div
                          className={styles.ganttBar}
                          data-kind={span.kind}
                          style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                        />
                      </div>
                    ) : (
                      <Text size="xs" c="dimmed">
                        {span.tokens} tok
                      </Text>
                    )}
                    <Text size="xs" fw={500} style={{ fontVariantNumeric: 'tabular-nums' }}>
                      {span.durationMs} ms
                    </Text>
                  </button>
                );
              })}
            </Stack>
          </div>
        </div>

        <div className={styles.panel}>
          <div className={styles.panelHeader}>
            <Stack gap={2}>
              <h2 className={styles.panelTitle}>{selectedSpan.name}</h2>
              <Text size="xs" c="dimmed">
                {t('耗时')}
                {selectedSpan.durationMs} ms / {selectedSpan.tokens} tokens / \$
                {selectedSpan.costUsd.toFixed(4)}
              </Text>
            </Stack>
            <AppSegments
              aria-label={t('Span 详情视图')}
              value={detailTab}
              onChange={(v) => setDetailTab(v as typeof detailTab)}
              data={[
                { value: 'details', label: t('节点与指标') },
                { value: 'groundedness', label: t('逐句证据') },
                { value: 'raw', label: 'OTel JSON' },
                { value: 'review', label: t('人工复核') },
              ]}
            />
          </div>
          <div className={styles.panelBody}>
            {detailTab === 'details' && (
              <Stack gap="md">
                <div className={styles.metricPillRow}>
                  {[
                    ['Context Relevance', selectedRecord.scores.context_relevance],
                    ['Groundedness', selectedRecord.scores.groundedness],
                    ['Answer Relevance', selectedRecord.scores.answer_relevance],
                    ['Citation Precision', selectedRecord.scores.citation_precision],
                    ['Recall@K', selectedRecord.scores.recall_at_k],
                    ['Correctness', selectedRecord.scores.correctness],
                  ].map(([label, val]) => (
                    <div key={String(label)} className={styles.metricPill}>
                      <span
                        className={styles.scoreDot}
                        data-level={scoreLevel(Number(val))}
                        aria-hidden
                      />
                      <span>{label}</span>
                      <strong>{Number(val).toFixed(2)}</strong>
                    </div>
                  ))}
                </div>
                {selectedSpan.retrievedIds?.length ? (
                  <div>
                    <Text size="xs" fw={600} c="dimmed" mb={6}>
                      {t('召回证据切片 ID')}
                    </Text>
                    <Group gap={6}>
                      {selectedSpan.retrievedIds.map((id) => (
                        <Badge key={id} color="blue" variant="light">
                          {id}
                        </Badge>
                      ))}
                    </Group>
                  </div>
                ) : null}
                {selectedSpan.citedIds?.length ? (
                  <div>
                    <Text size="xs" fw={600} c="dimmed" mb={6}>
                      {t('最终引用证据 ID')}
                    </Text>
                    <Group gap={6}>
                      {selectedSpan.citedIds.map((id) => (
                        <Badge key={id} color="teal" variant="light">
                          {id}
                        </Badge>
                      ))}
                    </Group>
                  </div>
                ) : null}
                <div className={styles.diffGrid}>
                  <div>
                    <Text size="xs" fw={600} c="dimmed" mb={6}>
                      {t('实际生成回答')}
                    </Text>
                    <div className={styles.diffBox}>{selectedRecord.answer}</div>
                  </div>
                  <div>
                    <Text size="xs" fw={600} c="dimmed" mb={6}>
                      {t('标准参考答案')}
                    </Text>
                    <div className={styles.diffBox}>{selectedRecord.expectedAnswer}</div>
                  </div>
                </div>
              </Stack>
            )}

            {detailTab === 'groundedness' && (
              <DataTable
                records={selectedRecord.statements}
                columns={[
                  { accessor: 'statement', title: t('生成陈述 (Statement)') },
                  { accessor: 'evidence', title: t('原文依据 (Supporting Evidence)') },
                  {
                    accessor: 'score',
                    title: t('支撑分'),
                    width: 96,
                    render: (row) => <ScoreBadge value={row.score} />,
                  },
                ]}
              />
            )}

            {detailTab === 'raw' && (
              <pre className={styles.codeBlock}>
                {JSON.stringify(
                  {
                    trace_id: selectedRecord.id,
                    span: selectedSpan.name,
                    kind: selectedSpan.kind,
                    duration_ms: selectedSpan.durationMs,
                    input: selectedSpan.input,
                    output: selectedSpan.output,
                  },
                  null,
                  2
                )}
              </pre>
            )}

            {detailTab === 'review' && (
              <Stack gap="md">
                <form onSubmit={submitReview}>
                  <Stack gap="sm">
                    <Input
                      label={t('复核结论标签')}
                      placeholder={t('例如：通过（引用准确） / 需补充召回')}
                      required
                      value={reviewLabel}
                      onChange={(e) => setReviewLabel(e.currentTarget.value)}
                    />
                    <Textarea
                      label={t('复核说明')}
                      minRows={3}
                      value={reviewComment}
                      onChange={(e) => setReviewComment(e.currentTarget.value)}
                    />
                    <Group justify="flex-end">
                      <Button type="submit" leftSection={<CheckCircle2 size={14} />}>
                        {t('提交复核')}
                      </Button>
                    </Group>
                  </Stack>
                </form>
                {reviews
                  .filter((r) => r.recordId === selectedRecord.id)
                  .map((rev) => (
                    <div key={rev.id} className={styles.diffBox}>
                      <Group justify="space-between" mb={4}>
                        <Badge color="blue" variant="light">
                          {rev.label}
                        </Badge>
                        <Text size="xs" c="dimmed">
                          {rev.time}
                        </Text>
                      </Group>
                      <div>{rev.comment || t('无附加说明')}</div>
                    </div>
                  ))}
              </Stack>
            )}
          </div>
        </div>
      </div>
    </Stack>
  );
}
