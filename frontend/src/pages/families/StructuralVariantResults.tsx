import { useEffect, useMemo, useState } from 'react';
import api from '../../lib/api';
import { describeCsvExport, saveCsvBlob, truncatedExportMessage } from '../../lib/csvExport';
import CandidateCapNotice, { type CandidateCapFlags } from './CandidateCapNotice';
import ResultsPagination from './ResultsPagination';
import StructuralVariantCards from './StructuralVariantCards';
import StructuralVariantColumnControls from './StructuralVariantColumnControls';
import StructuralVariantTable from './StructuralVariantTable';
import { RankedByNote } from './RankByField';
import SmallVariantReviewDialog from './SmallVariantReviewDialog';
import CnvAcmgClassificationModal from './CnvAcmgClassificationModal';
import {
  CARD_VIEW_THRESHOLD,
  sortStructuralVariants,
  type StructuralSortableKeys,
  type StructuralVariant,
  type StructuralVariantFamilyMember,
  type StructuralVariantReviewSavePayload,
  type StructuralVariantTagDefinition,
} from './structuralVariantSearch';
import { type RankedBy } from './smallVariantSearch';
import { apiPath, raw } from '../../lib/apiPath';
import { FamilyReadOnlyContext } from '../../lib/familyAccess';

type ResultViewMode = 'table' | 'cards';

type StructuralVariantResultsProps = {
  familyId?: string;
  speciesName?: string;
  assemblyName?: string;
  assemblyVersion?: string;
  /** Whether the search behind these rows read only part of the callset. */
  candidateCap?: CandidateCapFlags;
  filteredTotal: number;
  /** The filtered total is a lower bound (the search read a capped window). */
  filteredTotalIsEstimated?: boolean;
  linkSearch: string;
  members: StructuralVariantFamilyMember[];
  onPageChange: (nextPage: number) => void;
  /** All the family's imported SVs; null when that count could not be loaded. */
  overallTotal: number | null;
  page: number;
  projectId?: string;
  reviewError?: string | null;
  reviewIsPending?: boolean;
  tags: StructuralVariantTagDefinition[];
  totalPages: number;
  variants: StructuralVariant[];
  onOpenReview?: () => void;
  onSaveReview?: (variant: StructuralVariant, payload: StructuralVariantReviewSavePayload) => Promise<void>;
  onToggleReviewTag?: (variant: StructuralVariant, tagKey: string) => Promise<void>;
  // The caller is a reader in the family's projects: the review controls inside are
  // disabled, and the reviews stay readable.
  readOnly?: boolean;
  /** The score the page is ranked by; null for a page that is not ranked. */
  rankedBy?: RankedBy;
};

export default function StructuralVariantResults({
  familyId,
  speciesName,
  assemblyName,
  assemblyVersion,
  candidateCap,
  filteredTotal,
  filteredTotalIsEstimated = false,
  linkSearch,
  members,
  onPageChange,
  overallTotal,
  page,
  projectId,
  reviewError = null,
  reviewIsPending = false,
  tags,
  totalPages,
  variants,
  onOpenReview,
  onSaveReview,
  onToggleReviewTag,
  readOnly = false,
  rankedBy = null,
}: StructuralVariantResultsProps) {
  // Null until the user picks a view: a short list shows as cards, a longer one as a table.
  const [viewMode, setViewMode] = useState<ResultViewMode | null>(null);
  const [selectedVariant, setSelectedVariant] = useState<StructuralVariant | null>(null);
  const [cnvAcmgVariant, setCnvAcmgVariant] = useState<StructuralVariant | null>(null);
  const [isExporting, setIsExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportWarning, setExportWarning] = useState<string | null>(null);
  const [visible, setVisible] = useState({
    chr: true,
    start: true,
    end: true,
    length: true,
    type: true,
    // Shown: several callers' calls of one SV are rows of their own, under one id, each with
    // its own evidence and drift.
    source: true,
    gene: true,
    gene_location: true,
    cytoband: true,
    inheritance: true,
    control_af: true,
    // How many other families in CoGA carry the SV.
    recurrence: true,
    // Needlr's OMIM and GenCC phenotypes, long lines that widen the table: a column to add.
    phenotype: false,
    region_flags: false,
    qual: false,
    read_support: false,
    filter: false,
    remote_chr: false,
    remote_start: false,
    genotypes: true,
  });
  const [sortKey, setSortKey] = useState<StructuralSortableKeys>('chr');
  const [sortAsc, setSortAsc] = useState(true);

  const filteredLabel = `${filteredTotal.toLocaleString()}${filteredTotalIsEstimated ? '+' : ''}`;
  const hasPriority = useMemo(() => variants.some((variant) => variant.priority), [variants]);
  // When the backend returns prioritized results, default to the priority ranking.
  useEffect(() => {
    if (hasPriority) {
      setSortKey('priority');
      setSortAsc(true);
    }
  }, [hasPriority]);

  const sortedVariants = useMemo(
    () => sortStructuralVariants(variants, sortKey, sortAsc),
    [sortAsc, sortKey, variants],
  );
  const resolvedViewMode: ResultViewMode =
    viewMode ?? (variants.length <= CARD_VIEW_THRESHOLD ? 'cards' : 'table');

  const handleSort = (key: StructuralSortableKeys) => {
    if (sortKey === key) {
      setSortAsc((value) => !value);
    } else {
      setSortKey(key);
      setSortAsc(true);
    }
  };

  const toggleColumn = (key: string) =>
    setVisible((current) => ({ ...current, [key]: !current[key as keyof typeof current] }));

  const handleDownloadCsv = async () => {
    if (!familyId) return;
    setExportError(null);
    setExportWarning(null);
    setIsExporting(true);
    try {
      const exportSearch = linkSearch || '';
      const separator = exportSearch ? '&' : '?';
      const projectSuffix = projectId ? `${separator}project_id=${projectId}` : '';
      const res = await api.get(
        apiPath`/families/${familyId}/structural-variants/export${raw(exportSearch)}${raw(projectSuffix)}`,
        { responseType: 'blob' },
      );
      const info = describeCsvExport(res, `family-${familyId}-structural-variants`);
      saveCsvBlob(res.data, info.filename);
      if (info.truncated) setExportWarning(truncatedExportMessage(info));
    } catch {
      setExportError('Could not export structural variants. Try narrowing your filters and retry.');
    } finally {
      setIsExporting(false);
    }
  };

  return (
    <FamilyReadOnlyContext.Provider value={readOnly}>
      <section className="surface-card space-y-4">
        <div className="variant-results-toolbar">
          <div className="space-y-1">
            <h2 className="section-title">Variants</h2>
            <p className="table-subtle">
              {overallTotal === null
                ? `Filtered ${filteredLabel} SVs; the number imported could not be loaded.`
                : `Filtered ${filteredLabel} of ${overallTotal.toLocaleString()} imported SVs.`}{' '}
              Up to {CARD_VIEW_THRESHOLD} SVs show as cards, more as a table, until you pick a view.
            </p>
          </div>
          <div className="variant-results-toolbar-actions">
            <button
              type="button"
              className="button-secondary variant-explorer-download"
              onClick={handleDownloadCsv}
              disabled={isExporting || !variants.length}
              title="Download all filtered structural variants with annotation data as CSV"
            >
              {isExporting ? 'Preparing…' : 'Download CSV'}
            </button>
            <div className="variant-results-toggle" role="tablist" aria-label="SV display mode">
              {[
                { value: 'table', label: 'Table' },
                { value: 'cards', label: 'Cards' },
              ].map((option) => (
                <button
                  key={option.value}
                  type="button"
                  role="tab"
                  aria-selected={resolvedViewMode === option.value}
                  className={`pill-toggle ${resolvedViewMode === option.value ? 'pill-toggle--active' : ''}`}
                  onClick={() => setViewMode(option.value as ResultViewMode)}
                >
                  {option.label}
                </button>
              ))}
            </div>
          </div>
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

        <CandidateCapNotice page={candidateCap} noun="SVs" />

        <RankedByNote rankedBy={rankedBy} />

        {resolvedViewMode === 'cards' ? (
          <StructuralVariantCards
            familyId={familyId}
            speciesName={speciesName}
            assemblyName={assemblyName}
            assemblyVersion={assemblyVersion}
            linkSearch={linkSearch}
            members={members}
            onEditReview={(variant) => {
              onOpenReview?.();
              setSelectedVariant(variant);
            }}
            onClassifyCnv={(variant) => {
              onOpenReview?.();
              setCnvAcmgVariant(variant);
            }}
            onToggleReviewTag={onToggleReviewTag}
            projectId={projectId}
            reviewIsPending={reviewIsPending}
            tags={tags}
            variants={sortedVariants}
            rankedBy={rankedBy}
          />
        ) : (
          <>
            <StructuralVariantColumnControls visible={visible} onToggleColumn={toggleColumn} />
            <StructuralVariantTable
              familyId={familyId}
              linkSearch={linkSearch}
              members={members}
              onEditReview={(variant) => {
                onOpenReview?.();
                setSelectedVariant(variant);
              }}
              onClassifyCnv={(variant) => {
                onOpenReview?.();
                setCnvAcmgVariant(variant);
              }}
              projectId={projectId}
              reviewIsPending={reviewIsPending}
              onToggleReviewTag={onToggleReviewTag}
              tags={tags}
              variants={sortedVariants}
              sortKey={sortKey}
              sortAsc={sortAsc}
              hasPriority={hasPriority}
              visible={visible}
              onSort={handleSort}
              rankedBy={rankedBy}
            />
          </>
        )}
      </section>

      <ResultsPagination page={page} totalPages={totalPages} onPageChange={onPageChange} />
      {selectedVariant && onSaveReview ? (
        <SmallVariantReviewDialog
          familyId={familyId}
          members={members}
          projectId={projectId}
          variant={selectedVariant}
          tags={tags}
          isPending={reviewIsPending}
          errorMessage={reviewError}
          onClose={() => setSelectedVariant(null)}
          onSave={async (payload) => {
            await onSaveReview(selectedVariant, payload);
            setSelectedVariant(null);
          }}
        />
      ) : null}
      {cnvAcmgVariant && onSaveReview ? (
        <CnvAcmgClassificationModal
          variant={cnvAcmgVariant}
          isPending={reviewIsPending}
          errorMessage={reviewError}
          onClose={() => setCnvAcmgVariant(null)}
          onSave={async (payload) => {
            await onSaveReview(cnvAcmgVariant, payload);
            setCnvAcmgVariant(null);
          }}
        />
      ) : null}
    </FamilyReadOnlyContext.Provider>
  );
}
