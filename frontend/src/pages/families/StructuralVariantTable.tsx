import { useMemo } from 'react';
import { formatGt } from '../../lib/genotypes';
import { isFiniteNumber } from '../../lib/number';
import EarlierClassifications from './EarlierClassifications';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import ReviewQuickTags from './ReviewQuickTags';
import ReviewTagChip from './ReviewTagChip';
import {
  formatFrequency,
  reviewClassChips,
  sortReviewTagKeys,
  visibleReviewTagKeys,
} from './smallVariantResultUtils';
import type {
  RankedBy,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  COLLABORATION_QUICK_TAGS,
  getTagDefinitionMap,
} from './smallVariantTags';
import {
  structuralVariantRowKey,
  type StructuralVariant,
  type StructuralVariantFamilyMember,
  type StructuralVariantGenotype,
} from './structuralVariantSearch';
import { SV_IGV_FLANK_BP, buildStructuralVariantNavigation } from './structuralVariantNavigation';
import { svParentsText, svWithParents } from './structuralVariantParents';
import { SvGeneLocationChip, SvGeneOverlapList } from './SvGeneLocationSummary';
import SvSecondHits from './SvSecondHits';
import VariantScoreCell from './VariantScoreCell';
import { KEPT_KNOWN_CNV_HINT, SV_RECURRENCE_HINT, formatSvRecurrence } from './structuralVariantRecurrence';
import { useFamilyReadOnly } from '../../lib/familyAccess';
import { raw, routePath } from '../../lib/routePath';
import { formatStructuralLengthText } from './reportNarrative';
import SortableHeader from './SortableHeader';
import { listColumnSort, type ListSortControl, type StructuralVariantSortColumn } from './variantListSort';

interface StructuralVariantTableProps {
  familyId?: string;
  linkSearch: string;
  // The analysis whose SVs the list holds, which the links to their second hits name.
  listedAnalysis: string | null;
  members: StructuralVariantFamilyMember[];
  projectId?: string;
  variants: StructuralVariant[];
  // The list's sort on the server: the rows come in its order. A column the server computes per
  // row after its read has no sort control, and no column has one while the list is ranked.
  listSort: ListSortControl<StructuralVariantSortColumn>;
  hasPriority?: boolean;
  visible: Record<string, boolean>;
  tags: SmallVariantTagDefinition[];
  reviewIsPending?: boolean;
  onEditReview?: (variant: StructuralVariant) => void;
  onClassifyCnv?: (variant: StructuralVariant) => void;
  onToggleReviewTag?: (variant: StructuralVariant, tagKey: string) => Promise<void>;
  // The score the page is ranked by, which the Score column shows.
  rankedBy?: RankedBy;
}

function MetricTextList({
  genotypes,
  selector,
}: {
  genotypes: StructuralVariantGenotype[];
  selector: (genotype: StructuralVariantGenotype) => string | number | null | undefined;
}) {
  return (
    <div className="sv-table-metric-list">
      {genotypes.map((genotype, index) => {
        const value = selector(genotype);
        return (
          <span key={index}>{genotype.sample ? `${genotype.sample}: ${value ?? '—'}` : value ?? '—'}</span>
        );
      })}
    </div>
  );
}

const formatAnnotationText = (value?: string | number | boolean | string[]) => {
  if (Array.isArray(value)) return value.filter(Boolean).join(', ') || '—';
  if (value === undefined || value === null || value === '') return '—';
  return String(value);
};

const phenotypeSummary = (variant: StructuralVariant) =>
  variant.annotation_extra?.omim_phenotype ||
  variant.annotation_extra?.gencc_phenotype ||
  '—';

const compactText = (value: string, maxLength = 96) =>
  value.length > maxLength ? `${value.slice(0, maxLength - 1)}…` : value;

// The length as the report narrative words it, so the list and the report sentence agree; with
// the sign of a negative length, and a dash where there is none.
export const formatStructuralLength = (length?: number | null) => {
  const text = formatStructuralLengthText(length);
  if (text === null) return '—';
  return (length ?? 0) < 0 ? `-${text}` : text;
};

export default function StructuralVariantTable({
  familyId,
  linkSearch,
  listedAnalysis,
  members,
  projectId,
  variants,
  listSort,
  hasPriority = false,
  visible,
  tags,
  reviewIsPending = false,
  onEditReview,
  onClassifyCnv,
  onToggleReviewTag,
  rankedBy = null,
}: StructuralVariantTableProps) {
  // A reader in the family's projects sees the review but cannot change it.
  const readOnly = useFamilyReadOnly();
  // Pure derivations of props — memoize so they aren't rebuilt on every unrelated re-render
  // (this table re-renders on review/sort state changes that don't touch tags/members).
  const tagMap = useMemo(() => getTagDefinitionMap(tags), [tags]);
  const memberMap = useMemo(
    () => new Map(members.map((member) => [member.sample_id, member])),
    [members],
  );
  const columnSort = (column: StructuralVariantSortColumn) => (hasPriority ? null : listColumnSort(listSort, column));
  return (
    <div className="analysis-results-card sv-results-table-card overflow-x-auto">
      <table className="analysis-table table-sticky sv-results-table">
        <thead>
          <tr>
            {hasPriority && (
              <th
                title={
                  rankedBy === 'variant_score'
                    ? 'Variant score, which the ranking follows: event class + gene constraint + rarity + segregation, without the gene–phenotype match'
                    : 'Exomiser-style priority: event class + gene constraint + rarity + segregation + gene–phenotype match'
                }
              >
                Score
              </th>
            )}
            {visible.chr && <SortableHeader sort={columnSort('position')}>Chr</SortableHeader>}
            {visible.start && <SortableHeader sort={columnSort('position')}>Start</SortableHeader>}
            {visible.end && <SortableHeader sort={columnSort('end')}>End</SortableHeader>}
            {visible.length && <SortableHeader sort={columnSort('length')}>Length</SortableHeader>}
            {visible.type && <SortableHeader sort={columnSort('type')}>Type</SortableHeader>}
            {visible.source && <SortableHeader sort={columnSort('source')}>Source</SortableHeader>}
            {visible.gene && <SortableHeader sort={columnSort('gene')}>Gene</SortableHeader>}
            {visible.gene_location && (
              <th title="Where the SV lies against the protein-coding genes: for one or two genes their exons (of how many), the whole gene or an intron; for more, how many genes; or between genes">
                Gene location
              </th>
            )}
            {visible.second_hits && (
              <th title="The small variants and other SVs that hit the other copy of a gene the SV damages, or may">
                Second hits
              </th>
            )}
            {visible.cytoband && <th>Band</th>}
            {visible.inheritance && <th>Inheritance</th>}
            {visible.control_af && <SortableHeader sort={columnSort('control_af')}>Control AF</SortableHeader>}
            {visible.recurrence && <th title={SV_RECURRENCE_HINT}>In CoGA</th>}
            {visible.phenotype && <th>Phenotype</th>}
            {visible.region_flags && <th>Regions</th>}
            {visible.qual && <th>QUAL</th>}
            {visible.read_support && <th>Read support</th>}
            {visible.filter && <th>Filter</th>}
            {visible.remote_chr && <th>Remote chr</th>}
            {visible.remote_start && <th>Remote start</th>}
            <th>Review</th>
            {visible.genotypes && <th>Genotypes</th>}
            <th>IGV</th>
            <th>View</th>
          </tr>
        </thead>
        <tbody>
          {variants.length ? (
            variants.map((variant) => {
              const sortedReviewTags = sortReviewTagKeys(variant.review?.tags || [], tagMap);
              const isExcluded = sortedReviewTags.includes(COLLABORATION_QUICK_TAGS.excluded);
              // The review's class once, by the one rule of the family page;
              // a class tag that is not the class shown is no chip.
              const reviewClass = reviewClassChips(
                variant.review?.classification,
                variant.review?.tags,
                visibleReviewTagKeys(sortedReviewTags),
              );
              const visibleReviewTags = reviewClass.tagKeys;

              return (
              <tr key={structuralVariantRowKey(variant)} className={isExcluded ? 'variant-table-row--excluded' : undefined}>
                {hasPriority && <VariantScoreCell variant={variant} rankedBy={rankedBy} />}
                {visible.chr && <td className="whitespace-nowrap">{variant.chr}</td>}
                {visible.start && <td className="table-mono">{variant.start}</td>}
                {visible.end && <td className="table-mono">{variant.end}</td>}
                {visible.length && (
                  <td className="table-mono">{formatStructuralLength(variant.length)}</td>
                )}
                {visible.type && (
                  <td className="whitespace-nowrap">{variant.type || '—'}</td>
                )}
                {visible.source && (
                  <td className="whitespace-nowrap">
                    {variant.source || <span className="table-empty">—</span>}
                  </td>
                )}
                {visible.gene && (
                  <td className="table-wrap-cell">
                    <span className="sv-gene-list">{variant.gene || '—'}</span>
                  </td>
                )}
                {visible.gene_location && (
                  <td className="sv-gene-location-cell">
                    {variant.gene_location ? (
                      <div className="sv-gene-location">
                        <SvGeneLocationChip location={variant.gene_location} chip="table-chip" />
                        <SvGeneOverlapList location={variant.gene_location} />
                      </div>
                    ) : (
                      <span className="table-empty">—</span>
                    )}
                  </td>
                )}
                {visible.second_hits && (
                  <td className="sv-gene-location-cell">
                    {variant.second_hit_genes?.length ? (
                      <div className="sv-gene-location">
                        <SvSecondHits
                          genes={variant.second_hit_genes}
                          familyId={familyId}
                          projectId={projectId}
                          analysis={listedAnalysis}
                        />
                      </div>
                    ) : (
                      <span className="table-empty">{variant.second_hit_genes ? '—' : 'not read'}</span>
                    )}
                  </td>
                )}
                {visible.cytoband && (
                  <td className="whitespace-nowrap">{variant.annotation_extra?.cytoband || '—'}</td>
                )}
                {visible.inheritance && (
                  <td className="table-wrap-cell" title={svParentsText(svWithParents(variant)) ?? undefined}>
                    {variant.annotation_extra?.inheritance || (
                      <span className="table-empty">
                        {variant.sv_parents.length && !variant.sv_parents.some((parent) => parent.call)
                          ? 'no call in a parent'
                          : '—'}
                      </span>
                    )}
                  </td>
                )}
                {visible.control_af && (
                  <td className="table-mono">
                    {formatFrequency(variant.annotation_extra?.control_af)}
                  </td>
                )}
                {visible.recurrence && (
                  <td className="whitespace-nowrap">
                    {formatSvRecurrence(variant.sv_recurrence)}
                    {variant.kept_as_known_cnv ? (
                      <p className="table-subtle" title={KEPT_KNOWN_CNV_HINT}>
                        Kept: known CNV
                      </p>
                    ) : null}
                    <EarlierClassifications earlier={variant.earlier_classifications} />
                  </td>
                )}
                {visible.phenotype && (
                  <td className="sv-table-phenotype">
                    <div>
                      <p title={phenotypeSummary(variant)}>{compactText(phenotypeSummary(variant))}</p>
                      {variant.annotation_extra?.hpo_terms ? (
                        <p className="table-subtle" title={formatAnnotationText(variant.annotation_extra.hpo_terms)}>
                          HPO {compactText(formatAnnotationText(variant.annotation_extra.hpo_terms), 64)}
                        </p>
                      ) : null}
                    </div>
                  </td>
                )}
                {visible.region_flags && (
                  <td className="table-wrap-cell">
                    {[
                      ...(variant.annotation_extra?.region_flags || []),
                      ...(isFiniteNumber(variant.gene_pli) ? [`pLI ${variant.gene_pli.toFixed(3)}`] : []),
                    ].join(', ') || '—'}
                  </td>
                )}
                {visible.qual && (
                  <td>
                    <MetricTextList
                      genotypes={variant.genotypes}
                      selector={(genotype) => genotype.qual}
                    />
                  </td>
                )}
                {visible.read_support && (
                  <td>
                    <MetricTextList
                      genotypes={variant.genotypes}
                      selector={(genotype) => genotype.read_support}
                    />
                  </td>
                )}
                {visible.filter && (
                  <td>
                    <MetricTextList
                      genotypes={variant.genotypes}
                      selector={(genotype) => genotype.filter}
                    />
                  </td>
                )}
                {visible.remote_chr && (
                  <td className="whitespace-nowrap">{variant.remote_chr ?? '—'}</td>
                )}
                {visible.remote_start && (
                  <td className="table-mono">{variant.remote_start ?? '—'}</td>
                )}
                <td className="sv-review-cell">
                  <div className="variant-table-review">
                    <div className="variant-table-review-actions">
                      <ReviewQuickTags
                        tagKeys={sortedReviewTags}
                        readOnly={readOnly}
                        pending={reviewIsPending}
                        titles={{ [COLLABORATION_QUICK_TAGS.report]: 'Flag this SV for the family report' }}
                        onToggle={
                          onToggleReviewTag ? (tagKey) => void onToggleReviewTag(variant, tagKey) : undefined
                        }
                      />
                      <button
                        type="button"
                        className="variant-review-link"
                        onClick={() => onClassifyCnv?.(variant)}
                      >
                        ACMG (CNV)
                      </button>
                      <button
                        type="button"
                        className="variant-review-link"
                        onClick={() => onEditReview?.(variant)}
                      >
                        More tags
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
                    {/* The class shown, when its tag is no chip above: a class word as its label,
                        or the text as stored. */}
                    {reviewClass.chipLabel ? (
                      <span className={`table-chip table-chip--${reviewClass.tone}`}>{reviewClass.chipLabel}</span>
                    ) : null}
                    {variant.review?.note ? (
                      <p className="variant-table-review-note">{variant.review.note}</p>
                    ) : null}
                  </div>
                </td>
                {visible.genotypes && (
                  <td>
                    <div className="variant-table-genotypes">
                      {variant.genotypes.map((genotype, index) => {
                        const member = genotype.sample ? memberMap.get(genotype.sample) : undefined;
                        return (
                        <div
                          key={index}
                          className={`variant-table-genotype-item${
                            member?.affected ? ' variant-table-genotype-item--affected' : ''
                          }${member?.role === 'proband' ? ' variant-table-genotype-item--proband' : ''}`}
                        >
                          <span className="variant-table-genotype-sample">
                          {genotype.sample
                            ? genotype.sample
                            : 'Sample'}
                          </span>
                          <span className="variant-table-genotype-value">{formatGt(genotype.gt)}</span>
                        </div>
                        );
                      })}
                    </div>
                  </td>
                )}
                <td className="whitespace-nowrap">
                  {(() => {
                    const { igvLocus: locusA, igvHref: hrefA } = buildStructuralVariantNavigation({
                      familyId,
                      linkSearch,
                      projectId,
                      variant,
                    });
                    const backPath = routePath`/families/${familyId}/structural-variants${raw(linkSearch)}`;
                    const hasRemote = !!variant.remote_chr && !!variant.remote_start;
                    const remoteChr = variant.remote_chr?.startsWith('chr')
                      ? variant.remote_chr
                      : variant.remote_chr
                        ? `chr${variant.remote_chr}`
                        : '';
                    // The partner side of a BND is a single breakpoint rather than a
                    // span, so it gets the same flank as the primary locus — otherwise
                    // IGV opens on a 1 bp window with no sequence context around it.
                    const locusB = hasRemote
                      ? `${remoteChr}:${Math.max(1, variant.remote_start! - SV_IGV_FLANK_BP)}-${
                          variant.remote_start! + SV_IGV_FLANK_BP
                        }`
                      : '';
                    const hrefB = hasRemote
                      ? routePath`/families/${familyId}/igv?locus=${locusB}${raw(
                          projectId ? `&project_id=${encodeURIComponent(projectId)}` : '',
                        )}&back_path=${backPath}`
                      : '';
                    return (
                      <div className="inline-actions">
                        <GenomeWorkspaceLink to={hrefA} className="table-link" label={`Open IGV at ${locusA}`}>
                          IGV
                        </GenomeWorkspaceLink>
                        {hasRemote && (
                          <GenomeWorkspaceLink to={hrefB} className="table-link" label={`Open IGV at ${locusB}`}>
                            IGV
                          </GenomeWorkspaceLink>
                        )}
                      </div>
                    );
                  })()}
                </td>
                <td className="whitespace-nowrap">
                  <GenomeWorkspaceLink
                    className="table-link"
                    to={buildStructuralVariantNavigation({ familyId, linkSearch, projectId, variant }).viewHref}
                    label={`Open chromosome view around ${variant.chr}:${variant.start}-${variant.end}`}
                  >
                    View
                  </GenomeWorkspaceLink>
                </td>
              </tr>
              );
            })
          ) : (
            <tr>
              <td colSpan={hasPriority ? 25 : 24}>
                <p className="table-empty">No structural variants match the current search.</p>
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
