import type { MarkedSearchOut, SnapshotMarkedSearch } from '../lib/apiSchema.generated';

/** A marked small-variant search without a filter, read on GRCh38, as the signed record holds it. */
export const markedSearch = (fields: Partial<SnapshotMarkedSearch> = {}): SnapshotMarkedSearch => ({
  kind: 'small_variants',
  name: 'Everything',
  marked_by: 'analyst',
  marked_at: '2026-12-23T10:15:00+00:00',
  variants_changed: false,
  pedigree_changed: false,
  filters: [],
  inputs: {
    assembly: 'GRCh38',
    panel: null,
    gene_names: [],
    clinvar_release: '2026-12-01',
    clinical_cnvs: null,
    phenotype: null,
    same_person: [],
    without_calls: [],
    tag_labels: {},
  },
  variants: 132,
  count: 'exact',
  candidate_limit: null,
  genes: 87,
  known_cnvs_unavailable: false,
  ...fields,
});

/** The same as the API lists it. */
export const listedSearch = (fields: Partial<MarkedSearchOut> = {}): MarkedSearchOut => ({
  ...markedSearch(fields),
  id: fields.id ?? 'mark-1',
});
