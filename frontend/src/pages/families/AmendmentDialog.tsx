import React, { useState } from 'react';

import ModalDialog from '../../components/ModalDialog';
import type { ReportAmendment } from '../../lib/apiSchema.generated';
import { formatUtcMinute } from '../../lib/format';
import { AMENDMENT_CATEGORIES, type AmendmentCategory } from './amendment';
import SignOutFailure from './SignOutFailure';

/** The signed version a new sign-out amends, as the refusal names it (`signout_amendment.py`). */
export interface AmendedVersion {
  version: number;
  report_code: string | null;
  signed_out_by: string;
  signed_out_at: string;
}

/**
 * The signer says why an analysis with a signed version is signed out again: a category and a
 * reason, frozen in the new version. The EPD report may quote the version before by its report
 * code, and its author reads here why there is another.
 */
const AmendmentDialog: React.FC<{
  amends: AmendedVersion;
  message: string;
  /** Another version was signed since the dialog opened: `amends` is that one. */
  changed: boolean;
  /** Why the sign-out made with the reason failed; null when it did not. */
  error: string | null;
  isPending: boolean;
  onClose: () => void;
  onConfirm: (amendment: ReportAmendment) => void;
}> = ({ amends, message, changed, error, isPending, onClose, onConfirm }) => {
  const [category, setCategory] = useState<AmendmentCategory | null>(null);
  const [reason, setReason] = useState('');
  return (
    <ModalDialog
      label="Reason for a new version"
      className="modal-surface surface-card report-qc-ack-modal"
      closeOnBackdrop={false}
      discardMessage="Discard the reason you have typed?"
      onClose={onClose}
    >
      <h2 className="report-paragraph">
        <strong>Why is this analysis signed out again?</strong>
      </h2>
      {changed ? (
        <p className="report-signed-warning" role="alert">
          Nothing was signed out: version {amends.version} was signed after this dialog opened. Read it, and confirm
          that your reason still holds.
        </p>
      ) : null}
      <p className="report-paragraph">
        Version {amends.version}
        {amends.report_code ? ` (report code ${amends.report_code})` : ''} was signed out by {amends.signed_out_by} on{' '}
        {formatUtcMinute(amends.signed_out_at)}. {message}
      </p>
      <fieldset className="choice-list">
        <legend className="report-footer-label">Category (required)</legend>
        {(Object.keys(AMENDMENT_CATEGORIES) as AmendmentCategory[]).map((option) => (
          <label key={option}>
            <input
              type="radio"
              name="amendment-category"
              checked={category === option}
              onChange={() => setCategory(option)}
            />
            <span>
              {AMENDMENT_CATEGORIES[option].label}{' '}
              <span className="table-subtle">{AMENDMENT_CATEGORIES[option].meaning}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <label className="report-footer-label" htmlFor="amendment-reason">
        Reason (required)
      </label>
      <textarea
        id="amendment-reason"
        className="variant-review-textarea"
        rows={3}
        maxLength={2000}
        value={reason}
        onChange={(event) => setReason(event.target.value)}
      />
      <SignOutFailure error={error} />
      <div className="inline-actions modal-actions">
        <button type="button" className="form-button" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={category === null || !reason.trim() || isPending}
          onClick={() => category && onConfirm({ version: amends.version, category, reason: reason.trim() })}
        >
          Sign out the new version
        </button>
      </div>
    </ModalDialog>
  );
};

export default AmendmentDialog;
