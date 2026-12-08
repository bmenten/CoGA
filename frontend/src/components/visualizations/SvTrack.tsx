import React, { useRef, useEffect, useState, useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import { formatGt, hasAltAllele } from '../../lib/genotypes';
import { formatChromosomeLabel, normalizeChrom } from '../../lib/chromosomes';
import { cssVar } from '../../lib/colors';
import { fetchTrackJson } from '../../lib/trackFetch';
import type { WithoutNulls } from '../../lib/apiTypes';
import type { VariantOut, VariantPage } from '../../lib/apiSchema.generated';
import VizLoadingOverlay from './VizLoadingOverlay';
import VizErrorOverlay from './VizErrorOverlay';
import VizTooltip from './VizTooltip';
import type { GenomeLayout } from './genomeBinLayout';
import {
  SV_TYPE_ORDER,
  describeSvType,
  describeSvTypes,
  svTypeColors,
  svTypeKey,
  svTypeLabel,
  type SvTypeKey,
} from './svTypes';
import { familyTrackKey } from '../../lib/useFamilyRecord';

// The SV list in track mode leaves out every null field (WithoutNulls): an SV that changes no
// copy number comes without `copy_change`.
type Variant = WithoutNulls<VariantOut>;

interface Props {
  /** The family the track belongs to: its query is kept under the family's, so a re-import clears it. */
  familyId: string;
  url: string;
  layout: GenomeLayout | null;
  sampleId: string;
  width?: number;
  height?: number;
}

type VariantType = SvTypeKey;

type PositionedVariant = Variant & {
  x1: number;
  x2: number;
  row: number;
  y1: number;
  y2: number;
  typeKey: VariantType;
};

// The width an SV is drawn at, and hovered over: its span, at least a pixel, and a breakend's
// marker at least three. Most SVs span less than a pixel of the genome-wide track.
const drawnWidth = (item: { x1: number; x2: number; typeKey: VariantType }) =>
  Math.max(item.x2 - item.x1, item.typeKey === 'BND' ? 3 : 1);

const SvTrack: React.FC<Props> = ({
  familyId,
  url,
  layout,
  sampleId,
  width = 800,
  height = 40,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  // Without a layout no SV can be placed yet (the genome overview is still sizing it),
  // and without a URL none is asked for: neither is a finding of no SVs.
  const canRequest = Boolean(layout) && Boolean(url);
  const typeColors = useMemo(() => svTypeColors(), []);

  // React Query caches/dedupes by URL: a layout, sampleId or typeColors change fetches
  // nothing again. The fetch depends on the URL alone; the per-sample filtering is a
  // cheap memo below.
  const { data, isLoading, isError, refetch } = useQuery<{ variants: Variant[]; capped: boolean }>({
    queryKey: familyTrackKey(familyId, 'genome-sv', url),
    enabled: canRequest,
    staleTime: Infinity,
    queryFn: async ({ signal }) => {
      // Through the shared client (token + session handling); a failure fails the track
      // instead of reading as "no SVs".
      const payload = await fetchTrackJson<WithoutNulls<VariantPage>>(url, { signal });
      return {
        variants: payload?.variants || [],
        // Past the backend's candidate cap the list stops part-way through the genome;
        // drawn, the last chromosomes would look free of SVs.
        capped: Boolean(payload?.total_is_estimated),
      };
    },
  });
  const tooManyVariants = Boolean(data?.capped);
  const variants = useMemo(
    () =>
      // Every type is drawn, in its row or in the OTHER row.
      (tooManyVariants ? [] : data?.variants ?? [])
        .map((v) => ({ ...v, genotypes: v.genotypes?.filter((g) => g.sample === sampleId) }))
        .filter((v) => v.genotypes && v.genotypes.length > 0 && hasAltAllele(v.genotypes[0].gt)),
    [data?.variants, tooManyVariants, sampleId],
  );
  const loading = isLoading && canRequest;

  const rowHeight = useMemo(() => height / SV_TYPE_ORDER.length, [height]);

  const items = useMemo<PositionedVariant[]>(() => {
    if (!layout) return [];
    return variants
      .map((v) => {
        const typeKey = svTypeKey(v.type, v.copy_change);
        const row = SV_TYPE_ORDER.indexOf(typeKey);
        // The layout names a chromosome as normalizeChrom does (`1`, `X`, `MT`); an SV comes under
        // its VCF's name, with or without `chr`: `M` or `chrM` for the mitochondrion (mito_sv). The
        // genome overview lays out no mitochondrion, so such an SV is not drawn there.
        const offset = layout.offsets[normalizeChrom(v.chr)];
        if (offset === undefined) return null;
        const x1 = ((offset + v.start) / layout.total) * width;
        const x2 = ((offset + v.end) / layout.total) * width;
        const y1 = row * rowHeight + 2;
        const y2 = (row + 1) * rowHeight - 2;
        return { ...v, x1, x2, row, y1, y2, typeKey };
      })
      .filter(Boolean) as PositionedVariant[];
  }, [variants, layout, width, rowHeight]);

  // The chart's accessible name: what it shows now. A failure or a load is said
  // as such, never as zero SVs.
  const typeSummary = useMemo(() => describeSvTypes(items), [items]);
  const chartState = isError
    ? 'failed to load'
    : loading || !layout
      ? 'loading'
      : !url
        ? 'no SV data for this sample'
        : tooManyVariants
          ? 'too many to display; open a chromosome'
          : items.length === 0
            ? 'none'
            : typeSummary;
  const chartLabel = `Structural variants of ${sampleId} in view: ${chartState}`;

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    ctx.clearRect(0, 0, width, height);

    // Hoisted out of the per-row / per-variant loops: cssVar() runs
    // getComputedStyle (a style flush), so resolve each colour once per draw.
    const defaultColor = cssVar('--color-variant-default');
    const mutedColor = cssVar('--color-text-muted');
    const whiteColor = cssVar('--color-white');

    SV_TYPE_ORDER.forEach((typeKey, index) => {
      const rowTop = index * rowHeight;
      const rowFill = typeColors[typeKey] || defaultColor;
      ctx.globalAlpha = 0.06;
      ctx.fillStyle = rowFill;
      ctx.fillRect(0, rowTop + 1, width, Math.max(rowHeight - 2, 1));
      ctx.globalAlpha = 1;
      ctx.fillStyle = mutedColor;
      ctx.font = '10px var(--font-sans, sans-serif)';
      ctx.textBaseline = 'top';
      ctx.fillText(svTypeLabel(typeKey), 4, rowTop + 3);
    });

    items.forEach((v) => {
      const color = typeColors[v.typeKey] || defaultColor;
      const itemHeight = Math.max(v.y2 - v.y1, 2);
      const itemWidth = drawnWidth(v);
      const isInv = v.typeKey === 'INV';
      if (v.typeKey === 'INS') {
        ctx.beginPath();
        ctx.strokeStyle = color;
        ctx.lineWidth = 2;
        ctx.moveTo(v.x1, v.y1);
        ctx.lineTo(v.x1, v.y2);
        ctx.stroke();
      } else if (v.typeKey === 'BND') {
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.moveTo(v.x1, v.y1 + itemHeight / 2);
        ctx.lineTo(v.x1 + itemWidth, v.y1);
        ctx.lineTo(v.x1 + itemWidth, v.y2);
        ctx.closePath();
        ctx.fill();
      } else {
        ctx.globalAlpha = 0.82;
        ctx.fillStyle = isInv ? whiteColor : color;
        ctx.fillRect(v.x1, v.y1, itemWidth, itemHeight);
        ctx.globalAlpha = 1;
        if (isInv) {
          ctx.strokeStyle = color;
          ctx.lineWidth = 2;
          ctx.strokeRect(v.x1, v.y1, itemWidth, itemHeight);
        }
      }
    });
  }, [height, items, rowHeight, typeColors, width]);

  const [tooltip, setTooltip] = useState<{
    x: number;
    y: number;
    variant: PositionedVariant;
  }>();

  const handlePointerMove = (event: React.MouseEvent<HTMLCanvasElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = event.clientX - bounds.left;
    const y = event.clientY - bounds.top;
    const hovered = [...items].reverse().find((item) => {
      if (y < item.y1 || y > item.y2) {
        return false;
      }
      if (item.typeKey === 'INS') {
        return Math.abs(x - item.x1) <= 3;
      }
      return x >= item.x1 && x <= item.x1 + drawnWidth(item);
    });
    if (!hovered) {
      setTooltip(undefined);
      return;
    }
    setTooltip({ x: event.clientX, y: event.clientY, variant: hovered });
  };

  return (
    <div className="relative" style={{ width, height }}>
      <canvas
        ref={canvasRef}
        width={width}
        height={height}
        role="img"
        aria-label={chartLabel}
        onMouseMove={handlePointerMove}
        onMouseLeave={() => setTooltip(undefined)}
      />
      {loading && <VizLoadingOverlay message="Loading SVs" />}
      {isError && <VizErrorOverlay what="structural variants" onRetry={() => void refetch()} />}
      {canRequest && !loading && !isError && items.length === 0 && (
        <div className="viz-empty-overlay">
          {tooManyVariants
            ? 'Too many SVs to display genome-wide. Open a chromosome to see them.'
            : 'no SVs for this region / sample'}
        </div>
      )}
      {tooltip && (
        <VizTooltip x={tooltip.x} y={tooltip.y}>
          {/* The chromosome as the viewer names it, however the SV is stored: `chr1`, not `1`. */}
          <div>{`${formatChromosomeLabel(tooltip.variant.chr)}:${tooltip.variant.start}-${tooltip.variant.end} ${describeSvType(
            tooltip.variant.type,
            tooltip.variant.copy_change,
          )}${tooltip.variant.source ? ` [${tooltip.variant.source}]` : ''}`}</div>
          {tooltip.variant.genotypes?.map((g) => (
            <div key={g.sample}>{`${g.sample}: ${formatGt(g.gt)}${g.cn != null ? ` CN:${g.cn}` : ''}`}</div>
          ))}
        </VizTooltip>
      )}
    </div>
  );
};

export default SvTrack;
