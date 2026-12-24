"""What the signed analysis record freezes of what the analysis looked at.

Each section of ``signed_record_sections``: the reference-data releases, the delivered package
and its corrections, and in a PGT family only the PGT analysis the family page shows; a section
that cannot be read frozen as an explicit marker, which ``snapshot_gaps`` names. The reported
variants' descriptions are in ``test_signed_record_variants.py``, the repeat calls and the
Paraphase results in ``test_signed_record_findings.py``.
"""

from __future__ import annotations

import asyncio
import types
from datetime import datetime, timezone
from typing import Any

import pytest

from backend.app.schemas.pregnancy import PregnancyOut
from backend.app.schemas import (
    FamilyParaphaseTableOut,
    FamilyRepeatExpansionTableOut,
    PgtAnalysisOut,
    PgtDiseaseHaplotypeOut,
    PgtEmbryoOut,
    PgtEmbryoQcOut,
    PgtInputsOut,
    PgtRegionOfInterestOut,
    PgtRulesOut,
    VariantPage,
)
from backend.app.schemas.couple_screen import CoupleScreenOut
from backend.app.schemas.pgt import (
    PgtCombinedCallOut,
    PgtCopyNumberOut,
    PgtEmbryoCopyNumberOut,
    PgtIndicationOut,
)
from backend.app.schemas.signed_record import ReportSnapshotBody, Unavailable
from backend.app.schemas.signed_record_known_pathogenic import SnapshotKnownPathogenic
from backend.app.schemas.signed_record_nipt import SnapshotCnipt, SnapshotNipt
from backend.app.schemas.signed_record_searches import SnapshotMarkedSearches
from backend.app.services import report_signout_service as rss
from backend.app.services import signed_record_findings as srf
from backend.app.services import signed_record_sections as srs
from backend.app.services import signed_record_variants as srv
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.family_people import FamilyPeople
from backend.app.services.haplotype_view_service import HaplotypeBlocksState
from backend.app.services.pgt_copy_number import UNAVAILABLE as COPY_NUMBER_UNAVAILABLE
from backend.app.services.pgt_embryo_qc import QC_THRESHOLDS, embryo_qc_verdict
from backend.app.services.signout_scope import WHOLE_FAMILY, SignoutScope
from backend.tests._query_results import FragmentSession as _Session
from backend.tests._repeat_fakes import SIGNED_CATALOGUE_ROWS, htt_family_table
from backend.tests._signed_record_fixture import (
    NO_SMALL_VARIANTS_TO_CHECK,
    NOTHING_REPORTED,
    SNAPSHOT_BODY,
    PREGNANCY,
    built,
    cnipt_section,
    couple_section,
    freeze_sections_read_elsewhere,
    json_of,
    nipt_section,
    quiet_body,
)


@pytest.fixture(autouse=True)
def _sections_read_elsewhere(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gene coverage's own reads are in e2e/test_e2e_gene_coverage.py, the mitochondrial
    section's in test_signed_record_mito.py, and those of the check for ClinVar pathogenic variants
    in test_signed_record_known_pathogenic.py."""
    freeze_sections_read_elsewhere(monkeypatch)


def _context() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM1",
        assembly_id="22222222-2222-2222-2222-222222222222",
        assembly_name="GRCh38",
        sample_rows=[],
        # The members section reads none of these fakes' rows (test_signed_record_members.py).
        people=FamilyPeople(),
        scope=AnalysisScope(),
    )


# --- Reference data --------------------------------------------------------------


def test_the_gene_reference_names_the_release_each_source_answered_with() -> None:
    session = _Session(
        {
            "FROM gene_info": [
                {"hgnc_symbol": "BRCA2", "source": "hgnc", "status": "success", "release": "2026-09-01", "checksum": "aa"},
                {"hgnc_symbol": "GENE_PATH", "source": "hgnc", "status": "success", "release": "2026-09-01", "checksum": "aa"},
                {"hgnc_symbol": "BRCA2", "source": "dbnsfp_gene", "status": "success", "release": "dbNSFP 5.4", "checksum": "bb"},
                # A partial refresh: this gene was answered by another ClinGen file.
                {"hgnc_symbol": "GENE_PATH", "source": "clingen", "status": "missing", "release": "2026-08-30", "checksum": "cc"},
                {"hgnc_symbol": "BRCA2", "source": "clingen", "status": "success", "release": "2026-09-30", "checksum": "dd"},
            ]
        }
    )
    out = json_of(asyncio.run(
        srs.gene_reference_releases(session, "asm", ["GENE_PATH", "BRCA2", "NOT_LOADED"])
    ))
    assert out["genes"] == ["BRCA2", "GENE_PATH", "NOT_LOADED"]
    assert out["not_in_reference"] == ["NOT_LOADED"]
    assert out["sources"] == [
        {"source": "clingen", "status": "missing", "release": "2026-08-30", "checksum": "cc", "genes": ["GENE_PATH"]},
        {"source": "clingen", "status": "success", "release": "2026-09-30", "checksum": "dd", "genes": ["BRCA2"]},
        {"source": "dbnsfp_gene", "status": "success", "release": "dbNSFP 5.4", "checksum": "bb", "genes": ["BRCA2"]},
        {"source": "hgnc", "status": "success", "release": "2026-09-01", "checksum": "aa", "genes": ["BRCA2", "GENE_PATH"]},
    ]
    sql, params = session.executed[0]
    assert params == {"assembly_id": "asm", "symbols": ["BRCA2", "GENE_PATH", "NOT_LOADED"]}
    # Bound as one array, never spliced into the statement.
    assert "ANY(CAST(:symbols AS text[]))" in sql


def test_no_reported_gene_reads_no_gene_reference() -> None:
    session = _Session()
    out = json_of(asyncio.run(srs.gene_reference_releases(session, "asm", [])))
    assert out == {"genes": [], "sources": [], "not_in_reference": []}
    assert session.executed == []


def test_the_cnv_knowledgebase_is_named_by_its_latest_load() -> None:
    loaded = datetime(2026, 10, 1, 9, 0, tzinfo=timezone.utc)
    session = _Session(
        {
            "FROM reference_dataset_imports": [
                {
                    "source": "clinical-cnv-kb",
                    "source_version": "not stated",
                    "source_release_date": None,
                    "source_url": None,
                    "performed_at": loaded,
                    "inserted": 1234,
                }
            ]
        }
    )
    assert json_of(asyncio.run(srs.clinical_cnv_release(session, "asm"))) == {
        "source": "clinical-cnv-kb",
        "release": "not stated",
        "release_date": None,
        "source_url": None,
        "loaded_at": loaded.isoformat(),
        "records": 1234,
    }
    assert "dataset_type = 'clinical_cnvs'" in session.executed[0][0]
    # None loaded: said as none, not as an empty release.
    assert json_of(asyncio.run(srs.clinical_cnv_release(_Session(), "asm"))) is None


# --- The sections together, and what could not be read ------------------------------


def test_a_section_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(*args, **kwargs):
        raise RuntimeError("SELECT ... WHERE family = 'secret'")

    async def _table(session, *, context):
        return htt_family_table()

    monkeypatch.setattr(srf, "get_family_repeat_expansion_table_response", _table)
    monkeypatch.setattr(srf, "get_family_paraphase_table_response", _fails)
    monkeypatch.setattr(srv, "get_family_small_variants_page", _fails)
    session = _Session({"FROM repeat_loci": SIGNED_CATALOGUE_ROWS})
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            session,
            context=_context(),
            qc_report=NOTHING_REPORTED["qc_report"],
            reported_ids=["1-2000-C-T"],
            structural_ids=[],
            pathogenic_small={},
            pathogenic_structural={},
            small_reviews=[],
            structural_reviews=[],
            carrier_screen=False,
        )
    ))

    # Every section but another application's: this family has no embryo (the PGT section
    # is a PGT family's alone) and is no NIPT family.
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}
    assert sections[srs.PGT_ANALYSIS.key] is None
    assert sections[srs.NIPT_RESULTS.key] is None
    assert sections[srs.KNOWN_PATHOGENIC.key] == NO_SMALL_VARIANTS_TO_CHECK
    # A fixed sentence, never the error's text, which may quote what it read.
    assert sections["variant_descriptions"] == {"unavailable": srs.VARIANT_DESCRIPTIONS.unavailable}
    assert sections["paraphase"] == {"unavailable": srs.PARAPHASE.unavailable}
    assert "secret" not in str(sections)
    # The others are read all the same, each in a savepoint of its own.
    assert sections["repeat_expansions"]["loci"][0]["locus_id"] == "HD_HTT"
    assert sections["gene_panels"] == {"applied": []}
    # One per section and per part of the reference data (gene reference, clinical CNVs, ClinVar).
    assert session.savepoints == 18
    # The reference data names no gene when no variant could be described.
    assert sections["reference_data"]["gene_reference"]["genes"] == []

    gaps = rss.snapshot_gaps(_record(**sections, modules=[]))
    assert gaps == [
        {"section": "variant_descriptions", "item": "Variant descriptions", "reason": srs.VARIANT_DESCRIPTIONS.unavailable},
        {"section": "paraphase", "item": "Paraphase results", "reason": srs.PARAPHASE.unavailable},
    ]


def test_second_hits_that_could_not_be_read_are_a_gap_not_no_pair(monkeypatch) -> None:
    async def _fails(_session, _context, *, reported_ids, structural_ids):
        raise RuntimeError(f"{reported_ids} {structural_ids}")

    monkeypatch.setattr(srs, "second_hits", _fails)
    sections = _sections_of(_Session(), monkeypatch, reported=["1-2000-C-T"])
    assert sections["second_hits"] == {"unavailable": srs.SECOND_HITS.unavailable}
    assert rss.snapshot_gaps(_record(**sections, modules=[])) == [
        {"section": "second_hits", "item": "Second hits", "reason": srs.SECOND_HITS.unavailable}
    ]


def test_a_reference_data_part_that_cannot_be_read_is_named_on_its_own() -> None:
    snapshot = _record(
        reference_data={
            "gene_reference": {"unavailable": srs.REFERENCE_DATA_PARTS["gene_reference"][1]},
            "clinical_cnvs": None,
            "clinvar_coga": None,
        }
    )
    assert srs.record_section_gaps(snapshot) == [
        {
            "section": "reference_data.gene_reference",
            "item": "Gene reference",
            "reason": "The gene reference's releases could not be read.",
        }
    ]


def test_svs_that_could_not_be_read_for_a_second_hit_are_named() -> None:
    known = SNAPSHOT_BODY["known_pathogenic"]
    unread = {"second_hit": {"variants": [], "structural_variants_read": False}}
    assert srs.record_section_gaps(_record(known_pathogenic=known)) == []
    section = {**known, "variants": [{**known["variants"][0], **unread}]}
    assert [gap["section"] for gap in srs.record_section_gaps(_record(known_pathogenic=section))] == [
        "known_pathogenic.second_hit"
    ]


def test_what_a_section_cannot_use_is_left_out_not_guessed() -> None:
    # A gene-reference row for a gene not looked up is not counted; no assembly, no
    # knowledgebase.
    session = _Session(
        {"FROM gene_info": [{"hgnc_symbol": "OTHER", "source": "hgnc", "status": "success", "release": "r", "checksum": "c"}]}
    )
    out = json_of(asyncio.run(srs.gene_reference_releases(session, "asm", ["GENE_PATH"])))
    assert out["sources"] == [] and out["not_in_reference"] == ["GENE_PATH"]
    assert json_of(asyncio.run(srs.clinical_cnv_release(_Session(), None))) is None


# --- The NIPT results: a monogenic NIPT family's section ------------------------------


def _nipt_family_session(analysis_type: str | None = "monogenic_nipt") -> _Session:
    return _Session({"FROM families": [{"metadata": {"analyses": [analysis_type]} if analysis_type else {}}]})


def _record(**sections: Any) -> ReportSnapshotBody:
    """A record that holds ``sections``, every other part quiet."""
    return built(ReportSnapshotBody, quiet_body(**sections))


def _sections_of(
    session: _Session, monkeypatch, *, context: Any = None, **reported: Any
) -> dict[str, Any]:
    async def _no_page(*args, **kwargs):
        return VariantPage(total=0, variants=[])

    async def _repeats(session, *, context):
        return FamilyRepeatExpansionTableOut(loci=[])

    async def _paraphase(session, *, context):
        return FamilyParaphaseTableOut(genes=[])

    monkeypatch.setattr(srv, "get_family_small_variants_page", _no_page)
    monkeypatch.setattr(srf, "get_family_repeat_expansion_table_response", _repeats)
    monkeypatch.setattr(srf, "get_family_paraphase_table_response", _paraphase)
    return json_of(asyncio.run(
        srs.build_record_sections(
            session,
            context=context if context is not None else _context(),
            qc_report=NOTHING_REPORTED["qc_report"],
            reported_ids=reported.get("reported", []),
            structural_ids=[],
            pathogenic_small={},
            pathogenic_structural={},
            small_reviews=[],
            structural_reviews=[],
            carrier_screen=False,
        )
    ))


def test_a_nipt_family_holds_its_nipt_results_read_for_its_reported_variants(monkeypatch) -> None:
    asked: list[dict[str, Any]] = []

    async def _nipt(session, context, *, reported_ids, shared_nipt=None):
        asked.append({"family": context.family_id, "reported": list(reported_ids)})
        return built(SnapshotNipt, nipt_section())

    monkeypatch.setattr(srs, "nipt_results", _nipt)
    session = _nipt_family_session()
    sections = _sections_of(session, monkeypatch, reported=["1-1001-A-G"])

    # Every section without an application, and the NIPT one: this family has no embryo.
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}
    assert sections["pgt_analysis"] is None and sections["cnipt"] is None
    assert sections["nipt"] == nipt_section()
    assert asked == [{"family": "FAM1", "reported": ["1-1001-A-G"]}]
    # In a savepoint of its own, as every section: one more than for a family without one.
    assert session.savepoints == 18
    # Whether it is a NIPT family is read from its metadata, bound, never spliced in.
    [(sql, params)] = [
        (sql, params) for sql, params in session.executed if "FROM families" in sql and "package_import" not in sql
    ]
    assert "SELECT metadata" in sql and params == {"family_uuid": _context().family_uuid}


@pytest.mark.parametrize("analysis_type", [None, "", "long_read_wgs", "MONOGENIC_NIPT"])
def test_a_family_that_is_no_nipt_family_holds_no_nipt_key(monkeypatch, analysis_type) -> None:
    async def _must_not_read(*args, **kwargs):
        raise AssertionError("no NIPT family, no NIPT analysis")

    monkeypatch.setattr(srs, "nipt_results", _must_not_read)
    sections = _sections_of(_nipt_family_session(analysis_type), monkeypatch)
    assert sections["nipt"] is None
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}


def test_nipt_results_that_cannot_be_read_are_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(session, context, *, reported_ids, shared_nipt=None):
        raise RuntimeError("SELECT ... WHERE sample = 'CFDNA_SECRET'")

    monkeypatch.setattr(srs, "nipt_results", _fails)
    sections = _sections_of(_nipt_family_session(), monkeypatch)
    assert sections["nipt"] == {"unavailable": "The NIPT results could not be read."}
    assert "CFDNA_SECRET" not in str(sections)
    assert srs.record_section_gaps(_record(**sections)) == [
        {"section": "nipt", "item": "NIPT results", "reason": "The NIPT results could not be read."}
    ]


def _pgt_context(*roles: str) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        **{
            **vars(_context()),
            "sample_rows": [{"sample_id": f"S{index}", "role": role} for index, role in enumerate(roles)],
        }
    )


def _analysis() -> PgtAnalysisOut:
    # Twelve informative sites, one a Mendelian error, four markers on the father's side, all
    # right of the ROI.
    qc = PgtEmbryoQcOut(
        informative_sites=12,
        mendel_errors=1,
        mendel_rate=1 / 12,
        paternal_markers=4,
        maternal_markers=5,
        paternal_markers_right=4,
        maternal_markers_left=2,
        maternal_markers_right=3,
    )
    return PgtAnalysisOut(
        indications=[
            PgtIndicationOut(
                position=1,
                label="GENE1",
                region_of_interest=PgtRegionOfInterestOut(
                    query="GENE1", label="GENE1", source="gene", chrom="7", start=10, end=20
                ),
                inheritance_model="AD",
                disease_haplotype_resolved=True,
                disease_haplotypes=[PgtDiseaseHaplotypeOut(origin="paternal", homolog="1", kind="dominant")],
                embryos=[
                    PgtEmbryoOut(
                        sample="E1",
                        sex="female",
                        call="affected_or_at_risk",
                        recombinations=[15],
                        qc=qc,
                        qc_verdict=embryo_qc_verdict(qc, ("paternal",)),
                    )
                ],
            )
        ],
        combined=[PgtCombinedCallOut(sample="E1", sex="female", call="affected_or_at_risk", indications=[1])],
        copy_number=PgtCopyNumberOut(
            longer_than=10_000_000,
            embryos=[PgtEmbryoCopyNumberOut(sample="E1", callers=[], changes=[], shorter_calls=0)],
        ),
        pipeline_reading=None,
        inputs=PgtInputsOut(),
        rules=PgtRulesOut(
            window_flank=1_000_000,
            recombination_flank=250_000,
            phase_switch_uncertainty=2_000_000,
            qc_thresholds=QC_THRESHOLDS,
        ),
    )


def _stub_other_sections(monkeypatch) -> None:
    async def _empty_table(session, *, context):
        return FamilyRepeatExpansionTableOut(loci=[])

    async def _no_paraphase(session, *, context):
        return FamilyParaphaseTableOut(genes=[])

    monkeypatch.setattr(srf, "get_family_repeat_expansion_table_response", _empty_table)
    monkeypatch.setattr(srf, "get_family_paraphase_table_response", _no_paraphase)


def _patch_pgt_analysis(monkeypatch, analysis_of, *, relatives_unread: bool = False) -> None:
    async def _state(context):
        return HaplotypeBlocksState(version="v1", relatives_unread=relatives_unread)

    monkeypatch.setattr(srs, "haplotype_blocks_state", _state)
    monkeypatch.setattr(srs, "family_pgt_analysis", analysis_of)


def test_a_pgt_familys_record_freezes_the_analysis_the_family_page_shows(monkeypatch) -> None:
    asked: list[Any] = []

    async def _analysis_of(session, context):
        asked.append(context)
        return _analysis()

    _stub_other_sections(monkeypatch)
    _patch_pgt_analysis(monkeypatch, _analysis_of)
    session = _Session()
    context = _pgt_context("father", "mother", "embryo")
    sections = json_of(asyncio.run(
        srs.build_record_sections(session, context=context, **NOTHING_REPORTED)
    ))

    # The object the family page reads from GET /families/{id}/pgt-analysis, as JSON.
    assert sections["pgt_analysis"] == _analysis().model_dump(mode="json")
    assert asked == [context]
    # Each embryo's QC verdict is frozen with its results, and the thresholds it was made
    # against with the analysis's rules.
    [indication] = sections["pgt_analysis"]["indications"]
    [embryo] = indication["embryos"]
    assert embryo["qc_verdict"] == {
        "status": "warning",
        "sides": ["paternal"],
        "findings": [
            {"measure": "informative_sites", "value": 12, "threshold": 50, "flank": None},
            {"measure": "mendel_rate", "value": 1 / 12, "threshold": 0.02, "flank": None},
            {"measure": "paternal_markers", "value": 0, "threshold": 6, "flank": "left"},
            {"measure": "paternal_markers", "value": 4, "threshold": 6, "flank": "right"},
        ],
    }
    assert sections["pgt_analysis"]["rules"]["qc_thresholds"] == {
        "min_informative_sites": 50,
        "max_mendel_rate": 0.02,
        "min_markers_per_flank": 6,
        "max_marker_discordance": 0.1,
        "min_discordance_markers": 20,
    }
    # Every section without an application, and the PGT one: this family is no NIPT family.
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}
    assert sections["nipt"] is None and sections["cnipt"] is None
    # In a savepoint of its own, like every section.
    assert session.savepoints == 18


def test_a_family_without_an_embryo_holds_no_pgt_section(monkeypatch) -> None:
    async def _never(session, context):  # pragma: no cover - must not be read
        raise AssertionError("a family without an embryo has no PGT analysis")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "family_pgt_analysis", _never)
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            _Session(), context=_pgt_context("father", "mother", "proband"), **NOTHING_REPORTED
        )
    ))
    assert sections["pgt_analysis"] is None


def _nipt_family_with_a_fetus() -> types.SimpleNamespace:
    # The NIPT import reads a fetus whose sex is unknown and whose status is unknown or
    # unaffected as an embryo (family_package_manifest._is_ped_embryo), and the NIPT trio
    # takes that embryo for the fetus (nipt.resolve_nipt_trio_from_members). The fetus has no
    # sequencing column: no data of its own.
    return types.SimpleNamespace(
        **{
            **vars(_context()),
            "sample_rows": [
                {"sample_id": "FATHER1", "role": "father", "sample_metadata": {}},
                {"sample_id": "CFDNA1", "role": "mother", "sample_metadata": {"assays": ["nipt_cfdna"]}},
                {"sample_id": "FETUS1", "role": "embryo", "sample_metadata": None},
            ],
            "sample_name_to_uuid": {"FATHER1": "u-father", "CFDNA1": "u-cfdna", "FETUS1": "u-fetus"},
        }
    )


# The lookup of the members' stored haplotype blocks (bed_service.haplotype_source_rows); the
# coverage tracks read the same table for other track types.
_HAPLOTYPE_SOURCES = "track_type = 'haplotype'"


def _haplotype_source(sample: str) -> dict[str, Any]:
    return {
        "sample": sample,
        "source": "phased_vcf",
        "filename": f"{sample}.haplotypes.bed",
        "row_count": 12,
        "uploaded_at": None,
        "pedigree_basis": None,
    }


def test_a_nipt_familys_fetus_read_as_an_embryo_brings_no_pgt_section(monkeypatch) -> None:
    # The record held the PGT analysis of the fetus, a section of another application.
    async def _nipt(session, context, *, reported_ids, shared_nipt=None):
        return built(SnapshotNipt, nipt_section())

    async def _never(session, context):  # pragma: no cover - must not be read
        raise AssertionError("a NIPT fetus without haplotype blocks of its own is no PGT embryo")

    monkeypatch.setattr(srs, "nipt_results", _nipt)
    monkeypatch.setattr(srs, "family_pgt_analysis", _never)
    # The father's blocks are no input of an embryo call: the fetus has none of its own.
    session = _Session(
        {
            "FROM families": [{"metadata": {"analyses": ["monogenic_nipt"]}}],
            _HAPLOTYPE_SOURCES: [_haplotype_source("FATHER1")],
        }
    )
    sections = _sections_of(session, monkeypatch, context=_nipt_family_with_a_fetus())

    assert sections["pgt_analysis"] is None
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}
    assert sections["pgt_analysis"] is None and sections["cnipt"] is None
    assert sections["nipt"] == nipt_section()
    # The embryo's blocks are looked up for the family, bound, never spliced in.
    [(sql, params)] = [
        (sql, params) for sql, params in session.executed if _HAPLOTYPE_SOURCES in sql
    ]
    assert "sample_interval_track_sources" in sql and params == {"family_uuid": _context().family_uuid}


def test_a_nipt_family_whose_embryo_has_haplotype_blocks_keeps_the_pgt_section(monkeypatch) -> None:
    # Haplotype blocks of the embryo's own are what an embryo call reads: a family with them
    # is called on the family page, and its record holds the calls, whatever its analysis type.
    async def _nipt(session, context, *, reported_ids, shared_nipt=None):
        return built(SnapshotNipt, nipt_section())

    async def _analysis_of(session, context):
        return _analysis()

    monkeypatch.setattr(srs, "nipt_results", _nipt)
    _patch_pgt_analysis(monkeypatch, _analysis_of)
    session = _Session(
        {
            "FROM families": [{"metadata": {"analyses": ["monogenic_nipt"]}}],
            _HAPLOTYPE_SOURCES: [_haplotype_source("FETUS1")],
        }
    )
    sections = _sections_of(session, monkeypatch, context=_nipt_family_with_a_fetus())

    assert sections["pgt_analysis"] == _analysis().model_dump(mode="json")
    assert "nipt" in sections


def test_a_pgt_familys_section_does_not_wait_on_its_embryos_blocks(monkeypatch) -> None:
    # A family that is no NIPT family holds the section for any embryo: its blocks
    # are not looked up for it (the section says what the calls rest on).
    async def _analysis_of(session, context):
        return _analysis()

    _patch_pgt_analysis(monkeypatch, _analysis_of)
    session = _Session({"FROM families": [{"metadata": {}}]})
    sections = _sections_of(session, monkeypatch, context=_pgt_context("father", "mother", "embryo"))

    assert sections["pgt_analysis"] == _analysis().model_dump(mode="json")
    assert not [sql for sql, _params in session.executed if _HAPLOTYPE_SOURCES in sql]


def test_a_pgt_analysis_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(session, context):
        raise RuntimeError("SELECT ... WHERE sample = 'E1-secret'")

    _stub_other_sections(monkeypatch)
    _patch_pgt_analysis(monkeypatch, _fails)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_pgt_context("embryo"), **NOTHING_REPORTED)
    ))

    assert sections["pgt_analysis"] == {"unavailable": "The PGT analysis's embryo results could not be read."}
    assert "secret" not in str(sections)
    assert srs.record_section_gaps(_record(**sections)) == [
        {
            "section": "pgt_analysis",
            "item": "PGT embryo results",
            "reason": "The PGT analysis's embryo results could not be read.",
        }
    ]


def test_a_carrier_screen_alone_holds_what_its_couple_carries_together(monkeypatch) -> None:
    asked: list[Any] = []

    async def _couple(_session, context, scope):
        asked.append((context.family_id, scope))
        return built(CoupleScreenOut, couple_section())

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "couple_screen_record", _couple)

    def _sections(carrier_screen: bool) -> dict[str, Any]:
        return json_of(asyncio.run(
            srs.build_record_sections(
                _Session(), context=_context(), **{**NOTHING_REPORTED, "carrier_screen": carrier_screen}
            )
        ))

    assert _sections(False)["carrier_couple"] is None and asked == []
    assert _sections(True)["carrier_couple"] == couple_section()
    # Read in the scope of the analysis signed out.
    assert asked == [("FAM1", srs.WHOLE_FAMILY)]


def test_a_couple_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(_session, _context, _scope):
        raise RuntimeError("SELECT ... WHERE sample = 'WOMAN_SECRET'")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "couple_screen_record", _fails)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_context(), **{**NOTHING_REPORTED, "carrier_screen": True})
    ))
    reason = "The carrier couple could not be read."
    assert sections["carrier_couple"] == {"unavailable": reason}
    assert "SECRET" not in str(sections)
    assert {"section": "carrier_couple", "item": "Carrier couple", "reason": reason} in srs.record_section_gaps(
        _record(**sections)
    )


def test_while_a_relative_is_not_read_yet_the_section_holds_no_embryo_call(monkeypatch) -> None:
    async def _never(session, context):  # pragma: no cover - must not be read
        raise AssertionError("the calls made meanwhile are not the family's result")

    _stub_other_sections(monkeypatch)
    _patch_pgt_analysis(monkeypatch, _never, relatives_unread=True)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_pgt_context("mother", "embryo"), **NOTHING_REPORTED)
    ))

    assert sections["pgt_analysis"] == {
        "unavailable": "A relative's haplotypes are still being read, so an embryo's result may still change."
    }


def test_copy_number_that_cannot_be_read_is_named_beside_the_embryo_calls_it_leaves(monkeypatch) -> None:
    async def _analysis_of(session, context):
        return _analysis().model_copy(update={"copy_number": Unavailable(unavailable=COPY_NUMBER_UNAVAILABLE)})

    _stub_other_sections(monkeypatch)
    _patch_pgt_analysis(monkeypatch, _analysis_of)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_pgt_context("embryo"), **NOTHING_REPORTED)
    ))

    assert sections["pgt_analysis"]["indications"] == _analysis().model_dump(mode="json")["indications"]
    assert srs.record_section_gaps(_record(**sections)) == [
        {
            "section": "pgt_analysis.copy_number",
            "item": "Embryos' gains and losses",
            "reason": "The embryos' copy-number calls could not be read.",
        }
    ]


def test_the_sections_that_belong_to_one_application() -> None:
    assert {section.key: section.application for section in srs.RECORD_SECTIONS if section.application} == {
        "carrier_couple": "couple",
        "pregnancy": "pregnancy",
        "pgt_analysis": "pgt",
        "nipt": "nipt",
        "cnipt": "cnipt",
        "known_pathogenic": "rare_disease",
    }


_RARE_DISEASE_AND_PREGNANCY = frozenset({"long_read_wgs", "pgt", "monogenic_nipt:ZW1", "conventional_nipt:ZW1"})


@pytest.mark.parametrize(
    ("analysis", "embryo", "carrier_screen", "held"),
    [
        (None, False, False, True),
        (None, True, False, False),  # a PGT family
        (None, False, True, False),  # a couple's carrier screen
        ("long_read_wgs", True, False, True),  # the rare-disease analysis of a family that also has a PGT
        ("long_read_wgs", True, True, False),
        ("pgt", True, False, False),
        ("monogenic_nipt:ZW1", True, False, False),
        ("conventional_nipt:ZW1", True, False, False),
    ],
)
def test_a_rare_disease_analysis_alone_is_checked_for_clinvar_pathogenic_variants(
    monkeypatch: pytest.MonkeyPatch, analysis: str | None, embryo: bool, carrier_screen: bool, held: bool
) -> None:
    asked: list[dict[str, Any]] = []

    async def check(_session: Any, _context: Any, **read: Any) -> SnapshotKnownPathogenic:
        asked.append(read)
        return built(SnapshotKnownPathogenic, NO_SMALL_VARIANTS_TO_CHECK)

    async def other(_session: Any, _context: Any, **_read: Any) -> Any:
        raise RuntimeError("not read here")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "known_pathogenic_variants", check)
    for section in ("family_pgt_analysis", "nipt_results", "cnipt_results"):
        monkeypatch.setattr(srs, section, other)
    scope = SignoutScope(analysis=analysis, own={}, held=_RARE_DISEASE_AND_PREGNANCY) if analysis else WHOLE_FAMILY
    reviews = {"small_reviews": [{"variant_id": "1-1-A-G"}], "structural_reviews": [{"variant_id": "DEL-7"}]}
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            _Session(),
            context=_pgt_context(*(["embryo"] if embryo else ["proband"])),  # type: ignore[arg-type]
            **{**NOTHING_REPORTED, **reviews, "carrier_screen": carrier_screen},
            scope=scope,
        )
    ))
    assert sections["known_pathogenic"] == (NO_SMALL_VARIANTS_TO_CHECK if held else None)
    # It is given the marks the record holds, and every review of the analysis.
    assert asked == ([{"searches": SnapshotMarkedSearches(searches=[]), **reviews}] if held else [])


def test_a_check_for_clinvar_pathogenic_variants_that_fails_is_named_and_not_read_as_none(monkeypatch) -> None:
    async def _fails(_session, _context, **_read):
        raise RuntimeError("SELECT ... WHERE sample = 'SECRET'")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "known_pathogenic_variants", _fails)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_pgt_context("proband"), **NOTHING_REPORTED)
    ))
    assert sections["known_pathogenic"] == {"unavailable": srs.KNOWN_PATHOGENIC.unavailable}
    assert {gap["section"] for gap in srs.record_section_gaps(_record(**sections))} == {"known_pathogenic"}


def _cnipt_family() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        **{
            **vars(_context()),
            "sample_rows": [
                {"sample_id": "CFDNA1", "sample_uuid": "u-cfdna", "role": "mother", "sample_metadata": {"ccnv": {"qc": {}, "qc_file": "q.json"}}},
            ],
            "sample_name_to_uuid": {"CFDNA1": "u-cfdna"},
        }
    )


def test_a_family_with_ccnv_output_holds_the_cnipt_section(monkeypatch) -> None:
    async def results(_session, context):
        assert context.family_id == "FAM1"
        return built(SnapshotCnipt, cnipt_section())

    monkeypatch.setattr(srs, "cnipt_results", results)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_cnipt_family(), **NOTHING_REPORTED)
    ))
    assert sections["cnipt"] == cnipt_section()
    assert sections["nipt"] is None and sections["pgt_analysis"] is None


def test_cnipt_results_that_cannot_be_read_are_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def results(_session, _context):
        raise RuntimeError("SELECT ... WHERE sample = 'CFDNA_SECRET'")

    monkeypatch.setattr(srs, "cnipt_results", results)
    session = _Session()
    sections = json_of(asyncio.run(
        srs.build_record_sections(session, context=_cnipt_family(), **NOTHING_REPORTED)
    ))
    assert sections["cnipt"] == {"unavailable": "The conventional NIPT results could not be read."}
    assert "SECRET" not in str(sections)
    assert {"section": "cnipt", "item": "Conventional NIPT results", "reason": "The conventional NIPT results could not be read."} in srs.record_section_gaps(_record(**sections))


def test_each_nipt_of_a_pregnancy_holds_its_own_application_section(monkeypatch) -> None:
    async def results(_session, _context):
        return built(SnapshotCnipt, cnipt_section())

    async def nipt(_session, _context, *, reported_ids, shared_nipt=None):
        return built(SnapshotNipt, nipt_section())

    async def pregnancy(_session, _context, analysis):
        return built(PregnancyOut, {**PREGNANCY, "analysis": analysis})

    monkeypatch.setattr(srs, "cnipt_results", results)
    monkeypatch.setattr(srs, "nipt_results", nipt)
    monkeypatch.setattr(srs, "analysis_pregnancy", pregnancy)
    held = frozenset({"conventional_nipt:ZW1", "monogenic_nipt:ZW2", "short_read_wgs"})
    session = _Session({"FROM families": [{"metadata": {"analyses": sorted(held)}}]})

    def _sections(analysis: str) -> dict[str, Any]:
        return json_of(asyncio.run(
            srs.build_record_sections(
                session,
                context=_cnipt_family(),
                **NOTHING_REPORTED,
                scope=SignoutScope(analysis=analysis, own={}, held=held),
            )
        ))

    conventional, monogenic = _sections("conventional_nipt:ZW1"), _sections("monogenic_nipt:ZW2")
    assert conventional["cnipt"] == cnipt_section() and conventional["nipt"] is None
    assert monogenic["nipt"] == nipt_section() and monogenic["cnipt"] is None
    # Each its own pregnancy; another analysis's record is of none.
    assert conventional["pregnancy"]["analysis"] == "conventional_nipt:ZW1"
    assert monogenic["pregnancy"]["analysis"] == "monogenic_nipt:ZW2"
    assert _sections("short_read_wgs")["pregnancy"] is None


def test_a_pregnancy_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def pregnancy(_session, _context, _analysis):
        raise RuntimeError("SELECT ... WHERE analysis = 'monogenic_nipt:SECRET'")

    monkeypatch.setattr(srs, "analysis_pregnancy", pregnancy)
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            _Session(), context=_context(), **NOTHING_REPORTED, scope=SignoutScope(analysis="monogenic_nipt:ZW1")
        )
    ))
    reason = "What is stated of the pregnancy could not be read."
    assert sections["pregnancy"] == {"unavailable": reason}
    gap = {"section": "pregnancy", "item": "Pregnancy and validated population", "reason": reason}
    assert gap in srs.record_section_gaps(_record(**sections))
    assert "SECRET" not in str(sections)


# --- The delivered package and its corrections --------------------------------------


def test_the_record_names_the_delivered_package_and_every_correction_made_at_intake() -> None:
    delivery = {
        "id": "d1",
        "run_id": "RUN1",
        "marker_sha256": "a" * 64,
        "package_fingerprint": "b" * 64,
        "revision": 2,
        "package_sha256": "c" * 64,
        "corrections": [
            {
                "revision": 2,
                "changes": [{"path": ["members", "PROBAND", "sex"], "kind": "pipeline_used", "before": "male", "after": "female"}],
                "reason": "The request form gives another sex.",
                "by": "superuser",
                "at": "2026-11-10T12:00:00+00:00",
            },
            {
                "revision": 1,
                "changes": [
                    {"path": ["members", "PROBAND", "clinical_status"], "kind": "laboratory", "before": None, "after": "affected"},
                    "not a change",
                ],
                "reason": "From the request form.",
                "by": "superuser",
                "at": "2026-11-10T11:00:00+00:00",
            },
            "not a correction",
        ],
    }
    # A family imported for two analyses, each from a delivery of its own, and a record of a third
    # imported from no delivery.
    records = {
        "monogenic_nipt": {"delivery": delivery},
        "conventional_nipt": {"delivery": {"id": "d0", "corrections": []}},
        "unspecified": {"folder_path": "/imports/F1"},
    }
    session = _Session({"package_imports": [{"package_imports": records}]})

    intake = json_of(asyncio.run(srs.package_intake(session, _context())))  # type: ignore[arg-type]

    conventional = {
        "analysis_type": "conventional_nipt",
        "id": "d0",
        "run_id": None,
        "package_file_sha256": None,
        "package_fingerprint": None,
        "revision": None,
        "package_sha256": None,
        "corrections": [],
    }
    assert intake == {
        "deliveries": [conventional, {
            "analysis_type": "monogenic_nipt",
            "id": "d1",
            "run_id": "RUN1",
            "package_file_sha256": "a" * 64,
            "package_fingerprint": "b" * 64,
            "revision": 2,
            "package_sha256": "c" * 64,
            "corrections": [
                {
                    "revision": 1,
                    "reason": "From the request form.",
                    "by": "superuser",
                    "at": "2026-11-10T11:00:00+00:00",
                    "changes": [
                        {"path": "members.PROBAND.clinical_status", "kind": "laboratory", "before": None, "after": "affected"}
                    ],
                },
                {
                    "revision": 2,
                    "reason": "The request form gives another sex.",
                    "by": "superuser",
                    "at": "2026-11-10T12:00:00+00:00",
                    "changes": [
                        {"path": "members.PROBAND.sex", "kind": "pipeline_used", "before": "male", "after": "female"}
                    ],
                },
            ],
        }]
    }
    assert session.executed[0][1] == {"family_uuid": _context().family_uuid}


def test_a_sign_out_of_one_analysis_holds_its_own_delivery_and_one_of_no_analysis() -> None:
    records = {
        "monogenic_nipt": {"delivery": {"id": "d1", "corrections": []}},
        "conventional_nipt": {"delivery": {"id": "d0", "corrections": []}},
        # A package that named no analysis: every analysis's.
        "unspecified": {"delivery": {"id": "d2", "corrections": []}},
    }
    scope = SignoutScope(
        analysis="conventional_nipt", own={}, held=frozenset({"conventional_nipt", "monogenic_nipt"})
    )
    session = _Session({"package_imports": [{"package_imports": records}]})
    intake = json_of(asyncio.run(srs.package_intake(session, _context(), scope)))  # type: ignore[arg-type]
    assert [(entry["analysis_type"], entry["id"]) for entry in intake["deliveries"]] == [
        ("conventional_nipt", "d0"),
        ("unspecified", "d2"),
    ]


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [{"package_imports": None}],
        [{"package_imports": "null"}],
        [{"package_imports": {"unspecified": {"delivery": None}}}],
    ],
)
def test_a_family_not_imported_from_a_delivery_holds_none(rows: list[dict[str, Any]]) -> None:
    intake = json_of(asyncio.run(srs.package_intake(_Session({"package_imports": rows}), _context())))  # type: ignore[arg-type]
    assert intake == {"deliveries": []}
