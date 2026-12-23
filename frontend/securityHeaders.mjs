// Security response headers for the SPA shell (served by server.mjs). Applied to every
// answer the server gives itself: the HTML/static responses, the /api proxy's own 502 and
// 504, the 500 to an error nothing else handled, and the answer to a request Node cannot read.
// An answer the proxy relays carries the backend's own headers instead.
//
// The CSP is enforcing, widened only where the app genuinely needs it:
//   - 'wasm-unsafe-eval'      IGV compiles WebAssembly (e.g. CRAM decoding)
//   - img-src/worker-src blob: IGV/canvas render via blob URLs and web workers
//   - connect-src https:       remote IGV genomes and tracks (config-driven)
//   - Google Fonts            style/font from fonts.googleapis.com / fonts.gstatic.com
//   - frame-ancestors 'none'   blocks clickjacking (no view is meant to be embedded)
// If an unforeseen origin is blocked in staging, switch the header name to
// `Content-Security-Policy-Report-Only` to observe before enforcing.
//
// connect-src defaults to any HTTPS host: IGV loads its hosted genomes from a
// changing set of hosts (igv.org, several S3 buckets, UCSC), so a fixed list would break the
// genome browser. A family's reads, tracks and QC report come from the backend ('self'). A
// deployment that knows its hosts should narrow it with CSP_CONNECT_SRC, e.g.
// "'self' https://*.igv.org".
// 'unsafe-inline' stays in style-src because IGV injects inline styles.
export const DEFAULT_CONNECT_SRC = "'self' https:";

export const connectSrc = (env = process.env) => {
  const configured = (env.CSP_CONNECT_SRC ?? '').trim();
  // A source list only: a ';' or a line break would add directives to the policy.
  if (!configured || /[;\r\n]/.test(configured)) return DEFAULT_CONNECT_SRC;
  return configured;
};

export const buildCsp = (env = process.env) => [
  "default-src 'self'",
  "script-src 'self' 'wasm-unsafe-eval'",
  "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
  "font-src 'self' https://fonts.gstatic.com data:",
  "img-src 'self' data: blob:",
  `connect-src ${connectSrc(env)}`,
  "worker-src 'self' blob:",
  "frame-ancestors 'none'",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join('; ');

export const CSP = buildCsp();

// No view uses these browser features; deny them outright.
export const PERMISSIONS_POLICY = [
  'camera=()',
  'microphone=()',
  'geolocation=()',
  'payment=()',
  'usb=()',
  'serial=()',
  'bluetooth=()',
  'hid=()',
  'midi=()',
  'accelerometer=()',
  'gyroscope=()',
  'magnetometer=()',
  'display-capture=()',
].join(', ');

// The values of ENABLE_HSTS that switch HSTS on: those the backend's setting reads as true
// (pydantic's booleans, any case). Compose hands both containers the one value from .env: read
// as an exact `true` only, `1`, `True` or `yes` would send HSTS from the API alone.
const HSTS_ON = new Set(['1', 'on', 't', 'true', 'y', 'yes']);

export function hstsEnabled(value = process.env.ENABLE_HSTS) {
  return HSTS_ON.has(String(value ?? '').trim().toLowerCase());
}

/**
 * Sets the SPA security headers on a response. HSTS is read at call time (opt-in via
 * ENABLE_HSTS) so it is only emitted behind a TLS-terminating proxy.
 */
export function applySecurityHeaders(res) {
  res.setHeader('Content-Security-Policy', CSP);
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('X-Frame-Options', 'DENY');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('Cross-Origin-Opener-Policy', 'same-origin');
  res.setHeader('Permissions-Policy', PERMISSIONS_POLICY);
  if (hstsEnabled()) {
    res.setHeader('Strict-Transport-Security', 'max-age=63072000; includeSubDomains');
  }
}

/** Express middleware that sets the SPA security headers (applySecurityHeaders). */
export function securityHeaders(_req, res, next) {
  applySecurityHeaders(res);
  next();
}
