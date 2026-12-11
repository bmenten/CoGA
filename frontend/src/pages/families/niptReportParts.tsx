import React from 'react';

import type { GenePanel } from '../../lib/apiTypes';
import type { NiptDiagnosticPanelStateOut, NiptVariantOut } from '../../lib/apiSchema.generated';
import { formatCount, joinWithAnd } from '../../lib/format';
import NiptClassificationBlock from './NiptClassificationBlock';
import { describeDiagnosticPanel } from './NiptDiagnosticPanel';
import { formatLocus } from './smallVariantResultUtils';
import type { SmallVariant, SmallVariantPage } from './smallVariantTypes';

// A report lists one page of candidates, the first ones in genomic order.
export const REPORT_PAGE_SIZE = 500;

// Where a list in genomic order stops: the chromosome and position of its last variant.
export const stopLocus = (variant: Pick<SmallVariant, 'chr' | 'start'>): string =>
  `${variant.chr.startsWith('chr') ? variant.chr : `chr${variant.chr}`}:${formatCount(variant.start)}`;

// How much of the scope the candidate list covers. It lists the first REPORT_PAGE_SIZE
// candidates of the scope, and the list behind it classifies only the first variants of
// the scope (count_limit): past either, the list stops part-way through the genome.
export interface CandidateListExtent {
  listed: number;
  total: number;
  pastReportLimit: boolean;
  classificationCapped: boolean;
  classificationLimit: number | null;
  stopsAt: string | null;
}

export const candidateListExtent = (
  page: SmallVariantPage | undefined,
  listed: number,
): CandidateListExtent => {
  const total = Math.max(page?.total ?? 0, listed);
  const pastReportLimit = total > listed;
  const classificationCapped = Boolean(page?.total_is_estimated);
  const pageVariants = page?.variants ?? [];
  // The page comes in genomic order; the groups below re-sort it by gene.
  const last = pageVariants.length ? pageVariants[pageVariants.length - 1] : undefined;
  return {
    listed,
    total,
    pastReportLimit,
    classificationCapped,
    classificationLimit: typeof page?.count_limit === 'number' ? page.count_limit : null,
    stopsAt: (pastReportLimit || classificationCapped) && last ? stopLocus(last) : null,
  };
};

// Why the list is incomplete, where it stops, and what to do about it.
export const incompleteListStatement = (extent: CandidateListExtent): string => {
  const { listed, total, pastReportLimit, classificationCapped, classificationLimit, stopsAt } = extent;
  const sentences: string[] = [];
  if (classificationCapped) {
    const limit = classificationLimit != null ? formatCount(classificationLimit) : null;
    const matched = limit
      ? `More than ${limit} variants matched this scope, and CoGA classifies at most ${limit} at once`
      : 'More variants matched this scope than CoGA classifies at once';
    const atLeast = pastReportLimit
      ? `, so this scope holds at least ${formatCount(total)} candidate variants`
      : '';
    sentences.push(`${matched}, in genomic order${atLeast}.`);
  }
  if (pastReportLimit) {
    const reportLimit = `a report lists at most ${formatCount(REPORT_PAGE_SIZE)}`;
    sentences.push(
      classificationCapped
        ? `It shows ${formatCount(listed)} of them: ${reportLimit}.`
        : `It shows ${formatCount(listed)} of the ${formatCount(total)} candidate variants in this scope: ${reportLimit}, in genomic order.`,
    );
  }
  if (stopsAt) sentences.push(`The list stops at ${stopsAt}.`);
  sentences.push('Narrow the scope with a gene panel or a gene on the NIPT page, then open the report again.');
  return sentences.join(' ');
};

// The same, in the few words that head a printout.
export const incompleteListNotice = (extent: CandidateListExtent): string =>
  extent.pastReportLimit
    ? `this report lists ${formatCount(extent.listed)} of ${
        extent.classificationCapped ? 'at least' : 'the'
      } ${formatCount(extent.total)} candidate variants in its scope`
    : 'more variants matched the scope of this report than CoGA classifies at once';

// The filters the report applies: the gene panel and the genes of the NIPT page's search.
export const scopeLine = ({
  panelId,
  panel,
  panelFailed,
  geneTerms,
}: {
  panelId?: string;
  panel?: GenePanel;
  panelFailed: boolean;
  geneTerms: string[];
}): string => {
  const genes = geneTerms.length
    ? `${geneTerms.length === 1 ? 'gene' : 'genes'} ${joinWithAnd(geneTerms)}`
    : null;
  if (!panelId) {
    return genes
      ? `${genes.charAt(0).toUpperCase()}${genes.slice(1)}.`
      : 'No gene panel or gene was chosen: the report covers every variant of the family.';
  }
  const panelName = panelFailed
    ? `${panelId} (its name could not be loaded)`
    : `${panel?.name?.trim() || panelId}${
        typeof panel?.version === 'number' ? ` (version ${panel.version})` : ''
      }`;
  return genes
    ? `Gene panel ${panelName} and ${genes}: a variant is listed when it matches both.`
    : `Gene panel ${panelName}.`;
};

// Whether the report's scope is the analysis's diagnostic panel, the one the sign-out freezes with
// the coverage of its capture targets (REQ-NIPT-019).
export const DiagnosticPanelLine: React.FC<{
  diagnostic: NiptDiagnosticPanelStateOut['panel'];
  loadFailed: boolean;
  panelId?: string;
  gene?: string;
}> = ({ diagnostic, loadFailed, panelId, gene }) => {
  if (loadFailed) {
    return (
      <p className="report-paragraph" role="alert">
        The analysis&rsquo;s diagnostic panel could not be loaded: whether this scope is the one the sign-out freezes
        is unknown.
      </p>
    );
  }
  if (!diagnostic) {
    return (
      <p className="report-paragraph" role="alert">
        No diagnostic panel is set for this analysis: it states no scope, and the sign-out asks for a reason. Set one on
        the NIPT page.
      </p>
    );
  }
  if (diagnostic.panel_id === panelId) {
    return (
      <p className="report-paragraph">
        This is the analysis&rsquo;s diagnostic panel, {describeDiagnosticPanel(diagnostic)}: the sign-out freezes it,
        with the coverage of its capture targets
        {gene ? `, over all of its genes; this report reads it narrowed to ${gene}` : ''}.
      </p>
    );
  }
  return (
    <p className="report-paragraph" role="alert">
      This is not the analysis&rsquo;s diagnostic panel, {describeDiagnosticPanel(diagnostic)}: the sign-out freezes
      that panel and the coverage of its targets, not this report&rsquo;s scope.
    </p>
  );
};

export const variantGeneSort = (a: SmallVariant, b: SmallVariant): number =>
  (a.gene || '').localeCompare(b.gene || '') ||
  (a.nipt?.category ?? 99) - (b.nipt?.category ?? 99);

export const ReportVariant: React.FC<{ variant: SmallVariant | NiptVariantOut }> = ({ variant }) => {
  if (!variant.nipt) return null;
  return (
    <article className="surface-card report-variant">
      <div className="report-variant-head">
        <h3 className="section-title">
          {variant.gene || variant.gene_id || 'Intergenic variant'}
          {variant.hgvsc ? ` ${variant.hgvsc}` : ''}
        </h3>
        <span className="table-chip report-classification-chip">
          {variant.nipt.category != null ? `Category ${variant.nipt.category}` : 'Unclassified'}
        </span>
      </div>
      <NiptClassificationBlock nipt={variant.nipt} />
      {variant.review?.note ? (
        <p className="report-paragraph report-note">{variant.review.note}</p>
      ) : null}
      <p className="report-variant-locus">
        {formatLocus(variant)} · {variant.ref || '—'} → {variant.alt || '—'}
      </p>
    </article>
  );
};
