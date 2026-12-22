// The review tags (smallVariantTags.ts): which are offered and how a deleted one is listed, the
// class tags' labels, and the class a review shows from its text and its tags.
import { describe, expect, it } from 'vitest';

import { ACMG_CLASS_LABELS } from '../../../lib/acmg';
import { CNV_CLASS_LABELS } from '../../../lib/cnvAcmg';
import { tagDefinition } from '../../../test/tagDefinitions';
import {
  ACMG_CLASSIFICATION_TAGS,
  ACMG_VUS_TIER_TAGS,
  addableTagDefinitions,
  heldTagOptions,
  normalizeReviewClassification,
  tagDefinitionLabel,
} from '../smallVariantTags';
import type { SmallVariantTagDefinition } from '../smallVariantTypes';
import reviewClassCases from './fixtures/review-class-cases.json';

describe('deleted tags', () => {
  // A deleted custom tag is listed (inactive) only for the reviews that still hold it: it is
  // never offered, and is listed where a review or a filter holds it, so it can be unticked.
  const tag = (key: string, label: string, isActive?: boolean): SmallVariantTagDefinition =>
    tagDefinition({
      key,
      label,
      group: 'custom',
      color: '#336699',
      sort_order: 500,
      scope: 'global',
      is_custom: true,
      ...(isActive === undefined ? {} : { is_active: isActive }),
    });
  const tags = [
    tag('review', 'Review'),
    tag('needs_segregation', 'Needs segregation', true),
    tag('probe_x', 'Probe X', false),
  ];

  it('offers the active tags only', () => {
    expect(addableTagDefinitions(tags).map((entry) => entry.key)).toEqual(['review', 'needs_segregation']);
  });

  it('marks a deleted tag\'s label', () => {
    expect(tags.map(tagDefinitionLabel)).toEqual(['Review', 'Needs segregation', 'Probe X (deleted)']);
  });

  it('lists the held keys no option offers, a deleted tag by its marked label', () => {
    expect(heldTagOptions(['review', 'probe_x', 'other_key'], tags, ['review', 'needs_segregation'])).toEqual([
      { value: 'other_key', label: 'other_key' },
      { value: 'probe_x', label: 'Probe X (deleted)' },
    ]);
  });

  it('lists none while the tag list is still loading', () => {
    expect(heldTagOptions(['probe_x'], [], [])).toEqual([]);
  });
});

// The owner's decision of 2026-10-28: the classification tags and the VUS tiers are in
// sentence case.
describe('class labels in sentence case', () => {
  it('names the classification tags and the VUS tiers in sentence case', () => {
    expect(ACMG_CLASSIFICATION_TAGS.map((tag) => tag.label)).toEqual([
      'Pathogenic - class 5',
      'Likely pathogenic - class 4',
      'VUS - class 3',
      'Likely benign - class 2',
      'Benign - class 1',
    ]);
    expect(ACMG_VUS_TIER_TAGS.map((tag) => tag.label)).toEqual([
      'VUS — hot',
      'VUS — warm',
      'VUS — tepid',
      'VUS — cool',
      'VUS — cold',
      'VUS — ice cold',
    ]);
    expect(ACMG_CLASS_LABELS).toEqual(Object.fromEntries(ACMG_CLASSIFICATION_TAGS.map((tag) => [tag.key, tag.label])));
    expect(Object.values(CNV_CLASS_LABELS)).toEqual(ACMG_CLASSIFICATION_TAGS.map((tag) => tag.label));
  });
});

// The class a review shows, from its text and its tags. The Variant Explorer reads it on the server
// (review_class_label in review_pg_utils.py), which reads these same cases in
// test_acmg_frontend_parity.py, so a review shows one class on both pages.
describe('the class a review shows', () => {
  it.each(reviewClassCases.cases)('$why', ({ classification, tags, shown }) => {
    expect(normalizeReviewClassification(classification, tags)).toBe(shown);
  });
});
