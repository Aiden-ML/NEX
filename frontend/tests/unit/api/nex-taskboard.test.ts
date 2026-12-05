/** @jest-environment node */

import { NextRequest } from 'next/server';
import { GET, HEAD, POST } from '@/app/api/nex-taskboard/[[...path]]/route';
import { backendCookie } from '@/lib/backend-server';

describe('Taskboard bridge', () => {
  const backend = 'http://127.0.0.1:8000';
  const originalBackend = process.env.NEX_RAG_API_URL;
  const context = { params: Promise.resolve({}) };
  const headers = { Cookie: `${backendCookie}=fixture.session` };
  const path = 'http://localhost/api/nex-taskboard/?lang=zh-CN';

  beforeEach(() => {
    process.env.NEX_RAG_API_URL = backend;
  });

  afterEach(() => {
    if (originalBackend === undefined) {
      delete process.env.NEX_RAG_API_URL;
    } else {
      process.env.NEX_RAG_API_URL = originalBackend;
    }
    jest.restoreAllMocks();
  });

  test('returns metadata alone for HEAD and keeps the embedded base path for GET', async () => {
    const contentHeaders = { 'Content-Type': 'text/html; charset=utf-8' };
    const upstream = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(new Response(null, { headers: contentHeaders }))
      .mockResolvedValueOnce(new Response('<head></head>', { headers: contentHeaders }));

    const head = await HEAD(new NextRequest(path, { method: 'HEAD', headers }), context);
    expect(head.status).toBe(200);
    expect(head.headers.get('Content-Type')).toBe(contentHeaders['Content-Type']);
    expect(head.body).toBeNull();
    expect(upstream).toHaveBeenNthCalledWith(
      1,
      `${backend}/v1/workspace/taskboard/bridge/?lang=zh-CN`,
      expect.objectContaining({ method: 'HEAD' })
    );

    const document = await GET(new NextRequest(path, { headers }), context);
    expect(await document.text()).toContain('<base href="/api/nex-taskboard/?lang=zh-CN" />');
  });

  test.each(['null', ''])(
    'rejects an unusable Origin header %j before forwarding',
    async (origin) => {
      const upstream = jest.spyOn(globalThis, 'fetch');
      const request = new NextRequest(path, {
        headers: { ...headers, Host: 'localhost', Origin: origin },
      });

      const response = await GET(request, context);

      expect(response.status).toBe(403);
      expect(await response.json()).toEqual({ error: '看板请求来源无效。' });
      expect(upstream).not.toHaveBeenCalled();
    }
  );

  test('forwards a signed-in write from the same origin', async () => {
    const upstream = jest
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(null, { status: 204 }));
    const request = new NextRequest(path, {
      method: 'POST',
      headers: {
        ...headers,
        Host: 'localhost',
        Origin: 'http://localhost',
        'Sec-Fetch-Site': 'same-origin',
      },
    });

    const response = await POST(request, context);

    expect(response.status).toBe(204);
    expect(upstream).toHaveBeenCalledTimes(1);
  });
});
