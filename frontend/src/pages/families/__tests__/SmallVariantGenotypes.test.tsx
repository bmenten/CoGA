import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it } from 'vitest';

import type { ApiFamilyMember, ApiFamilyRelationship } from '../../../lib/apiTypes';
import { createTestQueryClient } from '../../../test/createTestQueryClient';
import { familyMember } from '../../../test/familyMember';
import { genotype, niptClassification, smallVariant } from '../../../test/variants';
import type { NiptTrio } from '../niptGenotypes';
import SmallVariantResults from '../SmallVariantResults';
import type { SmallVariant } from '../smallVariantTypes';

const parentOf = (parent: string, role: 'father' | 'mother'): ApiFamilyRelationship => ({
  id: `${parent}-PROBAND`,
  relationship_type: 'parent_child',
  sample_id_a: parent,
  sample_id_b: 'PROBAND',
  role_a: role,
  role_b: 'child',
  source: 'pedigree',
  metadata: {},
});
const RELATIONSHIPS = [parentOf('FATHER', 'father'), parentOf('MOTHER', 'mother')];

const membersWith = (proband: Partial<ApiFamilyMember> = {}): ApiFamilyMember[] => [
  familyMember({ sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female', ...proband }),
  familyMember({ sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' }),
  familyMember({ sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' }),
];

const variantWith = (father: [string, number[]], fields: Partial<SmallVariant> = {}): SmallVariant =>
  smallVariant({
    id: '1-100-G-A',
    chr: '1',
    start: 100,
    end: 100,
    type: 'SNV',
    ref: 'G',
    alt: 'A',
    genotypes: [
      genotype({ sample: 'PROBAND', gt: '0/1', dp: 40, ad: [20, 20] }),
      genotype({ sample: 'FATHER', gt: father[0], dp: 50, ad: father[1] }),
      genotype({ sample: 'MOTHER', gt: '0/0', dp: 40, ad: [37, 3] }),
    ],
    ...fields,
  });

// The AFs marked on the variant's card in the family's list.
const show = (variant: SmallVariant, members = membersWith(), trio?: NiptTrio) => {
  const { container } = render(
    <QueryClientProvider client={createTestQueryClient()}>
      <MemoryRouter>
        <SmallVariantResults
          data={{ variants: [variant], total: 1, total_is_estimated: false, count_limit: null, gene_name_notes: [], trio }}
          familyId="F1"
          listPage="small-variants"
          locationSearch=""
          members={members}
          relationships={RELATIONSHIPS}
          onPageChange={() => undefined}
          page={1}
          requestQueryString=""
          totalPages={1}
          tags={[]}
          onToggleReviewTag={async () => undefined}
          onSaveReview={async () => undefined}
        />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return Array.from(container.querySelectorAll<HTMLElement>('.variant-card-af--warn'));
};

describe('SmallVariantGenotypes', () => {
  it("marks the AF of a parent called reference who has reads of the affected child's variant, with what they can be", () => {
    // The father's one read is under the limit: only the mother is marked.
    const marked = show(variantWith(['0/0', [49, 1]]));
    expect(marked.map((fraction) => fraction.textContent)).toEqual(['0.07']);

    fireEvent.mouseEnter(marked[0]);
    const reads = within(screen.getByRole('tooltip'));
    expect(reads.getByText('Allelic depth (AD: ref, alt)').nextSibling).toHaveTextContent('37,3');
    expect(
      reads.getByText(
        '3 alternate reads of 40 (7.5%) in a parent called reference. Such reads can be a missed call, mosaicism, contamination or a read error: look at them in IGV and at the contamination estimate in the Sample QC, and confirm with a deeper test of the parent.',
      ),
    ).toBeInTheDocument();
  });

  it("reads a father's reads of his son's X variant as no source of it", () => {
    const onX = variantWith(['0', [47, 3]], { chr: 'X', hemizygous_in_males: true });
    const [father, mother] = show(onX, membersWith({ sex: 'male' }));
    fireEvent.mouseEnter(father);
    expect(screen.getByRole('tooltip')).toHaveTextContent('Such reads can be contamination or a read error:');
    fireEvent.mouseEnter(mother);
    expect(screen.getByRole('tooltip')).toHaveTextContent('Such reads can be a missed call, mosaicism,');
  });

  it('marks the parents of the proband whatever their recorded status, as the ACMG dialog warns', () => {
    const unrecorded = membersWith({ affected: false, clinical_status: 'unknown' });
    expect(show(variantWith(['0/0', [50, 0]]), unrecorded)).toHaveLength(1);
  });

  it('marks nothing where the variant is inherited, for an unaffected sibling, or on mtDNA', () => {
    expect(show(variantWith(['0/1', [25, 25]]))).toEqual([]);
    const sibling = membersWith({ role: 'sibling', affected: false, clinical_status: 'unaffected' });
    expect(show(variantWith(['0/0', [50, 0]]), sibling)).toEqual([]);
    expect(show(variantWith(['0/0', [50, 0]], { chr: 'M' }))).toEqual([]);
  });

  it("marks no plasma on the NIPT list, whose reads are the mother's and the fetus's", () => {
    const trio: NiptTrio = { cfdna_sample_id: 'MOTHER', father_sample_id: 'FATHER', fetus_sample_ids: [] };
    const nipt = niptClassification({
      category_label: 'de novo',
      maternal_state: 'hom_ref',
      fetal_inheritance: 'de_novo',
      expected_vaf: 0.08,
      observed_vaf: 0.08,
      confidence: 0.6,
      cf_depth: 40,
      cf_alt_reads: 3,
    });
    expect(show(variantWith(['0/0', [50, 0]], { nipt }), membersWith(), trio)).toEqual([]);
    expect(screen.getByText('0.08')).toBeInTheDocument();
  });
});
