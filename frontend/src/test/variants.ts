import type {
  CnvDosageOut,
  CnvDosageRegionOut,
  GenotypeOut,
  NiptClassificationOut,
  SmallVariantCompoundHetReviewOut,
  SvGeneLocationOut,
  SvGeneOverlapOut,
  SvSecondHitOut,
  SvSecondHitSvOut,
  VariantOut,
} from '../lib/apiSchema.generated';
import type {
  SmallVariant,
  CompoundHetPair,
  CompoundHetSv,
  SmallVariantCompoundHetGene,
  SmallVariantReview,
  SmallVariantTranscript,
} from '../pages/families/smallVariantTypes';
import type { StructuralVariant } from '../pages/families/structuralVariantSearch';

// What the family variant lists send for a variant without the field (VariantOut): null, an
// empty list or map, false.
const ABSENT_VARIANT_FIELDS: Omit<
  VariantOut,
  'id' | 'chr' | 'start' | 'end' | 'type' | 'review' | 'annotation_extra'
> = {
  length: null,
  source: null,
  qual: null,
  read_support: null,
  filter: null,
  remote_chr: null,
  remote_start: null,
  ref: null,
  alt: null,
  ps: null,
  gene: null,
  gene_id: null,
  gene_symbols: [],
  gene_count: null,
  cnv_dosage: null,
  transcript_id: null,
  alt_allele: null,
  feature_type: null,
  transcript_biotype: null,
  impact: null,
  effect: null,
  clinvar: null,
  clinvar_review_status: null,
  clinvar_stars: null,
  clinvar_conditions: [],
  clinvar_conflicting: [],
  clinvar_variation_id: null,
  clinvar_coga: [],
  rsid: null,
  hgvsc: null,
  hgvsp: null,
  hgvsg: null,
  canonical: false,
  mane_select: false,
  mane_plus_clinical: false,
  mane_refseq_id: null,
  exon: null,
  intron: null,
  lof: null,
  lof_filter: null,
  lof_flags: null,
  nmd: null,
  gnomad_af: null,
  gnomad_annotated: [],
  gnomad_af_unread: [],
  gnomad_hom_count: null,
  gene_pli: null,
  gene_missense_z: null,
  gene_incomplete_penetrance: null,
  population_frequencies: {},
  cadd_raw: null,
  cadd_phred: null,
  revel: null,
  sift: null,
  polyphen: null,
  spliceai_ds_ag: null,
  spliceai_ds_al: null,
  spliceai_ds_dg: null,
  spliceai_ds_dl: null,
  spliceai_max: null,
  spliceai_dp_ag: null,
  spliceai_dp_al: null,
  spliceai_dp_dg: null,
  spliceai_dp_dl: null,
  alpha_missense_pathogenicity: null,
  alpha_missense_class: null,
  cytoband: null,
  transcripts: [],
  filter_transcript: null,
  kept_by_spliceai: false,
  kept_as_known_cnv: false,
  genotypes: [],
  hemizygous_in_males: false,
  copy_change: null,
  iscn: null,
  known_cnv_regions: null,
  gene_location: null,
  internal_cohort: null,
  priority: null,
  sv_second_hit: null,
  one_of_two_alleles: null,
  sv_parents: [],
  second_hit_genes: null,
  sv_recurrence: null,
  earlier_classifications: null,
};

type Locus = Pick<VariantOut, 'id' | 'chr' | 'start' | 'end' | 'type'>;

/** A small variant as the family's list serves it, the fields a test leaves out absent. */
export const smallVariant = (fields: Locus & Partial<SmallVariant>): SmallVariant => ({
  ...ABSENT_VARIANT_FIELDS,
  annotation_extra: {},
  review: null,
  ...fields,
});

/** An SV as the family's SV list serves it, the fields a test leaves out absent. */
export const structuralVariant = (
  fields: Locus & Partial<StructuralVariant>,
): StructuralVariant => ({
  ...ABSENT_VARIANT_FIELDS,
  annotation_extra: {},
  review: null,
  ...fields,
});

/** What ClinGen's dosage curation says of a loss, the fields a test leaves out empty: read, on an
 * assembly with a knowledgebase, and nothing found. */
export const cnvDosage = (fields: Partial<CnvDosageOut> = {}): CnvDosageOut => ({
  change: 'loss',
  regions: [],
  genes: [],
  genes_not_read: 0,
  constrained_genes: [],
  benign: null,
  knowledgebase: {
    source: 'clinical-cnv-kb',
    release: 'v2.1',
    release_date: null,
    source_url: null,
    loaded_at: '2026-11-01T09:00:00+00:00',
    records: 512,
  },
  dosage_releases: [{ release: '2026-12-01', checksum: 'c'.repeat(64) }],
  ...fields,
});

/** A known region an SV overlaps, scored 3 and covered whole unless a test says otherwise. */
export const cnvDosageRegion = (label: string, fields: Partial<CnvDosageRegionOut> = {}): CnvDosageRegionOut => ({
  label,
  chr: '22',
  start: 1001,
  end: 2000,
  score: 3,
  disputed: false,
  covered: 1,
  complete: true,
  ...fields,
});

/** A gene an SV overlaps, the fields a test leaves out absent: no exon or intron, and nothing the
 * gene reference says of it. */
export const svGeneOverlap = (gene: string, fields: Partial<SvGeneOverlapOut> = {}): SvGeneOverlapOut => ({
  gene,
  transcript_id: `TX_${gene}`,
  mane_select: true,
  exon_count: 1,
  exons: [],
  introns: [],
  whole_transcript: false,
  ends_inside: 0,
  covers_five_prime_end: false,
  dosage: null,
  ranked_dosage: 'haploinsufficiency',
  ranked_dosage_score: null,
  inheritance: [],
  diseases: [],
  disease: 'none',
  pli: null,
  acmg_secondary_finding: {
    status: 'not_consulted',
    version: null,
    phenotype: null,
    category: null,
    inheritance: null,
    variants_to_report: null,
    source_url: null,
  },
  ...fields,
});

/** Where an SV lies against the genes, its genes in the order served (ranked). */
export const svGeneLocation = (
  location: SvGeneLocationOut['location'],
  genes: SvGeneOverlapOut[] = [],
): SvGeneLocationOut => ({ location, genes });

/** A sample's call, the fields a test leaves out absent. */
export const genotype = (
  fields: Pick<GenotypeOut, 'sample' | 'gt'> & Partial<GenotypeOut>,
): GenotypeOut => ({
  dp: null,
  ad: null,
  af: null,
  read_support: null,
  qual: null,
  filter: null,
  ps: null,
  gq: null,
  cn: null,
  log2_ratio: null,
  ...fields,
});

/** One of a variant's transcripts, the fields a test leaves out absent. */
export const transcript = (fields: Partial<SmallVariantTranscript>): SmallVariantTranscript => ({
  alt_allele: null,
  gene: null,
  gene_id: null,
  transcript_id: null,
  transcript_source: null,
  feature_type: null,
  transcript_biotype: null,
  impact: null,
  effect: null,
  hgvsc: null,
  hgvsp: null,
  exon: null,
  intron: null,
  canonical: false,
  mane_select: false,
  mane_plus_clinical: false,
  mane_refseq_id: null,
  primary: false,
  ...fields,
});

/** A variant's review, the fields a test leaves out absent: no tags, note or classification. */
export const review = (
  fields: Pick<SmallVariantReview, 'variant_id'> & Partial<SmallVariantReview>,
): SmallVariantReview => ({
  classification: null,
  tags: [],
  tag_metadata: {},
  note: null,
  note_updated_by: null,
  note_updated_at: null,
  updated_by: null,
  updated_at: null,
  compound_het: null,
  classified_for: null,
  classified_by: null,
  classified_at: null,
  acmg: null,
  cnv_acmg: null,
  acmg_unreadable: false,
  ...fields,
});

/**
 * A compound-het gene as the family's list serves it, the fields a test leaves out absent: no
 * gene, no variants, no pairs, no SVs and no variant traced to a parent.
 */
export const compoundHetGene = (
  fields: Pick<SmallVariantCompoundHetGene, 'group_key'> & Partial<SmallVariantCompoundHetGene>,
): SmallVariantCompoundHetGene => ({
  group_type: 'compound_het',
  gene: null,
  gene_id: null,
  variants: [],
  pairs: [],
  svs: [],
  inherited_from: {},
  ...fields,
});

/** An SV of a compound-het gene, the fields a test leaves out: a rare deletion of exons 3 to 5 that no
 * parent is known to carry, with no pair. */
export const compoundHetSv = (fields: Partial<CompoundHetSv> = {}): CompoundHetSv => ({
  sv_id: '3-3135000-3138000-DEL---',
  source: 'sniffles',
  sv_type: 'DEL',
  chr: '3',
  start: 3135000,
  end: 3138000,
  copy_change: 'loss',
  overlap: {
    gene: 'TRNT1',
    transcript_id: 'ENST00000251607',
    mane_select: true,
    exon_count: 8,
    exons: [3, 4, 5],
    introns: [2, 3, 4, 5],
    whole_transcript: false,
    ends_inside: 2,
    covers_five_prime_end: false,
  },
  population_af: null,
  other_families: 0,
  inherited_from: null,
  pairs: [],
  ...fields,
});

/** A pair of a compound-het gene, the fields a test leaves out absent: no review, and a phase
 * neither the reads nor the parents resolved. */
export const compoundHetPair = (
  variantIds: [string, string],
  fields: Partial<CompoundHetPair> = {},
): CompoundHetPair => ({
  pair_key: variantIds.join('::'),
  variant_ids: variantIds,
  phase: 'unknown',
  phase_evidence: null,
  review: null,
  ...fields,
});

/** A compound-het pair's review, the fields a test leaves out absent: no tags, note or call. */
export const compoundHetReview = (
  fields: Pick<SmallVariantCompoundHetReviewOut, 'group_id'> & Partial<SmallVariantCompoundHetReviewOut>,
): SmallVariantCompoundHetReviewOut => ({
  partner_variant_ids: [],
  gene: null,
  gene_id: null,
  classification: null,
  tags: [],
  tag_metadata: {},
  note: null,
  phase_status: null,
  updated_by: null,
  updated_at: null,
  ...fields,
});

/** One SV of the second-hit badge: a heterozygous deletion that counts, its phase unknown. */
export const svSecondHitSv = (fields: Partial<SvSecondHitSvOut> = {}): SvSecondHitSvOut => ({
  sv_id: '1-5000-9000-DEL',
  sv_type: 'DEL',
  chr: '1',
  start: 5000,
  end: 9000,
  affected_zygosity: 'het',
  copy_loss: true,
  phase: 'unknown',
  phase_evidence: null,
  not_counted: null,
  ...fields,
});

/** The SV second-hit badge's data, for one deletion that counts but where said. */
export const svSecondHit = (fields: Partial<SvSecondHitOut> = {}): SvSecondHitOut => ({
  gene: 'GENE1',
  counted: true,
  sv_count: 1,
  sv_types: ['DEL'],
  chr: '1',
  start: 5000,
  end: 9000,
  affected_zygosity: 'het',
  has_deletion: true,
  phase: 'unknown',
  phase_evidence: null,
  deletion_unmasked: false,
  svs: [svSecondHitSv()],
  ...fields,
});

/** A NIPT classification, the fields a test leaves out absent. */
export const niptClassification = (
  fields: Pick<
    NiptClassificationOut,
    'category_label' | 'maternal_state' | 'fetal_inheritance' | 'expected_vaf' | 'confidence'
  > &
    Partial<NiptClassificationOut>,
): NiptClassificationOut => ({
  category: null,
  observed_vaf: null,
  flags: [],
  runner_up_category: null,
  runner_up_confidence: null,
  paternal_transmission_probability: null,
  maternal_allele_probability: null,
  fetal_hom_alt_probability: null,
  fetal_genotype_posterior: null,
  quality_failures: [],
  cf_alt_reads: null,
  cf_depth: null,
  cf_depth_estimated: false,
  father_state: null,
  father_vaf: null,
  father_depth: null,
  father_alt_reads: null,
  cf_call_variant_id: null,
  father_call_variant_id: null,
  de_novo: null,
  recurrence: {
    other_samples: 0,
    carriers: 0,
    maternal: 0,
    paternal_low_vaf: 0,
    unexplained_low_vaf: 0,
    unexplained_median_vaf: null,
    protection: null,
  },
  ...fields,
});
