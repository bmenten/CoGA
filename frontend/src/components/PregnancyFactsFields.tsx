import React from 'react';
import type { PregnancyFacts } from '../lib/apiSchema.generated';
import { CIRCUMSTANCE_LABELS, CIRCUMSTANCE_OPTIONS, isGestationalAge } from '../lib/pregnancyFacts';

/**
 * The facts of a NIPT's pregnancy as form fields: its gestational age at sampling, and its special
 * circumstances, of which "None known" is a statement and nothing ticked is none.
 */
const PregnancyFactsFields: React.FC<{ facts: PregnancyFacts; onChange: (facts: PregnancyFacts) => void }> = ({
  facts,
  onChange,
}) => {
  const { gestational_age: age, circumstances } = facts;
  const setCircumstances = (next: PregnancyFacts['circumstances']) => onChange({ ...facts, circumstances: next });
  return (
    <>
      <label className="field-label">
        Gestational age at sampling
        <input
          value={age ?? ''}
          placeholder="Weeks + days, such as 12+3"
          aria-invalid={!isGestationalAge(age)}
          onChange={(event) => onChange({ ...facts, gestational_age: event.target.value.trim() || null })}
        />
        {isGestationalAge(age) ? null : (
          <span className="table-subtle">Write weeks and days as 12+3; the days run from 0 to 6.</span>
        )}
      </label>
      <fieldset className="choice-list">
        <legend className="field-label">Special circumstances (nothing ticked: not stated)</legend>
        <label>
          <input
            type="checkbox"
            checked={circumstances?.length === 0}
            onChange={(event) => setCircumstances(event.target.checked ? [] : null)}
          />
          <span>None known</span>
        </label>
        {CIRCUMSTANCE_OPTIONS.map((option) => (
          <label key={option}>
            <input
              type="checkbox"
              checked={circumstances?.includes(option) ?? false}
              onChange={(event) => {
                const ticked = CIRCUMSTANCE_OPTIONS.filter((held) =>
                  held === option ? event.target.checked : circumstances?.includes(held),
                );
                setCircumstances(ticked.length ? ticked : null);
              }}
            />
            <span>{CIRCUMSTANCE_LABELS[option]}</span>
          </label>
        ))}
      </fieldset>
    </>
  );
};

export default PregnancyFactsFields;
