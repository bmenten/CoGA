import React, { useEffect, useMemo, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { cssVar } from '../../lib/colors';
import { fetchTrackJson } from '../../lib/trackFetch';
import type { HaplotypeResponse, HaplotypeSegment } from '../../lib/apiSchema.generated';
import {
  drawHaplotypeRiskLane,
  haplotypeLaneColor,
  haplotypeRiskPattern,
  readHaplotypePalette,
} from '../../lib/haplotypeCanvas';
import { BLOCKS_OUTDATED_WARNING, segregationStateLabel } from '../../lib/embryoSegregation';
import {
  defaultDiseaseHaplotypeModel,
  diseaseHaplotypeKindForLane,
  getRenderableHaplotypeLanes,
  inferDiseaseHaplotypes,
  interpretSampleHaplotypeRisk,
  normalizeHaplotypeChrom,
  resolveHaplotypeInheritanceModel,
  type HaplotypeMemberLike,
  type HaplotypeRiskRegion,
  type HaplotypeRiskState,
} from '../../lib/haplotypeRisk';
import VizLoadingOverlay from './VizLoadingOverlay';
import VizErrorOverlay from './VizErrorOverlay';
import type { GenomeLayout } from './genomeBinLayout';
import { NUCLEAR_CHROMOSOMES, formatChromosomeLabel, normalizeChrom } from '../../lib/chromosomes';
import { isDeletedHaplotype } from '../../lib/phasedMarkers';
import { familyTrackKey } from '../../lib/useFamilyRecord';

// Stable fallback for the optional familyMembers prop. An inline `= []` default
// is a fresh array every render, which would defeat the memos that depend on it.
const EMPTY_MEMBERS: HaplotypeMemberLike[] = [];

// A block with its chromosome: a segment the batch serves without one is on its URL's
// chromosome. `hap1_lineage`/`hap2_lineage` are the pedigree-aware colour class per lane (see
// getHaplotypeLaneSignature), `hemizygous_in_males` a block a male has one copy of (chrX outside
// the PARs, see HaplotypeSegmentLike).
type Segment = HaplotypeSegment & { chr: string };

interface GenomeHaplotypes {
  segments: Record<string, Segment[]>;
  // A source's blocks are outdated: no risk state is read from them.
  outdated: boolean;
}

const NO_HAPLOTYPES: GenomeHaplotypes = { segments: {}, outdated: false };

interface Props {
  /** The family the track belongs to: its query is kept under the family's, so a re-import clears it. */
  familyId: string;
  urls: string[];
  sampleId: string;
  role: string;
  affected: boolean;
  sex?: string | null;
  carrierStatus?: boolean | null;
  carrierType?: string | null;
  highlightRiskHaplotype?: boolean;
  layout: (GenomeLayout & { chroms: string[] }) | null;
  width?: number;
  height?: number;
  disorder?: 'dominant' | 'recessive';
  inheritanceModel?: string | null;
  familyMembers?: HaplotypeMemberLike[];
  riskRegion?: HaplotypeRiskRegion | null;
  chroms?: string[];
  /** The PGT analysis leaves this embryo uncalled: its markers at the ROI mix both of a
   * parent's homologs, which its blocks cannot show (pgt_embryo_qc.py). The warning the family
   * page gives; the track then reads no risk state from the blocks either. */
  mixedHomologsWarning?: string | null;
}

const GenomeHaplotypeTrack: React.FC<Props> = ({
  familyId,
  urls,
  sampleId,
  role,
  affected,
  sex,
  carrierStatus = false,
  carrierType,
  highlightRiskHaplotype,
  layout,
  width = 800,
  height = 40,
  disorder = 'dominant',
  inheritanceModel,
  familyMembers = EMPTY_MEMBERS,
  mixedHomologsWarning = null,
  riskRegion,
  chroms = NUCLEAR_CHROMOSOMES,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const {
    data: haplotypes = NO_HAPLOTYPES,
    isLoading,
    isError,
    refetch,
  } = useQuery<GenomeHaplotypes>({
    queryKey: familyTrackKey(familyId, 'genome-haplotypes', urls.join(','), chroms.join(',')),
    queryFn: async ({ signal }) => {
      if (!layout) return NO_HAPLOTYPES;
      // Every source must load: a disease-haplotype model and a risk state built from the
      // sources that did load would rest on partial data. Any failure fails the query, which
      // is never cached as data.
      const responses = await Promise.all(
        urls.map((u) => fetchTrackJson<HaplotypeResponse>(u, { signal })),
      );
      const map: Record<string, Segment[]> = {};
      responses.forEach((j, idx) => {
        if (!j) return;
        (j.samples || []).forEach((s) => {
          const arr = map[s.sample] || [];
          (s.segments || []).forEach((seg) => {
            const chrom = seg.chr || chroms[idx];
            if (!chrom) return;
            arr.push({ ...seg, chr: chrom });
          });
          map[s.sample] = arr;
        });
      });
      // Blocks built for another pedigree or other sexes than the family's.
      return { segments: map, outdated: responses.some((j) => j?.blocks_outdated === true) };
    },
    enabled: !!layout && urls.length > 0,
    staleTime: Infinity,
  });

  const segmentMap = haplotypes.segments;
  const blocksOutdated = haplotypes.outdated;
  const segments = useMemo(() => segmentMap[sampleId] || [], [segmentMap, sampleId]);
  // Shared once-per-segmentMap projection reused by both diseaseModel and riskState.
  const samplesArray = useMemo(
    () =>
      Object.entries(segmentMap).map(([sample, sampleSegments]) => ({
        sample,
        segments: sampleSegments,
      })),
    [segmentMap],
  );
  const effectiveInheritanceModel = inheritanceModel || (disorder === 'recessive' ? 'AR' : 'AD');
  const currentMember: HaplotypeMemberLike = useMemo(
    () => ({
      sample_id: sampleId,
      role,
      affected,
      sex,
      carrier_status: carrierStatus ? 'carrier' : 'unknown',
      carrier_type: carrierType,
    }),
    [affected, carrierStatus, carrierType, role, sampleId, sex],
  );
  const membersForRisk = useMemo(
    () => (familyMembers.length > 0 ? familyMembers : [currentMember]),
    [familyMembers, currentMember],
  );
  // The disease haplotype is inferred at a locus, the ROI. Without one there is none to
  // assess, and the track shows no risk state for a disorder whose locus it does not know.
  // An ROI without a chromosome cannot be placed on the genome either.
  const analysisRegion = riskRegion?.chr ? riskRegion : null;
  const riskEnabled =
    highlightRiskHaplotype ?? membersForRisk.some((member) => member.affected || member.carrier_status === 'carrier');
  const diseaseModel = useMemo(
    () =>
      // Outdated blocks resolve no disease haplotype: the family page calls no embryo from them.
      riskEnabled && analysisRegion && !blocksOutdated
        ? inferDiseaseHaplotypes({
            samples: samplesArray,
            members: membersForRisk,
            inheritanceModel: resolveHaplotypeInheritanceModel(effectiveInheritanceModel, membersForRisk),
            region: analysisRegion,
          })
        : defaultDiseaseHaplotypeModel(effectiveInheritanceModel),
    [analysisRegion, blocksOutdated, effectiveInheritanceModel, membersForRisk, riskEnabled, samplesArray],
  );

  useEffect(() => {
    if (isLoading) return;
    if (!layout || !canvasRef.current) return;
    if (isError) {
      const errorCtx = canvasRef.current.getContext('2d');
      errorCtx?.clearRect(0, 0, canvasRef.current.width, canvasRef.current.height);
      return;
    }
    const ctx = canvasRef.current.getContext('2d');
    if (!ctx) return;

    canvasRef.current.width = width;
    canvasRef.current.height = height;
    ctx.clearRect(0, 0, width, height);

    const palette = readHaplotypePalette();

    const half = height / 2;

    const recombXs: number[] = [];
    const prevByChr: Record<string, Segment> = {};
    // A signature is a parent of origin and a homolog label, and the labels are defined per
    // chromosome: found at the ROI, it means nothing on another chromosome, where it would
    // match unrelated homologs and draw them as the risk haplotype.
    const riskChrom = analysisRegion ? normalizeHaplotypeChrom(analysisRegion.chr) : null;

    segments.forEach((seg) => {
      const chr = seg.chr;
      // The layout names a chromosome as normalizeChrom does (`1`, `X`); a block comes under its
      // stored name, which need not be that one (`x`, `chrX`).
      const offset = layout.offsets[normalizeChrom(chr)];
      if (offset === undefined) return;
      const x1 = ((offset + seg.start) / layout.total) * width;
      const x2 = ((offset + seg.end) / layout.total) * width;
      const w = Math.max(x2 - x1, 1);
      const prev = prevByChr[chr];
      if (prev && (seg.ps !== prev.ps || seg.hap1 !== prev.hap1 || seg.hap2 !== prev.hap2)) {
        recombXs.push(x1);
      }
      prevByChr[chr] = seg;
      const lanes = getRenderableHaplotypeLanes(currentMember, seg, chr);
      lanes.forEach((lane) => {
        const riskKind =
          riskChrom !== null && normalizeHaplotypeChrom(chr) === riskChrom
            ? diseaseHaplotypeKindForLane(diseaseModel, currentMember, seg, lane, chr)
            : null;
        const isSingleLane = lanes.length === 1;
        const y = isSingleLane ? 0 : lane === 'hap1' ? 0 : half + 1;
        const rectHeight = isSingleLane ? height : half - 1;
        ctx.fillStyle = haplotypeLaneColor(palette, currentMember, seg, lane, seg.chr);
        ctx.fillRect(x1, y, w, rectHeight);
        if (isDeletedHaplotype(seg[lane])) {
          ctx.strokeStyle = palette.deletedStroke;
          ctx.lineWidth = 1;
          ctx.beginPath();
          ctx.moveTo(x1 + 0.75, y + 1);
          ctx.lineTo(x2 - 0.75, y + rectHeight - 1);
          ctx.stroke();
        }
        if (riskKind) {
          drawHaplotypeRiskLane(ctx, x1, y, w, rectHeight, palette.risk[riskKind], {
            pattern: haplotypeRiskPattern(riskKind),
          });
        }
      });
    });

    ctx.strokeStyle = cssVar('--color-axis');
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 2]);
    recombXs.forEach((x) => {
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    });
    ctx.setLineDash([]);
  }, [
    segments,
    role,
    affected,
    sex,
    carrierStatus,
    layout,
    width,
    height,
    currentMember,
    diseaseModel,
    analysisRegion,
    chroms,
    isLoading,
    isError,
  ]);
  const riskState = useMemo<HaplotypeRiskState | null>(
    () =>
      !analysisRegion
        ? null
        : segments.length > 0 && !blocksOutdated && !mixedHomologsWarning
          ? interpretSampleHaplotypeRisk({
              model: diseaseModel,
              samples: samplesArray,
              member: currentMember,
              region: analysisRegion,
            })
          : 'uninformative',
    [segments, blocksOutdated, mixedHomologsWarning, diseaseModel, samplesArray, currentMember, analysisRegion],
  );

  // A failed load has no risk state — not "uninformative", which is a real outcome — and
  // without an ROI none was assessed.
  const shownRiskState = isError ? 'unavailable' : (riskState ?? 'not_assessed');

  // The accessible name: whose haplotypes, where, and the risk state the track's border
  // shows, with the ROI it was assessed at. A load in flight claims no risk state, a
  // failed one says so, and without an ROI none was assessed.
  const trackLabel = (() => {
    const where = chroms.length === 1 ? `on ${formatChromosomeLabel(chroms[0])}` : `across ${chroms.length} chromosomes`;
    const subject = `Haplotypes of ${sampleId} ${where}`;
    if (isError) return `${subject}: failed to load; risk state: unavailable`;
    if (isLoading || !layout) return `${subject}: loading`;
    const shown = `${subject}${segments.length ? '' : ': no data'}`;
    if (!analysisRegion || !riskState) return `${shown}; risk state: not assessed, no region of interest`;
    const riskScope = `${formatChromosomeLabel(String(analysisRegion.chr))}:${analysisRegion.start.toLocaleString()}–${analysisRegion.end.toLocaleString()}`;
    const outdatedNote = blocksOutdated ? `; ${BLOCKS_OUTDATED_WARNING}` : '';
    const mixedNote = mixedHomologsWarning ? `; ${mixedHomologsWarning}` : '';
    return `${shown}; risk state at ${riskScope}: ${segregationStateLabel(riskState).toLowerCase()}${outdatedNote}${mixedNote}`;
  })();

  return (
    <div
      className={`relative haplotype-track haplotype-track--${shownRiskState}`}
      data-risk-state={shownRiskState}
      style={{ width, height }}
    >
      <canvas ref={canvasRef} role="img" aria-label={trackLabel} />
      {isLoading && <VizLoadingOverlay message="Loading haplotypes" />}
      {isError && <VizErrorOverlay what="haplotypes" onRetry={() => void refetch()} />}
      {!isLoading && !isError && layout && segments.length === 0 && (
        <div className="viz-empty-overlay">No haplotype data</div>
      )}
      {!isLoading && !isError && blocksOutdated && (
        <div className="viz-marker-truncated viz-marker-error" role="note" title={BLOCKS_OUTDATED_WARNING}>
          Outdated blocks: no risk state
        </div>
      )}
      {!isLoading && !isError && analysisRegion && mixedHomologsWarning && (
        <div className="viz-marker-truncated viz-marker-error" role="note" title={mixedHomologsWarning}>
          Both homologs of a parent: no risk state
        </div>
      )}
    </div>
  );
};

export default GenomeHaplotypeTrack;
