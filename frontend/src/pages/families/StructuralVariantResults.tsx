import { useState } from 'react';
import ResultsToolbar, { type ResultViewMode } from '../../components/ResultsToolbar';
import { useCsvExport } from '../../lib/useCsvExport';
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
  type StructuralVariant,
  type StructuralVariantFamilyMember,
  type StructuralVariantReviewSavePayload,
  type StructuralVariantTagDefinition,
} from './structuralVariantSearch';
import type { RankedBy } from './smallVariantTypes';
import { apiPath, raw } from '../../lib/apiPath';
import { FamilyReadOnlyContext } from '../../lib/familyAccess';
import type { ListSortControl, StructuralVariantSortColumn } from './variantListSort';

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
  /** The analysis whose SVs the list holds; null in a family without one. */
  listedAnalysis: string | null;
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
  /** The list's sort on the server, which the table's headers show and change. */
  listSort: ListSortControl<StructuralVariantSortColumn>;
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
  listedAnalysis,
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
  listSort,
}: StructuralVariantResultsProps) {
  // Null until the user picks a view: a short list shows as cards, a longer one as a table.
  const [viewMode, setViewMode] = useState<ResultViewMode | null>(null);
  const [selectedVariant, setSelectedVariant] = useState<StructuralVariant | null>(null);
  const [cnvAcmgVariant, setCnvAcmgVariant] = useState<StructuralVariant | null>(null);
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
    second_hits: true,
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
  const filteredLabel = `${filteredTotal.toLocaleString()}${filteredTotalIsEstimated ? '+' : ''}`;
  const hasPriority = variants.some((variant) => variant.priority);
  const resolvedViewMode: ResultViewMode =
    viewMode ?? (variants.length <= CARD_VIEW_THRESHOLD ? 'cards' : 'table');

  const toggleColumn = (key: string) =>
    setVisible((current) => ({ ...current, [key]: !current[key as keyof typeof current] }));

  const exportSearch = linkSearch || '';
  const projectSuffix = projectId ? `${exportSearch ? '&' : '?'}project_id=${projectId}` : '';
  const csv = useCsvExport({
    request: familyId
      ? {
          path: apiPath`/families/${familyId}/structural-variants/export${raw(exportSearch)}${raw(projectSuffix)}`,
          filenameStem: `family-${familyId}-structural-variants`,
        }
      : null,
    errorMessage: 'Could not export structural variants. Try narrowing your filters and retry.',
  });

  return (
    <FamilyReadOnlyContext.Provider value={readOnly}>
      <section className="surface-card space-y-4">
        <ResultsToolbar
          title="Variants"
          description={
            <>
              {overallTotal === null
                ? `Filtered ${filteredLabel} SVs; the number imported could not be loaded.`
                : `Filtered ${filteredLabel} of ${overallTotal.toLocaleString()} imported SVs.`}{' '}
              Up to {CARD_VIEW_THRESHOLD} SVs show as cards, more as a table, until you pick a view.
            </>
          }
          csv={csv}
          csvDisabled={!variants.length}
          viewModeLabel="SV display mode"
          viewMode={resolvedViewMode}
          onViewMode={setViewMode}
        />

        <CandidateCapNotice page={candidateCap} noun="SVs" />

        <RankedByNote rankedBy={rankedBy} />

        {resolvedViewMode === 'cards' ? (
          <StructuralVariantCards
            familyId={familyId}
            speciesName={speciesName}
            assemblyName={assemblyName}
            assemblyVersion={assemblyVersion}
            linkSearch={linkSearch}
            listedAnalysis={listedAnalysis}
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
            variants={variants}
            rankedBy={rankedBy}
          />
        ) : (
          <>
            <StructuralVariantColumnControls visible={visible} onToggleColumn={toggleColumn} />
            <StructuralVariantTable
              familyId={familyId}
              linkSearch={linkSearch}
              listedAnalysis={listedAnalysis}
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
              variants={variants}
              listSort={listSort}
              hasPriority={hasPriority}
              visible={visible}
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
