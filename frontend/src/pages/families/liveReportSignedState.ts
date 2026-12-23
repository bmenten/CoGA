// A live report (the family report's, or the NIPT report's) beside the latest signed version of its
// analysis: how the two relate, and what every printout of the live report says of it.

/** What signing out is, as the live reports say it where the case is signed out. */
export const LIVE_REPORT_SIGN_OFF_STATEMENT =
  'Signing out is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to the signed record by its report code.';

/**
 * How a live report (the family report's, or the NIPT report's) relates to the family's
 * latest signed version. It is never the signed report, whatever the state: only the signed
 * version, rendered from its record, is.
 */
export type LiveReportSignedState =
  | 'loading'
  | 'none'
  | 'checking'
  | 'matches'
  | 'changed'
  | 'unverified'
  | 'unknown';

export const liveReportSignedState = ({
  signoutsFailed,
  signoutsPending,
  latestVersion,
  checkFailed,
  check,
}: {
  signoutsFailed: boolean;
  signoutsPending: boolean;
  latestVersion: number | null;
  checkFailed: boolean;
  check: { version?: number | null; matches?: boolean | null } | undefined;
}): LiveReportSignedState =>
  // A sign-out record that could not be loaded leaves it unknown whether the case is
  // signed: the page is then neither a draft nor the signed report. Still loading,
  // it is not known either: not yet a draft.
  signoutsFailed
    ? 'unknown'
    : signoutsPending
      ? 'loading'
      : latestVersion === null
        ? 'none'
        : checkFailed
          ? 'unverified'
          : !check
            ? 'checking'
            : check.version !== latestVersion || typeof check.matches !== 'boolean'
              ? 'unverified'
              : check.matches
                ? 'matches'
                : 'changed';

/**
 * The notice that heads every printout of a live report: even content that matches the
 * latest signed version is drawn from current data, which the signed record does not all hold.
 */
export const liveReportSignedNotice = (state: LiveReportSignedState, latestVersion: number | null): string =>
  state === 'unknown'
    ? 'The sign-out record could not be loaded — do not use as the signed report.'
    : state === 'loading'
      ? 'The sign-out record is still loading — do not use as the signed report.'
      : state === 'none'
        ? 'Draft — this report has not been signed.'
        : state === 'changed'
          ? `Not the signed report — the content differs from signed version ${latestVersion}.`
          : state === 'matches'
            ? `Not the signed report — this is the live report. Print signed version ${latestVersion} from its record.`
            : `Not verified against signed version ${latestVersion} — do not use as the signed report.`;
