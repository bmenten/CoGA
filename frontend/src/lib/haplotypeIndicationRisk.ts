import {
  diseaseHaplotypeKindForLane,
  inferDiseaseHaplotypes,
  interpretSampleHaplotypeRisk,
  normalizeHaplotypeChrom,
  riskLocus,
  type DiseaseHaplotypeKind,
  type DiseaseHaplotypeModel,
  type HaplotypeLane,
  type HaplotypeMemberLike,
  type HaplotypeRiskRegion,
  type HaplotypeRiskState,
  type HaplotypeSampleLike,
  type HaplotypeSegmentLike,
} from './haplotypeRisk';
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
  /** Its region of interest on the family's assembly. */
  region: HaplotypeRiskRegion | null;
  /** The family's members with their statuses for its disorder (`membersForIndication`). */
  members: HaplotypeMemberLike[];
  /** The embryos its calls leave uncalled because their markers at its ROI mix both of a
   * parent's homologs, with the family page's warning, by sample (`useMixedHomologEmbryos`). */
  mixedHomologs: ReadonlyMap<string, string>;
}

/** What a track reads at one indication whose ROI it draws: the disease haplotypes found there
 * and the member's risk state. */
export interface IndicationRisk {
  indication: TrackIndication;
  region: HaplotypeRiskRegion;
  model: DiseaseHaplotypeModel;
  state: HaplotypeRiskState;
  mixedHomologsWarning: string | null;
}

/**
 * The member's risk at each indication whose ROI lies on a chromosome the track draws, each read
 * at its own ROI under its own model, with its own members' statuses. An indication without an
 * ROI, or without a model the haplotypes trace, is read nowhere (`riskLocus`). A member the
 * indication does not list is unknown for it.
 *
 * The state is uninformative where the track has no blocks of the member, where the blocks are
 * outdated (they resolve no disease haplotype: the family page calls no embryo from them), and
 * where the indication's calls leave the embryo uncalled for markers mixing both of a parent's
 * homologs.
 */
export const readIndicationRisks = ({
  indications,
  chroms,
  samples,
  member,
  hasSegments,
  blocksOutdated,
}: {
  indications: readonly TrackIndication[];
  /** The chromosomes the track draws. */
  chroms: readonly string[];
  samples: HaplotypeSampleLike[];
  /** The track's member: its sample, role and sex. */
  member: HaplotypeMemberLike;
  hasSegments: boolean;
  blocksOutdated: boolean;
}): IndicationRisk[] => {
  const drawn = new Set(chroms.map(normalizeHaplotypeChrom));
  return indications.flatMap((indication) => {
    const region = riskLocus(indication.region, indication.inheritanceModel);
    if (!region || !drawn.has(normalizeHaplotypeChrom(region.chr))) return [];
    const model = inferDiseaseHaplotypes({
      samples: blocksOutdated ? [] : samples,
      members: indication.members,
      inheritanceModel: indication.inheritanceModel,
      region,
    });
    const mixedHomologsWarning = indication.mixedHomologs.get(member.sample_id) ?? null;
    const assessed = indication.members.find((listed) => listed.sample_id === member.sample_id) ?? member;
    const state =
      hasSegments && !blocksOutdated && !mixedHomologsWarning
        ? interpretSampleHaplotypeRisk({ model, samples, member: assessed, region })
        : 'uninformative';
    return [{ indication, region, model, state, mixedHomologsWarning }];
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

/** The state the track's border shows: the worst of its indications', as the family page
 * combines an embryo's calls; null when it reads none. */
export const worstIndicationState = (risks: readonly IndicationRisk[]): HaplotypeRiskState | null =>
  WORST_FIRST.find((state) => risks.some((risk) => risk.state === state)) ?? null;

/** The family page's warnings for the indications that leave the member uncalled for markers
 * mixing both of a parent's homologs: the track says them too. */
export const mixedHomologsWarnings = (risks: readonly IndicationRisk[]): string[] =>
  risks.flatMap((risk) => (risk.mixedHomologsWarning ? [risk.mixedHomologsWarning] : []));

/** The risk the track's accessible name gives: each indication's state at its ROI, named. */
export const describeIndicationRisks = (risks: readonly IndicationRisk[]): string =>
  risks.length
    ? risks
        .map(
          ({ indication, region, state }) =>
            `risk state at ${indication.label} (${formatChromosomeLabel(String(region.chr))}:` +
            `${region.start.toLocaleString()}–${region.end.toLocaleString()}): ` +
            segregationStateLabel(state).toLowerCase(),
        )
        .join('; ')
    : 'risk state: not assessed';
