/** Browser client for the same-origin NEX connection. Credentials stay in the session cookie. */

export type BackendSession = {
  tenant_id: string;
  user_id: string;
  organization_slug?: string | null;
  username?: string | null;
  role: 'admin' | 'member';
  agent_available: boolean;
  model_id: string | null;
  long_horizon_available: boolean;
  capabilities: string[];
};

class BackendError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly requestId?: string
  ) {
    super(message);
  }
}

export class ClientValidationError extends Error {}

export function describeBackendError(error: unknown, overrides?: Partial<Record<number, string>>) {
  if (error instanceof ClientValidationError) {
    return error.message;
  }
  if (!(error instanceof BackendError)) {
    return '无法连接 NEX，请检查连接后重试。';
  }
  const messages: Record<number, string> = {
    401: '登录已失效或凭据无效，请重新登录。',
    403: '当前账号没有执行此操作的权限。',
    404: '记录不存在、已移除或当前账号无权访问。',
    409: '记录状态已变化，请刷新后重试。',
    413: '文件超过上传大小限制。',
    429: '操作过于频繁，请稍后重试。',
  };
  const message = overrides?.[error.status] ?? messages[error.status] ?? error.message;
  return error.requestId ? `${message}（请求编号 ${error.requestId}）` : message;
}

export const requestHeader = 'x-nex-rag-request';
export const sessionVersionHeader = 'x-nex-session-version';
export const accountNamePattern = String.raw`[A-Za-z0-9][A-Za-z0-9_.@\-]*`;

export type SignInRequest =
  | { token: string }
  | { action: 'login'; organization: string; username: string; password: string }
  | {
      action: 'register';
      organization: string;
      organization_name: string;
      username: string;
      password: string;
    };

async function fetchResponse(url: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  headers.set(requestHeader, '1');
  const response = await fetch(url, { ...init, headers, cache: 'no-store' });
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    const detail = Array.isArray(payload?.detail)
      ? payload.detail
          .map(
            (error: { loc?: string[]; msg?: string }) =>
              `${error.loc?.slice(1).join('.') || '字段'}: ${error.msg || '无效'}`
          )
          .join('；')
      : payload?.detail;
    throw new BackendError(
      response.status,
      payload?.error || detail || '后端提交失败，请稍后重试。',
      payload?.request_id || response.headers.get('x-request-id') || undefined
    );
  }
  return response;
}

async function responseJson<T>(response: Response): Promise<T> {
  if (response.status === 204) {
    return undefined as T;
  }
  return (await response.json()) as T;
}

export async function browserRequest<T>(url: string, init?: RequestInit): Promise<T> {
  return responseJson<T>(await fetchResponse(url, init));
}

function jsonRequest(method: 'POST' | 'PUT' | 'PATCH', body: unknown): RequestInit {
  return { method, headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

/** Bind business requests to the workbench session and report session loss or replacement. */
export function createBackendApi(version?: string, onSessionChange?: () => void) {
  async function request(path: string, init?: RequestInit) {
    const headers = new Headers(init?.headers);
    if (version) {
      headers.set(sessionVersionHeader, version);
    }
    try {
      return await fetchResponse(`/api/nex-backend${path}`, { ...init, headers });
    } catch (error) {
      if (error instanceof BackendError && (error.status === 401 || error.status === 412)) {
        onSessionChange?.();
      }
      throw error;
    }
  }

  async function backendRequest<T>(path: string, init?: RequestInit) {
    return responseJson<T>(await request(path, init));
  }

  return {
    request: backendRequest,
    get: <T>(path: string) => backendRequest<T>(path),
    post: <T>(path: string, json: unknown) => backendRequest<T>(path, jsonRequest('POST', json)),
    put: <T>(path: string, json: unknown) => backendRequest<T>(path, jsonRequest('PUT', json)),
    patch: <T>(path: string, json: unknown) => backendRequest<T>(path, jsonRequest('PATCH', json)),
    delete: (path: string) => backendRequest<void>(path, { method: 'DELETE' }),
    download: async (path: string) => (await request(path)).blob(),
  };
}

export const backendApi = createBackendApi();
