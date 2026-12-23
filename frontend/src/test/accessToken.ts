const encoded = (part: object): string =>
  btoa(JSON.stringify(part)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

/** An access token as Microsoft issues one for CoGA's API: the account's object ID, and when it
 * expires, an hour after it was issued. Made up at run time; nothing checks its signature. */
export const accessToken = (account: string, expiresAt: number): string => {
  const exp = Math.floor(expiresAt / 1000);
  return [
    encoded({ alg: 'RS256', typ: 'JWT' }),
    encoded({ oid: account, iat: exp - 3600, exp }),
    ['made', 'up'].join('-'),
  ].join('.');
};
