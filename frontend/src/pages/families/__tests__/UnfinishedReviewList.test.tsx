import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { SnapshotUnreviewedFinding } from '../../../lib/apiSchema.generated';
import { knownPathogenic } from '../../../test/knownPathogenic';
import UnfinishedReviewList, { unfinishedReviewPath } from '../UnfinishedReviewList';

const finding = (fields: Partial<SnapshotUnreviewedFinding>): SnapshotUnreviewedFinding => ({
  kind: 'small_variant',
  key: '1-100-A-G',
  gene: null,
  reasons: ['to_review'],
  status: null,
  samples: [],
  known_pathogenic: [],
  conclusion: null,
  ...fields,
});

describe('unfinishedReviewPath', () => {
  it.each<[string, Partial<SnapshotUnreviewedFinding>, string | null, string]>([
    ['the variants with the tag', {}, null, '/families/FAM1/small-variants?review_tag=review'],
    [
      'the analysis signed out',
      { reasons: ['awaiting_validation'] },
      'long_read_wgs',
      '/families/FAM1/small-variants?review_tag=send_for_validation&analysis=long_read_wgs',
    ],
    [
      'the SVs with the tag',
      { kind: 'structural_variant', key: 'DEL-7', reasons: ['validation_not_confirmed'] },
      null,
      '/families/FAM1/structural-variants?review_tag=validation_not_confirmed',
    ],
    [
      'the gene of a ClinVar pathogenic variant, by no other filter',
      { gene: 'SYNG1', reasons: ['clinvar_pathogenic'] },
      'long_read_wgs',
      '/families/FAM1/small-variants?gene=SYNG1&prioritize=false&clinvar_pathogenic_override=false&analysis=long_read_wgs',
    ],
    [
      'its place when it has no gene',
      { reasons: ['clinvar_pathogenic'] },
      null,
      '/families/FAM1/small-variants?chr=1&start=100&end=100&locus=1%3A100-100&prioritize=false&clinvar_pathogenic_override=false',
    ],
    [
      'the small variants when they could not be checked',
      { key: null, reasons: ['clinvar_not_checked'] },
      null,
      '/families/FAM1/small-variants?prioritize=false&clinvar_pathogenic_override=false',
    ],
    ['the embryo results', { kind: 'pgt_embryo', key: 'E1', reasons: ['no_conclusion'] }, null, '/families/FAM1'],
    ['the repeats', { kind: 'repeat', key: 'HD_HTT', reasons: ['no_review'] }, null, '/families/FAM1/repeat-expansions'],
    ['Paraphase', { kind: 'paraphase', key: null, reasons: ['unreadable'] }, null, '/families/FAM1/paraphase'],
    [
      'the carrier couple for a variant that puts it at risk and nobody reviewed',
      { gene: 'GENE1', reasons: ['no_review'] },
      'expanded_carrier_screening',
      '/families/FAM1/carrier-couple?analysis=expanded_carrier_screening',
    ],
    [
      'the NIPT page for a tagged NIPT variant',
      {},
      'monogenic_nipt:ZW1',
      '/families/FAM1/nipt?analysis=monogenic_nipt%3AZW1',
    ],
    [
      'the NIPT report for a candidate nobody assessed',
      { kind: 'nipt_candidate', reasons: ['no_review'] },
      'monogenic_nipt:ZW1',
      '/families/FAM1/nipt/report?analysis=monogenic_nipt%3AZW1',
    ],
    [
      'the conventional NIPT for a target nobody assessed',
      { kind: 'cnipt_target', key: '21', reasons: ['no_review'] },
      'conventional_nipt:ZW1',
      '/families/FAM1/cnipt?analysis=conventional_nipt%3AZW1',
    ],
    [
      'the Sample QC for a region that fits uniparental disomy, which no review finishes',
      { kind: 'uniparental_disomy', key: '15:1-101991189', reasons: ['to_confirm'] },
      'short_read_wgs',
      '/families/FAM1/qc?analysis=short_read_wgs',
    ],
  ])('opens %s', (_, fields, analysis, path) => {
    expect(unfinishedReviewPath('FAM1', finding(fields), analysis)).toBe(path);
  });
});

it('lists each finding with why, opening its review in a new tab', () => {
  render(
    <UnfinishedReviewList
      familyId="FAM1"
      analysis={null}
      findings={[
        finding({}),
        finding({ kind: 'paraphase', key: null, reasons: ['unreadable'] }),
        finding({ key: '1-200-A-G', gene: 'SYNG1', reasons: ['clinvar_pathogenic'], known_pathogenic: [knownPathogenic()], conclusion: null }),
        finding({
          key: '1-300-A-G,T',
          reasons: ['clinvar_pathogenic'],
          known_pathogenic: [knownPathogenic({ name: 'c.3A>G' }), knownPathogenic({ name: 'c.3A>T' })],
          conclusion: null,
        }),
        finding({ key: null, reasons: ['clinvar_not_checked'], status: 'no_clinvar_release' }),
      ]}
    />,
  );
  const variant = screen.getByRole('link', { name: '1-100-A-G (small variant): still tagged Review' });
  expect(variant).toHaveAttribute('target', '_blank');
  const found = 'PROBAND 0/1 (48.0% of 31 reads); ClinVar Pathogenic, 2 stars';
  expect(screen.getAllByRole('link').map((link) => link.textContent)).toEqual([
    '1-100-A-G (small variant): still tagged Review',
    'The Paraphase region calls could not be read',
    `SYNG1 1-200-A-G (small variant): ${found}; not reviewed`,
    `1-300-A-G,T (small variant): c.3A>G: ${found}; c.3A>T: ${found}; not reviewed`,
    'The small variants could not be checked for ClinVar pathogenic ones: CoGA holds no ClinVar release for this assembly',
  ]);
});

it('names a region of one parent’s alleles by its place and the child it is of', () => {
  render(
    <UnfinishedReviewList
      familyId="FAM1"
      analysis={null}
      findings={[
        finding({
          kind: 'uniparental_disomy',
          key: '15:1-101991189',
          reasons: ['to_confirm'],
          samples: [{ sample: 'PROBAND', status: 'possible_uniparental_disomy', near_boundary: false }],
        }),
      ]}
    />,
  );

  // A click on it is recorded by a fixed name: the finding is in no log.
  expect(
    screen.getByRole('link', {
      name: '15:1-101991189 (region of one parent’s alleles): PROBAND possible uniparental disomy; to confirm by another method',
    }),
  ).toHaveAttribute('data-audit-label', 'Region to confirm in the Sample QC');
});
