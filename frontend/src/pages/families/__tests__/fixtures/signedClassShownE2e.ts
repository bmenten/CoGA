// What the API served in backend/tests/e2e/test_e2e_signed_class_shown.py on real Postgres and ClickHouse (the golden trio, synthetic): the live report's lists of reported variants, the record it signed, the record signed after a class changed. FamilyReportPage.test.tsx renders each. Rebuilt by hand from that test's responses. The two records satisfy the signed record's contract (`ReportSnapshot`), so a
// fixture the contract has moved away from fails to type-check. Of the loci and regions without an answer, each record
// here keeps one.

import type { ReportSnapshot, UnansweredLociOut } from '../../../../lib/apiSchema.generated';

const UNANSWERED_REPEATS: UnansweredLociOut = {
  loci: [
    {
      locus_id: "FXS_FMR1",
      name: "FMR1",
      genes: ["FMR1"],
      disease: "Fragile X syndrome",
      no_call: [],
      not_in_file: ["FATHER", "MOTHER", "PROBAND"]
    }
  ],
  weak_evidence_loci: [],
  without_calls: [],
  targeted: false
};

const UNANSWERED_PARAPHASE: UnansweredLociOut = {
  loci: [
    {
      locus_id: "smn1_smn2",
      name: "SMN1/SMN2",
      genes: ["SMN1", "SMN2"],
      disease: "Spinal muscular atrophy",
      no_call: [],
      not_in_file: ["PROBAND"]
    }
  ],
  weak_evidence_loci: [],
  without_calls: ["FATHER", "MOTHER"],
  targeted: false
};

const SIGNED_SNAPSHOT = {
  drift: {
    checked: 4,
    drifted: [
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-3000-G-A",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      },
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-4000-T-C",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      },
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-5000-A-T",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      }
    ],
    drifted_count: 3
  },
  modules: [
    {
      key: "assembly",
      label: "Reference assembly",
      layer: "reference",
      detail: "2013-12-17",
      version: "GRCh38",
      by_modality: null
    },
    {
      key: "hpo",
      label: "HPO",
      layer: "reference",
      detail: "2026-02-16",
      version: "hp/releases/2026-02-16",
      by_modality: null
    }
  ],
  version: 5,
  assembly: "GRCh38",
  software: {
    git_sha: "unknown",
    version: "0.1.0-dev"
  },
  family_id: "FAM_TRIO",
  family_purpose: "patient",
  request_id: null,
  paraphase: {
    genes: [
      {
        gene: "GBA",
        region: "GBA",
        samples: [
          {
            sample: "PROBAND",
            status: "review",
            gene_cn: null,
            total_cn: 2,
            loaded_at: "2026-11-10T11:28:18.527372+00:00",
            sample_sex: "male",
            copy_number: [
              {
                key: "total_cn",
                label: "Total CN",
                value: 2.0
              },
              {
                key: "gene_cn",
                label: "Gene CN",
                value: null
              },
              {
                key: "highest_total_cn",
                label: "Highest total CN",
                value: 2.0
              }
            ],
            fusion_count: null,
            highest_total_cn: 2,
            copy_number_signal: true,
            allele_reading: null
          }
        ],
        region_id: "gba",
        status_rule: null,
        medically_relevant: true,
        expected_copy_number: {
          total_cn: [
            2.0,
            2.0
          ]
        },
        allele_rule: null
      }
    ],
    catalogue: {
      digest: "938a6569361f97f4fd56c08c05d9f56dde3aa0588b83f9d362ff8db02bb6c86a",
      regions: 14
    },
    unanswered: UNANSWERED_PARAPHASE
  },
  sample_qc: {
    notes: [
      "The callset covers part of the genome: its sites lie on 1 of the 22 autosomes, so the checks read only that part.",
      "Only 6 autosomal sites were available; relatedness estimates may be unreliable.",
      "Sex could not be checked for samples FATHER, MOTHER and PROBAND. A check that could not run counts as a warning, not a pass."
    ],
    sex_checks: [
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "FATHER",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "male"
      },
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "MOTHER",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "female"
      },
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "PROBAND",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "male"
      }
    ],
    application: "wgs",
    overall_status: "warn",
    autosomal_sites: 6,
    fetal_sex_check: null,
    genotype_source: "clair3",
    paternity_check: null,
    contamination: [],
    mendelian_checks: [
      {
        child: "PROBAND",
        status: "warn",
        message: "Too few informative sites for a reliable estimate (2/6 sites (33.33%)).",
        parents: [
          "FATHER",
          "MOTHER"
        ],
        mendel_rate: 0.3333333333333333,
        mendel_errors: 2,
        informative_sites: 6
      }
    ],
    application_label: "Long-read WGS family",
    category_qc_check: null,
    relatedness_checks: [
      {
        status: "warn",
        kinship: 0.0,
        message: "Too few shared sites to assess relatedness (kinship 0.000, IBS0 0.00%, 6 sites).",
        sample_a: "FATHER",
        sample_b: "MOTHER",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "unrelated",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      },
      {
        status: "warn",
        kinship: 0.14285714285714285,
        message: "Too few shared sites to assess relatedness (kinship 0.143, IBS0 0.00%, 6 sites).",
        sample_a: "FATHER",
        sample_b: "PROBAND",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "parent-child",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      },
      {
        status: "warn",
        kinship: 0.3333333333333333,
        message: "Too few shared sites to assess relatedness (kinship 0.333, IBS0 0.00%, 6 sites).",
        sample_a: "MOTHER",
        sample_b: "PROBAND",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "parent-child",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      }
    ],
    application_summary: "Full pedigree QC on the SNV call set: sex concordance, relatedness vs the pedigree, and the Mendelian-error rate for parent-child pairs."
  },
  gene_panels: {
    applied: []
  },
  generated_at: "2026-11-10T11:28:19.526199+00:00",
  sequencing_qc: {
    analyses: {},
    unavailable: null
  },
  signed_out_by: "admin",
  package_intake: {
    deliveries: []
  },
  reference_data: {
    clinical_cnvs: null,
    gene_reference: {
      genes: [
        "BRCA2",
        "GENE_CH",
        "GENE_DENOVO",
        "GENE_PATH"
      ],
      sources: [],
      not_in_reference: [
        "BRCA2",
        "GENE_CH",
        "GENE_DENOVO",
        "GENE_PATH"
      ]
    },
    clinvar_coga: null
  },
  acknowledged_qc: true,
  gene_coverage: {
    limits: { assessed_from: 20, not_assessed_below: 10, assessed_profile: null, not_assessed_profile: null },
    gene_count: 0,
    missing_panels: [],
    samples: [],
    without_depth: ["FATHER", "MOTHER", "PROBAND"]
  },
  mitochondrial: {
    samples: [],
    limits: {},
    heteroplasmy_threshold: 0.02,
    homoplasmy_threshold: 0.95,
    small_variant_count: 0,
    reported_variants: [],
    structural_variants: [],
  },
  homozygosity: {
    status: "not_assessed",
    message: "Not assessed: only the small variants of a whole-genome analysis are read.",
    callset: null,
    members: [],
    trios: [],
    expected:
      "Expected share of the autosomes: 6.25% for a child of first cousins, 12.5% of second-degree relatives (half-siblings, uncle and niece, aunt and nephew, or grandparent and grandchild), and 25% of first-degree relatives (parent and child, or brother and sister). A relationship is named when the measured share lies between half and twice its own.",
    not_shown:
      "Not shown: mosaic uniparental disomy, stretches and regions shorter than 5 Mb, chromosome X, and, without both parents, uniparental disomy that leaves no homozygous stretch. An empty result excludes neither uniparental disomy nor related parents.",
    chromosome_lengths: {},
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
      warning_share: 0.125
    }
  },
  coverage_tracks: {
    tracks: [
      {
        files: [
          {
            file: "FATHER.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.540121+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "FATHER",
        source: "web",
        content: "unknown"
      },
      {
        files: [
          {
            file: "MOTHER.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.554741+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "MOTHER",
        source: "web",
        content: "unknown"
      },
      {
        files: [
          {
            file: "PROBAND.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.568834+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "PROBAND",
        source: "web",
        content: "unknown"
      }
    ]
  },
  record_statement: "This record is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to this record by its report code.",
  members: {
    members: [
      { sample_id: "FATHER", role: "father", sex: "male", clinical_status: "unaffected", tissue: null, same_individual_as: [] },
      { sample_id: "MOTHER", role: "mother", sex: "female", clinical_status: "unaffected", tissue: null, same_individual_as: [] },
      { sample_id: "PROBAND", role: "proband", sex: "male", clinical_status: "affected", tissue: null, same_individual_as: [] }
    ]
  },
  clinical_question: { phenotypes: [], indications: [] },
  structural_drift: {
    checked: 2,
    drifted: [
      {
        status: "no_snapshot",
        cnv_class: null,
        variant_id: "1-20000-20000-BND-5-3000000-3000000",
        classification: null,
        classified_by: null,
        classified_at: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      }
    ],
    drifted_count: 1
  },
  import_incomplete: null,
  import_unfinished: {},
  paraphase_reviews: [],
  repeat_expansions: {
    loci: [
      {
        end: 3074933,
        gene: "HTT",
        calls: [
          {
            note: null,
            sample: "FATHER",
            status: "normal",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              }
            ],
            genotype: "0/0"
          },
          {
            note: null,
            sample: "MOTHER",
            status: "normal",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              }
            ],
            genotype: "0/0"
          },
          {
            note: null,
            sample: "PROBAND",
            status: "pathogenic",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "pathogenic",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 40,
                support_reads: null,
                trgt_repeat_count: 40,
                count_unit_warning: null,
                interruption_label: "CAG 40 + CAA 2",
                parents: null
              }
            ],
            genotype: "0/1"
          }
        ],
        chrom: "4",
        motif: "CAG",
        start: 3074876,
        status: "pathogenic",
        disease: "Huntington disease",
        locus_id: "HD_HTT",
        thresholds: {
          benign_max: 26,
          benign_min: 6,
          pathogenic_max: 250,
          pathogenic_min: 36,
          premutation_min: null,
          intermediate_min: 27
        },
        count_units: {
          reason: null,
          updated_at: null,
          updated_by: null,
          count_offset: 0
        },
        inheritance: "AD"
      }
    ],
    catalogue: {
      loci: 96,
      digest: "f0f16628ba90be83f5a1e7af2cd8f1dfa995f769eb9c2ad6d73cc02148cb9ecb",
      sources: [
        "CoGA built-in",
        "STRchive"
      ]
    },
    count_unit_margin: 3,
    unanswered: UNANSWERED_REPEATS
  },
  reported_variants: [
    {
      acmg: {
        criteria: [
          {
            code: "PVS1",
            accepted: true,
            evidence: null,
            strength: "very_strong",
            auto_suggested: false
          }
        ],
        vus_tier: null,
        point_total: 8,
        classification: "Likely pathogenic - class 4"
      },
      note: null,
      tags: [
        "acmg_class_3",
        "report"
      ],
      acmg_class: "acmg_class_4",
      variant_id: "1-2000-C-T",
      class_shown: "VUS - class 3",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "VUS - class 3",
      evidence_snapshot: {
        in_silico: {
          sift: null,
          revel: null,
          polyphen: null,
          cadd_phred: 38.0,
          spliceai_max: null,
          alpha_missense_class: null,
          alpha_missense_pathogenicity: null
        },
        captured_at: "2026-11-10T11:28:18.909200+00:00",
        consequence: {
          lof: null,
          nmd: null,
          effect: "stop_gained",
          hgvsc: null,
          impact: "HIGH",
          lof_flags: null
        },
        frequencies: {
          max_af: null,
          gnomad_ac: null,
          gnomad_af: 1e-05,
          topmed_af: null,
          gnomad_faf95_af: null,
          gnomad_exomes_af: null,
          gnomad_hom_count: null,
          gnomad_popmax_af: null,
          gnomad_genomes_af: null,
          gnomad_hemi_count: null
        },
        transcript_id: "ENST_GENE_PATH",
        annotation_version: "vcf_info",
        annotation_set_hash: "2693417049712698970",
        clinvar_coga: [
          {
            alt: "T",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ],
        gene_constraint: null
      },
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      acmg_class: null,
      variant_id: "1-3000-G-A",
      class_shown: "Likely pathogenic - class 4",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: null,
      evidence_snapshot: null,
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      acmg_class: null,
      variant_id: "1-4000-T-C",
      class_shown: "VUS - class 3",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "VUS",
      evidence_snapshot: null,
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "report"
      ],
      acmg_class: null,
      variant_id: "1-5000-A-T",
      class_shown: "Pathogenic - class 5",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "Pathogenic",
      evidence_snapshot: null,
      compound_het: null
    }
  ],
  outcome: { code: "inconclusive", label: "Inconclusive", contradicted_by: [], reason: "Signed by the test." },
  amendment: null,
  record_format: "coga-signed-record/1",
  acknowledged_drift: true,
  unreviewed_findings: [
    {
      key: "GBA",
      gene: "GBA",
      kind: "paraphase",
      reasons: ["no_review"],
      samples: [
        {
          sample: "PROBAND",
          status: "review",
          near_boundary: false
        }
      ],
      status: null,
      known_pathogenic: [],
      conclusion: null
    },
    {
      key: "HD_HTT",
      gene: "HTT",
      kind: "repeat",
      reasons: ["no_review"],
      status: "pathogenic",
      samples: [
        {
          sample: "PROBAND",
          status: "pathogenic",
          near_boundary: false
        }
      ],
      known_pathogenic: [],
      conclusion: null
    },
    {
      key: null,
      gene: null,
      kind: "small_variant",
      reasons: ["clinvar_not_checked"],
      status: "no_clinvar_release",
      samples: [],
      known_pathogenic: [],
      conclusion: null
    }
  ],
  finding_review_drift: {
    checked: 0,
    drifted: [],
    drifted_count: 0
  },
  second_hits: { cut_offs: null, pairs: [] },
  unreported_pathogenic: { variants: [], one_partner_only: 0 },
  marked_searches: { searches: [] },
  requested_panels: { panels: [], searches_not_told: [], without_depth: [] },
  known_pathogenic: {
    status: "no_clinvar_release",
    without_calls: [],
    clinvar_release: null,
    min_stars: 2,
    every_gene: "no_marked_search",
    panels_not_held: [],
    variants: [],
    left_out: { fewer_stars: 0, outside_searches: 0, recessive_carriers: 0 },
    secondary_finding_not_known: []
  },
  variant_descriptions: {
    small: [
      {
        alt: "T",
        end: 2000,
        ref: "C",
        gene: "GENE_PATH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 2000,
        impact: "HIGH",
        source: "clair3",
        gene_id: "ENSG_GENE_PATH",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_PATH",
        variant_id: "1-2000-C-T",
        consequence: "stop_gained",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "A",
        end: 3000,
        ref: "G",
        gene: "GENE_DENOVO",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 3000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_DENOVO",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_DENOVO",
        variant_id: "1-3000-G-A",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "C",
        end: 4000,
        ref: "T",
        gene: "GENE_CH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 4000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_CH",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_CH",
        variant_id: "1-4000-T-C",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "T",
        end: 5000,
        ref: "A",
        gene: "GENE_CH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 5000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_CH",
        canonical: false,
        genotypes: [
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_CH",
        variant_id: "1-5000-A-T",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      }
    ],
    structural: [
      {
        end: 20000,
        chrom: "1",
        annotated_genes: [],
        start: 20000,
        length: null,
        source: "needlr",
        sv_type: "BND",
        gene_location: null,
        cytoband: null,
        iscn: null,
        segment_calls: [],
        segment_call_bounds: null,
        known_cnv_regions: null,
        genotypes: [
          {
            cn: null,
            gt: "0/0",
            qual: 30.0,
            filter: "PASS",
            sample: "FATHER",
            read_support: null,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/0",
            qual: 30.0,
            filter: "PASS",
            sample: "MOTHER",
            read_support: null,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/1",
            qual: 30.0,
            filter: "PASS",
            sample: "PROBAND",
            read_support: 7,
            log2_ratio: null
          }
        ],
        variant_id: "1-20000-20000-BND-5-3000000-3000000",
        copy_change: null,
        remote_chrom: "5",
        remote_start: 3000000
      },
      {
        end: 12000,
        chrom: "1",
        annotated_genes: [
          "BRCA2"
        ],
        start: 7000,
        length: -5000,
        source: "needlr",
        sv_type: "DEL",
        gene_location: null,
        cytoband: null,
        iscn: null,
        segment_calls: [],
        segment_call_bounds: null,
        known_cnv_regions: null,
        genotypes: [
          {
            cn: null,
            gt: "0/1",
            qual: 60.0,
            filter: "PASS",
            sample: "FATHER",
            read_support: 15,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/0",
            qual: 60.0,
            filter: "PASS",
            sample: "MOTHER",
            read_support: 0,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/1",
            qual: 60.0,
            filter: "PASS",
            sample: "PROBAND",
            read_support: 18,
            log2_ratio: null
          }
        ],
        variant_id: "1-7000-12000-DEL---",
        copy_change: "loss",
        remote_chrom: null,
        remote_start: null
      }
    ]
  },
  repeat_expansion_reviews: [],
  qc_acknowledgement_reason: "e2e: synthetic genotypes",
  drift_acknowledgement_reason: "e2e: classified through the review dialog, no evidence frozen",
  reported_structural_variants: [
    {
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      cnv_acmg: null,
      cnv_class: null,
      variant_id: "1-20000-20000-BND-5-3000000-3000000",
      class_shown: "Likely pathogenic - class 4",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: null,
      cnv_point_total: null,
      evidence_snapshot: null
    },
    {
      note: null,
      tags: [
        "report"
      ],
      cnv_acmg: {
        kind: "loss",
        criteria: [
          {
            code: "2A",
            points: 1.0,
            accepted: true,
            evidence: null,
            auto_suggested: false
          }
        ],
        point_total: 1.0,
        classification: "Pathogenic - class 5"
      },
      cnv_class: "cnv_class_5",
      variant_id: "1-7000-12000-DEL---",
      class_shown: "Pathogenic - class 5",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "Pathogenic - class 5",
      cnv_point_total: 1.0,
      evidence_snapshot: {
        evidence: {
          end: 12000,
          chrom: "1",
          start: 7000,
          source: "needlr",
          sv_len: -5000,
          sv_type: "DEL",
          gene_count: 1,
          gene_count_tier: "3A",
          dosage: {
            change: "loss",
            regions: null,
            genes: [],
            genes_not_read: 1,
            constrained_genes: [],
            benign: null,
            knowledgebase: null,
            dosage_releases: []
          },
          inheritance: null,
          parents: [],
          gene_symbols: [
            "BRCA2"
          ],
          remote_chrom: null,
          remote_start: null,
          annotation_hash: "0cc404594aed86e1c56f3f696f4d4d8fa9a8362a60c9ccf13644da902e3648d2"
        },
        versions: {
          assembly: "GRCh38"
        },
        captured_at: "2026-11-10T11:28:19.022274+00:00",
        evidence_hash: "0654119859c02e4c97b32687868b349031bb54681abcd07e411776c48e7ea90c"
      }
    }
  ],
  acknowledged_import_incomplete: false,
  acknowledged_unreviewed_findings: true,
  import_incomplete_acknowledgement_reason: null,
  unreviewed_findings_acknowledgement_reason: "e2e: the repeat and Paraphase calls are not reviewed",
  indications_confirmed: false,
  analysis_type: null,
  package_source_changes: [],
  acknowledged_package_source_change: false,
  package_source_change_acknowledgement_reason: null,
  carrier_couple: null,
  pregnancy: null,
  pgt_analysis: null,
  nipt: null,
  cnipt: null
} satisfies ReportSnapshot;

const SIGNED_AFTER_CHANGE_SNAPSHOT = {
  drift: {
    checked: 4,
    drifted: [
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-3000-G-A",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      },
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-4000-T-C",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      },
      {
        status: "no_snapshot",
        acmg_class: null,
        variant_id: "1-5000-A-T",
        classified_by: null,
        classified_at: null,
        annotation_version_from: null,
        annotation_version_to: null,
        clinvar_coga_from: null,
        clinvar_coga_to: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      }
    ],
    drifted_count: 3
  },
  modules: [
    {
      key: "assembly",
      label: "Reference assembly",
      layer: "reference",
      detail: "2013-12-17",
      version: "GRCh38",
      by_modality: null
    },
    {
      key: "hpo",
      label: "HPO",
      layer: "reference",
      detail: "2026-02-16",
      version: "hp/releases/2026-02-16",
      by_modality: null
    }
  ],
  version: 6,
  assembly: "GRCh38",
  software: {
    git_sha: "unknown",
    version: "0.1.0-dev"
  },
  family_id: "FAM_TRIO",
  family_purpose: "patient",
  request_id: null,
  paraphase: {
    genes: [
      {
        gene: "GBA",
        region: "GBA",
        samples: [
          {
            sample: "PROBAND",
            status: "review",
            gene_cn: null,
            total_cn: 2,
            loaded_at: "2026-11-10T11:28:18.527372+00:00",
            sample_sex: "male",
            copy_number: [
              {
                key: "total_cn",
                label: "Total CN",
                value: 2.0
              },
              {
                key: "gene_cn",
                label: "Gene CN",
                value: null
              },
              {
                key: "highest_total_cn",
                label: "Highest total CN",
                value: 2.0
              }
            ],
            fusion_count: null,
            highest_total_cn: 2,
            copy_number_signal: true,
            allele_reading: null
          }
        ],
        region_id: "gba",
        status_rule: null,
        medically_relevant: true,
        expected_copy_number: {
          total_cn: [
            2.0,
            2.0
          ]
        },
        allele_rule: null
      }
    ],
    catalogue: {
      digest: "938a6569361f97f4fd56c08c05d9f56dde3aa0588b83f9d362ff8db02bb6c86a",
      regions: 14
    },
    unanswered: UNANSWERED_PARAPHASE
  },
  sample_qc: {
    notes: [
      "The callset covers part of the genome: its sites lie on 1 of the 22 autosomes, so the checks read only that part.",
      "Only 6 autosomal sites were available; relatedness estimates may be unreliable.",
      "Sex could not be checked for samples FATHER, MOTHER and PROBAND. A check that could not run counts as a warning, not a pass."
    ],
    sex_checks: [
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "FATHER",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "male"
      },
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "MOTHER",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "female"
      },
      {
        status: "skip",
        message: "No chrX genotypes available for sex inference.",
        x_sites: 0,
        sample_id: "PROBAND",
        x_het_rate: null,
        inferred_sex: "indeterminate",
        recorded_sex: "male"
      }
    ],
    application: "wgs",
    overall_status: "warn",
    autosomal_sites: 6,
    fetal_sex_check: null,
    genotype_source: "clair3",
    paternity_check: null,
    contamination: [],
    mendelian_checks: [
      {
        child: "PROBAND",
        status: "warn",
        message: "Too few informative sites for a reliable estimate (2/6 sites (33.33%)).",
        parents: [
          "FATHER",
          "MOTHER"
        ],
        mendel_rate: 0.3333333333333333,
        mendel_errors: 2,
        informative_sites: 6
      }
    ],
    application_label: "Long-read WGS family",
    category_qc_check: null,
    relatedness_checks: [
      {
        status: "warn",
        kinship: 0.0,
        message: "Too few shared sites to assess relatedness (kinship 0.000, IBS0 0.00%, 6 sites).",
        sample_a: "FATHER",
        sample_b: "MOTHER",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "unrelated",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      },
      {
        status: "warn",
        kinship: 0.14285714285714285,
        message: "Too few shared sites to assess relatedness (kinship 0.143, IBS0 0.00%, 6 sites).",
        sample_a: "FATHER",
        sample_b: "PROBAND",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "parent-child",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      },
      {
        status: "warn",
        kinship: 0.3333333333333333,
        message: "Too few shared sites to assess relatedness (kinship 0.333, IBS0 0.00%, 6 sites).",
        sample_a: "MOTHER",
        sample_b: "PROBAND",
        ibs0_rate: 0.0,
        informative_sites: 6,
        expected_relationship: "parent-child",
        inferred_relationship: "indeterminate",
        pipeline_kinship: null
      }
    ],
    application_summary: "Full pedigree QC on the SNV call set: sex concordance, relatedness vs the pedigree, and the Mendelian-error rate for parent-child pairs."
  },
  gene_panels: {
    applied: []
  },
  generated_at: "2026-11-10T11:28:20.370254+00:00",
  sequencing_qc: {
    analyses: {},
    unavailable: null
  },
  signed_out_by: "admin",
  package_intake: {
    deliveries: []
  },
  reference_data: {
    clinical_cnvs: null,
    gene_reference: {
      genes: [
        "BRCA2",
        "GENE_CH",
        "GENE_DENOVO",
        "GENE_PATH"
      ],
      sources: [],
      not_in_reference: [
        "BRCA2",
        "GENE_CH",
        "GENE_DENOVO",
        "GENE_PATH"
      ]
    },
    clinvar_coga: null
  },
  acknowledged_qc: true,
  gene_coverage: {
    limits: { assessed_from: 20, not_assessed_below: 10, assessed_profile: null, not_assessed_profile: null },
    gene_count: 0,
    missing_panels: [],
    samples: [],
    without_depth: ["FATHER", "MOTHER", "PROBAND"]
  },
  mitochondrial: {
    samples: [],
    limits: {},
    heteroplasmy_threshold: 0.02,
    homoplasmy_threshold: 0.95,
    small_variant_count: 0,
    reported_variants: [],
    structural_variants: [],
  },
  homozygosity: {
    status: "not_assessed",
    message: "Not assessed: only the small variants of a whole-genome analysis are read.",
    callset: null,
    members: [],
    trios: [],
    expected:
      "Expected share of the autosomes: 6.25% for a child of first cousins, 12.5% of second-degree relatives (half-siblings, uncle and niece, aunt and nephew, or grandparent and grandchild), and 25% of first-degree relatives (parent and child, or brother and sister). A relationship is named when the measured share lies between half and twice its own.",
    not_shown:
      "Not shown: mosaic uniparental disomy, stretches and regions shorter than 5 Mb, chromosome X, and, without both parents, uniparental disomy that leaves no homozygous stretch. An empty result excludes neither uniparental disomy nor related parents.",
    chromosome_lengths: {},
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
      warning_share: 0.125
    }
  },
  coverage_tracks: {
    tracks: [
      {
        files: [
          {
            file: "FATHER.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.540121+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "FATHER",
        source: "web",
        content: "unknown"
      },
      {
        files: [
          {
            file: "MOTHER.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.554741+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "MOTHER",
        source: "web",
        content: "unknown"
      },
      {
        files: [
          {
            file: "PROBAND.coverage.bed",
            rows: 5,
            declared: "unknown",
            loaded_at: "2026-11-10T11:28:18.568834+00:00",
            loaded_from: "package",
            normalization: null
          }
        ],
        sample: "PROBAND",
        source: "web",
        content: "unknown"
      }
    ]
  },
  record_statement: "This record is the analytical sign-off in CoGA, which closes and freezes the analysis; the medical sign-off of the patient report happens in the EPD, which refers to this record by its report code.",
  members: {
    members: [
      { sample_id: "FATHER", role: "father", sex: "male", clinical_status: "unaffected", tissue: null, same_individual_as: [] },
      { sample_id: "MOTHER", role: "mother", sex: "female", clinical_status: "unaffected", tissue: null, same_individual_as: [] },
      { sample_id: "PROBAND", role: "proband", sex: "male", clinical_status: "affected", tissue: null, same_individual_as: [] }
    ]
  },
  clinical_question: { phenotypes: [], indications: [] },
  structural_drift: {
    checked: 2,
    drifted: [
      {
        status: "no_snapshot",
        cnv_class: null,
        variant_id: "1-20000-20000-BND-5-3000000-3000000",
        classification: null,
        classified_by: null,
        classified_at: null,
        evidence_from: null,
        evidence_to: null,
        changed: []
      }
    ],
    drifted_count: 1
  },
  import_incomplete: null,
  import_unfinished: {},
  paraphase_reviews: [],
  repeat_expansions: {
    loci: [
      {
        end: 3074933,
        gene: "HTT",
        calls: [
          {
            note: null,
            sample: "FATHER",
            status: "normal",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              }
            ],
            genotype: "0/0"
          },
          {
            note: null,
            sample: "MOTHER",
            status: "normal",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              }
            ],
            genotype: "0/0"
          },
          {
            note: null,
            sample: "PROBAND",
            status: "pathogenic",
            inheritance_reading: null,
            parental_fit: null,
            alleles: [
              {
                status: "normal",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 18,
                support_reads: null,
                trgt_repeat_count: 18,
                count_unit_warning: null,
                interruption_label: null,
                parents: null
              },
              {
                status: "pathogenic",
                bp_length: null,
                length_range: null,
                methylation: null,
                purity: null,
                repeat_count: 40,
                support_reads: null,
                trgt_repeat_count: 40,
                count_unit_warning: null,
                interruption_label: "CAG 40 + CAA 2",
                parents: null
              }
            ],
            genotype: "0/1"
          }
        ],
        chrom: "4",
        motif: "CAG",
        start: 3074876,
        status: "pathogenic",
        disease: "Huntington disease",
        locus_id: "HD_HTT",
        thresholds: {
          benign_max: 26,
          benign_min: 6,
          pathogenic_max: 250,
          pathogenic_min: 36,
          premutation_min: null,
          intermediate_min: 27
        },
        count_units: {
          reason: null,
          updated_at: null,
          updated_by: null,
          count_offset: 0
        },
        inheritance: "AD"
      }
    ],
    catalogue: {
      loci: 96,
      digest: "f0f16628ba90be83f5a1e7af2cd8f1dfa995f769eb9c2ad6d73cc02148cb9ecb",
      sources: [
        "CoGA built-in",
        "STRchive"
      ]
    },
    count_unit_margin: 3,
    unanswered: UNANSWERED_REPEATS
  },
  reported_variants: [
    {
      acmg: {
        criteria: [
          {
            code: "PVS1",
            accepted: true,
            evidence: null,
            strength: "very_strong",
            auto_suggested: false
          }
        ],
        vus_tier: null,
        point_total: 8,
        classification: "Likely pathogenic - class 4"
      },
      note: null,
      tags: [
        "acmg_class_3",
        "report"
      ],
      acmg_class: "acmg_class_4",
      variant_id: "1-2000-C-T",
      class_shown: "VUS - class 3",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "VUS - class 3",
      evidence_snapshot: {
        in_silico: {
          sift: null,
          revel: null,
          polyphen: null,
          cadd_phred: 38.0,
          spliceai_max: null,
          alpha_missense_class: null,
          alpha_missense_pathogenicity: null
        },
        captured_at: "2026-11-10T11:28:18.909200+00:00",
        consequence: {
          lof: null,
          nmd: null,
          effect: "stop_gained",
          hgvsc: null,
          impact: "HIGH",
          lof_flags: null
        },
        frequencies: {
          max_af: null,
          gnomad_ac: null,
          gnomad_af: 1e-05,
          topmed_af: null,
          gnomad_faf95_af: null,
          gnomad_exomes_af: null,
          gnomad_hom_count: null,
          gnomad_popmax_af: null,
          gnomad_genomes_af: null,
          gnomad_hemi_count: null
        },
        transcript_id: "ENST_GENE_PATH",
        annotation_version: "vcf_info",
        annotation_set_hash: "2693417049712698970",
        clinvar_coga: [
          {
            alt: "T",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ],
        gene_constraint: null
      },
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      acmg_class: null,
      variant_id: "1-3000-G-A",
      class_shown: "Likely pathogenic - class 4",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: null,
      evidence_snapshot: null,
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      acmg_class: null,
      variant_id: "1-4000-T-C",
      class_shown: "Likely benign - class 2",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "Likely benign",
      evidence_snapshot: null,
      compound_het: null
    },
    {
      acmg: null,
      note: null,
      tags: [
        "report"
      ],
      acmg_class: null,
      variant_id: "1-5000-A-T",
      class_shown: "Pathogenic - class 5",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: "Pathogenic",
      evidence_snapshot: null,
      compound_het: null
    }
  ],
  outcome: { code: "inconclusive", label: "Inconclusive", contradicted_by: [], reason: "Signed by the test." },
  amendment: null,
  record_format: "coga-signed-record/1",
  acknowledged_drift: true,
  unreviewed_findings: [
    {
      key: "GBA",
      gene: "GBA",
      kind: "paraphase",
      reasons: ["no_review"],
      samples: [
        {
          sample: "PROBAND",
          status: "review",
          near_boundary: false
        }
      ],
      status: null,
      known_pathogenic: [],
      conclusion: null
    },
    {
      key: "HD_HTT",
      gene: "HTT",
      kind: "repeat",
      reasons: ["no_review"],
      status: "pathogenic",
      samples: [
        {
          sample: "PROBAND",
          status: "pathogenic",
          near_boundary: false
        }
      ],
      known_pathogenic: [],
      conclusion: null
    },
    {
      key: null,
      gene: null,
      kind: "small_variant",
      reasons: ["clinvar_not_checked"],
      status: "no_clinvar_release",
      samples: [],
      known_pathogenic: [],
      conclusion: null
    }
  ],
  finding_review_drift: {
    checked: 0,
    drifted: [],
    drifted_count: 0
  },
  second_hits: { cut_offs: null, pairs: [] },
  unreported_pathogenic: { variants: [], one_partner_only: 0 },
  marked_searches: { searches: [] },
  requested_panels: { panels: [], searches_not_told: [], without_depth: [] },
  known_pathogenic: {
    status: "no_clinvar_release",
    without_calls: [],
    clinvar_release: null,
    min_stars: 2,
    every_gene: "no_marked_search",
    panels_not_held: [],
    variants: [],
    left_out: { fewer_stars: 0, outside_searches: 0, recessive_carriers: 0 },
    secondary_finding_not_known: []
  },
  variant_descriptions: {
    small: [
      {
        alt: "T",
        end: 2000,
        ref: "C",
        gene: "GENE_PATH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 2000,
        impact: "HIGH",
        source: "clair3",
        gene_id: "ENSG_GENE_PATH",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_PATH",
        variant_id: "1-2000-C-T",
        consequence: "stop_gained",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "A",
        end: 3000,
        ref: "G",
        gene: "GENE_DENOVO",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 3000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_DENOVO",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_DENOVO",
        variant_id: "1-3000-G-A",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "C",
        end: 4000,
        ref: "T",
        gene: "GENE_CH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 4000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_CH",
        canonical: false,
        genotypes: [
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "FATHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_CH",
        variant_id: "1-4000-T-C",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      },
      {
        alt: "T",
        end: 5000,
        ref: "A",
        gene: "GENE_CH",
        chrom: "1",
        hgvsc: null,
        hgvsp: null,
        start: 5000,
        impact: "MODERATE",
        source: "clair3",
        gene_id: "ENSG_GENE_CH",
        canonical: false,
        genotypes: [
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "FATHER"
          },
          {
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            dp: 30,
            gq: null,
            gt: "0/0",
            sample: "MOTHER"
          },
          {
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            dp: 30,
            gq: null,
            gt: "0/1",
            sample: "PROBAND"
          }
        ],
        transcript: "ENST_GENE_CH",
        variant_id: "1-5000-A-T",
        consequence: "missense_variant",
        mane_select: false,
        hgvsg: null
      }
    ],
    structural: [
      {
        end: 20000,
        chrom: "1",
        annotated_genes: [],
        start: 20000,
        length: null,
        source: "needlr",
        sv_type: "BND",
        gene_location: null,
        cytoband: null,
        iscn: null,
        segment_calls: [],
        segment_call_bounds: null,
        known_cnv_regions: null,
        genotypes: [
          {
            cn: null,
            gt: "0/0",
            qual: 30.0,
            filter: "PASS",
            sample: "FATHER",
            read_support: null,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/0",
            qual: 30.0,
            filter: "PASS",
            sample: "MOTHER",
            read_support: null,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/1",
            qual: 30.0,
            filter: "PASS",
            sample: "PROBAND",
            read_support: 7,
            log2_ratio: null
          }
        ],
        variant_id: "1-20000-20000-BND-5-3000000-3000000",
        copy_change: null,
        remote_chrom: "5",
        remote_start: 3000000
      },
      {
        end: 12000,
        chrom: "1",
        annotated_genes: [
          "BRCA2"
        ],
        start: 7000,
        length: -5000,
        source: "needlr",
        sv_type: "DEL",
        gene_location: null,
        cytoband: null,
        iscn: null,
        segment_calls: [],
        segment_call_bounds: null,
        known_cnv_regions: null,
        genotypes: [
          {
            cn: null,
            gt: "0/1",
            qual: 60.0,
            filter: "PASS",
            sample: "FATHER",
            read_support: 15,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/0",
            qual: 60.0,
            filter: "PASS",
            sample: "MOTHER",
            read_support: 0,
            log2_ratio: null
          },
          {
            cn: null,
            gt: "0/1",
            qual: 60.0,
            filter: "PASS",
            sample: "PROBAND",
            read_support: 18,
            log2_ratio: null
          }
        ],
        variant_id: "1-7000-12000-DEL---",
        copy_change: "loss",
        remote_chrom: null,
        remote_start: null
      }
    ]
  },
  repeat_expansion_reviews: [],
  qc_acknowledgement_reason: "e2e: synthetic genotypes",
  drift_acknowledgement_reason: "e2e: classified through the review dialog, no evidence frozen",
  reported_structural_variants: [
    {
      note: null,
      tags: [
        "acmg_class_4",
        "report"
      ],
      cnv_acmg: null,
      cnv_class: null,
      variant_id: "1-20000-20000-BND-5-3000000-3000000",
      class_shown: "Likely pathogenic - class 4",
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: null,
      cnv_point_total: null,
      evidence_snapshot: null
    },
    {
      note: null,
      tags: [
        "report"
      ],
      cnv_acmg: {
        kind: "loss",
        criteria: [
          {
            code: "2A",
            points: 1.0,
            accepted: true,
            evidence: null,
            auto_suggested: false
          }
        ],
        point_total: 1.0,
        classification: "Pathogenic - class 5"
      },
      cnv_class: "cnv_class_5",
      variant_id: "1-7000-12000-DEL---",
      class_shown: null,
      classified_for: null,
      classified_by: null,
      classified_at: null,
      classification: null,
      cnv_point_total: 1.0,
      evidence_snapshot: {
        evidence: {
          end: 12000,
          chrom: "1",
          start: 7000,
          source: "needlr",
          sv_len: -5000,
          sv_type: "DEL",
          gene_count: 1,
          gene_count_tier: "3A",
          dosage: {
            change: "loss",
            regions: null,
            genes: [],
            genes_not_read: 1,
            constrained_genes: [],
            benign: null,
            knowledgebase: null,
            dosage_releases: []
          },
          inheritance: null,
          parents: [],
          gene_symbols: [
            "BRCA2"
          ],
          remote_chrom: null,
          remote_start: null,
          annotation_hash: "0cc404594aed86e1c56f3f696f4d4d8fa9a8362a60c9ccf13644da902e3648d2"
        },
        versions: {
          assembly: "GRCh38"
        },
        captured_at: "2026-11-10T11:28:19.022274+00:00",
        evidence_hash: "0654119859c02e4c97b32687868b349031bb54681abcd07e411776c48e7ea90c"
      }
    }
  ],
  acknowledged_import_incomplete: false,
  acknowledged_unreviewed_findings: true,
  import_incomplete_acknowledgement_reason: null,
  unreviewed_findings_acknowledgement_reason: "e2e: the repeat and Paraphase calls are not reviewed",
  indications_confirmed: false,
  analysis_type: null,
  package_source_changes: [],
  acknowledged_package_source_change: false,
  package_source_change_acknowledgement_reason: null,
  carrier_couple: null,
  pregnancy: null,
  pgt_analysis: null,
  nipt: null,
  cnipt: null
} satisfies ReportSnapshot;

const CLASS_SHOWN_E2E = {
  live: {
    small: [
      {
        id: "1-2000-C-T",
        chr: "1",
        start: 2000,
        end: 2000,
        length: 0,
        type: "SNV",
        source: "clair3",
        qual: null,
        read_support: null,
        filter: null,
        remote_chr: null,
        remote_start: null,
        ref: "C",
        alt: "T",
        ps: null,
        gene: "GENE_PATH",
        gene_id: "ENSG_GENE_PATH",
        gene_symbols: [
          "GENE_PATH"
        ],
        gene_count: null,
        transcript_id: "ENST_GENE_PATH",
        alt_allele: null,
        feature_type: null,
        transcript_biotype: null,
        impact: "HIGH",
        effect: "stop_gained",
        clinvar: null,
        clinvar_review_status: null,
        clinvar_stars: null,
        clinvar_conditions: [],
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: 1e-05,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
        population_frequencies: {
          gnomad_af: 1e-05
        },
        cadd_raw: null,
        cadd_phred: 38.0,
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
        annotation_extra: {},
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-2000-C-T",
          classification: "VUS - class 3",
          tags: [
            "acmg_class_3",
            "report"
          ],
          tag_metadata: {
            acmg_class_3: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.930957+00:00"
            },
            report: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.909200+00:00"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.930957Z",
          compound_het: null,
          acmg: {
            criteria: [
              {
                code: "PVS1",
                strength: "very_strong",
                accepted: true,
                evidence: null,
                auto_suggested: false
              }
            ],
            point_total: 8,
            classification: "Likely pathogenic - class 4",
            vus_tier: null
          },
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: {
          samples: 1,
          het: 1,
          hom: 0,
          families: 1
        },
        priority: null,
        sv_second_hit: null,
        clinvar_coga: [
          {
            alt: "T",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ]
      },
      {
        id: "1-3000-G-A",
        chr: "1",
        start: 3000,
        end: 3000,
        length: 0,
        type: "SNV",
        source: "clair3",
        qual: null,
        read_support: null,
        filter: null,
        remote_chr: null,
        remote_start: null,
        ref: "G",
        alt: "A",
        ps: null,
        gene: "GENE_DENOVO",
        gene_id: "ENSG_GENE_DENOVO",
        gene_symbols: [
          "GENE_DENOVO"
        ],
        gene_count: null,
        transcript_id: "ENST_GENE_DENOVO",
        alt_allele: null,
        feature_type: null,
        transcript_biotype: null,
        impact: "MODERATE",
        effect: "missense_variant",
        clinvar: null,
        clinvar_review_status: null,
        clinvar_stars: null,
        clinvar_conditions: [],
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: 0.0,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
        population_frequencies: {
          gnomad_af: 0.0
        },
        cadd_raw: null,
        cadd_phred: 26.0,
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
        annotation_extra: {},
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-3000-G-A",
          classification: null,
          tags: [
            "acmg_class_4",
            "report"
          ],
          tag_metadata: {
            acmg_class_4: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.947274+00:00"
            },
            report: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.947274+00:00"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.947274Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: {
          samples: 1,
          het: 1,
          hom: 0,
          families: 1
        },
        priority: null,
        sv_second_hit: null,
        clinvar_coga: [
          {
            alt: "A",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ]
      },
      {
        id: "1-4000-T-C",
        chr: "1",
        start: 4000,
        end: 4000,
        length: 0,
        type: "SNV",
        source: "clair3",
        qual: null,
        read_support: null,
        filter: null,
        remote_chr: null,
        remote_start: null,
        ref: "T",
        alt: "C",
        ps: null,
        gene: "GENE_CH",
        gene_id: "ENSG_GENE_CH",
        gene_symbols: [
          "GENE_CH"
        ],
        gene_count: null,
        transcript_id: "ENST_GENE_CH",
        alt_allele: null,
        feature_type: null,
        transcript_biotype: null,
        impact: "MODERATE",
        effect: "missense_variant",
        clinvar: null,
        clinvar_review_status: null,
        clinvar_stars: null,
        clinvar_conditions: [],
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: 0.0005,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
        population_frequencies: {
          gnomad_af: 0.0005
        },
        cadd_raw: null,
        cadd_phred: 22.0,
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
        annotation_extra: {},
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-4000-T-C",
          classification: "VUS",
          tags: [
            "acmg_class_4",
            "report"
          ],
          tag_metadata: {
            acmg_class_4: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.961071+00:00"
            },
            report: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.961071+00:00"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.961071Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: {
          samples: 2,
          het: 2,
          hom: 0,
          families: 1
        },
        priority: null,
        sv_second_hit: null,
        clinvar_coga: [
          {
            alt: "C",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ]
      },
      {
        id: "1-5000-A-T",
        chr: "1",
        start: 5000,
        end: 5000,
        length: 0,
        type: "SNV",
        source: "clair3",
        qual: null,
        read_support: null,
        filter: null,
        remote_chr: null,
        remote_start: null,
        ref: "A",
        alt: "T",
        ps: null,
        gene: "GENE_CH",
        gene_id: "ENSG_GENE_CH",
        gene_symbols: [
          "GENE_CH"
        ],
        gene_count: null,
        transcript_id: "ENST_GENE_CH",
        alt_allele: null,
        feature_type: null,
        transcript_biotype: null,
        impact: "MODERATE",
        effect: "missense_variant",
        clinvar: null,
        clinvar_review_status: null,
        clinvar_stars: null,
        clinvar_conditions: [],
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: 0.0007,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
        population_frequencies: {
          gnomad_af: 0.0007
        },
        cadd_raw: null,
        cadd_phred: 24.0,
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
        annotation_extra: {},
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: 30,
            ad: [
              30,
              0
            ],
            af: [
              0.0
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: 30,
            ad: [
              15,
              15
            ],
            af: [
              0.5
            ],
            read_support: null,
            qual: null,
            filter: null,
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-5000-A-T",
          classification: "Pathogenic",
          tags: [
            "report"
          ],
          tag_metadata: {
            report: {
              updated_by: "admin",
              updated_at: "2026-11-10T11:28:18.976497+00:00"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.976497Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: {
          samples: 2,
          het: 2,
          hom: 0,
          families: 1
        },
        priority: null,
        sv_second_hit: null,
        clinvar_coga: [
          {
            alt: "T",
            status: "no_release",
            release: null,
            classification: null,
            review_status: null,
            stars: null,
            conditions: [],
            conflicting: [],
            variation_id: null,
            included_only: false
          }
        ]
      }
    ],
    structural: [
      {
        id: "1-7000-12000-DEL---",
        chr: "1",
        start: 7000,
        end: 12000,
        length: -5000,
        type: "DEL",
        source: "needlr",
        qual: 60.0,
        read_support: 15,
        filter: "PASS",
        remote_chr: null,
        remote_start: null,
        ref: null,
        alt: null,
        ps: null,
        gene: "BRCA2",
        gene_id: null,
        gene_symbols: [
          "BRCA2"
        ],
        gene_count: 1,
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
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: null,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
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
        annotation_extra: {
          query_id: "PROBAND"
        },
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 15,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: 0,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 18,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: "loss",
        review: {
          variant_id: "1-7000-12000-DEL---",
          classification: "Pathogenic - class 5",
          tags: [
            "report"
          ],
          tag_metadata: {
            report: {
              updated_at: "2026-11-10T11:28:19.022274+00:00",
              updated_by: "admin"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:19.022274Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: {
            kind: "loss",
            criteria: [
              {
                code: "2A",
                points: 1.0,
                accepted: true,
                evidence: null,
                auto_suggested: false
              }
            ],
            point_total: 1.0,
            classification: "Pathogenic - class 5"
          },
          acmg_unreadable: false
        },
        internal_cohort: null,
        priority: null,
        sv_second_hit: null
      },
      {
        id: "1-20000-20000-BND-5-3000000-3000000",
        chr: "1",
        start: 20000,
        end: 20000,
        length: null,
        type: "BND",
        source: "needlr",
        qual: 30.0,
        read_support: null,
        filter: "PASS",
        remote_chr: "5",
        remote_start: 3000000,
        ref: null,
        alt: null,
        ps: null,
        gene: null,
        gene_id: null,
        gene_symbols: [],
        gene_count: 0,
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
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: null,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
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
        annotation_extra: {
          query_id: "PROBAND"
        },
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: null,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: null,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 7,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-20000-20000-BND-5-3000000-3000000",
          classification: null,
          tags: [
            "acmg_class_4",
            "report"
          ],
          tag_metadata: {
            report: {
              updated_at: "2026-11-10T11:28:18.988171+00:00",
              updated_by: "admin"
            },
            acmg_class_4: {
              updated_at: "2026-11-10T11:28:18.988171+00:00",
              updated_by: "admin"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.988171Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: null,
        priority: null,
        sv_second_hit: null
      }
    ],
    structural_text_cleared: [
      {
        id: "1-7000-12000-DEL---",
        chr: "1",
        start: 7000,
        end: 12000,
        length: -5000,
        type: "DEL",
        source: "needlr",
        qual: 60.0,
        read_support: 15,
        filter: "PASS",
        remote_chr: null,
        remote_start: null,
        ref: null,
        alt: null,
        ps: null,
        gene: "BRCA2",
        gene_id: null,
        gene_symbols: [
          "BRCA2"
        ],
        gene_count: 1,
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
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: null,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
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
        annotation_extra: {
          query_id: "PROBAND"
        },
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 15,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: 0,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 18,
            qual: 60.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: "loss",
        review: {
          variant_id: "1-7000-12000-DEL---",
          classification: null,
          tags: [
            "report"
          ],
          tag_metadata: {
            report: {
              updated_at: "2026-11-10T11:28:19.022274+00:00",
              updated_by: "admin"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:19.723146Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: {
            kind: "loss",
            criteria: [
              {
                code: "2A",
                points: 1.0,
                accepted: true,
                evidence: null,
                auto_suggested: false
              }
            ],
            point_total: 1.0,
            classification: "Pathogenic - class 5"
          },
          acmg_unreadable: false
        },
        internal_cohort: null,
        priority: null,
        sv_second_hit: null
      },
      {
        id: "1-20000-20000-BND-5-3000000-3000000",
        chr: "1",
        start: 20000,
        end: 20000,
        length: null,
        type: "BND",
        source: "needlr",
        qual: 30.0,
        read_support: null,
        filter: "PASS",
        remote_chr: "5",
        remote_start: 3000000,
        ref: null,
        alt: null,
        ps: null,
        gene: null,
        gene_id: null,
        gene_symbols: [],
        gene_count: 0,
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
        clinvar_variation_id: null,
        rsid: null,
        hgvsc: null,
        hgvsp: null,
        canonical: false,
        mane_select: false,
        mane_plus_clinical: false,
        exon: null,
        intron: null,
        lof: null,
        lof_filter: null,
        lof_flags: null,
        nmd: null,
        gnomad_af: null,
        gnomad_af_unread: [],
        gnomad_hom_count: null,
        gene_pli: null,
        gene_missense_z: null,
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
        annotation_extra: {
          query_id: "PROBAND"
        },
        transcripts: [],
        filter_transcript: null,
        genotypes: [
          {
            sample: "FATHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: null,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "MOTHER",
            gt: "0/0",
            dp: null,
            ad: null,
            af: null,
            read_support: null,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          },
          {
            sample: "PROBAND",
            gt: "0/1",
            dp: null,
            ad: null,
            af: null,
            read_support: 7,
            qual: 30.0,
            filter: "PASS",
            ps: null,
            gq: null,
            cn: null
          }
        ],
        hemizygous_in_males: false,
        copy_change: null,
        review: {
          variant_id: "1-20000-20000-BND-5-3000000-3000000",
          classification: null,
          tags: [
            "acmg_class_4",
            "report"
          ],
          tag_metadata: {
            report: {
              updated_at: "2026-11-10T11:28:18.988171+00:00",
              updated_by: "admin"
            },
            acmg_class_4: {
              updated_at: "2026-11-10T11:28:18.988171+00:00",
              updated_by: "admin"
            }
          },
          note: null,
          updated_by: "admin",
          updated_at: "2026-11-10T11:28:18.988171Z",
          compound_het: null,
          acmg: null,
          cnv_acmg: null,
          acmg_unreadable: false
        },
        internal_cohort: null,
        priority: null,
        sv_second_hit: null
      }
    ]
  },
  signed: {
    ...{
      version: 5,
      signed_out_by: "admin",
      signed_out_at: "2026-11-10T11:28:19.526199Z",
      content_hash: "c515685c9315a4808c03b9d1922c09fa0680bc82b09822323e7ddefebc846ede",
      report_code: "62BAM0-5-RMA2",
      software_version: "0.1.0-dev",
      git_sha: "unknown",
      qc_status: "warn",
      qc_acknowledged: true,
      qc_acknowledgement_reason: "e2e: synthetic genotypes",
      drift_acknowledged: true,
      drift_acknowledgement_reason: "e2e: classified through the review dialog, no evidence frozen",
      import_incomplete_failed_datasets: null,
      import_incomplete_job_id: null,
      import_incomplete_acknowledged: false,
      import_incomplete_acknowledgement_reason: null,
      unreviewed_findings_acknowledged: true,
      unreviewed_findings_acknowledgement_reason: "e2e: the repeat and Paraphase calls are not reviewed",
      verified: true,
      not_captured: []
    },
    snapshot: SIGNED_SNAPSHOT,
  },
  signed_after_change: {
    ...{
      version: 6,
      signed_out_by: "admin",
      signed_out_at: "2026-11-10T11:28:20.370254Z",
      content_hash: "7ab409d9b1e9635db1b28ab96224bd0da1cf98257925b6a4374c15aaa3713c41",
      report_code: "62BAM0-6-FATC",
      software_version: "0.1.0-dev",
      git_sha: "unknown",
      qc_status: "warn",
      qc_acknowledged: true,
      qc_acknowledgement_reason: "e2e: synthetic genotypes",
      drift_acknowledged: true,
      drift_acknowledgement_reason: "e2e: classified through the review dialog, no evidence frozen",
      import_incomplete_failed_datasets: null,
      import_incomplete_job_id: null,
      import_incomplete_acknowledged: false,
      import_incomplete_acknowledgement_reason: null,
      unreviewed_findings_acknowledged: true,
      unreviewed_findings_acknowledgement_reason: "e2e: the repeat and Paraphase calls are not reviewed",
      verified: true,
      not_captured: []
    },
    snapshot: SIGNED_AFTER_CHANGE_SNAPSHOT,
  },
};

export default CLASS_SHOWN_E2E;
