"""What the signed analysis record freezes of what the analysis looked at.

Each section of ``signed_record_sections``: the reported variants' descriptions (gene,
transcript, HGVS c. and p., consequence and each sample's genotype; an SV's type, locus,
genes and copy number), the reference-data releases, the repeat-expansion calls and the
Paraphase results with their status and the catalogue behind it, and in a PGT family only
the PGT analysis the family page shows; a section that cannot be read frozen as an explicit
marker, which ``snapshot_gaps`` names.
"""

from __future__ import annotations

import asyncio
import types
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import pytest

from backend.app.schemas import (
    FamilyParaphaseTableOut,
    FamilyRepeatExpansionTableOut,
    GenotypeOut,
    ParaphaseExtraFieldOut,
    ParaphaseGeneResultOut,
    ParaphaseMetricOut,
    ParaphaseSampleResultOut,
    PgtAnalysisOut,
    PgtDiseaseHaplotypeOut,
    PgtEmbryoOut,
    PgtEmbryoQcOut,
    PgtInheritanceModelOut,
    PgtRegionOfInterestOut,
    PgtRulesOut,
    RepeatExpansionRowOut,
    RepeatExpansionSampleCallOut,
    VariantOut,
    VariantPage,
)
from backend.app.schemas.signed_record import ReportSnapshotBody, SnapshotVariantDescriptions, Unavailable
from backend.app.schemas.signed_record_nipt import SnapshotCnipt, SnapshotNipt
from backend.app.services import report_signout_service as rss
from backend.app.services import signed_record_sections as srs
from backend.app.services.pgt_embryo_qc import QC_THRESHOLDS, embryo_qc_verdict
from backend.app.services.signout_scope import WHOLE_FAMILY, SignoutScope
from backend.tests import _paraphase_layouts
from backend.tests._query_results import MappingRows as _Result
from backend.tests._signed_record_fixture import built, cnipt_section, json_of, nipt_section, quiet_body


class _Session:
    """Answers each statement by a fragment of its SQL; counts the savepoints."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.answers = answers or {}
        self.executed: list[tuple[str, Any]] = []
        self.savepoints = 0

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = str(statement)
        self.executed.append((sql, params))
        for fragment, rows in self.answers.items():
            if fragment in sql:
                return _Result(rows)
        return _Result([])

    @asynccontextmanager
    async def _nested(self):
        self.savepoints += 1
        yield

    def begin_nested(self):
        return self._nested()


def _context() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM1",
        assembly_id="22222222-2222-2222-2222-222222222222",
        assembly_name="GRCh38",
        sample_rows=[],
    )


def _small(variant_id: str, *, source: str = "clair3", **fields: Any) -> VariantOut:
    return VariantOut.model_validate(
        {
            "_id": variant_id,
            "chr": "1",
            "start": 2000,
            "end": 2001,
            "length": 1,
            "type": "snv",
            "source": source,
            "ref": "C",
            "alt": "T",
            "gene": "GENE_PATH",
            "gene_id": "ENSG01",
            "transcript_id": "ENST01",
            "hgvsg": "NC_000001.11:g.2000C>T",
            "hgvsc": "c.10C>T",
            "hgvsp": "p.(Arg4Trp)",
            "effect": "missense_variant",
            "impact": "MODERATE",
            "mane_select": True,
            "genotypes": [
                GenotypeOut(sample="PROBAND", gt="0/1", dp=30, ad=[15, 15], af=[0.5]),
                GenotypeOut(sample="MOTHER", gt="0/0", dp=28, gq=60),
            ],
            **fields,
        }
    )


def _overlap(gene: str, *, exons: list[int], introns: list[int], whole: bool) -> dict[str, Any]:
    """One gene an SV overlaps, as the SV list serves it (its gene reference facts left empty)."""
    return {
        "gene": gene,
        "transcript_id": f"ENST_{gene}",
        "mane_select": True,
        "exon_count": 4,
        "exons": exons,
        "introns": introns,
        "whole_transcript": whole,
        "dosage": None,
        "ranked_dosage": "haploinsufficiency",
        "ranked_dosage_score": None,
        "inheritance": [],
        "diseases": [],
        "disease": "none",
        "pli": None,
        "acmg_secondary_finding": {"status": "not_listed"},
    }


# The SV spans GENE_SV whole and lies in an intron of BRCA2; its annotation names BRCA2 and the
# gene beside it, N4BP2L1. The list serves GENE_SV first, as it ranks an exonic gene first.
_SV_GENE_LOCATION: dict[str, Any] = {
    "location": "exonic",
    "genes": [
        _overlap("GENE_SV", exons=[1, 2, 3, 4], introns=[], whole=True),
        _overlap("BRCA2", exons=[], introns=[2], whole=False),
    ],
}


def _sv(
    variant_id: str, *, source: str = "needlr", gene_location: dict[str, Any] | None = _SV_GENE_LOCATION
) -> VariantOut:
    return VariantOut.model_validate(
        {
            "_id": variant_id,
            "chr": "1",
            "start": 7000,
            "end": 12000,
            "length": 5000,
            "type": "DEL",
            "source": source,
            "gene": "BRCA2",
            "gene_symbols": ["BRCA2", "N4BP2L1"],
            "copy_change": "loss",
            "annotation_extra": {"cytoband": "13q13.1"},
            "gene_location": gene_location,
            "genotypes": [
                GenotypeOut(sample="PROBAND", gt="0/1", cn=1, read_support=18, qual=60.0),
                GenotypeOut(sample="FATHER", gt="0/1", cn=1),
            ],
        }
    )


# --- Variant descriptions ---------------------------------------------------------


def test_a_reported_variant_is_described_as_the_variant_list_serves_it(monkeypatch) -> None:
    asked: list[dict[str, Any]] = []

    async def _small_page(session, *, context, page, page_size, review_tags):
        asked.append({"kind": "small", "page_size": page_size, "review_tags": review_tags})
        # A reported variant called in two callsets, and one the review list does not report.
        return VariantPage(
            total=3,
            variants=[_small("1-2000-C-T", source="glimpse2"), _small("1-2000-C-T"), _small("9-9-A-G")],
        )

    async def _sv_page(session, *, context, page, page_size, filters):
        asked.append({"kind": "sv", "page_size": page_size, "review_tags": filters.review_tags})
        return VariantPage(total=1, variants=[_sv("1-7000-12000-DEL---")])

    monkeypatch.setattr(srs, "get_family_small_variants_page", _small_page)
    monkeypatch.setattr(srs, "get_family_structural_variants_page", _sv_page)
    out = json_of(asyncio.run(
        srs.variant_descriptions(
            _Session(),
            _context(),
            small_ids=["1-2000-C-T"],
            structural_ids=["1-7000-12000-DEL---"],
        )
    ))

    # The report's own list: every reported variant, up to the page maximum.
    assert asked == [
        {"kind": "small", "page_size": srs.MAX_VARIANT_PAGE_SIZE, "review_tags": ["report"]},
        {"kind": "sv", "page_size": srs.MAX_VARIANT_PAGE_SIZE, "review_tags": ["report"]},
    ]
    # One entry per callset, in a fixed order; nothing the record does not report.
    assert [(entry["variant_id"], entry["source"]) for entry in out["small"]] == [
        ("1-2000-C-T", "clair3"),
        ("1-2000-C-T", "glimpse2"),
    ]
    first = out["small"][0]
    assert {
        key: first[key]
        for key in ("gene", "transcript", "hgvsg", "hgvsc", "hgvsp", "consequence", "impact", "mane_select")
    } == {
        "gene": "GENE_PATH",
        "transcript": "ENST01",
        "hgvsg": "NC_000001.11:g.2000C>T",
        "hgvsc": "c.10C>T",
        "hgvsp": "p.(Arg4Trp)",
        "consequence": "missense_variant",
        "impact": "MODERATE",
        "mane_select": True,
    }
    assert (first["chrom"], first["start"], first["ref"], first["alt"]) == ("1", 2000, "C", "T")
    # Each sample's genotype as reviewed, samples in order.
    assert first["genotypes"] == [
        {"sample": "MOTHER", "gt": "0/0", "dp": 28, "gq": 60, "ad": None, "af": None},
        {"sample": "PROBAND", "gt": "0/1", "dp": 30, "gq": None, "ad": [15, 15], "af": [0.5]},
    ]
    [sv] = out["structural"]
    assert (sv["sv_type"], sv["chrom"], sv["start"], sv["end"], sv["length"]) == ("DEL", "1", 7000, 12000, 5000)
    assert sv["copy_change"] == "loss"
    # The genes its annotation names, and the genes it overlaps in the order its card ranked them.
    assert sv["annotated_genes"] == ["BRCA2", "N4BP2L1"]
    assert sv["gene_location"] == {
        "location": "exonic",
        "genes": [
            {
                "gene": "GENE_SV",
                "transcript_id": "ENST_GENE_SV",
                "mane_select": True,
                "exon_count": 4,
                "exons": [1, 2, 3, 4],
                "introns": [],
                "whole_transcript": True,
            },
            {
                "gene": "BRCA2",
                "transcript_id": "ENST_BRCA2",
                "mane_select": True,
                "exon_count": 4,
                "exons": [],
                "introns": [2],
                "whole_transcript": False,
            },
        ],
    }
    assert sv["cytoband"] == "13q13.1"
    assert sv["genotypes"] == [
        {"sample": "FATHER", "gt": "0/1", "cn": 1, "read_support": None, "qual": None, "filter": None},
        {"sample": "PROBAND", "gt": "0/1", "cn": 1, "read_support": 18, "qual": 60.0, "filter": None},
    ]
    # The gene reference's releases are frozen for every gene the card read, named or overlapped.
    assert srs.described_genes(built(SnapshotVariantDescriptions, out)) == [
        "BRCA2",
        "GENE_PATH",
        "GENE_SV",
        "N4BP2L1",
    ]


@pytest.mark.parametrize(
    "gene_location",
    [
        # An SV between genes overlaps none, whatever genes its annotation names beside it.
        {"location": "intergenic", "genes": []},
        # On an assembly without transcripts no location is read, which says nothing of the genes.
        None,
    ],
)
def test_an_sv_overlapping_no_gene_freezes_the_genes_its_annotation_names(monkeypatch, gene_location) -> None:
    async def _sv_page(session, *, context, page, page_size, filters):
        return VariantPage(total=1, variants=[_sv("1-7000-12000-DEL---", gene_location=gene_location)])

    monkeypatch.setattr(srs, "get_family_structural_variants_page", _sv_page)
    out = json_of(asyncio.run(
        srs.variant_descriptions(_Session(), _context(), small_ids=[], structural_ids=["1-7000-12000-DEL---"])
    ))

    [sv] = out["structural"]
    assert (sv["gene_location"], sv["annotated_genes"]) == (gene_location, ["BRCA2", "N4BP2L1"])
    assert srs.described_genes(built(SnapshotVariantDescriptions, out)) == ["BRCA2", "N4BP2L1"]


def test_a_family_without_reported_variants_reads_no_variant_list(monkeypatch) -> None:
    async def _must_not_read(*args, **kwargs):
        raise AssertionError("no reported variant, no list to read")

    monkeypatch.setattr(srs, "get_family_small_variants_page", _must_not_read)
    monkeypatch.setattr(srs, "get_family_structural_variants_page", _must_not_read)
    out = json_of(asyncio.run(srs.variant_descriptions(_Session(), _context(), small_ids=[], structural_ids=[])))
    assert out == {"small": [], "structural": []}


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


# --- Repeat expansions and Paraphase ----------------------------------------------


_CATALOGUE_ROWS = [
    {
        "locus_id": "HD_HTT",
        "gene": "HTT",
        "warning_min": 27,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
        "premutation_min": None,
        "source": "STRchive",
    },
    {
        "locus_id": "HTT",
        "gene": "HTT",
        "warning_min": 27,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
        "premutation_min": None,
        "source": None,
    },
]


def _repeat_table() -> FamilyRepeatExpansionTableOut:
    return FamilyRepeatExpansionTableOut(
        loci=[
            RepeatExpansionRowOut(
                locus_id="HD_HTT",
                gene="HTT",
                display_name="HTT",
                disease="Huntington disease",
                inheritance="AD",
                chr="chr4",
                start=3074876,
                end=3074933,
                motif="CAG",
                warning_min=27,
                pathogenic_min=36,
                status="pathogenic",
                calls={
                    "PROBAND": RepeatExpansionSampleCallOut(
                        sample="PROBAND",
                        genotype="0/1",
                        alleles=[
                            {"repeat_count": 18, "trgt_repeat_count": 18, "bp_length": 54, "status": "normal"},
                            {
                                "repeat_count": 40,
                                "trgt_repeat_count": 40,
                                "bp_length": 120,
                                "support_reads": 12,
                                "status": "pathogenic",
                            },
                        ],
                        status="pathogenic",
                    ),
                    "FATHER": RepeatExpansionSampleCallOut(
                        sample="FATHER",
                        genotype="0/0",
                        alleles=[{"repeat_count": 18, "trgt_repeat_count": 18, "bp_length": 54, "status": "normal"}],
                        status="normal",
                    ),
                },
            )
        ]
    )


def test_each_repeat_call_is_frozen_with_its_status_and_the_thresholds_behind_it(monkeypatch) -> None:
    async def _table(session, *, context):
        return _repeat_table()

    monkeypatch.setattr(srs, "get_family_repeat_expansion_table_response", _table)
    out = json_of(asyncio.run(srs.repeat_expansion_calls(_Session({"FROM repeat_loci": _CATALOGUE_ROWS}), _context())))

    [locus] = out["loci"]
    assert (locus["locus_id"], locus["gene"], locus["status"]) == ("HD_HTT", "HTT", "pathogenic")
    assert locus["thresholds"] == {
        "intermediate_min": 27,
        "premutation_min": None,
        "pathogenic_min": 36,
        "benign_min": None,
        "benign_max": None,
        "pathogenic_max": None,
    }
    assert [(call["sample"], call["status"]) for call in locus["calls"]] == [
        ("FATHER", "normal"),
        ("PROBAND", "pathogenic"),
    ]
    # Neither count is near a boundary (repeat_count_units): no warning beside either allele.
    assert locus["calls"][1]["alleles"] == [
        {
            "repeat_count": 18,
            "trgt_repeat_count": 18,
            "bp_length": 54,
            "support_reads": None,
            "interruption_label": None,
            "status": "normal",
            "count_unit_warning": None,
        },
        {
            "repeat_count": 40,
            "trgt_repeat_count": 40,
            "bp_length": 120,
            "support_reads": 12,
            "interruption_label": None,
            "status": "pathogenic",
            "count_unit_warning": None,
        },
    ]
    # No QA record for the locus: no correction.
    assert locus["count_units"] == {
        "count_offset": 0,
        "reason": None,
        "updated_by": None,
        "updated_at": None,
    }
    assert out["count_unit_margin"] == 3
    catalogue = out["catalogue"]
    assert catalogue["loci"] == 2
    assert catalogue["sources"] == ["CoGA built-in", "STRchive"]
    assert len(catalogue["digest"]) == 64


def test_the_repeat_catalogue_digest_moves_with_a_threshold() -> None:
    same = json_of(asyncio.run(srs.repeat_catalogue_identity(_Session({"FROM repeat_loci": _CATALOGUE_ROWS}))))
    again = json_of(asyncio.run(srs.repeat_catalogue_identity(_Session({"FROM repeat_loci": _CATALOGUE_ROWS}))))
    moved_rows = [dict(_CATALOGUE_ROWS[0], pathogenic_min=40), _CATALOGUE_ROWS[1]]
    moved = json_of(asyncio.run(srs.repeat_catalogue_identity(_Session({"FROM repeat_loci": moved_rows}))))
    assert same == again
    assert moved["digest"] != same["digest"]


def _paraphase_table() -> FamilyParaphaseTableOut:
    return FamilyParaphaseTableOut(
        genes=[
            ParaphaseGeneResultOut(
                gene_symbol="SMN1",
                is_medically_relevant=True,
                samples={
                    "PROBAND": ParaphaseSampleResultOut(
                        sample="PROBAND",
                        clinical_status="pathogenic",
                        total_cn=2,
                        gene_cn=0,
                        copy_number_signal=True,
                        copy_number_metrics=[ParaphaseMetricOut(key="smn1_cn", label="SMN1 CN", value=0.0)],
                        uploaded_at=datetime(2026, 10, 2, tzinfo=timezone.utc),
                    )
                },
            ),
            ParaphaseGeneResultOut(gene_symbol="GBA", is_medically_relevant=True, samples={}),
            ParaphaseGeneResultOut(
                gene_symbol="RCCX",
                is_medically_relevant=True,
                samples={
                    "PROBAND": ParaphaseSampleResultOut(
                        sample="PROBAND",
                        clinical_status="review",
                        total_cn=4,
                        copy_number_metrics=[ParaphaseMetricOut(key="total_cn", label="Total CN", value=4.0)],
                        extra_fields=[
                            ParaphaseExtraFieldOut(key="annotated_alleles", label="Annotated Alleles", value=["WT", "Q319X"]),
                            ParaphaseExtraFieldOut(key="phasing_success", label="Phasing Success", value=True),
                        ],
                    )
                },
            ),
        ]
    )


def test_each_paraphase_result_is_frozen_with_its_status_and_the_rule_behind_it(monkeypatch) -> None:
    async def _table(session, *, context):
        return _paraphase_table()

    monkeypatch.setattr(srs, "get_family_paraphase_table_response", _table)
    out = json_of(asyncio.run(srs.paraphase_results(_Session(), _context())))

    assert [gene["gene"] for gene in out["genes"]] == ["GBA", "RCCX", "SMN1"]
    smn = out["genes"][2]
    assert smn["region_id"] == "smn1_smn2"
    # The catalogue's rule the status was read with, and the copy-number norm.
    assert smn["status_rule"]["field"] == "smn1_cn"
    assert smn["allele_rule"] is None
    assert smn["expected_copy_number"]["smn1_cn"] == [1.0, 1.0]
    [result] = smn["samples"]
    assert (result["sample"], result["status"], result["copy_number_signal"]) == ("PROBAND", "pathogenic", True)
    assert result["copy_number"] == [{"key": "smn1_cn", "label": "SMN1 CN", "value": 0.0}]
    assert result["allele_reading"] is None
    assert result["loaded_at"] == "2026-10-02T00:00:00+00:00"
    # RCCX's status reads the alleles: its rule, and the labels and phasing it read.
    rccx = out["genes"][1]
    assert rccx["status_rule"] is None
    assert rccx["allele_rule"]["field"] == "annotated_alleles"
    assert "WT" in rccx["allele_rule"]["normal"]
    [result] = rccx["samples"]
    assert result["allele_reading"] == {"alleles": ["WT", "Q319X"], "phasing_success": True}
    assert out["catalogue"]["regions"] > 0 and len(out["catalogue"]["digest"]) == 64


@pytest.mark.parametrize(
    "payload",
    [_paraphase_layouts.paraphase_3_json(), _paraphase_layouts.paraphase_4_json()],
    ids=["paraphase-3", "paraphase-4"],
)
def test_the_record_freezes_the_same_paraphase_calls_in_either_layout(payload) -> None:
    # Paraphase 4 writes the region's own fields under region_specific_info: the record reads
    # the imported results through the page, as the sign-out does.
    session = _paraphase_layouts.StoredParaphaseSession(_paraphase_layouts.import_rows(payload))
    out = json_of(asyncio.run(srs.paraphase_results(session, _paraphase_layouts.family_context())))

    results = {gene["gene"]: gene["samples"][0] for gene in out["genes"]}
    assert (results["gba"]["status"], results["gba"]["fusion_count"]) == ("review", 1)
    assert (results["tnxb"]["status"], results["tnxb"]["gene_cn"]) == ("review", 1)
    assert results["smn1"]["status"] == "carrier"
    assert {"key": "smn1_cn", "label": "SMN1 CN", "value": 1.0} in results["smn1"]["copy_number"]
    assert results["rccx"]["status"] == "none"
    assert results["rccx"]["allele_reading"] == {"alleles": ["WT", "pseudogene_deletion"], "phasing_success": True}


# --- The sections together, and what could not be read ------------------------------


def test_a_section_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(*args, **kwargs):
        raise RuntimeError("SELECT ... WHERE family = 'secret'")

    async def _table(session, *, context):
        return _repeat_table()

    monkeypatch.setattr(srs, "get_family_repeat_expansion_table_response", _table)
    monkeypatch.setattr(srs, "get_family_paraphase_table_response", _fails)
    monkeypatch.setattr(srs, "get_family_small_variants_page", _fails)
    session = _Session({"FROM repeat_loci": _CATALOGUE_ROWS})
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            session,
            context=_context(),
            reported_ids=["1-2000-C-T"],
            structural_ids=[],
        )
    ))

    # Every section but another application's: this family has no embryo (the PGT section
    # is a PGT family's alone) and is no NIPT family.
    assert set(sections) == {section.key for section in srs.RECORD_SECTIONS}
    assert sections[srs.PGT_ANALYSIS.key] is None
    assert sections[srs.NIPT_RESULTS.key] is None
    # A fixed sentence, never the error's text, which may quote what it read.
    assert sections["variant_descriptions"] == {"unavailable": srs.VARIANT_DESCRIPTIONS.unavailable}
    assert sections["paraphase"] == {"unavailable": srs.PARAPHASE.unavailable}
    assert "secret" not in str(sections)
    # The others are read all the same, each in a savepoint of its own.
    assert sections["repeat_expansions"]["loci"][0]["locus_id"] == "HD_HTT"
    assert sections["gene_panels"] == {"applied": []}
    # One per section and per part of the reference data (gene reference, clinical CNVs, ClinVar).
    assert session.savepoints == 9
    # The reference data names no gene when no variant could be described.
    assert sections["reference_data"]["gene_reference"]["genes"] == []

    gaps = rss.snapshot_gaps(_record(**sections, modules=[]))
    assert gaps == [
        {"section": "variant_descriptions", "item": "Variant descriptions", "reason": srs.VARIANT_DESCRIPTIONS.unavailable},
        {"section": "paraphase", "item": "Paraphase results", "reason": srs.PARAPHASE.unavailable},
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


def test_what_a_section_cannot_use_is_left_out_not_guessed() -> None:
    # No descriptions, no genes; a gene-reference row for a gene not looked up is not counted;
    # no assembly, no knowledgebase; a count that is not one is none.
    assert srs.described_genes(Unavailable(unavailable="The reported variants' descriptions could not be read.")) == []
    session = _Session(
        {"FROM gene_info": [{"hgnc_symbol": "OTHER", "source": "hgnc", "status": "success", "release": "r", "checksum": "c"}]}
    )
    out = json_of(asyncio.run(srs.gene_reference_releases(session, "asm", ["GENE_PATH"])))
    assert out["sources"] == [] and out["not_in_reference"] == ["GENE_PATH"]
    assert json_of(asyncio.run(srs.clinical_cnv_release(_Session(), None))) is None
    assert srs._int_or_none("not a number") is None and srs._int_or_none(True) is None
    # An infinity is no whole number: int() raises OverflowError on it, which escaped.
    assert srs._int_or_none(float("inf")) is None and srs._int_or_none(float("-inf")) is None
    # A region without a copy-number norm has none to freeze.
    assert srs._expected_copy_number({"expected_copy_number": {}}) is None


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

    monkeypatch.setattr(srs, "get_family_small_variants_page", _no_page)
    monkeypatch.setattr(srs, "get_family_repeat_expansion_table_response", _repeats)
    monkeypatch.setattr(srs, "get_family_paraphase_table_response", _paraphase)
    return json_of(asyncio.run(
        srs.build_record_sections(
            session,
            context=context if context is not None else _context(),
            reported_ids=reported.get("reported", []),
            structural_ids=[],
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
    # In a savepoint of its own, as every section: eight for a family without one, nine here.
    assert session.savepoints == 10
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
        region_of_interest=PgtRegionOfInterestOut(query="GENE1", label="GENE1", source="gene", chrom="7", start=10, end=20),
        inheritance_model=PgtInheritanceModelOut(recorded="AD", applied="AD", mode="dominant"),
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

    monkeypatch.setattr(srs, "get_family_repeat_expansion_table_response", _empty_table)
    monkeypatch.setattr(srs, "get_family_paraphase_table_response", _no_paraphase)


def test_a_pgt_familys_record_freezes_the_analysis_the_family_page_shows(monkeypatch) -> None:
    asked: list[Any] = []

    async def _analysis_of(session, context):
        asked.append(context)
        return _analysis()

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "family_pgt_analysis", _analysis_of)
    session = _Session()
    context = _pgt_context("father", "mother", "embryo")
    sections = json_of(asyncio.run(
        srs.build_record_sections(session, context=context, reported_ids=[], structural_ids=[])
    ))

    # The object the family page reads from GET /families/{id}/pgt-analysis, as JSON.
    assert sections["pgt_analysis"] == _analysis().model_dump(mode="json")
    assert asked == [context]
    # Each embryo's QC verdict is frozen with its results, and the thresholds it was made
    # against with the analysis's rules.
    [embryo] = sections["pgt_analysis"]["embryos"]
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
    assert session.savepoints == 10


def test_a_family_without_an_embryo_holds_no_pgt_section(monkeypatch) -> None:
    async def _never(session, context):  # pragma: no cover - must not be read
        raise AssertionError("a family without an embryo has no PGT analysis")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "family_pgt_analysis", _never)
    sections = json_of(asyncio.run(
        srs.build_record_sections(
            _Session(), context=_pgt_context("father", "mother", "proband"), reported_ids=[], structural_ids=[]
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
    monkeypatch.setattr(srs, "family_pgt_analysis", _analysis_of)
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

    monkeypatch.setattr(srs, "family_pgt_analysis", _analysis_of)
    session = _Session({"FROM families": [{"metadata": {}}]})
    sections = _sections_of(session, monkeypatch, context=_pgt_context("father", "mother", "embryo"))

    assert sections["pgt_analysis"] == _analysis().model_dump(mode="json")
    assert not [sql for sql, _params in session.executed if _HAPLOTYPE_SOURCES in sql]


def test_a_pgt_analysis_that_cannot_be_read_is_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def _fails(session, context):
        raise RuntimeError("SELECT ... WHERE sample = 'E1-secret'")

    _stub_other_sections(monkeypatch)
    monkeypatch.setattr(srs, "family_pgt_analysis", _fails)
    sections = json_of(asyncio.run(
        srs.build_record_sections(_Session(), context=_pgt_context("embryo"), reported_ids=[], structural_ids=[])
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


def test_only_the_pgt_nipt_and_cnipt_sections_belong_to_one_application() -> None:
    assert {section.key: section.application for section in srs.RECORD_SECTIONS if section.application} == {
        "pgt_analysis": "pgt",
        "nipt": "nipt",
        "cnipt": "cnipt",
    }
    assert srs.PGT_ANALYSIS.application == "pgt"
    assert srs.NIPT_RESULTS.application == "nipt"
    assert srs.CNIPT_RESULTS.application == "cnipt"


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
        srs.build_record_sections(_Session(), context=_cnipt_family(), reported_ids=[], structural_ids=[])
    ))
    assert sections["cnipt"] == cnipt_section()
    assert sections["nipt"] is None and sections["pgt_analysis"] is None


def test_cnipt_results_that_cannot_be_read_are_frozen_as_unavailable_and_named(monkeypatch) -> None:
    async def results(_session, _context):
        raise RuntimeError("SELECT ... WHERE sample = 'CFDNA_SECRET'")

    monkeypatch.setattr(srs, "cnipt_results", results)
    session = _Session()
    sections = json_of(asyncio.run(
        srs.build_record_sections(session, context=_cnipt_family(), reported_ids=[], structural_ids=[])
    ))
    assert sections["cnipt"] == {"unavailable": "The conventional NIPT results could not be read."}
    assert "SECRET" not in str(sections)
    assert {"section": "cnipt", "item": "Conventional NIPT results", "reason": "The conventional NIPT results could not be read."} in srs.record_section_gaps(_record(**sections))


def _germline_scope(analysis: str) -> SignoutScope:
    """Short-read then long-read WGS of the same DNA: the long-read package brings the repeat
    calls and the Paraphase results."""
    return SignoutScope(
        analysis=analysis,
        own={"repeats": frozenset({"trgt"}), "paraphase": frozenset({"paraphase"})} if analysis == "long_read_wgs" else {},
        others={} if analysis == "long_read_wgs" else {"repeats": frozenset({"trgt"}), "paraphase": frozenset({"paraphase"})},
        held=frozenset({"long_read_wgs", "short_read_wgs"}),
    )


class _SourcesSession(_Session):
    """``_Session`` that answers the read of the sources the family's repeat calls are stored
    under (``finding_kinds_held``) with ``sources``."""

    def __init__(self, sources: list[str]) -> None:
        super().__init__({"FROM repeat_loci": _CATALOGUE_ROWS})
        self.sources = sources

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if "SELECT DISTINCT source FROM repeat_expansions" in str(statement):
            self.executed.append((str(statement), params))
            return types.SimpleNamespace(scalars=lambda: types.SimpleNamespace(all=lambda: list(self.sources)))
        return await super().execute(statement, params)


def test_the_repeat_and_paraphase_calls_are_the_analysis_s_by_the_sources_they_are_stored_under() -> None:
    def _held(analysis: str | None, sources: list[str]) -> frozenset[str]:
        scope = WHOLE_FAMILY if analysis is None else _germline_scope(analysis)
        return asyncio.run(srs.finding_kinds_held(_SourcesSession(sources), _context(), scope))

    # The long-read package brought the TRGT calls and the Paraphase results.
    assert _held("long_read_wgs", ["trgt"]) == {"repeats", "paraphase"}
    assert _held("short_read_wgs", ["trgt"]) == frozenset()
    # A family holding no repeat call: nothing to tell, every analysis's (an empty section).
    assert _held("short_read_wgs", []) == {"repeats"}
    # A sign-out of the whole family reads no sources.
    session = _SourcesSession(["trgt"])
    assert asyncio.run(srs.finding_kinds_held(session, _context(), WHOLE_FAMILY)) == srs.FINDING_KINDS
    assert session.executed == []


def test_every_record_holds_the_repeat_and_paraphase_sections_with_the_analysis_s_calls(monkeypatch) -> None:
    async def _table(session, *, context):
        return _repeat_table()

    async def _paraphase(session, *, context):
        return _paraphase_table()

    monkeypatch.setattr(srs, "get_family_repeat_expansion_table_response", _table)
    monkeypatch.setattr(srs, "get_family_paraphase_table_response", _paraphase)

    def _sections(analysis: str | None) -> dict[str, Any]:
        scope = WHOLE_FAMILY if analysis is None else _germline_scope(analysis)
        session = _SourcesSession(["trgt"])
        kinds = asyncio.run(srs.finding_kinds_held(session, _context(), scope))
        return json_of(asyncio.run(
            srs.build_record_sections(
                session, context=_context(), reported_ids=[], structural_ids=[], scope=scope, finding_kinds=kinds
            )
        ))

    short_read, long_read, whole = _sections("short_read_wgs"), _sections("long_read_wgs"), _sections(None)
    # The long-read analysis's record, as the whole family's, holds the calls.
    assert [locus["locus_id"] for locus in long_read["repeat_expansions"]["loci"]] == ["HD_HTT"]
    assert long_read["repeat_expansions"] == whole["repeat_expansions"]
    assert long_read["paraphase"] == whole["paraphase"] and long_read["paraphase"]["genes"]
    # The short-read analysis's holds both sections without a call: as a family that holds none,
    # so its record signed whole before the long-read import still matches its check after it.
    assert short_read["repeat_expansions"]["loci"] == [] and short_read["paraphase"]["genes"] == []
    assert short_read["repeat_expansions"]["catalogue"] == whole["repeat_expansions"]["catalogue"]
    # Every other section is each analysis's.
    for key in ("variant_descriptions", "gene_panels", "reference_data", "coverage_tracks", "package_intake"):
        assert key in short_read and key in long_read, key


def test_each_nipt_of_a_pregnancy_holds_its_own_application_section(monkeypatch) -> None:
    async def results(_session, _context):
        return built(SnapshotCnipt, cnipt_section())

    async def nipt(_session, _context, *, reported_ids, shared_nipt=None):
        return built(SnapshotNipt, nipt_section())

    monkeypatch.setattr(srs, "cnipt_results", results)
    monkeypatch.setattr(srs, "nipt_results", nipt)
    held = frozenset({"conventional_nipt", "monogenic_nipt"})
    session = _Session({"FROM families": [{"metadata": {"analyses": sorted(held)}}]})

    def _sections(analysis: str) -> dict[str, Any]:
        return json_of(asyncio.run(
            srs.build_record_sections(
                session,
                context=_cnipt_family(),
                reported_ids=[],
                structural_ids=[],
                scope=SignoutScope(analysis=analysis, own={}, held=held),
            )
        ))

    conventional, monogenic = _sections("conventional_nipt"), _sections("monogenic_nipt")
    assert conventional["cnipt"] == cnipt_section() and conventional["nipt"] is None
    assert monogenic["nipt"] == nipt_section() and monogenic["cnipt"] is None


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
