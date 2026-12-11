import { useMemo } from 'react';
import { resolveApiUrl } from '../../lib/api';
import { apiPath, raw } from '../../lib/apiPath';
import type { ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import { NUCLEAR_CHROMOSOMES, formatChromosomeLabel } from '../../lib/chromosomes';
import { trackFilterPairs, type TrackFilters } from '../../lib/trackQuery';
import { useMeasuredWidth } from '../../lib/useMeasuredWidth';
import { quantiseTrackLimitWidth } from '../../components/visualizations/trackLimitWidth';

/** The chromosome view's list: the nuclear chromosomes and the mitochondrion (MT, named chrM). */
export const CHROMS = [...NUCLEAR_CHROMOSOMES, 'MT'];

/**
 * The genome overview's chromosomes: 1–22, X and Y. The mitochondrion, 16.6 kb of a genome of
 * 3.1 Gb, would be about 0.006 px wide there; it is left out, as on the Circos plot, and the
 * chromosome view's list and the mtDNA page show it (owner decision, 2026-10-28).
 */
export const GENOME_OVERVIEW_CHROMS = NUCLEAR_CHROMOSOMES;

export const DEFAULT_TRACK_WIDTH = 1200;
export const TRACK_WIDTH_PADDING = 32;

/**
 * The track area's ref, the width to draw its tracks at (the measured area less its padding,
 * never under DEFAULT_TRACK_WIDTH, which also stands in until it is measured), and that width
 * in steps of 100 px for the row limits and bin window of the track requests.
 */
export const useTrackWidth = () => {
  const [trackAreaRef, trackAreaWidth] = useMeasuredWidth<HTMLElement>();
  const trackWidth = useMemo(() => {
    if (trackAreaWidth <= 0) return DEFAULT_TRACK_WIDTH;
    return Math.max(Math.round(trackAreaWidth - TRACK_WIDTH_PADDING), DEFAULT_TRACK_WIDTH);
  }, [trackAreaWidth]);
  return [trackAreaRef, trackWidth, quantiseTrackLimitWidth(trackWidth)] as const;
};

/** A window of the same span moved inside [0, chromSize]; the whole chromosome when it is wider. */
export const clampRegionWindow = (start: number, end: number, chromSize: number): { start: number; end: number } => {
  const targetSpan = Math.max(Math.round(end - start), 1);
  if (targetSpan >= chromSize) {
    return { start: 0, end: chromSize };
  }

  let nextStart = Math.round(start);
  let nextEnd = nextStart + targetSpan;

  if (nextStart < 0) {
    nextStart = 0;
    nextEnd = targetSpan;
  }
  if (nextEnd > chromSize) {
    nextEnd = chromSize;
    nextStart = chromSize - targetSpan;
  }

  return { start: nextStart, end: Math.max(nextEnd, nextStart + 1) };
};

/** The family's ROI when it lies on the assembly shown (or names none); null otherwise. */
export const roiOnAssembly = (
  roi: ApiFamilyRegionOfInterest | null | undefined,
  assemblyId: string | undefined,
): ApiFamilyRegionOfInterest | null => {
  if (!roi) return null;
  if (roi.assembly_id && assemblyId && roi.assembly_id !== assemblyId) {
    return null;
  }
  return roi;
};

export const formatBp = (bp: number): string => {
  if (bp >= 1_000_000) return `${(bp / 1_000_000).toFixed(2)} Mb`;
  if (bp >= 1_000) return `${(bp / 1_000).toFixed(2)} kb`;
  return `${bp} bp`;
};

export const formatRoiCoordinates = (roi: ApiFamilyRegionOfInterest): string => {
  return `${formatChromosomeLabel(roi.chr)}:${roi.start.toLocaleString()}-${roi.end.toLocaleString()}`;
};

/**
 * The page's query string with its `project_id` replaced by the project the family's
 * reference was resolved from (or dropped when there is none), for the links between views.
 */
export const searchWithResolvedProject = (search: string, projectId?: string): string => {
  const params = new URLSearchParams(search);
  params.delete('project_id');
  if (projectId) {
    params.set('project_id', projectId);
  }
  return params.toString();
};

export const buildTrackFilterSummary = (
  variantFilters: TrackFilters,
  sampleFilter?: string,
): string | null => {
  const parts = [
    ...trackFilterPairs(variantFilters).map(([key, value]) => `${key}=${value}`),
    sampleFilter ? `sample_filter=${sampleFilter}` : null,
  ].filter(Boolean);

  return parts.length ? parts.join(', ') : null;
};

/** Resolve a single-chromosome BED track endpoint URL with encoded path and query params. */
export const buildBedTrackUrl = (
  sampleId: string,
  trackType: string,
  params: Record<string, string | number>,
): string => {
  const query = new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)]));
  return resolveApiUrl(apiPath`/bed/${sampleId}/${trackType}?${raw(query.toString())}`);
};
