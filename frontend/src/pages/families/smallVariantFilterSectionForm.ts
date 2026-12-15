// What the small-variant filter sections read from the form (FilterSectionForm), which of them
// are open, and how many filters each has set.

import type { ChangeEvent, SyntheticEvent } from 'react';
import { parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import { countTextAreaEntries } from './smallVariantFilterOptions';
import type { LocationProblems } from './smallVariantFilterState';
import type { FilterPerson } from './smallVariantPeople';
import { resolveCarrierScreeningCoupleMembers } from './smallVariantPresets';
import type { SmallVariantSearchState } from './smallVariantSearch';
import type { FamilyMember, GenePanel, SmallFilterState } from './smallVariantTypes';
import type { GtGroupId } from './useDraftFilterSearch';
import { countNonEmpty } from './variantFilterFormUtils';

export const DEFAULT_OPEN_SECTIONS = {
  phenotype: false,
  svSecondHit: false,
  inheritance: false,
  categories: false,
  pathogenicity: false,
  annotations: false,
  inSilico: false,
  frequency: false,
  recurrence: false,
  callQuality: false,
  locations: false,
  exclude: false,
  review: false,
};

export type OpenSections = typeof DEFAULT_OPEN_SECTIONS;

type FilterOption = { value: string; label: string };
/** What the section components read from the form. */
export interface FilterSectionForm
  extends Pick<
    SmallVariantSearchState,
    | 'draftFilters'
    | 'members'
    | 'sampleDraftFilters'
    | 'handleGtToggle'
    | 'handlePersonScopeChange'
    | 'handleSampleFieldChange'
    | 'setDraftFilterValue'
    | 'toggleDraftFilterListValue'
  > {
  panels: GenePanel[];
  categoryLabels?: Record<number, string>;
  niptInheritancePresets?: { value: string; label: string; categories?: string }[];
  categoryCounts: Record<string, number> | null;
  openSections: OpenSections;
  handleSectionToggle: (
    section: keyof OpenSections,
  ) => (event: SyntheticEvent<HTMLDetailsElement>) => void;
  summarizeSection: (count: number, emptyLabel: string) => string;
  offers: (key: keyof SmallFilterState) => boolean;
  /**
   * The monogenic NIPT page: the callset recurrence filter sits in its Recurrence section with
   * the plasma calls' recurrence, not under Frequency as on the family small-variant page.
   */
  nipt: boolean;
  handleDraftFieldChange: (
    event: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>,
  ) => void;
  toggleSingleValueCheckbox: (key: keyof SmallFilterState, optionValue: string) => void;
  updateInheritanceGenotypes: (strategy: (member: FamilyMember) => ReadonlySet<GtGroupId>) => void;
  /** The family's people: its members joined by their same-individual links. */
  people: FilterPerson[];
  /** The members whose genotypes are narrowed (some, not all, genotype groups ticked). */
  activeGenotypeMemberCount: number;
  /** The members with a call-quality minimum set. */
  activeQualityMemberCount: number;
  carrierScreeningCouple: ReturnType<typeof resolveCarrierScreeningCoupleMembers>;
  clinvarOptions: FilterOption[];
  standardTagOptions: FilterOption[];
  customTagOptions: FilterOption[];
  /** The selected tags no option offers (a deleted tag), to be shown so they can be unticked. */
  selectedHeldTagOptions: (selected: string[]) => FilterOption[];
  /** Draft location filters that cannot be read, shown under their fields. */
  draftLocationProblems?: LocationProblems | null;
  /**
   * The family small-variant page: how an inheritance filter reads the members without calls in
   * the callsets the list reads (membersWithoutCalls.ts), said in the Inheritance section.
   */
  membersWithoutCallsNote?: string | null;
}
/**
 * How many filters each section has set in the draft: the count its summary bar shows
 * ("2 active"), and what the collapsed advanced panel adds up.
 */
export const SECTION_FILTER_COUNTS: Record<
  keyof OpenSections,
  (
    form: Pick<
      FilterSectionForm,
      'draftFilters' | 'activeGenotypeMemberCount' | 'activeQualityMemberCount' | 'offers' | 'nipt'
    >,
  ) => number
> = {
  phenotype: ({ draftFilters }) => (draftFilters.prioritize === 'true' ? 1 : 0),
  svSecondHit: ({ draftFilters }) => (draftFilters.require_sv_second_hit === 'true' ? 1 : 0),
  inheritance: ({ draftFilters, activeGenotypeMemberCount }) =>
    activeGenotypeMemberCount +
    (draftFilters.expanded_carrier_screening === 'true' ? 1 : 0) +
    countNonEmpty(draftFilters.inheritance, draftFilters.type, draftFilters.source, draftFilters.ps),
  // The NIPT categories and everything else that row sets: the inheritance view and its
  // options and the minimum confidence.
  categories: ({ draftFilters }) =>
    parseCommaSeparatedValues(draftFilters.category).length +
    countNonEmpty(
      draftFilters.inheritance,
      draftFilters.de_novo_priority,
      draftFilters.include_not_inherited,
      draftFilters.min_confidence,
    ),
  pathogenicity: ({ draftFilters }) =>
    parseCommaSeparatedValues(draftFilters.clinvar).length,
  annotations: ({ draftFilters }) =>
    parseCommaSeparatedValues(draftFilters.impact).length +
    parseCommaSeparatedValues(draftFilters.effect).length +
    countNonEmpty(
      draftFilters.transcript,
      draftFilters.rsid,
      draftFilters.hgvsc,
      draftFilters.hgvsp,
      draftFilters.canonical_only,
      draftFilters.mane_only,
      draftFilters.lof_only,
    ),
  // SpliceAI is set under In silico; the search also lets a variant at its minimum pass the
  // consequence and impact filters (the Annotations note says so).
  inSilico: ({ draftFilters }) =>
    countNonEmpty(
      draftFilters.min_cadd,
      draftFilters.min_revel,
      draftFilters.min_spliceai,
      draftFilters.sift,
      draftFilters.polyphen,
    ),
  frequency: ({ draftFilters, offers, nipt }) =>
    countNonEmpty(
      draftFilters.max_gnomad_af,
      draftFilters.max_gnomad_exomes_af,
      draftFilters.max_gnomad_genomes_af,
      draftFilters.max_gnomad_popmax_af,
      draftFilters.max_topmed_af,
      draftFilters.max_gnomad_ac,
      draftFilters.max_gnomad_hom_count,
      draftFilters.max_gnomad_hemi_count,
    ) + (offers('max_callset_families') && !nipt ? countNonEmpty(draftFilters.max_callset_families) : 0),
  // The NIPT page's recurrence filters: the families of the callset that carry the allele and
  // the plasmas it is an unexplained low-VAF call in.
  recurrence: ({ draftFilters }) =>
    countNonEmpty(draftFilters.max_callset_families, draftFilters.max_unexplained_recurrence),
  callQuality: ({ draftFilters, activeQualityMemberCount }) =>
    activeQualityMemberCount + (draftFilters.pass_only === 'true' ? 1 : 0),
  locations: ({ draftFilters }) =>
    countNonEmpty(draftFilters.panel_id) +
    (draftFilters.gene.trim() ? countTextAreaEntries(draftFilters.gene) : 0) +
    (draftFilters.intervals.trim() ? countTextAreaEntries(draftFilters.intervals) : 0),
  exclude: ({ draftFilters }) =>
    parseCommaSeparatedValues(draftFilters.exclude_clinvar).length +
    parseCommaSeparatedValues(draftFilters.exclude_review_tags).length +
    (draftFilters.exclude_gene.trim() ? countTextAreaEntries(draftFilters.exclude_gene) : 0) +
    (draftFilters.exclude_intervals.trim()
      ? countTextAreaEntries(draftFilters.exclude_intervals)
      : 0),
  // A search without the classification filter (the NIPT list) offers the review tags only.
  review: ({ draftFilters, offers }) =>
    (offers('classification') ? parseCommaSeparatedValues(draftFilters.classification).length : 0) +
    parseCommaSeparatedValues(draftFilters.review_tags).length +
    (offers('has_notes') && draftFilters.has_notes === 'true' ? 1 : 0),
};
