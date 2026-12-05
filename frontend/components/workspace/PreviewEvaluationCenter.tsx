'use client';

import { BarChart3, Play, Plus } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { notifications } from '@/lib/notifications';
import { AdminRequired } from '../platform/Common';
import { SidebarSlot } from '../platform/SidebarSlot';
import { EvaluationCenterComparePreview } from './EvaluationCenterComparePreview';
import { EvaluationCenterDatasetsPreview } from './EvaluationCenterDatasetsPreview';
import { EvaluationCenterEvaluatorsPreview } from './EvaluationCenterEvaluatorsPreview';
import { EvaluationCenterLeaderboardPreview } from './EvaluationCenterLeaderboardPreview';
import { EvaluationCenterOverviewPreview } from './EvaluationCenterOverviewPreview';
import { type EvaluatorRule } from './evaluationCenterPreviewData';
import { EvaluationCenterPromptsPreview } from './EvaluationCenterPromptsPreview';
import { EvaluationCenterTracesPreview } from './EvaluationCenterTracesPreview';
import { EvaluationCenterTriagePreview } from './EvaluationCenterTriagePreview';
import { DatasetCaseDrawer, EvaluationTaskManager } from './EvaluationTaskManager';
import { useEvaluationCenterPreview } from './useEvaluationCenterPreview';
import styles from './centres.module.css';

/** Keep preview navigation and dialogs separate from server-backed console routes. */
export function PreviewEvaluationCenter() {
  const {
    activeModule,
    activePrompt,
    baselineId,
    baselineRun,
    candidateId,
    candidateRun,
    compareRows,
    createDataset,
    createDsOpen,
    createEvalOpen,
    createPromptOpen,
    datasets,
    detailTab,
    evaluators,
    failingRecords,
    histMetric,
    isAdmin,
    manageDataset,
    moduleMeta,
    navGroups,
    newDs,
    newEval,
    newPrompt,
    onlyRegressed,
    openTraceRecord,
    prompts,
    reviewComment,
    reviewLabel,
    reviews,
    runDatasetId,
    runModalOpen,
    runTargetVersion,
    runningEval,
    selectedRecord,
    selectedSpan,
    session,
    setActiveModule,
    setBaselineId,
    setCandidateId,
    setCreateDsOpen,
    setCreateEvalOpen,
    setCreatePromptOpen,
    setDatasets,
    setDetailTab,
    setEvaluators,
    setHistMetric,
    setManageDataset,
    setNewDs,
    setNewEval,
    setNewPrompt,
    setOnlyRegressed,
    setPrompts,
    setReviewComment,
    setReviewLabel,
    setRunDatasetId,
    setRunModalOpen,
    setRunTargetVersion,
    setSelectedPromptId,
    setSelectedRecordId,
    setSelectedSpanId,
    setTraceQuery,
    setTraceStatusFilter,
    setTraceViewMode,
    submitReview,
    t,
    topTabs,
    traceQuery,
    traceStatusFilter,
    traceViewMode,
    triggerEvaluation,
    visibleTraces,
  } = useEvaluationCenterPreview();
  if (!isAdmin) {
    return <AdminRequired />;
  }
  return (
    <div className={styles.consoleShell}>
      <SidebarSlot title={t('评测中台')}>
        <div className={styles.consoleBrand}>
          <div className={styles.consoleBrandTitle}>
            <BarChart3 size={15} />
            <span>{t('评测控制台')}</span>
          </div>
        </div>

        {navGroups.map((group) => (
          <div key={group.title} className={styles.consoleGroup}>
            <div className={styles.consoleGroupTitle}>{group.title}</div>
            {group.items.map(({ id, label, icon: Icon, count }) => (
              <button
                key={id}
                type="button"
                className={styles.consoleNavBtn}
                data-active={activeModule === id}
                onClick={() => setActiveModule(id)}
              >
                <Icon size={15} strokeWidth={1.7} />
                <span className={styles.consoleNavLabel}>{label}</span>
                {count && <span className={styles.consoleNavCount}>{count}</span>}
              </button>
            ))}
          </div>
        ))}
      </SidebarSlot>

      {/* Main Console Workspace */}
      <div className={styles.consoleMain}>
        <header className={styles.consoleTopbar}>
          <div className={styles.consoleTopbarRow}>
            <Group gap="xs">
              <h1 className={styles.consoleHeading}>{moduleMeta[activeModule].title}</h1>
              <Badge size="xs" color="gray" variant="light">
                {t('模拟数据')}
              </Badge>
            </Group>
            <Group gap="xs">
              <Button
                size="xs"
                variant="default"
                leftSection={<Plus size={14} />}
                onClick={() => (session ? setActiveModule('datasets') : setCreateDsOpen(true))}
              >
                {t('新建数据集')}
              </Button>
              <Button
                size="xs"
                leftSection={<Play size={13} />}
                onClick={() => (session ? setActiveModule('datasets') : setRunModalOpen(true))}
              >
                {t('发起评测运行')}
              </Button>
            </Group>
          </div>
          <nav className={styles.consoleTopTabs} aria-label={t('评测中台功能域')}>
            {topTabs.map((item) => (
              <button
                key={item.id}
                type="button"
                className={styles.consoleTopTab}
                data-active={activeModule === item.id}
                onClick={() => setActiveModule(item.id)}
              >
                {item.label}
              </button>
            ))}
          </nav>
        </header>

        <div className={styles.consoleBody}>
          {activeModule === 'tasks' && (
            <EvaluationTaskManager
              datasets={datasets}
              onInspectReport={() => setActiveModule('leaderboard')}
            />
          )}
          {activeModule === 'overview' && (
            <EvaluationCenterOverviewPreview
              datasets={datasets}
              failingRecords={failingRecords}
              t={t}
            />
          )}

          {activeModule === 'leaderboard' && (
            <EvaluationCenterLeaderboardPreview
              histMetric={histMetric}
              setHistMetric={setHistMetric}
              t={t}
            />
          )}

          {activeModule === 'traces' && (
            <EvaluationCenterTracesPreview
              detailTab={detailTab}
              reviewComment={reviewComment}
              reviewLabel={reviewLabel}
              reviews={reviews}
              selectedRecord={selectedRecord}
              selectedSpan={selectedSpan}
              setDetailTab={setDetailTab}
              setReviewComment={setReviewComment}
              setReviewLabel={setReviewLabel}
              setSelectedRecordId={setSelectedRecordId}
              setSelectedSpanId={setSelectedSpanId}
              setTraceQuery={setTraceQuery}
              setTraceStatusFilter={setTraceStatusFilter}
              setTraceViewMode={setTraceViewMode}
              submitReview={submitReview}
              t={t}
              traceQuery={traceQuery}
              traceStatusFilter={traceStatusFilter}
              traceViewMode={traceViewMode}
              visibleTraces={visibleTraces}
            />
          )}

          {activeModule === 'triage' && (
            <EvaluationCenterTriagePreview
              failingRecords={failingRecords}
              openTraceRecord={openTraceRecord}
              t={t}
            />
          )}

          {activeModule === 'compare' && (
            <EvaluationCenterComparePreview
              baselineId={baselineId}
              baselineRun={baselineRun}
              candidateId={candidateId}
              candidateRun={candidateRun}
              compareRows={compareRows}
              onlyRegressed={onlyRegressed}
              setBaselineId={setBaselineId}
              setCandidateId={setCandidateId}
              setOnlyRegressed={setOnlyRegressed}
              t={t}
            />
          )}

          {activeModule === 'datasets' && (
            <EvaluationCenterDatasetsPreview
              datasets={datasets}
              session={session}
              setCreateDsOpen={setCreateDsOpen}
              setDatasets={setDatasets}
              setManageDataset={setManageDataset}
              setRunDatasetId={setRunDatasetId}
              setRunModalOpen={setRunModalOpen}
              t={t}
            />
          )}

          {activeModule === 'evaluators' && (
            <EvaluationCenterEvaluatorsPreview
              evaluators={evaluators}
              setCreateEvalOpen={setCreateEvalOpen}
              setEvaluators={setEvaluators}
              t={t}
            />
          )}

          {activeModule === 'prompts' && (
            <EvaluationCenterPromptsPreview
              activePrompt={activePrompt}
              prompts={prompts}
              setCreatePromptOpen={setCreatePromptOpen}
              setPrompts={setPrompts}
              setSelectedPromptId={setSelectedPromptId}
              t={t}
            />
          )}
        </div>
      </div>

      {/* Create Dataset Modal */}
      <Modal
        opened={createDsOpen}
        onClose={() => setCreateDsOpen(false)}
        title={t('新建评测数据集')}
        centered
      >
        <form onSubmit={createDataset}>
          <Stack gap="md">
            <Input
              label={t('数据集名称')}
              placeholder={t('例如：2026 Q4 行业研报核对集')}
              required
              value={newDs.name}
              onChange={(e) => setNewDs({ ...newDs, name: e.currentTarget.value })}
            />
            <Input
              label={t('评测领域标签')}
              value={newDs.domain}
              onChange={(e) => setNewDs({ ...newDs, domain: e.currentTarget.value })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreateDsOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('创建数据集')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      {/* Trigger Evaluation Run Modal */}
      <Modal
        opened={runModalOpen}
        onClose={() => setRunModalOpen(false)}
        title={t('发起全链路回归评测')}
        centered
      >
        <form onSubmit={triggerEvaluation}>
          <Stack gap="md">
            <Input
              label={t('目标应用版本')}
              required
              value={runTargetVersion}
              onChange={(e) => setRunTargetVersion(e.currentTarget.value)}
            />
            <Select
              label={t('选择评测数据集')}
              value={runDatasetId}
              onChange={(v) => v && setRunDatasetId(v)}
              data={datasets.map((d) => ({ value: d.id, label: `${d.name} (${d.version})` }))}
            />
            <Text size="xs" c="dimmed">
              {t('本次运行将自动执行')}
              {evaluators.filter((e) => e.enabled).length}
              {t('项启用评估器，并校验')} {evaluators.filter((e) => e.inGate).length}
              {t('项发布阻断门禁。')}
            </Text>
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setRunModalOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit" loading={runningEval} leftSection={<Play size={13} />}>
                {t('开始执行')}
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      <DatasetCaseDrawer
        datasetName={manageDataset?.name ?? ''}
        opened={Boolean(manageDataset)}
        onClose={() => setManageDataset(null)}
        onCaseCountChange={(delta) => {
          if (!manageDataset) {
            return;
          }
          setDatasets((cur) =>
            cur.map((d) =>
              d.id === manageDataset.id ? { ...d, cases: Math.max(0, d.cases + delta) } : d
            )
          );
        }}
      />

      <Modal
        opened={createEvalOpen}
        onClose={() => setCreateEvalOpen(false)}
        title={t('新建自定义评估器')}
        centered
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!newEval.name.trim()) {
              return;
            }
            setEvaluators((cur) => [
              {
                id: `ev-${crypto.randomUUID().slice(0, 6)}`,
                name: newEval.name.trim(),
                category: newEval.category,
                method: newEval.method,
                passThreshold: 0.85,
                warnThreshold: 0.7,
                inGate: true,
                enabled: true,
                description: newEval.description.trim() || t('自定义企业质量裁判规则'),
              },
              ...cur,
            ]);
            setNewEval({
              name: '',
              category: 'RAG Triad',
              method: 'LLM-as-a-Judge',
              description: '',
            });
            setCreateEvalOpen(false);
            notifications.show({ message: t('已创建自定义评估器并加入发布门禁') });
          }}
        >
          <Stack gap="md">
            <Input
              label={t('评估器名称')}
              required
              placeholder={t('例如：财报数值一致性校验')}
              value={newEval.name}
              onChange={(e) => setNewEval({ ...newEval, name: e.currentTarget.value })}
            />
            <Select
              label={t('所属分类')}
              value={newEval.category}
              allowDeselect={false}
              data={[
                { value: 'RAG Triad', label: 'RAG Triad' },
                { value: '检索与引用', label: t('检索与引用') },
                { value: 'Agent 与安全', label: t('Agent 与安全') },
              ]}
              onChange={(v) =>
                v && setNewEval({ ...newEval, category: v as EvaluatorRule['category'] })
              }
            />
            <Select
              label={t('评估方式')}
              value={newEval.method}
              allowDeselect={false}
              data={['LLM-as-a-Judge', 'Deterministic']}
              onChange={(v) =>
                v && setNewEval({ ...newEval, method: v as EvaluatorRule['method'] })
              }
            />
            <Textarea
              label={t('评分标准描述')}
              minRows={3}
              value={newEval.description}
              onChange={(e) => setNewEval({ ...newEval, description: e.currentTarget.value })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreateEvalOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('保存评估器')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      <Modal
        opened={createPromptOpen}
        onClose={() => setCreatePromptOpen(false)}
        title={t('新建 Prompt 资产版本')}
        centered
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!newPrompt.name.trim() || !newPrompt.template.trim()) {
              return;
            }
            const id = `prompt-${crypto.randomUUID().slice(0, 6)}`;
            setPrompts((cur) => [
              {
                id,
                name: newPrompt.name.trim(),
                version: newPrompt.version.trim() || 'v5',
                label: 'staging',
                groundedness: 0.93,
                correctness: 0.91,
                updatedAt: new Date().toISOString().slice(0, 10),
                template: newPrompt.template,
              },
              ...cur,
            ]);
            setSelectedPromptId(id);
            setCreatePromptOpen(false);
            setNewPrompt({ name: 'rag-grounded', version: 'v6', template: '' });
            notifications.show({ message: t('已创建新 Prompt 候选版本 (staging)') });
          }}
        >
          <Stack gap="md">
            <Input
              label={t('Prompt 名称')}
              required
              value={newPrompt.name}
              onChange={(e) => setNewPrompt({ ...newPrompt, name: e.currentTarget.value })}
            />
            <Input
              label={t('版本号')}
              required
              value={newPrompt.version}
              onChange={(e) => setNewPrompt({ ...newPrompt, version: e.currentTarget.value })}
            />
            <Textarea
              label={t('模板内容')}
              required
              minRows={5}
              placeholder={t('输入系统提示词模板与引用规范约束…')}
              value={newPrompt.template}
              onChange={(e) => setNewPrompt({ ...newPrompt, template: e.currentTarget.value })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setCreatePromptOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('创建版本')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </div>
  );
}
