'use client';

import { useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Paper } from '@/components/ui/AppSurface';
import { useUiText } from '@/lib/ui-text';
import { ResizableDrawer } from '../platform/ResizableDrawer';
import traceStyles from './AssistantTracePreview.module.css';

export type PreviewToolCall = {
  id: string;
  name: string;
  summary: string;
  args: string;
  output: string;
  status: 'done' | 'running' | 'error';
};

export type PreviewSubagentRun = {
  id: string;
  workerIndex: number;
  title: string;
  status: 'done' | 'running' | 'error';
  duration: string;
  thinking: string;
  tools: PreviewToolCall[];
  summary: string;
};

const defaultThinking =
  '1. 解析问题目标：明确需要按目标、用户、竞品与结论四维度拆解调研步骤。\n2. 检索已授权的企业知识库与历史项目文档，核对内部规范模板。\n3. 派发 2 个子代理并行完成「内部调研规范检索」与「竞品维度清单整理」，汇总后输出结构化建议。';

const defaultTools: PreviewToolCall[] = [
  {
    id: 'tc-1',
    name: 'search_knowledge',
    summary: '产品与设计 / 调研与灵感（top_k=5）',
    args: '{\n  "query": "产品调研步骤 需求访谈 竞品分析模板",\n  "kb_ids": ["kb-product", "kb-research"],\n  "top_k": 5\n}',
    output: '命中 4 个高相关切片（最高相似度 0.942）：产品需求说明.pdf P12、用户访谈摘要.pdf P3。',
    status: 'done',
  },
  {
    id: 'tc-2',
    name: 'cube_query_metrics',
    summary: 'EnterpriseKnowledgeChunks · 近 30 日调研文档覆盖度',
    args: '{\n  "measures": ["chunkCount", "avgQualityScore"],\n  "dimensions": ["sourceName"]\n}',
    output: '返回 5 条记录（缓存命中，耗时 28 ms），平均清洗分 93.4。',
    status: 'done',
  },
];

const defaultSubagents: PreviewSubagentRun[] = [
  {
    id: 'sa-1',
    workerIndex: 1,
    title: '内部调研规范核对 Subagent',
    status: 'done',
    duration: '1.4s',
    thinking: '检视企业内部《产品需求说明》与《用户访谈摘要》，提取必须覆盖的决策依据字段。',
    tools: [
      {
        id: 'sa1-t1',
        name: 'read_document_chunks',
        summary: '产品需求说明.pdf · 第 2 章调研基线',
        args: '{ "file_id": "f1", "section": "research-baseline" }',
        output: '提取 4 项必填决策维度：目标假设、核心用户画像、替代方案对比、量化验收指标。',
        status: 'done',
      },
    ],
    summary: '已核对内部调研模板，确认需围绕目标、用户、竞品与结论四个环节输出可追溯来源。',
  },
  {
    id: 'sa-2',
    workerIndex: 2,
    title: '行业竞品框架整理 Subagent',
    status: 'done',
    duration: '1.9s',
    thinking: '比对行业观察文档中的竞品评估维度，归纳适合本轮调研的访谈提纲与对比项。',
    tools: [
      {
        id: 'sa2-t1',
        name: 'search_knowledge',
        summary: '调研与灵感 / 行业观察.md',
        args: '{ "query": "竞品对比 访谈提纲", "file_id": "f4" }',
        output: '抽取 3 组竞品核心对比维度与 6 个高价值访谈问题。',
        status: 'done',
      },
    ],
    summary: '完成竞品对比矩阵建议与访谈范围收敛方案，已合并回主助手上下文。',
  },
];

/** VERA-Harness inspired collapsible Thinking / Tool trace + standalone clickable Subagent worker rows. */
export function AssistantTracePreview({
  thinking = defaultThinking,
  tools = defaultTools,
  subagents = defaultSubagents,
}: {
  thinking?: string;
  tools?: PreviewToolCall[];
  subagents?: PreviewSubagentRun[];
}) {
  const t = useUiText();
  const [groupOpen, setGroupOpen] = useState(false);
  const [thinkingOpen, setThinkingOpen] = useState(false);
  const [openTools, setOpenTools] = useState<Record<string, boolean>>({});
  const [inspectSubagent, setInspectSubagent] = useState<PreviewSubagentRun | null>(null);

  return (
    <div className={traceStyles.veraTraceWrap}>
      <button
        type="button"
        className={traceStyles.veraMetaToggle}
        aria-expanded={groupOpen}
        onClick={() => setGroupOpen((prev) => !prev)}
      >
        <span className={traceStyles.veraMetaSummary}>
          {t('已思考 · 工具')}
          {tools.length}
          {subagents.length > 0 ? t(' · 子代理 ×{value0}', { value0: subagents.length }) : ''}
        </span>
        {!groupOpen && (
          <span className={traceStyles.veraDotStrip} aria-hidden>
            {tools.map((tool) => (
              <span key={tool.id} className={traceStyles.veraDot} data-state={tool.status} />
            ))}
          </span>
        )}
        <ChevronRight
          size={13}
          className={traceStyles.veraChevron}
          data-open={groupOpen}
          aria-hidden
        />
      </button>

      {groupOpen && (
        <div className={traceStyles.veraMetaBody}>
          <div className={traceStyles.veraDetailRow}>
            <button
              type="button"
              className={traceStyles.veraDetailTrigger}
              aria-expanded={thinkingOpen}
              onClick={() => setThinkingOpen((prev) => !prev)}
            >
              <span className={traceStyles.veraDetailLabel}>{t('思考过程')}</span>
              <ChevronRight
                size={12}
                className={traceStyles.veraChevron}
                data-open={thinkingOpen}
                aria-hidden
              />
            </button>
            {thinkingOpen && <div className={traceStyles.veraThinkingText}>{thinking}</div>}
          </div>

          {tools.map((tool) => {
            const opened = Boolean(openTools[tool.id]);
            return (
              <div key={tool.id} className={traceStyles.veraDetailRow}>
                <button
                  type="button"
                  className={traceStyles.veraDetailTrigger}
                  aria-expanded={opened}
                  onClick={() => setOpenTools((prev) => ({ ...prev, [tool.id]: !prev[tool.id] }))}
                >
                  <span className={traceStyles.veraToolName}>{tool.name}</span>
                  <span className={traceStyles.veraToolSummary}>{tool.summary}</span>
                  <ChevronRight
                    size={12}
                    className={traceStyles.veraChevron}
                    data-open={opened}
                    aria-hidden
                  />
                </button>
                {opened && (
                  <div className={traceStyles.veraToolDetail}>
                    <pre className={traceStyles.veraCode}>{tool.args}</pre>
                    <div className={traceStyles.veraToolOutput}>{tool.output}</div>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {subagents.length > 0 && (
        <div className={traceStyles.veraSubagentList}>
          {subagents.map((run) => (
            <button
              key={run.id}
              type="button"
              className={traceStyles.veraSubagentRow}
              onClick={() => setInspectSubagent(run)}
            >
              <span className={traceStyles.veraSubagentName}>
                Worker {run.workerIndex} · {run.title}
              </span>
              <span className={traceStyles.veraSubagentPill} data-state={run.status}>
                <i />
                <span>
                  {run.status === 'done'
                    ? t('已完成 · {value0}', { value0: run.duration })
                    : t('执行中')}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}

      <ResizableDrawer
        paneId="subagent-trace"
        defaultWidth={520}
        opened={Boolean(inspectSubagent)}
        onClose={() => setInspectSubagent(null)}
        title={
          inspectSubagent
            ? `Worker ${inspectSubagent.workerIndex} · ${inspectSubagent.title}`
            : t('Subagent 执行过程')
        }
      >
        {inspectSubagent && (
          <Stack gap="md">
            <Group gap="xs">
              <Badge size="xs" variant="light" color="green">
                {t('已完成 ·')}
                {inspectSubagent.duration}
              </Badge>
              <Badge size="xs" variant="outline" color="gray">
                {t('工具调用')}
                {inspectSubagent.tools.length}
                {t('次')}
              </Badge>
            </Group>
            <Paper withBorder p="md" radius="md">
              <Text size="xs" fw={600} mb={6}>
                {t('子代理思考过程')}
              </Text>
              <Text size="xs" c="dimmed" lh={1.7} style={{ whiteSpace: 'pre-wrap' }}>
                {inspectSubagent.thinking}
              </Text>
            </Paper>
            <Paper withBorder p="md" radius="md">
              <Text size="xs" fw={600} mb={8}>
                {t('子代理工具调用')}
              </Text>
              <Stack gap="sm">
                {inspectSubagent.tools.map((tool) => (
                  <div key={tool.id}>
                    <Text size="xs" fw={600} style={{ fontFamily: 'monospace' }}>
                      {tool.name} — {tool.summary}
                    </Text>
                    <pre className={traceStyles.veraCode} style={{ marginTop: 6 }}>
                      {tool.args}
                    </pre>
                    <Text size="xs" c="dimmed" mt={6}>
                      {tool.output}
                    </Text>
                  </div>
                ))}
              </Stack>
            </Paper>
            <Paper withBorder p="md" radius="md">
              <Text size="xs" fw={600} mb={6}>
                {t('返回主助手的结论摘要')}
              </Text>
              <Text size="xs" lh={1.7}>
                {inspectSubagent.summary}
              </Text>
            </Paper>
          </Stack>
        )}
      </ResizableDrawer>
    </div>
  );
}
