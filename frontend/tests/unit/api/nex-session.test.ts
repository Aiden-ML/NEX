/** @jest-environment node */

import { NextRequest } from 'next/server';
import { DELETE, GET, POST } from '@/app/api/nex-session/route';
import { requestHeader, sessionVersionHeader } from '@/lib/backend';
import { backendCookie } from '@/lib/backend-server';

const backendFixtureOrigin = 'http://127.0.0.1:8000';
const fixtureToken = 'fixture.session';

function signInRequest(body: BodyInit) {
  return new NextRequest('http://localhost/api/nex-session', {
    method: 'POST',
    headers: { [requestHeader]: '1', 'Content-Type': 'application/json' },
    body,
  });
}

function sessionRequest(method: 'GET' | 'DELETE', includeCookie = true, version?: string) {
  const headers = new Headers({ [requestHeader]: '1', 'x-forwarded-proto': 'https' });
  if (includeCookie) {
    headers.set('Cookie', `${backendCookie}=${fixtureToken}`);
  }
  if (version) {
    headers.set(sessionVersionHeader, version);
  }
  return new NextRequest('http://localhost/api/nex-session', { method, headers });
}

async function readSessionVersion() {
  const forward = jest
    .spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(Response.json({ tenant_id: 'fixture', user_id: 'member' }));
  const response = await GET(sessionRequest('GET'));
  const { sessionVersion } = await response.json();
  expect(sessionVersion).toMatch(/^[a-f0-9]{64}$/);
  forward.mockClear();
  return { forward, version: sessionVersion as string };
}

describe('session route', () => {
  const originalOrigin = process.env.NEX_RAG_API_URL;

  beforeEach(() => {
    process.env.NEX_RAG_API_URL = backendFixtureOrigin;
  });

  it('accepts a bearer login at the 8 KiB boundary', async () => {
    const forward = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(Response.json({ tenant_id: 'fixture', user_id: 'member' }));
    const body = JSON.stringify({ token: fixtureToken }).padEnd(8 * 1024, ' ');
    const response = await POST(signInRequest(body));
    expect(response.status).toBe(200);
    expect(response.headers.get('set-cookie')).toContain('HttpOnly');
    expect(forward).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['login', '/v1/auth/login'],
    ['register', '/v1/auth/organizations'],
  ])('forwards a normal %s form', async (action, endpoint) => {
    const account = { organization: 'fixture', username: 'member', password: '测试密码fixture' };
    const payload = action === 'register' ? { ...account, organization_name: '测试组织' } : account;
    const forward = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ token: fixtureToken }))
      .mockResolvedValueOnce(Response.json({ tenant_id: 'fixture', user_id: 'member' }));
    const response = await POST(signInRequest(JSON.stringify({ ...payload, action })));
    expect(response.status).toBe(200);
    expect(forward).toHaveBeenNthCalledWith(
      1,
      backendFixtureOrigin + endpoint,
      expect.objectContaining({ body: JSON.stringify(payload) })
    );
  });

  it('returns 413 before forwarding a streamed body above the byte limit', async () => {
    const forward = jest.spyOn(globalThis, 'fetch');
    const cancel = jest.fn();
    const encoder = new TextEncoder();
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(
          encoder.encode(JSON.stringify({ token: fixtureToken }).padEnd(8192, ' '))
        );
        controller.enqueue(encoder.encode(' '));
      },
      cancel,
    });
    const response = await POST(signInRequest(stream));
    expect(response.status).toBe(413);
    expect(response.headers.get('cache-control')).toBe('no-store');
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(forward).not.toHaveBeenCalled();
  });

  afterEach(() => {
    if (originalOrigin === undefined) {
      delete process.env.NEX_RAG_API_URL;
    } else {
      process.env.NEX_RAG_API_URL = originalOrigin;
    }
    jest.restoreAllMocks();
  });

  it('forwards the session for revocation before expiring the cookie', async () => {
    const { forward, version } = await readSessionVersion();
    forward.mockResolvedValue(new Response(null, { status: 204 }));

    const response = await DELETE(sessionRequest('DELETE', true, version));

    expect(forward).toHaveBeenCalledWith(
      `${backendFixtureOrigin}/v1/auth/session`,
      expect.objectContaining({ method: 'DELETE' })
    );
    expect(new Headers(forward.mock.calls[0][1]?.headers).get('Authorization')).toBe(
      `Bearer ${fixtureToken}`
    );
    expect(response.status).toBe(204);
    const cookie = response.headers.get('set-cookie');
    expect(cookie).toContain(`${backendCookie}=;`);
    expect(cookie).toContain('Max-Age=0');
    expect(cookie).toContain('Path=/api');
    expect(cookie).toContain('Secure');
  });

  it('expires the cookie when the backend reports the session already expired', async () => {
    const { forward, version } = await readSessionVersion();
    forward.mockResolvedValue(new Response(null, { status: 401 }));

    const response = await DELETE(sessionRequest('DELETE', true, version));

    expect(response.status).toBe(204);
    expect(response.headers.get('set-cookie')).toContain('Max-Age=0');
  });

  it('preserves the cookie for retry if the backend cannot end the session', async () => {
    const { forward, version } = await readSessionVersion();
    forward.mockResolvedValue(new Response(null, { status: 503 }));

    const response = await DELETE(sessionRequest('DELETE', true, version));

    expect(response.status).toBe(502);
    expect(response.headers.has('set-cookie')).toBe(false);
  });

  it('handles logout with no cookie without calling the backend', async () => {
    const forward = jest.spyOn(globalThis, 'fetch');

    const response = await DELETE(sessionRequest('DELETE', false));

    expect(response.status).toBe(204);
    expect(response.headers.has('set-cookie')).toBe(false);
    expect(forward).not.toHaveBeenCalled();
  });

  it.each([undefined, 'previous-version'])(
    'leaves the active session untouched when the browser supplies version %s',
    async (version) => {
      const forward = jest.spyOn(globalThis, 'fetch');

      const response = await DELETE(sessionRequest('DELETE', true, version));

      expect(response.status).toBe(409);
      expect(response.headers.has('set-cookie')).toBe(false);
      expect(forward).not.toHaveBeenCalled();
    }
  );
});
