// A PGT family's embryo results in a signed record (REQ-TRACE-007), worded for the signed view as
// the family page and the haplotype track word them (`pgtRelativeReadings.ts` words the disease
// haplotypes and whom each was read from). At each indication: the disease haplotypes,
// the members they were inferred from and the inheritance model the calls used, the parents' phase
// corrections near the ROI, each embryo's call, the homologs it carries, its phasing QC and verdict
// and why it was not called, and the blocks read; then each embryo's calls read together, and what
// the calls were read from, as `pgt_analysis.py` froze them. `signedReportRecord.ts` reads the
// section.

import type {
  PgtAnalysisOut,
  PgtCombinedCallOut,
  PgtEmbryoOut,
  PgtEmbryoQcOut,
  PgtEmbryoQcVerdictOut,
  PgtIndicationOut,
  PgtInheritedHaplotypeOut,
  PgtMemberOut,
  PgtPipelineReadingOut,
  PgtQcThresholdsOut,
  PgtRegionOfInterestOut,
  PgtRulesOut,
} from '../../lib/apiSchema.generated';
import {
  DONOR_SON_WARNING,
  combinedCallBasis,
  describeQcFindings,
  describeQcSides,
  diseaseHaplotypeWithheldWarning,
  formatQcRate,
  gatedSides,
  noCallReason,
  qcGateWarnings,
  restsOnDonor,
  segregationStateLabel,
  sexUnknownWarning,
} from '../../lib/embryoSegregation';
import { describeCarrierTest } from '../../lib/causalVariants';
import { CLEAR_DONOR_LABELS, type ClearDonor } from '../../lib/familyIndication';
import { formatUtcMinute, joinWithAnd } from '../../lib/format';
import { describePhaseCorrection } from '../../lib/haplotypePhaseCorrections';
import { ONE_SIDE_LABELS, homologLabel, oneSideNote } from '../../lib/pgtRelativeReadings';

/**
 * The PGT pipeline's own reading of the affected parent's haplotypes, for the analyst to hold
 * beside the disease haplotype CoGA found: its sentence, and the sites each haplotype shares with
 * the index's affected and normal ones. No call reads it.
 */
export const describePipelineReading = (reading: PgtPipelineReadingOut): string => {
  const counts = reading.haplotypes
    .map(({ haplotype, affected, normal }) => `${haplotype} ${affected ?? 'n/a'} and ${normal ?? 'n/a'}`)
    .join('; ');
  return [
    `The PGT pipeline read the haplotypes of ${reading.parent ?? 'the affected parent'} itself.`,
    reading.conclusion ? `Its conclusion: “${reading.conclusion}”` : null,
    counts ? `Sites shared with the index’s affected and normal haplotype: ${counts}.` : null,
    'This is a second reading of the same genotypes, not independent proof. The pipeline’s haplotype names are its own: CoGA does not match them to P1, P2, M1 or M2, and no call reads them.',
  ]
    .filter(Boolean)
    .join(' ');
};

/**
 * The warning of the parents' phase corrections near an indication's ROI, as the record froze
 * them, each in the haplotype track's words (`describePhaseCorrection`). Null: none frozen.
 */
export const describeSignedPhaseCorrections = (indication: PgtIndicationOut): string | null =>
  indication.phase_corrections.length
    ? `⚠ ${indication.phase_corrections
        .map(describePhaseCorrection)
        .join(
          ' ',
        )} This is inside or close to the ROI: where the phase switched is known only to within the children’s switches, so each call across the locus is less certain, and an embryo’s own crossover there may not show.`
    : null;

/** The homologs an embryo carries at the ROI, block by block: "P2 and M1 (29,000,000–32,000,000)". */
export const describeInherited = (inherited: PgtInheritedHaplotypeOut[]): string | null => {
  if (!inherited.length) return null;
  const blocks = new Map<string, { start: number; end: number; labels: string[] }>();
  inherited.forEach((homolog) => {
    const key = `${homolog.start}-${homolog.end}`;
    const block = blocks.get(key) ?? { start: homolog.start, end: homolog.end, labels: [] };
    block.labels.push(homologLabel(homolog));
    blocks.set(key, block);
  });
  return Array.from(blocks.values())
    .map((block) => `${joinWithAnd(block.labels)} (${block.start.toLocaleString()}–${block.end.toLocaleString()})`)
    .join('; ');
};

/** Why an embryo's call at an indication is uninformative, both calls where it depends on a sex that
 * is not recorded, and what a call that reads no haplotype rests on (`restsOnDonor`), in the words of
 * the family page's warnings; null for any other call. */
export const describeCallWarning = (
  embryo: PgtEmbryoOut,
  indication: PgtIndicationOut,
  analysis: PgtAnalysisOut,
): string | null => {
  const bySex = embryo.sex_dependent;
  const sexWarning = bySex && sexUnknownWarning({ ifMale: bySex.if_male, ifFemale: bySex.if_female });
  if (restsOnDonor(embryo, indication)) return DONOR_SON_WARNING;
  if (embryo.call !== 'uninformative') return sexWarning;
  const withheld = diseaseHaplotypeWithheldWarning(analysis, indication);
  if (withheld) return withheld;
  const gates = qcGateWarnings({
    mixedHomologs: gatedSides(embryo, 'mixed_homologs'),
    markersOffBlock: gatedSides(embryo, 'markers_off_block'),
    sidesWithoutMarkers: embryo.sides_without_markers,
    maxMarkerDiscordance: analysis.rules.qc_thresholds.max_marker_discordance,
  });
  if (gates.length) return gates.join(' ');
  return [sexWarning, noCallReason(embryo, indication, analysis)].filter(Boolean).join(' ') || null;
};

/** A parent's markers, with those left and right of the ROI. */
const describeSideMarkers = (total: number, left: number, right: number, side: string): string =>
  `${total.toLocaleString()} ${side} (${left.toLocaleString()} left, ${right.toLocaleString()} right of the ROI)`;

/**
 * An embryo's phasing QC at the ROI: "40 informative sites, Mendelian error rate 2.5% (1 of 40);
 * informative markers 22 paternal (10 left, 12 right of the ROI), …; markers off one homolog …;
 * markers near the ROI off the block 0% of 12 paternal, …".
 */
export const describeEmbryoQc = (qc: PgtEmbryoQcOut): string => {
  const sites = qc.informative_sites;
  return `${sites.toLocaleString()} informative site${sites === 1 ? '' : 's'}, Mendelian error rate ${(
    qc.mendel_rate * 100
  ).toFixed(1)}% (${qc.mendel_errors.toLocaleString()} of ${sites.toLocaleString()}); informative markers ${describeSideMarkers(
    qc.paternal_markers,
    qc.paternal_markers_left,
    qc.paternal_markers_right,
    'paternal',
  )}, ${describeSideMarkers(qc.maternal_markers, qc.maternal_markers_left, qc.maternal_markers_right, 'maternal')}; markers off one homolog ${formatQcRate(
    qc.paternal_discordance,
  )} paternal, ${formatQcRate(qc.maternal_discordance)} maternal; markers near the ROI off the block ${formatQcRate(
    qc.paternal_block_discordance,
  )} of ${qc.paternal_block_markers.toLocaleString()} paternal, ${formatQcRate(
    qc.maternal_block_discordance,
  )} of ${qc.maternal_block_markers.toLocaleString()} maternal`;
};

/**
 * The thresholds the record's embryo QC was checked against: "at least 50 informative sites, a
 * Mendelian error rate of at most 2% and at least 6 markers on each flank of the ROI, on each
 * parental side the call reads".
 */
export const describeQcThresholds = (thresholds: PgtQcThresholdsOut): string =>
  joinWithAnd([
    `at least ${thresholds.min_informative_sites.toLocaleString()} informative sites`,
    `a Mendelian error rate of at most ${formatQcRate(thresholds.max_mendel_rate)}`,
    `at least ${thresholds.min_markers_per_flank.toLocaleString()} markers on each flank of the ROI, on each parental side the call reads`,
  ]);

/**
 * The QC measures that decide a call rather than warn beside it, as the record froze them:
 * "An embryo whose markers at the ROI, on a parental side the call reads, were more than 10% off
 * one homolog (or two either side of one crossover), over at least 20 of them, was not called: …
 * Nor was one whose markers within 250 kb of the ROI (with one known parent, at least the nearest 20), on such a
 * side, were more than 10% off its haplotype block there, over at least 20 of them: … Nor was one without a marker at the ROI or
 * its flanks on such a side: … The couple's children the calls rested on were held to the same: … A child or
 * another relative the calls would rest on was not used where …"
 */
export const describeQcGateRules = ({ qc_thresholds: thresholds, recombination_flank: flank }: PgtRulesOut): string => {
  const maximum = formatQcRate(thresholds.max_marker_discordance);
  const markers = thresholds.min_discordance_markers.toLocaleString();
  const near = `${(flank / 1000).toLocaleString()} kb`;
  return (
    `An embryo whose markers at the ROI, on a parental side the call reads, were more than ${maximum} off one homolog (or two either side of one crossover), over at least ${markers} of them, was not called: it may carry both of that parent's homologs, as in a trisomy, which its haplotype blocks cannot show. ` +
    `Nor was one whose markers within ${near} of the ROI (with one known parent, at least the nearest ${markers}), on such a side, were more than ${maximum} off its haplotype block there, over at least ${markers} of them: its block may name the wrong homolog at the ROI. ` +
    "Nor was one without a single marker at the ROI or its flanks on such a side (for a father's one X, which no marker can show, without a single informative site): nothing there bore out its haplotype block. " +
    "The couple's children the calls rested on were held to the same, on each side they were read on for them (under a dominant model, each side where they had a haplotype): where one failed, no disease haplotype was resolved and no embryo was called. " +
    `A child or another relative the calls would rest on was not used where a flank of the ROI had fewer than ${thresholds.min_markers_per_flank.toLocaleString()} markers for the homologs its block named there, where more than ${maximum} of a flank's (those within ${near} of the ROI, or the nearest ${markers}) were off its block, or, with one known parent, where its block changed in the ROI or within ${near} of it: the calls then rested on what the other members told. A child was read by its own markers, another relative against the embryos' parent on its side. A recombination of one that was used, within ${near} of the ROI on the side of the disease haplotype, is named beside what that member has there.`
  );
};

/**
 * An embryo's QC verdict as signed: that its phasing QC at the ROI met the thresholds, did not
 * (each measure, its value and the threshold), or was not counted, so no call was made.
 */
export const describeSignedQcVerdict = (verdict: PgtEmbryoQcVerdictOut): string => {
  if (verdict.status === 'pass') return `The phasing QC at the ROI met its thresholds (${describeQcSides(verdict.sides)}).`;
  if (verdict.status === 'not_counted') return '⚠ Nothing checked a call there, so none was made.';
  const findings = verdict.findings.length ? `: ${describeQcFindings(verdict)}` : '';
  return `⚠ The phasing QC at the ROI did not meet its thresholds (${describeQcSides(verdict.sides)})${findings}.`;
};

/** What the one side told of a recessive disorder told of an embryo, and what that rests on: "Not affected,
 * carrier status unknown. This embryo has the mother's haplotype without the disease, …"; null without such a line. */
export const describeOneSide = ({ one_side: oneSide }: PgtEmbryoOut, indication: PgtIndicationOut): string | null =>
  oneSide ? `${ONE_SIDE_LABELS[oneSide]}. ${oneSideNote(oneSide, indication)}` : null;

/** An embryo's call as signed: its badge's words, or that it was not assessed. */
export const describeEmbryoCall = (embryo: Pick<PgtEmbryoOut, 'call'>): string =>
  embryo.call ? segregationStateLabel(embryo.call) : 'Not assessed';

/**
 * An embryo's calls read together as signed, and whose call it is: "Carrier (GENE2)",
 * "Unaffected (2 of 2)", or that no indication called it.
 */
export const describeCombinedCall = (combined: PgtCombinedCallOut, indications: PgtIndicationOut[]): string =>
  combined.call
    ? `${segregationStateLabel(combined.call)} (${combinedCallBasis(combined, indications)})`
    : 'Not assessed at any indication';

/**
 * The blocks an indication's calls read over its window, and their digest: "1,200 blocks read over
 * the ROI and its flanks, digest 0123456789ab".
 */
export const describeBlocksRead = (indication: PgtIndicationOut): string =>
  `${indication.blocks_read.toLocaleString()} block${indication.blocks_read === 1 ? '' : 's'} read over the ROI and its flanks${
    indication.blocks_digest ? `, digest ${indication.blocks_digest.slice(0, 12)}` : ''
  }`;

/** What every indication's calls were read from: the haplotype files, with whose blocks each holds. */
export const describePgtInputs = (analysis: PgtAnalysisOut): string => {
  const files = new Map<string, string[]>();
  analysis.inputs.haplotype_sources.forEach((source) => {
    const name = `${source.filename}${source.loaded_at ? `, loaded ${formatUtcMinute(source.loaded_at)}` : ''}`;
    files.set(name, [...(files.get(name) ?? []), source.sample]);
  });
  return files.size
    ? `the haplotype blocks of ${Array.from(files.entries())
        .map(([name, samples]) => `${name} (${joinWithAnd(samples)})`)
        .join('; ')}`
    : 'no recorded haplotype file';
};

/** Where an indication's region of interest lies: "7:30,500,000–30,600,000". */
export const describeRoiSpan = (roi: Pick<PgtRegionOfInterestOut, 'chrom' | 'start' | 'end'>): string =>
  `${roi.chrom}:${roi.start.toLocaleString()}–${roi.end.toLocaleString()}`;

/** A member with its statuses for an indication, without what the analysis read of it. */
export type StatedMember = Omit<PgtMemberOut, 'risk_state'>;

// What is not recorded of a parent counts for the calls too, so it is said.
const describeAffectedStatus = (member: StatedMember): string | null => {
  if (member.affected) return 'affected';
  if (!member.parent_side) return null;
  return member.clinical_status === 'unaffected' ? 'unaffected' : 'affected status not recorded';
};

const describeCarrierStatus = (member: StatedMember): string | null => {
  if (member.carrier_status === 'carrier') return `${member.carrier_type ? `${member.carrier_type} ` : ''}carrier`;
  if (member.carrier_status === 'not_carrier') return 'not a carrier';
  return member.parent_side && !member.affected ? 'carrier status not recorded' : null;
};

/** What an indication states of the embryos' donor, as its calls read it. */
export const describeClearDonor = (clearDonor: ClearDonor): string =>
  `${CLEAR_DONOR_LABELS[clearDonor]}, as stated on the indication.`;

/** Whose carrier tests an indication's calls rest on (`pgt_carrier_tests.py`). */
export const describeWhoseTests = (samples: string[]): string =>
  `The calls rest on the carrier test${samples.length === 1 ? '' : 's'} of ${joinWithAnd(samples)}.`;

/** The members' statuses the disease haplotype was inferred from, each with the test a carrier status rests on:
 * "FATHER (the embryos’ father, affected)", "MGF (father, not a carrier, carrier test: causal variant 1, report R-1)". */
export const describePgtMembers = (members: StatedMember[]): string | null =>
  members.length
    ? members
        .map((member) => {
          const status = [
            member.parent_side
              ? `the embryos’ ${member.parent_side === 'paternal' ? 'father' : 'mother'}`
              : member.role,
            describeAffectedStatus(member),
            describeCarrierStatus(member),
            member.carrier_test && `carrier test: ${describeCarrierTest(member.carrier_test)}`,
          ].filter((part): part is string => Boolean(part));
          return `${member.sample}${status.length ? ` (${status.join(', ')})` : ''}`;
        })
        .join(', ')
    : null;
