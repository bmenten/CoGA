import React from 'react';
import { Link } from 'react-router';

import { analysisLabel } from '../../lib/familyAnalyses';

/** The live report's header buttons: print, the analysis to sign out, and its sign-out. */
const LiveReportActions: React.FC<{
  /** The analyses this page signs out; chosen from when there are several. */
  analyses: string[];
  signOutAnalysis: string | null;
  onChooseAnalysis: (analysis: string) => void;
  /** The analysis has a signed version, which a sign-out amends. */
  signed: boolean;
  onSignOut: () => void;
  signOutPending: boolean;
  /** Why this page does not offer the sign-out; null when it does. */
  signOutBlocked: string | null;
  /** The NIPT report, of a family whose analyses are all signed out there; else null. */
  niptReportRoute: string | null;
}> = ({
  analyses,
  signOutAnalysis,
  onChooseAnalysis,
  signed,
  onSignOut,
  signOutPending,
  signOutBlocked,
  niptReportRoute,
}) => {
  const label = analysisLabel(signOutAnalysis);
  return (
    <div className="report-header-actions no-print">
      <button type="button" className="form-button" onClick={() => window.print()}>
        Print report
      </button>
      {analyses.length > 1 ? (
        <>
          <span className="report-header-label" aria-hidden="true">
            Analysis to sign out
          </span>
          <select
            aria-label="Analysis to sign out"
            value={signOutAnalysis ?? ''}
            // The answer of a sign-out is shown for the analysis chosen: it stays chosen meanwhile.
            disabled={signOutPending}
            onChange={(event) => onChooseAnalysis(event.target.value)}
          >
            {analyses.map((analysisType) => (
              <option key={analysisType} value={analysisType}>
                {analysisLabel(analysisType) ?? analysisType}
              </option>
            ))}
          </select>
        </>
      ) : null}
      <button
        type="button"
        className="form-button"
        onClick={onSignOut}
        // Not to a reader, nor off the validated scope, nor while the
        // sign-out record is unknown: the rule the NIPT page offers it by too.
        disabled={signOutPending || signOutBlocked !== null}
        title={signOutBlocked ?? undefined}
      >
        {signOutPending
          ? 'Signing out…'
          : label
            ? signed
              ? `Amend sign-out of the ${label}`
              : `Sign out the ${label}`
            : signed
              ? 'Amend sign-out'
              : 'Sign out report'}
      </button>
      {niptReportRoute !== null ? (
        <Link to={niptReportRoute} className="button-secondary">
          Open NIPT report
        </Link>
      ) : null}
    </div>
  );
};

export default LiveReportActions;
