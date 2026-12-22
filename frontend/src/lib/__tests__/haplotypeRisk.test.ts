import { describe, expect, it } from 'vitest';
import {
  assessSampleHaplotypeRisk,
  diseaseHaplotypeKindForLane,
  getHaplotypeLaneSignature,
  getRenderableHaplotypeLanes,
  inferDiseaseHaplotypes,
  interpretSampleHaplotypeRisk,
  riskLocus,
  withClearDonor,
  type ClearDonor,
  type HaplotypeMemberLike,
  type HaplotypeRiskRegion,
  type HaplotypeRiskState,
  type HaplotypeSampleLike,
  type HaplotypeSegmentLike,
} from '../haplotypeRisk';
import { membersForIndication } from '../familyIndication';
import type { ApiFamilyIndication, ApiFamilyMember } from '../apiTypes';
import parityCases from './fixtures/pgtEmbryoCallCases.json';

const region = { chr: '1', start: 40, end: 60 };

describe('haplotype risk inference', () => {
  it('identifies the dominant haplotype shared by an affected parent and child', () => {
    const members: HaplotypeMemberLike[] = [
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

    const model = inferDiseaseHaplotypes({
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
    const members: HaplotypeMemberLike[] = [{ sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' }];
    const samples: HaplotypeSampleLike[] = [
      {
        sample: 'PROBAND',
        segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '1' }],
      },
    ];

    const model = inferDiseaseHaplotypes({
      samples,
      members,
      inheritanceModel: 'AD',
      region,
    });

    expect(model.informative).toBe(false);
    expect(model.signatures).toEqual([]);
  });

  it('requires at least two distinct affected persons contributing ROI candidates for dominant inference', () => {
    const missingSecond = inferDiseaseHaplotypes({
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

    const duplicatePerson = inferDiseaseHaplotypes({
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
    const members: HaplotypeMemberLike[] = [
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

    const model = inferDiseaseHaplotypes({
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
    const members: HaplotypeMemberLike[] = [
      { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
      { sample_id: 'EMBRYO', role: 'embryo', affected: false, sex: 'female' },
    ];
    const samples: HaplotypeSampleLike[] = [
      // maternal lane non-informative ('.') -> only the paternal side resolves
      { sample: 'PROBAND', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '.' }] },
      { sample: 'EMBRYO', segments: [{ chr: '1', start: 0, end: 100, hap1: '1', hap2: '0' }] },
    ];

    const model = inferDiseaseHaplotypes({ samples, members, inheritanceModel: 'AR', region });

    expect(model.signatures.map((s) => s.kind)).toEqual(['recessive-paternal']);
    expect(
      interpretSampleHaplotypeRisk({ model, samples, member: members[1], region }),
    ).toBe('uninformative');
  });

  it('handles X-linked recessive male hemizygosity and carrier females', () => {
    const xRegion = { chr: 'X', start: 40, end: 60 };
    const members: HaplotypeMemberLike[] = [
      {
        sample_id: 'AFFECTED_SON',
        role: 'proband',
        affected: true,
        sex: 'male',
      },
      {
        sample_id: 'CARRIER_DAUGHTER',
        role: 'sibling',
        affected: false,
        sex: 'female',
        carrier_status: 'carrier',
      },
      { sample_id: 'CLEAR_SON', role: 'sibling', affected: false, sex: 'male' },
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

    const model = inferDiseaseHaplotypes({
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

describe('pedigree-aware lineage tags override role-based origin', () => {
  // Three-generation family: the paternal grandmother is stored with role "mother" but
  // the backend tags her shared homolog paternal and her other homolog untransmitted.
  const grandmother: HaplotypeMemberLike = { sample_id: 'GM', role: 'mother', affected: true, sex: 'female' };

  it('uses the lineage tag, not the role, to pick the origin', () => {
    const seg = {
      chr: '1',
      start: 0,
      end: 100,
      hap1: '0',
      hap2: '1',
      hap1_lineage: 'untransmitted',
      hap2_lineage: 'paternal',
    };
    // hap2 is the shared paternal homolog (light blue, shade 1) despite role "mother".
    expect(getHaplotypeLaneSignature(grandmother, seg, 'hap2', '1')).toEqual({ origin: 'paternal', value: '1' });
    // hap1 is untransmitted -> no signature -> rendered grey.
    expect(getHaplotypeLaneSignature(grandmother, seg, 'hap1', '1')).toBeNull();
  });

  it('falls back to role-based origin when no lineage tag is present', () => {
    const seg = { chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' };
    // role "mother" -> both lanes maternal: the origin read for the nuclear core and for a
    // block without a lineage tag.
    expect(getHaplotypeLaneSignature(grandmother, seg, 'hap1', '1')).toEqual({ origin: 'maternal', value: '0' });
    expect(getHaplotypeLaneSignature(grandmother, seg, 'hap2', '1')).toEqual({ origin: 'maternal', value: '1' });
  });

  it('infers the dominant disease haplotype from an affected father + lineage-tagged grandmother', () => {
    const members: HaplotypeMemberLike[] = [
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
    const model = inferDiseaseHaplotypes({ samples, members, inheritanceModel: 'AD', region });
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
    const father: HaplotypeMemberLike = { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' };
    const proband: HaplotypeMemberLike = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const greyedRelative: HaplotypeMemberLike = { sample_id: 'GM', role: 'mother', affected: true, sex: 'female' };
    const members = [father, proband, greyedRelative];
    const baseSamples: HaplotypeSampleLike[] = [
      { sample: 'FATHER', segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }] },
      { sample: 'PROBAND', segments: [{ chr: '1', start: 0, end: 100, hap1: '0', hap2: '1' }] },
    ];

    // Father + proband alone resolve paternal:0.
    const baseModel = inferDiseaseHaplotypes({
      samples: baseSamples,
      members: [father, proband],
      inheritanceModel: 'AD',
      region,
    });
    expect(baseModel.signatures).toEqual([{ origin: 'paternal', value: '0', kind: 'dominant' }]);
    expect(baseModel.informative).toBe(true);

    // Adding the greyed affected relative (both lanes untransmitted/unknown) must NOT
    // wipe the call.
    const withGreyed = inferDiseaseHaplotypes({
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
    const proband: HaplotypeMemberLike = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const greyedRelative: HaplotypeMemberLike = { sample_id: 'AUNT', role: 'mother', affected: true, sex: 'female' };
    const model = inferDiseaseHaplotypes({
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

// No data is not a clear side. A negative call (Unaffected, or the clear side of a Carrier
// call) must rest on the member's OWN haplotype at the ROI, on the parental side that call
// needs, never on "no risk haplotype found", which is also what a member with no block over the
// ROI finds: an embryo without data there is not called Unaffected.
describe('a negative call needs the member\'s own haplotype across the ROI', () => {
  type Seg = HaplotypeSegmentLike;
  const block = (start: number, end: number, hap1: string, hap2: string, extra: Partial<Seg> = {}): Seg => ({
    chr: '1',
    start,
    end,
    hap1,
    hap2,
    ...extra,
  });
  const riskOf = (
    samples: HaplotypeSampleLike[],
    members: HaplotypeMemberLike[],
    inheritanceModel: string,
    member: HaplotypeMemberLike,
    roi: { chr: string; start: number; end: number } = region,
  ) =>
    interpretSampleHaplotypeRisk({
      model: inferDiseaseHaplotypes({ samples, members, inheritanceModel, region: roi }),
      samples,
      member,
      region: roi,
    });

  describe('dominant: the affected father and proband share paternal 1 at the ROI', () => {
    const father: HaplotypeMemberLike = { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' };
    const proband: HaplotypeMemberLike = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const embryo: HaplotypeMemberLike = { sample_id: 'EMBRYO', role: 'embryo', affected: false, sex: 'female' };
    const family: HaplotypeSampleLike[] = [
      { sample: 'FATHER', segments: [block(0, 100, '0', '1')] },
      { sample: 'PROBAND', segments: [block(0, 100, '1', '0')] },
    ];
    const members = [father, proband, embryo];
    const withEmbryo = (segments: Seg[] | null) =>
      segments === null ? family : [...family, { sample: 'EMBRYO', segments }];
    const embryoRisk = (segments: Seg[] | null) => riskOf(withEmbryo(segments), members, 'AD', embryo);

    it('resolves the disease haplotype the embryo calls below are made against', () => {
      const model = inferDiseaseHaplotypes({ samples: family, members, inheritanceModel: 'AD', region });
      expect(model.signatures).toEqual([{ origin: 'paternal', value: '1', kind: 'dominant' }]);
    });

    it.each([
      ['has blocks on the chromosome but none over the ROI', [block(0, 30, '0', '1'), block(70, 100, '0', '1')]],
      ['has no haplotype blocks at all', null],
      ['has no blocks in the response (empty list)', []],
      ['has a block over only part of the ROI', [block(0, 50, '0', '1')]],
      [
        'is grey at the ROI (lineage unknown on both lanes)',
        [block(0, 100, '0', '1', { hap1_lineage: 'unknown', hap2_lineage: 'unknown' })],
      ],
      [
        'is grey on the risk side (paternal lane untransmitted)',
        [block(0, 100, '0', '1', { hap1_lineage: 'untransmitted', hap2_lineage: 'maternal' })],
      ],
      ['has its paternal homolog unconfirmed (?) at the ROI', [block(0, 100, '?', '1')]],
      ['has its paternal homolog deleted (.) at the ROI', [block(0, 100, '.', '1')]],
      [
        'carries a paternal homolog only up to a gap inside the ROI',
        [block(0, 45, '0', '1'), block(55, 100, '0', '1')],
      ],
    ])('is uninformative, not unaffected, when the embryo %s', (_label, segments) => {
      expect(embryoRisk(segments)).toBe('uninformative');
    });

    it('still calls an embryo at risk when it carries the risk haplotype over part of the ROI', () => {
      // A positive call stays conservative: the risk haplotype seen anywhere at the ROI.
      expect(embryoRisk([block(0, 50, '1', '0')])).toBe('affected_or_at_risk');
    });

    it('still calls an embryo unaffected when adjacent blocks cover the ROI between them', () => {
      expect(embryoRisk([block(0, 50, '0', '1'), block(50, 100, '0', '0')])).toBe('unaffected_non_carrier');
      // Blocks written as closed intervals (end + 1 = next start) leave no position uncovered.
      expect(embryoRisk([block(0, 49, '0', '1'), block(50, 100, '0', '0')])).toBe('unaffected_non_carrier');
    });

    it('does not need the other parent\'s side: a donor family\'s embryo is called on the known side', () => {
      // Single-parent (donor) PGT: the donor lane is grey by construction. The dominant
      // haplotype is paternal, so the paternal lane alone decides.
      expect(
        embryoRisk([block(0, 100, '0', '0', { hap1_lineage: 'paternal', hap2_lineage: 'untransmitted' })]),
      ).toBe('unaffected_non_carrier');
    });

    it('does not take an unconfirmed side (?) the affected share for the disease haplotype', () => {
      // Before the first informative site of a side the trio block builder writes '?'. Two
      // affected children with '?' there share no known homolog; read as one, '?' would be the
      // "disease haplotype", and every embryo with a confirmed paternal homolog would read
      // unaffected against it.
      const sib: HaplotypeMemberLike = { sample_id: 'SIB', role: 'sibling', affected: true, sex: 'male' };
      const samples: HaplotypeSampleLike[] = [
        { sample: 'PROBAND', segments: [block(0, 100, '?', '0')] },
        { sample: 'SIB', segments: [block(0, 100, '?', '1')] },
        { sample: 'EMBRYO', segments: [block(0, 100, '0', '1')] },
      ];
      const affectedChildren = [proband, sib, embryo];
      const model = inferDiseaseHaplotypes({ samples, members: affectedChildren, inheritanceModel: 'AD', region });
      expect(model.informative).toBe(false);
      expect(interpretSampleHaplotypeRisk({ model, samples, member: embryo, region })).toBe('uninformative');
    });

    it('reads a single-position ROI covered by the block around it', () => {
      const point = { chr: '1', start: 50, end: 50 };
      const samples = withEmbryo([block(0, 100, '0', '1')]);
      expect(riskOf(samples, members, 'AD', embryo, point)).toBe('unaffected_non_carrier');
      expect(riskOf(withEmbryo([block(60, 100, '0', '1')]), members, 'AD', embryo, point)).toBe('uninformative');
    });
  });

  describe('recessive: the affected proband resolves paternal 1 and maternal 0', () => {
    const proband: HaplotypeMemberLike = { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' };
    const embryo: HaplotypeMemberLike = { sample_id: 'EMBRYO', role: 'embryo', affected: false, sex: 'female' };
    const embryoRisk = (segments: Seg[] | null) =>
      riskOf(
        [
          { sample: 'PROBAND', segments: [block(0, 100, '1', '0')] },
          ...(segments === null ? [] : [{ sample: 'EMBRYO', segments }]),
        ],
        [proband, embryo],
        'AR',
        embryo,
      );

    it.each([
      ['has no haplotype blocks at all', null],
      ['has blocks only outside the ROI', [block(70, 100, '0', '1')]],
      ['is clear on the paternal side but has no maternal homolog at the ROI', [block(0, 100, '0', '.')]],
      [
        'is clear on the maternal side but grey on the paternal side',
        [block(0, 100, '0', '1', { hap1_lineage: 'unknown', hap2_lineage: 'maternal' })],
      ],
    ])('is uninformative, not unaffected, when the embryo %s', (_label, segments) => {
      expect(embryoRisk(segments)).toBe('uninformative');
    });

    it('is uninformative, not a carrier, when the other side is missing at the ROI', () => {
      // A carrier call says the other homolog is clear; with no maternal homolog seen the
      // embryo may as well be affected.
      expect(embryoRisk([block(0, 100, '1', '.')])).toBe('uninformative');
      // Maternal 1 (clear) seen over only part of the ROI: maternal 0 may be past it.
      expect(embryoRisk([block(0, 50, '1', '1')])).toBe('uninformative');
    });

    it('still makes the calls it has the data for', () => {
      expect(embryoRisk([block(0, 100, '1', '0')])).toBe('affected_or_at_risk');
      expect(embryoRisk([block(0, 50, '1', '0')])).toBe('affected_or_at_risk');
      expect(embryoRisk([block(0, 100, '1', '1')])).toBe('carrier');
      expect(embryoRisk([block(0, 100, '0', '1')])).toBe('unaffected_non_carrier');
    });
  });

  describe('X-linked: a son has one X, from his mother', () => {
    const xRoi = { chr: 'X', start: 40, end: 60 };
    // A block outside the pseudo-autosomal regions, as the backend marks it.
    const xBlock = (start: number, end: number, hap1: string, hap2: string): Seg =>
      block(start, end, hap1, hap2, { chr: 'X', hemizygous_in_males: true });

    describe('recessive, resolved from an affected son (maternal 1)', () => {
      const affectedSon: HaplotypeMemberLike = { sample_id: 'SON', role: 'proband', affected: true, sex: 'male' };
      const risk = (member: HaplotypeMemberLike, segments: Seg[]) =>
        riskOf(
          [
            { sample: 'SON', segments: [xBlock(0, 100, '0', '1')] },
            { sample: member.sample_id, segments },
          ],
          [affectedSon, member],
          'XLR',
          member,
          xRoi,
        );
      const maleEmbryo: HaplotypeMemberLike = { sample_id: 'E_MALE', role: 'embryo', affected: false, sex: 'male' };
      const femaleEmbryo: HaplotypeMemberLike = {
        sample_id: 'E_FEMALE',
        role: 'embryo',
        affected: false,
        sex: 'female',
      };

      it('is uninformative for a male embryo with no X block over the ROI', () => {
        expect(risk(maleEmbryo, [xBlock(70, 100, '?', '0')])).toBe('uninformative');
        expect(risk(maleEmbryo, [xBlock(0, 100, '?', '?')])).toBe('uninformative');
      });

      it('is uninformative for a female embryo whose maternal homolog is missing at the ROI', () => {
        expect(risk(femaleEmbryo, [xBlock(0, 100, '0', '.')])).toBe('uninformative');
      });

      it('still calls a son from his maternal X alone, and a daughter carrier from hers', () => {
        // The trio block builder never confirms a son's paternal X side ('?'); his call rests
        // on the X he has.
        expect(risk(maleEmbryo, [xBlock(0, 100, '?', '0')])).toBe('unaffected_non_carrier');
        expect(risk(maleEmbryo, [xBlock(0, 100, '?', '1')])).toBe('affected_or_at_risk');
        expect(risk(femaleEmbryo, [xBlock(0, 100, '0', '1')])).toBe('carrier');
        expect(risk(femaleEmbryo, [xBlock(0, 100, '0', '0')])).toBe('unaffected_non_carrier');
      });
    });

    describe('dominant, from an affected father and daughter (paternal 1)', () => {
      const father: HaplotypeMemberLike = { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' };
      const daughter: HaplotypeMemberLike = { sample_id: 'DAUGHTER', role: 'proband', affected: true, sex: 'female' };
      const son: HaplotypeMemberLike = { sample_id: 'E_SON', role: 'embryo', affected: false, sex: 'male' };
      const risk = (segments: Seg[]) =>
        riskOf(
          [
            { sample: 'FATHER', segments: [xBlock(0, 100, '1', '1')] },
            { sample: 'DAUGHTER', segments: [xBlock(0, 100, '1', '0')] },
            { sample: 'E_SON', segments },
          ],
          [father, daughter, son],
          'XLD',
          son,
          xRoi,
        );

      it('calls a son unaffected on his maternal X, and uninformative without it', () => {
        expect(risk([xBlock(0, 100, '?', '0')])).toBe('unaffected_non_carrier');
        expect(risk([xBlock(70, 100, '?', '0')])).toBe('uninformative');
      });
    });

    // An embryo's sex is often not recorded. In X-linked recessive disease a son with the
    // maternal risk haplotype is affected and a daughter a carrier, so a call that depends on
    // the sex must not assume one: never a daughter's "Carrier".
    describe("recessive, the embryo's sex not recorded", () => {
      const affectedSon: HaplotypeMemberLike = { sample_id: 'SON', role: 'proband', affected: true, sex: 'male' };
      const embryo: HaplotypeMemberLike = { sample_id: 'EMBRYO', role: 'embryo', affected: false, sex: 'unknown' };
      const assess = (members: HaplotypeMemberLike[], samples: HaplotypeSampleLike[]) =>
        assessSampleHaplotypeRisk({
          model: inferDiseaseHaplotypes({ samples, members, inheritanceModel: 'XLR', region: xRoi }),
          samples,
          member: embryo,
          region: xRoi,
        });
      // The affected son resolves the mother's risk X: maternal 1.
      const fromAffectedSon = (segments: Seg[]) =>
        assess(
          [affectedSon, embryo],
          [
            { sample: 'SON', segments: [xBlock(0, 100, '?', '1')] },
            { sample: 'EMBRYO', segments },
          ],
        );

      it('calls an embryo with the maternal risk haplotype at risk, not a carrier, and says why', () => {
        expect(fromAffectedSon([xBlock(0, 100, '?', '1')])).toEqual({
          state: 'affected_or_at_risk',
          roiNotCovered: false,
          sexDependent: { ifMale: 'affected_or_at_risk', ifFemale: 'carrier' },
          undecidedSides: [],
        });
      });

      it('still calls an embryo with the other maternal X unaffected, whatever its sex', () => {
        const out = fromAffectedSon([xBlock(0, 100, '?', '0')]);
        expect(out.state).toBe('unaffected_non_carrier');
        expect(out.sexDependent ?? null).toBeNull();
      });

      it('is uninformative for missing data, not for its sex, when its maternal X is not seen', () => {
        const out = fromAffectedSon([xBlock(70, 100, '?', '1')]);
        expect(out.state).toBe('uninformative');
        expect(out.roiNotCovered).toBe(true);
        expect(out.sexDependent ?? null).toBeNull();
      });

      it('is uninformative, not a carrier or unaffected, when the calls differ and neither is at risk', () => {
        // An affected father's X: a daughter inherits it (a carrier), a son does not.
        const father: HaplotypeMemberLike = {
          sample_id: 'FATHER',
          role: 'father',
          parent_side: 'paternal',
          affected: true,
          sex: 'male',
        };
        // Recorded as no carrier, so that her side is clear.
        const mother: HaplotypeMemberLike = {
          sample_id: 'MOTHER',
          role: 'mother',
          parent_side: 'maternal',
          clinical_status: 'unaffected',
          carrier_status: 'not_carrier',
          sex: 'female',
        };
        const fromAffectedFather = (segments: Seg[]) =>
          assess(
            [father, mother, embryo],
            [
              { sample: 'FATHER', segments: [xBlock(0, 100, '1', '0')] },
              { sample: 'EMBRYO', segments },
            ],
          );
        expect(fromAffectedFather([xBlock(0, 100, '1', '0')])).toEqual({
          state: 'uninformative',
          roiNotCovered: false,
          sexDependent: { ifMale: 'unaffected_non_carrier', ifFemale: 'carrier' },
          undecidedSides: [],
        });
        // No paternal X seen: a daughter's call has no data, a son's needs none.
        expect(fromAffectedFather([xBlock(0, 100, '?', '0')])).toEqual({
          state: 'uninformative',
          roiNotCovered: false,
          sexDependent: { ifMale: 'unaffected_non_carrier', ifFemale: 'uninformative' },
          undecidedSides: [],
        });
      });

      it('keeps the call of an embryo whose sex is recorded', () => {
        const daughter = (segments: Seg[]) =>
          assessSampleHaplotypeRisk({
            model: inferDiseaseHaplotypes({
              samples: [{ sample: 'SON', segments: [xBlock(0, 100, '?', '1')] }],
              members: [affectedSon],
              inheritanceModel: 'XLR',
              region: xRoi,
            }),
            samples: [{ sample: 'EMBRYO', segments }],
            member: { ...embryo, sex: 'female' },
            region: xRoi,
          });
        const out = daughter([xBlock(0, 100, '?', '1')]);
        expect(out.state).toBe('carrier');
        expect(out.sexDependent ?? null).toBeNull();
      });
    });
  });

  // In the pseudo-autosomal regions a son has two copies: his mother's and his father's
  // (on the father's X or Y). Read on his maternal copy alone, a paternal risk haplotype there
  // would not be seen (SHOX in PAR1, pseudo-autosomal dominant).
  describe('pseudo-autosomal: a son has two copies there', () => {
    const parRoi = { chr: 'X', start: 600_000, end: 650_000 };
    // A PAR1 block (GRCh38), as the backend marks it: not one copy in males.
    const parBlock = (hap1: string, hap2: string, lineage: [string, string]): Seg =>
      block(10_001, 2_781_479, hap1, hap2, {
        chr: 'X',
        hap1_lineage: lineage[0],
        hap2_lineage: lineage[1],
        hemizygous_in_males: false,
      });
    const father: HaplotypeMemberLike = { sample_id: 'FATHER', role: 'father', affected: true, sex: 'male' };
    const daughter: HaplotypeMemberLike = { sample_id: 'DAUGHTER', role: 'proband', affected: true, sex: 'female' };
    const son: HaplotypeMemberLike = { sample_id: 'E_SON', role: 'embryo', affected: false, sex: 'male' };
    const members = [father, daughter, son];
    // The affected father's homolog 1 is the one his affected daughter carries.
    const family: HaplotypeSampleLike[] = [
      { sample: 'FATHER', segments: [parBlock('1', '0', ['paternal', 'paternal'])] },
      { sample: 'DAUGHTER', segments: [parBlock('1', '0', ['paternal', 'maternal'])] },
    ];
    const sonRisk = (segments: Seg[], samples: HaplotypeSampleLike[] = family) =>
      riskOf([...samples, { sample: 'E_SON', segments }], members, 'AD', son, parRoi);

    it('resolves the paternal risk haplotype at a PAR1 locus', () => {
      const model = inferDiseaseHaplotypes({ samples: family, members, inheritanceModel: 'AD', region: parRoi });
      expect(model.signatures).toEqual([{ origin: 'paternal', value: '1', kind: 'dominant' }]);
    });

    it('calls a son with the paternal risk haplotype at risk', () => {
      expect(sonRisk([parBlock('1', '0', ['paternal', 'maternal'])])).toBe('affected_or_at_risk');
      expect(getRenderableHaplotypeLanes(son, parBlock('1', '0', ['paternal', 'maternal']), 'X')).toEqual([
        'hap1',
        'hap2',
      ]);
    });

    it('calls a son with the other paternal homolog, both sides seen, unaffected', () => {
      expect(sonRisk([parBlock('0', '1', ['paternal', 'maternal'])])).toBe('unaffected_non_carrier');
    });

    it('reads a son on both copies across an ROI that crosses the PAR1 boundary', () => {
      // Past the boundary the backend marks his block one-copy, so his father's side is seen
      // over only part of the ROI: no call, rather than one read from his maternal X alone.
      const acrossBoundary = { chr: 'X', start: 2_700_000, end: 2_900_000 };
      const pastPar = block(2_781_480, 5_000_000, '0', '1', {
        chr: 'X',
        hap1_lineage: 'paternal',
        hap2_lineage: 'maternal',
        hemizygous_in_males: true,
      });
      const sonBlocks = [parBlock('0', '1', ['paternal', 'maternal']), pastPar];
      const samples = [...family, { sample: 'E_SON', segments: sonBlocks }];
      expect(riskOf(samples, members, 'AD', son, acrossBoundary)).toBe('uninformative');
    });

    it('does not call a son unaffected where the assembly\'s PARs are not known', () => {
      // The backend then marks no block as one copy, so a son is read on both lanes: an
      // X-linked dominant call against his father's haplotype needs his paternal side, which
      // the trio phasing leaves unconfirmed ('?') outside a PAR. Read on his maternal X alone
      // he would be called unaffected, which at a PAR locus can be wrong.
      const xRoi = { chr: 'X', start: 40, end: 60 };
      const unmarked = (hap1: string, hap2: string): Seg => block(0, 100, hap1, hap2, { chr: 'X' });
      const risk = riskOf(
        [
          { sample: 'FATHER', segments: [unmarked('1', '1')] },
          { sample: 'DAUGHTER', segments: [unmarked('1', '0')] },
          { sample: 'E_SON', segments: [unmarked('?', '0')] },
        ],
        members,
        'XLD',
        son,
        xRoi,
      );
      expect(risk).toBe('uninformative');
    });
  });
});

describe('degraded / empty input fails safe (REQ-PERF-003)', () => {
  it('yields a non-informative model and an uninformative embryo call', () => {
    const model = inferDiseaseHaplotypes({
      samples: [],
      members: [],
      inheritanceModel: 'AD',
      region,
    });
    expect(model.informative).toBe(false);
    expect(model.signatures).toEqual([]);

    const risk = interpretSampleHaplotypeRisk({
      model,
      samples: [],
      member: { sample_id: 'EMBRYO', role: 'embryo', sex: 'female' },
      region,
    });
    expect(risk).toBe('uninformative');
  });
});

// The embryo calls the family page shows, and a sign-out freezes, are made by the backend
// (backend/app/services/pgt_embryo_calls.py); the haplotype tracks draw the risk lane and each
// member's risk state with the rules here. Both answer these cases alike:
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
  assessed_only?: HaplotypeMemberLike[];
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
  members: HaplotypeMemberLike[];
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

const expectAnswers = (samples: HaplotypeSampleLike[], members: HaplotypeMemberLike[], entry: ParityAnswer) => {
  const model = inferDiseaseHaplotypes({ samples, members, inheritanceModel: entry.inheritance_model, region: entry.region });
  expect({
    mode: model.mode,
    informative: model.informative,
    signatures: model.signatures,
    undecided_sides: model.undecidedSides,
  }).toEqual({ undecided_sides: [], ...entry.model });
  const bySample = new Map([...members, ...(entry.assessed_only ?? [])].map((member) => [member.sample_id, member]));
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
    expectAnswers(entry.samples, withClearDonor(entry.members, entry.clear_donor ?? null), entry);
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
    expectAnswers(family.samples, members, indication);
  });
});

// A track reads the risk at the indication's region under its model, and nowhere without both.
describe('riskLocus', () => {
  it('is the region of interest when the indication has a model the haplotypes trace', () => {
    expect(riskLocus(region, 'AR')).toBe(region);
    expect(riskLocus(region, null)).toBeNull();
    expect(riskLocus(region, 'mitochondrial')).toBeNull();
    expect(riskLocus(null, 'AD')).toBeNull();
    expect(riskLocus({ start: 40, end: 60 }, 'AD')).toBeNull();
  });
});
