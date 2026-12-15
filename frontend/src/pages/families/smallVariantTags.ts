// The review tags and ACMG classes of small variants (and SVs, which share them): their groups,
// labels and order, the tags a review or a filter may add, and the class a review shows.

import type { AcmgVusTier } from '../../lib/acmg';
import { reviewTagLabel } from '../../lib/reviewTags';
import type { SmallVariantTagDefinition } from './smallVariantTypes';

export const SYSTEM_TAG_GROUP_LABELS: Record<SmallVariantTagDefinition['group'], string> = {
  collaboration: 'Collaboration',
  classification: 'ACMG classification',
  custom: 'Custom',
};
export const COLLABORATION_QUICK_TAGS = {
  review: 'review',
  excluded: 'excluded',
  report: 'report',
} as const;
export const REPORT_TAG_KEY = COLLABORATION_QUICK_TAGS.report;
export const ACMG_CLASSIFICATION_TAGS = [
  { key: 'acmg_class_5', label: 'Pathogenic - class 5' },
  { key: 'acmg_class_4', label: 'Likely pathogenic - class 4' },
  { key: 'acmg_class_3', label: 'VUS - class 3' },
  { key: 'acmg_class_2', label: 'Likely benign - class 2' },
  { key: 'acmg_class_1', label: 'Benign - class 1' },
] as const;
export const ACMG_CLASSIFICATION_TAG_KEYS = ACMG_CLASSIFICATION_TAGS.map((entry) => entry.key);

export const ACMG_CLASSIFICATION_LABELS = Object.fromEntries(
  ACMG_CLASSIFICATION_TAGS.map((entry) => [entry.key, entry.label]),
) as Record<string, string>;

export const REVIEW_CLASSIFICATION_OPTIONS = ACMG_CLASSIFICATION_TAGS.map((entry) => entry.label);

// The classes the P/LP/VUS quick choice and the ClinVar-review preset filter on.
export const PATHOGENIC_TO_VUS_CLASSIFICATIONS: readonly string[] = ['acmg_class_5', 'acmg_class_4', 'acmg_class_3'].map(
  (key) => ACMG_CLASSIFICATION_LABELS[key],
);
// The VUS temperature tags, one per tier (lib/acmg vusTierForPoints). Auto-managed alongside the
// acmg_class_* tags so a "hot VUS" is filterable/reportable through the existing review-tag pipeline.
export const ACMG_VUS_TIER_TAGS = [
  { key: 'acmg_vus_hot', label: 'VUS — hot' },
  { key: 'acmg_vus_warm', label: 'VUS — warm' },
  { key: 'acmg_vus_tepid', label: 'VUS — tepid' },
  { key: 'acmg_vus_cool', label: 'VUS — cool' },
  { key: 'acmg_vus_cold', label: 'VUS — cold' },
  { key: 'acmg_vus_ice_cold', label: 'VUS — ice cold' },
] as const;
export const ACMG_VUS_TIER_TAG_KEYS = ACMG_VUS_TIER_TAGS.map((entry) => entry.key);
export const ACMG_VUS_TIER_TAG_BY_TIER: Record<AcmgVusTier, string> = {
  hot: 'acmg_vus_hot',
  warm: 'acmg_vus_warm',
  tepid: 'acmg_vus_tepid',
  cool: 'acmg_vus_cool',
  cold: 'acmg_vus_cold',
  ice_cold: 'acmg_vus_ice_cold',
};
// All ACMG-derived tags the modal owns automatically (class + VUS tier); these
// are excluded from the manually-editable tag set and re-derived on each save.
export const ACMG_AUTO_MANAGED_TAG_KEYS = [
  ...ACMG_CLASSIFICATION_TAG_KEYS,
  ...ACMG_VUS_TIER_TAG_KEYS,
];

export const getTagDefinitionMap = (tags: SmallVariantTagDefinition[]) =>
  Object.fromEntries(tags.map((tag) => [tag.key, tag]));
export const sortTagDefinitions = (tags: SmallVariantTagDefinition[]) =>
  [...tags].sort((left, right) => {
    const groupOrder = ['collaboration', 'classification', 'custom'];
    const groupDiff =
      groupOrder.indexOf(left.group) - groupOrder.indexOf(right.group);
    if (groupDiff !== 0) return groupDiff;
    if (left.sort_order !== right.sort_order) return left.sort_order - right.sort_order;
    return left.label.localeCompare(right.label, undefined, { sensitivity: 'base' });
  });
export const normalizeTagKeys = (keys: Iterable<string>) =>
  Array.from(new Set(Array.from(keys).map((key) => key.trim()).filter(Boolean))).sort((a, b) =>
    a.localeCompare(b),
  );
/**
 * The tags a review or a filter may add. A deleted custom tag is listed (inactive) only so
 * the reviews that still hold it can show it, never offered.
 */
export const addableTagDefinitions = (tags: SmallVariantTagDefinition[]) =>
  tags.filter((tag) => tag.is_active !== false);
/** A tag's label as a review shows it: a deleted tag is marked, it can no longer be added. */
export const tagDefinitionLabel = (tag: SmallVariantTagDefinition) => reviewTagLabel(tag, tag.key);
/**
 * Options for the tag keys a review or a filter holds that the offered options leave out: a
 * deleted tag, or a key the tag list does not hold. They are listed so they can be unticked;
 * the save keeps a tag the review holds, but adds none of these. While the tag list loads
 * (it is empty: a loaded one always holds the built-in tags) there are none.
 */
export const heldTagOptions = (
  heldKeys: Iterable<string>,
  tags: SmallVariantTagDefinition[],
  offeredKeys: Iterable<string>,
) => {
  if (!tags.length) return [];
  const offered = new Set(offeredKeys);
  const byKey = getTagDefinitionMap(tags);
  return normalizeTagKeys(heldKeys)
    .filter((key) => !offered.has(key))
    .map((key) => ({ value: key, label: byKey[key] ? tagDefinitionLabel(byKey[key]) : key }));
};
// A classification stored as the bare class word ("Pathogenic", "VUS") rather than the class
// label the review dialog writes: the review API takes free text, so any client can store
// one. It reads as the class it names, in the live lists and in a signed version's SVs alike.
const CLASS_WORD_TAG_KEYS: Record<string, string> = {
  pathogenic: 'acmg_class_5',
  'likely pathogenic': 'acmg_class_4',
  vus: 'acmg_class_3',
  'likely benign': 'acmg_class_2',
  benign: 'acmg_class_1',
};
export const getClassificationTagKeyFromClassification = (value?: string | null) => {
  const normalized = value?.trim().toLowerCase() || '';
  if (!normalized) return '';
  return CLASS_WORD_TAG_KEYS[normalized] || '';
};
export const getClassificationTagKeyFromTags = (tags: Iterable<string>) =>
  ACMG_CLASSIFICATION_TAG_KEYS.find((key) => Array.from(tags).includes(key)) || '';
export const getClassificationLabelFromTagKey = (tagKey?: string | null) =>
  (tagKey ? ACMG_CLASSIFICATION_LABELS[tagKey] : '') || '';
/**
 * The ACMG class tag of the class a review shows (normalizeReviewClassification): the class a
 * bare class word in its text names, else its most severe class tag. '' when it shows its text
 * as stored, or nothing. A VUS tier or *Secondary finding* is no class tag.
 */
export const getReviewClassTagKey = (value?: string | null, tags?: Iterable<string> | null) =>
  getClassificationTagKeyFromClassification(value) || (tags ? getClassificationTagKeyFromTags(tags) : '');
/**
 * The class a review shows, the one rule of every page that shows a small-variant review's
 * class and of both classification filters: a bare class word in the text
 * ("VUS") as that class's label, else the most severe ACMG class tag's label, else the text as
 * stored, trimmed. The server's review_class_label (review_pg_utils.py) reads a review alike;
 * both read the cases of __tests__/fixtures/review-class-cases.json.
 */
export const normalizeReviewClassification = (value?: string | null, tags?: Iterable<string> | null) => {
  const tagKey = getReviewClassTagKey(value, tags);
  return tagKey ? getClassificationLabelFromTagKey(tagKey) : value?.trim() || '';
};
