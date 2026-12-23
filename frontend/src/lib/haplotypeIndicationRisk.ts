import {
  diseaseHaplotypeKindForLane,
  inferDiseaseHaplotypes,
  interpretSampleHaplotypeRisk,
  normalizeHaplotypeChrom,
  riskLocus,
  withClearDonor,
  type ClearDonor,
  type DiseaseHaplotypeKind,
  type DiseaseHaplotypeModel,
  type HaplotypeLane,
  type HaplotypeMemberLike,
  type HaplotypeRiskRegion,
  type HaplotypeRiskState,
  type HaplotypeSampleLike,
  type HaplotypeSegmentLike,
} from './haplotypeRisk';
import type { HaplotypeSample } from './apiSchema.generated';
import { segregationStateLabel } from './embryoSegregation';
import { formatChromosomeLabel } from './chromosomes';

/**
 * One of the family's indications as the haplotype tracks read it: its disorder's region of
 * interest, inheritance model and members' statuses, as the PGT analysis calls its embryos
 * (backend/app/services/pgt_analysis.py).
 */
export interface TrackIndication {
  position: number;
  label: string;
  inheritanceModel: string | null;
  /** The embryos' donor it states to be without its disease. */
  clearDonor: ClearDonor | null;
  /** Its region of interest on the family's assembly. */
  region: HaplotypeRiskRegion | null;
  /** The family's members with their statuses for its disorder (`membersForIndication`), each with
   * the person it is a sample of: the dominant rule needs two people, not two samples. */
  members: (HaplotypeMemberLike & { person_id: string })[];
  /** The embryos its calls leave uncalled for their phasing QC at its ROI (`qcHoldWarnings`),
   * with the family page's warnings, by sample (`useUncalledEmbryos`). */
  uncalled: ReadonlyMap<string, string>;
  /** Why the tracks read no disease haplotype at it: a member it is read from fails a QC gate at
   * its ROI, in the family page's words, or the PGT analysis that says whether one does is not
   * read (`useUncalledEmbryos`); null when neither holds. */
  diseaseHaplotypeWithheld: string | null;
}

/** What a track reads at one indication whose ROI it draws: the disease haplotypes found there
 * and the member's risk state. */
export interface IndicationRisk {
  indication: TrackIndication;
  region: HaplotypeRiskRegion;
  model: DiseaseHaplotypeModel;
  state: HaplotypeRiskState;
  uncalledWarning: string | null;
}

/** A member's place in the pedigree of the embryos, as the haplotype response names it. */
export type HaplotypePlace = Pick<
  HaplotypeSample,
  'parent_side' | 'may_be_father' | 'mothers_family' | 'open_sides' | 'parents_related'
>;

/**
 * The member's risk at each indication whose ROI lies on a chromosome the track draws, each read
 * at its own ROI under its own model, with its own members' statuses. An indication without an
 * ROI, or without a model the haplotypes trace, is read nowhere (`riskLocus`). A member the
 * indication does not list is unknown for it. The samples name the embryos' parents, whose
 * statuses count for the homologs of their side.
 *
 * The state is uninformative where the blocks are outdated or the disease haplotype is withheld (no
 * disease haplotype is resolved from them: the family page calls no embryo there), and where the
 * indication's calls leave the embryo uncalled for its phasing QC at the ROI (`qcHoldWarnings`).
 */
export const readIndicationRisks = ({
  indications,
  chroms,
  samples,
  member,
  blocksOutdated,
}: {
  indications: readonly TrackIndication[];
  /** The chromosomes the track draws. */
  chroms: readonly string[];
  samples: (HaplotypeSampleLike & HaplotypePlace)[];
  /** The track's member: its sample, role and sex. */
  member: HaplotypeMemberLike;
  blocksOutdated: boolean;
}): IndicationRisk[] => {
  const drawn = new Set(chroms.map(normalizeHaplotypeChrom));
  const kinship = new Map<string, HaplotypePlace>(
    samples.map(({ sample, parent_side, may_be_father, mothers_family, open_sides, parents_related }) => [
      sample,
      { parent_side, may_be_father, mothers_family, open_sides, parents_related },
    ]),
  );
  return indications.flatMap((indication) => {
    const region = riskLocus(indication.region, indication.inheritanceModel);
    if (!region || !drawn.has(normalizeHaplotypeChrom(region.chr))) return [];
    const withheld = indication.diseaseHaplotypeWithheld;
    const members = withClearDonor(
      indication.members.map((listed) => ({ ...listed, ...kinship.get(listed.sample_id) })),
      indication.clearDonor,
    );
    const model = inferDiseaseHaplotypes({
      samples: blocksOutdated || withheld !== null ? [] : samples,
      members,
      inheritanceModel: indication.inheritanceModel,
      region,
    });
    const uncalledWarning = withheld ?? indication.uncalled.get(member.sample_id) ?? null;
    const assessed = members.find((listed) => listed.sample_id === member.sample_id) ?? member;
    const state =
      blocksOutdated || uncalledWarning
        ? 'uninformative'
        : interpretSampleHaplotypeRisk({ model, samples, member: assessed, region });
    return [{ indication, region, model, state, uncalledWarning }];
  });
};

/** The disease haplotype a lane carries at an indication whose ROI is on the lane's chromosome:
 * a signature (a parent of origin and a homolog label) means nothing on another chromosome. */
export const indicationRiskKindForLane = (
  risks: readonly IndicationRisk[],
  member: HaplotypeMemberLike,
  segment: HaplotypeSegmentLike,
  lane: HaplotypeLane,
  chrom: string,
): DiseaseHaplotypeKind | null => {
  const at = normalizeHaplotypeChrom(chrom);
  for (const risk of risks) {
    if (normalizeHaplotypeChrom(risk.region.chr) !== at) continue;
    const kind = diseaseHaplotypeKindForLane(risk.model, member, segment, lane, chrom);
    if (kind) return kind;
  }
  return null;
};

// The order the family page reads an embryo's calls together in (pgt_analysis.combined_call).
const WORST_FIRST: readonly HaplotypeRiskState[] = [
  'affected_or_at_risk',
  'uninformative',
  'carrier',
  'unaffected_non_carrier',
];

/** The indications the family page calls no embryo at, and the tracks read nowhere: no ROI on the
 * assembly shown, or no model the haplotypes trace (`riskLocus`). */
const notCalled = (indications: readonly TrackIndication[]): TrackIndication[] =>
  indications.filter((indication) => !riskLocus(indication.region, indication.inheritanceModel));

/** The state the track's border shows: the worst of its indications', as the family page reads an
 * embryo's calls together (backend/app/services/pgt_analysis.py, `combined_call`): an indication it
 * calls no embryo at counts as uninformative beside those read, so the border is never carrier or
 * unaffected where the family page's call is uninformative. Null when it reads none. */
export const worstIndicationState = (
  risks: readonly IndicationRisk[],
  indications: readonly TrackIndication[],
): HaplotypeRiskState | null => {
  if (!risks.length) return null;
  const states = new Set(risks.map((risk) => risk.state));
  if (notCalled(indications).length) states.add('uninformative');
  return WORST_FIRST.find((state) => states.has(state)) ?? null;
};

/** The family page's warnings for the indications whose QC gates leave the member uncalled:
 * the track says them too. */
export const uncalledWarnings = (risks: readonly IndicationRisk[]): string[] =>
  risks.flatMap((risk) => (risk.uncalledWarning ? [risk.uncalledWarning] : []));

/** The risk the track's accessible name gives: each indication's state at its ROI, named, and, as
 * the border reads them (`worstIndicationState`), each indication called nowhere. */
export const describeIndicationRisks = (
  risks: readonly IndicationRisk[],
  indications: readonly TrackIndication[],
): string =>
  risks.length
    ? [
        ...risks.map(
          ({ indication, region, state }) =>
            `risk state at ${indication.label} (${formatChromosomeLabel(String(region.chr))}:` +
            `${region.start.toLocaleString()}–${region.end.toLocaleString()}): ` +
            segregationStateLabel(state).toLowerCase(),
        ),
        ...notCalled(indications).map(
          ({ label }) => `${label}: not called (no region of interest or inheritance model), read as uninformative`,
        ),
      ].join('; ')
    : 'risk state: not assessed';
