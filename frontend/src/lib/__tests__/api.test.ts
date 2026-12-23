import type { InternalAxiosRequestConfig } from 'axios';
import { renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import api, {
  endExpiredSession,
  endServerSession,
  hasAuthorizationHeader,
  LOGOUT_WAITS_FOR_EVENTS_MS,
  normalizeApiTransportError,
  resolveApiUrl,
  SESSION_ENDED_UNDER_WORK,
  shouldAttachStoredToken,
} from '../api';
import { inAnotherTab } from '../../test/otherTab';
import { clearSession, expireSession, getAuthToken, keepIdleMinutes, persistSession } from '../auth';
import { useUnsavedWork } from '../unsavedWork';

describe('api auth header handling', () => {
  it('detects authorization headers regardless of casing', () => {
    expect(hasAuthorizationHeader({ Authorization: 'Bearer fresh-token' })).toBe(true);
    expect(hasAuthorizationHeader({ authorization: 'Bearer fresh-token' })).toBe(true);
    expect(hasAuthorizationHeader({ 'X-Test': 'value' })).toBe(false);
  });

  it('does not attach stored tokens to auth endpoints', () => {
    expect(shouldAttachStoredToken('/auth/login')).toBe(false);
    expect(shouldAttachStoredToken('/auth/signup')).toBe(false);
    expect(shouldAttachStoredToken('/auth/config')).toBe(false);
    expect(shouldAttachStoredToken('/auth/cas/session')).toBe(false);
    expect(shouldAttachStoredToken('/auth/token')).toBe(false);
  });

  it('normalizes slashes when resolving relative API URLs', () => {
    expect(resolveApiUrl('/families/F1', '/api/')).toBe('/api/families/F1');
    expect(resolveApiUrl('families/F1', '/api')).toBe('/api/families/F1');
    expect(resolveApiUrl('families/F1', '/api///')).toBe('/api/families/F1');
    expect(resolveApiUrl('https://example.org/files/a.bam', '/api')).toBe('https://example.org/files/a.bam');
  });

  it('does not override an explicit authorization header', () => {
    expect(
      shouldAttachStoredToken('/auth/me', {
        Authorization: 'Bearer fresh-token',
      })
    ).toBe(false);
  });

  it('still attaches the stored token to normal API requests without headers', () => {
    expect(shouldAttachStoredToken('/families/F1')).toBe(true);
  });

  it('normalizes raw transport errors before callers inspect the message', () => {
    const error = Object.assign(new Error('Network Error'), { request: {} });

    normalizeApiTransportError(error, '/api');

    expect(error.message).toBe(
      'Unable to reach the API at /api. Check that the backend, Postgres, and ClickHouse services are running.'
    );
  });
});

describe('an expired session', () => {
  it('signs in again to the page the session expired on', () => {
    persistSession('session-token', 'analyst', 'viewer');
    const replace = vi.fn();
    endExpiredSession({ pathname: '/families/F1/small-variants', search: '?project_id=P1', hash: '#v2', replace });

    expect(getAuthToken()).toBeNull();
    // As RequireAuth writes it: the page's path, query string and hash, percent-encoded, never the
    // dashboard.
    expect(replace).toHaveBeenCalledWith('/login?next=%2Ffamilies%2FF1%2Fsmall-variants%3Fproject_id%3DP1%23v2');
  });

  it('stays on a sign-in page or the sign-up, which shows the refusal itself', () => {
    const replace = vi.fn();
    for (const pathname of ['/login', '/login/emergency', '/signup']) {
      endExpiredSession({ pathname, search: '', hash: '', replace });
    }
    expect(replace).not.toHaveBeenCalled();
  });
});

// The API client's own handling of an answer, through its interceptors: the wiring, not only
// the functions they call.
describe('a request through the API client', () => {
  const answers = vi.fn<(config: InternalAxiosRequestConfig) => Promise<never>>();
  let adapter: typeof api.defaults.adapter;

  beforeEach(() => {
    adapter = api.defaults.adapter;
    api.defaults.adapter = answers;
    // A sign-in page: the expired session is ended without navigating away, which jsdom cannot.
    window.history.replaceState(null, '', '/login');
    keepIdleMinutes(60);
    persistSession('session-token', 'analyst', 'viewer');
  });

  afterEach(() => {
    api.defaults.adapter = adapter;
    answers.mockReset();
    window.history.replaceState(null, '', '/');
  });

  const refusedWith = (status: number) =>
    answers.mockImplementation(async (config) => {
      throw Object.assign(new Error(`Request failed with status code ${status}`), { config, response: { status } });
    });

  // The same account signs in again in another tab, and the reads that waited for it are answered.
  const signInAgain = async (reads: Promise<{ data: unknown }>[]) => {
    answers.mockImplementation(async (config) => ({ data: ['F1'], status: 200, config }) as never);
    inAnotherTab(() => persistSession('next-token', 'analyst', 'viewer'));
    expect((await Promise.all(reads)).map(({ data }) => data)).toEqual(reads.map(() => ['F1']));
  };

  it("carries the session's token, and ends the session only when the API refuses it (401)", async () => {
    refusedWith(500);
    await expect(api.get('/families')).rejects.toMatchObject({ response: { status: 500 } });
    expect(answers.mock.calls[0][0].headers.Authorization).toBe('Bearer session-token');
    expect(getAuthToken()).toBe('session-token');

    refusedWith(401);
    await expect(api.get('/families')).rejects.toMatchObject({ response: { status: 401 } });
    expect(getAuthToken()).toBeNull();
  });

  // REQ-SEC-009. Before any clock was read: a question of the browser's own (window.confirm) stops
  // the page's timers, and whoever answers it the next morning would act as the user.
  it('goes without the token once the session has locked, and a refused read then waits for a sign-in', async () => {
    refusedWith(401);
    localStorage.setItem('last_use', String(Date.now() - 60 * 60_000));
    await expect(api.post('/families/F1/reviews')).rejects.toMatchObject({ response: { status: 401 } });

    const { unmount } = renderHook(() => useUnsavedWork(() => true));
    const reads = [api.get('/families')];
    await vi.waitFor(() => expect(answers).toHaveBeenCalledTimes(2));
    expect(answers.mock.calls.map(([config]) => config.headers.Authorization)).toEqual([undefined, undefined]);
    // The lock ends the session (lib/idleLock): the read was not sent again before then.
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(answers).toHaveBeenCalledTimes(2);
    expireSession();
    await signInAgain(reads);
    unmount();
  });

  it('keeps a session that replaced the one a late refusal is of', async () => {
    answers.mockImplementation(async (config) => {
      // The user signed in again in another tab while the request was under way.
      persistSession('next-token', 'analyst', 'viewer');
      throw Object.assign(new Error('refused'), { config, response: { status: 401 } });
    });
    await expect(api.get('/families')).rejects.toMatchObject({ response: { status: 401 } });
    expect(getAuthToken()).toBe('next-token');
  });

  it('asks a page kept for its unsaved work to sign in at a refused save, not at each refused read', async () => {
    const asked = vi.fn();
    window.addEventListener(SESSION_ENDED_UNDER_WORK, asked);
    const { unmount } = renderHook(() => useUnsavedWork(() => true));
    refusedWith(401);

    const reads = [api.get('/families')];
    await vi.waitFor(() => expect(asked).toHaveBeenCalledTimes(1));
    // Without a session now: the page's repeated reads say nothing new, a save does.
    reads.push(api.get('/families/F1'));
    await vi.waitFor(() => expect(answers).toHaveBeenCalledTimes(2));
    await expect(api.put('/families/F1', {})).rejects.toBeDefined();
    expect(asked).toHaveBeenCalledTimes(2);

    await signInAgain(reads);
    unmount();
    window.removeEventListener(SESSION_ENDED_UNDER_WORK, asked);
  });

  it('holds a read refused under unsaved work until its account signs in again, and sends it then, once', async () => {
    const { unmount } = renderHook(() => useUnsavedWork(() => true));
    refusedWith(401);
    const read = api.get('/families', { params: { page: 2 } });
    await vi.waitFor(() => expect(getAuthToken()).toBeNull());

    await signInAgain([read]);
    expect(answers).toHaveBeenCalledTimes(2);
    expect(answers.mock.calls[1][0]).toMatchObject({ url: '/families', params: { page: 2 } });
    expect(answers.mock.calls[1][0].headers.Authorization).toBe('Bearer next-token');
    unmount();
  });

  it('gives up a read refused under unsaved work when another account signs in', async () => {
    const { unmount } = renderHook(() => useUnsavedWork(() => true));
    refusedWith(401);
    const read = api.get('/families');
    await vi.waitFor(() => expect(getAuthToken()).toBeNull());

    inAnotherTab(() => persistSession('other-token', 'colleague', 'viewer'));

    await expect(read).rejects.toMatchObject({ response: { status: 401 } });
    expect(answers).toHaveBeenCalledTimes(1);
    unmount();
  });

  it('gives up a read that waited at a logout, whoever signs in after it', async () => {
    const { unmount } = renderHook(() => useUnsavedWork(() => true));
    refusedWith(401);
    const given = vi.fn();
    void api.get('/families').then(given, given);
    await vi.waitFor(() => expect(getAuthToken()).toBeNull());

    clearSession();
    await vi.waitFor(() => expect(given).toHaveBeenCalledTimes(1));
    expect(given.mock.calls[0][0]).toMatchObject({ response: { status: 401 } });

    // The same account, or another, signs in, its session expires, and it signs in again.
    for (const username of ['analyst', 'analyst', 'colleague', 'colleague']) {
      inAnotherTab(() => persistSession(`${username}-token`, username, 'viewer'));
      inAnotherTab(expireSession);
    }
    await new Promise((resolve) => setTimeout(resolve));
    expect(answers).toHaveBeenCalledTimes(1);
    unmount();
  });

  it('says the API cannot be reached when a request gets no answer', async () => {
    answers.mockImplementation(async (config) => {
      throw Object.assign(new Error('Network Error'), { config, request: {} });
    });

    await expect(api.get('/families')).rejects.toThrow(/^Unable to reach the API at /);
    // Not an answer from the API: the session stays.
    expect(getAuthToken()).toBe('session-token');
  });
});

// The logout ends the session on the server too (POST /auth/logout): every token of the account
// is refused from then on, on every device. It goes after the logout's last UI events are
// answered, which a token it ended would see refused.
describe('the logout on the server', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const deferred = () => {
    let resolve: () => void = () => undefined;
    const promise = new Promise<void>((done) => {
      resolve = done;
    });
    return { promise, resolve };
  };

  it("goes once the flushed events are answered, with the session's token, surviving the page", async () => {
    const flushed = deferred();
    const ended = endServerSession('session-token', flushed.promise);
    await Promise.resolve();
    expect(fetchMock).not.toHaveBeenCalled();

    flushed.resolve();
    await ended;

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe('/api/auth/logout');
    expect(init.method).toBe('POST');
    expect(init.keepalive).toBe(true);
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer session-token');
  });

  it('goes after a short wait when the events are not answered, and once only', async () => {
    vi.useFakeTimers();
    const ended = endServerSession('session-token', new Promise<void>(() => undefined));

    await vi.advanceTimersByTimeAsync(LOGOUT_WAITS_FOR_EVENTS_MS - 1);
    expect(fetchMock).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    await ended;
    window.dispatchEvent(new Event('pagehide'));

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('goes at once when the page is closed while it waits', async () => {
    vi.useFakeTimers();
    void endServerSession('session-token', new Promise<void>(() => undefined));

    window.dispatchEvent(new Event('pagehide'));
    expect(fetchMock).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(LOGOUT_WAITS_FOR_EVENTS_MS);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('goes also when the flush failed, and ends quietly when the request does', async () => {
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await expect(endServerSession('session-token', Promise.reject(new Error('flush failed')))).resolves.toBeUndefined();

    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('sends nothing without a token', async () => {
    await endServerSession(null);

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('still completes when window is unavailable', async () => {
    vi.stubGlobal('window', undefined);

    await expect(endServerSession('session-token')).resolves.toBeUndefined();

    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/api/auth/logout');
  });
});
