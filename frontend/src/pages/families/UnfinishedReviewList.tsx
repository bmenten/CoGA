import React from 'react';

import type { SnapshotSearchParameter, SnapshotUnreviewedFinding } from '../../lib/apiSchema.generated';
import { analysisQuery, analysisTypeOf } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';
import { taggedVariantsPath } from './familyDetailHelpers';
import { markedSearchRoute } from './markedSearches';
import { MONOGENIC_NIPT_ANALYSIS_TYPE } from './niptClassification';
import { describeUnreviewedFinding } from './signedFindingWording';

/** The tag by which a variant list finds a variant whose review is not finished for the reason. */
const TAG_OF_REASON: Partial<Record<SnapshotUnreviewedFinding['reasons'][number], string>> = {
  to_review: 'review',
  awaiting_validation: 'send_for_validation',
  validation_not_confirmed: 'validation_not_confirmed',
};

/** The variants of the gene of a ClinVar pathogenic variant, by no other filter: those at its place where
 * it has no gene, and all of them where there was no check. */
const knownPathogenicPath = (
  familyId: string,
  { key, gene }: SnapshotUnreviewedFinding,
  analysis: string | null,
): string => {
  const filters: SnapshotSearchParameter[] = [];
  if (gene) {
    filters.push({ name: 'gene', values: [gene] });
  } else if (key) {
    const [chr, position] = key.split('-');
    filters.push(
      { name: 'chr', values: [chr] },
      { name: 'start', values: [position] },
      { name: 'end', values: [position] },
    );
  }
  return markedSearchRoute(familyId, { kind: 'small_variants', filters }, analysis);
};

/** The page on which the finding's review is finished. */
export const unfinishedReviewPath = (
  familyId: string,
  finding: SnapshotUnreviewedFinding,
  analysis: string | null,
): string => {
  const query = raw(analysisQuery(analysis));
  const tag = finding.reasons.map((reason) => TAG_OF_REASON[reason]).find(Boolean) ?? 'review';
  switch (finding.kind) {
    case 'repeat':
      return routePath`/families/${familyId}/repeat-expansions${query}`;
    case 'paraphase':
      return routePath`/families/${familyId}/paraphase${query}`;
    case 'nipt_candidate':
      return routePath`/families/${familyId}/nipt/report${query}`;
    case 'cnipt_target':
      return routePath`/families/${familyId}/cnipt${query}`;
    case 'uniparental_disomy':
      // No review in CoGA finishes it: the panel it is shown on.
      return routePath`/families/${familyId}/qc${query}`;
    case 'pgt_embryo':
      // The embryo results, where an embryo is concluded.
      return routePath`/families/${familyId}`;
    case 'structural_variant':
      return taggedVariantsPath(familyId, 'structural-variants', tag, analysis, undefined);
    case 'small_variant':
      // One without a review puts a carrier screen's couple at risk: that page opens it in the list.
      if (finding.reasons.includes('no_review')) return routePath`/families/${familyId}/carrier-couple${query}`;
      if (finding.reasons.includes('clinvar_pathogenic') || finding.reasons.includes('clinvar_not_checked')) {
        return knownPathogenicPath(familyId, finding, analysis);
      }
      // A monogenic NIPT's calls are reviewed on its own page.
      return analysis && analysisTypeOf(analysis) === MONOGENIC_NIPT_ANALYSIS_TYPE
        ? routePath`/families/${familyId}/nipt${query}`
        : taggedVariantsPath(familyId, 'small-variants', tag, analysis, undefined);
  }
};

/**
 * The findings whose review is not finished, as the sign-out dialog lists them: each opens the
 * page its review is on in a new tab, so the dialog and a reason already typed stay.
 */
const UnfinishedReviewList: React.FC<{
  familyId: string;
  analysis: string | null;
  findings: readonly SnapshotUnreviewedFinding[];
}> = ({ familyId, analysis, findings }) => (
  <ul className="report-drift-list" aria-label="Unfinished reviews">
    {findings.map((finding) => (
      <li key={[finding.kind, finding.key, ...finding.samples.map((sample) => sample.sample)].join(':')}>
        <a
          href={unfinishedReviewPath(familyId, finding, analysis)}
          target="_blank"
          rel="noreferrer"
          data-audit-label={finding.kind === 'uniparental_disomy' ? 'Region to confirm in the Sample QC' : undefined}
        >
          {describeUnreviewedFinding(finding)}
        </a>
      </li>
    ))}
  </ul>
);

export default UnfinishedReviewList;
