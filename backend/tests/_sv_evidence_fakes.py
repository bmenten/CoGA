"""One SV of PROBAND and the evidence a classification of it rests on, for the tests of what is frozen
(``test_structural_variant_evidence.py``) and of the save and the drift check
(``test_structural_variant_evidence_drift.py``)."""

from __future__ import annotations

import json
import types
from datetime import datetime, timezone

import pytest

from backend.app.services import structural_variant_evidence as sve
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_people import FamilyPeople
from backend.app.services.sv_gene_location import SvGeneLocation, exon_hit_gene_count
from backend.tests._sv_fakes import gene_overlap

WHEN = datetime(2026, 9, 30, 9, 0, tzinfo=timezone.utc)
VERSIONS = {"assembly": "GRCh38", "gencode": "45", "gene_loci": "GENCODE"}
# PROBAND and her parents, as the family's pedigree links them; the SV's inheritance is read
# through it.
TRIO_LINKS = [
    {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": "PROBAND", "role_a": role, "role_b": "child"}
    for parent, role in (("MOTHER", "mother"), ("FATHER", "father"))
]
PEDIGREE = FamilyPedigree(
    parents_of={"PROBAND": frozenset({"MOTHER", "FATHER"})},
    parent_roles={"MOTHER": "mother", "FATHER": "father"},
    assembly_name="GRCh38",
)


def sv_call(sample: str, gt: str, reads: int) -> StructuralVariantCall:
    return StructuralVariantCall(sample=sample, gt=gt, qual=60.0, read_support=reads, filter="PASS")


# The proband carries it, NeedlR found it in neither parent: de novo.
DE_NOVO_CALLS = [sv_call("FATHER", "./.", 0), sv_call("MOTHER", "./.", 0), sv_call("PROBAND", "0/1", 9)]


def sv_record(**overrides) -> StructuralVariantRecord:
    info = {"Genes": "TCF4,TXNL1", "pLI": "0.99,0.41", "Inheritance": "de_novo", "OMIM_phenotype": "Pitt-Hopkins"}
    info.update(overrides.pop("info", {}))
    fields = {
        "variant_key": 7,
        "variant_id": "DEL-18-55000000-55400000",
        "chr": "18",
        "start": 55_000_000,
        "end": 55_400_000,
        "sv_type": "DEL",
        "source": "needlr",
        "remote_chr": None,
        "remote_start": None,
        "remote_end": None,
        "sv_len": -400_000,
        "filters": ["PASS"],
        "gene_symbols": ["TCF4", "TXNL1"],
        "annotations": [{"source": "needlr", "ref": "N", "alt": "<DEL>", "info": info}],
        "calls": list(DE_NOVO_CALLS),
    }
    fields.update(overrides)
    return StructuralVariantRecord(**fields)


# Where the SV lies on the assembly's transcripts: over an exon of TCF4, in an intron of TXNL1.
# Its gene count is 1, where its caller's gene list names two genes.
LOCATION = SvGeneLocation("exonic", [gene_overlap("TCF4"), gene_overlap("TXNL1", exons=())])
GENE_COUNT = exon_hit_gene_count(LOCATION)


def sv_evidence(record: StructuralVariantRecord | None = None, gene_count: int | None = GENE_COUNT) -> dict:
    """The evidence of ``record`` as ``read_structural_evidence`` builds it, with the genes the
    assembly's transcripts place it over counted."""
    return sve.structural_evidence(record if record is not None else sv_record(), PEDIGREE, gene_count)


def as_stored(snapshot: dict) -> dict:
    """The snapshot as it reads back from the JSONB column."""
    return json.loads(json.dumps(snapshot))


def frozen_snapshot(record: StructuralVariantRecord | None = None, gene_count: int | None = GENE_COUNT) -> dict:
    return as_stored(sve.build_structural_evidence_snapshot(sv_evidence(record, gene_count), VERSIONS, captured_at=WHEN))


# A family that holds no analysis: its reviews are stored, and read, under none.
FAMILY_CONTEXT = types.SimpleNamespace(
    family_uuid="u1",
    family_id="FAM1",
    project_ids=["p1"],
    assembly_name="GRCh38",
    assembly_id="assembly-uuid",
    scope=AnalysisScope(),
    sample_rows=[],
    relationship_rows=TRIO_LINKS,
    people=FamilyPeople(),
)


def upload_row(**overrides) -> StructuralVariantRecord:
    fields = {
        "variant_key": 3,
        "source": "sniffles",
        "gene_symbols": ["TCF4"],
        "annotations": [{"source": "sniffles", "ref": "N", "alt": "<DEL>", "info": {"SUPPORT": "14"}}],
    }
    fields.update(overrides)
    return sv_record(**fields)


def needlr_row(**overrides) -> StructuralVariantRecord:
    return sv_record(**overrides)


def place_every_sv_in_its_genes(monkeypatch: pytest.MonkeyPatch) -> None:
    """The assembly's transcripts place every SV read here at ``LOCATION``, as they do for the
    SV page: the evidence a save freezes and a drift check reads carries its gene count."""

    async def _locations(_session, *, assembly_id, records):
        return {record.variant_id: LOCATION for record in records}

    monkeypatch.setattr(sve, "fetch_sv_gene_locations", _locations)
