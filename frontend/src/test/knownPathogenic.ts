import type { SnapshotKnownPathogenicVariant } from '../lib/apiSchema.generated';

/** A ClinVar pathogenic variant nobody reviewed, as the sign-out's check found it in the patient. */
export const knownPathogenic = (
  fields: Partial<SnapshotKnownPathogenicVariant> = {},
): SnapshotKnownPathogenicVariant => ({
  variant_id: '1-100-A-G',
  gene: 'SYNG1',
  name: 'SYNG1 c.100A>G p.(Lys34Glu)',
  genes: ['SYNG1'],
  carriers: [{ sample: 'PROBAND', genotype: '0/1', depth: 31, fraction: 0.48, failed_filters: [] }],
  clinvar: { classification: 'Pathogenic', stars: 2 },
  second_hit: null,
  secondary_finding: null,
  reviewed: false,
  ...fields,
});
