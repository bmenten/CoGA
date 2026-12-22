// Static catalog of the 28 ACMG/AMP 2015 criteria plus the strength→points
// mapping used by the Bayesian points scorer.
//
// The server keeps its own copy of the directions, the points, each criterion's
// allowedStrengths, the criteria never applied together (EXCLUSIVE_CRITERIA) and the groups whose
// points are capped (CAPPED_CRITERIA) (backend/app/services/acmg_points.py), and refuses a save
// that applies a criterion at a strength not listed here, two criteria of one exclusive pair, or a
// capped group over its points.
// backend/tests/test_acmg_frontend_parity.py reads this file and fails when the two
// differ: change both together.

import type {
  AcmgClassKey,
  AcmgCriterionCode,
  AcmgCriterionDef,
  AcmgStrength,
} from './types';

// Point magnitude per strength level (unsigned). Benign criteria negate these.
// Stand-alone (BA1) does not score by points — it is a Benign override.
export const STRENGTH_POINTS: Record<AcmgStrength, number> = {
  very_strong: 8,
  strong: 4,
  moderate: 2,
  supporting: 1,
  stand_alone: 0,
};

export const STRENGTH_LABELS: Record<AcmgStrength, string> = {
  very_strong: 'Very strong',
  strong: 'Strong',
  moderate: 'Moderate',
  supporting: 'Supporting',
  stand_alone: 'Stand-alone',
};

// ACMG class bands over the signed point total (ClinGen/Tavtigian thresholds):
// ≥10 pathogenic · 6–9 likely pathogenic · 0–5 VUS · −1…−6 likely benign · ≤−7 benign.
export const ACMG_CLASS_LABELS: Record<AcmgClassKey, string> = {
  acmg_class_5: 'Pathogenic - class 5',
  acmg_class_4: 'Likely pathogenic - class 4',
  acmg_class_3: 'VUS - class 3',
  acmg_class_2: 'Likely benign - class 2',
  acmg_class_1: 'Benign - class 1',
};

const PATHOGENIC_STRENGTHS: AcmgStrength[] = [
  'very_strong',
  'strong',
  'moderate',
  'supporting',
];
const BENIGN_STRENGTHS: AcmgStrength[] = ['strong', 'moderate', 'supporting'];

export const ACMG_CRITERIA: AcmgCriterionDef[] = [
  // ---- Pathogenic ----
  {
    code: 'PVS1',
    direction: 'pathogenic',
    name: 'Null variant in a LOF gene',
    description:
      'Predicted null (nonsense, frameshift, canonical splice, start-loss, exon deletion) where loss of function is a known disease mechanism.',
    defaultStrength: 'very_strong',
    allowedStrengths: ['very_strong', 'strong', 'moderate', 'supporting'],
  },
  {
    code: 'PS1',
    direction: 'pathogenic',
    name: 'Same amino acid change as established pathogenic',
    description:
      'Same amino acid change as a previously established pathogenic variant regardless of nucleotide change.',
    defaultStrength: 'strong',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PS2',
    direction: 'pathogenic',
    name: 'De novo (confirmed)',
    description: 'De novo (maternity and paternity confirmed) in a patient with the disease and no family history.',
    defaultStrength: 'strong',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PS3',
    direction: 'pathogenic',
    name: 'Functional studies (damaging)',
    description: 'Well-established functional studies show a deleterious effect.',
    defaultStrength: 'strong',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PS4',
    direction: 'pathogenic',
    name: 'Increased prevalence in affecteds',
    description: 'Prevalence in affected individuals significantly increased over controls.',
    defaultStrength: 'strong',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PM1',
    direction: 'pathogenic',
    name: 'Mutational hot spot / functional domain',
    description: 'Located in a mutational hot spot and/or critical, well-established functional domain without benign variation.',
    defaultStrength: 'moderate',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PM2',
    direction: 'pathogenic',
    name: 'Absent / rare in population databases',
    description: 'Absent (or at extremely low frequency) from gnomAD and other controls. Applied at Supporting per ClinGen.',
    defaultStrength: 'supporting',
    allowedStrengths: ['moderate', 'supporting'],
  },
  {
    code: 'PM3',
    direction: 'pathogenic',
    name: 'In trans with a pathogenic variant (recessive)',
    description: 'For recessive disorders, detected in trans with a pathogenic variant.',
    defaultStrength: 'moderate',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PM4',
    direction: 'pathogenic',
    name: 'Protein length change',
    description: 'Protein length change from in-frame indels or stop-loss in a non-repeat region.',
    defaultStrength: 'moderate',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PM5',
    direction: 'pathogenic',
    name: 'Novel missense at a known pathogenic residue',
    description: 'Novel missense change at an amino acid residue where a different pathogenic missense has been seen.',
    defaultStrength: 'moderate',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PM6',
    direction: 'pathogenic',
    name: 'Assumed de novo',
    description: 'Assumed de novo without confirmation of maternity and paternity.',
    defaultStrength: 'moderate',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PP1',
    direction: 'pathogenic',
    name: 'Cosegregation with disease',
    description: 'Cosegregation with disease in multiple affected family members.',
    defaultStrength: 'supporting',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PP2',
    direction: 'pathogenic',
    name: 'Missense in a constrained gene',
    description: 'Missense in a gene with a low rate of benign missense variation where missense is a common mechanism.',
    defaultStrength: 'supporting',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PP3',
    direction: 'pathogenic',
    name: 'Computational evidence (deleterious)',
    description: 'Multiple in-silico lines of evidence support a deleterious effect. Strength scaled per ClinGen calibration.',
    defaultStrength: 'supporting',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PP4',
    direction: 'pathogenic',
    name: 'Phenotype specific for gene',
    description: "Patient's phenotype or family history is highly specific for a disease with a single genetic etiology.",
    defaultStrength: 'supporting',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  {
    code: 'PP5',
    direction: 'pathogenic',
    name: 'Reputable source reports pathogenic',
    description: 'Reputable source (e.g. ClinVar) reports the variant pathogenic but evidence is not available to evaluate.',
    defaultStrength: 'supporting',
    allowedStrengths: PATHOGENIC_STRENGTHS,
  },
  // ---- Benign ----
  {
    code: 'BA1',
    direction: 'benign',
    name: 'Allele frequency ≥ 5%',
    description: 'Allele frequency ≥ 5% in gnomAD or another large population database. Stand-alone benign.',
    defaultStrength: 'stand_alone',
    allowedStrengths: ['stand_alone'],
  },
  {
    code: 'BS1',
    direction: 'benign',
    name: 'Frequency greater than expected',
    description: 'Allele frequency greater than expected for the disorder.',
    defaultStrength: 'strong',
    allowedStrengths: BENIGN_STRENGTHS,
  },
  {
    code: 'BS2',
    direction: 'benign',
    name: 'Observed in healthy individuals',
    description: 'Observed in healthy adults (homozygous for recessive, heterozygous for dominant, hemizygous for X-linked).',
    defaultStrength: 'strong',
    allowedStrengths: BENIGN_STRENGTHS,
  },
  {
    code: 'BS3',
    direction: 'benign',
    name: 'Functional studies (no effect)',
    description: 'Well-established functional studies show no deleterious effect.',
    defaultStrength: 'strong',
    allowedStrengths: BENIGN_STRENGTHS,
  },
  {
    code: 'BS4',
    direction: 'benign',
    name: 'Lack of segregation',
    description: 'Lack of segregation in affected members of a family.',
    defaultStrength: 'strong',
    allowedStrengths: BENIGN_STRENGTHS,
  },
  {
    code: 'BP1',
    direction: 'benign',
    name: 'Missense where truncating causes disease',
    description: 'Missense variant in a gene where only truncating variants cause disease.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
  {
    code: 'BP2',
    direction: 'benign',
    name: 'In trans/cis with pathogenic (dominant)',
    description: 'Observed in trans with a pathogenic variant for a dominant disorder, or in cis with a pathogenic variant.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
  {
    code: 'BP3',
    direction: 'benign',
    name: 'In-frame indel in a repeat region',
    description: 'In-frame indel in a repetitive region without a known function.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
  {
    code: 'BP4',
    direction: 'benign',
    name: 'Computational evidence (benign)',
    description: 'Multiple in-silico lines of evidence support no impact. Strength scaled per ClinGen calibration.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate', 'strong'],
  },
  {
    code: 'BP5',
    direction: 'benign',
    name: 'Found with an alternate cause',
    description: 'Variant found in a case with an alternate molecular basis for disease.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
  {
    code: 'BP6',
    direction: 'benign',
    name: 'Reputable source reports benign',
    description: 'Reputable source (e.g. ClinVar) reports the variant benign but evidence is not available to evaluate.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
  {
    code: 'BP7',
    direction: 'benign',
    name: 'Silent or intronic with no splice impact',
    description:
      'Synonymous variant away from the exon edges, or intronic variant at or beyond +7 / -21, with no predicted splice impact.',
    defaultStrength: 'supporting',
    allowedStrengths: ['supporting', 'moderate'],
  },
];

export const ACMG_CRITERIA_BY_CODE: Record<AcmgCriterionCode, AcmgCriterionDef> =
  Object.fromEntries(ACMG_CRITERIA.map((def) => [def.code, def])) as Record<
    AcmgCriterionCode,
    AcmgCriterionDef
  >;

export const PATHOGENIC_CRITERIA = ACMG_CRITERIA.filter(
  (def) => def.direction === 'pathogenic',
);

// The pairs of criteria that are never applied together to one variant, with the reason: the
// two would count one piece of evidence twice, or read it both ways. Checking one in the dialog
// unchecks the other, and the server refuses a save that applies both
// (backend acmg_points.EXCLUSIVE_CRITERIA mirrors the pairs). Where the pre-evaluation would
// check both, the one listed first is kept, unless the other was saved or scores more.
export const EXCLUSIVE_CRITERIA: ReadonlyArray<readonly [AcmgCriterionCode, AcmgCriterionCode, string]> = [
  ['PS2', 'PM6', 'one de novo observation is either confirmed (PS2) or assumed (PM6), never both (ClinGen SVI)'],
  ['PVS1', 'PP3', 'in silico predictions add nothing to a predicted null variant (ClinGen SVI)'],
  ['PVS1', 'PM4', "a null variant's change of protein length is counted by PVS1 (Abou Tayoun et al. 2018)"],
  ['PS1', 'PM5', 'the pathogenic variants at one residue are counted once'],
  ['PS3', 'BS3', 'the functional evidence is weighed to one conclusion (Brnich et al. 2020)'],
  ['BA1', 'BS1', 'one population frequency is counted once'],
  ['BA1', 'PM2', 'a variant is common or rare, not both'],
  ['BS1', 'PM2', 'a variant is common or rare, not both'],
  ['PM4', 'BP3', 'an in-frame change is outside a repeat region (PM4) or in one (BP3)'],
  ['PP2', 'BP1', "missense variants are a mechanism of the gene's disease (PP2) or not (BP1)"],
  ['PP3', 'BP4', 'one in silico prediction cannot argue both ways'],
  ['PP5', 'BP6', 'a reputable source reports one classification'],
];

// The groups of criteria whose points together are capped, with the reason: PM1 and PP3 count at
// most Strong together, as a hotspot or critical domain and the in silico predictors read
// overlapping evidence. Where the checked criteria of a group would score more, the dialog lowers
// the others to the strongest strength that fits, or unchecks them where none does, and the
// server refuses a save over the cap (backend acmg_points.CAPPED_CRITERIA mirrors the groups).
export const CAPPED_CRITERIA: ReadonlyArray<{
  codes: readonly AcmgCriterionCode[];
  maxPoints: number;
  reason: string;
}> = [
  {
    codes: ['PM1', 'PP3'],
    maxPoints: 4,
    reason: 'PM1 and PP3 together count at most Strong, 4 points (ClinGen SVI, Pejaver et al. 2022)',
  },
];

/** The capped groups `code` is in. */
export function capsOf(code: AcmgCriterionCode): typeof CAPPED_CRITERIA[number][] {
  return CAPPED_CRITERIA.filter((cap) => cap.codes.includes(code));
}

/** The criteria never applied together with `code`, each with the reason. */
export function exclusivePartners(code: AcmgCriterionCode): Array<{ code: AcmgCriterionCode; reason: string }> {
  return EXCLUSIVE_CRITERIA.flatMap(([first, second, reason]) =>
    first === code ? [{ code: second, reason }] : second === code ? [{ code: first, reason }] : [],
  );
}
export const BENIGN_CRITERIA = ACMG_CRITERIA.filter((def) => def.direction === 'benign');
