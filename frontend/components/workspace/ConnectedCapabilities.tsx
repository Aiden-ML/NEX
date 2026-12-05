'use client';

import { useId, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { AppButton as Button } from '@/components/ui/AppButton';
import { AppInput as Input, AppTextarea as Textarea } from '@/components/ui/AppField';
import { Group, Stack, Text } from '@/components/ui/AppLayout';
import { Alert, Paper } from '@/components/ui/AppSurface';
import { describeBackendError } from '@/lib/backend';
import { useUiText } from '@/lib/ui-text';
import { useBackendQuery } from '@/lib/use-backend-query';
import { useBackend } from '../platform/BackendProvider';

const catalogPath = '/v1/capabilities';
const capabilityLabels: Record<string, string> = {
  rag_search: '知识库检索',
  list_data_resources: '可用数据库与指标',
  query_database: '数据库只读查询',
  query_semantic_model: '业务指标聚合',
  deep_search: '深度搜索',
  research: '专题调研',
  industry_research: '行业调研',
  annual_report_analysis: '年报分析',
  competitor_analysis: '竞品分析',
  financial_analysis: '财务分析',
  equity_research_report: '股票研究报告',
  valuation_analysis: '估值分析',
  peer_comparison: '同行财务比较',
  earnings_analysis: '业绩分析',
  investment_committee_memo: '投资委员会备忘录',
  buyout_analysis: '收购分析',
  dividend_valuation: '股息估值',
  decision_support: '有据决策支持',
};
const argumentLabels: Record<string, string> = {
  query: '检索问题',
  limit: '结果条数',
  scope: '资料范围',
  topic: '调研主题',
  questions: '重点问题',
  industry: '行业',
  region: '地区',
  period: '期间',
  focus: '调研重点',
  company: '公司',
  year: '报告年度',
  record_ids: '资料记录 ID',
  competitors: '竞品',
  dimensions: '比较维度',
  ticker: '证券代码',
  analysis: '分析方法',
  market: '市场',
  report_date: '财报日期',
  include_market_data: '包含市场数据',
  market_date: '市场数据日期',
  peers: '同行证券代码',
  source_id: '数据源',
  model_id: '语义模型',
  filters: '筛选条件',
  refresh: '强制重新计算',
  document_version_id: '已发布报表或年报',
  document_version_ids: '已发布依据文档',
  options: '可选方案',
  constraints: '决策约束',
};
const optionLabels: Record<string, string> = {
  all: '内部资料和网页',
  internal: '内部资料',
  web: '网页',
  auto: '自动',
  CN: '中国 A 股',
  US: '美股',
  financial_statements: '财务三表',
  true: '是',
  false: '否',
};

type FieldSchema = {
  type?: string;
  title?: string;
  description?: string;
  default?: string | number | boolean | string[] | null;
  enum?: string[];
  format?: string;
  anyOf?: FieldSchema[];
  items?: FieldSchema;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  minItems?: number;
  maxItems?: number;
  additionalProperties?: FieldSchema | boolean;
  propertyNames?: FieldSchema;
  maxProperties?: number;
};
type Capability = {
  name: string;
  description: string;
  input_schema: { properties: Record<string, FieldSchema>; required?: string[] };
};
type ArgumentField = FieldSchema & { name: string; label: string; required: boolean };
type Argument = string | number | boolean | string[] | Record<string, string>;
type Execution = {
  run_id: string;
  output: {
    status: 'success' | 'partial';
    summary: string;
    warnings: string[];
    evidence: { id: string; title: string; content: string; source_url: string | null }[];
    structured_data: Record<string, unknown>;
  };
  trace: { latency_ms: number | null };
};

/** Invoke a catalog entry with its published fields using the signed-in backend session. */
export function ConnectedCapabilities() {
  const t = useUiText();
  const { api } = useBackend();
  const catalog = useBackendQuery<Capability[]>(api ? catalogPath : null);
  const titleId = useId();
  const [selectedName, setSelectedName] = useState('');
  const [result, setResult] = useState<Execution>();
  const [error, setError] = useState('');
  const [running, setRunning] = useState(false);
  const inFlight = useRef(false);
  const capabilities = catalog.data?.filter(({ name }) => /^[a-z][a-z0-9_-]*$/.test(name)) ?? [];
  const selected = capabilities.find(({ name }) => name === selectedName) ?? capabilities[0];
  const sources = useBackendQuery<{ id: string; name: string; kind: string }[]>(
    api && selected?.name === 'query_database' ? '/v1/data/sources' : null
  );
  const models = useBackendQuery<{ id: string; enabled: boolean; definition: { name: string } }[]>(
    api && selected?.name === 'query_semantic_model' ? '/v1/data/semantic-models' : null
  );
  const usesDocuments = Boolean(
    selected?.input_schema.properties.document_version_id ||
    selected?.input_schema.properties.document_version_ids
  );
  const documents = useBackendQuery<{
    items: { id: string; name: string; version: number; status: string }[];
    next_after_key: string | null;
  }>(api && usesDocuments ? '/v1/data/documents?status=published&limit=50' : null);
  const resourceQuery = usesDocuments
    ? documents
    : selected?.name === 'query_database'
      ? sources
      : selected?.name === 'query_semantic_model'
        ? models
        : null;
  const resourceOptions = usesDocuments
    ? (documents.data?.items ?? [])
        .filter((item) => item.status === 'published')
        .map((item) => ({ value: item.id, label: `${item.name} · v${item.version}` }))
    : selected?.name === 'query_database'
      ? (sources.data ?? [])
          .filter((source) => source.kind === 'database')
          .map((source) => ({ value: source.id, label: source.name }))
      : (models.data ?? [])
          .filter((model) => model.enabled)
          .map((model) => ({ value: model.id, label: model.definition.name }));
  const fields = selected ? getFields(selected.input_schema) : [];
  const unsupported = fields.some(
    ({ type, items }) =>
      !['string', 'integer', 'number', 'boolean', 'array', 'object'].includes(type ?? '') ||
      (type === 'array' && items?.type !== 'string')
  );
  const unsupportedObjects = fields.some(
    (field) =>
      field.type === 'object' &&
      (typeof field.additionalProperties !== 'object' ||
        field.additionalProperties.type !== 'string')
  );

  async function execute(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (
      !api ||
      !selected ||
      unsupported ||
      unsupportedObjects ||
      resourceQuery?.loading ||
      resourceQuery?.error ||
      inFlight.current
    ) {
      return;
    }
    const form = new FormData(event.currentTarget);
    const entries: [string, Argument][] = [];
    setResult(undefined);
    setError('');
    for (const field of fields) {
      const raw = (
        field.type === 'array'
          ? form.getAll(field.name).join('\n')
          : String(form.get(field.name) ?? '')
      ).trim();
      if (!raw) {
        if (field.required) {
          setError(t('请填写{value0}。', { value0: t(field.label) }));
          return;
        }
        continue;
      }
      const value = parseArgument(field, raw);
      if (value === undefined) {
        setError(t('请检查{value0}的格式或数量。', { value0: t(field.label) }));
        return;
      }
      entries.push([field.name, value]);
    }
    inFlight.current = true;
    setRunning(true);
    try {
      setResult(
        await api.post<Execution>(`${catalogPath}/${encodeURIComponent(selected.name)}/execute`, {
          arguments: Object.fromEntries(entries),
        })
      );
    } catch (failure) {
      setError(describeBackendError(failure));
    } finally {
      inFlight.current = false;
      setRunning(false);
    }
  }

  if (!api) {
    return null;
  }

  return (
    <Paper component="section" aria-labelledby={titleId} withBorder p="lg" mb="lg">
      <Stack gap="md">
        <Text component="h2" id={titleId} size="lg" fw={600}>
          {t('业务能力')}
        </Text>
        {catalog.loading && <Text role="status">{t('正在加载业务能力…')}</Text>}
        {catalog.error && (
          <Alert title={t('业务能力加载失败')} color="red">
            <Group justify="space-between">
              <span>{t(catalog.error)}</span>
              <Button variant="default" onClick={catalog.reload}>
                {t('重试加载')}
              </Button>
            </Group>
          </Alert>
        )}
        {catalog.data && !selected && <Text c="dimmed">{t('当前后端没有已注册的业务能力。')}</Text>}
        {selected && (
          <>
            <CapabilitySelect
              label={t('选择业务能力')}
              value={selected.name}
              disabled={running}
              options={capabilities.map(({ name }) => ({
                value: name,
                label: t(capabilityLabels[name] ?? name),
              }))}
              onChange={(name) => {
                setSelectedName(name);
                setResult(undefined);
                setError('');
              }}
            />
            <Text size="sm" c="dimmed">
              {t(selected.description)}
            </Text>
            {resourceQuery?.error && (
              <Alert title={t('可用资源读取失败')} color="red">
                {t(resourceQuery.error)}
                <Button variant="subtle" onClick={resourceQuery.reload}>
                  {t('重新读取资源')}
                </Button>
              </Alert>
            )}
            {unsupported || unsupportedObjects ? (
              <Alert title={t('当前界面无法填写此能力的参数')} color="gray" />
            ) : (
              <form key={selected.name} onSubmit={execute}>
                <fieldset
                  disabled={running || resourceQuery?.loading || !!resourceQuery?.error}
                  className="min-w-0"
                >
                  <Stack gap="sm">
                    {fields.map((field) => (
                      <CapabilityField
                        key={field.name}
                        field={field}
                        resourceOptions={
                          resourceQuery &&
                          [
                            'source_id',
                            'model_id',
                            'document_version_id',
                            'document_version_ids',
                          ].includes(field.name)
                            ? resourceOptions
                            : undefined
                        }
                      />
                    ))}
                    <Group>
                      <Button type="submit" loading={running}>
                        {running ? t('执行中…') : t('执行能力')}
                      </Button>
                    </Group>
                  </Stack>
                </fieldset>
              </form>
            )}
            {error && (
              <Alert title={t('业务能力执行失败')} color="red">
                {t(error)}
              </Alert>
            )}
            {result && <CapabilityResult result={result} />}
          </>
        )}
      </Stack>
    </Paper>
  );
}

function getFields(schema: Capability['input_schema']): ArgumentField[] {
  return Object.entries(schema.properties).map(([name, field]) => ({
    ...field,
    // Pydantic wraps optional dates and lists in a union with null.
    ...field.anyOf?.find((variant) => variant.type !== 'null'),
    name,
    label: argumentLabels[name] ?? field.title ?? name,
    required: schema.required?.includes(name) ?? false,
  }));
}

function parseArgument(field: ArgumentField, raw: string): Argument | undefined {
  if (field.type === 'object') {
    try {
      const value: unknown = JSON.parse(raw);
      if (!value || typeof value !== 'object' || Array.isArray(value)) {
        return undefined;
      }
      const entries = Object.entries(value);
      const values =
        typeof field.additionalProperties === 'object' ? field.additionalProperties : undefined;
      return entries.length <= (field.maxProperties ?? Infinity) &&
        entries.every(
          ([key, item]) =>
            key.length >= (field.propertyNames?.minLength ?? 0) &&
            key.length <= (field.propertyNames?.maxLength ?? Infinity) &&
            typeof item === 'string' &&
            item.length <= (values?.maxLength ?? Infinity)
        )
        ? (value as Record<string, string>)
        : undefined;
    } catch {
      return undefined;
    }
  }
  if (field.type === 'array') {
    const values = raw
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    return values.length >= (field.minItems ?? 1) && values.length <= (field.maxItems ?? Infinity)
      ? values
      : undefined;
  }
  if (field.type === 'integer' || field.type === 'number') {
    const value = Number(raw);
    return Number.isFinite(value) && (field.type !== 'integer' || Number.isSafeInteger(value))
      ? value
      : undefined;
  }
  if (field.type === 'boolean') {
    return raw === 'true';
  }
  return raw;
}

function CapabilityField({
  field,
  resourceOptions,
}: {
  field: ArgumentField;
  resourceOptions?: { value: string; label: string }[];
}) {
  const t = useUiText();
  const { label, name, required, description } = field;
  const props = {
    label: t(label),
    name,
    required,
    description: description ? t(description) : undefined,
  };
  const defaultValue = field.default == null ? '' : String(field.default);
  const options = field.enum ?? (field.type === 'boolean' ? ['true', 'false'] : undefined);
  if (resourceOptions) {
    return (
      <CapabilitySelect
        {...props}
        description={
          ['document_version_id', 'document_version_ids'].includes(name)
            ? t('仅列出当前账号可访问的前 50 项已发布文档。多项选择可按住 Ctrl 或 Command。')
            : resourceOptions.length
              ? t('仅显示当前账号可访问的资源。')
              : t('当前没有可访问的资源。')
        }
        defaultValue={field.type === 'array' ? [] : ''}
        multiple={field.type === 'array'}
        size={field.type === 'array' ? Math.min(6, Math.max(2, resourceOptions.length)) : undefined}
        options={resourceOptions}
      />
    );
  }
  if (field.type === 'object') {
    return (
      <Textarea
        {...props}
        description={t('填写精确匹配条件，例如 {"department":"finance"}；留空读取允许范围。')}
        minRows={2}
        placeholder='{"department":"finance"}'
      />
    );
  }
  if (options) {
    return (
      <CapabilitySelect
        {...props}
        defaultValue={defaultValue}
        options={options.map((value) => ({
          value,
          label: t(optionLabels[value] ?? capabilityLabels[value] ?? value),
        }))}
      />
    );
  }
  if (field.type === 'array') {
    return (
      <Textarea
        {...props}
        description={[description ? t(description) : '', t('每行填写一项。')]
          .filter(Boolean)
          .join(' ')}
        minRows={3}
        defaultValue={Array.isArray(field.default) ? field.default.join('\n') : ''}
      />
    );
  }
  if (field.type === 'integer' || field.type === 'number') {
    return (
      <Input
        {...props}
        type="number"
        step={field.type === 'integer' ? 1 : 'any'}
        min={field.minimum}
        max={field.maximum}
        defaultValue={defaultValue}
      />
    );
  }
  if (name === 'query' || name === 'topic') {
    return <Textarea {...props} minRows={3} maxLength={field.maxLength} />;
  }
  return (
    <Input
      {...props}
      type={field.format === 'date' ? 'date' : 'text'}
      minLength={field.minLength}
      maxLength={field.maxLength}
      defaultValue={defaultValue}
    />
  );
}

function CapabilitySelect({
  label,
  description,
  options,
  onChange,
  ...props
}: {
  label: string;
  description?: string;
  options: { value: string; label: string }[];
  name?: string;
  required?: boolean;
  disabled?: boolean;
  value?: string;
  defaultValue?: string | string[];
  multiple?: boolean;
  size?: number;
  onChange?: (value: string) => void;
}) {
  const t = useUiText();
  const id = useId();
  return (
    <div className="nex-field">
      <label htmlFor={id} className="nex-field-label">
        {label}
      </label>
      {description && (
        <div id={`${id}-description`} className="nex-field-description">
          {description}
        </div>
      )}
      <select
        {...props}
        id={id}
        className="nex-input w-full"
        aria-describedby={description ? `${id}-description` : undefined}
        onChange={onChange ? (event) => onChange(event.currentTarget.value) : undefined}
      >
        {props.defaultValue === '' && <option value="">{t('请选择')}</option>}
        {options.map(({ value, label }) => (
          <option value={value} key={value}>
            {label}
          </option>
        ))}
      </select>
    </div>
  );
}

function EvidenceTitle({ url, children }: { url: string | null; children: ReactNode }) {
  const parsed = url ? URL.parse(url) : null;
  if (
    !parsed ||
    !['http:', 'https:'].includes(parsed.protocol) ||
    parsed.username ||
    parsed.password
  ) {
    return <strong>{children}</strong>;
  }
  return (
    <a href={parsed.href} target="_blank" rel="noreferrer" className="underline">
      {children}
    </a>
  );
}

function CapabilityResult({ result }: { result: Execution }) {
  const t = useUiText();
  const { output, run_id: runId, trace } = result;
  return (
    <Stack aria-label={t('业务能力结果')} gap="sm">
      <Text role="status" fw={600}>
        {output.status === 'partial' ? t('结果不完整') : t('执行完成')}
      </Text>
      <Text size="xs" c="dimmed" className="[overflow-wrap:anywhere]">
        {t('执行编号')} {runId}
        {trace.latency_ms != null &&
          t(' · {value0} 秒', { value0: (trace.latency_ms / 1000).toFixed(2) })}
      </Text>
      {output.summary && (
        <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{output.summary}</p>
      )}
      {output.warnings.length > 0 && (
        <Alert title={t('执行提示')} color="gray">
          <ul className="list-disc pl-5">
            {output.warnings.map((warning, index) => (
              <li key={index}>{warning}</li>
            ))}
          </ul>
        </Alert>
      )}
      {output.evidence.length > 0 && (
        <Stack gap="xs">
          <Text component="h3" fw={600}>
            {t('来源与证据')}
          </Text>
          <ol className="list-decimal space-y-3 pl-5 [overflow-wrap:anywhere]">
            {output.evidence.map((item, index) => (
              <li key={`${item.id}-${index}`}>
                <EvidenceTitle url={item.source_url}>{item.title || item.id}</EvidenceTitle>
                <p className="whitespace-pre-wrap text-sm">{item.content}</p>
              </li>
            ))}
          </ol>
        </Stack>
      )}
      {Object.keys(output.structured_data).length > 0 && (
        <details className="min-w-0">
          <summary className="cursor-pointer font-medium">{t('结构化数据')}</summary>
          <pre className="mt-2 max-h-96 overflow-auto rounded-md bg-muted p-3 text-xs">
            {JSON.stringify(output.structured_data, null, 2)}
          </pre>
        </details>
      )}
    </Stack>
  );
}
