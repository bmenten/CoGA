import type { ReviewedVariantChangeOut } from '../lib/apiSchema.generated';

/** A reviewed small variant whose genotype an overwrite import changed. */
export const reviewedVariantChange = (values: Partial<ReviewedVariantChangeOut>): ReviewedVariantChangeOut => ({
  variant_id: '1-1000-A-G',
  modality: 'small_variant',
  analysis: null,
  status: 'changed',
  changes: ['clair3: PROBAND 0/1 → 1/1'],
  now_as: [],
  recorded_at: '2026-12-23T10:15:00Z',
  class_shown: null,
  tags: [],
  note: null,
  reviewed_at: '2026-12-20T09:00:00Z',
  ...values,
});
