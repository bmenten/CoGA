// Pure CNV point scorer — mirrors backend/app/services/cnv_acmg_points.py.

import { CNV_CLASS_LABELS, CNV_GROUP_RULES, cnvCriterionMap } from './criteria';
import type { CnvClassification, CnvCriterionDef, CnvGroupRule, CnvKind, CnvSelection } from './types';

/**
 * The points a criterion counts for and is saved with: within its range, to two decimals, the
 * precision of the published tables, as the server keeps them (cnv_acmg_points.clamp_points).
 * Whole hundredths add up to the total the criteria show, alike here and on the server.
 */
export const cnvPointsInRange = (def: CnvCriterionDef, points: number): number => {
  if (!Number.isFinite(points)) return 0;
  // toFixed rounds the number's exact value, a half away from zero, as clamp_points does;
  // + 0 leaves no -0.
  return Number(Math.max(def.minPoints, Math.min(def.maxPoints, points)).toFixed(2)) + 0;
};

const clampPoints = (kind: CnvKind, code: string, points: number): number => {
  const def = cnvCriterionMap(kind)[code];
  return def ? cnvPointsInRange(def, points) : 0;
};

export const classKeyForPoints = (points: number): string => {
  if (points >= 0.99) return 'cnv_class_5';
  if (points >= 0.9) return 'cnv_class_4';
  if (points > -0.9) return 'cnv_class_3';
  if (points > -0.99) return 'cnv_class_2';
  return 'cnv_class_1';
};

// What the criteria count for together, to two decimals, as the server totals them.
const pointsTogether = (kind: CnvKind, selections: CnvSelection[]): number =>
  Math.round(
    selections.reduce((sum, selection) => sum + clampPoints(kind, selection.code, selection.points), 0) * 100,
  ) / 100;

const accepted = (selections: CnvSelection[]): CnvSelection[] =>
  selections.filter((selection) => selection.accepted);

export const computeCnvClassification = (
  kind: CnvKind,
  selections: CnvSelection[],
): CnvClassification => {
  const pointTotal = pointsTogether(kind, accepted(selections));
  const classKey = classKeyForPoints(pointTotal);
  return { pointTotal, classKey, classLabel: CNV_CLASS_LABELS[classKey] };
};

/**
 * The rules over several rows (CNV_GROUP_RULES) that the accepted criteria break: two rows of
 * which one applies, or rows that pass the maximum they share, compared to two decimals as a
 * total is. The server refuses such a save (cnv_acmg_points.one_of_rows_applied,
 * groups_over_maximum), so the dialog does not offer it.
 */
export const cnvGroupRulesBroken = (kind: CnvKind, selections: CnvSelection[]): CnvGroupRule[] =>
  CNV_GROUP_RULES.filter((rule) => {
    const rows = accepted(selections).filter((selection) => rule.codes.includes(selection.code));
    return !rule.allows(rows.length, pointsTogether(kind, rows));
  });
