import type { RankedBy, SmallVariantPriority } from './smallVariantTypes';
import { SEGREGATION_MODE_LABELS } from './smallVariantResultUtils';

/**
 * The score a list ranked by `rankedBy` reads: the combined priority, or the variant score alone
 * for a list ranked by it, so a column of scores reads in the order of its ranks.
 */
export const shownScore = (priority: SmallVariantPriority, rankedBy: RankedBy = null) =>
  rankedBy === 'variant_score'
    ? { label: 'Variant score', value: priority.variant_score.toFixed(2) }
    : { label: 'Priority', value: priority.combined_score.toFixed(2) };

/**
 * A prioritised variant's priority breakdown: in the popover of its score (VariantScoreBadge) and
 * under a small variant's More annotations & detail; on a structural variant's card, under its
 * heading. It leads with the score the page is ranked by (`rankedBy`) beside the rank, and lists
 * the other among the metrics.
 */
export default function VariantPriorityBlock({
  priority,
  rankedBy = null,
}: {
  priority: SmallVariantPriority;
  rankedBy?: RankedBy;
}) {
  const byVariantScore = rankedBy === 'variant_score';
  const score = shownScore(priority, rankedBy);
  const modes = (priority.segregation_modes || [])
    .map((mode) => SEGREGATION_MODE_LABELS[mode] || mode)
    .join(', ');
  // Dominant with incomplete penetrance where penetrance is known to be reduced (the gene is on
  // the current gene penetrance list, or ClinVar says low penetrance): the ranking weighs it as
  // dominant (variant_prioritization.segregation_weight), and the note says why.
  const reducedPenetrance = [
    priority.incomplete_penetrance_gene ? 'the gene is known for incomplete penetrance' : null,
    priority.clinvar_low_penetrance ? 'ClinVar classifies the variant with low penetrance' : null,
  ].filter(Boolean);
  const weighedAsDominant =
    reducedPenetrance.length > 0 && (priority.segregation_modes || []).includes('dominant_incomplete_penetrance');
  const matched = (priority.phenotype_matches || [])
    .map((match) => match.label || match.hpo_id)
    .slice(0, 5);

  const metrics: Array<[string, string]> = [
    byVariantScore
      ? ['Priority', priority.combined_score.toFixed(2)]
      : ['Variant', priority.variant_score.toFixed(2)],
    ['Pathogenicity', priority.pathogenicity_score.toFixed(2)],
    ['Rarity', priority.frequency_score.toFixed(2)],
    [
      'Phenotype',
      typeof priority.phenotype_score === 'number'
        ? priority.phenotype_score.toFixed(2)
        : 'n/a',
    ],
  ];

  return (
    <div className="variant-card-priority">
      <div className="variant-card-priority-head">
        <span className="variant-card-priority-score">
          {score.label} {score.value}
        </span>
        {priority.rank ? (
          <span className="variant-card-priority-rank">#{priority.rank}</span>
        ) : null}
        {matched.length ? (
          <span className="variant-card-priority-pheno" title="Matches the patient's phenotypes">
            ✦ phenotype match
          </span>
        ) : null}
      </div>
      <div className="variant-card-priority-metrics">
        {metrics.map(([label, value]) => (
          <span key={label} className="variant-card-priority-metric">
            <span className="variant-card-priority-metric-label">{label}</span>
            <span className="variant-card-priority-metric-value">{value}</span>
          </span>
        ))}
      </div>
      {modes ? (
        <p className="variant-card-priority-note">Inheritance: {modes}</p>
      ) : priority.segregation_weight >= 1 ? (
        <p className="variant-card-priority-note">
          Segregation not evaluated (no affected individuals flagged).
        </p>
      ) : (
        <p className="variant-card-priority-note">No compatible inheritance mode.</p>
      )}
      {weighedAsDominant ? (
        <p className="variant-card-priority-note">
          Weighed as dominant: {reducedPenetrance.join(' and ')}, so an unaffected carrier is expected.
        </p>
      ) : null}
      {matched.length ? (
        <p className="variant-card-priority-note">
          Phenotype match{priority.phenotype_gene ? ` (${priority.phenotype_gene})` : ''}:{' '}
          {matched.join(', ')}
        </p>
      ) : null}
    </div>
  );
}
