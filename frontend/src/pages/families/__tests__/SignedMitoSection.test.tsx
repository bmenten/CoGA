import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import type { SnapshotMitochondrial } from '../../../lib/apiSchema.generated';
import { SIGNED_MITOCHONDRIAL } from '../../../test/signedAnalysisFixture';
import SignedMitoSection from '../SignedMitoSection';
import { describeReportSections } from '../reportContentSections';

// The signed record's mitochondrial section (signed_record_mito.mitochondrial_results): what was
// read of each sample's mtDNA and its QC, each reported variant's level per sample, and chrM's
// structural variants.

const show = (value: SnapshotMitochondrial) =>
  render(<SignedMitoSection section={{ state: 'recorded', value }} version={3} />);

const items = () => screen.getAllByRole('listitem').map((item) => item.textContent);

describe('the signed mitochondrial section', () => {
  it('shows each sample with its QC, the reported variant’s levels and the structural variants', () => {
    show(SIGNED_MITOCHONDRIAL);

    expect(screen.getByRole('heading', { name: 'Mitochondrial DNA' })).toBeInTheDocument();
    expect(items()).toEqual([
      'PROBAND — muscle; haplogroup H1a1; mean depth 1,840.5x (coverage BED), 100% of chrM read; ' +
        'contamination 1.20%; QC Warning (Contamination estimate is at or above the configured limit of 0.01.)',
      'MOTHER — tissue not recorded; no haplogroup; no depth; no contamination estimate; QC Not run',
      'm.3243A>G — PROBAND 62.0% (95% interval 59.2%–64.7%; 744 of 1,200 reads), heteroplasmic; ' +
        'MOTHER not called; mother not assessed',
      'DEL m.8482-13460 — 4,978 bp; MT-ATP8, MT-ATP6; PROBAND 31.0% (372 reads); called by mito_sv; PASS',
    ]);
    expect(
      screen.getByText(/QC on the mean depth \(no limit set\) and the contamination \(warning 1\.00%, fail 3\.00%\)/),
    ).toHaveTextContent('heteroplasmic from 2%, homoplasmic from 95%.');
    expect(screen.getByText('34 mtDNA small variants were read; reported:')).toBeInTheDocument();
  });

  it('says that a level rises from mother to child or differs between tissues, and what a call lacks', () => {
    const [variant] = SIGNED_MITOCHONDRIAL.reported_variants;
    const [sv] = SIGNED_MITOCHONDRIAL.structural_variants;
    show({
      ...SIGNED_MITOCHONDRIAL,
      reported_variants: [
        {
          ...variant,
          levels: [{ ...variant.levels[0], heteroplasmy: null, interval: null, alt_depth: null, zygosity: 'unknown' }],
          maternal_transmission: 'maternal_shared',
          differs_between_tissues: true,
          rises_from_mother: true,
        },
      ],
      structural_variants: [
        {
          ...sv,
          length: null,
          genes: [],
          source: null,
          filters: [],
          calls: [{ sample_id: 'PROBAND', genotype: '0/1', heteroplasmy: null, read_support: null }],
        },
      ],
    });

    expect(items().slice(2)).toEqual([
      'm.3243A>G — PROBAND no level (depth 1,200x), unknown; MOTHER not called; maternal transmission; ' +
        'differs between tissues; rises from mother to child',
      'DEL m.8482-13460 — no gene; PROBAND genotype 0/1',
    ]);
  });

  it('says what it holds none of', () => {
    const { unmount } = show({ ...SIGNED_MITOCHONDRIAL, small_variant_count: 1, reported_variants: [], structural_variants: [] });
    expect(screen.getByText('1 mtDNA small variant was read; none was reported.')).toBeInTheDocument();
    expect(screen.getByText('No structural variant of chrM was read.')).toBeInTheDocument();
    unmount();

    show({ ...SIGNED_MITOCHONDRIAL, samples: [] });
    expect(screen.getByText('The analysis held no mtDNA data.')).toBeInTheDocument();
  });

  it('is named by the sign-out check when it changed', () => {
    expect(describeReportSections({ changed_sections: ['mitochondrial'], changed_indications: [], changed_copy_number: false, changed_conclusions: false })).toBe('mitochondrial DNA');
  });
});
