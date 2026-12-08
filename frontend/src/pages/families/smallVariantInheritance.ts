// The inheritance modes of the small-variant search and the NIPT inheritance views, and how
// each is labelled.

/**
 * The inheritance modes of the family small-variant list: the only inheritance it reads
 * (`_SUPPORTED_SMALL_INHERITANCE` in clickhouse_variant_queries.py), with the other spellings it
 * reads as one of them (`_SMALL_INHERITANCE_ALIASES`). The server refuses any other value, and
 * with it the whole search (400 "Unsupported small-variant inheritance filter");
 * `test_small_variant_page_sends_what_the_list_reads.py` fails when the lists differ. A search
 * saved on the NIPT page, or a link, can carry one of the NIPT list's views
 * (`NIPT_INHERITANCE_VIEWS`): the small-variant page does not send it and names it as a filter the
 * list does not apply. Its fetal de novo view (`de_novo`) is not the family's de novo / dominant
 * mode: the server refuses it.
 */
export const SMALL_VARIANT_INHERITANCE_MODES = [
  'de_novo_dominant',
  'dominant_incomplete_penetrance',
  'recessive_homozygous',
  'compound_het',
  'x_linked',
  'recessive',
  'all_compound_het_grouped',
] as const;

export type SmallVariantInheritanceMode = (typeof SMALL_VARIANT_INHERITANCE_MODES)[number];
export const SMALL_VARIANT_INHERITANCE_ALIASES: Readonly<Record<string, SmallVariantInheritanceMode>> = {
  compound_heterozygous: 'compound_het',
  recessive_hom: 'recessive_homozygous',
  homozygous_recessive: 'recessive_homozygous',
  dominant: 'de_novo_dominant',
  xlinked: 'x_linked',
  x_linked_recessive: 'x_linked',
};
/**
 * The mode the small-variant list reads an inheritance as: a mode as it is, another spelling of
 * one as that mode; null for any other value, which the list refuses. Exact names only: a
 * spelling the server would read only after folding its case or separators is not sent either.
 */
export const smallVariantInheritanceMode = (value: string): SmallVariantInheritanceMode | null => {
  if ((SMALL_VARIANT_INHERITANCE_MODES as readonly string[]).includes(value)) {
    return value as SmallVariantInheritanceMode;
  }
  return Object.prototype.hasOwnProperty.call(SMALL_VARIANT_INHERITANCE_ALIASES, value)
    ? SMALL_VARIANT_INHERITANCE_ALIASES[value]
    : null;
};
/**
 * Whether the list's inheritance value leaves variants out: every mode does but the grouped view
 * (`all_compound_het_grouped`), which keeps what the search without a mode keeps and only lists
 * the compound-het pairs among those variants together.
 */
export const inheritanceLeavesVariantsOut = (value: string): boolean =>
  Boolean(value) && value !== 'all_compound_het_grouped';
export const SMALL_INHERITANCE_LABELS: Record<SmallVariantInheritanceMode, string> = {
  de_novo_dominant: 'De novo / dominant',
  dominant_incomplete_penetrance: 'Dominant, incomplete penetrance',
  recessive_homozygous: 'Recessive (homozygous)',
  compound_het: 'Compound heterozygous',
  x_linked: 'X-linked recessive',
  recessive: 'Recessive (hom + compound het + X-linked)',
  all_compound_het_grouped: 'All, compound het grouped',
};

/**
 * The inheritance views of the NIPT variant list: the only inheritance it takes. The server
 * refuses any other, and with it the whole search (`_INHERITANCE_VIEWS`, which
 * `nipt_service.get_family_nipt_variants` checks: 400 "Unsupported NIPT inheritance preset");
 * `test_nipt_service.py` fails when the two lists differ. A saved search made on the
 * small-variant list, or a link, can carry another mode (dominant, for one): the NIPT page does
 * not send it and names it as a filter the list does not apply.
 */
export const NIPT_INHERITANCE_VIEWS = ['de_novo', 'paternal_dominant', 'maternal_dominant', 'recessive_at_risk'] as const;

export type NiptInheritanceView = (typeof NIPT_INHERITANCE_VIEWS)[number];
export const isNiptInheritanceView = (value: string): value is NiptInheritanceView =>
  (NIPT_INHERITANCE_VIEWS as readonly string[]).includes(value);

// The inheritance views of the NIPT variant list, as its control and the chips name them.
export const NIPT_INHERITANCE_LABELS: Record<NiptInheritanceView, string> = {
  de_novo: 'De novo in the fetus',
  paternal_dominant: 'Paternal, inherited by the fetus',
  maternal_dominant: 'Maternal, inherited by the fetus',
  recessive_at_risk: 'Recessive: both parents carriers',
};
/**
 * An inheritance as the chips and the notes name it: a small-variant mode, or another spelling of
 * one, by that mode's label; a NIPT view by its own; anything else as written.
 */
export const inheritanceLabel = (value: string): string => {
  const mode = smallVariantInheritanceMode(value);
  if (mode) return SMALL_INHERITANCE_LABELS[mode];
  return isNiptInheritanceView(value) ? NIPT_INHERITANCE_LABELS[value] : value;
};
