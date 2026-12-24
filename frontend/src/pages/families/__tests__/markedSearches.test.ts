import { describe, expect, it } from 'vitest';

import type { SnapshotMarkedSearch, SnapshotSearchParameter } from '../../../lib/apiSchema.generated';
import { markedSearch } from '../../../test/markedSearch';
import {
  markedSearchChange,
  markedSearchCount,
  markedSearchLimits,
  markedSearchReadings,
  markedSearchRoute,
  markedSearchWords,
  suggestedSearchName,
} from '../markedSearches';
// One search per query parameter of the two lists. `test_marked_searches.py` holds it to the
// parameters the lists declare, so a new filter needs its example there and its words here.
import examples from './fixtures/markedSearchExamples.json';

type Kind = SnapshotMarkedSearch['kind'];
type Sent = Partial<Record<string, string>>;

const { inputs } = markedSearch();

const searchOf = (kind: Kind, sent: Sent, fields: Partial<SnapshotMarkedSearch> = {}) =>
  markedSearch({
    kind,
    filters: Object.entries(sent).map(([name, value]) => ({
      name: name as SnapshotSearchParameter['name'],
      values: [value ?? ''],
    })),
    ...fields,
  });

const wordsOf = (kind: Kind, sent: Sent, fields: Partial<SnapshotMarkedSearch> = {}) =>
  markedSearchWords(searchOf(kind, sent, fields));

const cases = (Object.entries(examples) as [Kind, Record<string, Sent>][]).flatMap(([kind, ofKind]) =>
  Object.entries(ofKind).map(([name, sent]) => [kind, name, sent] as const),
);

describe('the words of a marked search', () => {
  it.each(cases)('says the filter of %s named %s', (kind, name, sent) => {
    const others = { ...sent };
    delete others[name];
    expect(wordsOf(kind, sent)).not.toEqual(wordsOf(kind, others));
  });

  it('names the filters as the chips of the small-variant page do, a list in full', () => {
    expect(
      wordsOf('small_variants', {}, {
        filters: [
          { name: 'chr', values: ['7'] },
          { name: 'start', values: ['100'] },
          { name: 'end', values: ['200'] },
          { name: 'exclude_intervals', values: ['7:150-160', '7:170-180'] },
          { name: 'exclude_gene', values: ['BRCA1', 'TTN'] },
          { name: 'impact', values: ['HIGH', 'MODERATE'] },
          { name: 'max_gnomad_af', values: ['0.01'] },
          { name: 'clinvar_pathogenic_override', values: ['true'] },
          { name: 'sample_filter', values: ['PROBAND:0/1|0|1|1|0|1/0:20:::'] },
        ],
      }),
    ).toEqual([
      'Location: 7:100-200',
      'Impact: HIGH',
      'Impact: MODERATE',
      'ClinVar P/LP overrides frequency, consequence and in silico',
      'Exclude gene list: BRCA1, TTN',
      'Exclude intervals: 2 intervals (7:150-160; 7:170-180)',
      'Max gnomAD AF: 0.01',
      'PROBAND: Het',
      'PROBAND QUAL 20',
    ]);
  });

  it('keeps both a region and a gene list of one search', () => {
    const sent = { chr: '7', start: '100', end: '200', gene: 'BRCA1' };
    expect(wordsOf('small_variants', sent)).toEqual(['Chromosome: 7', 'Start: 100', 'End: 200', 'Gene list: 1 gene (BRCA1)']);
    expect(wordsOf('structural_variants', sent)).toEqual(expect.arrayContaining([expect.stringContaining('BRCA1')]));
  });

  it('names the panel at the version and the tags at the labels the search read', () => {
    const sent = { panel_id: 'panel-1', review_tag: 'to_check' };
    const read = {
      ...inputs,
      panel: {
        panel_id: 'panel-1', name: 'Kidney', version: 3, gene_count: 210, source: null, external_id: null,
        external_version: null, external_version_created: null, confidence_levels: null, source_updated_at: null,
      },
      tag_labels: { to_check: 'To check' },
    };
    (['small_variants', 'structural_variants'] as const).forEach((kind) => {
      const words = wordsOf(kind, sent, { inputs: read });
      expect(words).toContain('Gene panel: Kidney, version 3, 210 genes');
      expect(words).toContain('Review tags: To check');
    });
  });

  it('names every sample a genotype asked of a person may be met by', () => {
    expect(
      wordsOf('small_variants', { sample_filter: 'BLOOD1:1/1|1|1:::::person' }, {
        inputs: { ...inputs, same_person: [['BLOOD1', 'LIVER1']] },
      }),
    ).toEqual(['Any of BLOOD1, LIVER1: Hom']);
  });

  it('names a genotype by the class the server searched for, and none as any', () => {
    (['small_variants', 'structural_variants'] as const).forEach((kind) => {
      expect(wordsOf(kind, { sample_filter: 'PROBAND:0/1|1/0' })).toEqual(['PROBAND: Het']);
      expect(wordsOf(kind, { sample_filter: 'PROBAND:' })).toEqual(['PROBAND: Any genotype']);
    });
  });

  it('says so when nothing was filtered, and the order of the list', () => {
    expect(wordsOf('small_variants', {})).toEqual(['No filter']);
    expect(wordsOf('structural_variants', { sort: 'length', order: 'desc' })).toEqual([
      'No filter',
      'Sorted by length, descending',
    ]);
    expect(wordsOf('structural_variants', { prioritize: 'true' })).toHaveLength(2);
  });
});

describe('what a marked search returned and read', () => {
  it('counts as exactly as the server did', () => {
    const count = (fields: Partial<SnapshotMarkedSearch>) => markedSearchCount(markedSearch(fields));
    expect(count({ variants: 1, genes: 1 })).toBe('1 variant in 1 gene');
    expect(count({ variants: 1320, genes: null })).toBe('1,320 variants');
    expect(count({ variants: 0, genes: 0 })).toBe('no variant');
    expect(count({ variants: 10000, count: 'more_than', genes: 87 })).toBe('more than 10,000 variants');
    expect(count({ variants: 12, count: 'at_least', candidate_limit: 5000, genes: 3 })).toBe(
      'at least 12 variants, among the first 5,000 candidates it read',
    );
  });

  it('names the releases a search read, and says which was not loaded', () => {
    expect(markedSearchReadings(markedSearch())).toBe('GRCh38 · ClinVar 2026-12-01');
    expect(markedSearchReadings(markedSearch({ inputs: { ...inputs, clinvar_release: null } }))).toBe(
      'GRCh38 · ClinVar not loaded in CoGA',
    );
    expect(markedSearchReadings(markedSearch({ kind: 'structural_variants', inputs: { ...inputs, clinvar_release: null } }))).toBe(
      'GRCh38',
    );
    expect(
      markedSearchReadings(
        markedSearch({
          inputs: {
            ...inputs,
            phenotype: {
              terms: [{ hpo_id: 'HP:0001250', label: 'Seizure' }, { hpo_id: 'HP:0000001', label: null }],
              hpo_release: '2026-11-01',
              monarch_release: null,
            },
          },
        }),
      ),
    ).toBe('GRCh38 · ClinVar 2026-12-01 · Ranked for Seizure (HP:0001250), HP:0000001, HPO 2026-11-01, Monarch not loaded');
  });

  it('says that a recurrence count is of the families CoGA held then', () => {
    expect(markedSearchReadings(searchOf('small_variants', { max_callset_families: '3' }))).toBe(
      'GRCh38 · ClinVar 2026-12-01 · Other families counted as CoGA held them then',
    );
    expect(markedSearchReadings(searchOf('structural_variants', { max_other_families: '0' }))).toBe(
      'GRCh38 · Other families counted as CoGA held them then',
    );
    expect(markedSearchReadings(searchOf('small_variants', { require_sv_second_hit: 'true' }))).toBe(
      'GRCh38 · ClinVar 2026-12-01 · Other families counted as CoGA held them then',
    );
  });

  it('says which genes a former or other name was read as, and which names were read as none', () => {
    const typed = (
      filter: 'gene' | 'exclude_gene',
      name: string,
      genes: string[],
      state: 'read' | 'as_written' | 'unknown' | 'not_loaded' = 'read',
    ) => ({ filter, name, state, genes: genes.map((symbol, index) => ({ symbol, hgnc_id: `HGNC:${index + 1}` })) });
    const search = (...names: ReturnType<typeof typed>[]) =>
      markedSearch({ inputs: { ...inputs, gene_names: names } });

    // A present symbol, in any capitals, needs no words.
    expect(markedSearchReadings(search(typed('gene', 'brca1', ['BRCA1'])))).toBe('GRCh38 · ClinVar 2026-12-01');
    const names = search(
      typed('gene', 'GBA', ['GBA1']),
      typed('gene', 'MLL2', ['KMT2D', 'KMT2B']),
      typed('exclude_gene', 'TAZ', ['TAFAZZIN', 'WWTR1']),
      typed('gene', 'FOO1', [], 'unknown'),
    );
    expect(markedSearchReadings(names)).toBe(
      'GRCh38 · GBA read as GBA1 and MLL2 read as KMT2D and KMT2B · ClinVar 2026-12-01',
    );
    expect(markedSearchLimits(names)).toEqual([
      'TAZ is a name of TAFAZZIN and WWTR1: none was left out.',
      'No gene has the name FOO1.',
    ]);
    expect(markedSearchLimits(search(typed('gene', 'GBA', [], 'not_loaded')))).toEqual([
      'The gene names were not loaded, so former names could not be checked for GBA.',
    ]);
  });

  it('says which members had no call only for a search that read genotypes', () => {
    const withoutCalls = {
      ...inputs,
      without_calls: [{ sample_id: 'FATHER1', role: 'father', inheritance_reading: 'unaffected' as const }],
    };
    const limits = (sent: Sent, fields: Partial<SnapshotMarkedSearch> = {}) =>
      markedSearchLimits(searchOf('small_variants', sent, { inputs: withoutCalls, ...fields }));
    expect(limits({ inheritance: 'de_novo' })).toEqual([expect.stringContaining('FATHER1')]);
    expect(limits({ sample_filter: 'PROBAND:1/1' })).toEqual([expect.stringContaining('FATHER1')]);
    expect(limits({ impact: 'HIGH' })).toEqual([]);
    expect(limits({}, { known_cnvs_unavailable: true })).toEqual([
      'The known CNV syndromes could not be kept: CoGA held no known CNV regions for this assembly.',
    ]);
  });

  it('says what changed of the family since', () => {
    expect(markedSearchChange({ variants_changed: false, pedigree_changed: false })).toBeNull();
    expect(markedSearchChange({ variants_changed: true, pedigree_changed: false })).toBe(
      'The family’s variants changed after this search was marked.',
    );
    expect(markedSearchChange({ variants_changed: true, pedigree_changed: true })).toBe(
      'The family’s variants and pedigree changed after this search was marked.',
    );
  });
});

describe('opening and naming a marked search', () => {
  it('opens the page with the filters it was marked with, and none the page would add', () => {
    expect(markedSearchRoute('FAM 1', searchOf('small_variants', { impact: 'HIGH' }), 'long_read_wgs')).toBe(
      '/families/FAM%201/small-variants?impact=HIGH&prioritize=false&clinvar_pathogenic_override=false&analysis=long_read_wgs',
    );
    expect(markedSearchRoute('FAM1', searchOf('structural_variants', { type: 'DEL', prioritize: 'true' }), null)).toBe(
      '/families/FAM1/structural-variants?type=DEL&prioritize=true',
    );
  });

  it('suggests the preset the search is, whatever its order of samples, and its panel', () => {
    const search = (panel: string, impact: string, samples: Record<string, { gt: string[] }>) => ({
      filters: { panel_id: panel, impact },
      sampleFilters: samples,
    });
    const presets = [
      { label: 'De novo', search: search('', 'HIGH', { MOTHER: { gt: ['0/0', '0|0'] }, PROBAND: { gt: ['0/1'] } }) },
    ];
    const panels = [{ id: 'panel-1', name: 'Kidney' }];
    const applied = search('panel-1', 'HIGH', { PROBAND: { gt: ['0/1'] }, MOTHER: { gt: ['0|0', '0/0'] } });
    expect(suggestedSearchName(applied, presets, panels)).toBe('De novo, Kidney');
    expect(suggestedSearchName({ ...applied, filters: { panel_id: '', impact: 'LOW' } }, presets, panels)).toBe('');
  });
});
