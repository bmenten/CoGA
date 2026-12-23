import { useEffect, useId, useLayoutEffect, useState } from 'react';
import { endExpiredSession, SESSION_ENDED_UNDER_WORK } from '../lib/api';
import { getStoredUsername, isSessionLocked, onSignedInAgainElsewhere } from '../lib/auth';
import { discardUnsavedWork } from '../lib/unsavedWork';
import ModalDialog from './ModalDialog';

const TEXT = {
  ended: {
    title: 'Your session has ended',
    message:
      'This page holds changes you have not saved. Sign in again in a new tab with the same account, then come back to this one and save them.',
  },
  locked: {
    title: 'CoGA is locked',
    message:
      'Nobody used CoGA for a while. This page keeps what you had not saved. Sign in again in a new tab with the same account, then come back to this one.',
  },
  'signed-in': {
    title: 'You are signed in again',
    message: 'Save the changes on this page now.',
  },
};

// The dialog opens under whatever the user is doing, so the focus goes to the way to sign in, not to
// its first button: a key pressed at that moment, or to wake the computer, gives no work up.
const takeFocus = (element: HTMLElement | null): void => element?.focus();

/**
 * Shown when the session ends under unsaved work, which the page then keeps: the user signs in
 * again in a new tab, whose session this tab shares, and saves here. Closing the dialog goes back
 * to the work; a save without a session opens it again.
 *
 * Under a session that locked (`lib/idleLock`) nothing of the page can be seen, selected, searched
 * or printed, and the dialog does not close, until the same account has signed in again. A sign-in
 * of another account ends the page (`Layout`).
 */
const SessionEndedDialog = () => {
  const headingId = useId();
  const [state, setState] = useState<'closed' | keyof typeof TEXT>('closed');
  const locked = state === 'locked';

  useEffect(() => {
    let account: string | null = null;
    const open = () => {
      account = getStoredUsername();
      setState((current) => (current === 'locked' || isSessionLocked() ? 'locked' : 'ended'));
    };
    window.addEventListener(SESSION_ENDED_UNDER_WORK, open);
    const stop = onSignedInAgainElsewhere(() => {
      if (getStoredUsername() !== account) return;
      setState((current) => (current === 'closed' ? current : 'signed-in'));
    });
    return () => {
      window.removeEventListener(SESSION_ENDED_UNDER_WORK, open);
      stop();
    };
  }, []);

  // The whole document, not only the layout: tooltips are drawn beside it, and the browser's tab
  // names the family.
  useLayoutEffect(() => {
    if (!locked) return undefined;
    const pageTitle = document.title;
    document.title = TEXT.locked.title;
    document.body.style.visibility = 'hidden';
    return () => {
      document.title = pageTitle;
      document.body.style.visibility = '';
    };
  }, [locked]);

  if (state === 'closed') return null;

  const close = () => setState('closed');
  return (
    // Also while the document around it is hidden.
    <div style={{ visibility: 'visible' }}>
      <ModalDialog
        onClose={locked ? () => undefined : close}
        labelledBy={headingId}
        closeOnBackdrop={false}
        confirmDiscard={false}
        backdropClassName={locked ? 'modal-backdrop modal-backdrop--opaque' : undefined}
      >
        <div className="space-y-2">
          <h2 id={headingId} className="section-title">
            {TEXT[state].title}
          </h2>
          <p className="section-copy" role="status">
            {TEXT[state].message}
          </p>
        </div>
        <div className="inline-actions modal-actions">
          {state !== 'signed-in' && (
            <button
              type="button"
              className="button-ghost"
              onClick={() => {
                discardUnsavedWork();
                endExpiredSession();
              }}
            >
              Leave without saving
            </button>
          )}
          {!locked && (
            <button
              type="button"
              className={state === 'ended' ? 'button-secondary' : 'form-button'}
              onClick={close}
            >
              Back to my changes
            </button>
          )}
          {state !== 'signed-in' && (
            <a ref={takeFocus} className="form-button" href="/login" target="_blank" rel="noopener noreferrer">
              Sign in in a new tab
            </a>
          )}
        </div>
      </ModalDialog>
    </div>
  );
};

export default SessionEndedDialog;
