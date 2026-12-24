import React from 'react';
import type { PgtIndicationOut } from '../../lib/apiSchema.generated';
import { placedVariants } from '../../lib/causalVariants';
import { routePath } from '../../lib/routePath';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import { familyIgvHref } from './structuralVariantNavigation';

/** A link to an embryo's reads, in the read viewer, at each of an indication's causal variants with a position. It
 * opens the reads and says nothing of them: CoGA gives no genotype of an embryo there. */
const EmbryoReadsLinks: React.FC<{ familyId: string; sample: string; indication: PgtIndicationOut }> = ({
  familyId,
  sample,
  indication,
}) => {
  const placed = placedVariants(indication.causal_variants);
  return placed.map(({ number, locus }) => (
    <GenomeWorkspaceLink
      key={number}
      to={familyIgvHref(familyId, locus, { backPath: routePath`/families/${familyId}`, sample })}
      label={`Open the reads of ${sample} at causal variant ${number} of ${indication.label}`}
      className="table-link no-print"
    >
      {placed.length > 1 ? `Reads ${number}` : 'Reads'}
    </GenomeWorkspaceLink>
  ));
};

export default EmbryoReadsLinks;
