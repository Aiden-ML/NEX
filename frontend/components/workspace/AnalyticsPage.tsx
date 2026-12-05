'use client';

import { useState } from 'react';
import { Activity, Briefcase, Cpu, Search, Sparkles, Users, Wrench } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppChart } from '@/components/ui/AppChart';
import { DataTable } from '@/components/ui/AppDataTable';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, SimpleGrid, Stack, Text } from '@/components/ui/AppLayout';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { Avatar, Paper } from '@/components/ui/AppSurface';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useUiText, useUiLanguage } from '@/lib/ui-text';
import { useBackend } from '../platform/BackendProvider';
import { PageHeading, SampleBadge } from '../platform/Common';
import { ResizableDrawer } from '../platform/ResizableDrawer';
import { ConnectedAnalytics } from '../settings/ConnectedAnalytics';

type ModelStat = {
  id: string;
  model: string;
  source: '企业本地下发' | '授权云端';
  calls: number;
  tokensM: number;
  sharePct: number;
  p95Ms: number;
  evalScore: number;
  positiveRate: number;
  costEstimate: string;
};

type ScenarioStat = {
  id: string;
  scenario: string;
  calls: number;
  sharePct: number;
  avgTurns: number;
  topModel: string;
  satisfaction: number;
};

type ToolMcpStat = {
  id: string;
  name: string;
  protocol: '内置引擎' | 'MCP' | 'HTTP 工具' | 'Skill';
  calls: number;
  successRate: number;
  p95Ms: number;
  topDepartment: string;
};

type MemberUsage = {
  id: string;
  name: string;
  department: string;
  role: string;
  calls: number;
  tokensK: number;
  quotaK: number;
  topModel: string;
  topScenario: string;
  topTool: string;
  longTaskCount: number;
  positiveRate: number;
  modelBreakdown: { model: string; calls: number; tokensK: number }[];
  toolBreakdown: { tool: string; calls: number }[];
};

const dailyTrend = Array.from({ length: 14 }, (_, index) => ({
  date: `11/${index + 16}`,
  calls: 420 + ((index * 83) % 290),
  tokens: 1850 + ((index * 310) % 940),
}));

const modelStats: ModelStat[] = [
  {
    id: 'm-qwen3',
    model: 'Qwen3-32B（内网）',
    source: '企业本地下发',
    calls: 4820,
    tokensM: 18.4,
    sharePct: 54,
    p95Ms: 1280,
    evalScore: 0.91,
    positiveRate: 94.2,
    costEstimate: '私有算力',
  },
  {
    id: 'm-r1',
    model: 'DeepSeek-R1-Distill-32B',
    source: '企业本地下发',
    calls: 2140,
    tokensM: 11.2,
    sharePct: 24,
    p95Ms: 2410,
    evalScore: 0.94,
    positiveRate: 96.1,
    costEstimate: '私有算力',
  },
  {
    id: 'm-ds-v3',
    model: 'DeepSeek-V3（云端网关）',
    source: '授权云端',
    calls: 1320,
    tokensM: 6.7,
    sharePct: 15,
    p95Ms: 1640,
    evalScore: 0.92,
    positiveRate: 93.8,
    costEstimate: '¥412 / 月',
  },
  {
    id: 'm-bge',
    model: 'BGE-M3 + Reranker',
    source: '企业本地下发',
    calls: 610,
    tokensM: 2.1,
    sharePct: 7,
    p95Ms: 190,
    evalScore: 0.95,
    positiveRate: 97.0,
    costEstimate: '私有算力',
  },
];

const scenarioStats: ScenarioStat[] = [
  {
    id: 'sc-rag',
    scenario: '企业知识库检索问答',
    calls: 3420,
    sharePct: 38,
    avgTurns: 3.4,
    topModel: 'Qwen3-32B',
    satisfaction: 95.1,
  },
  {
    id: 'sc-report',
    scenario: '调研报告与文档撰写',
    calls: 1980,
    sharePct: 22,
    avgTurns: 5.2,
    topModel: 'DeepSeek-R1-Distill-32B',
    satisfaction: 93.6,
  },
  {
    id: 'sc-sql',
    scenario: '经营指标与 SQL 分析',
    calls: 1460,
    sharePct: 16,
    avgTurns: 4.1,
    topModel: 'Qwen3-32B',
    satisfaction: 92.4,
  },
  {
    id: 'sc-long',
    scenario: '长程任务编排 (/long-task)',
    calls: 940,
    sharePct: 11,
    avgTurns: 8.6,
    topModel: 'DeepSeek-R1-Distill-32B',
    satisfaction: 94.8,
  },
  {
    id: 'sc-code',
    scenario: '研发代码辅助与评审',
    calls: 720,
    sharePct: 8,
    avgTurns: 4.8,
    topModel: 'DeepSeek-V3',
    satisfaction: 96.2,
  },
  {
    id: 'sc-audit',
    scenario: '制度合规与合同核查',
    calls: 370,
    sharePct: 5,
    avgTurns: 2.9,
    topModel: 'Qwen3-32B',
    satisfaction: 91.5,
  },
];

const toolMcpStats: ToolMcpStat[] = [
  {
    id: 't-rag',
    name: '企业知识库检索引擎',
    protocol: '内置引擎',
    calls: 6180,
    successRate: 99.4,
    p95Ms: 245,
    topDepartment: '产品研发',
  },
  {
    id: 't-cube',
    name: 'Cube 语义指标查询 MCP',
    protocol: 'MCP',
    calls: 2410,
    successRate: 98.7,
    p95Ms: 410,
    topDepartment: '数据平台',
  },
  {
    id: 't-longtask',
    name: '长程任务调度引擎 (/long-task)',
    protocol: '内置引擎',
    calls: 940,
    successRate: 96.2,
    p95Ms: 1850,
    topDepartment: '产品研发',
  },
  {
    id: 't-web',
    name: 'Tavily 外部联网检索',
    protocol: 'HTTP 工具',
    calls: 1520,
    successRate: 97.9,
    p95Ms: 890,
    topDepartment: '产品设计',
  },
  {
    id: 't-python',
    name: 'Python 数据分析沙箱',
    protocol: 'MCP',
    calls: 1180,
    successRate: 95.8,
    p95Ms: 1320,
    topDepartment: '数据平台',
  },
  {
    id: 't-report',
    name: '报告写作 Skill',
    protocol: 'Skill',
    calls: 890,
    successRate: 99.1,
    p95Ms: 320,
    topDepartment: '产品设计',
  },
];

const memberUsageList: MemberUsage[] = [
  {
    id: 'u-chen',
    name: '陈序',
    department: '产品研发',
    role: '工程师',
    calls: 1420,
    tokensK: 3480,
    quotaK: 5000,
    topModel: 'DeepSeek-R1-Distill-32B',
    topScenario: '研发代码辅助与评审',
    topTool: '企业知识库检索引擎',
    longTaskCount: 34,
    positiveRate: 96.4,
    modelBreakdown: [
      { model: 'DeepSeek-R1-Distill-32B', calls: 680, tokensK: 1740 },
      { model: 'Qwen3-32B（内网）', calls: 520, tokensK: 1210 },
      { model: 'DeepSeek-V3', calls: 220, tokensK: 530 },
    ],
    toolBreakdown: [
      { tool: '企业知识库检索引擎', calls: 840 },
      { tool: '长程任务调度引擎', calls: 112 },
      { tool: 'Python 数据分析沙箱', calls: 96 },
    ],
  },
  {
    id: 'u-zhou',
    name: '周然',
    department: '数据平台',
    role: '数据维护师',
    calls: 1180,
    tokensK: 2610,
    quotaK: 3000,
    topModel: 'Qwen3-32B（内网）',
    topScenario: '经营指标与 SQL 分析',
    topTool: 'Cube 语义指标查询 MCP',
    longTaskCount: 28,
    positiveRate: 95.1,
    modelBreakdown: [
      { model: 'Qwen3-32B（内网）', calls: 890, tokensK: 1960 },
      { model: 'DeepSeek-R1-Distill-32B', calls: 290, tokensK: 650 },
    ],
    toolBreakdown: [
      { tool: 'Cube 语义指标查询 MCP', calls: 760 },
      { tool: 'Python 数据分析沙箱', calls: 245 },
      { tool: '企业知识库检索引擎', calls: 190 },
    ],
  },
  {
    id: 'u-lin',
    name: '林禾',
    department: '产品设计',
    role: '基层员工',
    calls: 760,
    tokensK: 840,
    quotaK: 1000,
    topModel: 'Qwen3-32B（内网）',
    topScenario: '调研报告与文档撰写',
    topTool: '报告写作 Skill',
    longTaskCount: 15,
    positiveRate: 93.8,
    modelBreakdown: [
      { model: 'Qwen3-32B（内网）', calls: 690, tokensK: 760 },
      { model: 'BGE-M3 + Reranker', calls: 70, tokensK: 80 },
    ],
    toolBreakdown: [
      { tool: '报告写作 Skill', calls: 310 },
      { tool: '企业知识库检索引擎', calls: 295 },
      { tool: 'Tavily 外部联网检索', calls: 140 },
    ],
  },
  {
    id: 'u-sun',
    name: '孙明远',
    department: '运营与法务',
    role: '基层员工',
    calls: 510,
    tokensK: 620,
    quotaK: 1000,
    topModel: 'Qwen3-32B（内网）',
    topScenario: '制度合规与合同核查',
    topTool: '企业知识库检索引擎',
    longTaskCount: 9,
    positiveRate: 92.5,
    modelBreakdown: [{ model: 'Qwen3-32B（内网）', calls: 510, tokensK: 620 }],
    toolBreakdown: [
      { tool: '企业知识库检索引擎', calls: 420 },
      { tool: '报告写作 Skill', calls: 74 },
    ],
  },
];

/** Enterprise Model, Scenario, Tool/MCP & Member Governance Analytics Dashboard. */
export function AnalyticsPage() {
  const { api } = useBackend();
  return api ? <ConnectedAnalytics /> : <PreviewAnalytics />;
}

function PreviewAnalytics() {
  const t = useUiText();
  const locale = useUiLanguage() === 'en' ? 'en-US' : 'zh-CN';
  const [range, setRange] = useState('30d');
  const [department, setDepartment] = useState('all');
  const [section, setSection] = useState('models');
  const [memberQuery, setMemberQuery] = useState('');
  const [inspectMember, setInspectMember] = useState<MemberUsage | null>(null);

  const rangeFactor = range === '7d' ? 0.28 : range === '90d' ? 2.75 : 1;
  const scale = (n: number) => Math.round(n * rangeFactor);

  const filteredMembers = memberUsageList.filter((item) => {
    const deptOk = department === 'all' || item.department === department;
    const queryOk =
      !memberQuery.trim() ||
      `${item.name} ${item.department} ${item.role} ${item.topModel} ${item.topScenario}`
        .toLocaleLowerCase()
        .includes(memberQuery.trim().toLocaleLowerCase());
    return deptOk && queryOk;
  });

  return (
    <Stack gap="lg">
      <PageHeading
        title={t('企业模型与能力分析')}
        description={t(
          '按企业下发模型、业务场景、工具 / MCP 调用与成员维度进行全局用量与效果分析。'
        )}
        action={
          <Group gap="xs" wrap="nowrap">
            <Select
              aria-label={t('部门筛选')}
              w={130}
              value={department}
              allowDeselect={false}
              data={[
                { value: 'all', label: t('全部部门') },
                { value: '产品研发', label: t('产品研发') },
                { value: '数据平台', label: t('数据平台') },
                { value: '产品设计', label: t('产品设计') },
                { value: '运营与法务', label: t('运营与法务') },
              ]}
              onChange={(value) => value && setDepartment(value)}
            />
            <Select
              aria-label={t('统计周期')}
              w={112}
              value={range}
              allowDeselect={false}
              data={[
                { value: '7d', label: t('近 7 天') },
                { value: '30d', label: t('近 30 天') },
                { value: '90d', label: t('本季度') },
              ]}
              onChange={(value) => value && setRange(value)}
            />
            <SampleBadge />
          </Group>
        }
      />

      <SimpleGrid cols={{ base: 2, md: 3, lg: 5 }} spacing="md">
        {[
          {
            label: t('企业模型调用总量'),
            value: scale(8890).toLocaleString(locale),
            sub: t('较上周期 +18.4%'),
          },
          {
            label: t('企业总 Token 消耗'),
            value: `${(38.4 * rangeFactor).toFixed(1)} M`,
            sub: t('本地内网占比 85%'),
          },
          {
            label: t('工具与 MCP 调用'),
            value: scale(13120).toLocaleString(locale),
            sub: t('平均成功率 98.3%'),
          },
          { label: t('综合效果满意度'), value: '94.6%', sub: t('RAG 评测均分 0.92') },
          {
            label: t('活跃成员覆盖'),
            value: '24 / 28',
            sub: t('长程任务累计 {v0} 次', { v0: scale(86) }),
          },
        ].map((kpi) => (
          <Paper key={kpi.label} withBorder p="md" radius="md">
            <Text size="xs" c="dimmed">
              {kpi.label}
            </Text>
            <Text fz={24} fw={650} mt={8} style={{ fontVariantNumeric: 'tabular-nums' }}>
              {kpi.value}
            </Text>
            <Text size="xs" c="dimmed" mt={4}>
              {kpi.sub}
            </Text>
          </Paper>
        ))}
      </SimpleGrid>

      <Tabs value={section} onValueChange={setSection}>
        <TabsList variant="line">
          <TabsTrigger value="models">
            <Cpu size={14} />
            {t('模型用量与效果')}
          </TabsTrigger>
          <TabsTrigger value="scenarios">
            <Briefcase size={14} />
            {t('业务场景与任务')}
          </TabsTrigger>
          <TabsTrigger value="tools">
            <Wrench size={14} />
            {t('工具 / MCP 调用')}
          </TabsTrigger>
          <TabsTrigger value="members">
            <Users size={14} />
            {t('成员调用明细')}
          </TabsTrigger>
        </TabsList>
      </Tabs>

      {section === 'models' && (
        <Stack gap="lg">
          <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md">
            <Paper withBorder p="lg" radius="md">
              <Group justify="space-between" mb="md">
                <Text size="sm" fw={600}>
                  {t('企业模型日调用趋势')}
                </Text>
                <Text size="xs" c="dimmed">
                  {t('全组织模型推理请求量')}
                </Text>
              </Group>
              <AppChart data={dailyTrend} dataKey="date" metric="calls" label={t('调用次数')} />
            </Paper>
            <Paper withBorder p="lg" radius="md">
              <Group justify="space-between" mb="md">
                <Text size="sm" fw={600}>
                  {t('各下发模型调用分布')}
                </Text>
                <Text size="xs" c="dimmed">
                  {t('按企业下发与授权云端模型汇总')}
                </Text>
              </Group>
              <AppChart
                data={modelStats.map((m) => ({
                  name: m.model.split('（')[0],
                  count: scale(m.calls),
                }))}
                dataKey="name"
                metric="count"
                label={t('调用次数')}
                variant="bar"
              />
            </Paper>
          </SimpleGrid>

          <Paper withBorder p="md" radius="md">
            <Group justify="space-between" mb="sm">
              <Text size="sm" fw={600}>
                {t('模型效果、延迟与成本对比')}
              </Text>
              <Text size="xs" c="dimmed">
                {t('结合评测中台 Groundedness 均分与成员点踩/点赞反馈')}
              </Text>
            </Group>
            <DataTable
              records={modelStats}
              columns={[
                {
                  accessor: 'model',
                  title: t('下发模型'),
                  render: (row) => (
                    <Group gap={8} wrap="nowrap">
                      <Text size="sm" fw={550}>
                        {row.model}
                      </Text>
                      <Badge
                        size="xs"
                        variant="light"
                        color={row.source === '企业本地下发' ? 'blue' : 'gray'}
                      >
                        {t(row.source)}
                      </Badge>
                    </Group>
                  ),
                },
                {
                  accessor: 'calls',
                  title: t('调用次数'),
                  render: (row) => scale(row.calls).toLocaleString(locale),
                },
                {
                  accessor: 'tokensM',
                  title: t('Token 消耗'),
                  render: (row) => `${(row.tokensM * rangeFactor).toFixed(1)} M (${row.sharePct}%)`,
                },
                {
                  accessor: 'p95Ms',
                  title: t('P95 延迟'),
                  render: (row) => `${row.p95Ms} ms`,
                },
                {
                  accessor: 'evalScore',
                  title: t('评测均分'),
                  render: (row) => (
                    <Badge
                      size="xs"
                      variant="light"
                      color={row.evalScore >= 0.92 ? 'green' : 'blue'}
                    >
                      {row.evalScore.toFixed(2)}
                    </Badge>
                  ),
                },
                {
                  accessor: 'positiveRate',
                  title: t('成员好评率'),
                  render: (row) => `${row.positiveRate}%`,
                },
                { accessor: 'costEstimate', title: t('算力 / 费用') },
              ]}
            />
          </Paper>
        </Stack>
      )}

      {section === 'scenarios' && (
        <Stack gap="lg">
          <Paper withBorder p="lg" radius="md">
            <Group justify="space-between" mb="md">
              <Text size="sm" fw={600}>
                {t('高频业务场景调用量排名')}
              </Text>
              <Text size="xs" c="dimmed">
                {t('自动按对话意图、Skill 与命令路由归类')}
              </Text>
            </Group>
            <AppChart
              data={scenarioStats.map((s) => ({ name: s.scenario, count: scale(s.calls) }))}
              dataKey="name"
              metric="count"
              label={t('任务调用量')}
              variant="bar"
            />
          </Paper>

          <Paper withBorder p="md" radius="md">
            <DataTable
              records={scenarioStats}
              columns={[
                { accessor: 'scenario', title: t('业务场景 / 任务类型') },
                {
                  accessor: 'calls',
                  title: t('调用次数'),
                  render: (row) => scale(row.calls).toLocaleString(locale),
                },
                {
                  accessor: 'sharePct',
                  title: t('占比'),
                  render: (row) => (
                    <Group gap={8} wrap="nowrap">
                      <Box
                        w={72}
                        h={6}
                        style={{
                          borderRadius: 999,
                          background: 'var(--nex-subtle)',
                          overflow: 'hidden',
                        }}
                      >
                        <div
                          style={{
                            width: `${row.sharePct}%`,
                            height: '100%',
                            background: 'var(--nex-accent)',
                          }}
                        />
                      </Box>
                      <Text size="xs">{row.sharePct}%</Text>
                    </Group>
                  ),
                },
                {
                  accessor: 'avgTurns',
                  title: t('平均轮次'),
                  render: (row) => t('{v0} 轮', { v0: row.avgTurns }),
                },
                { accessor: 'topModel', title: t('主力模型') },
                {
                  accessor: 'satisfaction',
                  title: t('任务满意度'),
                  render: (row) => (
                    <Badge size="xs" variant="light" color="green">
                      {row.satisfaction}%
                    </Badge>
                  ),
                },
              ]}
            />
          </Paper>
        </Stack>
      )}

      {section === 'tools' && (
        <Stack gap="lg">
          <Paper withBorder p="lg" radius="md">
            <Group justify="space-between" mb="md">
              <Text size="sm" fw={600}>
                {t('工具、技能与 MCP 调用热度')}
              </Text>
              <Text size="xs" c="dimmed">
                {t('统计所有 Agent 工具调用与长程编排执行次数')}
              </Text>
            </Group>
            <AppChart
              data={toolMcpStats.map((t) => ({ name: t.name, count: scale(t.calls) }))}
              dataKey="name"
              metric="count"
              label={t('调用次数')}
              variant="bar"
            />
          </Paper>

          <Paper withBorder p="md" radius="md">
            <DataTable
              records={toolMcpStats}
              columns={[
                { accessor: 'name', title: t('工具 / MCP / Skill 名称') },
                {
                  accessor: 'protocol',
                  title: t('协议类型'),
                  render: (row) => (
                    <Badge size="xs" variant="outline" color="gray">
                      {t(row.protocol)}
                    </Badge>
                  ),
                },
                {
                  accessor: 'calls',
                  title: t('调用次数'),
                  render: (row) => scale(row.calls).toLocaleString(locale),
                },
                {
                  accessor: 'successRate',
                  title: t('调用成功率'),
                  render: (row) => (
                    <Badge
                      size="xs"
                      variant="light"
                      color={row.successRate >= 98 ? 'green' : 'blue'}
                    >
                      {row.successRate}%
                    </Badge>
                  ),
                },
                { accessor: 'p95Ms', title: t('P95 耗时'), render: (row) => `${row.p95Ms} ms` },
                { accessor: 'topDepartment', title: t('最高频部门') },
              ]}
            />
          </Paper>
        </Stack>
      )}

      {section === 'members' && (
        <Stack gap="md">
          <Group justify="space-between" wrap="wrap" gap="sm">
            <TextInput
              aria-label={t('搜索成员调用分析')}
              placeholder={t('按成员姓名、部门、常用模型或业务场景筛选…')}
              leftSection={<Search size={14} />}
              w={320}
              value={memberQuery}
              onChange={(event) => setMemberQuery(event.currentTarget.value)}
            />
            <Text size="xs" c="dimmed">
              {t('点击任意成员行右侧「详情」可展开单人模型与工具调用剖析')}
            </Text>
          </Group>

          <Paper withBorder p="md" radius="md">
            <DataTable
              records={filteredMembers}
              columns={[
                {
                  accessor: 'name',
                  title: t('成员'),
                  render: (row) => (
                    <Group gap={9} wrap="nowrap">
                      <Avatar size={28} radius="xl" color="gray">
                        {row.name.slice(0, 1)}
                      </Avatar>
                      <div>
                        <Text size="sm" fw={550}>
                          {row.name}
                        </Text>
                        <Text size="xs" c="dimmed">
                          {row.department} · {row.role}
                        </Text>
                      </div>
                    </Group>
                  ),
                },
                {
                  accessor: 'calls',
                  title: t('调用次数'),
                  render: (row) => scale(row.calls).toLocaleString(locale),
                },
                {
                  accessor: 'tokensK',
                  title: t('Token / 配额占比'),
                  render: (row) => {
                    const pct = Math.min(100, Math.round((row.tokensK / row.quotaK) * 100));
                    return (
                      <Stack gap={3}>
                        <Text size="xs">
                          {(row.tokensK / 1000).toFixed(2)}M / {(row.quotaK / 1000).toFixed(1)}M (
                          {pct}%)
                        </Text>
                        <Box
                          w={104}
                          h={5}
                          style={{
                            borderRadius: 999,
                            background: 'var(--nex-subtle)',
                            overflow: 'hidden',
                          }}
                        >
                          <div
                            style={{
                              width: `${pct}%`,
                              height: '100%',
                              background: pct >= 85 ? '#f59e0b' : 'var(--nex-accent)',
                            }}
                          />
                        </Box>
                      </Stack>
                    );
                  },
                },
                { accessor: 'topModel', title: t('最常用模型') },
                { accessor: 'topScenario', title: t('高频业务场景') },
                { accessor: 'topTool', title: t('高频工具 / MCP') },
                {
                  accessor: 'actions',
                  title: '',
                  width: 84,
                  render: (row) => (
                    <Button
                      size="compact-xs"
                      variant="subtle"
                      onClick={() => setInspectMember(row)}
                    >
                      {t('单人剖析')}
                    </Button>
                  ),
                },
              ]}
            />
          </Paper>
        </Stack>
      )}

      <ResizableDrawer
        paneId="member-analytics"
        defaultWidth={480}
        opened={Boolean(inspectMember)}
        onClose={() => setInspectMember(null)}
        title={t('成员调用剖析 · {v0}', { v0: inspectMember?.name ?? '' })}
      >
        {inspectMember && (
          <Stack gap="lg">
            <Group gap="sm">
              <Avatar size={40} radius="xl" color="gray">
                {inspectMember.name.slice(0, 1)}
              </Avatar>
              <div>
                <Text size="sm" fw={600}>
                  {inspectMember.name}
                </Text>
                <Text size="xs" c="dimmed">
                  {inspectMember.department} · {inspectMember.role}
                </Text>
              </div>
              <Badge size="xs" variant="light" color="green" ml="auto">
                {t('好评率')}
                {inspectMember.positiveRate}%
              </Badge>
            </Group>

            <SimpleGrid cols={3} spacing="sm">
              <Paper withBorder p="sm" radius="md">
                <Text size="xs" c="dimmed">
                  {t('总调用')}
                </Text>
                <Text size="lg" fw={650} mt={4}>
                  {scale(inspectMember.calls)}
                </Text>
              </Paper>
              <Paper withBorder p="sm" radius="md">
                <Text size="xs" c="dimmed">
                  {t('Token 消耗')}
                </Text>
                <Text size="lg" fw={650} mt={4}>
                  {(inspectMember.tokensK / 1000).toFixed(2)} M
                </Text>
              </Paper>
              <Paper withBorder p="sm" radius="md">
                <Text size="xs" c="dimmed">
                  {t('长程任务')}
                </Text>
                <Text size="lg" fw={650} mt={4}>
                  {inspectMember.longTaskCount}
                  {t('次')}
                </Text>
              </Paper>
            </SimpleGrid>

            <Paper withBorder p="md" radius="md">
              <Group gap={6} mb="sm">
                <Sparkles size={14} style={{ color: 'var(--nex-accent)' }} />
                <Text size="sm" fw={600}>
                  {t('模型使用分布')}
                </Text>
              </Group>
              <Stack gap="xs">
                {inspectMember.modelBreakdown.map((item) => (
                  <Group key={item.model} justify="space-between">
                    <Text size="xs" fw={500}>
                      {item.model}
                    </Text>
                    <Text size="xs" c="dimmed">
                      {item.calls}
                      {t('次 ·')}
                      {(item.tokensK / 1000).toFixed(2)} M tokens
                    </Text>
                  </Group>
                ))}
              </Stack>
            </Paper>

            <Paper withBorder p="md" radius="md">
              <Group gap={6} mb="sm">
                <Activity size={14} style={{ color: 'var(--nex-accent)' }} />
                <Text size="sm" fw={600}>
                  {t('工具 / MCP 调用明细')}
                </Text>
              </Group>
              <Stack gap="xs">
                {inspectMember.toolBreakdown.map((item) => (
                  <Group key={item.tool} justify="space-between">
                    <Text size="xs" fw={500}>
                      {item.tool}
                    </Text>
                    <Badge size="xs" variant="light" color="gray">
                      {item.calls}
                      {t('次')}
                    </Badge>
                  </Group>
                ))}
              </Stack>
            </Paper>
          </Stack>
        )}
      </ResizableDrawer>
    </Stack>
  );
}
