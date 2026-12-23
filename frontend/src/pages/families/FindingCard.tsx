import React from 'react';
import ExcludedCardBar from './ExcludedCardBar';
import GenomeWorkspaceLink from './GenomeWorkspaceLink';
import type { SmallVariantReviewTagMetadata } from './smallVariantTypes';

/**
 * The anatomy every variant card shares, whatever kind of finding it holds (small variant,
 * structural variant, repeat expansion, Paraphase region, mtDNA variant), so an analyst finds
 * each part in the same place on every page:
 *
 *   head     the gene (to its gene page) — its diseases, what the finding is; at the right
 *            its classification or status
 *   review   under the heading, what the analysts wrote: the review's tags and note, each
 *            with who wrote it and when (ReviewAnnotations)
 *   columns  "Variant" first (what and where it is, its annotation), "Genotypes" second (each
 *            member's call, FamilyGenotypeGrid), then what the kind of finding adds
 *   footer   the actions at the left, the links at the right in one order (FindingLinks)
 *
 * A folded card shows its heading and the line under it alone: an excluded finding's bar
 * (ExcludedCardBar), any other card's summary (FindingFold).
 */

export type FindingRail = 'pathogenic' | 'benign' | 'warning' | 'neutral';

/**
 * A column of the card: headed by its title, or, where the card's heading already names what
 * the column holds (a variant's Variant column), named for a screen reader alone.
 */
export type FindingColumn = { key: string; content: React.ReactNode } & (
  | { title: React.ReactNode; label?: never }
  | { label: string; title?: never }
);

/** A finding an analyst excluded: the bar names who did and when, and takes the exclusion back. */
export interface FindingExclusion {
  tagMetadata: Record<string, SmallVariantReviewTagMetadata> | undefined;
  onUndo: () => void;
  readOnly: boolean;
  pending: boolean;
}

/**
 * How a card folds to its heading and the line under it. An excluded finding's line is its bar,
 * folded or not, whose button folds and shows the card; any other card's, folded, is its summary.
 * A card with a caret (CardCollapseToggle) takes the same fold in its heading.
 */
export interface FindingFold {
  folded: boolean;
  toggle: () => void;
  /** What the fold's buttons name the card by, for a screen reader. */
  subject: string;
  exclusion: FindingExclusion | null;
  /** What tells a folded card apart from another card of its gene. */
  summary?: React.ReactNode;
}

const FindingCard: React.FC<{
  /** The heading row's left part: GeneDiseaseHeading, or a headline led by its CardCollapseToggle. */
  heading: React.ReactNode;
  /** The heading row's right part: the classification or status chips. */
  tags?: React.ReactNode;
  /** Between the heading and the columns: the review's tags and note (ReviewAnnotations). */
  subhead?: React.ReactNode;
  fold: FindingFold;
  columns: FindingColumn[];
  /** A line under the columns, for what the whole finding needs said (not the review's note). */
  note?: React.ReactNode;
  actions?: React.ReactNode;
  links?: React.ReactNode;
  /** Below the footer: further detail (FindingMore on a variant list's card). */
  more?: React.ReactNode;
  rail?: FindingRail;
  className?: string;
  'aria-label'?: string;
}> = ({
  heading,
  tags,
  subhead,
  fold,
  columns,
  note,
  actions,
  links,
  more,
  rail = 'neutral',
  className,
  ...rest
}) => (
  <article
    aria-label={rest['aria-label']}
    className={[
      'variant-card finding-card',
      rail === 'neutral' ? null : `variant-card--clinvar-${rail}`,
      className,
      fold.exclusion ? 'variant-card--excluded' : null,
      fold.folded ? 'variant-card--collapsed' : null,
    ]
      .filter(Boolean)
      .join(' ')}
  >
    <div className="variant-card-head">
      {heading}
      {tags ? <div className="variant-card-headtags">{tags}</div> : null}
    </div>
    {fold.exclusion ? (
      <ExcludedCardBar
        subject={fold.subject}
        tagMetadata={fold.exclusion.tagMetadata}
        expanded={!fold.folded}
        onToggleExpanded={fold.toggle}
        onUndoExclude={fold.exclusion.onUndo}
        readOnly={fold.exclusion.readOnly}
        pending={fold.exclusion.pending}
      />
    ) : fold.folded && fold.summary ? (
      <p className="variant-card-collapsed-summary">{fold.summary}</p>
    ) : null}
    {fold.folded ? null : (
      <>
        {subhead}
        <div className="variant-card-cols">
          {columns.map((column) => (
            <section key={column.key} className="variant-card-col" aria-label={column.label}>
              {column.label === undefined ? <p className="variant-card-col-title">{column.title}</p> : null}
              {column.content}
            </section>
          ))}
        </div>
        {note}
        {actions || links ? (
          <div className="variant-card-footer">
            <div className="variant-card-quick">{actions}</div>
            {links}
          </div>
        ) : null}
        {more}
      </>
    )}
  </article>
);

export interface FindingGenomeLink {
  href: string;
  /** The accessible name: where the view opens. */
  label: string;
}

/**
 * A card's links, always in one order at the right of its footer: IGV, Chromosome view,
 * OMIM, then what the kind of finding adds (DECIPHER; MITOMAP, MitImpact, VarSome). The
 * genome views open a tab, as they leave the list behind; OMIM and the others leave CoGA.
 */
export const FindingLinks: React.FC<{
  igv?: FindingGenomeLink | null;
  chromosome?: FindingGenomeLink | null;
  omim?: string | null;
  children?: React.ReactNode;
}> = ({ igv, chromosome, omim, children }) => (
  <div className="variant-card-nav">
    {igv ? (
      <GenomeWorkspaceLink
        to={igv.href}
        className="variant-card-resource variant-card-resource--clinical"
        label={igv.label}
      >
        IGV
      </GenomeWorkspaceLink>
    ) : null}
    {chromosome ? (
      <GenomeWorkspaceLink
        to={chromosome.href}
        className="variant-card-resource variant-card-resource--clinical"
        label={chromosome.label}
      >
        Chromosome view
      </GenomeWorkspaceLink>
    ) : null}
    {omim ? (
      <a
        href={omim}
        target="_blank"
        rel="noreferrer"
        className="variant-card-resource variant-card-resource--clinical"
      >
        OMIM
      </a>
    ) : null}
    {children}
  </div>
);

/**
 * A card's further detail below its footer, built only while it is open: "More annotations &
 * detail" on the small-variant and SV cards, "Allele evidence" on a repeat's.
 */
export const FindingMore: React.FC<{
  title?: string;
  open: boolean;
  onToggle: (open: boolean) => void;
  children: React.ReactNode;
}> = ({ title = 'More annotations & detail', open, onToggle, children }) => (
  <details className="variant-card-more" open={open} onToggle={(event) => onToggle(event.currentTarget.open)}>
    <summary>{title}</summary>
    {open ? <div className="variant-card-more-grid">{children}</div> : null}
  </details>
);

export default FindingCard;
