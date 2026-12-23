import React from 'react';
import { Link, useLocation } from 'react-router';

import type { ReportSignoutCheckOut, ReportSignoutSummary } from '../../lib/apiSchema.generated';
import { formatUtcMinute } from '../../lib/format';
import type { LiveReportSignedState } from './liveReportSignedState';
import { describeReportSections } from './reportContentSections';
import { reportViewSearch } from './reportViews';

/**
 * The latest signed version, next to what the live report is: never that version, only a
 * comparison with it. The version itself is rendered from its record.
 */
const LiveReportSignedVersion: React.FC<{
  signout: ReportSignoutSummary;
  state: LiveReportSignedState;
  check: ReportSignoutCheckOut | undefined;
  /** The analysis the page signs out, by its label; null for a family signed out whole. */
  analysisLabel: string | null;
  /** The family holds other analyses, whose data the page shows and the record does not hold. */
  severalAnalyses: boolean;
  onDownload: (version: number) => void;
  downloadError: string | null;
}> = ({ signout, state, check, analysisLabel, severalAnalyses, onDownload, downloadError }) => {
  const { search } = useLocation();
  const { version } = signout;
  return (
    <section
      className={`surface-card report-signout report-signout-${state === 'matches' ? 'live' : state}`}
      role={state === 'changed' || state === 'unverified' ? 'alert' : undefined}
    >
      <p className="report-signout-line">
        This is the live report, not signed version {version}
        {analysisLabel ? ` of the ${analysisLabel}` : ''}.
      </p>
      <p className="report-signout-status">
        Signed version {version}
        {signout.report_code ? ` (report code ${signout.report_code})` : ''} was signed out by{' '}
        <strong>{signout.signed_out_by}</strong> on {formatUtcMinute(signout.signed_out_at)}.{' '}
        {signout.outcome ? `Outcome: ${signout.outcome.label}. ` : null}
        {state === 'checking' ? `Checking this page against signed version ${version}…` : null}
        {state === 'matches'
          ? severalAnalyses && analysisLabel
            ? // The page shows every analysis's data; the record holds the one analysis's only.
              `The ${analysisLabel} data on this page still match signed version ${version}, ` +
              `which holds the ${analysisLabel} data only: the other analyses’ data this page shows are not part of it.`
            : `This page still matches signed version ${version}.`
          : null}
        {state === 'changed' ? (
          <>
            <strong>⚠ Changed since sign-out:</strong> {describeReportSections(check)}. This page
            shows the current state, not signed version {version} — sign out again to issue a new
            version.
          </>
        ) : null}
        {state === 'unverified'
          ? `This page could not be checked against signed version ${version} — treat it as unsigned.`
          : null}
      </p>
      <p className="report-signout-actions no-print">
        <Link to={{ search: reportViewSearch(search, { version }) }} className="button-secondary">
          View signed version {version}
        </Link>{' '}
        <button type="button" className="button-secondary" onClick={() => onDownload(version)}>
          Download signed version {version} (JSON)
        </button>
        {downloadError !== null ? (
          <span className="report-signout-download-error" role="alert">
            {' '}
            {downloadError}
          </span>
        ) : null}
      </p>
    </section>
  );
};

export default LiveReportSignedVersion;
