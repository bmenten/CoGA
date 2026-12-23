import type { CniptFindingOut } from '../lib/apiSchema.generated';

/** A conventional NIPT's segmental loss, high risk, named by its bands, genes and known CNV region.
 * Synthetic. */
export const segmentalLoss: CniptFindingOut = {
  chrom: '22',
  start: 18000000,
  end: 26000000,
  size_mb: 8,
  direction: 'loss',
  ratio: -0.07,
  zscore: -4.2,
  bin_count: 80,
  ccnv_call: 'loss',
  expected_ratio: -0.066,
  implied_ff: 0.095,
  implied_ff_ratio: 1.06,
  discordant: false,
  discordance_reason: null,
  origin_call: 'INDETERMINATE',
  kind: 'segmental',
  verdict: 'high_risk',
  reasons: ['|z| 4.2 at or above 3'],
  cytoband: '22q11.21-22q12.1',
  genes: {
    count: 120,
    dosage_sensitive: ['GENE_A'],
    dosage_unread: 0,
    dosage_releases: [{ release: '2026-12-01', checksum: 'sha-1' }],
  },
  known_cnv_regions: [
    {
      id: 'r1',
      label: 'REGION_A',
      chr: '22',
      start: 18900001,
      end: 21500000,
      cytoband: '22q11.21',
      recurrent: true,
      hi_score: 3,
      ts_score: 2,
      covered: 1,
    },
  ],
};
