"""The SQL outer bound of the locked NIPT diagnostic criteria (``nipt_diagnostic_bound``): the
values it reads are the values the criteria read.

Over generated annotations, made by the import's own parser from VEP fields (every frequency
source present, absent or empty, values at and around the ceilings, several entries per record),
the transcript columns the bound tests (``clickhouse_variant_rows._annotation_columns``) hold
what the criteria read (``nipt_service.triage_annotation``): each frequency the criteria's value
under its key, the popmax gnomAD's or else VEP's MAX_AF, SpliceAI the highest delta score, and an
impact the criteria read as an effect never stored as one without. The bound on real ClickHouse is
``integration/test_nipt_diagnostic_bound_clickhouse.py``. Synthetic values only.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from backend.app.services import nipt_observations, nipt_service
from backend.app.services.clickhouse_variant_records import SmallVariantRecord
from backend.app.services.clickhouse_variant_rows import _annotation_columns
from backend.app.services.clinvar_coga import NO_CLINVAR_COGA, ClinvarCogaRead
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.nipt_diagnostic_bound import DiagnosticBound, diagnostic_bound_condition, impacts_without_effect
from backend.app.services.nipt_diagnostic_filters import NiptDiagnosticCriteria
from backend.app.services.variant_annotation_parser import normalize_small_variant_annotation_entry
from backend.tests._nipt_bound_entries import generated_entries

def _criteria_values(annotation: dict[str, Any]) -> dict[str, float | None]:
    """Each value the criteria read of one annotation, by its key (``triage_annotation`` over
    the annotation alone)."""
    values: dict[str, float | None] = {}
    frequencies = nipt_observations._annotation_population_frequencies(annotation)
    for key in nipt_observations._POPULATION_AF_KEYS:
        values[key] = frequencies.get(key, nipt_observations._coerce_float(annotation.get(key)))
    return values


def _record(annotations: list[dict[str, Any]]) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id="1-100-A-G",
        chr="1",
        start=100,
        end=100,
        ref="A",
        alt="G",
        source="nipt",
        rsid=None,
        filters=[],
        gene_symbols=[],
        annotations=annotations,
        calls=[],
    )


@pytest.mark.parametrize("seed", range(5))
def test_each_column_the_bound_tests_holds_the_value_the_criteria_read(seed: int) -> None:
    criteria = NiptDiagnosticCriteria()
    for entry in generated_entries(seed, 400):
        # As the import stores it and the analysis reads it back: JSON.
        annotation = json.loads(json.dumps(normalize_small_variant_annotation_entry(entry)))
        columns = _annotation_columns(annotation)
        read = _criteria_values(annotation)
        assert columns.gnomad_af == read["gnomad_af"]
        assert columns.gnomad_exomes_af == read["gnomad_exomes_af"]
        assert columns.gnomad_genomes_af == read["gnomad_genomes_af"]
        assert columns.topmed_af == read["topmed_af"]
        popmax = read["gnomad_popmax_af"] if read["gnomad_popmax_af"] is not None else read["max_af"]
        assert columns.gnomad_popmax_af == popmax
        # Every value the criteria read is in a column: VEP's MAX_AF only when there is no
        # gnomAD popmax, which the criteria read beside it.
        triage = nipt_service.triage_annotation(_record([annotation]), None)
        assert triage.spliceai_max == columns.spliceai_max
        effect = (triage.impact or "") in criteria.effect_impacts
        if effect:
            assert columns.impact not in impacts_without_effect(criteria)


@pytest.mark.parametrize("impact", ["hıgh", "HİGH", " HIGH", "High\t", "MODERATE", "moderate", "MoDeRaTe"])
def test_an_impact_read_as_an_effect_is_never_stored_as_one_without(impact: str) -> None:
    criteria = NiptDiagnosticCriteria()
    triage = nipt_service.triage_annotation(_record([{"impact": impact}]), None)
    if (triage.impact or "") in criteria.effect_impacts:
        assert _annotation_columns({"impact": impact}).impact not in impacts_without_effect(criteria)


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="F1",
        project_ids=["project-1"],
        sample_rows=[],
        sample_uuid_to_name={},
        sample_name_to_uuid={},
        affected_sample_names=[],
        assembly_id=None,
        assembly_name="GRCh38",
    )


def test_the_clinvar_arm_reads_the_analysiss_release_and_none_without_one() -> None:
    from datetime import date

    filters = SmallVariantQueryFilters(page=1, page_size=100)
    criteria = NiptDiagnosticCriteria()
    params: dict[str, Any] = {}
    without = diagnostic_bound_condition(_context(), filters, DiagnosticBound(criteria, NO_CLINVAR_COGA), params)
    assert "classification" not in without and "e.transcripts" in without
    assert params["dx_bound_max_af"] == criteria.rare_max_af_recessive
    assert params["dx_bound_impacts_without_effect"] == ("", "low", "modifier")
    release = ClinvarCogaRead("GRCh38", date(2026, 11, 22), True)
    params = {}
    with_release = diagnostic_bound_condition(_context(), filters, DiagnosticBound(criteria, release), params)
    assert "positionCaseInsensitive(classification, 'pathogenic') > 0" in with_release
    assert params["dx_bound_clinvar_release"] == date(2026, 11, 22)
