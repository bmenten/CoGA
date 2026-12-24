import { describe, expect, it } from 'vitest';

import type { CausalVariant } from '../apiSchema.generated';
import {
  causalVariantDrafts,
  causalVariantProblem,
  describeCausalVariants,
  describeTestsRestedOn,
  placedVariants,
  savedCausalVariants,
} from '../causalVariants';

// An indication's causal variants and the carrier tests its calls rest on, in the words every screen shares, and
// the form they are entered in. Synthetic variants.

const FATHERS: CausalVariant = { chr: '7', pos: 1_500, ref: 'GTC', alt: 'G', name: 'c.10_11del', carried_by: 'father' };
const MOTHERS: CausalVariant = { name: 'Deletion of exons 2 and 3', carried_by: 'mother' };

describe('what is said of an indication’s causal variants', () => {
  const described = (causal_variants: CausalVariant[], causal_variants_outside: number[] = []) =>
    describeCausalVariants({ causal_variants, causal_variants_outside });

  it('gives each variant with its name, place and carrier, numbered where there are two', () => {
    expect(described([FATHERS])).toBe('Causal variant: c.10_11del, 7:1,500 GTC>G, carried by the father');
    expect(described([FATHERS, MOTHERS])).toBe(
      'Causal variants: 1. c.10_11del, 7:1,500 GTC>G, carried by the father; 2. Deletion of exons 2 and 3, carried by the mother',
    );
    expect(described([{ ...FATHERS, name: null, carried_by: 'both' }])).toBe(
      'Causal variant: 7:1,500 GTC>G, carried by both parents',
    );
    expect(described([])).toBe('Causal variant: not recorded');
  });

  it('warns of the one the server found outside the region of interest', () => {
    const second = { ...FATHERS, pos: 9_000 };
    expect(described([MOTHERS, second], [2])).toBe(
      'Causal variants: 1. Deletion of exons 2 and 3, carried by the mother; 2. c.10_11del, 7:9,000 GTC>G (⚠ outside the region of interest), carried by the father',
    );
  });

  it('gives the read viewer the span of those with a position, by their number', () => {
    expect(placedVariants([MOTHERS, FATHERS])).toEqual([{ number: 2, locus: 'chr7:1500-1502' }]);
  });

  it('says of each test the calls rest on what a sign-out still waits for', () => {
    const members = [
      { sample: 'FATHER', carrier_test: { variants: [1], report: 'R-1' } },
      { sample: 'MOTHER', carrier_test: { variants: [], report: 'R-2' } },
      { sample: 'MGF', carrier_test: null },
      { sample: 'HEALTHY', carrier_test: { variants: [1, 2], report: 'R-3' } },
    ];
    const carrier_tests_of = ['FATHER', 'MOTHER', 'MGF', 'HEALTHY'];
    const told = (causal_variants: CausalVariant[]) =>
      describeTestsRestedOn({ carrier_tests_of, members, causal_variants }).map(({ recorded, text }) => [recorded, text]);
    expect(told([FATHERS, MOTHERS])).toEqual([
      [true, 'causal variant 1, report R-1'],
      [false, 'report R-2, causal variant not recorded'],
      [false, 'not recorded'],
      [true, 'causal variant 1 and 2, report R-3'],
    ]);
    // An indication that names no variant asks for the report alone.
    expect(told([])[1]).toEqual([true, 'report R-2']);
  });
});

describe('the form a causal variant is entered in', () => {
  const [blank] = causalVariantDrafts([]);

  it('has a row for each variant an indication may have, and gives a held one back as it was', () => {
    const drafts = causalVariantDrafts([FATHERS]);
    expect(drafts).toHaveLength(2);
    expect(savedCausalVariants(drafts).variants).toEqual([FATHERS]);
    expect(savedCausalVariants(causalVariantDrafts([])).variants).toEqual([]);
  });

  it('leaves a blank row out, and numbers the variants after it as they are saved', () => {
    const { variants, numberOf } = savedCausalVariants([blank, { ...blank, name: ' c.10G>A ' }]);
    expect(variants).toEqual([{ chr: null, pos: null, ref: null, alt: null, name: 'c.10G>A', carried_by: null }]);
    expect([...numberOf]).toEqual([[2, 1]]);
  });

  it('asks for the whole place or a name before it is saved', () => {
    const place = { ...blank, chr: '7', pos: '1,500', ref: 'G', alt: 'A' };
    expect(causalVariantProblem(blank)).toBeNull();
    expect(causalVariantProblem(place)).toBeNull();
    expect(savedCausalVariants([place]).variants[0].pos).toBe(1_500);
    expect(causalVariantProblem({ ...blank, name: 'a repeat expansion' })).toBeNull();
    expect(causalVariantProblem({ ...blank, carriedBy: 'father' })).toBe('give its position and alleles, or name it in words');
    expect(causalVariantProblem({ ...place, alt: ' ', name: 'c.10G>A' })).toBe(
      'give the chromosome, position, reference and alternate allele together',
    );
    expect(causalVariantProblem({ ...place, pos: '1.5 Mb' })).toBe('give the position as a number');
  });
});
