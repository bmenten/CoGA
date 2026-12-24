"""A complete report snapshot, as a sign-out freezes it (``schemas/signed_record.py``): every
section recorded, with one entry each, of a family that is a PGT, monogenic NIPT and
conventional NIPT family at once, so every model of the contract is exercised. The tests of
the contract validate it and round-trip it; the sign-out tests store it as a signed version.
Synthetic IDs only."""

from __future__ import annotations

import copy
from typing import Any

from pydantic import TypeAdapter

from backend.app.schemas.signed_record import SnapshotGeneCoverage
from backend.app.schemas.signed_record_base import SnapshotModel
from backend.app.schemas.signed_record_known_pathogenic import SnapshotKnownPathogenic
from backend.app.schemas.signed_record_mito import SnapshotMitochondrial
from backend.app.schemas.signed_record_requested_panels import SnapshotRequestedPanels
from backend.app.services import signed_record_sections
from backend.app.services.sample_integrity_qc import SampleIntegrityReport

STATEMENT = (
    "This record is the analytical sign-off in CoGA, which closes and freezes the analysis; the "
    "medical sign-off of the patient report happens in the EPD, which refers to this record by "
    "its report code."
)

_CLINVAR = {
    "alt": "G",
    "status": "in_release",
    "release": "2026-11-16",
    "classification": "Pathogenic",
    "review_status": "criteria provided, multiple submitters, no conflicts",
    "stars": 2,
    "conditions": ["Cystic fibrosis"],
    "conflicting": [],
    "variation_id": 7105,
    "included_only": False,
}

_SMALL_EVIDENCE = {
    "annotation_version": "vep-113",
    "annotation_set_hash": "a" * 64,
    "clinvar_coga": [_CLINVAR],
    "transcript_id": "NM_000492.4",
    "consequence": {
        "effect": "missense_variant",
        "hgvsc": "NM_000492.4:c.76A>T",
        "impact": "MODERATE",
        "lof": None,
        "lof_flags": None,
        "nmd": None,
    },
    "frequencies": {
        "gnomad_af": 0.0001,
        "gnomad_annotated": ["exomes", "genomes"],
        "gnomad_exomes_af": 0.0001,
        "gnomad_genomes_af": None,
        "gnomad_popmax_af": 0.0003,
        "max_af": None,
        "gnomad_faf95_af": None,
        "topmed_af": None,
        "gnomad_ac": 12,
        "gnomad_hom_count": 0,
        "gnomad_hemi_count": 0,
    },
    "in_silico": {
        "cadd_phred": 25.1,
        "revel": 0.81,
        "spliceai_max": 0.02,
        "sift": "deleterious(0.01)",
        "polyphen": "probably_damaging(0.99)",
        "alpha_missense_class": "likely_pathogenic",
        "alpha_missense_pathogenicity": 0.93,
    },
    "gene_constraint": {"gene_missense_z": 3.2, "gene_missense_z_source": "gene_profile"},
    "captured_at": "2026-11-20T10:00:00+00:00",
}

_STRUCTURAL_EVIDENCE = {
    "source": "sniffles2",
    "sv_type": "DEL",
    "chrom": "7",
    "start": 117480000,
    "end": 117520000,
    "sv_len": 40000,
    "remote_chrom": None,
    "remote_start": None,
    "gene_symbols": ["CFTR"],
    "gene_count": 1,
    "gene_count_tier": "3A",
    "dosage": {
        "change": "loss",
        "regions": [
            {
                "label": "Synthetic region",
                "chr": "7",
                "start": 117400000,
                "end": 117600000,
                "score": 3,
                "disputed": False,
                "covered": 0.2,
                "complete": False,
            }
        ],
        "genes": [
            {"gene": "CFTR", "established": ["loss"], "part": "five_prime", "exons": [1, 2], "exon_count": 27}
        ],
        "genes_not_read": 0,
        "constrained_genes": [],
        "benign": None,
        "knowledgebase": {
            "source": "clinical-cnv-kb",
            "release": "v2.1",
            "release_date": "2026-10-01",
            "source_url": None,
            "loaded_at": "2026-11-01T09:00:00+00:00",
            "records": 512,
        },
        "dosage_releases": [{"release": "2026-11-01", "checksum": "c" * 64}],
    },
    "inheritance": "maternal",
    "parents": [
        {
            "role": "mother",
            "sample": "MOTHER",
            "call": {
                "variant_id": "sniffles2:7-117480100-117520000-DEL",
                "start": 117480100,
                "end": 117520000,
                "overlap_percent": 99,
            },
            "depth": None,
        },
        {"role": "father", "sample": "FATHER1", "call": None, "depth": None},
    ],
    "annotation_hash": "b" * 64,
}

_REPEAT_LOCUS = {
    "locus_id": "FXS_FMR1",
    "gene": "FMR1",
    "disease": "Fragile X syndrome",
    "inheritance": "XLD",
    "chrom": "X",
    "start": 147912050,
    "end": 147912110,
    "motif": "CGG",
    "thresholds": {
        "intermediate_min": 45,
        "premutation_min": 55,
        "pathogenic_min": 200,
        "benign_min": None,
        "benign_max": 44,
        "pathogenic_max": None,
    },
    "status": "premutation",
    "count_units": {"count_offset": 0, "reason": None, "updated_by": None, "updated_at": None},
    "calls": [
        {
            "sample": "MOTHER",
            "genotype": "30/60",
            "status": "premutation",
            "inheritance_reading": None,
            # Her own mother is in the family too.
            "parental_fit": {"compared_with": ["mother"], "result": "fits"},
            "note": None,
            "alleles": [
                {
                    "repeat_count": 30,
                    "trgt_repeat_count": 30,
                    "bp_length": 90,
                    "length_range": "90-93",
                    "support_reads": 21,
                    "purity": 0.98,
                    "methylation": 0.05,
                    "interruption_label": None,
                    "status": "normal",
                    "count_unit_warning": None,
                    "parents": [{"role": "father", "match": "not_compared", "repeat_count": None, "bp_length": None}],
                },
                {
                    "repeat_count": 60,
                    "trgt_repeat_count": 60,
                    "bp_length": 180,
                    "length_range": "180-183",
                    "support_reads": 18,
                    "purity": 0.98,
                    "methylation": 0.05,
                    "interruption_label": "AGG x2",
                    "status": "premutation",
                    "count_unit_warning": {
                        "repeat_count": 60,
                        "margin": 5,
                        "boundaries": [{"repeat_count": 55, "status": "intermediate"}],
                    },
                    "parents": [{"role": "mother", "match": "fits", "repeat_count": 59, "bp_length": 177}],
                },
            ],
        }
    ],
}

_PARAPHASE_SAMPLE = {
    "sample": "PROBAND",
    "status": "carrier",
    "copy_number_signal": True,
    "total_cn": 3,
    "gene_cn": 1,
    "highest_total_cn": 4,
    "sample_sex": "female",
    "copy_number": [{"key": "smn1_cn", "label": "SMN1 copies", "value": 1.0}],
    "fusion_count": 0,
    "allele_reading": {"alleles": ["c.*3+80T>G"], "phasing_success": True},
}

_PARAPHASE_GENE = {
    "gene": "SMN1",
    "region_id": "smn",
    "region": "SMN1/SMN2",
    "medically_relevant": True,
    "status_rule": {"kind": "copy_number", "carrier_max": 1},
    "allele_rule": {"field": "smn1_alleles", "phasing_field": "phasing_success"},
    "expected_copy_number": {"SMN1": [2.0, 2.0]},
    "samples": [{**_PARAPHASE_SAMPLE, "loaded_at": "2026-11-18T09:00:00+00:00"}],
}

_TARGET_GENE = {
    "gene": "CFTR",
    "targets": 27,
    "weak_targets": 1,
    "min_mean": 45.5,
    "mean_of_means": 210.3,
    "below_fetal_read_depth": 0,
}

_TARGET_TOTALS = {
    "targets": 1200,
    "median_mean": 230.5,
    "q05_mean": 80.0,
    "below_critical": 2,
    "below_advisory": 9,
    "zero_mean": 0,
    "incomplete": 0,
    "critical_mean_depth": 30.0,
    "advisory_mean_depth": 100.0,
    "fetal_read_depth": 12.5,
    "below_fetal_read_depth": 3,
}

_NIPT_CANDIDATE = {
    "variant_id": "7-117530975-G-A",
    "genes": ["CFTR"],
    "category": 1,
    "cf_vaf": 0.04,
    "cf_alt_reads": 9,
    "cf_depth": 220,
    "father_state": "hom_ref",
    "paternal_transmission_probability": None,
    "maternal_allele_probability": 0.01,
    "max_population_af": 0.00001,
    "impact": "HIGH",
    "spliceai_max": 0.0,
    "clinvar_pathogenic": True,
    "other_cfdna_carriers": 0,
    "other_fathers": 0,
    "confidence": "standard",
    "flags": [],
}

_NIPT_RECESSIVE_GENE = {
    "gene": "CFTR",
    "risk": 0.25,
    "risk_uses_prior": False,
    "status": "carrier_or_unaffected",
    "carrier_probability": 0.5,
    "unaffected_probability": 0.25,
    "mode": "autosomal",
    "maternal_variant_id": "7-117530975-G-A",
    "paternal_variant_id": "7-117559590-A-G",
    "maternal": [{"variant_id": "7-117530975-G-A", "inherited_probability": 0.5, "category": 3, "note": None}],
    "paternal": [{"variant_id": "7-117559590-A-G", "inherited_probability": 0.5, "category": 5, "note": None}],
}

PREGNANCY = {
    "analysis": "monogenic_nipt:ZW1",
    "fetuses": ["FETUS1"],
    "facts": {"gestational_age": "13+2", "circumstances": ["vanishing_twin"]},
    "population": "unknown",
    "statement": (
        "Not known to be within the validated population: 13 weeks + 2 days at sampling; 1 fetus; vanishing twin "
        "(the validated population does not say whether it is included)."
    ),
}

_NIPT = {
    "samples": {"father": "FATHER1", "maternal_plasma": "PLASMA1", "fetuses": ["FETUS1"]},
    "analysis": "monogenic_nipt:ZW1",
    "multiple_pregnancy_note": None,
    "fetal_fraction": {
        "ff": 0.11,
        "ff_computed": 0.11,
        "ff_median": 0.105,
        "ci_low": 0.09,
        "ci_high": 0.13,
        "n_sites": 1850,
        "method": "paternal_het",
        "low_confidence": False,
        "vaf_q05": 0.03,
        "vaf_q95": 0.08,
        "status": "pass",
        "message": "Fetal fraction 11 % from 1,850 sites.",
    },
    "de_novo_window": {"strict_min": 0.04, "strict_max": 0.07, "loose_min": 0.03, "loose_max": 0.08},
    "category_counts": {"1": 2, "3": 40, "5": 38},
    "filter_counts": {"total": 1200, "quality": 1100, "classified": 80},
    "quality_failures": {"low_depth": 60, "strand_bias": 40},
    "checks": {
        "expected_fetal_reads": {
            "status": "pass",
            "message": "Expected 24 fetal reads at the median depth.",
            "expected_reads": 24.2,
            "median_depth": 220.0,
            "fetal_fraction": 0.11,
            "metric": "expected_fetal_reads",
            "warn_value": 15.0,
            "error_value": 10.0,
            "provisional": True,
        },
        "paternity": {
            "status": "pass",
            "message": "The father's alleles are in the plasma.",
            "hom_alt_transmitted": 310,
            "hom_alt_not_transmitted": 2,
            "het_transmitted": 160,
            "het_not_transmitted": 150,
            "hom_alt_rate": 0.994,
            "het_rate": 0.516,
        },
        "fetal_sex": {
            "call": "female",
            "status": "pass",
            "message": "Paternal X transmitted; no chrY reads.",
            "paternal_x": "female",
            "x_transmitted": 48,
            "x_not_transmitted": 1,
            "informative_sites": 49,
            "chry": "absent",
            "chry_profile": "female",
            "chry_fetal_fraction": 0.0,
        },
        "plasma_sample": {
            "status": "pass",
            "message": "A female plasma sample.",
            "profile": "female",
            "x_ratio": 1.01,
            "y_ratio": 0.0,
            "y_targets": 12,
        },
    },
    "target_coverage": {**_TARGET_TOTALS, "genes": [_TARGET_GENE]},
    "diagnostic_panel": {
        "panel_id": "panel-1",
        "name": "BeGECS v3",
        "version": 2,
        "source": "panelapp",
        "gene_count": 1400,
        "external_id": "1234",
        "external_version": "3.1",
        "external_version_created": "2026-01-10",
        "confidence_levels": ["3"],
        "source_updated_at": "2026-01-10T00:00:00+00:00",
        "genes_digest": "c" * 64,
    },
    "panel_target_coverage": {
        **_TARGET_TOTALS,
        "panel_genes": 1400,
        "genes_without_target": ["ZZZ3"],
        "genes_with_weak_target": [_TARGET_GENE],
        "genes_below_fetal_read_depth": [],
    },
    "diagnostic_candidates": {
        "criteria": {
            "rare_max_af_dominant": 0.001,
            "rare_max_af_recessive": 0.01,
            "effect_impacts": ["HIGH", "MODERATE"],
            "min_spliceai": 0.2,
            "clinvar_max_af": 0.05,
            "cohort_common_min_samples": 3,
            "repeat_min_units": 3.0,
            "reference": "NIPT-M diagnostic criteria v1",
        },
        "panel_id": "panel-1",
        "capped": False,
        "de_novo": [_NIPT_CANDIDATE],
        "paternal": [],
        "maternal": [],
        "recessive_genes": [_NIPT_RECESSIVE_GENE],
        "recessive_variants": [],
    },
    "coverage_notes": None,
    "variants": [
        {
            "variant_id": "7-117530975-G-A",
            "source": "mutect2",
            "chrom": "7",
            "position": 117530975,
            "ref": "G",
            "alt": "A",
            "genes": ["CFTR"],
            "category": 1,
            "category_label": "De novo",
            "maternal_state": "absent",
            "fetal_inheritance": "de_novo",
            "expected_vaf": 0.055,
            "observed_vaf": 0.041,
            "confidence": 0.97,
            "runner_up_category": 8,
            "runner_up_confidence": 0.02,
            "paternal_transmission_probability": None,
            "maternal_allele_probability": 0.01,
            "fetal_hom_alt_probability": None,
            "fetal_genotype_posterior": {"het": 0.97, "hom_ref": 0.03},
            "flags": [],
            "quality_failures": [],
            "plasma": {"alt_reads": 9, "depth": 220, "depth_estimated": False},
            "father": {"state": "hom_ref", "vaf": 0.0, "depth": 48},
            "de_novo": {"window": "strict", "score": 3, "label": "high", "reasons": ["in window"], "other_cfdna_carriers": 0},
            "recurrence": {
                "carriers": 0,
                "maternal": 0,
                "paternal_low_vaf": 0,
                "unexplained_low_vaf": 0,
                "unexplained_median_vaf": None,
                "protection": None,
            },
        }
    ],
    "not_classified": [{"variant_id": "7-117559590-A-G", "reason": "no_plasma_call"}],
    "recessive_genes": [_NIPT_RECESSIVE_GENE],
    "inputs": {
        "target_tables": [
            {"sample": "PLASMA1", "file": "PLASMA1.targets.tsv", "targets": 1200, "loaded_at": "2026-11-18T09:00:00+00:00"}
        ],
        "artifact_list": {
            "assay_key": "nipt-m-v2",
            "entries": 3,
            "digest": "d" * 64,
            "removed": 1,
            "kept": [{"variant_id": "7-117530975-G-A", "reason": "reported"}],
        },
    },
    "model": {
        "reference": "R NIPT-M v0.7.3",
        "overdispersion": 0.01,
        "maternal_het_bias": 0.5,
        "background_error_rate": 0.001,
        "maternal_allele_vaf_boundary": 0.25,
        "quality_filter": {"min_cf_dp": 20, "min_cf_alt_reads": 5, "min_qual": 15.0, "min_vaf": 0.01},
        "fetal_fraction": {"hard_floor": 0.02, "min_sites": 200, "max_ci_halfwidth": 0.05},
    },
}

_CNIPT_SAMPLE = {
    "sample_id": "PLASMA2",
    "qc_file": "PLASMA2.ccnv.qc.json",
    "status": "result",
    "no_result_reasons": [],
    "fetal_fraction": {
        "effective": 0.09,
        "active": 0.09,
        "active_se": 0.01,
        "active_source": "ffy",
        "ffy": 0.09,
        "ffx": None,
        "ffa": 0.08,
        "ff_size": 0.1,
    },
    "fetal_sex": "male",
    "sca": {"call": "XY", "is_aneuploid": False, "confidence": 0.99},
    "gestation": "singleton",
    "limits_of_detection": {
        "lod_ff_35mb": 0.04,
        "lod_ff_3mb": 0.08,
        "segmental_assessed_from_mb": 7.0,
        "statement": "Segmental changes from 7 Mb.",
    },
    "read_metrics": {"reads": 21000000.0, "duplicates": 0.08},
    "warnings": [],
    "targets": [
        {
            "target": "21",
            "verdict": "inconclusive",
            "reasons": ["the implied fetal fraction is discordant"],
            "claimed": True,
            "assessment": {
                "assessment": "maternal_or_mosaic",
                "note": "The mother carries the gain.",
                "assessed_verdict": "inconclusive",
                "current": True,
                "updated_by": "analyst",
                "updated_at": "2026-11-20T13:00:00Z",
            },
        }
    ],
    "findings": [
        {
            "chrom": "22",
            "start": 18000000,
            "end": 26000000,
            "size_mb": 8.0,
            "direction": "loss",
            "ratio": -0.07,
            "zscore": -4.2,
            "bin_count": 80,
            "ccnv_call": "loss",
            "expected_ratio": -0.066,
            "implied_ff": 0.095,
            "implied_ff_ratio": 1.06,
            "discordant": False,
            "discordance_reason": None,
            "origin_call": "INDETERMINATE",
            "kind": "segmental",
            "verdict": "high_risk",
            "reasons": ["|z| 4.2 at or above 3"],
            "cytoband": "22q11.21-22q12.1",
            "genes": {
                "count": 120,
                "dosage_sensitive": ["GENE_A"],
                "dosage_unread": 0,
                "dosage_releases": [{"release": "2026-12-01", "checksum": "sha-1"}],
            },
            "known_cnv_regions": [
                {
                    "id": "region-1",
                    "label": "REGION_A",
                    "chr": "22",
                    "start": 18900001,
                    "end": 21500000,
                    "cytoband": "22q11.21",
                    "recurrent": True,
                    "hi_score": 3,
                    "ts_score": 2,
                    "covered": 1.0,
                }
            ],
        }
    ],
    "bounds": [{"key": "ff_min", "label": "Fetal fraction", "unit": "%", "warn_value": 4.0, "error_value": 2.0, "provisional": True}],
    "rule": {"threshold_profile": "default", "whole_chromosome_share": 0.8, "maternal_or_mosaic_origins": ["maternal"]},
    "inputs": {
        "qc_digest": "e" * 64,
        "segments": 120,
        "segments_digest": "f" * 64,
        "segment_files": [{"file": "PLASMA2.segments.bed", "rows": 120, "loaded_at": "2026-11-18T09:30:00+00:00"}],
    },
}

# Concluded where CoGA called a carrier, the chromosomes with the note they need.
_PGT_CONCLUSION = {
    "results": [{"position": 1, "label": "CFTR", "call": "carrier", "one_side": None, "result": "carrier"}],
    "chromosomes": "abnormal",
    "note": "Trisomy 21.",
    "current": True,
    "updated_by": "analyst",
    "updated_at": "2026-11-18T10:00:00Z",
}

_PGT = {
    "indications": [
        {
            "position": 1,
            "label": "CFTR",
            "region_of_interest": {"query": "CFTR", "label": "CFTR", "source": "gene", "chrom": "7", "start": 117480025, "end": 117668665},
            "window": {"chrom": "7", "start": 116480025, "end": 118668665},
            "inheritance_model": "AR",
            "clear_donor": None,
            "causal_variants": [
                {"chr": "7", "pos": 117559590, "ref": "ATCT", "alt": "A", "name": "c.1521_1523del", "carried_by": "both"}
            ],
            "causal_variants_outside": [],
            "carrier_tests_of": ["GRANDFATHER1"],
            "members": [
                {
                    "sample": "GRANDFATHER1",
                    "person_id": "GRANDFATHER1",
                    "role": "relative",
                    "parent_side": None,
                    "parents": [],
                    "open_sides": [],
                    "parents_related": None,
                    "sex": "male",
                    "affected": False,
                    "clinical_status": "unaffected",
                    "carrier_status": "not_carrier",
                    "carrier_type": None,
                    "carrier_test": {"variants": [1], "report": "R-1001"},
                    "risk_state": None,
                },
                {
                    "sample": "EMB1",
                    "person_id": "EMB1",
                    "role": "embryo",
                    "parent_side": None,
                    "parents": [],
                    "open_sides": [],
                    "parents_related": None,
                    "sex": None,
                    "affected": False,
                    "clinical_status": None,
                    "carrier_status": None,
                    "carrier_type": None,
                    "carrier_test": None,
                    "risk_state": None,
                }
            ],
            "disease_haplotype_resolved": True,
            "disease_haplotypes": [
                {
                    "origin": "paternal",
                    "homolog": "1",
                    "kind": "recessive-paternal",
                    "read_from": [{"sample": "GRANDFATHER1", "status": "not_carrier", "homologs": ["0"], "recombinations": [27_350_000]}],
                }
            ],
            "contradictions": [
                {"side": "maternal", "members": [{"sample": "AUNT", "status": "carrier", "homologs": ["1"], "recombinations": []}]}
            ],
            "gated_members": [],
            "unused_relatives": [
                {"sample": "AUNT", "side": "maternal", "reason": "markers_off_block", "flank": "left", "markers": 40, "discordance": 0.45}
            ],
            "phase_corrections": [],
            "embryos": [
                {
                    "sample": "EMB1",
                    "sex": "female",
                    "call": "carrier",
                    "roi_not_covered": False,
                    "undecided_sides": [],
                    "sex_dependent": None,
                    "one_side": None,
                    "inherited": [{"origin": "paternal", "homolog": "1", "start": 117480025, "end": 117668665}],
                    "recombinations": [],
                    "qc": {
                        "informative_sites": 120,
                        "mendel_errors": 0,
                        "mendel_rate": 0.0,
                        "paternal_markers": 30,
                        "maternal_markers": 28,
                        "paternal_markers_left": 15,
                        "paternal_markers_right": 15,
                        "maternal_markers_left": 14,
                        "maternal_markers_right": 14,
                        "paternal_discordance": 0.0,
                        "maternal_discordance": 0.0,
                        "paternal_block_markers": 12,
                        "maternal_block_markers": 11,
                        "paternal_block_discordance": 0.0,
                        "maternal_block_discordance": 0.0,
                    },
                    "qc_verdict": {"status": "pass", "sides": [], "findings": []},
                    "mixed_homologs": [],
                    "markers_off_block": [],
                    "sides_without_markers": [],
                }
            ],
            "blocks_read": 1200,
            "blocks_digest": "o" * 64,
            "markers_truncated": False,
        }
    ],
    "combined": [
        {"sample": "EMB1", "sex": "female", "call": "carrier", "indications": [1], "conclusion": _PGT_CONCLUSION}
    ],
    "copy_number": {
        "longer_than": 10000000,
        "embryos": [
            {
                "sample": "EMB1",
                "callers": [
                    {
                        "source": "qdnaseq",
                        "gain_log2": 0.35,
                        "loss_log2": -0.35,
                        "min_length_kb": 10.0,
                        "bound_profiles": {
                            "segment_calls.gain_log2": "pgt",
                            "segment_calls.loss_log2": "pgt",
                            "segment_calls.min_length_kb": "provisional",
                        },
                        "gain_mosaic_percent": 55,
                        "loss_mosaic_percent": 43,
                        "karyotype": "XX",
                        "unread_chromosomes": ["16"],
                    }
                ],
                "changes": [
                    {
                        "chr": "21",
                        "change": "gain",
                        "calls": [
                            {
                                "source": "qdnaseq",
                                "start": 14000001,
                                "end": 46500000,
                                "log2_ratio": 0.58,
                                "expected_log2": 0.0,
                                "iscn": "seq[GRCh38] (21)x3",
                            }
                        ],
                    }
                ],
                "shorter_calls": 2,
            }
        ],
    },
    "pipeline_reading": {
        "parent": "MOTHER",
        "haplotypes": [
            {"haplotype": "H1", "affected": 0, "normal": 500},
            {"haplotype": "H2", "affected": 400, "normal": 0},
        ],
        "conclusion": "MOTHER: H1 is normal haplotype and H2 is affected haplotype.",
    },
    "inputs": {
        "haplotype_sources": [
            {"sample": "EMB1", "source": "glimpse2", "filename": "EMB1.haplotypes.bed", "blocks": 1200, "loaded_at": "2026-11-18T09:00:00+00:00"}
        ],
        "blocks_outdated": False,
    },
    "rules": {
        "window_flank": 1000000,
        "recombination_flank": 1000000,
        "phase_switch_uncertainty": 3,
        "qc_thresholds": {
            "min_informative_sites": 20,
            "max_mendel_rate": 0.02,
            "min_markers_per_flank": 6,
            "max_marker_discordance": 0.1,
            "min_discordance_markers": 20,
        },
    },
}

def _couple_finding(kind: str, key: str, name: str, basis: str, **overrides: Any) -> dict[str, Any]:
    return {
        "kind": kind,
        "key": key,
        "name": name,
        "genotype": None,
        "weight": "known",
        "basis": basis,
        "locus": None,
        "other_families": None,
        **overrides,
    }


_COUPLE_CLINVAR = _couple_finding(
    "small_variant", "1-2000-C-T", "GENE1 c.20C>T", "ClinVar Pathogenic", genotype="0/1", locus="1:2000-2000"
)
_COUPLE: dict[str, Any] = {
    "panel": {"panel_id": "panel-1", "name": "BeGECS v3", "version": 2, "gene_count": 2},
    "partners": [{"samples": ["MOTHER"], "sex": "female"}, {"samples": ["FATHER1"], "sex": "male"}],
    "criteria": ["Genes: BeGECS v3 version 2 (2 genes)."],
    "not_read": ["FATHER1: no SVs loaded."],
    "at_risk": [
        {
            "gene": "GENE1",
            "on_panel": True,
            "reason": "Both partners carry a disease-causing finding",
            "partners": [
                {"findings": [_COUPLE_CLINVAR], "not_read": []},
                {
                    "findings": [
                        _COUPLE_CLINVAR,
                        _couple_finding(
                            "structural_variant",
                            "1-2100-2900-DEL",
                            "DEL 1:2100-2900",
                            "not classified",
                            weight="uncertain",
                            genotype="0/1",
                            locus="1:2100-2900",
                            other_families=3,
                        ),
                    ],
                    "not_read": ["SVs not loaded"],
                },
            ],
        },
        {
            "gene": "SMN1",
            "on_panel": True,
            "reason": "Both partners carry a disease-causing finding",
            "partners": [
                {"findings": [_couple_finding("paraphase", "smn1", "SMN1: 1 copy", "Paraphase: carrier")], "not_read": []}
                for _partner in range(2)
            ],
        },
    ],
    "to_assess": [],
    "unmatched": [],
    "set_aside": [],
}

_KNOWN_PATHOGENIC_VARIANT: dict[str, Any] = {
    "variant_id": "13-32340300-G-T",
    "gene": "GENE2",
    "name": "GENE2 c.300G>T p.(Glu100Ter)",
    "genes": ["GENE2"],
    "carriers": [
        {"sample": "PROBAND", "genotype": "0/1", "depth": 31, "fraction": 0.48, "failed_filters": ["LowQual"]}
    ],
    "clinvar": {"classification": "Pathogenic", "stars": 2},
    "second_hit": {"variants": ["DEL 13:32300000-32390000"], "structural_variants_read": True},
    "secondary_finding": {
        "gene": "GENE2",
        "list_version": "3.3",
        "variants_to_report": "P and LP (2 variants)",
        "possible": True,
    },
    "reviewed": False,
}

_HOMOZYGOSITY_LIMITS = {
    "window": 100_000,
    "min_length": 5_000_000,
    "max_gap": 10_000_000,
    "min_genotype_quality": 20,
    "min_depth": 8,
    "min_window_snvs": 10,
    "min_homozygous_share": 0.88,
    "min_one_parent_share": 0.9,
    "min_one_parent_sites": 20,
    "max_deletion_depth": 0.75,
    "min_named_share": 0.015625,
    "max_one_chromosome_share": 0.5,
    "warning_share": 0.125,
}

# What a family the homozygosity reading does not cover holds.
_HOMOZYGOSITY_NOT_ASSESSED = {
    "status": "not_assessed",
    "message": "Not assessed: only the small variants of a whole-genome analysis are read.",
    "callset": None,
    "members": [],
    "trios": [],
    "expected": "Expected share of the autosomes: 6.25% for a child of first cousins.",
    "not_shown": "Not shown: mosaic uniparental disomy.",
    "chromosome_lengths": {},
    "limits": _HOMOZYGOSITY_LIMITS,
}

SNAPSHOT_BODY: dict[str, Any] = {
    "record_format": "coga-signed-record/1",
    "record_statement": STATEMENT,
    "family_id": "FAM001",
    "family_purpose": "patient",
    "request_id": "REQ-1",
    "analysis_type": "monogenic_nipt:ZW1",
    "assembly": "GRCh38",
    "modules": [
        {"key": "vep", "label": "VEP", "version": "113", "detail": "cache 113", "layer": "pipeline", "by_modality": {"snv": "113"}},
        {"key": "gnomad", "label": "gnomAD", "version": "4.1", "detail": None, "layer": "reference", "by_modality": None},
    ],
    "software": {"version": "0.9.0", "git_sha": "0123456789abcdef"},
    "drift": {
        "checked": 2,
        "drifted_count": 1,
        "drifted": [
            {
                "variant_id": "7-117530975-G-A",
                "acmg_class": "acmg_class_5",
                "classified_by": "analyst",
                "classified_at": "2026-11-20T10:00:00+00:00",
                "status": "drifted",
                "annotation_version_from": "vep-113",
                "annotation_version_to": "vep-114",
                "clinvar_coga_from": [_CLINVAR],
                "clinvar_coga_to": [{**_CLINVAR, "classification": "Likely pathogenic"}],
                "changed": ["clinvar_coga"],
                "evidence_from": {"transcript_id": "NM_000492.4", "gnomad_af": 0.0001, "gnomad_annotated": ["exomes"]},
                "evidence_to": {"transcript_id": "NM_000492.4", "gnomad_af": 0.0001, "gnomad_annotated": ["exomes"]},
            },
            {
                "variant_id": "7-117559590-A-G",
                "acmg_class": "acmg_class_4",
                "classified_by": None,
                "classified_at": None,
                "status": "no_snapshot",
                "annotation_version_from": None,
                "annotation_version_to": None,
                "clinvar_coga_from": None,
                "clinvar_coga_to": None,
                "changed": [],
                "evidence_from": None,
                "evidence_to": None,
            },
        ],
    },
    "structural_drift": {
        "checked": 1,
        "drifted_count": 1,
        "drifted": [
            {
                "variant_id": "sniffles2:7-117480000-117520000-DEL",
                "classification": "likely_pathogenic",
                "cnv_class": "cnv_class_4",
                "classified_by": "analyst",
                "classified_at": "2026-11-20T11:00:00+00:00",
                "status": "drifted",
                "changed": ["gene_symbols"],
                "evidence_from": _STRUCTURAL_EVIDENCE,
                "evidence_to": {**_STRUCTURAL_EVIDENCE, "gene_symbols": ["CFTR", "ASZ1"], "gene_count": 2},
            }
        ],
    },
    "sample_qc": {
        "overall_status": "pass",
        "application": "nipt",
        "application_label": "Monogenic NIPT",
        "application_summary": "Father, maternal plasma and fetus.",
        "genotype_source": "mutect2",
        "sex_checks": [
            {
                "sample_id": "FATHER1",
                "recorded_sex": "male",
                "inferred_sex": "male",
                "x_het_rate": 0.01,
                "x_sites": 1500,
                "status": "pass",
                "message": "Recorded male, inferred male.",
            }
        ],
        "relatedness_checks": [
            {
                "sample_a": "MOTHER",
                "sample_b": "PROBAND",
                "expected_relationship": "parent",
                "inferred_relationship": "parent",
                "kinship": 0.25,
                "ibs0_rate": 0.0,
                "informative_sites": 20000,
                "pipeline_kinship": {
                    "kinship": 0.24,
                    "ibs0_rate": 0.0002,
                    "sites": 5000,
                    "degree": "first-degree",
                    "note": None,
                },
                "status": "pass",
                "message": "Parent, as expected.",
            }
        ],
        "mendelian_checks": [
            {
                "child": "PROBAND",
                "parents": ["MOTHER", "FATHER1"],
                "informative_sites": 18000,
                "mendel_errors": 9,
                "mendel_rate": 0.0005,
                "status": "pass",
                "message": "9 Mendelian errors in 18,000 sites.",
            }
        ],
        "paternity_check": {
            "father": "FATHER1",
            "hom_alt_transmitted": 310,
            "hom_alt_not_transmitted": 2,
            "het_transmitted": 160,
            "het_not_transmitted": 150,
            "status": "pass",
            "message": "The father's alleles are in the plasma.",
        },
        "fetal_sex_check": {
            "inferred_sex": "female",
            "x_transmitted": 48,
            "x_not_transmitted": 1,
            "informative_sites": 49,
            "status": "pass",
            "message": "Paternal X transmitted.",
        },
        "category_qc_check": {
            "denovo": 2,
            "paternal_absent": 1,
            "maternal_informative": 78,
            "maternal_inherited": 40,
            "maternal_inherited_rate": 0.51,
            "status": "pass",
            "message": "Maternal transmission near 50 %.",
        },
        "contamination": [
            {
                "sample_id": "FATHER1",
                "estimate": 0.004,
                "sites": 9000,
                "message": "About 0.4% of the DNA is estimated to be someone else's.",
            },
            {
                "sample_id": "MOTHER",
                "estimate": None,
                "sites": 120,
                "message": "Contamination not estimated: 120 usable homozygous-alternate sites.",
            },
        ],
        "autosomal_sites": 25000,
        "notes": ["NIPT checks read the analysis of pregnancy ZW1."],
    },
    "sequencing_qc": {
        "analyses": {
            "monogenic_nipt:ZW1": {
                "profiles": [{"key": "nipt", "label": "NIPT"}, {"key": "default", "label": "Default"}],
                "thresholds": {
                    "mean_depth": {"warn_value": 30.0, "error_value": 20.0, "warn_profile_key": "nipt", "error_profile_key": "default"}
                },
                "samples": {
                    "PLASMA1": {
                        "verdict": "pass",
                        "metrics": [
                            {
                                "metric_key": "mean_depth",
                                "label": "Mean depth",
                                "unit": "x",
                                "direction": "higher_is_better",
                                "value": 220.0,
                                "warn_value": 30.0,
                                "error_value": 20.0,
                                "verdict": "pass",
                                "warn_profile_key": "nipt",
                                "error_profile_key": "default",
                            }
                        ],
                        "breached": [],
                    }
                },
            }
        },
        "unavailable": None,
    },
    "import_incomplete": {
        "at": "2026-11-18T08:00:00+00:00",
        "failed_datasets": ["structural_variants"],
        "imported_datasets": ["small_variants"],
        "job_id": "job-7",
        "failed_jobs": {"structural_variants": "job-7"},
        "failed_analysis_types": {"structural_variants": ["monogenic_nipt:ZW1"]},
    },
    "import_unfinished": {
        "job-8": {
            "job_id": "job-8",
            "at": "2026-11-19T08:00:00+00:00",
            "analysis_type": "monogenic_nipt:ZW1",
            "datasets": ["tracks"],
            "finished_datasets": [],
            "whole_family": False,
        }
    },
    "package_source_changes": [
        {
            "delivery_id": "delivery-1",
            "folder": "FAM001_ZW1",
            "kind": "changed",
            "imported_fingerprint": "g" * 64,
            "fingerprint": "h" * 64,
            "listed": True,
            "added": ["extra.vcf.gz"],
            "removed": [],
            "changed": [],
            "added_count": 1,
            "removed_count": 0,
            "changed_count": 0,
            "detected_at": "2026-11-21T06:00:00+00:00",
            "found_at_sign_out": False,
            "archived": None,
            "refused": None,
            "analysis_type": "monogenic_nipt:ZW1",
        }
    ],
    "reported_variants": [
        {
            "variant_id": "7-117530975-G-A",
            "classification": "Pathogenic (class 5)",
            "acmg_class": "acmg_class_5",
            "acmg": {
                "criteria": [
                    {
                        "code": "PVS1",
                        "strength": "very_strong",
                        "accepted": True,
                        "evidence": None,
                        "auto_suggested": True,
                        "note": "Loss of function is the known mechanism.",
                        "pmids": ["12345678"],
                    }
                ],
                "point_total": 8,
                "classification": "Pathogenic",
                "vus_tier": None,
            },
            "tags": ["report"],
            "note": "Confirmed by Sanger.",
            "evidence_snapshot": _SMALL_EVIDENCE,
            "compound_het": {
                "partner_variant_ids": ["7-117559590-A-G"],
                "gene": "CFTR",
                "classification": "Pathogenic (class 5)",
                "tags": ["report"],
                "note": None,
                "phase_status": "trans",
            },
            "class_shown": "acmg_class_5",
            "classified_for": {"condition": "Cystic fibrosis", "condition_id": "MONDO:0009061", "inheritance": "AR"},
            "classified_by": "analyst",
            "classified_at": "2026-11-20T10:00:00+00:00",
        }
    ],
    "reported_structural_variants": [
        {
            "variant_id": "sniffles2:7-117480000-117520000-DEL",
            "classification": "likely_pathogenic",
            "cnv_class": "cnv_class_4",
            "cnv_point_total": 0.9,
            "cnv_acmg": {
                "kind": "loss",
                "criteria": [{"code": "2A", "points": 1.0, "accepted": True, "evidence": None, "auto_suggested": False, "pmids": []}],
                "point_total": 0.9,
                "classification": "Likely pathogenic",
            },
            "tags": ["report"],
            "note": None,
            "evidence_snapshot": {
                "evidence": _STRUCTURAL_EVIDENCE,
                "evidence_hash": "i" * 64,
                "versions": {"vep": "113"},
                "captured_at": "2026-11-20T11:00:00+00:00",
            },
            "class_shown": "cnv_class_4",
            "classified_for": None,
            "classified_by": "analyst",
            "classified_at": "2026-11-20T10:00:00+00:00",
        }
    ],
    # One person sampled in two tissues: two members, each read, told apart by tissue.
    "members": {
        "members": [
            {
                "sample_id": "PROBAND",
                "role": "proband",
                "sex": "female",
                "clinical_status": "affected",
                "tissue": "blood",
                "same_individual_as": ["PROBAND_M"],
            },
            {
                "sample_id": "PROBAND_M",
                "role": "relative",
                "sex": "female",
                "clinical_status": "unknown",
                "tissue": "muscle",
                "same_individual_as": ["PROBAND"],
            },
        ]
    },
    "clinical_question": {
        "phenotypes": [
            {
                "sample_id": "PROBAND",
                "terms": [
                    {"hpo_id": "HP:0001250", "label": "Seizure", "status": "present"},
                    {"hpo_id": "HP:0001252", "label": "Hypotonia", "status": "absent"},
                ],
            }
        ],
        "indications": [
            {
                "label": "Cystic fibrosis",
                "roi_query": "CFTR",
                "roi": {"label": "CFTR", "chrom": "7", "start": 117480025, "end": 117668665},
                "inheritance_model": "AR",
                "clear_donor": None,
                "causal_variants": [
                    {"chr": "7", "pos": 117559590, "ref": "ATCT", "alt": "A", "name": "c.1521_1523del", "carried_by": "both"}
                ],
                "members": [
                    {
                        "sample_id": "PROBAND",
                        "clinical_status": "affected",
                        "carrier_status": "unknown",
                        "carrier_type": None,
                        "carrier_test": None,
                        "pgt_role": None,
                    },
                    {
                        "sample_id": "MOTHER",
                        "clinical_status": "unaffected",
                        "carrier_status": "carrier",
                        "carrier_type": "proven",
                        "carrier_test": {"variants": [1], "report": "R-1002"},
                        "pgt_role": None,
                    },
                ],
            },
            {
                "label": "Unnamed region",
                "roi_query": None,
                "roi": None,
                "inheritance_model": "XLR",
                "clear_donor": "egg",
                "causal_variants": [],
                "members": [],
            },
        ],
    },
    "variant_descriptions": {
        "small": [
            {
                "variant_id": "7-117530975-G-A",
                "source": "mutect2",
                "chrom": "7",
                "start": 117530975,
                "end": 117530975,
                "ref": "G",
                "alt": "A",
                "gene": "CFTR",
                "gene_id": "ENSG00000001626",
                "transcript": "NM_000492.4",
                "hgvsg": "NC_000007.14:g.117530975G>A",
                "hgvsc": "c.1521_1523del",
                "hgvsp": "p.Phe508del",
                "consequence": "missense_variant",
                "impact": "MODERATE",
                "mane_select": True,
                "canonical": True,
                "genotypes": [
                    {"sample": "FATHER1", "gt": "0/0", "dp": 48, "gq": 99, "ad": [48, 0], "af": [0.0]},
                    {"sample": "PLASMA1", "gt": "0/1", "dp": 220, "gq": None, "ad": [211, 9], "af": [0.041]},
                ],
            }
        ],
        "structural": [
            {
                "variant_id": "sniffles2:7-117480000-117520000-DEL",
                "source": "sniffles2",
                "sv_type": "DEL",
                "copy_change": "loss",
                "chrom": "7",
                "start": 117480000,
                "end": 117520000,
                "length": 40000,
                "remote_chrom": None,
                "remote_start": None,
                "annotated_genes": ["CFTR"],
                "gene_location": {
                    "location": "exonic",
                    "genes": [
                        {
                            "gene": "CFTR",
                            "transcript_id": "ENST_CFTR",
                            "mane_select": True,
                            "exon_count": 27,
                            "exons": [3, 4, 5],
                            "introns": [],
                            "whole_transcript": False,
                            "ends_inside": 2,
                        }
                    ],
                },
                "cytoband": "7q31.2",
                "iscn": "seq[GRCh38] 7q31.2(117480000_117520000)x1",
                "segment_calls": [],
                "segment_call_bounds": None,
                "known_cnv_regions": [],
                "genotypes": [
                    {
                        "sample": "PROBAND",
                        "gt": "0/1",
                        "cn": 1,
                        "read_support": 14,
                        "qual": 60.0,
                        "filter": "PASS",
                        "log2_ratio": None,
                    }
                ],
            }
        ],
    },
    "second_hits": {
        "cut_offs": {
            "small_variants": {
                "impacts": ["HIGH", "MODERATE"],
                "canonical_transcript_only": True,
                "min_spliceai": 0.2,
                "max_gnomad_af": 0.02,
                "max_gnomad_popmax_af": 0.02,
                "max_other_families": 1,
                "clinvar_pathogenic_passes": True,
                "min_genotype_quality": 15,
                "min_depth": 6,
                "min_allele_fraction": 0.18,
                "min_alt_reads": 3,
            },
            "structural_variants": {"population_af_below": 0.01, "max_other_families": 3, "min_supporting_reads": 4},
        },
        "pairs": [
            {
                "gene": "CFTR",
                "variant": {
                    "kind": "structural_variant",
                    "variant_id": "sniffles2:7-117480000-117520000-DEL",
                    "name": "DEL 7:117480000-117520000 (CFTR)",
                },
                "partner": {
                    "kind": "small_variant",
                    "variant_id": "7-117530975-G-A",
                    "name": "CFTR c.1521_1523del p.Phe508del",
                },
                "phase": "trans",
                "phase_evidence": "segregation",
            }
        ],
    },
    "unreported_pathogenic": {
        "variants": [
            {
                "kind": "small_variant",
                "variant_id": "13-32338200-G-T",
                "name": "GENE2 c.100G>T p.(Glu34Ter)",
                "class_shown": "Pathogenic - class 5",
            }
        ],
        "one_partner_only": 0,
    },
    "marked_searches": {
        "searches": [
            {
                "kind": "small_variants",
                "name": "Epilepsy panel, ranked",
                "marked_by": "analyst",
                "marked_at": "2026-11-19T11:00:00+00:00",
                "variants_changed": True,
                "pedigree_changed": False,
                "filters": [
                    {"name": "panel_id", "values": ["panel-1"]},
                    {"name": "review_tag", "values": ["to_check"]},
                    {"name": "exclude_gene", "values": ["GENEOLD"]},
                    {"name": "prioritize", "values": ["true"]},
                ],
                "inputs": {
                    "assembly": "GRCh38",
                    "panel": {
                        "panel_id": "panel-1",
                        "name": "BeGECS v3",
                        "version": 2,
                        "source": "panelapp",
                        "gene_count": 1400,
                        "external_id": "1234",
                        "external_version": "3.1",
                        "external_version_created": "2026-01-10",
                        "confidence_levels": ["3"],
                        "source_updated_at": "2026-01-10T00:00:00+00:00",
                    },
                    "gene_names": [
                        {
                            "filter": "exclude_gene",
                            "name": "GENEOLD",
                            "state": "read",
                            "genes": [{"symbol": "GENENEW", "hgnc_id": "HGNC:1"}],
                        }
                    ],
                    "clinvar_release": "2026-11-01",
                    "clinical_cnvs": None,
                    "phenotype": {
                        "terms": [{"hpo_id": "HP:0001250", "label": "Seizure"}],
                        "hpo_release": "2026-09-01",
                        "monarch_release": "2026-10",
                    },
                    "same_person": [["PROBAND", "PROBAND_LR"]],
                    "without_calls": [
                        {"sample_id": "FATHER1", "role": "father", "inheritance_reading": "unaffected"}
                    ],
                    "tag_labels": {"to_check": "To check"},
                },
                "variants": 5000,
                "count": "at_least",
                "candidate_limit": 5000,
                "genes": 812,
                "known_cnvs_unavailable": False,
            },
            {
                "kind": "structural_variants",
                "name": "Rare CNVs",
                "marked_by": "analyst",
                "marked_at": "2026-11-19T11:05:00+00:00",
                "variants_changed": False,
                "pedigree_changed": False,
                "filters": [{"name": "keep_known_cnvs", "values": ["true"]}],
                "inputs": {
                    "assembly": "GRCh38",
                    "panel": None,
                    "gene_names": [],
                    "clinvar_release": None,
                    "clinical_cnvs": {
                        "source": "clingen",
                        "release": "2026-09-01",
                        "release_date": "2026-09-01",
                        "source_url": "https://example.org/clingen",
                        "loaded_at": "2026-10-01T00:00:00+00:00",
                        "records": 1234,
                    },
                    "phenotype": None,
                    "same_person": [],
                    "without_calls": [],
                    "tag_labels": {},
                },
                "variants": 12,
                "count": "exact",
                "candidate_limit": None,
                "genes": 9,
                "known_cnvs_unavailable": False,
            },
        ]
    },
    "requested_panels": {
        "panels": [
            {
                "panel_id": "panel-2",
                "name": "Epilepsy",
                "version": 3,
                "source": "local",
                "gene_count": 4,
                "external_id": "P-12",
                "external_version": "2",
                "external_version_created": None,
                "confidence_levels": None,
                "source_updated_at": None,
                "genes_digest": "k" * 64,
                "set_by": "analyst",
                "set_at": "2026-11-19T09:00:00+00:00",
                "genes_without_coordinates": ["GENE4"],
                "small_variants": {"searches": ["Epilepsy panel, ranked"], "genes_not_read": ["GENE3", "GENE4"]},
                "structural_variants": {"searches": [], "genes_not_read": []},
                "coverage": [{"sample": "PROBAND", "partly": ["GENE2"], "not_assessed": ["GENE4"]}],
            }
        ],
        "searches_not_told": ["Earlier panel"],
        "without_depth": ["FATHER1"],
    },
    "known_pathogenic": {
        "status": "checked",
        "without_calls": [],
        "clinvar_release": "2026-11-01",
        "min_stars": 2,
        "every_gene": "panel_not_held",
        "panels_not_held": [
            {
                "panel_id": "panel-1",
                "name": "BeGECS v3",
                "version": 2,
                "source": "panelapp",
                "gene_count": 1400,
                "external_id": "1234",
                "external_version": "3.1",
                "external_version_created": "2026-01-10",
                "confidence_levels": ["3"],
                "source_updated_at": "2026-01-10T00:00:00+00:00",
            }
        ],
        "variants": [_KNOWN_PATHOGENIC_VARIANT, {**_KNOWN_PATHOGENIC_VARIANT, "variant_id": "17-7674220-C-T", "reviewed": True}],
        "left_out": {"fewer_stars": 1, "outside_searches": 0, "recessive_carriers": 2},
        "secondary_finding_not_known": ["GENE3"],
    },
    "gene_panels": {
        "applied": [
            {
                "panel_id": "panel-1",
                "name": "BeGECS v3",
                "version": 2,
                "source": "panelapp",
                "gene_count": 1400,
                "external_id": "1234",
                "external_version": "3.1",
                "external_version_created": "2026-01-10",
                "confidence_levels": ["3"],
                "source_updated_at": "2026-01-10T00:00:00+00:00",
                "first_applied_at": "2026-11-19T10:00:00+00:00",
                "first_applied_by": "analyst",
                "first_search": "carrier screening",
                "analysis": "expanded_carrier_screening",
            }
        ]
    },
    "reference_data": {
        "gene_reference": {
            "genes": ["CFTR"],
            "sources": [{"source": "hgnc", "status": "ok", "release": "2026-10", "checksum": "j" * 64, "genes": ["CFTR"]}],
            "not_in_reference": [],
        },
        "clinical_cnvs": {
            "source": "clingen",
            "release": "2026-09-01",
            "release_date": "2026-09-01",
            "source_url": "https://example.org/clingen",
            "loaded_at": "2026-10-01T00:00:00+00:00",
            "records": 1234,
        },
        "clinvar_coga": {
            "release": "2026-11-16",
            "source_version": "clinvar_20261116.vcf.gz",
            "source_url": "https://example.org/clinvar",
            "loaded_at": "2026-11-17T00:00:00+00:00",
            "records": 3000000,
        },
    },
    "repeat_expansions": {
        "catalogue": {"loci": 60, "sources": ["STRchive"], "digest": "k" * 64},
        "count_unit_margin": 5,
        "loci": [_REPEAT_LOCUS],
        "unanswered": {
            "loci": [
                {
                    "locus_id": "FXS_FMR1",
                    "name": "FMR1",
                    "genes": ["FMR1"],
                    "disease": "Fragile X syndrome",
                    "no_call": ["PROBAND"],
                    "not_in_file": ["MOTHER"],
                }
            ],
            "weak_evidence_loci": [
                {
                    "locus_id": "TOF_TBX1",
                    "name": "TBX1",
                    "genes": ["TBX1"],
                    "disease": "Tetralogy of Fallot",
                    "no_call": [],
                    "not_in_file": ["MOTHER", "PROBAND"],
                }
            ],
            "without_calls": ["FATHER1"],
            "targeted": False,
        },
    },
    "paraphase": {
        "catalogue": {"regions": 12, "digest": "l" * 64},
        "genes": [_PARAPHASE_GENE],
        "unanswered": {"loci": [], "weak_evidence_loci": [], "without_calls": [], "targeted": True},
    },
    "mitochondrial": {
        "samples": [
            {
                "sample_id": "PROBAND",
                "tissue": "muscle",
                "haplogroup": "H1a1",
                "mean_depth": 1840.5,
                "min_depth": 210.0,
                "depth_source": "coverage BED",
                "breadth": 1.0,
                "contamination": 0.012,
                "qc_status": "warn",
                "qc_notes": ["Contamination estimate is at or above the configured limit of 0.01."],
            },
            {
                "sample_id": "MOTHER",
                "tissue": None,
                "haplogroup": None,
                "mean_depth": None,
                "min_depth": None,
                "depth_source": None,
                "breadth": None,
                "contamination": None,
                "qc_status": "skip",
                "qc_notes": [],
            },
        ],
        "limits": {
            "mtdna.contamination": {
                "warn_value": 0.01,
                "error_value": None,
                "warn_profile_key": "long_read_wgs",
                "error_profile_key": None,
            }
        },
        "heteroplasmy_threshold": 0.02,
        "homoplasmy_threshold": 0.95,
        "small_variant_count": 34,
        "reported_variants": [
            {
                "variant_id": "MT-3243-A-G",
                "label": "m.3243A>G",
                "levels": [
                    {
                        "sample_id": "PROBAND",
                        "heteroplasmy": 0.62,
                        "interval": {"low": 0.59, "high": 0.65},
                        "depth": 1200,
                        "alt_depth": 744,
                        "zygosity": "heteroplasmic",
                    }
                ],
                "maternal_transmission": "mother_not_assessed",
                "differs_between_tissues": False,
                "rises_from_mother": False,
            }
        ],
        "structural_variants": [
            {
                "variant_id": "Sniffles2.DEL.1M0",
                "sv_type": "DEL",
                "start": 8482,
                "end": 13460,
                "length": 4978,
                "genes": ["MT-ATP8", "MT-ATP6"],
                "source": "sniffles2_mito",
                "filters": ["PASS"],
                "calls": [
                    {"sample_id": "PROBAND", "genotype": "0/1", "heteroplasmy": 0.31, "read_support": 372}
                ],
            }
        ],
    },
    "homozygosity": {
        **_HOMOZYGOSITY_NOT_ASSESSED,
        "status": "assessed",
        "message": None,
        "callset": "haplotypecaller",
        "members": [
            {
                "sample_id": "PROBAND",
                "message": "1 homozygous stretch of 5 Mb or more: 102.0 Mb, 3.5% of the 2,875.0 Mb read.",
                "stretches": [
                    {"chromosome": "15", "start": 1, "end": 101_991_189, "het_share": 0.004, "depth_ratio": 1.01}
                ],
                "total_length": 101_991_189,
                "read_length": 2_875_000_000,
                "share": 0.0355,
                "not_read": [],
                "relationships": [],
                "relatedness": "No relationship of the parents is named, because half of the length or more lies on one chromosome.",
                "warning": None,
            },
            {
                "sample_id": "FATHER1",
                "message": "Not read: the callset holds no call of this sample.",
                "stretches": [],
                "total_length": 0,
                "read_length": 0,
                "share": None,
                "not_read": ["1", "2"],
                "relationships": [],
                "relatedness": None,
                "warning": None,
            },
            {
                "sample_id": "MOTHER",
                "message": "4 homozygous stretches of 5 Mb or more: 400.0 Mb, 13.9% of the 2,875.0 Mb read.",
                "stretches": [],
                "total_length": 400_000_000,
                "read_length": 2_875_000_000,
                "share": 0.1391,
                "not_read": [],
                "relationships": ["first-degree relatives", "second-degree relatives"],
                "relatedness": "This share fits a child whose parents are first-degree relatives, or second-degree relatives.",
                "warning": "Sensitive finding: follow the laboratory's written policy before you discuss or report it.",
            },
        ],
        "trios": [
            {
                "child": "PROBAND",
                "father": "FATHER1",
                "mother": "MOTHER",
                "read": True,
                "message": "Both parents' alleles are seen on the other 21 autosomes read.",
                "regions": [
                    {
                        "chromosome": "15",
                        "start": 1,
                        "end": 101_991_189,
                        "parent": "mother",
                        "sites": 1200,
                        "supporting": 1190,
                        "depth_ratio": 1.01,
                        "reading": "possible_upd",
                        "deletions": ["DEL 15:22,000,000-29,000,000 (manta)"],
                        "message": "Chromosome 15: PROBAND shows only MOTHER's allele.",
                    }
                ],
                "not_read": [],
            }
        ],
        "chromosome_lengths": {"15": 101_991_189},
    },
    "coverage_tracks": {
        "tracks": [
            {
                "sample": "PROBAND",
                "source": "mosdepth",
                "content": "read_depth",
                "files": [
                    {
                        "file": "PROBAND.regions.bed.gz",
                        "rows": 3000000,
                        "loaded_at": "2026-11-18T09:00:00+00:00",
                        "loaded_from": "package",
                        "declared": "read_depth",
                        "normalization": None,
                    }
                ],
            }
        ]
    },
    "gene_coverage": {
        "limits": {
            "assessed_from": 20.0,
            "not_assessed_below": 10.0,
            "assessed_profile": "long_read_wgs",
            "not_assessed_profile": None,
        },
        "gene_count": 12,
        "missing_panels": ["Muscle version 2"],
        "samples": [
            {
                "sample": "PROBAND",
                "file": "PROBAND.regions.bed.gz",
                "region_length": 500,
                "loaded_at": "2026-11-18T09:00:00+00:00",
                "assessed": 10,
                "partly": [{"gene": "GENEA", "mean": 21.5, "lowest": 14.0, "measured_percent": 100.0}],
                "not_assessed": ["GENEB"],
            }
        ],
        "without_depth": ["MOTHER"],
    },
    "package_intake": {
        "deliveries": [
            {
                "analysis_type": "monogenic_nipt:ZW1",
                "id": "delivery-1",
                "run_id": "run-1",
                "package_file_sha256": "m" * 64,
                "package_fingerprint": "g" * 64,
                "revision": 1,
                "package_sha256": "n" * 64,
                "corrections": [
                    {
                        "revision": 1,
                        "reason": "Wrong sample role.",
                        "by": "supervisor",
                        "at": "2026-11-17T12:00:00+00:00",
                        "changes": [{"path": "samples.0.role", "kind": "changed", "before": "mother", "after": "father"}],
                    }
                ],
            }
        ]
    },
    "carrier_couple": _COUPLE,
    "pregnancy": PREGNANCY,
    "pgt_analysis": _PGT,
    "nipt": _NIPT,
    "cnipt": {
        "analysis": "conventional_nipt:ZW1",
        "fetuses": ["FETUS1"],
        "multiple_pregnancy_note": None,
        "samples": [_CNIPT_SAMPLE],
    },
    "repeat_expansion_reviews": [
        {
            "key": "FXS_FMR1",
            "classification": "premutation",
            "classification_label": "Premutation",
            "tags": ["report"],
            "reported": True,
            "note": "Confirmed by PCR.",
            "reviewed_by": "analyst",
            "reviewed_at": "2026-11-20T12:00:00+00:00",
            "evidence_snapshot": {"captured_at": "2026-11-20T12:00:00+00:00", "evidence": _REPEAT_LOCUS},
            "drift": {"status": "unchanged", "changes": []},
        }
    ],
    "paraphase_reviews": [
        {
            "key": "SMN1",
            "classification": "carrier",
            "classification_label": "Carrier",
            "tags": [],
            "reported": False,
            "note": None,
            "reviewed_by": "analyst",
            "reviewed_at": "2026-11-20T12:30:00+00:00",
            "evidence_snapshot": {
                "captured_at": "2026-11-20T12:30:00+00:00",
                "evidence": {**_PARAPHASE_GENE, "samples": [_PARAPHASE_SAMPLE]},
            },
            "drift": {"status": "changed", "changes": ["samples[PROBAND].total_cn: 3 → 4"]},
        }
    ],
    "finding_review_drift": {
        "checked": 2,
        "drifted_count": 1,
        "drifted": [
            {"kind": "paraphase", "key": "SMN1", "classification": "carrier", "reported": False, "status": "changed", "changes": ["samples[PROBAND].total_cn: 3 → 4"]}
        ],
    },
    "unreviewed_findings": [
        {
            "kind": "repeat",
            "key": "HD_HTT",
            "gene": "HTT",
            "reasons": ["no_review"],
            "status": "pathogenic",
            "samples": [{"sample": "PROBAND", "status": "pathogenic", "near_boundary": True}],
            "known_pathogenic": [],
            "conclusion": None,
        },
        {
            "kind": "paraphase",
            "key": "CYP21A2",
            "gene": "RCCX",
            "reasons": ["no_review"],
            "status": None,
            "samples": [{"sample": "PROBAND", "status": "review", "near_boundary": False}],
            "known_pathogenic": [],
            "conclusion": None,
        },
        {
            "kind": "small_variant",
            "key": "7-117559590-A-G",
            "gene": None,
            "reasons": ["to_review", "awaiting_validation"],
            "status": None,
            "samples": [],
            "known_pathogenic": [],
            "conclusion": None,
        },
        {
            "kind": "small_variant",
            "key": "13-32340300-G-T",
            "gene": "GENE2",
            "reasons": ["clinvar_pathogenic"],
            "status": None,
            "samples": [],
            "known_pathogenic": [_KNOWN_PATHOGENIC_VARIANT],
            "conclusion": None,
        },
        {
            "kind": "pgt_embryo",
            "key": "EMB1",
            "gene": None,
            "reasons": ["result_changed"],
            "status": "carrier",
            "samples": [],
            "known_pathogenic": [],
            "conclusion": {**_PGT_CONCLUSION, "current": False},
        },
    ],
}

SIGNOUT_FIELDS: dict[str, Any] = {
    "version": 2,
    "generated_at": "2026-11-21T09:00:00+00:00",
    "signed_out_by": "supervisor",
    "outcome": {
        "code": "finding",
        "label": "Reportable finding in the fetus",
        "contradicted_by": [],
        "reason": None,
    },
    "amendment": {
        "version": 1,
        "report_code": "7KQM2X-1-4PHT",
        "category": "reclassification",
        "reason": "New evidence for the reported variant.",
    },
    "acknowledged_drift": True,
    "drift_acknowledgement_reason": "Re-reviewed; the ClinVar change does not alter the class.",
    "acknowledged_qc": False,
    "qc_acknowledgement_reason": None,
    "acknowledged_import_incomplete": True,
    "import_incomplete_acknowledgement_reason": "The SVs are not needed for this report.",
    "acknowledged_package_source_change": True,
    "package_source_change_acknowledgement_reason": "An extra file was delivered after the import.",
    "acknowledged_unreviewed_findings": True,
    "unreviewed_findings_acknowledgement_reason": "Outside the question asked.",
    "indications_confirmed": True,
}


def complete_snapshot() -> dict[str, Any]:
    """A fresh copy of the complete snapshot, body and sign-out fields."""
    return copy.deepcopy({**SNAPSHOT_BODY, **SIGNOUT_FIELDS})


def complete_body() -> dict[str, Any]:
    """A fresh copy of the complete body, as ``build_report_snapshot`` returns it."""
    return copy.deepcopy(SNAPSHOT_BODY)


# --- Entries in the shape the writers freeze, for the tests' fakes ------------------------------


def module(**overrides: Any) -> dict[str, Any]:
    """A module of the annotation manifest, as ``annotation_manifest_service`` lists it."""
    return {
        "key": "clinvar",
        "label": "ClinVar",
        "version": "2026-05",
        "detail": None,
        "layer": "reference",
        "by_modality": None,
        **overrides,
    }


def small_evidence(**overrides: Any) -> dict[str, Any]:
    """A small-variant review's frozen evidence (``build_evidence_snapshot``)."""
    return {**copy.deepcopy(_SMALL_EVIDENCE), "annotation_set_hash": "h", **overrides}


def reported_variant(variant_id: str = "1-1-A-G", **overrides: Any) -> dict[str, Any]:
    """A reported small variant as ``_reported_reviews`` reads it."""
    return {
        "variant_id": variant_id,
        "classification": None,
        "acmg_class": "acmg_class_4",
        "acmg": None,
        "tags": ["report"],
        "note": None,
        "evidence_snapshot": small_evidence(),
        "compound_het": None,
        "class_shown": None,
        "classified_for": None,
        "classified_by": "analyst",
        "classified_at": "2026-11-20T10:00:00+00:00",
        **overrides,
    }


def structural_evidence_snapshot(**evidence: Any) -> dict[str, Any]:
    """An SV review's frozen evidence (``build_structural_evidence_snapshot``)."""
    return {
        "evidence": {**_STRUCTURAL_EVIDENCE, **evidence},
        "evidence_hash": "i" * 64,
        "versions": {},
        "captured_at": "2026-11-20T11:00:00+00:00",
    }


def reported_structural_variant(variant_id: str = "1-7000-12000-DEL", **overrides: Any) -> dict[str, Any]:
    """A reported SV as ``_reported_structural_reviews`` reads it."""
    return {
        "variant_id": variant_id,
        "classification": None,
        "cnv_class": None,
        "cnv_point_total": None,
        "cnv_acmg": None,
        "tags": ["report"],
        "note": None,
        "evidence_snapshot": structural_evidence_snapshot(),
        "class_shown": None,
        "classified_for": None,
        "classified_by": "analyst",
        "classified_at": "2026-11-20T10:00:00+00:00",
        **overrides,
    }


def drift_entry(variant_id: str = "x", **overrides: Any) -> dict[str, Any]:
    """A small-variant classification's drift entry (``evaluate_classification_drift``)."""
    return {
        "variant_id": variant_id,
        "acmg_class": "acmg_class_4",
        "classified_by": "analyst",
        "classified_at": "2026-11-20T10:00:00+00:00",
        "status": "drifted",
        "annotation_version_from": "vep-113",
        "annotation_version_to": "vep-114",
        "clinvar_coga_from": None,
        "clinvar_coga_to": None,
        "changed": ["annotations"],
        "evidence_from": None,
        "evidence_to": None,
        **overrides,
    }


def structural_drift_entry(variant_id: str = "1-7000-12000-DEL", **overrides: Any) -> dict[str, Any]:
    """An SV/CNV classification's drift entry (``evaluate_structural_classification_drift``)."""
    return {
        "variant_id": variant_id,
        "classification": None,
        "cnv_class": "cnv_class_4",
        "classified_by": "analyst",
        "classified_at": "2026-11-20T11:00:00+00:00",
        "status": "drifted",
        "changed": ["gene_symbols"],
        "evidence_from": dict(_STRUCTURAL_EVIDENCE),
        "evidence_to": {**_STRUCTURAL_EVIDENCE, "gene_symbols": [], "gene_count": 0},
        **overrides,
    }


def package_source_change(**overrides: Any) -> dict[str, Any]:
    """A package folder's change as the sign-out records it (``sign_out_source_changes``)."""
    return {
        "delivery_id": "delivery-1",
        "folder": "FAM1",
        "kind": "changed",
        "imported_fingerprint": "g" * 64,
        "fingerprint": "h" * 64,
        "listed": True,
        "added": [],
        "removed": [],
        "changed": [],
        "added_count": 0,
        "removed_count": 0,
        "changed_count": 0,
        "detected_at": None,
        "found_at_sign_out": True,
        "archived": None,
        "refused": None,
        "analysis_type": "short_read_wgs",
        **overrides,
    }


def record_sections() -> dict[str, Any]:
    """What ``build_record_sections`` returns for a family with nothing to freeze: every
    section empty, and one application's section null."""
    return {
        "members": {"members": []},
        "clinical_question": {"phenotypes": [], "indications": []},
        "variant_descriptions": {"small": [], "structural": []},
        "second_hits": {"cut_offs": None, "pairs": []},
        "unreported_pathogenic": {"variants": [], "one_partner_only": 0},
        "marked_searches": {"searches": []},
        "requested_panels": None,
        "known_pathogenic": None,
        "gene_panels": {"applied": []},
        "reference_data": {
            "gene_reference": {"genes": [], "sources": [], "not_in_reference": []},
            "clinical_cnvs": None,
            "clinvar_coga": None,
        },
        "repeat_expansions": {
            "catalogue": {"loci": 0, "sources": [], "digest": "0" * 64},
            "count_unit_margin": 5,
            "loci": [],
            "unanswered": None,
        },
        "paraphase": {"catalogue": {"regions": 0, "digest": "0" * 64}, "genes": [], "unanswered": None},
        "mitochondrial": {
            "samples": [],
            "limits": {},
            "heteroplasmy_threshold": 0.02,
            "homoplasmy_threshold": 0.95,
            "small_variant_count": 0,
            "reported_variants": [],
            "structural_variants": [],
        },
        "homozygosity": copy.deepcopy(_HOMOZYGOSITY_NOT_ASSESSED),
        "coverage_tracks": {"tracks": []},
        "gene_coverage": {
            "limits": {
                "assessed_from": 20.0,
                "not_assessed_below": 10.0,
                "assessed_profile": None,
                "not_assessed_profile": None,
            },
            "gene_count": 0,
            "missing_panels": [],
            "samples": [],
            "without_depth": [],
        },
        "package_intake": {"deliveries": []},
        "carrier_couple": None,
        "pregnancy": None,
        "pgt_analysis": None,
        "nipt": None,
        "cnipt": None,
    }


def sequencing_qc() -> dict[str, Any]:
    """A family whose imports recorded no QC."""
    return {"analyses": {}, "unavailable": None}


def nipt_section(**overrides: Any) -> dict[str, Any]:
    """A monogenic NIPT family's ``nipt`` section (``signed_record_nipt.nipt_section``)."""
    return {**copy.deepcopy(_NIPT), **overrides}


def couple_section(**overrides: Any) -> dict[str, Any]:
    """A carrier screen's ``carrier_couple`` section (``couple_screen.couple_screen_record``): SMN1 at
    risk by two Paraphase results, GENE1 by a ClinVar pathogenic variant of both partners."""
    return {**copy.deepcopy(_COUPLE), **overrides}


def cnipt_section(**overrides: Any) -> dict[str, Any]:
    """A conventional NIPT family's ``cnipt`` section (``signed_record_cnipt.cnipt_results``)."""
    return {**copy.deepcopy(SNAPSHOT_BODY["cnipt"]), **overrides}


def pgt_section() -> dict[str, Any]:
    """A PGT family's ``pgt_analysis`` section (``pgt_analysis.family_pgt_analysis``)."""
    return copy.deepcopy(_PGT)


def import_incomplete(failed: list[str], **overrides: Any) -> dict[str, Any]:
    """An ``import_incomplete`` flag as a sign-out freezes it (``frozen_import_flag``)."""
    return {
        "at": "2026-10-27T10:14:00+00:00",
        "failed_datasets": list(failed),
        "imported_datasets": ["coverage"],
        "job_id": "3f6c1a2e-8b4d-4e5f-9a7b-1c2d3e4f5a6b",
        "failed_jobs": {name: "3f6c1a2e-8b4d-4e5f-9a7b-1c2d3e4f5a6b" for name in failed},
        "failed_analysis_types": {name: ["unspecified"] for name in failed},
        **overrides,
    }


def unfinished_import(**overrides: Any) -> dict[str, Any]:
    """An ``import_unfinished`` entry as a sign-out freezes it (``frozen_unfinished_entries``)."""
    return {
        "job_id": "7a1d2c3b-4e5f-4a6b-8c7d-9e0f1a2b3c4d",
        "at": "2026-10-28T10:14:00+00:00",
        "analysis_type": "short_read_wgs",
        "datasets": ["small_variants"],
        "finished_datasets": [],
        "whole_family": False,
        **overrides,
    }


def no_snapshot_drift(variant_id: str, acmg_class: str | None = None) -> dict[str, Any]:
    """The drift entry of a reported small variant whose evidence was never frozen."""
    return {
        "variant_id": variant_id,
        "acmg_class": acmg_class,
        "classified_by": None,
        "classified_at": None,
        "status": "no_snapshot",
        "annotation_version_from": None,
        "annotation_version_to": None,
        "clinvar_coga_from": None,
        "clinvar_coga_to": None,
        "changed": [],
        "evidence_from": None,
        "evidence_to": None,
    }


def no_snapshot_structural_drift(
    variant_id: str,
    classification: str | None = None,
    cnv_class: str | None = None,
    classified_by: str | None = None,
    classified_at: str | None = None,
) -> dict[str, Any]:
    """The drift entry of a reported SV whose evidence was never frozen."""
    return {
        "variant_id": variant_id,
        "classification": classification,
        "cnv_class": cnv_class,
        "classified_by": classified_by,
        "classified_at": classified_at,
        "status": "no_snapshot",
        "changed": [],
        "evidence_from": None,
        "evidence_to": None,
    }


def unreviewed_finding(**overrides: Any) -> dict[str, Any]:
    """A repeat locus or Paraphase region with an abnormal call and no review."""
    samples = [{"sample": "PROBAND", "status": "pathogenic", "near_boundary": False}]
    entry = {
        "kind": "repeat",
        "key": "HD_HTT",
        "gene": "HTT",
        "reasons": ["no_review"],
        "status": None,
        "samples": samples,
        "known_pathogenic": [],
        **overrides,
    }
    entry["samples"] = [{"near_boundary": False, **sample} for sample in entry["samples"]]
    return entry


def clinvar_coga(**overrides: Any) -> dict[str, Any]:
    """One ALT's ClinVar in CoGA's release (``ClinvarCogaOut``), as a review froze it."""
    return {**_CLINVAR, **overrides}


def quiet_body(*, family_id: str = "FAM001", epoch_ns: float | None = None, **overrides: Any) -> dict[str, Any]:
    """The complete body of a family that holds no analysis and nothing a gate reads: no
    drift, every check passed, the import complete, no package folder changed, no finding
    without a review and no reported variant. ``epoch_ns`` puts a large integral float among
    the record's values (a correction's value before), so a round trip through JSONB is
    exercised."""
    body = complete_body()
    body.update(
        {
            "family_id": family_id,
            "analysis_type": None,
            "drift": {"checked": 0, "drifted_count": 0, "drifted": []},
            "structural_drift": {"checked": 0, "drifted_count": 0, "drifted": []},
            "sample_qc": {**body["sample_qc"], "overall_status": "pass"},
            "import_incomplete": None,
            "import_unfinished": {},
            "package_source_changes": [],
            "reported_variants": [],
            "reported_structural_variants": [],
            "second_hits": {"cut_offs": None, "pairs": []},
            "unreported_pathogenic": {"variants": [], "one_partner_only": 0},
            "marked_searches": {"searches": []},
            "requested_panels": None,
            "carrier_couple": None,
            "known_pathogenic": None,
            "pregnancy": None,
            "pgt_analysis": None,
            "nipt": None,
            "cnipt": None,
            "repeat_expansion_reviews": [],
            "paraphase_reviews": [],
            "finding_review_drift": {"checked": 0, "drifted_count": 0, "drifted": []},
            "unreviewed_findings": [],
        }
    )
    if epoch_ns is not None:
        body["package_intake"]["deliveries"][0]["corrections"][0]["changes"][0]["before"] = epoch_ns
    body.update(overrides)
    return body


def sex_check(sample_id: str, **overrides: Any) -> dict[str, Any]:
    """A Sample-QC sex check (``sample_integrity_qc.SexCheck``), passed unless overridden."""
    return {
        "sample_id": sample_id,
        "recorded_sex": "female",
        "inferred_sex": "female",
        "x_het_rate": None,
        "x_sites": 0,
        "status": "pass",
        "message": "",
        **overrides,
    }


def relatedness_check(sample_a: str, sample_b: str, **overrides: Any) -> dict[str, Any]:
    return {
        "sample_a": sample_a,
        "sample_b": sample_b,
        "expected_relationship": "parent-child",
        "inferred_relationship": "parent-child",
        "kinship": 0.25,
        "ibs0_rate": 0.0,
        "informative_sites": 1000,
        "status": "pass",
        "message": "",
        "pipeline_kinship": None,
        **overrides,
    }


def mendelian_check(child: str, parents: list[str], **overrides: Any) -> dict[str, Any]:
    return {
        "child": child,
        "parents": list(parents),
        "informative_sites": 1000,
        "mendel_errors": 0,
        "mendel_rate": 0.0,
        "status": "pass",
        "message": "",
        **overrides,
    }


def paternity_check(father: str, **overrides: Any) -> dict[str, Any]:
    return {
        "father": father,
        "hom_alt_transmitted": 100,
        "hom_alt_not_transmitted": 0,
        "het_transmitted": 100,
        "het_not_transmitted": 100,
        "status": "pass",
        "message": "",
        **overrides,
    }


def fetal_sex_check(**overrides: Any) -> dict[str, Any]:
    return {
        "inferred_sex": "female",
        "x_transmitted": 0,
        "x_not_transmitted": 0,
        "informative_sites": 0,
        "status": "pass",
        "message": "",
        **overrides,
    }


def category_qc_check(**overrides: Any) -> dict[str, Any]:
    return {
        "denovo": 0,
        "paternal_absent": 0,
        "maternal_informative": 1000,
        "maternal_inherited": 0,
        "maternal_inherited_rate": 0.0,
        "status": "pass",
        "message": "",
        **overrides,
    }


def sample_qc(**overrides: Any) -> dict[str, Any]:
    """A Sample-QC report as the snapshot freezes it (``_canonical_sample_qc``): without a check
    unless overridden."""
    return {
        **copy.deepcopy(SNAPSHOT_BODY["sample_qc"]),
        # A WGS family's, unless overridden: a NIPT family without its cfDNA checks is a concern.
        "application": "wgs",
        "application_label": "WGS",
        "sex_checks": [],
        "relatedness_checks": [],
        "mendelian_checks": [],
        "paternity_check": None,
        "fetal_sex_check": None,
        "category_qc_check": None,
        "contamination": [],
        "notes": [],
        **overrides,
    }


# --- Between the builders' models and the record's JSON -------------------------------------


# What ``build_record_sections`` is given for an analysis that reports nothing and classified
# nothing as class 4 or 5, of a family whose Sample QC read no genotypes.
NOTHING_REPORTED: dict[str, Any] = {
    "qc_report": SampleIntegrityReport(overall_status="skip"),
    "reported_ids": [],
    "structural_ids": [],
    "pathogenic_small": {},
    "pathogenic_structural": {},
    "small_reviews": [],
    "structural_reviews": [],
    "carrier_screen": False,
}


# The check for ClinVar pathogenic variants of a rare-disease family without small variants.
NO_SMALL_VARIANTS_TO_CHECK: dict[str, Any] = {
    "status": "no_small_variants",
    "without_calls": ["PROBAND"],
    "clinvar_release": None,
    "min_stars": 2,
    "every_gene": "no_marked_search",
    "panels_not_held": [],
    "variants": [],
    "left_out": {"fewer_stars": 0, "outside_searches": 0, "recessive_carriers": 0},
    "secondary_finding_not_known": [],
}


# The section of an analysis no gene panel was requested for.
NO_REQUESTED_PANELS: dict[str, Any] = {"panels": [], "searches_not_told": [], "without_depth": []}


def freeze_sections_read_elsewhere(monkeypatch: Any) -> None:
    """The record's gene coverage, mitochondrial section, requested panels and check for ClinVar
    pathogenic variants as a family without a per-gene depth, mtDNA data, requested panels or small
    variants has them, for the tests of the other sections, whose sessions answer none of their
    queries."""
    empty_sections = {
        **record_sections(),
        "known_pathogenic": NO_SMALL_VARIANTS_TO_CHECK,
        "requested_panels": NO_REQUESTED_PANELS,
    }

    def holds_nothing(section: str, model: type[SnapshotModel]) -> Any:
        empty = built(model, empty_sections[section])

        async def nothing_delivered(*_args: Any, **_kwargs: Any) -> SnapshotModel:
            return empty

        return nothing_delivered

    monkeypatch.setattr(
        signed_record_sections, "gene_coverage_record", holds_nothing("gene_coverage", SnapshotGeneCoverage)
    )
    monkeypatch.setattr(
        signed_record_sections, "mitochondrial_results", holds_nothing("mitochondrial", SnapshotMitochondrial)
    )
    monkeypatch.setattr(
        signed_record_sections, "known_pathogenic_variants", holds_nothing("known_pathogenic", SnapshotKnownPathogenic)
    )
    monkeypatch.setattr(
        signed_record_sections, "requested_panels_read", holds_nothing("requested_panels", SnapshotRequestedPanels)
    )


def built(type_: Any, value: Any) -> Any:
    """``value`` as a builder returns it: validated into the models the builder constructs (a
    section's model, a list of entries, a ``RecordSections`` or a ``FindingReviews``), so a fake
    of a builder returns what the builder returns."""
    return TypeAdapter(type_).validate_python(value)


async def a_patients_family(_session: Any, _family_uuid: str) -> str:
    """The purpose of the family a sign-out reads, for a session that answers no query."""
    return "patient"


async def the_labs_request(_session: Any, _family_uuid: str, _analysis: str | None) -> str:
    """The request number of the analysis a sign-out reads, for a session that answers no query."""
    return "REQ-1"


def json_of(value: Any) -> Any:
    """``value`` as the record stores it: the JSON of the models a builder constructed."""
    return TypeAdapter(type(value)).dump_python(value, mode="json")
