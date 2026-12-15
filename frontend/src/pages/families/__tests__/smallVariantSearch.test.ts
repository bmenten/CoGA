import { familyMember } from '../../../test/familyMember';
import { act, renderHook, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ACMG_CLASS_LABELS } from '../../../lib/acmg';
import { CNV_CLASS_LABELS } from '../../../lib/cnvAcmg';
import {
  useSmallVariantSearchState,
} from '../smallVariantSearch';
import type {
  FamilyMember,
  SmallFilterState,
  SmallPreset,
  SmallVariantFilterPreset,
  SmallVariantSampleFilter,
  SmallVariantTagDefinition,
} from '../smallVariantTypes';
import {
  ACMG_CLASSIFICATION_TAGS,
  ACMG_VUS_TIER_TAGS,
  addableTagDefinitions,
  heldTagOptions,
  normalizeReviewClassification,
  tagDefinitionLabel,
} from '../smallVariantTags';
import {
  inheritanceLeavesVariantsOut,
} from '../smallVariantInheritance';
import {
  ALL_GT_GROUPS,
  HET_GT_GROUP,
  buildSmallVariantQueryParams,
  createEmptySmallFilters,
  hasLocationProblems,
  smallVariantLocationProblems,
} from '../smallVariantFilterState';
import {
  buildActiveFilterChips,
  describeUnappliedFilters,
  niptAppliesFilterChip,
  smallVariantAppliesFilterChip,
  smallVariantListFilters,
} from '../smallVariantFilterChips';
import {
  buildPresetPayload,
  deserializePresetFilters,
  resolveCarrierScreeningCoupleMembers,
  resolveSampleFiltersFromPreset,
  serializePresetFilters,
} from '../smallVariantPresets';
import { isFreshOpenSearch } from '../useDraftFilterSearch';
import { tagDefinition } from '../../../test/tagDefinitions';
import reviewClassCases from './fixtures/review-class-cases.json';

const members: FamilyMember[] = [
  familyMember({ sample_id: 'S1', role: 'proband', affected: true, sex: 'male' }),
  familyMember({ sample_id: 'S2', role: 'mother', affected: false, sex: 'female' }),
];

const defaultSampleFilter = (): SmallVariantSampleFilter => ({
  gt: [...ALL_GT_GROUPS],
  qual: '',
  dp: '',
  af: '',
  ad_alt: '',
  person: false,
});

describe('the couple of a carrier screen', () => {
  const member = (sample_id: string, role = 'relative') => ({ sample_id, role }) as unknown as FamilyMember;
  const same = (a: string, b: string) => ({
    id: `same-${a}-${b}`,
    relationship_type: 'same_individual' as const,
    sample_id_a: a,
    sample_id_b: b,
    role_a: null,
    role_b: null,
    source: 'manual',
    metadata: {},
  });

  it('reads two samples of one person as one person, never a couple', () => {
    const members = [member('A', 'proband'), member('A2')];
    expect(resolveCarrierScreeningCoupleMembers(members)?.right.sample_id).toBe('A2');
    expect(resolveCarrierScreeningCoupleMembers(members, [same('A2', 'A')])).toBeNull();
  });

  it('takes a couple with a partner sampled twice as the couple', () => {
    const members = [member('A'), member('A2'), member('B')];
    expect(resolveCarrierScreeningCoupleMembers(members)).toBeNull();
    const couple = resolveCarrierScreeningCoupleMembers(members, [same('A', 'A2')]);
    expect([couple?.left.sample_id, couple?.right.sample_id]).toEqual(['A', 'B']);
  });
});

describe('smallVariantSearch preset helpers', () => {
  it('builds a compact preset payload without default sample filters', () => {
    const sampleFilters = {
      S1: {
        gt: [...HET_GT_GROUP],
        qual: '20',
        dp: '10',
        af: '0.2',
        ad_alt: '4',
        person: false,
      },
      S2: defaultSampleFilter(),
    };

    const payload = buildPresetPayload({
      filters: {
        locus: '',
        chr: '',
        start: '',
        end: '',
        intervals: '',
        inheritance: '',
        prioritize: '',
        rank_by: '',
        require_sv_second_hit: '',
        expanded_carrier_screening: '',
        ps: '',
        type: '',
        source: '',
        gene: '',
        transcript: '',
        impact: 'HIGH',
        effect: '',
        clinvar: '',
        exclude_clinvar: '',
        clinvar_pathogenic_override: '',
        exclude_review_tags: '',
        exclude_gene: '',
        exclude_intervals: '',
        rsid: '',
        hgvsc: '',
        hgvsp: '',
        canonical_only: '',
        mane_only: '',
        lof_only: '',
        max_gnomad_af: '',
        max_gnomad_exomes_af: '',
        max_gnomad_genomes_af: '',
        max_gnomad_popmax_af: '',
        max_topmed_af: '',
        max_gnomad_ac: '',
        max_gnomad_hom_count: '',
        max_gnomad_hemi_count: '',
        max_callset_families: '',
        min_cadd: '',
        min_revel: '',
        min_spliceai: '',
        sift: '',
        polyphen: '',
        panel_id: '',
        pass_only: '',
        classification: '',
        review_tags: '',
        has_notes: '',
        category: '',
        min_confidence: '',
        include_not_inherited: '',
        de_novo_priority: '',
        max_unexplained_recurrence: '',
      },
      members,
      sampleFilters,
    });

    expect(payload.sample_filters).toEqual({
      S1: {
        gt: [...HET_GT_GROUP],
        qual: '20',
        dp: '10',
        af: '0.2',
        ad_alt: '4',
        person: false,
      },
    });
    expect(payload.sample_templates).toEqual({
      'role:proband': {
        gt: [...HET_GT_GROUP],
        qual: '20',
        dp: '10',
        af: '0.2',
        ad_alt: '4',
        person: false,
      },
      'status:affected': {
        gt: [...HET_GT_GROUP],
        qual: '20',
        dp: '10',
        af: '0.2',
        ad_alt: '4',
        person: false,
      },
      proband: {
        gt: [...HET_GT_GROUP],
        qual: '20',
        dp: '10',
        af: '0.2',
        ad_alt: '4',
        person: false,
      },
    });
  });

  it('merges shared, role, status, and exact preset sample filters in order', () => {
    const preset: SmallVariantFilterPreset = {
      id: 'preset-1',
      owner: 'reviewer',
      name: 'Layered preset',
      description: null,
      filters: {},
      sample_filters: {
        S1: {
          af: '0.25',
        },
      },
      sample_templates: {
        all: {
          qual: '15',
        },
        'status:affected': {
          dp: '8',
        },
        'role:proband': {
          gt: [...HET_GT_GROUP],
        },
      },
      created_at: '2026-04-15T09:00:00Z',
      updated_at: '2026-04-15T09:00:00Z',
    };

    expect(resolveSampleFiltersFromPreset(preset, members, [])).toEqual({
      S1: {
        gt: [...HET_GT_GROUP],
        qual: '15',
        dp: '8',
        af: '0.25',
        ad_alt: '',
        person: false,
      },
      S2: {
        gt: [...ALL_GT_GROUPS],
        qual: '15',
        dp: '',
        af: '',
        ad_alt: '',
        person: false,
      },
    });
  });

  it('serializes the explicit inheritance mode into the query string', () => {
    const filters = createEmptySmallFilters();
    filters.inheritance = 'compound_het';
    const params = buildSmallVariantQueryParams(
      filters,
      {
        S1: defaultSampleFilter(),
        S2: defaultSampleFilter(),
      },
      1,
    );

    expect(params.get('inheritance')).toBe('compound_het');
  });

  it('reads every inheritance mode as leaving variants out, but the grouped view', () => {
    // The grouped view keeps what All keeps, so the members-without-calls warning, which is
    // about variants a filter leaves out or cannot, is not raised for it.
    expect(inheritanceLeavesVariantsOut('')).toBe(false);
    expect(inheritanceLeavesVariantsOut('all_compound_het_grouped')).toBe(false);
    for (const mode of [
      'compound_het',
      'recessive',
      'de_novo_dominant',
      'dominant_incomplete_penetrance',
      'recessive_homozygous',
      'x_linked',
    ]) {
      expect(inheritanceLeavesVariantsOut(mode)).toBe(true);
    }
  });

  it('serializes excluded review tags into the query string', () => {
    const filters = createEmptySmallFilters();
    filters.exclude_review_tags = 'excluded, needs_rna';
    const params = buildSmallVariantQueryParams(
      filters,
      {
        S1: defaultSampleFilter(),
        S2: defaultSampleFilter(),
      },
      1,
    );

    expect(params.getAll('exclude_review_tag')).toEqual(['excluded', 'needs_rna']);
  });

  // The callers' FILTER (Call quality, "Pass variants only"): sent only when on.
  it('serializes Pass variants only into the query string', () => {
    const filters = createEmptySmallFilters();
    const samples = { S1: defaultSampleFilter(), S2: defaultSampleFilter() };
    expect(buildSmallVariantQueryParams(filters, samples, 1).has('pass_only')).toBe(false);
    filters.pass_only = 'true';
    expect(buildSmallVariantQueryParams(filters, samples, 1).get('pass_only')).toBe('true');
    expect(deserializePresetFilters(serializePresetFilters(filters)).pass_only).toBe('true');
  });

  // The callset recurrence (Frequency): sent only when set; 0 is a threshold.
  it('serializes the callset recurrence into the query string', () => {
    const filters = createEmptySmallFilters();
    const samples = { S1: defaultSampleFilter(), S2: defaultSampleFilter() };
    expect(buildSmallVariantQueryParams(filters, samples, 1).has('max_callset_families')).toBe(false);
    filters.max_callset_families = '0';
    expect(buildSmallVariantQueryParams(filters, samples, 1).get('max_callset_families')).toBe('0');
    expect(deserializePresetFilters(serializePresetFilters(filters)).max_callset_families).toBe('0');
  });

  // The ranking's order: sent for a prioritised search ranked by the variant score only, and
  // read back from a link as the variant score or the default.
  it('serializes the ranking order of a prioritised search only', () => {
    const filters = createEmptySmallFilters();
    const samples = { S1: defaultSampleFilter(), S2: defaultSampleFilter() };
    filters.rank_by = 'variant_score';
    expect(buildSmallVariantQueryParams(filters, samples, 1).has('rank_by')).toBe(false);
    filters.prioritize = 'true';
    expect(buildSmallVariantQueryParams(filters, samples, 1).get('rank_by')).toBe('variant_score');
    filters.rank_by = '';
    expect(buildSmallVariantQueryParams(filters, samples, 1).has('rank_by')).toBe(false);
    filters.rank_by = 'variant_score';
    expect(deserializePresetFilters(serializePresetFilters(filters)).rank_by).toBe('variant_score');
  });

  it('names the order on the chip of a prioritised search, and gives the order no chip of its own', () => {
    const filters = createEmptySmallFilters();
    filters.prioritize = 'true';
    filters.rank_by = 'variant_score';
    const members = [familyMember({ sample_id: 'S1', role: 'proband', affected: true, sex: 'female' })];
    const ranking = (chips: ReturnType<typeof buildActiveFilterChips>) =>
      chips.filter((chip) => chip.kind === 'top' && (chip.key === 'prioritize' || chip.key === 'rank_by'));
    expect(ranking(buildActiveFilterChips(filters, members, {}, [])).map((chip) => chip.label)).toEqual([
      'Phenotype prioritization, ranked by variant score',
    ]);
    filters.rank_by = '';
    expect(ranking(buildActiveFilterChips(filters, members, {}, [])).map((chip) => chip.label)).toEqual([
      'Phenotype prioritization',
    ]);
  });

  it('preserves project scope in the query string', () => {
    const params = buildSmallVariantQueryParams(
      createEmptySmallFilters(),
      {
        S1: defaultSampleFilter(),
        S2: defaultSampleFilter(),
      },
      1,
      'project-123',
    );

    expect(params.get('project_id')).toBe('project-123');
  });
});

describe('useSmallVariantSearchState default (fresh open)', () => {
  const family = {
    members: [
      familyMember({ sample_id: 'S1', role: 'proband', affected: true, sex: 'female' }),
      familyMember({ sample_id: 'S2', role: 'father', affected: false, sex: 'male' }),
    ],
    relationships: [],
    projects: [],
  } as never;

  it('defaults to the phenotype-priority preset scoped to the Mendeliome panel', async () => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        mendeliomePanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.panel_id).toBe('mendel-1'));
    // The Phenotype-priority (Exomiser-style) preset is applied.
    expect(result.current.filters.prioritize).toBe('true');
    expect(result.current.filters.impact).toContain('HIGH');
    expect(result.current.filters.exclude_clinvar).toContain('Benign');
  });

  it('does not override a deep-linked search', async () => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '?gene=BRCA1',
        navigate: () => {},
        mendeliomePanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
    // The Mendeliome default is not force-applied over an explicit query.
    expect(result.current.filters.panel_id).toBe('');
  });

  it.each([
    ['?prioritize=true&rank_by=variant_score', 'variant_score'],
    ['?prioritize=true&rank_by=combined_score', ''],
    ['?prioritize=true&rank_by=anything', ''],
    ['?prioritize=true', ''],
  ])('reads the ranking order of a link %s', async (search, rankBy) => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: search,
        navigate: () => {},
        mendeliomePanelId: 'mendel-1',
        panelsLoaded: true,
      }),
    );
    await waitFor(() => expect(result.current.filters.prioritize).toBe('true'));
    expect(result.current.filters.rank_by).toBe(rankBy);
    expect(new URLSearchParams(result.current.requestQueryString).get('rank_by')).toBe(rankBy || null);
  });

  it('waits for the panels query before applying the default', async () => {
    const { result, rerender } = renderHook(
      ({ loaded, id }: { loaded: boolean; id?: string }) =>
        useSmallVariantSearchState({
          family,
          locationSearch: '',
          navigate: () => {},
          mendeliomePanelId: id,
          panelsLoaded: loaded,
        }),
      { initialProps: { loaded: false, id: undefined } as { loaded: boolean; id?: string } },
    );
    // Not yet applied while panels are still loading.
    expect(result.current.filters.panel_id).toBe('');
    rerender({ loaded: true, id: 'mendel-1' });
    await waitFor(() => expect(result.current.filters.panel_id).toBe('mendel-1'));
  });
});

describe('isFreshOpenSearch', () => {
  it('reads the project, the page and the analysis as no search of their own', () => {
    expect(isFreshOpenSearch('')).toBe(true);
    expect(isFreshOpenSearch('?project_id=p1&page=2&analysis=long_read_wgs')).toBe(true);
    expect(isFreshOpenSearch('?analysis=long_read_wgs&impact=HIGH')).toBe(false);
  });
});

describe('preset frequency ceilings bound popmax', () => {
  const family = {
    members: [
      familyMember({ sample_id: 'S1', role: 'proband', affected: true, sex: 'female' }),
      familyMember({ sample_id: 'S2', role: 'mother', affected: false, sex: 'female' }),
      familyMember({ sample_id: 'S3', role: 'father', affected: false, sex: 'male' }),
    ],
    relationships: [],
    projects: [],
  } as never;

  const renderSearch = () =>
    renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        panelsLoaded: true,
      }),
    );

  // An annotation run can carry VEP's MAX_AF and no gnomAD AF at all, and the query
  // reads a missing AF as 0. A preset that caps only the AF therefore lets a variant at
  // popmax 1.0 through untouched, which is the whole point of bounding both.
  const PRESETS: SmallPreset[] = [
    'dominant_strict',
    'dominant_relaxed',
    'compound_het',
    'phenotype_priority',
    'recessive_hom',
    'recessive_permissive',
    'any_affected',
    'clinvar_review',
    'nipt_de_novo',
    'nipt_recessive',
    'expanded_carrier_screening',
  ];

  it.each(PRESETS)('%s caps popmax as tightly as the AF it sets', async (preset) => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset(preset));

    const { max_gnomad_popmax_af: popmax, max_gnomad_af: af } = result.current.draftFilters;
    expect(popmax, `${preset} left popmax unbounded`).not.toBe('');
    if (af) {
      expect(Number(popmax), `${preset} popmax looser than its AF`).toBeLessThanOrEqual(Number(af));
    }
  });

  it.each(['phenotype_priority', 'any_affected'] as const)(
    'lists %s with the compound-het pairs grouped by gene',
    async (preset) => {
      const { result } = renderSearch();
      await waitFor(() => expect(result.current.filters).toBeTruthy());

      act(() => result.current.applyPreset(preset));

      expect(result.current.draftFilters.inheritance).toBe('all_compound_het_grouped');
    },
  );

  // A variant in three families of the callset (two others) is left out, unless ClinVar holds it
  // (likely) pathogenic: every preset that sets it turns the ClinVar override on with it.
  it.each([
    'phenotype_priority',
    'dominant_strict',
    'dominant_relaxed',
    'expanded_carrier_screening',
    'compound_het',
    'recessive_hom',
    'recessive_permissive',
    'any_affected',
    'nipt_recessive',
  ] as const)('leaves out from %s a variant two other families carry in the callset', async (preset) => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset(preset));
    expect(result.current.draftFilters.max_callset_families).toBe('1');
    expect(result.current.draftFilters.clinvar_pathogenic_override).toBe('true');
  });

  // ClinVar review lists ClinVar's own calls; the NIPT de novo and paternal views read a plasma
  // call's recurrence in the assay themselves.
  it.each(['clinvar_review', 'nipt_de_novo', 'nipt_paternal'] as const)(
    'keeps in %s a variant other families carry in the callset',
    async (preset) => {
      const { result } = renderSearch();
      await waitFor(() => expect(result.current.filters).toBeTruthy());

      act(() => result.current.applyPreset(preset));
      expect(result.current.draftFilters.max_callset_families).toBe('');
    },
  );

  it('keeps the strictest preset strict', async () => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('dominant_strict'));
    expect(result.current.draftFilters.max_gnomad_popmax_af).toBe('0.001');

    act(() => result.current.applyPreset('compound_het'));
    expect(result.current.draftFilters.max_gnomad_popmax_af).toBe('0.02');
  });

  it('screens a couple on the BeGECS panel for damaging variants below 5%, keeping ClinVar pathogenic founder alleles', async () => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        panelsLoaded: true,
        carrierScreeningPanelId: 'BEGECS',
      }),
    );
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('expanded_carrier_screening'));
    const draft = result.current.draftFilters;
    expect(draft.expanded_carrier_screening).toBe('true');
    expect(draft.panel_id).toBe('BEGECS');
    // Without an impact filter a long-read genome's variants fill the candidate window long
    // before chrX, and the partners' X-linked variants are never read.
    expect(draft.impact).toBe('HIGH, MODERATE');
    expect(draft.max_gnomad_af).toBe('0.05');
    expect(draft.max_gnomad_popmax_af).toBe('0.05');
    // A pathogenic founder allele above 5% in some population stays.
    expect(draft.clinvar_pathogenic_override).toBe('true');
    // A ClinVar benign or likely benign variant is no carrier finding.
    expect(draft.exclude_clinvar).toBe('Benign, Likely benign');
  });

  it('screens every gene when there is no BeGECS panel', async () => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('expanded_carrier_screening'));
    expect(result.current.draftFilters.expanded_carrier_screening).toBe('true');
    expect(result.current.draftFilters.panel_id).toBe('');
  });

  it('reads a NIPT pregnancy\'s parents as the carrier screen reads a couple', async () => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        panelsLoaded: true,
        carrierScreeningPanelId: 'BEGECS',
      }),
    );
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('nipt_recessive'));
    const draft = result.current.draftFilters;
    expect(draft.inheritance).toBe('recessive_at_risk');
    expect(draft.panel_id).toBe('BEGECS');
    expect(draft.impact).toBe('HIGH, MODERATE');
    expect([draft.max_gnomad_af, draft.max_gnomad_popmax_af]).toEqual(['0.05', '0.05']);
    expect(draft.clinvar_pathogenic_override).toBe('true');
    expect(draft.exclude_clinvar).toBe('Benign, Likely benign');
    // The page's reading of the report's cohort rule: an allele 3 pregnancies of the callset
    // carry is left out, ClinVar P/LP kept.
    expect(draft.max_callset_families).toBe('1');
    // The view's own grouping, not the small-variant page's couple screen.
    expect(draft.expanded_carrier_screening).toBe('');
  });

  it('sets the BeGECS panel for the carrier screens alone', async () => {
    const { result } = renderHook(() =>
      useSmallVariantSearchState({
        family,
        locationSearch: '',
        navigate: () => {},
        panelsLoaded: true,
        carrierScreeningPanelId: 'BEGECS',
      }),
    );
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('recessive_permissive'));
    expect(result.current.draftFilters.panel_id).toBe('');
  });

  it('bounds popmax on the exomes/genomes preset that sets no global AF', async () => {
    const { result } = renderSearch();
    await waitFor(() => expect(result.current.filters).toBeTruthy());

    act(() => result.current.applyPreset('phenotype_priority'));
    // This one caps exomes and genomes rather than the global AF, so popmax is the only
    // thing standing between a MAX_AF-only annotation and the result list.
    expect(result.current.draftFilters.max_gnomad_af).toBe('');
    expect(result.current.draftFilters.max_gnomad_exomes_af).toBe('0.01');
    expect(result.current.draftFilters.max_gnomad_popmax_af).toBe('0.01');
  });
});

// A location filter that cannot be read as written is named, not searched. Sent on, a
// malformed locus would be searched as a gene name and an unreadable interval skipped: the
// search would cover less than it asked, or read as a family without variants.
describe('location filters that cannot be read', () => {
  it('lists the unreadable locus and interval entries, by where they are set', () => {
    expect(
      smallVariantLocationProblems({
        locus: 'chr1:100-',
        intervals: 'chr13:32315086-32400266\nchr17\t43044295\t43125482',
        exclude_intervals: 'chr1:200-100',
      }),
    ).toEqual({
      include: [
        "Location 'chr1:100-' is not a gene or chr:start-end.",
        "Interval 'chr17\t43044295\t43125482' is not chr:start-end.",
      ],
      exclude: ["Excluded interval 'chr1:200-100' ends before it starts."],
    });
    const readable = smallVariantLocationProblems({
      locus: 'chr1:100-200',
      intervals: 'chr1:1–2',
      exclude_intervals: '',
    });
    expect(readable).toEqual({ include: [], exclude: [] });
    expect(hasLocationProblems(readable)).toBe(false);
  });

  it('does not apply a draft with an unreadable interval, and says why', async () => {
    const family = {
      members: [familyMember({ sample_id: 'S1', role: 'proband', affected: true, sex: 'female' })],
      relationships: [],
      projects: [],
    } as never;
    const navigate = vi.fn();
    const { result } = renderHook(() =>
      useSmallVariantSearchState({ family, locationSearch: '?gene=BRCA1', navigate, panelsLoaded: true }),
    );
    await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
    navigate.mockClear();

    act(() => result.current.setDraftFilterValue('intervals', 'chr17 43044295 43125482'));
    act(() => result.current.handleApply({ preventDefault: () => {} } as never));

    expect(result.current.draftLocationProblems).toEqual({
      include: ["Interval 'chr17 43044295 43125482' is not chr:start-end."],
      exclude: [],
    });
    expect(result.current.filters.intervals).toBe('');
    expect(navigate).not.toHaveBeenCalled();

    // Corrected, it applies, and the problems clear.
    act(() => result.current.setDraftFilterValue('intervals', 'chr17:43044296-43125482'));
    act(() => result.current.handleApply({ preventDefault: () => {} } as never));
    expect(result.current.draftLocationProblems).toBeNull();
    expect(result.current.filters.intervals).toBe('chr17:43044296-43125482');
  });
});

describe('deleted tags', () => {
  // A deleted custom tag is listed (inactive) only for the reviews that still hold it: it is
  // never offered, and is listed where a review or a filter holds it, so it can be unticked.
  const tag = (key: string, label: string, isActive?: boolean): SmallVariantTagDefinition =>
    tagDefinition({
      key,
      label,
      group: 'custom',
      color: '#336699',
      sort_order: 500,
      scope: 'global',
      is_custom: true,
      ...(isActive === undefined ? {} : { is_active: isActive }),
    });
  const tags = [
    tag('review', 'Review'),
    tag('needs_segregation', 'Needs segregation', true),
    tag('probe_x', 'Probe X', false),
  ];

  it('offers the active tags only', () => {
    expect(addableTagDefinitions(tags).map((entry) => entry.key)).toEqual(['review', 'needs_segregation']);
  });

  it('marks a deleted tag\'s label', () => {
    expect(tags.map(tagDefinitionLabel)).toEqual(['Review', 'Needs segregation', 'Probe X (deleted)']);
  });

  it('lists the held keys no option offers, a deleted tag by its marked label', () => {
    expect(heldTagOptions(['review', 'probe_x', 'other_key'], tags, ['review', 'needs_segregation'])).toEqual([
      { value: 'other_key', label: 'other_key' },
      { value: 'probe_x', label: 'Probe X (deleted)' },
    ]);
  });

  it('lists none while the tag list is still loading', () => {
    expect(heldTagOptions(['probe_x'], [], [])).toEqual([]);
  });
});

// The location filters as the search sends them: a locus as written and as the region or gene
// it reads as, in place of the separate fields; else the separate fields as set.
describe('buildSmallVariantQueryParams location', () => {
  const query = (overrides: Partial<ReturnType<typeof createEmptySmallFilters>>, projectId?: string) =>
    buildSmallVariantQueryParams({ ...createEmptySmallFilters(), ...overrides }, {}, 2, projectId).toString();

  it('sends a region locus with the chromosome, start and end it reads as', () => {
    expect(query({ locus: 'chr1:1,000-2,000', gene: 'BRCA2' }, 'P1')).toBe(
      'page=2&page_size=100&project_id=P1&locus=chr1%3A1%2C000-2%2C000&chr=1&start=1000&end=2000' +
        '&clinvar_pathogenic_override=true&prioritize=false',
    );
  });

  it('sends a gene locus with the gene, and an unreadable one as written only', () => {
    expect(query({ locus: 'BRCA1' })).toBe(
      'page=2&page_size=100&locus=BRCA1&gene=BRCA1&clinvar_pathogenic_override=true&prioritize=false',
    );
    expect(query({ locus: 'chr1:100-' })).toBe(
      'page=2&page_size=100&locus=chr1%3A100-&clinvar_pathogenic_override=true&prioritize=false',
    );
  });

  it('without a locus, sends the gene, chromosome, start and end as set', () => {
    expect(query({ gene: 'BRCA2', chr: '13', start: '100' })).toBe(
      'page=2&page_size=100&gene=BRCA2&chr=13&start=100&clinvar_pathogenic_override=true&prioritize=false',
    );
  });
});

// A saved preset stores its on/off filters as booleans and reads them back as 'true' or ''.
describe('preset filter (de)serialisation', () => {
  it('saves the on/off filters as booleans, lists as arrays, the rest as written', () => {
    expect(
      serializePresetFilters({
        ...createEmptySmallFilters(),
        has_notes: 'true',
        expanded_carrier_screening: 'true',
        prioritize: 'true',
        require_sv_second_hit: 'true',
        impact: 'HIGH, MODERATE',
        canonical_only: 'true',
      }),
    ).toEqual({
      has_notes: true,
      expanded_carrier_screening: true,
      prioritize: true,
      require_sv_second_hit: true,
      impact: ['HIGH', 'MODERATE'],
      canonical_only: 'true',
      clinvar_pathogenic_override: 'true',
    });
  });

  it('reads an on/off filter as on only when it was saved as true', () => {
    const filters = deserializePresetFilters({
      has_notes: true,
      expanded_carrier_screening: 'yes',
      prioritize: 'true',
      require_sv_second_hit: false,
      impact: ['HIGH'],
    });
    expect(filters.has_notes).toBe('true');
    expect(filters.expanded_carrier_screening).toBe('');
    expect(filters.prioritize).toBe('true');
    expect(filters.require_sv_second_hit).toBe('');
    expect(filters.impact).toBe('HIGH');
  });
});

// The owner's decision of 2026-10-28: the classification tags and the VUS tiers are in
// sentence case.
describe('class labels in sentence case', () => {
  it('names the classification tags and the VUS tiers in sentence case', () => {
    expect(ACMG_CLASSIFICATION_TAGS.map((tag) => tag.label)).toEqual([
      'Pathogenic - class 5',
      'Likely pathogenic - class 4',
      'VUS - class 3',
      'Likely benign - class 2',
      'Benign - class 1',
    ]);
    expect(ACMG_VUS_TIER_TAGS.map((tag) => tag.label)).toEqual([
      'VUS — hot',
      'VUS — warm',
      'VUS — tepid',
      'VUS — cool',
      'VUS — cold',
      'VUS — ice cold',
    ]);
    expect(ACMG_CLASS_LABELS).toEqual(Object.fromEntries(ACMG_CLASSIFICATION_TAGS.map((tag) => [tag.key, tag.label])));
    expect(Object.values(CNV_CLASS_LABELS)).toEqual(ACMG_CLASSIFICATION_TAGS.map((tag) => tag.label));
  });
});

// The class a review shows, from its text and its tags. The Variant Explorer reads it on the server
// (review_class_label in review_pg_utils.py), which reads these same cases in
// test_acmg_frontend_parity.py, so a review shows one class on both pages.
describe('the class a review shows', () => {
  it.each(reviewClassCases.cases)('$why', ({ classification, tags, shown }) => {
    expect(normalizeReviewClassification(classification, tags)).toBe(shown);
  });
});

// A search saved on the NIPT page, or a link, carries the NIPT list's own filters. The
// small-variant list reads none of them: its route refuses a NIPT inheritance view (400), would
// read the fetal de novo one as de novo / dominant, and declares none of the others. The page
// sends none of them, and names them once instead of chipping them.
describe('a NIPT search on the small-variant list', () => {
  const niptSearch = (): SmallFilterState => ({
    ...createEmptySmallFilters(),
    inheritance: 'de_novo',
    impact: 'HIGH, MODERATE',
    max_gnomad_af: '0.01',
    category: '1, 7',
    min_confidence: '0.9',
    include_not_inherited: 'true',
    de_novo_priority: 'medium',
    max_unexplained_recurrence: '2',
  });
  const readInheritance = (inheritance: string) =>
    smallVariantListFilters({ ...createEmptySmallFilters(), inheritance }).inheritance;

  it('reads none of the NIPT list’s own filters, nor any of its inheritance views', () => {
    expect(smallVariantListFilters(niptSearch())).toEqual({
      ...niptSearch(),
      inheritance: '',
      category: '',
      min_confidence: '',
      include_not_inherited: '',
      de_novo_priority: '',
      max_unexplained_recurrence: '',
    });
    ['de_novo', 'paternal_dominant', 'maternal_dominant', 'recessive_at_risk'].forEach((view) =>
      expect(readInheritance(view), view).toBe(''),
    );
  });

  it('reads its own modes as they are, another spelling of one as that mode, and nothing else', () => {
    expect(readInheritance('compound_het')).toBe('compound_het');
    expect(readInheritance('recessive')).toBe('recessive');
    expect(readInheritance('dominant')).toBe('de_novo_dominant');
    expect(readInheritance('xlinked')).toBe('x_linked');
    expect(readInheritance('custom_mode')).toBe('');
    expect(readInheritance('constructor')).toBe('');
    expect(readInheritance('')).toBe('');
  });

  it('chips only what the list applies, and names the rest once', () => {
    const chips = buildActiveFilterChips(niptSearch(), members, {}, []);
    const applied = chips.filter(smallVariantAppliesFilterChip);
    expect(applied.map((chip) => chip.label)).toEqual([
      'Impact: HIGH',
      'Impact: MODERATE',
      'ClinVar P/LP overrides frequency, consequence and in silico',
      'Max gnomAD AF: 0.01',
    ]);
    expect(
      describeUnappliedFilters(
        'small-variant list',
        chips.filter((chip) => !smallVariantAppliesFilterChip(chip)),
      ),
    ).toBe(
      'The small-variant list does not apply this search’s “De novo in the fetus” inheritance, maternal/fetal category, minimum-confidence, not-inherited-alleles, de novo priority and recurrence filters.',
    );
    expect(describeUnappliedFilters('small-variant list', [])).toBeNull();
  });

  // The NIPT list reads no callers' FILTER: a saved search's Pass variants only is named there,
  // and applied on the small-variant list.
  it('names Pass variants only as a filter the NIPT list does not apply', () => {
    const chips = buildActiveFilterChips({ ...createEmptySmallFilters(), pass_only: 'true' }, members, {}, []);
    const passOnly = chips.find((chip) => chip.label === 'Pass variants only');
    expect(passOnly).toBeDefined();
    expect(smallVariantAppliesFilterChip(passOnly!)).toBe(true);
    expect(describeUnappliedFilters('NIPT list', chips.filter((chip) => !niptAppliesFilterChip(chip)))).toBe(
      'The NIPT list does not apply this search’s pass-only filter.',
    );
  });

  // The family list and the NIPT list both apply a saved search's callset recurrence.
  it('chips the callset recurrence on the small-variant and the NIPT list alike', () => {
    const chips = buildActiveFilterChips({ ...createEmptySmallFilters(), max_callset_families: '2' }, members, {}, []);
    const recurrence = chips.find((chip) => chip.kind === 'top' && chip.key === 'max_callset_families');
    expect(recurrence?.label).toBe('Max other families (callset): 2');
    expect(smallVariantAppliesFilterChip(recurrence!)).toBe(true);
    expect(niptAppliesFilterChip(recurrence!)).toBe(true);
  });

  it('chips another spelling of a mode by that mode, and the NIPT page names it so', () => {
    const search = { ...createEmptySmallFilters(), inheritance: 'dominant', has_notes: 'true' };
    const chips = buildActiveFilterChips(search, members, {}, []);
    expect(chips.filter(smallVariantAppliesFilterChip).map((chip) => chip.label)).toEqual([
      'Inheritance: De novo / dominant',
      'ClinVar P/LP overrides frequency, consequence and in silico',
      'Has notes',
    ]);
    expect(describeUnappliedFilters('NIPT list', chips.filter((chip) => !niptAppliesFilterChip(chip)))).toBe(
      'The NIPT list does not apply this search’s “De novo / dominant” inheritance and saved-notes filters.',
    );
  });

  it('keeps the search whole in the URL and a saved search, and requests and counts what the list applies', async () => {
    const family = { members, relationships: [], projects: [] } as never;
    const navigate = vi.fn();
    const { result } = renderHook(() =>
      useSmallVariantSearchState({ family, locationSearch: '?gene=BRCA1', navigate, panelsLoaded: true }),
    );
    await waitFor(() => expect(result.current.filters.gene).toBe('BRCA1'));
    const saved: SmallVariantFilterPreset = {
      id: 'preset-nipt',
      owner: 'analyst',
      name: 'NIPT de novo',
      description: null,
      filters: serializePresetFilters(niptSearch()),
      sample_filters: {},
      sample_templates: {},
      created_at: '2026-10-27T10:00:00Z',
      updated_at: '2026-10-27T10:00:00Z',
    };

    act(() => result.current.applySavedPreset(saved));
    act(() => result.current.handleApply({ preventDefault: () => {} } as never));

    const url = new URLSearchParams(navigate.mock.calls.at(-1)?.[0].search);
    expect(url.get('inheritance')).toBe('de_novo');
    expect(url.getAll('category')).toEqual(['1', '7']);
    expect(url.get('min_confidence')).toBe('0.9');
    expect(url.get('include_not_inherited')).toBe('true');
    expect(url.get('de_novo_priority')).toBe('medium');
    expect(url.get('max_unexplained_recurrence')).toBe('2');

    const request = new URLSearchParams(result.current.requestQueryString);
    [
      'inheritance',
      'category',
      'min_confidence',
      'include_not_inherited',
      'de_novo_priority',
      'max_unexplained_recurrence',
    ].forEach((name) => expect(request.has(name), name).toBe(false));
    expect(request.getAll('impact')).toEqual(['HIGH', 'MODERATE']);
    expect(request.get('max_gnomad_af')).toBe('0.01');
    // The two impacts and the gnomAD AF (the ClinVar override is a modifier, not a filter).
    expect(result.current.activeFilterCount).toBe(3);

    expect(
      buildPresetPayload({ filters: result.current.filters, members, sampleFilters: result.current.sampleFilters })
        .filters,
    ).toEqual(serializePresetFilters(niptSearch()));
  });
});
