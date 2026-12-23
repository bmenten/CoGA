// What the parents of a child who carries an SV show of it, in words: their caller's own call of it, or
// that they have none, which does not show that the SV is de novo, with their depth over it as a number
// (structural_variant_inheritance.structural_parents). Read for the callers that call each sample apart;
// NeedlR states the parents' calls among the genotypes.

import type { SvParentOut } from '../../lib/apiSchema.generated';
import { coverageSourceLabel } from '../../lib/coverageSources';
import { joinWithAnd } from '../../lib/format';
import { formatLocus } from './smallVariantResultUtils';
import type { StructuralVariant } from './structuralVariantSearch';

/** An SV as its parents are read of it: a row of the SV list (`svWithParents`), or the evidence frozen
 * with its classification. */
export interface SvWithParents {
  chrom?: string | null;
  source?: string | null;
  inheritance?: string | null;
  parents?: SvParentOut[] | null;
}

export const svWithParents = (variant: StructuralVariant): SvWithParents => ({
  chrom: variant.chr,
  source: variant.source,
  inheritance: variant.annotation_extra?.inheritance,
  parents: variant.sv_parents,
});

/** The parent by role, and by sample where the family holds two of them. */
const named = (parent: SvParentOut, parents: SvParentOut[]): string =>
  parents.filter(({ role }) => role === parent.role).length > 1 ? `${parent.role} (${parent.sample})` : parent.role;

const callSentence = (
  parent: SvParentOut,
  call: NonNullable<SvParentOut['call']>,
  { chrom, source, inheritance }: SvWithParents,
  parents: SvParentOut[],
): string => {
  const locus = formatLocus({ chr: chrom ?? '', start: call.start, end: call.end });
  const overlap = call.overlap_percent === null ? '' : ` (${call.overlap_percent} % overlap)`;
  return [
    `The ${named(parent, parents)} has the same SV in ${parent.role === 'mother' ? 'her' : 'his'} own`,
    `${coverageSourceLabel(source ?? '')} calls: ${locus}${overlap}.`,
    // A parent's call gives no inheritance on a son's single X or Y, which is the other parent's.
    ...(inheritance ? [] : [`A son does not get this chromosome from his ${parent.role}.`]),
  ].join(' ');
};

const measured = ({ log2, bins }: NonNullable<SvParentOut['depth']>): string =>
  log2 === null
    ? 'not measured'
    : `${log2 < 0 ? '−' : '+'}${Math.abs(log2).toFixed(2)} (${bins} ${bins === 1 ? 'bin' : 'bins'})`;

/** The parents' calls of the SV, with who has none, as the mother's call does not show that the father
 * lacks it; or that no parent has one and what that leaves open, with their depth where it was read.
 * Null for an SV whose parents' own calls are not read. */
export const svParentsText = (sv: SvWithParents): string | null => {
  const parents = sv.parents ?? [];
  if (!parents.length) return null;
  const calls = parents.flatMap((parent) => (parent.call ? [callSentence(parent, parent.call, sv, parents)] : []));
  const uncalled = parents.filter((parent) => !parent.call).map((parent) => named(parent, parents));
  if (calls.length) {
    return [...calls, ...(uncalled.length ? [`No matching call in the ${joinWithAnd(uncalled)}.`] : [])].join(' ');
  }
  const depths = parents.flatMap((parent) => (parent.depth ? [`${named(parent, parents)} ${measured(parent.depth)}`] : []));
  const who = new Set(parents.map(({ role }) => role)).size > 1 ? 'parents' : parents[0].role;
  return [
    `No matching call in the ${who}. This does not show it is de novo.`,
    ...(depths.length ? [`Depth in the ${who} (log2): ${depths.join(', ')}.`] : []),
  ].join(' ');
};
