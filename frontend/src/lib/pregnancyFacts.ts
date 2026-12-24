/**
 * What the laboratory states of the pregnancy a NIPT is of (backend `schemas/pregnancy.py`): the
 * gestational age at sampling and the special circumstances, each null when not stated. A package
 * states them, and an analyst corrects them. What they mean for the test the server says
 * (`PregnancyOut.statement`).
 */
import type { PregnancyFacts } from './apiSchema.generated';

export type PregnancyCircumstance = NonNullable<PregnancyFacts['circumstances']>[number];

/** Each circumstance of the list, in the list's order, as the pages name it. */
export const CIRCUMSTANCE_LABELS: Record<PregnancyCircumstance, string> = {
  vanishing_twin: 'vanishing twin',
  maternal_transplant: 'organ or bone-marrow transplant of the mother',
  recent_transfusion: 'recent blood transfusion of the mother',
  maternal_malignancy: 'malignancy of the mother',
  egg_donation: 'egg donation',
};

// The record's keys are the generated union's, each once: the list.
export const CIRCUMSTANCE_OPTIONS = Object.keys(CIRCUMSTANCE_LABELS) as PregnancyCircumstance[];

/** Whether an age is written as the server takes it: weeks and days, "12+3"; not stated is fine. */
export const isGestationalAge = (age: string | null): boolean => age === null || /^[1-4]?[0-9]\+[0-6]$/.test(age);

/** Whether two statements of the facts are the same. */
export const samePregnancyFacts = (left: PregnancyFacts, right: PregnancyFacts): boolean =>
  left.gestational_age === right.gestational_age &&
  JSON.stringify(left.circumstances) === JSON.stringify(right.circumstances);
