/**
 * What a family is in CoGA for (`families.purpose`): a patient, or a control, an EQA case or
 * training, which count in no recurrence (the server's `family_purpose`).
 */
import type { FamilyOut } from './apiSchema.generated';

export type FamilyPurpose = FamilyOut['purpose'];

/** Each purpose as the pages name it. */
export const FAMILY_PURPOSE_LABELS: Record<FamilyPurpose, string> = {
  patient: 'Patient',
  control: 'Control',
  eqa: 'EQA',
  training: 'Training',
};

// The record's keys are the generated union's, each once: the list.
export const FAMILY_PURPOSES = Object.keys(FAMILY_PURPOSE_LABELS) as FamilyPurpose[];

/** What a family that is no patient's is, in a sentence. */
export const NOT_A_PATIENT: Record<Exclude<FamilyPurpose, 'patient'>, string> = {
  control: 'Control family.',
  eqa: 'External quality assessment (EQA) family.',
  training: 'Training family.',
};
