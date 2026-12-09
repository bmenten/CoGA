// The small-variant filter form's Locations, Exclude and Review sections. Each section is a
// component in the shared accordion row (FilterSection), reads what it needs from the form
// through FilterSectionForm and computes its own summary count and quick filters; the others are
// in smallVariantFamilySections.tsx and smallVariantAnnotationSections.tsx.

import { parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import { FilterSection } from './VariantFilterAccordion';
import { LocationProblemList } from './smallVariantFilterControls';
import {
  CLINVAR_STATUS_NOTE,
  EXCLUDE_QUICK_CLINVAR_FILTER,
  EXCLUDE_QUICK_CLINVAR_VALUES,
  REVIEW_QUICK_CLASSIFICATION_FILTER,
  REVIEW_QUICK_CLASSIFICATION_VALUES,
} from './smallVariantFilterOptions';
import { type FilterSectionForm, SECTION_FILTER_COUNTS } from './smallVariantFilterSectionForm';
import { COLLABORATION_QUICK_TAGS, REVIEW_CLASSIFICATION_OPTIONS } from './smallVariantTags';

export const LocationsFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    draftFilters,
    draftLocationProblems,
    handleDraftFieldChange,
    handleSectionToggle,
    offers,
    openSections,
    panels,
    summarizeSection,
  } = form;
  const locationFilterCount = SECTION_FILTER_COUNTS.locations(form);
  return (
    <FilterSection
      title="Locations"
      open={openSections.locations}
      onToggle={handleSectionToggle('locations')}
      active={locationFilterCount > 0}
      meta={summarizeSection(locationFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Panel</span>
            <select
              aria-label="Quick gene panel"
              name="panel_id"
              value={draftFilters.panel_id}
              onChange={handleDraftFieldChange}
            >
              <option value="">Any gene panel</option>
              {panels.map((panel) => (
                <option key={panel.id} value={panel.id}>
                  {panel.name}
                </option>
              ))}
              {/* An applied panel missing from the list (it failed to load) still shows as
                  applied, not as "Any gene panel". */}
              {draftFilters.panel_id && !panels.some((panel) => panel.id === draftFilters.panel_id) ? (
                <option value={draftFilters.panel_id}>{`Panel ${draftFilters.panel_id} (not in the panel list)`}</option>
              ) : null}
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <textarea
          name="gene"
          rows={3}
          placeholder="Gene list: BRCA1&#10;BRCA2&#10;TP53"
          value={draftFilters.gene}
          onChange={handleDraftFieldChange}
        />
        {offers('intervals') ? (
          <textarea
            name="intervals"
            rows={3}
            placeholder="Intervals: chr13:32315086-32400266&#10;chr17:43044295-43125482"
            value={draftFilters.intervals}
            onChange={handleDraftFieldChange}
          />
        ) : null}
        <LocationProblemList problems={draftLocationProblems?.include ?? []} />
      </div>
    </FilterSection>
  );
};
export const ExcludeFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    clinvarOptions,
    customTagOptions,
    draftFilters,
    draftLocationProblems,
    handleDraftFieldChange,
    handleSectionToggle,
    offers,
    openSections,
    selectedHeldTagOptions,
    setDraftFilterValue,
    standardTagOptions,
    summarizeSection,
    toggleDraftFilterListValue,
  } = form;
  const excludeFilterCount = SECTION_FILTER_COUNTS.exclude(form);
  const selectedExcludeClinvarValues = parseCommaSeparatedValues(draftFilters.exclude_clinvar);
  const selectedExcludeReviewTagValues = parseCommaSeparatedValues(draftFilters.exclude_review_tags);
  const excludeCustomTagOptions = [
    ...customTagOptions,
    ...selectedHeldTagOptions(selectedExcludeReviewTagValues),
  ];
  const applyExcludeQuickFilter = (value: string) => {
    if (value === 'all') {
      setDraftFilterValue('exclude_clinvar', '');
      setDraftFilterValue('exclude_review_tags', '');
      return;
    }
    if (value === 'benign_likely_benign') {
      setDraftFilterValue('exclude_clinvar', EXCLUDE_QUICK_CLINVAR_FILTER);
      setDraftFilterValue('exclude_review_tags', '');
      return;
    }
    if (value === 'excluded_tag') {
      setDraftFilterValue('exclude_clinvar', '');
      setDraftFilterValue('exclude_review_tags', COLLABORATION_QUICK_TAGS.excluded);
      return;
    }
    if (value === 'excluded_and_benign') {
      setDraftFilterValue('exclude_clinvar', EXCLUDE_QUICK_CLINVAR_FILTER);
      setDraftFilterValue('exclude_review_tags', COLLABORATION_QUICK_TAGS.excluded);
    }
  };

  const selectedExcludeQuickFilter = (() => {
    const selectedClinvar = new Set(parseCommaSeparatedValues(draftFilters.exclude_clinvar));
    const selectedTags = new Set(parseCommaSeparatedValues(draftFilters.exclude_review_tags));
    const hasOnlyBenignClinvar =
      selectedClinvar.size === EXCLUDE_QUICK_CLINVAR_VALUES.length &&
      EXCLUDE_QUICK_CLINVAR_VALUES.every((value) => selectedClinvar.has(value));
    const hasOnlyExcludedTag =
      selectedTags.size === 1 && selectedTags.has(COLLABORATION_QUICK_TAGS.excluded);

    if (selectedClinvar.size === 0 && selectedTags.size === 0) return 'all';
    if (hasOnlyBenignClinvar && selectedTags.size === 0) return 'benign_likely_benign';
    if (selectedClinvar.size === 0 && hasOnlyExcludedTag) return 'excluded_tag';
    if (hasOnlyBenignClinvar && hasOnlyExcludedTag) return 'excluded_and_benign';
    return 'custom';
  })();
  return (
    <FilterSection
      title="Exclude"
      open={openSections.exclude}
      onToggle={handleSectionToggle('exclude')}
      active={excludeFilterCount > 0}
      meta={summarizeSection(excludeFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Quick</span>
            <select
              aria-label="Quick exclude"
              value={selectedExcludeQuickFilter}
              onChange={(event) => applyExcludeQuickFilter(event.target.value)}
            >
              <option value="all">None</option>
              <option value="benign_likely_benign">Benign/Likely benign</option>
              {offers('exclude_review_tags') ? (
                <>
                  <option value="excluded_tag">Excluded tag</option>
                  <option value="excluded_and_benign">Excluded + benign</option>
                </>
              ) : null}
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <p className="variant-annotation-impact-title">Excluded ClinVar status</p>
        <div className="variant-checkbox-grid variant-checkbox-grid--small">
          {clinvarOptions.map((option) => (
            <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
              <input
                type="checkbox"
                checked={selectedExcludeClinvarValues.includes(option.value)}
                onChange={() => toggleDraftFilterListValue('exclude_clinvar', option.value)}
              />
              {option.label}
            </label>
          ))}
        </div>
        <p className="table-subtle">{CLINVAR_STATUS_NOTE}</p>
        {offers('exclude_review_tags') ? (
          <div className="variant-review-curation-columns">
            <div>
              <p className="variant-annotation-impact-title">Excluded standard tags</p>
              {standardTagOptions.length ? (
                <div className="variant-checkbox-grid variant-checkbox-grid--small">
                  {standardTagOptions.map((option) => (
                    <label
                      key={option.value}
                      className="analysis-checkbox variant-compact-checkbox"
                    >
                      <input
                        type="checkbox"
                        checked={selectedExcludeReviewTagValues.includes(option.value)}
                        onChange={() =>
                          toggleDraftFilterListValue('exclude_review_tags', option.value)
                        }
                      />
                      {option.label}
                    </label>
                  ))}
                </div>
              ) : (
                <p className="table-subtle">No standard tags available.</p>
              )}
            </div>
            <div>
              <p className="variant-annotation-impact-title">Excluded custom tags</p>
              {excludeCustomTagOptions.length ? (
                <div className="variant-checkbox-grid variant-checkbox-grid--small">
                  {excludeCustomTagOptions.map((option) => (
                    <label
                      key={option.value}
                      className="analysis-checkbox variant-compact-checkbox"
                    >
                      <input
                        type="checkbox"
                        checked={selectedExcludeReviewTagValues.includes(option.value)}
                        onChange={() =>
                          toggleDraftFilterListValue('exclude_review_tags', option.value)
                        }
                      />
                      {option.label}
                    </label>
                  ))}
                </div>
              ) : (
                <p className="table-subtle">No custom tags available.</p>
              )}
            </div>
          </div>
        ) : null}
        {offers('exclude_gene') ? (
          <textarea
            name="exclude_gene"
            rows={3}
            placeholder="Excluded genes: TTN&#10;MUC4"
            value={draftFilters.exclude_gene}
            onChange={handleDraftFieldChange}
          />
        ) : null}
        {offers('exclude_intervals') ? (
          <textarea
            name="exclude_intervals"
            rows={3}
            placeholder="Excluded intervals: chr1:1000-5000"
            value={draftFilters.exclude_intervals}
            onChange={handleDraftFieldChange}
          />
        ) : null}
        <LocationProblemList problems={draftLocationProblems?.exclude ?? []} />
      </div>
    </FilterSection>
  );
};
export const ReviewFilterSection = ({ form }: { form: FilterSectionForm }) => {
  const {
    customTagOptions,
    draftFilters,
    handleSectionToggle,
    offers,
    openSections,
    selectedHeldTagOptions,
    setDraftFilterValue,
    standardTagOptions,
    summarizeSection,
    toggleDraftFilterListValue,
  } = form;
  // A search without the classification filter (the NIPT list) offers the review tags only.
  const offersClassification = offers('classification');
  const reviewFilterCount = SECTION_FILTER_COUNTS.review(form);

  const selectedClassificationValues = parseCommaSeparatedValues(draftFilters.classification);
  const selectedReviewTagValues = parseCommaSeparatedValues(draftFilters.review_tags);
  const reviewCustomTagOptions = [
    ...customTagOptions,
    ...selectedHeldTagOptions(selectedReviewTagValues),
  ];
  const classificationOptions = REVIEW_CLASSIFICATION_OPTIONS.map((option) => ({
    value: option,
    label: option,
  }));
  const applyReviewQuickFilter = (value: string) => {
    if (value === 'all') {
      setDraftFilterValue('classification', '');
      setDraftFilterValue('review_tags', '');
      setDraftFilterValue('has_notes', '');
      return;
    }
    if (value === 'pathogenic_vus') {
      setDraftFilterValue('classification', REVIEW_QUICK_CLASSIFICATION_FILTER);
      setDraftFilterValue('review_tags', '');
      setDraftFilterValue('has_notes', '');
      return;
    }
    if (value === 'review_tag') {
      setDraftFilterValue('classification', '');
      setDraftFilterValue('review_tags', COLLABORATION_QUICK_TAGS.review);
      setDraftFilterValue('has_notes', '');
    }
  };

  const selectedReviewQuickFilter = (() => {
    const selectedClassifications = new Set(parseCommaSeparatedValues(draftFilters.classification));
    const selectedTags = new Set(parseCommaSeparatedValues(draftFilters.review_tags));
    const hasNoNotesFilter = draftFilters.has_notes !== 'true';
    const hasOnlyPathogenicVus =
      selectedClassifications.size === REVIEW_QUICK_CLASSIFICATION_VALUES.length &&
      REVIEW_QUICK_CLASSIFICATION_VALUES.every((value) => selectedClassifications.has(value));
    const hasOnlyReviewTag =
      selectedTags.size === 1 && selectedTags.has(COLLABORATION_QUICK_TAGS.review);

    if (selectedClassifications.size === 0 && selectedTags.size === 0 && hasNoNotesFilter) {
      return 'all';
    }
    if (hasOnlyPathogenicVus && selectedTags.size === 0 && hasNoNotesFilter) {
      return 'pathogenic_vus';
    }
    if (selectedClassifications.size === 0 && hasOnlyReviewTag && hasNoNotesFilter) {
      return 'review_tag';
    }
    return 'custom';
  })();
  return (
    <FilterSection
      title="Review and curation"
      open={openSections.review}
      onToggle={handleSectionToggle('review')}
      active={reviewFilterCount > 0}
      meta={summarizeSection(reviewFilterCount, 'No filters')}
      controls={
        <>
          <label className="variant-summary-select-field">
            <span>Quick</span>
            <select
              aria-label="Quick review"
              value={selectedReviewQuickFilter}
              onChange={(event) => applyReviewQuickFilter(event.target.value)}
            >
              <option value="all">All</option>
              {offersClassification ? <option value="pathogenic_vus">P/LP/VUS</option> : null}
              <option value="review_tag">Review tag</option>
              <option value="custom">Custom</option>
            </select>
          </label>
        </>
      }
    >
      <div className="variant-filter-dropdown-content">
        <div className="variant-review-curation-columns">
          {offersClassification ? (
            <div>
              <p className="variant-annotation-impact-title">Classification</p>
              <div className="variant-checkbox-grid variant-checkbox-grid--small">
                {classificationOptions.map((option) => (
                  <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
                    <input
                      type="checkbox"
                      checked={selectedClassificationValues.includes(option.value)}
                      onChange={() =>
                        toggleDraftFilterListValue('classification', option.value)
                      }
                    />
                    {option.label}
                  </label>
                ))}
              </div>
            </div>
          ) : null}
          <div>
            <p className="variant-annotation-impact-title">Standard tags</p>
            <div className="variant-checkbox-grid variant-checkbox-grid--small">
              {standardTagOptions.map((option) => (
                <label key={option.value} className="analysis-checkbox variant-compact-checkbox">
                  <input
                    type="checkbox"
                    checked={selectedReviewTagValues.includes(option.value)}
                    onChange={() => toggleDraftFilterListValue('review_tags', option.value)}
                  />
                  {option.label}
                </label>
              ))}
            </div>
          </div>
          <div>
            <p className="variant-annotation-impact-title">Custom tags</p>
            {reviewCustomTagOptions.length ? (
              <div className="variant-checkbox-grid variant-checkbox-grid--small">
                {reviewCustomTagOptions.map((option) => (
                  <label
                    key={option.value}
                    className="analysis-checkbox variant-compact-checkbox"
                  >
                    <input
                      type="checkbox"
                      checked={selectedReviewTagValues.includes(option.value)}
                      onChange={() => toggleDraftFilterListValue('review_tags', option.value)}
                    />
                    {option.label}
                  </label>
                ))}
              </div>
            ) : (
              <p className="table-subtle">No custom tags available.</p>
            )}
          </div>
        </div>

        {offers('has_notes') ? (
          <label className="analysis-checkbox">
            <input
              type="checkbox"
              checked={draftFilters.has_notes === 'true'}
              onChange={(event) =>
                setDraftFilterValue('has_notes', event.target.checked ? 'true' : '')
              }
            />
            Only show variants with saved notes
          </label>
        ) : null}

      </div>
    </FilterSection>
  );
};
