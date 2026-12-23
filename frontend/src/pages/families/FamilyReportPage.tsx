import React, { useMemo } from 'react';
import { Link, useLocation, useParams } from 'react-router';

import PageState from '../../components/PageState';
import type { ReportSignoutListOut } from '../../lib/apiSchema.generated';
import { reportPageAnalyses, soleAnalysis } from '../../lib/familyAnalyses';
import { useFamilyRecord } from '../../lib/useFamilyRecord';
import LiveFamilyReport from './LiveFamilyReport';
import { latestSignoutOf, useReportSignouts } from './reportSignoutQueries';
import { parseSignedVersionParam, reportViewSearch } from './reportViews';
import SignedFamilyReport from './SignedFamilyReport';

/**
 * The signed version the Report page opens on: the latest of the analyses it signs out
 * (`reportPageAnalyses`) of a family that holds several, else that of the family's only analysis,
 * or of no analysis for a family that holds none.
 */
const reportPageLatest = (list: ReportSignoutListOut | undefined, metadata: unknown) => {
  const analyses = reportPageAnalyses(metadata);
  if (!analyses.length) return latestSignoutOf(list, soleAnalysis(metadata));
  return (
    analyses
      .map((analysisType) => latestSignoutOf(list, analysisType))
      .filter((entry) => entry !== null)
      .sort((left, right) => right.version - left.version)[0] ?? null
  );
};

/**
 * The family report. A case that has been signed out opens on its latest signed version,
 * rendered from the frozen record; `?version=N` opens signed version N and `?view=live` the
 * live report, which is where the case is signed out. A case never signed out opens on the
 * live report, a draft.
 */
const FamilyReportPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const params = useMemo(() => new URLSearchParams(location.search), [location.search]);
  const signouts = useReportSignouts(familyId);
  // Which analyses this page signs out: the latest signed version it opens on is theirs.
  const familyRecord = useFamilyRecord(familyId);

  if (!familyId) {
    return <PageState kicker="Report" title="Family not specified" />;
  }
  const projectId = params.get('project_id') || undefined;
  const versionParam = params.get('version');
  if (versionParam !== null) {
    const version = parseSignedVersionParam(versionParam);
    if (version === null) {
      return (
        <PageState
          kicker="Report"
          title="Not a signed version"
          message={`“${versionParam}” is not the number of a signed version.`}
          action={
            <Link to={{ search: reportViewSearch(location.search, 'live') }} className="button-secondary">
              Open the live report
            </Link>
          }
        />
      );
    }
    return <SignedFamilyReport familyId={familyId} version={version} projectId={projectId} />;
  }
  if (params.get('view') !== 'live') {
    // Only until the first answer. A refetch (the live report's own, after a failure) must not
    // swap the page back to this state: it would unmount the report that asked, over and over.
    if (!signouts.isFetched || !familyRecord.isFetched) {
      return (
        <PageState
          loading
          kicker="Report"
          title="Preparing the family report"
          message="Looking up the signed versions."
        />
      );
    }
    const latest = reportPageLatest(signouts.data, familyRecord.data?.metadata);
    if (latest) {
      return <SignedFamilyReport familyId={familyId} version={latest.version} projectId={projectId} />;
    }
  }
  // Never signed out, or the sign-out record could not be loaded: the live report says which.
  return <LiveFamilyReport familyId={familyId} />;
};

export default FamilyReportPage;
