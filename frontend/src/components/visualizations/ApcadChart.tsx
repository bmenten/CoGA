import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useSameSpanFallbackData } from '../../lib/useSameSpanFallbackData';
import { NUCLEAR_CHROMOSOMES, formatChromosomeLabel, normalizeChrom } from '../../lib/chromosomes';
import { cssVar } from '../../lib/colors';
import { fetchTrackJson } from '../../lib/trackFetch';
import { TRACK_DOT_RADIUS } from '../../lib/trackSampling';
import VizLoadingOverlay from './VizLoadingOverlay';
import VizErrorOverlay from './VizErrorOverlay';
import VizTooltip from './VizTooltip';
import { countOf } from '../../lib/countOf';
import { deriveLayoutFromBins, splitKey, type GenomeLayout } from './genomeBinLayout';
import type { BedApcadTrackOut } from '../../lib/apiSchema.generated';
import { familyTrackKey } from '../../lib/useFamilyRecord';

interface ApcadBin {
  chr: string;
  start: number;
  end: number;
  value: number;
  origin: string;
}

type ApcadSegment = ApcadBin;

interface ApcadTrackData {
  bins: ApcadBin[];
  segments: ApcadSegment[];
}

interface SegmentHitbox {
  x1: number;
  x2: number;
  y: number;
  segment: ApcadSegment;
}

/** Where the chart is looking, for its accessible name. */
const describeView = (chroms: string[], regionStart?: number, regionEnd?: number): string => {
  if (chroms.length === 1) {
    return regionStart !== undefined && regionEnd !== undefined
      ? `on ${formatChromosomeLabel(chroms[0])}:${regionStart.toLocaleString()}–${regionEnd.toLocaleString()}`
      : `on ${formatChromosomeLabel(chroms[0])}`;
  }
  return chroms.length > 1 ? `across ${chroms.length} chromosomes` : '';
};

interface Props {
  /** The family the track belongs to: its query is kept under the family's, so a re-import clears it. */
  familyId: string;
  apcadUrls: string[];
  pcfUrls?: string[];
  width?: number;
  height?: number;
  chroms?: string[];
  regionStart?: number;
  regionEnd?: number;
  onChromosomeClick?: (chrom: string) => void;
  onLayout?: (layout: GenomeLayout & { chroms: string[] }) => void;
  layout?: GenomeLayout;
  /**
   * Top of the y-axis. 1 for a parent-of-origin track, whose markers run the full
   * B-allele range; 0.5 for a *folded* minor allele fraction, where the caller has
   * already collapsed each site onto min(AF, 1-AF) and nothing can exceed a half.
   * Drawing folded values on a 0-1 axis leaves the whole upper half of the track
   * empty and squashes the bands into the bottom.
   */
  maxValue?: number;
  /** Whose track this is. Only named in the chart's accessible name. */
  sampleId?: string;
}

const ApcadChart: React.FC<Props> = ({
  familyId,
  apcadUrls,
  maxValue = 1,
  sampleId,
  pcfUrls = [],
  width = 800,
  height = 120,
  chroms = NUCLEAR_CHROMOSOMES,
  regionStart,
  regionEnd,
  onChromosomeClick,
  onLayout,
  layout,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [hoverSegment, setHoverSegment] = useState<{
    x: number;
    y: number;
    segment: ApcadSegment;
  } | null>(null);
  const layoutRef = useRef<GenomeLayout>({ offsets: {}, lengths: {}, total: 0 });
  const segmentHitboxesRef = useRef<SegmentHitbox[]>([]);

  const apcadUrlKey = apcadUrls.join('\n');
  const pcfUrlKey = pcfUrls.join('\n');
  const chromKey = chroms.join('\n');

  const stableApcadUrls = useMemo(() => splitKey(apcadUrlKey), [apcadUrlKey]);
  const stablePcfUrls = useMemo(() => splitKey(pcfUrlKey), [pcfUrlKey]);
  const stableChroms = useMemo(() => splitKey(chromKey), [chromKey]);

  // React Query caches/dedupes by URL across re-renders and navigation. The data is static
  // per family, so a cached answer is never fetched again while it is kept.
  const {
    data: trackData = null,
    isLoading,
    isError,
    refetch,
  } = useQuery<ApcadTrackData>({
    queryKey: familyTrackKey(familyId, 'genome-apcad', apcadUrlKey, pcfUrlKey, chromKey),
    enabled: stableApcadUrls.length > 0 || stablePcfUrls.length > 0,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const allowedChroms = new Set(stableChroms.map(normalizeChrom));
      // A 404 is the BED endpoints' "no data" answer; any other failure fails the chart
      // rather than drawing (and caching) a partial track.
      const [apcadPayloads, pcfPayloads] = await Promise.all([
        Promise.all(
          stableApcadUrls.map((url) =>
            fetchTrackJson<BedApcadTrackOut>(url, { signal, emptyOn404: true }),
          ),
        ),
        Promise.all(
          stablePcfUrls.map((url) =>
            fetchTrackJson<BedApcadTrackOut>(url, { signal, emptyOn404: true }),
          ),
        ),
      ]);
      const bins: ApcadBin[] = [];
      const segments: ApcadSegment[] = [];
      apcadPayloads.forEach((payload) => {
        payload?.items.forEach((item) => {
          const chromName = normalizeChrom(item.chr);
          const origin = (item.origin || 'und').toLowerCase();
          // Every point the server sent is drawn, `und` included. The server decides
          // which markers to send; filtering to paternal/maternal here would duplicate
          // that decision and disagree with it: a track with no parent-of-origin calls at
          // all -- HiFiCNV's minor-allele-fraction bigWig, where bigWig has nowhere
          // to record one -- is served as `und` on purpose, and filtering would drop every
          // point of it, leaving "no APCAD data in this region" over a full track.
          // Where phased markers exist the server sends only those, so nothing here
          // changes for a trio. A site served without a value (null) has nothing to draw.
          if (allowedChroms.has(chromName) && item.value !== null && Number.isFinite(item.value)) {
            bins.push({ chr: chromName, start: item.start, end: item.end, value: item.value, origin });
          }
        });
      });
      pcfPayloads.forEach((payload) => {
        payload?.items.forEach((item) => {
          const chromName = normalizeChrom(item.chr);
          const origin = (item.origin || 'und').toLowerCase();
          if (
            allowedChroms.has(chromName) &&
            (origin === 'paternal' || origin === 'maternal') &&
            item.value !== null &&
            Number.isFinite(item.value)
          ) {
            segments.push({ chr: chromName, start: item.start, end: item.end, value: item.value, origin });
          }
        });
      });
      return { bins, segments };
    },
  });
  // Keep the previous window painted across a pan (same span); dropped on zoom.
  const displayData = useSameSpanFallbackData(
    trackData,
    (regionEnd ?? 0) - (regionStart ?? 0),
    `${apcadUrlKey}|${pcfUrlKey}|${chromKey}`,
    isError,
  );
  const hasUrls = stableApcadUrls.length > 0 || stablePcfUrls.length > 0;
  const loading = isLoading && hasUrls && displayData === null;
  const hasData = !hasUrls
    ? false
    : displayData
      ? displayData.bins.length > 0 || displayData.segments.length > 0
      : loading
        ? null
        : false;

  // What the canvas draws, counted the way the draw below filters it: in a focused
  // region, only what overlaps the window. Memoised: hovering re-renders on every move.
  const drawnCounts = useMemo(() => {
    if (!displayData) return null;
    const inView = (item: { start: number; end: number }) =>
      regionStart === undefined ||
      regionEnd === undefined ||
      stableChroms.length !== 1 ||
      (item.end >= regionStart && item.start <= regionEnd);
    return {
      sites: displayData.bins.filter(inView).length,
      segments: displayData.segments.filter(inView).length,
    };
  }, [displayData, regionEnd, regionStart, stableChroms]);

  // The accessible name summarises what is drawn now. A failed load says so and never
  // reads as an empty region; nor does a load still in flight.
  const chartLabel = (() => {
    const measure = maxValue > 0 && maxValue <= 0.5 ? 'minor allele fraction' : 'B-allele frequency';
    const where = describeView(stableChroms, regionStart, regionEnd);
    const subject = `APCAD ${measure}${sampleId ? ` of ${sampleId}` : ''}${where ? ` ${where}` : ''}`;
    if (isError) return `${subject}: failed to load`;
    if (loading) return `${subject}: loading`;
    const drawn = [
      drawnCounts?.sites ? countOf(drawnCounts.sites, 'site') : null,
      drawnCounts?.segments ? countOf(drawnCounts.segments, 'PCF segment') : null,
    ].filter(Boolean);
    return `${subject}: ${drawn.length ? drawn.join(', ') : 'no data'}`;
  })();

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return;
    }

    ctx.clearRect(0, 0, width, height);
    segmentHitboxesRef.current = [];
    setHoverSegment(null);

    if (!displayData || (displayData.bins.length === 0 && displayData.segments.length === 0)) {
      layoutRef.current = { offsets: {}, lengths: {}, total: 0 };
      return;
    }

    const { bins, segments } = displayData;
    let chromLengths: Record<string, number>;
    let offsets: Record<string, number>;
    let totalLength: number;

    if (layout) {
      chromLengths = layout.lengths;
      offsets = layout.offsets;
      totalLength = layout.total;
    } else {
      const derivedLayout = deriveLayoutFromBins(
        [...bins, ...segments],
        stableChroms,
        regionStart,
        regionEnd,
      );
      chromLengths = derivedLayout.lengths;
      offsets = derivedLayout.offsets;
      totalLength = derivedLayout.total;
    }

    layoutRef.current = { offsets, lengths: chromLengths, total: totalLength };
    if (!layout) {
      onLayout?.({
        offsets,
        lengths: chromLengths,
        total: totalLength,
        chroms: stableChroms,
      });
    }

    const isFocusedRegion =
      regionStart !== undefined &&
      regionEnd !== undefined &&
      stableChroms.length === 1;
    const xDomainStart = isFocusedRegion ? regionStart : 0;
    const xDomainEnd = isFocusedRegion ? regionEnd : totalLength;
    const xDomainSpan = xDomainEnd - xDomainStart;
    if (xDomainSpan <= 0) {
      return;
    }

    const xScale = (value: number) =>
      ((value - xDomainStart) / xDomainSpan) * width;
    // Inset the BAF axis so the homozygous bands at value 0 and 1 — which for a
    // normal sample are *all* of its points — render fully on-canvas instead of as
    // dots pinned to (and clipped at) the top/bottom pixel rows, where they would be
    // effectively invisible. Ticks use yScale too, so they stay aligned.
    const yPad = TRACK_DOT_RADIUS + 2;
    const axisTop = maxValue > 0 ? maxValue : 1;
    const yScale = (value: number) => yPad + (1 - value / axisTop) * (height - 2 * yPad);

    // A folded axis keeps the values that still mean something on it: 0 for a
    // homozygous site, 1/3 for the minor allele of a trisomy, 1/2 for a balanced
    // heterozygote. Their unfolded partners (2/3, 1) cannot occur.
    const tickValues = axisTop <= 0.5 ? [0, 0.25, 0.33, 0.5] : [0, 0.33, 0.5, 0.66, 1];
    const gridColor = cssVar('--color-grid');
    const textColor = cssVar('--color-apcad-default');
    const paternalColor = cssVar('--color-apcad-paternal');
    const maternalColor = cssVar('--color-apcad-maternal');

    ctx.save();
    ctx.font = '10px sans-serif';
    ctx.textBaseline = 'middle';
    ctx.strokeStyle = gridColor;
    ctx.fillStyle = textColor;
    tickValues.forEach((tick) => {
      const y = yScale(tick);
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
      ctx.fillText(tick.toFixed(2), 4, y);
    });
    ctx.restore();

    // Draw the raw BAF dots nearly opaque, so the father's and the mother's colours read apart.
    ctx.save();
    ctx.globalAlpha = 0.85;
    bins.forEach((bin) => {
      if (
        isFocusedRegion &&
        (bin.end < regionStart || bin.start > regionEnd)
      ) {
        return;
      }

      const offset = offsets[bin.chr] ?? 0;
      const center = (bin.start + bin.end) / 2;
      const genomeCenter = isFocusedRegion ? center : offset + center;
      const cx = xScale(genomeCenter);
      const cy = yScale(bin.value);

      let fill = textColor;
      if (bin.origin === 'paternal') {
        fill = paternalColor;
      } else if (bin.origin === 'maternal') {
        fill = maternalColor;
      }

      ctx.fillStyle = fill;
      ctx.beginPath();
      ctx.arc(cx, cy, TRACK_DOT_RADIUS, 0, Math.PI * 2);
      ctx.fill();
    });
    ctx.restore();

    // Each PCF segment runs on an edge of the surface colour: the dots beneath it share its
    // colour, and without the edge it would sink into them.
    const edgeColor = cssVar('--color-surface');
    ctx.save();
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    segments.forEach((segment) => {
      if (
        isFocusedRegion &&
        (segment.end < regionStart || segment.start > regionEnd)
      ) {
        return;
      }

      const offset = offsets[segment.chr] ?? 0;
      const genomeStart = isFocusedRegion ? segment.start : offset + segment.start;
      const genomeEnd = isFocusedRegion ? segment.end : offset + segment.end;
      const x1 = Math.max(0, Math.min(width, xScale(genomeStart)));
      const x2 = Math.max(0, Math.min(width, xScale(genomeEnd)));
      const y = yScale(segment.value);
      const stroke =
        segment.origin === 'paternal'
          ? paternalColor
          : segment.origin === 'maternal'
            ? maternalColor
            : textColor;

      ctx.beginPath();
      ctx.moveTo(x1, y);
      ctx.lineTo(x2, y);
      ctx.strokeStyle = edgeColor;
      ctx.lineWidth = 4;
      ctx.stroke();
      ctx.strokeStyle = stroke;
      ctx.lineWidth = 2;
      ctx.stroke();
      segmentHitboxesRef.current.push({
        x1: Math.min(x1, x2),
        x2: Math.max(x1, x2),
        y,
        segment,
      });
    });
    ctx.restore();

    if (stableChroms.length > 1) {
      ctx.strokeStyle = cssVar('--color-grid');
      ctx.lineWidth = 0.5;
      stableChroms.slice(0, -1).forEach((chrom) => {
        const boundary = (offsets[chrom] ?? 0) + (chromLengths[chrom] ?? 0);
        const x = xScale(boundary);
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, height);
        ctx.stroke();
      });
    }
  }, [
    height,
    layout,
    maxValue,
    onLayout,
    regionEnd,
    regionStart,
    stableChroms,
    displayData,
    width,
  ]);

  const handleClick = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (!onChromosomeClick) {
      return;
    }

    const { offsets, lengths, total } = layoutRef.current;
    if (total <= 0) {
      return;
    }

    const genomePos = (event.nativeEvent.offsetX / width) * total;
    for (const chrom of stableChroms) {
      const start = offsets[chrom] ?? 0;
      const end = start + (lengths[chrom] ?? 0);
      if (genomePos >= start && genomePos < end) {
        onChromosomeClick(chrom);
        break;
      }
    }
  };

  const handleMouseMove = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const x = event.nativeEvent.offsetX;
    const y = event.nativeEvent.offsetY;
    const hit = segmentHitboxesRef.current.find(
      (item) => x >= item.x1 && x <= item.x2 && Math.abs(y - item.y) <= 6,
    );
    if (!hit) {
      setHoverSegment(null);
      return;
    }
    setHoverSegment({ x: event.clientX, y: event.clientY, segment: hit.segment });
  };

  return (
    <div className="relative" style={{ width, height }}>
      <canvas
        ref={canvasRef}
        width={width}
        height={height}
        role="img"
        aria-label={chartLabel}
        data-audit-id="apcad-chart"
        data-audit-label="APCAD chart"
        onClick={handleClick}
        onMouseMove={handleMouseMove}
        onMouseLeave={() => setHoverSegment(null)}
      />
      {hoverSegment && (
        <VizTooltip x={hoverSegment.x} y={hoverSegment.y}>
          <div>PCF {hoverSegment.segment.origin}</div>
          <div>value {hoverSegment.segment.value.toFixed(4)}</div>
        </VizTooltip>
      )}
      {loading && <VizLoadingOverlay message="Loading APCAD" />}
      {isError && <VizErrorOverlay what="APCAD data" onRetry={() => void refetch()} />}
      {!loading && !isError && hasData === false && (
        <div className="viz-empty-overlay">No APCAD data in this region</div>
      )}
    </div>
  );
};

export default ApcadChart;
