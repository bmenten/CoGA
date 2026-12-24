import React, { useId, useState } from 'react';
import type { ImportDeliveryIssue } from '../../lib/apiSchema.generated';
import { isAdmin } from '../../lib/auth';
import ModalDialog from '../../components/ModalDialog';
import {
  ConflictMode,
  Delivery,
  approvableAgainToOverwrite,
  needsAChoice,
  needsAnOverwrite,
} from './importDeliveryState';

export const IssueList: React.FC<{
  issues: ImportDeliveryIssue[];
  tone: 'issue' | 'warning';
}> = ({ issues, tone }) => (
  <ul
    className={`space-y-1 text-xs ${tone === 'issue' ? 'text-(--color-variant-del)' : 'text-(--color-text-muted)'}`}
  >
    {issues.map((issue, index) => (
      <li key={`${issue.code}-${index}`}>
        {issue.message}
        {issue.path ? <code className="ml-1">{issue.path}</code> : null}
      </li>
    ))}
  </ul>
);

export type Decision =
  | { kind: 'approve'; deliveries: Delivery[]; dryRun: boolean }
  | { kind: 'refuse'; delivery: Delivery }
  | { kind: 'archive'; delivery: Delivery }
  | { kind: 'correct'; delivery: Delivery }
  | { kind: 'package'; delivery: Delivery };

interface ApproveDialogProps {
  deliveries: Delivery[];
  dryRun: boolean;
  // The delivery is the new state of a package folder that changed after its import: only an
  // overwrite ends the family's notice.
  changedFolder?: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (choice: {
    conflictMode: ConflictMode;
    acknowledged: boolean;
  }) => void;
}

/** Asks before deliveries are approved: what each is, its warnings, and for one whose family
 * exists, update or overwrite (an administrator's). Nothing is sent before the confirming
 * button is pressed. */
export const ApproveDialog: React.FC<ApproveDialogProps> = ({
  deliveries,
  dryRun,
  changedFolder = false,
  busy,
  onCancel,
  onConfirm,
}) => {
  const headingId = useId();
  const again =
    deliveries.length === 1 && approvableAgainToOverwrite(deliveries[0]);
  const existing =
    deliveries.length === 1 && (needsAChoice(deliveries[0]) || again);
  const overwriteOnly =
    existing && (again || needsAnOverwrite(deliveries[0]));
  const [conflictMode, setConflictMode] = useState<ConflictMode>(
    overwriteOnly ? 'overwrite' : existing ? 'update' : 'cancel'
  );
  const [acknowledged, setAcknowledged] = useState(false);
  const warned = deliveries.filter((delivery) => delivery.warnings.length > 0);
  const overwriteRefused =
    conflictMode === 'overwrite' && !dryRun && !isAdmin();
  const canConfirm =
    !busy && (warned.length === 0 || acknowledged) && !overwriteRefused;
  return (
    <ModalDialog
      onClose={() => {
        if (!busy) onCancel();
      }}
      labelledBy={headingId}
      className="modal-surface surface-card confirm-delete-modal import-approve-modal"
      closeOnBackdrop={false}
      confirmDiscard={false}
    >
      <div className="space-y-2">
        <p className="page-kicker">
          {dryRun ? 'Dry run' : 'Approve for import'}
        </p>
        <h2 id={headingId} className="section-title">
          {dryRun
            ? `Dry-run ${deliveries.length === 1 ? deliveries[0].folder_name : `${deliveries.length} deliveries`}?`
            : `Import ${deliveries.length === 1 ? deliveries[0].folder_name : `${deliveries.length} deliveries`}?`}
        </h2>
        {warned.length > 0 && deliveries.length > 1 ? (
          <p className="text-sm">
            {warned.length} of {deliveries.length} deliveries have warnings.
          </p>
        ) : null}
      </div>
      {/* The deliveries and their warnings scroll; the heading, the check and the buttons
          stay in view however many families are approved at once. */}
      <ul
        className="import-approve-list space-y-2 text-sm"
        aria-label="Deliveries to approve"
      >
        {deliveries.map((delivery) => (
          <li key={delivery.id}>
            <strong>{delivery.family_id || delivery.folder_name}</strong> into{' '}
            {delivery.project || 'no project'}
            {delivery.run_id ? ` · run ${delivery.run_id}` : ''}
            {delivery.warnings.length > 0 ? (
              <IssueList issues={delivery.warnings} tone="warning" />
            ) : null}
          </li>
        ))}
      </ul>
      {existing ? (
        <label className="field-label">
          The family exists already
          <select
            aria-label="Existing data policy"
            value={conflictMode}
            onChange={(event) =>
              setConflictMode(event.target.value as ConflictMode)
            }
          >
            <option value="update" disabled={overwriteOnly}>
              Update: add the missing datasets and members
            </option>
            <option value="overwrite">
              Overwrite: replace its datasets and pedigree (administrators)
            </option>
          </select>
        </label>
      ) : null}
      {again ? (
        <p className="status-note">
          This delivery was imported with update, and its family&apos;s package
          folder still warns of a change since its last import as a new family
          or with overwrite. Approve it again with overwrite to end the notice.
        </p>
      ) : overwriteOnly ? (
        <p className="status-note">
          The package&apos;s members differ from the family in CoGA: an update
          changes none of the family&apos;s members. Correct the package, or
          overwrite, which makes its members the family&apos;s pedigree.
        </p>
      ) : null}
      {existing && changedFolder && !again ? (
        <p className="status-note">
          This is the new state of a package folder that changed after its
          import. Only an overwrite ends the family&apos;s notice: an update
          skips the datasets the family holds, so the changed files are not the
          ones imported, and the notice and the sign-out warning stay.
        </p>
      ) : null}
      {overwriteRefused ? (
        <p className="status-note status-note--error">
          Only an administrator overwrites an existing family.
        </p>
      ) : null}
      {warned.length > 0 ? (
        <label className="inline-flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={acknowledged}
            onChange={(event) => setAcknowledged(event.target.checked)}
          />
          I checked the warnings
        </label>
      ) : null}
      <div className="inline-actions modal-actions">
        <button
          type="button"
          className="button-secondary"
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={!canConfirm}
          onClick={() => onConfirm({ conflictMode, acknowledged })}
        >
          {busy ? 'Starting…' : dryRun ? 'Start dry run' : 'Approve and import'}
        </button>
      </div>
    </ModalDialog>
  );
};

export const RefuseDialog: React.FC<{
  delivery: Delivery;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}> = ({ delivery, busy, onCancel, onConfirm }) => {
  const headingId = useId();
  const [reason, setReason] = useState('');
  return (
    <ModalDialog
      onClose={() => {
        if (!busy) onCancel();
      }}
      labelledBy={headingId}
      className="modal-surface surface-card confirm-delete-modal"
      closeOnBackdrop={false}
      isDirty={() => reason.trim().length > 0}
    >
      <div className="space-y-2">
        <p className="page-kicker">Refuse the delivery</p>
        <h2 id={headingId} className="section-title">
          Refuse {delivery.folder_name}?
        </h2>
      </div>
      <p className="text-sm">
        CoGA leaves the folder as it is until it changes; a new delivery of it
        is checked again. If a family was imported from this folder before, the
        change of its folder is settled: signing out asks for no reason, and the
        signed version states the refusal and your reason. The reason is on the
        audit trail.
      </p>
      <label className="field-label">
        Reason
        <textarea
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          rows={3}
        />
      </label>
      <div className="inline-actions modal-actions">
        <button
          type="button"
          className="button-secondary"
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={busy || reason.trim().length === 0}
          onClick={() => onConfirm(reason.trim())}
        >
          {busy ? 'Saving…' : 'Refuse'}
        </button>
      </div>
    </ModalDialog>
  );
};

/** Asks for the reason a gone package folder is confirmed as deliberately gone (archived). */
export const ArchiveDialog: React.FC<{
  delivery: Delivery;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}> = ({ delivery, busy, onCancel, onConfirm }) => {
  const headingId = useId();
  const [reason, setReason] = useState('');
  return (
    <ModalDialog
      onClose={() => {
        if (!busy) onCancel();
      }}
      labelledBy={headingId}
      className="modal-surface surface-card confirm-delete-modal"
      closeOnBackdrop={false}
      isDirty={() => reason.trim().length > 0}
    >
      <div className="space-y-2">
        <p className="page-kicker">Confirm archived</p>
        <h2 id={headingId} className="section-title">
          Confirm {delivery.folder_name} as archived?
        </h2>
      </div>
      <p className="text-sm">
        The package folder is gone since its import. Confirm it only if it was
        archived on purpose: signing out no longer asks for a reason, but the
        family page says its source files (the read files in IGV, the signal
        tracks and the QC report) are archived and no longer available, and a
        signed record says so too. If the folder comes back changed, it is a
        change again. The reason is on the audit trail.
      </p>
      <label className="field-label">
        Reason
        <textarea
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          rows={3}
          maxLength={2000}
        />
      </label>
      <div className="inline-actions modal-actions">
        <button
          type="button"
          className="button-secondary"
          onClick={onCancel}
          disabled={busy}
        >
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={busy || reason.trim().length === 0}
          onClick={() => onConfirm(reason.trim())}
        >
          {busy ? 'Saving…' : 'Confirm archived'}
        </button>
      </div>
    </ModalDialog>
  );
};
