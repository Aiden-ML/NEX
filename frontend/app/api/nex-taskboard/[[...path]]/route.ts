import type { NextRequest } from 'next/server';
import { backendCookie, backendFailure, backendOrigin, forwardBackend } from '@/lib/backend-server';

/** Host the original board under the logged-in NEX origin; its API is scoped by the backend. */
async function proxy(
  request: NextRequest,
  context: RouteContext<'/api/nex-taskboard/[[...path]]'>
) {
  const { path = [] } = await context.params;
  if (path.some((part) => !/^[A-Za-z0-9_.@+-]+$/.test(part) || part === '.' || part === '..')) {
    return backendFailure(404, '看板接口路径无效。');
  }
  const token = request.cookies.get(backendCookie)?.value;
  if (!token) {
    return backendFailure(401, '请先登录 NEX。');
  }
  const site = request.headers.get('sec-fetch-site');
  const originHeader = request.headers.get('origin');
  if (
    (site && site !== 'same-origin') ||
    (originHeader !== null && URL.parse(originHeader)?.host !== request.headers.get('host'))
  ) {
    return backendFailure(403, '看板请求来源无效。');
  }
  if (!['GET', 'HEAD'].includes(request.method) && !originHeader) {
    return backendFailure(403, '看板写入请求需要同源页面。');
  }
  const origin = backendOrigin();
  if (!origin) {
    return backendFailure(503, '后端尚未连接。');
  }
  const headers = new Headers();
  for (const key of ['content-type', 'x-taskboard-filename', 'x-taskboard-attachment-kind']) {
    const value = request.headers.get(key);
    if (value) {
      headers.set(key, value);
    }
  }
  const upstream = await forwardBackend(
    origin,
    `/v1/workspace/taskboard/bridge/${path.map(encodeURIComponent).join('/')}${request.nextUrl.search}`,
    token,
    { method: request.method, headers, body: request.body, signal: request.signal }
  );
  const responseHeaders = new Headers({
    'Cache-Control': 'private, no-store',
    'X-Content-Type-Options': 'nosniff',
  });
  for (const key of [
    'content-type',
    'content-disposition',
    'content-security-policy',
    'x-request-id',
  ]) {
    const value = upstream.headers.get(key);
    if (value) {
      responseHeaders.set(key, value);
    }
  }
  let body: BodyInit | null =
    upstream.status === 204 || request.method === 'HEAD' ? null : upstream.body;
  if (body !== null && upstream.ok && upstream.headers.get('content-type')?.includes('text/html')) {
    // The original board reads host options from document.baseURI, including locale and project.
    const baseHref = `/api/nex-taskboard/${request.nextUrl.search}`
      .replaceAll('&', '&amp;')
      .replaceAll('"', '&quot;');
    body = (await upstream.text()).replace(
      '<head>',
      `<head><base href="${baseHref}" /><style>.project-automation-trigger{display:none!important}</style>`
    );
  }
  return new Response(body, { status: upstream.status, headers: responseHeaders });
}

export {
  proxy as GET,
  proxy as HEAD,
  proxy as POST,
  proxy as PUT,
  proxy as PATCH,
  proxy as DELETE,
};
