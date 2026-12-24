// Shared types for the semi-automatic ACMG/AMP variant classifier.
//
// Scoring follows the Tavtigian/ClinGen Bayesian points system: each accepted
// criterion contributes points by its applied strength (pathogenic positive,
// benign negative), and the signed sum maps onto the five ACMG classes.

import type { GeneDosageSensitivityOut } from '../apiSchema.generated';

export type AcmgDirection = 'pathogenic' | 'benign';

// Applied evidence strength. `stand_alone` is reserved for BA1 (gnomAD AF ≥ 5%),
// which classifies a variant Benign on its own regardless of other evidence.
export type AcmgStrength =
  | 'very_strong'
  | 'strong'
  | 'moderate'
  | 'supporting'
  | 'stand_alone';

// All 28 ACMG/AMP 2015 criterion codes.
export type AcmgCriterionCode =
  | 'PVS1'
  | 'PS1'
  | 'PS2'
  | 'PS3'
  | 'PS4'
  | 'PM1'
  | 'PM2'
  | 'PM3'
  | 'PM4'
  | 'PM5'
  | 'PM6'
  | 'PP1'
  | 'PP2'
  | 'PP3'
  | 'PP4'
  | 'PP5'
  | 'BA1'
  | 'BS1'
  | 'BS2'
  | 'BS3'
  | 'BS4'
  | 'BP1'
  | 'BP2'
  | 'BP3'
  | 'BP4'
  | 'BP5'
  | 'BP6'
  | 'BP7';

export interface AcmgCriterionDef {
  code: AcmgCriterionCode;
  direction: AcmgDirection;
  // Short human label, e.g. "Null variant in LOF gene".
  name: string;
  // One-line description of the ACMG rule.
  description: string;
  defaultStrength: AcmgStrength;
  // Strength modifiers the analyst may pick from for this criterion.
  allowedStrengths: AcmgStrength[];
}

// How the available data positions a criterion:
//  - 'applies'         the data supports it → auto-checked (positive)
//  - 'consider'        a weaker/uncertain signal → suggested, left unchecked
//  - 'contraindicated' the data argues against it → flagged, left unchecked (negative)
//  - 'not_applicable'  cannot apply to this variant class → disabled (excluded)
export type AcmgDisposition = 'applies' | 'consider' | 'contraindicated' | 'not_applicable';

// A criterion the auto-evaluator surfaces from the variant/gene/phenotype data.
export interface AcmgSuggestion {
  code: AcmgCriterionCode;
  // Strength the evaluator recommends (may differ from the criterion default,
  // e.g. PP3 scaled to Strong by REVEL, PM2 downgraded to Supporting).
  strength: AcmgStrength;
  // Human-readable rationale shown next to the criterion in the UI.
  evidence: string;
  disposition: AcmgDisposition;
}

// A criterion selection in the working classification. `accepted` gates whether
// it contributes points. The marks say what the evaluator says of it now, never what
// it said when a classification was saved: `autoSuggested` an evaluator-surfaced
// positive, `contraindicated` a negative (data argues against), `notApplicable` a
// criterion the variant class rules out.
export interface AcmgSelection {
  code: AcmgCriterionCode;
  accepted: boolean;
  strength: AcmgStrength;
  /** What CoGA read for the criterion. */
  evidence?: string;
  /** What the analyst wrote for it, and the PubMed numbers it rests on. */
  note?: string;
  pmids?: string[];
  autoSuggested: boolean;
  contraindicated?: boolean;
  notApplicable?: boolean;
}

// The phenotype part of ClinGen's de novo scoring (SVI recommendation for PS2 and PM6): how
// specific the proband's phenotype is for the gene, read from the gene–phenotype match score
// (see evaluate.ts, deNovoPhenotypeTier).
export type AcmgDeNovoPhenotypeTier = 'highly_specific' | 'consistent' | 'heterogeneous' | 'not_consistent';

export type AcmgClassKey =
  | 'acmg_class_1'
  | 'acmg_class_2'
  | 'acmg_class_3'
  | 'acmg_class_4'
  | 'acmg_class_5';

// The VUS temperature, one per point of the Tavtigian VUS band (0–5): 5 hot · 4 warm · 3 tepid ·
// 2 cool · 1 cold · 0 ice cold (score.vusTierForPoints). Only set when classKey === 'acmg_class_3';
// null otherwise.
export type AcmgVusTier = 'hot' | 'warm' | 'tepid' | 'cool' | 'cold' | 'ice_cold';

export interface AcmgClassification {
  // Signed point total over accepted selections.
  points: number;
  classKey: AcmgClassKey;
  // Display label, e.g. "Likely pathogenic - class 4".
  label: string;
  // True when an accepted BA1 forced the Benign call (stand-alone override).
  standAloneBenign: boolean;
  // The VUS temperature when the class is VUS, else null.
  vusTier: AcmgVusTier | null;
}

// Minimal slice of the gene profile (GET /genes/profile) the evaluator needs. Kept local so the
// engine has no UI coupling.
export interface AcmgGeneContext {
  // ClinGen's haploinsufficiency curation of the gene: its score and its words.
  dosage?: Pick<GeneDosageSensitivityOut, 'haploinsufficiency_score' | 'haploinsufficiency'> | null;
  // GenCC modes of inheritance for the gene, e.g. ["Autosomal recessive"].
  modesOfInheritance?: string[];
  // HPO ids associated with the gene (gene → phenotype).
  geneHpoIds?: string[];
  // The gene profile could not be loaded: each gene-derived fact above is unknown, not
  // absent, and the criteria that read it say so instead of a negative finding.
  unavailable?: boolean;
}

// Phenotype context for PP4 (proband HPO terms observed as present), plus the
// optional Monarch gene–phenotype specificity score used to scale PP4 strength.
export interface AcmgPhenotypeContext {
  probandHpoIds?: string[];
  // Resnik best-match-average gene↔proband phenotype score in [0, 1]; present
  // only when phenotype prioritization ran for this variant (variant.priority).
  phenotypeScore?: number | null;
  // Top matched HPO terms behind the score (for the PP4 evidence string).
  phenotypeMatches?: { hpo_id: string; label?: string | null }[];
  // The proband's HPO terms could not be loaded: unknown, not none.
  probandHpoUnavailable?: boolean;
}

// One family member's genotype call for this variant (for de-novo / segregation).
export interface AcmgFamilyMemberCall {
  sampleId: string;
  // 'proband' | 'father' | 'mother' | 'sibling' | …. It finds the proband, never the parents:
  // a grandparent is stored as 'father' or 'mother' too (see AcmgFamilyContext.parentLinks).
  role: string;
  affected: boolean;
  gt?: string; // VCF genotype string, e.g. '0/1', '1/1', '0/0', './.'
  dp?: number | null; // read depth of the call, when the caller reports it
  ad?: number[] | null; // reads per allele, the reference's first, when the caller reports them
  sex?: string; // 'male' | 'female' | …, from the pedigree
}

// One parent → child link of the pedigree: a parent_child relationship of the family, with the
// role it gives the parent (see pedigree.ts).
export interface AcmgParentLink {
  childId: string;
  parentId: string;
  role: 'father' | 'mother';
}

// What the Sample QC says of one proband–parent pair (see pedigree.ts, parentageFromSampleQc):
//  - 'confirmed'   the genotypes are those of parent and child (KING kinship and IBS0 pass,
//                  and the proband's Mendelian check, where one ran with this parent, passes)
//  - 'refuted'     the genotypes are not those of parent and child (the check fails)
//  - 'unconfirmed' the check could not tell (a warning, too few sites, a Mendelian warning)
export interface AcmgParentageCheck {
  status: 'confirmed' | 'refuted' | 'unconfirmed';
  // The Sample QC's own words for the pair, with its kinship, IBS0 and sites.
  message: string;
}

export interface AcmgFamilyContext {
  members: AcmgFamilyMemberCall[];
  // Who is whose parent. PS2/PM6 compare the proband with the parents linked here, as the
  // backend's de novo mode does; without links, de novo is not assessed.
  parentLinks?: AcmgParentLink[];
  // The Sample QC's parentage checks of the proband, by the parent's sample id: a de novo
  // variant is PS2 where they confirm the parents, PM6 where they do not. Absent while the
  // Sample QC is not loaded.
  parentage?: Record<string, AcmgParentageCheck>;
  // The Sample QC could not be loaded: parentage is unknown, not unconfirmed by a check.
  parentageUnavailable?: boolean;
  // The person a sample is a sample of, for the samples the family's same-individual links join
  // (pedigree.ts, personOfSamples): cosegregation (PP1/BS4) counts people, not samples.
  personOf?: Record<string, string>;
}

// mtDNA locus category from the MT_LOCI map (drives mt-specific criteria).
export type AcmgMitoCategory =
  | 'protein coding'
  | 'tRNA'
  | 'rRNA'
  | 'control'
  | 'intergenic';

// One sample's mtDNA call: heteroplasmy level and classified zygosity.
export interface AcmgMitoCall {
  sampleId: string;
  personId?: string | null;
  maternalLine?: boolean;
  role?: string;
  affected?: boolean;
  // 'homoplasmic' | 'heteroplasmic' | 'low_level' | 'reference' | 'no_call' | 'unknown'
  zygosity?: string;
  alleleFraction?: number | null;
}

// mtDNA-specific context for the maternally-inherited, haploid ACMG path
// (McCormick 2020). Carried on SmallVariant.mito for MT variants.
export interface AcmgMitoContext {
  category?: AcmgMitoCategory | null;
  // Aggregated MITOMAP/ClinVar status, e.g. 'pathogenic' | 'polymorphism' | …; its ClinVar part
  // is CoGA's release's.
  clinicalSignificance?: string | null;
  // The mtDNA population frequencies of homoplasmic and of heteroplasmic calls, the highest of
  // the sources annotated (gnomAD-MT, HelixMTdb), each with the source it came from. Population
  // frequencies, not the heteroplasmy of the person tested.
  homoplasmicAf?: number | null;
  homoplasmicSource?: string | null;
  heteroplasmicAf?: number | null;
  heteroplasmicSource?: string | null;
  disorders?: string[];
  // 'maternal_shared' | 'maternal_only' | 'father_only' | 'family_private' | …
  maternalTransmission?: string | null;
  probandHaplogroup?: string | null;
  calls?: AcmgMitoCall[];
}
