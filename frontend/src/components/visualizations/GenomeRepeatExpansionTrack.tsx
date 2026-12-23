import React, { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import type { ApiRepeatExpansionTrackResponse, ApiRepeatExpansionTrackItem } from '../../lib/apiTypes';
import { normalizeChrom } from '../../lib/chromosomes';
import VizLoadingOverlay from './VizLoadingOverlay';
import VizErrorOverlay from './VizErrorOverlay';
import type { GenomeLayout } from './genomeBinLayout';
import { RepeatLocusTooltip, describeRepeatLoci, repeatLocusColor, repeatTrackColors } from './repeatExpansionHelpers';
import { apiPath, raw } from '../../lib/apiPath';
import { repeatColourStatus } from '../../lib/repeatStatus';
import { familyTrackKey } from '../../lib/useFamilyRecord';

interface Props {
  familyId: string;
  sampleId: string;
  chroms: string[];
  layout: GenomeLayout | null;
  width: number;
  height: number;
  projectId?: string;
}

// Markers are drawn from the least to the most severe status, so the most severe is on
// top: at genome scale a 4 px marker covers loci a few hundred kb away, so a normal AFF2
// is not painted over a pathogenic FMR1. A locus lies where its colour does: one of two alleles at
// a recessive locus, amber, under the red ones. The sort is stable, so ties keep API order.
const STATUS_DRAW_RANK: Record<string, number> = {
  unknown: 0,
  normal: 1,
  review: 2,
  not_assessed: 3,
  intermediate: 4,
  premutation: 5,
  pathogenic: 6,
};

const drawRank = (item: ApiRepeatExpansionTrackItem): number => STATUS_DRAW_RANK[repeatColourStatus(item)] ?? 0;

const GenomeRepeatExpansionTrack: React.FC<Props> = ({
  familyId,
  sampleId,
  chroms,
  layout,
  width,
  height,
  projectId,
}) => {
  const { data, isLoading, isError, refetch } = useQuery<ApiRepeatExpansionTrackResponse>({
    queryKey: familyTrackKey(familyId, 'genome-repeat-expansions', sampleId, chroms.join(','), projectId),
    queryFn: async ({ signal }) => {
      const params = new URLSearchParams();
      chroms.forEach((chrom) => params.append('chr', chrom));
      if (projectId) params.set('project_id', projectId);
      const response = await api.get(
        apiPath`/families/${familyId}/repeat-expansions/sample/${sampleId}?${raw(params.toString())}`,
        { signal },
      );
      return response.data as ApiRepeatExpansionTrackResponse;
    },
    enabled: chroms.length > 0,
  });

  const [tooltip, setTooltip] = useState<{
    item: ApiRepeatExpansionTrackItem;
    x: number;
    y: number;
  } | null>(null);

  // Resolved once: not per locus inside the render map.
  const statusColors = useMemo(() => repeatTrackColors(), []);

  const items = useMemo(() => {
    if (!layout) return [];
    // A locus is placed on the layout's chromosome however either spells it (chr1 and 1; MT,
    // M, chrM and chrMT), as the API reads it (data_scope.chromosome_aliases): a locus on the
    // mitochondrion stored as chrM or M is placed on the layout's `MT`.
    return (data?.items || [])
      .filter((item) => layout.offsets[normalizeChrom(item.chr)] !== undefined)
      .sort((a, b) => drawRank(a) - drawRank(b));
  }, [data?.items, layout]);

  // The chart's accessible name: what it shows now. A failure or a load is said
  // as such, never as zero loci. Nor is a track that asked for nothing: without a
  // layout no locus can be placed yet (the genome overview is still sizing it), and
  // without a chromosome in view none is requested.
  const answered = Boolean(layout) && chroms.length > 0;
  const lociSummary = useMemo(() => describeRepeatLoci(items), [items]);
  const chartState = isError
    ? 'failed to load'
    : isLoading || !layout
      ? 'loading'
      : chroms.length === 0
        ? 'no chromosomes in view'
        : items.length === 0
          ? 'none'
          : lociSummary;
  const chartLabel = `Repeat loci of ${sampleId} in view: ${chartState}`;

  const trackY = Math.max(2, Math.floor(height * 0.28));
  const trackHeight = Math.max(height - trackY * 2, 6);

  return (
    <div className="relative" style={{ width, height }}>
      <svg width={width} height={height} role="img" aria-label={chartLabel}>
        <line
          x1={0}
          x2={width}
          y1={trackY + trackHeight / 2}
          y2={trackY + trackHeight / 2}
          stroke={statusColors.grid}
          strokeWidth={1}
        />
        {items.map((item) => {
          if (!layout) return null;
          const offset = layout.offsets[normalizeChrom(item.chr)];
          const centerBp = offset + (item.start + item.end) / 2;
          const x = Math.min(Math.max((centerBp / Math.max(layout.total, 1)) * width, 3), width - 3);
          return (
            <rect
              key={`${item.sample}-${item.locus_id}-${item.chr}-${item.start}`}
              x={x - 2}
              y={trackY}
              width={4}
              height={trackHeight}
              rx={2}
              fill={repeatLocusColor(statusColors, item)}
              onMouseMove={(event) => {
                setTooltip({
                  item,
                  x: event.clientX,
                  y: event.clientY,
                });
              }}
              onMouseLeave={() => setTooltip(null)}
            />
          );
        })}
      </svg>
      {isLoading && <VizLoadingOverlay message="Loading repeat expansions" />}
      {isError && <VizErrorOverlay what="repeat expansions" onRetry={() => void refetch()} />}
      {answered && !isLoading && !isError && items.length === 0 && (
        <div className="viz-empty-overlay">No repeat loci in view</div>
      )}
      {tooltip && (
        <RepeatLocusTooltip x={tooltip.x} y={tooltip.y} item={tooltip.item} />
      )}
    </div>
  );
};

export default GenomeRepeatExpansionTrack;
