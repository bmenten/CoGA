import { useMemo } from 'react';
import { personOfSamples } from '../../lib/acmg';
import type { ApiFamilyMember, ApiFamilyRecord, ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import { indicationNames, membersForIndication } from '../../lib/familyIndication';
import type { TrackIndication } from '../../lib/haplotypeIndicationRisk';
import { useUncalledEmbryos } from '../../lib/useUncalledEmbryos';
import type { ViewerRoi } from './ViewerTrackBlock';
import { formatRoiCoordinates, roiOnAssembly } from './viewerShared';

/**
 * One of the family's indications as the genome overview and the chromosome view show it: its
 * region of interest on the assembly shown (shaded on every track, and a place to jump to), and
 * what the haplotype tracks read the risk with there (`TrackIndication`).
 */
export interface ViewerIndication extends TrackIndication {
  region: ApiFamilyRegionOfInterest | null;
}

const NO_INDICATIONS: ApiFamilyRecord['indications'] = [];
const NO_MEMBERS: ApiFamilyMember[] = [];
const NO_UNCALLED: ReadonlyMap<string, string> = new Map();

/**
 * The family's indications, in order, each with its members' statuses for its disorder and the
 * person each is a sample of, the embryos its calls leave uncalled for their phasing QC at its
 * ROI, and whether a member its disease haplotype is read from fails one of the QC gates. While the PGT analysis that says so
 * loads, or after it failed, no indication's disease haplotype is read (`useUncalledEmbryos`).
 */
export const useViewerIndications = (
  familyId: string,
  family: Pick<ApiFamilyRecord, 'indications' | 'members' | 'relationships'> | undefined,
  assemblyId: string | undefined,
): ViewerIndication[] => {
  const indications = family?.indications ?? NO_INDICATIONS;
  const members = family?.members ?? NO_MEMBERS;
  const personOf = useMemo(() => personOfSamples(family?.relationships), [family?.relationships]);
  const gates = useUncalledEmbryos(
    familyId,
    indications.some((indication) => roiOnAssembly(indication.roi, assemblyId)) &&
      members.some((member) => String(member.role || '').toLowerCase() === 'embryo'),
  );
  return useMemo(
    () =>
      indications.map((indication) => ({
        position: indication.position,
        label: indication.label,
        inheritanceModel: indication.inheritance_model ?? null,
        clearDonor: indication.clear_donor,
        region: roiOnAssembly(indication.roi, assemblyId),
        members: membersForIndication(members, indication).map((member) => ({
          ...member,
          person_id: personOf[member.sample_id] ?? member.sample_id,
        })),
        uncalled: gates.byIndication.get(indication.position)?.uncalled ?? NO_UNCALLED,
        diseaseHaplotypeWithheld:
          gates.unread ?? gates.byIndication.get(indication.position)?.diseaseHaplotypeWithheld ?? null,
      })),
    [assemblyId, indications, members, personOf, gates],
  );
};

/** How a view names an indication's region of interest: by the indication's label, then as the
 * ROI with its genes and coordinates, each name once (`indicationNames`). */
export const roiTitle = (label: string, region: ApiFamilyRegionOfInterest): string => {
  const names = indicationNames(label, region);
  const roi = ['ROI', names.genes, formatRoiCoordinates(region)].filter(Boolean).join(' ');
  return names.label ? `${names.label} · ${roi}` : roi;
};

/** The indications' regions of interest as a view shades them: each placed on the track by
 * `place` (null where the track does not draw it), and named as `roiTitle` names it. */
export const viewerRois = (
  indications: readonly ViewerIndication[],
  place: (roi: ApiFamilyRegionOfInterest) => { startX: number; endX: number } | null,
): ViewerRoi[] =>
  indications.flatMap(({ label, region }) => {
    const placed = region && place(region);
    return placed ? [{ ...placed, title: roiTitle(label, region) }] : [];
  });

/** The models whose risk colours the haplotype legend explains: those of the indications with a
 * region of interest on the assembly shown. */
export const legendInheritanceModels = (indications: readonly ViewerIndication[]): (string | null)[] =>
  indications.flatMap((indication) => (indication.region ? [indication.inheritanceModel] : []));

/** The window a jump to a region of interest shows: the region with a margin of a tenth of its
 * span on each side, at least 5 kb, within the chromosome when its length is known. */
export const roiViewWindow = (roi: ApiFamilyRegionOfInterest, chromSize?: number): { start: number; end: number } => {
  const span = Math.max(roi.end - roi.start, 1);
  const padding = Math.max(Math.round(span * 0.1), 5_000);
  const start = Math.max(0, roi.start - padding);
  const unclampedEnd = Math.max(roi.end + padding, start + 1);
  const end = chromSize ? Math.min(chromSize, unclampedEnd) : unclampedEnd;
  return { start, end: Math.max(end, start + 1) };
};
