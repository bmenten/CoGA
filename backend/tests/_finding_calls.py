"""Repeat-expansion and Paraphase calls as the signed record's sections hold them, for the tests
of their reviews (``finding_review_pg``) and of the findings a sign-out lists as not finished
(``unfinished_reviews``)."""

from __future__ import annotations

from typing import Any

from backend.app.schemas.signed_record_findings import SnapshotParaphase, SnapshotRepeatExpansions
from backend.app.services.signed_record_sections import RecordSections
from backend.tests._signed_record_fixture import built, record_sections


def repeat_call(sample: str, status: str, counts: list[int], warning: dict | None = None) -> dict[str, Any]:
    return {
        "sample": sample,
        "genotype": "0/1",
        "status": status,
        "inheritance_reading": None,
        "parental_fit": None,
        "note": None,
        "alleles": [
            {
                "repeat_count": count,
                "trgt_repeat_count": count,
                "bp_length": count * 3,
                "length_range": f"{count * 3}-{count * 3 + 3}",
                "support_reads": 20,
                "purity": 0.98,
                "methylation": None,
                "interruption_label": None,
                "status": status,
                "count_unit_warning": warning if index == len(counts) - 1 else None,
                "parents": None,
            }
            for index, count in enumerate(counts)
        ],
    }


def repeat_locus(locus_id: str, gene: str, status: str, calls: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "locus_id": locus_id,
        "gene": gene,
        "disease": "A disease",
        "inheritance": "AD",
        "chrom": "4",
        "start": 100,
        "end": 160,
        "motif": "CAG",
        "thresholds": {
            "intermediate_min": 27,
            "premutation_min": None,
            "pathogenic_min": 36,
            "benign_min": None,
            "benign_max": None,
            "pathogenic_max": None,
        },
        "status": status,
        "count_units": {"count_offset": 0, "reason": None, "updated_by": None, "updated_at": None},
        "calls": calls,
    }


NEAR_BOUNDARY = {"repeat_count": 34, "margin": 3, "boundaries": [{"repeat_count": 36, "status": "pathogenic"}]}


def repeat_section(*loci: dict[str, Any]) -> SnapshotRepeatExpansions:
    return built(
        SnapshotRepeatExpansions,
        {
            "catalogue": {"loci": 2, "sources": [], "digest": "d"},
            "count_unit_margin": 3,
            "loci": list(loci),
            "unanswered": None,
        },
    )


def paraphase_region(gene: str, statuses: dict[str, str]) -> dict[str, Any]:
    return {
        "gene": gene,
        "region_id": gene,
        "region": gene.upper(),
        "medically_relevant": True,
        "status_rule": None,
        "allele_rule": None,
        "expected_copy_number": None,
        "samples": [
            {
                "sample": sample,
                "status": status,
                "copy_number_signal": True,
                "total_cn": 2,
                "gene_cn": 1,
                "highest_total_cn": 2,
                "sample_sex": None,
                "copy_number": [],
                "fusion_count": None,
                "allele_reading": None,
                "loaded_at": "2026-10-01T10:00:00+00:00",
            }
            for sample, status in statuses.items()
        ],
    }


def paraphase_section(*genes: dict[str, Any]) -> SnapshotParaphase:
    return built(
        SnapshotParaphase, {"catalogue": {"regions": 1, "digest": "d"}, "genes": list(genes), "unanswered": None}
    )


def sections_with(**sections: Any) -> RecordSections:
    """The record's sections as ``build_record_sections`` made them: the repeat and Paraphase
    sections given, every other one empty."""
    return built(RecordSections, {**record_sections(), **sections})
