import { z } from 'zod';
import { canEditResource, type PlatformState, type Resource } from './platform';

const variableName = z.string().regex(/^[A-Za-z_][A-Za-z0-9_]*$/);
const serverSchema = z.strictObject({
  description: z.string().optional(),
  transport: z.enum(['http', 'streamable-http', 'stdio', 'sse']).optional(),
  type: z.enum(['http', 'streamable-http', 'stdio', 'sse']).optional(),
  url: z.string().trim().min(1).optional(),
  command: z.string().trim().min(1).optional(),
  args: z.array(z.string()).optional(),
  cwd: z.string().optional(),
  env: z.record(variableName, z.string()).optional(),
  headers: z.strictObject({ Authorization: z.string() }).optional(),
  env_from: z.array(variableName).optional(),
  optional_env_from: z.array(variableName).optional(),
  bearer_token_env: variableName.optional(),
  headers_from: z.record(z.string(), variableName).optional(),
  allow_tools: z.array(z.string().min(1)).optional(),
  read_only_tools: z.array(z.string().min(1).max(160)).max(100).optional(),
  timeout: z.number().positive().optional(),
});

type Server = z.infer<typeof serverSchema>;
type NamedServer = { name: string; config: Server };

/** Read the Vera-style JSON document without resolving environment variables or connecting. */
export function parseMcpConfig(source: string): NamedServer[] {
  let document: unknown;
  try {
    document = JSON.parse(source);
  } catch {
    throw new Error('JSON 格式有误，请检查括号、逗号和引号。');
  }
  const shape = z.object({ mcpServers: z.record(z.string(), z.unknown()) }).safeParse(document);
  if (!shape.success || !Object.keys(shape.data.mcpServers).length) {
    throw new Error('请在 mcpServers 下至少填写一个服务。');
  }
  return Object.entries(shape.data.mcpServers).map(([key, input]) => {
    const name = key.trim();
    if (!name) {
      throw new Error('服务名称不能为空。');
    }
    const result = serverSchema.safeParse(input);
    if (!result.success) {
      throw new Error(`服务「${name}」含无效字段。认证请填写环境变量名。`);
    }
    const { type, transport, env, headers, ...fields } = result.data;
    const allowedTools = fields.allow_tools;
    if (allowedTools && fields.read_only_tools?.some((name) => !allowedTools.includes(name))) {
      throw new Error(`服务「${name}」的 read_only_tools 必须包含在 allow_tools 中。`);
    }
    if (env) {
      if (Object.entries(env).some(([name, value]) => value !== `\${${name}}`)) {
        throw new Error(`服务「${name}」的 env 值需要引用同名环境变量。`);
      }
      fields.env_from = [...new Set([...(fields.env_from ?? []), ...Object.keys(env)])];
    }
    if (headers) {
      const token = /^Bearer \$\{([A-Za-z_][A-Za-z0-9_]*)\}$/.exec(headers.Authorization);
      if (!token || fields.bearer_token_env) {
        throw new Error(`服务「${name}」的 Authorization 需要引用单一环境变量。`);
      }
      fields.bearer_token_env = token[1];
    }
    const normalize = (mode: Server['transport']) => (mode === 'streamable-http' ? 'http' : mode);
    const mode = normalize(transport ?? type) ?? (fields.command ? 'stdio' : 'http');
    if (
      (type && transport && normalize(type) !== normalize(transport)) ||
      (mode === 'stdio' ? !fields.command || fields.url : !fields.url || fields.command)
    ) {
      throw new Error(`服务「${name}」需要与传输方式匹配的 url 或 command。`);
    }
    if (fields.url) {
      const endpoint = URL.parse(fields.url);
      if (
        !endpoint ||
        !['http:', 'https:'].includes(endpoint.protocol) ||
        endpoint.username ||
        endpoint.password
      ) {
        throw new Error(`服务「${name}」需要不含账号密码的 HTTP 或 HTTPS 地址。`);
      }
      if (
        fields.args?.length ||
        fields.cwd !== undefined ||
        fields.env_from?.length ||
        fields.optional_env_from?.length
      ) {
        throw new Error(`服务「${name}」的进程参数只适用于 stdio。`);
      }
    } else if (fields.bearer_token_env || Object.keys(fields.headers_from ?? {}).length) {
      throw new Error(`服务「${name}」的请求头只适用于远程连接。`);
    }
    return { name, config: { ...fields, transport: mode } };
  });
}

/** Wrap an existing single-service record for editing. Malformed JSON stays visible for repair. */
export function mcpConfigDocument(resource: Resource): string {
  try {
    const config = resource.content.trim()
      ? JSON.parse(resource.content)
      : { url: resource.endpoint };
    if (!config || typeof config !== 'object' || Array.isArray(config)) {
      return resource.content;
    }
    const entry = resource.description ? { ...config, description: resource.description } : config;
    return JSON.stringify({ mcpServers: { [resource.name]: entry } }, null, 2);
  } catch {
    return resource.content;
  }
}

/** Stage every service before saving so a conflict cannot leave a partially imported configuration. */
export function saveMcpConfig(
  state: PlatformState,
  servers: NamedServer[],
  originalId?: string
): PlatformState {
  const original = state.resources.find((item) => item.id === originalId);
  if (
    originalId &&
    (!original ||
      original.section !== 'tools' ||
      original.kind !== 'MCP' ||
      !canEditResource(state, original))
  ) {
    throw new Error('此 MCP 服务已移除或当前无法编辑。');
  }
  if (original && servers.length !== 1) {
    throw new Error('编辑时请保留一个服务。批量导入请使用添加入口。');
  }
  const names = new Set(
    state.resources
      .filter((item) => item.section === 'tools' && item.kind === 'MCP' && item.id !== originalId)
      .map((item) => item.name.toLocaleLowerCase())
  );
  const records = servers.map(({ name, config }): Resource => {
    const key = name.toLocaleLowerCase();
    if (names.has(key)) {
      throw new Error(`MCP 服务「${name}」已存在。`);
    }
    names.add(key);
    const { description, ...connection } = config;
    return {
      ...original,
      id: original?.id ?? crypto.randomUUID(),
      name,
      section: 'tools',
      kind: 'MCP',
      description: description ?? '',
      scope: original?.scope ?? 'personal',
      tags: original?.tags ?? ['MCP'],
      files: original?.files ?? [],
      updatedAt: new Date().toISOString(),
      endpoint: config.url ?? '',
      content: JSON.stringify(connection, null, 2),
    };
  });
  return {
    ...state,
    resources: original
      ? state.resources.map((item) => (item.id === original.id ? records[0] : item))
      : [...state.resources, ...records],
  };
}
