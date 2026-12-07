import { useEffect, useMemo, useState } from 'react';
import { keepPreviousData, useQuery } from '@tanstack/react-query';

import api from '../../lib/api';
import SmallVariantFilterForm from '../families/SmallVariantFilterForm';
import type {
  GenePanel,
  SmallVariantFilterPreset,
  SmallVariantTagDefinition,
} from '../families/smallVariantSearch';
import GlobalSmallVariantTable from './GlobalSmallVariantTable';
import VariantCarrierModal from './VariantCarrierModal';
import {
  ExplorerFrequencyView,
  ExplorerGeneView,
  ExplorerTranscriptView,
  PendingFamiliesNotice,
} from './ExplorerViews';
import {
  cohortCellLabel,
  GLOBAL_UNSUPPORTED_FILTERS,
  useGlobalSmallVariantSearchState,
  type ExplorerView,
  type GenotypeFilterMode,
  type SampleGenotypeFilter,
} from './globalSmallVariantSearch';
import type {
  CarrierModalMode,
  GlobalVariantPage,
  GlobalVariantRow,
  VariantExplorerAssembly,
} from './types';
import { apiPath, raw } from '../../lib/apiPath';
import { assemblyChoiceLabel } from '../../lib/reference';
import { describeCsvExport, saveCsvBlob, truncatedExportMessage } from '../../lib/csvExport';
import QueryFailure from '../../components/QueryFailure';

const EMPTY_PANELS: GenePanel[] = [];
const EMPTY_PRESETS: SmallVariantFilterPreset[] = [];

const GENOTYPE_MODE_LABELS: Record<GenotypeFilterMode, string> = {
  het: 'Het',
  hom: 'Hom',
  het_hom: 'Het + Hom',
};

const noopSavePreset = async () => {};

// The explorer's views over the same filters.
const VIEW_LABELS: Record<ExplorerView, string> = {
  variants: 'Variants',
  genes: 'Genes',
  transcripts: 'Transcripts',
  frequency: 'Cohort frequency',
};

const GlobalSmallVariantExplorerPage = () => {
  const search = useGlobalSmallVariantSearchState();
  const {
    assemblyId,
    setAssemblyId,
    requestQueryString,
    pageNumber,
    goToNextPage,
    goToPreviousPage,
    sort,
    order,
    setSort,
    includeImputed,
    setIncludeImputed,
    applyGenotypeFilters,
    genotypeFilters,
    filterQueryString,
    view,
    setView,
    cohortCell,
    showCohortCell,
    showGene,
  } = search;

  // Draft rows for the per-sample genotype filter (applied on "Apply").
  const [genotypeRows, setGenotypeRows] = useState<SampleGenotypeFilter[]>([]);
  const [newSample, setNewSample] = useState('');

  const [carrierModal, setCarrierModal] = useState<{
    variant: GlobalVariantRow;
    mode: CarrierModalMode;
  } | null>(null);

  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportWarning, setExportWarning] = useState<string | null>(null);

  const handleDownloadCsv = async () => {
    setExportError(null);
    setExportWarning(null);
    setIsExporting(true);
    try {
      const res = await api.get(apiPath`/variant-explorer/small-variants/export?${raw(requestQueryString)}`, {
        responseType: 'blob',
      });
      // A file cut at the export cap, or searched through a capped tag filter, is saved
      // under a name that says so, and the page says so too, as for the family exports.
      const info = describeCsvExport(res, `variant-explorer-${assemblyId ?? 'export'}`);
      saveCsvBlob(res.data, info.filename);
      // Families being written, or changed moments before, may be missing from the file.
      const pending = Number(res.headers?.['x-coga-export-pending-families'] ?? 0);
      const warnings = [
        info.truncated ? truncatedExportMessage(info) : null,
        pending > 0
          ? `${pending} famil${pending === 1 ? 'y was' : 'ies were'} being added to the explorer's counts or brought up to date: the file may lack ${pending === 1 ? 'its' : 'their'} variants, or count them as before the change.`
          : null,
      ].filter(Boolean);
      if (warnings.length) setExportWarning(warnings.join(' '));
    } catch {
      setExportError('Could not export variants. Try narrowing your filters and retry.');
    } finally {
      setIsExporting(false);
    }
  };

  const addGenotypeRow = () => {
    const sample = newSample.trim();
    if (!sample || genotypeRows.some((row) => row.sample === sample)) {
      setNewSample('');
      return;
    }
    setGenotypeRows((rows) => [...rows, { sample, mode: 'het_hom' }]);
    setNewSample('');
  };

  const updateGenotypeRowMode = (sample: string, mode: GenotypeFilterMode) => {
    setGenotypeRows((rows) => rows.map((row) => (row.sample === sample ? { ...row, mode } : row)));
  };

  const removeGenotypeRow = (sample: string) => {
    setGenotypeRows((rows) => rows.filter((row) => row.sample !== sample));
  };

  const genotypeFilterDirty = useMemo(
    () => JSON.stringify(genotypeRows) !== JSON.stringify(genotypeFilters),
    [genotypeRows, genotypeFilters],
  );

  const {
    data: assemblies,
    isLoading: assembliesLoading,
    isError: assembliesFailed,
    refetch: refetchAssemblies,
  } = useQuery<VariantExplorerAssembly[]>({
    queryKey: ['variant-explorer', 'assemblies'],
    queryFn: async () => {
      const res = await api.get('/variant-explorer/assemblies');
      return res.data as VariantExplorerAssembly[];
    },
  });

  // Default the assembly selector to the most common accessible assembly.
  useEffect(() => {
    if (!assemblyId && assemblies && assemblies.length > 0) {
      setAssemblyId(assemblies[0].assembly_id);
    }
  }, [assemblyId, assemblies, setAssemblyId]);

  const { data: tagDefinitions } = useQuery<SmallVariantTagDefinition[]>({
    queryKey: ['variant-explorer', 'small-variant-tags'],
    queryFn: async () => {
      // Deleted tags too, flagged inactive: a review that still holds one shows it, marked.
      const res = await api.get('/variant-explorer/small-variant-tags', {
        params: { include_inactive: true },
      });
      return res.data as SmallVariantTagDefinition[];
    },
  });

  const {
    data: panels = EMPTY_PANELS,
    isError: panelsFailed,
    error: panelsError,
    refetch: refetchPanels,
  } = useQuery<GenePanel[]>({
    queryKey: ['panels'],
    queryFn: async () => {
      const res = await api.get('/panels');
      return res.data as GenePanel[];
    },
  });

  const { data: sampleOptions } = useQuery<string[]>({
    queryKey: ['variant-explorer', 'samples', assemblyId ?? null],
    enabled: Boolean(assemblyId),
    queryFn: async () => {
      const res = await api.get('/variant-explorer/samples', {
        params: assemblyId ? { assembly_id: assemblyId } : undefined,
      });
      return res.data as string[];
    },
  });

  const {
    data: variantPage,
    isLoading,
    isError,
    error,
    refetch,
    isFetching,
  } = useQuery<GlobalVariantPage>({
    queryKey: ['variant-explorer', 'small-variants', requestQueryString],
    enabled: Boolean(assemblyId) && view === 'variants',
    queryFn: async ({ signal }) => {
      const res = await api.get(apiPath`/variant-explorer/small-variants?${raw(requestQueryString)}`, { signal });
      return res.data as GlobalVariantPage;
    },
    // Keep the current page on screen while the next page/filter loads (the `isFetching`
    // indicator signals the refresh) instead of flashing the empty loading state.
    placeholderData: keepPreviousData,
  });

  const tags = tagDefinitions ?? [];
  const variants = variantPage?.variants ?? [];
  const total = variantPage?.total ?? 0;
  // The count stops at a cap: past it the server says so, and the page shows N+.
  const totalLabel = `${total.toLocaleString()}${variantPage?.total_is_estimated ? '+' : ''}`;
  const noAssemblies = !assembliesLoading && !assembliesFailed && (assemblies?.length ?? 0) === 0;
  const nextCursor = variantPage?.next_cursor ?? null;

  return (
    <div className="page-shell analysis-shell">
      <section className="surface-card page-top-card">
        <div className="space-y-1">
          <p className="page-kicker">Variants</p>
          <h1 className="catalog-card-title">Variant explorer</h1>
          <p className="page-copy">
            Aggregate SNVs and small indels across every project you can access. Each row is a
            unique variant with carrier counts summarised across the whole cohort; the same
            variants can be viewed by gene, by transcript and by cohort frequency.
          </p>
        </div>
        <div className="variant-explorer-controls">
          <div className="variant-explorer-assembly-row">
            <label className="variant-explorer-assembly-label" htmlFor="variant-explorer-assembly">
              Assembly
            </label>
            <select
              id="variant-explorer-assembly"
              value={assemblyId ?? ''}
              onChange={(event) => setAssemblyId(event.target.value || undefined)}
            >
              {assemblies && assemblies.length > 0 ? (
                assemblies.map((assembly) => (
                  <option key={assembly.assembly_id} value={assembly.assembly_id}>
                    {assemblyChoiceLabel(assembly, assemblies)} · {assembly.project_count}{' '}
                    project{assembly.project_count === 1 ? '' : 's'}
                  </option>
                ))
              ) : (
                <option value="">
                  {assembliesLoading
                    ? 'Loading assemblies…'
                    : assembliesFailed
                      ? 'Could not load assemblies'
                      : 'No accessible assemblies'}
                </option>
              )}
            </select>
          </div>
        </div>
      </section>

      <section className="surface-card variant-explorer-genotype-card">
        <div className="variant-explorer-genotype-header">
          <span className="variant-explorer-genotype-title">Sample - genotype filter</span>
          <label className="variant-explorer-toggle variant-explorer-genotype-imputed">
            <input
              type="checkbox"
              checked={includeImputed}
              onChange={(event) => setIncludeImputed(event.target.checked)}
            />
            Include imputed variants (GLIMPSE2 / SHAPEIT)
          </label>
        </div>

        {genotypeRows.length > 0 ? (
          <ul className="variant-explorer-genotype-rows">
            {genotypeRows.map((row) => (
              <li key={row.sample} className="variant-explorer-genotype-row">
                <span className="variant-explorer-genotype-sample">{row.sample}</span>
                <select
                  aria-label={`Genotype for ${row.sample}`}
                  value={row.mode}
                  onChange={(event) =>
                    updateGenotypeRowMode(row.sample, event.target.value as GenotypeFilterMode)
                  }
                >
                  {(Object.keys(GENOTYPE_MODE_LABELS) as GenotypeFilterMode[]).map((mode) => (
                    <option key={mode} value={mode}>
                      {GENOTYPE_MODE_LABELS[mode]}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="variant-explorer-genotype-remove"
                  onClick={() => removeGenotypeRow(row.sample)}
                  aria-label={`Remove ${row.sample}`}
                >
                  ✕
                </button>
              </li>
            ))}
          </ul>
        ) : null}

        <div className="variant-explorer-genotype-footer">
          <form
            className="variant-explorer-genotype-add"
            onSubmit={(event) => {
              event.preventDefault();
              addGenotypeRow();
            }}
          >
            <input
              type="text"
              list="variant-explorer-sample-options"
              placeholder="add sample…"
              value={newSample}
              onChange={(event) => setNewSample(event.target.value)}
            />
            <datalist id="variant-explorer-sample-options">
              {(sampleOptions ?? []).map((sample) => (
                <option key={sample} value={sample} />
              ))}
            </datalist>
            <button
              type="submit"
              className="button-secondary variant-explorer-mini-button"
              disabled={!newSample.trim()}
            >
              Add
            </button>
          </form>

          <button
            type="button"
            className="button-secondary variant-explorer-mini-button"
            disabled={!genotypeFilterDirty}
            onClick={() => applyGenotypeFilters(genotypeRows)}
          >
            Apply
          </button>
          {genotypeRows.length > 0 || genotypeFilters.length > 0 ? (
            <button
              type="button"
              className="button-secondary variant-explorer-mini-button"
              onClick={() => {
                setGenotypeRows([]);
                applyGenotypeFilters([]);
              }}
            >
              Clear
            </button>
          ) : null}
        </div>
      </section>

      <section className="surface-card space-y-4">
        <SmallVariantFilterForm
          familyAware={false}
          unsupportedFilters={GLOBAL_UNSUPPORTED_FILTERS}
          activeFilterChips={search.activeFilterChips}
          applyPreset={search.applyPreset}
          applySavedPreset={search.applySavedPreset}
          draftFilters={search.draftFilters}
          handleApply={search.handleApply}
          handleGtToggle={search.handleGtToggle}
          handlePersonScopeChange={search.handlePersonScopeChange}
          handleReset={search.handleReset}
          handleSampleFieldChange={search.handleSampleFieldChange}
          members={search.members}
          relationships={search.relationships}
          removeActiveFilterChip={search.removeActiveFilterChip}
          sampleDraftFilters={search.sampleDraftFilters}
          setDraftFilterValue={search.setDraftFilterValue}
          toggleDraftFilterListValue={search.toggleDraftFilterListValue}
          panels={panels}
          presets={EMPTY_PRESETS}
          tags={tags}
          onSaveCurrentPreset={noopSavePreset}
        />
      </section>

      {panelsFailed ? (
        <QueryFailure
          what="the gene panel list"
          error={panelsError}
          onRetry={() => void refetchPanels()}
          consequence="Panels cannot be chosen."
        />
      ) : null}

      <section className="surface-card space-y-4">
        <div className="analysis-nav" role="tablist" aria-label="Explorer views">
          {(Object.keys(VIEW_LABELS) as ExplorerView[]).map((key) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={view === key}
              className={`pill-toggle${view === key ? ' pill-toggle--active' : ''}`}
              onClick={() => setView(key)}
            >
              {VIEW_LABELS[key]}
            </button>
          ))}
        </div>

        {cohortCell ? (
          <div className="table-chip-list">
            <span className="table-chip">
              Cohort frequency: {cohortCellLabel(cohortCell)}{' '}
              <button
                type="button"
                className="button-link"
                aria-label="Remove the cohort-frequency filter"
                onClick={() => showCohortCell(null)}
              >
                ✕
              </button>
            </span>
          </div>
        ) : null}

        {view === 'variants' ? null : assembliesLoading ? (
          <p className="table-subtle">Loading the accessible assemblies…</p>
        ) : assembliesFailed ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--error" role="alert">
            Could not load the accessible assemblies.{' '}
            <button type="button" className="button-link" onClick={() => void refetchAssemblies()}>
              Retry
            </button>
          </div>
        ) : noAssemblies ? (
          <p className="table-subtle">
            You have no access to a project with small variants, so there is nothing to search.
          </p>
        ) : view === 'genes' ? (
          <ExplorerGeneView queryString={filterQueryString} enabled={Boolean(assemblyId)} onShowGene={showGene} />
        ) : view === 'transcripts' ? (
          <ExplorerTranscriptView
            queryString={filterQueryString}
            enabled={Boolean(assemblyId)}
            onShowGene={showGene}
          />
        ) : (
          <ExplorerFrequencyView
            queryString={filterQueryString}
            enabled={Boolean(assemblyId)}
            onShowCell={showCohortCell}
          />
        )}
      </section>

      {/* The variant view; hidden while another view is shown. */}
      <section className="surface-card space-y-4" hidden={view !== 'variants'}>
        <PendingFamiliesNotice count={variantPage?.pending_families ?? 0} />
        <div className="variant-explorer-results-header">
          <p className="analysis-section-title">
            {/* A failed search has no count: never "0 variants" above the failure. */}
            {assemblyId && !isError ? (
              <>
                {totalLabel} variant{total === 1 && !variantPage?.total_is_estimated ? '' : 's'}
                {isFetching ? ' · updating…' : ''}
              </>
            ) : (
              'Variants'
            )}
          </p>
          <button
            type="button"
            className="button-secondary variant-explorer-download"
            onClick={handleDownloadCsv}
            disabled={isExporting || total === 0}
            title="Download all filtered variants with annotation data as CSV"
          >
            {isExporting ? 'Preparing…' : 'Download CSV'}
          </button>
        </div>

        {exportError ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--error">
            {exportError}
          </div>
        ) : null}

        {exportWarning ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--warning" role="alert">
            {exportWarning}
          </div>
        ) : null}

        {/* Until an assembly is chosen the variant query does not run, so its idle state
            is not an empty result: say what is actually happening. */}
        {assembliesLoading ? (
          <p className="table-subtle">Loading the accessible assemblies…</p>
        ) : assembliesFailed ? (
          <div className="variant-workspace-feedback variant-workspace-feedback--error" role="alert">
            Could not load the accessible assemblies — this is not an empty result.{' '}
            <button type="button" className="button-link" onClick={() => void refetchAssemblies()}>
              Retry
            </button>
          </div>
        ) : noAssemblies ? (
          <p className="table-subtle">
            You have no access to a project with small variants, so there is nothing to search.
          </p>
        ) : isLoading ? (
          <p className="table-subtle">Loading variants…</p>
        ) : isError ? (
          <QueryFailure what="the variants" error={error} onRetry={() => void refetch()} />
        ) : variants.length === 0 ? (
          <p className="table-subtle">
            No variants match the current filters in your accessible projects.
          </p>
        ) : (
          <>
            <GlobalSmallVariantTable
              variants={variants}
              tagDefinitions={tags}
              sort={sort}
              order={order}
              onSort={setSort}
              onOpenCarriers={(variant, mode) => setCarrierModal({ variant, mode })}
            />
            <div className="variant-explorer-pagination">
              <button
                type="button"
                className="button-secondary"
                disabled={pageNumber <= 1}
                onClick={goToPreviousPage}
              >
                Previous
              </button>
              <span className="table-subtle">Page {pageNumber}</span>
              <button
                type="button"
                className="button-secondary"
                // Also disabled while refetching: the visible next_cursor belongs to the
                // previous result, so advancing mid-fetch (e.g. after a filter change) could
                // page from a stale boundary.
                disabled={!nextCursor || isFetching}
                onClick={() => nextCursor && goToNextPage(nextCursor)}
              >
                Next
              </button>
            </div>
          </>
        )}
      </section>

      {carrierModal ? (
        <VariantCarrierModal
          variant={carrierModal.variant}
          mode={carrierModal.mode}
          assemblyId={assemblyId}
          includeImputed={includeImputed}
          onClose={() => setCarrierModal(null)}
        />
      ) : null}
    </div>
  );
};

export default GlobalSmallVariantExplorerPage;
