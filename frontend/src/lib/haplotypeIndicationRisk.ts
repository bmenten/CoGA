/**
 * The risk the haplotype tracks show at the family's indications: the PGT analysis's answer
 * (`usePgtAnalysis`, backend/app/services/pgt_analysis.py), never a reading of their own. A track marks the
 * lanes of the disease haplotypes the analysis found and shows the member's state there, in the family
 * page's words; what the analysis has not said, or said of other blocks, shows as uninformative with the
 * reason, never as no risk.
 */
import type {
  HaplotypeResponse,
  PgtDiseaseHaplotypeOut,
  PgtIndicationOut,
  ServedPgtAnalysisOut,
} from './apiSchema.generated';
import { formatChromosomeLabel } from './chromosomes';
import {
  RELATIVES_UNREAD_WARNING,
  diseaseHaplotypeWithheldWarning,
  embryoClassificationsAt,
  qcHoldWarnings,
  segregationStateLabel,
  type HaplotypeRiskState,
} from './embryoSegregation';
import { tracedByHaplotypes, type InheritanceModel } from './familyIndication';
import {
  getHaplotypeLaneSignature,
  normalizeHaplotypeChrom,
  type HaplotypeLane,
  type HaplotypeMemberLike,
  type HaplotypeSegmentLike,
} from './haplotypeBlocks';
import type { DiseaseHaplotypeKind } from './haplotypeCanvas';
import { ONE_SIDE_LABELS } from './pgtRelativeReadings';

export const ANALYSIS_LOADING_WARNING =
  'The PGT analysis is being read: no risk state is shown until it is, so that the tracks give no ' +
  'call the family page does not.';
export const ANALYSIS_FAILED_WARNING =
  'The PGT analysis could not be read, so no risk state is shown: the tracks give no call the ' +
  'family page does not. Reload the page.';
/** A homolog bears another label in another import: a disease haplotype found in one marks no lane of
 * the other. */
export const OTHER_BLOCKS_WARNING =
  'The haplotype blocks shown are not those the PGT analysis read: the family or its haplotypes changed in ' +
  'between, so no risk state is shown. Reload the page.';

/** Which haplotype blocks a track draws, as the haplotype response names them (`blocks_version`), and whether
 * the family's pedigree or sexes have changed since they were built. */
export type HaplotypeBlocks = Pick<HaplotypeResponse, 'blocks_version' | 'blocks_outdated'>;

/** A disease haplotype as a track marks it on a lane. */
type MarkedHaplotype = Pick<PgtDiseaseHaplotypeOut, 'origin' | 'homolog' | 'kind'>;

/** What the PGT analysis read at an indication, as the tracks show it. */
export interface IndicationReading {
  diseaseHaplotypes: readonly MarkedHaplotype[];
  /** Each member's state at the indication's region of interest, by sample; an embryo's is its call. */
  states: ReadonlyMap<string, HaplotypeRiskState | null>;
  /** The family page's line of each embryo of whom one parent's side alone tells something, by sample. */
  oneSides: ReadonlyMap<string, string>;
  /** The embryos left uncalled for their phasing QC there, with the family page's warnings, by sample. */
  uncalled: ReadonlyMap<string, string>;
  /** Why no disease haplotype is shown: a member it is read from fails a QC gate there, or a relative is not
   * read yet, in the family page's words, or the analysis is not read; null when none holds. */
  withheld: string | null;
  /** The version of the blocks the analysis read. */
  blocksVersion: string | null;
}

/** The reading of an indication the PGT analysis has not given an answer for, and why. */
export const unreadIndication = (why: string): IndicationReading => ({
  diseaseHaplotypes: [],
  states: new Map(),
  oneSides: new Map(),
  uncalled: new Map(),
  withheld: why,
  blocksVersion: null,
});

/** The reading of one of the analysis's indications. */
export const readingOf = (analysis: ServedPgtAnalysisOut, indication: PgtIndicationOut): IndicationReading => ({
  diseaseHaplotypes: indication.disease_haplotypes,
  states: new Map([
    ...indication.members.map(({ sample, risk_state }) => [sample, risk_state] as const),
    ...indication.embryos.map(({ sample, call }) => [sample, call] as const),
  ]),
  oneSides: new Map(
    indication.embryos.flatMap(({ sample, one_side }) => (one_side ? [[sample, ONE_SIDE_LABELS[one_side]] as const] : [])),
  ),
  uncalled: new Map(
    [...embryoClassificationsAt(analysis, indication)].flatMap(([sample, embryo]) => {
      const warnings = qcHoldWarnings(embryo);
      return warnings.length ? [[sample, warnings.join(' ')] as const] : [];
    }),
  ),
  withheld: analysis.relatives_unread
    ? RELATIVES_UNREAD_WARNING
    : diseaseHaplotypeWithheldWarning(analysis, indication),
  blocksVersion: analysis.blocks_version,
});

/** A region of a chromosome. */
export interface HaplotypeRiskRegion {
  chr: string;
  start: number;
  end: number;
}

/** One of the family's indications as the haplotype tracks show it. */
export interface TrackIndication {
  position: number;
  label: string;
  inheritanceModel: InheritanceModel | null;
  /** Its region of interest on the family's assembly. */
  region: HaplotypeRiskRegion | null;
  reading: IndicationReading;
}

/** What a track shows at one indication whose ROI is on a chromosome it draws: the disease haplotypes
 * there and the member's risk state. */
export interface IndicationRisk {
  indication: TrackIndication;
  region: HaplotypeRiskRegion;
  diseaseHaplotypes: readonly MarkedHaplotype[];
  state: HaplotypeRiskState;
  oneSide: string | null;
  uncalledWarning: string | null;
}

/** Where the PGT analysis reads an indication: at its region of interest, when it has one and a model the
 * haplotypes trace. Null: it calls no embryo there, and the tracks show no risk. */
const riskLocus = ({ region, inheritanceModel }: TrackIndication): HaplotypeRiskRegion | null =>
  tracedByHaplotypes(inheritanceModel) ? region : null;

/**
 * The member's risk at each indication whose ROI lies on a chromosome the track draws. The state is
 * uninformative, and no disease haplotype is marked, while the blocks (`blocks`, of each response the
 * track draws) are not read, where they are outdated or not those the analysis read, and where the
 * analysis gives no disease haplotype (`IndicationReading.withheld`). A member it does not name is
 * uninformative too.
 */
export const readIndicationRisks = ({
  indications,
  chroms,
  sampleId,
  blocks,
}: {
  indications: readonly TrackIndication[];
  /** The chromosomes the track draws. */
  chroms: readonly string[];
  sampleId: string;
  blocks: readonly HaplotypeBlocks[];
}): IndicationRisk[] => {
  const drawn = new Set(chroms.map(normalizeHaplotypeChrom));
  const current = blocks.length > 0 && !blocks.some(({ blocks_outdated }) => blocks_outdated);
  return indications.flatMap((indication) => {
    const region = riskLocus(indication);
    if (!region || !drawn.has(normalizeHaplotypeChrom(region.chr))) return [];
    const { diseaseHaplotypes, states, oneSides, uncalled, withheld: held, blocksVersion } = indication.reading;
    const withheld = held ?? (blocks.every(({ blocks_version }) => blocks_version === blocksVersion) ? null : OTHER_BLOCKS_WARNING);
    const shown = current && withheld === null;
    return [
      {
        indication,
        region,
        diseaseHaplotypes: shown ? diseaseHaplotypes : [],
        state: (shown && states.get(sampleId)) || 'uninformative',
        oneSide: (shown && oneSides.get(sampleId)) || null,
        uncalledWarning: withheld ?? uncalled.get(sampleId) ?? null,
      },
    ];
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
  const signature = getHaplotypeLaneSignature(member, segment, lane, chrom);
  if (!signature) return null;
  return (
    risks
      .filter(({ region }) => normalizeHaplotypeChrom(region.chr) === at)
      .flatMap(({ diseaseHaplotypes }) => diseaseHaplotypes)
      .find(({ origin, homolog }) => origin === signature.origin && homolog === signature.value)?.kind ?? null
  );
};

// The order the family page reads an embryo's calls together in (pgt_analysis.combined_call).
const WORST_FIRST: readonly HaplotypeRiskState[] = [
  'affected_or_at_risk',
  'uninformative',
  'carrier',
  'unaffected_non_carrier',
];

/** The indications the family page calls no embryo at, and the tracks show nowhere: no ROI on the
 * assembly shown, or no model the haplotypes trace (`riskLocus`). */
const notCalled = (indications: readonly TrackIndication[]): TrackIndication[] =>
  indications.filter((indication) => !riskLocus(indication));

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
          ({ indication, region, state, oneSide }) =>
            `risk state at ${indication.label} (${formatChromosomeLabel(region.chr)}:` +
            `${region.start.toLocaleString()}–${region.end.toLocaleString()}): ` +
            segregationStateLabel(state).toLowerCase() +
            (oneSide ? ` (${oneSide})` : ''),
        ),
        ...notCalled(indications).map(
          ({ label }) => `${label}: not called (no region of interest or inheritance model), read as uninformative`,
        ),
      ].join('; ')
    : 'risk state: not assessed';
