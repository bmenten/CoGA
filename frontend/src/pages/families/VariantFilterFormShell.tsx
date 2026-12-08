// The frame both family filter forms share (small variants, with the monogenic NIPT list and the
// small-variant explorer, and structural variants): the toolbar with "Apply filters" and the
// preset menu, the panel that saves the current search, the page's feedback, the active-filter
// chips and the filter categories. What each variant type filters on stays in its own form.
import { useState } from 'react';
import type { FormEvent, ReactNode, SyntheticEvent } from 'react';
import { FilterAccordion } from './VariantFilterAccordion';

/**
 * Which filter categories are open: each starts as `initial` says (both forms open closed),
 * a row's own toggle opens or closes it, and "Expand all" / "Collapse all" set every one.
 */
export const useFilterSections = <S extends Record<string, boolean>>(initial: S) => {
  const [openSections, setOpenSections] = useState(initial);
  const handleSectionToggle = (section: keyof S) => (event: SyntheticEvent<HTMLDetailsElement>) => {
    const nextOpen = event.currentTarget.open;
    setOpenSections((prev) => ({ ...prev, [section]: nextOpen }));
  };
  const setAllSections = (open: boolean) => {
    setOpenSections(Object.fromEntries(Object.keys(initial).map((section) => [section, open])) as S);
  };
  return { openSections, handleSectionToggle, setAllSections };
};

/** A built-in preset or a saved search, as the preset menu names it. */
export type PresetChoice<B extends string, P> = { kind: 'built-in'; preset: B } | { kind: 'saved'; preset: P };

const BUILT_IN_PREFIX = 'built-in:';
const SAVED_PREFIX = 'saved:';

/** What a value of the preset menu picks: a built-in preset, one of `saved`, or nothing. */
export const readPresetChoice = <B extends string, P extends { id: string }>(
  value: string,
  saved: P[],
): PresetChoice<B, P> | null => {
  if (value.startsWith(BUILT_IN_PREFIX)) {
    return { kind: 'built-in', preset: value.slice(BUILT_IN_PREFIX.length) as B };
  }
  const preset = saved.find((entry) => `${SAVED_PREFIX}${entry.id}` === value);
  return preset ? { kind: 'saved', preset } : null;
};

/**
 * The menu of built-in presets and saved searches. Picking one fills the draft; "Apply
 * filters" runs the search.
 */
export const PresetMenu = ({
  className,
  value,
  onChange,
  builtInLabel,
  builtIns,
  saved,
}: {
  className: string;
  value: string;
  onChange: (value: string) => void;
  builtInLabel: string;
  builtIns: { value: string; label: string }[];
  saved: { id: string; label: string }[];
}) => (
  <select
    aria-label="Preset or saved search"
    className={className}
    value={value}
    onChange={(event) => onChange(event.target.value)}
  >
    <option value="">Preset or saved search</option>
    <optgroup label={builtInLabel}>
      {builtIns.map((preset) => (
        <option key={preset.value} value={`${BUILT_IN_PREFIX}${preset.value}`}>
          {preset.label}
        </option>
      ))}
    </optgroup>
    {saved.length ? (
      <optgroup label="Saved searches">
        {saved.map((preset) => (
          <option key={preset.id} value={`${SAVED_PREFIX}${preset.id}`}>
            {preset.label}
          </option>
        ))}
      </optgroup>
    ) : null}
  </select>
);

/**
 * The search being saved: whether its panel is open, its name and description. `save` runs the
 * page's save and, once it is done, empties the panel and closes it; when the save fails the
 * page says why and the panel keeps what was typed, to try again.
 */
export const useSaveDraft = () => {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const save = async (run: (entry: { name: string; description?: string }) => Promise<void> | void) => {
    try {
      await run({ name: name.trim(), description: description.trim() || undefined });
      setName('');
      setDescription('');
      setOpen(false);
    } catch {
      // The page says why; what was typed stays.
    }
  };
  return { open, toggle: () => setOpen((current) => !current), name, setName, description, setDescription, save };
};

/** The panel that saves the current search: its name and Save, then what each form asks besides. */
export const SaveSearchPanel = ({
  draft,
  namePlaceholder,
  saving,
  onSave,
  children,
}: {
  draft: ReturnType<typeof useSaveDraft>;
  namePlaceholder: string;
  saving: boolean;
  onSave: () => void;
  children: ReactNode;
}) => (
  <section className="variant-search-section">
    <div className="variant-save-panel">
      <div className="variant-save-panel-row">
        <input
          placeholder={namePlaceholder}
          value={draft.name}
          onChange={(event) => draft.setName(event.target.value)}
        />
        <button
          type="button"
          className="form-button"
          disabled={!draft.name.trim() || saving}
          onClick={onSave}
        >
          {saving ? 'Saving…' : 'Save'}
        </button>
      </div>
      {children}
    </div>
  </section>
);

/** An applied filter as a chip: clicking it removes the filter and searches again. */
type FilterChip = { id: string };

/**
 * A filter form: "Apply filters" and the form's own toolbar, what it says under it, the save
 * panel, the page's feedback, the chips of the applied filters with any note on them, and the
 * filter categories.
 */
export const VariantFilterFormShell = <C extends FilterChip>({
  id,
  onSubmit,
  toolbar,
  status,
  savePanel,
  feedback,
  chips,
  chipLabel,
  chipTitle,
  onRemoveChip,
  chipsNote,
  accordion,
  children,
}: {
  id?: string;
  onSubmit: (event: FormEvent) => void;
  /** The controls after "Apply filters": the preset menu and the form's buttons. */
  toolbar: ReactNode;
  /** Said under the toolbar (the small-variant form's active preset). */
  status?: ReactNode;
  savePanel: ReactNode;
  feedback: { tone: 'error' | 'success'; message: string } | null;
  chips: C[];
  chipLabel: (chip: C) => string;
  /** The tooltip of each chip (the SV form's). */
  chipTitle?: string;
  onRemoveChip: (chip: C) => void;
  /** Said under the chips: filters of the search the list does not apply. */
  chipsNote?: string | null;
  accordion: Omit<Parameters<typeof FilterAccordion>[0], 'children'>;
  children: ReactNode;
}) => (
  <form id={id} onSubmit={onSubmit} className="space-y-4 variant-search-workspace">
    <div className="variant-search-header">
      <div className="variant-search-meta">
        <div className="variant-search-toolbar">
          <button type="submit" className="form-button">
            Apply filters
          </button>
          {toolbar}
        </div>
        {status}
      </div>
    </div>

    {savePanel}

    {feedback ? (
      <div className={`variant-workspace-feedback variant-workspace-feedback--${feedback.tone}`}>
        {feedback.message}
      </div>
    ) : null}

    {chips.length || chipsNote ? (
      <section className="variant-search-section">
        <div className="variant-search-section-copy">
          <p className="analysis-section-title">Active filters</p>
        </div>
        {chips.length ? (
          <div className="variant-filter-chip-list">
            {chips.map((chip) => (
              <button
                key={chip.id}
                type="button"
                className="badge-chip variant-filter-chip"
                onClick={() => onRemoveChip(chip)}
                title={chipTitle}
              >
                {chipLabel(chip)}
              </button>
            ))}
          </div>
        ) : null}
        {chipsNote ? (
          <p className="status-note status-note--warning" role="note">
            {chipsNote}
          </p>
        ) : null}
      </section>
    ) : null}

    <FilterAccordion {...accordion}>{children}</FilterAccordion>
  </form>
);
