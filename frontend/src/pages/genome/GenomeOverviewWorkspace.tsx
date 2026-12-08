import React, { useRef, useState } from 'react';
import type { TrackFilters } from '../../lib/trackQuery';
import { Link } from 'react-router';
import type { ApiFamilyMember, ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import {
  apcadAxisMax,
  coverageScale,
  coverageScaleNote,
  coverageTrackLabel,
  orderCoverageSources,
} from '../../lib/coverageSources';
import { cssVar } from '../../lib/colors';
import CoverageSegmentsChart from '../../components/visualizations/CoverageSegmentsChart';
import ApcadChart from '../../components/visualizations/ApcadChart';
import ParentalOriginChart from '../../components/visualizations/ParentalOriginChart';
import SvTrack from '../../components/visualizations/SvTrack';
import GenomeHaplotypeTrack from '../../components/visualizations/GenomeHaplotypeTrack';
import HaplotypeLegend from '../../components/visualizations/HaplotypeLegend';
import GenomeRepeatExpansionTrack from '../../components/visualizations/GenomeRepeatExpansionTrack';
import Ideogram from '../../components/visualizations/Ideogram';
import VizLoadingOverlay from '../../components/visualizations/VizLoadingOverlay';
import QueryFailure from '../../components/QueryFailure';
import FamilyPageBanners from '../../components/FamilyPageBanners';
import type { CcnvTrackSummaryOut, FamilyPackageSourceChangeOut } from '../../lib/apiSchema.generated';
import { resolveHaplotypeInheritanceModel } from '../../lib/haplotypeRisk';
import { formatResolvedReferenceLabel } from '../../lib/reference';
import { formatChromosomeLabel } from '../../lib/chromosomes';
import type { GenomeTrackVisibility } from './GenomeOverviewSidebar';
import CoverageScaleNote from './CoverageScaleNote';
import CcnvTrackNote from './CcnvTrackNote';
import { CCNV_SOURCE } from '../../lib/ccnvTracks';
import ViewerMemberSection from './ViewerMemberSection';
import ViewerTrackBlock, { TrackMeta, type ViewerRoiRange } from './ViewerTrackBlock';
import { formatRoiCoordinates } from './viewerShared';
import { clamp } from '../../lib/number';
import { sourceBase } from '../../lib/pregnancySources';

/** The selected chromosomes laid end to end on one axis, in bp (gaps included). */
export interface Layout {
  offsets: Record<string, number>;
  lengths: Record<string, number>;
  total: number;
  chroms: string[];
}

interface GenomeTrackAvailability {
  coverage: boolean;
  segments: boolean;
  /** The CNV callers with data; each is drawn as its own stacked track. */
  coverageSources: string[];
  /** The transforms each caller's coverage track records. */
  coverageNormalizations: Record<string, string[]>;
  /** What each caller's coverage track holds; decides the axis it is drawn on. */
  coverageContents: Record<string, string>;
  /** A conventional NIPT's plasma: ccnv's results its ccnv track is drawn with. */
  ccnv?: CcnvTrackSummaryOut | null;
  segmentsSources: string[];
  /** Callers on the APCAD track; folded MAF needs a 0-0.5 axis, phased needs 0-1. */
  apcadSources: string[];
  apcad: boolean;
  apcadPcf: boolean;
  /** An embryo's segregation table (nf-cmgg/copgtm), for the parental-origin view. */
  apcadSegregation?: boolean;
  haplotypes: boolean;
  sv: boolean;
  repeatExpansions: boolean;
}

interface GenomeRegionSelection {
  chrom: string;
  start: number;
  end: number;
}

const NO_MIXED_HOMOLOG_EMBRYOS = new Map<string, string>();
const GENOME_PARENTAL_ORIGIN_PANEL_HEIGHT = 110;

interface GenomeOverviewWorkspaceProps {
  familyId: string;
  familyDisplayId: string;
  speciesName?: string;
  assembly: string;
  /** Inside the validated scope; undefined while unknown. */
  assemblyValidated?: boolean;
  /** The family record's metadata, where an import records what it left incomplete. */
  familyMetadata?: unknown;
  /** The family record's `package_source_changes` (FamilyPageBanners). */
  familyPackageSourceChanges?: FamilyPackageSourceChangeOut[];
  projectId?: string;
  trackAreaRef: React.Ref<HTMLElement>;
  backDest: string;
  visibleRoi: ApiFamilyRegionOfInterest | null;
  inheritanceModel?: string | null;
  /** The embryos the PGT analysis leaves uncalled for markers that mix both of a parent's
   * homologs at the ROI, with the family page's warning (`useMixedHomologEmbryos`). */
  mixedHomologEmbryos?: Map<string, string>;
  genomeRoiRange: ViewerRoiRange | null;
  navigateToChromosome: (chrom: string, region?: { start: number; end: number }) => void;
  familyMembers: ApiFamilyMember[];
  visibleMembers: ApiFamilyMember[];
  membersWithData: ApiFamilyMember[];
  trackVisibility: GenomeTrackVisibility;
  availability: Record<string, GenomeTrackAvailability>;
  variantFilters: TrackFilters;
  sampleFilterMap: Record<string, string>;
  urlMaps: {
    /** Built per (sample, caller) — see GenomeOverviewPage for why it is a function. */
    coverageTrackUrls: (
      sampleId: string,
      source: string,
    ) => { coverageUrls: string[]; segmentsUrls: string[] };
    apcad: Record<string, string[]>;
    apcadPcf: Record<string, string[]>;
    apcadSegregation?: Record<string, string[]>;
    haplotypes: Record<string, string[]>;
    sv: Record<string, string>;
  };
  layout: Layout | null;
  trackWidth: number;
  trackHeight: number;
  svTrackHeight: number;
  showViewerLoading: boolean;
  /** A request the tracks need failed: which tracks each sample has, or the
   * chromosome lengths the view is laid out on. The tracks are not mounted, and that
   * is not "no data". `what` names what could not be loaded. */
  tracksFailure?: { what: string; error: unknown; retry: () => void } | null;
}

const MIN_REGION_SELECT_WIDTH_PX = 5;
const GENOME_HAPLOTYPE_TRACK_HEIGHT = 15;

const getGenomePointAtX = (layout: Layout, width: number, x: number): { chrom: string; position: number } | null => {
  if (width <= 0 || layout.total <= 0) return null;
  const genomePosition = clamp((x / width) * layout.total, 0, layout.total);
  for (const chrom of layout.chroms) {
    const offset = layout.offsets[chrom];
    const length = layout.lengths[chrom];
    if (offset === undefined || !length) continue;
    const chromEnd = offset + length;
    const isLastChrom = chrom === layout.chroms[layout.chroms.length - 1];
    if (genomePosition >= offset && (genomePosition < chromEnd || (isLastChrom && genomePosition <= chromEnd))) {
      return {
        chrom,
        position: clamp(genomePosition - offset, 0, length),
      };
    }
  }
  return null;
};

const resolveGenomeRegionSelection = (
  layout: Layout,
  width: number,
  startX: number,
  endX: number,
): GenomeRegionSelection | null => {
  const x1 = Math.min(startX, endX);
  const x2 = Math.max(startX, endX);
  const startPoint = getGenomePointAtX(layout, width, x1);
  const endPoint = getGenomePointAtX(layout, width, x2);
  if (!startPoint || !endPoint || startPoint.chrom !== endPoint.chrom) {
    return null;
  }
  const chromLength = layout.lengths[startPoint.chrom] ?? 0;
  if (chromLength <= 0) return null;
  const start = clamp(Math.floor(Math.min(startPoint.position, endPoint.position)), 0, chromLength - 1);
  const end = clamp(Math.ceil(Math.max(startPoint.position, endPoint.position)), start + 1, chromLength);
  return {
    chrom: startPoint.chrom,
    start,
    end,
  };
};

const GenomeRegionSelectionSurface: React.FC<{
  layout: Layout;
  width: number;
  height: number;
  onSelectRegion: (chrom: string, region: { start: number; end: number }) => void;
  testId?: string;
  children: React.ReactNode;
}> = ({ layout, width, height, onSelectRegion, testId, children }) => {
  const [dragRange, setDragRange] = useState<{
    startX: number;
    currentX: number;
  } | null>(null);
  const suppressClickRef = useRef(false);

  const getLocalX = (event: React.MouseEvent<HTMLDivElement>) => {
    const bounds = event.currentTarget.getBoundingClientRect();
    return clamp(event.clientX - bounds.left, 0, width);
  };

  const handleMouseDown = (event: React.MouseEvent<HTMLDivElement>) => {
    const nextX = getLocalX(event);
    setDragRange({ startX: nextX, currentX: nextX });
  };

  const handleMouseMove = (event: React.MouseEvent<HTMLDivElement>) => {
    const nextX = getLocalX(event);
    setDragRange((current) => (current ? { ...current, currentX: nextX } : current));
  };

  const finishDrag = (endX: number) => {
    setDragRange((current) => {
      if (!current) {
        return null;
      }
      if (Math.abs(endX - current.startX) < MIN_REGION_SELECT_WIDTH_PX) {
        return null;
      }
      suppressClickRef.current = true;
      const selection = resolveGenomeRegionSelection(layout, width, current.startX, endX);
      if (selection) {
        onSelectRegion(selection.chrom, {
          start: selection.start,
          end: selection.end,
        });
      }
      return null;
    });
  };

  return (
    // Drag-to-select is a pointer shortcut. The keyboard route to the same region is the
    // chromosome strip below the tracks: each chromosome opens with Enter.
    // eslint-disable-next-line jsx-a11y/no-static-element-interactions
    <div
      data-testid={testId}
      className="relative"
      style={{ width, height }}
      onMouseDown={handleMouseDown}
      onMouseMove={handleMouseMove}
      onMouseUp={(event) => finishDrag(getLocalX(event))}
      onMouseLeave={() => setDragRange(null)}
      onClickCapture={(event) => {
        if (!suppressClickRef.current) return;
        suppressClickRef.current = false;
        event.preventDefault();
        event.stopPropagation();
      }}
    >
      {children}
      {dragRange && (
        <div
          style={{
            position: 'absolute',
            left: Math.min(dragRange.startX, dragRange.currentX),
            top: 0,
            width: Math.abs(dragRange.currentX - dragRange.startX),
            height: '100%',
            border: `1px dashed ${cssVar('--color-coverage-border')}`,
            background: 'transparent',
            pointerEvents: 'none',
          }}
        />
      )}
    </div>
  );
};

const GenomeOverviewWorkspace: React.FC<GenomeOverviewWorkspaceProps> = ({
  familyId,
  familyDisplayId,
  speciesName,
  assembly,
  assemblyValidated,
  familyMetadata,
  familyPackageSourceChanges,
  projectId,
  trackAreaRef,
  backDest,
  visibleRoi,
  mixedHomologEmbryos = NO_MIXED_HOMOLOG_EMBRYOS,
  inheritanceModel,
  genomeRoiRange,
  navigateToChromosome,
  familyMembers,
  visibleMembers,
  membersWithData,
  trackVisibility,
  availability,
  variantFilters,
  sampleFilterMap,
  urlMaps,
  layout,
  trackWidth,
  trackHeight,
  svTrackHeight,
  showViewerLoading,
  tracksFailure = null,
}) => {
  const roiTitle = visibleRoi ? `ROI: ${visibleRoi.label}` : undefined;
  const referenceLabel = formatResolvedReferenceLabel(
    { speciesName, assemblyName: assembly },
    'Reference not linked',
  );
  const suppressedChromClick = useRef<{ chrom: string; ts: number } | null>(null);
  const hasCarrierSegregation = familyMembers.some((member) => member.carrier_status === 'carrier');
  const resolvedHaplotypeInheritanceModel = resolveHaplotypeInheritanceModel(inheritanceModel, familyMembers);
  const haplotypeDisorder = hasCarrierSegregation ? 'recessive' : 'dominant';
  const highlightRiskHaplotype = familyMembers.some(
    (member) => member.affected || member.carrier_status === 'carrier',
  );

  const handleChromosomeRegionJump = (chrom: string, start: number, end: number) => {
    suppressedChromClick.current = { chrom, ts: Date.now() };
    navigateToChromosome(chrom, { start, end });
  };

  const handleChromosomeClick = (chrom: string) => {
    if (
      suppressedChromClick.current &&
      suppressedChromClick.current.chrom === chrom &&
      Date.now() - suppressedChromClick.current.ts < 500
    ) {
      suppressedChromClick.current = null;
      return;
    }
    suppressedChromClick.current = null;
    navigateToChromosome(chrom);
  };

  return (
    <main className="analysis-main analysis-main--viewer genome-view-main">
      <section className="surface-card page-top-card">
        <div className="page-header">
          <div className="space-y-2">
            <p className="page-kicker">Visualization</p>
            <h1 className="catalog-card-title">Genome overview for family {familyDisplayId}</h1>
            <p className="catalog-card-copy">{referenceLabel}</p>
          </div>
          <Link to={backDest} className="button-secondary hover:no-underline">
            Back to variants
          </Link>
        </div>
        {visibleRoi && (
          <div className="analysis-toolbar mt-5">
            <span className="badge-chip badge-chip--signature">
              ROI {visibleRoi.label} · {formatRoiCoordinates(visibleRoi)}
            </span>
          </div>
        )}
        <FamilyPageBanners
          metadata={familyMetadata}
          packageSourceChanges={familyPackageSourceChanges}
          assemblyScope={{ name: assembly, validated: assemblyValidated }}
        />
      </section>
      <section ref={trackAreaRef} className="surface-card genome-visualization-panel space-y-6">
        <section className="viz-shell">
          {membersWithData.map((member) => (
            <ViewerMemberSection key={member.sample_id} member={member}>
              <div className="overflow-x-auto">
                {trackVisibility.coverage &&
                  // One track per CNV caller. The callers' log2 ratios share one axis
                  // against the sample's own baseline, so a loss sits at the same height
                  // in each and they can be read down the column. A track of read depth
                  // is drawn on a depth axis, and one whose values are of unknown kind
                  // (a coverage BED that does not declare what it holds) on their own
                  // range, without an axis; its head says why.
                  orderCoverageSources(availability[member.sample_id]?.coverageSources).map(
                    (coverageSource, _index, allSources) => {
                      const label = coverageTrackLabel(coverageSource, allSources.length);
                      const content = availability[member.sample_id]?.coverageContents[coverageSource];
                      const scale = coverageScale(content);
                      // A conventional NIPT's plasma: ccnv's track on the NIPT axis.
                      const ccnv =
                        sourceBase(coverageSource) === CCNV_SOURCE ? (availability[member.sample_id]?.ccnv ?? null) : null;
                      const { coverageUrls, segmentsUrls } = urlMaps.coverageTrackUrls(
                        member.sample_id,
                        coverageSource,
                      );
                      return (
                        <ViewerTrackBlock
                          key={`coverage-${coverageSource}`}
                          label={label}
                          meta={
                            ccnv ? (
                              <CcnvTrackNote summary={ccnv} />
                            ) : (
                              <CoverageScaleNote
                                note={coverageScaleNote(
                                  coverageSource,
                                  content,
                                  availability[member.sample_id]?.coverageNormalizations[coverageSource],
                                )}
                              />
                            )
                          }
                          width={trackWidth}
                          frameClassName="mb-2 h-[120px] cursor-pointer"
                          roiRange={genomeRoiRange}
                          roiTitle={roiTitle}
                        >
                          {layout && (
                            <GenomeRegionSelectionSurface
                              layout={layout}
                              width={trackWidth}
                              height={trackHeight}
                              onSelectRegion={navigateToChromosome}
                              testId={`genome-region-select-coverage-${member.sample_id}-${coverageSource}`}
                            >
                              <CoverageSegmentsChart
                                familyId={familyId}
                                coverageUrls={coverageUrls}
                                scale={scale}
                                // Segments are log2 ratios: drawn on the log2-ratio axis only.
                                segmentsUrls={
                                  scale === 'log2_ratio' &&
                                  trackVisibility.segments &&
                                  (availability[member.sample_id]?.segmentsSources || []).includes(
                                    coverageSource,
                                  )
                                    ? segmentsUrls
                                    : undefined
                                }
                                nipt={
                                  sourceBase(coverageSource) === CCNV_SOURCE
                                    ? { fetalFraction: ccnv?.fetal_fraction ?? null }
                                    : undefined
                                }
                                width={trackWidth}
                                height={trackHeight}
                                onChromosomeClick={navigateToChromosome}
                                layout={layout}
                                chroms={layout.chroms}
                              />
                            </GenomeRegionSelectionSurface>
                          )}
                        </ViewerTrackBlock>
                      );
                    },
                  )}
                {trackVisibility.apcad &&
                  (availability[member.sample_id]?.apcad || availability[member.sample_id]?.apcadPcf) && (
                    <ViewerTrackBlock
                      label="APCAD"
                      width={trackWidth}
                      frameClassName="mb-2 h-[120px] cursor-pointer"
                      roiRange={genomeRoiRange}
                      roiTitle={roiTitle}
                    >
                      {layout && (
                        <GenomeRegionSelectionSurface
                          layout={layout}
                          width={trackWidth}
                          height={trackHeight}
                          onSelectRegion={navigateToChromosome}
                          testId={`genome-region-select-apcad-${member.sample_id}`}
                        >
                          <ApcadChart
                            familyId={familyId}
                            sampleId={member.sample_id}
                            maxValue={apcadAxisMax(availability[member.sample_id]?.apcadSources)}
                            apcadUrls={urlMaps.apcad[member.sample_id]}
                            pcfUrls={
                              availability[member.sample_id]?.apcadPcf ? urlMaps.apcadPcf[member.sample_id] : undefined
                            }
                            width={trackWidth}
                            height={trackHeight}
                            onChromosomeClick={navigateToChromosome}
                            layout={layout}
                            chroms={layout.chroms}
                          />
                        </GenomeRegionSelectionSurface>
                      )}
                    </ViewerTrackBlock>
                  )}
                {trackVisibility.parentalOrigin && availability[member.sample_id]?.apcadSegregation && (
                  <ViewerTrackBlock
                    label="Parental origin"
                    width={trackWidth}
                    frameClassName="mb-2 h-auto"
                    roiRange={genomeRoiRange}
                    roiTitle={roiTitle}
                  >
                    {layout && (
                      <ParentalOriginChart
                        familyId={familyId}
                        urls={urlMaps.apcadSegregation?.[member.sample_id] ?? []}
                        sampleId={member.sample_id}
                        chroms={layout.chroms}
                        layout={layout}
                        width={trackWidth}
                        panelHeight={GENOME_PARENTAL_ORIGIN_PANEL_HEIGHT}
                      />
                    )}
                  </ViewerTrackBlock>
                )}
                {trackVisibility.sv && availability[member.sample_id]?.sv && (
                  <ViewerTrackBlock
                    label="SVs"
                    width={trackWidth}
                    meta={
                      <TrackMeta variantFilters={variantFilters} sampleFilter={sampleFilterMap[member.sample_id]} />
                    }
                    frameClassName="mb-2 h-[80px]"
                    roiRange={genomeRoiRange}
                    roiTitle={roiTitle}
                  >
                    {layout && (
                      <GenomeRegionSelectionSurface
                        layout={layout}
                        width={trackWidth}
                        height={svTrackHeight}
                        onSelectRegion={navigateToChromosome}
                        testId={`genome-region-select-sv-${member.sample_id}`}
                      >
                        <SvTrack
                          familyId={familyId}
                          url={urlMaps.sv[member.sample_id]}
                          layout={layout}
                          sampleId={member.sample_id}
                          width={trackWidth}
                          height={svTrackHeight}
                        />
                      </GenomeRegionSelectionSurface>
                    )}
                  </ViewerTrackBlock>
                )}
                {trackVisibility.haplotypes && availability[member.sample_id]?.haplotypes && (
                  <ViewerTrackBlock
                    label="Haplotypes"
                    width={trackWidth}
                    meta={
                      highlightRiskHaplotype ? (
                        <HaplotypeLegend inheritanceModel={resolvedHaplotypeInheritanceModel} />
                      ) : undefined
                    }
                    frameClassName="mb-2 h-[15px]"
                    roiRange={genomeRoiRange}
                    roiTitle={roiTitle}
                  >
                    {layout && (
                      <GenomeRegionSelectionSurface
                        layout={layout}
                        width={trackWidth}
                        height={GENOME_HAPLOTYPE_TRACK_HEIGHT}
                        onSelectRegion={navigateToChromosome}
                        testId={`genome-region-select-haplotype-${member.sample_id}`}
                      >
                        <GenomeHaplotypeTrack
                          familyId={familyId}
                          urls={urlMaps.haplotypes[member.sample_id]}
                          sampleId={member.sample_id}
                          role={member.role}
                          affected={member.affected}
                          sex={member.sex}
                          carrierStatus={member.carrier_status === 'carrier'}
                          carrierType={member.carrier_type}
                          highlightRiskHaplotype={highlightRiskHaplotype}
                          disorder={haplotypeDisorder}
                          inheritanceModel={resolvedHaplotypeInheritanceModel}
                          familyMembers={familyMembers}
                          riskRegion={visibleRoi}
                          mixedHomologsWarning={mixedHomologEmbryos.get(member.sample_id) ?? null}
                          layout={layout}
                          width={trackWidth}
                          height={GENOME_HAPLOTYPE_TRACK_HEIGHT}
                          chroms={layout.chroms}
                        />
                      </GenomeRegionSelectionSurface>
                    )}
                  </ViewerTrackBlock>
                )}
                {trackVisibility.repeatExpansions && availability[member.sample_id]?.repeatExpansions && (
                  <ViewerTrackBlock
                    label="Repeat expansions"
                    width={trackWidth}
                    frameClassName="mb-2 h-[20px]"
                    roiRange={genomeRoiRange}
                    roiTitle={roiTitle}
                  >
                    {layout && (
                      <GenomeRegionSelectionSurface
                        layout={layout}
                        width={trackWidth}
                        height={20}
                        onSelectRegion={navigateToChromosome}
                        testId={`genome-region-select-repeat-${member.sample_id}`}
                      >
                        <GenomeRepeatExpansionTrack
                          familyId={familyId}
                          sampleId={member.sample_id}
                          chroms={layout.chroms}
                          layout={layout}
                          width={trackWidth}
                          height={20}
                          projectId={projectId}
                        />
                      </GenomeRegionSelectionSurface>
                    )}
                  </ViewerTrackBlock>
                )}
              </div>
            </ViewerMemberSection>
          ))}
          {membersWithData.length === 0 && showViewerLoading && (
            <div className="viz-panel">
              <div
                className="viz-frame relative h-[120px]"
                // The tracks' width, but never wider than the panel: the placeholder has no
                // scroller of its own, so a wider frame would push the page into a sideways scroll.
                style={{ width: trackWidth, maxWidth: '100%' }}
              >
                <VizLoadingOverlay message="Loading selected tracks" />
              </div>
            </div>
          )}
          {membersWithData.length === 0 && !showViewerLoading && visibleMembers.length === 0 && (
            <p className="analysis-count">No samples selected</p>
          )}
          {tracksFailure ? (
            <QueryFailure
              what={tracksFailure.what}
              error={tracksFailure.error}
              onRetry={tracksFailure.retry}
              consequence="The samples' tracks are not shown until it loads."
            />
          ) : null}
          {membersWithData.length === 0 &&
            !showViewerLoading &&
            visibleMembers.length > 0 &&
            !tracksFailure && (
            <p className="analysis-count">No data for selected samples</p>
          )}
        </section>
        {layout && (
          <section className="viz-panel overflow-x-auto">
            <ViewerTrackBlock
              label="Chromosomes"
              width={trackWidth}
              frameClassName="pt-6"
              roiRange={genomeRoiRange}
              roiTitle={roiTitle}
            >
              <div className="relative h-[50px]" style={{ width: trackWidth }}>
                {layout.chroms.map((chrom) => {
                  const width = (layout.lengths[chrom] / layout.total) * trackWidth;
                  const left = (layout.offsets[chrom] / layout.total) * trackWidth;
                  // The chromosome's name without its chr, which the narrow slots have no
                  // room for: 1, X. The overview leaves the mitochondrion out.
                  const name = formatChromosomeLabel(chrom).replace(/^chr/, '');
                  return (
                    // A button to the keyboard as well as the pointer.
                    <div
                      key={chrom}
                      className="absolute cursor-pointer genome-overview-chrom"
                      style={{ width, left }}
                      role="button"
                      tabIndex={0}
                      aria-label={`Open chromosome ${name}`}
                      onClick={() => handleChromosomeClick(chrom)}
                      onKeyDown={(event) => {
                        if (event.key !== 'Enter' && event.key !== ' ') return;
                        event.preventDefault();
                        navigateToChromosome(chrom);
                      }}
                    >
                      <Ideogram
                        assembly={assembly}
                        chrom={chrom}
                        width={width}
                        height={20}
                        regionStart={0}
                        regionEnd={layout.lengths[chrom]}
                        onRegionSelect={(start, end) => handleChromosomeRegionJump(chrom, start, end)}
                        showAxis={false}
                        bandResolution="compact"
                        cornerRoundness={0.22}
                        bandFinish="glossy"
                      />
                      <div className="text-xs text-center">{name}</div>
                    </div>
                  );
                })}
              </div>
            </ViewerTrackBlock>
            <p className="analysis-count mt-3">
              Click a chromosome to open it, or drag within one chromosome on any genome track or ideogram to jump into
              a specific region.
            </p>
          </section>
        )}
      </section>
    </main>
  );
};

export default GenomeOverviewWorkspace;
