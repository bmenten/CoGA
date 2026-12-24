import React, { useEffect, useRef, useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type {
  ReportAmendment,
  ReportOutcome,
  ReportSignoutRequest,
  SnapshotClassificationDrift,
  SnapshotFindingDriftItem,
  SnapshotStructuralClassificationDrift,
  SnapshotUnreviewedFinding,
} from '../../lib/apiSchema.generated';
import { READ_ONLY_HINT, SIGN_OUT_ROLE_HINT } from '../../lib/familyAccess';
import ModalDialog from '../../components/ModalDialog';
import {
  failedDatasetWords,
  failuresByJob,
  importMarksFromMetadata,
  pendingDatasets,
  unfinishedWriter,
  type FamilyImportUnfinished,
} from '../../components/ImportIncompleteBanner';
import { analysisLabel } from '../../lib/familyAnalyses';
import { SIGNOUT_QUEUE_KEY } from '../../lib/signoutQueue';
import { apiErrorMessage } from './reportSignoutQueries';
import {
  PackageSourceChangePaths,
  type PackageSourceChange,
} from '../../components/PackageSourceChangedBanner';
import { FINDING_DRIFT_WORDS, FINDING_NOUN } from './signedFindingWording';
import UnfinishedReviewList from './UnfinishedReviewList';
import { describeSignedDrift, describeSignedStructuralDrift } from './signedDriftWording';
import AmendmentDialog, { type AmendedVersion } from './AmendmentDialog';
import OutcomeDialog, { type OutcomeRefusal } from './OutcomeDialog';
import SignOutFailure from './SignOutFailure';
import IndicationsConfirmationDialog, {
  type ConfirmedIndication,
  type ListedConclusion,
} from './IndicationsConfirmationDialog';

/** What a page that signs a family out holds of the sign-out (`useReportSignOut`). */
export interface ReportSignOut {
  /** Sign out with no gate acknowledged; a gate that refuses opens its dialog. */
  signOut: () => void;
  isPending: boolean;
  /** Why the family was not signed out, when it was refused outright or failed. */
  error: string | null;
  /** The gates' acknowledgement dialogs, where the page renders them. */
  dialogs: React.ReactNode;
}

interface QcConcerns {
  failed: string[];
  unverifiable: string[];
  niptFailed: string[];
  cniptConcerns: string[];
  warnings: string[];
}

const QC_CONCERN_GROUPS: ReadonlyArray<{ key: keyof QcConcerns; id: string; heading: string }> = [
  { key: 'failed', id: 'qc-concerns-failed', heading: 'Sample QC checks that failed' },
  { key: 'unverifiable', id: 'qc-concerns-could-not-run', heading: 'Checks that could not run' },
  { key: 'niptFailed', id: 'qc-concerns-nipt-failed', heading: 'NIPT quality checks that failed' },
  {
    key: 'cniptConcerns',
    id: 'qc-concerns-cnipt',
    heading: 'Conventional NIPT: no result, or provisional bounds',
  },
  {
    key: 'warnings',
    id: 'qc-concerns-warnings',
    heading: 'Warnings, which do not stop the sign-out on their own',
  },
];

const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((item): item is string => typeof item === 'string') : [];

const shownConcerns = (detail: unknown): { fingerprint: string | undefined; changed: boolean } => {
  const refusal = detail as { concerns_fingerprint?: unknown; concerns_changed?: unknown };
  return {
    fingerprint:
      typeof refusal.concerns_fingerprint === 'string' ? refusal.concerns_fingerprint : undefined,
    changed: refusal.concerns_changed === true,
  };
};

const CONCERNS_CHANGED =
  'Nothing was signed out: the concerns changed after this dialog listed them. They are listed again as they are now. Read them, and give your reason again.';

const IMPORT_MARKS_UNREADABLE =
  'The family’s import is incomplete, and the import marks in the refusal are not in the shape CoGA writes, so they cannot be listed for an acknowledgement. Report this as a defect.';

/** What decides whether a page offers the sign-out (`signOutRefusal`). */
export interface SignOutOffer {
  /** The family is read-only for the signed-in user: a viewer, or a reader in its project. */
  readOnly: boolean;
  /** The signed-in user may sign the family out: `can_sign_out`, a supervisor or higher who may
   * change the family (TF-06 H15). */
  canSignOut: boolean;
  /** False off the validated assembly scope; null or undefined while it is not known. */
  assemblyValidated: boolean | null | undefined;
  signoutsFailed: boolean;
  signoutsPending: boolean;
}

/**
 * Why a page does not offer the sign-out, or null when it does; the button is disabled with
 * this as its reason.
 */
export const signOutRefusal = (offer: SignOutOffer, subject: 'report' | 'analysis'): string | null => {
  if (offer.readOnly) return READ_ONLY_HINT;
  if (!offer.canSignOut) return SIGN_OUT_ROLE_HINT;
  if (offer.assemblyValidated === false) {
    return `Not validated for clinical use — this ${subject} cannot be signed out`;
  }
  if (offer.signoutsFailed) return 'The sign-out record could not be loaded';
  if (offer.signoutsPending) return 'The sign-out record is still loading';
  return null;
};

type SignOutVars = {
  acknowledgeDrift: boolean;
  driftReason?: string;
  driftFingerprint?: string;
  acknowledgeQc?: boolean;
  qcReason?: string;
  qcFingerprint?: string;
  acknowledgeImportIncomplete?: boolean;
  importReason?: string;
  importFingerprint?: string;
  acknowledgePackageSource?: boolean;
  packageSourceReason?: string;
  packageSourceFingerprint?: string;
  acknowledgeUnreviewed?: boolean;
  unreviewedReason?: string;
  unreviewedFingerprint?: string;
  /** The PGT indications confirmed: the fingerprint of those, and of the conclusions, the confirmation listed. */
  indicationsFingerprint?: string;
  /** What the signer concludes of the analysis. */
  outcome?: ReportOutcome;
  /** Why an analysis with a signed version is signed out again. */
  amendment?: ReportAmendment;
};

type ShownConcerns = {
  vars: SignOutVars;
  fingerprint: string | undefined;
  changed: boolean;
  message: string;
};

/** A gate the signer acknowledges with a reason, in `SignOutGateDialog`. */
type AcknowledgedGate =
  | (ShownConcerns & {
      kind: 'evidence_drift';
      drifted: SnapshotClassificationDrift[];
      structuralDrifted: SnapshotStructuralClassificationDrift[];
      findingDrifted: SnapshotFindingDriftItem[];
    })
  | (ShownConcerns & {
      kind: 'sample_qc';
      concerns: QcConcerns;
    })
  | (ShownConcerns & {
      kind: 'import_incomplete';
      failed: string[];
      imported: string[];
      jobId: string | null;
      failedByJob: [string, string[]][] | null;
      withoutJob: string[];
      unfinished: FamilyImportUnfinished[];
    })
  | (ShownConcerns & {
      kind: 'package_source_change';
      changes: PackageSourceChange[];
    })
  | (ShownConcerns & {
      kind: 'unreviewed_findings';
      findings: SnapshotUnreviewedFinding[];
    });

/** The PGT indications the signer confirms, and the conclusions listed below them, in `IndicationsConfirmationDialog`. */
type IndicationsConfirmation = ShownConcerns & {
  kind: 'pgt_indications_confirmation';
  indications: ConfirmedIndication[];
  conclusions: ListedConclusion[];
};

/** The outcome the signer chooses, in `OutcomeDialog`. */
interface OutcomeRequired {
  kind: 'outcome';
  vars: SignOutVars;
  refusal: OutcomeRefusal;
}

/** The signed version the sign-out amends, whose reason the signer gives in `AmendmentDialog`. */
interface AmendmentRequired {
  kind: 'amendment';
  vars: SignOutVars;
  changed: boolean;
  message: string;
  amends: AmendedVersion;
}

type ActiveSignOutGate = AcknowledgedGate | IndicationsConfirmation | OutcomeRequired | AmendmentRequired;

interface GateDialogCopy {
  label: string;
  heading: string;
  instruction: string;
  reasonId: string;
  reasonLabel: string;
}

const GATE_DIALOG_COPY: Record<AcknowledgedGate['kind'], GateDialogCopy> = {
  evidence_drift: {
    label: 'Evidence drift acknowledgement required',
    heading: 'Evidence drift — acknowledgement required',
    instruction: 'To sign out anyway you must record a reason — it is frozen into the signed record.',
    reasonId: 'drift-ack-reason',
    reasonLabel: 'Reason for signing out despite the evidence drift (required)',
  },
  sample_qc: {
    label: 'Sample-integrity QC acknowledgement required',
    heading: 'Sample-integrity QC — acknowledgement required',
    instruction: 'To sign out anyway you must record a reason — it is frozen into the signed record.',
    reasonId: 'qc-ack-reason',
    reasonLabel: 'Reason for signing out despite the QC concerns listed (required)',
  },
  import_incomplete: {
    label: 'Incomplete import acknowledgement required',
    heading: 'Incomplete import — acknowledgement required',
    instruction: 'To sign out anyway you must record a reason — it is frozen into the signed record.',
    reasonId: 'import-ack-reason',
    reasonLabel: 'Reason for signing out despite the incomplete import (required)',
  },
  package_source_change: {
    label: 'Changed package folder: acknowledgement required',
    heading: 'Package folder changed after import — acknowledgement required',
    instruction:
      'To sign out anyway you must record a reason — it is frozen into the signed record, with the change.',
    reasonId: 'package-source-ack-reason',
    reasonLabel: 'Reason for signing out despite the changed package folder (required)',
  },
  unreviewed_findings: {
    label: 'Unfinished reviews: acknowledgement required',
    heading: 'Unfinished reviews — acknowledgement required',
    instruction: 'To sign out anyway you must record a reason — it is frozen into the signed record.',
    reasonId: 'unreviewed-ack-reason',
    reasonLabel: 'Reason for signing out with unfinished reviews (required)',
  },
};

const acknowledgeGateVars = (gate: AcknowledgedGate, reason: string): SignOutVars => {
  switch (gate.kind) {
    case 'evidence_drift':
      return { ...gate.vars, acknowledgeDrift: true, driftReason: reason, driftFingerprint: gate.fingerprint };
    case 'sample_qc':
      return { ...gate.vars, acknowledgeQc: true, qcReason: reason, qcFingerprint: gate.fingerprint };
    case 'import_incomplete':
      return {
        ...gate.vars,
        acknowledgeImportIncomplete: true,
        importReason: reason,
        importFingerprint: gate.fingerprint,
      };
    case 'package_source_change':
      return {
        ...gate.vars,
        acknowledgePackageSource: true,
        packageSourceReason: reason,
        packageSourceFingerprint: gate.fingerprint,
      };
    case 'unreviewed_findings':
      return {
        ...gate.vars,
        acknowledgeUnreviewed: true,
        unreviewedReason: reason,
        unreviewedFingerprint: gate.fingerprint,
      };
  }
};

const parseGateRefusal = (
  gate: string | undefined,
  detail: unknown,
  vars: SignOutVars,
): { active: ActiveSignOutGate } | { error: string } => {
  if (gate === 'assembly_scope') {
    return {
      error:
        (detail as { message?: string }).message ||
        'This family is outside the validated assembly scope.',
    };
  }
  if (gate === 'pgt_indications_incomplete') {
    return {
      error:
        (detail as { message?: string }).message ||
        'Not signed out: an indication of this PGT family is incomplete. Complete it on the family page first.',
    };
  }
  if (gate === 'pgt_indications_confirmation') {
    const confirmation = detail as Pick<IndicationsConfirmation, 'message' | 'indications' | 'conclusions'>;
    return {
      active: {
        kind: 'pgt_indications_confirmation',
        message: confirmation.message,
        indications: confirmation.indications,
        conclusions: confirmation.conclusions,
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  if (gate === 'outcome') {
    return { active: { kind: 'outcome', refusal: detail as OutcomeRefusal, vars } };
  }
  if (gate === 'amendment') {
    const { message, changed, amends } = detail as Pick<AmendmentRequired, 'message' | 'changed' | 'amends'>;
    return { active: { kind: 'amendment', message, changed, amends, vars } };
  }
  if (gate === 'import_in_progress' || gate === 'variant_writes_in_progress') {
    return {
      error:
        (detail as { message?: string }).message ||
        'This family’s data is being written. Sign out once that has finished.',
    };
  }
  if (gate === 'evidence_drift') {
    const drift = detail as {
      message?: string;
      drifted?: SnapshotClassificationDrift[];
      structural_drifted?: SnapshotStructuralClassificationDrift[];
      finding_drifted?: SnapshotFindingDriftItem[];
    };
    return {
      active: {
        kind: 'evidence_drift',
        message: drift.message || 'Evidence has changed since some classifications were made.',
        drifted: drift.drifted ?? [],
        structuralDrifted: drift.structural_drifted ?? [],
        findingDrifted: drift.finding_drifted ?? [],
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  if (gate === 'sample_qc') {
    const qc = detail as {
      message?: string;
      failed_checks?: unknown;
      unverifiable_checks?: unknown;
      nipt_failed_checks?: unknown;
      cnipt_concerns?: unknown;
      warning_checks?: unknown;
    };
    return {
      active: {
        kind: 'sample_qc',
        message: qc.message || 'Sample-integrity QC failed.',
        concerns: {
          failed: stringList(qc.failed_checks),
          unverifiable: stringList(qc.unverifiable_checks),
          niptFailed: stringList(qc.nipt_failed_checks),
          cniptConcerns: stringList(qc.cnipt_concerns),
          warnings: stringList(qc.warning_checks),
        },
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  if (gate === 'import_incomplete') {
    const marks = importMarksFromMetadata(detail);
    if (marks === 'unreadable') {
      return { error: IMPORT_MARKS_UNREADABLE };
    }
    const flag = marks.incomplete;
    return {
      active: {
        kind: 'import_incomplete',
        message: (detail as { message?: string }).message || 'The family’s import is incomplete.',
        failed: flag ? flag.failedDatasets.map((name) => failedDatasetWords(flag, name)) : [],
        imported: flag?.importedDatasets ?? [],
        jobId: flag?.jobId ?? null,
        failedByJob: flag ? failuresByJob(flag) : null,
        withoutJob: flag?.withoutJob ?? [],
        unfinished: marks.unfinished,
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  if (gate === 'package_source_change') {
    const source = detail as { message?: string; package_source_changes?: PackageSourceChange[] };
    return {
      active: {
        kind: 'package_source_change',
        message:
          source.message || 'The package folder this family was imported from changed after its import.',
        changes: Array.isArray(source.package_source_changes) ? source.package_source_changes : [],
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  if (gate === 'unreviewed_findings') {
    const unreviewed = detail as { message?: string; unreviewed_findings?: SnapshotUnreviewedFinding[] };
    return {
      active: {
        kind: 'unreviewed_findings',
        message: unreviewed.message || 'The review of some findings is not finished.',
        findings: unreviewed.unreviewed_findings ?? [],
        ...shownConcerns(detail),
        vars,
      },
    };
  }
  return {
    error:
      (typeof detail === 'string'
        ? detail
        : (detail as { message?: string } | null | undefined)?.message) ||
      'The report could not be signed out.',
  };
};

const GateConcernsBody: React.FC<{ gate: AcknowledgedGate; familyId: string; analysis: string | null }> = ({
  gate,
  familyId,
  analysis,
}) => {
  switch (gate.kind) {
    case 'evidence_drift':
      return gate.drifted.length || gate.structuralDrifted.length || gate.findingDrifted.length ? (
        <>
          <h3 className="report-subheading" id="drift-concerns">
            Classifications whose evidence changed or cannot be verified
          </h3>
          <ul className="report-drift-list" aria-labelledby="drift-concerns">
            {gate.drifted.map((item, index) => (
              <li key={`${item.variant_id}-${index}`}>
                <strong>{item.variant_id}</strong> — {describeSignedDrift(item)}
              </li>
            ))}
            {gate.structuralDrifted.map((item, index) => (
              <li key={`sv:${item.variant_id}-${index}`}>
                <strong>{item.variant_id}</strong> (structural variant) —{' '}
                {describeSignedStructuralDrift(item)}
              </li>
            ))}
            {gate.findingDrifted.map((item) => (
              <li key={`${item.kind}:${item.key}`}>
                <strong>{item.key}</strong> ({FINDING_NOUN[item.kind] ?? item.kind} review) —{' '}
                {FINDING_DRIFT_WORDS[item.status] ?? item.status}
                {item.changes.length ? `: ${item.changes.join('; ')}` : ''}
              </li>
            ))}
          </ul>
        </>
      ) : null;

    case 'sample_qc':
      return (
        <>
          {QC_CONCERN_GROUPS.map(({ key, id, heading }) =>
            gate.concerns[key].length ? (
              <React.Fragment key={key}>
                <h3 className="report-subheading" id={id}>
                  {heading}
                </h3>
                <ul aria-labelledby={id}>
                  {gate.concerns[key].map((concern, index) => (
                    <li key={index}>{concern}</li>
                  ))}
                </ul>
              </React.Fragment>
            ) : null,
          )}
        </>
      );

    case 'import_incomplete':
      return gate.failed.length || gate.imported.length || gate.jobId || gate.unfinished.length ? (
        <ul>
          {gate.failed.length ? <li>Failed to import: {gate.failed.join(', ')}</li> : null}
          {gate.imported.length ? <li>Imported: {gate.imported.join(', ')}</li> : null}
          {gate.failedByJob ? (
            gate.failedByJob.map(([job, names]) => (
              <li key={job}>
                Import job {job}: {names.join(', ')}
              </li>
            ))
          ) : gate.jobId ? (
            <li>Import job: {gate.jobId}</li>
          ) : null}
          {gate.withoutJob.length ? <li>No import job: {gate.withoutJob.join(', ')}</li> : null}
          {gate.unfinished.map((entry) => (
            <li key={entry.key}>
              {entry.wholeFamily ? 'Restore not finished' : 'Not finished'}
              {unfinishedWriter(entry.key) === 'upload'
                ? ' (single-file upload)'
                : unfinishedWriter(entry.key) === 'deletion'
                  ? ' (deletion of this family’s data)'
                  : entry.jobId || analysisLabel(entry.analysisType)
                    ? ` (${[
                        entry.jobId ? `import job ${entry.jobId}` : null,
                        analysisLabel(entry.analysisType),
                      ]
                        .filter(Boolean)
                        .join(', ')})`
                    : ''}
              :{' '}
              {pendingDatasets(entry).length
                ? `${pendingDatasets(entry).join(', ')} may be partly written or missing${
                    entry.wholeFamily ? ', whichever import or upload wrote them' : ''
                  }`
                : entry.datasets.length
                  ? 'it had finished each of its datasets'
                  : 'what it was importing was not recorded'}
            </li>
          ))}
        </ul>
      ) : null;

    case 'package_source_change':
      return (
        <>
          {gate.changes.map((change, index) => (
            <PackageSourceChangePaths key={change.analysis_type ?? index} change={change} />
          ))}
        </>
      );

    case 'unreviewed_findings':
      return gate.findings.length ? (
        <UnfinishedReviewList familyId={familyId} analysis={analysis} findings={gate.findings} />
      ) : null;
  }
};

const SignOutGateDialog: React.FC<{
  gate: AcknowledgedGate;
  familyId: string;
  analysis: string | null;
  reason: string;
  error: string | null;
  isPending: boolean;
  onReasonChange: (value: string) => void;
  onClose: () => void;
  onSubmit: () => void;
}> = ({ gate, familyId, analysis, reason, error, isPending, onReasonChange, onClose, onSubmit }) => {
  const copy = GATE_DIALOG_COPY[gate.kind];
  return (
    <ModalDialog
      label={copy.label}
      className="modal-surface surface-card report-qc-ack-modal"
      closeOnBackdrop={false}
      discardMessage="Discard the reason you have typed?"
      onClose={onClose}
    >
      <h2 className="report-paragraph">
        <strong>{copy.heading}</strong>
      </h2>
      {gate.changed ? (
        <p className="report-signed-warning" role="alert">
          {CONCERNS_CHANGED}
        </p>
      ) : null}
      <p className="report-paragraph">{gate.message}</p>
      <p className="report-paragraph">{copy.instruction}</p>
      <GateConcernsBody gate={gate} familyId={familyId} analysis={analysis} />
      <label className="report-footer-label" htmlFor={copy.reasonId}>
        {copy.reasonLabel}
      </label>
      <textarea
        id={copy.reasonId}
        className="variant-review-textarea"
        rows={3}
        value={reason}
        onChange={(event) => onReasonChange(event.target.value)}
      />
      <SignOutFailure error={error} />
      <div className="inline-actions modal-actions">
        <button type="button" className="form-button" onClick={onClose}>
          Cancel
        </button>
        <button
          type="button"
          className="form-button"
          disabled={!reason.trim() || isPending}
          onClick={onSubmit}
        >
          Sign out anyway
        </button>
      </div>
    </ModalDialog>
  );
};

/**
 * The family sign-out (`POST /families/{family_id}/report/sign-out`) with its five
 * acknowledgable gates rendered through one declarative dialog shell.
 */
export const useReportSignOut = (
  familyId: string | undefined,
  onSigned: (version: number) => void,
  {
    readOnly,
    canSignOut,
    analysisType,
    recordAnalysis,
  }: {
    readOnly: boolean;
    canSignOut: boolean;
    /** The analysis signed out; null for a family signed out whole. */
    analysisType: string | null;
    /** The analysis whose record it is: `analysisType`, or the family's only one. */
    recordAnalysis: string | null;
  },
): ReportSignOut => {
  const queryClient = useQueryClient();
  const [activeGate, setActiveGate] = useState<ActiveSignOutGate | null>(null);
  const [gateReason, setGateReason] = useState('');
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const requestIdRef = useRef(0);

  // Switching family or analysis invalidates any in-flight sign-out response and clears
  // gate dialogs, acknowledgement reasons, and errors from the previous target.
  useEffect(() => {
    requestIdRef.current += 1;
    setActiveGate(null);
    setGateReason('');
    setSignOutError(null);
  }, [familyId, analysisType]);

  type SignOutRequestPayload = {
    vars: SignOutVars;
    targetFamilyId: string;
    targetAnalysisType: string | null;
  };

  const signOut = useMutation({
    mutationFn: async ({ vars, targetFamilyId, targetAnalysisType }: SignOutRequestPayload) => {
      const body: ReportSignoutRequest = {
        acknowledge_drift: vars.acknowledgeDrift,
        drift_acknowledgement_reason: vars.driftReason,
        drift_concerns_fingerprint: vars.driftFingerprint,
        acknowledge_qc: vars.acknowledgeQc ?? false,
        qc_acknowledgement_reason: vars.qcReason,
        qc_concerns_fingerprint: vars.qcFingerprint,
        acknowledge_import_incomplete: vars.acknowledgeImportIncomplete ?? false,
        import_incomplete_acknowledgement_reason: vars.importReason,
        import_incomplete_concerns_fingerprint: vars.importFingerprint,
        acknowledge_package_source_change: vars.acknowledgePackageSource ?? false,
        package_source_change_acknowledgement_reason: vars.packageSourceReason,
        package_source_change_concerns_fingerprint: vars.packageSourceFingerprint,
        acknowledge_unreviewed_findings: vars.acknowledgeUnreviewed ?? false,
        unreviewed_findings_acknowledgement_reason: vars.unreviewedReason,
        unreviewed_findings_concerns_fingerprint: vars.unreviewedFingerprint,
        indications_confirmation_fingerprint: vars.indicationsFingerprint,
        outcome: vars.outcome,
        amendment: vars.amendment,
        analysis_type: targetAnalysisType ?? undefined,
      };
      return (await api.post(apiPath`/families/${targetFamilyId}/report/sign-out`, body)).data;
    },
    onSuccess: (_data, { targetFamilyId }) => {
      queryClient.invalidateQueries({ queryKey: ['family', targetFamilyId, 'report-signouts'] });
      queryClient.invalidateQueries({ queryKey: ['family', targetFamilyId, 'report-signout-check'] });
      queryClient.invalidateQueries({ queryKey: ['family', targetFamilyId, 'clinical-audit'] });
      queryClient.invalidateQueries({ queryKey: SIGNOUT_QUEUE_KEY });
    },
  });

  const attemptSignOut = async (vars: SignOutVars) => {
    if (!familyId) {
      return;
    }
    const targetFamilyId = familyId;
    const targetAnalysisType = analysisType;
    const requestId = ++requestIdRef.current;
    setSignOutError(null);
    try {
      const signed = (await signOut.mutateAsync({
        vars,
        targetFamilyId,
        targetAnalysisType,
      })) as { version?: unknown } | undefined;
      if (requestIdRef.current !== requestId) {
        return;
      }
      setActiveGate(null);
      setGateReason('');
      if (typeof signed?.version === 'number') {
        onSigned(signed.version);
      }
    } catch (error) {
      if (requestIdRef.current !== requestId) {
        return;
      }
      const response = (
        error as { response?: { status?: number; data?: { detail?: unknown } } }
      ).response;
      // A gate the sign-out was made from stays open with its reason, and says what failed.
      if (response?.status !== 409) {
        setSignOutError(apiErrorMessage(error, 'The report could not be signed out'));
        return;
      }
      const detail = response.data?.detail;
      const gate =
        detail && typeof detail === 'object' ? (detail as { gate?: string }).gate : undefined;
      const parsed = parseGateRefusal(gate, detail, vars);
      if ('error' in parsed) {
        setSignOutError(parsed.error);
        return;
      }
      setGateReason('');
      setActiveGate(parsed.active);
    }
  };

  const handleSignOut = () => {
    if (readOnly || !canSignOut) {
      return;
    }
    void attemptSignOut({
      acknowledgeDrift: false,
      acknowledgeQc: false,
      acknowledgeImportIncomplete: false,
      acknowledgePackageSource: false,
      acknowledgeUnreviewed: false,
    });
  };

  const submitGateAcknowledgement = async (gate: AcknowledgedGate) => {
    const reason = gateReason.trim();
    if (!reason) {
      return;
    }
    await attemptSignOut(acknowledgeGateVars(gate, reason));
  };

  const closeGate = () => {
    setActiveGate(null);
    setGateReason('');
    setSignOutError(null);
  };

  const gateDialog = (gate: ActiveSignOutGate, signedFamilyId: string) => {
    switch (gate.kind) {
      case 'pgt_indications_confirmation':
        return (
          <IndicationsConfirmationDialog
            indications={gate.indications}
            conclusions={gate.conclusions}
            message={gate.message}
            changed={gate.changed}
            error={signOutError}
            canConfirm={Boolean(gate.fingerprint)}
            isPending={signOut.isPending}
            onClose={closeGate}
            onConfirm={() => void attemptSignOut({ ...gate.vars, indicationsFingerprint: gate.fingerprint })}
          />
        );
      case 'outcome':
        return (
          <OutcomeDialog
            // A report that changed is another choice: nothing stays chosen.
            key={gate.refusal.concerns_fingerprint}
            refusal={gate.refusal}
            error={signOutError}
            isPending={signOut.isPending}
            onClose={closeGate}
            onConfirm={(outcome) => void attemptSignOut({ ...gate.vars, outcome })}
          />
        );
      case 'amendment':
        return (
          <AmendmentDialog
            amends={gate.amends}
            message={gate.message}
            changed={gate.changed}
            error={signOutError}
            isPending={signOut.isPending}
            onClose={closeGate}
            onConfirm={(amendment) => void attemptSignOut({ ...gate.vars, amendment })}
          />
        );
      default:
        return (
          <SignOutGateDialog
            key={gate.kind}
            gate={gate}
            familyId={signedFamilyId}
            analysis={recordAnalysis}
            reason={gateReason}
            error={signOutError}
            isPending={signOut.isPending}
            onReasonChange={setGateReason}
            onClose={closeGate}
            onSubmit={() => void submitGateAcknowledgement(gate)}
          />
        );
    }
  };

  return {
    signOut: handleSignOut,
    isPending: signOut.isPending,
    error: activeGate ? null : signOutError,
    dialogs: activeGate && familyId ? gateDialog(activeGate, familyId) : null,
  };
};
