import React from 'react';
import { useQuery } from '@tanstack/react-query';
import type { UserRefOut } from '../lib/apiSchema.generated';
import { type FamilyCatalogFilters, familyCatalogFiltersQuery } from '../lib/familyCatalog';
import { formatUserRef } from '../lib/users';

interface FamilyCatalogFilterControlsProps {
  filters: FamilyCatalogFilters;
  onChange: (filters: FamilyCatalogFilters) => void;
}

const personOptions = (people: UserRefOut[] = []) =>
  people.map((person) => (
    <option key={person.id} value={person.id}>
      {formatUserRef(person)}
    </option>
  ));

/**
 * The family catalogue's filters: a status, an assignee and a reviewer. Each offers what is set
 * on at least one family the user can see, so every choice lists a family.
 */
const FamilyCatalogFilterControls: React.FC<FamilyCatalogFilterControlsProps> = ({ filters, onChange }) => {
  const { data } = useQuery(familyCatalogFiltersQuery);
  const select = (key: keyof FamilyCatalogFilters) => (event: React.ChangeEvent<HTMLSelectElement>) =>
    onChange({ ...filters, [key]: event.target.value || undefined });

  return (
    <div className="family-catalog-filters">
      <label className="field-label">
        Status
        <select value={filters.status ?? ''} onChange={select('status')}>
          <option value="">All statuses</option>
          {data?.statuses.map((status) => (
            <option key={status.key} value={status.key}>
              {status.label}
            </option>
          ))}
        </select>
      </label>
      <label className="field-label">
        Assigned to
        <select value={filters.assignedTo ?? ''} onChange={select('assignedTo')}>
          <option value="">Anyone</option>
          {personOptions(data?.assigned_to)}
        </select>
      </label>
      <label className="field-label">
        Reviewed by
        <select value={filters.reviewedBy ?? ''} onChange={select('reviewedBy')}>
          <option value="">Anyone</option>
          {personOptions(data?.reviewed_by)}
        </select>
      </label>
    </div>
  );
};

export default FamilyCatalogFilterControls;
