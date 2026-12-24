// The filter categories sit behind "Advanced filters", hidden but mounted: their fields are
// found with `hidden: true`.
// The small-variant and SV filter forms wired to their real search state, driven through the
// form as an analyst does: a preset or saved search picked, an inheritance chosen, PASS-only
// switched, a chip removed, the filters cleared, a preset put back, a search saved. Each step
// records the URL the form navigated to and the request the list then sends (snapshot), and the
// SV form's markup is recorded as the small-variant form's is (SmallVariantFilterForm.test.tsx):
// a change to the shared form shell must leave both as they are. Synthetic IDs only.
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useState } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { familyMember } from '../../../test/familyMember';
import SmallVariantFilterForm from '../SmallVariantFilterForm';
import StructuralVariantFilterForm from '../StructuralVariantFilterForm';
import {
  useSmallVariantSearchState,
} from '../smallVariantSearch';
import type {
  SmallVariantFilterPreset,
} from '../smallVariantTypes';
import {
  createEmptySmallFilters,
} from '../smallVariantFilterState';
import {
  BUILT_IN_SMALL_PRESETS,
  serializePresetFilters,
} from '../smallVariantPresets';
import {
  createEmptyStructuralFilters,
  serializeStructuralPresetFilters,
  useStructuralVariantSearchState,
  type StructuralVariantFilterPreset,
} from '../structuralVariantSearch';

vi.mock('../../../lib/telemetry', () => ({ logUiEvent: vi.fn() }));

afterEach(cleanup);

const FAMILY = {
  members: [
    familyMember({ sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' }),
    familyMember({ sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' }),
    familyMember({ sample_id: 'FATHER1', role: 'father', affected: false, sex: 'male' }),
  ],
  relationships: [],
  projects: [],
  metadata: {},
} as never;

const PANELS = [
  { id: 'mendeliome-1', name: 'Mendeliome', source: 'panelapp' },
  { id: 'panel-2', name: 'Epilepsy', source: 'panelapp' },
];
const TAGS = [
  { key: 'candidate', label: 'Candidate', group: 'collaboration' as const, color: '#2563eb', sort_order: 10, scope: 'system' as const, is_custom: false, description: null, project_id: null, shared_project_ids: [], is_active: true },
];

const normalized = (search: string) => (search ? (search.startsWith('?') ? search : `?${search}`) : '');

type Recorder = { navigations: string[]; state: () => { requestQueryString: string } };

const steps: Record<string, unknown>[] = [];
const recordStep = (recorder: Recorder, label: string) => {
  steps.push({
    step: label,
    navigated: recorder.navigations.splice(0),
    request: recorder.state().requestQueryString,
    active_preset: screen.queryByRole('status')?.textContent ?? null,
  });
};
const takeSteps = () => steps.splice(0);

// ---------------------------------------------------------------- small variants

const savedSmallPreset = (scope: 'family' | 'global'): SmallVariantFilterPreset =>
  ({
    id: `preset-${scope}`,
    owner: 'analyst',
    name: `A ${scope} preset`,
    description: null,
    scope,
    filters: serializePresetFilters({
      ...createEmptySmallFilters(),
      impact: 'HIGH',
      pass_only: scope === 'family' ? 'true' : '',
      panel_id: 'panel-2',
    }),
    sample_filters: { MOTHER: { gt: ['0/0', '0|0'], qual: '25' } },
    sample_templates: { 'status:affected': { gt: ['0/1', '0|1', '1|0'] } },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }) as never;

const renderSmallForm = (initialSearch: string, onSave = vi.fn(async () => undefined)) => {
  const recorder: Recorder = { navigations: [], state: () => ({ requestQueryString: '' }) };
  const Wired = () => {
    const [search, setSearch] = useState(initialSearch);
    const state = useSmallVariantSearchState({
      family: FAMILY,
      locationSearch: search,
      navigate: ((to: { search: string }) => {
        recorder.navigations.push(to.search);
        setSearch(normalized(to.search));
      }) as never,
      openingPanelId: 'mendeliome-1',
      panelsLoaded: true,
    });
    recorder.state = () => state;
    const initialPreset =
      initialSearch === '' && state.searchReady
        ? {
            value: 'built-in:phenotype_priority',
            label: 'Phenotype priority, Mendeliome panel',
            overrides: { panel_id: 'mendeliome-1' },
          }
        : null;
    return (
      <SmallVariantFilterForm
        {...state}
        collapsibleAdvanced
        initialPreset={initialPreset}
        panels={PANELS}
        presets={[savedSmallPreset('family'), savedSmallPreset('global')]}
        tags={TAGS}
        onSaveCurrentPreset={onSave}
      />
    );
  };
  render(
    <MemoryRouter>
      <Wired />
    </MemoryRouter>,
  );
  recordStep(recorder, 'open');
  return recorder;
};

const click = (recorder: Recorder, label: string, element: HTMLElement) => {
  act(() => {
    fireEvent.click(element);
  });
  recordStep(recorder, label);
};
const change = (recorder: Recorder, label: string, element: HTMLElement, value: string) => {
  act(() => {
    fireEvent.change(element, { target: { value } });
  });
  recordStep(recorder, label);
};
const apply = (recorder: Recorder) => click(recorder, 'apply', screen.getByRole('button', { name: 'Apply filters' }));
const presetSelect = () => screen.getByRole('combobox', { name: 'Preset or saved search' });

describe('the small-variant filter form: requests and URLs', () => {
  it('opens on the default preset, changes it, puts it back and clears it', () => {
    const recorder = renderSmallForm('');
    click(recorder, 'pass only', screen.getByRole('radio', { name: 'Pass variants only', hidden: true }));
    click(recorder, 'reset to preset', screen.getByRole('button', { name: 'Reset to preset' }));
    apply(recorder);
    click(recorder, 'clear all', screen.getByRole('button', { name: 'Clear all filters' }));
    expect(takeSteps()).toMatchSnapshot();
  });

  it.each(BUILT_IN_SMALL_PRESETS.map((preset) => preset.value))('applies the built-in preset %s from the menu', (preset) => {
    const recorder = renderSmallForm('?gene=GENE1');
    change(recorder, 'pick preset', presetSelect(), `built-in:${preset}`);
    apply(recorder);
    expect(takeSteps()).toMatchSnapshot();
  });

  it.each(['family', 'global'])('applies the %s saved search from the menu, changed and put back', (scope) => {
    const recorder = renderSmallForm('?gene=GENE1');
    change(recorder, 'pick saved search', presetSelect(), `saved:preset-${scope}`);
    apply(recorder);
    // The family search is PASS-only, the global one not: switch it the other way.
    const other = scope === 'family' ? 'Show all variants' : 'Pass variants only';
    click(recorder, `switch to ${other}`, screen.getByRole('radio', { name: other, hidden: true }));
    click(recorder, 'reset to preset', screen.getByRole('button', { name: 'Reset to preset' }));
    apply(recorder);
    change(recorder, 'no preset', presetSelect(), '');
    expect(takeSteps()).toMatchSnapshot();
  });

  it('applies each quick inheritance choice', () => {
    const recorder = renderSmallForm('?gene=GENE1');
    const quick = screen.getByRole('combobox', { name: 'Quick inheritance', hidden: true });
    const values = within(quick)
      .getAllByRole('option', { hidden: true })
      .map((option) => (option as HTMLOptionElement).value)
      .filter((value) => value !== 'custom');
    values.forEach((value) => {
      change(recorder, `inheritance ${value}`, screen.getByRole('combobox', { name: 'Quick inheritance', hidden: true }), value);
      apply(recorder);
    });
    expect(takeSteps()).toMatchSnapshot();
  });

  it('applies PASS-only on and off', () => {
    const recorder = renderSmallForm('?gene=GENE1');
    click(recorder, 'pass only', screen.getByRole('radio', { name: 'Pass variants only', hidden: true }));
    apply(recorder);
    click(recorder, 'show all', screen.getByRole('radio', { name: 'Show all variants', hidden: true }));
    apply(recorder);
    expect(takeSteps()).toMatchSnapshot();
  });

  it('removes a chip, and saves the current search', async () => {
    const onSave = vi.fn(async () => undefined);
    const recorder = renderSmallForm('?gene=GENE1&impact=HIGH&pass_only=true', onSave);
    click(recorder, 'remove chip', screen.getByRole('button', { name: 'Pass variants only' }));
    click(recorder, 'open save', screen.getByRole('button', { name: 'Save current' }));
    fireEvent.change(screen.getByPlaceholderText('Preset name'), { target: { value: ' Mine ' } });
    fireEvent.change(screen.getByPlaceholderText('Optional description'), { target: { value: ' Why ' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    });
    expect(onSave.mock.calls).toEqual([[{ name: 'Mine', description: 'Why' }]]);
    expect(screen.queryByPlaceholderText('Preset name')).not.toBeInTheDocument();
    expect(takeSteps()).toMatchSnapshot();
  });
});

// ---------------------------------------------------------------- structural variants

const savedSvPreset = (scope: 'family' | 'global'): StructuralVariantFilterPreset =>
  ({
    id: `sv-preset-${scope}`,
    owner: 'analyst',
    name: `A ${scope} SV preset`,
    description: null,
    scope,
    family_id: scope === 'family' ? 'FAMILY1' : null,
    filters: serializeStructuralPresetFilters({ ...createEmptyStructuralFilters(), type: 'DEL', panel_id: 'panel-2' }),
    sample_filters: { PROBAND: { gt: ['0/1', '0|1', '1|0'], filter: 'PASS' } },
    sample_templates: { PROBAND: 'proband' },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }) as never;

const renderSvForm = (
  initialSearch: string,
  props: Partial<Parameters<typeof StructuralVariantFilterForm>[0]> = {},
) => {
  const recorder: Recorder = { navigations: [], state: () => ({ requestQueryString: '' }) };
  const Wired = () => {
    const [search, setSearch] = useState(initialSearch);
    const state = useStructuralVariantSearchState({
      family: FAMILY,
      locationSearch: search,
      navigate: ((to: { search: string }) => {
        recorder.navigations.push(to.search);
        setSearch(normalized(to.search));
      }) as never,
      openingPanelId: 'mendeliome-1',
      mendeliomePanelId: 'mendeliome-1',
      panelsLoaded: true,
    });
    recorder.state = () => state;
    return (
      <StructuralVariantFilterForm
        {...state}
        panels={PANELS}
        presets={[savedSvPreset('family'), savedSvPreset('global')]}
        tags={TAGS}
        onSaveCurrentPreset={vi.fn()}
        {...props}
      />
    );
  };
  const { container } = render(
    <MemoryRouter>
      <Wired />
    </MemoryRouter>,
  );
  recordStep(recorder, 'open');
  return { recorder, container };
};

describe('the SV filter form: requests and URLs', () => {
  it('renders as recorded: closed, with the save panel and feedback, and opened', () => {
    const { container } = renderSvForm('?gene=GENE1&type=DEL&has_notes=true', {
      feedback: { type: 'success', message: 'Saved.' },
      onDeletePreset: vi.fn(),
    });
    expect(container.innerHTML).toMatchSnapshot('closed');
    fireEvent.click(screen.getByRole('button', { name: 'Save current' }));
    change({ navigations: [], state: () => ({ requestQueryString: '' }) }, 'saved', presetSelect(), 'saved:sv-preset-global');
    expect(container.innerHTML).toMatchSnapshot('save panel, a saved search picked');
    fireEvent.click(screen.getByRole('button', { name: /Advanced filters/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Expand all' }));
    expect(container.innerHTML).toMatchSnapshot('every category open');
    takeSteps();
  });

  it.each(['mendeliome', 'dominant', 'recessive', 'any_affected'])('applies the built-in preset %s from the menu', (preset) => {
    const { recorder } = renderSvForm('?gene=GENE1');
    change(recorder, 'pick preset', presetSelect(), `built-in:${preset}`);
    apply(recorder);
    expect(takeSteps()).toMatchSnapshot();
  });

  it.each(['family', 'global'])('applies the %s saved search from the menu', (scope) => {
    const { recorder } = renderSvForm('?gene=GENE1');
    change(recorder, 'pick saved search', presetSelect(), `saved:sv-preset-${scope}`);
    apply(recorder);
    change(recorder, 'no preset', presetSelect(), '');
    apply(recorder);
    expect(takeSteps()).toMatchSnapshot();
  });

  it('applies each inheritance, removes a chip and clears the filters', () => {
    const { recorder, container } = renderSvForm('?gene=GENE1&type=DEL');
    const select = () => container.querySelector('select[name="inheritance"]') as HTMLSelectElement;
    Array.from(select().options).forEach((option) => {
      change(recorder, `inheritance ${option.value}`, select(), option.value);
      apply(recorder);
    });
    click(recorder, 'remove chip', screen.getAllByTitle('Remove filter')[0]);
    click(recorder, 'clear all', screen.getByRole('button', { name: 'Clear all filters' }));
    expect(takeSteps()).toMatchSnapshot();
  });

  it('saves the current search for every family', async () => {
    const onSave = vi.fn(async () => undefined);
    renderSvForm('?gene=GENE1', { onSaveCurrentPreset: onSave });
    fireEvent.click(screen.getByRole('button', { name: 'Save current' }));
    fireEvent.change(screen.getByPlaceholderText('Filter name'), { target: { value: ' Rare ' } });
    fireEvent.change(screen.getByPlaceholderText('Description'), { target: { value: ' ' } });
    fireEvent.click(screen.getByRole('radio', { name: 'Every family I open (reusable)' }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    });
    expect(onSave.mock.calls).toEqual([[{ name: 'Rare', description: undefined, scope: 'global' }]]);
    expect(screen.queryByPlaceholderText('Filter name')).not.toBeInTheDocument();
    takeSteps();
  });
});
