// gzip for what this server itself serves: the files under /assets and the app shell. The
// API is compressed by the backend (the load balancer on Google Cloud sends /api there
// directly); the /api proxy here only keeps that encoding intact.
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { gzipSync } from 'node:zlib';

// Text formats worth compressing; images, fonts (woff2) and the like are already packed.
const COMPRESSIBLE = new Set(['.js', '.mjs', '.css', '.html', '.json', '.svg', '.map', '.txt']);
const MIN_BYTES = 1024;

/** Whether the request lists gzip with a quality above 0. */
export function acceptsGzip(req) {
  for (const part of String(req.headers['accept-encoding'] ?? '').split(',')) {
    const [coding, ...params] = part.split(';');
    if (!['gzip', '*'].includes(coding.trim().toLowerCase())) continue;
    return !params.some((param) => /^\s*q=0(\.0*)?\s*$/i.test(param));
  }
  return false;
}

/** Marks a response as varying on the request's Accept-Encoding, once. */
const varyOnEncoding = (res) => {
  const current = String(res.getHeader('Vary') ?? '');
  if (!/accept-encoding/i.test(current)) {
    res.setHeader('Vary', current ? `${current}, Accept-Encoding` : 'Accept-Encoding');
  }
};

/**
 * The app shell, gzipped once. Null when there is nothing worth compressing.
 */
export function gzippedShell(html) {
  return html && html.length >= MIN_BYTES ? gzipSync(html) : null;
}

/** Sends the shell gzipped when the client accepts it; false when the caller sends it plain. */
export function sendGzipped(req, res, packed) {
  varyOnEncoding(res);
  if (!packed || !acceptsGzip(req)) return false;
  res.set('Content-Encoding', 'gzip');
  res.send(packed);
  return true;
}

/**
 * Middleware for the files under `assetsDir`, mounted at /assets. A file's name carries a hash
 * of its content, so each one is gzipped once, when this is called (the build does not change
 * while the server runs): a request only looks the file up by name and reads no file. Anything
 * not found there (a small or already packed file, a missing one, HEAD) falls through to
 * express.static.
 */
export function gzippedAssets(assetsDir, cacheControl) {
  const packedFiles = new Map();
  if (existsSync(assetsDir)) {
    for (const entry of readdirSync(assetsDir, { recursive: true, withFileTypes: true })) {
      const ext = path.extname(entry.name).toLowerCase();
      if (!entry.isFile() || !COMPRESSIBLE.has(ext)) continue;
      const content = readFileSync(path.join(entry.parentPath, entry.name));
      if (content.length < MIN_BYTES) continue;
      const body = gzipSync(content);
      const name = path.relative(assetsDir, path.join(entry.parentPath, entry.name));
      packedFiles.set(`/${name.split(path.sep).join('/')}`, {
        body,
        ext,
        etag: `W/"${createHash('sha1').update(body).digest('hex')}"`,
      });
    }
  }
  return (req, res, next) => {
    if (req.method !== 'GET') return next();
    varyOnEncoding(res);
    let packed;
    try {
      packed = packedFiles.get(decodeURIComponent(req.path));
    } catch {
      return next(); // a malformed %-escape: express.static answers it
    }
    if (!packed || !acceptsGzip(req)) return next();
    res.type(packed.ext).set({
      'Content-Encoding': 'gzip',
      'Cache-Control': cacheControl,
      ETag: packed.etag,
    });
    if (req.fresh) return res.status(304).end();
    return res.send(packed.body);
  };
}
