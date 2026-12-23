// The idle lock (REQ-SEC-009): a session that no tab used for the minutes the server sets ends in
// every tab, whether its page stayed open, the computer slept or the tab was opened again; only the
// user's input is use. Times are read from a made-up clock; tokens are put together here.
import { act, fireEvent, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from 'vitest';

import { accessToken } from '../../test/accessToken';
import { inAnotherTab } from '../../test/otherTab';
import { SESSION_ENDED_UNDER_WORK } from '../api';
import { expireSession, getAuthToken, isAuthenticated, isSessionLocked, keepIdleMinutes, markSessionUsed, persistSession } from '../auth';
import { useIdleLock } from '../idleLock';
import { useUnsavedWork } from '../unsavedWork';

const MINUTE = 60_000;
const NOW = Date.parse('2026-12-23T09:00:00Z');
const realLocation = window.location;

let replace: Mock;
let reload: Mock;
let requests: Mock;

const openPage = (pathname: string) => {
  const location = { ...realLocation, pathname, search: '', hash: '', replace, reload };
  Object.defineProperty(window, 'location', { configurable: true, value: location });
};

const signIn = () =>
  persistSession(accessToken('analyst-object-id', NOW + 24 * 60 * MINUTE), 'analyst@example.org', 'analyst');

// Time that passes with the page open; and with the computer asleep, when no timer runs.
const wait = (minutes: number) => act(() => void vi.advanceTimersByTime(minutes * MINUTE));
const sleep = (minutes: number) => vi.setSystemTime(Date.now() + minutes * MINUTE);

const sentEvents = () =>
  requests.mock.calls.flatMap(([, init]) => (JSON.parse((init as { body: string }).body) as { events: unknown[] }).events);

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
  localStorage.clear();
  replace = vi.fn();
  reload = vi.fn();
  requests = vi.fn(() => Promise.resolve({ ok: true }));
  vi.stubGlobal('fetch', requests);
  openPage('/families/FAM1');
  keepIdleMinutes(60);
  signIn();
});

afterEach(() => {
  Object.defineProperty(window, 'location', { configurable: true, value: realLocation });
  vi.useRealTimers();
});

describe('useIdleLock', () => {
  it('says so a minute before, then ends the session, records it and asks to sign in again', () => {
    const { result } = renderHook(() => useIdleLock());
    wait(58.9);
    expect(result.current).toBe('open');
    wait(0.2);
    expect(result.current).toBe('locks-soon');
    expect(isAuthenticated()).toBe(true);

    wait(1);

    expect(result.current).toBe('locked');
    expect(getAuthToken()).toBeNull();
    expect(replace).toHaveBeenCalledExactlyOnceWith('/login?next=%2Ffamilies%2FFAM1');
    expect(sentEvents()).toEqual([expect.objectContaining({ event_type: 'lock', path: '/families/FAM1' })]);
  });

  it.each([
    ['a key', () => fireEvent.keyDown(document.body, { key: 'a' })],
    ['the mouse', () => fireEvent.pointerMove(document.body)],
    ['a click or touch', () => fireEvent.pointerDown(document.body)],
    ['the wheel', () => fireEvent.wheel(document.body)],
  ])('goes on while the user uses %s, also where the page keeps the event to itself', (_input, use) => {
    const stop = (event: Event) => event.stopPropagation();
    ['keydown', 'pointermove', 'pointerdown', 'wheel'].forEach((type) => document.body.addEventListener(type, stop));
    const { result } = renderHook(() => useIdleLock());
    wait(59.5);
    expect(result.current).toBe('locks-soon');

    act(() => void use());

    expect(result.current).toBe('open');
    wait(58);
    expect(isAuthenticated()).toBe(true);
    wait(2);
    expect(isAuthenticated()).toBe(false);
    ['keydown', 'pointermove', 'pointerdown', 'wheel'].forEach((type) => document.body.removeEventListener(type, stop));
  });

  it('finds the session locked after a sleep, at the first touch, which does not open it again', () => {
    renderHook(() => useIdleLock());
    wait(1);
    sleep(8 * 60);

    act(() => void fireEvent.pointerMove(document.body));

    expect(getAuthToken()).toBeNull();
    expect(isSessionLocked()).toBe(true);
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it('finds the session locked as a hidden tab is shown, before any timer runs', () => {
    renderHook(() => useIdleLock());
    sleep(61);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it('locks a tab opened again at once', () => {
    sleep(61);
    renderHook(() => useIdleLock());
    expect(getAuthToken()).toBeNull();
    expect(replace).toHaveBeenCalledExactlyOnceWith('/login?next=%2Ffamilies%2FFAM1');
  });

  it('leaves this tab open while another tab is used, and locks it with that one', () => {
    const { result } = renderHook(() => useIdleLock());
    for (let quarter = 0; quarter < 8; quarter += 1) {
      wait(15);
      inAnotherTab(markSessionUsed);
    }
    expect(result.current).toBe('open');
    expect(isAuthenticated()).toBe(true);

    wait(60);
    expect(replace).toHaveBeenCalledTimes(1);
  });

  it('opens at a new sign-in in another tab, and locks again', () => {
    const { result } = renderHook(() => useIdleLock());
    wait(60);
    inAnotherTab(signIn);
    wait(1);
    expect(result.current).toBe('open');
    expect(isAuthenticated()).toBe(true);
    wait(59);
    expect(getAuthToken()).toBeNull();
    expect(replace).toHaveBeenCalledTimes(2);
  });

  it('keeps a page with unsaved work, also one whose session had expired before', () => {
    const ended = vi.fn();
    window.addEventListener(SESSION_ENDED_UNDER_WORK, ended);
    renderHook(() => useUnsavedWork(() => true));
    renderHook(() => useIdleLock());
    wait(30);
    expireSession();
    wait(29.5);
    expect(ended).not.toHaveBeenCalled();

    wait(0.5);

    expect(ended).toHaveBeenCalledTimes(1);
    expect(replace).not.toHaveBeenCalled();
    window.removeEventListener(SESSION_ENDED_UNDER_WORK, ended);
  });

  it.each(['/login', '/login/emergency', '/signup'])('ends the session and stays on %s', (pathname) => {
    openPage(pathname);
    renderHook(() => useIdleLock());
    wait(60);
    expect(getAuthToken()).toBeNull();
    expect(replace).not.toHaveBeenCalled();
  });

  it('loads a page again that Back brings as the browser had kept it', () => {
    renderHook(() => useIdleLock());
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: false }));
    expect(reload).not.toHaveBeenCalled();
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
