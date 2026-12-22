// The ClinGen CNV criterion tables, the maxima several criteria share and the class labels are
// the server's (backend/app/services/cnv_acmg_points.py), written to criteria.generated.ts by
// scripts/generate-cnv-criteria.py. The section titles and the lookups by kind live here.

import { CNV_GAIN_CRITERIA, CNV_LOSS_CRITERIA } from './criteria.generated';
import { formatCnvPoints } from './format';
import type { CnvCriterionDef, CnvKind } from './types';

export {
  CNV_CLASS_LABELS,
  CNV_GAIN_CRITERIA,
  CNV_GROUP_MAXIMA,
  CNV_LOSS_CRITERIA,
} from './criteria.generated';

export const CNV_SECTION_TITLES: Record<string, string> = {
  '1': 'Section 1 — Initial genomic content',
  '2': 'Section 2 — Overlap with established dosage-sensitive / benign regions',
  '3': 'Section 3 — Number of protein-coding genes',
  '4': 'Section 4 — Literature / case evidence',
  '5': 'Section 5 — Inheritance & family history',
};

export const cnvCriteriaForKind = (kind: CnvKind): CnvCriterionDef[] =>
  kind === 'gain' ? CNV_GAIN_CRITERIA : CNV_LOSS_CRITERIA;

export const cnvCriterionMap = (kind: CnvKind): Record<string, CnvCriterionDef> =>
  Object.fromEntries(cnvCriteriaForKind(kind).map((def) => [def.code, def]));

/** How a maximum several criteria share reads: "4A–4C count at most +0.90 together". */
export const describeCnvGroupMaximum = (group: { codes: string[]; maxPoints: number }): string =>
  `${group.codes[0]}–${group.codes[group.codes.length - 1]} count at most ${formatCnvPoints(group.maxPoints)} together`;
