import { useEffect, useId, useState } from 'react';
import { endExpiredSession, SESSION_ENDED_UNDER_WORK } from '../lib/api';
import { onSignedInAgainElsewhere } from '../lib/auth';
import { discardUnsavedWork } from '../lib/unsavedWork';
import ModalDialog from './ModalDialog';

/**
 * Shown when the session ends under unsaved work, which the page then keeps: the user signs in
 * again in a new tab, whose session this tab shares, and saves here. Closing the dialog goes back
 * to the work; a save without a session opens it again.
 */
const SessionEndedDialog = () => {
  const headingId = useId();
  const [state, setState] = useState<'closed' | 'ended' | 'signed-in'>('closed');

  useEffect(() => {
    const open = () => setState('ended');
    window.addEventListener(SESSION_ENDED_UNDER_WORK, open);
    const stop = onSignedInAgainElsewhere(() =>
      setState((current) => (current === 'ended' ? 'signed-in' : current)),
    );
    return () => {
      window.removeEventListener(SESSION_ENDED_UNDER_WORK, open);
      stop();
    };
  }, []);

  if (state === 'closed') return null;

  const close = () => setState('closed');
  return (
    <ModalDialog onClose={close} labelledBy={headingId} closeOnBackdrop={false} confirmDiscard={false}>
      <div className="space-y-2">
        <h2 id={headingId} className="section-title">
          {state === 'ended' ? 'Your session has ended' : 'You are signed in again'}
        </h2>
        <p className="section-copy" role="status">
          {state === 'ended'
            ? 'This page holds changes you have not saved. Sign in again in a new tab with the same account, then come back to this one and save them.'
            : 'Save the changes on this page now.'}
        </p>
      </div>
      <div className="inline-actions modal-actions">
        {state === 'ended' ? (
          <>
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
            <button type="button" className="button-secondary" onClick={close}>
              Back to my changes
            </button>
            <a className="form-button" href="/login" target="_blank" rel="noopener noreferrer">
              Sign in in a new tab
            </a>
          </>
        ) : (
          <button type="button" className="form-button" onClick={close}>
            Back to my changes
          </button>
        )}
      </div>
    </ModalDialog>
  );
};

export default SessionEndedDialog;
