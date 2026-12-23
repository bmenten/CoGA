import React, { useState } from 'react';

import ModalDialog from '../../components/ModalDialog';
import type { ReportOutcome } from '../../lib/apiSchema.generated';
import SignOutFailure from './SignOutFailure';

/** The outcomes the signer chooses from, as the refusal that asks for one lists them
 * (`signout_outcome.py`): each in the words of the application, with what does not fit it. */
export interface OutcomeRefusal {
  message: string;
  /** What is on the report, each finding with its class. */
  reported: string[];
  options: { code: ReportOutcome['code']; label: string; contradicted_by: string[]; asks_reason: boolean }[];
  concerns_fingerprint: string;
  /** The report changed since the choice was made: it is asked again. */
  concerns_changed: boolean;
}

/**
 * The signer says what the analysis concludes (REQ-TRACE-031). Nothing is proposed or chosen
 * beforehand. A choice that does not fit the report is never refused: the dialog names what does
 * not fit it and asks for a reason, frozen with the choice.
 */
const OutcomeDialog: React.FC<{
  refusal: OutcomeRefusal;
  /** Why the sign-out made with the choice failed; null when it did not. */
  error: string | null;
  isPending: boolean;
  onClose: () => void;
  onConfirm: (outcome: ReportOutcome) => void;
}> = ({ refusal, error, isPending, onClose, onConfirm }) => {
  const [code, setCode] = useState<ReportOutcome['code'] | null>(null);
  const [reason, setReason] = useState('');
  const { message, reported, options, concerns_fingerprint, concerns_changed } = refusal;
  const chosen = options.find((option) => option.code === code);
  return (
    <ModalDialog
      label="Outcome of the analysis"
      className="modal-surface surface-card report-qc-ack-modal"
      closeOnBackdrop={false}
      discardMessage="Discard the outcome you have chosen?"
      onClose={onClose}
    >
      <h2 className="report-paragraph">
        <strong>What does this analysis conclude?</strong>
      </h2>
      {concerns_changed ? (
        <p className="report-signed-warning" role="alert">
          Nothing was signed out: the report changed after this dialog opened. Read what is on it now, and choose
          again.
        </p>
      ) : null}
      <p className="report-paragraph">{message}</p>
      {reported.length ? (
        <>
          <h3 className="report-subheading" id="outcome-reported">
            On the report
          </h3>
          <ul className="report-signed-list" aria-labelledby="outcome-reported">
            {reported.map((finding, index) => (
              <li key={index}>{finding}</li>
            ))}
          </ul>
        </>
      ) : (
        <p className="report-paragraph">Nothing is on the report.</p>
      )}
      <fieldset className="choice-list">
        <legend className="report-footer-label">Analytical outcome (required)</legend>
        {options.map((option) => (
          <label key={option.code}>
            <input
              type="radio"
              name="analytical-outcome"
              checked={code === option.code}
              onChange={() => setCode(option.code)}
            />
            <span>{option.label}</span>
          </label>
        ))}
      </fieldset>
      {chosen?.contradicted_by.length ? (
        <div className="report-signed-warning" role="status">
          <strong>This does not fit:</strong> {chosen.contradicted_by.join(' ')}
        </div>
      ) : null}
      {chosen?.asks_reason ? (
        <>
          <label className="report-footer-label" htmlFor="outcome-reason">
            Reason for this outcome (required)
          </label>
          <textarea
            id="outcome-reason"
            className="variant-review-textarea"
            rows={3}
            maxLength={2000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </>
      ) : null}
      <SignOutFailure error={error} />
      <div className="inline-actions modal-actions">
        <button type="button" className="form-button" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={!chosen || (chosen.asks_reason && !reason.trim()) || isPending}
          onClick={() =>
            chosen &&
            onConfirm({
              code: chosen.code,
              reason: chosen.asks_reason ? reason.trim() : null,
              concerns_fingerprint,
            })
          }
        >
          Sign out with this outcome
        </button>
      </div>
    </ModalDialog>
  );
};

export default OutcomeDialog;
