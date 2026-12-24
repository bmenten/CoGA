// In-silico (PP3/BP4), missense constraint (PP2), null-effect cautions (PVS1),
// ClinVar (PP5/BP6), and phenotype specificity (PP4) helpers for ACMG auto-evaluation.

import { ACMG_CRITERIA_BY_CODE } from './criteria';
import type { AcmgVariantInput } from './evaluate';
import type {
  AcmgCriterionCode,
  AcmgGeneContext,
  AcmgPhenotypeContext,
  AcmgStrength,
  AcmgSuggestion,
} from './types';

// REVEL → strength (ClinGen Sequence Variant Interpretation calibration, 2022).
const REVEL_PP3_STRONG = 0.932;
const REVEL_PP3_MODERATE = 0.773;
const REVEL_PP3_SUPPORTING = 0.644;
const REVEL_BP4_STRONG = 0.016;
const REVEL_BP4_MODERATE = 0.183;
const REVEL_BP4_SUPPORTING = 0.29;

// SpliceAI max delta score cut-offs, as ClinGen's splicing recommendations calibrate them (Walker
// et al. 2023, Am J Hum Genet 110:1046): 0.2 or more predicts a splice effect (PP3), 0.1 or less
// predicts none (BP4, and with it BP7), and a score in between says neither. The evidence is
// Supporting whatever the score. The variant cards colour SpliceAI by the same cut-offs.
export const SPLICEAI_PP3_SUPPORTING = 0.2;
export const SPLICEAI_NO_IMPACT = 0.1;

// gnomAD missense-Z constraint for PP2: a Z of 3.09 or more stands in for a gene with few benign
// missense variants, the threshold ClinGen's Sequence Variant Interpretation working group
// discusses for PP2.
export const PP2_MISSENSE_Z = 3.09;

// PP4 phenotype-specificity (Monarch Resnik best-match-average score in [0, 1]).
// Per ClinGen PP1/PP4 guidance, a more specific gene↔phenotype match warrants a
// stronger PP4. Auto caps at Moderate; the analyst may still raise it to Strong.
export const PP4_MODERATE_SCORE = 0.6; // highly specific match → PP4_Moderate
export const PP4_SUPPORTING_SCORE = 0.3; // meaningful match → PP4_Supporting

// Where the gnomAD missense Z PP2 reads comes from: the gene profile (the value the variant card
// shows as Missense Z and the ranking reads), else the VCF's own MISSENSE_Z, which the variant list
// serves in annotation_extra under the annotation's gene_missense_z. An ACMG save freezes the same
// value and source with the classification (backend small_variant_review_acmg.pp2_gene_missense_z).
export type MissenseZSource = 'gene_profile' | 'vcf';

export const MISSENSE_Z_SOURCE_NOTE: Record<MissenseZSource, string> = {
  gene_profile: 'from the gene profile',
  vcf: "from the VCF's MISSENSE_Z: the gene profile holds none",
};

const finiteNumber = (value: unknown): number | null =>
  typeof value === 'number' && Number.isFinite(value) ? value : null;

/** The gnomAD missense Z PP2 reads, and its source; null when neither holds a finite number. */
export function pp2MissenseZ(variant: AcmgVariantInput): { value: number; source: MissenseZSource } | null {
  const profile = finiteNumber(variant.gene_missense_z);
  if (profile !== null) return { value: profile, source: 'gene_profile' };
  const vcf = finiteNumber(variant.annotation_extra?.gene_missense_z);
  return vcf !== null ? { value: vcf, source: 'vcf' } : null;
}

/**
 * PP4 when the lookup it needs failed: surfaced for review, never auto-applied, and never
 * read as "no phenotype match".
 */
export function pp4NotAssessed(
  gene: AcmgGeneContext | undefined,
  phenotype: AcmgPhenotypeContext | undefined,
): AcmgSuggestion | null {
  const missing = [
    gene?.unavailable ? "the gene's HPO associations" : null,
    phenotype?.probandHpoUnavailable ? "the family's HPO terms" : null,
  ].filter(Boolean);
  if (!missing.length) return null;
  return {
    code: 'PP4',
    strength: 'supporting',
    evidence: `Not assessed: ${missing.join(' and ')} could not be loaded. Review the phenotype match by hand.`,
    disposition: 'consider',
  };
}

// PP4: phenotype specific for the gene. Scales strength from the Monarch
// gene↔proband phenotype score when present, otherwise falls back to a binary
// HPO-ID overlap at Supporting. Returns at most one suggestion.
export function pp4Suggestion(
  gene: AcmgGeneContext | undefined,
  phenotype: AcmgPhenotypeContext | undefined,
): AcmgSuggestion[] {
  const probandHpo = phenotype?.probandHpoIds ?? [];
  const geneHpo = new Set(gene?.geneHpoIds ?? []);
  const overlap = probandHpo.filter((id) => geneHpo.has(id));
  const score = phenotype?.phenotypeScore;
  // Without a usable score the overlap is all there is, and it needs both lookups.
  const notAssessed = score != null && score >= PP4_SUPPORTING_SCORE ? null : pp4NotAssessed(gene, phenotype);
  if (notAssessed) return [notAssessed];

  const matchedLabels = (phenotype?.phenotypeMatches ?? [])
    .map((m) => m.label || m.hpo_id)
    .filter(Boolean)
    .slice(0, 3);

  if (score != null && score >= PP4_SUPPORTING_SCORE) {
    const strength: AcmgStrength = score >= PP4_MODERATE_SCORE ? 'moderate' : 'supporting';
    const detail = matchedLabels.length ? ` Top matches: ${matchedLabels.join(', ')}.` : '';
    return [
      {
        code: 'PP4',
        strength,
        evidence: `Gene–phenotype specificity score ${score.toFixed(2)} (Monarch) supports a gene-specific phenotype.${detail}`,
        disposition: 'applies',
      },
    ];
  }

  // No usable score → fall back to direct HPO-ID overlap (Supporting).
  if (overlap.length) {
    return [
      {
        code: 'PP4',
        strength: 'supporting',
        evidence: `Proband HPO term(s) overlap the gene's phenotype (${overlap.length} shared).`,
        disposition: 'applies',
      },
    ];
  }
  return [];
}

export const isStartLoss = (effect: string | null | undefined): boolean =>
  (effect ?? '').toLowerCase().includes('start_lost');

// What casts doubt on a predicted null effect, for PVS1: LOFTEE's low-confidence call, its flags
// (SINGLE_EXON, NAGNAG_SITE, PHYLOCSF_WEAK …), VEP's NMD plugin predicting an escape from
// nonsense-mediated decay, and a lost start codon, which LOFTEE does not judge.
export function pvs1Doubts(
  variant: Pick<AcmgVariantInput, 'effect' | 'lof' | 'lof_flags' | 'nmd'>,
): string[] {
  const reasons: string[] = [];
  if (isStartLoss(variant.effect)) {
    reasons.push('a lost start codon counts at most Moderate (check the next in-frame start codon)');
  }
  if (variant.lof === 'LC') reasons.push('LOFTEE calls it low confidence');
  const flags = (variant.lof_flags ?? '').trim();
  if (flags) reasons.push(`LOFTEE flags it (${flags.replace(/&/g, ', ')})`);
  if ((variant.nmd ?? '').toLowerCase().includes('escap')) reasons.push('it is predicted to escape nonsense-mediated decay');
  return reasons;
}

// ClinVar's assertion as the PP5 / BP6 evidence says it: the classification in CoGA's release,
// the review status with its stars, and the conditions.
export function describeClinvar(
  variant: Pick<AcmgVariantInput, 'clinvar' | 'clinvar_review_status' | 'clinvar_stars' | 'clinvar_conditions'>,
): string {
  const { clinvar_stars: stars, clinvar_review_status: reviewStatus } = variant;
  const status = reviewStatus
    ? `${typeof stars === 'number' ? `${stars} star${stars === 1 ? '' : 's'}, ` : ''}${reviewStatus}`
    : null;
  const conditions = (variant.clinvar_conditions ?? []).filter(Boolean);
  return `ClinVar reports ${variant.clinvar}${status ? ` (${status})` : ''}${
    conditions.length ? ` for ${conditions.slice(0, 3).join('; ')}${conditions.length > 3 ? ' …' : ''}` : ''
  }`;
}

// In-silico evidence: a positive PP3/BP4 suggestion plus an explicit
// contraindication of the opposite criterion when the signal is clear. PP3 is one criterion:
// where REVEL supports it, REVEL alone sets its strength, and a predicted splice effect is named
// beside it without adding to it.
export function inSilicoSuggestions(variant: AcmgVariantInput): AcmgSuggestion[] {
  const { revel } = variant;
  // BP4 needs SpliceAI to predict no splice impact. Without a score it predicts nothing:
  // BP4 is then offered for review, never applied. Read as 0, a missing score would apply BP4
  // with "SpliceAI 0.00" as its evidence.
  const spliceScored = variant.spliceai_max != null;
  const splice = variant.spliceai_max ?? 0;
  const noSpliceScore = 'no SpliceAI score in the annotation — check the splice effect before applying';

  const spliceEffect = splice >= SPLICEAI_PP3_SUPPORTING;
  const noSpliceEffect = splice <= SPLICEAI_NO_IMPACT;

  const contra = (code: AcmgCriterionCode, evidence: string): AcmgSuggestion => ({
    code,
    strength: ACMG_CRITERIA_BY_CODE[code]?.defaultStrength ?? 'supporting',
    evidence,
    disposition: 'contraindicated',
  });

  if (revel != null) {
    if (revel >= REVEL_PP3_SUPPORTING) {
      const strength: AcmgStrength =
        revel >= REVEL_PP3_STRONG ? 'strong' : revel >= REVEL_PP3_MODERATE ? 'moderate' : 'supporting';
      return [
        {
          code: 'PP3',
          strength,
          evidence: `REVEL ${revel.toFixed(3)} supports a deleterious effect${spliceEffect ? `; SpliceAI ${splice.toFixed(2)}` : ''}.`,
          disposition: 'applies',
        },
        contra('BP4', `REVEL ${revel.toFixed(3)} is deleterious, not benign.`),
      ];
    }
    if (revel <= REVEL_BP4_SUPPORTING && noSpliceEffect) {
      const strength: AcmgStrength =
        revel <= REVEL_BP4_STRONG ? 'strong' : revel <= REVEL_BP4_MODERATE ? 'moderate' : 'supporting';
      return [
        spliceScored
          ? {
              code: 'BP4',
              strength,
              evidence: `REVEL ${revel.toFixed(3)} and SpliceAI ${splice.toFixed(2)} support no functional impact.`,
              disposition: 'applies',
            }
          : {
              code: 'BP4',
              strength,
              evidence: `REVEL ${revel.toFixed(3)} supports no functional impact, but ${noSpliceScore}.`,
              disposition: 'consider',
            },
        contra('PP3', `REVEL ${revel.toFixed(3)} is benign-leaning, not deleterious.`),
      ];
    }
  }

  if (spliceEffect) {
    return [
      {
        code: 'PP3',
        strength: 'supporting',
        evidence: `SpliceAI max delta ${splice.toFixed(2)} predicts a splice effect.`,
        disposition: 'applies',
      },
    ];
  }

  // The served field, not annotation_extra: AlphaMissense is only consulted when REVEL is absent
  // (an indeterminate REVEL score is never overridden by AlphaMissense), and BP4 requires a
  // SpliceAI score of SPLICEAI_NO_IMPACT or less.
  const amClass = String(variant.alpha_missense_class ?? '').toLowerCase();
  if (revel == null) {
    if (amClass.includes('pathogenic')) {
      return [{ code: 'PP3', strength: 'supporting', evidence: 'AlphaMissense class: likely pathogenic.', disposition: 'applies' }];
    }
    if (amClass.includes('benign') && noSpliceEffect) {
      return [
        spliceScored
          ? { code: 'BP4', strength: 'supporting', evidence: 'AlphaMissense class: likely benign.', disposition: 'applies' }
          : {
              code: 'BP4',
              strength: 'supporting',
              evidence: `AlphaMissense class: likely benign, but ${noSpliceScore}.`,
              disposition: 'consider',
            },
      ];
    }
  }

  // No in-silico prediction at all → the computational criteria are ruled out. Any
  // AlphaMissense class is a prediction: an ambiguous one is inconclusive, and leaves both
  // open below, never read as no prediction that rules them out.
  const hasAnyPrediction = revel != null || variant.spliceai_max != null || amClass.trim() !== '';
  if (!hasAnyPrediction) {
    const na = (code: AcmgCriterionCode): AcmgSuggestion => ({
      code,
      strength: 'supporting',
      evidence: 'No in-silico predictions available.',
      disposition: 'not_applicable',
    });
    return [na('PP3'), na('BP4')];
  }

  // Predictions exist but are inconclusive (REVEL in the grey zone, an ambiguous AlphaMissense
  // class) → leave neutral.
  return [];
}
