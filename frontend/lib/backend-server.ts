/** Server-only forwarding to the deployment's fixed API origin, with an authenticated caller. */

import type { NextRequest } from 'next/server';
import { createHash } from 'node:crypto';
import { requestHeader } from './backend';

export const backendCookie = 'nex-rag-session';

/** Identify the current browser session without returning its bearer to the client. */
export function sessionVersion(token: string) {
  return createHash('sha256').update('nex-browser-session:').update(token).digest('hex');
}

export function backendOrigin() {
  const configured = process.env.NEX_RAG_API_URL?.trim();
  if (!configured) {
    return null;
  }
  const url = new URL(configured);
  if (
    !['http:', 'https:'].includes(url.protocol) ||
    url.username ||
    url.password ||
    url.pathname !== '/' ||
    url.search ||
    url.hash
  ) {
    throw new Error('NEX_RAG_API_URL must be an HTTP(S) origin');
  }
  return url.origin;
}

export function backendFailure(status: number, message: string) {
  return Response.json({ error: message }, { status, headers: { 'Cache-Control': 'no-store' } });
}

export function isWorkbenchRequest(request: NextRequest) {
  const origin = request.headers.get('origin');
  const site = request.headers.get('sec-fetch-site');
  if (request.headers.get(requestHeader) !== '1' || (site && site !== 'same-origin')) {
    return false;
  }
  if (!origin) {
    return true;
  }
  try {
    const originHost = new URL(origin).host;
    const host = request.headers.get('host');
    const forwardedHost = request.headers.get('x-forwarded-host')?.split(',')[0]?.trim();
    return originHost === host || (Boolean(forwardedHost) && originHost === forwardedHost);
  } catch {
    return false;
  }
}

export async function forwardBackend(
  origin: string,
  path: string,
  token: string | null,
  init?: RequestInit
) {
  const headers = new Headers(init?.headers);
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  const options = {
    ...init,
    headers,
    cache: 'no-store' as const,
    redirect: 'error' as const,
    duplex: 'half',
  };
  try {
    return await fetch(`${origin}${path}`, options);
  } catch {
    return backendFailure(502, 'NEX 后端暂时无法连接。');
  }
}
