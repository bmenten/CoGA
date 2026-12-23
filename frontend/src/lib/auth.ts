import { storage } from './storage';

export const AUTH_STORAGE_KEYS = {
  token: 'token',
  username: 'username',
  role: 'role',
  // How this session signed in: with Microsoft, whose access token the API client renews
  // before it expires, through the organisation's CAS server, or with a password. The
  // last two hold a token this server issued.
  signIn: 'sign_in',
  // The idle lock (REQ-SEC-009), which the tabs share: when the session was last used, in
  // milliseconds, and how many minutes it may go unused, as the server sets it.
  lastUse: 'last_use',
  idleMinutes: 'idle_minutes',
} as const;

/**
 * The global roles, lowest first; each has every right of the roles before it. A viewer reads
 * the records of their projects; an analyst also analyses them; a supervisor also signs an
 * analysis out; a superuser also has every project and the configuration the analyses read
 * (gene panels, variant tags, filter presets, sequencing QC thresholds, package import); an
 * admin, the whole administration. The server decides; the screens only follow it.
 */
export const USER_ROLES = ['viewer', 'analyst', 'supervisor', 'superuser', 'admin'] as const;

export type KnownUserRole = (typeof USER_ROLES)[number];

export type UserRole = KnownUserRole | null;

function isKnownRole(role: string | null): role is KnownUserRole {
  return (USER_ROLES as readonly string[]).includes(role ?? '');
}

export type SignInMethod = 'microsoft' | 'cas' | 'password';

/** The session's token; null without a session, which an expired one (`expireSession`) is too. */
export function getAuthToken(): string | null {
  return storage.getItem(AUTH_STORAGE_KEYS.token) || null;
}

export function getStoredUsername(): string | null {
  return storage.getItem(AUTH_STORAGE_KEYS.username);
}

export function getStoredRole(): UserRole {
  const role = storage.getItem(AUTH_STORAGE_KEYS.role);
  return isKnownRole(role) ? role : null;
}

/** Whether the signed-in user's role is `role` or a higher one. */
export function hasRole(role: KnownUserRole): boolean {
  const stored = getStoredRole();
  return stored !== null && USER_ROLES.indexOf(stored) >= USER_ROLES.indexOf(role);
}

export function getSessionSignIn(): SignInMethod {
  const signIn = storage.getItem(AUTH_STORAGE_KEYS.signIn);
  return signIn === 'microsoft' || signIn === 'cas' ? signIn : 'password';
}

/** How many minutes a session may go unused (`GET /auth/config`), kept for every tab: one opened
 * again after a night knows that its session has locked before it shows anything. */
export function keepIdleMinutes(minutes: number): void {
  storage.setItem(AUTH_STORAGE_KEYS.idleMinutes, String(minutes));
}

/** In how many milliseconds the session locks if no tab uses it before then. A clock set back
 * counts as time without use too: it does not keep a session open. */
export function sessionLocksIn(): number {
  const unused = Math.abs(Date.now() - Number(storage.getItem(AUTH_STORAGE_KEYS.lastUse)));
  return Number(storage.getItem(AUTH_STORAGE_KEYS.idleMinutes)) * 60_000 - unused;
}

/**
 * Whether the session, or the one that expired and whose account has not signed in again, went
 * unused for too long: it is over, and the next sign-in asks for the credentials. A logout leaves
 * no session to lock.
 */
export function isSessionLocked(): boolean {
  // Not `<= 0`: a last use or a limit that is no number (NaN) locks too.
  return getStoredUsername() !== null && !(sessionLocksIn() > 0);
}

/** Note that the session is used now. Not once it has locked: the first touch after a night does
 * not open it again, only a sign-in does. */
export function markSessionUsed(): void {
  if (getStoredUsername() !== null && !isSessionLocked()) {
    storage.setItem(AUTH_STORAGE_KEYS.lastUse, String(Date.now()));
  }
}

export function isAuthenticated(): boolean {
  return Boolean(getAuthToken()) && !isSessionLocked();
}

/** Whether the signed-in user has the whole administration: an admin. */
export function isAdmin(): boolean {
  return getStoredRole() === 'admin';
}

/**
 * Whether the signed-in user has the configuration the analyses read and package import, and
 * so the admin dashboard with those workspaces: a superuser or an admin.
 */
export function hasSuperuserRights(): boolean {
  return hasRole('superuser');
}

export function persistSession(
  token: string,
  username: string,
  role: string,
  signIn: SignInMethod = 'password',
): void {
  storage.setItem(AUTH_STORAGE_KEYS.username, username);
  storage.setItem(AUTH_STORAGE_KEYS.role, role);
  storage.setItem(AUTH_STORAGE_KEYS.signIn, signIn);
  storage.setItem(AUTH_STORAGE_KEYS.lastUse, String(Date.now()));
  // Last: the other tabs are told of each key in turn, and must know whose token it is.
  storage.setItem(AUTH_STORAGE_KEYS.token, token);
}

/** Keep a renewed access token for the session that holds one; no session, no token. */
export function updateSessionToken(token: string): void {
  if (getAuthToken()) {
    storage.setItem(AUTH_STORAGE_KEYS.token, token);
  }
}

/** The event this tab gets when a logout ends its session (`clearSession`). */
export const SESSION_CLEARED = 'coga:session-cleared';

/** End the session for good: a logout here, or one in another tab, which `Layout` follows. */
export function clearSession(): void {
  storage.removeItem(AUTH_STORAGE_KEYS.token);
  storage.removeItem(AUTH_STORAGE_KEYS.username);
  storage.removeItem(AUTH_STORAGE_KEYS.role);
  storage.removeItem(AUTH_STORAGE_KEYS.signIn);
  storage.removeItem(AUTH_STORAGE_KEYS.lastUse);
  window.dispatchEvent(new Event(SESSION_CLEARED));
}

/**
 * End a session the API refused (401), or one that locked: its token is emptied, not removed, and
 * its account stays, so every tab that shares the session can tell an expiry, after which the same
 * account may sign in again and go on, from a logout, and from a sign-in of another account.
 */
export function expireSession(): void {
  storage.setItem(AUTH_STORAGE_KEYS.token, '');
}

/** Listen to the changes the other tabs of this browser make to its storage: the browser tells a
 * tab of each key, with its old and new value. Returns the function that stops it. */
const onStorageChangedElsewhere = (listener: (event: StorageEvent) => void): (() => void) => {
  window.addEventListener('storage', listener);
  return () => window.removeEventListener('storage', listener);
};

/**
 * Call `onEnded` when another tab of this browser ends the session the tabs share, saying how:
 * `expired` when the API refused it there (`expireSession`); `ended` when a logout there removes
 * the token (or the storage is cleared), or a sign-in there of another account replaces the user
 * name, the account's address. A renewal of the token writes no user name, and a sign-in of the
 * same account writes the one there is: the session goes on. Returns the function that stops it.
 */
export function onSessionEndedElsewhere(onEnded: (how: 'expired' | 'ended') => void): () => void {
  return onStorageChangedElsewhere((event) => {
    const tokenChanged = event.key === AUTH_STORAGE_KEYS.token || event.key === null;
    const otherAccount =
      event.key === AUTH_STORAGE_KEYS.username &&
      event.oldValue !== null &&
      event.newValue !== null &&
      event.newValue !== event.oldValue;
    if (tokenChanged && event.newValue === '') {
      // Not when the browser tells a tab it had suspended of it after a new sign-in there.
      if (!getAuthToken()) onEnded('expired');
    } else if ((tokenChanged && event.newValue === null) || otherAccount) {
      onEnded('ended');
    }
  });
}

/** Call `onSignedIn` when a sign-in in another tab of this browser follows the session's expiry,
 * which empties the token (`expireSession`); not one that follows a logout, which removes it.
 * Returns the function that stops it. */
export function onSignedInAgainElsewhere(onSignedIn: () => void): () => void {
  return onStorageChangedElsewhere((event) => {
    if (event.key === AUTH_STORAGE_KEYS.token && event.oldValue === '' && event.newValue) onSignedIn();
  });
}

/** Whether `pathname` is a page for a user without a session: a sign-in page or the sign-up. */
export function isSignedOutPage(pathname: string): boolean {
  return /^\/(login|signup)(\/|$)/.test(pathname);
}

/**
 * The sign-in page that returns to `page` (a path with its query string and hash, as the
 * browser holds it) once the user has signed in. The sign-in follows only a page of this site
 * (LoginPage, REQ-UI-006).
 */
export function signInPath(page: string): string {
  return `/login?next=${encodeURIComponent(page)}`;
}
