"""The SQL outer bound of the locked NIPT diagnostic criteria (``nipt_diagnostic_bound``) on real
ClickHouse: it leaves out no row the criteria keep, the candidates read within it are the
candidates read without it, and a candidate past the first 5,000 rows of a scope is found.

A pregnancy's ``nipt`` callset is written through the import's write path: category-7 sites for
the fetal fraction, and generated rows whose annotations the import's own parser makes from VEP
entries (every frequency source present, empty or absent, values at and around the ceilings,
SpliceAI at and around 0.2, one to three entries a row), with a ClinVar release that classifies
a third of them in every form the release holds (pathogenic, likely pathogenic, their aggregate,
with a risk factor or low penetrance, conflicting, benign, uncertain, drug response):

- every row the criteria can keep, read with its widest recurrence (no other plasma or father
  carries it, so an allele without a frequency is never cohort-common), is among the rows the
  bound keeps, and the bound leaves rows out;
- the diagnostic candidates of the scope (``_scoped_diagnostic_candidates``: de novo, paternal,
  maternal and recessive, with their flags, confidence and genes) are the same read with or
  without the bound;
- in a scope of 5,001 common, low-impact rows before a rare HIGH impact allele of the mother's,
  the list read without the bound is capped and misses the allele; with it, the allele is a
  maternal candidate and the list is not capped.

On assemblies of their own, whose tables the tests drop. Synthetic data only. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import random
from datetime import date
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from backend.tests._nipt_bound_entries import generated_entries
from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_FIXTURE = Path(__file__).parents[1] / "fixtures" / "clinvar" / "clinvar_20261122.vcf"
_RELEASE = date(2026, 11, 22)
_PLASMA = "CFDNA1"
_FATHER = "FATHER1"
_PROJECT = "project-1"
# ClinVar's aggregate classifications as its VCF writes them (CLNSIG).
_CLNSIG = (
    "Pathogenic",
    "Likely_pathogenic",
    "Pathogenic/Likely_pathogenic",
    "Pathogenic|risk_factor",
    "Likely_pathogenic,_low_penetrance",
    "Pathogenic/Likely_pathogenic/Likely_risk_allele",
    "Conflicting_classifications_of_pathogenicity",
    "Benign",
    "Likely_benign",
    "Benign/Likely_benign",
    "Uncertain_significance",
    "drug_response",
)
# A row's calls: the mother's het allele; the father's, which the fetus inherited; the
# father's, which the plasma does not show; a fetal-level plasma call beside the father's
# reference call (a de novo candidate).
_CALL_PATTERNS: tuple[list[tuple[str, str, list[int]]], ...] = (
    [(_PLASMA, "0/1", [100, 100])],
    [(_PLASMA, "0/1", [180, 20]), (_FATHER, "0/1", [20, 20])],
    [(_FATHER, "0/1", [20, 20])],
    [(_PLASMA, "0/1", [190, 10]), (_FATHER, "0/0", [40, 0])],
)


def _record(variant_id: str, entries: list[dict[str, str]], calls: list[tuple[str, str, list[int]]]) -> Any:
    from backend.app.services.variant_query_common import NIPT_SMALL_VARIANT_SOURCE
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
    from backend.app.services.variant_annotation_parser import normalize_small_variant_annotation_entry

    chrom, pos, ref, alt = variant_id.split("-")
    annotations = [annotation for entry in entries if (annotation := normalize_small_variant_annotation_entry(entry))]
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=int(pos),
        end=int(pos),
        ref=ref,
        alt=alt,
        source=NIPT_SMALL_VARIANT_SOURCE,
        rsid=None,
        filters=["PASS"],
        gene_symbols=sorted({annotation["gene"] for annotation in annotations if annotation.get("gene")}),
        annotations=annotations,
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=ad, ps=None, metrics={"TLOD": 40.0})
            for sample, gt, ad in calls
        ],
    )


def _fetal_fraction_sites() -> list[Any]:
    """Category-7 sites (the father hom-alt, the mother hom-ref): 5% of the plasma's reads, a
    fetal fraction of 10%. Common and of low impact: outside the bound."""
    common = [{"Feature": "ENST00000000099", "SYMBOL": "FFGENE", "IMPACT": "LOW", "MAX_AF": "0.4"}]
    return [
        _record(f"22-{1_000 + 100 * index}-A-G", common, [(_PLASMA, "0/1", [190, 10]), (_FATHER, "1/1", [0, 40])])
        for index in range(40)
    ]


def _context(family: str, assembly: str) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    samples = {_PLASMA: "00000000-0000-4000-8000-000000000001", _FATHER: "00000000-0000-4000-8000-000000000002"}
    return FamilyMetadataContext(
        family_uuid=family,
        family_id="F1",
        project_ids=[_PROJECT],
        sample_rows=[{"sample_id": name, "id": uuid, "clinical_status": "unknown"} for name, uuid in samples.items()],
        relationship_rows=[],
        sample_uuid_to_name={uuid: name for name, uuid in samples.items()},
        sample_name_to_uuid=dict(samples),
        affected_sample_names=[],
        assembly_id="assembly-1",
        assembly_name=assembly,
    )


def _criteria_may_keep(record: Any, clinvar: Any) -> bool:
    """Whether a view can keep the row: the dominant or the recessive criteria pass it at its
    widest recurrence (no other carrier, so never cohort-common)."""
    from backend.app.services.nipt_diagnostic_filters import (
        DiagnosticAnnotation,
        NiptDiagnosticCriteria,
        clinvar_strictly_pathogenic,
        dominant_failures,
        recessive_failures,
    )
    from backend.app.services.nipt_service import clinvar_read, triage_annotation

    criteria = NiptDiagnosticCriteria()
    base = triage_annotation(record, clinvar)
    annotation = DiagnosticAnnotation(
        max_population_af=base.max_population_af,
        impact=base.impact,
        spliceai_max=base.spliceai_max,
        clinvar_pathogenic=clinvar_strictly_pathogenic(clinvar_read(clinvar)),
        plasma_calls=False,
    )
    return not dominant_failures(annotation, criteria) or not recessive_failures(annotation, criteria)


def _listed(candidates: Any) -> dict[str, Any]:
    """What the report lists of the candidates of each view."""

    def view(items: Any) -> list[tuple[str, str, list[str]]]:
        return [(item.item.record.variant_id, item.confidence, item.flags) for item in items]

    return {
        "de_novo": view(candidates.de_novo),
        "paternal": view(candidates.paternal),
        "maternal": view(candidates.maternal),
        "recessive_variants": view(candidates.recessive_variants),
        "recessive_genes": [(gene.gene, gene.status, gene.risk) for gene in candidates.recessive_genes],
        "capped": candidates.capped,
    }


async def _drop(assembly: str) -> None:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.core.config import settings
    from backend.app.services import clickhouse_variant_ddl

    tables = await execute_clickhouse(
        "SELECT name FROM system.tables WHERE database = %(database)s AND startsWith(name, %(prefix)s)",
        {"database": settings.clickhouse_database, "prefix": f"{assembly}/"},
    )
    for (name,) in tables or []:
        await execute_clickhouse(f"DROP TABLE IF EXISTS {settings.clickhouse_database}.`{name}` SYNC")
    clickhouse_variant_ddl._ensured_variant_table_assemblies.discard(assembly)


async def _scoped(monkeypatch: pytest.MonkeyPatch, context: Any, family_uuid: str, *, bounded: bool) -> Any:
    """The scope's diagnostic candidates (every variant, no panel) as the report reads them, the
    recurrence read in no other family; ``bounded`` False reads the scope without the bound."""
    from backend.app.services import nipt_service
    from backend.app.services import nipt_loading
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clinvar_coga import ClinvarCogaRead
    from backend.app.services.nipt import NiptTrio
    from backend.app.services.nipt_analysis import NiptQualityThresholds
    from backend.app.services.nipt_analysis_cache import NiptAnalysisInputs
    from backend.app.services.nipt_qc_gate import resolve_nipt_gate_bound
    from backend.tests._nipt_service_fakes import patch_nipt_attr

    qc = NiptQualityThresholds()
    trio = NiptTrio(father_sample_id=_FATHER, cfdna_sample_id=_PLASMA)
    inputs = NiptAnalysisInputs(
        data_version=None,
        scope=AnalysisScope(),
        samples=dict(context.sample_name_to_uuid),
        listed={},
        gate_bound=resolve_nipt_gate_bound({}),
        plasma_targets=[],
        father_targets=[],
        clinvar_coga=ClinvarCogaRead(context.assembly_name, _RELEASE, True),
    )

    async def no_other_family(_session: Any, _context: Any, _assay: str, _qc: Any) -> Any:
        return nipt_service._RecurrenceScope(
            assembly_name=context.assembly_name,
            carrier_samples=[],
            father_samples=[],
            families=[],
            family_uuid=family_uuid,
            rules=nipt_loading.recurrence_rules(qc),
            qc=qc,
        )

    fetch = nipt_loading._fetch_small_variant_rows

    async def unbounded(*args: Any, diagnostic_bound: Any = None, **kwargs: Any) -> Any:
        return await fetch(*args, **kwargs)

    with monkeypatch.context() as patched:
        patch_nipt_attr(patched, "_recurrence_scope", no_other_family)
        if not bounded:
            patch_nipt_attr(patched, "_fetch_small_variant_rows", unbounded)
        family = await nipt_loading._analyse_family(context, trio, qc, inputs)
        candidates, _filters = await nipt_service._scoped_diagnostic_candidates(
            None,  # type: ignore[arg-type]  # no panel: the session is not read
            context,
            trio,
            "assay-1",
            qc,
            family=family,
            panel_id=None,
            gene=None,
        )
    return candidates


async def _store_release(assembly: str, alleles: list[tuple[str, str]]) -> None:
    from backend.app.services.clinvar_release_store import ensure_clinvar_table, insert_clinvar_rows
    from backend.app.services.clinvar_vcf import ClinvarFileReader

    header = [
        f"##reference={assembly}" if line.startswith("##reference=") else line
        for line in _FIXTURE.read_text().splitlines()
        if line.startswith("#")
    ]
    lines = []
    for index, (variant_id, significance) in enumerate(alleles):
        chrom, pos, ref, alt = variant_id.split("-")
        lines.append(
            f"{chrom}\t{pos}\t{800_000 + index}\t{ref}\t{alt}\t.\t.\tALLELEID={810_000 + index};"
            f"CLNREVSTAT=criteria_provided,_single_submitter;CLNSIG={significance}"
        )
    reader = ClinvarFileReader(assembly_name=assembly, release=_RELEASE, file_name=_FIXTURE.name)
    await ensure_clinvar_table(assembly)
    await insert_clinvar_rows(assembly, _RELEASE, list(reader.rows([*header, *lines])))


def test_the_bound_keeps_every_row_the_criteria_keep_and_the_candidates_read_within_it_are_the_same(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.services.clickhouse_family_small_reads import _fetch_small_variant_rows
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables, insert_small_variant_records
    from backend.app.services.clinvar_coga import ClinvarCogaRead, clinvar_coga_by_variant
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters
    from backend.app.services.nipt_diagnostic_bound import DiagnosticBound
    from backend.app.services.nipt_diagnostic_filters import NiptDiagnosticCriteria

    assembly = f"nipt-bound-{uuid4().hex[:8]}"
    family = str(uuid4())
    draw = random.Random(20261208)
    entries = iter(generated_entries(20261208, 3_000, symbol="SYNG1"))
    records = _fetal_fraction_sites()
    alleles: list[tuple[str, str]] = []
    for index in range(800):
        variant_id = f"1-{10_000 + 100 * index}-A-G"
        # 39 genes, so that each holds every pattern of calls.
        gene = f"GENE{index % 39}"
        row_entries = [{**next(entries), "SYMBOL": gene} for _ in range(draw.randint(1, 3))]
        records.append(_record(variant_id, row_entries, _CALL_PATTERNS[index % len(_CALL_PATTERNS)]))
        if draw.random() < 1 / 3:
            alleles.append((variant_id, draw.choice(_CLNSIG)))

    async def _run() -> dict[str, Any]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(assembly, family, [_PROJECT], records)
            await _store_release(assembly, alleles)
            context = _context(family, assembly)
            filters = SmallVariantQueryFilters(page=1, page_size=100)
            release = ClinvarCogaRead(assembly, _RELEASE, True)
            every = await _fetch_small_variant_rows(context, filters)
            bounded = await _fetch_small_variant_rows(
                context, filters, diagnostic_bound=DiagnosticBound(NiptDiagnosticCriteria(), release)
            )
            clinvar = await clinvar_coga_by_variant(release, every)
            return {
                "every": {record.variant_id for record in every},
                "bounded": {record.variant_id for record in bounded},
                "may_keep": {
                    record.variant_id for record in every if _criteria_may_keep(record, clinvar[record.variant_id])
                },
                "with_bound": _listed(await _scoped(monkeypatch, context, family, bounded=True)),
                "without_bound": _listed(await _scoped(monkeypatch, context, family, bounded=False)),
            }
        finally:
            await _drop(assembly)

    result = run_closing_stores(_run)
    assert len(result["every"]) == len(records)
    # Every row the criteria can keep is read; the bound leaves the others out, not all of them.
    assert result["may_keep"] <= result["bounded"]
    assert result["may_keep"] and result["bounded"] < result["every"]
    # The candidates are the same, in every view, and the views are not empty.
    assert result["with_bound"] == result["without_bound"]
    listed = result["with_bound"]
    assert all(listed[view] for view in ("de_novo", "paternal", "maternal", "recessive_variants", "recessive_genes"))
    assert any("clinvar_pathogenic" in flags for view in ("paternal", "maternal") for _id, _c, flags in listed[view])
    assert listed["capped"] is False


def test_a_candidate_past_the_first_5000_rows_of_the_scope_is_found(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import nipt_service
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables, insert_small_variant_records

    assembly = f"nipt-bound-cap-{uuid4().hex[:8]}"
    family = str(uuid4())
    common = [{"Feature": "ENST00000000001", "SYMBOL": "GENEA", "IMPACT": "MODIFIER", "MAX_AF": "0.3"}]
    rare = [{"Feature": "ENST00000000002", "SYMBOL": "GENEB", "IMPACT": "HIGH", "gnomADg_AF": "0.0001"}]
    mothers = [(_PLASMA, "0/1", [100, 100])]
    limit = nipt_service.NIPT_VARIANT_FETCH_LIMIT
    records = [
        *_fetal_fraction_sites(),
        *(_record(f"1-{10_000 + 10 * index}-A-G", common, mothers) for index in range(limit + 1)),
        _record("2-5000-C-T", rare, mothers),
    ]

    async def _run() -> dict[str, Any]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(assembly, family, [_PROJECT], records)
            await _store_release(assembly, [])
            context = _context(family, assembly)
            return {
                "with_bound": _listed(await _scoped(monkeypatch, context, family, bounded=True)),
                "without_bound": _listed(await _scoped(monkeypatch, context, family, bounded=False)),
            }
        finally:
            await _drop(assembly)

    result = run_closing_stores(_run)
    without, within = result["without_bound"], result["with_bound"]
    # Read in genomic order without the bound, the scope's first 5,000 rows are the common ones.
    assert without["capped"] is True
    assert "2-5000-C-T" not in {variant_id for variant_id, _c, _f in without["maternal"]}
    assert within["capped"] is False
    assert [variant_id for variant_id, _c, _f in within["maternal"]] == ["2-5000-C-T"]
