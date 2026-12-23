import { useMemo } from 'react';
import type { ApiFamilyIndication, ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import type { PgtIndicationOut } from '../../lib/apiSchema.generated';
import { indicationNames, type InheritanceModel } from '../../lib/familyIndication';
import {
  ANALYSIS_FAILED_WARNING,
  ANALYSIS_LOADING_WARNING,
  readingOf,
  unreadIndication,
  type TrackIndication,
} from '../../lib/haplotypeIndicationRisk';
import { usePgtAnalysis, type PgtFamily } from '../../lib/usePgtAnalysis';
import type { ViewerRoi } from './ViewerTrackBlock';
import { formatRoiCoordinates, roiOnAssembly } from './viewerShared';

/**
 * One of the family's indications as the genome overview and the chromosome view show it: its
 * region of interest on the assembly shown (shaded on every track, and a place to jump to), and
 * the risk the haplotype tracks show there (`TrackIndication`).
 */
export interface ViewerIndication extends TrackIndication {
  region: ApiFamilyRegionOfInterest | null;
}

const NO_INDICATIONS: readonly ApiFamilyIndication[] = [];

/** Whether the analysis read this indication as the family's record has it: at its place, at the
 * same region of interest and under the same model. */
const isOf = (
  { position, region_of_interest: region, inheritance_model: model }: PgtIndicationOut,
  indication: ApiFamilyIndication,
): boolean =>
  position === indication.position &&
  model === indication.inheritance_model &&
  region?.chrom === indication.roi?.chr &&
  region?.start === indication.roi?.start &&
  region?.end === indication.roi?.end;

/**
 * The family's indications, in order, each with what the PGT analysis read at it. The analysis is asked
 * for where a haplotype track can show it: the view draws one, and an indication has a region on the
 * assembly shown. While it loads, after it failed, and for an indication it answers for otherwise than
 * the record has it, the tracks show no risk state, and say why.
 */
export const useViewerIndications = (
  family: PgtFamily | undefined,
  assemblyId: string | undefined,
  hasHaplotypeTracks: boolean,
): ViewerIndication[] => {
  const indications = family?.indications ?? NO_INDICATIONS;
  const { analysis, isError } = usePgtAnalysis(
    family,
    hasHaplotypeTracks && indications.some((indication) => roiOnAssembly(indication.roi, assemblyId)),
  );
  return useMemo(
    () =>
      indications.map((indication) => {
        const read = analysis?.indications.find((at) => isOf(at, indication));
        return {
          position: indication.position,
          label: indication.label,
          inheritanceModel: indication.inheritance_model,
          region: roiOnAssembly(indication.roi, assemblyId),
          reading:
            analysis && read
              ? readingOf(analysis, read)
              : unreadIndication(analysis || isError ? ANALYSIS_FAILED_WARNING : ANALYSIS_LOADING_WARNING),
        };
      }),
    [analysis, assemblyId, indications, isError],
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
export const legendInheritanceModels = (indications: readonly ViewerIndication[]): (InheritanceModel | null)[] =>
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
