// The ClinGen CNV criterion tables, the rows of which one applies, the maxima several criteria
// share and the class labels are the server's (backend/app/services/cnv_acmg_points.py), written
// to criteria.generated.ts by scripts/generate-cnv-criteria.py. The section titles, the lookups
// by kind and how the rules over several rows read live here.

import {
  CNV_GAIN_CRITERIA,
  CNV_GROUP_MAXIMA,
  CNV_LOSS_CRITERIA,
  CNV_ONE_OF_GROUPS,
} from './criteria.generated';
import { formatCnvPoints } from './format';
import type { CnvCriterionDef, CnvGroupRule, CnvKind } from './types';

export { CNV_CLASS_LABELS, CNV_GAIN_CRITERIA, CNV_LOSS_CRITERIA } from './criteria.generated';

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

// How the rows of a group are named: "1A and 1B" for two, "4A–4C" for a longer run.
const rowsNamed = (codes: string[]): string =>
  codes.length === 2 ? codes.join(' and ') : `${codes[0]}–${codes[codes.length - 1]}`;

/**
 * The rules over several rows, in the tables' order: the rows of which one applies and the
 * maximum several rows share. The dialog shows each in its section and offers no save that
 * breaks one (`cnvGroupRulesBroken`).
 */
export const CNV_GROUP_RULES: CnvGroupRule[] = [
  ...CNV_ONE_OF_GROUPS.map((codes) => ({
    codes,
    text: `Only one of ${rowsNamed(codes)} applies`,
    remedy: 'leave one ticked',
    allows: (rows: number) => rows <= 1,
  })),
  ...CNV_GROUP_MAXIMA.map(({ codes, maxPoints }) => ({
    codes,
    text: `${rowsNamed(codes)} count at most ${formatCnvPoints(maxPoints)} together`,
    remedy: 'lower their points or untick one',
    allows: (_rows: number, points: number) => points <= maxPoints,
  })),
].sort((first, second) => first.codes[0].localeCompare(second.codes[0]));
