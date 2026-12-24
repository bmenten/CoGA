// Auto-evaluator: maps the data already on a variant (consequence, ClinVar,
// gnomAD frequency, in-silico scores) plus optional gene, phenotype and family context
// (the trio's calls, the Sample QC's parentage checks) to suggested ACMG criteria. Pure and
// side-effect free.
//
// Every result is a *suggestion* only — the analyst can uncheck or change any of them
// before saving. Criteria needing human judgement that we cannot derive from data
// (PS1, PS3, PM5, …) are never emitted.

import type { VariantOut } from '../apiSchema.generated';
import { clinvarClass } from '../clinvar';
import { bp7Suggestion } from './bp7';
import { ACMG_CRITERIA_BY_CODE } from './criteria';
import {
  MISSENSE_Z_SOURCE_NOTE,
  PP2_MISSENSE_Z,
  SPLICEAI_NO_IMPACT,
  SPLICEAI_PP3_SUPPORTING,
  describeClinvar,
  inSilicoSuggestions,
  pp2MissenseZ,
  pp4NotAssessed,
  pp4Suggestion,
  pvs1Caution,
} from './inSilico';
import type { MissenseZSource } from './inSilico';
import { evaluatePopulationCriteria, fmtAf, gnomadAbsence } from './population';
import {
  altAlleleCount,
  deNovoPhenotypeTier,
  deNovoStrength,
  evaluateFamily,
  hemizygousChromosome,
} from './segregation';
import type {
  AcmgCriterionCode,
  AcmgDisposition,
  AcmgFamilyContext,
  AcmgGeneContext,
  AcmgPhenotypeContext,
  AcmgStrength,
  AcmgSuggestion,
} from './types';

export {
  SPLICEAI_NO_IMPACT,
  SPLICEAI_PP3_SUPPORTING,
  altAlleleCount,
  deNovoPhenotypeTier,
  deNovoStrength,
  fmtAf,
  gnomadAbsence,
  pp2MissenseZ,
  pp4NotAssessed,
  pvs1Caution,
};
export type { MissenseZSource };

// Subset of SmallVariant fields the evaluator reads, as the variant lists serve them
// (VariantOut): a field without a value is null. SmallVariant satisfies this structurally, so
// callers pass the variant directly.
export type AcmgVariantInput = Partial<
  Pick<
    VariantOut,
    | 'effect'
    | 'hgvsc'
    | 'gene'
    | 'impact'
    | 'clinvar'
    | 'clinvar_review_status'
    | 'clinvar_stars'
    | 'clinvar_conditions'
    | 'lof'
    | 'lof_flags'
    | 'nmd'
    | 'population_frequencies'
    | 'gnomad_af'
    | 'gnomad_annotated'
    | 'gnomad_hom_count'
    | 'gene_incomplete_penetrance'
    | 'gene_missense_z'
    | 'annotation_extra'
    | 'revel'
    | 'spliceai_max'
    | 'alpha_missense_class'
    | 'chr'
    | 'hemizygous_in_males'
  >
>;

export const LOF_EFFECTS = [
  'stop_gained',
  'frameshift_variant',
  'splice_acceptor_variant',
  'splice_donor_variant',
  'start_lost',
  'transcript_ablation',
];

const PROTEIN_LENGTH_EFFECTS = [
  'inframe_insertion',
  'inframe_deletion',
  'stop_lost',
  'protein_altering_variant',
];

export function effectIncludes(effect: string | null | undefined, needles: string[]): boolean {
  if (!effect) return false;
  const lower = effect.toLowerCase();
  return needles.some((needle) => lower.includes(needle));
}

function isMissense(effect: string | null | undefined): boolean {
  return effectIncludes(effect, ['missense_variant']);
}

function isSynonymous(effect: string | null | undefined): boolean {
  return effectIncludes(effect, ['synonymous_variant']);
}

// ---- Molecular consequence class → criteria that cannot apply ----

type MolecularClass = 'lof' | 'missense' | 'synonymous' | 'inframe' | 'splice_region' | 'other';

function molecularClass(effect: string | null | undefined): MolecularClass {
  if (effectIncludes(effect, LOF_EFFECTS)) return 'lof';
  if (isMissense(effect)) return 'missense';
  if (isSynonymous(effect)) return 'synonymous';
  if (effectIncludes(effect, PROTEIN_LENGTH_EFFECTS)) return 'inframe';
  if (effectIncludes(effect, ['splice_region_variant', 'splice_polypyrimidine', 'intron_variant'])) {
    return 'splice_region';
  }
  return 'other';
}

// Criteria ruled out per molecular class, with a short reason for the tooltip.
const NOT_APPLICABLE: Record<MolecularClass, { codes: AcmgCriterionCode[]; reason: string }> = {
  lof: {
    codes: ['PP2', 'PM5', 'BP1', 'BP7', 'BP3'],
    reason: 'Not applicable to a loss-of-function variant.',
  },
  missense: {
    codes: ['PVS1', 'PM4', 'BP3', 'BP7'],
    reason: 'Not applicable to a missense variant.',
  },
  synonymous: {
    codes: ['PVS1', 'PM4', 'PP2', 'PM5', 'BP1', 'BP3'],
    reason: 'Not applicable to a synonymous variant.',
  },
  inframe: {
    codes: ['PVS1', 'PP2', 'PM5', 'BP1', 'BP7'],
    reason: 'Not applicable to an in-frame/length-changing variant.',
  },
  splice_region: {
    codes: ['PVS1', 'PP2', 'PM5', 'BP1', 'PM4'],
    reason: 'Not applicable to a splice-region variant.',
  },
  other: { codes: [], reason: '' },
};

// ClinGen's dosage score for sufficient evidence.
const SUFFICIENT_EVIDENCE = 3;

/** ClinGen's haploinsufficiency curation of the gene in its own words, or its score without them. */
export function haploinsufficiencyText(gene: AcmgGeneContext | undefined): string | null {
  const score = gene?.dosage?.haploinsufficiency_score;
  return gene?.dosage?.haploinsufficiency ?? (score == null ? null : `score ${score}`);
}

// ---- Evaluator ----

export function evaluateAcmg(
  variant: AcmgVariantInput,
  gene?: AcmgGeneContext,
  phenotype?: AcmgPhenotypeContext,
  family: AcmgFamilyContext = { members: [] },
): AcmgSuggestion[] {
  const out: AcmgSuggestion[] = [];
  const add = (
    code: AcmgCriterionCode,
    strength: AcmgStrength,
    evidence: string,
    disposition: AcmgDisposition = 'applies',
  ) => out.push({ code, strength, evidence, disposition });
  const against = (code: AcmgCriterionCode, evidence: string) =>
    add(code, ACMG_CRITERIA_BY_CODE[code]?.defaultStrength ?? 'supporting', evidence, 'contraindicated');
  const notApplicable = (code: AcmgCriterionCode, evidence: string) =>
    add(code, ACMG_CRITERIA_BY_CODE[code]?.defaultStrength ?? 'supporting', evidence, 'not_applicable');

  const effect = variant.effect;
  const klass = molecularClass(effect);

  // ---- PVS1: predicted null in a LOF-mechanism gene ----
  if (effectIncludes(effect, LOF_EFFECTS)) {
    const hc = variant.lof === 'HC';
    const lofMechanism = gene?.dosage?.haploinsufficiency_score === SUFFICIENT_EVIDENCE;
    const caution = pvs1Caution(variant);
    if (gene?.unavailable) {
      add(
        'PVS1',
        'strong',
        `${effect} predicted null${hc ? ' (LOFTEE high-confidence)' : ''}; the gene profile could not be loaded, so its LOF mechanism (ClinGen haploinsufficiency) is not assessed — review before applying.`,
        'consider',
      );
    } else if (lofMechanism && caution) {
      add(
        'PVS1',
        'strong',
        `${effect} predicted null${hc ? ' (LOFTEE high-confidence)' : ''}, but ${caution}; ClinGen haploinsufficiency: ${haploinsufficiencyText(gene)} — review before applying.`,
        'consider',
      );
    } else if (lofMechanism) {
      add(
        'PVS1',
        hc ? 'very_strong' : 'strong',
        `${effect} predicted null${hc ? ' (LOFTEE high-confidence)' : ''}; ClinGen haploinsufficiency: ${haploinsufficiencyText(gene)}.`,
      );
    } else {
      add(
        'PVS1',
        'strong',
        `${effect} predicted null${hc ? ' (LOFTEE high-confidence)' : ''}, but LOF disease mechanism is unconfirmed — review gene mechanism before applying.`,
        'consider',
      );
    }
  }

  // ---- PM4: protein length change ----
  if (effectIncludes(effect, PROTEIN_LENGTH_EFFECTS)) {
    add(
      'PM4',
      'moderate',
      `${effect} changes protein length (confirm it is outside a repeat region).`,
      'consider',
    );
  }

  // ---- Population frequency (BA1 / BS1 / PM2) & homozygotes (BS2) ----
  evaluatePopulationCriteria(variant, gene, add, notApplicable);

  // ---- PP2: missense in a gene with few benign missense variants ----
  const missenseZ = isMissense(effect) ? pp2MissenseZ(variant) : null;
  if (missenseZ && missenseZ.value >= PP2_MISSENSE_Z) {
    add(
      'PP2',
      'supporting',
      `Missense variant in a gene with gnomAD missense Z ${missenseZ.value.toFixed(2)} (${MISSENSE_Z_SOURCE_NOTE[missenseZ.source]}), ${PP2_MISSENSE_Z} or more: few benign missense variants. Whether missense variants are a common mechanism of disease in this gene is your judgement — review before applying.`,
      'consider',
    );
  }

  // ---- PP3 / BP4: in-silico evidence (REVEL preferred, then AlphaMissense) ----
  inSilicoSuggestions(variant).forEach((suggestion) => out.push(suggestion));

  // ---- BP7: synonymous or intronic, with no predicted splice effect ----
  if (klass === 'synonymous') out.push(bp7Suggestion(variant, 'synonymous'));
  else if (klass === 'splice_region' && effectIncludes(effect, ['intron_variant'])) {
    out.push(bp7Suggestion(variant, 'intronic'));
  }

  // ---- PP5 / BP6: ClinVar reputable-source assertion ----
  const clinvar = clinvarClass(variant.clinvar);
  if (clinvar === 'pathogenic') {
    add('PP5', 'supporting', `${describeClinvar(variant)} — review before applying.`, 'consider');
    against('BP6', `ClinVar reports ${variant.clinvar}, not benign.`);
  } else if (clinvar === 'benign') {
    add('BP6', 'supporting', `${describeClinvar(variant)} — review before applying.`, 'consider');
    against('PP5', `ClinVar reports ${variant.clinvar}, not pathogenic.`);
  }

  // ---- PP4: proband phenotype specific for the gene ----
  pp4Suggestion(gene, phenotype).forEach((suggestion) => out.push(suggestion));

  // ---- Trio / segregation: de novo (PS2/PM6), cosegregation (PP1/BS4) ----
  evaluateFamily(family, add, notApplicable, hemizygousChromosome(variant), phenotype);

  // ---- Exclude criteria the molecular consequence rules out ----
  const { codes, reason } = NOT_APPLICABLE[klass];
  const emittedCodes = new Set(out.map((suggestion) => suggestion.code));
  for (const code of codes) {
    if (emittedCodes.has(code)) continue;
    add(code, ACMG_CRITERIA_BY_CODE[code]?.defaultStrength ?? 'supporting', reason, 'not_applicable');
  }

  return out;
}
