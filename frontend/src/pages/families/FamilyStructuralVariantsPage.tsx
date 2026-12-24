import { analysisQuery, withAnalysisParam } from '../../lib/familyAnalyses';
import AnalysisSelect from './AnalysisSelect';
import React, { useId, useMemo, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router';
import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '../../lib/api';
import { usePanels } from '../../lib/panels';
import { panelsRequestedToRead } from '../../lib/requestedPanels';
import { getErrorMessage } from '../../lib/errorMessage';
import FamilyCaseHeader, { FamilyFact } from './FamilyCaseHeader';
import FilterCollapseToggle from './FilterCollapseToggle';
import RequestedPanelButtons from './RequestedPanelButtons';
import { formatResolvedReferenceLabel, useFamilyReference } from '../../lib/reference';
import PageState from '../../components/PageState';
import FamilyLoadFailure from '../../components/FamilyLoadFailure';
import GeneNameNotes from '../../components/GeneNameNotes';
import QueryFailure from '../../components/QueryFailure';
import AnnotationProvenanceSummary from './AnnotationProvenanceSummary';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import { MarkSearch } from './MarkedSearchPanels';
import { suggestedSearchName } from './markedSearches';
import StructuralVariantFilterForm from './StructuralVariantFilterForm';
import StructuralVariantResults from './StructuralVariantResults';
import VariantResultsLoading from './VariantResultsLoading';
import {
  STRUCTURAL_VARIANT_PAGE_SIZE,
  buildStructuralPresetPayload,
  deserializeStructuralPresetFilters,
  resolveStructuralSampleFiltersFromPreset,
  structuralLocationProblem,
  useStructuralVariantSearchState,
  withProjectId,
  type StructuralVariant,
  type StructuralVariantFilterPreset,
  type StructuralVariantPage,
  type StructuralVariantReview,
  type StructuralVariantReviewSavePayload
} from './structuralVariantSearch';
import { addableTagDefinitions } from './smallVariantTags';
import { useFamilyReviewTags, quickTagTogglePayload, searchReadsReviews, useVariantReviewMutation } from './smallVariantReview';
import { apiPath, raw } from '../../lib/apiPath';
import { routePath } from '../../lib/routePath';
import { useFamilyRecord } from '../../lib/useFamilyRecord';

// A review is the analysis's the page reads, of a family with several analyses with structural
// variants (`structuralVariantAnalysisOf`).
const buildStructuralVariantReviewPath = (familyId: string, variantId: string, analysis: string | null): string =>
  apiPath`/families/${familyId}/structural-variants/${variantId}/review${raw(analysisQuery(analysis))}`;

const updateStructuralVariantPageReview = (
  page: StructuralVariantPage | undefined,
  variantId: string,
  review: StructuralVariantReview | null,
): StructuralVariantPage | undefined => {
  if (!page || !Array.isArray(page.variants)) return page;
  return {
    ...page,
    variants: page.variants.map((variant) =>
      variant.id === variantId ? { ...variant, review } : variant,
    ),
  };
};

const FamilyStructuralVariantsPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const preferredProjectId = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );

  // The family record holds what the header warns of: an import that left the family
  // incomplete, and (through its project) an assembly outside the validated scope.
  const {
    data: familyData,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);

  const {
    data: panels = [],
    isLoading: panelsLoading,
    isError: panelsFailed,
    error: panelsError,
    refetch: refetchPanels,
  } = usePanels();
  const mendeliomePanelId = useMemo(
    () => panels.find((panel) => panel.source === 'mendeliome')?.id,
    [panels],
  );
  // The default search reads the first panel requested for the analysis, else the generated
  // Mendeliome panel.
  const requestedPanels = useMemo(
    () => panelsRequestedToRead(familyData, 'structural_variants', location.search),
    [familyData, location.search],
  );

  const {
    activeFilterChips,
    activeFilterCount,
    applyPanel,
    applyPreset,
    applySavedPreset,
    draftFilters,
    draftLocationProblem,
    filters,
    goToPage,
    handleGtToggle,
    handleReset,
    handleSampleFieldChange,
    handleSearch,
    linkSearch,
    listedAnalysis,
    orderedMembers,
    page,
    removeActiveFilterChip,
    requestQueryString,
    analyses,
    analysis,
    selectAnalysis,
    setDraftFilterValue,
    sampleDraftFilters,
    sampleFilters,
    sort,
    sortBy,
    toggleDraftFilterListValue,
  } = useStructuralVariantSearchState({
    family: familyData,
    locationSearch: location.search,
    navigate,
    openingPanelId: requestedPanels[0]?.panel_id ?? mendeliomePanelId,
    mendeliomePanelId,
    panelsLoaded: !panelsLoading,
  });
  const [workspaceFeedback, setWorkspaceFeedback] = useState<{
    type: 'error' | 'success';
    message: string;
  } | null>(null);
  // Collapse the whole filter panel to give the variant table more room.
  const [filtersCollapsed, setFiltersCollapsed] = useState(false);
  const filterPanelId = useId();

  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    assemblyVersion,
    projectId,
    isLoading: referenceLoading,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(
    familyData?.projects as string[] | undefined,
    preferredProjectId,
  );
  // The page waits for the reference (below), so it is never shown as loading here.
  // As every family page's header names it: the assembly and its version.
  const referenceLabel = formatResolvedReferenceLabel(
    { assemblyName, isError: referenceFailed },
    'Not linked',
  );

  const { data: presets = [] } = useQuery<StructuralVariantFilterPreset[]>({
    queryKey: ['family', familyId, 'structural-variant-filter-presets'],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/structural-variant-filter-presets`);
      return res.data as StructuralVariantFilterPreset[];
    },
  });

  const { data: tags = [] } = useFamilyReviewTags(familyId, projectId, Boolean(familyId));

  // The list and its total are read in the page's project, as the export is: the project
  // picks the assembly, so a family of projects on two assemblies answered the list 400
  // where the export worked. They wait for the family and its reference, which the
  // page waits for before it shows them anyway, so the search runs once, in that project.
  const projectKnown = Boolean(familyData) && !referenceLoading;
  const listQueryString = useMemo(() => withProjectId(requestQueryString, projectId), [requestQueryString, projectId]);
  const totalQueryString = useMemo(
    () =>
      withProjectId(withAnalysisParam(new URLSearchParams({ page: '1', page_size: '1' }), analysis).toString(), projectId),
    [projectId, analysis],
  );

  const { data, isLoading, isFetching, isPlaceholderData, isError, error, refetch } = useQuery<StructuralVariantPage>({
    queryKey: ['family', familyId, 'structural-variants', listQueryString],
    enabled: projectKnown,
    queryFn: async ({ signal }) => {
      // A location from the URL that reads as neither a gene nor a region fails the
      // search: sent on, it would be searched as a gene name and read as no SVs.
      const locationProblem = structuralLocationProblem(filters);
      if (locationProblem) throw new Error(locationProblem);
      const res = await api.get(apiPath`/families/${familyId}/structural-variants?${raw(listQueryString)}`, { signal });
      return res.data as StructuralVariantPage;
    },
    // Keep the previous page's results on screen while the next page/filter loads
    // so pagination and filter changes don't unmount and remount the whole page.
    placeholderData: keepPreviousData,
  });

  const { data: allData, isError: allDataFailed } = useQuery<{ total: number }>({
    queryKey: ['family', familyId, 'structural-variants', 'total', projectId || null, analysis],
    enabled: projectKnown,
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/structural-variants?${raw(totalQueryString)}`);
      return { total: res.data.total };
    },
  });

  const filteredTotal = data?.total ?? 0;
  // A capped read counts only what it read: a lower bound, marked as one.
  const filteredTotalLabel = `${filteredTotal.toLocaleString()}${data?.total_is_estimated ? '+' : ''}`;
  // A failed total is unknown, not the filtered count.
  const overallTotal = allDataFailed ? null : (allData?.total ?? filteredTotal);
  const totalPages = Math.max(1, Math.ceil(filteredTotal / STRUCTURAL_VARIANT_PAGE_SIZE));

  const savePresetMutation = useMutation({
    mutationFn: async (payload: { name: string; description?: string; scope: 'family' | 'global' }) => {
      if (!familyId) throw new Error('Family id is required');
      const res = await api.post(apiPath`/families/${familyId}/structural-variant-filter-presets`, {
        ...payload,
        ...buildStructuralPresetPayload({
          filters,
          members: orderedMembers,
          sampleFilters,
        }),
      });
      return res.data as StructuralVariantFilterPreset;
    },
    onSuccess: async () => {
      setWorkspaceFeedback({ type: 'success', message: 'Saved search updated.' });
      await queryClient.invalidateQueries({
        queryKey: ['family', familyId, 'structural-variant-filter-presets'],
      });
    },
    onError: (error) => {
      setWorkspaceFeedback({
        type: 'error',
        message: getErrorMessage(error, 'Unable to save this search preset'),
      });
    },
  });

  // Delete one of the user's saved searches: this family's, or a reusable one, which goes from
  // every family.
  const deletePresetMutation = useMutation({
    mutationFn: async (preset: StructuralVariantFilterPreset) => {
      if (!familyId) throw new Error('Family id is required');
      await api.delete(apiPath`/families/${familyId}/structural-variant-filter-presets/${preset.id}`);
    },
    onSuccess: async () => {
      setWorkspaceFeedback({ type: 'success', message: 'Saved search deleted.' });
      await queryClient.invalidateQueries({
        queryKey: ['family', familyId, 'structural-variant-filter-presets'],
      });
    },
    onError: (error) => {
      setWorkspaceFeedback({
        type: 'error',
        message: getErrorMessage(error, 'Unable to delete this saved search'),
      });
    },
  });

  const reviewMutation = useVariantReviewMutation<
    StructuralVariant,
    StructuralVariantPage,
    StructuralVariantReviewSavePayload
  >({
    queryKey: ['family', familyId, 'structural-variants'],
    summaryKey: ['family', familyId, 'structural-variant-review-summary'],
    reviewPath: familyId ? (variant) => buildStructuralVariantReviewPath(familyId, variant.id, analysis) : null,
    projectId,
    updatePage: updateStructuralVariantPageReview,
    readsReviews: () => searchReadsReviews(listQueryString),
    // An SV review has no compound-het pair.
    compoundHet: false,
    onSaved: () => {
      setWorkspaceFeedback({ type: 'success', message: 'Variant review saved.' });
    },
    onFailed: (error) => {
      setWorkspaceFeedback({
        type: 'error',
        message: getErrorMessage(error, 'Unable to save the variant review'),
      });
    },
  });

  // Without the family it is not known whether its import is complete, nor whether its
  // assembly is validated: the SVs are not shown without those warnings.
  if (familyFailed) {
    return (
      <FamilyLoadFailure
        kicker="Structural variants"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
      />
    );
  }

  // Nor are they shown before the family and its reference are in, the header with them.
  if (!familyData || (familyData.projects?.length && referenceLoading) || (isLoading && !data)) {
    return (
      <PageState
        loading
        kicker="Structural variants"
        title="Loading structural variants"
        message="Preparing the structural variant table, summaries, and filters."
      />
    );
  }

  return (
    <div className="page-shell analysis-shell">
      <FamilyCaseHeader
        assemblyScope={{
          name: assemblyName,
          validated: assemblyValidated,
          unavailable: referenceFailed,
          onRetry: retryReference,
        }}
        kicker="Structural variants"
        familyId={familyId ?? ''}
        family={familyData}
        projectId={projectId}
        assemblyLabel={referenceLabel}
        current="structural-variants"
        className="variant-workbench-card"
        actions={<AnalysisSelect analyses={analyses} analysis={analysis} onChange={selectAnalysis} />}
        facts={
          <>
            {/* A failed search counts nothing: its count is unknown, not 0. */}
            <FamilyFact label="Showing" value={isError ? '—' : filteredTotalLabel} />
            <FamilyFact label="All variants" value={overallTotal ?? '—'} />
            <FamilyFact label="Active filters" value={activeFilterCount} />
            <FamilyFact label="Tag library" value={addableTagDefinitions(tags).length} />
            {isFetching ? <FamilyFact label="Updating…" /> : null}
          </>
        }
        views={
          <>
            <GenomeWorkspaceLink
              to={routePath`/families/${familyId}/genome${raw(linkSearch)}${raw(projectId ? `${linkSearch ? '&' : '?'}project_id=${encodeURIComponent(projectId)}` : '')}`}
              className="family-module-link family-module-link--view hover:no-underline"
              label="Open the genome overview"
            >
              Genome
            </GenomeWorkspaceLink>
            <GenomeWorkspaceLink
              to={routePath`/families/${familyId}/circos${raw(linkSearch)}${raw(projectId ? `${linkSearch ? '&' : '?'}project_id=${encodeURIComponent(projectId)}` : '')}`}
              className="family-module-link family-module-link--view hover:no-underline"
              label="Open the Circos view"
            >
              Circos
            </GenomeWorkspaceLink>
          </>
        }
        footer={
          <>
        <RequestedPanelButtons
          requested={requestedPanels}
          mendeliomePanelId={mendeliomePanelId}
          applied={filters.panel_id}
          onApply={applyPanel}
        />
        <FilterCollapseToggle
          collapsed={filtersCollapsed}
          controls={filterPanelId}
          onToggle={() => setFiltersCollapsed((current) => !current)}
        />
        <div id={filterPanelId} hidden={filtersCollapsed}>
        <StructuralVariantFilterForm
          activeFilterChips={activeFilterChips}
          applyPreset={applyPreset}
          applySavedPreset={applySavedPreset}
          deletingPreset={deletePresetMutation.isPending}
          draftFilters={draftFilters}
          draftLocationProblem={draftLocationProblem}
          feedback={workspaceFeedback}
          handleGtToggle={handleGtToggle}
          handleReset={handleReset}
          handleSampleFieldChange={handleSampleFieldChange}
          handleSearch={handleSearch}
          orderedMembers={orderedMembers}
          onDeletePreset={async (preset) => {
            await deletePresetMutation.mutateAsync(preset);
          }}
          onSaveCurrentPreset={async (payload) => {
            await savePresetMutation.mutateAsync(payload);
          }}
          panels={panels}
          presets={presets}
          removeActiveFilterChip={removeActiveFilterChip}
          sampleDraftFilters={sampleDraftFilters}
          savingPreset={savePresetMutation.isPending}
          setDraftFilterValue={setDraftFilterValue}
          tags={tags}
          toggleDraftFilterListValue={toggleDraftFilterListValue}
        />
        </div>
          </>
        }
      />

      {panelsFailed ? (
        <QueryFailure
          what="the gene panel list"
          error={panelsError}
          onRetry={() => void refetchPanels()}
          consequence="Panels cannot be chosen, and the default Mendeliome scope is not applied."
        />
      ) : null}

      <GeneNameNotes notes={data?.gene_name_notes} />

      {data?.known_cnvs_unavailable ? (
        <p className="status-note status-note--warning" role="alert">
          The known CNV syndromes could not be kept: CoGA holds no known CNV regions for this
          assembly. One above the maximum population AF or number of other families is left out,
          as any common SV is.
        </p>
      ) : null}

      <MarkSearch
        familyId={familyId ?? ''}
        analysis={analysis}
        projectId={projectId}
        kind="structural_variants"
        query={listQueryString}
        suggestName={() =>
          suggestedSearchName(
            { filters, sampleFilters },
            presets.map((preset) => ({
              label: preset.name,
              search: {
                filters: deserializeStructuralPresetFilters(preset.filters),
                sampleFilters: resolveStructuralSampleFiltersFromPreset(preset, orderedMembers),
              },
            })),
            panels,
          )
        }
        searchFailed={isError}
        readOnly={Boolean(familyData.read_only)}
      />

      {data?.sv_second_hit_unavailable ? (
        <p className="status-note status-note--warning" role="alert">
          The second hits could not be read: no SV here names one, and the ranking counts none. Look for the
          gene in the Small Variants tab.
        </p>
      ) : null}

      <div className="variant-results-region">
        {/* A new search covers the previous results; the same search run again does not. */}
        {isFetching && isPlaceholderData ? (
          <VariantResultsLoading
            title="Loading variants"
            message="Applying your filters to this family’s structural-variant calls."
          />
        ) : null}
        {/* A failed search is said as such, never as an empty table, a family without
            SVs. */}
        {isError ? (
          <QueryFailure what="the structural variants" error={error} onRetry={() => void refetch()} />
        ) : (
        <div
          className={isFetching && isPlaceholderData ? 'variant-results-fetching' : undefined}
          aria-busy={isFetching}
        >
      <StructuralVariantResults
        familyId={familyId}
        speciesName={speciesName}
        assemblyName={assemblyName}
        assemblyVersion={assemblyVersion}
        candidateCap={data}
        rankedBy={data?.ranked_by ?? null}
        filteredTotal={filteredTotal}
        filteredTotalIsEstimated={Boolean(data?.total_is_estimated)}
        linkSearch={linkSearch}
        listedAnalysis={listedAnalysis}
        listSort={{ sort, onSort: sortBy }}
        members={orderedMembers}
        onPageChange={goToPage}
        overallTotal={overallTotal}
        page={page}
        projectId={projectId}
        readOnly={Boolean(familyData?.read_only)}
        reviewIsPending={reviewMutation.isPending}
        reviewError={
          reviewMutation.isError
            ? getErrorMessage(reviewMutation.error, 'Unable to save the variant review')
            : null
        }
        tags={tags}
        totalPages={totalPages}
        variants={data?.variants || []}
        onToggleReviewTag={async (variant, tagKey) => {
          await reviewMutation.mutateAsync({ variant, payload: quickTagTogglePayload(variant.review, tagKey) });
        }}
        onOpenReview={() => reviewMutation.reset()}
        onSaveReview={async (variant, payload) => {
          await reviewMutation.mutateAsync({ variant, payload });
        }}
      />
        </div>
        )}
      </div>
      {familyId ? <AnnotationProvenanceSummary familyId={familyId} modality="sv" /> : null}
    </div>
  );
};

export default FamilyStructuralVariantsPage;
