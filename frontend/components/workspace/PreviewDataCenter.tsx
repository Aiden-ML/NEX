'use client';

import { Layers, Plus, Upload } from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSelect as Select } from '@/components/ui/AppSelect';
import { notifications } from '@/lib/notifications';
import { AdminRequired } from '../platform/Common';
import { ResizableDrawer } from '../platform/ResizableDrawer';
import { SidebarSlot } from '../platform/SidebarSlot';
import { DataCenterCatalogPreview } from './DataCenterCatalogPreview';
import { DataCenterCleaningPreview } from './DataCenterCleaningPreview';
import { DataCenterConnectorsPreview } from './DataCenterConnectorsPreview';
import { DataCenterExplorePreview } from './DataCenterExplorePreview';
import { DataCenterGovernancePreview } from './DataCenterGovernancePreview';
import { DataCenterJobsPreview } from './DataCenterJobsPreview';
import { DatabaseManager, KnowledgeBaseManager } from './DataCenterManagers';
import { DataCenterModelsPreview } from './DataCenterModelsPreview';
import { DataCenterOverviewPreview } from './DataCenterOverviewPreview';
import { useDataCenterPreview } from './useDataCenterPreview';
import styles from './centres.module.css';

/** Keep preview navigation and dialogs separate from server-backed console routes. */
export function PreviewDataCenter() {
  const {
    activeCube,
    activeModule,
    assetQuery,
    assetStatusFilter,
    assets,
    chartType,
    cleaningFunnel,
    connectorModalOpen,
    connectors,
    copiedKey,
    copySnippet,
    createConnector,
    failedJobsCount,
    filteredCubeRows,
    generatedSql,
    granularity,
    inspectAsset,
    inspectJob,
    isAdmin,
    jobFilter,
    jobs,
    locale,
    modelEdits,
    moduleMeta,
    navGroups,
    newAssetName,
    newAssetSource,
    newConn,
    operators,
    piiPolicies,
    primaryDimension,
    primaryMeasure,
    recipeRunning,
    recipeYaml,
    registerAsset,
    restPayload,
    resultTab,
    retainedDocs,
    retainedRate,
    retryJob,
    sampleDiffs,
    sampleKind,
    schemaQuery,
    securityDept,
    securityTenant,
    selectedMeasures,
    session,
    setActiveModule,
    setAssetQuery,
    setAssetStatusFilter,
    setChartType,
    setConnectorModalOpen,
    setConnectors,
    setGranularity,
    setInspectAsset,
    setInspectJob,
    setJobFilter,
    setModelEdits,
    setNewAssetName,
    setNewAssetSource,
    setNewConn,
    setOperators,
    setPiiPolicies,
    setRecipeRunning,
    setResultTab,
    setSampleKind,
    setSchemaQuery,
    setSecurityDept,
    setSecurityTenant,
    setSelectedCubeId,
    setSelectedDimensions,
    setSelectedMeasures,
    setTestingConnId,
    setUploadOpen,
    t,
    testingConnId,
    topTabs,
    uploadOpen,
    visibleAssets,
    visibleJobs,
  } = useDataCenterPreview();
  if (!isAdmin) {
    return <AdminRequired />;
  }
  return (
    <div className={styles.consoleShell}>
      <SidebarSlot title={t('数据中台')}>
        <div className={styles.consoleBrand}>
          <div className={styles.consoleBrandTitle}>
            <Layers size={15} />
            <span>{t('管理控制台')}</span>
          </div>
          <Badge size="xs" color={session ? 'teal' : 'blue'} variant="light">
            {session ? t('已联调') : t('预览')}
          </Badge>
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

      {/* Console Main Workspace */}
      <div className={styles.consoleMain}>
        <header className={styles.consoleTopbar}>
          <div className={styles.consoleTopbarRow}>
            <h1 className={styles.consoleHeading}>{moduleMeta[activeModule].title}</h1>
            <Group gap="xs">
              <Button
                size="xs"
                variant="default"
                leftSection={<Plus size={14} />}
                onClick={() => (session ? setActiveModule('catalog') : setConnectorModalOpen(true))}
              >
                {t('新建数据源')}
              </Button>
              <Button
                size="xs"
                leftSection={<Upload size={14} />}
                onClick={() => (session ? setActiveModule('catalog') : setUploadOpen(true))}
              >
                {t('入库文档')}
              </Button>
            </Group>
          </div>
          <nav className={styles.consoleTopTabs} aria-label={t('数据中台功能域')}>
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
          {activeModule === 'knowledge' && <KnowledgeBaseManager />}
          {activeModule === 'databases' && <DatabaseManager />}
          {activeModule === 'overview' && (
            <DataCenterOverviewPreview
              assets={assets}
              failedJobsCount={failedJobsCount}
              jobs={jobs}
              locale={locale}
              operators={operators}
              retainedDocs={retainedDocs}
              retainedRate={retainedRate}
              retryJob={retryJob}
              setActiveModule={setActiveModule}
              setInspectJob={setInspectJob}
              t={t}
            />
          )}

          {activeModule === 'catalog' && (
            <DataCenterCatalogPreview
              assetQuery={assetQuery}
              assetStatusFilter={assetStatusFilter}
              locale={locale}
              session={session}
              setAssetQuery={setAssetQuery}
              setAssetStatusFilter={setAssetStatusFilter}
              setInspectAsset={setInspectAsset}
              t={t}
              visibleAssets={visibleAssets}
            />
          )}

          {activeModule === 'connectors' && (
            <DataCenterConnectorsPreview
              connectors={connectors}
              setConnectorModalOpen={setConnectorModalOpen}
              setConnectors={setConnectors}
              setTestingConnId={setTestingConnId}
              t={t}
              testingConnId={testingConnId}
            />
          )}

          {activeModule === 'cleaning' && (
            <DataCenterCleaningPreview
              cleaningFunnel={cleaningFunnel}
              copiedKey={copiedKey}
              copySnippet={copySnippet}
              locale={locale}
              operators={operators}
              recipeRunning={recipeRunning}
              recipeYaml={recipeYaml}
              retainedDocs={retainedDocs}
              retainedRate={retainedRate}
              sampleDiffs={sampleDiffs}
              sampleKind={sampleKind}
              setOperators={setOperators}
              setRecipeRunning={setRecipeRunning}
              setSampleKind={setSampleKind}
              t={t}
            />
          )}

          {activeModule === 'jobs' && (
            <DataCenterJobsPreview
              failedJobsCount={failedJobsCount}
              jobFilter={jobFilter}
              jobs={jobs}
              retryJob={retryJob}
              setInspectJob={setInspectJob}
              setJobFilter={setJobFilter}
              t={t}
              visibleJobs={visibleJobs}
            />
          )}

          {activeModule === 'models' && (
            <DataCenterModelsPreview
              activeCube={activeCube}
              modelEdits={modelEdits}
              setModelEdits={setModelEdits}
              setSelectedCubeId={setSelectedCubeId}
              t={t}
            />
          )}

          {activeModule === 'explore' && (
            <DataCenterExplorePreview
              activeCube={activeCube}
              chartType={chartType}
              copiedKey={copiedKey}
              copySnippet={copySnippet}
              filteredCubeRows={filteredCubeRows}
              generatedSql={generatedSql}
              granularity={granularity}
              primaryDimension={primaryDimension}
              primaryMeasure={primaryMeasure}
              restPayload={restPayload}
              resultTab={resultTab}
              schemaQuery={schemaQuery}
              securityDept={securityDept}
              securityTenant={securityTenant}
              selectedMeasures={selectedMeasures}
              setChartType={setChartType}
              setGranularity={setGranularity}
              setResultTab={setResultTab}
              setSchemaQuery={setSchemaQuery}
              setSecurityDept={setSecurityDept}
              setSecurityTenant={setSecurityTenant}
              setSelectedCubeId={setSelectedCubeId}
              setSelectedDimensions={setSelectedDimensions}
              setSelectedMeasures={setSelectedMeasures}
              t={t}
            />
          )}

          {activeModule === 'governance' && (
            <DataCenterGovernancePreview
              piiPolicies={piiPolicies}
              setPiiPolicies={setPiiPolicies}
              t={t}
            />
          )}
        </div>
      </div>

      {/* Asset Lineage & Details Slide-out Drawer */}
      <ResizableDrawer
        paneId="data-asset-lineage"
        defaultWidth={760}
        opened={inspectAsset !== null}
        onClose={() => setInspectAsset(null)}
        title={
          inspectAsset ? t('资产详情与端到端血缘：{v0}', { v0: inspectAsset.name }) : t('资产详情')
        }
      >
        {inspectAsset && (
          <Stack gap="lg">
            <Group gap="xs">
              <Badge color="blue" variant="light">
                {inspectAsset.category}
              </Badge>
              <Badge color="gray" variant="light">
                {t('版本')}
                {inspectAsset.version}
              </Badge>
              <Badge color="teal" variant="light">
                {t('授权：')}
                {inspectAsset.aclScope}
              </Badge>
            </Group>
            <div>
              <Text size="xs" fw={600} c="dimmed" mb={8}>
                {t('五阶段数据血缘链路')}
              </Text>
              <div className={styles.lineageFlow}>
                {[
                  { name: t('1. 原始采集'), detail: inspectAsset.source, state: 'done' },
                  { name: t('2. 解析抽取'), detail: t('文本 + 表格块'), state: 'done' },
                  {
                    name: '3. Data-Juicer',
                    detail: t('质量分 {v0}', { v0: inspectAsset.qualityScore }),
                    state: inspectAsset.status === 'failed' ? 'error' : 'done',
                  },
                  {
                    name: t('4. 切片向量化'),
                    detail: `${inspectAsset.chunks} chunks`,
                    state: inspectAsset.status === 'failed' ? 'error' : 'done',
                  },
                  {
                    name: t('5. 语义与检索发布'),
                    detail: inspectAsset.status === 'published' ? t('在线可查') : t('待发布'),
                    state: inspectAsset.status === 'published' ? 'done' : 'error',
                  },
                ].map((stage) => (
                  <div key={stage.name} className={styles.lineageStep} data-state={stage.state}>
                    <Text size="xs" fw={600}>
                      {stage.name}
                    </Text>
                    <Text size="xs" c="dimmed" mt={4}>
                      {stage.detail}
                    </Text>
                  </div>
                ))}
              </div>
            </div>
            <Group justify="flex-end">
              <Button
                variant="default"
                onClick={() => {
                  notifications.show({
                    message: t('已提交「{v0}」重建索引任务', { v0: inspectAsset.name }),
                  });
                  setInspectAsset(null);
                }}
              >
                {t('重建清洗与索引')}
              </Button>
            </Group>
          </Stack>
        )}
      </ResizableDrawer>

      {/* Job Logs Slide-out Drawer */}
      <ResizableDrawer
        paneId="data-job-logs"
        defaultWidth={700}
        opened={inspectJob !== null}
        onClose={() => setInspectJob(null)}
        title={inspectJob ? t('入库作业日志：{v0}', { v0: inspectJob.id }) : t('作业日志')}
      >
        {inspectJob && (
          <Stack gap="md">
            <Group justify="space-between">
              <Text size="sm" fw={600}>
                {inspectJob.assetName}
              </Text>
              <Badge
                color={
                  inspectJob.status === 'succeeded'
                    ? 'teal'
                    : inspectJob.status === 'failed'
                      ? 'red'
                      : 'blue'
                }
                variant="light"
              >
                {inspectJob.status}
              </Badge>
            </Group>
            <Text size="xs" c="dimmed">
              {t('流水线：')}
              {inspectJob.pipeline}
              {t('/ 开始时间：')}
              {inspectJob.startedAt}
            </Text>
            <pre className={styles.codeBlock}>{inspectJob.logs.join('\n')}</pre>
            {inspectJob.status === 'failed' && (
              <Group justify="flex-end">
                <Button
                  onClick={() => {
                    retryJob(inspectJob);
                    setInspectJob(null);
                  }}
                >
                  {t('重试该任务')}
                </Button>
              </Group>
            )}
          </Stack>
        )}
      </ResizableDrawer>

      {/* Create Connector Modal */}
      <Modal
        opened={connectorModalOpen}
        onClose={() => setConnectorModalOpen(false)}
        title={t('新建数据源连接器')}
        centered
      >
        <form onSubmit={createConnector}>
          <Stack gap="md">
            <Input
              label={t('数据源名称')}
              placeholder={t('例如：华东区 ERP 数仓')}
              required
              value={newConn.name}
              onChange={(e) => setNewConn({ ...newConn, name: e.currentTarget.value })}
            />
            <Select
              label={t('连接器类型')}
              value={newConn.engine}
              onChange={(v) => setNewConn({ ...newConn, engine: v ?? 'PostgreSQL / Cube SQL' })}
              data={[
                { value: 'PostgreSQL / Cube SQL', label: t('PostgreSQL / Cube 语义数仓') },
                { value: 'PipesHub Enterprise', label: t('PipesHub 企业知识连接器') },
                { value: 'S3 / MinIO Cluster', label: t('对象存储 (S3 / OSS / MinIO)') },
                { value: 'Web / Wiki Crawler', label: t('企业 Wiki / 网页采集源') },
              ]}
            />
            <Input
              label={t('连接地址 (Endpoint)')}
              placeholder={t('postgres://host:5432/db 或 https://...')}
              required
              value={newConn.endpoint}
              onChange={(e) => setNewConn({ ...newConn, endpoint: e.currentTarget.value })}
            />
            <Input
              label={t('默认可见权限范围')}
              value={newConn.scope}
              onChange={(e) => setNewConn({ ...newConn, scope: e.currentTarget.value })}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setConnectorModalOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('创建并校验连接')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>

      {/* Ingest Document Modal */}
      <Modal
        opened={uploadOpen}
        onClose={() => setUploadOpen(false)}
        title={t('提交企业文档入库')}
        centered
      >
        <form onSubmit={registerAsset}>
          <Stack gap="md">
            <Input
              label={t('文档 / 资产名称')}
              placeholder={t('例如：2026 Q4 研发架构评审纪要.pdf')}
              required
              value={newAssetName}
              onChange={(e) => setNewAssetName(e.currentTarget.value)}
            />
            <Select
              label={t('目标数据源')}
              value={newAssetSource}
              onChange={(v) => setNewAssetSource(v ?? t('PipesHub 企业文档源'))}
              data={connectors.map((c) => ({ value: c.name, label: c.name }))}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setUploadOpen(false)}>
                {t('取消')}
              </Button>
              <Button type="submit">{t('提交清洗并入库')}</Button>
            </Group>
          </Stack>
        </form>
      </Modal>
    </div>
  );
}
