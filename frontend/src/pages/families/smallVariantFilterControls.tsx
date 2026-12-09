// The controls the small-variant filter sections share: the step slider, the annotation
// checkboxes and their columns, and the list of location problems.

import type { CSSProperties } from 'react';
import InfoIcon from '../../components/InfoIcon';
import {
  type AnnotationGroup,
  holdsValue,
  type SliderStep,
  sliderStepIndex,
} from './smallVariantFilterOptions';

/**
 * A slider over fixed steps, as seqr's: the value it holds above the thumb, the first and
 * last steps under the track. A value between two steps (from a saved search or a link) is
 * shown as it is, with the thumb at the nearest step, and changes only when the thumb is
 * moved. `value` null reads "mixed": the members it sets differ.
 */
export const StepSlider = ({
  name,
  steps,
  value,
  onChange,
}: {
  name: string;
  steps: readonly SliderStep[];
  value: string | null;
  onChange: (value: string) => void;
}) => {
  const index = value === null ? 0 : sliderStepIndex(steps, value);
  const step = steps[index];
  const onStep =
    value !== null &&
    (value.trim() === '' ? step.value === '' : step.value !== '' && Number(step.value) === Number(value));
  const shown = value === null ? 'mixed' : onStep ? step.label : value.trim();
  const position = steps.length > 1 ? index / (steps.length - 1) : 0;
  return (
    <div
      className="variant-step-slider"
      style={{ '--slider-position': String(position) } as CSSProperties}
    >
      <span className="variant-step-slider-value" aria-hidden="true">
        {shown}
      </span>
      <input
        type="range"
        min={0}
        max={steps.length - 1}
        step={1}
        value={index}
        aria-label={name}
        aria-valuetext={shown}
        onChange={(event) => onChange(steps[Number(event.target.value)].value)}
      />
      <span className="variant-step-slider-ends" aria-hidden="true">
        <span>{steps[0].label}</span>
        <span>{steps[steps.length - 1].label}</span>
      </span>
    </div>
  );
};
/** A column title with the "i" that explains it. */
export const ColumnTitle = ({ label, hint }: { label: string; hint: string }) => (
  <span className="variant-filter-column-title">
    {label}
    <InfoIcon name={`About ${label}`} text={hint} />
  </span>
);
/** A ticked-or-not term of the Annotations section, with the "i" that explains it. */
export const AnnotationCheckbox = ({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}) => (
  <span className="variant-annotation-option">
    <label className="analysis-checkbox variant-compact-checkbox">
      <input
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      {label}
    </label>
    {hint ? <InfoIcon name={`About ${label}`} text={hint} /> : null}
  </span>
);
/**
 * A column of the Annotations section: the group's terms, under a box that ticks or clears
 * them all (half-ticked when some are) or, for a group of choices that are not one kind of
 * consequence (the VEP impacts), under its title alone.
 */
export const AnnotationGroupColumn = ({
  group,
  selected,
  onChange,
  wholeGroupBox = true,
  className,
}: {
  group: AnnotationGroup;
  selected: readonly string[];
  onChange: (values: readonly string[], checked: boolean) => void;
  wholeGroupBox?: boolean;
  className?: string;
}) => {
  const values = group.options.map((option) => option.value);
  const held = values.filter((value) => holdsValue(selected, value)).length;
  return (
    <div
      className={`variant-annotation-group${className ? ` ${className}` : ''}`}
      role="group"
      aria-label={group.label}
    >
      {wholeGroupBox ? (
        <label className="analysis-checkbox variant-annotation-group-title">
          <input
            type="checkbox"
            aria-label={`${group.label} (whole group)`}
            checked={held === values.length}
            ref={(input) => {
              if (input) input.indeterminate = held > 0 && held < values.length;
            }}
            onChange={(event) => onChange(values, event.target.checked)}
          />
          {group.label}
        </label>
      ) : (
        <span className="variant-annotation-group-title">{group.label}</span>
      )}
      <div className="variant-annotation-options">
        {group.options.map((option) => (
          <AnnotationCheckbox
            key={option.value}
            label={option.label}
            hint={option.hint}
            checked={holdsValue(selected, option.value)}
            onChange={(checked) => onChange([option.value], checked)}
          />
        ))}
      </div>
    </div>
  );
};

/** The unreadable entries of a location field, named so the search is not run on them. */
export const LocationProblemList = ({ problems }: { problems: string[] }) =>
  problems.length ? (
    <div className="variant-workspace-feedback variant-workspace-feedback--error" role="alert">
      {problems.join(' ')} Nothing was searched.
    </div>
  ) : null;
