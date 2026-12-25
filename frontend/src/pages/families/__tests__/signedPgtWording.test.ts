import { describe, expect, it } from 'vitest';

import type { PgtAnalysisOut, PgtIndicationOut } from '../../../lib/apiSchema.generated';
import { DONOR_SON_WARNING, diseaseHaplotypeWithheldWarning } from '../../../lib/embryoSegregation';
import { SIGNED_PGT_ANALYSIS, SIGNED_PGT_INDICATION } from '../../../test/signedAnalysisFixture';
import {
  describeBlocksRead,
  describeCombinedCall,
  describeEmbryoCall,
  describeEmbryoQc,
  describeInherited,
  describeQcGateRules,
  describeCallWarning,
  describePgtInputs,
  describePgtMembers,
  describePipelineReading,
  describeQcThresholds,
  describeSignedPhaseCorrections,
  describeSignedQcVerdict,
} from '../signedPgtWording';

// A PGT family's embryo calls at each indication's ROI as the signed view words them
// (pgt_analysis.py): the calls the family page showed, each with what it rests on.
const analysis = SIGNED_PGT_ANALYSIS;
const indication = SIGNED_PGT_INDICATION;

/** The analysis with its one indication changed. */
const withIndication = (changes: Partial<PgtIndicationOut>): [PgtIndicationOut, PgtAnalysisOut] => {
  const changed = { ...indication, ...changes };
  return [changed, { ...analysis, indications: [changed] }];
};

describe('the PGT embryo results as worded', () => {
  it('words the calls as the family page and the haplotype track do', () => {
    const [e1, e2, e3] = indication.embryos;

    expect(describeEmbryoCall(e1)).toBe('Affected / at risk');
    expect(describeEmbryoCall({ ...e1, call: null })).toBe('Not assessed');
    expect(describeInherited(e1.inherited)).toBe('M1 and P2 (29,000,000–32,000,000)');
    expect(describeInherited(e3.inherited)).toBe('M2 and P1 (29,000,000–32,000,000)');
    expect(describeInherited([])).toBeNull();
    expect(describeEmbryoQc(e1.qc!)).toBe(
      '40 informative sites, Mendelian error rate 2.5% (1 of 40); informative markers 22 paternal (10 left, 12 right of the ROI), 18 maternal (8 left, 9 right of the ROI); markers off one homolog 1% paternal, 2% maternal; markers near the ROI off the block 0% of 9 paternal, 0% of 7 maternal',
    );
    expect(describeCallWarning(e1, indication, analysis)).toBeNull();
    expect(describeCallWarning(e2, indication, analysis)).toBe(
      "This embryo's haplotype does not cover the ROI on the parental side the call needs (missing data), so no call can be made.",
    );
    expect(describePgtMembers(indication.members)).toBe(
      'E1 (embryo), E2 (embryo), E3 (embryo), FATHER (the embryos’ father, affected), INDEX (proband, affected), MOTHER (the embryos’ mother, unaffected, not a carrier)',
    );
    // A parent's status counts for the calls where none is recorded too.
    const mother = indication.members.find((member) => member.parent_side === 'maternal')!;
    expect(describePgtMembers([{ ...mother, clinical_status: 'unknown', carrier_status: null }])).toBe(
      'MOTHER (the embryos’ mother, affected status not recorded, carrier status not recorded)',
    );
    expect(describePgtInputs(analysis)).toBe(
      'the haplotype blocks of family.vcf.gz, loaded 2026-10-01 09:00 UTC (E1 and FATHER)',
    );
    expect(describeBlocksRead(indication)).toBe('6 blocks read over the ROI and its flanks, digest abcdef012345');
    expect(describeBlocksRead({ ...indication, blocks_read: 1, blocks_digest: null })).toBe(
      '1 block read over the ROI and its flanks',
    );
  });

  it('words each embryo’s calls read together, and whose call it is', () => {
    const [e1, e2, e3] = analysis.combined;
    expect(describeCombinedCall(e1, analysis.indications)).toBe('Affected / at risk (GENE1)');
    expect(describeCombinedCall(e2, analysis.indications)).toBe('Uninformative (GENE1)');
    expect(describeCombinedCall(e3, analysis.indications)).toBe('Unaffected (1 of 1)');
    expect(describeCombinedCall({ ...e1, call: null, indications: [] }, analysis.indications)).toBe(
      'Not assessed at any indication',
    );
  });

  it('says the embryos were not called from blocks built for another pedigree', () => {
    const [unresolved, withUnresolved] = withIndication({ disease_haplotype_resolved: false, disease_haplotypes: [] });
    const outdated: PgtAnalysisOut = { ...withUnresolved, inputs: { ...analysis.inputs, blocks_outdated: true } };
    const [, e2] = unresolved.embryos;
    expect(describeCallWarning(e2, unresolved, outdated)).toBe(
      "The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.",
    );
  });

  it('words the parents’ phase corrections near the ROI', () => {
    const STANDS =
      'This is inside or close to the ROI: where the phase switched is known only to within the children’s switches, so each call across the locus is less certain, and an embryo’s own crossover there may not show.';
    const READ =
      "Phase corrected: 3 of 3 children switched together on the father's side between 30.40 Mb and 30.45 Mb, a switch in the father's phasing rather than crossovers. The father's two haplotypes are swapped from 30.40 Mb.";
    expect(describeSignedPhaseCorrections(indication)).toBe(`⚠ ${READ} ${STANDS}`);
    // None frozen, no warning.
    expect(describeSignedPhaseCorrections({ ...indication, phase_corrections: [] })).toBeNull();
  });

  it("says an embryo was not called where its markers mixed both of a parent's homologs", () => {
    const [first, ...rest] = indication.embryos;
    const [mixed, withMixed] = withIndication({
      embryos: [
        { ...first, call: 'uninformative', mixed_homologs: ['paternal'], qc: first.qc && { ...first.qc, paternal_discordance: 0.3 } },
        ...rest,
      ],
    });
    const [e1] = mixed.embryos;
    expect(describeCallWarning(e1, mixed, withMixed)).toBe(
      "This embryo's markers at the ROI mix both of the father's homologs (30% of 22 markers off one homolog, or two either side of one crossover; above 10%): it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. Read its copy-number and APCAD tracks.",
    );
    expect(describeQcGateRules(withMixed.rules)).toBe(
      "An embryo whose markers at the ROI, on a parental side the call reads, were more than 10% off one homolog (or two either side of one crossover), over at least 20 of them, was not called: it may carry both of that parent's homologs, as in a trisomy, which its haplotype blocks cannot show. " +
        'Nor was one whose markers within 250 kb of the ROI (with one known parent, at least the nearest 20), on such a side, were more than 10% off its haplotype block there, over at least 20 of them: its block may name the wrong homolog at the ROI. ' +
        "Nor was one without a single marker at the ROI or its flanks on such a side (for a father's one X, which no marker can show, without a single informative site): nothing there bore out its haplotype block. " +
        "The couple's children the calls rested on were held to the same, on each side they were read on for them (under a dominant model, each side where they had a haplotype): where one failed, no disease haplotype was resolved and no embryo was called. " +
        "A child or another relative the calls would rest on was not used where a flank of the ROI had fewer than 6 markers for the homologs its block named there, where more than 10% of a flank's (those within 250 kb of the ROI, or the nearest 20) were off its block, or, with one known parent, where its block changed in the ROI or within 250 kb of it: the calls then rested on what the other members told. A child was read by its own markers, another relative against the embryos' parent on its side. A recombination of one that was used, within 250 kb of the ROI on the side of the disease haplotype, is named beside what that member has there.",
    );
  });

  it('says an embryo was not called where its markers near the ROI were off its block', () => {
    const [first, ...rest] = indication.embryos;
    const [off, withOff] = withIndication({
      embryos: [
        {
          ...first,
          call: 'uninformative',
          markers_off_block: ['maternal'],
          qc: first.qc && { ...first.qc, maternal_block_markers: 88, maternal_block_discordance: 0.955 },
        },
        ...rest,
      ],
    });
    const [e1] = off.embryos;
    expect(describeCallWarning(e1, off, withOff)).toBe(
      "This embryo's markers near the ROI disagree with its haplotype block on the mother's side (95.5% of 88 markers off the block; above 10%): the block may name the wrong homolog at the ROI, so no call is made. Read its phased markers at the ROI.",
    );
  });

  it('says an embryo was not called without a single marker on a side its call reads', () => {
    const [first, ...rest] = indication.embryos;
    const [none, withNone] = withIndication({
      embryos: [{ ...first, call: 'uninformative', sides_without_markers: ['paternal'] }, ...rest],
    });
    expect(describeCallWarning(none.embryos[0], none, withNone)).toBe(
      "This embryo has no marker on the father's side at the ROI or its flanks: nothing there bears out its haplotype block, so no call is made. Check that the phased genotypes hold this embryo and its parents at the ROI.",
    );
  });

  it('says no embryo was called where a member the disease haplotype is read from was off its block', () => {
    const [first] = indication.embryos;
    const gated = {
      sample: 'INDEX',
      qc: { ...first.qc!, paternal_block_markers: 55, paternal_block_discordance: 1 },
      mixed_homologs: [],
      markers_off_block: ['paternal' as const],
      sides_without_markers: [],
    };
    const [withheld, withWithheld] = withIndication({
      disease_haplotype_resolved: false,
      disease_haplotypes: [],
      gated_members: [gated],
      embryos: indication.embryos.map((embryo) => ({ ...embryo, call: 'uninformative' as const })),
    });
    const expected =
      "No disease haplotype is resolved at the ROI, so no embryo is called: INDEX's markers near the ROI disagree with its haplotype block on the father's side (100% of 55 markers off the block; above 10%). " +
      'The calls rest on the haplotype blocks of INDEX, which may name the wrong homolog at the ROI. Read their phased markers at the ROI.';
    expect(diseaseHaplotypeWithheldWarning(withWithheld, withheld)).toBe(expected);
    // Every embryo gives that reason, before any of its own.
    expect(withheld.embryos.map((embryo) => describeCallWarning(embryo, withheld, withWithheld))).toEqual(
      withheld.embryos.map(() => expected),
    );
    expect(diseaseHaplotypeWithheldWarning(analysis, indication)).toBeNull();
  });

  it('says why an embryo is not called: no disease haplotype, or its unrecorded sex', () => {
    const [unresolved, withUnresolved] = withIndication({ disease_haplotype_resolved: false, disease_haplotypes: [] });
    const [, , e3] = unresolved.embryos;
    expect(describeCallWarning({ ...e3, call: 'uninformative' }, unresolved, withUnresolved)).toBe(
      'No disease haplotype could be resolved at the ROI: the recorded statuses and the haplotypes read there do not single one out, so no call can be made.',
    );
    const sexDependent = { ...e3, call: 'uninformative' as const, sex_dependent: { if_male: 'unaffected_non_carrier' as const, if_female: 'carrier' as const } };
    const eitherCall =
      "This embryo's sex is not recorded, and the call depends on it: unaffected if male, carrier if female. Record the sex and import the phased genotypes again to know which applies.";
    expect(describeCallWarning(sexDependent, indication, analysis)).toBe(eitherCall);
    const atRisk = { if_male: 'affected_or_at_risk' as const, if_female: 'carrier' as const };
    expect(describeCallWarning({ ...e3, call: 'affected_or_at_risk', sex_dependent: atRisk }, indication, analysis)).toMatch(
      /affected \/ at risk if male, carrier if female/,
    );
    // A daughter's call held open for a side the statuses leave undecided: the sex alone does not settle it.
    const heldOpen = {
      ...sexDependent,
      sex: null,
      sex_dependent: { if_male: 'unaffected_non_carrier' as const, if_female: 'uninformative' as const },
      undecided_sides: ['paternal' as const],
    };
    const [xLinked, withXLinked] = withIndication({
      inheritance_model: 'XLR',
      disease_haplotypes: [{ origin: 'maternal', homolog: '1', kind: 'x-linked', read_from: [] }],
      members: indication.members.map((member) =>
        member.parent_side === 'paternal' ? { ...member, affected: false, clinical_status: 'unknown' } : member,
      ),
    });
    expect(describeCallWarning(heldOpen, xLinked, withXLinked)).toMatch(
      /^This embryo's sex is not recorded, .*unaffected if male, uninformative if female\. Record the sex .+ to know which applies\. The recorded statuses do not say whether the embryos' father is affected, .+ so no call can be made for a female embryo\. Record his status\./,
    );
    expect(describePgtInputs({ ...analysis, inputs: { ...analysis.inputs, haplotype_sources: [] } })).toBe(
      'no recorded haplotype file',
    );
    expect(describePgtMembers([])).toBeNull();
  });

  it("words the pipeline's own reading, apart from CoGA's homologs", () => {
    const apart =
      'This is a second reading of the same genotypes, not independent proof. The pipeline’s haplotype names are its own: CoGA does not match them to P1, P2, M1 or M2, and no call reads them.';
    expect(describePipelineReading(analysis.pipeline_reading!)).toBe(
      `The PGT pipeline read the haplotypes of FATHER itself. Its conclusion: “FATHER: H1 is normal haplotype and H2 is affected haplotype.” Sites shared with the index’s affected and normal haplotype: H1 0 and 500; H2 400 and 0. ${apart}`,
    );
    expect(
      describePipelineReading({
        parent: null,
        haplotypes: [{ haplotype: 'H1', affected: null, normal: 3 }],
        conclusion: null,
      }),
    ).toBe(
      `The PGT pipeline read the haplotypes of the affected parent itself. Sites shared with the index’s affected and normal haplotype: H1 n/a and 3. ${apart}`,
    );
  });

  it('says a son’s call rests on what the indication states of his egg donor', () => {
    const [stated, withStated] = withIndication({ inheritance_model: 'XLR', clear_donor: 'egg' });
    const son = {
      ...stated.embryos[0],
      sex: 'male',
      call: 'unaffected_non_carrier' as const,
      qc_verdict: { status: 'warning' as const, sides: [], findings: [] },
    };
    expect(describeCallWarning(son, stated, withStated)).toBe(DONOR_SON_WARNING);
    expect(describeCallWarning(son, { ...stated, clear_donor: null }, withStated)).toBeNull();
  });

  // The owner's decision of 2026-10-20: an embryo call whose phasing QC at the ROI does not meet
  // its thresholds carries a warning, and the record freezes the verdict and the thresholds.
  it("words each embryo's QC verdict and the thresholds it was checked against", () => {
    const [e1, e2, e3] = indication.embryos;

    expect(describeQcThresholds(analysis.rules.qc_thresholds)).toBe(
      'at least 50 informative sites, a Mendelian error rate of at most 2% and at least 6 markers on each flank of the ROI, on each parental side the call reads',
    );
    expect(describeSignedQcVerdict(e1.qc_verdict!)).toBe(
      "⚠ The phasing QC at the ROI did not meet its thresholds (markers checked on the father's side): 40 informative sites (fewer than 50); Mendelian error rate 2.5% (above 2%).",
    );
    expect(describeSignedQcVerdict(e2.qc_verdict!)).toBe('⚠ Nothing checked a call there, so none was made.');
    expect(describeSignedQcVerdict(e3.qc_verdict!)).toBe(
      "The phasing QC at the ROI met its thresholds (markers checked on the father's side).",
    );
    // A verdict with a measure on one flank of the ROI.
    expect(
      describeSignedQcVerdict({
        status: 'warning',
        sides: ['paternal', 'maternal'],
        findings: [{ measure: 'maternal_markers', value: 2, threshold: 6, flank: 'left' }],
      }),
    ).toBe(
      "⚠ The phasing QC at the ROI did not meet its thresholds (markers checked on both parents' sides): 2 markers on the mother's side left of the ROI (fewer than 6).",
    );
  });
});
