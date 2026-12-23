// Reads of the child's ALT in a parent called reference (REQ-UI-003): from which count CoGA warns,
// whose reads count, and what the warning does to PS2 and PM6. The dialog, the card and the criteria
// all read parentAltReads.
import { describe, expect, it } from 'vitest';

import { evaluateAcmg, type AcmgVariantInput } from '../evaluate';
import { altReadsAdvice, formatAltReads, parentAltReads, referenceParentCalls } from '../segregation';
import type { AcmgFamilyContext, AcmgFamilyMemberCall, AcmgParentageCheck, AcmgParentLink } from '../types';

const LINKS: AcmgParentLink[] = [
  { childId: 'PROBAND', parentId: 'FATHER', role: 'father' },
  { childId: 'PROBAND', parentId: 'MOTHER', role: 'mother' },
];

const call = (
  sampleId: string,
  gt: string,
  ad?: number[] | null,
  extra: Partial<AcmgFamilyMemberCall> = {},
): AcmgFamilyMemberCall => ({
  sampleId,
  role: sampleId.toLowerCase(),
  affected: sampleId === 'PROBAND',
  gt,
  ad,
  dp: ad ? ad.reduce((sum, reads) => sum + reads, 0) : null,
  ...extra,
});

const family = (members: AcmgFamilyMemberCall[], extra: Partial<AcmgFamilyContext> = {}): AcmgFamilyContext => ({
  members,
  parentLinks: LINKS,
  ...extra,
});

// A trio in which only the mother's call differs: by default the child is heterozygous and the father
// has no alternate read.
const withMother = (mother: AcmgFamilyMemberCall, child = call('PROBAND', '0/1', [20, 20])) =>
  family([child, call('FATHER', '0/0', [40, 0]), mother]);

const warned = (context: AcmgFamilyContext) =>
  parentAltReads('PROBAND', context, null).map(({ sampleId, alt, total }) => [sampleId, alt, total]);

describe('parentAltReads', () => {
  it.each([
    ['3 of 40 reads', [37, 3], true],
    ['2 reads that are exactly 2%', [98, 2], true],
    ['2 reads under 2%', [99, 2], false],
    ['one read, whatever its share', [9, 1], false],
    ['many reads under 2%', [1000, 15], false],
    ['no alternate read', [40, 0], false],
  ])('%s', (_case, ad, expected) => {
    expect(warned(withMother(call('MOTHER', '0/0', ad))).length > 0).toBe(expected);
  });

  it('takes the share of all the reads: the depth, or the reads per allele where no depth is given', () => {
    // 2 of the 98 counted reads are over 2%, 2 of all 120 are not.
    expect(warned(withMother(call('MOTHER', '0/0', [96, 2], { dp: 120 })))).toEqual([]);
    expect(warned(withMother(call('MOTHER', '0/0', [37, 3], { dp: null })))).toEqual([['MOTHER', 3, 40]]);
    // A caller can count more reads per allele than the depth it reports.
    expect(warned(withMother(call('MOTHER', '0/0', [118, 2], { dp: 90 })))).toEqual([]);
  });

  it('reads nothing off a call without reads per allele', () => {
    expect(warned(withMother(call('MOTHER', '0/0', null, { dp: 40 })))).toEqual([]);
  });

  it('counts only the reads of the ALT the child carries', () => {
    const child = call('PROBAND', '0/2', [20, 0, 20]);
    expect(warned(withMother(call('MOTHER', '0/0', [35, 5, 0]), child))).toEqual([]);
    expect(warned(withMother(call('MOTHER', '0/0', [35, 0, 5]), child))).toEqual([['MOTHER', 5, 40]]);
  });

  it('reads every sample of a parent, and a link recorded on another sample of the child', () => {
    const context = family(
      [
        call('PROBAND', '0/0', [30, 0]),
        call('PROBAND_SKIN', '0/1', [20, 20], { role: 'other', affected: true }),
        call('FATHER', '0/0', [40, 0]),
        call('MOTHER', '0/0', [40, 0]),
        call('MOTHER_SALIVA', '0/0', [36, 4], { role: 'other' }),
      ],
      { personOf: { PROBAND_SKIN: 'PROBAND', MOTHER_SALIVA: 'MOTHER' } },
    );
    expect(warned(context)).toEqual([['MOTHER_SALIVA', 4, 40]]);
  });

  it('reads a parent whose partner was not sequenced or is not recorded', () => {
    const members = [call('PROBAND', '0/1', [20, 20]), call('MOTHER', '0/0', [37, 3])];
    expect(warned({ members, parentLinks: LINKS })).toEqual([['MOTHER', 3, 40]]);
    expect(warned({ members, parentLinks: LINKS.slice(1) })).toEqual([['MOTHER', 3, 40]]);
  });

  it('warns of no variant that is inherited or that the child does not carry', () => {
    const mother = call('MOTHER', '0/0', [37, 3]);
    expect(warned(family([call('PROBAND', '0/1', [20, 20]), call('FATHER', '0/1', [20, 20]), mother]))).toEqual([]);
    expect(warned(withMother(mother, call('PROBAND', '0/0', [40, 0])))).toEqual([]);
    // A parent without a call is not called reference: de novo is not assessed.
    expect(warned(withMother(call('MOTHER', './.', [37, 3])))).toEqual([]);
  });

  it("knows a son's father cannot have passed on his X, nor his mother his Y", () => {
    const son = family([
      call('PROBAND', '1', [0, 30], { sex: 'male' }),
      call('FATHER', '0', [37, 3], { sex: 'male' }),
      call('MOTHER', '0/0', [37, 3], { sex: 'female' }),
    ]);
    const canTransmit = (chromosome: 'X' | 'Y' | null) =>
      Object.fromEntries(parentAltReads('PROBAND', son, chromosome).map((reads) => [reads.sampleId, reads.canTransmit]));
    expect(canTransmit('X')).toEqual({ FATHER: false, MOTHER: true });
    expect(canTransmit('Y')).toEqual({ FATHER: true, MOTHER: false });
    expect(canTransmit(null)).toEqual({ FATHER: true, MOTHER: true });

    const daughter = family([call('PROBAND', '0/1', [20, 20], { sex: 'female' }), ...son.members.slice(1)]);
    expect(parentAltReads('PROBAND', daughter, 'X').every((reads) => reads.canTransmit)).toBe(true);
  });
});

describe('referenceParentCalls', () => {
  it('lists the reference calls of the parents of a de novo candidate, none of an inherited variant', () => {
    const child = call('PROBAND', '0/1', [20, 20]);
    const father = call('FATHER', '0/0', [40, 0]);
    expect(referenceParentCalls('PROBAND', family([child, father, call('MOTHER', './.')]))).toEqual([
      { parent: 'father', call: father },
    ]);
    expect(referenceParentCalls('PROBAND', family([child, father, call('MOTHER', '0/1')]))).toEqual([]);
  });
});

describe('PS2 and PM6 with alternate reads in a parent', () => {
  const confirmed: AcmgParentageCheck = { status: 'confirmed', message: 'Confirmed parent-child.' };
  const deNovo = (context: AcmgFamilyContext, variant: AcmgVariantInput = {}) =>
    evaluateAcmg(
      { effect: 'missense_variant', ...variant },
      undefined,
      { probandHpoIds: ['HP:0001250'], phenotypeScore: 0.72 },
      { ...context, parentage: { FATHER: confirmed, MOTHER: confirmed } },
    ).find((suggestion) => suggestion.code === 'PS2');

  it('offers PS2 at its strength for review, with the reads and what they can be', () => {
    expect(deNovo(withMother(call('MOTHER', '0/0', [39, 1])))).toMatchObject({ disposition: 'applies' });
    expect(deNovo(withMother(call('MOTHER', '0/0', [37, 3])))).toMatchObject({
      disposition: 'consider',
      strength: 'strong',
      evidence:
        "Called reference in both sequenced parents (de novo), maternity and paternity confirmed by the Sample QC, but the mother has 3 alternate reads of 40 (7.5%). Such reads can be a missed call, mosaicism, contamination or a read error: look at them in IGV and at the contamination estimate in the Sample QC, and confirm with a deeper test of the parent. Phenotype highly specific for the gene (gene–phenotype match 0.72): 2 points by ClinGen's de novo points, Strong — review before applying.",
    });
  });

  it('names each parent with alternate reads', () => {
    const both = family([
      call('PROBAND', '0/1', [20, 20]),
      call('FATHER', '0/0', [48, 2]),
      call('MOTHER', '0/0', [37, 3]),
    ]);
    expect(deNovo(both)?.evidence).toContain(
      ', but the father has 2 alternate reads of 50 (4%), and the mother has 3 alternate reads of 40 (7.5%). Such reads',
    );
  });

  it("names neither a missed call nor mosaicism for a father's reads of his son's X variant", () => {
    const son = family([
      call('PROBAND', '1', [0, 30], { sex: 'male' }),
      call('FATHER', '0', [37, 3], { sex: 'male' }),
      call('MOTHER', '0/0', [40, 0], { sex: 'female' }),
    ]);
    const ps2 = deNovo(son, { chr: 'X', hemizygous_in_males: true });
    expect(ps2?.disposition).toBe('consider');
    expect(ps2?.evidence).toContain(
      ', but the father has 3 alternate reads of 40 (7.5%). Such reads can be contamination or a read error: look',
    );
  });

  it('words the reads and the advice as the card shows them', () => {
    const [mother] = parentAltReads('PROBAND', withMother(call('MOTHER', '0/0', [37, 3])), null);
    expect(formatAltReads(mother)).toBe('3 alternate reads of 40 (7.5%)');
    expect(altReadsAdvice([mother])).toMatch(/^Such reads can be a missed call, mosaicism, contamination or a read error: /);
  });
});
