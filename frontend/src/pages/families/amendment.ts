import type { SnapshotAmendment } from '../../lib/apiSchema.generated';

export type AmendmentCategory = SnapshotAmendment['category'];

/** Why an analysis is signed out again (`signout_amendment.py`), with what each category means. */
export const AMENDMENT_CATEGORIES: Record<AmendmentCategory, { label: string; meaning: string }> = {
  correction: { label: 'Correction', meaning: 'The signed version holds an error.' },
  reclassification: { label: 'Reclassification', meaning: 'A finding is classified otherwise.' },
  new_data: { label: 'New data', meaning: 'Data were added, or imported again.' },
  changed_question: {
    label: 'Changed question',
    meaning: 'The request, the phenotype or an indication changed.',
  },
  other: { label: 'Other', meaning: 'The reason says it.' },
};

/** What a signed version amends, in words: "Correction: the note named the wrong gene." */
export const describeAmendment = ({ category, reason }: SnapshotAmendment): string =>
  `${AMENDMENT_CATEGORIES[category].label}: ${reason}`;
