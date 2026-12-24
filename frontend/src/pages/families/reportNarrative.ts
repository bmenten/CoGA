// Pure text-generation helpers that turn a reviewed small variant into the
// full-sentence prose used by the family report template. Kept free of React so
// the wording can be unit-tested in isolation.

import { ACMG_CRITERIA_BY_CODE, STRENGTH_LABELS, type AcmgStrength } from '../../lib/acmg';
import type { AcmgClassificationPayload } from '../../lib/apiSchema.generated';
import { formatCnvPoints } from '../../lib/cnvAcmg/format';
import { formatLocus, formatPredictionScore } from './smallVariantResultUtils';
import type { FamilyMember, SmallVariant } from './smallVariantTypes';
import { normalizeReviewClassification } from './smallVariantTags';
import { svParentsText, svWithParents } from './structuralVariantParents';
import type { StructuralVariant } from './structuralVariantSearch';
import { memberLabel } from '../../lib/familyMembers';
import { joinWithAnd } from '../../lib/format';

export type Zygosity =
  | 'homozygous'
  | 'heterozygous'
  | 'hemizygous'
  | 'reference'
  | 'unknown';

const parseGenotype = (gt?: string): string[] => {
  if (!gt) return [];
  return gt
    .split(/[/|]/)
    .map((allele) => allele.trim())
    .filter((allele) => allele.length > 0);
};

export const describeZygosity = (gt?: string): Zygosity => {
  const alleles = parseGenotype(gt);
  if (alleles.length === 0 || alleles.every((allele) => allele === '.')) {
    return 'unknown';
  }
  const altAlleles = alleles.filter((allele) => allele !== '0' && allele !== '.');
  if (altAlleles.length === 0) {
    return 'reference';
  }
  if (alleles.length === 1) {
    return 'hemizygous';
  }
  if (altAlleles.length === alleles.length) {
    return 'homozygous';
  }
  return 'heterozygous';
};

// Human-friendly consequence: "missense_variant&splice_region_variant" →
// "missense variant / splice region variant".
export const humanizeEffect = (effect?: string | null): string => {
  if (!effect) return 'sequence variant';
  return effect
    .split(/[&,]/)
    .map((part) => part.trim().replace(/_/g, ' '))
    .filter(Boolean)
    .join(' / ');
};

export const formatAlleleFrequency = (value: number): string => {
  if (value === 0) return '0';
  if (value < 0.0001) return value.toExponential(2);
  const fixed = value.toFixed(5).replace(/0+$/, '').replace(/\.$/, '');
  return fixed || String(value);
};

export const describeGnomadFrequency = (variant: SmallVariant): string => {
  const af = variant.gnomad_af;
  // An unread frequency may be higher than a rare one that was read.
  if (variant.gnomad_af_unread.length && (af ?? 0) < 0.0001) {
    return `has several gnomAD allele frequencies in its annotation, of which none is read (${variant.gnomad_af_unread.join('; ')})`;
  }
  if (af === undefined || af === null) {
    return 'has no reported gnomAD allele frequency';
  }
  if (af === 0) {
    return 'is absent from gnomAD';
  }
  const freq = formatAlleleFrequency(af);
  const hom =
    variant.gnomad_hom_count && variant.gnomad_hom_count > 0
      ? ` with ${variant.gnomad_hom_count} homozygote${variant.gnomad_hom_count === 1 ? '' : 's'}`
      : '';
  if (af < 0.0001) {
    return `is extremely rare in gnomAD (allele frequency ${freq}${hom})`;
  }
  if (af < 0.01) {
    return `is rare in gnomAD (allele frequency ${freq}${hom})`;
  }
  return `is present in gnomAD at an allele frequency of ${freq}${hom}`;
};

export type InSilicoPrediction = { label: string; value: string };

export const collectInSilicoPredictions = (variant: SmallVariant): InSilicoPrediction[] => {
  const predictions: InSilicoPrediction[] = [];
  if (variant.cadd_phred !== undefined && variant.cadd_phred !== null) {
    predictions.push({ label: 'CADD', value: variant.cadd_phred.toFixed(1) });
  }
  if (variant.revel !== undefined && variant.revel !== null) {
    predictions.push({ label: 'REVEL', value: variant.revel.toFixed(3) });
  }
  // Written as the cards write them, "deleterious low confidence (0.03)": the draft printed
  // VEP's "deleterious_low_confidence(0.03)".
  if (variant.sift) {
    predictions.push({ label: 'SIFT', value: formatPredictionScore(variant.sift) });
  }
  if (variant.polyphen) {
    predictions.push({ label: 'PolyPhen', value: formatPredictionScore(variant.polyphen) });
  }
  if (variant.spliceai_max !== undefined && variant.spliceai_max !== null) {
    predictions.push({ label: 'SpliceAI', value: variant.spliceai_max.toFixed(2) });
  }
  return predictions;
};

export const describeInSilico = (variant: SmallVariant): string => {
  const predictions = collectInSilicoPredictions(variant);
  if (predictions.length === 0) {
    return 'No in silico pathogenicity predictions were available for this variant.';
  }
  const parts = predictions.map((prediction) => `${prediction.label} ${prediction.value}`);
  return `In silico predictors report ${joinWithAnd(parts)}.`;
};

export const describeClinvar = (variant: SmallVariant): string | null => {
  const clinvar = variant.clinvar?.trim();
  if (!clinvar) return null;
  return `ClinVar reports this variant as ${clinvar.replace(/_/g, ' ')}.`;
};

const isAffected = (member: FamilyMember): boolean =>
  Boolean(member.affected) || member.clinical_status === 'affected';

const findProband = (members: FamilyMember[]): FamilyMember | undefined =>
  members.find((member) => (member.role || '').toLowerCase() === 'proband') ??
  members.find(isAffected) ??
  members[0];

const genotypeForSample = (variant: SmallVariant, sampleId: string): string | undefined =>
  variant.genotypes.find((genotype) => genotype.sample === sampleId)?.gt;

// "A heterozygous missense variant, BRCA1 c.123A>G (p.Lys41Arg), was identified
//  at chr17:43,000,000 (rs123) in the proband (S1)."
export const buildVariantSentence = (
  variant: SmallVariant,
  members: FamilyMember[],
): string => {
  const gene = variant.gene || variant.gene_id || 'an intergenic region';
  const effect = humanizeEffect(variant.effect);
  const proband = findProband(members);
  const probandGt = proband ? genotypeForSample(variant, proband.sample_id) : undefined;
  const zygosity = describeZygosity(probandGt);
  const zygosityWord = zygosity === 'unknown' || zygosity === 'reference' ? '' : `${zygosity} `;

  const hgvs = [variant.hgvsc, variant.hgvsp ? `(${variant.hgvsp})` : '']
    .filter(Boolean)
    .join(' ');
  const variantName = [gene, hgvs].filter(Boolean).join(' ');
  const rsid = variant.rsid ? ` (${variant.rsid})` : '';
  const probandClause = proband ? ` in the ${memberLabel(proband)}` : '';

  return `A ${zygosityWord}${effect}, ${variantName}, was identified at ${formatLocus(
    variant,
  )}${rsid}${probandClause}.`;
};

export const buildSegregationSentence = (
  variant: SmallVariant,
  members: FamilyMember[],
): string | null => {
  if (members.length === 0) return null;
  const clauses = members
    .map((member) => {
      const zygosity = describeZygosity(genotypeForSample(variant, member.sample_id));
      const affected = isAffected(member) ? 'affected' : 'unaffected';
      const call =
        zygosity === 'unknown'
          ? 'no confident call'
          : zygosity === 'reference'
            ? 'wild-type'
            : zygosity;
      return `${call} in the ${affected} ${memberLabel(member)}`;
    })
    .filter(Boolean);
  if (clauses.length === 0) return null;
  return `Within the family, the variant is ${joinWithAnd(clauses)}.`;
};

export type ReportCriterion = {
  code: string;
  name: string;
  description: string;
  direction: 'pathogenic' | 'benign';
  strengthLabel: string;
  evidence: string | null;
  /** What the analyst wrote for it, and the PubMed numbers it rests on. */
  note: string | null;
  pmids: string[];
};

/** The accepted criteria of an ACMG classification, the ones it rests on, named from the catalogue. */
export const collectReportCriteria = (acmg: AcmgClassificationPayload | null | undefined): ReportCriterion[] =>
  (acmg?.criteria ?? [])
    .filter((criterion) => criterion.accepted)
    .map((criterion) => {
      const def = ACMG_CRITERIA_BY_CODE[criterion.code as keyof typeof ACMG_CRITERIA_BY_CODE];
      const strengthLabel = STRENGTH_LABELS[criterion.strength as AcmgStrength] || criterion.strength;
      return {
        code: criterion.code,
        name: def?.name ?? criterion.code,
        description: def?.description ?? '',
        direction: def?.direction ?? 'pathogenic',
        strengthLabel,
        evidence: criterion.evidence ?? null,
        note: criterion.note ?? null,
        pmids: criterion.pmids ?? [],
      } satisfies ReportCriterion;
    });

/**
 * A reported variant's class as the report shows it, live and signed (the owner's decision of
 * 2026-11-10): the class its review shows by the one rule of the family page
 * (normalizeReviewClassification), and beside it the scoring's class when that is another.
 */
export interface ReportedClass {
  /** The class the review shows; null: *Not classified*. */
  shown: string | null;
  /**
   * The scoring's class (the ACMG record's of a small variant, the ClinGen CNV scoring's of an
   * SV) when it is not the class shown; null when there is no scoring or it is that class.
   */
  score: string | null;
  /** The scoring's points as the report writes them ("8", "+1.00"); null when none. */
  points: string | null;
}

/**
 * The scoring's class beside the class shown: null when there is none, or when it is the class
 * shown, compared whatever their case: the classification is free text.
 */
export const scoreBesideClass = (shown: string | null, scored: string | null | undefined): string | null => {
  const score = scored?.trim() || null;
  if (!score) return null;
  return shown?.trim().toLowerCase() === score.toLowerCase() ? null : score;
};

/** A reported small variant's class on the live report: its review's, the ACMG score beside it. */
export const reportedSmallVariantClass = (variant: SmallVariant): ReportedClass => {
  const shown = normalizeReviewClassification(variant.review?.classification, variant.review?.tags) || null;
  const points = variant.review?.acmg?.point_total;
  return {
    shown,
    score: scoreBesideClass(shown, variant.review?.acmg?.classification),
    points: typeof points === 'number' ? String(points) : null,
  };
};

/**
 * A reported SV's class on the live report: its review's, as the SV page shows it, and the
 * ClinGen CNV scoring beside it as the score, never as the class.
 */
export const reportedStructuralVariantClass = (variant: StructuralVariant): ReportedClass => {
  const shown = normalizeReviewClassification(variant.review?.classification, variant.review?.tags) || null;
  const points = variant.review?.cnv_acmg?.point_total;
  return {
    shown,
    score: scoreBesideClass(shown, variant.review?.cnv_acmg?.classification),
    points: typeof points === 'number' ? formatCnvPoints(points) : null,
  };
};

// --- Structural-variant narrative -----------------------------------------

/** An SV's length without its sign: in bp up to 1 kb, then kb and Mb with one decimal. */
export const formatStructuralLengthText = (length?: number | null): string | null => {
  if (typeof length !== 'number' || !Number.isFinite(length)) return null;
  const value = Math.abs(length);
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)} Mb`;
  if (value > 1_000) return `${(value / 1_000).toFixed(1)} kb`;
  return `${value} bp`;
};

// A and an as the words are said: an before a vowel, and before a number said with one
// (8, 11 and 18, as eight, eleven and eighteen and the numbers they begin).
const indefiniteArticle = (phrase: string): string =>
  /^([aeiou]|8|1[18](?!\d))/i.test(phrase) ? 'An' : 'A';

// The types of a translocation, which has no length.
const TRANSLOCATION_TYPES = new Set(['BND', 'TRA']);

const STRUCTURAL_TYPE_LABELS: Record<string, string> = {
  DEL: 'deletion',
  DUP: 'duplication',
  INS: 'insertion',
  INV: 'inversion',
  BND: 'breakend / translocation',
  TRA: 'translocation',
  CNV: 'copy-number variant',
};

export const structuralTypeLabel = (type?: string): string => {
  if (!type) return 'structural variant';
  return STRUCTURAL_TYPE_LABELS[type.trim().toUpperCase()] || `${type} structural variant`;
};

export const buildStructuralVariantSentence = (variant: StructuralVariant): string => {
  const typeLabel = structuralTypeLabel(variant.type);
  // A translocation has no size: the sentence read "A 0 bp breakend".
  const translocation = TRANSLOCATION_TYPES.has((variant.type || '').trim().toUpperCase());
  const size = translocation ? null : formatStructuralLengthText(variant.length);
  const described = size ? `${size} ${typeLabel}` : typeLabel;
  const unknownSize = !translocation && !size ? ' of unknown size' : '';
  const locus = `${variant.chr}:${variant.start.toLocaleString()}-${variant.end.toLocaleString()}`;
  const geneClause = variant.gene
    ? ` overlapping ${variant.gene}`
    : ' in an intergenic region';
  const remoteClause =
    variant.remote_chr && variant.remote_start
      ? ` with a remote breakpoint at ${variant.remote_chr}:${variant.remote_start.toLocaleString()}`
      : '';
  return `${indefiniteArticle(described)} ${described}${unknownSize} at ${locus}${geneClause}${remoteClause}.`;
};

export const describeStructuralFrequency = (variant: StructuralVariant): string => {
  const controlAf = variant.annotation_extra?.control_af;
  const populationAf = variant.annotation_extra?.population_af;
  const parts: string[] = [];
  if (typeof controlAf === 'number') {
    parts.push(`control cohort allele frequency ${formatAlleleFrequency(controlAf)}`);
  }
  if (typeof populationAf === 'number') {
    parts.push(`population allele frequency ${formatAlleleFrequency(populationAf)}`);
  }
  if (!parts.length) return 'has no reported control or population allele frequency';
  return `has a ${joinWithAnd(parts)}`;
};

// How the report names an SV's inheritance, which the server reads from the parents' calls
// (structural_variant_inheritance), comma-joined when its children differ.
const STRUCTURAL_INHERITANCE_PHRASES: Partial<Record<string, string>> = {
  de_novo: 'de novo',
  maternal: 'inherited from the mother',
  paternal: 'inherited from the father',
  inherited: 'carried by both parents',
};

/** The SV's inheritance in a sentence; without one, what the parents show of it, where their own
 * calls are read (`svParentsText`). */
export const buildStructuralSegregationSentence = (variant: StructuralVariant): string | null => {
  const phrases = (variant.annotation_extra?.inheritance ?? '')
    .split(',')
    .map((value) => STRUCTURAL_INHERITANCE_PHRASES[value.trim()])
    .filter((phrase): phrase is string => Boolean(phrase));
  if (!phrases.length) return svParentsText(svWithParents(variant));
  return `The parents' calls show it as ${joinWithAnd(phrases)}.`;
};
