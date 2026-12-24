import type { SvSecondHitFilterOut } from '../../lib/apiSchema.generated';

const LEFT_OUT = 'too common, too weakly called, or seen by depth alone';

/**
 * What the filter "Also hit by an SV" read (backend `resolve_sv_hit_genes`): how many SVs count as a
 * second hit, and how many that damage a gene in an affected person it left out. An empty list says
 * which of the two it is, never only that nothing matches.
 */
export const describeSvSecondHitFilter = ({ svs, left_out: leftOut }: SvSecondHitFilterOut): string => {
  if (svs === 0 && leftOut === 0) {
    return '“Also hit by an SV” kept no gene: no SV of this analysis damages a gene in an affected person, or no SVs are loaded.';
  }
  const kept =
    svs === 0
      ? '“Also hit by an SV” kept no gene.'
      : `“Also hit by an SV” kept the genes that ${svs.toLocaleString()} SV${svs === 1 ? ' damages' : 's damage'} in an affected person.`;
  if (leftOut === 0) return kept;
  const others = svs === 0 ? '' : ' more';
  return `${kept} ${leftOut.toLocaleString()}${others} ${leftOut === 1 ? 'was' : 'were'} left out: ${LEFT_OUT}.`;
};
