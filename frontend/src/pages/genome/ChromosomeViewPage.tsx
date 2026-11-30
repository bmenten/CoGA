import { structuralVariantAnalysisOf, variantAnalysisOf } from '../../lib/familyAnalyses';
import React, { useEffect, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router';
import { keepPreviousData, useQuery } from '@tanstack/react-query';
import api from '../../lib/api';
import { phaseCorrectionsFromMetadata } from '../../lib/haplotypePhaseCorrections';
import type { ApiFamilyRecord, ApiFamilyRegionOfInterest } from '../../lib/apiTypes';
import type { CcnvTrackSummaryOut, ChromosomeOut, FamilyTrackAvailabilityOut } from '../../lib/apiSchema.generated';
import PageState from '../../components/PageState';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import { sortFamilyMembersProbandFirst } from '../../lib/familyMembers';
import { getChromosomeWindow } from '../../lib/settings';
import { parseExplicitSampleFilterMap } from '../../lib/sampleFilterState';
import {
  getAdaptiveTrackWindow,
  getApcadPointLimit,
  getTrackBinLimit,
  getTrackSegmentLimit,
} from '../../lib/trackSampling';
import { useFamilyReference } from '../../lib/reference';
import ChromosomeViewSidebar, {
  type ChromosomeTrackKey,
  type ChromosomeTrackVisibility,
} from './ChromosomeViewSidebar';
import ChromosomeViewWorkspace from './ChromosomeViewWorkspace';
import { formatChromosomeLabel, normalizeChrom } from '../../lib/chromosomes';
import { roiOnAssembly, searchWithResolvedProject, useTrackWidth } from './viewerShared';
import { apiPath, raw } from '../../lib/apiPath';
import { isSmallVariantListPage } from '../families/smallVariantResultUtils';
import { routePath } from '../../lib/routePath';

type ChromInfo = Pick<ChromosomeOut, 'chr' | 'size'>;

const getRoiViewWindow = (roi: ApiFamilyRegionOfInterest, chromSize?: number): { start: number; end: number } => {
  const span = Math.max(roi.end - roi.start, 1);
  const padding = Math.max(Math.round(span * 0.1), 5_000);
  const start = Math.max(0, roi.start - padding);
  const unclampedEnd = Math.max(roi.end + padding, start + 1);
  const end = chromSize ? Math.min(chromSize, unclampedEnd) : unclampedEnd;
  return { start, end: Math.max(end, start + 1) };
};

const clampRegionWindow = (start: number, end: number, chromSize: number): { start: number; end: number } => {
  if (chromSize <= 1) {
    return { start: 0, end: chromSize };
  }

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

const TRACK_LABELS: Record<ChromosomeTrackKey, string> = {
  coverage: 'Coverage',
  apcad: 'APCAD',
  variants: 'SVs',
  smallVariants: 'Small variants',
  haplotypes: 'Haplotypes',
  phasedMarkers: 'Phased markers',
  parentalOrigin: 'Parental origin (aneuploidy)',
  repeatExpansions: 'Repeat expansions',
};

const ChromosomeViewPage: React.FC = () => {
  const { familyId, chrom: chromParam } = useParams<{
    familyId: string;
    chrom: string;
  }>();
  const navigate = useNavigate();
  const location = useLocation();

  const { data, isLoading, isError, error, refetch } = useQuery<
    Pick<ApiFamilyRecord, 'family_id' | 'members' | 'projects' | 'roi' | 'metadata'> &
      Partial<Pick<ApiFamilyRecord, 'package_source_changes'>>
  >({
    queryKey: ['family', familyId],
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}`);
      return response.data as Pick<ApiFamilyRecord, 'family_id' | 'members' | 'projects' | 'roi' | 'metadata'> &
      Partial<Pick<ApiFamilyRecord, 'package_source_changes'>>;
    },
  });

  const orderedMembers = useMemo(() => sortFamilyMembersProbandFirst(data?.members || []), [data?.members]);

  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [trackVisibility, setTrackVisibility] = useState<ChromosomeTrackVisibility>({
    coverage: true,
    apcad: true,
    variants: true,
    smallVariants: true,
    haplotypes: true,
    phasedMarkers: true,
    repeatExpansions: true,
    // Only for an aneuploid chromosome: the analyst turns it on.
    parentalOrigin: false,
  });
  const chrom = normalizeChrom(chromParam || '1');
  const [region, setRegion] = useState<{ start: number; end: number }>({
    start: 0,
    end: 0,
  });
  const [trackAreaRef, trackWidth] = useTrackWidth();

  const win = useMemo(() => getChromosomeWindow(), []);
  const regionSpan = Math.max(region.end - region.start, 1);
  const detailWindow = useMemo(
    () => getAdaptiveTrackWindow(regionSpan, trackWidth, win),
    [regionSpan, trackWidth, win],
  );
  const binLimit = useMemo(() => getTrackBinLimit(trackWidth), [trackWidth]);
  const apcadPointLimit = useMemo(() => getApcadPointLimit(trackWidth), [trackWidth]);
  const segmentLimit = useMemo(() => getTrackSegmentLimit(trackWidth), [trackWidth]);

  const sampleFilterMap = useMemo(() => {
    const params = new URLSearchParams(location.search);
    return parseExplicitSampleFilterMap(params);
  }, [location.search]);
  const searchParams = useMemo(() => new URLSearchParams(location.search), [location.search]);
  // Stable by *content*: every region/chromosome navigation rebuilds location.search
  // (and thus searchParams), but the explicit ?sample= set rarely changes. Keying on
  // the joined values keeps the same array reference across those navigations, so the
  // selection-seeding effect below does not re-run and re-select samples the user has
  // unselected.
  const sampleFilterKey = useMemo(() => searchParams.getAll('sample').join('\n'), [searchParams]);
  const sampleFilters = useMemo(
    () => (sampleFilterKey ? sampleFilterKey.split('\n') : []),
    [sampleFilterKey],
  );

  const variantFilters = useMemo(() => {
    const params = new URLSearchParams(location.search);
    params.delete('start');
    params.delete('end');
    params.delete('chr');
    params.delete('chrom');
    params.delete('chromosome');
    params.delete('project_id');
    params.delete('sample');
    params.delete('sample_filter');
    const filters: Record<string, string> = Object.create(null);
    params.forEach((value, key) => {
      filters[key] = value;
    });
    return filters;
  }, [location.search]);

  const projectIdParam = new URLSearchParams(location.search).get('project_id') || undefined;
  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    assemblyId,
    projectId: resolvedProjectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(data?.projects as string[] | undefined, projectIdParam);
  const resolvedSearch = useMemo(
    () => searchWithResolvedProject(location.search, resolvedProjectId),
    [location.search, resolvedProjectId],
  );
  const backSearch = useMemo(() => {
    const params = new URLSearchParams(resolvedSearch);
    params.delete('start');
    params.delete('end');
    return params.toString();
  }, [resolvedSearch]);

  // Back to the list the view was opened from: `origin` names a small-variant list's page (the
  // family small-variant page or the monogenic NIPT page); without one, the structural-variant
  // page.
  const backDest = useMemo(() => {
    const origin = new URLSearchParams(location.search).get('origin');
    const list = isSmallVariantListPage(origin) ? origin : 'structural-variants';
    return routePath`/families/${familyId}/${list}${raw(backSearch ? `?${backSearch}` : '')}`;
  }, [backSearch, familyId, location.search]);

  const genomeViewHref = useMemo(
    () => routePath`/families/${familyId}/genome${raw(backSearch ? `?${backSearch}` : '')}`,
    [backSearch, familyId],
  );

  const igvHref = useMemo(() => {
    const chrLabel = formatChromosomeLabel(chrom);
    const start1 = Math.max(1, region.start);
    const end1 = Math.max(start1, region.end || start1 + 1);
    const locus = `${chrLabel}:${start1}-${end1}`;
    const base = routePath`/families/${familyId}/igv?locus=${locus}`;
    const backPath = `${location.pathname}${resolvedSearch ? `?${resolvedSearch}` : ''}`;
    const withProject = resolvedProjectId ? `${base}&project_id=${resolvedProjectId}` : base;
    return `${withProject}&back_path=${encodeURIComponent(backPath)}`;
  }, [chrom, familyId, location.pathname, region.end, region.start, resolvedProjectId, resolvedSearch]);

  const {
    data: chromInfo,
    isLoading: chromInfoLoading,
    isError: chromInfoFailed,
    error: chromInfoError,
    refetch: refetchChromInfo,
  } = useQuery<ChromInfo>({
    queryKey: ['chrom-info', assemblyName, chrom],
    queryFn: async () => {
      const response = await api.get(apiPath`/chromosomes/${assemblyName}/${chrom}`);
      return response.data as ChromosomeOut;
    },
    enabled: Boolean(assemblyName),
  });

  useEffect(() => {
    if (!chromInfo) return;

    const params = new URLSearchParams(location.search);
    const startParam = params.get('start');
    const endParam = params.get('end');

    let nextStart = 0;
    let nextEnd = chromInfo.size;

    if (startParam || endParam) {
      const parsedStart = startParam ? Number(startParam) : 0;
      const parsedEnd = endParam ? Number(endParam) : 0;
      nextStart = Number.isFinite(parsedStart) ? Math.max(0, parsedStart) : 0;
      nextEnd = Number.isFinite(parsedEnd) ? parsedEnd : 0;
      nextEnd = Math.min(chromInfo.size, nextEnd === 0 ? chromInfo.size : nextEnd);
      if (nextEnd < nextStart) nextEnd = nextStart;
    }

    setRegion((current) =>
      current.start === nextStart && current.end === nextEnd ? current : { start: nextStart, end: nextEnd },
    );
  }, [chromInfo, location.search]);

  useEffect(() => {
    if (!orderedMembers.length) return;
    const initial: Record<string, boolean> = {};
    orderedMembers.forEach((member) => {
      initial[member.sample_id] = sampleFilters.length === 0 || sampleFilters.includes(member.sample_id);
    });
    setSelected(initial);
  }, [orderedMembers, sampleFilters]);

  const availabilitySearch = useMemo(() => {
    const params = new URLSearchParams({
      chrom,
      start: String(region.start),
      end: String(region.end),
      include_small_variants: 'true',
    });
    if (resolvedProjectId) params.set('project_id', resolvedProjectId);
    Object.entries(variantFilters).forEach(([key, value]) => params.append(key, value));
    Object.values(sampleFilterMap).forEach((entry) => params.append('sample_filter', entry));
    return params.toString();
  }, [
    chrom,
    resolvedProjectId,
    region.end,
    region.start,
    sampleFilterMap,
    variantFilters,
  ]);

  const {
    data: availabilityData,
    isLoading: availabilityLoading,
    isFetching: availabilityFetching,
    isError: availabilityFailed,
    error: availabilityError,
    refetch: refetchAvailability,
  } = useQuery<FamilyTrackAvailabilityOut>({
    queryKey: ['family', familyId, 'track-availability', availabilitySearch],
    queryFn: async () => {
      const response = await api.get(apiPath`/families/${familyId}/track-availability?${raw(availabilitySearch)}`);
      return response.data as FamilyTrackAvailabilityOut;
    },
    enabled: !!familyId && !!data && region.end > region.start,
    placeholderData: keepPreviousData,
  });

  const availability = useMemo(
    () =>
      Object.fromEntries(
        Object.entries(availabilityData?.samples || {}).map(([sampleId, entry]) => [
          sampleId,
          {
            coverage: entry.coverage,
            coverageSources: entry.coverage_sources ?? [],
            coverageNormalizations: entry.coverage_normalizations ?? {},
            coverageContents: entry.coverage_contents ?? {},
            ccnv: entry.ccnv ?? null,
            apcad: entry.apcad,
            apcadSources: entry.apcad_sources ?? [],
            apcadPcf: !!entry.apcad_pcf,
            apcadSegregation: !!entry.apcad_segregation,
            variants: entry.variants,
            smallVariants: entry.small_variants,
            haplotypes: entry.haplotypes,
            repeatExpansions: entry.repeat_expansions,
          },
        ]),
      ) as Record<
        string,
        {
          coverage: boolean;
          coverageSources: string[];
          coverageNormalizations: Record<string, string[]>;
          coverageContents: Record<string, string>;
          ccnv: CcnvTrackSummaryOut | null;
          apcad: boolean;
          apcadSources: string[];
          apcadPcf: boolean;
          apcadSegregation: boolean;
          variants: boolean;
          smallVariants: boolean;
          haplotypes: boolean;
          repeatExpansions: boolean;
        }
      >,
    [availabilityData],
  );

  const availableTracks = useMemo(() => {
    const tracks = new Set<ChromosomeTrackKey>();
    orderedMembers.forEach((member) => {
      const entry = availability[member.sample_id];
      if (!entry) return;
      if (entry.coverage) tracks.add('coverage');
      if (entry.apcad || entry.apcadPcf) tracks.add('apcad');
      if (entry.variants) tracks.add('variants');
      if (entry.smallVariants) tracks.add('smallVariants');
      if (entry.haplotypes) {
        tracks.add('haplotypes');
        // Per-marker parent-of-origin derives from the same phased trio data.
        tracks.add('phasedMarkers');
      }
      if (entry.repeatExpansions) tracks.add('repeatExpansions');
      if (entry.apcadSegregation) tracks.add('parentalOrigin');
    });
    return Array.from(tracks);
  }, [availability, orderedMembers]);

  const navigateToChromosomeRegion = (
    nextChrom: string,
    nextRegion?: { start: number; end: number },
    replace = false,
  ) => {
    if (!familyId) return;
    const params = new URLSearchParams(resolvedSearch);
    if (nextRegion) {
      params.set('start', String(nextRegion.start));
      params.set('end', String(nextRegion.end));
    } else {
      params.delete('start');
      params.delete('end');
    }
    const search = params.toString();
    navigate(
      {
        pathname: routePath`/families/${familyId}/chromosome/${nextChrom}`,
        search: search ? `?${search}` : '',
      },
      { replace },
    );
  };

  const setClampedRegion = (start: number, end: number) => {
    if (!chromInfo?.size) return;
    const nextRegion = clampRegionWindow(start, end, chromInfo.size);
    setRegion(nextRegion);
    navigateToChromosomeRegion(chrom, nextRegion, true);
  };

  const handlePan = (direction: -1 | 1) => {
    if (!chromInfo?.size || region.end <= region.start) return;
    const span = Math.max(region.end - region.start, 1);
    const shift = Math.max(Math.round(span * 0.25), 1);
    setClampedRegion(region.start + direction * shift, region.end + direction * shift);
  };

  const handleZoom = (factor: number) => {
    if (!chromInfo?.size || region.end <= region.start) return;
    const span = Math.max(region.end - region.start, 1);
    const targetSpan = Math.max(Math.round(span * factor), 1);
    const center = region.start + span / 2;
    setClampedRegion(center - targetSpan / 2, center + targetSpan / 2);
  };

  const visibleRoi = useMemo(() => roiOnAssembly(data?.roi, assemblyId), [assemblyId, data?.roi]);
  const phaseCorrections = useMemo(
    () => phaseCorrectionsFromMetadata(data?.metadata as Record<string, unknown> | undefined),
    [data?.metadata],
  );
  const inheritanceModel = (data?.metadata?.pgt as { inheritance_model?: string | null } | undefined)
    ?.inheritance_model;

  const chromosomeRoiRange = useMemo(() => {
    if (!visibleRoi || !chromInfo?.size) return null;
    if (normalizeChrom(visibleRoi.chr) !== normalizeChrom(chrom)) return null;
    return {
      startX: (visibleRoi.start / chromInfo.size) * trackWidth,
      endX: (visibleRoi.end / chromInfo.size) * trackWidth,
    };
  }, [chrom, chromInfo?.size, trackWidth, visibleRoi]);

  const regionRoiRange = useMemo(() => {
    if (!visibleRoi || region.end <= region.start) return null;
    if (normalizeChrom(visibleRoi.chr) !== normalizeChrom(chrom)) return null;
    const clippedStart = Math.max(visibleRoi.start, region.start);
    const clippedEnd = Math.min(visibleRoi.end, region.end);
    if (clippedEnd < region.start || clippedStart > region.end || clippedEnd < clippedStart) {
      return null;
    }
    return {
      startX: ((clippedStart - region.start) / (region.end - region.start)) * trackWidth,
      endX: ((clippedEnd - region.start) / (region.end - region.start)) * trackWidth,
    };
  }, [chrom, region.end, region.start, trackWidth, visibleRoi]);

  const handleRoiZoom = () => {
    if (!visibleRoi || !familyId) return;
    const roiChrom = normalizeChrom(visibleRoi.chr);
    const { start, end } = getRoiViewWindow(
      visibleRoi,
      roiChrom === normalizeChrom(chrom) ? chromInfo?.size : undefined,
    );
    setRegion({ start, end });
    navigateToChromosomeRegion(roiChrom, { start, end });
  };

  if (isLoading || (data?.projects?.length && referenceLoading)) {
    return (
      <PageState
        loading
        kicker="Visualization"
        title="Loading chromosome view"
        message="Preparing the chromosome workspace, tracks and filters."
      />
    );
  }

  if (isError) {
    return (
      <FamilyLoadFailure
        kicker="Visualization"
        what="Family"
        error={error}
        notFoundMessage="This chromosome view could not resolve the requested family."
        onRetry={() => void refetch()}
      />
    );
  }

  if (!data) {
    return (
      <PageState
        kicker="Visualization"
        title="Family not found"
        message="This chromosome view could not resolve the requested family."
      />
    );
  }

  // The project catalogue failed: the reference is unknown, not missing.
  if (referenceFailed) {
    return (
      <PageState
        kicker="Visualization"
        title="Reference could not be loaded"
        message="The family's project, and with it the reference assembly, could not be loaded. The chromosome view needs it to draw the tracks."
        action={
          <button type="button" className="button-secondary" onClick={retryReference}>
            Retry
          </button>
        }
      />
    );
  }

  if (!assemblyName) {
    return (
      <PageState
        kicker="Visualization"
        title="Reference not linked"
        message="This chromosome view requires a family-linked project assembly."
      />
    );
  }

  const selectedInitialized = orderedMembers.every((member) =>
    Object.prototype.hasOwnProperty.call(selected, member.sample_id),
  );
  const visibleMembers = orderedMembers.filter((member) => selected[member.sample_id]);
  const membersWithData = visibleMembers.filter((member) => {
    const entry = availability[member.sample_id];
    return (
      entry?.coverage ||
      entry?.apcad ||
      entry?.apcadPcf ||
      entry?.variants ||
      entry?.smallVariants ||
      entry?.haplotypes ||
      entry?.repeatExpansions
    );
  });
  // Without the chromosome's length there is no region to wait for: the failure is said
  // in place of the tracks, not as a load that never ends.
  const availabilityPending =
    visibleMembers.length > 0 &&
    !chromInfoFailed &&
    (chromInfoLoading ||
      region.end <= region.start ||
      availabilityLoading ||
      (!availabilityData && availabilityFetching));
  const showViewerLoading = !selectedInitialized || availabilityPending;

  return (
    <div className="page-shell analysis-grid analysis-grid--viewer">
      <ChromosomeViewSidebar
        members={orderedMembers}
        selected={selected}
        availableTracks={availableTracks}
        trackVisibility={trackVisibility}
        trackLabels={TRACK_LABELS}
        onToggleSample={(sampleId) =>
          setSelected((current) => ({
            ...current,
            [sampleId]: !current[sampleId],
          }))
        }
        onToggleTrack={(track) =>
          setTrackVisibility((current) => ({
            ...current,
            [track]: !current[track],
          }))
        }
      />
      <ChromosomeViewWorkspace
        trackAreaRef={trackAreaRef}
        familyId={familyId || data.family_id}
        variantAnalysis={variantAnalysisOf(data.metadata, location.search)}
        structuralAnalysis={structuralVariantAnalysisOf(data.metadata, location.search)}
        familyDisplayId={data.family_id}
        chrom={chrom}
        speciesName={speciesName}
        assembly={assemblyName}
        assemblyId={assemblyId}
        assemblyValidated={assemblyValidated}
        familyMetadata={data.metadata}
        familyPackageSourceChanges={data.package_source_changes}
        projectId={resolvedProjectId}
        region={region}
        trackWidth={trackWidth}
        backDest={backDest}
        genomeViewHref={genomeViewHref}
        igvHref={igvHref}
        chromInfoSize={chromInfo?.size}
        visibleRoi={visibleRoi}
        inheritanceModel={inheritanceModel}
        phaseCorrections={phaseCorrections}
        chromosomeRoiRange={chromosomeRoiRange}
        regionRoiRange={regionRoiRange}
        onChromChange={(nextChrom) => {
          navigateToChromosomeRegion(nextChrom);
          setRegion({ start: 0, end: 0 });
        }}
        onRegionStartChange={(value) => {
          const nextRegion = { start: value, end: region.end };
          setRegion(nextRegion);
          navigateToChromosomeRegion(chrom, nextRegion, true);
        }}
        onRegionEndChange={(value) => {
          const nextRegion = { start: region.start, end: value };
          setRegion(nextRegion);
          navigateToChromosomeRegion(chrom, nextRegion, true);
        }}
        onResetRange={() => {
          if (!chromInfo) return;
          setRegion({ start: 0, end: chromInfo.size });
          navigateToChromosomeRegion(chrom, undefined, true);
        }}
        onPan={handlePan}
        onZoom={handleZoom}
        onRegionSelect={(start, end) => {
          const nextRegion = { start, end };
          setRegion(nextRegion);
          navigateToChromosomeRegion(chrom, nextRegion, true);
        }}
        onRoiZoom={handleRoiZoom}
        onJumpToRegion={(nextChrom, nextRegion) => {
          setRegion(nextRegion);
          navigateToChromosomeRegion(nextChrom, nextRegion);
        }}
        familyMembers={orderedMembers}
        visibleMembers={visibleMembers}
        membersWithData={membersWithData}
        availability={availability}
        trackVisibility={trackVisibility}
        variantFilters={variantFilters}
        sampleFilterMap={sampleFilterMap}
        detailWindow={detailWindow}
        binLimit={binLimit}
        apcadPointLimit={apcadPointLimit}
        segmentLimit={segmentLimit}
        showViewerLoading={showViewerLoading}
        tracksFailure={
          chromInfoFailed
            ? {
                what: `the length of ${formatChromosomeLabel(chrom)}`,
                error: chromInfoError,
                retry: () => void refetchChromInfo(),
              }
            : availabilityFailed
              ? {
                  what: 'which tracks each sample has',
                  error: availabilityError,
                  retry: () => void refetchAvailability(),
                }
              : null
        }
      />
    </div>
  );
};

export default ChromosomeViewPage;
