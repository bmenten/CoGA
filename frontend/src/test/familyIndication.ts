import type { ApiFamilyIndication, ApiFamilyRegionOfInterest } from '../lib/apiTypes';

type Region = Pick<ApiFamilyRegionOfInterest, 'chr' | 'start' | 'end' | 'label' | 'query'> &
  Partial<Pick<ApiFamilyRegionOfInterest, 'source' | 'assembly_id'>>;

/**
 * A family's indications as the API serves them (`FamilyOut.indications`): one at `roi` with the
 * inheritance `model` and the `members`' statuses, none without a region. Synthetic values.
 */
export const indicationsAt = (
  roi: Region | null,
  model: ApiFamilyIndication['inheritance_model'] = null,
  members: ApiFamilyIndication['members'] = [],
): ApiFamilyIndication[] =>
  roi
    ? [
        {
          position: 1,
          label: roi.label,
          roi_query: roi.query,
          roi: { source: 'gene', assembly_id: null, ...roi },
          inheritance_model: model,
          clear_donor: null,
          causal_variants: [],
          causal_variants_outside: [],
          members,
        },
      ]
    : [];
