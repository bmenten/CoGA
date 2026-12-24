/**
 * The embryo calls at each indication's region of interest (ROI), and each embryo's calls read
 * together, as the family page shows them.
 *
 * The backend makes them (backend/app/services/pgt_embryo_calls.py and pgt_analysis.py, served
 * by GET /families/{id}/pgt-analysis), and a sign-out of the family freezes the same calls into
 * its signed record: one implementation, from the stored haplotype blocks. At each indication an
 * embryo reads affected/at-risk, carrier, unaffected, or uninformative, with the caveats a
 * clinician must see:
 *
 *   - recombinationNearRoi: a haplotype block boundary (crossover) falls inside or very close
 *     to the ROI, so the embryo's haplotype changes across the locus and the call is uncertain;
 *   - uninformative, noCallReason: no call can be made — either the analysis could not resolve
 *     the disease haplotype at the ROI (no informative markers / greyed lineage) or, for a
 *     recessive disorder, both parents' ones, or the embryo's own haplotype does not cover the ROI
 *     on the parental side the call needs (missing data is never read as "does not carry the risk
 *     haplotype"), or the blocks are outdated;
 *   - oneSide: a recessive disorder whose haplotype is told on one parent's side alone, an embryo that stays
 *     uninformative: whether it is not affected, or a carrier or affected (`pgtRelativeReadings.ts`);
 *   - sexDependent: X-linked recessive, the embryo's sex is not recorded and its call would
 *     differ between a son and a daughter, so the call assumes neither sex;
 *   - restsOnDonor: X-linked recessive, a son whose egg donor the indication states not to be a
 *     carrier: no haplotype at the ROI is read for him (`DONOR_SON_WARNING`);
 *   - phaseCorrectionsNearRoi: a parent's phase switch the blocks undid lies inside or close
 *     to the ROI. The swap leaves which embryos share a haplotype unchanged, but where the
 *     parent's phase switched is known only to within the children's switches, so the call
 *     across the locus is less certain, and an embryo's own crossover there may be hidden;
 *   - qcVerdict: the embryo's phasing QC at the ROI checked against the thresholds
 *     (backend/app/services/pgt_embryo_qc.py). A QC that does not meet them is a warning beside the
 *     call: the call stands and the analyst decides. Without a counted QC no call is made;
 *   - mixedHomologs: the embryo's markers at the ROI mix both homologs of a parent the call
 *     reads, as where it carries both (a trisomy), which its blocks cannot show: it is not
 *     called (uninformative);
 *   - markersOffBlock: the embryo's markers near the ROI name another homolog of a parent the
 *     call reads than its block there, which may then be read wrong: it is not called either;
 *   - sidesWithoutMarkers: the embryo has no marker at all on a side the call reads, so nothing
 *     bears out its block there: it is not called either. These three are the QC measures that
 *     change a call (`qcGateWarnings`);
 *   - diseaseHaplotypeWithheld: a member the disease haplotype is read from, or whose X shows that the
 *     mother's other one, or the father's, is clear, fails one of them, on a side it is read on (under a dominant model
 *     each side the member shows a homolog on): none is resolved, and no embryo is called at that
 *     indication. So it is where a child of the couple or another relative is not used, since its markers do
 *     not bear out its block or, with one known parent, it changes near the ROI (`unused_relatives`,
 *     backend/app/services/pgt_relative_markers.py), and the other members do not tell the haplotype
 *     (`diseaseHaplotypeWithheldWarning`). Where they do, the calls rest on them alone (`unusedRelativesNote`).
 *
 * This is DERIVED FROM THE ANALYSIS — it is not entered by an analyst or user.
 */
import type {
  PgtAnalysisOut,
  PgtCombinedCallOut,
  PgtEmbryoOut,
  PgtEmbryoQcFindingOut,
  PgtEmbryoQcVerdictOut,
  PgtIndicationOut,
  PgtMemberOut,
  PgtUnusedRelativeOut,
} from './apiSchema.generated';
import { normalizeSex } from './haplotypeBlocks';
import type { HaplotypePhaseCorrection } from './haplotypePhaseCorrections';
import { CLEAR_DONOR_LABELS, tracedByHaplotypes, type ClearDonor } from './familyIndication';
import { isAffectedMember } from './familyMembers';
import { joinWithAnd } from './format';
import { dominantRemedy, recessiveRemedies } from './pgtRelativeReadings';
import {
  affectedOfSex,
  byPerson,
  dominantInformative,
  hasTheDisease,
  isRecordedClear,
  isRelativeOfUnknownSex,
} from './recordedStatuses';

type PgtParentSide = 'paternal' | 'maternal';

/** A member's state at an indication's region of interest: an embryo's call, or what the analysis reads
 * of a parent or another relative there. */
export type HaplotypeRiskState = NonNullable<PgtEmbryoOut['call']>;

export interface EmbryoClassification {
  sampleId: string;
  /** affected_or_at_risk | carrier | unaffected_non_carrier | uninformative */
  state: HaplotypeRiskState;
  /** A crossover falls inside/near the ROI — the call across the locus is uncertain. */
  recombinationNearRoi: boolean;
  /** No call can be made at the ROI. */
  uninformative: boolean;
  /** Why the haplotype blocks read at the ROI give no call, whatever the embryo's QC there
   * (`noCallReason`); null where they give one. */
  noCallReason: string | null;
  /** X-linked recessive with the sex not recorded: the call a son and a daughter would each get,
   * when they differ. The state is then Affected / at risk, or uninformative. */
  sexDependent: { ifMale: HaplotypeRiskState; ifFemale: HaplotypeRiskState } | null;
  /** Recessive, the disease haplotype told on one parent's side alone: what that side tells of the embryo,
   * which is not called (`ONE_SIDE_LABELS`). */
  oneSide: PgtEmbryoOut['one_side'] | null;
  /** The call rests on the statement of the embryo's egg donor and its recorded sex alone. */
  restsOnDonor: boolean;
  /** The parents' phase corrections inside or close to the ROI (see the module comment). */
  phaseCorrectionsNearRoi: HaplotypePhaseCorrection[];
  /** The phasing QC at the ROI against the thresholds; null when the backend gave none. */
  qcVerdict: PgtEmbryoQcVerdictOut | null;
  /** Why no QC was counted at the ROI, for a verdict of `not_counted`. */
  qcNotCountedReason: string;
  /** The parental sides whose markers at the ROI mix both of that parent's homologs: the
   * embryo may carry both (a trisomy), which its blocks cannot show, so it is not called. */
  mixedHomologs: SideDiscordance[];
  /** The parental sides whose markers near the ROI name another homolog than the embryo's
   * block there: the block may be read wrong at the ROI, so it is not called. */
  markersOffBlock: SideDiscordance[];
  /** The parental sides the call reads without a single marker at the ROI or its flanks: nothing
   * bears out the embryo's block there, so it is not called. */
  sidesWithoutMarkers: PgtParentSide[];
  /** The discordance above which a side's markers are read as mixing both homologs, or as off
   * the embryo's block. */
  maxMarkerDiscordance: number | null;
  /** Why the indication resolved no disease haplotype though one could be read: the markers of a member it
   * rests on do not bear out its block at the ROI (`diseaseHaplotypeWithheldWarning`); null otherwise. */
  diseaseHaplotypeWithheld: string | null;
}

/** A parental side a QC gate names, with the share of its markers off and how many it read. */
export interface SideDiscordance {
  side: PgtParentSide;
  discordance: number | null;
  markers: number | null;
}

/**
 * The sides a QC gate names for an embryo, or for a member the disease haplotype is read from,
 * each with its measure from that sample's QC: `mixed_homologs`, the share of the side's markers
 * off one homolog (or two either side of one crossover); `markers_off_block`, the share of its
 * markers near the ROI off its block.
 */
export const gatedSides = (
  sample: Pick<PgtEmbryoOut, 'mixed_homologs' | 'markers_off_block' | 'qc'>,
  gate: 'mixed_homologs' | 'markers_off_block',
): SideDiscordance[] =>
  sample[gate].map((side) => {
    const { qc } = sample;
    if (!qc) return { side, discordance: null, markers: null };
    const paternal = side === 'paternal';
    return gate === 'mixed_homologs'
      ? {
          side,
          discordance: paternal ? qc.paternal_discordance : qc.maternal_discordance,
          markers: paternal ? qc.paternal_markers : qc.maternal_markers,
        }
      : {
          side,
          discordance: paternal ? qc.paternal_block_discordance : qc.maternal_block_discordance,
          markers: paternal ? qc.paternal_block_markers : qc.maternal_block_markers,
        };
  });

const parent = (side: PgtParentSide): string => (side === 'paternal' ? "the father's" : "the mother's");

/** Why the embryos are uninformative while their haplotype blocks are outdated, in
 * the words the family page and the signed record share. */
export const BLOCKS_OUTDATED_WARNING =
  "The haplotype blocks were built for another pedigree or other sexes than the family's, so no embryo is called from them: import the phased genotypes again.";

/** Beside calls made while a relative of unknown degree is not read yet on the family's haplotype blocks
 * (`ServedPgtAnalysisOut.relatives_unread`), and why the tracks show none then. A save of an indication
 * has the relatives read again. */
export const RELATIVES_UNREAD_WARNING =
  'The family or its haplotypes changed, and a relative of unknown degree is not read again yet: the calls may still change. If this note stays, save an indication again.';

/**
 * Why the haplotype blocks read at the ROI give an uninformative embryo no call, whatever its QC
 * there, in the words the family page and the signed record share; null where they give one and
 * the QC or an unrecorded sex is in the way. Where the disease haplotype is withheld for a
 * member's markers, that is the reason to give (`diseaseHaplotypeWithheldWarning`), not this one. Where a
 * relative is not used, it is named too: it might have told the side left undecided.
 */
export const noCallReason = (
  embryo: Pick<PgtEmbryoOut, 'call' | 'sex' | 'roi_not_covered' | 'undecided_sides' | 'qc_verdict'>,
  indication: Pick<
    PgtIndicationOut,
    | 'disease_haplotype_resolved'
    | 'disease_haplotypes'
    | 'inheritance_model'
    | 'clear_donor'
    | 'members'
    | 'unused_relatives'
    | 'contradictions'
  >,
  analysis: Pick<PgtAnalysisOut, 'inputs' | 'rules'>,
): string | null => {
  if (embryo.call !== 'uninformative') return null;
  if (analysis.inputs.blocks_outdated) return BLOCKS_OUTDATED_WARNING;
  if (embryo.roi_not_covered) {
    if (readsNoSide(embryo, indication)) {
      return 'No haplotype of this embryo was read, at the ROI or elsewhere (missing data), so no call can be made.';
    }
    return "This embryo's haplotype does not cover the ROI on the parental side the call needs (missing data), so no call can be made.";
  }
  const members = byPerson(indication.members);
  if (!indication.disease_haplotype_resolved) {
    const unknownSex = members.filter((member) => isAffectedMember(member) && isRelativeOfUnknownSex(member));
    if (unknownSex.length && indication.inheritance_model === 'XLR') {
      return `The sex of an affected member is not recorded (${unknownSex.map(({ sample }) => sample).join(', ')}). An affected son and an affected daughter tell different things of an X-linked disease haplotype, so no call can be made. Record the sex and import the phased genotypes again.`;
    }
    const unseen = embryo.undecided_sides.map((side) => unseenHomologReason(side, members)).join(' ');
    if (unseen) return unseen;
    const model = indication.inheritance_model;
    const remedy = model === 'AR' ? recessiveRemedies(indication) : model === 'AD' ? dominantRemedy(indication) : '';
    return `No disease haplotype could be resolved at the ROI: the recorded statuses and the haplotypes read there do not single one out, so no call can be made. ${remedy}`.trimEnd();
  }
  const reasons = embryo.undecided_sides.map((side) => undecidedSideReason(side, embryo, { ...indication, members }));
  return [...reasons, reasons.length && unusedRelativesNote(analysis, indication)].filter(Boolean).join(' ') || null;
};

/** Why a dominant disorder has no disease haplotype where the members who carry it may have it from the
 * embryos' parent on this side, on a haplotype not seen in one of them, and what would tell. */
const unseenHomologReason = (side: PgtParentSide, members: PgtMemberOut[]): string => {
  const [open, other] = side === 'paternal' ? ['father', 'mother'] : ['mother', 'father'];
  const names = joinWithAnd(
    dominantInformative(members).filter((member) => member.open_sides.includes(side)).map(({ sample }) => sample),
  );
  const parents = members.filter((member) => member.parent_side === side);
  if (!parents.length) {
    return `The embryos have no ${open} recorded, and ${names} may have the disease from that parent or from that parent's family: the disease haplotype cannot be told, so no call can be made. Record that the embryos' ${other} is affected or an obligate carrier, if so.`;
  }
  const orClear = parents.some(hasTheDisease) ? '' : `, or, if so, that the embryos' ${open} is not a carrier`;
  return `The pedigree does not rule out that ${names} may have the disease from the embryos' ${open} or from that parent's family: the disease haplotype cannot be told, so no call can be made. Record the missing parent (where it is the embryos' ${open}, import the phased genotypes again)${orClear}.`;
};

/** What tells whether an affected daughter of one of the embryos' parents has an X of the other one, on
 * `side`: who her own parent there is, where the record names none, or her haplotypes, where it names the
 * embryos' own. Empty without such a daughter. */
const daughterRemedies = (side: PgtParentSide, members: PgtMemberOut[]): string => {
  const sides = new Map(members.map(({ sample, parent_side }) => [sample, parent_side]));
  const daughters = affectedOfSex(members, 'female').filter(
    ({ parents }) => parents.length > 0 && parents.every((parent) => sides.get(parent)),
  );
  const isTheirs = ({ parents }: PgtMemberOut) => parents.some((parent) => sides.get(parent) === side);
  const names = (some: PgtMemberOut[]) => joinWithAnd(some.map(({ sample }) => sample));
  const open = names(daughters.filter((daughter) => !isTheirs(daughter)));
  const theirs = names(daughters.filter(isTheirs));
  const other = side === 'paternal' ? 'father of' : 'mother of';
  return [
    open && ` Record the ${other} ${open}, if this is another ${side === 'paternal' ? 'man' : 'woman'}.`,
    theirs && ` Import the phased genotypes of ${theirs}, if the file lacks them.`,
  ]
    .filter(Boolean)
    .join('');
};

/** Why no embryo is called clear on a side the recorded statuses leave undecided
 * (`PgtEmbryoOut.undecided_sides`). */
const undecidedSideReason = (
  side: PgtParentSide,
  { sex }: Pick<PgtEmbryoOut, 'sex'>,
  {
    disease_haplotypes: diseaseHaplotypes,
    inheritance_model: inheritanceModel,
    clear_donor: clearDonor,
    contradictions,
    members,
  }: Pick<PgtIndicationOut, 'disease_haplotypes' | 'inheritance_model' | 'clear_donor' | 'contradictions' | 'members'>,
): string => {
  if (inheritanceModel === 'AD' || inheritanceModel === 'XLD') {
    const [open, other] = side === 'paternal' ? ['father', 'mother'] : ['mother', 'father'];
    const recorded = members.some((member) => member.parent_side === side && hasTheDisease(member));
    const remedy = recorded ? '' : ` Record that the ${open} is not a carrier, if so.`;
    return `The pedigree relates the embryos' parents, so the ${open} may have the ${other}'s disease haplotype too, and CoGA calls no embryo without a haplotype known to carry the disease.${remedy}`;
  }
  if (diseaseHaplotypes.some(({ kind }) => kind.startsWith('recessive-'))) {
    const other = side === 'paternal' ? 'maternal' : 'paternal';
    return `A disease haplotype was resolved at the ROI on ${parent(other)} side only, and a recessive call needs both parents', so no call can be made. ${recessiveRemedies({ disease_haplotypes: diseaseHaplotypes, contradictions, members })}`;
  }
  const parents = members.filter((member) => member.parent_side === side);
  if (diseaseHaplotypes.some(({ origin }) => origin === side)) {
    return parents.some(isAffectedMember)
      ? "This embryo has the mother's other haplotype at the ROI, and she is recorded as affected: it may carry the disease too, or she may be a carrier with symptoms, so no call can be made. What may settle it: that a relative with this haplotype is not a carrier."
      : "This embryo has the mother's other haplotype at the ROI. It may carry the disease too, as an affected female or a carrier may have the disease on either of her X's, so no call can be made. What may settle it, where it is missing: the phased genotypes of each affected relative, the sex of each carrier, both parents of each affected female or carrier and their statuses, that the mother is unaffected or not a carrier, or that a relative with this haplotype is not a carrier.";
  }
  // Only a daughter needs the father's X: of an embryo whose sex is not recorded, that call is held open.
  const noCall =
    side === 'paternal' && normalizeSex(sex) === 'unknown'
      ? 'so no call can be made for a female embryo.'
      : 'so no call can be made.';
  // The one X of a father recorded as affected or as a carrier; an affected mother may be a carrier of
  // one of hers, with symptoms.
  const fatherHasIt = members.some((member) => member.parent_side === 'paternal' && hasTheDisease(member));
  if (side === 'paternal' && fatherHasIt) {
    return `A father recorded for the embryos is affected or a carrier, and his X could not be told at the ROI from the haplotypes read there, ${noCall}`;
  }
  // Without an affected male the affected females tell the disease haplotypes, on both sides.
  const femalesTell = !affectedOfSex(members, 'male').length;
  // The donor stated to be without the disease stands for the parent the embryos have none recorded of.
  const donorIsClear = !parents.length && clearDonor === (side === 'paternal' ? 'sperm' : 'egg');
  if (!donorIsClear && !isRecordedClear(members, side)) {
    if (!parents.length) {
      if (side === 'paternal') {
        const orStated = femalesTell ? '.' : ', or state on the indication that the sperm donor is unaffected.';
        return `The embryos have no father recorded, and an affected member or a carrier may be him or have his X, ${noCall} Record him${orStated}`;
      }
      return `The embryos have no mother recorded, and nothing rules out that she carries the disease, ${noCall} Record her, or state on the indication that the egg donor is not a carrier.${femalesTell && !fatherHasIt ? daughterRemedies(side, members) : ''}`;
    }
    if (side === 'paternal' && members.some((member) => member.parents_related === 'any')) {
      return `The pedigree relates the embryos' parents, and the recorded statuses do not say whether the father is affected: he may have the mother's disease haplotype, ${noCall} Record his status.`;
    }
    return side === 'paternal'
      ? `The recorded statuses do not say whether the embryos' father is affected, and an affected member or a carrier may have his X, ${noCall} Record his status.${femalesTell ? daughterRemedies(side, members) : ''}`
      : `No disease haplotype could be resolved at the ROI on the mother's side, and the recorded statuses do not rule out that the mother carries the disease, ${noCall}`;
  }
  if (!femalesTell) {
    return `The affected members' haplotypes at the ROI on ${parent(side)} side do not single out the disease haplotype there, ${noCall}`;
  }
  const [recorded, theirX, orHis] =
    side === 'paternal'
      ? [clearDonor === 'sperm' ? 'sperm donor is stated to be unaffected' : 'father is recorded as without the disease', 'his X', '']
      : [
          clearDonor === 'egg' ? 'egg donor is stated not to be a carrier' : 'mother is recorded as not a carrier',
          'an X of hers',
          ' Record that the father is affected, if so.',
        ];
  return `The embryos' ${recorded}, but the haplotypes at the ROI do not settle whether an affected female has the disease on ${theirX}: an embryo with the same two X's as she has may be affected too, ${noCall}${daughterRemedies(side, members)}${orHis}`;
};

/** Whether an embryo's call reads neither side: an egg donor's son, where the indication states that
 * she is not a carrier, has no X of his father, and hers needs nothing seen. */
const readsNoSide = (
  { qc_verdict: verdict }: Pick<PgtEmbryoOut, 'qc_verdict'>,
  { clear_donor: clearDonor }: Pick<PgtIndicationOut, 'clear_donor'>,
): boolean => clearDonor === 'egg' && verdict?.sides.length === 0;

/** Whether an embryo is called on what its indication states of the egg donor alone. */
export const restsOnDonor = (
  embryo: Pick<PgtEmbryoOut, 'call' | 'qc_verdict'>,
  indication: Pick<PgtIndicationOut, 'clear_donor'>,
): boolean => embryo.call === 'unaffected_non_carrier' && readsNoSide(embryo, indication);

/** The warning beside such a call. */
export const DONOR_SON_WARNING =
  'No haplotype at the ROI is read for this embryo: a son has no X of his father, and the indication states that the egg donor is not a carrier. The call rests on that statement and on his recorded sex.';

/** The note where an indication states the status of a donor its calls do not read: the embryos have
 * a parent recorded on that side. Null where it states none, or the calls read it. */
export const donorNotReadNote = (
  stated: ClearDonor | null | undefined,
  { clear_donor: read }: Pick<PgtIndicationOut, 'clear_donor'>,
): string | null =>
  stated && !read
    ? `“${CLEAR_DONOR_LABELS[stated]}” is not read: the embryos have a ${stated === 'egg' ? 'mother' : 'father'} recorded, whose own statuses count.`
    : null;

/**
 * What an indication lacks for its embryos to be called, in the words the family page and the
 * signed record share ("the indication has …"), or null when it lacks nothing: a region of
 * interest, and an inheritance model the haplotypes trace. No model is assumed (pgt_analysis.py).
 */
export const indicationNotCalledReason = (
  indication: Pick<PgtIndicationOut, 'region_of_interest' | 'inheritance_model'>,
): string | null => {
  if (!indication.region_of_interest) return 'no region of interest';
  if (!indication.inheritance_model) return 'no inheritance model';
  if (!tracedByHaplotypes(indication.inheritance_model)) {
    return `an inheritance model the haplotypes do not trace (${indication.inheritance_model})`;
  }
  return null;
};

/** Why an embryo's phasing QC at the ROI was not counted, in the words the record uses too. */
export const qcNotCountedReason = (markersTruncated: boolean): string =>
  markersTruncated
    ? 'the ROI and its flanks hold more sites than the marker review reads'
    : 'the embryo is not recorded as a child of the couple';

/**
 * Each embryo the analysis called at one of its indications, by sample id. An embryo it did not
 * call there (the indication has no ROI, or no haplotypes were read) has no entry.
 */
export const embryoClassificationsAt = (
  analysis: PgtAnalysisOut,
  indication: PgtIndicationOut,
): Map<string, EmbryoClassification> => {
  const maxMarkerDiscordance = analysis.rules.qc_thresholds.max_marker_discordance;
  const diseaseHaplotypeWithheld = diseaseHaplotypeWithheldWarning(analysis, indication);
  return new Map(
    indication.embryos.flatMap((embryo): [string, EmbryoClassification][] =>
      embryo.call === null
        ? []
        : [
            [
              embryo.sample,
              {
                sampleId: embryo.sample,
                state: embryo.call,
                recombinationNearRoi: embryo.recombinations.length > 0,
                uninformative: embryo.call === 'uninformative' || !indication.disease_haplotype_resolved,
                noCallReason: noCallReason(embryo, indication, analysis),
                sexDependent: embryo.sex_dependent
                  ? { ifMale: embryo.sex_dependent.if_male, ifFemale: embryo.sex_dependent.if_female }
                  : null,
                oneSide: embryo.one_side,
                restsOnDonor: restsOnDonor(embryo, indication),
                phaseCorrectionsNearRoi: indication.phase_corrections,
                qcVerdict: embryo.qc_verdict ?? null,
                qcNotCountedReason: qcNotCountedReason(indication.markers_truncated),
                mixedHomologs: gatedSides(embryo, 'mixed_homologs'),
                markersOffBlock: gatedSides(embryo, 'markers_off_block'),
                sidesWithoutMarkers: embryo.sides_without_markers,
                maxMarkerDiscordance,
                diseaseHaplotypeWithheld,
              },
            ],
          ],
    ),
  );
};

const STATE_LABELS: Record<HaplotypeRiskState, string> = {
  affected_or_at_risk: 'Affected / at risk',
  carrier: 'Carrier',
  unaffected_non_carrier: 'Unaffected',
  uninformative: 'Uninformative',
};

export const segregationStateLabel = (state: HaplotypeRiskState): string => STATE_LABELS[state];

/**
 * Which indications an embryo's combined call is of, as the family page and the signed record
 * name them: those at risk, uninformative or not called, or a carrier, by label ("GENE2"); for
 * unaffected, how many of the indications ("2 of 2"), since it is unaffected at every one.
 */
export const combinedCallBasis = (
  combined: Pick<PgtCombinedCallOut, 'call' | 'indications'>,
  indications: readonly Pick<PgtIndicationOut, 'position' | 'label'>[],
): string =>
  combined.call === 'unaffected_non_carrier'
    ? `${combined.indications.length} of ${indications.length}`
    : indications
        .filter((indication) => combined.indications.includes(indication.position))
        .map((indication) => indication.label)
        .join(', ');

type SexDependentCalls = NonNullable<EmbryoClassification['sexDependent']>;

// --- The phasing QC at the ROI against its thresholds ------------------------------------

/** A threshold rate as a percentage, without trailing zeros: 0.02 → "2%", 0.0125 → "1.25%". */
export const formatQcRate = (rate: number): string => `${Number((rate * 100).toFixed(3))}%`;

/** A rate above its maximum, with the decimals that set it apart: 0.0202 → "2.02%", never "2%". */
const formatRateAbove = (rate: number, maximum: number): string => {
  for (let digits = 1; digits < 4; digits += 1) {
    const shown = Number((rate * 100).toFixed(digits));
    if (shown !== Number((maximum * 100).toFixed(digits))) return `${shown}%`;
  }
  return `${Number((rate * 100).toFixed(4))}%`;
};

const count = (value: number, one: string, many: string): string =>
  `${value.toLocaleString()} ${value === 1 ? one : many}`;

/** Where a parent's markers were counted: " left of the ROI", " right of the ROI", or nothing. */
const flankText = (flank: PgtEmbryoQcFindingOut['flank'] | undefined): string =>
  flank === 'left' ? ' left of the ROI' : flank === 'right' ? ' right of the ROI' : '';

/**
 * One measure that does not meet its threshold: "6 informative sites (fewer than 50)", "3 markers
 * on the father's side left of the ROI (fewer than 6)".
 */
export const describeQcFinding = (finding: PgtEmbryoQcFindingOut): string => {
  switch (finding.measure) {
    case 'informative_sites':
      return `${count(finding.value, 'informative site', 'informative sites')} (fewer than ${finding.threshold.toLocaleString()})`;
    case 'mendel_rate':
      return `Mendelian error rate ${formatRateAbove(finding.value, finding.threshold)} (above ${formatQcRate(finding.threshold)})`;
    case 'paternal_markers':
      return `${count(finding.value, 'marker', 'markers')} on the father's side${flankText(finding.flank)} (fewer than ${finding.threshold.toLocaleString()})`;
    case 'maternal_markers':
      return `${count(finding.value, 'marker', 'markers')} on the mother's side${flankText(finding.flank)} (fewer than ${finding.threshold.toLocaleString()})`;
  }
};

/** The measures that do not meet their thresholds, in the verdict's order. */
export const describeQcFindings = (verdict: Pick<PgtEmbryoQcVerdictOut, 'findings'>): string =>
  verdict.findings.map(describeQcFinding).join('; ');

/** Which parents' markers the verdict checked: the sides the call reads. */
export const describeQcSides = (sides: PgtEmbryoQcVerdictOut['sides']): string => {
  const paternal = sides.includes('paternal');
  const maternal = sides.includes('maternal');
  if (paternal && maternal) return "markers checked on both parents' sides";
  if (paternal) return "markers checked on the father's side";
  if (maternal) return "markers checked on the mother's side";
  return "markers not checked: the call reads neither parent's side";
};

/** The warning on an embryo whose phasing QC at the ROI was not counted, and why: it is not called. */
export const qcNotCountedWarning = (reason: string): string =>
  `The phasing QC at the ROI was not counted (${reason}), so nothing checks a call there and none is ` +
  'made. Review the ROI markers.';

/**
 * The family page's warning beside an embryo's call when its phasing QC at the ROI does not
 * meet its thresholds, or was not counted; null when it meets them. A call the thresholds warn of
 * stands: the warning tells the analyst to check it. An uninformative embryo has none to stand.
 */
export const qcVerdictWarning = ({
  qcVerdict: verdict,
  qcNotCountedReason: notCountedReason,
  uninformative,
}: Pick<EmbryoClassification, 'qcVerdict' | 'qcNotCountedReason' | 'uninformative'>): string | null => {
  if (verdict?.status === 'not_counted') return qcNotCountedWarning(notCountedReason);
  if (verdict?.status !== 'warning' || !verdict.findings.length) return null;
  return (
    `The phasing QC at the ROI does not meet its thresholds: ${describeQcFindings(verdict)}. ` +
    (uninformative ? 'Review the ROI markers.' : 'The call stands: review the ROI markers before relying on it.')
  );
};

/** Whose sides a QC gate names ("the mother's"), and each side's share of its markers off. */
const describeGatedSides = (sides: SideDiscordance[]): { whose: string; measured: string } => {
  const measured = sides
    .filter((entry) => entry.discordance !== null && entry.markers !== null)
    .map(
      (entry) =>
        `${sides.length > 1 ? `${parent(entry.side)} ` : ''}${formatQcRate(entry.discordance!)} of ${count(entry.markers!, 'marker', 'markers')}`,
    )
    .join(', ');
  const whose = sides.length > 1 ? "the father's and the mother's" : sides.length ? parent(sides[0].side) : "a parent's";
  return { whose, measured };
};

const aboveText = (maximum: number | null): string => (maximum !== null ? `; above ${formatQcRate(maximum)}` : '');

/** Whose markers at the ROI mix both of a parent's homologs: "This embryo's markers at the ROI mix
 * both of the mother's homologs (47.5% of 120 markers off one homolog, …; above 10%)". */
const mixedHomologsFinding = (whoseMarkers: string, mixed: SideDiscordance[], maximum: number | null): string => {
  const { whose, measured } = describeGatedSides(mixed);
  const detail = measured ? ` (${measured} off one homolog, or two either side of one crossover${aboveText(maximum)})` : '';
  return `${whoseMarkers} markers at the ROI mix both of ${whose} homologs${detail}`;
};

/** Whose markers near the ROI name another homolog than its block: "This embryo's markers near the
 * ROI disagree with its haplotype block on the mother's side (95.5% of 88 markers off the block; …)". */
const markersOffBlockFinding = (
  whoseMarkers: string,
  off: SideDiscordance[],
  maximum: number | null,
  where = ' near the ROI',
): string => {
  const { whose, measured } = describeGatedSides(off);
  const detail = measured ? ` (${measured} off the block${aboveText(maximum)})` : '';
  return `${whoseMarkers} markers${where} disagree with its haplotype block on ${whose} side${off.length > 1 ? 's' : ''}${detail}`;
};

/** Who has no marker on a side its haplotype block is read on: "This embryo has no marker on the
 * mother's side at the ROI or its flanks". */
const noMarkersFinding = (who: string, sides: PgtParentSide[]): string =>
  `${who} has no marker on ${sides.map(parent).join(' or ')} side at the ROI or its flanks`;

/**
 * Why an embryo whose markers at the ROI mix both homologs of a parent is not called, in the
 * words the family page and the signed record share: "This embryo's markers at the ROI mix both
 * of the mother's homologs (47.5% of 120 markers off one homolog, or two either side of one
 * crossover; above 10%): …". With both parents' sides mixed, each share names its parent.
 */
export const mixedHomologsWarning = (mixed: SideDiscordance[], maximum: number | null): string =>
  `${mixedHomologsFinding("This embryo's", mixed, maximum)}: ` +
  'it may carry both, as in a trisomy of this chromosome, which its haplotype blocks cannot show, so no call is made. ' +
  'Read its copy-number and APCAD tracks.';

/**
 * Why an embryo whose markers near the ROI name another homolog than its block there is not
 * called, in the words the family page and the signed record share: "This embryo's markers near
 * the ROI disagree with its haplotype block on the mother's side (95.5% of 88 markers off the
 * block; above 10%): …". With both parents' sides off, each share names its parent.
 */
export const markersOffBlockWarning = (off: SideDiscordance[], maximum: number | null): string =>
  `${markersOffBlockFinding("This embryo's", off, maximum)}: ` +
  'the block may name the wrong homolog at the ROI, so no call is made. Read its phased markers at the ROI.';

/**
 * Why an embryo without a marker on a side the call reads is not called, in the words the family
 * page and the signed record share: "This embryo has no marker on the mother's side at the ROI or
 * its flanks: …".
 */
export const noMarkersWarning = (sides: PgtParentSide[]): string =>
  `${noMarkersFinding('This embryo', sides)}: ` +
  'nothing there bears out its haplotype block, so no call is made. Check that the phased genotypes hold this embryo and its parents at the ROI.';

/** Why a relative is not used for the disease haplotype: "AUNT has 3 markers on the mother's side left of the
 * ROI for the haplotype it has there (fewer than 6; markers past a change of its block are not counted)", "AUNT's
 * markers left of the ROI disagree with its haplotype block on the mother's side (45% of 40 markers off the block; above 10%)". */
const unusedRelativeFinding = (
  { sample, side, reason, flank, markers, discordance }: PgtUnusedRelativeOut,
  { qc_thresholds: thresholds, recombination_flank: recombinationFlank }: PgtAnalysisOut['rules'],
): string => {
  switch (reason) {
    case 'block_changes':
      return `${sample}'s haplotype block on ${parent(side)} side changes in the ROI or within ${(recombinationFlank / 1000).toLocaleString()} kb of it, which may be a switch in the phase of the one known parent`;
    case 'too_few_markers':
      return `${sample} has ${count(markers ?? 0, 'marker', 'markers')} on ${parent(side)} side${flankText(flank)} for the haplotype it has there (fewer than ${thresholds.min_markers_per_flank.toLocaleString()}; markers past a change of its block are not counted)`;
    case 'markers_off_block':
      return markersOffBlockFinding(
        `${sample}'s`,
        [{ side, discordance: discordance ?? null, markers: markers ?? null }],
        thresholds.max_marker_discordance,
        flankText(flank),
      );
  }
};

const unusedRelativeFindings = ({ rules }: Pick<PgtAnalysisOut, 'rules'>, unused: PgtUnusedRelativeOut[]): string[] =>
  unused.map((relative) => unusedRelativeFinding(relative, rules));

const sampleNames = (samples: { sample: string }[]): string => joinWithAnd([...new Set(samples.map(({ sample }) => sample))]);

/**
 * Why an indication resolved no disease haplotype, in the words the family page, the haplotype
 * tracks and the signed record share, when the markers of a member it rests on (one it is read from, or
 * whose X shows that the mother's other one, or the father's, is clear) do not bear out its block at the ROI
 * on a side it is read on: a child of the couple fails a QC gate (`gated_members`,
 * backend/app/services/pgt_analysis.py), or a child or another relative is not used (`unused_relatives`): "No disease
 * haplotype is resolved at the ROI, so no embryo is called: INDEX's markers near the ROI disagree with its
 * haplotype block on the father's side (…). …". Null when none does, or the others tell one.
 */
export const diseaseHaplotypeWithheldWarning = (analysis: PgtAnalysisOut, indication: PgtIndicationOut): string | null => {
  const { gated_members: gated, unused_relatives: unused } = indication;
  if (indication.disease_haplotype_resolved || !(gated.length || unused.length)) return null;
  const maximum = analysis.rules.qc_thresholds.max_marker_discordance;
  const findings = gated.flatMap((member) => {
    const mixed = gatedSides(member, 'mixed_homologs');
    const off = gatedSides(member, 'markers_off_block');
    const none = member.sides_without_markers;
    return [
      ...(mixed.length ? [mixedHomologsFinding(`${member.sample}'s`, mixed, maximum)] : []),
      ...(off.length ? [markersOffBlockFinding(`${member.sample}'s`, off, maximum)] : []),
      ...(none.length ? [noMarkersFinding(member.sample, none)] : []),
    ];
  });
  return (
    `No disease haplotype is resolved at the ROI, so no embryo is called: ${[...findings, ...unusedRelativeFindings(analysis, unused)].join('; ')}. ` +
    `The calls rest on the haplotype blocks of ${sampleNames([...gated, ...unused])}, ` +
    'which may name the wrong homolog at the ROI. Read their phased markers at the ROI.'
  );
};

/** Which relatives' haplotype blocks the calls do not rest on, and why, where the other members tell the disease
 * haplotype without them; null without one, or where none is resolved (`diseaseHaplotypeWithheldWarning`). What is
 * recorded of such a relative may count still: `describeDiseaseHaplotypes` then names it, without a haplotype. */
export const unusedRelativesNote = (
  analysis: Pick<PgtAnalysisOut, 'rules'>,
  { disease_haplotype_resolved: resolved, unused_relatives: unused }: Pick<PgtIndicationOut, 'disease_haplotype_resolved' | 'unused_relatives'>,
): string | null =>
  resolved && unused.length
    ? `Haplotype block not used for the disease haplotype: ${sampleNames(unused)}. ${unusedRelativeFindings(analysis, unused).join('; ')}. The block may name the wrong homolog at the ROI, so the calls rest on the blocks of the other members alone.`
    : null;

/** The warnings of the QC gates that leave an embryo uncalled at an indication, if any. */
export const qcGateWarnings = (
  embryo: Pick<
    EmbryoClassification,
    'mixedHomologs' | 'markersOffBlock' | 'sidesWithoutMarkers' | 'maxMarkerDiscordance'
  >,
): string[] => [
  ...(embryo.mixedHomologs.length ? [mixedHomologsWarning(embryo.mixedHomologs, embryo.maxMarkerDiscordance)] : []),
  ...(embryo.markersOffBlock.length ? [markersOffBlockWarning(embryo.markersOffBlock, embryo.maxMarkerDiscordance)] : []),
  ...(embryo.sidesWithoutMarkers.length ? [noMarkersWarning(embryo.sidesWithoutMarkers)] : []),
];

/** The family page's warnings for an embryo its phasing QC at the ROI leaves uncalled, as the
 * analysis leaves it (backend/app/services/pgt_analysis.py, `_embryo`): the QC gates' warnings
 * (`qcGateWarnings`), and the QC's own where it was not counted, which no gate can then rule out. */
export const qcHoldWarnings = (
  embryo: Pick<
    EmbryoClassification,
    | 'mixedHomologs'
    | 'markersOffBlock'
    | 'sidesWithoutMarkers'
    | 'maxMarkerDiscordance'
    | 'qcVerdict'
    | 'qcNotCountedReason'
  >,
): string[] => [
  ...qcGateWarnings(embryo),
  ...(embryo.qcVerdict?.status === 'not_counted' ? [qcNotCountedWarning(embryo.qcNotCountedReason)] : []),
];

/** The warning on an embryo whose call depends on its unrecorded sex: both calls. */
export const sexUnknownWarning = ({ ifMale, ifFemale }: SexDependentCalls): string => {
  const call = (state: HaplotypeRiskState): string => segregationStateLabel(state).toLowerCase();
  return (
    `This embryo's sex is not recorded, and the call depends on it: ${call(ifMale)} if male, ` +
    `${call(ifFemale)} if female. Record the sex and import the phased genotypes again to know which applies.`
  );
};
