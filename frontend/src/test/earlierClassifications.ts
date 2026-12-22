import type { EarlierClassificationOut, EarlierClassificationsOut } from '../lib/apiSchema.generated';

/** Another family's review of a variant: likely pathogenic, unsigned, with no criteria. */
export const earlierClassification = (
  overrides: Partial<EarlierClassificationOut> = {},
): EarlierClassificationOut => ({
  id: `review-${overrides.family_id ?? 'FAM2'}-${overrides.analysis ?? ''}`,
  family_id: 'FAM2',
  project_id: 'project-2',
  analysis: null,
  classification: 'Likely pathogenic - class 4',
  classified_for: null,
  classified_at: '2026-11-05T09:00:00Z',
  point_total: null,
  criteria: [],
  cnv_criteria: [],
  sv_call: null,
  note: null,
  signed: null,
  ...overrides,
});

/** What a variant is served with for `reviews`, the newest first. */
export const earlierClassifications = (...reviews: EarlierClassificationOut[]): EarlierClassificationsOut => ({
  classes: [...new Set(reviews.map((review) => review.classification))].map((classification) => ({
    classification,
    reviews: reviews.filter((review) => review.classification === classification).length,
  })),
  reviews,
});
