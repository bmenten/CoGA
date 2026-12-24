// The requests and URLs the small-variant and SV search states produce, pinned by snapshot for a
// matrix of form states: every filter set through a link, each inheritance mode, each built-in
// preset, a family and a global saved preset, PASS-only on and off, the chips removed one by one,
// sort, page, analysis, reset and a preset loaded again. What a filter sends decides which variants
// an analyst sees, so a refactor of the search state must leave every line of the snapshot as it
// is. The URL each step navigates to is fed back as the location, as the router does, so every
// step also reads its own URL back. Synthetic IDs only.
import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { familyMember } from '../../../test/familyMember';
import {
  useSmallVariantSearchState,
} from '../smallVariantSearch';
import type {
  SmallFilterState,
  SmallPreset,
  SmallVariantFamily,
  SmallVariantFilterPreset,
} from '../smallVariantTypes';
import {
  SMALL_VARIANT_INHERITANCE_MODES,
} from '../smallVariantInheritance';
import {
  ALL_GT_GROUPS,
  buildSmallVariantQueryParams,
  createEmptySmallFilters,
} from '../smallVariantFilterState';
import {
  BUILT_IN_SMALL_PRESETS,
  NIPT_BUILT_IN_PRESETS,
  serializePresetFilters,
} from '../smallVariantPresets';
import {
  STRUCTURAL_ALL_GT_GROUPS,
  buildStructuralVariantQueryParams,
  createEmptyStructuralFilters,
  serializeStructuralPresetFilters,
  useStructuralVariantSearchState,
  type StructuralFilterState,
  type StructuralPreset,
  type StructuralVariantFilterPreset,
} from '../structuralVariantSearch';
import { logUiEvent } from '../../../lib/telemetry';

vi.mock('../../../lib/telemetry', () => ({ logUiEvent: vi.fn() }));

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

const MEMBERS = [
  familyMember({ sample_id: 'PROBAND', role: 'proband', affected: true, sex: 'female' }),
  familyMember({ sample_id: 'PROBAND_LIVER', role: 'relative', affected: false, sex: 'female', clinical_status: 'unknown' }),
  familyMember({ sample_id: 'MOTHER', role: 'mother', affected: false, sex: 'female' }),
  familyMember({ sample_id: 'FATHER1', role: 'father', affected: false, sex: 'male' }),
];

// Two analyses with variants of their own: the URL names the one read.
const ANALYSES_METADATA = {
  analyses: ['short_read_wgs', 'long_read_wgs'],
  package_imports: {
    short_read_wgs: {
      registered_at: '2026-01-01T00:00:00Z',
      sources: { small_variants: ['a.vcf.gz'], structural_variants: ['a.sv.vcf.gz'] },
    },
    long_read_wgs: {
      registered_at: '2026-02-01T00:00:00Z',
      sources: { small_variants: ['b.vcf.gz'], structural_variants: ['b.sv.vcf.gz'] },
    },
  },
};

const FAMILY = {
  members: MEMBERS,
  relationships: [same('PROBAND', 'PROBAND_LIVER')],
  projects: [],
  metadata: {},
} as never as SmallVariantFamily;
const FAMILY_WITH_ANALYSES = { ...FAMILY, metadata: ANALYSES_METADATA } as never as SmallVariantFamily;

/** Only the filters that are set: the keys are fixed, so nothing is lost. */
const setOnly = (filters: object) =>
  Object.fromEntries(Object.entries(filters).filter(([, value]) => value !== '' && value !== undefined));

/**
 * A per-sample filter map with each sample's defaults left out: every genotype (`ALL`), empty
 * thresholds and no person scope. The genotypes keep their order.
 */
const samplesSet = (sampleFilters: Record<string, object>, allGenotypes: readonly string[]) =>
  Object.fromEntries(
    Object.entries(sampleFilters).map(([sample, filter]) => [
      sample,
      Object.fromEntries(
        Object.entries(filter as Record<string, unknown>)
          .filter(([key, value]) => value !== '' && value !== false && !(key === 'gt' && sameList(value, allGenotypes)))
          .map(([key, value]) => [key, key === 'gt' ? (value as string[]).join('|') : value]),
      ),
    ]),
  );
const sameList = (value: unknown, list: readonly string[]) =>
  Array.isArray(value) && value.length === list.length && value.every((entry, index) => entry === list[index]);

type Navigate = (to: { search: string }) => void;

/**
 * A search state hook under a router stand-in: each navigation becomes the next location,
 * read back by the hook as a page reload or link would be.
 */
const harness = <R,>(
  useState: (args: { locationSearch: string; navigate: Navigate }) => R,
  snapshotOf: (state: R) => Record<string, unknown>,
  initialSearch: string,
) => {
  const navigations: string[] = [];
  let search = initialSearch;
  const navigate: Navigate = (to) => {
    navigations.push(to.search);
    search = to.search ? (to.search.startsWith('?') ? to.search : `?${to.search}`) : '';
  };
  const hook = renderHook(({ locationSearch }) => useState({ locationSearch, navigate }), {
    initialProps: { locationSearch: search },
  });
  const trace: Record<string, unknown>[] = [];
  // One line a field, so the snapshot stays a readable list of steps.
  const record = (label: string) => {
    const fields = {
      navigated: navigations.splice(0),
      location: search,
      ui_events: vi.mocked(logUiEvent).mock.calls.splice(0).map(([event]) => event),
      ...snapshotOf(hook.result.current),
    };
    trace.push({
      step: label,
      ...Object.fromEntries(Object.entries(fields).map(([key, value]) => [key, JSON.stringify(value)])),
    });
  };
  record('open');
  const step = (label: string, run: (state: R) => void) => {
    act(() => run(hook.result.current));
    // The router hands the hook the URL it navigated to.
    hook.rerender({ locationSearch: search });
    record(label);
  };
  return { hook, step, trace, current: () => hook.result.current };
};

const submit = { preventDefault: () => {} } as never;

// ---------------------------------------------------------------- small variants

// Every filter of the small-variant form, set.
const EVERY_SMALL_FILTER: SmallFilterState = {
  ...createEmptySmallFilters(),
  locus: '',
  chr: '7',
  start: '117000000',
  end: '117400000',
  intervals: 'chr1:100-200',
  inheritance: 'compound_het',
  expanded_carrier_screening: 'true',
  prioritize: 'true',
  rank_by: 'variant_score',
  require_sv_second_hit: 'true',
  ps: '3',
  type: 'SNV',
  source: 'deepvariant',
  gene: 'GENE1',
  transcript: 'ENST00000000001',
  impact: 'HIGH,MODERATE',
  effect: 'missense_variant,stop_gained',
  clinvar: 'Pathogenic,Likely pathogenic',
  exclude_clinvar: 'Benign',
  clinvar_pathogenic_override: '',
  exclude_review_tags: 'artefact',
  exclude_gene: 'GENE2',
  exclude_intervals: 'chr2:1-50',
  rsid: 'rs1',
  hgvsc: 'c.1A>G',
  hgvsp: 'p.Met1?',
  canonical_only: 'true',
  mane_only: 'true',
  lof_only: 'true',
  max_gnomad_af: '0.01',
  max_gnomad_exomes_af: '0.02',
  max_gnomad_genomes_af: '0.03',
  max_gnomad_popmax_af: '0.04',
  max_topmed_af: '0.05',
  max_gnomad_ac: '10',
  max_gnomad_hom_count: '1',
  max_gnomad_hemi_count: '2',
  max_callset_families: '1',
  min_cadd: '20',
  min_revel: '0.5',
  min_spliceai: '0.2',
  keep_spliceai: '0.3',
  sift: 'deleterious',
  polyphen: 'probably_damaging',
  panel_id: 'panel-1',
  pass_only: 'true',
  classification: 'Pathogenic,VUS',
  review_tags: 'candidate,acmg_class_5',
  has_notes: 'true',
  category: '1,3',
  min_confidence: 'medium',
  include_not_inherited: 'true',
  de_novo_priority: 'high',
  max_unexplained_recurrence: '2',
};

const EVERY_SMALL_SAMPLE_FILTER = {
  PROBAND: { gt: ['0/1', '0|1', '1|0'], qual: '20', dp: '10', af: '0.2', ad_alt: '3', person: true },
  PROBAND_LIVER: { gt: ['0/0', '0/1', '0|1', '1|0', '1/1', '1|1'], qual: '', dp: '', af: '', ad_alt: '', person: false },
  MOTHER: { gt: ['0/0', '0|0'], qual: '30', dp: '', af: '', ad_alt: '', person: false },
  FATHER1: { gt: ['0/0', '0|0'], qual: '', dp: '15', af: '', ad_alt: '', person: false },
};

const smallSnapshot = (state: ReturnType<typeof useSmallVariantSearchState>) => ({
  request: state.requestQueryString,
  filters: setOnly(state.filters),
  draft: setOnly(state.draftFilters),
  sample_filters: samplesSet(state.sampleFilters, ALL_GT_GROUPS),
  sample_draft: samplesSet(state.sampleDraftFilters, ALL_GT_GROUPS),
  page: state.page,
  sort: state.sort,
  analysis: state.analysis,
  active_filter_count: state.activeFilterCount,
  chips: state.activeFilterChips.map((chip) => chip.label),
  location_problems: state.draftLocationProblems,
  search_ready: state.searchReady,
});

const smallHarness = (
  initialSearch: string,
  options: { family?: SmallVariantFamily; freshOpenPreset?: SmallPreset | null; resolvedProjectId?: string } = {},
) =>
  harness(
    ({ locationSearch, navigate }) =>
      useSmallVariantSearchState({
        family: options.family ?? FAMILY,
        locationSearch,
        navigate: navigate as never,
        resolvedProjectId: options.resolvedProjectId,
        openingPanelId: 'mendeliome-1',
        carrierScreeningPanelId: 'carrier-1',
        panelsLoaded: true,
        ...('freshOpenPreset' in options ? { freshOpenPreset: options.freshOpenPreset } : {}),
      }),
    smallSnapshot,
    initialSearch,
  );

const EVERY_SMALL_LINK = `?${buildSmallVariantQueryParams(EVERY_SMALL_FILTER, EVERY_SMALL_SAMPLE_FILTER, 3, 'project-1').toString()}`;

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
      max_gnomad_af: '0.001',
      pass_only: scope === 'family' ? 'true' : '',
      panel_id: 'panel-2',
    }),
    sample_filters: { MOTHER: { gt: ['0/0', '0|0'], qual: '25' } },
    sample_templates: {
      'status:affected': { gt: ['0/1', '0|1', '1|0'], dp: '8' },
      'role:father': { gt: ['0/0', '0|0', '0/1', '0|1', '1|0'] },
    },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }) as never;

beforeEach(() => {
  vi.mocked(logUiEvent).mockClear();
});

describe('small-variant search state: requests and URLs', () => {
  it.each([
    ['no search', ''],
    ['the project and a page only', '?project_id=project-1&page=2'],
    ['a sort only', '?sort=position&order=desc'],
  ])('opens on the default preset with %s', (_label, search) => {
    const { trace } = smallHarness(search);
    expect(trace).toMatchSnapshot();
  });

  it.each([
    ['the NIPT de novo preset', 'nipt_de_novo' as SmallPreset],
    ['no preset', null],
  ])('opens with %s', (_label, preset) => {
    const { trace } = smallHarness('', { freshOpenPreset: preset });
    expect(trace).toMatchSnapshot();
  });

  it('reads every filter from a link and applies it unchanged', () => {
    const { step, trace } = smallHarness(EVERY_SMALL_LINK, { resolvedProjectId: 'project-1' });
    step('apply', (state) => state.handleApply(submit));
    step('page 2', (state) => state.goToPage(2));
    step('sort by position', (state) => state.sortBy('position'));
    step('sort by position again', (state) => state.sortBy('position'));
    expect(trace).toMatchSnapshot();
  });

  it('removes the chips one at a time', () => {
    const { step, trace, current } = smallHarness(EVERY_SMALL_LINK);
    let guard = 0;
    while (current().activeFilterChips.length && guard < 80) {
      const chip = current().activeFilterChips[0];
      step(`remove ${chip.id}`, (state) => state.removeActiveFilterChip(chip));
      guard += 1;
    }
    // Each removal as the URL and the request it makes; the whole state is pinned above.
    expect(trace.map(({ step, navigated, request }) => ({ step, navigated, request }))).toMatchSnapshot();
  });

  it.each(['', ...SMALL_VARIANT_INHERITANCE_MODES])('applies the inheritance mode "%s"', (mode) => {
    const { step, trace } = smallHarness('?gene=GENE1');
    step('set inheritance', (state) => state.setDraftFilterValue('inheritance', mode));
    step('apply', (state) => state.handleApply(submit));
    expect(trace).toMatchSnapshot();
  });

  it.each([...BUILT_IN_SMALL_PRESETS, ...NIPT_BUILT_IN_PRESETS].map((preset) => preset.value))(
    'applies the built-in preset %s',
    (preset) => {
      const { step, trace } = smallHarness('?gene=GENE1', { resolvedProjectId: 'project-1' });
      step('load preset', (state) => state.applyPreset(preset));
      step('apply', (state) => state.handleApply(submit));
      expect(trace).toMatchSnapshot();
    },
  );

  it.each(['family', 'global'] as const)('applies a %s saved preset, and loads it again after a change', (scope) => {
    const { step, trace, current } = smallHarness('?gene=GENE1');
    step('load preset', (state) => state.applySavedPreset(savedSmallPreset(scope)));
    const loaded = { draft: current().draftFilters, sample: current().sampleDraftFilters };
    step('apply', (state) => state.handleApply(submit));
    step('change a filter', (state) => state.setDraftFilterValue('min_cadd', '25'));
    step('change a sample', (state) => state.handleSampleFieldChange('PROBAND', 'qual', '50'));
    step('load preset again', (state) => state.applySavedPreset(savedSmallPreset(scope)));
    expect(current().draftFilters).toEqual(loaded.draft);
    expect(current().sampleDraftFilters).toEqual(loaded.sample);
    expect(trace).toMatchSnapshot();
  });

  it('loads a built-in preset again to the same draft', () => {
    const { step, current } = smallHarness('?gene=GENE1');
    step('load preset', (state) => state.applyPreset('dominant_strict'));
    const loaded = { draft: current().draftFilters, sample: current().sampleDraftFilters };
    step('change', (state) => state.toggleDraftFilterListValue('impact', 'LOW'));
    step('gt', (state) => state.handleGtToggle('MOTHER', 'het-group', true));
    step('load preset again', (state) => state.applyPreset('dominant_strict'));
    expect(current().draftFilters).toEqual(loaded.draft);
    expect(current().sampleDraftFilters).toEqual(loaded.sample);
  });

  it.each([
    ['on', 'true'],
    ['off', ''],
  ])('applies PASS-only %s', (_label, value) => {
    const { step, trace } = smallHarness('?gene=GENE1&pass_only=true');
    step('pass only', (state) => state.setDraftFilterValue('pass_only', value));
    step('apply', (state) => state.handleApply(submit));
    expect(trace).toMatchSnapshot();
  });

  it('applies the per-sample filters, list toggles and the person scope', () => {
    const { step, trace } = smallHarness('?gene=GENE1');
    step('gt off', (state) => state.handleGtToggle('PROBAND', 'ref-group', false));
    step('gt hom off', (state) => state.handleGtToggle('PROBAND', 'hom-group', false));
    step('gt on', (state) => state.handleGtToggle('MOTHER', 'hom-group', false));
    step('field', (state) => state.handleSampleFieldChange('FATHER1', 'af', '0.3'));
    step('person', (state) => state.handlePersonScopeChange('PROBAND', true));
    step('impact', (state) => state.toggleDraftFilterListValue('impact', 'HIGH'));
    step('impact again', (state) => state.toggleDraftFilterListValue('impact', 'MODERATE'));
    step('impact off', (state) => state.toggleDraftFilterListValue('impact', 'HIGH'));
    step('apply', (state) => state.handleApply(submit));
    expect(trace).toMatchSnapshot();
  });

  it('names an unreadable location instead of searching it', () => {
    const { step, trace } = smallHarness('?gene=GENE1');
    step('bad locus', (state) => state.setDraftFilterValue('locus', 'chr1:abc'));
    step('apply', (state) => state.handleApply(submit));
    step('good locus', (state) => state.setDraftFilterValue('locus', 'chr1:100-200'));
    step('apply', (state) => state.handleApply(submit));
    expect(trace).toMatchSnapshot();
  });

  it.each([
    ['without a project or analysis', '?gene=GENE1', FAMILY, undefined],
    ['with a project', '?gene=GENE1&project_id=project-1', FAMILY, undefined],
    ['with an analysis', '?gene=GENE1&analysis=short_read_wgs', FAMILY_WITH_ANALYSES, undefined],
    ['with a resolved project', '?gene=GENE1', FAMILY, 'project-9'],
  ])('resets %s', (_label, search, family, resolvedProjectId) => {
    const { step, trace } = smallHarness(search, { family, resolvedProjectId });
    step('change', (state) => state.setDraftFilterValue('min_cadd', '25'));
    step('reset', (state) => state.handleReset());
    expect(trace).toMatchSnapshot();
  });

  it('reads another analysis with the same filters, and runs a quick search', () => {
    const { step, trace } = smallHarness('?gene=GENE1&page=3', { family: FAMILY_WITH_ANALYSES });
    step('select analysis', (state) => state.selectAnalysis('short_read_wgs'));
    step('run search', (state) => state.runSearch({ ...createEmptySmallFilters(), review_tags: 'reported' }));
    expect(trace).toMatchSnapshot();
  });
});

// ---------------------------------------------------------------- structural variants

const EVERY_SV_FILTER: StructuralFilterState = {
  ...createEmptyStructuralFilters(),
  locus: 'chr7:117000000-117400000',
  length: '5000',
  minLength: '1000',
  type: 'DEL,DUP',
  source: 'sniffles',
  remote_chr: '9',
  remote_start: '1000',
  panel_id: 'panel-1',
  exonic_only: 'true',
  inheritance: 'de_novo',
  phenotype: 'seizures',
  hpo: 'HP:0001250',
  moi: 'AD',
  gencc_support: 'definitive',
  region_flags: 'CDS, Segdup',
  max_control_af: '0.01',
  max_population_af: '0.02',
  min_pli: '0.9',
  max_other_families: '3',
  keep_known_cnvs: 'true',
  classification: 'Pathogenic,VUS',
  review_tags: 'candidate',
  exclude_review_tags: 'artefact',
  has_notes: 'true',
  prioritize: '',
  rank_by: '',
};

const EVERY_SV_SAMPLE_FILTER = {
  PROBAND: { gt: ['0/1', '0|1', '1|0'], qual: '20', read_support: '5', filter: 'PASS' },
  PROBAND_LIVER: { gt: ['0/0', '0|0', '0/1', '0|1', '1|0', '1/1', '1|1'], qual: '', read_support: '', filter: '' },
  MOTHER: { gt: ['0/0', '0|0'], qual: '', read_support: '3', filter: '' },
  FATHER1: { gt: ['0/0', '0|0'], qual: '10', read_support: '', filter: 'PASS' },
};

const svSnapshot = (state: ReturnType<typeof useStructuralVariantSearchState>) => ({
  request: state.requestQueryString,
  link: state.linkSearch,
  filters: setOnly(state.filters),
  draft: setOnly(state.draftFilters),
  sample_filters: samplesSet(state.sampleFilters, STRUCTURAL_ALL_GT_GROUPS),
  sample_draft: samplesSet(state.sampleDraftFilters, STRUCTURAL_ALL_GT_GROUPS),
  page: state.page,
  sort: state.sort,
  analysis: state.analysis,
  active_filter_count: state.activeFilterCount,
  chips: state.activeFilterChips.map((chip) => chip.label),
  location_problem: state.draftLocationProblem,
});

const svHarness = (initialSearch: string, family: SmallVariantFamily = FAMILY) =>
  harness(
    ({ locationSearch, navigate }) =>
      useStructuralVariantSearchState({
        family: family as never,
        locationSearch,
        navigate: navigate as never,
        openingPanelId: 'mendeliome-1',
        mendeliomePanelId: 'mendeliome-1',
        panelsLoaded: true,
      }),
    svSnapshot,
    initialSearch,
  );

const EVERY_SV_LINK = `?${buildStructuralVariantQueryParams(EVERY_SV_FILTER, EVERY_SV_SAMPLE_FILTER, 3, false).toString()}&project_id=project-1`;

const savedSvPreset = (scope: 'family' | 'global'): StructuralVariantFilterPreset =>
  ({
    id: `sv-preset-${scope}`,
    owner: 'analyst',
    name: `A ${scope} SV preset`,
    description: null,
    scope,
    family_id: scope === 'family' ? 'FAMILY1' : null,
    filters: serializeStructuralPresetFilters({
      ...createEmptyStructuralFilters(),
      type: 'DEL',
      max_population_af: '0.005',
      region_flags: 'CDS',
    }),
    sample_filters: { PROBAND: { gt: ['0/1', '0|1', '1|0'], filter: scope === 'family' ? 'PASS' : '' } },
    sample_templates: { PROBAND: 'proband', MOTHER: 'mother' },
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  }) as never;

describe('structural-variant search state: requests and URLs', () => {
  it.each([
    ['no search', ''],
    ['the project and a page only', '?project_id=project-1&page=2'],
    ['a sort only', '?sort=length&order=desc'],
  ])('opens on the default view with %s', (_label, search) => {
    const { trace } = svHarness(search);
    expect(trace).toMatchSnapshot();
  });

  it('reads every filter from a link and applies it unchanged', () => {
    const { step, trace } = svHarness(EVERY_SV_LINK);
    step('apply', (state) => state.handleSearch(submit));
    step('page 2', (state) => state.goToPage(2));
    step('sort by length', (state) => state.sortBy('length'));
    step('sort by length again', (state) => state.sortBy('length'));
    expect(trace).toMatchSnapshot();
  });

  it('reads a link with a gene, a region and prioritisation', () => {
    const { step, trace } = svHarness('?gene=GENE1&chr=1&start=10&end=20&prioritize=false&rank_by=variant_score');
    step('prioritize', (state) => state.setDraftFilterValue('prioritize', 'true'));
    step('rank by', (state) => state.setDraftFilterValue('rank_by', 'variant_score'));
    step('apply', (state) => state.handleSearch(submit));
    expect(trace).toMatchSnapshot();
  });

  it('removes the chips one at a time', () => {
    const { step, trace, current } = svHarness(EVERY_SV_LINK);
    let guard = 0;
    while (current().activeFilterChips.length && guard < 80) {
      const chip = current().activeFilterChips[0];
      step(`remove ${chip.id}`, (state) => state.removeActiveFilterChip(chip));
      guard += 1;
    }
    // Each removal as the URL and the request it makes; the whole state is pinned above.
    expect(trace.map(({ step, navigated, request }) => ({ step, navigated, request }))).toMatchSnapshot();
  });

  it.each(['', 'de_novo', 'maternal', 'paternal', 'inherited', 'no_parent_call'])('applies the inheritance "%s"', (mode) => {
    const { step, trace } = svHarness('?gene=GENE1');
    step('set inheritance', (state) => state.setDraftFilterValue('inheritance', mode));
    step('apply', (state) => state.handleSearch(submit));
    expect(trace).toMatchSnapshot();
  });

  it.each(['mendeliome', 'dominant', 'recessive', 'any_affected'] as StructuralPreset[])(
    'applies the built-in preset %s, and loads it again after a change',
    (preset) => {
      const { step, trace, current } = svHarness('?gene=GENE1');
      step('load preset', (state) => state.applyPreset(preset));
      const loaded = { draft: current().draftFilters, sample: current().sampleDraftFilters };
      step('apply', (state) => state.handleSearch(submit));
      // An SV preset sets its own fields over the draft and keeps the rest (a small-variant
      // preset replaces the draft): a field it sets comes back, the others stay.
      step('change a field the preset sets', (state) => state.setDraftFilterValue('max_population_af', '0.5'));
      step('change a sample', (state) => state.handleGtToggle('PROBAND', 'ref-group', true));
      step('load preset again', (state) => state.applyPreset(preset));
      expect(current().draftFilters).toEqual(loaded.draft);
      expect(current().sampleDraftFilters).toEqual(loaded.sample);
      expect(trace).toMatchSnapshot();
    },
  );

  it.each(['family', 'global'] as const)('applies a %s saved preset, and loads it again after a change', (scope) => {
    const { step, trace, current } = svHarness('?gene=GENE1');
    step('load preset', (state) => state.applySavedPreset(savedSvPreset(scope)));
    const loaded = { draft: current().draftFilters, sample: current().sampleDraftFilters };
    step('apply', (state) => state.handleSearch(submit));
    step('change', (state) => state.handleSampleFieldChange('MOTHER', 'qual', '40'));
    step('load preset again', (state) => state.applySavedPreset(savedSvPreset(scope)));
    expect(current().draftFilters).toEqual(loaded.draft);
    expect(current().sampleDraftFilters).toEqual(loaded.sample);
    expect(trace).toMatchSnapshot();
  });

  it.each([
    ['on', 'PASS'],
    ['off', ''],
  ])('applies a per-sample PASS filter %s', (_label, value) => {
    const { step, trace } = svHarness('?gene=GENE1');
    step('filter', (state) => state.handleSampleFieldChange('PROBAND', 'filter', value));
    step('apply', (state) => state.handleSearch(submit));
    expect(trace).toMatchSnapshot();
  });

  it('applies the genotype toggles and list toggles', () => {
    const { step, trace } = svHarness('?gene=GENE1');
    step('gt ref off', (state) => state.handleGtToggle('PROBAND', 'ref-group', false));
    step('gt het off', (state) => state.handleGtToggle('MOTHER', 'het-group', false));
    step('gt hom off', (state) => state.handleGtToggle('MOTHER', 'hom-group', false));
    step('gt hom on', (state) => state.handleGtToggle('MOTHER', 'hom-group', true));
    step('region flag', (state) => state.toggleDraftFilterListValue('region_flags', 'CDS'));
    step('region flag 2', (state) => state.toggleDraftFilterListValue('region_flags', 'Gap'));
    step('class', (state) => state.toggleDraftFilterListValue('classification', 'Pathogenic'));
    step('apply', (state) => state.handleSearch(submit));
    expect(trace).toMatchSnapshot();
  });

  it('names an unreadable location instead of searching it', () => {
    const { step, trace } = svHarness('?gene=GENE1');
    step('bad locus', (state) => state.setDraftFilterValue('locus', 'chr1:abc'));
    step('apply', (state) => state.handleSearch(submit));
    step('good locus', (state) => state.setDraftFilterValue('locus', 'chr1:100-200'));
    step('apply', (state) => state.handleSearch(submit));
    expect(trace).toMatchSnapshot();
  });

  it.each([
    ['without an analysis', '?gene=GENE1&project_id=project-1', FAMILY],
    ['with an analysis', '?gene=GENE1&analysis=short_read_wgs', FAMILY_WITH_ANALYSES],
  ])('resets %s', (_label, search, family) => {
    const { step, trace } = svHarness(search, family);
    step('change', (state) => state.setDraftFilterValue('min_pli', '0.5'));
    step('reset', (state) => state.handleReset());
    expect(trace).toMatchSnapshot();
  });

  it('reads another analysis with the same filters', () => {
    const { step, trace } = svHarness('?gene=GENE1&page=3', FAMILY_WITH_ANALYSES);
    step('select analysis', (state) => state.selectAnalysis('short_read_wgs'));
    step('page', (state) => state.goToPage(2));
    expect(trace).toMatchSnapshot();
  });

  it('re-applies fresh-open defaults on Back navigation while keeping explicit Reset cleared', () => {
    const { hook, step, current } = smallHarness('');
    // Fresh open loads the default Mendeliome panel.
    expect(current().filters.panel_id).toBe('mendeliome-1');
    // Apply an explicit filter.
    step('filter by gene', (state) => {
      state.setDraftFilterValue('gene', 'BRCA1');
    });
    step('apply', (state) => state.handleApply(submit));
    expect(current().filters.gene).toBe('BRCA1');

    // Simulating browser Back to the fresh-open URL restores fresh-open defaults.
    hook.rerender({ locationSearch: '' });
    expect(current().filters.gene).toBe('');
    expect(current().filters.panel_id).toBe('mendeliome-1');

    // Simulating explicit Reset clears filters and stays cleared at the fresh-open URL.
    step('reset', (state) => state.handleReset());
    expect(current().filters.panel_id).toBe('');
    hook.rerender({ locationSearch: '' });
    expect(current().filters.panel_id).toBe('');
  });
});
