import { useEffect } from 'react';
import { useBlocker, type BlockerFunction } from 'react-router';
import { isSignedOutPage } from '../lib/auth';
import { confirmLeavingPage, hasUnsavedWork } from '../lib/unsavedWork';

/**
 * Whether a navigation can take the page's forms with it: to another page, or Back and Forward to
 * another state of this one. A page that changes its own query string keeps its forms. The way to
 * a sign-in page is always free: a logout has asked already, and a session that ended leaves none.
 */
const leavesPage: BlockerFunction = ({ currentLocation, nextLocation, historyAction }) =>
  !isSignedOutPage(nextLocation.pathname) &&
  (currentLocation.pathname !== nextLocation.pathname ||
    (historyAction === 'POP' && currentLocation.search !== nextLocation.search));

/**
 * Asks before the app opens another page over unsaved work (`lib/unsavedWork`). It decides once
 * the page has rendered: a dialog that closes as its save opens the next page holds nothing by
 * then, and nothing is asked. Mounted once, inside the app's data router.
 */
const UnsavedWorkGuard = () => {
  const blocker = useBlocker((navigation) => leavesPage(navigation) && hasUnsavedWork());

  useEffect(() => {
    if (blocker.state !== 'blocked') return;
    if (confirmLeavingPage()) blocker.proceed();
    else blocker.reset();
  }, [blocker]);

  return null;
};

export default UnsavedWorkGuard;
