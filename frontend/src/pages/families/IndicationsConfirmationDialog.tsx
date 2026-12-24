import React from 'react';
import ModalDialog from '../../components/ModalDialog';
import type { PgtIndicationOut } from '../../lib/apiSchema.generated';
import { describeCausalVariants } from '../../lib/causalVariants';
import {
  describeClearDonor,
  describePgtMembers,
  describeRoiSpan,
  describeWhoseTests,
  type StatedMember,
} from './signedPgtWording';
import SignOutFailure from './SignOutFailure';

/** An indication as the sign-out's confirmation lists it: what its embryo calls were made for, not what
 * the analysis found (`signout_indications.py`). */
export type ConfirmedIndication = Pick<
  PgtIndicationOut,
  | 'position'
  | 'label'
  | 'region_of_interest'
  | 'inheritance_model'
  | 'clear_donor'
  | 'causal_variants'
  | 'causal_variants_outside'
  | 'carrier_tests_of'
> & { members: StatedMember[] };

export const INDICATIONS_CHANGED =
  'Nothing was signed out: the indications changed after this dialog listed them. They are listed again as they are now. Read them, and confirm again.';

/**
 * The signer confirms the indications a PGT family's embryo calls were made for as exactly those
 * of the request, each with its region, model, causal variants and members' statuses and carrier tests, and
 * whose tests the calls rest on: CoGA cannot know whether one is missing (the owner's decision of
 * 2026-12-17). The sign-out carries the fingerprint of the indications listed here, so it covers these and
 * no others.
 */
const IndicationsConfirmationDialog: React.FC<{
  indications: readonly ConfirmedIndication[];
  message: string;
  changed: boolean;
  /** Why the sign-out made with the confirmation failed; null when it did not. */
  error: string | null;
  canConfirm: boolean;
  isPending: boolean;
  onClose: () => void;
  onConfirm: () => void;
}> = ({ indications, message, changed, error, canConfirm, isPending, onClose, onConfirm }) => (
  <ModalDialog
    label="Confirm the indications"
    className="modal-surface surface-card report-qc-ack-modal"
    closeOnBackdrop={false}
    onClose={onClose}
  >
    <h2 className="report-paragraph">
      <strong>Confirm the indications</strong>
    </h2>
    {changed ? (
      <p className="report-signed-warning" role="alert">
        {INDICATIONS_CHANGED}
      </p>
    ) : null}
    <p className="report-paragraph">{message}</p>
    <ol className="report-signed-list" aria-label="Indications">
      {indications.map((indication) => {
        const roi = indication.region_of_interest;
        const members = describePgtMembers(indication.members);
        return (
          <li key={indication.position}>
            <strong>
              Indication {indication.position}: {indication.label}
            </strong>
            {roi ? ` — region of interest ${roi.label} (${describeRoiSpan(roi)})` : ''}
            , inheritance model {indication.inheritance_model}.
            {indication.clear_donor ? ` ${describeClearDonor(indication.clear_donor)}` : ''}
            {` ${describeCausalVariants(indication)}.`}
            {members ? ` Members and their statuses for it: ${members}.` : ' It lists no member’s status.'}
            {indication.carrier_tests_of.length ? ` ${describeWhoseTests(indication.carrier_tests_of)}` : ''}
          </li>
        );
      })}
    </ol>
    <SignOutFailure error={error} />
    <div className="inline-actions modal-actions">
      <button type="button" className="form-button" onClick={onClose}>
        Cancel
      </button>
      <button type="button" className="form-button" disabled={!canConfirm || isPending} onClick={onConfirm}>
        Confirm and sign out
      </button>
    </div>
  </ModalDialog>
);

export default IndicationsConfirmationDialog;
