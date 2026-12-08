import type { DgvLoadJobOut, GeneReferenceAdminStatusOut } from '../../lib/apiSchema.generated';

// What the reference page reads of the gene reference's status.
export type GeneMetadataStatus = Pick<
  GeneReferenceAdminStatusOut,
  'active_job' | 'human_gene_symbols' | 'total_cached_records' | 'last_completed_at'
>;

export const formatCatalogCount = (value: number | undefined) => (value ?? 0).toLocaleString();

export const formatMegabytes = (bytes: number) => `${Math.round(bytes / 1_000_000).toLocaleString()} MB`;

// How far a DGV load has come: the share of the file downloaded and the variants inserted.
export const dgvLoadProgress = (job: DgvLoadJobOut) => {
  if (job.status === 'queued') return 'queued';
  const total = job.bytes_total ?? 0;
  const share = total > 0 ? `${Math.min(100, Math.floor((job.bytes_read / total) * 100))} % downloaded` : 'downloading';
  return `${share}, ${job.inserted.toLocaleString()} variants read`;
};

// The assembly table's count columns, in order: the status count each shows and the
// dataset its refresh or upload action targets.
export const REFERENCE_COUNT_COLUMNS: Array<
  [
    'chromosomes' | 'genes' | 'blacklist_regions' | 'clinical_cnvs' | 'segmental_duplications' | 'dgv',
    string,
  ]
> = [
  ['chromosomes', 'cytobands'],
  ['genes', 'genes'],
  ['blacklist_regions', 'blacklist'],
  ['clinical_cnvs', 'clinical_cnvs'],
  ['segmental_duplications', 'segmental_duplications'],
  ['dgv', 'dgv'],
];

// The catalogue table's columns: assembly, release, the counts above, last updated.
export const REFERENCE_CATALOG_COLUMN_COUNT = 3 + REFERENCE_COUNT_COLUMNS.length;

// Static copy table — hoisted to module scope so it is not reallocated on every
// render (two 3 s polling queries re-render this page while jobs run).
export const datasetCopy: Record<string, { title: string; description: string }> = {
  cytobands: {
    title: 'Cytobands',
    description: 'Upload a cytoband file with chrom, start, end, band, and stain columns.',
  },
  genes: {
    title: 'Genes',
    description:
      'Upload the tab-delimited reference gene format used by the import script, including exon and intron interval columns.',
  },
  blacklist: {
    title: 'Blacklist regions',
    description: 'Upload a BED-like file with chrom, start, end, and label columns.',
  },
  clinical_cnvs: {
    title: 'Clinical CNVs',
    description:
      'Upload a UCSC bedDetail-style file with at least 11 columns for curated CNV syndromes.',
  },
  segmental_duplications: {
    title: 'Segmental duplications/LCRs',
    description:
      'Upload a BED-like file with segmental duplication/LCR intervals; ClinGen recurrent CNV BED keeps black LCR bars.',
  },
  dgv: {
    title: 'DGV variants',
    description:
      'Upload the Database of Genomic Variants TSV (variantaccession, chr, start, end, varianttype, variantsubtype, …). Large files load in the background.',
  },
};
