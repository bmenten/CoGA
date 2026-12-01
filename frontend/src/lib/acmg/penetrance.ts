import { clinvarLowPenetrance } from '../clinvar';
import { penetranceSources } from '../genePenetrance';
import type { AcmgVariantInput } from './evaluate';

/**
 * Why a homozygote in gnomAD need not be unaffected for this variant, so BS2 (observed in a
 * healthy adult where full penetrance is expected) is offered for review and never applied: its
 * gene is on the current list of genes known for incomplete penetrance, or ClinVar classifies it
 * with low penetrance (the owner's decision of 2026-12-01). Null where neither says so, which is
 * no sign of full penetrance either: neither source is complete.
 */
export function reducedPenetranceReason(
  variant: Pick<AcmgVariantInput, 'gene_incomplete_penetrance' | 'clinvar'>,
): string | null {
  const entry = variant.gene_incomplete_penetrance;
  const reasons = [
    entry ? `the gene is known for incomplete penetrance (${penetranceSources(entry)})` : null,
    clinvarLowPenetrance(variant.clinvar) ? 'ClinVar classifies it with low penetrance' : null,
  ].filter((reason): reason is string => reason !== null);
  return reasons.length ? reasons.join(' and ') : null;
}
