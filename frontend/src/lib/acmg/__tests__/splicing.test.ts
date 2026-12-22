import { describe, expect, it } from 'vitest';

import { intronicSite } from '../bp7';
import { evaluateAcmg, type AcmgVariantInput } from '../evaluate';
import type { AcmgCriterionCode } from '../types';

const suggestion = (variant: AcmgVariantInput, code: AcmgCriterionCode) =>
  evaluateAcmg(variant).find((entry) => entry.code === code);

const reading = (variant: AcmgVariantInput, code: AcmgCriterionCode) => {
  const found = suggestion(variant, code);
  return found ? [found.disposition, found.strength] : null;
};

// The splicing evidence of the ACMG pre-evaluation, as ClinGen's splicing recommendations apply
// SpliceAI (Walker et al. 2023): PP3 from 0.2, BP4 and BP7 up to 0.1, each at Supporting.
describe('SpliceAI in PP3 and BP4', () => {
  it('gives PP3 at Supporting from 0.2, whatever the score', () => {
    for (const spliceai_max of [0.2, 0.5, 0.95]) {
      expect(reading({ effect: 'intron_variant', spliceai_max }, 'PP3')).toEqual(['applies', 'supporting']);
    }
    // Below 0.2 it predicts no splice effect to count.
    expect(suggestion({ effect: 'intron_variant', spliceai_max: 0.19 }, 'PP3')).toBeUndefined();
  });

  it("leaves PP3's strength to REVEL where REVEL supports it, and names the splice score beside it", () => {
    const supporting = suggestion({ effect: 'missense_variant', revel: 0.7, spliceai_max: 0.95 }, 'PP3');
    expect([supporting?.disposition, supporting?.strength]).toEqual(['applies', 'supporting']);
    expect(supporting?.evidence).toBe('REVEL 0.700 supports a deleterious effect; SpliceAI 0.95.');
    expect(reading({ effect: 'missense_variant', revel: 0.8, spliceai_max: 0.95 }, 'PP3')).toEqual([
      'applies',
      'moderate',
    ]);
    // One PP3: the two predictions are not added.
    const all = evaluateAcmg({ effect: 'missense_variant', revel: 0.8, spliceai_max: 0.95 });
    expect(all.filter((entry) => entry.code === 'PP3')).toHaveLength(1);
  });

  it('keeps PP3 for a predicted splice effect on a missense variant REVEL reads as benign', () => {
    const variant = { effect: 'missense_variant', revel: 0.05, spliceai_max: 0.6 };
    expect(reading(variant, 'PP3')).toEqual(['applies', 'supporting']);
    expect(suggestion(variant, 'BP4')).toBeUndefined();
  });

  it('reads a score of 0.1 as no predicted splice effect, and one above it as none ruled out', () => {
    expect(reading({ effect: 'missense_variant', revel: 0.05, spliceai_max: 0.1 }, 'BP4')).toEqual([
      'applies',
      'moderate',
    ]);
    expect(suggestion({ effect: 'missense_variant', revel: 0.05, spliceai_max: 0.11 }, 'BP4')).toBeUndefined();
    const likelyBenign = { effect: 'missense_variant', alpha_missense_class: 'likely_benign' };
    expect(reading({ ...likelyBenign, spliceai_max: 0.1 }, 'BP4')).toEqual(['applies', 'supporting']);
    expect(suggestion({ ...likelyBenign, spliceai_max: 0.11 }, 'BP4')).toBeUndefined();
  });
});

describe('BP7 for a synonymous variant', () => {
  it('applies with a SpliceAI score of 0.1 or less', () => {
    for (const spliceai_max of [0, 0.01, 0.1]) {
      expect(reading({ effect: 'synonymous_variant', spliceai_max }, 'BP7')).toEqual(['applies', 'supporting']);
    }
    expect(suggestion({ effect: 'synonymous_variant', spliceai_max: 0.01 }, 'BP7')?.evidence).toBe(
      'Synonymous variant with no predicted splice effect (SpliceAI 0.01).',
    );
  });

  it('is argued against by a score above 0.1', () => {
    const bp7 = suggestion({ effect: 'synonymous_variant', spliceai_max: 0.11 }, 'BP7');
    expect(bp7?.disposition).toBe('contraindicated');
    expect(bp7?.evidence).toBe(
      'Synonymous variant, but SpliceAI 0.11 is above 0.1: a splice effect is not ruled out.',
    );
  });

  it("is offered for review, never applied, within the exon's splice-region bases", () => {
    // VEP's splice_region_variant on a synonymous variant: one of the 3 exon bases at an edge.
    const atEdge = { effect: 'splice_region_variant&synonymous_variant', spliceai_max: 0.01 };
    const bp7 = suggestion(atEdge, 'BP7');
    expect(bp7?.disposition).toBe('consider');
    expect(bp7?.evidence).toBe(
      "Synonymous variant, but it lies within 3 bases of the exon's edge, where BP7 does not apply at the first base or the last 3 bases — check before applying.",
    );
    // A score above 0.1 argues against it there too.
    expect(suggestion({ ...atEdge, spliceai_max: 0.3 }, 'BP7')?.disposition).toBe('contraindicated');
    // Without a score both doubts are said.
    expect(suggestion({ effect: atEdge.effect }, 'BP7')?.evidence).toBe(
      "Synonymous variant, but there is no SpliceAI score in the annotation, and it lies within 3 bases of the exon's edge, where BP7 does not apply at the first base or the last 3 bases — check before applying.",
    );
  });
});

describe('BP7 for an intronic variant', () => {
  const intronic = (hgvsc: string | null, spliceai_max: number | null = 0.01, effect = 'intron_variant') =>
    suggestion({ effect, hgvsc, spliceai_max }, 'BP7');

  it('applies at or beyond +7 and -21, and not nearer', () => {
    expect(intronic('c.100+7A>G')?.disposition).toBe('applies');
    expect(intronic('c.101-21T>C')?.disposition).toBe('applies');
    expect(intronic('c.100+6A>G')?.disposition).toBe('not_applicable');
    expect(intronic('c.101-20T>C')?.disposition).toBe('not_applicable');
    expect(intronic('c.100+7A>G')?.evidence).toBe(
      'Intronic variant c.100+7A>G with no predicted splice effect (SpliceAI 0.01), at or beyond +7 / -21 of the splice sites.',
    );
    expect(intronic('c.100+6A>G')?.evidence).toBe(
      'Intronic variant c.100+6A>G lies in a splice region: BP7 is for positions at or beyond +7 / -21.',
    );
    // Not applicable there whatever SpliceAI says: neither argued against nor offered for review.
    expect(intronic('c.100+6A>G', 0.8)?.disposition).toBe('not_applicable');
    expect(intronic('c.100+6A>G', null)?.disposition).toBe('not_applicable');
  });

  it('goes by the HGVS position, not by the splice-region term VEP gives up to +8', () => {
    expect(intronic('c.100+7A>G', 0.01, 'splice_region_variant&intron_variant')?.disposition).toBe('applies');
    expect(intronic('c.101-18T>C', 0.01, 'splice_polypyrimidine_tract_variant&intron_variant')?.disposition).toBe(
      'not_applicable',
    );
    expect(intronic('c.101-18T>C', 0.01, 'intron_variant')?.disposition).toBe('not_applicable');
  });

  it('reads the change behind a transcript accession, and positions in an untranslated region', () => {
    expect(intronic('ENST00000000001.1:c.100+30A>G')?.disposition).toBe('applies');
    expect(intronic('ENST00000000001.1:c.100+30A>G')?.evidence).toContain('Intronic variant c.100+30A>G with');
    expect(intronic('c.-12+30G>A')?.disposition).toBe('applies');
    expect(intronic('c.*45-30del')?.disposition).toBe('applies');
    expect(intronic('c.-12+3G>A')?.disposition).toBe('not_applicable');
  });

  it('needs both ends of a range outside the splice region', () => {
    expect(intronic('c.100+7_100+9del')?.disposition).toBe('applies');
    expect(intronic('c.101-30_101-21dup')?.disposition).toBe('applies');
    expect(intronic('c.100+6_100+7insA')?.disposition).toBe('not_applicable');
    expect(intronic('c.101-22_101-20del')?.disposition).toBe('not_applicable');
    // One end in a splice region decides, wherever the other end is counted from.
    expect(intronic('c.100+4_101-30del')?.disposition).toBe('not_applicable');
  });

  it('is argued against by a score above 0.1 and offered for review without a score', () => {
    expect(intronic('c.100+30A>G', 0.11)?.disposition).toBe('contraindicated');
    expect(intronic('c.100+30A>G', 0.1)?.disposition).toBe('applies');
    const unscored = intronic('c.100+30A>G', null);
    expect(unscored?.disposition).toBe('consider');
    expect(unscored?.evidence).toBe(
      'Intronic variant c.100+30A>G, but there is no SpliceAI score in the annotation — check before applying.',
    );
  });

  it('is offered for review, never applied, when the annotation does not place the variant', () => {
    const unplaced =
      'the annotation gives no HGVS c. position that places it at or beyond +7 / -21 of the splice sites';
    expect(intronic(null)?.disposition).toBe('consider');
    expect(intronic(null)?.evidence).toBe(`Intronic variant, but ${unplaced} — check before applying.`);
    // A non-coding transcript's n. description, and a range counted from two exon edges.
    expect(intronic('ENST00000000002.1:n.100+30A>G')?.disposition).toBe('consider');
    expect(intronic('c.100+30_101-30del')?.disposition).toBe('consider');
    expect(intronic(null, null)?.evidence).toBe(
      `Intronic variant, but there is no SpliceAI score in the annotation, and ${unplaced} — check before applying.`,
    );
  });

  it('is not suggested for a consequence that is no intronic one', () => {
    // A canonical splice site or a coding consequence beside the intron term decides the class.
    for (const effect of ['splice_donor_variant&intron_variant', 'missense_variant&intron_variant']) {
      expect(intronic('c.100+30A>G', 0.01, effect)?.disposition).toBe('not_applicable');
    }
    // An exon's splice-region base of an untranslated region: no intron term, no suggestion.
    expect(intronic('c.-12G>A', 0.01, 'splice_region_variant&5_prime_UTR_variant')).toBeUndefined();
  });
});

describe('intronicSite', () => {
  it.each([
    ['c.100+7A>G', 'outside'],
    ['c.100+1G>A', 'inside'],
    ['c.101-21T>C', 'outside'],
    ['c.101-1G>A', 'inside'],
    ['c.100+7_100+9del', 'outside'],
    ['c.100+2_100+9del', 'inside'],
    ['c.100+7=', 'outside'],
    // No intronic position, or none that can be placed.
    ['c.100A>G', 'unknown'],
    ['c.-125T>C', 'unknown'],
    ['c.100_100+9del', 'unknown'],
    ['c.100-30_200+30del', 'unknown'],
    // The same side of two exons, and two sides of one exon base.
    ['c.100+30_200+30del', 'unknown'],
    ['c.100-30_100+30del', 'unknown'],
    // An end nearer than its bound, the other counted from another edge or no intronic position.
    ['c.100+4_101-30del', 'inside'],
    ['c.100+30_101-5del', 'inside'],
    ['c.100_100+3del', 'inside'],
    ['c.(100+1_101-1)_(200+1_201-1)del', 'unknown'],
    ['n.100+30A>G', 'unknown'],
    ['p.Arg12Trp', 'unknown'],
    ['', 'unknown'],
  ])('reads %s as %s', (hgvsc, site) => {
    expect(intronicSite(hgvsc)).toBe(site);
  });

  it('reads no position from a missing description', () => {
    expect([intronicSite(null), intronicSite(undefined)]).toEqual(['unknown', 'unknown']);
  });
});
