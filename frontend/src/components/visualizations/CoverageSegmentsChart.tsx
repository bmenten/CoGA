import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import {
  defaultCoverageRange,
  getCoverageLowerThreshold,
  getCoverageRange,
  getCoverageUpperThreshold,
  hasCustomCoverageThresholds,
} from '../../lib/settings';
import { cssVar } from '../../lib/colors';
import { fetchTrackJson } from '../../lib/trackFetch';
import { TRACK_DOT_RADIUS } from '../../lib/trackSampling';
import { useSameSpanFallbackData } from '../../lib/useSameSpanFallbackData';
import VizLoadingOverlay from './VizLoadingOverlay';
import VizErrorOverlay from './VizErrorOverlay';
import { NUCLEAR_CHROMOSOMES, normalizeChrom } from '../../lib/chromosomes';
import type { CoverageContent } from '../../lib/apiTypes';
import type { BedSegmentsTrackOut, BedTrackOut } from '../../lib/apiSchema.generated';
import {
  NIPT_AXIS_RANGE,
  NIPT_AXIS_STEP,
  ccnvSegmentCall,
  ccnvSegmentDiscordant,
  drawsFetalFractionLines,
  fetalMonosomyLog2,
  fetalTrisomyLog2,
  formatPercent,
  segmentDetailLines,
} from '../../lib/ccnvTracks';
import { deriveLayoutFromBins, splitKey, type GenomeLayout } from './genomeBinLayout';
import VizTooltip from './VizTooltip';
import { familyTrackKey } from '../../lib/useFamilyRecord';

interface CoverageBin {
  chr: string;
  start: number;
  end: number;
  value: number;
}

/** A segment's values as its caller gives them beside it (the BED read's `details`). */
type SegmentDetails = Record<string, boolean | number | string> | null;

interface Segment {
  chr: string;
  start: number;
  end: number;
  value: number;
  details: SegmentDetails;
}

/**
 * A conventional NIPT's maternal plasma (ccnv): drawn on the NIPT axis, each segment coloured
 * by ccnv's call, with the expected log2 ratio of a fetal trisomy and monosomy at
 * `fetalFraction` (0–1; none drawn without one) dashed on every chromosome but Y.
 */
export interface NiptCoverageOptions {
  fetalFraction: number | null;
}

interface SegmentPointerState {
  index: number;
}

interface CoverageTrackData {
  bins: CoverageBin[];
  segments: Segment[];
}

/** The y-axis a coverage chart draws its values on. */
interface CoverageAxis {
  min: number;
  max: number;
  /** Gridlines, each labelled; none on a chart of values of unknown kind. */
  ticks: number[];
  tickLabel: (value: number) => string;
  /** The lowest and highest value drawn, and how many there are. */
  low: number;
  high: number;
  count: number;
}

/** The smallest of 1, 2, 2.5, 5 or 10 times a power of ten at or above `value`. */
const niceStep = (value: number): number => {
  if (!(value > 0) || !Number.isFinite(value)) return 1;
  const base = 10 ** Math.floor(Math.log10(value));
  const factor = [1, 2, 2.5, 5, 10].find((candidate) => value <= candidate * base * (1 + 1e-9)) ?? 10;
  return factor * base;
};

const formatAxisValue = (value: number): string => String(Number(value.toPrecision(3)));

const valueRange = (values: number[]): { low: number; high: number } =>
  values.reduce(
    (range, value) => ({ low: Math.min(range.low, value), high: Math.max(range.high, value) }),
    { low: Infinity, high: -Infinity },
  );

/**
 * Read depth: from 0 to a round number at or above the 99th percentile of the values drawn,
 * in about four steps, so one high bin does not flatten the rest; a bin above the top is drawn
 * at it. No gain or loss colouring: the thresholds that colour them are log2 ratios.
 */
const depthAxis = (values: number[]): CoverageAxis => {
  const sorted = [...values].sort((left, right) => left - right);
  // The 99th percentile by nearest rank: every value of a short window, the top 1 % of a long one
  // left above the axis.
  const high = sorted.length ? Math.max(sorted[Math.ceil(0.99 * sorted.length) - 1], 0) : 0;
  const step = niceStep(high / 4);
  const max = Math.max(step, Math.ceil(high / step - 1e-9) * step);
  const ticks: number[] = [];
  for (let index = 0; index * step <= max + step / 1000; index += 1) {
    ticks.push(Number((index * step).toPrecision(12)));
  }
  return {
    min: 0,
    max,
    ticks,
    tickLabel: (value) => `${formatAxisValue(value)}×`,
    ...valueRange(sorted),
    count: sorted.length,
  };
};

/**
 * Values of unknown kind (a coverage BED that does not declare what it holds): drawn on their
 * own range, with no gridline or label that would give them a unit, a depth or a log2 ratio.
 */
const ownRangeAxis = (values: number[]): CoverageAxis => {
  const { low, high } = valueRange(values);
  if (!values.length) {
    return { min: -1, max: 1, ticks: [], tickLabel: formatAxisValue, low, high, count: 0 };
  }
  const pad = (high - low) * 0.05 || Math.abs(high) * 0.05 || 1;
  return { min: low - pad, max: high + pad, ticks: [], tickLabel: formatAxisValue, low, high, count: values.length };
};

/** The NIPT axis of a maternal plasma's log2 ratios: ± NIPT_AXIS_RANGE, a gridline every step. */
const niptAxis = (): CoverageAxis => {
  const ticks: number[] = [];
  for (let tick = -NIPT_AXIS_RANGE; tick <= NIPT_AXIS_RANGE + 1e-6; tick += NIPT_AXIS_STEP) {
    ticks.push(Number(tick.toFixed(2)));
  }
  return {
    min: -NIPT_AXIS_RANGE,
    max: NIPT_AXIS_RANGE,
    ticks,
    tickLabel: (value) => String(value),
    low: -NIPT_AXIS_RANGE,
    high: NIPT_AXIS_RANGE,
    count: 0,
  };
};

/** The log2-ratio axis: ± the configured range, a gridline every 0.5. */
const log2Axis = (): CoverageAxis => {
  // Guard against a zero/non-finite range: a 0-width domain makes every point
  // a non-finite coordinate and silently blanks the chart.
  const configuredRange = getCoverageRange();
  const range =
    Number.isFinite(configuredRange) && configuredRange > 0
      ? configuredRange
      : defaultCoverageRange;
  const ticks: number[] = [];
  for (let tick = Math.ceil(-range / 0.5) * 0.5; tick <= range + 1e-6; tick += 0.5) {
    ticks.push(Number(tick.toFixed(2)));
  }
  return { min: -range, max: range, ticks, tickLabel: (value) => String(value), low: -range, high: range, count: 0 };
};

interface Props {
  /** The family the track belongs to: its query is kept under the family's, so a re-import clears it. */
  familyId: string;
  coverageUrls: string[];
  segmentsUrls?: string[];
  /**
   * What the coverage values are, as the track availability serves it: a log2
   * ratio is drawn on the ± log2-ratio axis with the gain/loss colouring and the segments; read
   * depth on a depth axis from 0; values of unknown kind on their own range, without an axis.
   * Segments are log2 ratios, and drawn on the log2-ratio axis only.
   */
  scale?: CoverageContent;
  width?: number;
  height?: number;
  chroms?: string[];
  regionStart?: number;
  regionEnd?: number;
  onRegionSelect?: (start: number, end: number) => void;
  onChromosomeClick?: (chrom: string) => void;
  onLayout?: (layout: GenomeLayout & { chroms: string[] }) => void;
  layout?: GenomeLayout;
  /** A conventional NIPT's maternal plasma (ccnv): see `NiptCoverageOptions`. */
  nipt?: NiptCoverageOptions;
}

/** The size of a genomic span, in the unit that reads best. */
const formatSpan = (bases: number): string =>
  bases >= 1_000_000
    ? `${Number((bases / 1_000_000).toPrecision(3))} Mb`
    : bases >= 1_000
      ? `${Number((bases / 1_000).toPrecision(3))} kb`
      : `${bases} bp`;

const CoverageSegmentsChart: React.FC<Props> = ({
  familyId,
  coverageUrls,
  segmentsUrls,
  scale = 'log2_ratio',
  width = 800,
  height = 120,
  chroms = NUCLEAR_CHROMOSOMES,
  regionStart,
  regionEnd,
  onRegionSelect,
  onChromosomeClick,
  onLayout,
  layout,
  nipt,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [hover, setHover] = useState<{ x: number; y: number; segment: Segment } | null>(null);
  const dragStart = useRef<number | null>(null);
  const [dragCurrent, setDragCurrent] = useState<number | null>(null);
  const layoutRef = useRef<GenomeLayout>({ offsets: {}, lengths: {}, total: 0 });

  const coverageUrlKey = coverageUrls.join('\n');
  const segmentUrlKey = (segmentsUrls ?? []).join('\n');
  const chromKey = chroms.join('\n');

  const stableCoverageUrls = useMemo(() => splitKey(coverageUrlKey), [coverageUrlKey]);
  const stableSegmentsUrls = useMemo(() => splitKey(segmentUrlKey), [segmentUrlKey]);
  const stableChroms = useMemo(() => splitKey(chromKey), [chromKey]);

  // React Query caches/dedupes by URL across re-renders and navigation, so a mount or a
  // resize fetches nothing again. The data is static per family, so a cached answer is never
  // fetched again while it is kept.
  const {
    data: trackData = null,
    isLoading,
    isError,
    refetch,
  } = useQuery<CoverageTrackData>({
    queryKey: familyTrackKey(familyId, 'genome-coverage', coverageUrlKey, segmentUrlKey, chromKey),
    enabled: stableCoverageUrls.length > 0,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const allowedChroms = new Set(stableChroms.map(normalizeChrom));
      // A 404 is the BED endpoints' "no data" answer; any other failure fails the chart
      // rather than drawing (and caching) a partial track.
      const [coveragePayloads, segmentPayloads] = await Promise.all([
        Promise.all(
          stableCoverageUrls.map((url) =>
            fetchTrackJson<BedTrackOut>(url, { signal, emptyOn404: true }),
          ),
        ),
        Promise.all(
          stableSegmentsUrls.map((url) =>
            fetchTrackJson<BedSegmentsTrackOut>(url, { signal, emptyOn404: true }),
          ),
        ),
      ]);
      // A row served without a value (null) has nothing to draw, and is not drawn as 0.
      const bins: CoverageBin[] = [];
      coveragePayloads.forEach((payload) => {
        payload?.items.forEach((item) => {
          const chromName = normalizeChrom(item.chr);
          if (allowedChroms.has(chromName) && item.value !== null) {
            bins.push({ chr: chromName, start: item.start, end: item.end, value: item.value });
          }
        });
      });
      const segments: Segment[] = [];
      segmentPayloads.forEach((payload) => {
        payload?.items.forEach((item) => {
          const chromName = normalizeChrom(item.chr);
          if (allowedChroms.has(chromName) && item.value !== null) {
            segments.push({
              chr: chromName,
              start: item.start,
              end: item.end,
              value: item.value,
              details: item.details ?? null,
            });
          }
        });
      });
      return { bins, segments };
    },
  });
  // Keep the previous window painted across a pan (same span) so the track glides
  // instead of blanking; on a zoom the stale data is dropped (see the hook).
  const displayData = useSameSpanFallbackData(
    trackData,
    (regionEnd ?? 0) - (regionStart ?? 0),
    `${coverageUrlKey}|${segmentUrlKey}|${chromKey}`,
    isError,
  );
  const loading = isLoading && stableCoverageUrls.length > 0 && displayData === null;
  const log2Scale = scale === 'log2_ratio';
  // A maternal plasma's log2 ratios: on the NIPT axis, coloured by ccnv's call.
  const niptScale = log2Scale && nipt !== undefined;
  const fetalFraction = niptScale ? (nipt?.fetalFraction ?? null) : null;
  // Each chromosome's segments in order, for the drawing and for the tooltip's lookup.
  const segmentsByChr = useMemo(() => {
    const grouped: Record<string, Segment[]> = {};
    (log2Scale ? (displayData?.segments ?? []) : []).forEach((segment) => {
      (grouped[segment.chr] ??= []).push(segment);
    });
    Object.values(grouped).forEach((chrSegments) => chrSegments.sort((left, right) => left.start - right.start));
    return grouped;
  }, [displayData, log2Scale]);
  // null while loading (don't blank the chart), false when there are no URLs or the
  // payloads are empty, true when either track has data. Segments are drawn on the
  // log2-ratio axis only.
  const hasData =
    stableCoverageUrls.length === 0
      ? false
      : displayData
        ? displayData.bins.length > 0 || (log2Scale && displayData.segments.length > 0)
        : loading
          ? null
          : false;
  // A depth axis or a values' own range follows the values drawn; the log2-ratio axis is
  // read from the settings when the chart draws.
  const valueAxis = useMemo<CoverageAxis | null>(() => {
    if (log2Scale) return null;
    const values = (displayData?.bins ?? []).map((bin) => bin.value).filter((value) => Number.isFinite(value));
    return scale === 'read_depth' ? depthAxis(values) : ownRangeAxis(values);
  }, [displayData, log2Scale, scale]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) {
      return;
    }

    ctx.clearRect(0, 0, width, height);

    if (
      !displayData ||
      (displayData.bins.length === 0 && (!log2Scale || displayData.segments.length === 0))
    ) {
      layoutRef.current = { offsets: {}, lengths: {}, total: 0 };
      return;
    }

    const { bins } = displayData;
    let chromLengths: Record<string, number>;
    let offsets: Record<string, number>;
    let totalLength: number;

    if (layout) {
      chromLengths = layout.lengths;
      offsets = layout.offsets;
      totalLength = layout.total;
    } else {
      const derivedLayout = deriveLayoutFromBins(
        bins,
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
    const horizontalSpan = isFocusedRegion ? regionEnd - regionStart : totalLength;
    if (horizontalSpan <= 0) {
      return;
    }

    const axis = valueAxis ?? (niptScale ? niptAxis() : log2Axis());
    const minVal = axis.min;
    const maxVal = axis.max;
    const yScale = (value: number) =>
      height - ((value - minVal) / (maxVal - minVal)) * height;

    const clampY = (value: number) => {
      if (value < minVal) {
        return yScale(minVal) - 2;
      }
      if (value > maxVal) {
        return yScale(maxVal) + 2;
      }
      return yScale(value);
    };

    const gridColor = cssVar('--color-grid');
    const textColor = cssVar('--color-coverage-neutral');
    ctx.font = '10px sans-serif';
    ctx.textBaseline = 'alphabetic';
    axis.ticks.forEach((tick) => {
      const y = yScale(tick);
      ctx.strokeStyle = gridColor;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(width, y);
      ctx.stroke();
      ctx.fillStyle = textColor;
      ctx.fillText(axis.tickLabel(tick), 2, y - 2);
    });

    const upperThreshold = getCoverageUpperThreshold();
    const lowerThreshold = getCoverageLowerThreshold();
    const gainColor = cssVar('--color-coverage-gain');
    const lossColor = cssVar('--color-coverage-loss');
    const neutralColor = cssVar('--color-coverage-neutral');
    const discordantColor = cssVar('--color-coverage-discordant');
    // The gain/loss thresholds are log2 ratios: read depth and values of unknown kind are
    // drawn in the neutral colour. A maternal plasma's are not coloured by them: they would
    // never colour a fetal trisomy.
    const colorForValue = (value: number) =>
      !log2Scale || niptScale
        ? neutralColor
        : value > upperThreshold
          ? gainColor
          : value < lowerThreshold
            ? lossColor
            : neutralColor;
    // A maternal plasma's segment in the colour of ccnv's call; a call ccnv flagged as
    // discordant with the fetal fraction in its own colour.
    const colorForSegment = (segment: Segment) => {
      if (!niptScale) return colorForValue(segment.value);
      const call = ccnvSegmentCall(segment.details);
      if (call === null) return neutralColor;
      if (ccnvSegmentDiscordant(segment.details)) return discordantColor;
      return call === 'gain' ? gainColor : lossColor;
    };

    const segmentPointers: Record<string, SegmentPointerState> = {};

    bins.forEach((bin) => {
      if (
        isFocusedRegion &&
        (bin.end < regionStart || bin.start > regionEnd)
      ) {
        return;
      }

      const offset = offsets[bin.chr] ?? 0;
      const center = (bin.start + bin.end) / 2;
      const cx = isFocusedRegion
        ? ((center - regionStart) / horizontalSpan) * width
        : ((offset + center) / totalLength) * width;
      const cy = clampY(bin.value);
      const chrSegments = segmentsByChr[bin.chr] || [];
      const pointer = segmentPointers[bin.chr] || { index: 0 };

      while (
        pointer.index < chrSegments.length &&
        chrSegments[pointer.index].end < center
      ) {
        pointer.index += 1;
      }
      segmentPointers[bin.chr] = pointer;

      const candidate = chrSegments[pointer.index];
      const segment =
        candidate && candidate.start <= center && candidate.end >= center
          ? candidate
          : undefined;
      const color = segment ? colorForSegment(segment) : colorForValue(bin.value);

      ctx.beginPath();
      ctx.fillStyle = color;
      ctx.arc(cx, cy, TRACK_DOT_RADIUS, 0, Math.PI * 2);
      ctx.fill();
    });

    Object.values(segmentsByChr).flat().forEach((segment) => {
      if (
        isFocusedRegion &&
        (segment.end < regionStart || segment.start > regionEnd)
      ) {
        return;
      }
      // A segment ccnv called is drawn thicker than one it did not.
      ctx.lineWidth = niptScale && ccnvSegmentCall(segment.details) !== null ? 2.5 : 1;

      const offset = offsets[segment.chr] ?? 0;
      const x1 = isFocusedRegion
        ? ((segment.start - regionStart) / horizontalSpan) * width
        : ((offset + segment.start) / totalLength) * width;
      const x2 = isFocusedRegion
        ? ((segment.end - regionStart) / horizontalSpan) * width
        : ((offset + segment.end) / totalLength) * width;
      const y = clampY(segment.value);

      ctx.beginPath();
      ctx.strokeStyle = colorForSegment(segment);
      ctx.moveTo(x1, y);
      ctx.lineTo(x2, y);
      ctx.stroke();
    });
    ctx.lineWidth = 1;

    // The expected log2 ratio of a fetal trisomy (above) and monosomy (below) at the plasma's
    // fetal fraction, dashed, on every chromosome in view but Y.
    if (fetalFraction !== null) {
      const spans: [number, number][] = isFocusedRegion
        ? drawsFetalFractionLines(stableChroms[0]) ? [[0, width]] : []
        : stableChroms
            .filter((chrom) => drawsFetalFractionLines(chrom) && chromLengths[chrom])
            .map((chrom) => [
              ((offsets[chrom] ?? 0) / totalLength) * width,
              (((offsets[chrom] ?? 0) + chromLengths[chrom]) / totalLength) * width,
            ]);
      ctx.setLineDash?.([4, 3]);
      (
        [
          [fetalTrisomyLog2(fetalFraction), gainColor],
          [fetalMonosomyLog2(fetalFraction), lossColor],
        ] as const
      ).forEach(([value, color]) => {
        const y = clampY(value);
        ctx.strokeStyle = color;
        spans.forEach(([x1, x2]) => {
          ctx.beginPath();
          ctx.moveTo(x1, y);
          ctx.lineTo(x2, y);
          ctx.stroke();
        });
      });
      ctx.setLineDash?.([]);
    }

    if (stableChroms.length > 1) {
      ctx.strokeStyle = cssVar('--color-grid');
      ctx.lineWidth = 0.5;
      stableChroms.slice(0, -1).forEach((chrom) => {
        const boundary = (offsets[chrom] ?? 0) + (chromLengths[chrom] ?? 0);
        const x = (boundary / totalLength) * width;
        ctx.beginPath();
        ctx.moveTo(x, 0);
        ctx.lineTo(x, height);
        ctx.stroke();
      });
    }
  }, [
    fetalFraction,
    height,
    layout,
    log2Scale,
    niptScale,
    onLayout,
    segmentsByChr,
    regionEnd,
    regionStart,
    stableChroms,
    displayData,
    valueAxis,
    width,
  ]);

  const handleMouseDown = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (!onRegionSelect || regionStart === undefined || regionEnd === undefined) {
      return;
    }
    dragStart.current = event.nativeEvent.offsetX;
    setDragCurrent(event.nativeEvent.offsetX);
  };

  // The segment under the pointer: the one of its chromosome that spans its position.
  const segmentAt = (offsetX: number): Segment | null => {
    const { offsets, lengths, total } = layoutRef.current;
    let chrom: string | undefined;
    let position: number;
    if (regionStart !== undefined && regionEnd !== undefined && stableChroms.length === 1) {
      chrom = stableChroms[0];
      position = regionStart + (offsetX / width) * (regionEnd - regionStart);
    } else {
      if (total <= 0) return null;
      const genomePos = (offsetX / width) * total;
      chrom = stableChroms.find((name) => {
        const start = offsets[name] ?? 0;
        return genomePos >= start && genomePos < start + (lengths[name] ?? 0);
      });
      if (chrom === undefined) return null;
      position = genomePos - (offsets[chrom] ?? 0);
    }
    return (
      (segmentsByChr[normalizeChrom(chrom)] ?? []).find(
        (segment) => segment.start <= position && segment.end >= position,
      ) ?? null
    );
  };

  const handleMouseMove = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (dragStart.current === null) {
      const segment = segmentAt(event.nativeEvent.offsetX);
      setHover(segment ? { x: event.clientX, y: event.clientY, segment } : null);
      return;
    }
    setDragCurrent(event.nativeEvent.offsetX);
  };

  const handleMouseUp = (event: React.MouseEvent<HTMLCanvasElement>) => {
    if (
      !onRegionSelect ||
      regionStart === undefined ||
      regionEnd === undefined ||
      dragStart.current === null
    ) {
      dragStart.current = null;
      setDragCurrent(null);
      return;
    }

    const startX = dragStart.current;
    const endX = event.nativeEvent.offsetX;
    const x1 = Math.min(startX, endX);
    const x2 = Math.max(startX, endX);
    dragStart.current = null;
    setDragCurrent(null);

    if (Math.abs(x2 - x1) < 5) {
      return;
    }

    const newStart = regionStart + (x1 / width) * (regionEnd - regionStart);
    const newEnd = regionStart + (x2 / width) * (regionEnd - regionStart);
    onRegionSelect(Math.floor(newStart), Math.floor(newEnd));
  };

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

  const rectStyle = useMemo(() => {
    if (dragStart.current === null || dragCurrent === null) {
      return { display: 'none' } as React.CSSProperties;
    }

    const x1 = Math.min(dragStart.current, dragCurrent);
    const widthRect = Math.abs(dragCurrent - dragStart.current);
    return {
      position: 'absolute',
      left: x1,
      top: 0,
      width: widthRect,
      height: '100%',
      border: `1px dashed ${cssVar('--color-coverage-border')}`,
      background: 'transparent',
      pointerEvents: 'none',
    } as React.CSSProperties;
  }, [dragCurrent]);

  // The gain/loss colouring thresholds are shown on the chart, and marked when they are
  // this browser's own: they live in browser storage, so the same data could otherwise
  // be coloured differently on two workstations without anyone seeing why.
  const upperThreshold = getCoverageUpperThreshold();
  const lowerThreshold = getCoverageLowerThreshold();
  const customThresholds = hasCustomCoverageThresholds();
  const thresholdLegend = `gain > ${upperThreshold >= 0 ? '+' : ''}${upperThreshold} · loss < ${lowerThreshold} (log2)`;
  // The name also says, as every other chart's does, when the chart failed to load, is
  // loading or has nothing to show; it named only the thresholds, so a failed chart read
  // as a drawn one.
  const coverageState = isError
    ? 'failed to load'
    : loading
      ? 'loading'
      : hasData === false
        ? 'no data'
        : null;
  // A depth axis says its range; values of unknown kind say they have none.
  const scaleLegend =
    valueAxis === null
      ? null
      : scale === 'read_depth'
        ? valueAxis.count
          ? `read depth · axis 0–${formatAxisValue(valueAxis.max)}×`
          : 'read depth'
        : valueAxis.count
          ? `values of unknown kind (${formatAxisValue(valueAxis.low)}–${formatAxisValue(valueAxis.high)}) · no axis`
          : 'values of unknown kind · no axis';
  const stateSuffix = coverageState ? `: ${coverageState}` : '';
  const niptLegend = niptScale
    ? `NIPT axis ±${NIPT_AXIS_RANGE} · segments by ccnv's call` +
      (fetalFraction !== null
        ? ` · dashed: fetal trisomy / monosomy at FF ${formatPercent(fetalFraction)}`
        : ' · no fetal fraction to draw the expected lines at')
    : null;
  const chartLabel =
    niptLegend !== null
      ? `Maternal plasma log2 ratio${stateSuffix}; ${niptLegend}`
      : valueAxis === null
      ? `Coverage log2 ratio${stateSuffix}; ${thresholdLegend}` +
        `${customThresholds ? ', custom thresholds set in this browser' : ''}`
      : scale === 'read_depth'
        ? `Coverage read depth${stateSuffix}; ${scaleLegend}`
        : `Coverage of unknown kind${stateSuffix}; drawn on its own range, without an axis`;

  return (
    <div style={{ position: 'relative', width, height }}>
      <canvas
        ref={canvasRef}
        width={width}
        height={height}
        role="img"
        aria-label={chartLabel}
        data-audit-id="coverage-segments-chart"
        data-audit-label="Coverage chart"
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={() => setHover(null)}
        onClick={handleClick}
      />
      {hover && (
        <VizTooltip x={hover.x} y={hover.y}>
          <div>
            {`chr${hover.segment.chr}:${hover.segment.start.toLocaleString('en-US')}–${hover.segment.end.toLocaleString('en-US')}`}
            {` (${formatSpan(hover.segment.end - hover.segment.start)})`}
          </div>
          <div>{`log2 ratio ${Number(hover.segment.value.toPrecision(3))}`}</div>
          {segmentDetailLines(hover.segment.details).map((line) => (
            <div key={line}>{line}</div>
          ))}
        </VizTooltip>
      )}
      {loading && <VizLoadingOverlay message="Loading coverage" />}
      {isError && <VizErrorOverlay what="coverage" onRetry={() => void refetch()} />}
      {!loading && !isError && hasData === false && (
        <div className="viz-empty-overlay">No coverage data in this region</div>
      )}
      {niptLegend !== null ? (
        <div
          className="viz-threshold-legend"
          title={
            "A maternal plasma's log2 ratios on an axis of their own, each segment in the colour of ccnv's call (gain, loss, or discordant with the fetal fraction); the dashed lines are where a fetal trisomy and monosomy lie at the plasma's fetal fraction."
          }
        >
          {niptLegend}
        </div>
      ) : scaleLegend === null ? (
        <div
          className={`viz-threshold-legend${customThresholds ? ' viz-threshold-legend--custom' : ''}`}
          title={
            customThresholds
              ? 'These colour thresholds were changed in this browser’s settings; other workstations may colour this data differently.'
              : 'Default colour thresholds (Settings → coverage thresholds).'
          }
        >
          {thresholdLegend}
          {customThresholds ? ' · custom (this browser)' : ''}
        </div>
      ) : (
        <div
          className="viz-threshold-legend"
          title={
            scale === 'read_depth'
              ? 'Read depth, on an axis from 0 to just above the 99th percentile of the values shown.'
              : 'What these values are is not recorded: they are drawn on their own range, with no unit.'
          }
        >
          {scaleLegend}
        </div>
      )}
      <div style={rectStyle} />
    </div>
  );
};

export default CoverageSegmentsChart;
