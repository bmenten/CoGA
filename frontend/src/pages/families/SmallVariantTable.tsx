import { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router';
import {
  buildCompactGenotypeSummary,
} from './smallVariantSearch';
import type {
  FamilyMember,
  RankedBy,
  SmallVariant,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  COLLABORATION_QUICK_TAGS,
  getTagDefinitionMap,
} from './smallVariantTags';
import {
  buildSmallVariantGeneInfoHref,
  buildSmallVariantNavigation,
  type SmallVariantListPage,
  buildSvSecondHitHref,
  formatCompoundHetPhaseStatus,
  getClinvarHighlightTone,
  reviewClassChips,
  sortReviewTagKeys,
  PAGE_SORT_NOTE,
  sortSmallVariants,
  visibleReviewTagKeys,
  type TableSortKey,
} from './smallVariantResultUtils';
import FilterTranscriptNote from './FilterTranscriptNote';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import ReviewQuickTags from './ReviewQuickTags';
import ReviewTagChip from './ReviewTagChip';
import VariantScoreCell from './VariantScoreCell';
import OneOfTwoAlleles from './OneOfTwoAlleles';
import SvSecondHitBadge from './SvSecondHitBadge';
import { niptEvidenceSummary, pct, recurrenceShortText, recurrenceText } from './niptClassification';
import { niptCompactGenotypes, type NiptTrio } from './niptGenotypes';
import { useFamilyReadOnly } from '../../lib/familyAccess';
import SortableHeader from './SortableHeader';
import {
  listColumnSort,
  type ColumnSort,
  type ListSortControl,
  type SmallVariantSortColumn,
} from './variantListSort';

interface SmallVariantTableProps {
  variants: SmallVariant[];
  members: FamilyMember[];
  familyId?: string;
  projectId?: string;
  locationSearch: string;
  tags: SmallVariantTagDefinition[];
  reviewIsPending?: boolean;
  onEditReview: (variant: SmallVariant) => void;
  onAcmgClassify: (variant: SmallVariant) => void;
  onToggleReviewTag: (variant: SmallVariant, tagKey: string) => Promise<void>;
  // The score the page is ranked by, which the Score column shows.
  rankedBy?: RankedBy;
  // The NIPT list's samples: a NIPT variant's genotypes give the plasma's allele fraction and
  // the father's genotype class, without the fetus (niptCompactGenotypes).
  niptTrio?: NiptTrio | null;
  // The page the list is on, where a row's IGV and chromosome-view links lead back to.
  listPage?: SmallVariantListPage;
  // The family list's server-side sort: the rows come in its order, and only its columns have
  // a sort control, none while the list is ranked. Without it (the NIPT list, a group's table)
  // a column sort orders the rows of this table alone.
  listSort?: ListSortControl<SmallVariantSortColumn>;
}

const MAX_ALLELE_DISPLAY_LENGTH = 48;

const formatAlleleDisplay = (value?: string) => {
  const allele = String(value || '').trim();
  if (!allele) return '—';
  if (allele.length <= MAX_ALLELE_DISPLAY_LENGTH) return allele;
  return `${allele.slice(0, 30)}…${allele.slice(-12)}`;
};

const AlleleCell = ({ value }: { value?: string | null }) => {
  const allele = String(value || '').trim();
  if (!allele) {
    return <span className="table-empty">—</span>;
  }
  return (
    <span className="variant-allele-value" title={allele}>
      {formatAlleleDisplay(allele)}
    </span>
  );
};

export default function SmallVariantTable({
  variants,
  members,
  familyId,
  projectId,
  locationSearch,
  tags,
  reviewIsPending = false,
  onEditReview,
  onAcmgClassify,
  onToggleReviewTag,
  rankedBy = null,
  niptTrio = null,
  listPage,
  listSort,
}: SmallVariantTableProps) {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  const [tableSortKey, setTableSortKey] = useState<TableSortKey>('position');
  const [tableSortAsc, setTableSortAsc] = useState(true);
  const tagMap = useMemo(() => getTagDefinitionMap(tags), [tags]);

  const hasPriority = useMemo(
    () => variants.some((variant) => variant.priority),
    [variants],
  );
  const hasNipt = useMemo(() => variants.some((variant) => variant.nipt), [variants]);
  // When the backend returns prioritized results, default to the priority ranking.
  useEffect(() => {
    if (hasPriority) {
      setTableSortKey('priority');
      setTableSortAsc(false);
    }
  }, [hasPriority]);

  const sortedVariants = useMemo(
    () => (listSort ? variants : sortSmallVariants(variants, tableSortKey, tableSortAsc)),
    [listSort, tableSortAsc, tableSortKey, variants],
  );

  const handleTableSort = (nextKey: TableSortKey) => {
    if (tableSortKey === nextKey) {
      setTableSortAsc((current) => !current);
      return;
    }

    setTableSortKey(nextKey);
    setTableSortAsc(true);
  };

  // A header's sort control: the server's for a column it sorts by, else this table's own.
  const columnSort = (key: TableSortKey): ColumnSort | null => {
    if (!listSort) {
      return {
        indicator: tableSortKey === key ? (tableSortAsc ? '▲' : '▼') : '',
        onSort: () => handleTableSort(key),
        note: PAGE_SORT_NOTE,
      };
    }
    return key === 'position' && !hasPriority ? listColumnSort(listSort, key) : null;
  };

  return (
    <div className="analysis-results-card overflow-x-auto">
      <table className="analysis-table table-sticky small-variant-table">
        <thead>
          <tr>
            {hasPriority && (
              <SortableHeader
                sort={columnSort('priority')}
                title={
                  rankedBy === 'variant_score'
                    ? 'Variant score, which the ranking follows: variant impact + rarity + segregation, without the gene–phenotype match'
                    : 'Exomiser-style priority: variant impact + rarity + segregation + gene–phenotype match'
                }
              >
                Score
              </SortableHeader>
            )}
            {hasNipt && <th>NIPT</th>}
            <SortableHeader sort={columnSort('position')}>Chr</SortableHeader>
            <SortableHeader sort={columnSort('position')}>Start</SortableHeader>
            <th>End</th>
            <SortableHeader sort={columnSort('gene')}>Gene</SortableHeader>
            <th>Ref</th>
            <th>Alt</th>
            <SortableHeader sort={columnSort('impact')}>Impact</SortableHeader>
            <th>Effect</th>
            <th>Review</th>
            <th>Genotypes</th>
            <th>IGV</th>
            <th className="small-variant-view-cell">View</th>
          </tr>
        </thead>
        <tbody>
          {sortedVariants.map((variant) => {
            const { locus, igvHref, viewHref } = buildSmallVariantNavigation({
              variant,
              familyId,
              locationSearch,
              projectId,
              listPage,
            });
            const geneInfoHref = buildSmallVariantGeneInfoHref(variant, familyId, projectId);
            const compactGenotypes =
              niptTrio && variant.nipt
                ? niptCompactGenotypes({ ...variant, nipt: variant.nipt }, members, niptTrio)
                : buildCompactGenotypeSummary(variant, members);
            const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], tagMap);
            const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
            // The review's class once, by the one rule; a class tag that is not the
            // class shown is no chip.
            const reviewClass = reviewClassChips(
              variant.review?.classification,
              variant.review?.tags,
              visibleReviewTagKeys(sortedReviewTags),
            );
            const visibleReviewTags = reviewClass.tagKeys;
            const pairReview = variant.review?.compound_het;
            const pairClass = pairReview
              ? reviewClassChips(pairReview.classification, pairReview.tags, sortReviewTagKeys(pairReview.tags, tagMap))
              : null;

            return (
              <tr
                key={variant.id}
                className={`variant-table-row--clinvar-${getClinvarHighlightTone(variant.clinvar)}${
                  isExcluded ? ' variant-table-row--excluded' : ''
                }`}
              >
                {hasPriority && <VariantScoreCell variant={variant} rankedBy={rankedBy} />}
                {hasNipt && (
                  <td className="table-wrap-cell">
                    {variant.nipt ? (
                      <div className="nipt-table-cell">
                        <span className="nipt-table-category">
                          {variant.nipt.category != null ? `Cat ${variant.nipt.category}` : 'Unclassified'}
                        </span>
                        <span className="nipt-table-detail">{variant.nipt.category_label}</span>
                        <span className="nipt-table-detail">
                          {variant.nipt.maternal_state} → {variant.nipt.fetal_inheritance}
                        </span>
                        <span className="nipt-table-detail">
                          VAF {pct(variant.nipt.observed_vaf)} /{' '}
                          {pct(variant.nipt.expected_vaf)} · conf{' '}
                          {variant.nipt.confidence.toFixed(2)}
                        </span>
                        {niptEvidenceSummary(variant.nipt) ? (
                          <span className="nipt-table-detail">{niptEvidenceSummary(variant.nipt)}</span>
                        ) : null}
                        {recurrenceShortText(variant.nipt.recurrence) ? (
                          <span className="nipt-table-detail" title={recurrenceText(variant.nipt.recurrence)}>
                            {recurrenceShortText(variant.nipt.recurrence)}
                          </span>
                        ) : null}
                      </div>
                    ) : (
                      '—'
                    )}
                  </td>
                )}
                <td>{variant.chr}</td>
                <td className="table-mono">{variant.start}</td>
                <td className="table-mono">{variant.end}</td>
                <td>
                  {geneInfoHref && variant.gene ? (
                    <Link to={geneInfoHref} className="table-link">
                      {variant.gene}
                    </Link>
                  ) : (
                    variant.gene || '—'
                  )}
                  {variant.sv_second_hit ? (
                    <>
                      {' '}
                      <SvSecondHitBadge
                        hit={variant.sv_second_hit}
                        href={buildSvSecondHitHref(variant.sv_second_hit, familyId, projectId)}
                      />
                    </>
                  ) : null}
                  {variant.one_of_two_alleles ? (
                    <OneOfTwoAlleles
                      label={variant.one_of_two_alleles}
                      svSecondHit={variant.sv_second_hit}
                      familyId={familyId}
                      projectId={projectId}
                      locationSearch={locationSearch}
                    />
                  ) : null}
                </td>
                <td className="table-mono variant-allele-cell">
                  <AlleleCell value={variant.ref} />
                </td>
                <td className="table-mono variant-allele-cell">
                  <AlleleCell value={variant.alt} />
                </td>
                <td>{variant.impact || '—'}</td>
                <td className="table-wrap-cell">
                  {variant.effect || '—'}
                  {/* The row's impact and effect are its primary transcript's; the
                      transcript the annotation filters held on, when another. */}
                  <FilterTranscriptNote
                    variant={variant}
                    className="variant-table-filter-transcript"
                    idClassName="variant-table-filter-transcript-id"
                  />
                </td>
                <td className="table-wrap-cell">
                  <div className="variant-table-review">
                    <div className="variant-table-review-actions">
                      <ReviewQuickTags
                        tagKeys={sortedReviewTags}
                        readOnly={readOnly}
                        pending={reviewIsPending}
                        onToggle={(tagKey) => void onToggleReviewTag(variant, tagKey)}
                      />
                      <button
                        type="button"
                        className="variant-review-link"
                        onClick={() => onEditReview(variant)}
                      >
                        Tags &amp; notes
                      </button>
                      <button
                        type="button"
                        className="variant-review-link"
                        onClick={() => onAcmgClassify(variant)}
                      >
                        ACMG classify
                      </button>
                    </div>
                    {visibleReviewTags.length ? (
                      <div className="table-chip-list">
                        {visibleReviewTags.map((tagKey) => (
                          <ReviewTagChip
                            key={tagKey}
                            className="table-chip table-chip--tag"
                            tagKey={tagKey}
                            tagMap={tagMap}
                            tagMetadata={variant.review?.tag_metadata}
                          />
                        ))}
                      </div>
                    ) : null}
                    {/* The class shown, when its tag is no chip above: a class word as its label
, or the text as stored. */}
                    {reviewClass.chipLabel ? (
                      <span className={`table-chip table-chip--${reviewClass.tone}`}>{reviewClass.chipLabel}</span>
                    ) : null}
                    {variant.review?.compound_het ? (
                      <div className="variant-table-review-group">
                        <span className="table-chip table-chip--accent">Compound het pair</span>
                        <p className="table-subtle">
                          Partner variants: {variant.review.compound_het.partner_variant_ids.join(', ')}
                        </p>
                        <p className="table-subtle">
                          {formatCompoundHetPhaseStatus(variant.review.compound_het.phase_status)}
                        </p>
                        {pairClass?.chipLabel ? (
                          <span className={`table-chip table-chip--${pairClass.tone}`}>{pairClass.chipLabel}</span>
                        ) : null}
                        {pairClass?.tagKeys.length ? (
                          <div className="table-chip-list">
                            {pairClass.tagKeys.map((tagKey) => (
                              <ReviewTagChip
                                key={`compound-het-${tagKey}`}
                                className="table-chip table-chip--tag"
                                tagKey={tagKey}
                                tagMap={tagMap}
                                tagMetadata={variant.review?.compound_het?.tag_metadata}
                              />
                            ))}
                          </div>
                        ) : null}
                        {variant.review.compound_het.note ? (
                          <p className="variant-table-review-note">
                            {variant.review.compound_het.note}
                          </p>
                        ) : null}
                      </div>
                    ) : null}
                    {variant.review?.note ? (
                      <p className="variant-table-review-note">{variant.review.note}</p>
                    ) : null}
                  </div>
                </td>
                <td>
                  {compactGenotypes.length ? (
                    <div className="variant-table-genotypes">
                      {compactGenotypes.map((entry) => (
                        <div
                          key={entry.sampleId}
                          className={`variant-table-genotype-item${
                            entry.affected ? ' variant-table-genotype-item--affected' : ''
                          }${entry.role === 'proband' ? ' variant-table-genotype-item--proband' : ''
                          }`}
                        >
                          <span className="variant-table-genotype-sample">{entry.sampleId}</span>
                          <span className="variant-table-genotype-value">{entry.gt}</span>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <span className="table-empty">—</span>
                  )}
                </td>
                <td>
                  <GenomeWorkspaceLink to={igvHref} className="table-link" label={`Open IGV at ${locus}`}>
                    IGV
                  </GenomeWorkspaceLink>
                </td>
                <td className="small-variant-view-cell">
                  <GenomeWorkspaceLink
                    to={viewHref}
                    className="table-link"
                    label={`Open chromosome view around ${variant.chr}:${variant.start}-${variant.end}`}
                  >
                    View
                  </GenomeWorkspaceLink>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
