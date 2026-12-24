import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import {
  STRUCTURAL_ALL_GT_GROUPS,
  STRUCTURAL_REF_GT_GROUP,
  buildStructuralPresetPayload,
  buildStructuralVariantQueryParams,
  cloneSingleSampleFilter,
  createEmptyStructuralFilters,
  deserializeStructuralPresetFilters,
  serializeStructuralPresetFilters,
  structuralLocationProblem,
  structuralVariantRowKey,
  useStructuralVariantSearchState,
} from '../structuralVariantSearch';
import { countPresetRules } from '../smallVariantPresets';

const family = {
  members: [
    { sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' },
    { sample_id: 'FATHER', role: 'father', affected: false, sex: 'male' },
  ],
  relationships: [],
  projects: [],
} as never;

describe('useStructuralVariantSearchState default (fresh open)', () => {
  it('defaults to the Mendeliome SV view: panel + AF < 1% + at most 3 other families + affected carriers', async () => {
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        openingPanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.panel_id).toBe('mendel-1'));
    expect(result.current.filters.max_population_af).toBe('0.01');
    expect(result.current.filters.max_other_families).toBe('3');
    expect(result.current.filters.keep_known_cnvs).toBe('true');
    // Affected individual is required to carry the SV (het/hom, not reference-only).
    const probandGt = result.current.sampleFilters.PROBAND?.gt ?? [];
    expect(probandGt.length).toBeGreaterThan(0);
    expect(probandGt.some((gt) => STRUCTURAL_REF_GT_GROUP.includes(gt))).toBe(false);
  });

  it('opens on the requested panel, with the Mendeliome one press away and the other filters kept', async () => {
    const navigate = vi.fn();
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({
        family,
        locationSearch: '',
        navigate,
        openingPanelId: 'epilepsy-1',
        mendeliomePanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.panel_id).toBe('epilepsy-1'));
    const { filters, sampleFilters } = result.current;
    act(() => result.current.applyPanel('mendel-1'));
    expect(result.current.filters).toEqual({ ...filters, panel_id: 'mendel-1' });
    expect(result.current.sampleFilters).toEqual(sampleFilters);
    expect(navigate).toHaveBeenCalledWith({ search: expect.stringContaining('panel_id=mendel-1') });
    act(() => result.current.applyPreset('mendeliome'));
    expect(result.current.draftFilters.panel_id).toBe('mendel-1');
  });

  it('does not override a deep-linked search', async () => {
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({
        family,
        locationSearch: '?gene=BRCA1',
        navigate: () => {},
        openingPanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
    expect(result.current.filters.panel_id).toBe('');
  });

  it('waits for the panels query before applying the default', async () => {
    const { result, rerender } = renderHook(
      ({ loaded, id }: { loaded: boolean; id?: string }) =>
        useStructuralVariantSearchState({
          family,
          locationSearch: '',
          navigate: () => {},
          openingPanelId: id,
          panelsLoaded: loaded,
        }),
      { initialProps: { loaded: false, id: undefined } as { loaded: boolean; id?: string } },
    );
    expect(result.current.filters.panel_id).toBe('');
    rerender({ loaded: true, id: 'mendel-1' });
    await waitFor(() => expect(result.current.filters.panel_id).toBe('mendel-1'));
  });

  // A PGT's SVs are its embryos' gains and losses: an affected parent made carriers of the
  // embryo-only calls, and the rarity cap hides an aneuploidy other families' embryos carry.
  it('opens a PGT on every call: no panel, no rarity, no carriers', async () => {
    const pgtFamily = {
      members: [
        { sample_id: 'FATHER1', role: 'father', affected: true, sex: 'male' },
        { sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' },
        { sample_id: 'EMB1', role: 'child', affected: false, sex: 'unknown' },
      ],
      relationships: [],
      projects: [],
      metadata: { analyses: ['pgt'] },
    } as never;
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({
        family: pgtFamily,
        locationSearch: '',
        navigate: () => {},
        openingPanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(Object.keys(result.current.sampleFilters)).toHaveLength(3));
    expect(result.current.filters).toEqual(createEmptyStructuralFilters());
    for (const sample of ['FATHER1', 'MOTHER', 'EMB1']) {
      expect(result.current.sampleFilters[sample].gt).toEqual([...STRUCTURAL_ALL_GT_GROUPS]);
    }
    expect(result.current.activeFilterCount).toBe(0);
  });
});

// The analysis whose SVs the list holds, which a link to a small variant of theirs names: the family can hold
// small variants of a second analysis, which the small-variant page would open on instead.
describe('listedAnalysis', () => {
  const record = (small: string[], structural: string[], registered_at: string) => ({
    sources: { small_variants: small, structural_variants: structural },
    registered_at,
  });
  const LONG_READ = record(['clair3'], ['sniffles'], '2026-11-01T10:00:00');
  const listed = (package_imports: Record<string, unknown>, locationSearch = '?gene=BRCA1') => {
    const metadata = { analyses: Object.keys(package_imports), package_imports };
    const withAnalyses = { ...(family as object), metadata } as never;
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({
        family: withAnalyses,
        locationSearch,
        navigate: () => {},
      }),
    );
    return [result.current.analysis, result.current.listedAnalysis];
  };

  it('is the only analysis with SVs, which the page itself does not name', () => {
    const screening = record(['carrier'], [], '2026-11-02T10:00:00');
    expect(listed({ long_read_wgs: LONG_READ, expanded_carrier_screening: screening })).toEqual([null, 'long_read_wgs']);
  });

  it('is the one the page reads where several have SVs, and none in a family without an analysis', () => {
    const both = { long_read_wgs: LONG_READ, short_read_wgs: record(['dragen'], ['manta'], '2026-11-02T10:00:00') };
    expect(listed(both, '?analysis=long_read_wgs')).toEqual(['long_read_wgs', 'long_read_wgs']);
    expect(listed({})).toEqual([null, null]);
  });
});

// Every preset asks for a rare SV: below 1% in the population, in at most 3 other families of CoGA.
describe('the SV presets', () => {
  it.each(['dominant', 'recessive', 'any_affected', 'mendeliome'] as const)(
    '%s leaves out an SV more than 3 other families carry, but no known CNV syndrome',
    async (preset) => {
      const { result } = renderHook(() =>
        useStructuralVariantSearchState({
          family,
          locationSearch: '?gene=BRCA1',
          navigate: () => {},
          mendeliomePanelId: 'mendel-1',
          panelsLoaded: true,
        }),
      );
      await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
      act(() => result.current.applyPreset(preset));
      expect(result.current.draftFilters.max_other_families).toBe('3');
      expect(result.current.draftFilters.max_population_af).toBe('0.01');
      expect(result.current.draftFilters.keep_known_cnvs).toBe('true');
    },
  );
});

// The clone fills `filter.gt` and the rest of a partial filter, never throws on one.
describe('cloneSingleSampleFilter', () => {
  it('fills a partial filter with the defaults instead of throwing', () => {
    expect(cloneSingleSampleFilter({ qual: '20' })).toEqual({
      gt: [...STRUCTURAL_ALL_GT_GROUPS],
      qual: '20',
      read_support: '',
      filter: '',
    });
    expect(cloneSingleSampleFilter(null).gt).toEqual([...STRUCTURAL_ALL_GT_GROUPS]);
  });

  it('copies the genotype selection rather than sharing it', () => {
    const original = { gt: ['1/1'], qual: '', read_support: '5', filter: 'PASS' };
    const copy = cloneSingleSampleFilter(original);
    copy.gt.push('0/1');
    expect(original.gt).toEqual(['1/1']);
    expect(copy.read_support).toBe('5');
  });

  it('builds a preset payload from a sample filter without a genotype selection', () => {
    const payload = buildStructuralPresetPayload({
      filters: {} as never,
      members: [{ sample_id: 'PROBAND', role: 'proband' }] as never,
      sampleFilters: { PROBAND: { qual: '30' } as never },
    });
    expect(payload.sample_filters.PROBAND.gt).toEqual([...STRUCTURAL_ALL_GT_GROUPS]);
    expect(payload.sample_filters.PROBAND.qual).toBe('30');
  });

  // The preset list counts a preset's rules, not each member's role, which an SV preset keeps
  // among its templates.
  it('counts the rules of a saved preset, not its members', () => {
    const payload = buildStructuralPresetPayload({
      filters: {} as never,
      members: [
        { sample_id: 'FATHER', role: 'father' },
        { sample_id: 'MOTHER', role: 'mother' },
        { sample_id: 'PROBAND', role: 'proband' },
      ] as never,
      sampleFilters: { PROBAND: { qual: '30' } as never },
    });
    expect(Object.keys(payload.sample_templates)).toHaveLength(3);
    expect(countPresetRules({ ...payload, filters: { type: ['DEL'] } })).toBe(2);
    // A small-variant preset's templates hold filters: each is a rule.
    expect(countPresetRules({ filters: {}, sample_filters: {}, sample_templates: { all: { gt: ['het'] } } })).toBe(1);
  });
});

// A location that reads as neither a gene nor a region is named, not searched: sent on as a
// gene name, it would match nothing and read as a family without SVs.
describe('a location that cannot be read', () => {
  it('names the problem, or none', () => {
    expect(structuralLocationProblem({ locus: 'chr1:100-' })).toBe(
      "Location 'chr1:100-' is not a gene or chr:start-end.",
    );
    expect(structuralLocationProblem({ locus: 'chr1:1,000–2,000' })).toBeNull();
    expect(structuralLocationProblem({ locus: 'BRCA1' })).toBeNull();
    expect(structuralLocationProblem({ locus: '' })).toBeNull();
  });

  it('is not applied from the draft, and says why', async () => {
    const navigate = vi.fn();
    const { result } = renderHook(() =>
      useStructuralVariantSearchState({ family, locationSearch: '?gene=BRCA1', navigate, panelsLoaded: true }),
    );
    await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
    navigate.mockClear();

    act(() => result.current.setDraftFilterValue('locus', '1:-200'));
    act(() => result.current.handleSearch({ preventDefault: () => {} } as never));

    expect(result.current.draftLocationProblem).toBe("Location '1:-200' is not a gene or chr:start-end.");
    expect(result.current.filters.locus).toBe('');
    expect(navigate).not.toHaveBeenCalled();
  });
});

describe('structuralVariantRowKey', () => {
  it('tells two callers of one SV id apart and keeps one caller stable', () => {
    const id = '1-30000-31000-DEL---';
    expect(structuralVariantRowKey({ id: id, source: 'sniffles' })).not.toBe(
      structuralVariantRowKey({ id: id, source: 'spectre' }),
    );
    expect(structuralVariantRowKey({ id: id, source: 'sniffles' })).toBe(
      structuralVariantRowKey({ id: id, source: 'sniffles' }),
    );
    expect(structuralVariantRowKey({ id: id, source: null })).toBe(`${id}|`);
  });
});

// The location filters and the region flags as the SV search sends them.
describe('buildStructuralVariantQueryParams', () => {
  const query = (overrides: Partial<ReturnType<typeof createEmptyStructuralFilters>>) =>
    buildStructuralVariantQueryParams({ ...createEmptyStructuralFilters(), ...overrides }, {}, 1, true).toString();

  it('sends a region locus with the chromosome, start and end it reads as', () => {
    expect(query({ locus: 'chr1:1,000-2,000', gene: 'BRCA2' })).toBe(
      'page=1&page_size=100&locus=chr1%3A1%2C000-2%2C000&chr=1&start=1000&end=2000&prioritize=true',
    );
  });

  it('without a locus, sends the separate fields, and each region flag on its own', () => {
    expect(query({ gene: 'BRCA2', chr: '13', start: '100', end: '200', region_flags: ' Segdup , Repeat,' })).toBe(
      'page=1&page_size=100&gene=BRCA2&chr=13&start=100&end=200&region_flag=Segdup&region_flag=Repeat' +
        '&prioritize=true',
    );
  });

  // REQ-PGT-007: the types ticked, as the form joins them, and each length bound under the
  // name the API reads it by.
  it('sends the SV types and the length bounds', () => {
    expect(query({ type: 'DEL, DUP', minLength: '10000000' })).toBe(
      'page=1&page_size=100&min_length=10000000&type=DEL%2C+DUP&prioritize=true',
    );
    expect(query({ length: '5000' })).toBe('page=1&page_size=100&length=5000&prioritize=true');
  });

  it('asks for the SVs over an exon only when the filter is ticked', () => {
    expect(query({ exonic_only: 'true' })).toBe('page=1&page_size=100&exonic_only=true&prioritize=true');
    expect(query({ exonic_only: '' })).toBe('page=1&page_size=100&prioritize=true');
  });

  it('sends the most other families in CoGA that may carry an SV', () => {
    expect(query({ max_other_families: '1' })).toBe('page=1&page_size=100&max_other_families=1&prioritize=true');
    expect(query({ max_other_families: '0' })).toBe('page=1&page_size=100&max_other_families=0&prioritize=true');
    expect(query({ keep_known_cnvs: 'true' })).toBe('page=1&page_size=100&keep_known_cnvs=true&prioritize=true');
  });

  // The ranking's order: sent for a prioritised search ranked by the variant score only.
  it('sends the ranking order of a prioritised search only', () => {
    expect(query({ rank_by: 'variant_score' })).toBe('page=1&page_size=100&prioritize=true&rank_by=variant_score');
    expect(query({ rank_by: '' })).toBe('page=1&page_size=100&prioritize=true');
    expect(query({ prioritize: '', rank_by: 'variant_score' })).toBe('page=1&page_size=100&prioritize=false');
  });
});

it.each([
  ['?prioritize=true&rank_by=variant_score', 'variant_score'],
  ['?prioritize=true&rank_by=anything', ''],
])('reads the ranking order of a link %s', async (search, rankBy) => {
  const { result } = renderHook(() =>
    useStructuralVariantSearchState({
      family,
      locationSearch: search,
      navigate: () => {},
      mendeliomePanelId: 'mendel-1',
      panelsLoaded: true,
    }),
  );
  await waitFor(() => expect(result.current.filters.prioritize).toBe('true'));
  expect(result.current.filters.rank_by).toBe(rankBy);
});

// Prioritization is on by default, so the link of a search without it says so and is read back.
it('keeps phenotype prioritization off after a search applied without it', async () => {
  let search = '?gene=BRCA1';
  const navigate = vi.fn((to: { search: string }) => {
    search = `?${to.search}`;
  });
  const { result, rerender } = renderHook(() =>
    useStructuralVariantSearchState({ family, locationSearch: search, navigate: navigate as never, panelsLoaded: true }),
  );
  await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
  expect(result.current.filters.prioritize).toBe('true');

  act(() => result.current.setDraftFilterValue('prioritize', ''));
  act(() => result.current.handleSearch({ preventDefault: () => {} } as never));
  expect(navigate).toHaveBeenCalledTimes(1);
  rerender();

  await waitFor(() => expect(new URLSearchParams(result.current.requestQueryString).get('gene')).toBe('BRCA1'));
  expect(result.current.filters.prioritize).toBe('');
  expect(result.current.draftFilters.prioritize).toBe('');
  expect(new URLSearchParams(result.current.requestQueryString).get('prioritize')).toBe('false');
});

describe('SV preset payload and phenotype prioritisation', () => {
  it.each([
    ['off', ''],
    ['on', 'true'],
  ])('a preset saved with prioritisation %s loads it %s', (_label, prioritize) => {
    const saved = serializeStructuralPresetFilters({
      ...createEmptyStructuralFilters(),
      prioritize,
    });
    expect(saved.prioritize).toBe(prioritize);
    expect(deserializeStructuralPresetFilters(saved).prioritize).toBe(prioritize);
  });
});
