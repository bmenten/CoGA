/**
 * The tissue a sample's DNA was taken from: one of CoGA's fixed list (the server's
 * `sample_tissue`), always optional. A person sampled more than once (blood, a muscle and a liver
 * biopsy) is one member per DNA, linked as the same individual; the tissue tells them apart.
 */
import type { FamilyMemberOut } from './apiSchema.generated';

export type Tissue = NonNullable<FamilyMemberOut['tissue']>;

/** Each tissue of the list, in the list's order, as the pages name it. */
export const TISSUE_LABELS: Record<Tissue, string> = {
  blood: 'blood',
  cord_blood: 'cord blood',
  saliva: 'saliva',
  buccal_swab: 'buccal swab',
  hair_follicles: 'hair follicles',
  urine: 'urine',
  skin_fibroblasts: 'skin fibroblasts',
  muscle: 'muscle',
  liver: 'liver',
  heart: 'heart',
  kidney: 'kidney',
  brain: 'brain',
  amniotic_fluid: 'amniotic fluid',
  chorionic_villi: 'chorionic villi',
  placenta: 'placenta',
  fetal_tissue: 'fetal tissue',
  trophectoderm: 'trophectoderm',
};

// The record's keys are the generated union's, each once: the list.
export const TISSUE_OPTIONS = Object.keys(TISSUE_LABELS) as Tissue[];

/** A tissue as the pages name it, or empty for none recorded. */
export const tissueLabel = (tissue: Tissue | '' | null | undefined): string => (tissue ? TISSUE_LABELS[tissue] : '');
