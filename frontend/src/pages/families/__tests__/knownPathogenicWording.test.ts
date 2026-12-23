// The check for ClinVar pathogenic variants in words (REQ-TRACE-016): each limit of a call, what makes a
// variant one to look at, and what was read and left out.
import { describe, expect, it } from 'vitest';

import type { SnapshotKnownPathogenic, SnapshotKnownPathogenicVariant } from '../../../lib/apiSchema.generated';
import { knownPathogenic } from '../../../test/knownPathogenic';
import { SIGNED_GENE_PANELS } from '../../../test/signedAnalysisFixture';
import {
  describeKnownPathogenic,
  knownPathogenicLeftOut,
  knownPathogenicNotChecked,
  knownPathogenicScope,
} from '../knownPathogenicWording';

const FOUND = 'PROBAND 0/1 (48.0% of 31 reads); ClinVar Pathogenic, 2 stars';
const ACMG = { gene: 'SYNG1', list_version: '3.3', variants_to_report: 'P and LP (2 variants)' };

describe('describeKnownPathogenic', () => {
  it.each<[string, Partial<SnapshotKnownPathogenicVariant>, string]>([
    ['who carries it and what ClinVar says', {}, FOUND],
    [
      'each carrier, with a low level and a failed filter',
      {
        carriers: [
          { sample: 'SIB1', genotype: '0/1', depth: 812, fraction: 0.07, failed_filters: ['strand_bias'] },
          { sample: 'SIB2', genotype: '1/1', depth: 4, fraction: null, failed_filters: [] },
          { sample: 'SIB3', genotype: '1', depth: null, fraction: null, failed_filters: [] },
        ],
        clinvar: { classification: 'Likely_pathogenic', stars: 3 },
      },
      'SIB1 0/1 (7.0% of 812 reads, failed strand_bias), SIB2 1/1 (4 reads), SIB3 1; ClinVar Likely pathogenic, 3 stars',
    ],
    [
      'a possible second hit',
      { second_hit: { variants: ['DEL 1:50-900', 'SYNG1 c.7G>T'], structural_variants_read: true } },
      `${FOUND}; possible second hit: DEL 1:50-900, SYNG1 c.7G>T`,
    ],
    [
      'SVs that could not be read',
      { second_hit: { variants: [], structural_variants_read: false } },
      `${FOUND}; the SVs could not be read for a second hit`,
    ],
    [
      'one copy alone',
      { second_hit: { variants: [], structural_variants_read: true } },
      `${FOUND}; one copy, no possible second hit found`,
    ],
    [
      'a possible secondary finding, with what the list asks for',
      { secondary_finding: { ...ACMG, variants_to_report: 'All P and LP', possible: true } },
      `${FOUND}; possible secondary finding (SYNG1, ACMG SF list v3.3: All P and LP)`,
    ],
    [
      'a gene of the list that asks for more',
      { secondary_finding: { ...ACMG, possible: false } },
      `${FOUND}; SYNG1 is on the ACMG SF list v3.3, which asks for P and LP (2 variants)`,
    ],
  ])('says %s', (_, fields, words) => {
    expect(describeKnownPathogenic(knownPathogenic(fields))).toBe(words);
  });
});

const CHECK: SnapshotKnownPathogenic = {
  status: 'checked',
  without_calls: [],
  clinvar_release: '2026-12-14',
  min_stars: 2,
  every_gene: null,
  panels_not_held: [],
  variants: [],
  left_out: { fewer_stars: 0, outside_searches: 0, recessive_carriers: 0 },
  secondary_finding_not_known: [],
};
const [PANEL] = 'applied' in SIGNED_GENE_PANELS ? SIGNED_GENE_PANELS.applied : [];

it.each<[Partial<SnapshotKnownPathogenic>, string]>([
  [{}, 'in the genes of the marked searches and on the mtDNA.'],
  [{ every_gene: 'no_marked_search' }, 'in every gene, as no search was marked.'],
  [{ every_gene: 'marks_not_read' }, 'in every gene, as the marked searches could not be read.'],
  [
    { every_gene: 'panel_not_held', panels_not_held: [{ ...PANEL, name: 'Heart', version: 4, gene_count: 12, source: null, external_version: null }] },
    'in every gene, as CoGA no longer held the genes of Heart, version 4, 12 genes',
  ],
])('names the release, the stars and the genes read: %o', (fields, genes) => {
  expect(knownPathogenicScope({ ...CHECK, ...fields })).toContain(`ClinVar 2026-12-14, from 2 stars, ${genes}`);
});

it('always counts what was left out, by reason', () => {
  expect(knownPathogenicLeftOut(CHECK)).toBe('Not reviewed and not named: none.');
  const left_out = { fewer_stars: 1, outside_searches: 3, recessive_carriers: 2 };
  expect(knownPathogenicLeftOut({ ...CHECK, left_out })).toBe(
    'Not reviewed and not named: 2 with one copy in a recessive gene and no possible second hit, ' +
      '1 with fewer than 2 stars, 3 outside the marked searches.',
  );
});

it('names of whom the check says nothing', () => {
  expect(knownPathogenicNotChecked(CHECK)).toBeNull();
  expect(knownPathogenicNotChecked({ ...CHECK, without_calls: ['SIB1', 'SIB2'] })).toBe(
    'Not checked, without a small-variant call: SIB1, SIB2.',
  );
});
