import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';
import { inAnotherTab } from '../../test/otherTab';
import {
  clearSession,
  expireSession,
  getAuthToken,
  getSessionSignIn,
  getStoredRole,
  getStoredUsername,
  isAdmin,
  isAuthenticated,
  isSessionLocked,
  keepIdleMinutes,
  markSessionUsed,
  onSessionEndedElsewhere,
  onSignedInAgainElsewhere,
  persistSession,
  sessionLocksIn,
  updateSessionToken,
} from '../auth';
import { storage } from '../storage';

describe('auth storage helpers', () => {
  beforeEach(() => {
    localStorage.clear();
    keepIdleMinutes(60);
  });

  it('persists and reads a session', () => {
    persistSession('token-123', 'user@example.com', 'admin');

    expect(getAuthToken()).toBe('token-123');
    expect(getStoredUsername()).toBe('user@example.com');
    expect(getStoredRole()).toBe('admin');
    expect(isAuthenticated()).toBe(true);
    expect(isAdmin()).toBe(true);
  });

  it('writes the token last, when the tabs it reaches know whose it is', () => {
    const setItem = vi.spyOn(storage, 'setItem');
    persistSession(['session', 'access'].join('-'), 'user@example.com', 'viewer');
    expect(setItem.mock.calls.map(([key]) => key)).toEqual(['username', 'role', 'sign_in', 'last_use', 'token']);
    setItem.mockRestore();
  });

  it('clears session state and ignores invalid roles', () => {
    persistSession('token-123', 'user@example.com', 'operator');

    expect(getStoredRole()).toBeNull();
    expect(isAdmin()).toBe(false);

    clearSession();

    expect(getAuthToken()).toBeNull();
    expect(getStoredUsername()).toBeNull();
    expect(getStoredRole()).toBeNull();
    expect(isAuthenticated()).toBe(false);
  });

  // A session says how it signed in, so the API client knows to renew a Microsoft token.
  it('keeps how the session signed in: with a password unless it says Microsoft', () => {
    const first = ['first', 'access'].join('-');
    persistSession(first, 'user@example.com', 'viewer');
    expect(getSessionSignIn()).toBe('password');

    persistSession(first, 'user@example.com', 'viewer', 'microsoft');
    expect(getSessionSignIn()).toBe('microsoft');

    clearSession();
    expect(getSessionSignIn()).toBe('password');
    expect(localStorage.getItem('sign_in')).toBeNull();
  });

  it('keeps a renewed token for a session, and makes no session of one', () => {
    const [first, renewed] = ['first', 'renewed'].map((part) => [part, 'access'].join('-'));
    updateSessionToken(renewed);
    expect(getAuthToken()).toBeNull();

    persistSession(first, 'user@example.com', 'viewer', 'microsoft');
    updateSessionToken(renewed);
    expect(getAuthToken()).toBe(renewed);
    expect(getStoredUsername()).toBe('user@example.com');
  });
});

// REQ-SEC-009: the session's last use and how long it may go unused, which every tab reads.
describe('a session that goes unused', () => {
  const MINUTE = 60_000;
  const token = ['session', 'access'].join('-');

  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    keepIdleMinutes(60);
    persistSession(token, 'user@example.com', 'viewer');
  });
  afterEach(() => vi.useRealTimers());

  const pass = (minutes: number) => vi.setSystemTime(Date.now() + minutes * MINUTE);

  it('locks after its limit since the last use, and only a sign-in opens it again', () => {
    pass(40);
    markSessionUsed();
    expect(sessionLocksIn()).toBe(60 * MINUTE);
    pass(59);
    expect(isAuthenticated()).toBe(true);
    pass(1);

    // The token is still there: no tab has ended the session yet.
    expect(getAuthToken()).toBe(token);
    expect(isAuthenticated()).toBe(false);
    markSessionUsed();
    expect(isSessionLocked()).toBe(true);

    persistSession(token, 'user@example.com', 'viewer');
    expect(isSessionLocked()).toBe(false);
    expect(isAuthenticated()).toBe(true);
  });

  it('locks when it has expired too, but not after a logout', () => {
    expireSession();
    expect(isSessionLocked()).toBe(false);
    pass(60);
    expect(isSessionLocked()).toBe(true);

    clearSession();
    expect(isSessionLocked()).toBe(false);
  });

  it('locks when the clock was set back past the limit, or the last use or the limit is not known', () => {
    pass(-30);
    expect(isSessionLocked()).toBe(false);
    pass(-30);
    expect(isSessionLocked()).toBe(true);

    for (const key of ['last_use', 'idle_minutes']) {
      persistSession(token, 'user@example.com', 'viewer');
      expect(isSessionLocked()).toBe(false);
      localStorage.removeItem(key);
      expect(isSessionLocked()).toBe(true);
    }
  });
});

// The tabs of a browser share the session: it is kept in the browser's storage. A tab that wrote
// the session itself (it signed in, or renewed a Microsoft token) reads it from that storage like
// any other tab, so another tab's logout ends it there too, and a renewal it receives afterwards
// writes no token back for any tab.
describe('a session shared by the tabs of a browser', () => {
  // Another tab: the same browser storage, and a page of its own.
  const otherTab = async () => {
    vi.resetModules();
    return import('../auth');
  };

  beforeEach(() => {
    clearSession();
  });

  it('ends in this tab when another tab logs out, though this tab signed in', async () => {
    const token = ['session', 'access'].join('-');
    persistSession(token, 'user@example.com', 'admin', 'microsoft');
    const tabB = await otherTab();
    expect(tabB.getAuthToken()).toBe(token);

    tabB.clearSession();

    expect(getAuthToken()).toBeNull();
    expect(isAuthenticated()).toBe(false);
    expect(getStoredUsername()).toBeNull();
    expect(getStoredRole()).toBeNull();
    expect(getSessionSignIn()).toBe('password');
  });

  it('is not brought back by a renewal this tab receives after another tab logged out', async () => {
    const [first, renewed, late] = ['first', 'renewed', 'late'].map((part) => [part, 'access'].join('-'));
    persistSession(first, 'user@example.com', 'viewer', 'microsoft');
    updateSessionToken(renewed);
    const tabB = await otherTab();

    tabB.clearSession();
    // MSAL hands back a token to a request this tab sent before the logout.
    updateSessionToken(late);

    // The renewal signs no tab in again, the one that logged out included.
    expect(tabB.getAuthToken()).toBeNull();
    expect(getAuthToken()).toBeNull();
  });

  it('tells this tab when another tab ends it, not when it renews the token', () => {
    const token = ['session', 'access'].join('-');
    persistSession(token, 'user@example.com', 'viewer', 'microsoft');
    const onEnded = vi.fn();
    const stop = onSessionEndedElsewhere(onEnded);

    // The browser tells a tab of each change another tab makes to its storage.
    window.dispatchEvent(new StorageEvent('storage', { key: 'token', oldValue: token, newValue: 'renewed' }));
    window.dispatchEvent(new StorageEvent('storage', { key: 'username', oldValue: 'user@example.com', newValue: null }));
    expect(onEnded).not.toHaveBeenCalled();

    window.dispatchEvent(new StorageEvent('storage', { key: 'token', oldValue: token, newValue: null }));
    expect(onEnded).toHaveBeenCalledTimes(1);
    expect(onEnded).toHaveBeenLastCalledWith('ended');
    // Another tab cleared the storage.
    window.dispatchEvent(new StorageEvent('storage', { key: null }));
    expect(onEnded).toHaveBeenCalledTimes(2);

    stop();
    window.dispatchEvent(new StorageEvent('storage', { key: 'token', oldValue: token, newValue: null }));
    expect(onEnded).toHaveBeenCalledTimes(2);
  });

  it('tells an expired session from an ended one, and says when a sign-in follows it', () => {
    const token = ['session', 'access'].join('-');
    persistSession(token, 'user@example.com', 'viewer');
    const onEnded = vi.fn();
    const onSignedIn = vi.fn();
    const stops = [onSessionEndedElsewhere(onEnded), onSignedInAgainElsewhere(onSignedIn)];

    inAnotherTab(expireSession);
    // No session, but its account: a sign-in of another one is told from a sign-in of this one.
    expect(isAuthenticated()).toBe(false);
    expect(getAuthToken()).toBeNull();
    expect(getStoredUsername()).toBe('user@example.com');
    expect(onEnded).toHaveBeenCalledExactlyOnceWith('expired');

    inAnotherTab(() => persistSession(token, 'user@example.com', 'viewer'));
    expect(onSignedIn).toHaveBeenCalledTimes(1);
    expect(onEnded).toHaveBeenCalledTimes(1);

    inAnotherTab(expireSession);
    inAnotherTab(() => persistSession(token, 'colleague@example.com', 'viewer'));
    expect(onEnded).toHaveBeenLastCalledWith('ended');
    stops.forEach((stop) => stop());
  });

  it('goes on in a tab the browser tells of its end only after a new sign-in', () => {
    const onEnded = vi.fn();
    const stop = onSessionEndedElsewhere(onEnded);
    const token = ['session', 'access'].join('-');
    persistSession(token, 'user@example.com', 'viewer');
    window.dispatchEvent(new StorageEvent('storage', { key: 'token', oldValue: 'earlier', newValue: '' }));
    window.dispatchEvent(new StorageEvent('storage', { key: 'token', oldValue: '', newValue: token }));
    expect(onEnded).not.toHaveBeenCalled();
    stop();
  });

  // A sign-in of another account in another tab (on a sign-in page left open there from before
  // this tab signed in) replaces the session this tab shows without a logout: this tab ends, so
  // none of its requests goes out as that account.
  describe('signed into in another tab', () => {
    const [first, renewed, next] = ['first', 'renewed', 'next'].map((part) => [part, 'access'].join('-'));
    let onEnded: Mock<() => void>;
    let stop: () => void;

    beforeEach(() => {
      persistSession(first, 'analyst@example.org', 'viewer', 'microsoft');
      onEnded = vi.fn<() => void>();
      stop = onSessionEndedElsewhere(onEnded);
    });

    afterEach(() => {
      stop();
    });

    it('as another account, ends in this tab', async () => {
      const tabB = await otherTab();

      inAnotherTab(() => tabB.persistSession(next, 'colleague@example.org', 'viewer', 'microsoft'));

      expect(onEnded).toHaveBeenCalledTimes(1);
    });

    it('as the same account, goes on: the token is replaced, the account stays', async () => {
      const tabB = await otherTab();

      // An administrator changed the account's role since this tab signed in.
      inAnotherTab(() => tabB.persistSession(next, 'analyst@example.org', 'admin', 'microsoft'));

      expect(onEnded).not.toHaveBeenCalled();
    });

    it('goes on when the other tab renews the token, and ends when it logs out', async () => {
      const tabB = await otherTab();

      inAnotherTab(() => tabB.updateSessionToken(renewed));
      expect(onEnded).not.toHaveBeenCalled();

      inAnotherTab(() => tabB.clearSession());
      expect(onEnded).toHaveBeenCalledTimes(1);
    });
  });
});
