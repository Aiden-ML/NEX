import type { NextRequest } from 'next/server';
import { ClientValidationError, describeBackendError, requestHeader } from '@/lib/backend';
import { backendOrigin, isWorkbenchRequest } from '@/lib/backend-server';
import { serverChatPath, workspacePage } from '@/lib/workspace-api';

function makeRequest(headers: Record<string, string>): NextRequest {
  const bag = new Headers(headers);
  return { headers: bag } as unknown as NextRequest;
}

describe('frontend-backend contract helpers', () => {
  const originalUrl = process.env.NEX_RAG_API_URL;

  afterEach(() => {
    if (originalUrl === undefined) {
      delete process.env.NEX_RAG_API_URL;
    } else {
      process.env.NEX_RAG_API_URL = originalUrl;
    }
  });

  test('backendOrigin accepts strict HTTP(S) origins and rejects paths or credentials', () => {
    delete process.env.NEX_RAG_API_URL;
    expect(backendOrigin()).toBeNull();

    process.env.NEX_RAG_API_URL = 'http://127.0.0.1:8000/';
    expect(backendOrigin()).toBe('http://127.0.0.1:8000');

    process.env.NEX_RAG_API_URL = 'https://api.example.com/v1';
    expect(() => backendOrigin()).toThrow();

    process.env.NEX_RAG_API_URL = 'http://user:pass@127.0.0.1:8000';
    expect(() => backendOrigin()).toThrow();
  });

  test('isWorkbenchRequest validates same-origin, x-forwarded-host and blocks cross-site requests', () => {
    expect(
      isWorkbenchRequest(
        makeRequest({
          [requestHeader]: '1',
          host: '127.0.0.1:3002',
          origin: 'http://127.0.0.1:3002',
          'sec-fetch-site': 'same-origin',
        })
      )
    ).toBe(true);

    expect(
      isWorkbenchRequest(
        makeRequest({
          [requestHeader]: '1',
          host: '127.0.0.1:3002',
          'x-forwarded-host': 'app.example.com',
          origin: 'https://app.example.com',
          'sec-fetch-site': 'same-origin',
        })
      )
    ).toBe(true);

    expect(
      isWorkbenchRequest(
        makeRequest({
          [requestHeader]: '1',
          host: '127.0.0.1:3002',
          origin: 'https://evil.example.com',
        })
      )
    ).toBe(false);

    expect(
      isWorkbenchRequest(
        makeRequest({
          host: '127.0.0.1:3002',
          origin: 'http://127.0.0.1:3002',
        })
      )
    ).toBe(false);
  });

  test('describeBackendError preserves client validation messages instead of masking as network errors', () => {
    expect(describeBackendError(new ClientValidationError('至少选择一个星期'))).toBe(
      '至少选择一个星期'
    );
    expect(describeBackendError(new Error('TypeError: fetch failed'))).toBe(
      '无法连接 NEX，请检查连接后重试。'
    );
  });

  test('workspace path helpers encode chat IDs and preserve existing filters', () => {
    expect(serverChatPath('chat/a b')).toBe('/v1/workspace/chats/chat%2Fa%20b');
    expect(workspacePage('/v1/workspace/access/requests?inbox=true', 50)).toBe(
      '/v1/workspace/access/requests?inbox=true&limit=50&offset=50'
    );
  });
});
