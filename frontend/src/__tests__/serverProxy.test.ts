// @vitest-environment node
// The /api proxy in server.mjs: an upstream reset mid-stream ends that response and the server
// keeps serving, a backend that does not answer in time gets a 504, a 502 does not name the
// internal backend URL, and the backend gets one clean client address, not the client's own
// X-Forwarded-For. Every answer the server gives itself carries its security headers: its 502 and
// 504, that to an error nothing else answered, and that to a request Node cannot read.

import http from 'node:http';
import { connect, type AddressInfo } from 'node:net';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import { clientAddress, forwardedHeaders } from '../../proxyRequest.mjs';
import { CSP, PERMISSIONS_POLICY } from '../../securityHeaders.mjs';

vi.mock('../../proxyRequest.mjs', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../proxyRequest.mjs')>();
  return { ...actual, forwardedHeaders: vi.fn(actual.forwardedHeaders) };
});

// The API's own policy, as backend/app/middleware/security_headers.py sends it.
const BACKEND_CSP = "default-src 'none'; frame-ancestors 'none'";
const HSTS = 'max-age=63072000; includeSubDomains';

/** The server's security headers on an answer (securityHeaders.mjs), HSTS aside. */
const expectSecurityHeaders = (res: Response) => {
  expect(res.headers.get('content-security-policy')).toBe(CSP);
  expect(res.headers.get('x-content-type-options')).toBe('nosniff');
  expect(res.headers.get('x-frame-options')).toBe('DENY');
  expect(res.headers.get('referrer-policy')).toBe('no-referrer');
  expect(res.headers.get('cross-origin-opener-policy')).toBe('same-origin');
  expect(res.headers.get('permissions-policy')).toBe(PERMISSIONS_POLICY);
};

let backend: http.Server;
let frontend: http.Server;
let base = '';
let backendUrl = '';
const seen: Array<Record<string, string | string[] | undefined>> = [];

const listen = (server: http.Server) =>
  new Promise<string>((resolve) =>
    server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(server.address() as AddressInfo).port}`)),
  );

beforeAll(async () => {
  backend = http.createServer((req, res) => {
    seen.push(req.headers);
    if (req.url?.startsWith('/api/reset')) {
      res.writeHead(200, { 'content-type': 'application/json' });
      res.write('{"partial": ');
      setTimeout(() => res.socket?.destroy(), 20);
      return;
    }
    if (req.url?.startsWith('/api/hang')) return; // never answers
    if (req.url?.startsWith('/api/own-headers')) {
      // The headers the API sets on its own answers.
      res.writeHead(200, {
        'content-type': 'application/json',
        'content-security-policy': BACKEND_CSP,
        'x-frame-options': 'DENY',
      });
      res.end(JSON.stringify({ ok: true }));
      return;
    }
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify({ ok: true }));
  });
  backendUrl = await listen(backend);
  process.env.BACKEND_URL = backendUrl;
  process.env.API_PROXY_TIMEOUT_MS = '300';
  const { answerUnreadableRequest, app } = await import('../../server.mjs');
  frontend = http.createServer(app).on('clientError', answerUnreadableRequest);
  base = await listen(frontend);
});

afterAll(async () => {
  await new Promise((resolve) => frontend.close(resolve));
  backend.closeAllConnections?.();
  await new Promise((resolve) => backend.close(resolve));
  delete process.env.BACKEND_URL;
  delete process.env.API_PROXY_TIMEOUT_MS;
});

describe('API proxy', () => {
  it('survives an upstream reset mid-stream and keeps serving', async () => {
    await fetch(`${base}/api/reset`).then((r) => r.text()).catch(() => undefined);
    const after = await fetch(`${base}/api/ok`);
    expect(after.status).toBe(200);
    expect(await after.json()).toEqual({ ok: true });
  });

  it('answers 504 when the backend does not respond in time', async () => {
    const res = await fetch(`${base}/api/hang`);
    expect(res.status).toBe(504);
  });

  it("gives its own 504 the server's security headers, HSTS only as ENABLE_HSTS says", async () => {
    vi.stubEnv('ENABLE_HSTS', '');
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      const res = await fetch(`${base}/api/hang`);
      expect(res.status).toBe(504);
      // Set by the proxy itself: the security-headers middleware runs after the proxy.
      expectSecurityHeaders(res);
      expect(res.headers.get('strict-transport-security')).toBeNull();

      vi.stubEnv('ENABLE_HSTS', '1');
      const behindTls = await fetch(`${base}/api/hang`);
      expect(behindTls.status).toBe(504);
      expect(behindTls.headers.get('strict-transport-security')).toBe(HSTS);
    } finally {
      vi.unstubAllEnvs();
      logged.mockRestore();
    }
  });

  it("relays the backend's answer with the backend's own headers, not the app page's", async () => {
    const res = await fetch(`${base}/api/own-headers`);
    expect(res.status).toBe(200);
    expect(res.headers.get('content-security-policy')).toBe(BACKEND_CSP);
    expect(res.headers.get('x-frame-options')).toBe('DENY');
    expect(res.headers.get('permissions-policy')).toBeNull();
  });

  it('sends the backend one clean client address, not what the client claimed', async () => {
    seen.length = 0;
    await fetch(`${base}/api/ok`, { headers: { 'x-forwarded-for': '6.6.6.6' } });
    expect(seen.at(-1)?.['x-forwarded-for']).toBe('127.0.0.1');
    expect(seen.at(-1)?.['x-forwarded-proto']).toBe('http');
  });

  it('rejects path-traversal attempts before contacting the backend', async () => {
    seen.length = 0;
    const { hostname, port } = new URL(base);
    for (const rawPath of ['/api/../metrics', '/api/%2e%2e/metrics', '/api/foo\\..\\metrics']) {
      const status = await new Promise<{ status: number; body: string; csp: string | string[] | undefined }>((resolve, reject) => {
        const req = http.request({ hostname, port, path: rawPath, method: 'GET' }, (res) => {
          const chunks: Buffer[] = [];
          res.on('data', (chunk) => chunks.push(chunk));
          res.on('end', () =>
            resolve({
              status: res.statusCode ?? 0,
              body: Buffer.concat(chunks).toString('utf8'),
              csp: res.headers['content-security-policy'],
            }),
          );
        });
        req.on('error', reject);
        req.end();
      });
      expect(status.status).toBe(400);
      expect(status.csp).toBe(CSP);
      expect(status.body).toContain('Invalid API request path');
    }
    expect(seen).toHaveLength(0);
  });

  it('redacts token and ticket query parameters in proxy error logs', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    try {
      const res = await fetch(`${base}/api/hang?token=secret-bearer&ticket=ST-999&keep=1`);
      expect(res.status).toBe(504);
      expect(logged).toHaveBeenLastCalledWith(
        'API proxy failed for %s %s',
        'GET',
        '/api/hang?token=***&ticket=***&keep=1',
        expect.anything(),
      );
    } finally {
      logged.mockRestore();
    }
  });

  it('does not name the internal backend address when it is unreachable', async () => {
    await new Promise((resolve) => backend.close(resolve));
    backend.closeAllConnections?.();
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    const res = await fetch(`${base}/api/ok%25s`);
    expect(res.status).toBe(502);
    // The server's own answer: its security headers.
    expectSecurityHeaders(res);
    const body = await res.text();
    expect(body).not.toContain(backendUrl);
    expect(body).toContain('Unable to reach the backend API');
    // The URL is an argument, never the format string: a "%s" in it stays text.
    expect(logged).toHaveBeenLastCalledWith('API proxy failed for %s %s', 'GET', '/api/ok%25s', expect.anything());
    logged.mockRestore();
    backend = http.createServer();
  });
});

describe('errors nothing else answers', () => {
  /** What the server sends back on one connection, until it closes it. */
  const answerTo = (sent: string) =>
    new Promise<string>((resolve, reject) => {
      let received = '';
      const socket = connect((frontend.address() as AddressInfo).port, '127.0.0.1', () => socket.write(sent));
      socket.on('data', (chunk) => (received += chunk));
      socket.on('error', reject);
      socket.on('close', () => resolve(received));
    });

  it('answers 500 and no more, with the security headers, and logs what went wrong', async () => {
    const logged = vi.spyOn(console, 'error').mockImplementation(() => undefined);
    vi.mocked(forwardedHeaders).mockImplementationOnce(() => {
      throw new Error('an internal detail');
    });
    const failed = await fetch(`${base}/api/ok`);
    expect([failed.status, await failed.text()]).toEqual([500, 'Internal Server Error']);
    expectSecurityHeaders(failed);
    expect(logged).toHaveBeenLastCalledWith('Request failed for %s %s', 'GET', '/api/ok', expect.any(Error));
    logged.mockRestore();
  });

  it.each([
    ['400 Bad Request', 'not a request\r\n\r\n'],
    ['431 Request Header Fields Too Large', `GET / HTTP/1.1\r\nX-Long: ${'a'.repeat(20_000)}\r\n\r\n`],
  ])('answers %s to a request it cannot read, with the security headers', async (status, sent) => {
    vi.stubEnv('ENABLE_HSTS', '1');
    const answer = await answerTo(sent);
    vi.unstubAllEnvs();
    expect(answer.startsWith(`HTTP/1.1 ${status}\r\nConnection: close\r\n`)).toBe(true);
    expect(answer).toContain(`Content-Security-Policy: ${CSP}\r\n`);
    expect(answer).toContain(`Strict-Transport-Security: ${HSTS}\r\n`);
    expect(answer.endsWith('\r\n\r\n')).toBe(true);
  });

  it('closes a connection that carried an answer already, without a second one', async () => {
    const answer = await new Promise<string>((resolve) => {
      let received = '';
      const socket = connect((frontend.address() as AddressInfo).port, '127.0.0.1', () =>
        socket.write('GET /assets/none.js HTTP/1.1\r\nHost: coga.example\r\n\r\n'),
      );
      socket.on('data', (chunk) => {
        received += chunk;
        if (received.endsWith('Not found.')) socket.write('not a request\r\n\r\n');
      });
      socket.on('close', () => resolve(received));
    });
    expect(answer.match(/HTTP\/1\.1 /g)).toHaveLength(1);
  });
});

describe('forwarded headers', () => {
  const req = (xff?: string, peer = '::ffff:10.0.0.5') => ({
    headers: { ...(xff ? { 'x-forwarded-for': xff } : {}), host: 'coga.example', 'x-forwarded-proto': 'https' },
    socket: { remoteAddress: peer },
  });

  it('uses the socket peer when this server is the edge', () => {
    expect(clientAddress(req('6.6.6.6'), 0)).toBe('10.0.0.5');
    expect(forwardedHeaders(req('6.6.6.6'), 0)).toEqual({
      'x-forwarded-for': '10.0.0.5',
      'x-forwarded-proto': 'http',
      'x-forwarded-host': 'coga.example',
    });
  });

  it('takes the address a trusted proxy appended, ignoring what the client prepended', () => {
    expect(clientAddress(req('6.6.6.6, 203.0.113.9'), 1)).toBe('203.0.113.9');
    expect(forwardedHeaders(req('203.0.113.9'), 1)['x-forwarded-proto']).toBe('https');
    // Fewer entries than trusted hops: fall back to the peer.
    expect(clientAddress(req(undefined), 1)).toBe('10.0.0.5');
  });
});
