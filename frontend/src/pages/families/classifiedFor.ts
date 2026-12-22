import type { ClassifiedFor, EarlierClassificationsOut } from '../../lib/apiSchema.generated';
import type { GeneDiseaseLinks } from './geneDiseaseLinks';
import { getClassificationLabelFromTagKey } from './smallVariantTags';

export type InheritanceMode = NonNullable<ClassifiedFor['inheritance']>;

/** The inheritance modes a class can be given for, as written after its condition. */
export const INHERITANCE_LABELS: Record<InheritanceMode, string> = {
  AD: 'autosomal dominant',
  AR: 'autosomal recessive',
  SD: 'semidominant',
  XLD: 'X-linked dominant',
  XLR: 'X-linked recessive',
  XL: 'X-linked',
  MT: 'mitochondrial',
  YL: 'Y-linked',
};

/** "Marfan syndrome (MONDO:0007947), autosomal dominant". */
export const describeClassifiedFor = ({ condition, condition_id, inheritance }: ClassifiedFor): string =>
  `${condition}${condition_id ? ` (${condition_id})` : ''}${
    inheritance ? `, ${INHERITANCE_LABELS[inheritance]}` : ''
  }`;

const PATHOGENIC_CLASSES: readonly string[] = (['acmg_class_4', 'acmg_class_5'] as const).map(
  getClassificationLabelFromTagKey,
);

/** Whether the class shown is 4 or 5: the variant causes disease, so the reader asks which. */
export const isPathogenicClass = (shown: string | null): boolean =>
  shown !== null && PATHOGENIC_CLASSES.includes(shown);

/** A condition the dialog offers: its name and its number in MONDO or OMIM, where it has one. */
export type ConditionOption = Pick<ClassifiedFor, 'condition'> & { condition_id: string | null };

const conditionKey = (condition: string): string => condition.trim().toLowerCase();

/**
 * The conditions a class can be given for, each name once: those CoGA's other reviews of the
 * variant name, then the gene's (Monarch's causal links, the OMIM diseases, Monarch's
 * associations).
 */
export const conditionOptions = (
  earlier: EarlierClassificationsOut | null | undefined,
  links: GeneDiseaseLinks | undefined,
): ConditionOption[] => {
  const monarch = (causal: boolean): ConditionOption[] =>
    (links?.monarch ?? [])
      .filter((entry) => entry.causal === causal)
      .map((entry) => ({ condition: entry.disease_label, condition_id: entry.mondo_id }));
  const options: ConditionOption[] = [
    ...(earlier?.reviews ?? []).flatMap(({ classified_for: named }) =>
      named ? [{ condition: named.condition, condition_id: named.condition_id ?? null }] : [],
    ),
    ...monarch(true),
    ...(links?.omim ?? []).map((entry) => ({
      condition: entry.label,
      condition_id: entry.omim_id ? `OMIM:${entry.omim_id}` : null,
    })),
    ...monarch(false),
  ];
  const byName = new Map<string, ConditionOption>();
  for (const option of options) {
    const key = conditionKey(option.condition);
    if (key && !byName.has(key)) byName.set(key, option);
  }
  return [...byName.values()];
};

/** The number of a condition typed in words: the listed condition's of that name, else none. */
export const conditionIdOf = (condition: string, options: ConditionOption[]): string | null =>
  options.find((option) => conditionKey(option.condition) === conditionKey(condition))?.condition_id ?? null;
