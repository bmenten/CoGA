import type { ClinvarCogaOut } from '../../lib/apiSchema.generated';
import { clinvarValueText, formatClinvarConflicting, formatClinvarStars } from '../../lib/clinvar';
import { formatTokenLabel, getClinvarTone } from './smallVariantResultUtils';
import type { SmallVariant } from './smallVariantTypes';
import { useHoverPopover } from './useHoverPopover';

/**
 * A small variant's ClinVar in CoGA's release, each ALT's (named by its ALT where the record has
 * several): its classification with its review stars, or why it has none; the review status; the
 * classifications a conflict was submitted as, with their submitters; and the conditions. The
 * ClinVar chip's popover and the card's More annotations & detail show the same section.
 */
export function ClinvarDetails({ values }: { values: readonly ClinvarCogaOut[] }) {
  const items = values.flatMap((value) => {
    const of = values.length > 1 ? ` of ${value.alt}` : '';
    const submitted = formatClinvarConflicting(value.conflicting);
    return [
      { label: `Classification${of}`, value: clinvarValueText(value) },
      value.review_status ? { label: `Review status${of}`, value: value.review_status } : null,
      submitted ? { label: `Submitted as${of}`, value: submitted } : null,
      value.conditions.length ? { label: `Conditions${of}`, value: value.conditions.join('; ') } : null,
    ].filter((item): item is { label: string; value: string } => item !== null);
  });
  return (
    <div className="variant-card-section variant-card-section--wide">
      <p className="variant-card-section-title">ClinVar</p>
      {items.length ? (
        <dl className="variant-card-detail-list variant-card-detail-list--wide">
          {items.map((item) => (
            <div key={item.label} className="variant-card-detail-row">
              <dt>{item.label}</dt>
              <dd>{item.value}</dd>
            </div>
          ))}
        </dl>
      ) : (
        <p className="variant-card-empty-note">No ClinVar release read.</p>
      )}
    </div>
  );
}

/**
 * The card's ClinVar chip: the classification of the shown ALT with its review stars, opening the
 * variant in ClinVar where it has a link, and its ClinVar details in a popover on hover or focus.
 */
export default function ClinvarChip({ variant, href }: { variant: SmallVariant; href?: string }) {
  const { anchorProps, popover } = useHoverPopover(<ClinvarDetails values={variant.clinvar_coga ?? []} />);
  const stars = formatClinvarStars(variant.clinvar_stars);
  const className = `variant-card-chip variant-card-chip--${getClinvarTone(variant.clinvar ?? undefined)}`;
  const label = (
    <>
      <span className="variant-card-chip-key">ClinVar</span>
      {formatTokenLabel(variant.clinvar)}
      {stars ? ` ${stars}` : null}
    </>
  );
  return (
    <>
      {href ? (
        <a href={href} target="_blank" rel="noreferrer" className={`${className} variant-card-chip--link`} {...anchorProps}>
          {label}
        </a>
      ) : (
        <span className={className} {...anchorProps}>
          {label}
        </span>
      )}
      {popover}
    </>
  );
}
