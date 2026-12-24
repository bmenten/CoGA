import { describe, expect, it } from 'vitest';
import type {
  PgtAnalysisOut,
  PgtDiseaseHaplotypeOut,
  PgtEmbryoOut,
  PgtEmbryoQcVerdictOut,
  PgtIndicationOut,
} from '../apiSchema.generated';
import { pgtAnalysis as analysis, pgtEmbryo as embryo, pgtIndication, pgtMember } from '../../test/pgtAnalysis';
import {
  donorNotReadNote,
  combinedCallBasis,
  describeQcFinding,
  describeQcSides,
  diseaseHaplotypeWithheldWarning,
  embryoClassificationsAt,
  formatQcRate,
  indicationNotCalledReason,
  markersOffBlockWarning,
  mixedHomologsWarning,
  noCallReason,
  noMarkersWarning,
  qcGateWarnings,
  qcNotCountedReason,
  qcNotCountedWarning,
  qcVerdictWarning,
  segregationStateLabel,
  sexUnknownWarning,
  unusedRelativesNote,
  BLOCKS_OUTDATED_WARNING,
} from '../embryoSegregation';

// The backend makes the embryo calls (backend/app/services/pgt_embryo_calls.py; its rules are
// tested in backend/tests/test_pgt_embryo_calls.py). The family page reads them as served
// (the analysis and embryo builders: test/pgtAnalysis.ts).
const correction = {
  parent: 'FATHER',
  side: 'father' as const,
  chr: '7',
  position: 30_400_000,
  end: 30_450_000,
  children_switching: 3,
  children: 3,
};

// A member's phasing QC whose paternal markers near the ROI are all off its block.
const QC_OFF_BLOCK = {
  informative_sites: 200,
  mendel_errors: 0,
  mendel_rate: 0,
  paternal_markers: 120,
  maternal_markers: 80,
  paternal_markers_left: 60,
  paternal_markers_right: 60,
  maternal_markers_left: 40,
  maternal_markers_right: 40,
  paternal_discordance: 0.3,
  maternal_discordance: 0.01,
  paternal_block_markers: 55,
  maternal_block_markers: 40,
  paternal_block_discordance: 1,
  maternal_block_discordance: 0,
};

/** The calls at the analysis's first indication. */
const classify = (served: PgtAnalysisOut) => embryoClassificationsAt(served, served.indications[0]);

describe('embryoClassificationsAt', () => {
  it('reads each called embryo with its warnings, as the backend made the call', () => {
    const out = classify(
      analysis(
        [
          embryo({ sample: 'E_RISK', call: 'affected_or_at_risk', recombinations: [30_550_000] }),
          embryo({ sample: 'E_GAP', call: 'uninformative', roi_not_covered: true }),
          embryo({
            sample: 'E_SEX',
            call: 'affected_or_at_risk',
            sex: 'und',
            sex_dependent: { if_male: 'affected_or_at_risk', if_female: 'carrier' },
          }),
        ],
        { phase_corrections: [correction] },
      ),
    );

    expect([...out.keys()]).toEqual(['E_RISK', 'E_GAP', 'E_SEX']);
    expect(out.get('E_RISK')).toEqual({
      sampleId: 'E_RISK',
      state: 'affected_or_at_risk',
      recombinationNearRoi: true,
      uninformative: false,
      noCallReason: null,
      oneSide: null,
      sexDependent: null,
      restsOnDonor: false,
      phaseCorrectionsNearRoi: [correction],
      qcVerdict: null,
      qcNotCountedReason: 'the embryo is not recorded as a child of the couple',
      mixedHomologs: [],
      markersOffBlock: [],
      sidesWithoutMarkers: [],
      maxMarkerDiscordance: 0.1,
      diseaseHaplotypeWithheld: null,
    });
    expect(out.get('E_GAP')).toMatchObject({
      state: 'uninformative',
      uninformative: true,
      noCallReason: expect.stringMatching(/^This embryo's haplotype does not cover the ROI/),
    });
    expect(out.get('E_SEX')?.sexDependent).toEqual({ ifMale: 'affected_or_at_risk', ifFemale: 'carrier' });
    // The parents' corrections near the ROI flag every embryo.
    expect(out.get('E_GAP')?.phaseCorrectionsNearRoi).toEqual([correction]);
  });

  it('reads an embryo of an analysis without a disease haplotype as uninformative for that reason', () => {
    const out = classify(
      analysis([embryo({ call: 'uninformative' })], { disease_haplotype_resolved: false, disease_haplotypes: [] }),
    );
    expect(out.get('E1')).toMatchObject({
      uninformative: true,
      noCallReason:
        'No disease haplotype could be resolved at the ROI: the recorded statuses and the haplotypes read there do not single one out, so no call can be made.',
    });
  });

  it("says of a recessive disorder without a haplotype what would tell each parent's", () => {
    const parents = (['paternal', 'maternal'] as const).map((parent_side) =>
      pgtMember({ sample: parent_side === 'paternal' ? 'FATHER' : 'MOTHER', parent_side, carrier_status: 'carrier', carrier_type: 'proven' }),
    );
    const unresolved = { disease_haplotype_resolved: false, disease_haplotypes: [], members: parents };
    const reason = (inheritance_model: 'AD' | 'AR') =>
      classify(analysis([embryo({ call: 'uninformative' })], { ...unresolved, inheritance_model })).get('E1')?.noCallReason;
    expect(reason('AR')).toBe(
      "No disease haplotype could be resolved at the ROI: the recorded statuses and the haplotypes read there do not single one out, so no call can be made. The father's disease haplotype is not told. Sequence one of his parents, and record the carrier test of both, a carrier as proven or obligate; that one's alone is enough where it is not a carrier. A brother or sister who is not a carrier may tell it too. The mother's disease haplotype is not told. Sequence one of her parents, and record the carrier test of both, a carrier as proven or obligate; that one's alone is enough where it is not a carrier. A brother or sister who is not a carrier may tell it too.",
    );
    // Of a dominant disorder two carriers are both ill, or may be: a child of theirs may have it from either.
    expect(reason('AD')).toMatch(/so no call can be made\. Both of the embryos' parents are recorded as affected or as a carrier/);
  });

  it('says of a dominant disorder without a haplotype that the variant may be new in the affected parent', () => {
    const father = pgtMember({ sample: 'FATHER', parent_side: 'paternal', affected: true, clinical_status: 'affected' });
    const unresolved = { disease_haplotype_resolved: false, disease_haplotypes: [], members: [father] };
    const reason = (inheritance_model: 'AD' | 'XLD') =>
      classify(analysis([embryo({ call: 'uninformative' })], { ...unresolved, inheritance_model })).get('E1')?.noCallReason;
    expect(reason('AD')).toMatch(
      /^No disease haplotype could be resolved at the ROI: .* so no call can be made\. Nobody but the father is recorded as affected or as an obligate carrier, so the variant may be new in him/,
    );
    expect(reason('XLD')).toMatch(/so no call can be made\.$/);
  });

  it("carries what the one side told of a recessive disorder tells of an embryo, beside its call", () => {
    const out = classify(
      analysis([embryo({ call: 'uninformative', one_side: 'carrier_or_affected' }), embryo({ sample: 'E2' })], { inheritance_model: 'AR' }),
    );
    expect(out.get('E1')).toMatchObject({ state: 'uninformative', oneSide: 'carrier_or_affected' });
    expect(out.get('E2')?.oneSide).toBeNull();
  });

  it("says when a recessive disorder's haplotype was resolved on one parent's side alone", () => {
    const paternal: PgtDiseaseHaplotypeOut = { origin: 'paternal', homolog: '1', kind: 'recessive-paternal', read_from: [] };
    const maternal: PgtDiseaseHaplotypeOut = { origin: 'maternal', homolog: '0', kind: 'recessive-maternal', read_from: [] };
    const reason = (
      disease_haplotypes: PgtIndicationOut['disease_haplotypes'],
      undecided_sides: PgtEmbryoOut['undecided_sides'],
    ) =>
      classify(
        analysis([embryo({ call: 'uninformative', undecided_sides })], { inheritance_model: 'AR', disease_haplotypes }),
      ).get('E1')?.noCallReason;
    expect(reason([maternal], ['paternal'])).toBe(
      "A disease haplotype was resolved at the ROI on the mother's side only, and a recessive call needs both parents', so no call can be made. The father's disease haplotype is not told: the embryos have no father recorded.",
    );
    // An affected father's two homologs are on one side.
    expect(reason([paternal, { ...paternal, homolog: '0' }], ['maternal'])).toBe(
      "A disease haplotype was resolved at the ROI on the father's side only, and a recessive call needs both parents', so no call can be made. The mother's disease haplotype is not told: the embryos have no mother recorded.",
    );
    // Both sides, or a dominant haplotype: the blocks give a call, and something else is in its way.
    expect(reason([paternal, maternal], [])).toBeNull();
    expect(reason([{ origin: 'paternal', homolog: '1', kind: 'dominant', read_from: [] }], [])).toBeNull();
  });

  it("says why a side of an X-linked recessive disorder's call is undecided", () => {
    const x = (origin: 'paternal' | 'maternal'): PgtDiseaseHaplotypeOut => ({ origin, homolog: '0', kind: 'x-linked', read_from: [] });
    // The parent of each undecided side, with these statuses, or each of two people the embryos name
    // there; null: no member is that parent.
    const reason = (
      disease_haplotypes: PgtIndicationOut['disease_haplotypes'],
      undecided_sides: PgtEmbryoOut['undecided_sides'],
      ...parents: (Pick<PgtIndicationOut['members'][number], 'clinical_status' | 'carrier_status'> | null)[]
    ) => {
      const members = undecided_sides.flatMap((parent_side) =>
        parents.flatMap((parent, index) =>
          parent
            ? [
                {
                  sample: `PARENT${index}`,
                  person_id: `PARENT${index}`,
                  role: null,
                  sex: null,
                  affected: parent.clinical_status === 'affected',
                  carrier_type: null,
                  carrier_test: null,
                  parent_side,
                  parents: [],
                  open_sides: [],
                  parents_related: null,
                  risk_state: null,
                  ...parent,
                },
              ]
            : [],
        ),
      );
      return classify(
        analysis([embryo({ call: 'uninformative', undecided_sides })], {
          inheritance_model: 'XLR',
          disease_haplotypes,
          members,
        }),
      ).get('E1')?.noCallReason;
    };
    const carrier = { clinical_status: 'unaffected', carrier_status: 'carrier' };
    const affected = { clinical_status: 'affected', carrier_status: null };
    const clear = { clinical_status: 'unaffected', carrier_status: 'not_carrier' };
    const unrecorded = { clinical_status: 'unknown', carrier_status: null };
    for (const mothers of [[carrier], [clear, unrecorded], [clear, carrier]]) {
      expect(reason([x('paternal')], ['maternal'], ...mothers)).toMatch(
        /^No disease haplotype could be resolved at the ROI on the mother's side, and the recorded statuses do not rule out that the mother carries the disease, so no call can be made\.$/,
      );
    }
    expect(reason([x('paternal'), x('maternal')], ['maternal'], affected)).toMatch(
      /^This embryo has the mother's other haplotype at the ROI, and she is recorded as affected.* What may settle it: that a relative with this haplotype is not a carrier\.$/,
    );
    for (const fathers of [[affected], [carrier], [clear, affected]]) {
      expect(reason([x('maternal')], ['paternal'], ...fathers)).toMatch(
        /^A father recorded for the embryos is affected or a carrier, and his X could not be told at the ROI/,
      );
    }
    // The mother is no patient: an affected female shows her haplotype, or the other one.
    expect(reason([x('paternal'), x('maternal')], ['maternal'], carrier)).toMatch(
      /^This embryo has the mother's other haplotype at the ROI\. It may carry the disease too/,
    );
    for (const fathers of [[unrecorded], [clear, unrecorded]]) {
      expect(reason([x('maternal')], ['paternal'], ...fathers)).toMatch(
        /^The recorded statuses do not say whether the embryos' father is affected, and an affected member or a carrier may have his X, so no call can be made\. Record his status\.$/,
      );
    }
    // No parent is recorded there: record one, or state the donor's status.
    expect(reason([x('paternal')], ['maternal'], null)).toBe(
      'The embryos have no mother recorded, and nothing rules out that she carries the disease, so no call can be made. Record her, or state on the indication that the egg donor is not a carrier.',
    );
    expect(reason([x('maternal')], ['paternal'], null)).toBe(
      'The embryos have no father recorded, and an affected member or a carrier may be him or have his X, so no call can be made. Record him.',
    );
    // Both sides open: each gives its reason.
    expect(reason([], ['paternal', 'maternal'], unrecorded)).toMatch(/^The recorded statuses do not say .* on the mother's side, /);
    // The parent is recorded as clear, and no male is affected: the affected females tell.
    expect(reason([x('paternal')], ['maternal'], clear)).toMatch(
      /^The embryos' mother is recorded as not a carrier, but the haplotypes at the ROI do not settle /,
    );
    expect(reason([x('maternal')], ['paternal'], clear)).toMatch(
      /^The embryos' father is recorded as without the disease, but the haplotypes at the ROI do not settle /,
    );
  });

  describe('where an affected female may be ill on an X that is read as clear', () => {
    type Member = PgtIndicationOut['members'][number];
    const member = (sample: string, stated: Partial<Member>): Member => ({
      sample, person_id: sample, role: 'relative', parent_side: null, parents: [], open_sides: [], parents_related: null,
      sex: 'female', affected: false, clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: null, ...stated,
    });
    const affected = { affected: true, clinical_status: 'affected' };
    const father = member('FATHER', { parent_side: 'paternal', sex: 'male', clinical_status: 'unaffected' });
    const mother = member('MOTHER', { parent_side: 'maternal', carrier_status: 'not_carrier' });
    const carrier = { ...mother, carrier_status: 'carrier' };
    const son = member('SON', { ...affected, sex: 'male', parents: ['FATHER', 'MOTHER'] });
    const daughter = (parents: string[], sample = 'DAUGHTER') => member(sample, { ...affected, parents });
    /** Why an embryo is not called on this side: with a disease haplotype on it, or on the other one alone. */
    const reason = (
      side: 'paternal' | 'maternal',
      members: Member[],
      { resolved = side === 'paternal' ? 'maternal' : 'paternal', ...stated }: Partial<PgtIndicationOut> & { resolved?: 'paternal' | 'maternal' } = {},
    ) =>
      classify(
        analysis([embryo({ call: 'uninformative', undecided_sides: [side] })], {
          inheritance_model: 'XLR',
          disease_haplotypes: [{ origin: resolved, homolog: '0', kind: 'x-linked', read_from: [] }],
          members,
          ...stated,
        }),
      ).get('E1')?.noCallReason;

    it("says what may settle the mother's other X", () => {
      expect(reason('maternal', [father, carrier, son, daughter(['MOTHER'])], { resolved: 'maternal' })).toBe(
        "This embryo has the mother's other haplotype at the ROI. It may carry the disease too, as an affected female or a carrier may have the disease on either of her X's, so no call can be made. What may settle it, where it is missing: the phased genotypes of each affected relative, the sex of each carrier, both parents of each affected female or carrier and their statuses, that the mother is unaffected or not a carrier, or that a relative with this haplotype is not a carrier.",
      );
    });

    it("asks for the mother of the father's affected daughter, or for the haplotypes of the couple's", () => {
      const told = (recorded: string, remedy: string) =>
        `The embryos' ${recorded}, but the haplotypes at the ROI do not settle whether an affected female has the disease on an X of hers: an embryo with the same two X's as she has may be affected too, so no call can be made. ${remedy} Record that the father is affected, if so.`;
      const hers = 'Record the mother of DAUGHTER, if this is another woman.';
      expect(reason('maternal', [father, mother, daughter(['FATHER'])])).toBe(told('mother is recorded as not a carrier', hers));
      expect(reason('maternal', [father, daughter(['FATHER'])], { clear_donor: 'egg' })).toBe(
        told('egg donor is stated not to be a carrier', hers),
      );
      // One recorded with another woman is read, and says nothing of this mother.
      expect(
        reason('maternal', [father, mother, daughter(['FATHER', 'OTHER'], 'HALF_SISTER'), daughter(['FATHER', 'MOTHER'])]),
      ).toBe(told('mother is recorded as not a carrier', 'Import the phased genotypes of DAUGHTER, if the file lacks them.'));
      // Where the statement on the donor alone does not bring the calls back.
      const none = 'Record her, or state on the indication that the egg donor is not a carrier.';
      expect(reason('maternal', [father, daughter(['FATHER'])])?.endsWith(`${none} ${hers}`)).toBe(true);
      for (const members of [[father, daughter(['FATHER']), son], [{ ...father, ...affected }, daughter(['FATHER'])]]) {
        expect(reason('maternal', members)?.endsWith(none)).toBe(true);
      }
    });

    it("asks for the father of the mother's affected daughter, where only females are affected", () => {
      const his = 'Record the father of DAUGHTER, if this is another man.';
      const unrecorded = { ...father, clinical_status: 'unknown' };
      expect(reason('paternal', [unrecorded, carrier, daughter(['MOTHER'])])?.endsWith(`Record his status. ${his}`)).toBe(true);
      expect(reason('paternal', [unrecorded, carrier, son, daughter(['MOTHER'])])?.endsWith('Record his status.')).toBe(true);
      expect(reason('paternal', [father, carrier, daughter(['MOTHER'])])).toBe(
        `The embryos' father is recorded as without the disease, but the haplotypes at the ROI do not settle whether an affected female has the disease on his X: an embryo with the same two X's as she has may be affected too, so no call can be made. ${his}`,
      );
      // A sperm donor stated to be unaffected leaves it open too, so only a record of the father is asked for.
      expect(reason('paternal', [carrier, daughter(['MOTHER', 'EX'])])?.endsWith('Record him.')).toBe(true);
      expect(reason('paternal', [carrier, daughter(['MOTHER', 'EX'])], { clear_donor: 'sperm' })).toBe(
        "The embryos' sperm donor is stated to be unaffected, but the haplotypes at the ROI do not settle whether an affected female has the disease on his X: an embryo with the same two X's as she has may be affected too, so no call can be made.",
      );
    });

    it('says that affected males who share no haplotype single none out', () => {
      const brother = { ...son, sample: 'BROTHER', person_id: 'BROTHER' };
      expect(reason('maternal', [father, mother, son, brother])).toBe(
        "The affected members' haplotypes at the ROI on the mother's side do not single out the disease haplotype there, so no call can be made.",
      );
    });
  });

  it("says when nothing of an egg donor's son was read", () => {
    const unread = (sides: ('paternal' | 'maternal')[], clear_donor: PgtIndicationOut['clear_donor']) =>
      classify(
        analysis(
          [
            embryo({
              call: 'uninformative',
              roi_not_covered: true,
              qc_verdict: { status: 'warning', sides, findings: [] },
            }),
          ],
          { inheritance_model: 'XLR', clear_donor },
        ),
      ).get('E1')?.noCallReason;
    expect(unread([], 'egg')).toBe(
      'No haplotype of this embryo was read, at the ROI or elsewhere (missing data), so no call can be made.',
    );
    // Another embryo has a side to read at the ROI, and only a stated egg donor leaves a son none.
    for (const told of [unread(['paternal'], 'egg'), unread([], null)]) {
      expect(told).toMatch(/^This embryo's haplotype does not cover the ROI on the parental side the call needs/);
    }
  });

  it("says a son's call rests on what the indication states of his egg donor, and of no other embryo", () => {
    const verdict = (sides: ('paternal' | 'maternal')[]) => ({ status: 'warning' as const, sides, findings: [] });
    const embryos = [
      embryo({ sample: 'SON', sex: 'male', qc_verdict: verdict([]) }),
      embryo({ sample: 'DAUGHTER', call: 'carrier', qc_verdict: verdict(['paternal']) }),
      embryo({ sample: 'UNREAD', sex: 'male', call: 'uninformative', roi_not_covered: true, qc_verdict: verdict([]) }),
    ];
    const resting = (clear_donor: PgtIndicationOut['clear_donor']) =>
      [...classify(analysis(embryos, { inheritance_model: 'XLR', clear_donor })).values()]
        .filter(({ restsOnDonor }) => restsOnDonor)
        .map(({ sampleId }) => sampleId);
    expect(resting('egg')).toEqual(['SON']);
    expect(resting('sperm')).toEqual([]);
    expect(resting(null)).toEqual([]);
  });

  it('says when the calls do not read what the indication states of a donor', () => {
    expect(donorNotReadNote('egg', { clear_donor: null })).toBe(
      '“Egg donor: not a carrier” is not read: the embryos have a mother recorded, whose own statuses count.',
    );
    expect(donorNotReadNote('sperm', { clear_donor: null })).toMatch(/^“Sperm donor: unaffected” .* a father recorded/);
    expect(donorNotReadNote('sperm', { clear_donor: 'sperm' })).toBeNull();
    expect(donorNotReadNote(null, { clear_donor: null })).toBeNull();
  });

  describe('where the pedigree leaves open which parent a dominant disease came from', () => {
    type Member = PgtIndicationOut['members'][number];
    const member = (sample: string, stated: Partial<Member>): Member => ({
      sample, person_id: sample, role: 'relative', parent_side: null, parents: [], open_sides: [], parents_related: null,
      sex: 'female', affected: false, clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: null, ...stated,
    });
    const reason = (
      indication: Partial<PgtIndicationOut>,
      side: 'paternal' | 'maternal',
      sex: PgtEmbryoOut['sex'] = 'female',
    ) =>
      classify(analysis([embryo({ call: 'uninformative', undecided_sides: [side], sex })], indication)).get('E1')
        ?.noCallReason;
    const affected = { affected: true, clinical_status: 'affected' };
    const unresolved = { disease_haplotype_resolved: false, disease_haplotypes: [] };
    const father = member('FATHER', { parent_side: 'paternal', sex: 'male' });
    const mother = member('MOTHER', { parent_side: 'maternal' });
    const half = member('HALF', { ...affected, open_sides: ['paternal'] });
    // Neither says anything of the disease.
    const others = [member('CHILD', affected), member('SISTER', { open_sides: ['paternal'] })];

    it('names the affected members whose other parent may be of that line, and what would tell', () => {
      expect(reason({ ...unresolved, members: [father, mother, half, ...others] }, 'paternal')).toBe(
        "The pedigree does not rule out that HALF may have the disease from the embryos' father or from that parent's family: the disease haplotype cannot be told, so no call can be made. Record the missing parent (where it is the embryos' father, import the phased genotypes again), or, if so, that the embryos' father is not a carrier.",
      );
      const carrier = member('AUNT', { open_sides: ['maternal'], carrier_status: 'carrier', carrier_type: 'obligate' });
      const other = member('KID', { ...affected, open_sides: ['maternal'] });
      // Of an affected mother it cannot be recorded that she is not a carrier.
      expect(reason({ ...unresolved, members: [father, { ...mother, ...affected }, carrier, other] }, 'maternal')).toBe(
        "The pedigree does not rule out that AUNT and KID may have the disease from the embryos' mother or from that parent's family: the disease haplotype cannot be told, so no call can be made. Record the missing parent (where it is the embryos' mother, import the phased genotypes again).",
      );
    });

    it("asks for the status of the embryos' one recorded parent", () => {
      expect(reason({ ...unresolved, members: [mother, half, ...others] }, 'paternal')).toBe(
        "The embryos have no father recorded, and HALF may have the disease from that parent or from that parent's family: the disease haplotype cannot be told, so no call can be made. Record that the embryos' mother is affected or an obligate carrier, if so.",
      );
    });

    it("says the embryos' parents are related, and whose status would bring the calls back", () => {
      const related = [{ ...father, ...affected }, mother].map((parent) => ({ ...parent, parents_related: 'any' as const }));
      const haplotype = { origin: 'paternal' as const, homolog: '0', kind: 'dominant' as const, read_from: [] };
      for (const inheritance_model of ['AD', 'XLD'] as const) {
        expect(reason({ inheritance_model, disease_haplotypes: [haplotype], members: related }, 'maternal')).toBe(
          "The pedigree relates the embryos' parents, so the mother may have the father's disease haplotype too, and CoGA calls no embryo without a haplotype known to carry the disease. Record that the mother is not a carrier, if so.",
        );
      }
      // Of a parent recorded as a carrier it cannot be recorded that he is not.
      const carrier = [{ ...father, carrier_status: 'carrier' as const, parents_related: 'any' as const }, mother];
      expect(reason({ inheritance_model: 'AD', disease_haplotypes: [{ ...haplotype, origin: 'maternal' }], members: carrier }, 'paternal')).toMatch(
        /without a haplotype known to carry the disease\.$/,
      );
      // X-linked recessive: the father's status brings the daughters' calls back.
      const x = { inheritance_model: 'XLR' as const, disease_haplotypes: [{ origin: 'maternal' as const, homolog: '1', kind: 'x-linked' as const, read_from: [] }] };
      const unrecorded = [father, mother].map((parent) => ({ ...parent, parents_related: 'any' as const }));
      expect(reason({ ...x, members: unrecorded }, 'paternal')).toBe(
        "The pedigree relates the embryos' parents, and the recorded statuses do not say whether the father is affected: he may have the mother's disease haplotype, so no call can be made. Record his status.",
      );
      expect(reason({ ...x, members: unrecorded }, 'paternal', 'unknown')).toMatch(/so no call can be made for a female embryo\. Record his status\.$/);
      const onAutosomes = [father, mother].map((parent) => ({ ...parent, parents_related: 'autosomes' as const }));
      expect(reason({ ...x, members: onAutosomes }, 'paternal')).toMatch(/^The recorded statuses do not say whether/);
    });
  });

  it('names the affected relatives whose sex an X-linked recessive disorder needs', () => {
    const child = {
      sample: 'CHILD', person_id: 'CHILD', role: 'sibling', parent_side: null, parents: [], open_sides: [], parents_related: null,
      sex: 'unknown', affected: true,
      clinical_status: 'affected', carrier_status: null, carrier_type: null, carrier_test: null, risk_state: null,
    };
    const reason = (inheritance_model: 'AR' | 'XLR', sex: string) =>
      classify(
        analysis([embryo({ call: 'uninformative' })], {
          disease_haplotype_resolved: false,
          disease_haplotypes: [],
          inheritance_model,
          members: [{ ...child, sex }],
        }),
      ).get('E1')?.noCallReason;
    expect(reason('XLR', 'unknown')).toMatch(/^The sex of an affected member is not recorded \(CHILD\)\./);
    for (const told of [reason('AR', 'unknown'), reason('XLR', 'male')]) {
      expect(told).toMatch(/^No disease haplotype could be resolved at the ROI/);
    }
  });

  it("gives every embryo the indication's withheld disease haplotype, with the reason to give", () => {
    const gated = {
      sample: 'INDEX',
      qc: QC_OFF_BLOCK,
      mixed_homologs: [],
      markers_off_block: ['paternal' as const],
      sides_without_markers: [],
    };
    const withheld = (gated_members: PgtIndicationOut['gated_members']) =>
      analysis([embryo({ call: 'uninformative' }), embryo({ sample: 'E2', call: 'uninformative' })], {
        disease_haplotype_resolved: false,
        disease_haplotypes: [],
        gated_members,
      });
    const served = withheld([gated]);
    const out = classify(served);
    const reason = diseaseHaplotypeWithheldWarning(served, served.indications[0]);
    expect(reason).toBe(
      "No disease haplotype is resolved at the ROI, so no embryo is called: INDEX's markers near the ROI disagree with its haplotype block on the father's side (100% of 55 markers off the block; above 10%). " +
        'The calls rest on the haplotype blocks of INDEX, which may name the wrong homolog at the ROI. Read their phased markers at the ROI.',
    );
    expect([...out.values()].map((embryo) => [embryo.uninformative, embryo.diseaseHaplotypeWithheld])).toEqual([
      [true, reason],
      [true, reason],
    ]);
    // Each member and each gate it fails, named in turn.
    const both = withheld([gated, { ...gated, sample: 'SIBLING', mixed_homologs: ['paternal' as const] }]);
    expect(diseaseHaplotypeWithheldWarning(both, both.indications[0])).toContain(
      "INDEX's markers near the ROI disagree with its haplotype block on the father's side (100% of 55 markers off the block; above 10%); " +
        "SIBLING's markers at the ROI mix both of the father's homologs (",
    );
    const unmarked = withheld([{ ...gated, markers_off_block: [], sides_without_markers: ['paternal'] }]);
    expect(diseaseHaplotypeWithheldWarning(unmarked, unmarked.indications[0])).toContain(
      "so no embryo is called: INDEX has no marker on the father's side at the ROI or its flanks. The calls rest on the haplotype blocks of INDEX",
    );
    const none = withheld([]);
    expect(diseaseHaplotypeWithheldWarning(none, none.indications[0])).toBeNull();
  });

  describe('a relative who is not used for the disease haplotype', () => {
    const unused = { sample: 'AUNT', side: 'maternal' as const };
    const few = { ...unused, reason: 'too_few_markers' as const, flank: 'left' as const, markers: 3, discordance: null };
    const off = { ...unused, reason: 'markers_off_block' as const, flank: 'right' as const, markers: 40, discordance: 0.45 };
    const served = (over: Partial<PgtIndicationOut>) => {
      const out = analysis([embryo({ call: 'uninformative', undecided_sides: ['maternal'] })], over);
      return { out, indication: out.indications[0] };
    };
    const unresolved = { disease_haplotype_resolved: false, disease_haplotypes: [] };

    it.each([
      [few, "AUNT has 3 markers on the mother's side left of the ROI for the haplotype it has there (fewer than 6; markers past a change of its block are not counted)"],
      [
        off,
        "AUNT's markers right of the ROI disagree with its haplotype block on the mother's side (45% of 40 markers off the block; above 10%)",
      ],
      [
        { ...unused, reason: 'block_changes' as const, flank: null, markers: null, discordance: null },
        "AUNT's haplotype block on the mother's side changes in the ROI or within 250 kb of it, which may be a switch in the phase of the one known parent",
      ],
    ])('is named with the reason ($reason) where no disease haplotype is resolved without it', (relative, finding) => {
      const { out, indication } = served({ ...unresolved, unused_relatives: [relative] });
      expect(diseaseHaplotypeWithheldWarning(out, indication)).toBe(
        `No disease haplotype is resolved at the ROI, so no embryo is called: ${finding}. The calls rest on the haplotype blocks of AUNT, which may name the wrong homolog at the ROI. Read their phased markers at the ROI.`,
      );
      expect(unusedRelativesNote(out, indication)).toBeNull();
    });

    it('is noted where the others resolve one without it, with the call it might have told', () => {
      const { out, indication } = served({ inheritance_model: 'XLR', unused_relatives: [few, off] });
      const note =
        "Haplotype block not used for the disease haplotype: AUNT. AUNT has 3 markers on the mother's side left of the ROI for the haplotype it has there (fewer than 6; markers past a change of its block are not counted); " +
        "AUNT's markers right of the ROI disagree with its haplotype block on the mother's side (45% of 40 markers off the block; above 10%). " +
        'The block may name the wrong homolog at the ROI, so the calls rest on the blocks of the other members alone.';
      expect(unusedRelativesNote(out, indication)).toBe(note);
      expect(diseaseHaplotypeWithheldWarning(out, indication)).toBeNull();
      expect(noCallReason(indication.embryos[0], indication, out)).toMatch(/ Haplotype block not used for the disease haplotype: AUNT\. /);
      // An embryo whose own haplotype is missing there is not called for that.
      const uncovered = { ...indication.embryos[0], roi_not_covered: true };
      expect(noCallReason(uncovered, indication, out)).not.toContain('AUNT');
    });
  });

  it('reads every embryo as uninformative for outdated blocks, with the reason to give', () => {
    const out = classify(
      analysis(
        [embryo({ call: 'uninformative' }), embryo({ sample: 'E2', call: 'uninformative' })],
        {},
        { inputs: { haplotype_sources: [], blocks_outdated: true } },
      ),
    );
    expect([...out.values()].map((call) => [call.sampleId, call.uninformative, call.noCallReason])).toEqual([
      ['E1', true, BLOCKS_OUTDATED_WARNING],
      ['E2', true, BLOCKS_OUTDATED_WARNING],
    ]);
    expect(BLOCKS_OUTDATED_WARNING).toBe(
      "The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.",
    );
    // Current blocks: no such reason.
    expect(classify(analysis([embryo({ call: 'carrier' })])).get('E1')?.noCallReason).toBeNull();
  });

  it('gives no badge to an embryo the analysis did not call', () => {
    // No ROI, or no haplotypes read: the backend calls no embryo there, and the page shows none.
    expect(classify(analysis([embryo({ call: null })])).size).toBe(0);
  });

  it("reads each embryo's phasing-QC verdict as served, and why a QC was not counted", () => {
    const warning: PgtEmbryoQcVerdictOut = {
      status: 'warning',
      sides: ['paternal'],
      findings: [{ measure: 'paternal_markers', value: 3, threshold: 6, flank: 'left' }],
    };
    const out = classify(
      analysis([embryo({ sample: 'E_LOW', call: 'affected_or_at_risk', qc_verdict: warning })], {
        markers_truncated: true,
      }),
    );
    // The call itself is as served: the verdict sits beside it.
    expect(out.get('E_LOW')).toMatchObject({
      state: 'affected_or_at_risk',
      qcVerdict: warning,
      qcNotCountedReason: 'the ROI and its flanks hold more sites than the marker review reads',
    });
  });
});

// No embryo is called at an indication without a region of interest and a model the haplotypes
// trace; none is assumed (backend/app/services/pgt_analysis.py).
describe('indicationNotCalledReason', () => {
  const indication = pgtIndication([]);

  it('names what the indication lacks for its embryos to be called', () => {
    expect(indicationNotCalledReason(indication)).toBeNull();
    expect(indicationNotCalledReason({ ...indication, region_of_interest: null })).toBe('no region of interest');
    expect(indicationNotCalledReason({ ...indication, inheritance_model: null })).toBe('no inheritance model');
    expect(indicationNotCalledReason({ ...indication, inheritance_model: 'mitochondrial' })).toBe(
      'an inheritance model the haplotypes do not trace (mitochondrial)',
    );
  });
});

// Which indications an embryo's calls read together are of (backend/app/services/pgt_analysis.py
// makes the combined call, the worst winning).
describe('combinedCallBasis', () => {
  const indications = [
    { position: 1, label: 'GENE1' },
    { position: 2, label: 'GENE2' },
  ];

  it('names the indications whose call it is, by label', () => {
    expect(combinedCallBasis({ call: 'affected_or_at_risk', indications: [2] }, indications)).toBe('GENE2');
    expect(combinedCallBasis({ call: 'carrier', indications: [1, 2] }, indications)).toBe('GENE1, GENE2');
    expect(combinedCallBasis({ call: 'uninformative', indications: [1] }, indications)).toBe('GENE1');
  });

  it('says of an unaffected embryo that it is unaffected at every indication', () => {
    expect(combinedCallBasis({ call: 'unaffected_non_carrier', indications: [1, 2] }, indications)).toBe('2 of 2');
    expect(combinedCallBasis({ call: 'unaffected_non_carrier', indications: [1] }, indications.slice(0, 1))).toBe(
      '1 of 1',
    );
  });
});

// The phasing QC at the ROI against its thresholds (backend/app/services/pgt_embryo_qc.py): a
// warning beside the call, never a change to it (the owner's decision of 2026-10-20).
describe('the phasing-QC warning', () => {
  const verdict = (overrides: Partial<PgtEmbryoQcVerdictOut>): PgtEmbryoQcVerdictOut => ({
    status: 'warning',
    sides: ['paternal'],
    findings: [],
    ...overrides,
  });

  it('names each measure that does not meet its threshold, with its value and the threshold', () => {
    expect(describeQcFinding({ measure: 'informative_sites', value: 6, threshold: 50, flank: null })).toBe(
      '6 informative sites (fewer than 50)',
    );
    expect(describeQcFinding({ measure: 'informative_sites', value: 1, threshold: 50, flank: null })).toBe(
      '1 informative site (fewer than 50)',
    );
    expect(describeQcFinding({ measure: 'mendel_rate', value: 1 / 6, threshold: 0.02, flank: null })).toBe(
      'Mendelian error rate 16.7% (above 2%)',
    );
    // A parent's markers are counted on each flank of the ROI, and the finding says which.
    expect(describeQcFinding({ measure: 'paternal_markers', value: 3, threshold: 6, flank: 'left' })).toBe(
      "3 markers on the father's side left of the ROI (fewer than 6)",
    );
    expect(describeQcFinding({ measure: 'maternal_markers', value: 1, threshold: 6, flank: 'right' })).toBe(
      "1 marker on the mother's side right of the ROI (fewer than 6)",
    );
  });

  it('never shows a rate just above the maximum as the maximum itself', () => {
    // 2 errors in 99 sites is 2.02%: read to one decimal it would say "2.0% (above 2%)".
    expect(describeQcFinding({ measure: 'mendel_rate', value: 2 / 99, threshold: 0.02, flank: null })).toBe(
      'Mendelian error rate 2.02% (above 2%)',
    );
    expect(describeQcFinding({ measure: 'mendel_rate', value: 0.020004, threshold: 0.02, flank: null })).toBe(
      'Mendelian error rate 2.0004% (above 2%)',
    );
    expect(formatQcRate(0.0125)).toBe('1.25%');
  });

  it('says which parents’ markers were checked', () => {
    expect(describeQcSides(['paternal'])).toBe("markers checked on the father's side");
    expect(describeQcSides(['maternal'])).toBe("markers checked on the mother's side");
    expect(describeQcSides(['paternal', 'maternal'])).toBe("markers checked on both parents' sides");
    expect(describeQcSides([])).toBe("markers not checked: the call reads neither parent's side");
  });

  it('warns beside the call when the QC does not meet its thresholds, and says the call stands', () => {
    expect(
      qcVerdictWarning({
        qcVerdict: verdict({
          findings: [
            { measure: 'informative_sites', value: 6, threshold: 50, flank: null },
            { measure: 'paternal_markers', value: 3, threshold: 6, flank: 'right' },
          ],
        }),
        qcNotCountedReason: qcNotCountedReason(false),
        uninformative: false,
      }),
    ).toBe(
      "The phasing QC at the ROI does not meet its thresholds: 6 informative sites (fewer than 50); 3 markers on the father's side right of the ROI (fewer than 6). " +
        'The call stands: review the ROI markers before relying on it.',
    );
  });

  it('does not say a call stands for an uninformative embryo', () => {
    const findings = [{ measure: 'informative_sites' as const, value: 6, threshold: 50, flank: null }];
    const uncalled = { qcVerdict: verdict({ findings }), qcNotCountedReason: qcNotCountedReason(false), uninformative: true };
    expect(qcVerdictWarning(uncalled)).toBe(
      'The phasing QC at the ROI does not meet its thresholds: 6 informative sites (fewer than 50). Review the ROI markers.',
    );
  });

  it('says no call is made when the QC was not counted, which is no pass', () => {
    expect(qcNotCountedWarning(qcNotCountedReason(false))).toBe(
      'The phasing QC at the ROI was not counted (the embryo is not recorded as a child of the couple), so nothing ' +
        'checks a call there and none is made. Review the ROI markers.',
    );
  });

  it('says nothing for a QC that meets its thresholds, or without a verdict', () => {
    for (const qcVerdict of [verdict({ status: 'pass' }), null]) {
      expect(qcVerdictWarning({ qcVerdict, qcNotCountedReason: qcNotCountedReason(false), uninformative: false })).toBeNull();
    }
  });
});

describe('the embryo call wording', () => {
  it('names each call as the badge does', () => {
    expect(segregationStateLabel('affected_or_at_risk')).toBe('Affected / at risk');
    expect(segregationStateLabel('carrier')).toBe('Carrier');
    expect(segregationStateLabel('unaffected_non_carrier')).toBe('Unaffected');
    expect(segregationStateLabel('uninformative')).toBe('Uninformative');
  });

  it('gives both calls when the call depends on an unrecorded sex', () => {
    expect(sexUnknownWarning({ ifMale: 'affected_or_at_risk', ifFemale: 'carrier' })).toBe(
      "This embryo's sex is not recorded, and the call depends on it: affected / at risk if male, carrier if female. Record the sex and import the phased genotypes again to know which applies.",
    );
  });
});

describe('markers mixing both homologs of a parent', () => {
  const qc = {
    informative_sites: 200,
    mendel_errors: 0,
    mendel_rate: 0,
    paternal_markers: 120,
    maternal_markers: 80,
    paternal_markers_left: 60,
    paternal_markers_right: 60,
    maternal_markers_left: 40,
    maternal_markers_right: 40,
    paternal_discordance: 0.01,
    maternal_discordance: 0.475,
    paternal_block_markers: 0,
    maternal_block_markers: 0,
    paternal_block_discordance: 0,
    maternal_block_discordance: 0,
  };

  it('reads the mixed sides with their discordance and the threshold the analysis states', () => {
    const out = classify(
      analysis([embryo({ sample: 'E_TRI', call: 'uninformative', qc, mixed_homologs: ['maternal'] })]),
    );
    const tri = out.get('E_TRI')!;
    expect(tri.uninformative).toBe(true);
    expect(tri.mixedHomologs).toEqual([{ side: 'maternal', discordance: 0.475, markers: 80 }]);
    expect(tri.maxMarkerDiscordance).toBe(0.1);
    expect(classify(analysis([embryo({ sample: 'E1' })])).get('E1')!.mixedHomologs).toEqual([]);
    // Without the embryo's QC it measures nothing it was not given.
    const unmeasured = classify(
      analysis([embryo({ sample: 'E_TRI', call: 'uninformative', mixed_homologs: ['paternal'] })]),
    ).get('E_TRI')!;
    expect(unmeasured.mixedHomologs).toEqual([{ side: 'paternal', discordance: null, markers: null }]);
  });

  it('says whose homologs mix without a measure it was not given', () => {
    expect(mixedHomologsWarning([{ side: 'paternal', discordance: null, markers: null }], 0.1)).toBe(
      "This embryo's markers at the ROI mix both of the father's homologs: it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. Read its copy-number and APCAD tracks.",
    );
    expect(mixedHomologsWarning([], null)).toMatch(/^This embryo's markers at the ROI mix both of a parent's homologs: it may carry both/);
  });

  it('says whose homologs mix, how far, and what to read instead', () => {
    expect(mixedHomologsWarning([{ side: 'maternal', discordance: 0.475, markers: 80 }], 0.1)).toBe(
      "This embryo's markers at the ROI mix both of the mother's homologs (47.5% of 80 markers off one homolog, or two either side of one crossover; above 10%): it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. Read its copy-number and APCAD tracks.",
    );
    expect(
      mixedHomologsWarning(
        [
          { side: 'paternal', discordance: 0.2, markers: 30 },
          { side: 'maternal', discordance: null, markers: null },
        ],
        null,
      ),
    ).toBe(
      "This embryo's markers at the ROI mix both of the father's and the mother's homologs (the father's 20% of 30 markers off one homolog, or two either side of one crossover): it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. Read its copy-number and APCAD tracks.",
    );
  });

  it('reads the sides whose markers near the ROI are off the block, with their own measure', () => {
    const offBlock = { ...qc, maternal_discordance: 0.02, maternal_block_markers: 88, maternal_block_discordance: 0.955 };
    const off = classify(
      analysis([embryo({ sample: 'E_OFF', call: 'uninformative', qc: offBlock, markers_off_block: ['maternal'] })]),
    ).get('E_OFF')!;
    expect(off.uninformative).toBe(true);
    expect(off.mixedHomologs).toEqual([]);
    expect(off.markersOffBlock).toEqual([{ side: 'maternal', discordance: 0.955, markers: 88 }]);
    expect(qcGateWarnings(off)).toEqual([
      "This embryo's markers near the ROI disagree with its haplotype block on the mother's side (95.5% of 88 markers off the block; above 10%): the block may name the wrong homolog at the ROI, so no call is made. Read its phased markers at the ROI.",
    ]);
  });

  it('says whose sides are off the block, and gives every gate that holds an embryo', () => {
    expect(
      markersOffBlockWarning(
        [
          { side: 'paternal', discordance: 0.25, markers: 40 },
          { side: 'maternal', discordance: null, markers: null },
        ],
        null,
      ),
    ).toBe(
      "This embryo's markers near the ROI disagree with its haplotype block on the father's and the mother's sides (the father's 25% of 40 markers off the block): the block may name the wrong homolog at the ROI, so no call is made. Read its phased markers at the ROI.",
    );
    const both = {
      mixedHomologs: [{ side: 'maternal' as const, discordance: 0.475, markers: 80 }],
      markersOffBlock: [{ side: 'maternal' as const, discordance: 0.955, markers: 88 }],
      sidesWithoutMarkers: ['paternal' as const],
      maxMarkerDiscordance: 0.1,
    };
    expect(qcGateWarnings(both)).toEqual([
      mixedHomologsWarning(both.mixedHomologs, 0.1),
      markersOffBlockWarning(both.markersOffBlock, 0.1),
      noMarkersWarning(['paternal']),
    ]);
    expect(
      qcGateWarnings({ mixedHomologs: [], markersOffBlock: [], sidesWithoutMarkers: [], maxMarkerDiscordance: 0.1 }),
    ).toEqual([]);
  });

  it('reads the sides without a single marker, and says what to check', () => {
    const none = classify(
      analysis([embryo({ sample: 'E_NONE', call: 'uninformative', qc, sides_without_markers: ['maternal'] })]),
    ).get('E_NONE')!;
    expect(none.sidesWithoutMarkers).toEqual(['maternal']);
    expect(qcGateWarnings(none)).toEqual([
      "This embryo has no marker on the mother's side at the ROI or its flanks: nothing there bears out its haplotype block, so no call is made. Check that the phased genotypes hold this embryo and its parents at the ROI.",
    ]);
    expect(noMarkersWarning(['paternal', 'maternal'])).toMatch(
      /^This embryo has no marker on the father's or the mother's side at the ROI or its flanks: /,
    );
  });
});
