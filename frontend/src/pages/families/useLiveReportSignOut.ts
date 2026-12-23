import { soleAnalysis } from '../../lib/familyAnalyses';
import type { useFamilyRecord } from '../../lib/useFamilyRecord';
import { signOutRefusal, useReportSignOut } from './reportSignOut';
import { latestSignoutOf, useReportSignoutCheck, useReportSignouts } from './reportSignoutQueries';
import { liveReportSignedNotice, liveReportSignedState } from './liveReportSignedState';

/**
 * What the family's live report and its live NIPT report share of the sign-out: the family's
 * signed versions, the check of the live data against the latest of the analysis the page signs
 * out, how the page relates to that version, the sign-out and its gates' dialogs
 * (`useReportSignOut`), and why the page does not offer the sign-out (`signOutRefusal`).
 *
 * The pages differ in the parameters only: the analysis each signs out, whether the signed
 * versions are read yet (the NIPT report reads them for a monogenic NIPT family only), the word
 * for what is signed out, and where a sign-out leads.
 */
export interface LiveReportSignOutParams {
  familyId: string | undefined;
  family: ReturnType<typeof useFamilyRecord>['data'];
  /** The analysis the page signs out; null for a family signed out whole. */
  signOutAnalysis: string | null;
  /** Optional analysis whose signed record is compared when this page does not sign out directly. */
  recordAnalysisOverride?: string | null;
  /** Optional page-specific refusal reason that blocks sign-out from this page. */
  extraSignOutRefusal?: string | null;
  /** False until the page knows its family holds what it reports: the signed versions are not read. */
  signoutsEnabled: boolean;
  /** False off the validated assembly scope; null or undefined while it is not known. */
  assemblyValidated: boolean | null | undefined;
  /** What is signed out: the report, or the NIPT analysis. */
  subject: 'report' | 'analysis';
  /** Where the page goes once the sign-out issued `version`. */
  onSigned: (version: number) => void;
}

export const useLiveReportSignOut = ({
  familyId,
  family,
  signOutAnalysis,
  recordAnalysisOverride,
  extraSignOutRefusal = null,
  signoutsEnabled,
  assemblyValidated,
  subject,
  onSigned,
}: LiveReportSignOutParams) => {
  // A reader in the family's projects, or a viewer, signs nothing out, nor does a user below
  // supervisor (TF-06 H15).
  const readOnly = Boolean(family?.read_only);
  const canSignOut = Boolean(family?.can_sign_out);

  const {
    data: signouts,
    isError: signoutsFailed,
    isPending: signoutsPending,
    refetch: refetchSignouts,
  } = useReportSignouts(signoutsEnabled ? familyId : undefined);

  // The analysis whose records the page reads: the one it signs out, an explicit override
  // (e.g. multi-NIPT families whose analyses sign out on the NIPT report), else the family's only
  // analysis (or none).
  const recordAnalysis = signOutAnalysis ?? recordAnalysisOverride ?? soleAnalysis(family?.metadata);
  // Read once the family is: until then the analysis is not known.
  const latestSignout = family ? latestSignoutOf(signouts, recordAnalysis) : null;
  const checkAnalysis = signOutAnalysis ?? recordAnalysisOverride ?? null;
  const { data: signoutCheck, isError: signoutCheckFailed } = useReportSignoutCheck(
    familyId,
    latestSignout?.version ?? null,
    checkAnalysis,
  );
  const signedState = liveReportSignedState({
    signoutsFailed,
    signoutsPending,
    latestVersion: latestSignout?.version ?? null,
    checkFailed: signoutCheckFailed,
    check: signoutCheck,
  });
  const signedNotice = liveReportSignedNotice(signedState, latestSignout?.version ?? null);

  const {
    signOut,
    isPending: signOutPending,
    error: signOutError,
    dialogs: signOutDialogs,
  } = useReportSignOut(familyId, onSigned, {
    readOnly,
    canSignOut,
    analysisType: signOutAnalysis,
    recordAnalysis,
  });
  const refusalFor = (mayAct: boolean) =>
    extraSignOutRefusal ??
    signOutRefusal(
      { readOnly, canSignOut: mayAct, assemblyValidated, signoutsFailed, signoutsPending },
      subject,
    );
  // The hand-over (`SignoutHandover`) of the analysis the page signs out, once its record is read.
  // Submitting is an analyst's too: refused for the sign-out's other reasons only.
  const handover = signouts && {
    analysis: recordAnalysis,
    submission: signouts.submissions.find((entry) => entry.analysis_type === recordAnalysis) ?? null,
    canSubmit: refusalFor(true) === null,
    canSignOut,
  };

  return {
    readOnly,
    signouts,
    signoutsFailed,
    signoutsPending,
    refetchSignouts,
    latestSignout,
    signoutCheck,
    signedState,
    signedNotice,
    signOut,
    signOutPending,
    signOutError,
    signOutDialogs,
    signOutBlocked: refusalFor(canSignOut),
    handover,
  };
};
