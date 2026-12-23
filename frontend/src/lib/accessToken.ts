// What a bearer token says of itself, read without checking it: the API checks it.
type TokenClaims = { exp?: unknown; iat?: unknown; oid?: unknown; sub?: unknown };

// A bearer token's claims; null for a token that is no JWT.
const tokenClaims = (token: string): TokenClaims | null => {
  const payload = token.split('.')[1];
  if (!payload) return null;
  try {
    const base64 = payload.replace(/-/g, '+').replace(/_/g, '/');
    const binary = atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, '='));
    const claims: unknown = JSON.parse(
      new TextDecoder().decode(Uint8Array.from(binary, (char) => char.charCodeAt(0))),
    );
    return claims !== null && typeof claims === 'object' ? (claims as TokenClaims) : null;
  } catch {
    return null;
  }
};

const inMilliseconds = (seconds: unknown): number | null =>
  typeof seconds === 'number' && Number.isFinite(seconds) ? seconds * 1000 : null;

/** When the token expires, in milliseconds; null when it does not say. */
export const tokenExpiresAt = (token: string): number | null => inMilliseconds(tokenClaims(token)?.exp);

/** The account a token signs in: a Microsoft token's object ID, which stays when the account's
 * address changes, else its subject; null when it names none. */
export const tokenAccount = (token: string): string | null => {
  const claims = tokenClaims(token);
  const account = claims?.oid ?? claims?.sub;
  return typeof account === 'string' && account ? account : null;
};

/** Whether `fresh` renews `held`: a token of the same account, issued after it. */
export const renewsToken = (fresh: string, held: string): boolean => {
  const account = tokenAccount(fresh);
  const issued = inMilliseconds(tokenClaims(fresh)?.iat);
  const heldIssued = inMilliseconds(tokenClaims(held)?.iat);
  return (
    account !== null &&
    account === tokenAccount(held) &&
    issued !== null &&
    heldIssued !== null &&
    issued > heldIssued
  );
};
