// What the recorded statuses say, as the sentences that explain an uninformative embryo name it.
import { describe, expect, it } from 'vitest';

import { pgtMember } from '../../test/pgtAnalysis';
import type { PgtMemberOut } from '../apiSchema.generated';
import { byPerson, dominantInformative, isRecordedClear, isRelativeOfUnknownSex } from '../recordedStatuses';

describe('byPerson', () => {
  // Two samples of one person: each value recorded on one of them alone.
  it('gives each sample what is recorded on any sample of its person, and no other person’s', () => {
    const recorded = { affected: true, clinical_status: 'affected', carrier_status: 'carrier', carrier_type: 'obligate', sex: 'male' };
    const samples = byPerson([
      pgtMember({ sample: 'SON', person_id: 'SON', affected: true, clinical_status: 'affected', carrier_type: 'obligate' }),
      pgtMember({ sample: 'SON2', person_id: 'SON', clinical_status: 'unaffected', carrier_status: 'carrier', sex: 'male' }),
      pgtMember({ sample: 'AUNT', sex: 'female' }),
    ]);
    expect(samples).toEqual([
      pgtMember({ sample: 'SON', person_id: 'SON', ...recorded }),
      pgtMember({ sample: 'SON2', person_id: 'SON', ...recorded }),
      pgtMember({ sample: 'AUNT', sex: 'female' }),
    ]);
  });
});

describe('isRecordedClear', () => {
  const clear = (parent_side: 'paternal' | 'maternal', status: Partial<PgtMemberOut>) =>
    isRecordedClear([pgtMember({ sample: 'PARENT', parent_side, ...status })], parent_side);

  // X-linked recessive: an unaffected man has no X with the disease, an unaffected woman may be a carrier.
  it('takes an unaffected father as clear, and a mother only as not a carrier', () => {
    const unaffected = { clinical_status: 'unaffected' };
    expect([clear('paternal', unaffected), clear('maternal', unaffected)]).toEqual([true, false]);
    expect(clear('maternal', { ...unaffected, carrier_status: 'not_carrier' })).toBe(true);
  });

  it('takes no parent with the disease or a carrier as clear, nor one who is not recorded', () => {
    expect(clear('maternal', { affected: true, clinical_status: 'affected', carrier_status: 'not_carrier' })).toBe(false);
    expect(clear('paternal', { clinical_status: 'unaffected', carrier_status: 'carrier' })).toBe(false);
    expect(clear('paternal', {})).toBe(false);
    expect(isRecordedClear([], 'paternal')).toBe(false);
  });

  it('asks it of each of two people named as that parent', () => {
    const father = pgtMember({ sample: 'FATHER1', parent_side: 'paternal', clinical_status: 'unaffected' });
    expect(isRecordedClear([father, { ...father, sample: 'FATHER2', clinical_status: null }], 'paternal')).toBe(false);
  });
});

it('reads a dominant disease haplotype from the affected and the obligate carriers, not from another carrier', () => {
  const members = [
    pgtMember({ sample: 'AFFECTED', affected: true, clinical_status: 'affected' }),
    pgtMember({ sample: 'OBLIGATE', carrier_status: 'carrier', carrier_type: 'obligate' }),
    pgtMember({ sample: 'CARRIER', carrier_status: 'carrier' }),
    pgtMember({ sample: 'UNKNOWN', carrier_type: 'obligate' }),
  ];
  expect(dominantInformative(members).map(({ sample }) => sample)).toEqual(['AFFECTED', 'OBLIGATE']);
});

it('misses the sex of a relative, never of a parent of the embryos, whose side tells it', () => {
  expect(isRelativeOfUnknownSex(pgtMember({ sample: 'AUNT' }))).toBe(true);
  expect(isRelativeOfUnknownSex(pgtMember({ sample: 'AUNT', sex: 'female' }))).toBe(false);
  expect(isRelativeOfUnknownSex(pgtMember({ sample: 'MOTHER', parent_side: 'maternal' }))).toBe(false);
});
