import { useId, useMemo } from 'react';

import type { ClassifiedFor, EarlierClassificationsOut } from '../../lib/apiSchema.generated';
import { conditionIdOf, conditionOptions, INHERITANCE_LABELS, type InheritanceMode } from './classifiedFor';
import { geneDiseaseKey, useGeneDiseaseLinks } from './geneDiseaseLinks';

// The longest condition the save takes (ClassifiedFor).
const MAX_CONDITION_LENGTH = 300;

/**
 * The condition a class is given for, and its inheritance: asked where the save gives a class,
 * and optional. A condition the list names takes its MONDO or OMIM number; any other is kept in
 * the analyst's words.
 */
export default function ClassifiedForFields({
  gene,
  earlier,
  nextClass,
  value,
  onChange,
}: {
  gene: string | null | undefined;
  earlier: EarlierClassificationsOut | null | undefined;
  /** The class the save gives the variant; '' for none, which is given for no condition. */
  nextClass: string;
  value: ClassifiedFor | null;
  onChange: (value: ClassifiedFor | null) => void;
}) {
  const listId = useId();
  const { bySymbol, failed } = useGeneDiseaseLinks([gene]);
  const options = useMemo(
    () => conditionOptions(earlier, bySymbol.get(geneDiseaseKey(gene))),
    [earlier, bySymbol, gene],
  );
  if (!nextClass) return null;
  return (
    <fieldset className="classified-for">
      <legend>Classified for</legend>
      <label>
        <span>Condition{value?.condition_id ? ` · ${value.condition_id}` : ''}</span>
        <input
          type="text"
          list={listId}
          value={value?.condition ?? ''}
          maxLength={MAX_CONDITION_LENGTH}
          placeholder="Pick one of the gene’s conditions, or name another"
          onChange={(event) => {
            const condition = event.target.value;
            onChange(
              condition.trim()
                ? {
                    condition,
                    condition_id: conditionIdOf(condition, options),
                    inheritance: value?.inheritance ?? null,
                  }
                : null,
            );
          }}
        />
      </label>
      <datalist id={listId}>
        {options.map(({ condition, condition_id }) => (
          <option key={condition} value={condition}>
            {condition_id}
          </option>
        ))}
      </datalist>
      <label>
        <span>Inheritance</span>
        <select
          value={value?.inheritance ?? ''}
          disabled={!value}
          title={value ? undefined : 'Name the condition first'}
          onChange={(event) => {
            if (value) onChange({ ...value, inheritance: (event.target.value || null) as InheritanceMode | null });
          }}
        >
          <option value="">Not stated</option>
          {Object.entries(INHERITANCE_LABELS).map(([mode, label]) => (
            <option key={mode} value={mode}>
              {label.charAt(0).toUpperCase() + label.slice(1)}
            </option>
          ))}
        </select>
      </label>
      {failed ? (
        <p className="table-subtle" role="status">
          The conditions of {gene} could not be loaded: type the condition.
        </p>
      ) : null}
    </fieldset>
  );
}
