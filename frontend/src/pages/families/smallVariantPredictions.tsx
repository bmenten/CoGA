import { pp2MissenseZ } from '../../lib/acmg/evaluate';
import {
  alphaMissenseTone,
  caddTone,
  polyphenTone,
  revelTone,
  siftTone,
  spliceAiTone,
} from './inSilicoTones';
import PredictorMark, {
  ALPHA_MISSENSE_CLASS_READING,
  SEQR_THRESHOLDS,
  SPLICEAI_THRESHOLDS,
  type PredictorReading,
} from './PredictorMark';
import { formatPredictionScore, formatScore, formatSpliceAi, formatTokenLabel } from './smallVariantResultUtils';
import type { SmallVariant } from './smallVariantTypes';

/**
 * A reading as a variant card lists it, with the page that tells more of it where there is one
 * (SpliceAI Lookup for the variant, gnomAD's gene page for the gene's constraint), and where
 * the value comes from when that needs saying.
 */
export type PredictionRow = PredictorReading & { link?: { href: string; title: string }; source?: string };

const alphaMissenseValue = (variant: SmallVariant): string | null => {
  // AlphaMissense arrives as two first-class fields: annotation_extra holds the annotation's
  // own spellings, not the VEP ones.
  const score =
    typeof variant.alpha_missense_pathogenicity === 'number'
      ? formatScore(variant.alpha_missense_pathogenicity, 3)
      : null;
  const variantClass = formatTokenLabel(variant.alpha_missense_class || undefined);
  if (score && variantClass !== '—') return `${score} · ${variantClass}`;
  return score || (variantClass !== '—' ? variantClass : null);
};

const present = (rows: Array<PredictionRow | null>) => rows.filter((row): row is PredictionRow => Boolean(row));

/**
 * A small variant's predictions and its gene's constraint, each with a mark for how its value
 * reads (pLI and missense Z describe the gene, not the variant, and have none). The card's In
 * silico column holds REVEL, AlphaMissense, SpliceAI and the gene's constraint; CADD, SIFT and
 * PolyPhen are under its "More annotations & detail". `shownExtraKeys` are the annotation_extra
 * keys a row shows, which the card's other annotations then leave out.
 */
export const variantPredictions = (
  variant: SmallVariant,
  links: { spliceAi?: string; gnomadGene?: string },
): { column: PredictionRow[]; more: PredictionRow[]; shownExtraKeys: string[] } => {
  const gene = variant.gene || variant.gene_id || 'the gene';
  const constraintLink = links.gnomadGene
    ? { href: links.gnomadGene, title: `Open ${gene}'s constraint in gnomAD` }
    : undefined;
  const alphaMissense = alphaMissenseValue(variant);
  // The value PP2 reads: the card and the ACMG suggestion show the same one.
  const missenseZ = pp2MissenseZ(variant);
  return {
    shownExtraKeys: missenseZ?.source === 'vcf' ? ['gene_missense_z'] : [],
    column: present([
      typeof variant.revel === 'number'
        ? { label: 'REVEL', value: formatScore(variant.revel), tone: revelTone(variant.revel), basis: SEQR_THRESHOLDS }
        : null,
      alphaMissense
        ? {
            label: 'AlphaMissense',
            value: alphaMissense,
            tone: alphaMissenseTone(variant.alpha_missense_pathogenicity, variant.alpha_missense_class),
            basis:
              typeof variant.alpha_missense_pathogenicity === 'number'
                ? SEQR_THRESHOLDS
                : ALPHA_MISSENSE_CLASS_READING,
          }
        : null,
      typeof variant.spliceai_max === 'number'
        ? {
            label: 'SpliceAI',
            value: formatSpliceAi(variant) ?? '—',
            tone: spliceAiTone(variant.spliceai_max),
            basis: SPLICEAI_THRESHOLDS,
            link: links.spliceAi ? { href: links.spliceAi, title: 'Open this variant in SpliceAI Lookup' } : undefined,
          }
        : null,
      typeof variant.gene_pli === 'number'
        ? { label: 'pLI', value: formatScore(variant.gene_pli, 3), tone: null, link: constraintLink }
        : null,
      missenseZ
        ? {
            label: 'Missense Z',
            value: formatScore(missenseZ.value),
            tone: null,
            link: constraintLink,
            source: missenseZ.source === 'vcf'
              ? "gnomAD's missense Z from the VCF (MISSENSE_Z): the gene profile holds none"
              : "gnomAD's missense Z from the gene profile",
          }
        : null,
    ]),
    more: present([
      typeof variant.cadd_phred === 'number'
        ? { label: 'CADD', value: formatScore(variant.cadd_phred), tone: caddTone(variant.cadd_phred), basis: SEQR_THRESHOLDS }
        : null,
      variant.sift
        ? { label: 'SIFT', value: formatPredictionScore(variant.sift), tone: siftTone(variant.sift), basis: SEQR_THRESHOLDS }
        : null,
      variant.polyphen
        ? {
            label: 'PolyPhen',
            value: formatPredictionScore(variant.polyphen),
            tone: polyphenTone(variant.polyphen),
            basis: SEQR_THRESHOLDS,
          }
        : null,
    ]),
  };
};

/** Readings as a card lists them: the label, then the value after its mark, linked where it has a page. */
export function PredictionList({ rows, className }: { rows: PredictionRow[]; className: string }) {
  return (
    <dl className={className}>
      {rows.map((row) => (
        <div key={row.label} className="variant-card-detail-row">
          <dt title={row.source}>{row.label}</dt>
          <dd>
            <PredictorMark reading={row} />
            {row.link ? (
              <a
                href={row.link.href}
                target="_blank"
                rel="noreferrer"
                className="variant-card-resource variant-card-resource--clinical"
                title={row.link.title}
              >
                {row.value}
              </a>
            ) : (
              row.value
            )}
          </dd>
        </div>
      ))}
    </dl>
  );
}
