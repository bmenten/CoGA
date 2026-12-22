// Pure CNV point scorer — mirrors backend/app/services/cnv_acmg_points.py.

import { CNV_CLASS_LABELS, CNV_GROUP_MAXIMA, cnvCriterionMap } from './criteria';
import type { CnvClassification, CnvCriterionDef, CnvKind, CnvSelection } from './types';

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

export const computeCnvClassification = (
  kind: CnvKind,
  selections: CnvSelection[],
): CnvClassification => {
  const total = selections
    .filter((selection) => selection.accepted)
    .reduce((sum, selection) => sum + clampPoints(kind, selection.code, selection.points), 0);
  const pointTotal = Math.round(total * 100) / 100;
  const classKey = classKeyForPoints(pointTotal);
  return { pointTotal, classKey, classLabel: CNV_CLASS_LABELS[classKey] };
};

/**
 * The groups of criteria that share one maximum (CNV_GROUP_MAXIMA) and whose accepted points
 * pass it together, compared to two decimals as a total is. The server refuses such a save
 * (cnv_acmg_points.groups_over_maximum), so the dialog does not offer it.
 */
export const cnvGroupsOverMaximum = (kind: CnvKind, selections: CnvSelection[]) =>
  CNV_GROUP_MAXIMA.filter((group) => {
    const together = selections
      .filter((selection) => selection.accepted && group.codes.includes(selection.code))
      .reduce((sum, selection) => sum + clampPoints(kind, selection.code, selection.points), 0);
    return Math.round(together * 100) / 100 > group.maxPoints;
  });
