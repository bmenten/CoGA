import express from 'express';
import { existsSync, readFileSync } from 'node:fs';
import http, { STATUS_CODES } from 'node:http';
import path from 'node:path';
import { Readable, pipeline } from 'node:stream';
import { createGzip } from 'node:zlib';
import { fileURLToPath } from 'node:url';

import { acceptsGzip, gzippedAssets, gzippedShell, sendGzipped } from './compression.mjs';
import { rewriteProxyLocation } from './proxyLocation.mjs';
import { PROXY_OWNED_HEADERS, forwardedHeaders, proxyTimeoutMs } from './proxyRequest.mjs';
import { applySecurityHeaders, securityHeaders } from './securityHeaders.mjs';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const PORT = process.env.PORT || 3000;
const BACKEND_URL = (process.env.BACKEND_URL || 'http://backend:8000').replace(/\/+$/, '');
const BACKEND_ORIGIN = new URL(BACKEND_URL).origin;

const distPath = path.join(__dirname, 'dist');

// Vite names each file under /assets by a hash of its content (FamilyDetailPage-CiJLPgKG.js),
// so a release replaces them all with new names. A file there never changes: a browser keeps it
// for a year without asking again. The app shell, `/` included, is revalidated on every load,
// so a new release's shell, and with it the names of its files, is picked up at once.
export const ASSET_CACHE_CONTROL = 'public, max-age=31536000, immutable';
export const SHELL_CACHE_CONTROL = 'no-cache';

// A request's method and URL in a log line: line breaks removed so a URL cannot forge
// log lines, and passed as %s arguments, never as the format string itself. The
// breaks are deleted, not replaced: that is the form CodeQL recognises as a sanitiser.
const forLog = (value) => String(value).replace(/\n|\r/g, '');
const QUERY_SECRET_RE = /([?&](?:token|access_token|ticket)=)[^&\s"]+/gi;
const forLogUrl = (value) => forLog(value).replace(QUERY_SECRET_RE, '$1***');

const DOT_SEGMENT_RE = /(?:^|\/)(?:\.\.|%2e%2e|%2e\.|\.%2e)(?:\/|$)/i;

const resolveProxyPath = (originalUrl) => {
  if (typeof originalUrl !== 'string' || !originalUrl.startsWith('/') || originalUrl.includes('\\')) {
    return null;
  }
  const [rawPath] = originalUrl.split('?', 1);
  if (DOT_SEGMENT_RE.test(rawPath)) {
    return null;
  }
  let parsed;
  try {
    parsed = new URL(originalUrl, BACKEND_URL);
  } catch {
    return null;
  }
  if (parsed.origin !== BACKEND_ORIGIN) {
    return null;
  }
  if (parsed.pathname !== '/api' && !parsed.pathname.startsWith('/api/')) {
    return null;
  }
  return `${parsed.pathname.slice('/api'.length)}${parsed.search}`;
};
const hopByHopHeaders = new Set([
  'connection',
  'content-length',
  'keep-alive',
  'proxy-authenticate',
  'proxy-authorization',
  'te',
  'trailer',
  'transfer-encoding',
  'upgrade',
]);

const apiProxy = async (req, res) => {
  const apiSuffix = resolveProxyPath(req.originalUrl);
  if (apiSuffix === null) {
    applySecurityHeaders(res);
    res.status(400).json({ detail: 'Invalid API request path.' });
    return;
  }
  const headers = new Headers();

  for (const [name, value] of Object.entries(req.headers)) {
    const lowered = name.toLowerCase();
    if (!value || hopByHopHeaders.has(lowered) || PROXY_OWNED_HEADERS.has(lowered)) {
      continue;
    }
    if (Array.isArray(value)) {
      value.forEach((entry) => headers.append(name, entry));
    } else {
      headers.set(name, value);
    }
  }
  // One clean client address for the backend's throttling and audit log.
  for (const [name, value] of Object.entries(forwardedHeaders(req))) {
    if (value) headers.set(name, value);
  }

  // A backend that never answers must not hold the request open forever, and a
  // client that goes away should not leave the backend working for nobody.
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, proxyTimeoutMs());
  res.on('close', () => {
    clearTimeout(timer);
    if (!res.writableFinished) controller.abort();
  });

  try {
    const requestInit = {
      method: req.method,
      headers,
      redirect: 'manual',
      signal: controller.signal,
    };
    if (req.method !== 'GET' && req.method !== 'HEAD') {
      requestInit.body = req;
      requestInit.duplex = 'half';
    }

    const upstream = await fetch(`${BACKEND_URL}/api${apiSuffix}`, requestInit);
    // The time limit is on the backend starting to answer; a long download may stream.
    clearTimeout(timer);
    res.status(upstream.status);
    // fetch has decoded an encoded body but keeps the header: the answer is gzipped again
    // below, once, so the client gets the encoding the backend chose and never a second one.
    const reencode = upstream.headers.has('content-encoding') && acceptsGzip(req);
    upstream.headers.forEach((value, name) => {
      if (hopByHopHeaders.has(name.toLowerCase()) || name.toLowerCase() === 'content-encoding') {
        return;
      }
      // A redirect Location built from the internal backend host (backend:8000)
      // is unreachable from the browser; rewrite it to a same-origin path so the
      // browser follows the redirect back through this proxy.
      if (name.toLowerCase() === 'location') {
        res.setHeader(name, rewriteProxyLocation(value, BACKEND_URL));
        return;
      }
      res.setHeader(name, value);
    });

    if (!upstream.body) {
      res.end();
      return;
    }
    // pipeline, not pipe: an upstream reset mid-stream ends this response, never as an
    // unhandled stream error that could take the whole server down.
    if (reencode) res.setHeader('Content-Encoding', 'gzip');
    const body = Readable.fromWeb(upstream.body);
    pipeline(...(reencode ? [body, createGzip(), res] : [body, res]), (error) => {
      if (error && !controller.signal.aborted) {
        console.error('API proxy stream failed for %s %s', forLog(req.method), forLogUrl(req.originalUrl), error);
      }
    });
  } catch (error) {
    clearTimeout(timer);
    if (res.headersSent || res.writableEnded) {
      res.destroy();
      return;
    }
    if (controller.signal.aborted && !timedOut) {
      // The client went away; there is no one to answer.
      return;
    }
    console.error('API proxy failed for %s %s', forLog(req.method), forLogUrl(req.originalUrl), error);
    // This server's own answer, not the backend's: it carries this server's security headers,
    // as the app shell does. The middleware below sets them only after this route.
    applySecurityHeaders(res);
    // The backend address stays in the server log; the browser needs only the outcome.
    res.status(timedOut ? 504 : 502).json({
      detail: timedOut
        ? 'The backend API did not respond in time.'
        : 'Unable to reach the backend API.',
    });
  }
};

/** The server for the build in `distPath`, a folder holding index.html and assets/. */
export function createApp(buildPath = distPath) {
  const app = express();
  // The app shell, read once: no request reaches the file system for it. Absent
  // until the app is built (a test importing this module); the fallback then answers 503.
  const indexHtmlPath = path.join(buildPath, 'index.html');
  const indexHtml = existsSync(indexHtmlPath) ? readFileSync(indexHtmlPath) : null;
  const indexHtmlGzipped = gzippedShell(indexHtml);

  app.use('/api', apiProxy);

  // SPA security headers — applied to the app shell + static assets below. The /api
  // proxy above already returned/ended its responses, so it keeps forwarding the
  // backend's own headers rather than these page-level ones; its own 502 and 504 set
  // these itself (applySecurityHeaders).
  app.use(securityHeaders);

  // A file under /assets that is not there answers 404, never the app shell: an HTML page
  // answered with 200, which a browser cannot run as a script ("Failed to fetch dynamically
  // imported module"). A tab opened before a release asks for such a file when it opens a page;
  // the app reloads itself then (src/lib/lazyPage.ts).
  app.use(
    '/assets',
    gzippedAssets(path.join(buildPath, 'assets'), ASSET_CACHE_CONTROL),
    express.static(path.join(buildPath, 'assets'), {
      index: false,
      redirect: false,
      immutable: true,
      maxAge: '1y',
    }),
    (_req, res) => {
      res.set('Cache-Control', 'no-store');
      res.status(404).type('text/plain').send('Not found.');
    },
  );

  // The files at the top of the build (favicon.ico, ...). Not its index.html: `/` is the app
  // shell below.
  app.use(
    express.static(buildPath, {
      index: false,
      setHeaders: (res, filePath) => {
        if (filePath.endsWith('.html')) res.set('Cache-Control', SHELL_CACHE_CONTROL);
      },
    }),
  );

  // All other routes should return the main index.html, allowing
  // React Router to handle client side navigation. Express 5 uses
  // `path-to-regexp@6`, which does not accept "*" string paths. Use
  // a regular expression to match any remaining route instead.
  app.get(/.*/, (req, res) => {
    if (!indexHtml) {
      res.status(503).type('text/plain').send('The app is not built.');
      return;
    }
    res.set('Cache-Control', SHELL_CACHE_CONTROL);
    res.type('html');
    if (!sendGzipped(req, res, indexHtmlGzipped)) res.send(indexHtml);
  });

  // An error nothing above answered. What went wrong stays in the server log.
  app.use((error, req, res, next) => {
    if (res.headersSent) {
      next(error);
      return;
    }
    console.error('Request failed for %s %s', forLog(req.method), forLogUrl(req.originalUrl), error);
    applySecurityHeaders(res);
    res.status(500).type('text/plain').send(STATUS_CODES[500]);
  });
  return app;
}

const UNREADABLE_STATUS = { HPE_HEADER_OVERFLOW: 431, ERR_HTTP_REQUEST_TIMEOUT: 408 };

/**
 * Answers a request Node cannot read, which reaches no handler of the app (the server's
 * `clientError`), with the status Node gives it and the security headers.
 */
export function answerUnreadableRequest(error, socket) {
  // On a connection that carried an answer before, this one could land inside another.
  if (socket.writable && socket.bytesWritten === 0) {
    const status = UNREADABLE_STATUS[error.code] ?? 400;
    const headers = [`HTTP/1.1 ${status} ${STATUS_CODES[status]}`, 'Connection: close'];
    applySecurityHeaders({ setHeader: (name, value) => headers.push(`${name}: ${value}`) });
    socket.write(`${headers.join('\r\n')}\r\n\r\n`);
  }
  socket.destroySoon();
}

const app = createApp();

// Only start listening when run directly (`node server.mjs`); importing this module
// (e.g. from a test) must not bind a port.
if (process.argv[1] === __filename) {
  http
    .createServer(app)
    .on('clientError', answerUnreadableRequest)
    .listen(PORT, () => {
      console.log(`Frontend running on port ${PORT}`);
    });
}

export { app };
