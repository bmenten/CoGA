import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import VariantPriorityBlock from '../VariantPriorityBlock';
import type { SmallVariantPriority } from '../smallVariantSearch';

const priority = (extra: Partial<SmallVariantPriority>): SmallVariantPriority => ({
  combined_score: 0.4,
  variant_score: 0.6,
  pathogenicity_score: 0.9,
  frequency_score: 0.8,
  segregation_weight: 0.85,
  phenotype_score: null,
  segregation_modes: ['dominant_incomplete_penetrance'],
  incomplete_penetrance_gene: true,
  phenotype_gene: null,
  phenotype_matches: [],
  rank: 3,
  ...extra,
});

// The ranking weighs dominant with incomplete penetrance as dominant in a gene on the current gene
// penetrance list; the breakdown says why the weight is a dominant one.
describe('VariantPriorityBlock', () => {
  const WEIGHED = /Weighed as dominant: the gene is known for incomplete penetrance/;

  it('says that an unaffected carrier weighs as dominant in a gene known for incomplete penetrance', () => {
    render(<VariantPriorityBlock priority={priority({})} />);

    expect(screen.getByText('Inheritance: dominant, incomplete penetrance')).toBeInTheDocument();
    expect(screen.getByText(WEIGHED)).toBeInTheDocument();
  });

  it.each([
    ['a gene the list does not name', { incomplete_penetrance_gene: false, segregation_weight: 0.7 }],
    ['another mode', { segregation_modes: ['dominant'] }],
  ])('says nothing of it for %s', (_what, extra) => {
    render(<VariantPriorityBlock priority={priority(extra)} />);

    expect(screen.queryByText(WEIGHED)).not.toBeInTheDocument();
  });
});
