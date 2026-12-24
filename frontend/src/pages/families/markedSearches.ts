/**
 * The searches marked for an analysis in words, on the variant pages, the live report and in the
 * signed version (REQ-TRACE-032): each from the marked search alone (backend
 * `signed_record_searches.py`), so that a signed version reads the same after the panel, a tag or
 * the family changed. The filters are read back as the page's own URL is, and named by the chips
 * the page shows for them.
 */
import type { SnapshotMarkedSearch, SnapshotSearchParameter } from '../../lib/apiSchema.generated';
import type { PedigreeRelationshipLike } from '../../lib/acmg';
import { countOf } from '../../lib/countOf';
import { joinWithAnd } from '../../lib/format';
import { withAnalysisParam } from '../../lib/familyAnalyses';
import { raw, routePath } from '../../lib/routePath';
import { parseCommaSeparatedValues } from '../../lib/sampleFilterState';
import { membersWithoutCallsNote } from './membersWithoutCalls';
import { describeCnvKnowledgebase, describeGenePanel } from './signedReferenceWording';
import { buildActiveFilterChips } from './smallVariantFilterChips';
import { inheritanceLeavesVariantsOut } from './smallVariantInheritance';
import { readSmallSearch } from './smallVariantSearch';
import type { ActiveSmallFilterChip } from './smallVariantTypes';
import {
  buildActiveStructuralFilterChips,
  readStructuralSearch,
  type ActiveStructuralFilterChip,
} from './structuralVariantSearch';
import type { FilterSearch } from './useDraftFilterSearch';
import { prioritizationChipLabel } from './variantFilterFormUtils';
import { readListSort, STRUCTURAL_VARIANT_SORT_COLUMNS, type StructuralVariantSortColumn } from './variantListSort';

type MarkedFilters = Pick<SnapshotMarkedSearch, 'kind' | 'filters'>;
type MarkedSearch = Pick<SnapshotMarkedSearch, 'kind' | 'filters' | 'inputs'>;

// The lists the pages take as one text, with what separates their entries there.
const JOINED_LISTS: Partial<Record<SnapshotSearchParameter['name'], string>> = {
  gene: ', ',
  exclude_gene: ', ',
  intervals: '; ',
  exclude_intervals: '; ',
};

const valuesOf = ({ filters }: MarkedFilters, name: SnapshotSearchParameter['name']): string[] =>
  filters.find((filter) => filter.name === name)?.values ?? [];

/** The marked filters and order as the query of the page they were marked on. */
export const markedSearchParams = (search: MarkedFilters): URLSearchParams => {
  const params = new URLSearchParams();
  search.filters.forEach(({ name, values }) => {
    const separator = JOINED_LISTS[name];
    (separator ? [values.join(separator)] : values).forEach((value) => params.append(name, value));
  });
  const [chr, start, end] = [params.get('chr'), params.get('start'), params.get('end')];
  // One location, as the pages show a region; beside it they would read no gene.
  if (chr && start && end && !params.has('gene')) params.set('locus', `${chr}:${start}-${end}`);
  // The pages read both as on when the query does not say.
  if (!params.has('prioritize')) params.set('prioritize', 'false');
  if (search.kind === 'small_variants' && !params.has('clinvar_pathogenic_override')) {
    params.set('clinvar_pathogenic_override', 'false');
  }
  return params;
};

/** The page that opens the marked search again, on the family's data as they are now. */
export const markedSearchRoute = (familyId: string, search: MarkedFilters, analysis: string | null): string => {
  const query = raw(withAnalysisParam(markedSearchParams(search), analysis).toString());
  return search.kind === 'small_variants'
    ? routePath`/families/${familyId}/small-variants?${query}`
    : routePath`/families/${familyId}/structural-variants?${query}`;
};

const SORT_COLUMN_WORDS: Record<StructuralVariantSortColumn, string> = {
  position: 'position',
  end: 'end',
  length: 'length',
  type: 'SV type',
  source: 'callset',
  gene: 'gene',
  control_af: 'control AF',
};

// The lists a small-variant chip counts, which the record names too.
const COUNTED_LISTS: ReadonlySet<string> = new Set(['gene', 'intervals', 'exclude_intervals']);

/** A chip in words of the record: its panel and tags by the names they had, a counted list in full. */
const chipWords = (chip: ActiveSmallFilterChip | ActiveStructuralFilterChip, { kind, inputs }: MarkedSearch): string => {
  if (chip.kind !== 'top') return chip.label;
  const named = (value: string) => `${chip.label.slice(0, chip.label.indexOf(':'))}: ${value}`;
  if (chip.key === 'panel_id' && inputs.panel) return named(describeGenePanel(inputs.panel));
  if (chip.key === 'review_tags' || chip.key === 'exclude_review_tags') {
    return named(
      parseCommaSeparatedValues(chip.value ?? '')
        .map((tag) => inputs.tag_labels[tag] ?? tag)
        .join(', '),
    );
  }
  return kind === 'small_variants' && COUNTED_LISTS.has(chip.key) ? `${chip.label} (${chip.value})` : chip.label;
};

/** The marked filters and the order, each in the words of its filter chip; "No filter" for none. */
export const markedSearchWords = (search: MarkedSearch): string[] => {
  const params = markedSearchParams(search);
  const people = search.inputs.same_person;
  const samples = new Set([...people.flat(), ...params.getAll('sample_filter').map((entry) => entry.split(':')[0])]);
  const members = [...samples].map((sample_id) => ({ sample_id, affected: false, clinical_status: 'unknown' as const }));
  let chips: (ActiveSmallFilterChip | ActiveStructuralFilterChip)[];
  let rankBy: string;
  if (search.kind === 'small_variants') {
    const { filters, sampleFilters } = readSmallSearch(params, members);
    const samePerson: PedigreeRelationshipLike[] = people.flatMap(([first, ...others]) =>
      others.map((other) => ({ relationship_type: 'same_individual', sample_id_a: first, sample_id_b: other })),
    );
    chips = buildActiveFilterChips({ ...filters, prioritize: '' }, members, sampleFilters, samePerson);
    rankBy = filters.rank_by;
  } else {
    const { filters, sampleFilters } = readStructuralSearch(params, members);
    chips = buildActiveStructuralFilterChips(filters, members, sampleFilters);
    rankBy = filters.rank_by;
  }
  const sort = readListSort(params, STRUCTURAL_VARIANT_SORT_COLUMNS);
  const order =
    params.get('prioritize') === 'true'
      ? prioritizationChipLabel(rankBy)
      : sort && `Sorted by ${SORT_COLUMN_WORDS[sort.column]}, ${sort.order === 'desc' ? 'descending' : 'ascending'}`;
  return [...(chips.length ? chips.map((chip) => chipWords(chip, search)) : ['No filter']), ...(order ? [order] : [])];
};

/** How many variants the search returned when it was marked, as exact as the server counted them. */
export const markedSearchCount = ({
  variants,
  count,
  candidate_limit: candidateLimit,
  genes,
}: Pick<SnapshotMarkedSearch, 'variants' | 'count' | 'candidate_limit' | 'genes'>): string => {
  if (count === 'more_than') return `more than ${countOf(variants, 'variant')}`;
  if (count === 'at_least') {
    const read = candidateLimit === null ? '' : `, among the first ${candidateLimit.toLocaleString()} candidates it read`;
    return `at least ${countOf(variants, 'variant')}${read}`;
  }
  if (!variants) return 'no variant';
  return `${countOf(variants, 'variant')}${genes === null ? '' : ` in ${countOf(genes, 'gene')}`}`;
};

type MarkedGeneName = SnapshotMarkedSearch['inputs']['gene_names'][number];

const presentSymbols = ({ genes }: MarkedGeneName): string => joinWithAnd(genes.map(({ symbol }) => symbol));

/** Whether a typed name was read as a gene of another symbol, or as several genes. */
const readAsAnother = ({ name, genes }: MarkedGeneName): boolean =>
  genes.some(({ symbol }) => symbol.toUpperCase() !== name.toUpperCase());

// An excluded name of several genes leaves out none of them (backend `services/gene_names.py`).
const leftOutNone = ({ filter, genes }: MarkedGeneName): boolean => filter === 'exclude_gene' && genes.length > 1;

/** The typed gene names the search did not read as a gene, each with why. */
const geneNameLimits = (names: MarkedGeneName[]): string[] => {
  const of = (state: MarkedGeneName['state']) => names.filter((entry) => entry.state === state).map(({ name }) => name);
  const [unknown, unchecked] = [of('unknown'), of('not_loaded')];
  return [
    ...names.filter(leftOutNone).map((entry) => `${entry.name} is a name of ${presentSymbols(entry)}: none was left out.`),
    ...(unknown.length ? [`No gene has the name ${joinWithAnd(unknown)}.`] : []),
    ...(unchecked.length
      ? [`The gene names were not loaded, so former names could not be checked for ${joinWithAnd(unchecked)}.`]
      : []),
  ];
};

/** What the search read beside the family's variants, at its releases then. */
export const markedSearchReadings = (search: MarkedSearch): string => {
  const { kind, inputs } = search;
  const { phenotype } = inputs;
  // An SV counts as a second hit by how many other families have it.
  const countsFamilies = (['max_callset_families', 'max_other_families', 'require_sv_second_hit'] as const).some(
    (name) => valuesOf(search, name).length,
  );
  const renamed = inputs.gene_names.filter((entry) => readAsAnother(entry) && !leftOutNone(entry));
  return [
    inputs.assembly,
    renamed.length ? joinWithAnd(renamed.map((entry) => `${entry.name} read as ${presentSymbols(entry)}`)) : null,
    kind === 'structural_variants' ? null : `ClinVar ${inputs.clinvar_release ?? 'not loaded in CoGA'}`,
    inputs.clinical_cnvs ? `Known CNV syndromes ${describeCnvKnowledgebase(inputs.clinical_cnvs)}` : null,
    phenotype
      ? `Ranked for ${
          phenotype.terms.map(({ hpo_id: id, label }) => (label ? `${label} (${id})` : id)).join(', ') || 'no HPO term'
        }, HPO ${phenotype.hpo_release ?? 'not loaded'}, Monarch ${phenotype.monarch_release ?? 'not loaded'}`
      : null,
    // They are of no release: the mark's own date says which families were counted.
    countsFamilies ? 'Other families counted as CoGA held them then' : null,
  ]
    .filter(Boolean)
    .join(' · ');
};

/** What limits the reading of the count: the gene names not read, the members without calls, the known CNVs
 * not kept. */
export const markedSearchLimits = (search: MarkedSearch & Pick<SnapshotMarkedSearch, 'known_cnvs_unavailable'>): string[] => {
  const inheritanceApplied = valuesOf(search, 'inheritance').some(inheritanceLeavesVariantsOut);
  const withoutCalls =
    inheritanceApplied || valuesOf(search, 'sample_filter').length
      ? membersWithoutCallsNote(search.inputs.without_calls, { analysis: null, inheritanceApplied })
      : null;
  return [
    ...geneNameLimits(search.inputs.gene_names),
    ...(withoutCalls ? [withoutCalls.text] : []),
    ...(search.known_cnvs_unavailable
      ? ['The known CNV syndromes could not be kept: CoGA held no known CNV regions for this assembly.']
      : []),
  ];
};

/** What changed of the family since the search was marked; null when nothing did. */
export const markedSearchChange = ({
  variants_changed: variants,
  pedigree_changed: pedigree,
}: Pick<SnapshotMarkedSearch, 'variants_changed' | 'pedigree_changed'>): string | null => {
  if (!variants && !pedigree) return null;
  const what = [variants ? 'variants' : null, pedigree ? 'pedigree' : null].filter(Boolean).join(' and ');
  return `The family’s ${what} changed after this search was marked.`;
};

// A search but for its gene panel, which every preset is combined with.
const withoutPanel = <F extends { panel_id: string }, S extends { gt: string[] }>({
  filters,
  sampleFilters,
}: FilterSearch<F, S>): string =>
  JSON.stringify([
    { ...filters, panel_id: '' },
    Object.keys(sampleFilters)
      .sort()
      .map((sample) => [sample, { ...sampleFilters[sample], gt: [...sampleFilters[sample].gt].sort() }]),
  ]);

/** The name a mark of the page's search starts with: the preset it is and its gene panel, if any. */
export const suggestedSearchName = <F extends { panel_id: string }, S extends { gt: string[] }>(
  applied: FilterSearch<F, S>,
  presets: { label: string; search: FilterSearch<F, S> }[],
  panels: { id: string; name: string }[],
): string => {
  const preset = presets.find(({ search }) => withoutPanel(search) === withoutPanel(applied));
  const panel = panels.find(({ id }) => id === applied.filters.panel_id);
  return [preset?.label, panel?.name].filter(Boolean).join(', ');
};
