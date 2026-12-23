// The small-variant filters read people, as the search does: a patient sampled in blood, liver and
// muscle is one affected person, whose genotypes a preset sets once, on the blood (the sample with
// the status), as a filter any of the three meets; the person's other samples stay free. An
// unaffected person's genotypes stay on each sample. Synthetic IDs only.
import { familyMember } from '../../../test/familyMember';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { MemoryRouter } from 'react-router';
import { describe, expect, it, vi } from 'vitest';

import SmallVariantFilterForm from '../SmallVariantFilterForm';
import {
  useSmallVariantSearchState,
} from '../smallVariantSearch';
import type {
  FamilyMember,
  SmallVariantFamily,
  SmallVariantFilterPreset,
  SmallVariantSampleFilter,
} from '../smallVariantTypes';
import {
  ALL_GT_GROUPS,
  HET_GT_GROUP,
  HOM_GT_GROUP,
  REF_GT_GROUP,
  buildSmallVariantQueryParams,
  createEmptySmallFilters,
} from '../smallVariantFilterState';
import {
  buildActiveFilterChips,
} from '../smallVariantFilterChips';
import {
  resolveSampleFiltersFromPreset,
} from '../smallVariantPresets';
import { filterPeople, placePersonRequirements } from '../smallVariantPeople';

const member = (
  sample_id: string,
  role: FamilyMember['role'],
  clinical_status: FamilyMember['clinical_status'],
  sex: FamilyMember['sex'] = 'female',
): FamilyMember => familyMember({ sample_id, role, sex, clinical_status, affected: clinical_status === 'affected' });

const same = (a: string, b: string) => ({
  id: `same-${a}-${b}`,
  relationship_type: 'same_individual',
  sample_id_a: a,
  sample_id_b: b,
  role_a: null,
  role_b: null,
  source: 'manual',
  metadata: {},
});

// The proband in blood (affected), liver and muscle (no status of their own); the mother in blood
// (unaffected) and saliva; the father once.
const MEMBERS: FamilyMember[] = [
  member('PROBAND_BLOOD', 'proband', 'affected'),
  member('PROBAND_LIVER', 'relative', 'unknown'),
  member('PROBAND_MUSCLE', 'relative', 'unknown'),
  member('MOTHER', 'mother', 'unaffected'),
  member('MOTHER_SALIVA', 'relative', 'unknown'),
  member('FATHER1', 'father', 'unaffected', 'male'),
];
const RELATIONSHIPS = [
  same('PROBAND_BLOOD', 'PROBAND_LIVER'),
  same('PROBAND_LIVER', 'PROBAND_MUSCLE'),
  same('MOTHER', 'MOTHER_SALIVA'),
] as SmallVariantFamily['relationships'];

const free = (): SmallVariantSampleFilter => ({
  gt: [...ALL_GT_GROUPS],
  qual: '',
  dp: '',
  af: '',
  ad_alt: '',
  person: false,
});

// One object for every render: the hook reads the family anew when it changes.
const FAMILY = { members: MEMBERS, relationships: RELATIONSHIPS, projects: [] } as never;

const renderSearch = (locationSearch = '') =>
  renderHook(() =>
    useSmallVariantSearchState({
      family: FAMILY,
      locationSearch,
      navigate: () => {},
      panelsLoaded: true,
    }),
  );

describe('the people of a family', () => {
  it('joins the samples of one person, read through the sample with a status', () => {
    const people = filterPeople(MEMBERS, RELATIONSHIPS);
    expect(people.map((person) => [person.standIn.sample_id, person.members.map((m) => m.sample_id)])).toEqual([
      ['PROBAND_BLOOD', ['PROBAND_BLOOD', 'PROBAND_LIVER', 'PROBAND_MUSCLE']],
      ['MOTHER', ['MOTHER', 'MOTHER_SALIVA']],
      ['FATHER1', ['FATHER1']],
    ]);
  });

  it("places an affected person's requirement on its stand-in, an unaffected person's on each sample", () => {
    const placements = placePersonRequirements(filterPeople(MEMBERS, RELATIONSHIPS), (standIn) =>
      standIn.affected ? 'het' : 'ref',
    );
    expect(placements).toEqual([
      { sample: 'PROBAND_BLOOD', value: 'het', person: true },
      { sample: 'PROBAND_LIVER', value: null, person: false },
      { sample: 'PROBAND_MUSCLE', value: null, person: false },
      { sample: 'MOTHER', value: 'ref', person: false },
      { sample: 'MOTHER_SALIVA', value: 'ref', person: false },
      { sample: 'FATHER1', value: 'ref', person: false },
    ]);
  });
});

describe('the presets read people', () => {
  it('asks the affected person once for a carrying sample, and every sample of an unaffected one for none', async () => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());
    act(() => result.current.applyPreset('dominant_strict'));

    const filters = result.current.sampleDraftFilters;
    expect(filters.PROBAND_BLOOD).toEqual({
      gt: [...HET_GT_GROUP],
      qual: '20',
      dp: '10',
      af: '0.2',
      ad_alt: '4',
      person: true,
    });
    // The liver and the muscle are the proband's: never asked to be wild type.
    expect(filters.PROBAND_LIVER).toEqual(free());
    expect(filters.PROBAND_MUSCLE).toEqual(free());
    expect(filters.MOTHER.gt).toEqual([...REF_GT_GROUP]);
    expect(filters.MOTHER_SALIVA).toEqual({ ...free(), gt: [...REF_GT_GROUP] });
    expect(filters.FATHER1.gt).toEqual([...REF_GT_GROUP]);
  });

  it('asks a parent sampled twice to be a carrier in each sample', async () => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());
    act(() => result.current.applyPreset('recessive_hom'));

    const filters = result.current.sampleDraftFilters;
    expect(filters.PROBAND_BLOOD).toMatchObject({ gt: [...HOM_GT_GROUP], person: true });
    expect(filters.PROBAND_LIVER).toEqual(free());
    const carrier = { ...free(), gt: [...HET_GT_GROUP], qual: '15', dp: '8' };
    expect(filters.MOTHER).toEqual(carrier);
    expect(filters.MOTHER_SALIVA).toEqual(carrier);
    expect(filters.FATHER1).toEqual(carrier);
  });

  it("resolves a saved preset's templates through each person", () => {
    const preset: SmallVariantFilterPreset = {
      id: 'preset-1',
      owner: 'reviewer',
      name: 'Dominant',
      description: null,
      filters: {},
      sample_filters: {},
      sample_templates: {
        'status:affected': { gt: [...HET_GT_GROUP], qual: '20', person: false },
        'status:unaffected': { gt: [...REF_GT_GROUP] },
      },
      created_at: '2026-12-02T09:00:00Z',
      updated_at: '2026-12-02T09:00:00Z',
    };
    const resolved = resolveSampleFiltersFromPreset(preset, MEMBERS, RELATIONSHIPS);
    // The template's own scope is not read: the proband here is a person of three samples.
    expect(resolved.PROBAND_BLOOD).toEqual({ ...free(), gt: [...HET_GT_GROUP], qual: '20', person: true });
    expect(resolved.PROBAND_LIVER).toEqual(free());
    expect(resolved.PROBAND_MUSCLE).toEqual(free());
    expect(resolved.MOTHER_SALIVA).toEqual({ ...free(), gt: [...REF_GT_GROUP] });
  });
});

describe('a filter of the person', () => {
  const sampleFilters = {
    PROBAND_BLOOD: { ...free(), gt: [...HET_GT_GROUP], qual: '20', person: true },
    MOTHER: { ...free(), gt: [...REF_GT_GROUP] },
  };

  it('is sent with its scope and read back from the link', async () => {
    const params = buildSmallVariantQueryParams(createEmptySmallFilters(), sampleFilters, 1);
    expect(params.getAll('sample_filter')).toEqual([
      `PROBAND_BLOOD:${HET_GT_GROUP.join('|')}:20::::person`,
      `MOTHER:${REF_GT_GROUP.join('|')}::::`,
    ]);

    const { result } = renderSearch(`?${params.toString()}`);
    await waitFor(() => expect(result.current.sampleFilters.PROBAND_BLOOD?.person).toBe(true));
    expect(result.current.sampleFilters.MOTHER.person).toBe(false);
  });

  it('names every sample of the person on its chips', () => {
    const labels = buildActiveFilterChips(createEmptySmallFilters(), MEMBERS, sampleFilters, RELATIONSHIPS)
      .filter((chip) => chip.kind !== 'top')
      .map((chip) => chip.label);
    expect(labels).toEqual([
      'Any of PROBAND_BLOOD, PROBAND_LIVER, PROBAND_MUSCLE: Het',
      'Any of PROBAND_BLOOD, PROBAND_LIVER, PROBAND_MUSCLE QUAL 20',
      'MOTHER: WT',
    ]);
  });
});

describe('the Inheritance section', () => {
  const renderForm = (overrides: Record<string, unknown> = {}) => {
    const props = {
      activeFilterChips: [],
      applyPreset: vi.fn(),
      applySavedPreset: vi.fn(),
      draftFilters: createEmptySmallFilters(),
      handleApply: vi.fn(),
      handleGtToggle: vi.fn(),
      handlePersonScopeChange: vi.fn(),
      handleReset: vi.fn(),
      handleSampleFieldChange: vi.fn(),
      members: MEMBERS,
      relationships: RELATIONSHIPS,
      panels: [],
      presets: [],
      removeActiveFilterChip: vi.fn(),
      sampleDraftFilters: Object.fromEntries(MEMBERS.map((entry) => [entry.sample_id, free()])),
      setDraftFilterValue: vi.fn(),
      tags: [],
      toggleDraftFilterListValue: vi.fn(),
      onSaveCurrentPreset: vi.fn(async () => undefined),
      ...overrides,
    };
    render(
      <MemoryRouter>
        <SmallVariantFilterForm {...(props as unknown as ComponentProps<typeof SmallVariantFilterForm>)} />
      </MemoryRouter>,
    );
    return props;
  };

  it('says which samples are one person, and offers a filter of the person on each of them', () => {
    const props = renderForm();
    expect(
      screen.getByText(/One person each: PROBAND_BLOOD, PROBAND_LIVER, PROBAND_MUSCLE; MOTHER, MOTHER_SALIVA\./),
    ).toBeInTheDocument();
    const toggles = screen.getAllByLabelText('Any sample of this person');
    // Five samples of two people; the father is a person of his own.
    expect(toggles).toHaveLength(5);
    fireEvent.click(toggles[0]);
    expect(props.handlePersonScopeChange).toHaveBeenCalledWith('PROBAND_BLOOD', true);
  });

  it("sets a quick choice's genotypes on the affected person once, leaving its other samples free", () => {
    const props = renderForm();
    fireEvent.change(screen.getByLabelText('Quick inheritance'), { target: { value: 'de_novo_dominant' } });
    expect(props.handlePersonScopeChange).toHaveBeenCalledWith('PROBAND_BLOOD', true);
    expect(props.handlePersonScopeChange).toHaveBeenCalledWith('PROBAND_LIVER', false);
    const unticked = props.handleGtToggle.mock.calls
      .filter(([, , checked]) => checked === false)
      .map(([sample, group]) => `${sample}:${group}`);
    // The blood keeps Het only; the mother's two samples and the father keep WT only; the liver
    // and the muscle keep every genotype.
    expect(unticked.sort()).toEqual(
      [
        'FATHER1:het-group',
        'FATHER1:hom-group',
        'MOTHER:het-group',
        'MOTHER:hom-group',
        'MOTHER_SALIVA:het-group',
        'MOTHER_SALIVA:hom-group',
        'PROBAND_BLOOD:hom-group',
        'PROBAND_BLOOD:ref-group',
      ].sort(),
    );
  });

  it('keeps a homozygous call of the affected person in the choice that looks for pairs', () => {
    const props = renderForm();
    fireEvent.change(screen.getByLabelText('Quick inheritance'), { target: { value: 'compound_het' } });
    expect(props.setDraftFilterValue).toHaveBeenCalledWith('inheritance', 'compound_het');
    // A variant on the only copy a deletion leaves is called homozygous, and is listed as a pair with it.
    const unticked = props.handleGtToggle.mock.calls
      .filter(([, , checked]) => checked === false)
      .map(([sample, group]) => `${sample}:${group}`);
    expect(unticked.sort()).toEqual(
      ['FATHER1:hom-group', 'MOTHER:hom-group', 'MOTHER_SALIVA:hom-group', 'PROBAND_BLOOD:ref-group'].sort(),
    );
  });
});
