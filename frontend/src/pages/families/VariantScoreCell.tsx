import type { RankedBy, SmallVariantPriority } from './smallVariantTypes';
import VariantPriorityBlock, { shownScore } from './VariantPriorityBlock';
import { useHoverPopover } from './useHoverPopover';

/**
 * A variant's score, with ✦ where its gene matches the patient's phenotypes, and its whole
 * breakdown (VariantPriorityBlock) in a popover on hover or focus: the table's Score cell and the
 * card's priority line.
 */
export function VariantScoreBadge({
  priority,
  rankedBy = null,
}: {
  priority: SmallVariantPriority;
  rankedBy?: RankedBy;
}) {
  const score = shownScore(priority, rankedBy);
  const { anchorProps, popover } = useHoverPopover(<VariantPriorityBlock priority={priority} rankedBy={rankedBy} />);
  return (
    <>
      <span
        className="variant-priority-score"
        role="button"
        aria-label={`${score.label} ${score.value} — hover for the breakdown`}
        {...anchorProps}
      >
        {score.value}
        {priority.phenotype_matches.length ? (
          <span className="variant-priority-pheno" aria-hidden>
            ✦
          </span>
        ) : null}
      </span>
      {popover}
    </>
  );
}

/** The table's Score cell: the variant's score with its breakdown on hover, or a dash. */
export default function VariantScoreCell({
  variant,
  rankedBy = null,
}: {
  variant: { priority?: SmallVariantPriority | null };
  rankedBy?: RankedBy;
}) {
  return variant.priority ? (
    <td className="table-mono variant-score-cell">
      <VariantScoreBadge priority={variant.priority} rankedBy={rankedBy} />
    </td>
  ) : (
    <td className="table-mono">—</td>
  );
}
