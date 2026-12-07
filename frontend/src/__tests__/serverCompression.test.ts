// @vitest-environment node
// Compression in server.mjs: the files under /assets and the app shell are gzipped for a client
// that accepts it; a gzipped answer of the backend goes through the /api proxy gzipped once; a
// ranged or plain answer of the backend passes through byte for byte.

import http from 'node:http';
import type { AddressInfo } from 'node:net';
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { gunzipSync, gzipSync } from 'node:zlib';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';

const BIG_JS = `export const x = "${'abc '.repeat(2000)}";\n`;
const SHELL = `<!doctype html><html><body>${'<p>shell</p>'.repeat(200)}</body></html>`;
const JSON_BODY = JSON.stringify({ rows: Array.from({ length: 500 }, (_, i) => `variant-${i}`) });
const RANGE_BYTES = Buffer.from('0123456789');

let dist = '';
let backend: http.Server;
let frontend: http.Server;
let base = '';

const listen = (server: http.Server) =>
  new Promise<string>((resolve) =>
    server.listen(0, '127.0.0.1', () => resolve(`http://127.0.0.1:${(server.address() as AddressInfo).port}`)),
  );

/** The answer as it went over the wire: node's http client does not decode it. */
const raw = (url: string, headers: Record<string, string> = {}) =>
  new Promise<{ status: number; headers: http.IncomingHttpHeaders; body: Buffer }>((resolve, reject) => {
    http
      .get(url, { headers }, (res) => {
        const chunks: Buffer[] = [];
        res.on('data', (chunk: Buffer) => chunks.push(chunk));
        res.on('end', () => resolve({ status: res.statusCode ?? 0, headers: res.headers, body: Buffer.concat(chunks) }));
      })
      .on('error', reject);
  });

beforeAll(async () => {
  dist = mkdtempSync(path.join(tmpdir(), 'coga-gzip-'));
  mkdirSync(path.join(dist, 'assets'));
  writeFileSync(path.join(dist, 'index.html'), SHELL);
  writeFileSync(path.join(dist, 'assets', 'Big-HASH.js'), BIG_JS);
  writeFileSync(path.join(dist, 'assets', 'Small-HASH.js'), 'export default 1;\n');
  writeFileSync(path.join(dist, 'assets', 'font-HASH.woff2'), Buffer.alloc(4000, 1));

  backend = http.createServer((req, res) => {
    if (req.url?.startsWith('/api/gz')) {
      res.writeHead(200, { 'content-type': 'application/json', 'content-encoding': 'gzip' });
      res.end(gzipSync(JSON_BODY));
      return;
    }
    if (req.url?.startsWith('/api/range')) {
      res.writeHead(206, {
        'content-type': 'application/octet-stream',
        'accept-ranges': 'bytes',
        'content-range': 'bytes 2-5/10',
        'content-length': '4',
      });
      res.end(RANGE_BYTES.subarray(2, 6));
      return;
    }
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON_BODY);
  });
  process.env.BACKEND_URL = await listen(backend);
  // server.mjs reads BACKEND_URL when it loads, so it is imported only now.
  const { createApp } = await import('../../server.mjs');
  frontend = http.createServer(createApp(dist));
  base = await listen(frontend);
});

afterAll(async () => {
  await new Promise((resolve) => frontend.close(resolve));
  await new Promise((resolve) => backend.close(resolve));
  delete process.env.BACKEND_URL;
  rmSync(dist, { recursive: true, force: true });
});

describe('static files', () => {
  it('gzips a script for a client that accepts gzip', async () => {
    const res = await raw(`${base}/assets/Big-HASH.js`, { 'accept-encoding': 'gzip' });
    expect(res.headers['content-encoding']).toBe('gzip');
    expect(res.headers['content-type']).toMatch(/javascript/);
    expect(res.headers['cache-control']).toContain('immutable');
    expect(res.headers.vary).toMatch(/Accept-Encoding/i);
    expect(gunzipSync(res.body).toString()).toBe(BIG_JS);
    expect(res.body.length).toBeLessThan(BIG_JS.length);
  });

  it('sends the script plain without Accept-Encoding', async () => {
    const res = await raw(`${base}/assets/Big-HASH.js`);
    expect(res.headers['content-encoding']).toBeUndefined();
    expect(res.body.toString()).toBe(BIG_JS);
  });

  it('leaves a small file and an already packed type alone', async () => {
    for (const name of ['Small-HASH.js', 'font-HASH.woff2']) {
      const res = await raw(`${base}/assets/${name}`, { 'accept-encoding': 'gzip' });
      expect(res.headers['content-encoding']).toBeUndefined();
    }
  });

  it('does not read outside the assets folder', async () => {
    const res = await raw(`${base}/assets/%2e%2e/index.html`, { 'accept-encoding': 'gzip' });
    expect(res.headers['content-encoding']).toBeUndefined();
  });

  it('gzips the app shell', async () => {
    const res = await raw(`${base}/some/route`, { 'accept-encoding': 'gzip' });
    expect(res.headers['content-encoding']).toBe('gzip');
    expect(res.headers['cache-control']).toBe('no-cache');
    expect(gunzipSync(res.body).toString()).toBe(SHELL);
  });
});

describe('the /api proxy', () => {
  it('passes a gzipped answer on gzipped once', async () => {
    const res = await raw(`${base}/api/gz`, { 'accept-encoding': 'gzip' });
    expect(res.headers['content-encoding']).toBe('gzip');
    expect(gunzipSync(res.body).toString()).toBe(JSON_BODY);
  });

  it('leaves a plain answer plain', async () => {
    const res = await raw(`${base}/api/plain`, { 'accept-encoding': 'gzip' });
    expect(res.headers['content-encoding']).toBeUndefined();
    expect(res.body.toString()).toBe(JSON_BODY);
  });

  it('passes a ranged answer through byte for byte', async () => {
    const res = await raw(`${base}/api/range`, { 'accept-encoding': 'gzip', range: 'bytes=2-5' });
    expect(res.status).toBe(206);
    expect(res.headers['content-encoding']).toBeUndefined();
    expect(res.headers['content-range']).toBe('bytes 2-5/10');
    expect(res.body).toEqual(RANGE_BYTES.subarray(2, 6));
  });
});
