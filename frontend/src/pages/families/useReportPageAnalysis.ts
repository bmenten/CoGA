import { useEffect, useMemo, useState } from 'react';

import {
  ANALYSIS_PARAM,
  analysisTypeOf,
  pregnancyAnalyses,
  pregnancyAnalysisOf,
  reportPageAnalyses,
  separatelySignedAnalyses,
  soleAnalysis,
  variantAnalysisOf,
} from '../../lib/familyAnalyses';

/**
 * Which of a family's analyses the Report page signs out, and whose data it reads.
 *
 * A family holding several analyses signs each out on its own (the owner's decision of
 * 2026-11-19): the page signs out every one but the monogenic NIPT, which the NIPT report signs
 * out, the analyst choosing which when there are several; a family of one analysis or none is
 * signed out whole (null).
 */
export const useReportPageAnalysis = (familyId: string, metadata: unknown, search: string) => {
  const heldAnalyses = useMemo(() => separatelySignedAnalyses(metadata), [metadata]);
  const pageAnalyses = useMemo(() => reportPageAnalyses(metadata), [metadata]);
  const [chosenAnalysis, chooseAnalysis] = useState<string | null>(null);

  useEffect(() => {
    chooseAnalysis(null);
  }, [familyId]);
  // The analysis chosen here, else the one the link names (the sign-out queue's), else the first.
  const signOutAnalysis =
    [chosenAnalysis, new URLSearchParams(search).get(ANALYSIS_PARAM), ...pageAnalyses].find(
      (key) => key !== null && pageAnalyses.includes(key),
    ) ?? null;
  // A family whose analyses are all monogenic NIPTs signs each out on the NIPT report, not here.
  const niptOnlyMultiAnalysis = heldAnalyses.length > 1 && pageAnalyses.length === 0;
  // The analysis whose reported variants and evidence drift the page reads: the one it signs
  // out; of a family whose analyses are all signed out elsewhere (the monogenic NIPTs of several
  // pregnancies), the one its variant pages read (the URL's, else the one imported last). A family
  // with several analyses with variants of their own is never read across them; one of a single
  // analysis, or none, is read whole (null).
  const contentAnalysis =
    signOutAnalysis ??
    (niptOnlyMultiAnalysis
      ? pregnancyAnalysisOf(metadata, 'monogenic_nipt', search)
      : variantAnalysisOf(metadata, search));
  // The conventional NIPT whose result the report shows: the one signed out, or of a family signed
  // out whole its only one; none for the sign-out of another analysis.
  const cniptAnalysis =
    signOutAnalysis !== null
      ? analysisTypeOf(signOutAnalysis) === 'conventional_nipt'
        ? signOutAnalysis
        : null
      : (pregnancyAnalyses(metadata, 'conventional_nipt')[0] ?? null);
  // Whether the PGT embryo results are of what the page signs out, as the record holds them
  // (backend `SignoutScope.holds_application`): of a family with several analyses, the PGT's or the
  // monogenic NIPT's, or each one's where the family holds neither.
  const ofEmbryoResults = (key: string) => ['pgt', 'monogenic_nipt'].includes(analysisTypeOf(key));
  const holdsEmbryoResults =
    signOutAnalysis === null || ofEmbryoResults(signOutAnalysis) || !heldAnalyses.some(ofEmbryoResults);

  // The analysis the report is of, whose pregnancy heads it when it is a NIPT.
  const reportAnalysis = contentAnalysis ?? soleAnalysis(metadata);

  return {
    /** The family's analyses, each signed out on its own; empty for a family signed out whole. */
    heldAnalyses,
    /** Those this page signs out. */
    pageAnalyses,
    signOutAnalysis,
    chooseAnalysis,
    contentAnalysis,
    reportAnalysis,
    niptOnlyMultiAnalysis,
    cniptAnalysis,
    holdsEmbryoResults,
  };
};
