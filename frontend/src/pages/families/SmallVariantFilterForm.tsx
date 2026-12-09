import { useMemo, useState } from 'react';
import type { ChangeEvent } from 'react';
import type {
  SmallVariantSearchState,
} from './smallVariantSearch';
import type {
  ActiveSmallFilterChip,
  FamilyMember,
  GenePanel,
  SmallFilterState,
  SmallVariantFilterPreset,
  SmallVariantSampleFilter,
  SmallPreset,
  SmallVariantTagDefinition,
} from './smallVariantTypes';
import {
  addableTagDefinitions,
  heldTagOptions,
  sortTagDefinitions,
} from './smallVariantTags';
import {
  ALL_GT_GROUPS,
  buildSmallVariantQueryParams,
  type LocationProblems,
} from './smallVariantFilterState';
import {
  BUILT_IN_SMALL_PRESETS,
  resolveCarrierScreeningCoupleMembers,
} from './smallVariantPresets';
import { filterPeople, placePersonRequirements } from './smallVariantPeople';
import {
  LocationsFilterSection,
  ExcludeFilterSection,
  ReviewFilterSection,
} from './smallVariantFilterSections';
import {
  EVERY_GT_GROUP,
  GT_GROUP_OPTIONS,
} from './smallVariantFilterOptions';
import {
  DEFAULT_OPEN_SECTIONS,
  type FilterSectionForm,
  type OpenSections,
  SECTION_FILTER_COUNTS,
} from './smallVariantFilterSectionForm';
import {
  PhenotypeFilterSection,
  SvSecondHitFilterSection,
  InheritanceFilterSection,
  NiptCategoriesFilterSection,
  NiptRecurrenceFilterSection,
  CallQualityFilterSection,
} from './smallVariantFamilySections';
import {
  PathogenicityFilterSection,
  AnnotationsFilterSection,
  InSilicoFilterSection,
  FrequencyFilterSection,
} from './smallVariantAnnotationSections';
import {
  PresetMenu,
  SaveSearchPanel,
  VariantFilterFormShell,
  readPresetChoice,
  useFilterSections,
  useSaveDraft,
} from './VariantFilterFormShell';
import type { GtGroupId } from './useDraftFilterSearch';
import { reviewTagLabel } from '../../lib/reviewTags';

type SmallVariantFilterFormProps = Pick<
  SmallVariantSearchState,
  | 'activeFilterChips'
  | 'applyPreset'
  | 'applySavedPreset'
  | 'draftFilters'
  | 'handleApply'
  | 'handleGtToggle'
  | 'handlePersonScopeChange'
  | 'handleReset'
  | 'handleSampleFieldChange'
  | 'members'
  | 'relationships'
  | 'removeActiveFilterChip'
  | 'sampleDraftFilters'
  | 'setDraftFilterValue'
  | 'toggleDraftFilterListValue'
> & {
  panels: GenePanel[];
  presets: SmallVariantFilterPreset[];
  tags: SmallVariantTagDefinition[];
  onSaveCurrentPreset: (payload: {
    name: string;
    description?: string;
  }) => Promise<void>;
  savingPreset?: boolean;
  feedback?: {
    tone: 'error' | 'success';
    message: string;
  } | null;
  /**
   * When false, family/sample-specific controls (inheritance, per-sample
   * genotype/QC, pedigree-derived presets) are hidden. Used by the family-
   * agnostic Global Small Variant Explorer. Defaults to true.
   */
  familyAware?: boolean;
  /**
   * Filters the search behind this form does not apply. They get no control, so the
   * form never offers a filter the results would not reflect (the Global Small Variant
   * Explorer; the NIPT page; the family small-variant page, whose list applies none of
   * the NIPT list's own filters). Defaults to none.
   */
  unsupportedFilters?: ReadonlySet<keyof SmallFilterState>;
  /**
   * Said once under the active filters: which filters of the search (from a saved search or
   * a link) the list does not apply, and so has no chip for (the NIPT page; the family
   * small-variant page, for a search saved on the NIPT page).
   */
  unappliedFiltersNote?: string | null;
  /**
   * Said in the Inheritance section (the family small-variant page): how an inheritance filter
   * reads the members without calls in the callsets the list reads (membersWithoutCalls.ts).
   */
  membersWithoutCallsNote?: string | null;
  /**
   * Monogenic NIPT mode. When 'nipt', the genotype/inheritance subsection is
   * replaced by a maternal/fetal Categories subsection. The NIPT page passes the review
   * filters its list does not apply as `unsupportedFilters` (NIPT_UNSUPPORTED_FILTERS):
   * its review subsection offers the review tags only. Defaults to 'small-variant' so the
   * small-variant and global-explorer pages are untouched.
   */
  mode?: 'small-variant' | 'nipt';
  /** NIPT: per-category variant counts, shown next to each category option; null when
   * they could not be loaded, so they read as unknown rather than 0. */
  categoryCounts?: Record<string, number> | null;
  /** Draft location filters that cannot be read, named under their fields. */
  draftLocationProblems?: LocationProblems | null;
  /** NIPT: labels for the eight maternal/fetal categories. */
  categoryLabels?: Record<number, string>;
  /**
   * NIPT: inheritance presets (de novo / paternal dominant / …). `categories` is
   * the comma-joined category list to check when the preset is picked (de novo →
   * '1', paternal dominant → '7', maternal dominant → '3'); omit it to leave the
   * category checkboxes untouched, or pass '' to clear them.
   */
  niptInheritancePresets?: { value: string; label: string; categories?: string }[];
  /**
   * Built-in quick presets shown in the toolbar. Defaults to the small-variant
   * built-ins; the NIPT page passes its own (de novo / recessive).
   */
  builtInPresets?: typeof BUILT_IN_SMALL_PRESETS;
  /**
   * The preset the page opened on (the family small-variant page's fresh-open default),
   * named as the active filter until another is picked or the filters are cleared. Pass it
   * once the draft holds it; `overrides` are what the page set on top of the preset (the
   * Mendeliome panel), so "Reset to preset" restores the same draft.
   */
  initialPreset?: {
    value: string;
    label: string;
    overrides?: Partial<SmallFilterState>;
  } | null;
  /**
   * When true, the filter categories sit behind an "Advanced filters" toggle, collapsed on
   * open (the family small-variant and NIPT pages). The fields stay mounted while collapsed,
   * so collapsing never changes a filter.
   */
  collapsibleAdvanced?: boolean;
};

/** The preset or saved search the draft was loaded from, and the draft it loaded. */
type LoadedPreset = {
  value: string;
  label: string;
  isDefault: boolean;
  overrides?: Partial<SmallFilterState>;
  /** The draft as the preset left it (draftKey); null until the preset's draft has landed. */
  baseline: string | null;
  /** The draft object the preset replaces: the baseline is taken once the draft differs. */
  pendingFrom: SmallFilterState | null;
};

/**
 * The draft as a comparable key: its query parameters, sorted, so the order values were
 * ticked in does not count as a change. Only compared, never sent.
 */
const draftKey = (
  filters: SmallFilterState,
  sampleFilters: Record<string, SmallVariantSampleFilter>,
) => {
  const params = buildSmallVariantQueryParams(filters, sampleFilters, 1);
  return Array.from(params.entries())
    .map(([key, value]) => {
      if (key !== 'sample_filter') return `${key}=${value}`;
      // sample:gt|gt…:qual:dp:af:ad_alt[:person] — the genotypes in the order they were ticked.
      const [sample, gt = '', ...thresholds] = value.split(':');
      return `${key}=${[sample, gt.split('|').sort().join('|'), ...thresholds].join(':')}`;
    })
    .sort()
    .join('&');
};

const CLINVAR_OPTIONS = [
  'Pathogenic',
  'Likely pathogenic',
  'Uncertain significance',
  'Likely benign',
  'Benign',
  'Conflicting classifications',
] as const;

const SmallVariantFilterForm = ({
  activeFilterChips,
  applyPreset,
  applySavedPreset,
  draftFilters,
  handleApply,
  handleGtToggle,
  handlePersonScopeChange,
  handleReset,
  handleSampleFieldChange,
  members,
  relationships,
  panels,
  presets,
  removeActiveFilterChip,
  sampleDraftFilters,
  setDraftFilterValue,
  tags,
  toggleDraftFilterListValue,
  onSaveCurrentPreset,
  savingPreset = false,
  feedback = null,
  familyAware = true,
  unsupportedFilters,
  unappliedFiltersNote = null,
  membersWithoutCallsNote = null,
  mode = 'small-variant',
  categoryCounts = {},
  draftLocationProblems = null,
  categoryLabels,
  niptInheritancePresets,
  builtInPresets = BUILT_IN_SMALL_PRESETS,
  initialPreset = null,
  collapsibleAdvanced = false,
}: SmallVariantFilterFormProps) => {
  const offers = (key: keyof SmallFilterState) => !unsupportedFilters?.has(key);
  const [selectedQuickPreset, setSelectedQuickPreset] = useState('');
  const saveDraft = useSaveDraft();
  const { openSections, handleSectionToggle, setAllSections } =
    useFilterSections<OpenSections>(DEFAULT_OPEN_SECTIONS);
  const [loadedPreset, setLoadedPreset] = useState<LoadedPreset | null>(null);
  const [initialPresetTaken, setInitialPresetTaken] = useState(false);
  const currentDraftKey = draftKey(draftFilters, sampleDraftFilters);
  // The page's opening preset is named once its draft is in place; a pick before then wins.
  if (initialPreset && !initialPresetTaken) {
    setInitialPresetTaken(true);
    setSelectedQuickPreset(initialPreset.value);
    setLoadedPreset({
      value: initialPreset.value,
      label: initialPreset.label,
      isDefault: true,
      overrides: initialPreset.overrides,
      baseline: currentDraftKey,
      pendingFrom: null,
    });
  }
  // A picked preset lands in the draft with this render: take that draft as its baseline.
  if (loadedPreset && loadedPreset.baseline === null && draftFilters !== loadedPreset.pendingFrom) {
    setLoadedPreset({ ...loadedPreset, baseline: currentDraftKey, pendingFrom: null });
  }
  const presetModified =
    loadedPreset !== null &&
    loadedPreset.baseline !== null &&
    loadedPreset.baseline !== currentDraftKey;
  const carrierScreeningCouple = resolveCarrierScreeningCoupleMembers(members, relationships);
  const people = useMemo(() => filterPeople(members, relationships), [members, relationships]);
  const availableBuiltInPresets = builtInPresets.filter(
    (preset) => preset.value !== 'expanded_carrier_screening' || carrierScreeningCouple,
  );

  const handleDraftFieldChange = (
    event: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>,
  ) => {
    setDraftFilterValue(event.target.name as keyof SmallFilterState, event.target.value);
  };

  const getActiveChipLabel = (chip: ActiveSmallFilterChip) => {
    if (chip.kind === 'top' && chip.key === 'panel_id' && chip.value) {
      const panel = panels.find((entry) => entry.id === chip.value);
      return `Gene panel: ${panel?.name || chip.value}`;
    }
    // A deleted tag reads "(deleted)", as on the other chips (`reviewTagLabel`).
    if (chip.kind === 'top' && chip.key === 'review_tags' && chip.value) {
      const tag = tags.find((entry) => entry.key === chip.value);
      return `Review tags: ${reviewTagLabel(tag, chip.value)}`;
    }
    if (chip.kind === 'top' && chip.key === 'clinvar' && chip.value) {
      return `Pathogenicity: ${chip.value}`;
    }
    if (chip.kind === 'top' && chip.key === 'exclude_clinvar' && chip.value) {
      return `Exclude pathogenicity: ${chip.value}`;
    }
    if (chip.kind === 'top' && chip.key === 'exclude_review_tags' && chip.value) {
      const tag = tags.find((entry) => entry.key === chip.value);
      return `Exclude review tags: ${reviewTagLabel(tag, chip.value)}`;
    }
    return chip.label;
  };

  const activeGenotypeMemberCount = members.filter((member) => {
    const sampleFilter = sampleDraftFilters[member.sample_id];
    return Boolean(
      sampleFilter && sampleFilter.gt.length > 0 && sampleFilter.gt.length < ALL_GT_GROUPS.length,
    );
  }).length;
  const activeQualityMemberCount = members.filter((member) => {
    const sampleFilter = sampleDraftFilters[member.sample_id];
    return Boolean(
      sampleFilter &&
        (sampleFilter.qual || sampleFilter.dp || sampleFilter.af || sampleFilter.ad_alt),
    );
  }).length;

  const clinvarOptions = CLINVAR_OPTIONS.map((option) => ({
    value: option,
    label: option,
  }));
  const sortedTagDefinitions = sortTagDefinitions(addableTagDefinitions(tags));
  const standardTagOptions = sortedTagDefinitions
    .filter((tag) => !tag.is_custom)
    .map((tag) => ({
      value: tag.key,
      label: tag.label,
    }));
  const customTagOptions = sortedTagDefinitions
    .filter((tag) => tag.is_custom)
    .map((tag) => ({
      value: tag.key,
      label: tag.label,
    }));
  // A deleted tag a preset or a link still filters on is offered nowhere: it is listed where
  // it is selected, marked, so it can be unticked.
  const selectedHeldTagOptions = (selected: string[]) =>
    heldTagOptions(
      selected,
      tags,
      sortedTagDefinitions.map((tag) => tag.key),
    );

  const summarizeSection = (count: number, emptyLabel: string) =>
    count > 0 ? `${count} active` : emptyLabel;

  const toggleSingleValueCheckbox = (key: keyof SmallFilterState, optionValue: string) => {
    setDraftFilterValue(key, draftFilters[key] === optionValue ? '' : optionValue);
  };

  // Selecting a preset populates the draft filters immediately (chips + sample
  // thresholds update) so the user can review/tweak before hitting Apply. The
  // single "Apply filters" button is what actually runs the search.
  const loadPreset = (value: string, overrides?: Partial<SmallFilterState>) => {
    const choice = readPresetChoice<SmallPreset, SmallVariantFilterPreset>(value, presets);
    if (!choice) return false;
    if (choice.kind === 'built-in') applyPreset(choice.preset);
    else applySavedPreset(choice.preset);
    Object.entries(overrides ?? {}).forEach(([key, overrideValue]) => {
      setDraftFilterValue(key as keyof SmallFilterState, overrideValue ?? '');
    });
    return true;
  };

  const presetLabel = (value: string) => {
    if (value.startsWith('built-in:')) {
      const id = value.replace('built-in:', '');
      return builtInPresets.find((preset) => preset.value === id)?.label ?? id;
    }
    return presets.find((entry) => `saved:${entry.id}` === value)?.name ?? value;
  };

  const populateFromQuickPreset = (value: string) => {
    setSelectedQuickPreset(value);
    setInitialPresetTaken(true);
    if (!value) {
      setLoadedPreset(null);
      return;
    }
    // Both apply functions do nothing without family members: then nothing was loaded.
    if (members.length && loadPreset(value)) {
      setLoadedPreset({
        value,
        label: presetLabel(value),
        isDefault: false,
        baseline: null,
        pendingFrom: draftFilters,
      });
    } else {
      setLoadedPreset(null);
    }
  };

  // Put the loaded preset's draft back (the preset loaded again, as picking it does).
  const resetToLoadedPreset = () => {
    if (loadedPreset) loadPreset(loadedPreset.value, loadedPreset.overrides);
  };
  const canResetToPreset =
    loadedPreset !== null &&
    (loadedPreset.value.startsWith('built-in:') ||
      presets.some((entry) => `saved:${entry.id}` === loadedPreset.value));

  const clearAllFilters = () => {
    setSelectedQuickPreset('');
    setLoadedPreset(null);
    setInitialPresetTaken(true);
    handleReset();
  };

  const setSampleGtGroups = (sampleId: string, targetGroups: ReadonlySet<GtGroupId>) => {
    const current = sampleDraftFilters[sampleId];
    if (!current) return;
    GT_GROUP_OPTIONS.forEach((group) => {
      const currentlySelected = group.values.every((value) => current.gt.includes(value));
      const shouldBeSelected = targetGroups.has(group.id);
      if (currentlySelected !== shouldBeSelected) {
        handleGtToggle(sampleId, group.id, shouldBeSelected);
      }
    });
  };

  // A quick choice's genotypes, placed as the presets place them (smallVariantPeople.ts): an
  // affected person's samples other than its stand-in keep every genotype.
  const updateInheritanceGenotypes = (
    strategy: (member: FamilyMember) => ReadonlySet<GtGroupId>,
  ) => {
    placePersonRequirements(people, strategy).forEach(({ sample, value, person }) => {
      setSampleGtGroups(sample, value ?? EVERY_GT_GROUP);
      handlePersonScopeChange(sample, person);
    });
  };

  // What the section components read.
  const form: FilterSectionForm = {
    activeGenotypeMemberCount,
    activeQualityMemberCount,
    carrierScreeningCouple,
    categoryCounts,
    categoryLabels,
    clinvarOptions,
    customTagOptions,
    draftFilters,
    draftLocationProblems,
    handleDraftFieldChange,
    handleGtToggle,
    handlePersonScopeChange,
    handleSampleFieldChange,
    handleSectionToggle,
    members,
    membersWithoutCallsNote,
    nipt: mode === 'nipt',
    niptInheritancePresets,
    offers,
    openSections,
    panels,
    people,
    sampleDraftFilters,
    selectedHeldTagOptions,
    setDraftFilterValue,
    standardTagOptions,
    summarizeSection,
    toggleDraftFilterListValue,
    toggleSingleValueCheckbox,
    updateInheritanceGenotypes,
  };

  // The categories the form shows, as rendered below, and how many have a filter set.
  const visibleSections = (Object.keys(SECTION_FILTER_COUNTS) as (keyof OpenSections)[]).filter(
    (section) => {
      if (
        section === 'phenotype' ||
        section === 'svSecondHit' ||
        section === 'inheritance' ||
        section === 'callQuality'
      ) {
        return familyAware;
      }
      if (section === 'categories' || section === 'recurrence') return mode === 'nipt';
      return true;
    },
  );
  const sectionsWithFilters = visibleSections.filter(
    (section) => SECTION_FILTER_COUNTS[section](form) > 0,
  ).length;

  // The preset menu, saving and the active preset: a family's search and the NIPT list.
  const offersPresets = familyAware || mode === 'nipt';

  return (
    <VariantFilterFormShell
      onSubmit={handleApply}
      toolbar={
        <>
          {offersPresets ? (
            <>
              <PresetMenu
                className={`variant-preset-select${
                  loadedPreset ? ' variant-preset-select--active' : ''
                }${presetModified ? ' variant-preset-select--modified' : ''}`}
                value={selectedQuickPreset}
                onChange={populateFromQuickPreset}
                builtInLabel="Built-in presets"
                builtIns={availableBuiltInPresets}
                saved={presets.map((preset) => ({ id: preset.id, label: preset.name }))}
              />
              <button type="button" className="button-secondary" onClick={saveDraft.toggle}>
                {saveDraft.open ? 'Close save' : 'Save current'}
              </button>
            </>
          ) : null}
          <button type="button" className="button-secondary" onClick={clearAllFilters}>
            Clear all filters
          </button>
        </>
      }
      status={
        offersPresets ? (
          <p
            className={`variant-active-preset${loadedPreset ? '' : ' variant-active-preset--none'}`}
            role="status"
            aria-live="polite"
          >
            <span className="variant-active-preset-key">Active filter:</span>{' '}
            {loadedPreset ? (
              <>
                <strong className="variant-active-preset-name">{loadedPreset.label}</strong>
                {loadedPreset.isDefault ? (
                  <span className="variant-active-preset-tag">default</span>
                ) : null}
                {presetModified ? (
                  <span className="variant-active-preset-tag variant-active-preset-tag--modified">
                    modified
                  </span>
                ) : null}
                {presetModified && canResetToPreset ? (
                  <button
                    type="button"
                    className="button-link variant-active-preset-reset"
                    onClick={resetToLoadedPreset}
                  >
                    Reset to preset
                  </button>
                ) : null}
              </>
            ) : (
              <span className="variant-active-preset-name">custom (no preset loaded)</span>
            )}
          </p>
        ) : null
      }
      savePanel={
        saveDraft.open ? (
          <SaveSearchPanel
            draft={saveDraft}
            namePlaceholder="Preset name"
            saving={savingPreset}
            onSave={() => void saveDraft.save(onSaveCurrentPreset)}
          >
            <details className="variant-saved-disclosure">
              <summary>Add description</summary>
              <textarea
                rows={2}
                placeholder="Optional description"
                value={saveDraft.description}
                onChange={(event) => saveDraft.setDescription(event.target.value)}
              />
            </details>
          </SaveSearchPanel>
        ) : null
      }
      feedback={feedback}
      chips={activeFilterChips}
      chipLabel={getActiveChipLabel}
      onRemoveChip={removeActiveFilterChip}
      chipsNote={unappliedFiltersNote}
      accordion={{
        collapsible: collapsibleAdvanced,
        categoryCount: visibleSections.length,
        activeCategoryCount: sectionsWithFilters,
        onExpandAll: () => setAllSections(true),
        onCollapseAll: () => setAllSections(false),
      }}
    >
      {familyAware ? <PhenotypeFilterSection form={form} /> : null}
      {familyAware ? <SvSecondHitFilterSection form={form} /> : null}
      {familyAware ? <InheritanceFilterSection form={form} /> : null}

      {mode === 'nipt' ? <NiptCategoriesFilterSection form={form} /> : null}

      <PathogenicityFilterSection form={form} />

      <AnnotationsFilterSection form={form} />

      <InSilicoFilterSection form={form} />

      <FrequencyFilterSection form={form} />

      {mode === 'nipt' ? <NiptRecurrenceFilterSection form={form} /> : null}

      {/* Per-member call minimums: a family's members only (as Inheritance). */}
      {familyAware ? <CallQualityFilterSection form={form} /> : null}

      <LocationsFilterSection form={form} />

      <ExcludeFilterSection form={form} />

      <ReviewFilterSection form={form} />
    </VariantFilterFormShell>
  );
};

export default SmallVariantFilterForm;
