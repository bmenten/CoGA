import { describe, expect, it } from 'vitest';

import type { PgtDiseaseHaplotypeOut, PgtMemberOut } from '../apiSchema.generated';
import {
  contradictionWarning,
  describeDiseaseHaplotypes,
  dominantRemedy,
  homologLabel,
  oneSideNote,
  recessiveRemedies,
} from '../pgtRelativeReadings';
import { pgtAnalysis, pgtMember } from '../../test/pgtAnalysis';

// The members a PGT disease haplotype is read from, as the family page, the live report, the signed view and the
// tracks word them. A carrier couple of a recessive disorder, a tested grandparent on each side. Synthetic.

const MATERNAL: PgtDiseaseHaplotypeOut = {
  origin: 'maternal',
  homolog: '0',
  kind: 'recessive-maternal',
  read_from: [
    { sample: 'MGF', status: 'not_carrier', homologs: ['1'], recombinations: [] },
    { sample: 'MGM', status: 'carrier', homologs: [], recombinations: [] },
  ],
};
const PATERNAL: PgtDiseaseHaplotypeOut = {
  origin: 'paternal',
  homolog: '1',
  kind: 'recessive-paternal',
  read_from: [{ sample: 'FATHER', status: 'carrier', homologs: ['0', '1'], recombinations: [] }],
};

const indicationWith = (changes: Parameters<typeof pgtAnalysis>[1]) =>
  pgtAnalysis([], { inheritance_model: 'AR', disease_haplotypes: [], ...changes }).indications[0];

const parent = (side: 'paternal' | 'maternal', overrides: Partial<PgtMemberOut> = {}): PgtMemberOut =>
  pgtMember({
    sample: side === 'paternal' ? 'FATHER' : 'MOTHER',
    parent_side: side,
    clinical_status: 'unaffected',
    carrier_status: 'carrier',
    carrier_type: 'proven',
    ...overrides,
  });

describe('whom a disease haplotype is read from', () => {
  it('names a homolog as the haplotype track does', () => {
    expect(homologLabel({ origin: 'paternal', homolog: '1' })).toBe('P2');
    expect(homologLabel({ origin: 'maternal', homolog: '?' })).toBe('M?');
  });

  it("gives each parent's side its haplotype and every member read, with the status and the homologs", () => {
    expect(describeDiseaseHaplotypes(indicationWith({ disease_haplotypes: [MATERNAL, PATERNAL] }))).toEqual([
      'P2 (recessive, the father’s side): FATHER is a carrier and has P1 and P2',
      'M1 (recessive, the mother’s side): MGF is not a carrier and has M2; MGM is a carrier',
    ]);
  });

  it('says where a member read has a crossover in or near the ROI', () => {
    const readFrom = [{ sample: 'MGF', status: 'not_carrier' as const, homologs: ['1'], recombinations: [5_180_000] }];
    expect(describeDiseaseHaplotypes(indicationWith({ disease_haplotypes: [{ ...MATERNAL, read_from: readFrom }] }))).toEqual([
      'M1 (recessive, the mother’s side): MGF is not a carrier and has M2 (⚠ recombination in or near the ROI, at 5,180,000)',
    ]);
  });

  it('gives the two homologs of one side on one line, a member of no recorded status by what it has', () => {
    const shared = [{ sample: 'MGM', status: null, homologs: ['0', '1'], recombinations: [] }];
    const homologs = ['0', '1'].map((homolog) => ({ origin: 'maternal' as const, homolog, kind: 'x-linked' as const, read_from: shared }));
    expect(describeDiseaseHaplotypes(indicationWith({ disease_haplotypes: homologs }))).toEqual([
      'M1 and M2 (X-linked): MGM has M1 and M2',
    ]);
  });

  it('names no one where the haplotype was read from no one, and nothing where none was resolved', () => {
    expect(describeDiseaseHaplotypes(indicationWith({ disease_haplotypes: [{ ...PATERNAL, read_from: [] }] }))).toEqual([
      'P2 (recessive, the father’s side)',
    ]);
    expect(describeDiseaseHaplotypes(indicationWith({}))).toEqual([]);
  });
});

describe('members who contradict each other', () => {
  it('names them, with what each has, and says that no embryo is called', () => {
    expect(
      contradictionWarning({
        contradictions: [
          {
            side: 'maternal',
            members: [
              { sample: 'AUNT', status: 'not_carrier', homologs: ['0'], recombinations: [] },
              { sample: 'MGF', status: 'not_carrier', homologs: ['1'], recombinations: [] },
            ],
          },
        ],
      }),
    ).toBe(
      "The recorded statuses and the haplotypes on the mother's side contradict each other: AUNT is not a carrier and has M1; MGF is not a carrier and has M2. No embryo is called. Check each status, that each was tested for the variant on that side, and that no sample was exchanged.",
    );
    expect(contradictionWarning({ contradictions: [] })).toBeNull();
  });
});

describe('what would tell a recessive disorder’s haplotype', () => {
  const BOTH = [parent('paternal'), parent('maternal')];

  it('asks for a parent of each partner whose haplotype is not told', () => {
    expect(recessiveRemedies(indicationWith({ disease_haplotypes: [PATERNAL], members: BOTH }))).toBe(
      "The mother's disease haplotype is not told. Sequence one of her parents, and record the carrier test of both, a carrier as proven or obligate; that one's alone is enough where it is not a carrier. A brother or sister who is not a carrier may tell it too.",
    );
    expect(recessiveRemedies(indicationWith({ members: BOTH }))).toMatch(
      /^The father's disease haplotype is not told\. Sequence one of his parents.* The mother's disease haplotype is not told\./,
    );
  });

  it.each([
    ['no carrier status', { carrier_status: null, carrier_type: null }],
    ['a carrier status of no counted type', { carrier_type: 'reported' }],
  ])('asks for the status too of a partner with %s', (_status, recorded) => {
    const members = [parent('paternal'), parent('maternal', recorded)];
    expect(recessiveRemedies(indicationWith({ disease_haplotypes: [PATERNAL], members }))).toBe(
      "The mother's disease haplotype is not told. Record that she is a carrier, proven or obligate, if so. Sequence one of her parents, and record the carrier test of both, a carrier as proven or obligate; that one's alone is enough where it is not a carrier. A brother or sister who is not a carrier may tell it too.",
    );
  });

  it('asks nothing of a partner who has the disorder, whose every haplotype is one', () => {
    const members = [parent('paternal', { affected: true, clinical_status: 'affected', carrier_status: null, carrier_type: null })];
    expect(recessiveRemedies(indicationWith({ disease_haplotypes: [MATERNAL], members }))).toBe(
      "The father's disease haplotype is not told: none of his haplotypes was read at the ROI.",
    );
  });

  it('asks nothing where the side contradicts itself, or has no partner recorded', () => {
    const contradictions = [{ side: 'maternal' as const, members: [] }];
    expect(recessiveRemedies(indicationWith({ disease_haplotypes: [PATERNAL], members: BOTH, contradictions }))).toBe(
      "The mother's disease haplotype is not told: the recorded statuses and the haplotypes on that side contradict each other.",
    );
    expect(recessiveRemedies(indicationWith({ disease_haplotypes: [PATERNAL], members: [parent('paternal')] }))).toBe(
      "The mother's disease haplotype is not told: the embryos have no mother recorded.",
    );
  });
});

describe('what would tell a dominant disorder’s haplotype', () => {
  const family = (grandfather: Partial<PgtMemberOut>, grandmother: Partial<PgtMemberOut> = {}, side: 'paternal' | 'maternal' = 'paternal') =>
    indicationWith({
      inheritance_model: 'AD',
      members: [
        pgtMember({ sample: 'GF', ...grandfather }),
        pgtMember({ sample: 'GM', ...grandmother }),
        parent(side, { affected: true, clinical_status: 'affected', carrier_status: null, carrier_type: null, parents: ['GF', 'GM'] }),
        parent(side === 'paternal' ? 'maternal' : 'paternal', { carrier_status: null, carrier_type: null }),
      ],
    });
  const AFFECTED = { affected: true, clinical_status: 'affected' };
  const NOT_A_CARRIER = { carrier_status: 'not_carrier' };

  it.each([
    ['nothing', {}],
    ['not a carrier', NOT_A_CARRIER],
    ['a proven carrier', { carrier_status: 'carrier', carrier_type: 'proven' }],
  ])('says that the variant may be new, where the grandfather is recorded as %s', (_status, grandfather) => {
    expect(dominantRemedy(family(grandfather, NOT_A_CARRIER))).toBe(
      'Nobody but the father is recorded as affected or as an obligate carrier, so the variant may be new in him, on either haplotype. If one of his parents is, record it, and sequence the other one, tested as not a carrier; or sequence another relative who has the disease.',
    );
    expect(dominantRemedy(family(grandfather, NOT_A_CARRIER, 'maternal'))).toMatch(
      /^Nobody but the mother is recorded .* may be new in her, on either haplotype\. If one of her parents is,/,
    );
  });

  it.each([
    ['affected', AFFECTED],
    ['an obligate carrier', { carrier_status: 'carrier', carrier_type: 'obligate' }],
  ])('asks for the healthy grandparent beside one who is %s', (_status, grandfather) => {
    expect(dominantRemedy(family(grandfather))).toBe(
      "Sequence the father's other parent, tested as not a carrier, or another relative who has the disease.",
    );
    // Both are recorded as they should be: her haplotype was not read, or something recorded is wrong.
    expect(dominantRemedy(family(grandfather, NOT_A_CARRIER))).toBe(
      'Import the phased genotypes of GM, if the file lacks them, and check each recorded status.',
    );
  });

  it.each([
    ['affected', AFFECTED],
    ['a proven carrier', { carrier_type: 'proven' }],
    ['a carrier as reported', { carrier_type: 'reported' }],
  ])('says that both of the embryos’ parents have the disease, where the mother is %s', (_status, mother) => {
    const { members } = family(AFFECTED, NOT_A_CARRIER);
    expect(dominantRemedy({ members: [...members.slice(0, 3), parent('maternal', mother)] })).toBe(
      "Both of the embryos' parents are recorded as affected or as a carrier, so an embryo may have the disease from either. Check each recorded status.",
    );
  });

  it('says nothing where neither of the embryos’ parents has the disease, or another relative has it too', () => {
    const child = pgtMember({ sample: 'CHILD', ...AFFECTED });
    expect(dominantRemedy({ members: [parent('paternal', { carrier_status: null }), child] })).toBe('');
    // Once read, the child tells the haplotype: something else is in the way.
    expect(dominantRemedy({ members: [...family({}, NOT_A_CARRIER).members, child] })).toBe('');
  });

  it('reads a parent sampled twice as one, whichever sample is linked to the grandparents', () => {
    const { members } = family(AFFECTED, NOT_A_CARRIER);
    const twice = members.flatMap((member) =>
      member.sample === 'FATHER'
        ? [{ ...member, parents: [] }, { ...member, sample: 'FATHER2', affected: false, clinical_status: null }]
        : [member],
    );
    expect(dominantRemedy({ members: twice })).toMatch(/^Import the phased genotypes of GM/);
  });
});

describe('what the one side told says of an embryo', () => {
  it("names the partner whose haplotype it has, and the one whose is not told", () => {
    expect(oneSideNote('not_affected_carrier_unknown', { disease_haplotypes: [MATERNAL] })).toBe(
      "This embryo has the mother's haplotype without the disease, and the father's disease haplotype is not told. The call stays uninformative, and the calls read together do not read this line.",
    );
    expect(oneSideNote('carrier_or_affected', { disease_haplotypes: [PATERNAL] })).toMatch(
      /^This embryo has the father's disease haplotype, and the mother's disease haplotype is not told\./,
    );
  });
});
