import React from 'react';
import { Link } from 'react-router';

import type { SignedVariantCarrierOut } from '../../lib/apiSchema.generated';
import { analysisName, withAnalysisParam } from '../../lib/familyAnalyses';
import { formatUtcMinute } from '../../lib/format';
import { raw, routePath } from '../../lib/routePath';

// The cells the lists of the re-analysis page share: which signed analysis a row is of, and who
// carries its variant.

export type SignedAnalysisVersion = { family_id: string; analysis: string | null; version: number };

export const FamilyCell: React.FC<{ item: SignedAnalysisVersion }> = ({ item }) => (
  <td>
    {item.family_id}
    {item.analysis ? ` (${analysisName(item.analysis)})` : ''}
  </td>
);

export const VersionLink: React.FC<{ item: SignedAnalysisVersion }> = ({ item }) => (
  <Link to={routePath`/families/${item.family_id}/report?version=${item.version}`}>Version {item.version}</Link>
);

export const SignedVersionCell: React.FC<{
  item: SignedAnalysisVersion & { signed_out_at: string; report_code: string };
}> = ({ item }) => (
  <td>
    <VersionLink item={item} />, {formatUtcMinute(item.signed_out_at)} · {item.report_code}
  </td>
);

/** A gene, linked to the family's small variants in it, in the signed analysis, where a variant can be classified. */
export const GeneVariantsLink: React.FC<{ item: SignedAnalysisVersion; gene: string; projectId: string }> = ({
  item,
  gene,
  projectId,
}) => (
  <Link
    to={routePath`/families/${item.family_id}/small-variants?${raw(
      withAnalysisParam(new URLSearchParams({ gene, project_id: projectId }), item.analysis).toString(),
    )}`}
  >
    {gene}
  </Link>
);

export const CarriersCell: React.FC<{ carriers: SignedVariantCarrierOut[] }> = ({ carriers }) => (
  <td>
    {carriers.map((carrier) => (
      <div key={carrier.sample_id}>
        {carrier.sample_id} {carrier.genotype}
      </div>
    ))}
  </td>
);
