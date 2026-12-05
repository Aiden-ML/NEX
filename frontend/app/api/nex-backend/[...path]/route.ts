import type { NextRequest } from 'next/server';
import { sessionVersionHeader } from '@/lib/backend';
import {
  backendCookie,
  backendFailure,
  backendOrigin,
  forwardBackend,
  isWorkbenchRequest,
  sessionVersion,
} from '@/lib/backend-server';

const families = new Set(['workspace', 'data', 'evaluations', 'agent', 'capabilities']);

async function proxy(request: NextRequest, context: RouteContext<'/api/nex-backend/[...path]'>) {
  const { path } = await context.params;
  if (
    path[0] !== 'v1' ||
    !families.has(path[1]) ||
    path.some(
      (segment) => !/^[\p{L}\p{N}_.@:|+-]+$/u.test(segment) || segment === '.' || segment === '..'
    )
  ) {
    return backendFailure(404, '接口路径无效。');
  }
  if (!isWorkbenchRequest(request)) {
    return backendFailure(403, '请求来源无效。');
  }
  const token = request.cookies.get(backendCookie)?.value;
  if (!token) {
    return backendFailure(401, '需要登录。');
  }
  if (request.headers.get(sessionVersionHeader) !== sessionVersion(token)) {
    return backendFailure(412, '浏览器会话已切换，请重新确认当前账号。');
  }
  try {
    const origin = backendOrigin();
    if (!origin) {
      return backendFailure(503, '部署尚未配置后端连接。');
    }
    const headers = new Headers();
    const contentType = request.headers.get('content-type');
    if (contentType) {
      headers.set('Content-Type', contentType);
    }
    const upstream = await forwardBackend(
      origin,
      `/${path.map(encodeURIComponent).join('/')}${request.nextUrl.search}`,
      token,
      { method: request.method, headers, body: request.body, signal: request.signal }
    );
    const resultHeaders = new Headers({
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
    });
    for (const key of ['content-type', 'content-disposition', 'x-request-id']) {
      const value = upstream.headers.get(key);
      if (value) {
        resultHeaders.set(key, value);
      }
    }
    return new Response(upstream.status === 204 ? null : upstream.body, {
      status: upstream.status,
      headers: resultHeaders,
    });
  } catch {
    return backendFailure(502, '后端请求转发失败。');
  }
}

export { proxy as GET, proxy as POST, proxy as PUT, proxy as PATCH, proxy as DELETE };
