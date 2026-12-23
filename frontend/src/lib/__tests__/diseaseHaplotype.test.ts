// Which homologs of the embryos' parents carry the disease, and the parity of the browser's rules with the
// backend's (REQ-PGT-005).
import { describe, expect, it } from 'vitest';
import { placed, type TestMember } from '../../test/placedMember';
import type { ApiFamilyIndication, ApiFamilyMember } from '../apiTypes';
import { inferDiseaseHaplotypes, ruleMembers, type ClearDonor } from '../diseaseHaplotype';
import { membersForIndication } from '../familyIndication';
import {
  getRenderableHaplotypeLanes,
  type HaplotypeRiskRegion,
  type HaplotypeSampleLike,
  type PlacedMember,
} from '../haplotypeBlocks';
import {
  assessSampleHaplotypeRisk,
  diseaseHaplotypeKindForLane,
  interpretSampleHaplotypeRisk,
  type HaplotypeRiskState,
} from '../haplotypeRisk';
import parityCases from './fixtures/pgtEmbryoCallCases.json';

const region = { chr: '1', start: 40, end: 60 };

/** The disease haplotype these members tell, each with its place in the pedigree in full. */
const infer = ({ members, ...args }: Omit<Parameters<typeof inferDiseaseHaplotypes>[0], 'members'> & { members: TestMember[] }) =>
  inferDiseaseHaplotypes({ ...args, members: members.map(placed) });

/** The mother of the X-linked families below, whom the affected son and the embryos are recorded under. */
const X_MOTHER: TestMember = {
  sample_id: 'MOTHER',
  role: 'mother',
  sex: 'female',
  clinical_status: 'unaffected',
  carrier_status: 'carrier',
  parent_side: 'maternal',
  mothers_family: true,
};

describe('the disease haplotype', () => {
  it('identifies the dominant haplotype shared by an affected parent and child', () => {
    const members: TestMember[] = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'EMBRYO1', role: 'embryo', affected: false, sex: 'female' },
    ];
    const samples: HaplotypeSampleLike[] = [
      {
        sample: 'FATHER',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }],
      },
      {
        sample: 'PROBAND',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }],
      },
      {
        sample: 'EMBRYO1',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '1' }],
      },
    ];

    const model = infer({
      samples,
      members,
      inheritanceModel: 'AD',
      region,
    });

    expect(model.signatures).toEqual([{ origin: 'paternal', value: '1', kind: 'dominant' }]);
    expect(diseaseHaplotypeKindForLane(model, members[2], samples[2].segments[0], 'hap1', '1')).toBe('dominant');
    expect(diseaseHaplotypeKindForLane(model, members[2], samples[2].segments[0], 'hap2', '1')).toBeNull();
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[2],
        region,
      }),
    ).toBe('affected_or_at_risk');
  });

  it('leaves dominant coloring neutral when a single affected sample is ambiguous', () => {
    const members: TestMember[] = [{ sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' }];
    const samples: HaplotypeSampleLike[] = [
      {
        sample: 'PROBAND',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '1' }],
      },
    ];

    const model = infer({
      samples,
      members,
      inheritanceModel: 'AD',
      region,
    });

    expect(model.informative).toBe(false);
    expect(model.signatures).toEqual([]);
  });

  it('requires at least two distinct affected persons contributing ROI candidates for dominant inference', () => {
    const missingSecond = infer({
      samples: [
        { sample: 'A1', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0', hap1_lineage: 'paternal', hap2_lineage: 'unknown' }] },
        { sample: 'A2', segments: [] },
      ],
      members: [
        { sample_id: 'A1', role: 'proband', affected: true, sex: 'male' },
        { sample_id: 'A2', role: 'father', affected: true, sex: 'male' },
      ],
      inheritanceModel: 'AD',
      region,
    });
    expect(missingSecond.informative).toBe(false);

    const duplicatePerson = infer({
      samples: [
        { sample: 'A1', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0', hap1_lineage: 'paternal', hap2_lineage: 'unknown' }] },
        { sample: 'A1_DUP', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0', hap1_lineage: 'paternal', hap2_lineage: 'unknown' }] },
      ],
      members: [
        { sample_id: 'A1', person_id: 'P1', role: 'proband', affected: true, sex: 'male' },
        { sample_id: 'A1_DUP', person_id: 'P1', role: 'proband', affected: true, sex: 'male' },
      ],
      inheritanceModel: 'AD',
      region,
    });
    expect(duplicatePerson.informative).toBe(false);
  });

  it('infers paternal and maternal recessive risk haplotypes from an affected child', () => {
    const members: TestMember[] = [
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      {
        sample_id: 'EMBRYO_RISK',
        role: 'embryo',
        affected: false,
        sex: 'female',
      },
      {
        sample_id: 'EMBRYO_CARRIER',
        role: 'embryo',
        affected: false,
        sex: 'female',
      },
      {
        sample_id: 'EMBRYO_CLEAR',
        role: 'embryo',
        affected: false,
        sex: 'female',
      },
    ];
    const samples: HaplotypeSampleLike[] = [
      {
        sample: 'PROBAND',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }],
      },
      {
        sample: 'EMBRYO_RISK',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }],
      },
      {
        sample: 'EMBRYO_CARRIER',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '1' }],
      },
      {
        sample: 'EMBRYO_CLEAR',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }],
      },
    ];

    const model = infer({
      samples,
      members,
      inheritanceModel: 'AR',
      region,
    });

    expect(model.signatures).toEqual([
      { origin: 'paternal', value: '1', kind: 'recessive-paternal' },
      { origin: 'maternal', value: '0', kind: 'recessive-maternal' },
    ]);
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[1],
        region,
      }),
    ).toBe('affected_or_at_risk');
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[2],
        region,
      }),
    ).toBe('carrier');
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[3],
        region,
      }),
    ).toBe('unaffected_non_carrier');
  });

  it('returns uninformative for a recessive embryo when only one side resolves (donor/unknown side)', () => {
    // Single-parent / donor PGT: only the known parent's (paternal) risk haplotype
    // can be resolved; the donor (maternal) side is unknown. A recessive call needs
    // BOTH sides, so the embryo must fall back to uninformative — never a confident
    // "at risk"/"clear" — even though the model carries a paternal signature.
    const members: TestMember[] = [
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'EMBRYO', role: 'embryo', affected: false, sex: 'female' },
    ];
    const samples: HaplotypeSampleLike[] = [
      // maternal lane non-informative ('.') -> only the paternal side resolves
      { sample: 'PROBAND', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '.' }] },
      { sample: 'EMBRYO', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }] },
    ];

    const model = infer({ samples, members, inheritanceModel: 'AR', region });

    expect(model.signatures.map((s) => s.kind)).toEqual(['recessive-paternal']);
    expect(
      interpretSampleHaplotypeRisk({ model, samples, member: members[1], region }),
    ).toBe('uninformative');
  });

  it('handles X-linked recessive male hemizygosity and carrier females', () => {
    const xRegion = { chr: 'X', start: 40, end: 60 };
    const members: TestMember[] = [
      {
        sample_id: 'AFFECTED_SON',
        role: 'proband',
        affected: true,
        sex: 'male',
        parents: ['MOTHER'],
      },
      {
        sample_id: 'CARRIER_DAUGHTER',
        role: 'sibling',
        affected: false,
        sex: 'female',
        carrier_status: 'carrier',
        parents: ['MOTHER'],
      },
      { sample_id: 'CLEAR_SON', role: 'sibling', affected: false, sex: 'male', parents: ['MOTHER'] },
      X_MOTHER,
    ];
    const samples: HaplotypeSampleLike[] = [
      {
        sample: 'AFFECTED_SON',
        segments: [{ chr: 'X', start: 0, end: 100, hap1: '0', hap2: '1', hemizygous_in_males: true }],
      },
      {
        sample: 'CARRIER_DAUGHTER',
        segments: [{ chr: 'X', start: 0, end: 100, hap1: '0', hap2: '1', hemizygous_in_males: true }],
      },
      {
        sample: 'CLEAR_SON',
        segments: [{ chr: 'X', start: 0, end: 100, hap1: '0', hap2: '0', hemizygous_in_males: true }],
      },
    ];

    const model = infer({
      samples,
      members,
      inheritanceModel: 'XLR',
      region: xRegion,
    });

    expect(model.signatures).toEqual([{ origin: 'maternal', value: '1', kind: 'x-linked' }]);
    expect(getRenderableHaplotypeLanes(members[0], samples[0].segments[0], 'X')).toEqual(['hap2']);
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[0],
        region: xRegion,
      }),
    ).toBe('affected_or_at_risk');
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[1],
        region: xRegion,
      }),
    ).toBe('carrier');
    expect(
      interpretSampleHaplotypeRisk({
        model,
        samples,
        member: members[2],
        region: xRegion,
      }),
    ).toBe('unaffected_non_carrier');
  });
});

describe('the disease haplotype beside lineage-tagged and greyed relatives', () => {
  // The paternal grandmother is stored with role "mother": the lineage tag tells her homologs.
  const grandmother: TestMember = { sample_id: 'GM', role: 'mother', affected: true, sex: 'female' };

  it('infers the dominant disease haplotype from an affected father + lineage-tagged grandmother', () => {
    const members: TestMember[] = [
      { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' },
      grandmother,
    ];
    const samples: HaplotypeSampleLike[] = [
      { sample: 'FATHER', segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }] },
      {
        sample: 'GM',
        segments: [
          {
            chr: '1',
            start: 0,
            end: 100,
            hap1: '0',
            hap2: '1',
            hap1_lineage: 'untransmitted',
            hap2_lineage: 'paternal',
          },
        ],
      },
    ];
    const model = infer({ samples, members, inheritanceModel: 'AD', region });
    // The shared paternal homolog (shade 1, light blue) carries the dominant allele.
    expect(model.signatures).toEqual([{ origin: 'paternal', value: '1', kind: 'dominant' }]);
  });

  it('does not let a fully-greyed affected relative collapse a resolvable dominant call', () => {
    // Regression for the intersection-collapse bug: the affected father + affected
    // proband co-segregate paternal:0, so the dominant call must resolve. An affected
    // relative the lineage service greyed on BOTH lanes (e.g. the paternal grandmother on
    // an autosome where IBD matching failed the gates, or any non-autosome) yields ZERO
    // in-region signatures. She must be treated as NON-informative for the intersection,
    // not as a hard zero that wipes the whole disease-haplotype call.
    const father: TestMember = { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' };
    const proband: TestMember = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const greyedRelative: TestMember = { sample_id: 'GM', role: 'mother', affected: true, sex: 'female' };
    const members = [father, proband, greyedRelative];
    const baseSamples: HaplotypeSampleLike[] = [
      { sample: 'FATHER', segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }] },
      { sample: 'PROBAND', segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }] },
    ];

    // Father + proband alone resolve paternal:0.
    const baseModel = infer({
      samples: baseSamples,
      members: [father, proband],
      inheritanceModel: 'AD',
      region,
    });
    expect(baseModel.signatures).toEqual([{ origin: 'paternal', value: '0', kind: 'dominant' }]);
    expect(baseModel.informative).toBe(true);

    // Adding the greyed affected relative (both lanes untransmitted/unknown) must NOT
    // wipe the call.
    const withGreyed = infer({
      samples: [
        ...baseSamples,
        {
          sample: 'GM',
          segments: [
            {
              chr: '1',
              start: 0,
              end: 100,
              hap1: '0',
              hap2: '1',
              hap1_lineage: 'unknown',
              hap2_lineage: 'untransmitted',
            },
          ],
        },
      ],
      members,
      inheritanceModel: 'AD',
      region,
    });
    expect(withGreyed.informative).toBe(true);
    expect(withGreyed.signatures).toEqual([{ origin: 'paternal', value: '0', kind: 'dominant' }]);
  });

  it('still resolves a recessive side when one affected member is greyed on that side', () => {
    // The per-origin intersection has the same collapse hazard. An affected proband
    // resolves recessive paternal:1 / maternal:0; an affected relative greyed on both
    // lanes must not zero the per-origin intersection.
    const proband: TestMember = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const greyedRelative: TestMember = { sample_id: 'AUNT', role: 'mother', affected: true, sex: 'female' };
    const model = infer({
      samples: [
        { sample: 'PROBAND', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }] },
        {
          sample: 'AUNT',
          segments: [
            {
              chr: '1',
              start: 0,
              end: 100,
              hap1: '0',
              hap2: '1',
              hap1_lineage: 'untransmitted',
              hap2_lineage: 'unknown',
            },
          ],
        },
      ],
      members: [proband, greyedRelative],
      inheritanceModel: 'AR',
      region,
    });
    expect(model.signatures).toEqual([
      { origin: 'paternal', value: '1', kind: 'recessive-paternal' },
      { origin: 'maternal', value: '0', kind: 'recessive-maternal' },
    ]);
  });
});

// The embryo calls the family page shows, and a sign-out freezes, are made by the backend
// (backend/app/services/pgt_embryo_calls.py); the haplotype tracks draw the risk lane and each
// member's risk state with the browser's rules. Both answer these cases alike:
// backend/tests/test_pgt_embryo_calls.py runs the same file through the backend.
interface ParityCall {
  state: HaplotypeRiskState;
  roi_not_covered: boolean;
  sex_dependent: { if_male: HaplotypeRiskState; if_female: HaplotypeRiskState } | null;
  /** Left out where there is none, as the model's. */
  undecided_sides?: string[];
}

/** What a case, or an indication of one, answers: the disease haplotypes and each call. */
interface ParityAnswer {
  inheritance_model: string | null;
  region: HaplotypeRiskRegion;
  /** Members called but not read by the disease-haplotype inference. */
  assessed_only?: TestMember[];
  model: {
    mode: string;
    informative: boolean;
    signatures: { origin: string; value: string; kind: string }[];
    undecided_sides?: string[];
  };
  calls: Record<string, ParityCall>;
}

interface ParityCase extends ParityAnswer {
  name: string;
  /** The embryos' donor its indication states to be without its disease. */
  clear_donor?: ClearDonor | null;
  members: TestMember[];
  samples: HaplotypeSampleLike[];
}

/** A family with several indications: its members with their own statuses, which no indication
 * reads, and each indication with the statuses it records for them. */
interface ParityIndicationCase {
  name: string;
  members: ApiFamilyMember[];
  samples: HaplotypeSampleLike[];
  indications: (ParityAnswer & Pick<ApiFamilyIndication, 'position' | 'members'>)[];
}

const expectAnswers = (samples: HaplotypeSampleLike[], members: PlacedMember[], entry: ParityAnswer) => {
  const model = inferDiseaseHaplotypes({ samples, members, inheritanceModel: entry.inheritance_model, region: entry.region });
  expect({
    mode: model.mode,
    informative: model.informative,
    signatures: model.signatures,
    undecided_sides: model.undecidedSides,
  }).toEqual({ undecided_sides: [], ...entry.model });
  const bySample = new Map([...members, ...(entry.assessed_only ?? []).map(placed)].map((member) => [member.sample_id, member]));
  Object.entries(entry.calls).forEach(([sample, expected]) => {
    const member = bySample.get(sample);
    expect(member, sample).toBeDefined();
    const out = assessSampleHaplotypeRisk({ model, samples, member: member!, region: entry.region });
    expect(
      {
        state: out.state,
        roi_not_covered: out.roiNotCovered,
        sex_dependent: out.sexDependent ? { if_male: out.sexDependent.ifMale, if_female: out.sexDependent.ifFemale } : null,
        undecided_sides: out.undecidedSides,
      },
      sample,
    ).toEqual({ undecided_sides: [], ...expected });
  });
};

const fixture = parityCases as unknown as { cases: ParityCase[]; indication_cases: ParityIndicationCase[] };

describe('parity with the backend embryo calls (fixtures/pgtEmbryoCallCases.json)', () => {
  const { cases } = fixture;

  it('holds cases for every model, and for none the haplotypes trace', () => {
    expect(cases.length).toBeGreaterThanOrEqual(20);
    expect(new Set(cases.map((entry) => entry.model.mode))).toEqual(
      new Set(['dominant', 'recessive', 'x_linked_dominant', 'x_linked_recessive', 'unknown']),
    );
  });

  it.each(cases.map((entry) => [entry.name, entry] as const))('%s', (_name, entry) => {
    expectAnswers(entry.samples, ruleMembers(entry.members.map(placed), entry.clear_donor ?? null), entry);
  });
});

// Each indication's calls read the members with its own statuses for its disorder
// (membersForIndication, as the views pass them to the tracks), never their own.
describe('parity at each indication of a family with several (indication_cases)', () => {
  const families = fixture.indication_cases;
  const indications = families.flatMap((family) =>
    family.indications.map((indication) => [`${family.name}: indication ${indication.position}`, family, indication] as const),
  );

  it('holds families with several indications', () => {
    expect(families.length).toBeGreaterThanOrEqual(3);
    families.forEach((family) => expect(family.indications.length, family.name).toBeGreaterThanOrEqual(2));
  });

  it.each(indications)('%s', (_name, family, indication) => {
    const members = membersForIndication(family.members, {
      position: indication.position,
      label: `Indication ${indication.position}`,
      roi_query: null,
      roi: null,
      inheritance_model: indication.inheritance_model as ApiFamilyIndication['inheritance_model'],
      clear_donor: null,
      members: indication.members,
    });
    expectAnswers(family.samples, members.map(placed), indication);
  });
});
