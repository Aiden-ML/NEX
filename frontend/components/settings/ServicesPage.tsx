'use client';

import { Fragment, useState, type FormEvent } from 'react';
import {
  Building2,
  Cpu,
  Globe,
  Layers,
  Link2,
  Lock,
  Pencil,
  Plug,
  Search,
  Send,
  Star,
  Trash2,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as TextInput } from '@/components/ui/AppField';
import { Box, Group, Stack, Text } from '@/components/ui/AppLayout';
import { AppModal as Modal } from '@/components/ui/AppModal';
import { AppSwitch as Switch } from '@/components/ui/AppSwitch';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { notifications } from '@/lib/notifications';
import type { Service } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { PageHeading } from '../platform/Common';
import { usePlatform } from '../platform/PlatformProvider';
import {
  findProvider,
  MODEL_PROVIDERS,
  ProviderIcon,
  type ModelProviderId,
} from './ModelProviderIcons';
import {
  type PlatformServiceEntry,
  initialCatalogServices,
  type AddModelDraft,
  emptyAddModelDraft,
} from './modelServicePreviewData';
import { ModelSetupModal } from './ModelSetupModal';
import styles from './ServicesPage.module.css';

/** Configure preview model connections and service requests; manage subagents in the workspace. */
export function ServicesPage({ enterprise = false }: { enterprise?: boolean }) {
  const t = useUiText();
  const { state, update } = usePlatform();
  const [tab, setTab] = useState<'models' | 'services'>('models');
  const [query, setQuery] = useState('');

  const [addOpen, setAddOpen] = useState(false);
  const [providerMenuOpen, setProviderMenuOpen] = useState(false);
  const [modelForm, setModelForm] = useState<AddModelDraft>(() =>
    emptyAddModelDraft(enterprise ? 'enterprise' : 'cloud')
  );
  const [testingConn, setTestingConn] = useState(false);
  const [fetchingModels, setFetchingModels] = useState(false);
  const [latencyMap, setLatencyMap] = useState<Record<string, string>>({});

  const [catalog, setCatalog] = useState<PlatformServiceEntry[]>(initialCatalogServices);
  const [configService, setConfigService] = useState<PlatformServiceEntry | null>(null);
  const [serviceEndpointDraft, setServiceEndpointDraft] = useState('');
  const [serviceEnvDraft, setServiceEnvDraft] = useState('');

  const isAdmin = state.profile.role === 'admin';
  const allowMemberCloud = Boolean(state.preferences.allowMemberCloudModels);
  const cloudAllowed = isAdmin || allowMemberCloud;
  const defaultModelId = state.preferences.modelConnectionId ?? state.services[0]?.id ?? '';

  const needle = query.trim().toLocaleLowerCase();
  const matchesQuery = (text: string) => !needle || text.toLocaleLowerCase().includes(needle);

  const enterpriseModels = state.services.filter(
    (item) =>
      item.kind === 'enterprise' &&
      matchesQuery(`${item.name} ${item.model} ${item.description} ${item.endpoint}`)
  );
  const cloudModels = state.services.filter(
    (item) =>
      item.kind === 'cloud' &&
      matchesQuery(`${item.name} ${item.model} ${item.provider ?? ''} ${item.endpoint}`)
  );

  // Aggregate cloud models by provider order while rendering each model as its own clean flat row
  const providerOrder = new Map(MODEL_PROVIDERS.map((p, idx) => [p.id, idx]));
  const groupedCloudProviders = Array.from(
    cloudModels.reduce((map, model) => {
      const key = model.provider || 'custom';
      const list = map.get(key) ?? [];
      list.push(model);
      map.set(key, list);
      return map;
    }, new Map<string, Service[]>())
  ).sort(
    ([a], [b]) =>
      (providerOrder.get(a as ModelProviderId) ?? 99) -
      (providerOrder.get(b as ModelProviderId) ?? 99)
  );

  const authorizedServices = catalog.filter(
    (item) =>
      item.authorized && matchesQuery(`${item.name} ${item.description} ${item.tags.join(' ')}`)
  );
  const marketplaceServices = catalog.filter(
    (item) =>
      !item.authorized && matchesQuery(`${item.name} ${item.description} ${item.tags.join(' ')}`)
  );

  const openAddModel = (kind: 'enterprise' | 'cloud', existing?: Service) => {
    if (existing) {
      const providerId = (existing.provider as ModelProviderId) ?? 'custom';
      setModelForm({
        editingId: existing.id,
        kind: existing.kind === 'enterprise' ? 'enterprise' : 'cloud',
        provider: providerId,
        endpoint: existing.endpoint,
        apiKey: '',
        manualModel: existing.model,
        fetchedModels: [],
        selectedModels: [existing.model],
        supportsTools: existing.supportsTools ?? true,
        supportsVision: existing.supportsVision ?? false,
        supportsThinking: existing.supportsThinking ?? false,
        customProtocol: existing.customProtocol ?? false,
        inputContextK: existing.contextWindow
          ? `${Math.round(existing.contextWindow / 1024)}K`
          : '',
        outputMaxK: existing.maxTokens ? `${Math.round(existing.maxTokens / 1024)}K` : '',
      });
    } else {
      setModelForm(emptyAddModelDraft(kind));
    }
    setAddOpen(true);
  };

  const selectProvider = (providerId: ModelProviderId) => {
    const meta = findProvider(providerId);
    setModelForm((prev) => ({
      ...prev,
      provider: providerId,
      endpoint: providerId === 'custom' ? prev.endpoint : meta.endpoint,
      fetchedModels: [],
      selectedModels: [],
    }));
    setProviderMenuOpen(false);
  };

  const handleTestModelConnection = () => {
    setTestingConn(true);
    window.setTimeout(() => {
      setTestingConn(false);
      notifications.show({
        message: t('供应商「{value0}」连接校验通过（118 ms）', {
          value0: findProvider(modelForm.provider).name,
        }),
      });
    }, 300);
  };

  const handleFetchModels = async () => {
    setFetchingModels(true);
    const meta = findProvider(modelForm.provider);
    let list: string[] = [];
    if (modelForm.endpoint && modelForm.apiKey.trim()) {
      try {
        const base = modelForm.endpoint.replace(/\/chat\/completions\/?$/, '').replace(/\/$/, '');
        const res = await fetch(`${base}/models`, {
          headers: { Authorization: `Bearer ${modelForm.apiKey.trim()}` },
        });
        if (res.ok) {
          const json = (await res.json()) as { data?: { id?: string }[] };
          list = (json.data ?? [])
            .map((item) => item.id ?? '')
            .filter(Boolean)
            .slice(0, 40);
        }
      } catch {
        /* Fallback to provider catalogue when CORS or offline preview blocks live fetch. */
      }
    }
    if (!list.length) {
      list = meta.models.length
        ? meta.models
        : ['custom-chat-v1', 'custom-reasoner-v1', 'custom-vl-v1'];
    }
    setModelForm((prev) => ({
      ...prev,
      fetchedModels: list,
      selectedModels: prev.selectedModels.length ? prev.selectedModels : [list[0]],
    }));
    setFetchingModels(false);
    notifications.show({
      message: t('已获取 {value0} 个可用模型，勾选后点击保存即可添加', { value0: list.length }),
    });
  };

  const parseKTokens = (raw: string, fallback: number) => {
    const cleaned = raw.trim().toUpperCase();
    if (!cleaned) {
      return fallback;
    }
    if (cleaned.endsWith('K')) {
      const n = Number(cleaned.slice(0, -1));
      return Number.isFinite(n) && n > 0 ? Math.round(n * 1024) : fallback;
    }
    const n = Number(cleaned);
    return Number.isFinite(n) && n > 0 ? Math.round(n) : fallback;
  };

  const saveModelsFromModal = async (event: FormEvent) => {
    event.preventDefault();
    const targets = modelForm.editingId
      ? [modelForm.manualModel.trim()].filter(Boolean)
      : Array.from(
          new Set([
            ...modelForm.selectedModels,
            ...(modelForm.manualModel.trim() ? [modelForm.manualModel.trim()] : []),
          ])
        );
    if (!targets.length) {
      notifications.show({
        color: 'orange',
        message: t('请先输入模型名称，或获取并勾选至少一个模型'),
      });
      return;
    }
    if (modelForm.provider === 'custom' && !modelForm.endpoint.trim()) {
      notifications.show({ color: 'orange', message: t('自定义提供商请填写接口地址') });
      return;
    }
    const meta = findProvider(modelForm.provider);
    const endpoint = modelForm.endpoint.trim() || meta.endpoint || 'https://api.example.com/v1';
    const contextWindow = parseKTokens(modelForm.inputContextK, 131072);
    const maxTokens = parseKTokens(modelForm.outputMaxK, 8192);

    const nextItems: Service[] = targets.map((modelId) => ({
      id: modelForm.editingId ?? crypto.randomUUID(),
      name: modelId,
      kind: modelForm.kind,
      provider: modelForm.provider,
      endpoint,
      description: `${meta.name} · ${modelId}`,
      model: modelId,
      instructions: '',
      temperature: 0.7,
      maxTokens,
      contextWindow,
      supportsTools: modelForm.supportsTools,
      supportsVision: modelForm.supportsVision,
      supportsThinking: modelForm.supportsThinking,
      customProtocol: modelForm.customProtocol,
      enabled: true,
    }));

    if (
      await update((current) => {
        if (modelForm.editingId) {
          return {
            ...current,
            services: current.services.map((svc) =>
              svc.id === modelForm.editingId ? nextItems[0] : svc
            ),
          };
        }
        return {
          ...current,
          services: [...current.services, ...nextItems],
        };
      })
    ) {
      notifications.show({
        message: modelForm.editingId
          ? t('已更新模型「{value0}」', { value0: targets[0] })
          : t('已添加 {value0} 个模型', { value0: nextItems.length }),
      });
      setAddOpen(false);
    }
  };

  const toggleModelEnabled = async (service: Service, enabled: boolean) => {
    await update((current) => ({
      ...current,
      services: current.services.map((item) =>
        item.id === service.id ? { ...item, enabled } : item
      ),
    }));
  };

  const setDefaultModel = async (service: Service) => {
    await update((current) => ({
      ...current,
      preferences: { ...current.preferences, modelConnectionId: service.id },
    }));
    notifications.show({
      message: t('已将「{value0}」设为默认对话模型', { value0: service.model }),
    });
  };

  const deleteService = async (service: Service) => {
    await update((current) => ({
      ...current,
      services: current.services.filter((item) => item.id !== service.id),
    }));
    notifications.show({ message: t('已移除「{value0}」', { value0: service.name }) });
  };

  const requestCloudPermission = async () => {
    if (isAdmin) {
      return;
    }
    await update((current) => ({
      ...current,
      requests: [
        {
          id: crypto.randomUUID(),
          member: current.profile.name,
          capabilities: [t('云端模型')],
          granted: [],
          reason: t('申请开通个人云端模型配置权限。'),
          status: 'pending',
          note: '',
          createdAt: new Date().toISOString().slice(0, 10),
        },
        ...current.requests,
      ],
    }));
    notifications.show({ message: t('已向管理员提交云端模型权限申请') });
  };

  const requestServiceAccess = async (svc: PlatformServiceEntry) => {
    setCatalog((prev) =>
      prev.map((item) => (item.id === svc.id ? { ...item, requestStatus: 'pending' } : item))
    );
    await update((current) => ({
      ...current,
      requests: [
        {
          id: crypto.randomUUID(),
          member: current.profile.name,
          capabilities: [svc.name],
          granted: [],
          reason: t('申请开通「{value0}」服务接入权限。', { value0: svc.name }),
          status: 'pending',
          note: '',
          createdAt: new Date().toISOString().slice(0, 10),
        },
        ...current.requests,
      ],
    }));
    notifications.show({ message: t('已提交「{value0}」开通申请', { value0: svc.name }) });
  };

  const renderFlatModelRow = (service: Service, canEdit: boolean) => {
    const isDefault = defaultModelId === service.id;
    const isEnabled = service.enabled !== false;
    const providerLabel =
      service.kind === 'enterprise' ? t('企业下发') : findProvider(service.provider).name;

    return (
      <div key={service.id} className={styles.flatRow}>
        <div className={styles.rowMain}>
          <span className={styles.rowIcon}>
            {service.kind === 'enterprise' ? (
              <Building2 size={17} strokeWidth={1.7} />
            ) : (
              <ProviderIcon id={service.provider || 'custom'} size={18} />
            )}
          </span>
          <div className={styles.rowTitleGroup}>
            <span className={styles.rowTitle}>{service.model}</span>
            <span className={styles.rowProvider}>{t(providerLabel)}</span>
            {isDefault && (
              <Badge size="xs" variant="light" color="green">
                {t('默认')}
              </Badge>
            )}
            {latencyMap[service.id] && (
              <Badge size="xs" variant="light" color="blue">
                {latencyMap[service.id]}
              </Badge>
            )}
          </div>
        </div>
        <div className={styles.rowActions}>
          {!isDefault && isEnabled && (
            <Tooltip label={t('设为默认对话模型')}>
              <button
                type="button"
                className={styles.iconAction}
                aria-label={t('将 {value0} 设为默认', { value0: service.model })}
                onClick={() => void setDefaultModel(service)}
              >
                <Star size={15} strokeWidth={1.7} />
              </button>
            </Tooltip>
          )}
          {canEdit && (
            <Tooltip label={t('编辑模型')}>
              <button
                type="button"
                className={styles.iconAction}
                aria-label={t('编辑 {value0}', { value0: service.model })}
                onClick={() =>
                  openAddModel(service.kind === 'enterprise' ? 'enterprise' : 'cloud', service)
                }
              >
                <Pencil size={15} strokeWidth={1.7} />
              </button>
            </Tooltip>
          )}
          <Tooltip label={t('测试连接')}>
            <button
              type="button"
              className={styles.iconAction}
              aria-label={t('测试连接 {value0}', { value0: service.model })}
              onClick={() => {
                const ms = 85 + ((service.id.length * 19) % 120);
                setLatencyMap((prev) => ({ ...prev, [service.id]: `${ms} ms` }));
                notifications.show({
                  message: t('「{value0}」连通正常（{value1} ms）', {
                    value0: service.model,
                    value1: ms,
                  }),
                });
              }}
            >
              <Link2 size={15} strokeWidth={1.7} />
            </button>
          </Tooltip>
          {canEdit && (
            <Tooltip label={t('删除模型')}>
              <button
                type="button"
                className={`${styles.iconAction} ${styles.iconActionDanger}`}
                aria-label={t('删除 {value0}', { value0: service.model })}
                onClick={() => void deleteService(service)}
              >
                <Trash2 size={15} strokeWidth={1.7} />
              </button>
            </Tooltip>
          )}
          {canEdit && (
            <Box ml={4}>
              <Switch
                aria-label={t('启用 {value0}', { value0: service.model })}
                checked={isEnabled}
                onCheckedChange={(checked) => void toggleModelEnabled(service, checked)}
              />
            </Box>
          )}
        </div>
      </div>
    );
  };

  return (
    <Stack gap="xl" maw={920}>
      <PageHeading title={enterprise ? t('企业模型与服务') : t('模型与服务')} description="" />

      <Group justify="space-between" wrap="wrap" gap="sm">
        <Tabs value={tab} onValueChange={(v) => setTab(v as typeof tab)}>
          <TabsList variant="line">
            <TabsTrigger value="models">
              <Cpu size={14} />
              {t('模型配置')}
            </TabsTrigger>

            <TabsTrigger value="services">
              <Plug size={14} />
              {t('服务配置')}
            </TabsTrigger>
          </TabsList>
        </Tabs>

        <TextInput
          aria-label={t('筛选模型或服务')}
          placeholder={t('搜索…')}
          leftSection={<Search size={14} />}
          value={query}
          onChange={(event) => setQuery(event.currentTarget.value)}
          w={210}
          size="sm"
        />
      </Group>

      {tab === 'models' && (
        <Stack gap={30}>
          {enterprise && (
            <div className={styles.policyRow}>
              <div>
                <Text size="sm" fw={600}>
                  {t('允许普通成员自行配置云端模型')}
                </Text>
                <Text size="xs" c="dimmed" mt={3}>
                  {t('开启后，成员可在个人「模型配置」中添加 DeepSeek、KIMI、OpenAI 等云端 API。')}
                </Text>
              </div>
              <Switch
                aria-label={t('允许成员自行配置云端模型')}
                checked={allowMemberCloud}
                onCheckedChange={async (checked) => {
                  await update((current) => ({
                    ...current,
                    preferences: { ...current.preferences, allowMemberCloudModels: checked },
                  }));
                  notifications.show({
                    message: checked
                      ? t('已开放成员云端模型配置权限')
                      : t('已关闭成员云端模型自配'),
                  });
                }}
              />
            </div>
          )}

          {/* Section 1: Admin-provisioned enterprise models (flat list, no cards) */}
          <section className={styles.section}>
            <div className={styles.sectionHeader}>
              <div>
                <h2 className={styles.sectionTitle}>{t('管理员下发模型')}</h2>
                <p className={styles.sectionSub}>
                  {t('由企业管理员统一下发的本地 / 内网托管模型，可直接在对话中使用。')}
                </p>
              </div>
              {enterprise && (
                <Button variant="default" size="xs" onClick={() => openAddModel('enterprise')}>
                  {t('下发模型')}
                </Button>
              )}
            </div>
            <div className={styles.flatList}>
              {enterpriseModels.length ? (
                enterpriseModels.map((service) => renderFlatModelRow(service, enterprise))
              ) : (
                <div className={styles.emptyLine}>{t('暂无企业下发模型。')}</div>
              )}
            </div>
          </section>

          {/* Section 2: Personal cloud models (flat list matching Image 2, aggregated by provider) */}
          {!enterprise && (
            <section className={styles.section}>
              <div className={styles.sectionHeader}>
                <div>
                  <h2 className={styles.sectionTitle}>{t('自定义与云端模型')}</h2>
                  <p className={styles.sectionSub}>
                    {cloudAllowed
                      ? t('支持按厂商自动拉取模型列表并独立添加，添加后按厂商顺序聚合展示。')
                      : t('当前角色未获准接入云端模型，可向管理员提交权限申请。')}
                  </p>
                </div>
                {cloudAllowed ? (
                  <Button variant="default" size="xs" onClick={() => openAddModel('cloud')}>
                    {t('添加模型')}
                  </Button>
                ) : (
                  <Button
                    variant="default"
                    size="xs"
                    leftSection={<Send size={13} />}
                    onClick={() => void requestCloudPermission()}
                  >
                    {t('申请权限')}
                  </Button>
                )}
              </div>

              <div className={styles.flatList}>
                {!cloudAllowed ? (
                  <Group gap={8} py="md" c="dimmed">
                    <Lock size={15} />
                    <Text size="xs" c="dimmed">
                      {t('等待管理员开启云端模型授权')}
                    </Text>
                  </Group>
                ) : groupedCloudProviders.length ? (
                  groupedCloudProviders.map(([providerId, items], groupIndex) => (
                    <Fragment key={providerId}>
                      {groupIndex > 0 && <div className={styles.providerDivider} />}
                      {items.map((service) => renderFlatModelRow(service, true))}
                    </Fragment>
                  ))
                ) : (
                  <div className={styles.emptyLine}>
                    {t('尚未添加云端模型，点击右上角「添加模型」即可配置。')}
                  </div>
                )}
              </div>
            </section>
          )}
        </Stack>
      )}

      {tab === 'services' && (
        <Stack gap={28}>
          <section className={styles.section}>
            <div className={styles.sectionHeader}>
              <div>
                <h2 className={styles.sectionTitle}>
                  {enterprise ? t('已开放企业服务') : t('已授权服务')}
                </h2>
                <p className={styles.sectionSub}>
                  {t('对话中输入 / 可直接调用已启用的 MCP、长程任务与企业能力服务。')}
                </p>
              </div>
            </div>
            <div className={styles.flatList}>
              {authorizedServices.map((svc) => (
                <div key={svc.id} className={styles.flatRow}>
                  <div className={styles.rowMain}>
                    <span className={styles.rowIcon}>
                      {svc.protocol === '内置引擎' ? (
                        <Layers size={17} strokeWidth={1.7} />
                      ) : svc.protocol === 'MCP' ? (
                        <Plug size={17} strokeWidth={1.7} />
                      ) : (
                        <Globe size={17} strokeWidth={1.7} />
                      )}
                    </span>
                    <Box miw={0} flex={1}>
                      <div className={styles.rowTitleGroup}>
                        <span className={styles.rowTitle}>{t(svc.name)}</span>
                        <span className={styles.rowProvider}>{t(svc.protocol)}</span>
                      </div>
                      <div className={styles.rowMeta}>{t(svc.description)}</div>
                    </Box>
                  </div>
                  <div className={styles.rowActions}>
                    <Switch
                      aria-label={t('启用 {value0}', { value0: svc.name })}
                      checked={svc.enabled}
                      onCheckedChange={(checked) =>
                        setCatalog((prev) =>
                          prev.map((item) =>
                            item.id === svc.id ? { ...item, enabled: checked } : item
                          )
                        )
                      }
                    />
                  </div>
                </div>
              ))}
            </div>
          </section>

          <section className={styles.section}>
            <div className={styles.sectionHeader}>
              <div>
                <h2 className={styles.sectionTitle}>{t('公共服务市场')}</h2>
                <p className={styles.sectionSub}>
                  {enterprise || isAdmin
                    ? t('管理员可直接为组织一键授权上线公共服务。')
                    : t('未获企业授权的服务可提交申请，支持自助接入的服务可直接配置。')}
                </p>
              </div>
            </div>
            <div className={styles.flatList}>
              {marketplaceServices.map((svc) => (
                <div key={svc.id} className={styles.flatRow}>
                  <div className={styles.rowMain}>
                    <span className={styles.rowIcon}>
                      {svc.protocol === 'MCP' ? (
                        <Plug size={17} strokeWidth={1.7} />
                      ) : (
                        <Globe size={17} strokeWidth={1.7} />
                      )}
                    </span>
                    <Box miw={0} flex={1}>
                      <div className={styles.rowTitleGroup}>
                        <span className={styles.rowTitle}>{t(svc.name)}</span>
                        <span className={styles.rowProvider}>{t(svc.protocol)}</span>
                      </div>
                      <div className={styles.rowMeta}>{t(svc.description)}</div>
                    </Box>
                  </div>
                  <div className={styles.rowActions}>
                    {enterprise || isAdmin ? (
                      <Button
                        size="compact-xs"
                        variant="default"
                        onClick={() => {
                          setCatalog((prev) =>
                            prev.map((item) =>
                              item.id === svc.id
                                ? {
                                    ...item,
                                    authorized: true,
                                    enabled: true,
                                    requestStatus: 'approved',
                                  }
                                : item
                            )
                          );
                          notifications.show({
                            message: t('已授权开放「{value0}」', { value0: svc.name }),
                          });
                        }}
                      >
                        {t('一键授权')}
                      </Button>
                    ) : (
                      <>
                        {svc.selfConfigurable && (
                          <Button
                            size="compact-xs"
                            variant="default"
                            onClick={() => {
                              setConfigService(svc);
                              setServiceEndpointDraft(svc.endpoint);
                              setServiceEnvDraft('');
                            }}
                          >
                            {t('配置接入')}
                          </Button>
                        )}
                        {svc.requestStatus === 'pending' ? (
                          <Badge size="xs" variant="light" color="orange">
                            {t('审批中')}
                          </Badge>
                        ) : (
                          <Button
                            size="compact-xs"
                            variant="subtle"
                            onClick={() => void requestServiceAccess(svc)}
                          >
                            {t('申请使用')}
                          </Button>
                        )}
                      </>
                    )}
                  </div>
                </div>
              ))}
            </div>
          </section>
        </Stack>
      )}

      {/* Add / Edit Model Modal */}
      <ModelSetupModal
        addOpen={addOpen}
        setAddOpen={setAddOpen}
        modelForm={modelForm}
        saveModelsFromModal={saveModelsFromModal}
        providerMenuOpen={providerMenuOpen}
        setProviderMenuOpen={setProviderMenuOpen}
        selectProvider={selectProvider}
        setModelForm={setModelForm}
        testingConn={testingConn}
        handleTestModelConnection={handleTestModelConnection}
        fetchingModels={fetchingModels}
        handleFetchModels={handleFetchModels}
      />

      {/* Self-service catalog config modal */}
      <Modal
        opened={Boolean(configService)}
        onClose={() => setConfigService(null)}
        title={t('配置接入 · {value0}', { value0: configService?.name ?? '' })}
        centered
      >
        {configService && (
          <Stack gap="md">
            <TextInput
              label={t('服务接入地址 (Endpoint)')}
              required
              value={serviceEndpointDraft}
              onChange={(event) => setServiceEndpointDraft(event.currentTarget.value)}
            />
            <TextInput
              label={t('认证凭据 / Token 变量名')}
              placeholder={t('例如：FEISHU_MCP_TOKEN')}
              value={serviceEnvDraft}
              onChange={(event) => setServiceEnvDraft(event.currentTarget.value)}
            />
            <Group justify="flex-end">
              <Button variant="default" onClick={() => setConfigService(null)}>
                {t('取消')}
              </Button>
              <Button
                onClick={() => {
                  setCatalog((prev) =>
                    prev.map((item) =>
                      item.id === configService.id
                        ? {
                            ...item,
                            endpoint: serviceEndpointDraft.trim() || item.endpoint,
                            authorized: true,
                            enabled: true,
                            requestStatus: 'approved',
                          }
                        : item
                    )
                  );
                  notifications.show({
                    message: t('已接入「{value0}」', { value0: configService.name }),
                  });
                  setConfigService(null);
                }}
              >
                {t('确认接入')}
              </Button>
            </Group>
          </Stack>
        )}
      </Modal>
    </Stack>
  );
}
