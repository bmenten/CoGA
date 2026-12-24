import type { CompoundHetSv } from './smallVariantTypes';

type PairOfAnSv = CompoundHetSv['pairs'][number];

// Read-backed phasing sees both alts on opposite haplotypes; segregation traces one hit
// to each parent; a variant called homozygous inside a deletion has no other copy. Say
// which, and claim none when the payload does not.
const transPhaseLabel = (evidence: PairOfAnSv['phase_evidence']): string => {
  if (evidence === 'only_copy') return 'Only copy: the other copy is deleted';
  if (evidence === 'read') return 'In trans · read-backed';
  if (evidence === 'segregation') return 'In trans · by segregation';
  return 'In trans';
};

/**
 * What the reads or the family's genotypes say of a pair in one gene: of two small variants, of a small
 * variant and an SV, or of two SVs. A cis pair never reaches the client: it is no candidate.
 */
export default function SecondHitPhaseChip({
  phase,
  phase_evidence: evidence,
}: Pick<PairOfAnSv, 'phase' | 'phase_evidence'>) {
  return phase === 'trans' ? (
    <span className="variant-card-chip variant-card-chip--success">{transPhaseLabel(evidence)}</span>
  ) : (
    <span className="variant-card-chip variant-card-chip--neutral">Not resolved by reads or segregation</span>
  );
}
