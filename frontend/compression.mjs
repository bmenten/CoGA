// gzip for what this server itself serves: the files under /assets and the app shell. The
// API is compressed by the backend (the load balancer on Google Cloud sends /api there
// directly); the /api proxy here only keeps that encoding intact.
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { gzip, gzipSync } from 'node:zlib';
import { promisify } from 'node:util';

const gzipAsync = promisify(gzip);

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
 * of its content, so its gzip is made once, on first request, and kept. Anything it does not
 * answer (a missing, small or already packed file, and HEAD) falls through to express.static.
 */
export function gzippedAssets(assetsDir, cacheControl) {
  const root = path.resolve(assetsDir);
  const packedFiles = new Map();
  return async (req, res, next) => {
    try {
      const ext = path.extname(req.path).toLowerCase();
      if (req.method !== 'GET' || !COMPRESSIBLE.has(ext)) return next();
      varyOnEncoding(res);
      if (!acceptsGzip(req)) return next();
      const file = path.resolve(root, `.${decodeURIComponent(req.path)}`);
      if (!file.startsWith(root + path.sep)) return next();
      const info = await stat(file).catch(() => null);
      if (!info?.isFile() || info.size < MIN_BYTES) return next();
      const key = `${file}:${info.mtimeMs}:${info.size}`;
      if (!packedFiles.has(key)) {
        packedFiles.set(key, gzipAsync(await readFile(file)));
      }
      const packed = await packedFiles.get(key);
      res.type(ext).set({
        'Content-Encoding': 'gzip',
        'Cache-Control': cacheControl,
        ETag: `W/"${info.size}-${info.mtimeMs}-gzip"`,
      });
      if (req.fresh) return res.status(304).end();
      return res.send(packed);
    } catch {
      return next();
    }
  };
}
