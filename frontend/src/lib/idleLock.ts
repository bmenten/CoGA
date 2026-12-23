// The idle lock (REQ-SEC-009): a session that no tab of the browser used for the minutes the server
// sets (`SESSION_IDLE_MINUTES`) ends in every tab, and the next sign-in asks for the credentials.
//
// The time of the last use is in the storage the tabs share (`lib/auth`), and is read against the
// clock, never counted: a computer that slept, or a tab opened again, finds its session locked at
// once, and a tab nobody looks at stays open while another one is used. Only the user's own input
// is use; what the page does by itself (a list it asks for again, telemetry, a renewed token) is not.
import { useEffect, useState } from 'react';
import { endExpiredSession } from './api';
import { isAuthenticated, isSessionLocked, markSessionUsed, sessionLocksIn } from './auth';
import { flushUiEventsNow, logUiEvent } from './telemetry';

const USE_EVENTS = ['pointerdown', 'pointermove', 'keydown', 'wheel'] as const;
// How often the clock is read, and at most how often use is noted.
const STEP_MS = 1000;
/** How long before it locks the page says so. */
export const LOCK_NOTICE_MS = 60_000;

/** End the locked session in every tab, with the lock recorded under the user who left it. */
const lockSession = (): void => {
  logUiEvent({
    event_type: 'lock',
    category: 'session',
    label: 'Session locked',
    path: window.location.pathname + window.location.search,
  });
  void flushUiEventsNow();
  endExpiredSession();
};

type IdleLock = 'open' | 'locks-soon' | 'locked';

/** Lock the session once it went unused for too long, and say how the lock stands: a sign-in in any
 * tab opens it again. Mounted once. */
export function useIdleLock(): IdleLock {
  const [state, setState] = useState<IdleLock>('open');

  useEffect(() => {
    let locked = false;
    let usedAt = 0;
    const check = (): void => {
      const lockedNow = isSessionLocked();
      if (lockedNow && !locked) lockSession();
      locked = lockedNow;
      const locksSoon = isAuthenticated() && sessionLocksIn() <= LOCK_NOTICE_MS;
      setState(locked ? 'locked' : locksSoon ? 'locks-soon' : 'open');
    };
    const onUse = (): void => {
      if (Math.abs(Date.now() - usedAt) < STEP_MS) return;
      usedAt = Date.now();
      markSessionUsed();
      check();
    };
    // Back to a page the browser had kept as it was: it shows what it held then, and has not
    // followed what became of the session since.
    const onPageShow = (event: PageTransitionEvent): void => {
      if (event.persisted) window.location.reload();
    };

    check();
    const timer = setInterval(check, STEP_MS);
    USE_EVENTS.forEach((type) => window.addEventListener(type, onUse, { capture: true, passive: true }));
    document.addEventListener('visibilitychange', check);
    window.addEventListener('pageshow', onPageShow);
    return () => {
      clearInterval(timer);
      USE_EVENTS.forEach((type) => window.removeEventListener(type, onUse, { capture: true }));
      document.removeEventListener('visibilitychange', check);
      window.removeEventListener('pageshow', onPageShow);
    };
  }, []);

  return state;
}
