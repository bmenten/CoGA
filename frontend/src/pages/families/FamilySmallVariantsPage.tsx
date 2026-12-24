import React, { useCallback, useEffect, useId, useMemo, useState } from 'react';
import { Link, useLocation, useNavigate, useParams } from 'react-router';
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
import SmallVariantFilterForm from './SmallVariantFilterForm';
import SmallVariantResults from './SmallVariantResults';
import VariantResultsLoading from './VariantResultsLoading';
import AnalysisSelect from './AnalysisSelect';
import {
  useSmallVariantSearchState,
} from './smallVariantSearch';
import type {
  FamilySmallVariantPage,
  SmallVariant,
  SmallVariantFilterPreset,
  SmallVariantPage,
  SmallVariantReviewSavePayload,
} from './smallVariantTypes';
import {
  addableTagDefinitions,
} from './smallVariantTags';
import {
  inheritanceLeavesVariantsOut,
} from './smallVariantInheritance';
import {
  hasLocationProblems,
  SMALL_VARIANT_PAGE_SIZE,
  smallVariantLocationProblems,
} from './smallVariantFilterState';
import {
  describeUnappliedFilters,
  SMALL_VARIANT_UNSUPPORTED_FILTERS,
  smallVariantAppliesFilterChip,
} from './smallVariantFilterChips';
import {
  BUILT_IN_SMALL_PRESETS,
  buildPresetPayload,
  buildPresetState,
  deserializePresetFilters,
  resolveSampleFiltersFromPreset,
} from './smallVariantPresets';
import { MarkSearch } from './MarkedSearchPanels';
import { suggestedSearchName } from './markedSearches';
import { isFreshOpenSearch } from './useDraftFilterSearch';
import {
  useVariantReviewMutation,
  buildSmallVariantReviewPath,
  useFamilyReviewTags,
  quickTagTogglePayload,
  searchReadsReviews,
  updateSmallVariantPageReview,
} from './smallVariantReview';
import { apiPath, raw } from '../../lib/apiPath';
import { formatVariantTotal } from './smallVariantResultUtils';
import { membersWithoutCallsNote } from './membersWithoutCalls';
import { describeSvSecondHitFilter } from './svSecondHitFilter';
import { carrierCouplePath, isCarrierScreening } from './carrierCouple';
import { useFamilyRecord } from '../../lib/useFamilyRecord';

const formatSummaryCount = (value: number | undefined): string =>
  Math.max(value ?? 0, 0).toLocaleString();

const FamilySmallVariantsPage: React.FC = () => {
  const { familyId } = useParams<{ familyId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const preferredProjectId = useMemo(
    () => new URLSearchParams(location.search).get('project_id') || undefined,
    [location.search],
  );

  const {
    data: family,
    isError: familyFailed,
    error: familyError,
    refetch: refetchFamily,
  } = useFamilyRecord(familyId);

  const {
    speciesName,
    assemblyName,
    assemblyValidated,
    assemblyVersion,
    projectId,
    isError: referenceFailed,
    retry: retryReference,
  } = useFamilyReference(
    family?.projects as string[] | undefined,
    preferredProjectId,
  );
  const variantQueryReady = Boolean(
    familyId && family && (!(family.projects?.length) || projectId),
  );
  const referenceLabel = formatResolvedReferenceLabel(
    { assemblyName, isError: referenceFailed },
    'Not linked',
  );

  const {
    data: panels = [],
    isLoading: panelsLoading,
    isError: panelsFailed,
    error: panelsError,
    refetch: refetchPanels,
  } = usePanels(Boolean(familyId));
  const mendeliomePanelId = useMemo(
    () => panels.find((panel) => panel.source === 'mendeliome')?.id,
    [panels],
  );
  // The default search reads the first panel requested for the analysis, else the generated
  // Mendeliome panel.
  const requestedPanels = useMemo(
    () => panelsRequestedToRead(family, 'small_variants', location.search),
    [family, location.search],
  );
  const openingPanelId = requestedPanels[0]?.panel_id ?? mendeliomePanelId;
  // The panel the Expanded carrier screening preset scopes its screen to: the server's choice, as
  // the Carrier couple page reads it.
  const carrierScreeningPanelId = family?.carrier_panel?.panel_id;

  const {
    activeFilterChips,
    activeFilterCount,
    analyses,
    analysis,
    applyPanel,
    applyPreset,
    applySavedPreset,
    draftFilters,
    draftLocationProblems,
    filters,
    goToPage,
    handleApply,
    handleGtToggle,
    handlePersonScopeChange,
    handleReset,
    handleSampleFieldChange,
    members,
    page,
    removeActiveFilterChip,
    requestQueryString,
    setDraftFilterValue,
    sampleDraftFilters,
    sampleFilters,
    searchReady,
    selectAnalysis,
    sort,
    sortBy,
    toggleDraftFilterListValue,
  } = useSmallVariantSearchState({
    family,
    locationSearch: location.search,
    navigate,
    resolvedProjectId: projectId,
    openingPanelId,
    carrierScreeningPanelId,
    panelsLoaded: !panelsLoading,
  });
  // The list's sort on the server, which its table's headers show and change.
  const listSort = { sort, onSort: sortBy };
  // Chipped (and counted, activeFilterCount): the filters the small-variant list applies. A
  // search saved on the NIPT page, which shares the saved searches, or a link, may carry the NIPT
  // list's own: an inheritance view, which the server refuses, and filters the list does not
  // apply. They are not sent and get no chip: they are named once.
  const appliedFilterChips = useMemo(
    () => activeFilterChips.filter(smallVariantAppliesFilterChip),
    [activeFilterChips],
  );
  const unappliedFiltersNote = useMemo(
    () =>
      describeUnappliedFilters(
        'small-variant list',
        activeFilterChips.filter((chip) => !smallVariantAppliesFilterChip(chip)),
      ),
    [activeFilterChips],
  );
  const [workspaceFeedback, setWorkspaceFeedback] = useState<{
    tone: 'error' | 'success';
    message: string;
  } | null>(null);

  useEffect(() => {
    setWorkspaceFeedback(null);
  }, [familyId]);
  // Collapse the whole filter panel to give the variant cards more room. The form stays
  // mounted while hidden, so what it holds (the loaded preset, open sections) survives.
  const [filtersCollapsed, setFiltersCollapsed] = useState(false);
  const filterPanelId = useId();
  // Opened without a search in the URL, the page loads the Phenotype-priority preset scoped
  // to the opening panel (useSmallVariantSearchState): the form names it as the active
  // filter once that draft is in place.
  const [openedOnDefault] = useState(() => isFreshOpenSearch(location.search));
  const defaultPresetLabel =
    BUILT_IN_SMALL_PRESETS.find((preset) => preset.value === 'phenotype_priority')?.label ??
    'Phenotype priority';
  const openingPanelName = requestedPanels[0]?.name ?? (mendeliomePanelId ? 'Mendeliome' : null);
  const initialPreset = useMemo(
    () =>
      openedOnDefault && searchReady && members.length
        ? {
            value: 'built-in:phenotype_priority',
            label: openingPanelName ? `${defaultPresetLabel}, ${openingPanelName} panel` : defaultPresetLabel,
            overrides: { panel_id: openingPanelId ?? '' },
          }
        : null,
    [openedOnDefault, searchReady, members.length, openingPanelId, openingPanelName, defaultPresetLabel],
  );

  const { data: presets = [] } = useQuery<SmallVariantFilterPreset[]>({
    queryKey: ['family', familyId, 'small-variant-filter-presets'],
    enabled: Boolean(familyId),
    queryFn: async () => {
      const res = await api.get(apiPath`/families/${familyId}/small-variant-filter-presets`);
      return res.data as SmallVariantFilterPreset[];
    },
  });

  const { data: tags = [] } = useFamilyReviewTags(familyId, projectId, variantQueryReady);

  const {
    data,
    isLoading,
    isFetching,
    isPlaceholderData,
    isError,
    error,
    refetch: refetchVariants,
  } = useQuery<SmallVariantPage>({
    queryKey: ['family', familyId, 'small-variants', requestQueryString],
    // The search waits for the filters of the URL, or of the default preset, to be in place,
    // so no unfiltered search of the whole family goes out.
    enabled: variantQueryReady && searchReady,
    queryFn: async ({ signal }) => {
      // A location from the URL that cannot be read fails the search with its reason:
      // sent on, a malformed locus would be searched as a gene name.
      const locationProblems = smallVariantLocationProblems(filters);
      if (hasLocationProblems(locationProblems)) {
        throw new Error([...locationProblems.include, ...locationProblems.exclude].join(' '));
      }
      const res = await api.get(apiPath`/families/${familyId}/small-variants?${raw(requestQueryString)}`, { signal });
      return res.data as FamilySmallVariantPage;
    },
    // Keep the previous page's results on screen while the next page/filter loads
    // so pagination and filter changes don't unmount and remount the whole page.
    placeholderData: keepPreviousData,
  });
  const smallVariantSummary = data?.small_variant_summary ?? null;
  const allVariantTotal =
    data?.unfiltered_total ??
    smallVariantSummary?.total_variants ??
    data?.total ??
    0;
  const allVariantTotalIsEstimated =
    data?.unfiltered_total_is_estimated ??
    false;
  // The members without calls in the callsets the list reads, whose missing calls an inheritance
  // filter reads as reference (the owner's decision of 2026-11-20): a warning over the results
  // while an inheritance mode that leaves variants out is applied, a quieter mention otherwise,
  // and in the Inheritance section what the filter does with them.
  const withoutCallsNote = membersWithoutCallsNote(data?.members_without_calls, {
    analysis,
    inheritanceApplied: inheritanceLeavesVariantsOut(filters.inheritance),
  });
  const inheritanceSectionNote =
    membersWithoutCallsNote(data?.members_without_calls, { analysis, inheritanceApplied: true })?.text ?? null;

  const savePresetMutation = useMutation({
    mutationFn: async (payload: {
      name: string;
      description?: string;
    }) => {
      if (!familyId) {
        throw new Error('Family id is required');
      }
      const res = await api.post(apiPath`/families/${familyId}/small-variant-filter-presets`, {
        ...payload,
        ...buildPresetPayload({
          filters,
          members,
          sampleFilters,
        }),
      });
      return res.data as SmallVariantFilterPreset;
    },
    onSuccess: async () => {
      setWorkspaceFeedback({
        tone: 'success',
        message: 'Saved search updated.',
      });
      await queryClient.invalidateQueries({
        queryKey: ['family', familyId, 'small-variant-filter-presets'],
      });
    },
    onError: (error) => {
      setWorkspaceFeedback({
        tone: 'error',
        message: getErrorMessage(error, 'Unable to save this search preset'),
      });
    },
  });

  const reviewMutation = useVariantReviewMutation<SmallVariant, SmallVariantPage, SmallVariantReviewSavePayload>({
    queryKey: ['family', familyId, 'small-variants'],
    summaryKey: ['family', familyId, 'small-variant-review-summary'],
    reviewPath: familyId ? (variant) => buildSmallVariantReviewPath(familyId, variant.id, analysis) : null,
    projectId,
    updatePage: updateSmallVariantPageReview,
    // The list is searched again when its filters read reviews: a tag or note can add or drop
    // a variant there.
    readsReviews: () => searchReadsReviews(requestQueryString),
    onSaved: () => {
      setWorkspaceFeedback({
        tone: 'success',
        message: 'Variant review saved.',
      });
    },
    onFailed: (error) => {
      setWorkspaceFeedback({
        tone: 'error',
        message: getErrorMessage(error, 'Unable to save the variant review'),
      });
    },
  });

  // Stable, so the memoised cards are not rendered again by a render of the page.
  const { mutateAsync: saveReview, reset: resetReview } = reviewMutation;
  const toggleReviewTag = useCallback(
    async (variant: SmallVariant, tagKey: string) => {
      await saveReview({ variant, payload: quickTagTogglePayload(variant.review, tagKey) });
    },
    [saveReview],
  );
  const openReview = useCallback(() => resetReview(), [resetReview]);

  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / SMALL_VARIANT_PAGE_SIZE));

  // The family failed: the search waits for it, and would otherwise wait for good. Without
  // it, whether its import is complete is not known either.
  if (familyFailed) {
    return (
      <FamilyLoadFailure
        kicker="Small variants"
        what="Family"
        error={familyError}
        notFoundMessage="This family could not be found."
        onRetry={() => void refetchFamily()}
      />
    );
  }

  // The project catalogue failed: the search runs within the family's project, and would
  // otherwise wait for it for good.
  if (referenceFailed) {
    return (
      <PageState
        kicker="Small variants"
        title="Reference could not be loaded"
        message="The family's project, and with it the reference assembly, could not be loaded. The search runs within that project, so it cannot run without it."
        action={
          <button type="button" className="button-secondary" onClick={retryReference}>
            Retry
          </button>
        }
      />
    );
  }

  if (!variantQueryReady || !searchReady || (isLoading && !data)) {
    return (
      <PageState
        loading
        kicker="Small variants"
        title="Loading small variants"
        message="Collecting filtered small variant calls for this family."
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
        kicker="Small variants"
        familyId={familyId ?? ''}
        family={family}
        projectId={projectId ?? preferredProjectId}
        assemblyLabel={referenceLabel}
        current="small-variants"
        className="variant-workbench-card"
        actions={<AnalysisSelect analyses={analyses} analysis={analysis} onChange={selectAnalysis} />}
        facts={
          data ? (
            <>
              <FamilyFact
                label="Showing"
                value={formatVariantTotal(data.total, data.total_is_estimated, data.count_limit)}
                title="The results: a compound-het or carrier-screen gene counts as one"
              />
              {typeof data.variant_total === 'number' ? (
                <FamilyFact
                  label="Variants"
                  value={formatVariantTotal(data.variant_total, data.total_is_estimated, data.count_limit)}
                  title="The variants the filters keep"
                />
              ) : null}
              {typeof data.gene_total === 'number' ? (
                <FamilyFact
                  label="Genes"
                  value={formatVariantTotal(data.gene_total, data.total_is_estimated, data.count_limit)}
                  title="The genes those variants are in, each variant counted toward the gene its card names; a variant without a gene counts toward none"
                />
              ) : null}
              <FamilyFact
                label="All variants"
                value={formatVariantTotal(allVariantTotal, allVariantTotalIsEstimated, data.count_limit)}
              />
              {smallVariantSummary ? (
                <>
                  <FamilyFact label="SNVs" value={formatSummaryCount(smallVariantSummary.snv_count)} />
                  <FamilyFact label="Indels" value={formatSummaryCount(smallVariantSummary.indel_count)} />
                </>
              ) : null}
              <FamilyFact label="Active filters" value={activeFilterCount} />
              <FamilyFact label="Tag library" value={addableTagDefinitions(tags).length} />
              {isFetching ? <FamilyFact label="Updating…" /> : null}
            </>
          ) : null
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
        <SmallVariantFilterForm
          collapsibleAdvanced
          initialPreset={initialPreset}
          unsupportedFilters={SMALL_VARIANT_UNSUPPORTED_FILTERS}
          unappliedFiltersNote={unappliedFiltersNote}
          membersWithoutCallsNote={inheritanceSectionNote}
          activeFilterChips={appliedFilterChips}
          applyPreset={applyPreset}
          applySavedPreset={applySavedPreset}
          draftFilters={draftFilters}
          feedback={workspaceFeedback}
          handleApply={handleApply}
          draftLocationProblems={draftLocationProblems}
          handleGtToggle={handleGtToggle}
          handlePersonScopeChange={handlePersonScopeChange}
          handleReset={handleReset}
          handleSampleFieldChange={handleSampleFieldChange}
          members={members}
          relationships={family?.relationships ?? []}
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

      {withoutCallsNote ? (
        <p
          className={`status-note${withoutCallsNote.tone === 'warning' ? ' status-note--warning' : ''}`}
          role="note"
          aria-label="Members without calls"
        >
          {withoutCallsNote.text}
        </p>
      ) : null}

      {data?.sv_second_hit_unavailable ? (
        <p className="status-note status-note--warning" role="alert">
          The family’s structural variants could not be read. The SV badges and the pairs of a small
          variant with an SV are missing from this page; look in the Structural Variants tab.
        </p>
      ) : null}

      {data?.sv_second_hit_filter ? (
        <p className="status-note" role="note" aria-label="SVs the filter read">
          {describeSvSecondHitFilter(data.sv_second_hit_filter)}
        </p>
      ) : null}
      <MarkSearch
        familyId={familyId ?? ''}
        analysis={analysis}
        projectId={projectId}
        kind="small_variants"
        query={requestQueryString}
        suggestName={() =>
          suggestedSearchName(
            { filters, sampleFilters },
            [
              ...BUILT_IN_SMALL_PRESETS.map(({ value, label }) => ({
                label,
                search: buildPresetState(value, members, family?.relationships ?? [], carrierScreeningPanelId),
              })),
              ...presets.map((preset) => ({
                label: preset.name,
                search: {
                  filters: deserializePresetFilters(preset.filters),
                  sampleFilters: resolveSampleFiltersFromPreset(preset, members, family?.relationships ?? []),
                },
              })),
            ],
            panels,
          )
        }
        searchFailed={isError}
        readOnly={Boolean(family?.read_only)}
      />

      {familyId && filters?.expanded_carrier_screening === 'true' && isCarrierScreening(family?.metadata) ? (
        <p className="status-note" role="note" aria-label="What the couple is read on">
          This list reads small variants only. See{' '}
          <Link to={carrierCouplePath(familyId, projectId)}>Carrier couple</Link> for all data types.
        </p>
      ) : null}

      <div className="variant-results-region">
        {/* A new search covers the previous results while it runs; the same search run again
            (after a review saved under a review filter) leaves them usable, with the header's
            "Updating…" chip. */}
        {isFetching && isPlaceholderData ? (
          <VariantResultsLoading
            title="Loading variants"
            message="Applying your filters to this family’s small-variant calls."
          />
        ) : null}
        <div
          className={isFetching && isPlaceholderData ? 'variant-results-fetching' : undefined}
          aria-busy={isFetching}
        >
        {isError ? (
          <QueryFailure
            what="the small variants"
            error={error}
            onRetry={() => void refetchVariants()}
            extraAction={
              <button type="button" className="button-link" onClick={handleReset}>
                Reset filters
              </button>
            }
          />
        ) : (
      <SmallVariantResults
        // One list per analysis: the cards folded in one are not folded in another, whose
        // variants and reviews are its own.
        key={analysis ?? ''}
        assemblyName={assemblyName}
        assemblyVersion={assemblyVersion}
        data={data}
        familyId={familyId}
        listPage="small-variants"
        locationSearch={location.search}
        members={members}
        relationships={family?.relationships}
        onPageChange={goToPage}
        page={page}
        projectId={projectId}
        requestQueryString={requestQueryString}
        listSort={listSort}
        readOnly={Boolean(family?.read_only)}
        reviewIsPending={reviewMutation.isPending}
        reviewError={
          reviewMutation.isError
            ? getErrorMessage(reviewMutation.error, 'Unable to save the variant review')
            : null
        }
        speciesName={speciesName}
        tags={tags}
        totalPages={totalPages}
        onToggleReviewTag={toggleReviewTag}
        onOpenReview={openReview}
        onSaveReview={async (variant, payload) => {
          await reviewMutation.mutateAsync({ variant, payload });
        }}
      />
        )}
        </div>
      </div>
      {familyId ? <AnnotationProvenanceSummary familyId={familyId} modality="snv" /> : null}
    </div>
  );
};

export default FamilySmallVariantsPage;
