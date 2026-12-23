/**
 * Each member's call at the region of interest, read against the disease haplotype (`diseaseHaplotype.ts`):
 * the browser's reading of the rules in backend/app/services/pgt_embryo_calls.py, for the haplotype tracks.
 */
import {
  type DiseaseHaplotypeKind,
  type DiseaseHaplotypeModel,
  isDominant,
  normalizeHaplotypeInheritance,
} from './diseaseHaplotype';
import {
  buildSegmentMap,
  coversRegion,
  getHaplotypeLaneSignature,
  type HaplotypeLane,
  type HaplotypeMemberLike,
  type HaplotypeOrigin,
  type HaplotypeRiskRegion,
  type HaplotypeSampleLike,
  type HaplotypeSegmentLike,
  hasLaneOf,
  homologsInRegion,
  isMaleWithOneX,
  normalizeRole,
  normalizeSex,
  segmentOverlapsRegion,
  SIDES,
  signatureKey,
} from './haplotypeBlocks';

export type HaplotypeRiskState = 'affected_or_at_risk' | 'carrier' | 'unaffected_non_carrier' | 'uninformative';


/**
 * Where a track reads the disease haplotype: the indication's region of interest, placed on a
 * chromosome, when the indication has an inheritance model the haplotypes trace. Without either
 * the track reads no risk, as the PGT analysis calls no embryo (pgt_analysis.py): no locus and no
 * model is assumed.
 */
export const riskLocus = (
  region: HaplotypeRiskRegion | null | undefined,
  inheritanceModel: string | null | undefined,
): HaplotypeRiskRegion | null =>
  region?.chr && normalizeHaplotypeInheritance(inheritanceModel) !== 'unknown' ? region : null;

const isEmbryo = (member: HaplotypeMemberLike): boolean => normalizeRole(member.role) === 'embryo';

/** The one X a male member has, as the colouring labels it: his mother's, or, for the father
 * himself, the family's paternal side. */
const maleXOrigin = (member: HaplotypeMemberLike): HaplotypeOrigin =>
  normalizeRole(member.role) === 'father' ? 'paternal' : 'maternal';

export const diseaseHaplotypeKindForLane = (
  model: DiseaseHaplotypeModel,
  member: HaplotypeMemberLike,
  segment: HaplotypeSegmentLike,
  lane: HaplotypeLane,
  chrom?: string | null,
): DiseaseHaplotypeKind | null => {
  const signature = getHaplotypeLaneSignature(member, segment, lane, chrom || segment.chr);
  if (!signature) return null;
  const matched = model.signatures.find(
    (riskSignature) => riskSignature.origin === signature.origin && riskSignature.value === signature.value,
  );
  return matched?.kind || null;
};

export interface HaplotypeRiskAssessment {
  state: HaplotypeRiskState;
  /** The call is uninformative because the member's own haplotype does not cover the ROI on a
   * parental side the call needs (missing data), not because no disease haplotype was resolved. */
  roiNotCovered: boolean;
  /** X-linked recessive, the member's sex not recorded, and the call a son would get differs
   * from a daughter's: both calls. The state then assumes neither sex: Affected / at risk when
   * either call is, otherwise uninformative. */
  sexDependent: { ifMale: HaplotypeRiskState; ifFemale: HaplotypeRiskState } | null;
  /** The call, or one of the two of a member whose sex is not recorded, is uninformative because
   * these sides, where it needs the member clear, are undecided
   * (`DiseaseHaplotypeModel.undecidedSides`). Under a dominant model without a disease haplotype: the
   * sides that keep one from being told. */
  undecidedSides: readonly HaplotypeOrigin[];
}

/** The side a male with one X at the region is read on: his mother's, or none for an embryo whose
 * mother is a donor stated not to be a carrier, on a side that leaves nothing open. Null for a member
 * with two: only a male whose blocks over the region are all one-copy has one, or, where he has none
 * there, whose family's are. */
const readOneXSides = (
  model: DiseaseHaplotypeModel,
  member: HaplotypeMemberLike,
  segmentsBySample: Map<string, HaplotypeSegmentLike[]>,
  region: HaplotypeRiskRegion,
): HaplotypeOrigin[] | null => {
  const atRegion = (segments: HaplotypeSegmentLike[]) =>
    segments.filter((segment) => segmentOverlapsRegion(segment, region));
  const own = atRegion(segmentsBySample.get(member.sample_id) || []);
  const read = own.length ? own : atRegion([...segmentsBySample.values()].flat());
  if (!read.length || !read.every((segment) => isMaleWithOneX(member, segment, region.chr))) return null;
  const origin = maleXOrigin(member);
  const settled = origin === model.clearDonorSide && !model.undecidedSides.includes(origin);
  return isEmbryo(member) && settled ? [] : [origin];
};

/**
 * The member's risk state at the region, and whether an uninformative call is down to the
 * member's own missing data there.
 *
 * A positive call needs the risk haplotype seen anywhere in the region; that stays the
 * conservative direction. A negative call needs more than not finding it. Unaffected, and the
 * clear side of a Carrier call, rest on the member's own haplotype: a homolog of that
 * parental side seen at every position of the region, and no lane of unknown lineage there. No
 * block over the region, a block over only part of it, a grey lane or an unconfirmed homolog is
 * missing data (the member may carry the risk haplotype there), so the call is uninformative.
 * On an undecided side (`undecidedSides`) no homolog is known to be clear, so a call that needs
 * one is uninformative too. The sides a call needs are those a risk haplotype was resolved on and
 * the undecided ones; a male is called on his one X where all his blocks over the region are
 * one-copy (outside the PARs), since a son cannot inherit his father's X. The one X of an egg
 * donor's son, where she is stated not to be a carrier, needs nothing seen: no block names it, and
 * his blocks elsewhere (`has_blocks`) tell that he was read.
 * In a PAR he has both copies and is called like any other member.
 *
 * X-linked recessive with the sex not recorded, the member is called both as a son and as a
 * daughter. Where the two calls differ the call assumes neither: Affected / at risk when either
 * would be (the mother's risk X: affected if male, a carrier if female), otherwise
 * uninformative. Both calls are returned, so the reason can be shown.
 */
export const assessSampleHaplotypeRisk = ({
  model,
  samples,
  member,
  region,
}: {
  model: DiseaseHaplotypeModel;
  samples: HaplotypeSampleLike[];
  member: HaplotypeMemberLike;
  region: HaplotypeRiskRegion;
}): HaplotypeRiskAssessment => {
  const call = (state: HaplotypeRiskState): HaplotypeRiskAssessment => ({
    state,
    roiNotCovered: false,
    sexDependent: null,
    undecidedSides: [],
  });
  const dominant = isDominant(model.mode);
  if (!model.informative || model.mode === 'unknown') {
    return { ...call('uninformative'), undecidedSides: dominant ? model.undecidedSides : [] };
  }
  if (model.mode === 'x_linked_recessive' && normalizeSex(member.sex) === 'unknown') {
    const asSex = (sex: 'male' | 'female') =>
      assessSampleHaplotypeRisk({ model, samples, region, member: { ...member, sex } });
    const ifMale = asSex('male');
    const ifFemale = asSex('female');
    // A daughter is read on the sides a son is and on the father's.
    const { undecidedSides } = ifFemale;
    if (ifMale.state === ifFemale.state) {
      return { ...ifFemale, roiNotCovered: ifMale.roiNotCovered && ifFemale.roiNotCovered };
    }
    const atRisk = ifMale.state === 'affected_or_at_risk' || ifFemale.state === 'affected_or_at_risk';
    return {
      state: atRisk ? 'affected_or_at_risk' : 'uninformative',
      roiNotCovered: false,
      sexDependent: { ifMale: ifMale.state, ifFemale: ifFemale.state },
      undecidedSides,
    };
  }
  const segmentsBySample = buildSegmentMap(samples);
  const homologs = homologsInRegion(member, segmentsBySample, region);
  const carried = new Set(homologs.map(({ signature }) => signatureKey(signature)));
  const oneXSides = readOneXSides(model, member, segmentsBySample, region);
  // The sides the call needs: under a recessive model both; else a male's one X (his mother's,
  // whatever his father has), or the sides with a disease haplotype and the undecided ones. A side
  // with neither (an unaffected father's X under X-linked recessive) is not at risk: the owner's
  // confirmed rule for a fully penetrant X-linked recessive disorder (2026-10-14; TF-09a
  // REQ-PGT-005).
  let sides: readonly HaplotypeOrigin[];
  if (model.mode === 'recessive') sides = SIDES;
  else if (oneXSides) sides = oneXSides;
  else sides = [...model.signatures.map(({ origin }) => origin), ...model.undecidedSides];
  const carriedOn = new Set(
    model.signatures.filter((signature) => carried.has(signatureKey(signature))).map(({ origin }) => origin),
  );
  // A recessive disorder needs a disease haplotype on both sides, an X-linked one in a male on one.
  const bothNeeded =
    model.mode === 'recessive' || (model.mode === 'x_linked_recessive' && normalizeSex(member.sex) !== 'male');
  if (carriedOn.size >= (bothNeeded ? 2 : 1)) return call('affected_or_at_risk');
  if (!sides.length) {
    // The son of an egg donor without the disease: no block names his X.
    const read = samples.some(({ sample, has_blocks }) => sample === member.sample_id && has_blocks);
    return read ? call('unaffected_non_carrier') : { ...call('uninformative'), roiNotCovered: true };
  }
  // Otherwise the member must be seen clear on the sides left.
  const clearSides = sides.filter((side) => !carriedOn.has(side));
  const covered = new Set(
    clearSides.filter((side) =>
      coversRegion(
        homologs.filter(({ signature }) => signature.origin === side),
        region,
      ),
    ),
  );
  // An undecided side is open whatever homolog the member has there; one with a disease haplotype
  // only where the member's is seen to be the other, or in the parent, who has them both. Under a
  // dominant model it leaves every member open, a son with one X too: an affected member may have the
  // disease from that side, and the haplotype read as theirs then be another.
  const resolved = new Set(model.signatures.map(({ origin }) => origin));
  const undecidedSides = model.undecidedSides.filter(
    (side) =>
      dominant ||
      side === member.parent_side ||
      (clearSides.includes(side) && (covered.has(side) || !resolved.has(side))),
  );
  if (undecidedSides.length) return { ...call('uninformative'), undecidedSides };
  if (hasLaneOf('unknown', member, segmentsBySample, region) || clearSides.some((side) => !covered.has(side))) {
    return { ...call('uninformative'), roiNotCovered: true };
  }
  return call(carriedOn.size ? 'carrier' : 'unaffected_non_carrier');
};

export const interpretSampleHaplotypeRisk = (
  args: Parameters<typeof assessSampleHaplotypeRisk>[0],
): HaplotypeRiskState => assessSampleHaplotypeRisk(args).state;
