import { clinvarLowPenetrance, clinvarRiskAllele } from '../../lib/clinvar';

const QUALIFIERS = [
  {
    label: 'Low penetrance',
    applies: clinvarLowPenetrance,
    title: 'ClinVar classifies this allele with low penetrance: a carrier without the disorder is expected.',
  },
  {
    label: 'Risk allele',
    applies: clinvarRiskAllele,
    title: 'ClinVar classifies this allele as a risk allele: it raises the risk of a disorder rather than causing it.',
  },
] as const;

/**
 * Beside a card's ClinVar chip, a chip for each qualifier CoGA's ClinVar release gives the
 * allele's classification: low penetrance, a risk allele. Nothing for an allele without one.
 */
export default function ClinvarQualifierChips({ clinvar }: { clinvar?: string | null }) {
  return (
    <>
      {QUALIFIERS.filter((qualifier) => qualifier.applies(clinvar)).map((qualifier) => (
        <span key={qualifier.label} className="variant-card-chip variant-card-chip--warning" title={qualifier.title}>
          {qualifier.label}
        </span>
      ))}
    </>
  );
}
