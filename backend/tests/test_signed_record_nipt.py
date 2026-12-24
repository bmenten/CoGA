"""The NIPT section of the signed analysis record (``signed_record_nipt``).

A monogenic NIPT family is signed out through the family sign-out; its record also holds
``nipt``: the NIPT analysis as the NIPT page shows it (the fetal fraction, the quality checks
with their verdicts, the coverage, the category counts and the funnel), each reported
variant as the NIPT variant list classifies it (with its de novo triage and the recessive
fetal risk of its gene), and the inputs it ran with (the per-target coverage tables, the
artifact list, the model). The section must say what the page said, computed by the same
code, and survive the JSONB round trip its content hash is checked after. Synthetic data
only: a per-sample callset of a father and a maternal plasma at a fetal fraction of 20%.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError, ProgrammingError

from backend.app.schemas import FamilyIndicationOut, FamilyMemberOut, FamilyOut, FamilyRegionOfInterestOut
from backend.app.schemas.signed_record import SnapshotReportedVariant, Unavailable
from backend.app.schemas.signed_record_qc import SnapshotSampleQc
from backend.app.schemas.signed_record_nipt import SnapshotNipt
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.signed_record_sections import RecordSections
from backend.app.services import nipt_service
from backend.app.services import report_signout_service as rss
from backend.app.services import sample_integrity_service
from backend.app.services import signed_record_nipt as srn
from backend.app.services import signout_import_state
from backend.app.services import signed_record_sections as srs
from backend.app.services.clickhouse_family_cfdna import CfdnaRecurrence
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, SmallVariantCall, SmallVariantRecord
from backend.app.services.nipt_diagnostic_filters import NiptDiagnosticCriteria
from backend.app.services.coverage_read_depth import SampleCoverageTracks
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.hash_chain import canonical_hash
from backend.app.services.panel_use_audit import panel_identity
from backend.app.services.nipt import NiptTrio
from backend.app.services.nipt_analysis import NIPT_MODEL_REFERENCE, NiptQualityThresholds
from backend.app.services.nipt_quality_checks import nipt_quality_checks
from backend.app.services.nipt_target_coverage import TargetCoverageRow
from backend.app.services.sample_integrity_qc import evaluate_nipt_category_qc
from backend.tests._signed_record_fixture import (
    a_patients_family,
    the_labs_request,
    built,
    json_of,
    nipt_section,
    record_sections,
    reported_variant,
)
from backend.tests._clinvar_release_fakes import READ
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._nipt_service_fakes import (
    patch_nipt_attr,
    as_loaded,
    gate_bound_loader,
    listed_artifact_recurrence,
    wire_annotation,
    wire_clinvar_release,
    wire_data_version,
)
from backend.tests._query_results import MappingRows as _Result

FATHER = "FATHER1"
PLASMA = "CFDNA1"
FAMILY_UUID = "family-uuid"


def _call(sample: str, ad: list[int], *, tlod: float = 300.0) -> SmallVariantCall:
    return SmallVariantCall(
        sample=sample, gt="0/1", gq=None, dp=sum(ad), af=[], ad=ad, ps=None, filters=["PASS"], metrics={"TLOD": tlod}
    )


def _record(
    variant_id: str,
    calls: list[SmallVariantCall],
    *,
    genes: list[str] | None = None,
    annotations: list[dict] | None = None,
    source: str = "nipt",
) -> SmallVariantRecord:
    chrom, pos, ref, alt = variant_id.split("-")
    return SmallVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=int(pos), end=int(pos), ref=ref, alt=alt,
        source=source, rsid=None, filters=[], gene_symbols=genes or [], annotations=annotations or [],
        calls=calls, qual=None,
    )


def _ff_sites() -> list[SmallVariantRecord]:
    """60 paternal het alleles the fetus inherited (FF 0.20), 60 it did not, 30 hom ones seen."""
    inherited = [
        _record(f"1-{1000 + i}-A-G", [_call(PLASMA, [1400 - 5 * (i % 5), 140 + 5 * (i % 5)]), _call(FATHER, [150, 150])])
        for i in range(60)
    ]
    missed = [_record(f"1-{5000 + i}-A-G", [_call(FATHER, [150, 150])]) for i in range(60)]
    homs = [_record(f"1-{8000 + i}-A-G", [_call(PLASMA, [1350, 150]), _call(FATHER, [1, 299])]) for i in range(30)]
    return [*inherited, *missed, *homs]


def _gene_sites() -> list[SmallVariantRecord]:
    return [
        # GENEA: the mother's allele (inherited) and the father's (inherited).
        _record("7-100-A-G", [_call(PLASMA, [1020, 980])], genes=["GENEA"]),
        _record("7-200-C-T", [_call(PLASMA, [1350, 150]), _call(FATHER, [150, 150])], genes=["GENEA"]),
        # GENEB: the mother's allele, not inherited, and the father's, not inherited.
        _record("7-300-A-G", [_call(PLASMA, [1220, 780])], genes=["GENEB"]),
        _record("7-400-C-T", [_call(FATHER, [150, 150])], genes=["GENEB"]),
        # A de novo candidate: in the fetal window, no paternal call, a rare missense.
        _record("7-500-G-A", [_call(PLASMA, [1360, 140])], genes=["GENEC"], annotations=[{"impact": "MODERATE"}]),
    ]


def _paternal_x_sites() -> list[SmallVariantRecord]:
    """Nine non-PAR chrX alleles of the father the plasma shows at the fetal level: a daughter."""
    return [
        _record(f"X-{3_000_000 + i}-A-G", [_call(PLASMA, [1350, 150]), _call(FATHER, [1, 299])])
        for i in range(9)
    ]


def _targets(*, y_mean: float = 108.0, x_mean: float = 1300.0) -> list[TargetCoverageRow]:
    return [
        # Over every chr1 site of _ff_sites, called by the plasma or not.
        TargetCoverageRow(chrom="1", start=900, end=8100, gene="GENEZ", attribute="GENEZ", mean=1500.0, median=1500.0),
        TargetCoverageRow(chrom="7", start=350, end=450, gene="GENEB", attribute="GENEB", mean=1500.0, median=1500.0),
        # Over the de novo candidate: a call outside every target is none (off_target).
        TargetCoverageRow(chrom="7", start=480, end=520, gene="GENEC", attribute="GENEC", mean=1500.0, median=1500.0),
        TargetCoverageRow(chrom="7", start=0, end=120, gene="GENEA", attribute="GENEA;NM_1", mean=250.0, median=240.0,
                          proportion_covered=100.0),
        TargetCoverageRow(chrom="X", start=0, end=100, gene="GENEX", attribute="GENEX", mean=x_mean, median=x_mean),
        # Over the father's X alleles of _paternal_x_sites: the fetal sex counts a site only
        # where the plasma's depth is known, called or not.
        TargetCoverageRow(chrom="X", start=2_999_900, end=3_000_100, gene="GENEX", attribute="GENEX",
                          mean=x_mean, median=x_mean),
        TargetCoverageRow(chrom="Y", start=0, end=100, gene="GENEY", attribute="GENEY", mean=y_mean, median=y_mean),
    ]


def _sample_rows(*, assay_panel: str | None = "panel-v2", fetuses: tuple[str, ...] = ("FETUS1",)) -> list[dict[str, Any]]:
    plasma_metadata: dict[str, Any] = {"assays": ["nipt_cfdna"]}
    if assay_panel:
        plasma_metadata["assay_panels"] = {"monogenic_nipt": assay_panel}
    return [
        {"sample_id": FATHER, "role": "father", "sample_metadata": {}},
        {"sample_id": PLASMA, "role": "mother", "sample_metadata": plasma_metadata},
        *({"sample_id": fetus, "role": "fetus", "sample_metadata": None} for fetus in fetuses),
    ]


def _context(rows: list[dict[str, Any]] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        family_uuid=FAMILY_UUID,
        family_id="NIPTFAM1",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        sample_name_to_uuid={FATHER: "father-uuid", PLASMA: "cfdna-uuid"},
        sample_rows=rows if rows is not None else _sample_rows(),
        scope=AnalysisScope(),
    )


# The region of interest of the family's indication, as the family page has it and as its row in
# family_indications holds it.
_ROI = FamilyRegionOfInterestOut(query="chr7:1-1000", label="GENEA locus", source="region", chr="chr7", start=1, end=1000)
_ROI_ROW = {"roi_query": "chr7:1-1000", "roi_label": "GENEA locus", "roi_chr": "chr7", "roi_start": 1, "roi_end": 1000}


def _family(roi: FamilyRegionOfInterestOut | None = None, *, fetuses: tuple[str, ...] = ("FETUS1",)) -> FamilyOut:
    return FamilyOut(
        purpose="patient",
        requests=[],
        id=FAMILY_UUID,
        family_id="NIPTFAM1",
        created_at=datetime.now(timezone.utc),
        members=[
            FamilyMemberOut(sample_id=FATHER, role="father", affected=False),
            FamilyMemberOut(
                sample_id=PLASMA, role="mother", affected=False,
                sample_metadata={"assays": ["nipt_cfdna"], "assay_panels": {"monogenic_nipt": "panel-v2"}},
            ),
            # The fetuses, as the family's sample rows hold them (_sample_rows).
            *(FamilyMemberOut(sample_id=fetus, role="fetus", affected=False) for fetus in fetuses),
        ],
        metadata={"analyses": ["monogenic_nipt"]},
        indications=[FamilyIndicationOut(position=1, label=roi.label, roi_query=roi.query, roi=roi)] if roi else [],
    )


_LOADED = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)


# The analysis's diagnostic gene panel (analysis_gene_panel): GENEA, GENEB and GENEC have
# capture targets, GENEQ none. Its genes as stored: GENEQ by its Ensembl id.
_PANEL_ID = "0d1a2b3c-4d5e-4f60-8a7b-9c0d1e2f3a4b"
_PANEL_ROW = {
    "panel_id": _PANEL_ID, "name": "NIPT diagnostic", "version": 3, "source": "local", "external_id": None,
    "external_version": None, "source_updated_at": None, "source_metadata": {}, "gene_count": 4,
}
_PANEL_GENES = [("ENSG00000000001", "GENEQ"), ("GENEA", None), ("GENEB", None), ("GENEC", None)]


class _Session:
    """Answers the family's analysis type and its indication's region of interest (``roi``: its
    row, None for no indication), its target-table sources,
    its small-variant reviews (variant id -> tags) and its NIPT's diagnostic panel (``panel``:
    False for none)."""

    def __init__(
        self,
        *,
        analysis_type: str | None = "monogenic_nipt",
        reviews: dict[str, list[str]] | None = None,
        roi: dict[str, Any] | None = None,
        panel: bool = True,
    ) -> None:
        self.analysis_type = analysis_type
        self.reviews = reviews or {}
        self.roi = roi or {}
        self.panel = panel
        self.executed: list[tuple[str, Any]] = []

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = str(statement)
        self.executed.append((sql, params))
        if "FROM family_analysis_gene_panels" in sql:
            return _Result([{"panel_id": _PANEL_ID, "set_by": "analyst", "set_at": _LOADED}] if self.panel else [])
        if "FROM gene_panel_genes" in sql and "count(*)" not in sql:
            return _Result([{"gene": gene, "symbol": symbol} for gene, symbol in _PANEL_GENES])
        if "FROM gene_panels gp" in sql:
            return _Result([_PANEL_ROW])
        if "track_type = 'haplotype'" in sql:
            # No member has haplotype blocks: the fetus, read as an embryo, has no data at all.
            return _Result([])
        if "sample_interval_track_sources" in sql:
            return _Result([{"sample_id": PLASMA, "filename": "cfdna.targets.tsv", "row_count": 5, "uploaded_at": _LOADED}])
        if "FROM family_indications" in sql:
            return _Result(
                [{"id": "indication-1", "position": 1, "label": "GENEA locus", "roi_source": "region",
                  "roi_assembly_id": None, "inheritance_model": None, "clear_donor": None, "causal_variants": [],
                  **self.roi}]
                if self.roi
                else []
            )
        if "FROM family_indication_members" in sql:
            return _Result([])
        if "FROM families" in sql:
            return _Result([{"metadata": {"analyses": [self.analysis_type]} if self.analysis_type else {}}])
        if "FROM small_variant_reviews" in sql:
            return _Result(
                [
                    {"variant_id": variant_id, "classification": None, "tags": tags, "note": None,
                     "compound_het_classification": None, "compound_het_tags": [], "compound_het_note": None}
                    for variant_id, tags in self.reviews.items()
                ]
            )
        return _Result([])


# The QC gate's bound as QA set it (the provisional value's number): no provisional concern.
QA_GATE_BOUND: dict[str, dict[str, float | None]] = {
    "mnipt.expected_fetal_reads": {"warn_value": None, "error_value": 40.0}
}


def _wire(
    monkeypatch: pytest.MonkeyPatch,
    *,
    sites: list[SmallVariantRecord] | None = None,
    targets: list[TargetCoverageRow] | None = None,
    artifacts: set[str] | dict[str, int] | None = None,
    recurrence: dict[str, CfdnaRecurrence] | None = None,
    roi: FamilyRegionOfInterestOut | None = None,
    coverage: dict[str, str] | None = None,
    recurrence_counts: list[list[str]] | None = None,
    gate_bounds: dict[str, dict[str, float | None]] | None = None,
    fetuses: tuple[str, ...] = ("FETUS1",),
    clinvar: dict[str, str] | None = None,
) -> list[list[str]]:
    """The family's data, as the NIPT page and the signed record both read it (its pregnancy's
    ``fetuses``): with ``roi``
    the family page's region of interest, and with ``coverage`` what each of the plasma's
    coverage tracks holds, by source; each variant's recurrence in the assay's 12 other cfDNA
    samples from ``recurrence`` (the ids of each count appended to ``recurrence_counts``); the
    QC gate's bound as QA set it in ``gate_bounds`` (else provisional); CoGA's ClinVar release
    holding the alleles of ``clinvar`` with their classification (none: no release). The
    chromosomes each read of the coverage tracks asked for are returned (appended to as they
    are read)."""
    filtered = sites if sites is not None else _gene_sites()
    cohort = _ff_sites() + filtered
    rows = targets if targets is not None else _targets()
    track_reads: list[list[str]] = []

    async def fake_family_record(_session, _family_id, _user):
        return _family(roi, fetuses=fetuses)

    async def fake_coverage_tracks(_session, *, assembly_name, family_uuid, sample_uuid_to_name, chromosomes):
        assert (family_uuid, sample_uuid_to_name) == (FAMILY_UUID, {"cfdna-uuid": PLASMA})
        track_reads.append(sorted(chromosomes))
        return {PLASMA: SampleCoverageTracks(contents=dict(coverage))} if coverage else {}

    async def fake_context(_session, *, family_identifier, user, project_id=None, analysis=None):
        return _context(_sample_rows(fetuses=fetuses))

    async def fake_fetch(
        _context, filters, *, limit=None, include_variant_ids=None, exclude_variant_ids=(), annotated=True, **_kwargs
    ):
        # The review selection's ids, kept or left out in the load, as ClickHouse does.
        rows = cohort if filters.gene is None else filtered
        return as_loaded(
            [
                record
                for record in rows
                if (include_variant_ids is None or record.variant_id in include_variant_ids)
                and record.variant_id not in exclude_variant_ids
            ],
            annotated,
        )

    async def fake_tracks(_assembly, *, sample_uuid=None, track_type=None, include_metadata=False, record_ids=None, **_kw):
        assert track_type == "target_coverage"
        if sample_uuid != "cfdna-uuid":
            return []
        # Each target's median and covered share only when asked for, as the track reader does.
        return [
            {"chr": row.chrom, "start": row.start, "end": row.end, "record_id": row.gene, "value": row.mean,
             **({"metadata_json": json.dumps({"median": row.median, "proportion_covered": row.proportion_covered})}
                if include_metadata else {})}
            for row in rows
        ]

    async def listed_artifacts(_session, *, assembly_id, assay_key):
        assert assay_key == "panel-v2"  # the plasma's assay panel scopes the list
        return listed_artifact_recurrence(artifacts)

    async def no_hydration(_session, *, context, variants):
        return None

    async def carriers(_session, *, assay_key):
        return {"other-cfdna": "OTHER1"}

    async def fathers(_session, *, cfdna_samples):
        return ["OTHERFATHER1"]

    async def owning_families(_session, *, sample_ids):
        return ["OTHERFAMILY"]

    async def count_recurrence(
        _assembly,
        variant_ids,
        *,
        carrier_samples,
        father_samples,
        families,
        exclude_family_uuid,
        rules,
        project_ids=None,
    ):
        assert families == ["OTHERFAMILY"]
        assert exclude_family_uuid == FAMILY_UUID
        if recurrence_counts is not None:
            recurrence_counts.append(list(variant_ids))
        return {variant_id: value for variant_id, value in (recurrence or {}).items() if variant_id in variant_ids}

    async def count_others(_assembly, *, carrier_samples, exclude_family_uuid):
        assert exclude_family_uuid == FAMILY_UUID
        return 12

    serve_gene_names(monkeypatch)
    patch_nipt_attr(monkeypatch, "get_family_record", fake_family_record)
    patch_nipt_attr(monkeypatch, "build_family_metadata_context", fake_context)
    patch_nipt_attr(monkeypatch, "_fetch_small_variant_rows", fake_fetch)
    wire_data_version(monkeypatch)
    wire_annotation(monkeypatch, cohort)
    if clinvar is None:
        wire_clinvar_release(monkeypatch)
    else:
        wire_clinvar_release(monkeypatch, READ, held=clinvar)
    patch_nipt_attr(monkeypatch, "fetch_interval_track_rows", fake_tracks)
    patch_nipt_attr(monkeypatch, "load_nipt_artifacts", listed_artifacts)
    patch_nipt_attr(monkeypatch, "load_nipt_gate_bound", gate_bound_loader(gate_bounds))
    patch_nipt_attr(monkeypatch, "_hydrate_small_variant_outs", no_hydration)
    patch_nipt_attr(monkeypatch, "assay_cfdna_carrier_samples", carriers)
    patch_nipt_attr(monkeypatch, "assay_father_samples", fathers)
    patch_nipt_attr(monkeypatch, "sample_families", owning_families)
    patch_nipt_attr(monkeypatch, "count_cfdna_recurrence", count_recurrence)
    patch_nipt_attr(monkeypatch, "count_other_cfdna_samples", count_others)
    patch_nipt_attr(monkeypatch, "coverage_tracks_by_sample", fake_coverage_tracks)
    return track_reads


async def _section(
    reported: list[str], session: _Session | None = None, *, fetuses: tuple[str, ...] = ("FETUS1",)
) -> dict[str, Any]:
    return json_of(await srn.nipt_results(session or _Session(), _context(_sample_rows(fetuses=fetuses)), reported_ids=reported))


async def _page_summary():
    from backend.app.routers.families_nipt import _qc_out

    summary = await nipt_service.get_family_nipt_summary(session=None, family_id="NIPTFAM1", user=None)  # type: ignore[arg-type]
    return summary, _qc_out(summary)


async def _page_variants(**kwargs) -> dict[str, Any]:
    result = await nipt_service.get_family_nipt_variants(
        session=None,  # type: ignore[arg-type]
        family_id="NIPTFAM1",
        user=None,  # type: ignore[arg-type]
        query_filters={"gene": "GENEA,GENEB,GENEC"},
        **kwargs,
    )
    return {item.record.variant_id: item for item in result.variants}


# --- What the page showed -------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_section_says_what_the_nipt_page_showed(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    section = await _section(["7-100-A-G", "7-200-C-T"])
    summary, qc = await _page_summary()

    assert section["samples"] == {"father": FATHER, "maternal_plasma": PLASMA, "fetuses": ["FETUS1"]}
    ff = section["fetal_fraction"]
    page_ff = summary.analysis.fetal_fraction
    assert (ff["ff"], ff["ff_computed"], ff["n_sites"], ff["ci_low"], ff["ci_high"], ff["ff_median"]) == (
        page_ff.ff, page_ff.ff_computed, page_ff.n_sites, page_ff.ci_low, page_ff.ci_high, page_ff.ff_median,
    )
    assert ff["ff_computed"] == pytest.approx(0.20, abs=0.01)
    assert (ff["status"], ff["low_confidence"]) == (qc.fetal_fraction_status, False) == ("pass", False)
    assert section["de_novo_window"] == qc.de_novo_window.model_dump()

    checks = section["checks"]
    assert (checks["paternity"]["status"], checks["paternity"]["message"]) == (qc.paternity.status, qc.paternity.message)
    # GENEA's paternal allele lies outside every target: no depth to judge it at either way.
    assert (checks["paternity"]["het_transmitted"], checks["paternity"]["het_not_transmitted"]) == (60, 61)
    # No paternal-X site; a male fetal chrY signal: male, read from the chrY coverage.
    assert (checks["fetal_sex"]["call"], checks["fetal_sex"]["status"]) == (qc.fetal_sex.call, qc.fetal_sex.status)
    assert (checks["fetal_sex"]["call"], checks["fetal_sex"]["chry"]) == ("male", "male")
    assert checks["fetal_sex"]["chry_fetal_fraction"] == qc.fetal_sex.chry_fetal_fraction
    assert (checks["plasma_sample"]["status"], checks["plasma_sample"]["message"]) == (
        qc.plasma_profile_status, qc.plasma_profile_message,
    )
    assert checks["plasma_sample"]["profile"] == "female_with_male_fetal_signal"

    assert section["category_counts"] == {str(key): value for key, value in summary.analysis.category_counts.items()}
    assert section["filter_counts"] == summary.analysis.filter_counts
    assert section["quality_failures"] == qc.quality_failures == {}
    coverage = section["target_coverage"]
    assert qc.target_coverage is not None
    assert (coverage["targets"], coverage["below_critical"], coverage["median_mean"]) == (
        qc.target_coverage.targets, qc.target_coverage.below_critical, qc.target_coverage.median_mean,
    )
    # The genes with a weak target, weakest first, as the page names them: the chrY target's
    # and GENEA's.
    assert [(gene["gene"], gene["weak_targets"], gene["targets"], gene["min_mean"]) for gene in coverage["genes"]] == [
        (gene.gene, gene.weak_targets, gene.targets, gene.min_mean) for gene in qc.target_coverage.genes
    ]
    assert [gene["gene"] for gene in coverage["genes"]] == ["GENEY", "GENEA"]


@pytest.mark.asyncio
async def test_a_target_with_bases_without_coverage_is_weak_in_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    # The analysis reads each target's covered share, as the coverage page does: a deep target
    # with uncovered bases is weak, in the summary and the record alike.
    rows = _targets()
    rows[1] = TargetCoverageRow(
        chrom="7", start=350, end=450, gene="GENEB", attribute="GENEB", mean=1500.0, median=1500.0, proportion_covered=92.0
    )
    _wire(monkeypatch, targets=rows, gate_bounds=QA_GATE_BOUND)
    coverage = (await _section([]))["target_coverage"]
    assert coverage["incomplete"] == 1
    assert "GENEB" in [gene["gene"] for gene in coverage["genes"]]


@pytest.mark.parametrize(("fetuses", "classified"), [(("FETUS1",), True), (("FETUS1", "FETUS2"), False)])
@pytest.mark.asyncio
async def test_a_reported_chrx_variant_is_frozen_with_the_fetal_sex_the_variant_list_classifies_it_with(
    monkeypatch: pytest.MonkeyPatch, fetuses: tuple[str, ...], classified: bool
) -> None:
    # A daughter: her father's X alleles in the plasma, no chrY signal. Outside the PARs the
    # variant list classifies chrX with her sex in a singleton pregnancy and leaves it
    # unclassified in a multiple one (model_fetal_sex): one fetus's signals say nothing of
    # another's X. The record freezes the mother's chrX allele as the list classifies it.
    maternal_x = _record("X-3000050-C-T", [_call(PLASMA, [1020, 980])], genes=["GENEX"])
    _wire(monkeypatch, sites=[*_paternal_x_sites(), maternal_x], targets=_targets(y_mean=1.0), fetuses=fetuses)
    section = await _section([maternal_x.variant_id], fetuses=fetuses)
    listed = await nipt_service.get_family_nipt_variants(
        session=None,  # type: ignore[arg-type]
        family_id="NIPTFAM1",
        user=None,  # type: ignore[arg-type]
        query_filters={"gene": "GENEX"},
    )
    page = {item.record.variant_id: item.classification for item in listed.variants}[maternal_x.variant_id]
    (frozen,) = section["variants"]
    assert section["checks"]["fetal_sex"]["call"] == "female"
    assert (frozen["category"], frozen["flags"]) == (page.category, page.flags)
    assert (frozen["category"] is not None) is classified


@pytest.mark.asyncio
async def test_a_mothers_chrx_allele_in_a_multiple_pregnancy_is_a_recessive_finding_of_undetermined_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Twins: no fetal sex classifies chrX outside the PARs, yet the mother carries an X-linked
    # allele: a son of hers would inherit it alone. The recessive view lists it, nothing told,
    # and the record freezes it as the list gives it.
    maternal_x = _record("X-3000050-C-T", [_call(PLASMA, [1020, 980])], genes=["GENEX"])
    fetuses = ("FETUS1", "FETUS2")
    _wire(monkeypatch, sites=[*_paternal_x_sites(), maternal_x], targets=_targets(y_mean=1.0), fetuses=fetuses)
    listed = await nipt_service.get_family_nipt_variants(
        session=None,  # type: ignore[arg-type]
        family_id="NIPTFAM1",
        user=None,  # type: ignore[arg-type]
        query_filters={"gene": "GENEX"},
        inheritance="recessive_at_risk",
    )
    [gene] = listed.recessive_genes
    assert (gene.risk.gene, gene.risk.mode, gene.risk.status, gene.risk.risk) == (
        "GENEX", "x_linked_sex_unknown", "undetermined", None,
    )
    assert [item.record.variant_id for item in gene.variants] == [maternal_x.variant_id]
    section = await _section([maternal_x.variant_id], fetuses=fetuses)
    [frozen] = section["recessive_genes"]
    assert (frozen["gene"], frozen["mode"], frozen["status"], frozen["risk"]) == (
        "GENEX", "x_linked_sex_unknown", "undetermined", None,
    )


@pytest.mark.asyncio
async def test_each_reported_variant_is_frozen_as_the_variant_list_classifies_it(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    section = await _section(["7-100-A-G", "7-200-C-T", "7-400-C-T"])
    page = await _page_variants()
    frozen = {entry["variant_id"]: entry for entry in section["variants"]}
    assert list(frozen) == ["7-100-A-G", "7-200-C-T", "7-400-C-T"]
    for variant_id, entry in frozen.items():
        classification = page[variant_id].classification
        site = page[variant_id].site
        assert site is not None
        for field in (
            "category", "category_label", "maternal_state", "fetal_inheritance", "expected_vaf", "observed_vaf",
            "confidence", "runner_up_category", "runner_up_confidence", "paternal_transmission_probability",
            "maternal_allele_probability", "fetal_hom_alt_probability", "fetal_genotype_posterior",
        ):
            assert entry[field] == getattr(classification, field), (variant_id, field)
        assert entry["flags"] == classification.flags
        assert entry["plasma"] == {"alt_reads": site.cf_alt_reads, "depth": site.cf_dp, "depth_estimated": site.cf_depth_estimated}
        assert entry["father"] == {"state": site.father_state, "vaf": site.father_vaf, "depth": site.father_dp}
    # The mother's allele, inherited; the father's, inherited; his other one, not.
    assert (frozen["7-100-A-G"]["maternal_state"], frozen["7-100-A-G"]["category"]) == ("het", 3)
    assert frozen["7-200-C-T"]["category"] == 7
    assert frozen["7-400-C-T"]["fetal_inheritance"] == "paternal_not_transmitted"
    # The paternal allele the plasma did not show: its depth read from the plasma's targets.
    assert frozen["7-400-C-T"]["plasma"] == {"alt_reads": 0, "depth": 1500, "depth_estimated": True}
    assert (frozen["7-100-A-G"]["genes"], frozen["7-100-A-G"]["chrom"], frozen["7-100-A-G"]["position"]) == (["GENEA"], "7", 100)
    assert section["not_classified"] == []


@pytest.mark.asyncio
async def test_a_reported_de_novo_candidate_is_frozen_with_its_triage(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    [entry] = (await _section(["7-500-G-A"]))["variants"]
    [candidate] = (await _page_variants(inheritance="de_novo")).values()
    assert candidate.de_novo is not None
    assert entry["de_novo"] == {
        "window": candidate.de_novo.window,
        "score": candidate.de_novo.score,
        "label": "high",
        "reasons": candidate.de_novo.reasons,
        "other_cfdna_carriers": 0,
    }
    # The mother's allele has no paternal call either, but sits above the fetal window: no
    # de novo candidate (nipt_triage), and no triage, as on the page.
    [maternal] = (await _section(["7-100-A-G"]))["variants"]
    assert maternal["de_novo"] is None
    # Nor has one the father carries.
    [paternal] = (await _section(["7-200-C-T"]))["variants"]
    assert paternal["de_novo"] is None


@pytest.mark.asyncio
async def test_a_recurrent_de_novo_candidate_keeps_its_triage_in_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    # Another pregnancy of the assay carries it: the de novo view leaves it out as recurrent,
    # but a reported one is frozen with that triage, not without one.
    _wire(monkeypatch, recurrence={"7-500-G-A": CfdnaRecurrence(carriers=1, unexplained_low_vaf=1)})
    assert await _page_variants(inheritance="de_novo") == {}
    [entry] = (await _section(["7-500-G-A"]))["variants"]
    assert entry["de_novo"]["label"] == "excluded_recurrent"
    assert entry["de_novo"]["other_cfdna_carriers"] == 1


@pytest.mark.asyncio
async def test_each_reported_variant_is_frozen_with_its_recurrence_as_the_list_shows_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recurrence = {
        "7-500-G-A": CfdnaRecurrence(
            carriers=5, maternal=1, paternal_low_vaf=0, unexplained_low_vaf=4, unexplained_median_vaf=0.0125
        ),
        "7-200-C-T": CfdnaRecurrence(carriers=2, paternal_low_vaf=2),
    }
    counts: list[list[str]] = []
    _wire(monkeypatch, recurrence=recurrence, recurrence_counts=counts)
    section = await _section(["7-100-A-G", "7-200-C-T", "7-500-G-A"])
    # One count for every reported variant, which the de novo triage reads; and one for the
    # diagnostic candidates of the analysis's panel (REQ-NIPT-020), over the panel's variants.
    assert len(counts) == 2 and counts[0] == ["7-100-A-G", "7-200-C-T", "7-500-G-A"]
    frozen = {entry["variant_id"]: entry["recurrence"] for entry in section["variants"]}
    assert frozen["7-500-G-A"] == {
        "carriers": 5,
        "maternal": 1,
        "paternal_low_vaf": 0,
        "unexplained_low_vaf": 4,
        "unexplained_median_vaf": 0.0125,
        "protection": None,
    }
    assert frozen["7-200-C-T"]["paternal_low_vaf"] == 2
    assert frozen["7-100-A-G"] == {
        "carriers": 0,
        "maternal": 0,
        "paternal_low_vaf": 0,
        "unexplained_low_vaf": 0,
        "unexplained_median_vaf": None,
        "protection": None,
    }
    [entry] = [entry for entry in section["variants"] if entry["variant_id"] == "7-500-G-A"]
    assert entry["de_novo"]["other_cfdna_carriers"] == 5
    # As the variant list shows each of them, which also names how many other samples there
    # are (12); the record does not, so that a pregnancy imported since that does not carry
    # a reported allele leaves the record as it was signed.
    page = await _page_variants()
    for variant_id, value in frozen.items():
        shown = page[variant_id].recurrence
        assert shown is not None and shown.other_samples == 12
        assert (shown.counts.carriers, shown.counts.unexplained_low_vaf) == (
            value["carriers"],
            value["unexplained_low_vaf"],
        )


@pytest.mark.asyncio
async def test_a_reported_variant_the_analysis_does_not_classify_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    joint_without_plasma = _record("7-600-T-C", [_call(FATHER, [150, 150])], genes=["GENED"], source="clair3")
    _wire(monkeypatch, sites=[*_gene_sites(), joint_without_plasma], artifacts={"7-300-A-G"})
    section = await _section(["7-300-A-G", "7-600-T-C", "9-999-A-G", "7-100-A-G"])
    assert [entry["variant_id"] for entry in section["variants"]] == ["7-100-A-G"]
    assert section["not_classified"] == [
        {"variant_id": "7-300-A-G", "reason": "artifact_list"},
        {"variant_id": "7-600-T-C", "reason": "no_plasma_call"},
        {"variant_id": "9-999-A-G", "reason": "not_in_data"},
    ]
    artifacts = section["inputs"]["artifact_list"]
    assert (artifacts["assay_key"], artifacts["entries"], artifacts["removed"], artifacts["kept"]) == ("panel-v2", 1, 1, [])


@pytest.mark.asyncio
async def test_the_variant_lists_reported_view_is_what_a_sign_out_freezes(monkeypatch: pytest.MonkeyPatch) -> None:
    # the NIPT page lists the variants tagged report (review_tag=report, no other
    # filter), so the analyst sees before signing out what the record will hold: each
    # classified one as frozen, and each the analysis does not classify, with the same why.
    joint_without_plasma = _record("7-600-T-C", [_call(FATHER, [150, 150])], genes=["GENED"], source="clair3")
    _wire(monkeypatch, sites=[*_gene_sites(), joint_without_plasma], artifacts={"7-300-A-G"})
    # The sign-out freezes the variants whose review holds the report tag.
    reported = ["7-100-A-G", "7-200-C-T", "7-300-A-G", "7-500-G-A", "7-600-T-C", "9-999-A-G"]
    reviews = {variant_id: ["report"] for variant_id in reported}
    reviews.update({"7-400-C-T": ["review"], "1-1000-A-G": ["excluded"]})

    section = await _section(reported)
    listed = await nipt_service.get_family_nipt_variants(
        session=_Session(reviews=reviews),  # type: ignore[arg-type]
        family_id="NIPTFAM1",
        user=None,  # type: ignore[arg-type]
        review_tags=["report"],
        page_size=500,
    )

    frozen = {entry["variant_id"]: entry for entry in section["variants"]}
    shown = {item.record.variant_id: item for item in listed.variants}
    assert set(shown) == set(frozen) == {"7-100-A-G", "7-200-C-T", "7-500-G-A"}
    assert listed.total == len(frozen)
    for variant_id, entry in frozen.items():
        classification = shown[variant_id].classification
        for field in (
            "category", "maternal_state", "fetal_inheritance", "expected_vaf", "observed_vaf", "confidence",
            "paternal_transmission_probability", "maternal_allele_probability", "fetal_hom_alt_probability",
        ):
            assert entry[field] == getattr(classification, field), (variant_id, field)
        assert entry["flags"] == classification.flags
    assert [
        {"variant_id": variant_id, "reason": reason} for variant_id, reason in sorted(listed.not_classified.items())
    ] == section["not_classified"] == [
        {"variant_id": "7-300-A-G", "reason": "artifact_list"},
        {"variant_id": "7-600-T-C", "reason": "no_plasma_call"},
        {"variant_id": "9-999-A-G", "reason": "not_in_data"},
    ]


@pytest.mark.asyncio
async def test_the_recessive_risk_of_the_reported_variants_genes(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch)
    section = await _section(["7-100-A-G", "7-200-C-T", "7-500-G-A"])
    page = {gene.risk.gene: gene.risk for gene in (await nipt_service.get_family_nipt_variants(
        session=None, family_id="NIPTFAM1", user=None,  # type: ignore[arg-type]
        query_filters={"gene": "GENEA"}, inheritance="recessive_at_risk",
    )).recessive_genes}
    [gene] = section["recessive_genes"]
    assert gene["gene"] == "GENEA"
    assert gene["risk"] == page["GENEA"].risk and gene["risk"] > 0.9
    # The fetal status and its probabilities, as the page gives them.
    assert (gene["status"], gene["mode"]) == (page["GENEA"].status, page["GENEA"].mode) == ("affected", "autosomal")
    assert (gene["carrier_probability"], gene["unaffected_probability"]) == (
        page["GENEA"].carrier_probability, page["GENEA"].unaffected_probability,
    )
    assert gene["risk"] + gene["carrier_probability"] + gene["unaffected_probability"] == pytest.approx(1.0)
    assert (gene["maternal_variant_id"], gene["paternal_variant_id"]) == ("7-100-A-G", "7-200-C-T")
    assert [allele["variant_id"] for allele in gene["maternal"]] == ["7-100-A-G"]
    assert [allele["variant_id"] for allele in gene["paternal"]] == ["7-200-C-T"]
    # One parent's allele alone makes no carrier couple.
    assert (await _section(["7-100-A-G"]))["recessive_genes"] == []


@pytest.mark.asyncio
async def test_the_inputs_the_analysis_ran_with(monkeypatch: pytest.MonkeyPatch) -> None:
    protected = _record("7-700-A-G", [_call(PLASMA, [1360, 140])], genes=["GENEE"])
    _wire(
        monkeypatch,
        sites=[*_gene_sites(), protected],
        artifacts={"7-300-A-G": 4, "7-700-A-G": 9, "8-1-C-T": 0},
        clinvar={"7-700-A-G": "Pathogenic"},
    )
    session = _Session()
    inputs = (await _section([], session))["inputs"]
    assert inputs["target_tables"] == [
        {"sample": PLASMA, "file": "cfdna.targets.tsv", "targets": 5, "loaded_at": _LOADED.isoformat()}
    ]
    [(sql, params)] = [(sql, params) for sql, params in session.executed if "sample_interval_track_sources" in sql]
    # The tables of the trio's pregnancy (nipt_coverage_source; this trio names none).
    assert params == {
        "family_uuid": FAMILY_UUID,
        "track_type": "target_coverage",
        "source": "coverage_table",
        "samples": sorted([PLASMA, FATHER]),
    }
    assert "ANY(CAST(:samples AS text[]))" in sql and "src.source = :source" in sql
    artifacts = inputs["artifact_list"]
    assert artifacts["entries"] == 3
    # The list states no version: the digest of its alleles and their recurrence names it
    # (a count decides whether an allele the father carries stays in).
    assert artifacts["digest"] == canonical_hash([["7-300-A-G", 4], ["7-700-A-G", 9], ["8-1-C-T", 0]])
    assert artifacts["removed"] == 1
    assert artifacts["kept"] == [{"variant_id": "7-700-A-G", "reason": "clinvar"}]



@pytest.mark.asyncio
async def test_the_coverage_tables_frozen_are_the_pregnancys_own() -> None:
    # A father sampled for two pregnancies holds a table of each: the record of one names the
    # table its own package gave, never the other pregnancy's.
    class _Recording:
        def __init__(self) -> None:
            self.params: Any = None

        async def execute(self, statement: Any, params: Any = None) -> Any:
            self.params = params
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))

    session = _Recording()
    trio = NiptTrio(father_sample_id=FATHER, cfdna_sample_id=PLASMA, analysis="monogenic_nipt:ZW2")
    context = SimpleNamespace(family_uuid=FAMILY_UUID)
    assert await srn._target_tables(session, context, trio) == []  # type: ignore[arg-type]
    assert session.params["source"] == "coverage_table_p" + hashlib.sha256(b"ZW2").hexdigest()[:8]


def test_the_model_the_analysis_ran_with() -> None:
    model = json_of(srn._model(NiptQualityThresholds()))
    assert model["reference"] == NIPT_MODEL_REFERENCE
    assert model["quality_filter"] == dict(sorted(dataclasses.asdict(NiptQualityThresholds()).items()))
    assert model["fetal_fraction"] == {"hard_floor": 5, "min_sites": 30, "max_ci_halfwidth": 0.03}
    # The plasma call from which the recessive pairing reads the mother as a carrier.
    assert model["maternal_allele_vaf_boundary"] == 0.25


# --- A section a record can hold, and check ----------------------------------------------


@pytest.mark.asyncio
async def test_the_section_is_json_safe_deterministic_and_survives_the_jsonb_round_trip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch)
    section = await _section(["7-500-G-A", "7-100-A-G", "7-200-C-T"])
    # JSONB holds no NaN or infinity: the section never does either.
    encoded = json.dumps(section, allow_nan=False)
    # Read back as the store hands it back, it hashes as it was signed.
    assert canonical_hash(json.loads(encoded)) == canonical_hash(section)
    # Built again from the same data, it is the same: the sign-out check compares it.
    again = await _section(["7-200-C-T", "7-100-A-G", "7-500-G-A"])
    assert canonical_hash(again) == canonical_hash(section)


@pytest.mark.asyncio
async def test_a_plasma_without_a_target_table_has_no_coverage_check_and_no_sex_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch, targets=[])
    section = await _section(["7-400-C-T"])
    assert section["target_coverage"] is None
    plasma = section["checks"]["plasma_sample"]
    assert (plasma["status"], plasma["message"], plasma["profile"], plasma["x_ratio"]) == (
        "unknown", "No per-target coverage: no sex profile.", None, None,
    )
    assert section["checks"]["fetal_sex"]["chry_profile"] is None
    # The father's allele the plasma did not show has no plasma depth to read it against.
    [entry] = section["variants"]
    assert entry["plasma"] == {"alt_reads": 0, "depth": None, "depth_estimated": True}
    assert "no_plasma_depth" in entry["flags"]


# --- The notes of the coverage check over the coverage tracks ---------------------
# Without a per-target table the NIPT page reads the plasma's coverage tracks over the genes or
# panel of its search, else the family's region of interest, and names each track it does not
# read as depth. The record freezes those notes (the owner's decision of 2026-10-28). The
# sign-out does not know the page's search: it runs the check itself over the analysis's
# diagnostic panel, or, without one, as the page runs it without a gene or panel, over the
# family's ROI, and freezes its notes word for word with what it ran for.

# A coverage BED that declares nothing, and WisecondorX's bins: neither is read as depth.
_NOT_DEPTH = {"web": "unknown", "wisecondorx": "log2_ratio"}


@pytest.mark.asyncio
async def test_the_coverage_notes_are_frozen_as_the_nipt_page_shows_them_over_the_familys_roi(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track_reads = _wire(monkeypatch, targets=[], roi=_ROI, coverage=_NOT_DEPTH)
    section = await _section([], _Session(roi=_ROI_ROW, panel=False))
    # The page's check with no gene or panel: the request its coverage card sends on opening.
    page = await nipt_service.get_family_nipt_coverage(session=None, family_id="NIPTFAM1", user=None)  # type: ignore[arg-type]

    assert section["coverage_notes"] == {
        "gene": None,
        "panel": None,
        "regions": [
            {"label": region.label, "chrom": region.chrom, "start": region.start, "end": region.end}
            for region in page.regions.per_region
        ],
        "notes": page.notes,
    }
    assert section["coverage_notes"]["regions"] == [{"label": "GENEA locus", "chrom": "7", "start": 1, "end": 1000}]
    assert section["coverage_notes"]["notes"] == [
        f"{PLASMA}: the coverage BED does not declare whether it holds read depth or a log2 ratio; it is not read as "
        "depth.",
        f"{PLASMA}: the WisecondorX coverage holds log2 ratios, not read depth; it is not read as depth.",
    ]
    # Both read the tracks on the ROI's chromosome.
    assert track_reads == [["7"], ["7"]]
    # JSON-safe, and the same when built again: the sign-out check compares it.
    assert canonical_hash(json.loads(json.dumps(section, allow_nan=False))) == canonical_hash(section)
    again = await _section([], _Session(roi=_ROI_ROW, panel=False))
    assert again["coverage_notes"] == section["coverage_notes"]


@pytest.mark.asyncio
async def test_a_coverage_check_that_reads_every_track_as_depth_freezes_no_note(monkeypatch: pytest.MonkeyPatch) -> None:
    _wire(monkeypatch, targets=[], roi=_ROI, coverage={"web": "read_depth"})
    patch_nipt_attr(monkeypatch, "fetch_interval_track_rows", _no_coverage_rows)
    section = await _section([], _Session(roi=_ROI_ROW, panel=False))
    page = await nipt_service.get_family_nipt_coverage(session=None, family_id="NIPTFAM1", user=None)  # type: ignore[arg-type]
    assert section["coverage_notes"]["notes"] == page.notes == []
    assert [region["label"] for region in section["coverage_notes"]["regions"]] == ["GENEA locus"]


async def _no_coverage_rows(_assembly, **_kwargs):
    return []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "roi_row",
    [None, {**_ROI_ROW, "roi_start": None}, {**_ROI_ROW, "roi_query": ""}],
    ids=["no-roi", "roi-without-coordinates", "roi-without-a-query"],
)
async def test_without_a_roi_the_coverage_check_runs_over_no_region_and_notes_nothing(
    monkeypatch: pytest.MonkeyPatch, roi_row: dict[str, Any] | None
) -> None:
    # The page's card then says there is no target region; no track is read, so none is named.
    # An indication's region of interest stored without its coordinates, or without its query, is none.
    track_reads = _wire(monkeypatch, targets=[], coverage=_NOT_DEPTH)
    section = await _section([], _Session(roi=roi_row, panel=False))
    page = await nipt_service.get_family_nipt_coverage(session=None, family_id="NIPTFAM1", user=None)  # type: ignore[arg-type]
    assert section["coverage_notes"] == {"gene": None, "panel": None, "regions": [], "notes": []}
    assert (page.regions.target_region_count, page.notes, track_reads) == (0, [], [])


@pytest.mark.asyncio
async def test_with_a_diagnostic_panel_the_coverage_check_runs_over_its_genes(monkeypatch: pytest.MonkeyPatch) -> None:
    # Not over the family's ROI: over the panel's genes, as the page's check with the panel.
    _wire(monkeypatch, targets=[], roi=_ROI, coverage=_NOT_DEPTH)
    regions = []

    async def panel_regions(_session, _context, panel_id):
        assert panel_id == _PANEL_ID
        regions.append(panel_id)
        return [nipt_service.TargetRegion(label="GENEB", chrom="7", start=300, end=500)]

    monkeypatch.setattr(srn, "nipt_panel_target_regions", panel_regions)
    section = await _section([], _Session(roi=_ROI_ROW))
    assert section["coverage_notes"]["panel"] == _PANEL_ID
    assert section["coverage_notes"]["regions"] == [{"label": "GENEB", "chrom": "7", "start": 300, "end": 500}]
    assert regions == [_PANEL_ID]


@pytest.mark.asyncio
async def test_a_plasma_with_a_target_table_freezes_no_coverage_notes(monkeypatch: pytest.MonkeyPatch) -> None:
    # The check then reads the capture targets (target_coverage), not the coverage tracks.
    track_reads = _wire(monkeypatch, roi=_ROI, coverage=_NOT_DEPTH)
    section = await _section([], _Session(roi=_ROI_ROW))
    page = await nipt_service.get_family_nipt_coverage(session=None, family_id="NIPTFAM1", user=None)  # type: ignore[arg-type]
    assert section["coverage_notes"] is None
    assert section["target_coverage"] is not None and page.targets is not None
    assert (page.notes, track_reads) == ([], [])


def test_a_load_time_is_frozen_as_written() -> None:
    assert srn._iso(_LOADED) == "2026-10-01T09:00:00+00:00"
    assert srn._iso("2026-10-01 09:00:00+00") == "2026-10-01 09:00:00+00"
    assert srn._iso(None) is None


def test_numbers_jsonb_cannot_hold_are_frozen_as_null_and_a_negative_zero_as_zero() -> None:
    assert srn._number(float("nan")) is None
    assert srn._number(float("inf")) is None and srn._number(float("-inf")) is None
    zero = srn._number(-0.0)
    assert zero == 0.0 and math.copysign(1.0, zero) == 1.0
    assert (srn._number(3), srn._number(0.25), srn._number(None), srn._number(True)) == (3, 0.25, None, True)


@pytest.mark.asyncio
async def test_a_failed_check_computed_from_the_data_is_frozen_with_its_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    # The father's X alleles read a daughter, the chrY coverage a son: discordant; and the
    # plasma's chrY at the autosomal level with a low chrX: male DNA.
    _wire(
        monkeypatch,
        sites=[*_gene_sites(), *_paternal_x_sites()],
        targets=_targets(y_mean=1000.0, x_mean=500.0),
        gate_bounds=QA_GATE_BOUND,
    )
    section = await _section([])
    assert section["checks"]["plasma_sample"]["status"] == "fail"
    assert section["checks"]["fetal_sex"]["paternal_x"] == "female"
    assert _concerns(section) == [
        (
            f"Sample {PLASMA} (maternal plasma)",
            "Male DNA (chrY at the autosomal level, chrX low): this sample cannot be maternal plasma.",
        )
    ]
    # A male fetal chrY signal beside the daughter's paternal X: the sex check fails.
    _wire(monkeypatch, sites=[*_gene_sites(), *_paternal_x_sites()], gate_bounds=QA_GATE_BOUND)
    section = await _section([])
    assert (section["checks"]["fetal_sex"]["call"], section["checks"]["fetal_sex"]["status"]) == ("discordant", "fail")
    assert [subject for subject, _message in _concerns(section)] == ["NIPT fetal sex"]


# --- The family and its trio ------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_family_is_a_nipt_family_by_its_analysis_type() -> None:
    assert await srn.is_nipt_family(_Session(), _context()) is True
    for other in (None, "long_read_wgs", "monogenic-nipt"):
        assert await srn.is_nipt_family(_Session(analysis_type=other), _context()) is False

    class _NoFamily(_Session):
        async def execute(self, statement: Any, params: Any = None) -> _Result:
            return _Result([])

    assert await srn.is_nipt_family(_NoFamily(), _context()) is False


def test_the_trio_is_resolved_from_the_familys_active_members() -> None:
    trio, assay_key = srn.nipt_trio_of(_context(), listed=(), analysis="monogenic_nipt")  # type: ignore[misc]
    assert (trio.father_sample_id, trio.cfdna_sample_id, trio.fetus_sample_ids, assay_key) == (
        FATHER, PLASMA, ("FETUS1",), "panel-v2",
    )
    # No assay panel: the default artifact-list scope.
    assert srn.nipt_trio_of(_context(_sample_rows(assay_panel=None)), listed=(), analysis="monogenic_nipt")[1] == "nipt_cfdna"  # type: ignore[index]
    # No cfDNA tag: the mother's sample is the plasma, as the NIPT page reads it.
    untagged = [
        {"sample_id": FATHER, "role": "father", "sample_metadata": {}},
        {"sample_id": "MOTHER1", "role": "mother", "sample_metadata": "not a mapping"},
        {"sample_id": "CHILD1", "role": "fetus", "sample_metadata": {}},
    ]
    trio, assay_key = srn.nipt_trio_of(_context(untagged), listed=(), analysis="monogenic_nipt")  # type: ignore[misc]
    assert (trio.cfdna_sample_id, trio.fetus_sample_ids, assay_key) == ("MOTHER1", ("CHILD1",), "nipt_cfdna")
    # No father: no trio.
    assert srn.nipt_trio_of(
        _context([{"sample_id": PLASMA, "role": "mother", "sample_metadata": {"assays": ["nipt_cfdna"]}}]),
        listed=(),
        analysis="monogenic_nipt",
    ) is None


# A mother sampled twice (two samples linked as the same individual) and no cfDNA tag: the plasma
# is the sample the monogenic NIPT's package read, never the last mother found.
_MOTHER_TWICE = [
    {"sample_id": FATHER, "role": "father", "sample_metadata": {}},
    {"sample_id": "MOTHER1", "role": "mother", "sample_metadata": {}},
    {"sample_id": "MOTHER2", "role": "mother", "sample_metadata": {}},
]


@pytest.mark.asyncio
async def test_of_a_mother_sampled_twice_the_plasma_is_the_sample_the_package_read() -> None:
    class _Listed(_Session):
        async def execute(self, statement: Any, params: Any = None) -> _Result:
            if "FROM families" in str(statement):
                return _Result(
                    [
                        {
                            "metadata": {
                                "analyses": ["monogenic_nipt"],
                                "package_imports": {"monogenic_nipt": {"members": [FATHER, "MOTHER1"]}},
                            }
                        }
                    ]
                )
            return await super().execute(statement, params)

    resolved = await srn.family_nipt_trio(_Listed(), _context(_MOTHER_TWICE))
    assert resolved is not None and resolved[0].cfdna_sample_id == "MOTHER1"
    # No package names one of them: the trio is not guessed.
    assert await srn.family_nipt_trio(_Session(), _context(_MOTHER_TWICE)) is None


@pytest.mark.asyncio
async def test_a_trio_that_cannot_be_resolved_is_frozen_as_such(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _must_not_load(*args, **kwargs):
        raise AssertionError("no trio, no analysis")

    monkeypatch.setattr(srn, "get_family_nipt_record", _must_not_load)
    context = _context([{"sample_id": PLASMA, "role": "mother", "sample_metadata": {"assays": ["nipt_cfdna"]}}])
    assert await srn.nipt_results(_Session(), context, reported_ids=["7-100-A-G"]) == Unavailable(unavailable=srn.NIPT_TRIO_UNRESOLVED)


# --- What gates the sign-out ---------------------------------------------------------------


def _checked(
    ff: str = "pass",
    fetal_sex: str = "pass",
    plasma: str = "pass",
    panel: bool = True,
    gate: str = "pass",
    provisional: bool = False,
    capped: bool = False,
) -> dict:
    """A section with the verdicts given, as the writer freezes it."""
    section = nipt_section()
    section["diagnostic_candidates"]["capped"] = capped
    section["samples"]["maternal_plasma"] = PLASMA
    section["diagnostic_panel"] = (
        {**section["diagnostic_panel"], "panel_id": _PANEL_ID, "name": "NIPT diagnostic", "version": 3} if panel else None
    )
    section["fetal_fraction"].update(
        status=ff, message="Not estimated, from 2 category-7 sites (an estimate needs at least 5)."
    )
    section["checks"]["expected_fetal_reads"].update(
        status=gate,
        message="30 expected fetal reads, below 40: a fetal-specific allele may be missed.",
        expected_reads=30.0,
        error_value=40.0,
        provisional=provisional,
    )
    section["checks"]["fetal_sex"].update(status=fetal_sex, message="The two signals disagree.")
    section["checks"]["plasma_sample"].update(status=plasma, message="Male DNA: this sample cannot be maternal plasma.")
    return section


def _concerns(section: dict | None) -> list[tuple[str | None, str]]:
    """``nipt_signout_concerns`` over the section as the record holds it."""
    return srn.nipt_signout_concerns(built(SnapshotNipt | Unavailable | None, section))


@pytest.mark.asyncio
async def test_the_record_freezes_the_diagnostic_panel_and_its_targets_coverage(monkeypatch: pytest.MonkeyPatch) -> None:
    # REQ-NIPT-019: the panel the analysis is read within, at its version, with its gene list's
    # digest; and the coverage of its capture targets: GENEQ has none (not tested), GENEA's is
    # weak (250x).
    _wire(monkeypatch, gate_bounds=QA_GATE_BOUND)
    section = await _section([])
    assert section["diagnostic_panel"] == {
        **panel_identity(_PANEL_ROW),
        "genes_digest": canonical_hash(["ENSG00000000001", "GENEA", "GENEB", "GENEC"]),
    }
    coverage = section["panel_target_coverage"]
    assert (coverage["panel_genes"], coverage["targets"], coverage["below_critical"]) == (4, 3, 1)
    assert coverage["genes_without_target"] == ["GENEQ"]
    assert [gene["gene"] for gene in coverage["genes_with_weak_target"]] == ["GENEA"]
    # At the estimated FF the QC gate's 40 reads need 2 x 40 / FF: GENEA's 250x is too thin.
    ff = section["fetal_fraction"]["ff_computed"]
    assert coverage["fetal_read_depth"] == pytest.approx(2 * 40 / ff)
    assert [gene["gene"] for gene in coverage["genes_below_fetal_read_depth"]] == ["GENEA"]
    assert coverage["below_fetal_read_depth"] == 1
    # Its panel set, the NIPT gates nothing.
    assert _concerns(section) == []


@pytest.mark.asyncio
async def test_a_panel_gene_the_capture_targets_name_by_a_former_symbol_has_a_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch, gate_bounds=QA_GATE_BOUND)
    # HGNC renamed GENEA to GENEQ, the panel's symbol: the targets are GENEA's.
    serve_gene_names(monkeypatch, {"GENEQ": [named("GENEQ", former=["GENEA"])]})
    coverage = (await _section([]))["panel_target_coverage"]
    assert (coverage["panel_genes"], coverage["genes_without_target"]) == (4, [])


@pytest.mark.asyncio
async def test_without_a_diagnostic_panel_the_record_says_so_and_the_sign_out_asks_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _wire(monkeypatch, gate_bounds=QA_GATE_BOUND)
    section = await _section([], _Session(panel=False))
    assert (section["diagnostic_panel"], section["panel_target_coverage"]) == (None, None)
    assert _concerns(section) == [
        (
            "NIPT diagnostic panel",
            "no diagnostic gene panel is set: the analysis states no scope. Set one on the NIPT page.",
        )
    ]
    assert _concerns(_checked(panel=False)) == _concerns(section)


@pytest.mark.asyncio
async def test_the_record_freezes_the_locked_criteria_and_the_diagnostic_candidates_of_the_panel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # REQ-NIPT-020: the candidates the NIPT report lists for the diagnostic panel, by the locked
    # criteria, with the criteria and their version.
    _wire(monkeypatch)

    async def constraints(_session, panel_id, *, assembly_id=None):
        assert panel_id == _PANEL_ID
        return PanelFilterConstraints(genes=("GENEA", "GENEB", "GENEC"), regions=())

    patch_nipt_attr(monkeypatch, "_fetch_panel_constraints", constraints)
    section = await _section([])
    frozen = section["diagnostic_candidates"]
    assert frozen["criteria"] == NiptDiagnosticCriteria().frozen()
    assert (frozen["panel_id"], frozen["capped"]) == (_PANEL_ID, False)
    [de_novo] = frozen["de_novo"]
    assert (de_novo["variant_id"], de_novo["impact"], de_novo["confidence"]) == ("7-500-G-A", "MODERATE", "standard")
    assert de_novo["max_population_af"] is None and de_novo["clinvar_pathogenic"] is False
    # JSON-safe, and the same when built again: the sign-out check compares it.
    assert canonical_hash(json.loads(json.dumps(section, allow_nan=False))) == canonical_hash(section)
    assert (await _section([]))["diagnostic_candidates"] == frozen


@pytest.mark.asyncio
async def test_a_candidate_list_cut_at_the_limit_is_frozen_capped_and_gates_the_sign_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The scope holds more variants than the analysis classifies at once (here, one).
    _wire(monkeypatch, gate_bounds=QA_GATE_BOUND)
    patch_nipt_attr(monkeypatch, "NIPT_VARIANT_FETCH_LIMIT", 1)
    section = await _section([])
    assert section["diagnostic_candidates"]["capped"] is True
    assert [subject for subject, _why in _concerns(section)] == ["NIPT diagnostic candidates"]


@pytest.mark.asyncio
async def test_the_qc_gate_is_frozen_with_the_bound_it_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    # REQ-NIPT-021: the plasma's median target depth times half the fetal fraction, against
    # QA's bound; the same verdict the NIPT page shows.
    _wire(monkeypatch, gate_bounds=QA_GATE_BOUND)
    section = await _section([])
    gate = section["checks"]["expected_fetal_reads"]
    ff = section["fetal_fraction"]["ff_computed"]
    assert gate["median_depth"] == section["target_coverage"]["median_mean"] == 1300.0
    assert gate["expected_reads"] == pytest.approx(1300.0 * ff / 2)
    assert (gate["status"], gate["metric"], gate["error_value"], gate["provisional"]) == (
        "pass",
        "mnipt.expected_fetal_reads",
        40.0,
        False,
    )
    assert section["target_coverage"]["fetal_read_depth"] == pytest.approx(2 * 40 / ff)
    page = nipt_quality_checks(
        await nipt_service.get_family_nipt_summary(
            session=None, family_id="NIPTFAM1", user=None,  # type: ignore[arg-type]
        )
    ).expected_fetal_reads
    assert (page.status, page.message) == (gate["status"], gate["message"])
    assert _concerns(section) == []
    # Too few reads for a stricter bound QA set: the check fails and the sign-out asks why.
    _wire(monkeypatch, gate_bounds={"mnipt.expected_fetal_reads": {"warn_value": None, "error_value": 500.0}})
    section = await _section([])
    gate = section["checks"]["expected_fetal_reads"]
    assert gate["status"] == "fail" and "Consider a redraw." in gate["message"]
    assert _concerns(section) == [("NIPT expected fetal reads", gate["message"])]


def test_each_nipt_check_that_failed_gates_the_sign_out_naming_what_it_read() -> None:
    assert _concerns(_checked(ff="fail", fetal_sex="fail", plasma="fail", gate="fail")) == [
        ("NIPT fetal fraction", "Not estimated, from 2 category-7 sites (an estimate needs at least 5)."),
        ("NIPT expected fetal reads", "30 expected fetal reads, below 40: a fetal-specific allele may be missed."),
        ("NIPT fetal sex", "The two signals disagree."),
        (f"Sample {PLASMA} (maternal plasma)", "Male DNA: this sample cannot be maternal plasma."),
    ]


def test_a_capped_diagnostic_candidate_list_gates_the_sign_out() -> None:
    # The scope held more variants than the analysis classifies at once: a candidate may be
    # among those it did not read.
    assert _concerns(_checked(capped=True)) == [
        (
            "NIPT diagnostic candidates",
            "the scope held more variants than the analysis classifies at once: the locked "
            "candidate lists may be incomplete. Narrow the diagnostic panel on the NIPT page.",
        )
    ]
    assert _concerns(_checked(capped=False)) == []


@pytest.mark.parametrize(
    "section",
    [
        _checked(),
        _checked(ff="warn", fetal_sex="warn", plasma="warn", gate="warn"),
        _checked(plasma="unknown"),
        None,
    ],
)
def test_nipt_checks_that_did_not_fail_or_cannot_be_read_do_not_gate(section: Any) -> None:
    assert _concerns(section) == []


def test_a_gate_on_a_provisional_bound_asks_why_until_qa_sets_it() -> None:
    # Passed, but on the provisional bound: the sign-out asks for a reason, as for the
    # conventional NIPT's provisional bounds; failed, the failure says so too.
    assert _concerns(_checked(provisional=True)) == [
        (
            "NIPT expected fetal reads",
            "the QC gate rests on a provisional bound of 40 expected fetal reads, which QA has not set.",
        )
    ]
    assert _concerns(_checked(gate="fail", provisional=True)) == [
        (
            "NIPT expected fetal reads",
            "30 expected fetal reads, below 40: a fetal-specific allele may be missed. "
            "The bound is provisional: QA has not set it.",
        )
    ]
    # A gate that could not be told compared no bound: its reason is its own.
    untold = _checked(gate="fail", provisional=True)
    untold["checks"]["expected_fetal_reads"].update(
        expected_reads=None, message="Not assessed: the plasma has no per-target coverage table."
    )
    assert _concerns(untold) == [
        ("NIPT expected fetal reads", "Not assessed: the plasma has no per-target coverage table.")
    ]


def test_nipt_results_that_could_not_be_read_gate_the_sign_out() -> None:
    # A record without its NIPT results verifies none of its checks: a fetal fraction not
    # estimated or a failed QC gate would otherwise pass unseen.
    assert _concerns({"unavailable": "The NIPT results could not be read."}) == [
        (
            "NIPT results",
            "The NIPT results could not be read. The record holds no NIPT result, so none of its quality checks is "
            "verified.",
        )
    ]


def test_a_failed_check_without_its_message_still_gives_a_reason() -> None:
    bare = _checked(ff="fail", gate="fail", fetal_sex="fail", plasma="fail")
    for check in (bare["fetal_fraction"], *bare["checks"].values()):
        check["message"] = ""
    assert [message for _subject, message in _concerns(bare)] == [
        "not estimated.",
        "too few expected fetal reads.",
        "the two signals disagree.",
        "this sample cannot be maternal plasma.",
    ]


# --- One analysis for the sign-out's Sample QC and its record (OPS-9) ----------------------
#
# The analysis reads the family's whole callset. A sign-out runs it once, for both the Sample
# QC's NIPT checks (paternity, the fetal sex from the father's X, the category distribution),
# which the sign-out gates on, and the record's NIPT section: run twice, the two could read
# different inputs, as the assay's artifact list is curated apart from the family's data.


class _SignOutSession(_Session):
    """The sign-out's session: each record section reads in a savepoint of its own."""

    @asynccontextmanager
    async def _savepoint(self):
        yield

    def begin_nested(self):
        return self._savepoint()


def _sign_out_context() -> FamilyMetadataContext:
    """The family as the sign-out reads it, for its Sample QC and its record alike."""
    return FamilyMetadataContext(
        family_uuid=FAMILY_UUID,
        family_id="NIPTFAM1",
        project_ids=["project-uuid"],
        sample_rows=[
            {**row, "sex": {"father": "male", "mother": "female"}.get(row["role"], "")}
            for row in _sample_rows()
        ],
        sample_uuid_to_name={"father-uuid": FATHER, "cfdna-uuid": PLASMA},
        sample_name_to_uuid={FATHER: "father-uuid", PLASMA: "cfdna-uuid"},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _wire_sign_out(monkeypatch: pytest.MonkeyPatch) -> None:
    """Everything a sign-out snapshot reads besides the NIPT analysis (``_wire``) and the
    record's NIPT section: nothing to report on, the other sections empty."""

    async def context(_session, *, family_identifier, user, project_id=None, analysis=None):
        return _sign_out_context()

    async def family(_session, _family_id, _user):
        return _family()

    async def nipt_callset(_context):
        return ["nipt"]

    async def no_sites(_context, *, scope, limit, source):
        return []

    async def manifest(_session, context, *, analysis):
        return {"assembly": "GRCh38", "modules": []}

    async def no_drift(_session, context, *, small_reviews, structural_reviews):
        nothing = {"checked": 0, "drifted_count": 0, "drifted": []}
        return {**nothing, "structural": dict(nothing)}

    def reported(_reviews):
        return built(list[SnapshotReportedVariant], [reported_variant("7-100-A-G")])

    def nothing_reported(_reviews):
        return []

    async def sequencing_qc(_session, _context, _scope=None):
        return {"analyses": {}, "unavailable": None}

    async def complete(_session, _family_uuid, _scope):
        return None

    async def unfinished(_session, _family_uuid, _scope):
        return {}

    patch_nipt_attr(monkeypatch, "build_family_metadata_context", context)
    for module in (sample_integrity_service, rss):
        monkeypatch.setattr(module, "build_family_metadata_context", context)
    monkeypatch.setattr(sample_integrity_service, "get_family_record", family)
    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", nipt_callset)
    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", no_sites)
    monkeypatch.setattr(rss, "family_purpose", a_patients_family)
    monkeypatch.setattr(rss, "analysis_request", the_labs_request)
    monkeypatch.setattr(rss, "analysis_annotation_manifest", manifest)
    monkeypatch.setattr(rss, "classification_drift", no_drift)
    monkeypatch.setattr(rss, "reported_variants", reported)
    monkeypatch.setattr(rss, "reported_structural_variants", nothing_reported)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", sequencing_qc)
    monkeypatch.setattr(rss, "import_incomplete_state", complete)
    monkeypatch.setattr(rss, "import_unfinished_state", unfinished)

    async def holds_monogenic_nipt(_session, _family_uuid):
        return {"analyses": ["monogenic_nipt"]}

    monkeypatch.setattr(rss, "_family_metadata", holds_monogenic_nipt)
    async def as_imported(_session, _family_uuid):
        return []

    monkeypatch.setattr(signout_import_state, "package_source_changes_state", as_imported)
    # Every other section as a family with nothing to freeze holds it.
    empty = built(RecordSections, record_sections())
    for name, key in (
        ("variant_descriptions", "variant_descriptions"),
        ("_gene_panels", "gene_panels"),
        ("reference_data", "reference_data"),
        ("repeat_expansion_calls", "repeat_expansions"),
        ("paraphase_results", "paraphase"),
        ("coverage_tracks", "coverage_tracks"),
        ("gene_coverage_record", "gene_coverage"),
    ):

        async def section(*_args, _value=getattr(empty, key), **_kwargs):
            return copy.deepcopy(_value)

        monkeypatch.setattr(srs, name, section)

    async def no_pgt_section(*_args, **_kwargs):  # pragma: no cover - must not be read
        raise AssertionError("the fetus, read as an embryo, is no PGT embryo")

    # The fetus is an embryo member (_sample_rows), yet its record holds no PGT section.
    monkeypatch.setattr(srs, "pgt_embryo_results", no_pgt_section)


@pytest.mark.asyncio
async def test_a_sign_out_reads_one_nipt_analysis_for_its_sample_qc_and_its_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The lab takes one of the father's transmitted alleles (1-1000-A-G) off the artifact
    # list while the sign-out runs. Computed once, the Sample QC frozen in the record, which
    # the sign-out gates on, and the record's NIPT section read the same list and say the
    # same: run twice, the second read had the allele back and counted it.
    _wire(monkeypatch)
    _wire_sign_out(monkeypatch)
    list_reads: list[str] = []

    async def curated_meanwhile(_session, *, assembly_id, assay_key):
        list_reads.append(assay_key)
        return {"1-1000-A-G": 10} if len(list_reads) == 1 else {}

    analyses: list[str] = []
    analyse = nipt_service._analyse_family_sites

    def counted(records, trio, qc, inputs, artifact_lookup, **kwargs):
        analyses.append(trio.father_sample_id)
        return analyse(records, trio, qc, inputs, artifact_lookup, **kwargs)

    patch_nipt_attr(monkeypatch, "load_nipt_artifacts", curated_meanwhile)
    patch_nipt_attr(monkeypatch, "_analyse_family_sites", counted)

    snapshot = json_of(await rss.build_report_snapshot(_SignOutSession(), family_id="NIPTFAM1", user=None))  # type: ignore[arg-type]

    # One read of the list, one analysis of the family's callset.
    assert (list_reads, analyses) == (["panel-v2"], [FATHER])
    qc, section = snapshot["sample_qc"], snapshot["nipt"]
    assert qc["application"] == "nipt" and "NIPT cfDNA analysis could not run." not in qc["notes"]
    # The fetus is an embryo member without haplotype blocks: no PGT section.
    assert snapshot["pgt_analysis"] is None
    paternity = section["checks"]["paternity"]
    counts = ("hom_alt_transmitted", "hom_alt_not_transmitted", "het_transmitted", "het_not_transmitted")
    assert qc["paternity_check"] == {
        "father": FATHER,
        **{key: paternity[key] for key in (*counts, "status", "message")},
    }
    # The allele the list held when the analysis read it is left out of both.
    assert (paternity["het_transmitted"], section["inputs"]["artifact_list"]["entries"]) == (59, 1)
    fetal_sex = section["checks"]["fetal_sex"]
    assert (
        qc["fetal_sex_check"]["inferred_sex"],
        qc["fetal_sex_check"]["x_transmitted"],
        qc["fetal_sex_check"]["x_not_transmitted"],
        qc["fetal_sex_check"]["informative_sites"],
    ) == (
        fetal_sex["paternal_x"],
        fetal_sex["x_transmitted"],
        fetal_sex["x_not_transmitted"],
        fetal_sex["informative_sites"],
    )
    category_counts = {int(category): count for category, count in section["category_counts"].items()}
    assert qc["category_qc_check"] == dataclasses.asdict(evaluate_nipt_category_qc(category_counts))


@pytest.mark.asyncio
async def test_a_nipt_analysis_that_failed_in_a_sign_out_is_read_as_failed_by_its_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Sample QC could not run the analysis: the record's NIPT section does not run it
    # again and report what the Sample QC, which the sign-out gates on, could not read.
    _wire(monkeypatch)
    _wire_sign_out(monkeypatch)
    loads: list[str] = []

    async def unreadable(_context, _filters, *, limit=None, **_kwargs):
        loads.append("records")
        raise RuntimeError("ClickHouse is not answering")

    patch_nipt_attr(monkeypatch, "_fetch_small_variant_rows", unreadable)

    snapshot = json_of(await rss.build_report_snapshot(_SignOutSession(), family_id="NIPTFAM1", user=None))  # type: ignore[arg-type]

    assert loads == ["records"]
    assert "NIPT cfDNA analysis could not run." in snapshot["sample_qc"]["notes"]
    assert snapshot["sample_qc"]["paternity_check"] is None
    assert snapshot["nipt"] == {"unavailable": "The NIPT results could not be read."}


class _PostgresSignOutSession(_SignOutSession):
    """The sign-out's session as Postgres runs its transaction: a statement that fails aborts
    it, and every later statement fails until it is rolled back, whole or to a savepoint. The
    NIPT artifact list cannot be read (its table refuses the read)."""

    def __init__(self) -> None:
        super().__init__()
        self.aborted = False

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = str(statement)
        if self.aborted:
            raise DBAPIError(sql, params, Exception("current transaction is aborted"))
        if "nipt_artifact_variants" in sql:
            self.aborted = True
            raise ProgrammingError(sql, params, Exception("permission denied for table"))
        return await super().execute(statement, params)

    @asynccontextmanager
    async def _savepoint(self):
        aborted = self.aborted
        try:
            yield
        except BaseException:
            self.aborted = aborted  # ROLLBACK TO SAVEPOINT
            raise
        if self.aborted:  # RELEASE SAVEPOINT fails in an aborted transaction
            raise DBAPIError("RELEASE SAVEPOINT", None, Exception("current transaction is aborted"))


@pytest.mark.asyncio
async def test_a_database_error_in_the_sample_qc_nipt_step_leaves_the_sign_out_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The Sample QC's NIPT analysis reads the artifact list from Postgres, outside a savepoint:
    # a database error there aborted the sign-out's transaction, and its next statement failed
    # the sign-out. In a savepoint of its own, the error reads like the analysis's
    # other failures: the Sample QC's fixed note, a NIPT check the gate lists as one that could
    # not run, and the record's NIPT section frozen as unavailable.
    from backend.app.services import nipt_artifact_pg

    _wire(monkeypatch)
    _wire_sign_out(monkeypatch)
    # The list read as the analysis reads it: by its own query.
    patch_nipt_attr(monkeypatch, "load_nipt_artifacts", nipt_artifact_pg.load_nipt_artifacts)
    reads_after_the_qc: list[str] = []

    async def sequencing_qc(_session, _context, _scope=None):
        # The sign-out's next statement, in the same transaction.
        await session.execute("SELECT 1")
        reads_after_the_qc.append("sequencing_qc")
        return {"analyses": {}, "unavailable": None}

    monkeypatch.setattr(rss, "_canonical_sequencing_qc", sequencing_qc)
    session = _PostgresSignOutSession()

    snapshot = json_of(await rss.build_report_snapshot(session, family_id="NIPTFAM1", user=None))  # type: ignore[arg-type]

    assert reads_after_the_qc == ["sequencing_qc"] and session.aborted is False
    qc = snapshot["sample_qc"]
    assert qc["notes"] == ["NIPT cfDNA analysis could not run."]
    assert (qc["paternity_check"], qc["fetal_sex_check"], qc["category_qc_check"]) == (None, None, None)
    assert "permission denied" not in json.dumps(snapshot)
    from backend.app.services import signout_gate_messages

    assert signout_gate_messages._unverifiable_swap_checks(built(SnapshotSampleQc, qc)) == [
        "NIPT sample integrity could not be assessed — the trio could not be resolved or the cfDNA "
        "analysis did not run (no paternity or maternal-lineage check)."
    ]
    # The record's section reads the analysis that failed, and is frozen as unavailable.
    assert snapshot["nipt"] == {"unavailable": "The NIPT results could not be read."}
