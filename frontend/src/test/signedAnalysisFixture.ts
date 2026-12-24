// What the analysis looked at, as a signed record freezes it
// (backend/app/services/signed_record_sections.py, `ReportSnapshot`), and the drift check's
// entries and a sequencing-QC metric it holds: shared by the tests of the record's reading
// (signedReportRecord.test.ts), of its wording (signedVariantDescriptions.test.ts,
// signedDriftWording.test.ts, signedQcWording.test.ts, signedRepeatWording.test.ts,
// signedNiptWording.test.ts, signedPgtWording.test.ts) and of its signed view
// (FamilyReportPage.test.tsx).
// Each section satisfies the generated contract, so a fixture the contract has moved away from
// fails to type-check.

import type {
  FamilyHomozygosityOut,
  PgtAnalysisOut,
  PgtIndicationOut,
  ReportSnapshot,
  SnapshotClassificationDrift,
  SnapshotCoverageTracks,
  SnapshotGeneCoverage,
  SnapshotMitochondrial,
  SnapshotGenePanels,
  SnapshotGeneReference,
  SnapshotClinicalQuestion,
  SnapshotMembers,
  SnapshotNipt,
  SnapshotNiptCoverageNotes,
  SnapshotNiptRecessiveGene,
  SnapshotParaphase,
  SnapshotQcMetric,
  SnapshotReferenceData,
  SnapshotRepeatExpansions,
  SnapshotStructuralClassificationDrift,
  SnapshotStructuralEvidence,
  SnapshotVariantDescriptions,
} from '../lib/apiSchema.generated';
import { pgtConclusion, pgtEmbryoCopyNumber, pgtSegmentCaller, TRISOMY_21 } from './pgtAnalysis';

export const SIGNED_STATEMENT =
  'This record is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to this record by its report code.';

export const SIGNED_VARIANT_DESCRIPTIONS: SnapshotVariantDescriptions = {
  small: [
    {
      variant_id: '17-43000000-A-G',
      source: 'clair3',
      chrom: '17',
      start: 43000000,
      end: 43000001,
      ref: 'A',
      alt: 'G',
      gene: 'GENE_PATH',
      gene_id: 'ENSG01',
      transcript: 'ENST01',
      hgvsg: 'NC_000017.11:g.43000000A>G',
      hgvsc: 'c.10A>G',
      hgvsp: 'p.(Lys4Arg)',
      consequence: 'missense_variant',
      impact: 'MODERATE',
      mane_select: true,
      canonical: true,
      genotypes: [
        { sample: 'MOTHER', gt: '0/0', dp: 28, gq: 60, ad: null, af: null },
        { sample: 'PROBAND', gt: '0/1', dp: 30, gq: null, ad: [15, 15], af: [0.5] },
      ],
    },
  ],
  structural: [
    {
      variant_id: '2-1000-50000-DEL---',
      source: 'needlr',
      sv_type: 'DEL',
      copy_change: 'loss',
      chrom: '2',
      start: 1000,
      end: 50000,
      length: 49000,
      remote_chrom: null,
      remote_start: null,
      annotated_genes: ['GENE_DEL', 'GENE_BESIDE'],
      gene_location: {
        location: 'exonic',
        genes: [
          {
            gene: 'GENE_DEL',
            transcript_id: 'ENST_DEL',
            mane_select: true,
            exon_count: 12,
            exons: [2, 3],
            introns: [],
            whole_transcript: false,
            ends_inside: 2,
          },
          {
            gene: 'GENE_IN',
            transcript_id: 'ENST_IN',
            mane_select: false,
            exon_count: 5,
            exons: [],
            introns: [1],
            whole_transcript: false,
            ends_inside: 1,
          },
        ],
      },
      cytoband: '2p25.3',
      iscn: 'seq[GRCh38] 2p25.3(1000_50000)x1',
      segment_calls: [],
      segment_call_bounds: null,
      known_cnv_regions: [
        {
          id: 'ISCA-0001',
          label: '2p25.3 region',
          chr: '2',
          start: 900,
          end: 60000,
          cytoband: '2p25.3',
          recurrent: false,
          hi_score: 3,
          ts_score: null,
          covered: 0.83,
        },
      ],
      genotypes: [{ sample: 'PROBAND', gt: '0/1', cn: 1, read_support: 18, qual: 60, filter: null, log2_ratio: null }],
    },
  ],
};

export const SIGNED_GENE_PANELS: SnapshotGenePanels = {
  applied: [
    {
      panel_id: 'p1',
      name: 'Epilepsy',
      version: 2,
      source: 'panelapp',
      gene_count: 120,
      external_id: '402',
      external_version: '3.1',
      external_version_created: '2026-08-01',
      confidence_levels: ['3'],
      source_updated_at: '2026-09-01T08:00:00+00:00',
      first_applied_at: '2026-10-10T09:00:00+00:00',
      first_applied_by: 'analyst',
      first_search: 'small_variants',
      analysis: null,
    },
  ],
};

export const SIGNED_GENE_REFERENCE: SnapshotGeneReference = {
    genes: ['GENE_DEL', 'GENE_PATH', 'NOT_LOADED'],
    sources: [
      { source: 'clingen_dosage', status: 'success', release: '2026-09-30', checksum: 'dd', genes: ['GENE_DEL'] },
      {
        source: 'hgnc_complete_set',
        status: 'success',
        release: '2026-09-01',
        checksum: 'aa',
        genes: ['GENE_DEL', 'GENE_PATH'],
      },
      { source: 'clingen_dosage', status: 'missing', release: '2026-08-30', checksum: 'cc', genes: ['GENE_PATH'] },
    ],
    not_in_reference: ['NOT_LOADED'],
};

export const SIGNED_REFERENCE_DATA: SnapshotReferenceData = {
  gene_reference: SIGNED_GENE_REFERENCE,
  clinical_cnvs: {
    source: 'clinical-cnv-kb',
    release: 'not stated',
    release_date: null,
    source_url: null,
    loaded_at: '2026-10-01T09:00:00+00:00',
    records: 1234,
  },
  clinvar_coga: {
    release: '2026-11-22',
    source_version: '2026-11-22 (clinvar_20261122.vcf.gz, SHA-256 0123abcd)',
    source_url: 'https://ftp.ncbi.nlm.nih.gov/pub/clinvar/vcf_GRCh38/weekly/clinvar_20261122.vcf.gz',
    loaded_at: '2026-11-23T04:00:00+00:00',
    records: 3,
  },
};

export const SIGNED_REPEAT_EXPANSIONS: SnapshotRepeatExpansions = {
  catalogue: { loci: 96, sources: ['CoGA built-in', 'STRchive'], digest: 'abcdef0123456789' },
  // The near-boundary warnings (repeat_count_units.py): the margin in force and each allele's
  // warning; QA's count corrections (CLIN-57): each locus's record, its correction (none here),
  // and TRGT's own count beside each count classified.
  count_unit_margin: 3,
  unanswered: {
    loci: [
      {
        locus_id: 'FXS_FMR1',
        name: 'FMR1',
        genes: ['FMR1'],
        disease: 'Fragile X syndrome',
        no_call: [],
        not_in_file: ['PROBAND'],
      },
      {
        locus_id: 'FRDA_FXN',
        name: 'FXN',
        genes: ['FXN'],
        disease: 'Friedreich ataxia',
        no_call: ['PROBAND'],
        not_in_file: ['MOTHER'],
      },
      {
        locus_id: 'HD_HTT',
        name: 'HTT',
        genes: ['HTT'],
        disease: 'Huntington disease',
        no_call: [],
        not_in_file: ['MOTHER'],
      },
    ],
    weak_evidence_loci: [
      {
        locus_id: 'TOF_TBX1',
        name: 'TBX1',
        genes: ['TBX1'],
        disease: 'Tetralogy of Fallot',
        no_call: [],
        not_in_file: ['MOTHER', 'PROBAND'],
      },
    ],
    without_calls: ['PROBAND_M'],
    targeted: false,
  },
  loci: [
    {
      locus_id: 'HD_HTT',
      gene: 'HTT',
      disease: 'Huntington disease',
      inheritance: 'AD',
      chrom: 'chr4',
      start: 3074876,
      end: 3074933,
      motif: 'CAG',
      thresholds: {
        intermediate_min: 27,
        premutation_min: null,
        pathogenic_min: 36,
        benign_min: null,
        benign_max: null,
        pathogenic_max: null,
      },
      status: 'pathogenic',
      count_units: {
        count_offset: 0,
        reason: 'Report 7',
        updated_by: 'qa-lead',
        updated_at: '2026-10-15T09:00:00+00:00',
      },
      calls: [
        {
          sample: 'PROBAND',
          genotype: '0/1',
          status: 'pathogenic',
          inheritance_reading: null,
          parental_fit: null,
          note: null,
          alleles: [
            {
              repeat_count: 18,
              trgt_repeat_count: 18,
              bp_length: 54,
              length_range: null,
              support_reads: null,
              purity: null,
              methylation: null,
              interruption_label: null,
              status: 'normal',
              count_unit_warning: null,
              parents: null,
            },
            {
              repeat_count: 40,
              trgt_repeat_count: 40,
              bp_length: 120,
              length_range: '117-126',
              support_reads: 12,
              purity: 0.98,
              methylation: null,
              interruption_label: null,
              status: 'pathogenic',
              count_unit_warning: null,
              parents: null,
            },
          ],
        },
      ],
    },
    {
      // A grey-zone 53, marked: a premutation of 55 can read 53.
      locus_id: 'FXS_FMR1',
      gene: 'FMR1',
      disease: 'Fragile X syndrome',
      inheritance: 'XLD',
      chrom: 'chrX',
      start: 147912049,
      end: 147912111,
      motif: 'CGG',
      thresholds: {
        intermediate_min: 45,
        premutation_min: 55,
        pathogenic_min: 201,
        benign_min: 5,
        benign_max: 44,
        pathogenic_max: 2000,
      },
      status: 'intermediate',
      count_units: { count_offset: 0, reason: null, updated_by: null, updated_at: null },
      calls: [
        {
          sample: 'MOTHER',
          genotype: '1/2',
          status: 'intermediate',
          inheritance_reading: null,
          parental_fit: null,
          note: null,
          alleles: [
            {
              repeat_count: 30,
              trgt_repeat_count: 30,
              bp_length: 90,
              length_range: '87-96',
              support_reads: 20,
              purity: 0.98,
              methylation: null,
              interruption_label: null,
              status: 'normal',
              count_unit_warning: null,
              parents: null,
            },
            {
              repeat_count: 53,
              trgt_repeat_count: 53,
              bp_length: 159,
              length_range: '156-165',
              support_reads: 18,
              purity: 0.98,
              methylation: null,
              interruption_label: null,
              status: 'intermediate',
              count_unit_warning: {
                repeat_count: 53,
                margin: 3,
                boundaries: [{ repeat_count: 55, status: 'premutation' }],
              },
              parents: null,
            },
          ],
        },
      ],
    },
  ],
};

export const SIGNED_PARAPHASE: SnapshotParaphase = {
  catalogue: { regions: 14, digest: '0123456789abcdef' },
  unanswered: {
    loci: [
      {
        locus_id: 'strc',
        name: 'STRC',
        genes: ['STRC'],
        disease: 'Autosomal recessive hearing loss 16',
        no_call: [],
        not_in_file: ['PROBAND'],
      },
    ],
    weak_evidence_loci: [],
    without_calls: ['MOTHER', 'PROBAND_M'],
    targeted: true,
  },
  genes: [
    {
      gene: 'SMN1',
      region_id: 'smn1_smn2',
      region: 'SMN1/SMN2',
      medically_relevant: true,
      status_rule: { field: 'smn1_cn', pathogenic: { eq: 0 }, carrier: { eq: 1 }, normal: { gte: 2 } },
      allele_rule: null,
      expected_copy_number: { smn1_cn: [1, 1] },
      samples: [
        {
          sample: 'PROBAND',
          status: 'carrier',
          copy_number_signal: true,
          total_cn: 3,
          gene_cn: 1,
          highest_total_cn: 3,
          sample_sex: 'male',
          copy_number: [{ key: 'smn1_cn', label: 'SMN1 CN', value: 1 }],
          fusion_count: null,
          allele_reading: null,
          loaded_at: '2026-10-02T00:00:00+00:00',
        },
      ],
    },
    {
      gene: 'GBA',
      region_id: 'gba',
      region: 'GBA/GBAP1',
      medically_relevant: true,
      status_rule: null,
      allele_rule: null,
      expected_copy_number: null,
      samples: [],
    },
    {
      gene: 'RCCX',
      region_id: 'rccx',
      region: 'RCCX module',
      medically_relevant: true,
      status_rule: null,
      allele_rule: {
        field: 'annotated_alleles',
        alleles: 2,
        phasing_field: 'phasing_success',
        normal: ['WT', 'pseudogene_deletion'],
        normal_prefixes: ['duplication_WT_plus_'],
      },
      expected_copy_number: { total_cn: [2, 2] },
      samples: [
        {
          sample: 'PROBAND',
          status: 'review',
          copy_number_signal: false,
          total_cn: 4,
          gene_cn: null,
          highest_total_cn: 4,
          sample_sex: 'male',
          copy_number: [{ key: 'total_cn', label: 'Total CN', value: 4 }],
          fusion_count: null,
          allele_reading: { alleles: ['WT', 'deletion_P31L,G111Vfs'], phasing_success: true },
          loaded_at: '2026-10-02T00:00:00+00:00',
        },
      ],
    },
  ],
};

// What each coverage track held (signed_record_sections.coverage_tracks).
export const SIGNED_COVERAGE_TRACKS: SnapshotCoverageTracks = {
  tracks: [
    {
      sample: 'MOTHER',
      source: 'web',
      content: 'unknown',
      files: [
        {
          file: 'MOTHER.bed',
          rows: 2,
          loaded_at: '2026-10-01T09:00:00+00:00',
          loaded_from: 'package',
          declared: 'unknown',
          normalization: null,
        },
      ],
    },
    {
      sample: 'PROBAND',
      source: 'web',
      content: 'read_depth',
      files: [
        {
          file: 'PROBAND.upload.bed',
          rows: 1200,
          loaded_at: '2026-10-02T09:00:00+00:00',
          loaded_from: 'upload',
          declared: 'read_depth',
          normalization: null,
        },
      ],
    },
    {
      sample: 'PROBAND',
      source: 'wisecondorx',
      content: 'log2_ratio',
      files: [
        {
          file: 'PROBAND_bins.bed',
          rows: 3000,
          loaded_at: '2026-10-01T09:00:00+00:00',
          loaded_from: 'package',
          declared: null,
          normalization: null,
        },
      ],
    },
  ],
};

// How deep each member was read over the panels' genes (gene_coverage.gene_coverage_record).
export const SIGNED_GENE_COVERAGE: SnapshotGeneCoverage = {
  limits: { assessed_from: 20, not_assessed_below: 10, assessed_profile: 'long_read_wgs', not_assessed_profile: null },
  gene_count: 120,
  missing_panels: [],
  samples: [
    {
      sample: 'PROBAND',
      file: 'PROBAND.regions.bed.gz',
      region_length: 500,
      loaded_at: '2026-10-01T09:00:00+00:00',
      assessed: 117,
      partly: [
        { gene: 'GENEA', mean: 21.5, lowest: 14, measured_percent: 100 },
        { gene: 'GENEB', mean: 24, lowest: 22, measured_percent: 80 },
      ],
      not_assessed: ['GENEC'],
    },
  ],
  without_depth: ['MOTHER'],
};

// The members the analysis read (signed_record_sections.analysis_members): the proband sampled in
// blood and in a muscle biopsy, and her mother, with no tissue recorded.
export const SIGNED_MEMBERS: SnapshotMembers = {
  members: [
    {
      sample_id: 'MOTHER',
      role: 'mother',
      sex: 'female',
      clinical_status: 'unaffected',
      tissue: null,
      same_individual_as: [],
    },
    {
      sample_id: 'PROBAND',
      role: 'proband',
      sex: 'female',
      clinical_status: 'affected',
      tissue: 'blood',
      same_individual_as: ['PROBAND_M'],
    },
    {
      sample_id: 'PROBAND_M',
      role: 'relative',
      sex: 'female',
      clinical_status: 'unknown',
      tissue: 'muscle',
      same_individual_as: ['PROBAND'],
    },
  ],
};

// What the analysis was asked (signed_record_question.clinical_question): the proband's phenotype,
// and an indication whose region was found and one whose region was not.
export const SIGNED_QUESTION: SnapshotClinicalQuestion = {
  phenotypes: [
    {
      sample_id: 'PROBAND',
      terms: [
        { hpo_id: 'HP:0001249', label: 'Intellectual disability', status: 'present' },
        { hpo_id: 'HP:0001250', label: 'Seizure', status: 'present' },
        { hpo_id: 'HP:0001252', label: 'Hypotonia', status: 'absent' },
        { hpo_id: 'HP:0004322', label: 'Short stature', status: 'unknown' },
      ],
    },
  ],
  indications: [
    {
      label: 'Cystic fibrosis',
      roi_query: 'CFTR',
      roi: { label: 'CFTR', chrom: '7', start: 117480025, end: 117668665 },
      inheritance_model: 'AR',
      clear_donor: null,
      causal_variants: [
        { chr: '7', pos: 117559590, ref: 'ATCT', alt: 'A', name: 'c.1521_1523del', carried_by: 'both' },
      ],
      members: [
        { sample_id: 'MOTHER', clinical_status: 'unknown', carrier_status: 'carrier', carrier_type: 'proven', carrier_test: { variants: [1], report: 'R-1001' }, pgt_role: null },
        { sample_id: 'PROBAND', clinical_status: 'affected', carrier_status: 'unknown', carrier_type: null, carrier_test: null, pgt_role: 'index' },
        { sample_id: 'PROBAND_M', clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, pgt_role: null },
      ],
    },
    { label: 'Haemophilia A', roi_query: 'F8', roi: null, inheritance_model: 'XLR', clear_donor: 'sperm', causal_variants: [], members: [] },
    { label: 'NOGENE', roi_query: 'NOGENE', roi: null, inheritance_model: null, clear_donor: null, causal_variants: [], members: [] },
  ],
};

// The mtDNA analysis (signed_record_mito.mitochondrial_results): the proband's muscle with a reported
// variant and a deletion, and the mother without mtDNA data of her own.
export const SIGNED_MITOCHONDRIAL: SnapshotMitochondrial = {
  samples: [
    {
      sample_id: 'PROBAND',
      tissue: 'muscle',
      haplogroup: 'H1a1',
      mean_depth: 1840.5,
      min_depth: 210,
      depth_source: 'coverage BED',
      breadth: 1,
      contamination: 0.012,
      qc_status: 'warn',
      qc_notes: ['Contamination estimate is at or above the configured limit of 0.01.'],
    },
    {
      sample_id: 'MOTHER',
      tissue: null,
      haplogroup: null,
      mean_depth: null,
      min_depth: null,
      depth_source: null,
      breadth: null,
      contamination: null,
      qc_status: 'skip',
      qc_notes: [],
    },
  ],
  limits: {
    'mtdna.contamination': {
      warn_value: 0.01,
      error_value: 0.03,
      warn_profile_key: 'long_read_wgs',
      error_profile_key: 'default',
    },
  },
  heteroplasmy_threshold: 0.02,
  homoplasmy_threshold: 0.95,
  small_variant_count: 34,
  reported_variants: [
    {
      variant_id: 'MT-3243-A-G',
      label: 'm.3243A>G',
      levels: [
        {
          sample_id: 'PROBAND',
          heteroplasmy: 0.62,
          interval: { low: 0.592, high: 0.647 },
          depth: 1200,
          alt_depth: 744,
          zygosity: 'heteroplasmic',
        },
      ],
      maternal_transmission: 'mother_not_assessed',
      differs_between_tissues: false,
      rises_from_mother: false,
    },
  ],
  structural_variants: [
    {
      variant_id: 'SV-M-8482-13460-DEL',
      sv_type: 'DEL',
      start: 8482,
      end: 13460,
      length: 4978,
      genes: ['MT-ATP8', 'MT-ATP6'],
      source: 'mito_sv',
      filters: ['PASS'],
      calls: [{ sample_id: 'PROBAND', genotype: '0/1', heteroplasmy: 0.31, read_support: 372 }],
    },
  ],
};

// The homozygous stretches and the parental origin (family_homozygosity): the proband holds its
// mother's chromosome 15 twice, the father has none of 5 Mb or more, and the mother was not read.
export const SIGNED_HOMOZYGOSITY: FamilyHomozygosityOut = {
  status: 'assessed',
  message: null,
  callset: 'haplotypecaller',
  members: [
    {
      sample_id: 'PROBAND',
      message: '1 homozygous stretch of 5 Mb or more: 102.0 Mb, 3.5% of the 2,875.0 Mb read.',
      stretches: [{ chromosome: '15', start: 1, end: 101991189, het_share: 0.004, depth_ratio: 1.01 }],
      total_length: 101991189,
      read_length: 2875000000,
      share: 0.0355,
      not_read: [],
      relationships: [],
      relatedness:
        'No relationship of the parents is named, because half of the length or more lies on one chromosome: related parents usually leave stretches on several, uniparental disomy on one.',
      warning: null,
    },
    {
      sample_id: 'FATHER1',
      message: 'No homozygous stretch of 5 Mb or more.',
      stretches: [],
      total_length: 0,
      read_length: 2875000000,
      share: 0,
      not_read: [],
      relationships: [],
      relatedness: 'Too little to name a relationship of the parents, which does not show that they are unrelated.',
      warning: null,
    },
    {
      sample_id: 'MOTHER',
      message: 'Not read: the callset holds no call of this sample.',
      stretches: [],
      total_length: 0,
      read_length: 0,
      share: null,
      not_read: ['1', '2'],
      relationships: [],
      relatedness: null,
      warning: null,
    },
  ],
  trios: [
    {
      child: 'PROBAND',
      father: 'FATHER1',
      mother: 'MOTHER',
      read: true,
      message: "Both parents' alleles are seen on the other 21 autosomes read.",
      regions: [
        {
          chromosome: '15',
          start: 1,
          end: 101991189,
          parent: 'mother',
          sites: 1200,
          supporting: 1190,
          depth_ratio: 1.01,
          reading: 'possible_upd',
          deletions: [],
          message:
            'Chromosome 15, 0.0 to 102.0 Mb: at 1,190 of the 1,200 sites that can tell, PROBAND shows only MOTHER’s allele. Confirm it by another method.',
        },
      ],
      not_read: [],
    },
  ],
  expected: 'Expected share of the autosomes: 6.25% for a child of first cousins.',
  not_shown: 'Not shown: mosaic uniparental disomy, stretches and regions shorter than 5 Mb, chromosome X.',
  chromosome_lengths: { '15': 101991189 },
  limits: {
    window: 100000,
    min_length: 5000000,
    max_gap: 10000000,
    min_genotype_quality: 20,
    min_depth: 8,
    min_window_snvs: 10,
    min_homozygous_share: 0.88,
    min_one_parent_share: 0.9,
    min_one_parent_sites: 20,
    max_deletion_depth: 0.75,
    min_named_share: 0.015625,
    max_one_chromosome_share: 0.5,
    warning_share: 0.125,
  },
};

export const SIGNED_ANALYSIS: Pick<
  ReportSnapshot,
  | 'record_format'
  | 'record_statement'
  | 'members'
  | 'clinical_question'
  | 'variant_descriptions'
  | 'second_hits'
  | 'unreported_pathogenic'
  | 'marked_searches'
  | 'requested_panels'
  | 'known_pathogenic'
  | 'gene_panels'
  | 'reference_data'
  | 'repeat_expansions'
  | 'paraphase'
  | 'mitochondrial'
  | 'homozygosity'
  | 'coverage_tracks'
  | 'gene_coverage'
  | 'package_intake'
> = {
  record_format: 'coga-signed-record/1',
  record_statement: SIGNED_STATEMENT,
  members: SIGNED_MEMBERS,
  clinical_question: SIGNED_QUESTION,
  variant_descriptions: SIGNED_VARIANT_DESCRIPTIONS,
  second_hits: { cut_offs: null, pairs: [] },
  unreported_pathogenic: { variants: [], one_partner_only: 0 },
  marked_searches: { searches: [] },
  requested_panels: null,
  known_pathogenic: null,
  gene_panels: SIGNED_GENE_PANELS,
  reference_data: SIGNED_REFERENCE_DATA,
  repeat_expansions: SIGNED_REPEAT_EXPANSIONS,
  paraphase: SIGNED_PARAPHASE,
  mitochondrial: SIGNED_MITOCHONDRIAL,
  homozygosity: SIGNED_HOMOZYGOSITY,
  coverage_tracks: SIGNED_COVERAGE_TRACKS,
  gene_coverage: SIGNED_GENE_COVERAGE,
  package_intake: { deliveries: [] },
};

// The same repeat expansions with QA's correction of −1 at HTT, which TRGT reads one above the
// usual count: TRGT's 19 and 41 were classified as 18 and 40 (CLIN-57).
export const SIGNED_REPEAT_EXPANSIONS_WITH_CORRECTION: SnapshotRepeatExpansions = {
  ...SIGNED_REPEAT_EXPANSIONS,
  loci: SIGNED_REPEAT_EXPANSIONS.loci.map((locus) =>
    locus.locus_id === 'HD_HTT'
      ? {
          ...locus,
          count_units: { ...locus.count_units, count_offset: -1 },
          calls: locus.calls.map((call) => ({
            ...call,
            alleles: call.alleles.map((allele) => ({
              ...allele,
              trgt_repeat_count: allele.repeat_count === null ? null : allele.repeat_count + 1,
            })),
          })),
        }
      : locus,
  ),
};

// A PGT family's indication and its embryo calls at the ROI, as its record freezes them
// (backend/app/services/pgt_analysis.py, the snapshot key pgt_analysis).
export const SIGNED_PGT_INDICATION: PgtIndicationOut = {
  position: 1,
  label: 'GENE1',
  region_of_interest: { query: 'GENE1', label: 'GENE1', source: 'gene', chrom: '7', start: 30500000, end: 30600000 },
  window: { chrom: '7', start: 29500000, end: 31600000 },
  inheritance_model: 'AD',
  clear_donor: null,
  causal_variants: [{ chr: '7', pos: 30550000, ref: 'G', alt: 'A', name: 'c.10G>A', carried_by: 'father' }],
  causal_variants_outside: [],
  members: [
    { sample: 'E1', person_id: 'E1', role: 'embryo', parent_side: null, parents: ['FATHER', 'MOTHER'], open_sides: [], parents_related: null, sex: 'female', affected: false, clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: null },
    { sample: 'E2', person_id: 'E2', role: 'embryo', parent_side: null, parents: ['FATHER', 'MOTHER'], open_sides: [], parents_related: null, sex: 'und', affected: false, clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: null },
    { sample: 'E3', person_id: 'E3', role: 'embryo', parent_side: null, parents: ['FATHER', 'MOTHER'], open_sides: [], parents_related: null, sex: 'female', affected: false, clinical_status: 'unknown', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: null },
    { sample: 'FATHER', person_id: 'FATHER', role: 'father', parent_side: 'paternal', parents: [], open_sides: [], parents_related: null, sex: 'male', affected: true, clinical_status: 'affected', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: 'affected_or_at_risk' },
    { sample: 'INDEX', person_id: 'INDEX', role: 'proband', parent_side: null, parents: ['FATHER', 'MOTHER'], open_sides: [], parents_related: null, sex: 'female', affected: true, clinical_status: 'affected', carrier_status: 'unknown', carrier_type: null, carrier_test: null, risk_state: 'affected_or_at_risk' },
    { sample: 'MOTHER', person_id: 'MOTHER', role: 'mother', parent_side: 'maternal', parents: [], open_sides: [], parents_related: null, sex: 'female', affected: false, clinical_status: 'unaffected', carrier_status: 'not_carrier', carrier_type: null, carrier_test: null, risk_state: 'uninformative' },
  ],
  disease_haplotype_resolved: true,
  disease_haplotypes: [
    {
      origin: 'paternal',
      homolog: '1',
      kind: 'dominant',
      read_from: [
        { sample: 'FATHER', status: 'affected', homologs: ['0', '1'], recombinations: [] },
        { sample: 'INDEX', status: 'affected', homologs: ['1'], recombinations: [] },
      ],
    },
  ],
  contradictions: [],
  gated_members: [],
  unused_relatives: [],
  carrier_tests_of: [],
  phase_corrections: [
    { parent: 'FATHER', side: 'father', chr: '7', position: 30400000, end: 30450000, children_switching: 3, children: 3 },
  ],
  embryos: [
    {
      sample: 'E1',
      sex: 'female',
      call: 'affected_or_at_risk',
      roi_not_covered: false,
      undecided_sides: [],
      sex_dependent: null,
      one_side: null,
      inherited: [
        { origin: 'maternal', homolog: '0', start: 29000000, end: 32000000 },
        { origin: 'paternal', homolog: '1', start: 29000000, end: 32000000 },
      ],
      recombinations: [],
      qc: {
        informative_sites: 40,
        mendel_errors: 1,
        mendel_rate: 0.025,
        paternal_markers: 22,
        maternal_markers: 18,
        paternal_markers_left: 10,
        paternal_markers_right: 12,
        maternal_markers_left: 8,
        maternal_markers_right: 9,
        paternal_discordance: 0.01,
        maternal_discordance: 0.02,
        paternal_block_markers: 9,
        maternal_block_markers: 7,
        paternal_block_discordance: 0,
        maternal_block_discordance: 0,
      },
      qc_verdict: {
        status: 'warning',
        sides: ['paternal'],
        findings: [
          { measure: 'informative_sites', value: 40, threshold: 50, flank: null },
          { measure: 'mendel_rate', value: 0.025, threshold: 0.02, flank: null },
        ],
      },
      mixed_homologs: [],
      markers_off_block: [],
      sides_without_markers: [],
    },
    {
      sample: 'E2',
      sex: 'und',
      call: 'uninformative',
      roi_not_covered: true,
      undecided_sides: [],
      sex_dependent: null,
      one_side: null,
      inherited: [],
      recombinations: [30550000],
      qc: null,
      qc_verdict: { status: 'not_counted', sides: ['paternal'], findings: [] },
      mixed_homologs: [],
      markers_off_block: [],
      sides_without_markers: [],
    },
    {
      sample: 'E3',
      sex: 'female',
      call: 'unaffected_non_carrier',
      roi_not_covered: false,
      undecided_sides: [],
      sex_dependent: null,
      one_side: null,
      inherited: [
        { origin: 'maternal', homolog: '1', start: 29000000, end: 32000000 },
        { origin: 'paternal', homolog: '0', start: 29000000, end: 32000000 },
      ],
      recombinations: [],
      qc: {
        informative_sites: 120,
        mendel_errors: 0,
        mendel_rate: 0,
        paternal_markers: 40,
        maternal_markers: 35,
        paternal_markers_left: 20,
        paternal_markers_right: 20,
        maternal_markers_left: 17,
        maternal_markers_right: 18,
        paternal_discordance: 0,
        maternal_discordance: 0,
        paternal_block_markers: 16,
        maternal_block_markers: 14,
        paternal_block_discordance: 0,
        maternal_block_discordance: 0,
      },
      qc_verdict: { status: 'pass', sides: ['paternal'], findings: [] },
      mixed_homologs: [],
      markers_off_block: [],
      sides_without_markers: [],
    },
  ],
  blocks_read: 6,
  blocks_digest: 'abcdef0123456789',
  markers_truncated: false,
};

// The analysis of that one indication: each embryo's combined call is its call there.
export const SIGNED_PGT_ANALYSIS: PgtAnalysisOut = {
  indications: [SIGNED_PGT_INDICATION],
  combined: [
    {
      sample: 'E1',
      sex: 'female',
      call: 'affected_or_at_risk',
      indications: [1],
      conclusion: pgtConclusion({
        results: [
          { position: 1, label: 'GENE1', call: 'affected_or_at_risk', one_side: null, result: 'affected_or_at_risk' },
        ],
        chromosomes: 'abnormal',
        note: 'Trisomy 21.',
      }),
    },
    { sample: 'E2', sex: 'und', call: 'uninformative', indications: [1], conclusion: null },
    {
      sample: 'E3',
      sex: 'female',
      call: 'unaffected_non_carrier',
      indications: [1],
      conclusion: pgtConclusion({ updated_by: 'lab-signer' }),
    },
  ],
  // A trisomy both callers call, an embryo without a large gain or loss, and one without segments.
  copy_number: {
    longer_than: 10_000_000,
    embryos: [
      pgtEmbryoCopyNumber({ sample: 'E1', changes: [TRISOMY_21], shorter_calls: 2 }),
      pgtEmbryoCopyNumber({ sample: 'E2', callers: [pgtSegmentCaller({ karyotype: 'XY', unread_chromosomes: ['22'] })] }),
      pgtEmbryoCopyNumber({ sample: 'E3', callers: [] }),
    ],
  },
  pipeline_reading: {
    parent: 'FATHER',
    haplotypes: [
      { haplotype: 'H1', affected: 0, normal: 500 },
      { haplotype: 'H2', affected: 400, normal: 0 },
    ],
    conclusion: 'FATHER: H1 is normal haplotype and H2 is affected haplotype.',
  },
  inputs: {
    haplotype_sources: [
      { sample: 'E1', source: 'glimpse2', filename: 'family.vcf.gz', blocks: 30, loaded_at: '2026-10-01T09:00:00+00:00' },
      { sample: 'FATHER', source: 'glimpse2', filename: 'family.vcf.gz', blocks: 12, loaded_at: '2026-10-01T09:00:00+00:00' },
    ],
    blocks_outdated: false,
  },
  rules: {
    window_flank: 1000000,
    recombination_flank: 250000,
    phase_switch_uncertainty: 2000000,
    // The phasing-QC thresholds each embryo's verdict was made against (pgt_embryo_qc.py).
    qc_thresholds: {
      min_informative_sites: 50,
      max_mendel_rate: 0.02,
      min_markers_per_flank: 6,
      max_marker_discordance: 0.1,
      min_discordance_markers: 20,
    },
  },
};

// A monogenic NIPT family's NIPT results, as its record freezes them
// (backend/app/services/signed_record_nipt.py, the snapshot key nipt).
export const SIGNED_NIPT_RECESSIVE_GENE: SnapshotNiptRecessiveGene = {
  gene: 'GENEB',
  status: 'unaffected',
  mode: 'autosomal',
  risk: 0.0001,
  carrier_probability: 0.0198,
  unaffected_probability: 0.9801,
  risk_uses_prior: true,
  maternal_variant_id: null,
  paternal_variant_id: null,
  maternal: [],
  paternal: [],
};

export const SIGNED_NIPT: SnapshotNipt = {
  samples: { father: 'FATHER1', maternal_plasma: 'CFDNA1', fetuses: [] },
  analysis: 'monogenic_nipt:ZW1',
  multiple_pregnancy_note: null,
  fetal_fraction: {
    ff: 0.0,
    ff_computed: null,
    ff_median: 0.05,
    ci_low: null,
    ci_high: null,
    n_sites: 3,
    method: 'category7_pooled',
    low_confidence: true,
    vaf_q05: null,
    vaf_q95: null,
    status: 'fail',
    message: 'Not estimated, from 3 category-7 sites (an estimate needs at least 5).',
  },
  de_novo_window: null,
  category_counts: { '7': 3, '1': 0 },
  filter_counts: { total_in: 10, failed_quality: 2, failed_artifact: 0, passed: 8, paternal_only: 2 },
  quality_failures: { low_vaf: 2, few_alt_reads: 1 },
  checks: {
    expected_fetal_reads: {
      status: 'fail',
      message: '30 expected fetal reads (median target depth 600x times half the fetal fraction of 10.0%), below 40.',
      expected_reads: 30,
      median_depth: 600,
      fetal_fraction: 0.1,
      metric: 'mnipt.expected_fetal_reads',
      warn_value: null,
      error_value: 40,
      provisional: true,
    },
    paternity: {
      status: 'warn',
      message: 'Too few paternal-informative sites.',
      hom_alt_transmitted: 2,
      hom_alt_not_transmitted: 1,
      het_transmitted: 1,
      het_not_transmitted: 1,
      hom_alt_rate: null,
      het_rate: null,
    },
    fetal_sex: {
      call: 'indeterminate',
      status: 'warn',
      message: 'Indeterminate.',
      paternal_x: 'indeterminate',
      x_transmitted: 1,
      x_not_transmitted: 1,
      informative_sites: 2,
      chry: 'indeterminate',
      chry_profile: null,
      chry_fetal_fraction: null,
    },
    plasma_sample: { status: 'fail', message: 'Male DNA.', profile: 'male', x_ratio: 0.5, y_ratio: 0.5, y_targets: 10 },
  },
  target_coverage: null,
  diagnostic_panel: null,
  panel_target_coverage: null,
  diagnostic_candidates: null,
  coverage_notes: null,
  variants: [
    {
      variant_id: '7-400-C-T',
      source: 'nipt',
      chrom: '7',
      position: 400,
      ref: 'C',
      alt: 'T',
      genes: ['GENEB'],
      category: null,
      category_label: 'undetermined',
      maternal_state: 'hom_ref',
      fetal_inheritance: 'paternal_not_transmitted',
      expected_vaf: 0.1,
      observed_vaf: 0,
      confidence: 0.99,
      runner_up_category: null,
      runner_up_confidence: null,
      paternal_transmission_probability: 0.000001,
      maternal_allele_probability: null,
      fetal_hom_alt_probability: null,
      fetal_genotype_posterior: null,
      flags: [],
      quality_failures: [],
      plasma: { alt_reads: 0, depth: 1500, depth_estimated: true },
      father: { state: 'het', vaf: 0.5, depth: 300 },
      de_novo: null,
      recurrence: {
        carriers: 5,
        maternal: 1,
        paternal_low_vaf: 0,
        unexplained_low_vaf: 4,
        unexplained_median_vaf: 0.012,
        protection: 'clinvar',
      },
    },
  ],
  not_classified: [
    { variant_id: '7-300-A-G', reason: 'artifact_list' },
    { variant_id: '7-500-G-A', reason: 'no_plasma_call' },
  ],
  recessive_genes: [SIGNED_NIPT_RECESSIVE_GENE],
  inputs: {
    target_tables: [],
    artifact_list: { assay_key: 'mnipt-v1', entries: 3, digest: 'd'.repeat(64), removed: 1, kept: [{ variant_id: '7-300-A-G', reason: 'ClinVar pathogenic' }] },
  },
  model: {
    reference: 'R NIPT-M v0.7.3',
    overdispersion: 0.01,
    maternal_het_bias: 0.5,
    background_error_rate: 0.001,
    maternal_allele_vaf_boundary: 0.25,
    quality_filter: { min_depth: 50 },
    fetal_fraction: { hard_floor: 0.02, min_sites: 5, max_ci_halfwidth: 0.05 },
  },
};

// Without a per-target table, the notes of the coverage check over the coverage tracks, word for
// word, with what the check ran for, as frozen (owner decision of 2026-10-28).
export const SIGNED_NIPT_COVERAGE_NOTES: SnapshotNiptCoverageNotes = {
  gene: null,
  panel: null,
  regions: [{ label: 'GENEA locus', chrom: '7', start: 1, end: 1000 }],
  notes: [
    'CFDNA1: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as depth.',
    'CFDNA1: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth.',
  ],
};

// The drift check's entries and a sequencing-QC metric outside its cut-offs, as a record holds them.

/** A small-variant classification's drift entry, as the drift check lists it. */
export const driftEntry = (
  item: Pick<SnapshotClassificationDrift, 'variant_id' | 'status'> & Partial<SnapshotClassificationDrift>,
): SnapshotClassificationDrift => ({
  acmg_class: null,
  classified_by: null,
  classified_at: null,
  annotation_version_from: null,
  annotation_version_to: null,
  clinvar_coga_from: null,
  clinvar_coga_to: null,
  changed: [],
  evidence_from: null,
  evidence_to: null,
  ...item,
});

export const structuralEvidence = (evidence: Partial<SnapshotStructuralEvidence>): SnapshotStructuralEvidence => ({
  source: null,
  sv_type: 'DEL',
  chrom: '18',
  start: 55000000,
  end: 55400000,
  sv_len: null,
  remote_chrom: null,
  remote_start: null,
  gene_symbols: [],
  gene_count: 0,
  gene_count_tier: '3A',
  dosage: null,
  inheritance: null,
  parents: [],
  annotation_hash: 'h',
  ...evidence,
});

export const structuralDriftEntry = (
  item: Pick<SnapshotStructuralClassificationDrift, 'variant_id' | 'status'> & Partial<SnapshotStructuralClassificationDrift>,
): SnapshotStructuralClassificationDrift => ({
  classification: null,
  cnv_class: null,
  classified_by: null,
  classified_at: null,
  changed: [],
  evidence_from: null,
  evidence_to: null,
  ...item,
});

export const SIGNED_COVERAGE_METRIC = {
  metric_key: 'mean_coverage',
  label: 'Mean coverage',
  unit: '×',
  direction: 'lower_is_worse',
  value: 18,
  warn_value: 20,
  error_value: 10,
  verdict: 'warn',
  warn_profile_key: 'default',
  error_profile_key: 'default',
} satisfies SnapshotQcMetric;
