// The check for small variants ClinVar calls (likely) pathogenic (REQ-TRACE-016), worded alike in the
// sign-out's dialogs, the hand-over and the signed version (`signed_record_known_pathogenic.py`).

import type {
  SnapshotKnownPathogenic,
  SnapshotKnownPathogenicCarrier,
  SnapshotKnownPathogenicVariant,
} from '../../lib/apiSchema.generated';
import { clinvarReleaseLabel } from '../../lib/clinvar';
import { countOf, plural } from '../../lib/countOf';
import { joinWithAnd } from '../../lib/format';
import { formatPercent } from './mitoVariantFormat';
import { describeGenePanel } from './signedReferenceWording';

/** A carrier's call with what it is: "PROBAND 0/1 (7.0% of 812 reads, failed strand_bias)". */
const carrierWords = ({ sample, genotype, depth, fraction, failed_filters }: SnapshotKnownPathogenicCarrier): string => {
  const reads = depth === null ? null : countOf(depth, 'read');
  const share = fraction === null ? reads : [formatPercent(fraction), reads].filter(Boolean).join(' of ');
  const call = [share, failed_filters.length ? `failed ${failed_filters.join(', ')}` : null].filter(Boolean);
  return `${sample} ${genotype}${call.length ? ` (${call.join(', ')})` : ''}`;
};

const secondHitWords = ({ second_hit }: SnapshotKnownPathogenicVariant): string | null => {
  if (!second_hit) return null;
  const words = [
    second_hit.variants.length ? `possible second hit: ${second_hit.variants.join(', ')}` : null,
    second_hit.structural_variants_read ? null : 'the SVs could not be read for a second hit',
  ].filter(Boolean);
  return words.join('; ') || 'one copy, no possible second hit found';
};

const secondaryFindingWords = ({ secondary_finding }: SnapshotKnownPathogenicVariant): string | null => {
  if (!secondary_finding) return null;
  const { gene, list_version: version, variants_to_report: asks, possible } = secondary_finding;
  const list = `ACMG SF list${version ? ` v${version}` : ''}`;
  if (possible) return `possible secondary finding (${gene}, ${list}${asks ? `: ${asks}` : ''})`;
  return `${gene} is on the ${list}, which asks for ${asks}`;
};

/** What the check found of a variant: "PROBAND 0/1 (48.0% of 31 reads); ClinVar Pathogenic, 2 stars". */
export const describeKnownPathogenic = (variant: SnapshotKnownPathogenicVariant): string =>
  [
    variant.carriers.map(carrierWords).join(', '),
    `ClinVar ${variant.clinvar.classification.replace(/_/g, ' ')}, ${plural(variant.clinvar.stars, 'star')}`,
    secondHitWords(variant),
    secondaryFindingWords(variant),
  ]
    .filter(Boolean)
    .join('; ');

const everyGeneReason = ({ every_gene, panels_not_held }: SnapshotKnownPathogenic): string => {
  switch (every_gene) {
    case null:
      return 'in the genes of the marked searches and on the mtDNA';
    case 'no_marked_search':
      return 'in every gene, as no search was marked';
    case 'marks_not_read':
      return 'in every gene, as the marked searches could not be read';
    case 'panel_not_held':
      return `in every gene, as CoGA no longer held the genes of ${joinWithAnd(panels_not_held.map(describeGenePanel))}`;
  }
};

/** What was read: "ClinVar 2026-11-01, from 2 stars, in the genes of the marked searches and on the mtDNA." */
export const knownPathogenicScope = (check: SnapshotKnownPathogenic): string =>
  `${clinvarReleaseLabel(check.clinvar_release)}, from ${plural(check.min_stars, 'star')}, ${everyGeneReason(check)}.`;

/** Of whom the analysis holds no small variant, so that the check says nothing of them; null for nobody. */
export const knownPathogenicNotChecked = ({ without_calls }: SnapshotKnownPathogenic): string | null =>
  without_calls.length ? `Not checked, without a small-variant call: ${without_calls.join(', ')}.` : null;

/** How many carried variants nobody reviewed are not named, by reason. */
export const knownPathogenicLeftOut = ({ left_out, min_stars }: SnapshotKnownPathogenic): string => {
  const counted: [number, string][] = [
    [left_out.recessive_carriers, 'with one copy in a recessive gene and no possible second hit'],
    [left_out.fewer_stars, `with fewer than ${plural(min_stars, 'star')}`],
    [left_out.outside_searches, 'outside the marked searches'],
  ];
  const words = counted.filter(([count]) => count).map(([count, reason]) => `${count} ${reason}`);
  return `Not reviewed and not named: ${words.join(', ') || 'none'}.`;
};
