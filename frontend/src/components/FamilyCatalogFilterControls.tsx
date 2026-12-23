import React from 'react';
import { useQuery } from '@tanstack/react-query';
import type { UserRefOut } from '../lib/apiSchema.generated';
import { analysisName } from '../lib/familyAnalyses';
import { type FamilyCatalogFilters, familyCatalogFiltersQuery } from '../lib/familyCatalog';
import { FAMILY_PURPOSE_LABELS } from '../lib/familyPurpose';
import { formatUserRef } from '../lib/users';

interface FamilyCatalogFilterControlsProps {
  filters: FamilyCatalogFilters;
  onChange: (change: FamilyCatalogFilters) => void;
}

const personOptions = (people: UserRefOut[] = []) =>
  people.map((person) => (
    <option key={person.id} value={person.id}>
      {formatUserRef(person)}
    </option>
  ));

// The worklists one click away: a filter and the value the button sets, and lifts again.
const QUICK_FILTERS: { label: string; filter: keyof FamilyCatalogFilters; value: string }[] = [
  { label: 'Assigned to me', filter: 'assignedTo', value: 'me' },
  { label: 'Assigned to nobody', filter: 'assignedTo', value: 'nobody' },
  { label: 'Import incomplete', filter: 'importIncomplete', value: 'true' },
];

/**
 * The family catalogue's filters: the worklists one click away, then a status, an assignee, a
 * reviewer, an analysis type, whether an analysis is signed, and what the family is in CoGA for.
 * The values offered are those of at least one family the user can see, so each lists a family.
 */
const FamilyCatalogFilterControls: React.FC<FamilyCatalogFilterControlsProps> = ({ filters, onChange }) => {
  const { data } = useQuery(familyCatalogFiltersQuery);
  const select = (filter: keyof FamilyCatalogFilters, label: string, options: React.ReactNode) => (
    <label className="field-label">
      {label}
      <select value={filters[filter] ?? ''} onChange={(event) => onChange({ [filter]: event.target.value || undefined })}>
        {options}
      </select>
    </label>
  );

  return (
    <div className="family-catalog-filters">
      <div className="family-catalog-quick-filters" role="group" aria-label="Worklists">
        {QUICK_FILTERS.map(({ label, filter, value }) => {
          const on = filters[filter] === value;
          return (
            <button
              key={label}
              type="button"
              className={on ? 'button-secondary' : 'button-ghost'}
              aria-pressed={on}
              onClick={() => onChange({ [filter]: on ? undefined : value })}
            >
              {label}
            </button>
          );
        })}
      </div>
      {select(
        'status',
        'Status',
        <>
          <option value="">All statuses</option>
          {data?.statuses.map((status) => (
            <option key={status.key} value={status.key}>
              {status.label}
            </option>
          ))}
        </>,
      )}
      {select(
        'assignedTo',
        'Assigned to',
        <>
          <option value="">Anyone</option>
          <option value="me">Me</option>
          <option value="nobody">Nobody</option>
          {personOptions(data?.assigned_to)}
        </>,
      )}
      {select(
        'reviewedBy',
        'Reviewed by',
        <>
          <option value="">Anyone</option>
          {personOptions(data?.reviewed_by)}
        </>,
      )}
      {select(
        'analysisType',
        'Analysis',
        <>
          <option value="">All analyses</option>
          {data?.analysis_types.map((type) => (
            <option key={type} value={type}>
              {analysisName(type)}
            </option>
          ))}
        </>,
      )}
      {select(
        'signout',
        'Sign-out',
        <>
          <option value="">Signed or not</option>
          <option value="unsigned">Not signed</option>
          <option value="signed">Signed</option>
        </>,
      )}
      {select(
        'purpose',
        'Purpose',
        <>
          <option value="">Any purpose</option>
          {data?.purposes.map((purpose) => (
            <option key={purpose} value={purpose}>
              {FAMILY_PURPOSE_LABELS[purpose]}
            </option>
          ))}
        </>,
      )}
    </div>
  );
};

export default FamilyCatalogFilterControls;
