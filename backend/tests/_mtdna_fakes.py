"""Stand-ins the mtDNA workspace's tests share (``mitochondrial_analysis``).

``stub_mtdna_postgres_lookups`` is a Postgres holding nothing the workspace reads: no ClinVar
release of CoGA's, no review, no QC limit and no chrM coverage track. ``mtdna_response`` is the
workspace over records and chrM SVs as ClickHouse would hold them, with that Postgres.
``parent_link`` is a pedigree's parent-child link, as ``family_relationships`` holds it.

Import as ``from backend.tests._mtdna_fakes import …``. The families are synthetic.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest

from backend.app.schemas import FamilyMitoDNAAnalysisOut
from backend.app.services import mitochondrial_analysis
from backend.app.services.clickhouse_variant_records import SmallVariantRecord, StructuralVariantRecord
from backend.app.services.clinvar_coga import NO_CLINVAR_COGA
from backend.app.services.family_metadata_context import FamilyMetadataContext


def parent_link(parent: str, child: str, role: str) -> dict[str, str]:
    """The link of ``child`` to its ``parent``, whose ``role`` is "mother" or "father"."""
    return {
        "relationship_type": "parent_child",
        "sample_id_a": parent,
        "sample_id_b": child,
        "role_a": role,
        "role_b": "child",
    }


def stub_mtdna_postgres_lookups(monkeypatch: pytest.MonkeyPatch) -> None:
    """Postgres holds no ClinVar release, review, QC limit or chrM coverage track."""

    async def no_release(_session: Any, _assembly_name: Any) -> Any:
        return NO_CLINVAR_COGA

    async def no_reviews(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    async def no_limits(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"profiles": [{"key": "default", "label": "Default"}], "thresholds": {}}

    async def no_coverage(_session: Any, _context: Any) -> tuple[dict[str, Any], list[str]]:
        return {}, []

    monkeypatch.setattr(mitochondrial_analysis, "clinvar_coga_read", no_release)
    monkeypatch.setattr(mitochondrial_analysis, "get_small_variant_review_map", no_reviews)
    monkeypatch.setattr(mitochondrial_analysis, "earlier_small_variant_classifications", no_reviews)
    monkeypatch.setattr(mitochondrial_analysis, "resolve_analysis_qc_thresholds", no_limits)
    monkeypatch.setattr(mitochondrial_analysis, "_coverage_by_sample", no_coverage)


def stub_mtdna_calls(
    monkeypatch: pytest.MonkeyPatch,
    records: Sequence[SmallVariantRecord],
    structural_variants: Sequence[StructuralVariantRecord] = (),
) -> None:
    """ClickHouse holds the chrM ``records`` and ``structural_variants``, Postgres nothing
    (``stub_mtdna_postgres_lookups``)."""

    async def fetch_records(_context: Any, **_kwargs: Any) -> list[SmallVariantRecord]:
        return list(records)

    async def fetch_structural_variants(_context: Any) -> list[StructuralVariantRecord]:
        return list(structural_variants)

    stub_mtdna_postgres_lookups(monkeypatch)
    monkeypatch.setattr(mitochondrial_analysis, "_fetch_mt_records", fetch_records)
    monkeypatch.setattr(mitochondrial_analysis, "_fetch_mt_structural_variants", fetch_structural_variants)


async def mtdna_response(
    monkeypatch: pytest.MonkeyPatch,
    context: FamilyMetadataContext,
    records: Sequence[SmallVariantRecord],
    structural_variants: Sequence[StructuralVariantRecord] = (),
) -> FamilyMitoDNAAnalysisOut:
    """The workspace over what ``stub_mtdna_calls`` holds."""
    stub_mtdna_calls(monkeypatch, records, structural_variants)
    return await mitochondrial_analysis.get_family_mitochondrial_analysis_response(
        None,  # type: ignore[arg-type]
        context=context,
    )
