import { NextResponse, type NextRequest } from 'next/server';
import { sessionVersionHeader } from '@/lib/backend';
import {
  backendCookie,
  backendFailure,
  backendOrigin,
  forwardBackend,
  isWorkbenchRequest,
  sessionVersion,
} from '@/lib/backend-server';

const noStore = { 'Cache-Control': 'no-store' };
const maxSignInBytes = 8 * 1024;

/** Apply the login payload budget while reading the stream, before parsing credentials. */
async function readSignInBody(request: NextRequest) {
  const reader = request.body?.getReader();
  if (!reader) {
    return { payload: null, tooLarge: false };
  }
  const decoder = new TextDecoder();
  let bytes = 0;
  let text = '';
  try {
    for (let chunk = await reader.read(); !chunk.done; chunk = await reader.read()) {
      bytes += chunk.value.byteLength;
      if (bytes > maxSignInBytes) {
        void reader.cancel().catch(() => {});
        return { payload: null, tooLarge: true };
      }
      text += decoder.decode(chunk.value, { stream: true });
    }
    return { payload: JSON.parse(text + decoder.decode()), tooLarge: false };
  } catch {
    return { payload: null, tooLarge: false };
  } finally {
    reader.releaseLock();
  }
}

function isSecureRequest(request: NextRequest) {
  const forwardedProto = request.headers.get('x-forwarded-proto')?.split(',')[0]?.trim();
  return request.nextUrl.protocol === 'https:' || forwardedProto === 'https';
}

export async function GET(request: NextRequest) {
  try {
    const origin = backendOrigin();
    const token = request.cookies.get(backendCookie)?.value;
    if (!origin || !token) {
      return Response.json({ configured: Boolean(origin), session: null }, { headers: noStore });
    }
    const session = await forwardBackend(origin, '/v1/session', token);
    if (session.status === 401) {
      return Response.json({ configured: true, session: null }, { headers: noStore });
    }
    if (!session.ok) {
      return backendFailure(502, '无法校验后端会话。');
    }
    return Response.json(
      { configured: true, session: await session.json(), sessionVersion: sessionVersion(token) },
      { headers: noStore }
    );
  } catch {
    return backendFailure(502, '后端连接配置无效。');
  }
}

export async function POST(request: NextRequest) {
  if (!isWorkbenchRequest(request)) {
    return backendFailure(403, '请求来源无效。');
  }
  const { payload, tooLarge } = await readSignInBody(request);
  if (tooLarge) {
    return backendFailure(413, '登录请求超过 8 KiB。');
  }
  try {
    const origin = backendOrigin();
    if (!origin) {
      return backendFailure(503, '部署尚未配置后端连接。');
    }
    let token = typeof payload?.token === 'string' ? payload.token.trim() : '';
    if (payload?.action === 'login' || payload?.action === 'register') {
      const isRegistering = payload.action === 'register';
      const result = await forwardBackend(
        origin,
        isRegistering ? '/v1/auth/organizations' : '/v1/auth/login',
        null,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            organization: payload.organization,
            username: payload.username,
            password: payload.password,
            ...(isRegistering ? { organization_name: payload.organization_name } : {}),
          }),
        }
      );
      if (!result.ok) {
        const messages: Record<number, string> = {
          404: '当前后端未启用组织账号登录。',
          409: '该组织代码已被使用。',
          422: '请检查组织代码、账号及密码格式。',
          502: 'NEX 后端暂时无法连接。',
        };
        return backendFailure(result.status, messages[result.status] ?? '账号验证未完成。');
      }
      token = (await result.json()).token;
    }
    if (typeof token !== 'string' || !/^[A-Za-z0-9._-]{1,3500}$/.test(token)) {
      return backendFailure(400, '请输入有效的平台访问凭据。');
    }
    const session = await forwardBackend(origin, '/v1/session', token);
    if (!session.ok) {
      return backendFailure(session.status, '后端会话校验失败。');
    }
    const response = NextResponse.json(
      { configured: true, session: await session.json(), sessionVersion: sessionVersion(token) },
      { headers: noStore }
    );
    response.cookies.set(backendCookie, token, {
      httpOnly: true,
      sameSite: 'strict',
      secure: isSecureRequest(request),
      path: '/api',
    });
    return response;
  } catch {
    return backendFailure(502, '无法校验后端会话。');
  }
}

/** End the backend password session before clearing the browser cookie. */
export async function DELETE(request: NextRequest) {
  if (!isWorkbenchRequest(request)) {
    return backendFailure(403, '请求来源无效。');
  }
  try {
    const token = request.cookies.get(backendCookie)?.value;
    if (!token) {
      return new Response(null, { status: 204, headers: noStore });
    }
    const expectedVersion = request.headers.get(sessionVersionHeader);
    if (expectedVersion !== sessionVersion(token)) {
      return backendFailure(409, '浏览器会话已切换，请重新确认当前账号。');
    }
    const origin = backendOrigin();
    if (!origin) {
      return backendFailure(503, '部署尚未配置后端连接。');
    }
    const result = await forwardBackend(origin, '/v1/auth/session', token, { method: 'DELETE' });
    if (!result.ok && result.status !== 401) {
      return backendFailure(502, '无法结束后端会话，请重试。');
    }
  } catch {
    return backendFailure(502, '无法结束后端会话，请重试。');
  }
  const response = new NextResponse(null, { status: 204, headers: noStore });
  response.cookies.set(backendCookie, '', {
    httpOnly: true,
    sameSite: 'strict',
    secure: isSecureRequest(request),
    path: '/api',
    maxAge: 0,
  });
  return response;
}
