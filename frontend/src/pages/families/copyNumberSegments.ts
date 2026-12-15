import { useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import { apiPath } from '../../lib/apiPath';
import type { CopyNumberSegmentOut, FamilyCopyNumberSegmentsOut } from '../../lib/apiSchema.generated';
import { holdsAnalysis } from '../../lib/familyAnalyses';

/** The analysis type of a PGT, among a family's analysis types (`familyAnalysisTypes`). */
export const PGT_ANALYSIS_TYPE = 'pgt';

/**
 * Whether a family holds a PGT. Its pipeline calls no structural variant: its structural-variant
 * page lists each sample's QDNAseq segments instead (`GET /families/{id}/copy-number-segments`).
 * Its small variants are the imputed genotypes its haplotypes are read from: the Sample QC reads
 * them, and no small-variant page offers them for review.
 */
export const isPgt = (metadata: unknown): boolean => holdsAnalysis(metadata, PGT_ANALYSIS_TYPE);

/**
 * The family's QDNAseq segments, every one of each sample (backend `copy_number_segments.py`).
 * One query for the family's analysis links (whether there are any) and the page that lists them:
 * the list is short, and no review writes into it.
 */
export const useCopyNumberSegments = ({
  familyId,
  projectId,
  enabled,
}: {
  familyId: string | undefined;
  projectId: string | null | undefined;
  enabled: boolean;
}) =>
  useQuery<FamilyCopyNumberSegmentsOut>({
    queryKey: ['family', familyId, 'copy-number-segments', projectId || null],
    enabled: Boolean(familyId) && enabled,
    queryFn: async () =>
      (
        await api.get<FamilyCopyNumberSegmentsOut>(apiPath`/families/${familyId}/copy-number-segments`, {
          params: projectId ? { project_id: projectId } : undefined,
        })
      ).data,
  });

/** What the list keeps: one sample's segments or every sample's (''), and the least length and
 *  |log2 ratio| a segment must reach ('' for any). */
export interface SegmentFilter {
  sample: string;
  minLengthMb: string;
  minAbsLog2Ratio: string;
}

export const NO_SEGMENT_FILTER: SegmentFilter = { sample: '', minLengthMb: '', minAbsLog2Ratio: '' };

/** A filter field's number, or null for an empty or unreadable one (which keeps every segment). */
const fieldNumber = (value: string): number | null => {
  const number = Number.parseFloat(value);
  return value.trim() !== '' && Number.isFinite(number) ? number : null;
};

/** The segments `filter` keeps, in the order they came. */
export const filterSegments = (
  segments: readonly CopyNumberSegmentOut[],
  filter: SegmentFilter,
): CopyNumberSegmentOut[] => {
  const minLengthMb = fieldNumber(filter.minLengthMb);
  const minAbsLog2Ratio = fieldNumber(filter.minAbsLog2Ratio);
  return segments.filter(
    (segment) =>
      (!filter.sample || segment.sample_id === filter.sample) &&
      (minLengthMb === null || segment.length >= minLengthMb * 1_000_000) &&
      (minAbsLog2Ratio === null || Math.abs(segment.log2_ratio) >= minAbsLog2Ratio),
  );
};
