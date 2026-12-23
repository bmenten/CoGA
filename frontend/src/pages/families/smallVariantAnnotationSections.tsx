// The small-variant filter sections on the variant's annotation: Pathogenicity, Annotations,
// In silico and Frequency.

import { parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import { FilterSection } from './VariantFilterAccordion';
import {
  AnnotationCheckbox,
  AnnotationGroupColumn,
  ColumnTitle,
  StepSlider,
} from './smallVariantFilterControls';
import {
  AF_SLIDER_STEPS,
  type AnnotationGroup,
  CLINVAR_QUALIFIER_NOTE,
  CLINVAR_QUALIFIER_OPTIONS,
  CLINVAR_STATUS_NOTE,
  CODING_CONSEQUENCE_SET,
  CONSEQUENCE_GROUP_ROWS,
  holdsValue,
  OFFERED_CONSEQUENCES,
  POLYPHEN_VALUE_OPTIONS,
  REGULATORY_CONSEQUENCE_GROUPS,
  SIFT_VALUE_OPTIONS,
  VEP_IMPACT_OPTIONS,
  withValues,
} from './smallVariantFilterOptions';
import { type FilterSectionForm, SECTION_FILTER_COUNTS } from './smallVariantFilterSectionForm';
import type { SmallFilterState } from './smallVariantTypes';

export const PathogenicityFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    clinvarOptions,
    draftFilters,
    handleSectionToggle,
    openSections,
    setDraftFilterValue,
    summarizeSection,
    toggleDraftFilterListValue,
  } = form;
  const pathogenicityFilterCount = SECTION_FILTER_COUNTS.pathogenicity(form);
  const selectedClinvarValues = parseCommaSeparatedValues(draftFilters.clinvar);
  const applyPathogenicityQuickFilter = (value: string) => {
    if (value === 'all') {
      setDraftFilterValue('clinvar', '');
      return;
    }
    if (value === 'path_likely_path') {
      setDraftFilterValue('clinvar', 'Pathogenic, Likely pathogenic');
      return;
    }
    if (value === 'not_benign') {
      setDraftFilterValue(
        'clinvar',
        'Pathogenic, Likely pathogenic, Uncertain significance, Conflicting classifications',
      );
    }
  };

  const selectedPathogenicityQuickFilter = (() => {
    const selected = new Set(parseCommaSeparatedValues(draftFilters.clinvar));
    if (selected.size === 0) return 'all';
    if (selected.size === 2 && selected.has('Pathogenic') && selected.has('Likely pathogenic')) {
      return 'path_likely_path';
    }
    if (
      selected.size === 4 &&
      selected.has('Pathogenic') &&
      selected.has('Likely pathogenic') &&
      selected.has('Uncertain significance') &&
      selected.has('Conflicting classifications')
    ) {
      return 'not_benign';
    }
    return 'custom';
  })();
  return (
    <FilterSection
      title="Pathogenicity"
      open={openSections.pathogenicity}
      onToggle={handleSectionToggle('pathogenicity')}
      active={pathogenicityFilterCount > 0}
      meta={summarizeSection(pathogenicityFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Quick</span>
            <select
              aria-label="Quick pathogenicity"
              value={selectedPathogenicityQuickFilter}
              onChange={(event) => applyPathogenicityQuickFilter(event.target.value)}
            >
              <option value="all">All</option>
              <option value="path_likely_path">P/LP</option>
              <option value="not_benign">Not benign</option>
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="variant-annotation-impact-title">ClinVar status</p>
        <div className="variant-checkbox-grid variant-checkbox-grid--small">
          {clinvarOptions.map((option) => (
            <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
              <input
                type="checkbox"
                checked={selectedClinvarValues.includes(option.value)}
                onChange={() => toggleDraftFilterListValue('clinvar', option.value)}
              />
              {option.label}
            </label>
          ))}
        </div>
        <p className="variant-annotation-impact-title">ClinVar qualifier</p>
        <div className="variant-checkbox-grid variant-checkbox-grid--small">
          {CLINVAR_QUALIFIER_OPTIONS.map((option) => (
            <label key={option} className="analysis-checkbox variant-compact-checkbox">
              <input
                type="checkbox"
                checked={selectedClinvarValues.includes(option)}
                onChange={() => toggleDraftFilterListValue('clinvar', option)}
              />
              {option}
            </label>
          ))}
        </div>
        <p className="table-subtle">{CLINVAR_QUALIFIER_NOTE}</p>
        <p className="table-subtle">{CLINVAR_STATUS_NOTE}</p>
      </div>
    </FilterSection>
  );
};
export const AnnotationsFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleDraftFieldChange,
    handleSectionToggle,
    offers,
    openSections,
    setDraftFilterValue,
    summarizeSection,
  } = form;
  const annotationFilterCount = SECTION_FILTER_COUNTS.annotations(form);
  const selectedImpactValues = parseCommaSeparatedValues(draftFilters.impact);
  const selectedEffectValues = parseCommaSeparatedValues(draftFilters.effect);
  const applyAnnotationQuickFilter = (value: string) => {
    if (value === 'all') {
      setDraftFilterValue('impact', '');
      setDraftFilterValue('effect', '');
      return;
    }
    if (value === 'high_impact') {
      setDraftFilterValue('impact', 'HIGH');
      setDraftFilterValue('effect', '');
      return;
    }
    if (value === 'moderate_to_high') {
      setDraftFilterValue('impact', 'HIGH, MODERATE');
      setDraftFilterValue('effect', '');
      return;
    }
    if (value === 'all_coding') {
      setDraftFilterValue('impact', '');
      setDraftFilterValue('effect', Array.from(CODING_CONSEQUENCE_SET).join(', '));
    }
  };

  const setEffects = (values: readonly string[], checked: boolean) =>
    setDraftFilterValue('effect', withValues(selectedEffectValues, values, checked));
  const setImpacts = (values: readonly string[], checked: boolean) =>
    setDraftFilterValue('impact', withValues(selectedImpactValues, values, checked));
  // A term or impact a saved search or a link holds that no box offers is listed, ticked,
  // so it can be seen and unticked.
  const heldEffectGroup: AnnotationGroup = {
    id: 'held',
    label: 'Other selected terms',
    options: selectedEffectValues
      .filter((value) => !OFFERED_CONSEQUENCES.has(value.toLowerCase()))
      .map((value) => ({ value, label: value, hint: '' })),
  };
  const impactGroup: AnnotationGroup = {
    id: 'impact',
    label: 'VEP impact',
    options: [
      ...VEP_IMPACT_OPTIONS,
      ...selectedImpactValues
        .filter((value) => !VEP_IMPACT_OPTIONS.some((option) => holdsValue([option.value], value)))
        .map((value) => ({ value, label: value, hint: '' })),
    ],
  };

  const selectedAnnotationQuickFilter = (() => {
    const impactValues = parseCommaSeparatedValues(draftFilters.impact);
    const effectValues = parseCommaSeparatedValues(draftFilters.effect);
    const effectSet = new Set(effectValues);

    if (impactValues.length === 0 && effectValues.length === 0) return 'all';
    if (impactValues.length === 1 && impactValues[0] === 'HIGH' && effectValues.length === 0) {
      return 'high_impact';
    }
    if (
      impactValues.length === 2 &&
      impactValues.includes('HIGH') &&
      impactValues.includes('MODERATE') &&
      effectValues.length === 0
    ) {
      return 'moderate_to_high';
    }
    if (
      impactValues.length === 0 &&
      effectValues.length === CODING_CONSEQUENCE_SET.size &&
      Array.from(CODING_CONSEQUENCE_SET).every((term) => effectSet.has(term))
    ) {
      return 'all_coding';
    }
    return 'custom';
  })();
  return (
    <FilterSection
      title="Annotations"
      open={openSections.annotations}
      onToggle={handleSectionToggle('annotations')}
      active={annotationFilterCount > 0}
      meta={summarizeSection(annotationFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Quick</span>
            <select
              aria-label="Quick annotations"
              value={selectedAnnotationQuickFilter}
              onChange={(event) => applyAnnotationQuickFilter(event.target.value)}
            >
              <option value="all">All</option>
              <option value="high_impact">High impact</option>
              <option value="moderate_to_high">Moderate to high impact</option>
              <option value="all_coding">All coding</option>
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="variant-filter-section-note">
          A variant is kept when one of its transcripts has any of the ticked consequences or VEP
          impacts, or reaches the SpliceAI minimum or the splice rescue set under In silico. The
          transcript filters and the identifiers below must hold on that same transcript.
        </p>
        <div className="variant-annotation-layout">
          {CONSEQUENCE_GROUP_ROWS.map((row) => (
            <div key={row[0].id} className="variant-annotation-row">
              {row.map((group) => (
                <AnnotationGroupColumn
                  key={group.id}
                  group={group}
                  selected={selectedEffectValues}
                  onChange={setEffects}
                  className={group.id === 'other' ? 'variant-annotation-group--wide' : undefined}
                />
              ))}
            </div>
          ))}
          <div className="variant-annotation-row">
            {REGULATORY_CONSEQUENCE_GROUPS.map((group) => (
              <AnnotationGroupColumn
                key={group.id}
                group={group}
                selected={selectedEffectValues}
                onChange={setEffects}
              />
            ))}
            <AnnotationGroupColumn
              group={impactGroup}
              selected={selectedImpactValues}
              onChange={setImpacts}
              wholeGroupBox={false}
            />
            <div className="variant-annotation-group" role="group" aria-label="Transcripts">
              <span className="variant-annotation-group-title">Transcripts</span>
              <div className="variant-annotation-options">
                <AnnotationCheckbox
                  label="Canonical only"
                  hint="Only the transcript VEP flags as canonical."
                  checked={draftFilters.canonical_only === 'true'}
                  onChange={(checked) => setDraftFilterValue('canonical_only', checked ? 'true' : '')}
                />
                <AnnotationCheckbox
                  label="MANE only"
                  hint="Only a MANE Select or MANE Plus Clinical transcript. VEP sets these on GRCh38 only."
                  checked={draftFilters.mane_only === 'true'}
                  onChange={(checked) => setDraftFilterValue('mane_only', checked ? 'true' : '')}
                />
                <AnnotationCheckbox
                  label="LoF only"
                  hint="Only a transcript with a loss-of-function (LoF) call in its annotation."
                  checked={draftFilters.lof_only === 'true'}
                  onChange={(checked) => setDraftFilterValue('lof_only', checked ? 'true' : '')}
                />
              </div>
            </div>
          </div>
          {heldEffectGroup.options.length ? (
            <div className="variant-annotation-row">
              <AnnotationGroupColumn
                group={heldEffectGroup}
                selected={selectedEffectValues}
                onChange={setEffects}
                wholeGroupBox={false}
              />
            </div>
          ) : null}
        </div>

        <div className="analysis-filter-grid analysis-filter-grid--4">
          {offers('transcript') ? (
            <input
              name="transcript"
              placeholder="Transcript"
              value={draftFilters.transcript}
              onChange={handleDraftFieldChange}
            />
          ) : null}
          <input
            name="rsid"
            placeholder="dbSNP / rsID"
            value={draftFilters.rsid}
            onChange={handleDraftFieldChange}
          />
          <input
            name="hgvsc"
            placeholder="HGVS.c"
            value={draftFilters.hgvsc}
            onChange={handleDraftFieldChange}
          />
          <input
            name="hgvsp"
            placeholder="HGVS.p"
            value={draftFilters.hgvsp}
            onChange={handleDraftFieldChange}
          />
        </div>
      </div>
    </FilterSection>
  );
};
export const InSilicoFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleDraftFieldChange,
    handleSectionToggle,
    offers,
    openSections,
    summarizeSection,
    toggleSingleValueCheckbox,
  } = form;
  const inSilicoFilterCount = SECTION_FILTER_COUNTS.inSilico(form);
  return (
    <FilterSection
      title="In silico"
      open={openSections.inSilico}
      onToggle={handleSectionToggle('inSilico')}
      active={inSilicoFilterCount > 0}
      meta={summarizeSection(inSilicoFilterCount, 'No filters')}
    >
      <div className="variant-filter-dropdown-content">
        <div className="analysis-filter-grid analysis-filter-grid--5">
          <input
            name="min_cadd"
            placeholder="CADD ≥"
            value={draftFilters.min_cadd}
            onChange={handleDraftFieldChange}
          />
          <input
            name="min_revel"
            placeholder="REVEL ≥"
            value={draftFilters.min_revel}
            onChange={handleDraftFieldChange}
          />
          <input
            name="min_spliceai"
            inputMode="decimal"
            placeholder="SpliceAI ≥"
            aria-label="SpliceAI ≥"
            title="SpliceAI delta score, 0 to 1 (e.g. 0.2)"
            value={draftFilters.min_spliceai}
            onChange={handleDraftFieldChange}
          />
        </div>
        <div className="variant-inline-controls">
          <div>
            <p className="variant-annotation-impact-title">SIFT</p>
            <div className="variant-checkbox-grid variant-checkbox-grid--small">
              {SIFT_VALUE_OPTIONS.map((option) => (
                <label key={option} className="analysis-checkbox variant-compact-checkbox">
                  <input
                    type="checkbox"
                    checked={draftFilters.sift === option}
                    onChange={() => toggleSingleValueCheckbox('sift', option)}
                  />
                  {option.replace(/_/g, ' ')}
                </label>
              ))}
            </div>
          </div>
          <div>
            <p className="variant-annotation-impact-title">PolyPhen</p>
            <div className="variant-checkbox-grid variant-checkbox-grid--small">
              {POLYPHEN_VALUE_OPTIONS.map((option) => (
                <label key={option} className="analysis-checkbox variant-compact-checkbox">
                  <input
                    type="checkbox"
                    checked={draftFilters.polyphen === option}
                    onChange={() => toggleSingleValueCheckbox('polyphen', option)}
                  />
                  {option.replace(/_/g, ' ')}
                </label>
              ))}
            </div>
          </div>
        </div>
        <p className="table-subtle">
          Variants matching any selected predictor are returned. Numeric thresholds are
          interpreted as greater-than-or-equal filters. A variant at the SpliceAI minimum also
          passes the consequence and impact filters under Annotations, whatever its consequence,
          so a splice-altering intronic or synonymous variant is not lost there.
        </p>
        {offers('keep_spliceai') ? (
          <>
            <label className="variant-inline-field">
              <span>Splice rescue: also keep SpliceAI ≥</span>
              <input
                name="keep_spliceai"
                inputMode="decimal"
                value={draftFilters.keep_spliceai}
                onChange={handleDraftFieldChange}
              />
            </label>
            <p className="table-subtle">
              A variant SpliceAI scores this or more passes the impact, consequence and in silico
              filters; the other variants are filtered as they are without it. A variant with no
              SpliceAI score is not kept this way.
            </p>
          </>
        ) : null}
      </div>
    </FilterSection>
  );
};
// The population frequency maximums, as seqr's columns: one slider per population.
const FREQUENCY_POPULATIONS: readonly {
  key: keyof SmallFilterState;
  label: string;
  hint: string;
}[] = [
  {
    key: 'max_gnomad_genomes_af',
    label: 'gnomAD genomes',
    hint: 'Maximum allele frequency in gnomAD genomes. A variant gnomAD genomes lacks passes.',
  },
  {
    key: 'max_gnomad_exomes_af',
    label: 'gnomAD exomes',
    hint: 'Maximum allele frequency in gnomAD exomes. A variant gnomAD exomes lacks passes.',
  },
  {
    key: 'max_gnomad_popmax_af',
    label: 'Popmax',
    hint: "Maximum allele frequency in the population where the variant is most common: gnomAD's popmax (grpmax), else VEP's MAX_AF (every 1000 Genomes and gnomAD population). A variant without either passes.",
  },
  {
    key: 'max_gnomad_af',
    label: 'gnomAD combined',
    hint: "Maximum of gnomAD's combined allele frequency; without one, the higher of the exome and genome frequencies. A variant without either passes.",
  },
  {
    key: 'max_topmed_af',
    label: 'TOPMed',
    hint: 'Maximum allele frequency in TOPMed. A variant TOPMed lacks passes.',
  },
];
/** The value the fields share ('' when none is set), or null when the set ones differ. */
const sharedFilterValue = (values: readonly string[]) => {
  const set = values.map((value) => value.trim()).filter(Boolean);
  if (!set.length) return '';
  return set.every((value) => Number(value) === Number(set[0])) ? set[0] : null;
};
export const FrequencyFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    handleDraftFieldChange,
    handleSectionToggle,
    nipt,
    offers,
    openSections,
    setDraftFilterValue,
    summarizeSection,
  } = form;
  const frequencyFilterCount = SECTION_FILTER_COUNTS.frequency(form);

  // The header sets every population at once, as seqr's does; it shows the value the set
  // populations share, and "mixed" when they differ.
  const sharedAf = sharedFilterValue(FREQUENCY_POPULATIONS.map(({ key }) => draftFilters[key]));
  const afStepValues = AF_SLIDER_STEPS.filter((step) => step.value !== '').map((step) => step.value);
  const headerAf =
    sharedAf === null
      ? 'mixed'
      : (afStepValues.find((value) => sharedAf !== '' && Number(value) === Number(sharedAf)) ??
        sharedAf);
  const sharedHomHemi = sharedFilterValue([
    draftFilters.max_gnomad_hom_count,
    draftFilters.max_gnomad_hemi_count,
  ]);
  const setAllAf = (value: string) =>
    FREQUENCY_POPULATIONS.forEach(({ key }) => setDraftFilterValue(key, value));
  const setHomHemi = (value: string) => {
    setDraftFilterValue('max_gnomad_hom_count', value);
    setDraftFilterValue('max_gnomad_hemi_count', value);
  };
  return (
    <FilterSection
      title="Frequency"
      open={openSections.frequency}
      onToggle={handleSectionToggle('frequency')}
      active={frequencyFilterCount > 0}
      meta={summarizeSection(frequencyFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>AF</span>
            <select
              aria-label="Maximum AF, all populations"
              value={headerAf}
              onChange={(event) => setAllAf(event.target.value)}
            >
              <option value="">Any</option>
              {afStepValues.map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
              {headerAf !== 'mixed' && headerAf !== '' && !afStepValues.includes(headerAf) ? (
                <option value={headerAf}>{headerAf}</option>
              ) : null}
              {headerAf === 'mixed' ? (
                <option value="mixed" disabled>
                  Mixed
                </option>
              ) : null}
            </select>
          </label>
          <label className="variant-summary-select-field variant-summary-input-field">
            <span>AC</span>
            <input
              aria-label="Maximum gnomAD AC"
              name="max_gnomad_ac"
              inputMode="numeric"
              value={draftFilters.max_gnomad_ac}
              onChange={handleDraftFieldChange}
            />
          </label>
          <label className="variant-summary-select-field variant-summary-input-field">
            <span>H/H</span>
            <input
              aria-label="Maximum gnomAD homozygotes and hemizygotes"
              inputMode="numeric"
              placeholder={sharedHomHemi === null ? 'mixed' : undefined}
              value={sharedHomHemi ?? ''}
              onChange={(event) => setHomHemi(event.target.value)}
            />
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="variant-filter-section-note">
          Filter on the allele frequency in each population (AF), and on gnomAD&apos;s allele count
          (AC) and homozygote and hemizygote counts (H/H). A variant a population lacks passes its
          maximum, as absent from it.
        </p>
        <div className="variant-frequency-columns">
          {FREQUENCY_POPULATIONS.map(({ key, label, hint }) => (
            <div key={key} className="variant-frequency-column">
              <ColumnTitle label={label} hint={hint} />
              <StepSlider
                name={`${label} maximum AF`}
                steps={AF_SLIDER_STEPS}
                value={draftFilters[key]}
                onChange={(value) => setDraftFilterValue(key, value)}
              />
            </div>
          ))}
          <div className="variant-frequency-column">
            <ColumnTitle
              label="gnomAD counts"
              hint="gnomAD's totals: its combined count, else the exome and genome counts added. A variant without a count passes, as absent from gnomAD."
            />
            <div className="variant-frequency-counts">
              <label className="variant-inline-field">
                <span>AC ≤</span>
                <input
                  name="max_gnomad_ac"
                  inputMode="numeric"
                  value={draftFilters.max_gnomad_ac}
                  onChange={handleDraftFieldChange}
                />
              </label>
              <label className="variant-inline-field">
                <span>Hom ≤</span>
                <input
                  name="max_gnomad_hom_count"
                  inputMode="numeric"
                  value={draftFilters.max_gnomad_hom_count}
                  onChange={handleDraftFieldChange}
                />
              </label>
              <label className="variant-inline-field">
                <span>Hemi ≤</span>
                <input
                  name="max_gnomad_hemi_count"
                  inputMode="numeric"
                  value={draftFilters.max_gnomad_hemi_count}
                  onChange={handleDraftFieldChange}
                />
              </label>
            </div>
          </div>
          {offers('max_callset_families') && !nipt ? (
            <div className="variant-frequency-column">
              <ColumnTitle
                label="CoGA callset"
                hint="Recurrence in CoGA: leave out a variant that more than this many other patient families carry in the same callset (an alt call of one of their samples, in every project). A recurrent artefact of a caller and its chemistry (an ONT homopolymer indel, a paralogue in short reads) recurs in the families of its callset, so each callset counts apart; the monogenic NIPT calls of every pregnancy are one callset. A family in two projects counts once. With the ClinVar overrule below, a variant ClinVar holds (likely) pathogenic stays."
              />
              <div className="variant-frequency-counts">
                <label className="variant-inline-field">
                  <span>Other families ≤</span>
                  <input
                    name="max_callset_families"
                    inputMode="numeric"
                    value={draftFilters.max_callset_families}
                    onChange={handleDraftFieldChange}
                  />
                </label>
              </div>
            </div>
          ) : null}
        </div>
        <label className="analysis-checkbox">
          <input
            type="checkbox"
            checked={draftFilters.clinvar_pathogenic_override === 'true'}
            onChange={(event) =>
              setDraftFilterValue(
                'clinvar_pathogenic_override',
                event.target.checked ? 'true' : '',
              )
            }
          />
          <span>ClinVar pathogenic / likely pathogenic overrules the frequency, consequence and in-silico filters</span>
        </label>
      </div>
    </FilterSection>
  );
};
