// The small-variant filter sections a family's search reads its members with: Phenotype, SV
// second hit, Inheritance, the NIPT categories and recurrence, and Call quality.

import { useState } from 'react';
import { GENOTYPE_GROUP_HINTS } from '../../lib/genotypes';
import { parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import RankByField from './RankByField';
import { FilterSection } from './VariantFilterAccordion';
import { ColumnTitle, StepSlider } from './smallVariantFilterControls';
import {
  AB_SLIDER_STEPS,
  AD_SLIDER_STEPS,
  DP_SLIDER_STEPS,
  EVERY_GT_GROUP,
  GQ_SLIDER_STEPS,
  type SliderStep,
  TYPE_OPTIONS,
} from './smallVariantFilterOptions';
import { type FilterSectionForm, SECTION_FILTER_COUNTS } from './smallVariantFilterSectionForm';
import { HET_GT_GROUP, HOM_GT_GROUP, REF_GT_GROUP } from './smallVariantFilterState';
import type { SmallVariantInheritanceMode } from './smallVariantInheritance';
import { personOf, samePersonNote } from './smallVariantPeople';
import type { FamilyMember, SmallVariantSampleFilter } from './smallVariantTypes';
import type { GtGroupId } from './useDraftFilterSearch';

// A member's genotype toggles, labelled.
const GENOTYPE_TOGGLES: { value: GtGroupId; label: string; group: readonly string[] }[] = [
  { value: 'hom-group', label: 'Hom', group: HOM_GT_GROUP },
  { value: 'het-group', label: 'Het', group: HET_GT_GROUP },
  { value: 'ref-group', label: 'WT', group: REF_GT_GROUP },
];

export const PhenotypeFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleSectionToggle,
    openSections,
    setDraftFilterValue,
    summarizeSection,
  } = form;
  return (
    <FilterSection
      title="Phenotype"
      open={openSections.phenotype}
      onToggle={handleSectionToggle('phenotype')}
      active={SECTION_FILTER_COUNTS.phenotype(form) > 0}
      meta={summarizeSection(SECTION_FILTER_COUNTS.phenotype(form), 'Prioritization off')}
      controls={
        <>
          <label className="analysis-checkbox">
            <input
              type="checkbox"
              checked={draftFilters.prioritize === 'true'}
              onChange={(event) =>
                setDraftFilterValue('prioritize', event.target.checked ? 'true' : '')
              }
            />
            <span>Phenotype prioritization</span>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="table-subtle">
          Rank candidate variants by how well each gene matches the affected
          individuals’ HPO phenotypes (Monarch / Exomiser-style).
        </p>
        <RankByField
          prioritize={draftFilters.prioritize === 'true'}
          rankBy={draftFilters.rank_by}
          onChange={(value) => setDraftFilterValue('rank_by', value)}
        />
      </div>
    </FilterSection>
  );
};
export const SvSecondHitFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleSectionToggle,
    openSections,
    setDraftFilterValue,
    summarizeSection,
  } = form;
  return (
    <FilterSection
      title="Structural second hit"
      open={openSections.svSecondHit}
      onToggle={handleSectionToggle('svSecondHit')}
      active={SECTION_FILTER_COUNTS.svSecondHit(form) > 0}
      meta={summarizeSection(SECTION_FILTER_COUNTS.svSecondHit(form), 'Off')}
      controls={
        <>
          <label className="analysis-checkbox">
            <input
              type="checkbox"
              checked={draftFilters.require_sv_second_hit === 'true'}
              onChange={(event) =>
                setDraftFilterValue(
                  'require_sv_second_hit',
                  event.target.checked ? 'true' : '',
                )
              }
            />
            <span>Also hit by an SV</span>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="table-subtle">
          Keep the variants whose gene an SV also damages in an affected person — the
          cross-type “second hit” (e.g. an SNV plus a deletion). Common, weakly called and
          depth-only SVs are left out; the page says how many. Matches carry a badge with
          the SV type and its phase (trans or cis).
        </p>
      </div>
    </FilterSection>
  );
};

/**
 * The Inheritance row's quick choices, in the order its menu lists them. Each sets its mode (All
 * sets none, as the grouped view keeps what All keeps), turns carrier screening off, and ticks
 * the genotype groups `genotypes` gives each member. A mode none of them sets shows as Custom.
 */
const INHERITANCE_QUICK_CHOICES: ReadonlyArray<{
  value: string;
  label: string;
  mode: '' | SmallVariantInheritanceMode;
  genotypes: (member: FamilyMember) => ReadonlySet<GtGroupId>;
}> = [
  { value: 'all', label: 'All', mode: '', genotypes: () => EVERY_GT_GROUP },
  {
    value: 'all_compound_het_grouped',
    label: 'All, compound het grouped',
    mode: 'all_compound_het_grouped',
    genotypes: () => EVERY_GT_GROUP,
  },
  {
    value: 'de_novo_dominant',
    label: 'De novo/dominant',
    mode: 'de_novo_dominant',
    genotypes: (member) => new Set<GtGroupId>([member.affected ? 'het-group' : 'ref-group']),
  },
  {
    // An unaffected member may carry it: a parent who does not show the disorder can pass it on.
    value: 'dominant_incomplete_penetrance',
    label: 'Dominant, incomplete penetrance',
    mode: 'dominant_incomplete_penetrance',
    genotypes: (member) => (member.affected ? new Set<GtGroupId>(['het-group']) : EVERY_GT_GROUP),
  },
  {
    value: 'recessive_homozygous',
    label: 'Recessive homozygous',
    mode: 'recessive_homozygous',
    genotypes: (member) => {
      if (member.affected) return new Set<GtGroupId>(['hom-group']);
      if (member.role === 'mother' || member.role === 'father') return new Set<GtGroupId>(['het-group']);
      return new Set<GtGroupId>(['ref-group', 'het-group']);
    },
  },
  {
    value: 'compound_het',
    label: 'Compound heterozygous',
    mode: 'compound_het',
    // Homozygous too: so is a variant called on the only copy a deletion leaves, which pairs with it.
    genotypes: (member) =>
      new Set<GtGroupId>(member.affected ? ['het-group', 'hom-group'] : ['ref-group', 'het-group']),
  },
  {
    value: 'x_linked',
    label: 'X-linked',
    mode: 'x_linked',
    genotypes: (member) => {
      if (member.affected && member.sex === 'male') return new Set<GtGroupId>(['hom-group']);
      if (member.affected) return new Set<GtGroupId>(['hom-group', 'het-group']);
      if (member.role === 'mother') return new Set<GtGroupId>(['ref-group', 'het-group']);
      return new Set<GtGroupId>(['ref-group']);
    },
  },
];
export const InheritanceFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    carrierScreeningCouple,
    draftFilters,
    handleDraftFieldChange,
    handleGtToggle,
    handlePersonScopeChange,
    handleSectionToggle,
    members,
    membersWithoutCallsNote,
    openSections,
    people,
    sampleDraftFilters,
    setDraftFilterValue,
    summarizeSection,
    toggleSingleValueCheckbox,
    updateInheritanceGenotypes,
  } = form;
  const peopleNote = samePersonNote(people);
  const inheritanceFilterCount = SECTION_FILTER_COUNTS.inheritance(form);

  const applyInheritanceQuickFilter = (value: string) => {
    const choice = INHERITANCE_QUICK_CHOICES.find((entry) => entry.value === value);
    // Custom keeps the members' own genotypes.
    if (!choice) return;
    setDraftFilterValue('inheritance', choice.mode);
    setDraftFilterValue('expanded_carrier_screening', '');
    updateInheritanceGenotypes(choice.genotypes);
  };

  const selectedInheritanceQuickFilter =
    INHERITANCE_QUICK_CHOICES.find((entry) => entry.mode === draftFilters.inheritance)?.value ?? 'custom';
  return (
    <FilterSection
      title="Inheritance"
      open={openSections.inheritance}
      onToggle={handleSectionToggle('inheritance')}
      active={inheritanceFilterCount > 0}
      meta={summarizeSection(inheritanceFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Inheritance model</span>
            <select
              aria-label="Quick inheritance"
              value={selectedInheritanceQuickFilter}
              onChange={(event) => applyInheritanceQuickFilter(event.target.value)}
            >
              {INHERITANCE_QUICK_CHOICES.map((choice) => (
                <option key={choice.value} value={choice.value}>
                  {choice.label}
                </option>
              ))}
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        {membersWithoutCallsNote ? (
          <p className="status-note" role="note">
            {membersWithoutCallsNote}
          </p>
        ) : null}
        {peopleNote ? (
          <p className="status-note" role="note">
            {peopleNote}
          </p>
        ) : null}
        {carrierScreeningCouple ? (
          <label className="analysis-checkbox">
            <input
              type="checkbox"
              checked={draftFilters.expanded_carrier_screening === 'true'}
              onChange={(event) =>
                setDraftFilterValue(
                  'expanded_carrier_screening',
                  event.target.checked ? 'true' : '',
                )
              }
            />
            Couple-based expanded carrier screening
          </label>
        ) : null}
        {carrierScreeningCouple ? (
          <p className="table-subtle">
            Restricts results to genes where both {carrierScreeningCouple.left.sample_id} and{' '}
            {carrierScreeningCouple.right.sample_id} carry a variant, and to variants either partner
            carries on chrX outside the pseudo-autosomal regions, each on its own: a woman&apos;s carrier
            status alone puts a son at risk of an X-linked condition, and a man passes his X to every
            daughter.
          </p>
        ) : null}

        <div className="variant-sample-grid">
          {members.map((member) => {
            const sample = member.sample_id;
            const filter = sampleDraftFilters[sample];
            const sexSymbol =
              member.sex === 'male' ? '♂' : member.sex === 'female' ? '♀' : '⚧';
            // A sample reads as its person: a second tissue of an affected patient is affected.
            const person = personOf(people, sample);
            const affected = person?.standIn.affected ?? member.affected;
            return (
              <div key={sample} className="variant-sample-row">
                <div className="variant-sample-heading">
                  <span className="variant-sample-title">
                    {sexSymbol} {sample}
                  </span>
                  <div className="variant-sample-meta">
                    <span className="table-chip">{member.role}</span>
                    <span className={`table-chip ${affected ? 'badge-chip--signature' : ''}`}>
                      {affected ? 'affected' : 'unaffected'}
                    </span>
                  </div>
                </div>
                <div className="variant-sample-controls">
                  <div className="variant-gt-toggle-row">
                    {GENOTYPE_TOGGLES.map((option) => (
                      <label
                        key={option.value}
                        className="analysis-checkbox"
                        title={GENOTYPE_GROUP_HINTS[option.value]}
                      >
                        <input
                          type="checkbox"
                          checked={option.group.every((gt) => filter?.gt.includes(gt))}
                          onChange={(event) =>
                            handleGtToggle(sample, option.value, event.target.checked)
                          }
                        />
                        {option.label}
                      </label>
                    ))}
                  </div>
                  {person && person.members.length > 1 ? (
                    <label className="analysis-checkbox">
                      <input
                        type="checkbox"
                        checked={filter?.person ?? false}
                        onChange={(event) => handlePersonScopeChange(sample, event.target.checked)}
                      />
                      Any sample of this person
                    </label>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>

        <div className="analysis-filter-grid analysis-filter-grid--3">
          <div>
            <p className="variant-annotation-impact-title">Any variant type</p>
            <div className="variant-checkbox-grid variant-checkbox-grid--compact">
            {TYPE_OPTIONS.filter((option) => option).map((option) => (
              <label key={option} className="analysis-checkbox variant-compact-checkbox">
                <input
                  type="checkbox"
                  checked={draftFilters.type === option}
                  onChange={() => toggleSingleValueCheckbox('type', option)}
                />
                {option}
              </label>
            ))}
            </div>
          </div>
          <input
            name="source"
            placeholder="Callset / source"
            value={draftFilters.source}
            onChange={handleDraftFieldChange}
          />
          <input
            name="ps"
            placeholder="Phase set"
            value={draftFilters.ps}
            onChange={handleDraftFieldChange}
          />
        </div>
      </div>
    </FilterSection>
  );
};
// What each NIPT inheritance view lists (nipt_service.get_family_nipt_variants).
const NIPT_VIEW_NOTES: Record<string, string> = {
  de_novo:
    "Calls in the fetal window of the paternal alleles' allele fractions, without a supported call in the father, triaged and ranked by score. Confirm a candidate's absence in the father and its allele fraction before acting on it.",
  paternal_dominant:
    "The father's alleles the mother does not carry, and whether the fetus inherited each (seen at FF/2 in the plasma, or absent where it would have shown).",
  maternal_dominant:
    "The mother's alleles, and the probability that the fetus inherited each (the plasma's allele fraction against 50% - FF/2, 50% and 50% + FF/2).",
  recessive_at_risk:
    'The genes where both parents carry an allele, with the probability that the fetus inherited each and both.',
};
export const NiptCategoriesFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    categoryCounts,
    categoryLabels,
    draftFilters,
    handleDraftFieldChange,
    handleSectionToggle,
    niptInheritancePresets,
    openSections,
    setDraftFilterValue,
    summarizeSection,
    toggleDraftFilterListValue,
  } = form;
  return (
    <FilterSection
      title="Maternal/fetal categories"
      open={openSections.categories}
      onToggle={handleSectionToggle('categories')}
      active={SECTION_FILTER_COUNTS.categories(form) > 0}
      meta={summarizeSection(SECTION_FILTER_COUNTS.categories(form), 'All categories')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Inheritance</span>
            <select
              aria-label="NIPT inheritance preset"
              value={draftFilters.inheritance}
              onChange={(event) => {
                const value = event.target.value;
                setDraftFilterValue('inheritance', value);
                // Picking an inheritance preset also ticks its category
                // checkboxes (de novo → 1, paternal dominant → 7, …).
                const selected = (niptInheritancePresets ?? []).find(
                  (preset) => preset.value === value,
                );
                if (selected && selected.categories !== undefined) {
                  setDraftFilterValue('category', selected.categories);
                }
              }}
            >
              {(niptInheritancePresets ?? []).map((preset) => (
                <option key={preset.value} value={preset.value}>
                  {preset.label}
                </option>
              ))}
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        {NIPT_VIEW_NOTES[draftFilters.inheritance] ? (
          <p className="table-subtle">{NIPT_VIEW_NOTES[draftFilters.inheritance]}</p>
        ) : null}
        {draftFilters.inheritance === 'de_novo' ? (
          <label className="analysis-field-label">
            List de novo candidates of priority
            <select
              aria-label="Lowest de novo priority"
              value={draftFilters.de_novo_priority || 'low'}
              onChange={(event) =>
                setDraftFilterValue('de_novo_priority', event.target.value === 'low' ? '' : event.target.value)
              }
            >
              <option value="high">High only</option>
              <option value="medium">High and medium</option>
              <option value="low">Every candidate in the fetal window</option>
            </select>
          </label>
        ) : null}
        {draftFilters.inheritance === 'paternal_dominant' || draftFilters.inheritance === 'maternal_dominant' ? (
          <label className="analysis-checkbox">
            <input
              type="checkbox"
              checked={draftFilters.include_not_inherited === 'true'}
              onChange={(event) => setDraftFilterValue('include_not_inherited', event.target.checked ? 'true' : '')}
            />
            <span>Also list the alleles the fetus did not inherit</span>
          </label>
        ) : null}
        <div className="nipt-category-grid">
          {[1, 2, 3, 4, 5, 6, 7, 8].map((categoryNumber) => {
            const value = String(categoryNumber);
            const selected = parseCommaSeparatedValues(draftFilters.category).includes(value);
            return (
              <label key={categoryNumber} className="analysis-checkbox nipt-category-option">
                <input
                  type="checkbox"
                  checked={selected}
                  onChange={() => toggleDraftFilterListValue('category', value)}
                />
                <span className="nipt-category-option-copy">
                  <span className="nipt-category-option-label">
                    {categoryNumber} —{' '}
                    {categoryLabels?.[categoryNumber] ?? `Category ${categoryNumber}`}
                  </span>
                  <span className="nipt-category-option-count">
                    {categoryCounts ? (categoryCounts[value] ?? 0).toLocaleString() : '—'}
                  </span>
                </span>
              </label>
            );
          })}
        </div>
        <label className="analysis-field-label">
          Min classification confidence
          <input
            type="number"
            name="min_confidence"
            min={0}
            max={1}
            step={0.05}
            value={draftFilters.min_confidence}
            onChange={handleDraftFieldChange}
            placeholder="0.00"
          />
        </label>
      </div>
    </FilterSection>
  );
};
/**
 * The NIPT page's one place for recurrence in CoGA: what the assay's artifact list already
 * removed, and the two filters that leave out an allele other pregnancies carry. The family
 * small-variant page has the callset filter under Frequency; here it sits beside the plasma
 * calls' recurrence, which only this list counts.
 */
export const NiptRecurrenceFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const { draftFilters, handleDraftFieldChange, handleSectionToggle, openSections, summarizeSection } = form;
  return (
    <FilterSection
      title="Recurrence in the assay"
      open={openSections.recurrence}
      onToggle={handleSectionToggle('recurrence')}
      active={SECTION_FILTER_COUNTS.recurrence(form) > 0}
      meta={summarizeSection(SECTION_FILTER_COUNTS.recurrence(form), 'Off')}
    >
      <div className="variant-filter-dropdown-content">
        <p className="table-subtle">
          The assay&apos;s artifact list is applied before any filter: its alleles are out of this analysis (the
          header&apos;s <em>Artifact-filtered</em> count) unless ClinVar calls one (likely) pathogenic, it is common in
          the population, or this family&apos;s father carries it. The two filters below narrow the list further,
          and both keep an allele ClinVar calls (likely) pathogenic.
        </p>
        <label className="analysis-field-label">
          Leave out an allele that more than … other NIPT families carry
          <input
            type="number"
            name="max_callset_families"
            aria-label="Max other families (callset)"
            inputMode="numeric"
            min={0}
            step={1}
            value={draftFilters.max_callset_families}
            onChange={handleDraftFieldChange}
            placeholder="off"
          />
        </label>
        <p className="table-subtle">
          A family carries the allele when its plasma or its father has a call of it, whatever the allele fraction:
          an allele many pregnancies carry is a polymorphism or an artefact of the assay (an MNV gnomAD lists as its
          SNVs, a homopolymer or repeat-length indel, a paralogue), not a rare one. Every monogenic NIPT family counts,
          in every project; this family does not. The <em>Recessive (both parents carrier)</em> preset sets 1: an
          allele 3 pregnancies carry is left out.
        </p>
        <label className="analysis-field-label">
          Leave out an allele that is an unexplained low-VAF call in more than … other plasmas
          <input
            type="number"
            name="max_unexplained_recurrence"
            aria-label="Max unexplained recurrence"
            min={0}
            step={1}
            value={draftFilters.max_unexplained_recurrence}
            onChange={handleDraftFieldChange}
            placeholder="off"
          />
        </label>
        <p className="table-subtle">
          Narrower: only a call below 25% that no parent of its family explains counts, the mark of a recurrent
          artefact in the fetal window. A maternal call or an allele that family&apos;s father carries never counts,
          however many plasmas hold it. Each card&apos;s <em>Other cfDNA samples</em> shows this count; it is also how
          to find candidates for the artifact list.
        </p>
      </div>
    </FilterSection>
  );
};

type QualityField = 'qual' | 'dp' | 'af' | 'ad_alt';
// The per-member call-quality minimums, in seqr's order: genotype quality and allele balance
// first. `af` is the allele fraction of the member's call (its allele balance).
const QUALITY_FIELDS: readonly {
  key: QualityField;
  label: string;
  column: string;
  steps: readonly SliderStep[];
  hint: string;
}[] = [
  {
    key: 'qual',
    label: 'Genotype quality',
    column: 'GQ ≥',
    steps: GQ_SLIDER_STEPS,
    hint: "Minimum genotype quality (GQ) of the member's call.",
  },
  {
    key: 'af',
    label: 'Allele balance',
    column: 'AB ≥',
    steps: AB_SLIDER_STEPS,
    hint: "Minimum share of the member's reads that carry the alternate allele (the call's allele fraction).",
  },
  {
    key: 'dp',
    label: 'Depth',
    column: 'DP ≥',
    steps: DP_SLIDER_STEPS,
    hint: "Minimum read depth (DP) of the member's call.",
  },
  {
    key: 'ad_alt',
    label: 'Alt reads',
    column: 'AD alt ≥',
    steps: AD_SLIDER_STEPS,
    hint: "Minimum number of the member's reads that carry the alternate allele (AD).",
  },
];
type QualityThresholds = Record<QualityField, string>;
// The quick choices, as seqr's: High quality and Passing also keep only the variants whose
// calls passed their callers' FILTER (the owner's decision of 2026-11-03).
const CALL_QUALITY_PRESETS: Record<'high_quality' | 'all_passing', QualityThresholds> = {
  high_quality: { qual: '20', dp: '10', af: '0.2', ad_alt: '4' },
  all_passing: { qual: '15', dp: '8', af: '0.18', ad_alt: '3' },
};

const NO_QUALITY_THRESHOLDS: QualityThresholds = { qual: '', dp: '', af: '', ad_alt: '' };
const hasQualityThreshold = (filter: SmallVariantSampleFilter | undefined) =>
  QUALITY_FIELDS.some(({ key }) => (filter?.[key] ?? '').trim() !== '');
export const CallQualityFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleSampleFieldChange,
    handleSectionToggle,
    members,
    openSections,
    sampleDraftFilters,
    setDraftFilterValue,
    summarizeSection,
  } = form;
  const passOnly = draftFilters.pass_only === 'true';
  // seqr's "Affected only": the minimums apply to the affected members alone, so an
  // unaffected parent's reference call is not held to an allele balance it cannot have. It
  // reads off the draft: on while no unaffected member has a minimum and an affected one
  // does; with no minimum set at all, as last chosen (on at first).
  const [preferAffectedOnly, setPreferAffectedOnly] = useState(true);
  const affectedMembers = members.filter((member) => member.affected);
  const unaffectedMembers = members.filter((member) => !member.affected);
  const canLimitToAffected = affectedMembers.length > 0 && unaffectedMembers.length > 0;
  const holdsMinimum = (member: FamilyMember) => hasQualityThreshold(sampleDraftFilters[member.sample_id]);
  const affectedOnly =
    canLimitToAffected &&
    !unaffectedMembers.some(holdsMinimum) &&
    (affectedMembers.some(holdsMinimum) || preferAffectedOnly);
  const targets = affectedOnly ? affectedMembers : members;

  const valueOf = (member: FamilyMember, key: QualityField) =>
    (sampleDraftFilters[member.sample_id]?.[key] ?? '').trim();
  // The value the members a control sets share ('' when none), or null when they differ.
  const sharedValue = (key: QualityField) => {
    const values = targets.map((member) => valueOf(member, key));
    return values.every((value) => value === values[0]) ? (values[0] ?? '') : null;
  };
  const setForMembers = (memberList: readonly FamilyMember[], key: QualityField, value: string) =>
    memberList.forEach((member) => handleSampleFieldChange(member.sample_id, key, value));
  const setThresholds = (thresholds: QualityThresholds) =>
    QUALITY_FIELDS.forEach(({ key }) => setForMembers(targets, key, thresholds[key]));

  const toggleAffectedOnly = (checked: boolean) => {
    setPreferAffectedOnly(checked);
    QUALITY_FIELDS.forEach(({ key }) => {
      if (checked) {
        setForMembers(unaffectedMembers, key, '');
        return;
      }
      // Off: the minimums the affected members share now hold for every member.
      const values = affectedMembers.map((member) => valueOf(member, key));
      if (values.every((value) => value === values[0])) {
        setForMembers(unaffectedMembers, key, values[0] ?? '');
      }
    });
  };

  const matches = (thresholds: QualityThresholds, withPassOnly: boolean) =>
    passOnly === withPassOnly &&
    targets.every((member) =>
      QUALITY_FIELDS.every(({ key }) => {
        const value = valueOf(member, key);
        return thresholds[key] === '' ? value === '' : value !== '' && Number(value) === Number(thresholds[key]);
      }),
    ) && members.filter((member) => !targets.includes(member)).every((member) => !holdsMinimum(member));
  const selectedQuickFilter = matches(NO_QUALITY_THRESHOLDS, false)
    ? 'all_variants'
    : matches(CALL_QUALITY_PRESETS.high_quality, true)
      ? 'high_quality'
      : matches(CALL_QUALITY_PRESETS.all_passing, true)
        ? 'all_passing'
        : 'custom';
  const applyQuickFilter = (value: string) => {
    if (value === 'all_variants') {
      QUALITY_FIELDS.forEach(({ key }) => setForMembers(members, key, ''));
      setDraftFilterValue('pass_only', '');
      return;
    }
    if (value === 'high_quality' || value === 'all_passing') {
      setThresholds(CALL_QUALITY_PRESETS[value]);
      setDraftFilterValue('pass_only', 'true');
    }
  };

  return (
    <FilterSection
      title="Call quality"
      open={openSections.callQuality}
      onToggle={handleSectionToggle('callQuality')}
      active={SECTION_FILTER_COUNTS.callQuality(form) > 0}
      meta={summarizeSection(SECTION_FILTER_COUNTS.callQuality(form), 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Quality</span>
            <select
              aria-label="Quick call quality"
              value={selectedQuickFilter}
              onChange={(event) => applyQuickFilter(event.target.value)}
            >
              <option value="all_variants">All variants</option>
              <option value="high_quality">High quality</option>
              <option value="all_passing">Passing</option>
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="variant-filter-section-note">
          Minimum quality of each member&apos;s call: genotype quality (GQ), allele balance (AB, the
          share of reads with the alternate allele), depth (DP) and alternate-allele reads (AD).
          Set them here for the members at once, or per member below. Pass variants only keeps a
          variant when every call that carries it passed its caller&apos;s FILTER.
        </p>
        <div className="variant-quality-columns">
          <div className="variant-quality-column">
            <ColumnTitle
              label="Affected only"
              hint="Apply the minimums to the affected members only; the unaffected members' calls are not held to them. Off, they hold for every member."
            />
            <label className="variant-switch">
              <input
                type="checkbox"
                role="switch"
                aria-label="Affected only"
                checked={affectedOnly}
                disabled={!canLimitToAffected}
                onChange={(event) => toggleAffectedOnly(event.target.checked)}
              />
              <span className="variant-switch-track" aria-hidden="true" />
            </label>
          </div>
          <div className="variant-quality-column" role="radiogroup" aria-label="Filter value">
            <ColumnTitle
              label="Filter value"
              hint="Pass variants only keeps a variant when every member's call that carries it passed its caller's FILTER (PASS, or no filter set), whatever Affected only says. A callset of one file per sample reads each call's own FILTER, so a parent's reference call (RefCall) holds back nothing; a multi-sample VCF reads the FILTER of the site."
            />
            <div className="variant-radio-options">
              <label className="analysis-checkbox">
                <input
                  type="radio"
                  name="pass_only"
                  checked={!passOnly}
                  onChange={() => setDraftFilterValue('pass_only', '')}
                />
                Show all variants
              </label>
              <label className="analysis-checkbox">
                <input
                  type="radio"
                  name="pass_only"
                  checked={passOnly}
                  onChange={() => setDraftFilterValue('pass_only', 'true')}
                />
                Pass variants only
              </label>
            </div>
          </div>
          {QUALITY_FIELDS.map(({ key, label, steps, hint }) => (
            <div key={key} className="variant-quality-column">
              <ColumnTitle label={label} hint={hint} />
              <StepSlider
                name={`${label} minimum`}
                steps={steps}
                value={sharedValue(key)}
                onChange={(value) => setForMembers(targets, key, value)}
              />
            </div>
          ))}
        </div>
        <div className="variant-quality-table-shell">
          <table className="variant-quality-table">
            <thead>
              <tr>
                <th scope="col">Member</th>
                {QUALITY_FIELDS.map(({ key, column }) => (
                  <th key={key} scope="col">
                    {column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {members.map((member) => {
                const sample = member.sample_id;
                const sexSymbol = member.sex === 'male' ? '♂' : member.sex === 'female' ? '♀' : '⚧';
                return (
                  <tr key={sample}>
                    <th scope="row">
                      <span className="variant-sample-title">
                        {sexSymbol} {sample}
                      </span>{' '}
                      <span className="table-chip">{member.role}</span>{' '}
                      <span className={`table-chip ${member.affected ? 'badge-chip--signature' : ''}`}>
                        {member.affected ? 'affected' : 'unaffected'}
                      </span>
                    </th>
                    {QUALITY_FIELDS.map(({ key, column }) => (
                      <td key={key}>
                        <input
                          aria-label={`${sample} ${column}`}
                          inputMode="decimal"
                          value={sampleDraftFilters[sample]?.[key] ?? ''}
                          onChange={(event) => handleSampleFieldChange(sample, key, event.target.value)}
                        />
                      </td>
                    ))}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </FilterSection>
  );
};
