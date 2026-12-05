/** @jest-environment node */

import { NextRequest } from 'next/server';
import { GET, POST } from '@/app/api/nex-backend/[...path]/route';
import { GET as getSession } from '@/app/api/nex-session/route';
import { requestHeader, sessionVersionHeader } from '@/lib/backend';
import { backendCookie } from '@/lib/backend-server';

const backendOrigin = 'http://127.0.0.1:8000';
const context = { params: Promise.resolve({ path: ['v1', 'workspace', 'todos'] }) };

function headersFor(token: string, version?: string) {
  const headers = new Headers({
    Cookie: `${backendCookie}=${token}`,
    [requestHeader]: '1',
  });
  if (version) {
    headers.set(sessionVersionHeader, version);
  }
  return headers;
}

async function readVersion(token: string) {
  const response = await getSession(
    new NextRequest('http://localhost/api/nex-session', { headers: headersFor(token) })
  );
  const { sessionVersion } = await response.json();
  expect(sessionVersion).toMatch(/^[a-f0-9]{64}$/);
  return sessionVersion as string;
}

describe('business request session binding', () => {
  const originalOrigin = process.env.NEX_RAG_API_URL;

  beforeEach(() => {
    process.env.NEX_RAG_API_URL = backendOrigin;
  });

  afterEach(() => {
    if (originalOrigin === undefined) {
      delete process.env.NEX_RAG_API_URL;
    } else {
      process.env.NEX_RAG_API_URL = originalOrigin;
    }
    jest.restoreAllMocks();
  });

  it('forwards the request for the displayed session after sign-in', async () => {
    const token = 'fixture.current-session';
    const forward = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ tenant_id: 'fixture', user_id: 'member' }));
    const version = await readVersion(token);
    forward.mockResolvedValueOnce(Response.json([]));

    const response = await GET(
      new NextRequest('http://localhost/api/nex-backend/v1/workspace/todos', {
        headers: headersFor(token, version),
      }),
      context
    );

    expect(response.status).toBe(200);
    expect(await response.json()).toEqual([]);
    expect(forward).toHaveBeenLastCalledWith(
      `${backendOrigin}/v1/workspace/todos`,
      expect.objectContaining({ method: 'GET' })
    );
    const headers = new Headers(forward.mock.calls[1][1]?.headers);
    expect(headers.get('Authorization')).toBe(`Bearer ${token}`);
    expect(headers.has(sessionVersionHeader)).toBe(false);
  });

  it('asks a previous session to refresh before forwarding reads or writes', async () => {
    const forward = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(Response.json({ tenant_id: 'fixture', user_id: 'previous' }));
    const previous = await readVersion('fixture.previous-session');
    forward.mockClear();
    const url = 'http://localhost/api/nex-backend/v1/workspace/todos';
    const headers = headersFor('fixture.current-session', previous);

    expect((await GET(new NextRequest(url, { headers }), context)).status).toBe(412);
    expect((await POST(new NextRequest(url, { method: 'POST', headers }), context)).status).toBe(
      412
    );
    expect(
      (
        await GET(
          new NextRequest(url, {
            headers: headersFor('fixture.current-session'),
          }),
          context
        )
      ).status
    ).toBe(412);
    expect(forward).not.toHaveBeenCalled();
  });
});
