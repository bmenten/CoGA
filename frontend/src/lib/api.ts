import axios, { type InternalAxiosRequestConfig } from 'axios';
import { renewsToken } from './accessToken';
import {
  expireSession,
  getAuthToken,
  getSessionSignIn,
  getStoredUsername,
  isAuthenticated,
  isSignedOutPage,
  onSignedInAgainElsewhere,
  SESSION_CLEARED,
  signInPath,
  updateSessionToken,
} from './auth';
import { hasUnsavedWork } from './unsavedWork';
import { buildApiUnavailableMessage, isNetworkTransportError } from './errorMessage';

const DEFAULT_API_BASE_URL = '/api';
export const apiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim() || DEFAULT_API_BASE_URL;
// Asked without a session's token: sign-in, token exchange, sign-up and how users sign in.
const AUTH_EXCLUDED_PATHS = new Set([
  '/auth/login',
  '/auth/signup',
  '/auth/config',
  '/auth/cas/session',
  '/auth/token',
]);

export const isAbsoluteUrl = (value: string): boolean => /^https?:\/\//i.test(value);

export const hasAuthorizationHeader = (headers: unknown): boolean => {
  if (!headers || typeof headers !== 'object') {
    return false;
  }

  return Object.keys(headers as Record<string, unknown>).some(
    (key) => key.toLowerCase() === 'authorization'
  );
};

export const shouldAttachStoredToken = (url?: string, headers?: unknown): boolean => {
  if (hasAuthorizationHeader(headers)) {
    return false;
  }

  if (!url) {
    return true;
  }

  const normalizedUrl = url.startsWith('http') ? new URL(url).pathname : url;
  return !AUTH_EXCLUDED_PATHS.has(normalizedUrl);
};

export const normalizeApiTransportError = (error: unknown, baseUrl = apiBaseUrl): unknown => {
  if (isNetworkTransportError(error) && error instanceof Error) {
    error.message = buildApiUnavailableMessage(baseUrl);
  }
  return error;
};

const api = axios.create({
  baseURL: apiBaseUrl,
});

/**
 * Resolve a URL the API handed back for the browser to fetch directly.
 *
 * Some endpoints return a *location* instead of the bytes (alignments for IGV, the
 * pipeline QC report). Those are **backend-relative** and need the API base prefixed; an
 * absolute URL is used as it is. Handing such a path straight to `window.open` makes the browser resolve it
 * against the SPA origin, where the client router claims it and renders "page not
 * found" instead of the request ever reaching the backend.
 */
export const resolveApiUrl = (
  value: string,
  base: string = api.defaults.baseURL ?? apiBaseUrl,
): string => {
  if (isAbsoluteUrl(value)) {
    return value;
  }
  const normalizedBase = base.replace(/\/+$/, '');
  const normalizedValue = value.startsWith('/') ? value : `/${value}`;
  return `${normalizedBase}${normalizedValue}`;
};

/**
 * The bearer token for a request of this session, or null without a session or once it has locked,
 * also before a tab noticed and ended it (`lib/idleLock`): the token the session holds or, signed in
 * with Microsoft, the one MSAL hands back, which the session then keeps. Asked for at each request,
 * the API client's and IGV's alike: a token read once runs out while the page stays open.
 */
export const sessionAccessToken = async (): Promise<string | null> => {
  const token = isAuthenticated() ? getAuthToken() : null;
  if (!token || getSessionSignIn() !== 'microsoft') {
    return token;
  }
  // Microsoft's access token lives about an hour: MSAL hands back the one it holds, or a
  // renewed one when that is about to expire.
  const username = getStoredUsername();
  const { freshMicrosoftAccessToken } = await import('./microsoftSignIn');
  const fresh = await freshMicrosoftAccessToken();
  // A sign-in in another tab may have replaced the session since. With another account's: what one
  // user asked for is never sent as another. Or with a later token of the same one, after the API
  // refused the token MSAL still holds for this tab.
  if (getStoredUsername() !== username) return null;
  const held = getAuthToken();
  if (!fresh || !held || !renewsToken(fresh, held)) {
    return held;
  }
  updateSessionToken(fresh);
  return fresh;
};

api.interceptors.request.use(async (config) => {
  if (!getAuthToken() || !shouldAttachStoredToken(config.url, config.headers)) {
    return config;
  }
  const token = await sessionAccessToken();
  if (!token) {
    return config;
  }
  config.headers = config.headers ?? {};
  config.headers.Authorization = `Bearer ${token}`;
  return config;
});

type PageLocation = Pick<Location, 'pathname' | 'search' | 'hash' | 'replace'>;

/** The event a page gets when its session ends while it holds unsaved work (`SessionEndedDialog`). */
export const SESSION_ENDED_UNDER_WORK = 'coga:session-ended-under-work';

/**
 * A session the API refused (401), or one that locked (`lib/idleLock`): ended in every tab, and the
 * user sent to sign in, which returns to the page the session ended on, as a sign-in RequireAuth
 * sends does, never the dashboard. Not from a page for a user without a session (`isSignedOutPage`):
 * it shows the refusal itself. Nor from a page that holds unsaved work: it stays, and asks the user
 * to sign in in another tab and save.
 */
export const endExpiredSession = (
  location: PageLocation | undefined = typeof window !== 'undefined' ? window.location : undefined,
): void => {
  expireSession();
  if (hasUnsavedWork()) {
    window.dispatchEvent(new Event(SESSION_ENDED_UNDER_WORK));
    return;
  }
  if (location && !isSignedOutPage(location.pathname)) {
    location.replace(signInPath(`${location.pathname}${location.search}${location.hash}`));
  }
};

// How long a logout waits for the API to answer the UI events it flushed before it ends the
// session on the server, which refuses any of them that come after.
export const LOGOUT_WAITS_FOR_EVENTS_MS = 2000;

/**
 * End the session on the server too (`POST /auth/logout`): every token issued to the account
 * before then is refused, in every browser and on every device, a copy of this one included, so
 * a token copied from the browser stops working at the logout instead of at its expiry. `token`
 * is the session's, taken before the logout forgot it; `after` is the logout's flush of the UI
 * events. The request goes once that flush is answered, or after `LOGOUT_WAITS_FOR_EVENTS_MS`,
 * whichever comes first, and at once when the page is closed meanwhile; as a keepalive, it
 * survives the page. Best-effort: a request that fails (offline, or the token had expired) ends
 * nothing on the server, and the session's tokens stay valid until they expire, as before.
 * Settles once it has been answered or failed.
 */
export const endServerSession = (
  token: string | null,
  after: Promise<unknown> = Promise.resolve(),
): Promise<void> => {
  if (!token) return Promise.resolve();
  let answered: () => void = () => undefined;
  const done = new Promise<void>((resolve) => {
    answered = resolve;
  });
  let sent = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const hasWindow = typeof window !== 'undefined';
  const send = (): void => {
    if (sent) return;
    sent = true;
    clearTimeout(timer);
    if (hasWindow) {
      window.removeEventListener('pagehide', send);
    }
    try {
      void fetch(resolveApiUrl('/auth/logout'), {
        method: 'POST',
        headers: { Authorization: `Bearer ${token}` },
        keepalive: true,
      }).then(
        () => answered(),
        () => answered(),
      );
    } catch {
      answered();
    }
  };
  if (hasWindow) {
    window.addEventListener('pagehide', send);
  }
  const waited = new Promise<void>((resolve) => {
    timer = setTimeout(resolve, LOGOUT_WAITS_FOR_EVENTS_MS);
  });
  void Promise.race([Promise.resolve(after).catch(() => undefined), waited]).then(send);
  return done;
};

/** Whether a refused request (401) ends the session there is now. One sent with a token that has
 * been replaced since, or before a sign-in in another tab, does not. Without a session, a page kept
 * for its unsaved work asks to sign in again at each save, not at each read it repeats. */
const endsSession = ({ config }: { config?: InternalAxiosRequestConfig }): boolean => {
  const token = getAuthToken();
  if (token !== null) return config?.headers.Authorization === `Bearer ${token}`;
  return !hasUnsavedWork() || config?.method !== 'get';
};

/** Whether the user goes on with the session a read was refused in: at once when there is one, else
 * once they have signed in again in another tab. Not when the next sign-in there is of another
 * account: what one user asked for is never sent as another. Nor once a logout has ended the
 * session, and with it the page that asked. */
const sessionGoesOn = (): Promise<boolean> => {
  const username = getStoredUsername();
  return new Promise((resolve) => {
    if (isAuthenticated()) {
      resolve(true);
      return;
    }
    const settle = (goesOn: boolean) => {
      stop();
      window.removeEventListener(SESSION_CLEARED, loggedOut);
      resolve(goesOn);
    };
    const loggedOut = () => settle(false);
    const stop = onSignedInAgainElsewhere(() => settle(getStoredUsername() === username));
    window.addEventListener(SESSION_CLEARED, loggedOut);
  });
};

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    normalizeApiTransportError(error, api.defaults.baseURL);
    if (error?.response?.status === 401) {
      if (endsSession(error)) endExpiredSession();
      // A page shows a failed read in place of what it held, the open dialog included. So a read
      // refused under unsaved work waits for the sign-in the page asks for, and is sent again.
      if (hasUnsavedWork() && error.config?.method === 'get' && (await sessionGoesOn())) {
        error.config.headers.delete('Authorization');
        return api.request(error.config);
      }
    }
    return Promise.reject(error);
  }
);

export default api;
