import type { EarlierClassificationOut } from '../apiSchema.generated';
import { ACMG_CRITERIA_BY_CODE } from './criteria';
import type { AcmgCriterionCode, AcmgSelection, AcmgStrength } from './types';

/**
 * The criteria that say something of the variant itself and that an analyst judges by hand: one
 * review's holds for the next. Those that rest on the family (PS2, PM6, PM3, PP1, PP4, BS4, BP2,
 * BP5) are the family's, and those CoGA reads from the variant's data are read anew.
 */
const REUSABLE_CRITERIA: readonly AcmgCriterionCode[] = ['PS1', 'PS3', 'PS4', 'PM1', 'PM5', 'BS3', 'BP1', 'BP3'];

/** A criterion another review of the variant applied: that review, the strength, the evidence and what it rests on. */
export type EarlierCriterion = {
  review: EarlierClassificationOut;
  strength: AcmgStrength;
  evidence?: string;
  note?: string;
  pmids?: string[];
};
export type EarlierCriteria = Partial<Record<AcmgCriterionCode, EarlierCriterion>>;

/** The reusable criteria CoGA's other reviews of a variant applied, each as the newest review
 * that did (`reviews` lists the newest first). */
export const earlierCriteriaOf = (reviews: EarlierClassificationOut[]): EarlierCriteria => {
  const found: EarlierCriteria = {};
  for (const review of reviews) {
    for (const criterion of review.criteria) {
      const code = criterion.code as AcmgCriterionCode;
      const strength = criterion.strength as AcmgStrength;
      if (found[code] || !REUSABLE_CRITERIA.includes(code)) continue;
      if (!ACMG_CRITERIA_BY_CODE[code].allowedStrengths.includes(strength)) continue;
      found[code] = {
        review,
        strength,
        evidence: criterion.evidence ?? undefined,
        note: criterion.note ?? undefined,
        pmids: criterion.pmids,
      };
    }
  }
  return found;
};

/**
 * The dialog's initial selections with the criteria other reviews applied offered as they applied
 * them, never checked: the analyst confirms each. One the saved classification decided, and one
 * this variant's data rule out or argue against, stays as it is.
 */
export const offerEarlierCriteria = (
  initial: AcmgSelection[],
  earlier: EarlierCriteria,
  saved: AcmgSelection[],
): AcmgSelection[] => {
  const decided = new Set(saved.map((selection) => selection.code));
  const byCode = new Map(initial.map((selection) => [selection.code, selection]));
  for (const [key, use] of Object.entries(earlier)) {
    const code = key as AcmgCriterionCode;
    const current = byCode.get(code);
    if (decided.has(code) || current?.contraindicated || current?.notApplicable) continue;
    byCode.set(code, {
      code,
      accepted: false,
      strength: use.strength,
      evidence: use.evidence ?? current?.evidence,
      note: use.note,
      pmids: use.pmids,
      autoSuggested: current?.autoSuggested ?? false,
    });
  }
  return [...byCode.values()];
};
