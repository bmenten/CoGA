import { describe, expect, it } from 'vitest';

import type { RepeatAlleleParentOut, RepeatParentalFitOut } from '../apiSchema.generated';
import {
  repeatParentNotes,
  repeatParentRemarks,
  repeatParentWord,
  repeatParentalFits,
  type ComparedCall,
} from '../repeatParents';

// Which parent each repeat allele of a child fits, in words (REQ-DIAG-016): repeat_parental_alleles.py
// reads it, and the repeat page, the report and the signed record say it alike.

type Role = RepeatAlleleParentOut['role'];
type Allele = ComparedCall['alleles'][number];

const parent =
  (match: RepeatAlleleParentOut['match']) =>
  (role: Role, repeat_count: number | null = null, bp_length: number | null = null): RepeatAlleleParentOut => ({
    role,
    match,
    repeat_count,
    bp_length: bp_length ?? (repeat_count === null ? null : repeat_count * 3),
  });
const fits = parent('fits');
const changed = parent('changed');
const oneLength = parent('one_length');
const notCompared = parent('not_compared');

const allele = (
  repeat_count: number | null,
  parents: RepeatAlleleParentOut[] | null,
  status: Allele['status'] = 'normal',
): Allele => ({ repeat_count, bp_length: repeat_count === null ? null : repeat_count * 3, status, parents });

const call = (
  result: RepeatParentalFitOut['result'],
  alleles: Allele[],
  compared_with: Role[] = ['mother', 'father'],
): ComparedCall => ({ sample: 'PROBAND', parental_fit: { result, compared_with }, alleles });

const words = (one: ComparedCall) => repeatParentRemarks(one).map((remark) => remark.words);

describe('what is said of a child’s repeat alleles and the parents', () => {
  it('says nothing where every allele is normal and fits, nor of a call not compared', () => {
    expect(words(call('fits', [allele(9, [fits('mother', 9)]), allele(12, [fits('father', 12)])]))).toEqual([]);
    const alone = { sample: 'PROBAND', parental_fit: null, alleles: [allele(800, null, 'pathogenic')] };
    expect(words(alone)).toEqual([]);
  });

  it('says which parent an expanded allele is from', () => {
    expect(
      words(call('fits', [allele(9, [fits('father', 9)]), allele(82, [fits('mother', 82)], 'premutation')])),
    ).toEqual(['82: from the mother (82 in her)']);
    expect(
      words(call('fits', [allele(9, [fits('mother', 9)]), allele(40, [fits('father', 41)], 'pathogenic')])),
    ).toEqual(['40: from the father (41 in him)']);
  });

  it('says from which allele of a parent one changed in length, and what that means', () => {
    const [remark] = repeatParentRemarks(
      call('fits', [allele(30, [fits('father', 30)]), allele(300, [changed('mother', 82)], 'pathogenic')]),
    );
    expect(remark).toEqual({
      words: '300: changed from the mother’s 82',
      note: 'An expanded allele can change length when it is passed on. A difference of one repeat can also be the measurement.',
    });
    // Two alleles of the same possible parents are said once: one is from each.
    const either = [changed('mother', 700), changed('father', 850)];
    expect(words(call('fits', [allele(600, either, 'pathogenic'), allele(900, either, 'pathogenic')]))).toEqual([
      '600 and 900: changed from the mother’s 700 and changed from the father’s 850',
    ]);
  });

  it('says that two equal alleles are one from each parent, and one of two alleles from either', () => {
    const either = [fits('mother', 11), fits('father', 11)];
    const eleven = allele(11, either, 'intermediate');
    expect(words(call('fits', [eleven, eleven]))).toEqual(['11: from the mother (11 in her) and from the father (11 in him)']);
    expect(words(call('fits', [allele(10, [fits('mother', 10), fits('father', 10)]), eleven]))).toEqual([
      '11: from the mother (11 in her) or from the father (11 in him)',
    ]);
    const hers = allele(11, [fits('mother', 11), notCompared('father')], 'intermediate');
    expect(words(call('fits', [hers, hers], ['mother']))).toEqual([
      '11: from the mother (11 in her) or from the father, who is not compared',
    ]);
  });

  it('names an allele CoGA counts no repeats of by its length', () => {
    const acagg = { repeat_count: 0, bp_length: 4_500, status: 'normal' as const, parents: [changed('mother', 0, 4_000)] };
    expect(words(call('fits', [allele(11, [fits('father', 11)]), acagg]))).toEqual([
      '4,500 bp: changed from the mother’s 4,000 bp',
    ]);
  });

  it('never says that a parent who was not compared lacks an allele', () => {
    const open = notCompared('father');
    const one = (parents: RepeatAlleleParentOut[]) =>
      words(call('fits', [allele(9, [fits('mother', 9)]), allele(800, parents, 'pathogenic')], ['mother']));
    expect(one([open])).toEqual(['800: not in the mother; the father is not compared']);
    expect(one([changed('mother', 82), open])).toEqual([
      '800: changed from the mother’s 82 or from the father, who is not compared',
    ]);
    expect(one([oneLength('mother', 9), open])).toEqual([
      '800: not in the mother, who shows one length (9); the father is not compared',
    ]);
  });

  it('says what fits no parent, the unread allele first among what it can mean, and never de novo', () => {
    const [remark] = repeatParentRemarks(call('does_not_fit', [allele(12, [fits('father', 12)]), allele(800, [], 'pathogenic')]));
    expect(remark).toEqual({
      words: '800: in neither parent',
      note: 'Alleles that do not fit the parents: a parent’s long allele that was not read, a new change, a sample mix-up or a wrong pedigree. Check the reads.',
    });
    expect(words(call('does_not_fit', [allele(12, []), allele(15, [])]))).toEqual(['12 and 15: in neither parent']);
    expect(words(call('does_not_fit', [allele(19, [fits('mother', 19)]), allele(23, [fits('mother', 23)])]))).toEqual([
      'No allele fits the father',
    ]);
    // One parent compared: a misfit is of every allele, and is said once.
    expect(words(call('does_not_fit', [allele(800, [], 'pathogenic')], ['mother']))).toEqual(['No allele fits the mother']);
  });

  it('says that it cannot tell, never “in neither parent”, and why: a parent or the child shows one length', () => {
    const [remark] = repeatParentRemarks(
      call('not_told', [allele(12, [fits('father', 12)]), allele(800, [oneLength('mother', 9)], 'pathogenic')]),
    );
    expect(remark).toEqual({
      words: '800: parent not told; the mother shows one length (9)',
      note: 'A call that shows one length may have missed a second allele, often a long one, so CoGA cannot tell whether the alleles fit the parents. Check the reads.',
    });
    // Both parents show the child's normal length: the reason is theirs, as the child shows two.
    const both = allele(9, [fits('mother', 9), fits('father', 9)]);
    const long = allele(800, [oneLength('mother', 9), oneLength('father', 9)], 'pathogenic');
    expect(words(call('not_told', [both, long]))).toEqual([
      '800: parent not told; the mother shows one length (9); the father shows one length (9)',
    ]);
    // An expanded allele the mother has may be the father's, whose allele may not have been read.
    const hers = [allele(9, [fits('mother', 9), oneLength('father', 12)]), allele(40, [fits('mother', 40), oneLength('father', 12)], 'pathogenic')];
    expect(words(call('not_told', hers))).toEqual([
      '40: from the mother (40 in her) or from the father, who shows one length (12)',
      'Allele of the father not told; the father shows one length (12)',
    ]);
    const either = [oneLength('mother', 9), fits('father', 12)];
    expect(words(call('not_told', [allele(12, either), allele(13, either)]))).toEqual([
      'Allele of the mother not told; the mother shows one length (9)',
    ]);
    const shown = allele(9, [fits('mother', 9)]);
    expect(words(call('not_told', [shown, shown]))).toEqual(['Allele of the father not told; one length was read here']);
    const lost = [oneLength('mother', 9), notCompared('father')];
    expect(words(call('not_told', [allele(12, lost), allele(800, lost, 'pathogenic')], ['mother']))).toEqual([
      'Allele of the mother not told; the mother shows one length (9)',
    ]);
  });

  it('gives each note of a report once', () => {
    const remarks = [
      call('fits', [allele(300, [changed('mother', 82)], 'pathogenic')]),
      call('does_not_fit', [allele(12, []), allele(15, [])]),
      call('does_not_fit', [allele(20, []), allele(25, [])]),
      call('fits', [allele(82, [fits('mother', 82)], 'premutation')]),
    ].flatMap(repeatParentRemarks);
    expect(repeatParentNotes(remarks)).toEqual([
      expect.stringMatching(/^Alleles that do not fit the parents: /),
      'An expanded allele can change length when it is passed on. A difference of one repeat can also be the measurement.',
    ]);
  });
});

describe('an allele’s parent in a word', () => {
  const both: RepeatParentalFitOut = { compared_with: ['mother', 'father'], result: 'fits' };
  const mother: RepeatParentalFitOut = { compared_with: ['mother'], result: 'fits' };
  it.each([
    [null, null, '—'],
    [[fits('mother', 9)], both, 'mother'],
    [[changed('father', 82)], both, 'father'],
    [[fits('mother', 9), fits('father', 9)], both, 'either'],
    [[fits('mother', 9), notCompared('father')], mother, 'either'],
    [[], both, 'neither'],
    [[], mother, 'not the mother'],
    [[notCompared('father')], mother, 'not compared'],
    [[oneLength('mother', 9)], both, 'not told'],
    [[oneLength('mother', 9), notCompared('father')], mother, 'not told'],
  ])('%#: %s', (parents, fit, word) => {
    expect(repeatParentWord({ parents }, fit)).toBe(word);
  });
});

describe('the fit of a child’s repeat file', () => {
  const at = (name: string, ...results: [string, RepeatParentalFitOut['result'] | null][]) => ({
    name,
    calls: results.map(([sample, result]): ComparedCall => ({
      sample,
      parental_fit: result && { compared_with: ['mother', 'father'], result },
      alleles: [],
    })),
  });
  const loci = [
    at('HTT', ['PROBAND', 'does_not_fit'], ['SIBLING', 'fits'], ['MOTHER', null]),
    at('FXN', ['PROBAND', 'not_told'], ['SIBLING', 'fits'], ['MOTHER', null]),
    at('DMPK', ['PROBAND', 'does_not_fit'], ['SIBLING', 'fits']),
    at('TBP', ['PROBAND', 'fits'], ['SIBLING', null]),
  ];

  it('counts each child over the loci compared, and names the loci that do not fit', () => {
    expect(repeatParentalFits(loci, ['PROBAND', 'MOTHER', 'SIBLING'])).toEqual([
      {
        sample: 'PROBAND',
        fits: '1 of 4 loci',
        exceptions: 'No fit: HTT and DMPK. Not told, as a call shows one length: FXN.',
      },
      { sample: 'SIBLING', fits: '3 of 3 loci', exceptions: 'All fit.' },
    ]);
  });

  it('says so when one parent was compared at every locus, and not when both were at some', () => {
    const son = (name: string, compared_with: Role[]) => ({
      name,
      calls: [{ sample: 'SON', parental_fit: { compared_with, result: 'fits' as const }, alleles: [] }],
    });
    const fitsOf = (...compared: ReturnType<typeof son>[]) => repeatParentalFits(compared, ['SON'])[0].fits;
    expect(fitsOf(son('HTT', ['mother']), son('FMR1', ['mother']))).toBe('2 of 2 loci (mother only)');
    expect(fitsOf(son('HTT', ['father']))).toBe('1 of 1 loci (father only)');
    expect(fitsOf(son('HTT', ['mother', 'father']), son('FMR1', ['mother']))).toBe('2 of 2 loci');
  });

  it('is of no one in a family without a child and a parent to compare', () => {
    expect(repeatParentalFits(loci, ['MOTHER'])).toEqual([]);
  });
});
