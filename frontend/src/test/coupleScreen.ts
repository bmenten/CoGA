import type { CoupleFindingOut, CoupleGeneOut, CoupleScreenOut } from '../lib/apiSchema.generated';

/** A finding of a partner as the server answers it: a ClinVar pathogenic small variant, but for `overrides`. */
export const coupleFinding = (overrides: Partial<CoupleFindingOut> = {}): CoupleFindingOut => ({
  kind: 'small_variant',
  key: '1-100-A-G',
  name: 'GENEA c.1A>G',
  genotype: '0/1',
  weight: 'known',
  basis: 'ClinVar Pathogenic',
  locus: '1:100-100',
  other_families: null,
  ...overrides,
});

export const coupleGene = (gene: string, overrides: Partial<CoupleGeneOut> = {}): CoupleGeneOut => ({
  gene,
  on_panel: true,
  reason: 'Both partners carry a disease-causing finding',
  partners: [
    { findings: [coupleFinding()], not_read: [] },
    { findings: [coupleFinding()], not_read: [] },
  ],
  ...overrides,
});

/** A couple's screen of the panel's version 2, fully read and without a finding, but for `overrides`. */
export const coupleScreen = (overrides: Partial<CoupleScreenOut> = {}): CoupleScreenOut => ({
  panel: { panel_id: 'panel-1', name: 'BeGECS v3', version: 2, gene_count: 1252 },
  partners: [
    { samples: ['WOMAN'], sex: 'female' },
    { samples: ['MAN'], sex: 'male' },
  ],
  criteria: ['At risk: both partners carry a disease-causing finding in the gene.'],
  not_read: [],
  at_risk: [],
  to_assess: [],
  unmatched: [],
  set_aside: [],
  ...overrides,
});
