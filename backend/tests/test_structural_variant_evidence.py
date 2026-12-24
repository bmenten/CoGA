"""The evidence an SV/CNV classification rests on: frozen when the CNV scoring is saved,
compared with the SV as it is now (clinical traceability; TF-09a REQ-TRACE-014).

A CNV (ClinGen) classification is suggested from the SV record and the assembly's transcripts:
its type, the genes its annotation names, how many protein-coding genes it hits an exon of
(``exon_hit_gene_count``), what ClinGen's dosage curation says of it (``cnv_dosage``) and its
inheritance, read from the parents' calls (``structural_variant_inheritance``). The snapshot
freezes those, the event they describe and a hash of the SV's whole annotation
record; the drift check reports a classification whose evidence moved
(test_structural_variant_evidence_drift.py), and the sign-out gate counts it
(test_report_signout.py).
"""

from __future__ import annotations

import asyncio
import json
import types
from typing import Any

import pytest

from backend.app.schemas.signed_record import SnapshotStructuralEvidence
from backend.app.schemas.signed_record_base import SnapshotClinicalCnvRelease
from backend.app.services import structural_variant_evidence as sve
from backend.app.services.structural_variant_sql_filters import _structural_variant_where_clauses
from backend.app.services.variant_record_builders import _structural_variant_out
from backend.app.services.clickhouse_variant_records import StructuralVariantRecord
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.hash_chain import canonical_hash
from backend.app.services.sv_gene_location import SvGeneLocation, exon_hit_gene_count
from backend.tests._sv_fakes import gene_overlap, gene_reference, proband_family
from backend.tests._sv_evidence_fakes import (
    DE_NOVO_CALLS,
    FAMILY_CONTEXT,
    KNOWLEDGEBASE,
    LOCATION,
    PEDIGREE,
    REFERENCES,
    TRIO_LINKS,
    VERSIONS,
    WHEN,
    as_stored,
    frozen_snapshot,
    known_region,
    needlr_row,
    place_every_sv_in_its_genes,
    sv_call,
    sv_evidence,
    sv_record,
    upload_row,
)


@pytest.fixture(autouse=True)
def _every_sv_in_its_genes(monkeypatch: pytest.MonkeyPatch) -> None:
    place_every_sv_in_its_genes(monkeypatch)


# --- what is frozen ----------------------------------------------------------------------------


def test_the_snapshot_freezes_the_inputs_the_cnv_classification_reads() -> None:
    snapshot = sve.build_structural_evidence_snapshot(sv_evidence(), VERSIONS, captured_at=WHEN)

    assert snapshot["evidence"] == {
        "source": "needlr",
        "sv_type": "DEL",
        "chrom": "18",
        "start": 55_000_000,
        "end": 55_400_000,
        "sv_len": -400_000,
        "remote_chrom": None,
        "remote_start": None,
        "gene_symbols": ["TCF4", "TXNL1"],
        "gene_count": 1,
        "gene_count_tier": "3A",
        "dosage": {
            "change": "loss",
            "regions": [
                {
                    "label": "REGION_A",
                    "chr": "18",
                    "start": 55_000_001,
                    "end": 55_400_000,
                    "score": 3,
                    "disputed": False,
                    "covered": 1.0,
                    "complete": True,
                }
            ],
            "genes": [
                {"gene": "TCF4", "established": ["loss"], "part": "inside", "exons": [2, 3], "exon_count": 4}
            ],
            "genes_not_read": 0,
            # The pLI is read only for a loss that hits no gene or region ClinGen scores 3.
            "constrained_genes": [],
            "benign": None,
            # The two reference releases what stands above was read from.
            "knowledgebase": KNOWLEDGEBASE.model_dump(),
            "dosage_releases": [{"release": "2026-11-01", "checksum": "sha"}],
        },
        "inheritance": "de_novo",
        "parents": [],
        "annotation_hash": canonical_hash(sv_record().annotations),
    }
    # The signed record holds the evidence as it was frozen.
    SnapshotStructuralEvidence.model_validate(as_stored(snapshot)["evidence"])
    assert snapshot["versions"] == VERSIONS
    assert snapshot["captured_at"] == "2026-09-30T09:00:00+00:00"
    # Nothing the snapshot holds needs more than JSON (it lives in a JSONB column).
    assert as_stored(snapshot) == snapshot


def test_the_frozen_values_are_the_ones_the_sv_page_gives_the_classification_dialog() -> None:
    # CnvAcmgClassificationModal reads type, gene_count, gene_location, cnv_dosage and
    # annotation_extra.inheritance from the SV page's VariantOut. The page gives an SV its dosage with
    # the function the evidence is read with (``cnv_dosage``), which the drift integration test
    # compares on real stores.
    record = sv_record()
    served = _structural_variant_out(record, [], pedigree=PEDIGREE)
    # The page counts the genes the SV hits an exon of on the same transcripts and with the same
    # function (``clickhouse_family_sv_annotations``), so the dialog is given the frozen number.
    served.gene_count = exon_hit_gene_count(LOCATION)
    evidence = sv_evidence(record)

    assert evidence["sv_type"] == served.type
    assert evidence["gene_symbols"] == served.gene_symbols
    assert evidence["gene_count"] == served.gene_count == 1
    assert evidence["inheritance"] == served.annotation_extra["inheritance"]
    assert (evidence["chrom"], evidence["start"], evidence["end"]) == (served.chr, served.start, served.end)


def test_an_sv_without_genes_or_inheritance_freezes_them_as_absent() -> None:
    record = sv_record(annotations=[{"info": {}}], gene_symbols=[], source="sniffles")
    evidence = sv_evidence(record, 0, location=SvGeneLocation("intergenic"))
    assert evidence["inheritance"] is None
    assert (evidence["gene_symbols"], evidence["gene_count"], evidence["dosage"]["genes"]) == ([], 0, [])


@pytest.mark.parametrize(
    ("sv_type", "count", "tier"),
    [
        ("DEL", 24, "3A"),
        ("DEL", 25, "3B"),
        ("DEL", 35, "3C"),
        # A gain counts by its own limits.
        ("DUP", 34, "3A"),
        ("DUP", 35, "3B"),
        ("DUP", 50, "3C"),
        # An inversion changes the copy number of no gene it spans, nor does a complex event: the
        # dialog counts their genes the same way (`cnvGeneCountMode`).
        ("INV", 60, "3A"),
        ("CPX", 60, "3A"),
        ("DEL", None, None),
    ],
)
def test_the_tier_of_the_gene_count_is_frozen_for_the_svs_own_copy_change(
    sv_type: str, count: int | None, tier: str | None
) -> None:
    assert sv_evidence(sv_record(sv_type=sv_type), count)["gene_count_tier"] == tier


def test_an_sv_that_changes_no_copy_freezes_no_dosage() -> None:
    assert sv_evidence(sv_record(sv_type="INV"))["dosage"] is None


def test_an_assembly_without_transcripts_freezes_no_gene_count() -> None:
    # The genes could not be read: the number is absent, and the caller's gene list never
    # stands in for it. The dialog then suggests neither gene content nor gene count.
    evidence = sv_evidence(gene_count=exon_hit_gene_count(None), location=None)
    assert (evidence["gene_count"], evidence["gene_count_tier"], evidence["dosage"]["genes"]) == (None, None, None)
    assert evidence["gene_symbols"] == ["TCF4", "TXNL1"]


def test_the_versions_are_those_of_the_sv_callset_and_the_reference_it_uses() -> None:
    modules = [
        {"key": "assembly", "version": "GRCh38", "layer": "reference"},
        {"key": "deepvariant", "version": "1.6", "layer": "pipeline", "by_modality": {"snv": "1.6"}},
        {"key": "gencode", "version": "49", "layer": "pipeline", "by_modality": {"snv": "49", "sv": "45"}},
        {"key": "hificnv", "version": "1.0.1", "layer": "pipeline", "by_modality": {"pipeline": "1.0.1"}},
        {"key": "clinvar", "version": "2026-05", "layer": "pipeline", "by_modality": None},
        {"key": "gene_loci", "version": "GENCODE", "layer": "reference"},
        {"key": "monarch", "version": "2026-06", "layer": "reference"},
        {"key": "hpo", "version": "hp/releases/2026-06-06", "layer": "reference"},
    ]
    # The SV callset's own release wins over the one its SNVs were annotated with; the
    # SNV-only caller, a module no modality claims, Monarch and HPO feed no SV evidence.
    assert sve.structural_evidence_versions(modules) == {
        "assembly": "GRCh38",
        "gencode": "45",
        "hificnv": "1.0.1",
        "gene_loci": "GENCODE",
    }


def test_a_manifest_module_that_is_not_described_or_has_no_key_gives_no_version() -> None:
    modules = [
        "gencode 45",
        {"version": "45", "layer": "pipeline", "by_modality": {"sv": "45"}},
        {"key": "", "version": "45", "layer": "pipeline", "by_modality": {"sv": "45"}},
        {"key": "sniffles", "version": "2.2", "layer": "pipeline", "by_modality": {"sv": "2.2"}},
    ]
    assert sve.structural_evidence_versions(modules) == {"sniffles": "2.2"}


def test_the_versions_a_save_freezes_are_read_from_the_manifest_of_the_calls_analysis_now(monkeypatch) -> None:
    asked: list = []

    async def manifest(session, context, *, kind, stored_under):
        asked.append((context.family_id, kind, stored_under))
        return {
            "modules": [
                {"key": "assembly", "version": "GRCh38", "layer": "reference"},
                {"key": "gencode", "version": "49", "layer": "pipeline", "by_modality": {"snv": "49", "sv": "45"}},
            ]
        }

    monkeypatch.setattr(sve, "call_annotation_manifest", manifest)
    context = types.SimpleNamespace(family_id="FAM1")
    versions = asyncio.run(sve.read_structural_evidence_versions(None, context=context, record=sv_record()))  # type: ignore[arg-type]

    assert versions == {"assembly": "GRCh38", "gencode": "45"}
    # The manifest of the analysis whose package stored the caller's call (needlr).
    assert asked == [("FAM1", "structural_variants", "needlr")]


# --- the SV as the family's data holds it now ------------------------------------------------------
# ``fetch_structural_variant_records`` is the read both the save's snapshot and the drift check
# rest on: the SV page's scope, the id and the caller bound as parameters, and the row read back
# into the record the evidence is extracted from. Postgres is asked only for the depth of a parent
# whose caller has no call of the SV (``test_sv_parent_evidence.py``).
_NO_SESSION: Any = None


class _ClickHouse:
    """``execute_clickhouse``: answers with ``rows``, or raises ``error``; records what it is sent."""

    def __init__(self, rows=(), error: Exception | None = None) -> None:
        self.rows, self.error = list(rows), error
        self.sent: list[tuple[str, dict]] = []

    async def __call__(self, query: str, params: dict):
        self.sent.append((query, dict(params)))
        if self.error is not None:
            raise self.error
        return self.rows


def _stored_evidence_row(record: StructuralVariantRecord) -> tuple:
    """``record`` as the evidence read's SQL returns it (its details row joined)."""
    return (
        record.variant_key,
        record.variant_id,
        f"chr{record.chr}",
        record.start,
        record.end,
        record.sv_type,
        record.source,
        record.remote_chr,
        record.remote_start,
        record.sv_len,
        list(record.filters),
        json.dumps({"annotations": record.annotations}),
        list(record.gene_symbols),
        [call.sample for call in record.calls],
        [call.gt for call in record.calls],
        [call.qual for call in record.calls],
        [call.read_support for call in record.calls],
        [call.filter for call in record.calls],
        [call.copy_number for call in record.calls],
    )


def _trio_family():
    """``proband_family`` with PROBAND's parents, whose calls the SV page lists."""
    family = proband_family()
    family.sample_name_to_uuid = {**family.sample_name_to_uuid, "MOTHER": "sample-mother", "FATHER": "sample-father"}
    family.sample_uuid_to_name = {uuid: name for name, uuid in family.sample_name_to_uuid.items()}
    family.relationship_rows = list(TRIO_LINKS)
    return family


def test_the_sv_is_read_in_the_scope_of_the_sv_page_with_its_id_and_caller_bound(monkeypatch) -> None:
    clickhouse = _ClickHouse(rows=[_stored_evidence_row(sv_record())])
    monkeypatch.setattr(sve, "execute_clickhouse", clickhouse)
    family = _trio_family()
    hostile_id, hostile_source = "DEL-18') OR 1=1 --", "need'lr"

    [record] = asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, family, hostile_id, source=hostile_source))

    [(query, params)] = clickhouse.sent
    # The id and the caller are parameters, never written into the query.
    assert (params["evidence_variant_id"], params["evidence_source"]) == (hostile_id, hostile_source)
    assert hostile_id not in query and hostile_source not in query
    assert "e.variantId = %(evidence_variant_id)s" in query and "e.source = %(evidence_source)s" in query
    # The SV page's scope: the family, its projects, an SV with a call in a visible sample.
    page_where, page_params = _structural_variant_where_clauses(
        family, StructuralVariantQueryFilters(page=1, page_size=1)
    )
    assert all(clause in query for clause in page_where)
    assert {key: params[key] for key in page_params} == page_params
    # The row reads back as the record the evidence was frozen from, with the calls whose
    # genotypes give it its inheritance.
    assert sv_evidence(record) == sv_evidence()
    assert (record.variant_key, record.chr, record.filters, record.calls) == (7, "18", ["PASS"], DE_NOVO_CALLS)


def test_the_sv_read_lists_only_the_calls_of_the_familys_shown_samples(monkeypatch) -> None:
    # As the SV page lists them (``_structural_calls``): a parent who is no shown member of
    # the family is not read, and the proband's de novo SV has no inheritance.
    monkeypatch.setattr(sve, "execute_clickhouse", _ClickHouse(rows=[_stored_evidence_row(sv_record())]))

    [record] = asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, proband_family(), "sv1"))

    assert [call.sample for call in record.calls] == ["PROBAND"]
    assert sv_evidence(record)["inheritance"] is None


def test_the_sv_read_without_a_caller_reads_every_callers_row(monkeypatch) -> None:
    clickhouse = _ClickHouse(rows=[_stored_evidence_row(upload_row()), _stored_evidence_row(needlr_row())])
    monkeypatch.setattr(sve, "execute_clickhouse", clickhouse)

    records = asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, proband_family(), "sv1"))

    [(query, params)] = clickhouse.sent
    assert "evidence_source" not in params and "e.source = %(evidence_source)s" not in query
    assert [row.source for row in records] == ["sniffles", "needlr"]


def test_without_an_assembly_the_sv_is_not_in_the_data_and_nothing_is_read(monkeypatch) -> None:
    clickhouse = _ClickHouse(rows=[_stored_evidence_row(sv_record())])
    monkeypatch.setattr(sve, "execute_clickhouse", clickhouse)
    family = proband_family()
    family.assembly_name = None

    assert asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, family, "sv1")) == []
    assert clickhouse.sent == []


def test_an_assembly_without_sv_tables_holds_no_such_sv(monkeypatch) -> None:
    from clickhouse_connect.driver.exceptions import ClickHouseError

    missing = ClickHouseError("Code: 60. DB::Exception: Table coga.`GRCh38/SV/entries` doesn't exist. (UNKNOWN_TABLE)")
    monkeypatch.setattr(sve, "execute_clickhouse", _ClickHouse(error=missing))

    assert asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, proband_family(), "sv1")) == []


def test_any_other_clickhouse_failure_of_the_sv_read_is_raised_not_read_as_no_sv(monkeypatch) -> None:
    # Fail closed: an empty answer would refuse the save as "not in the data" (404) or mark a
    # classification's evidence missing, when the store did not answer at all.
    from clickhouse_connect.driver.exceptions import ClickHouseError

    failure = ClickHouseError("Code: 241. DB::Exception: Memory limit exceeded. (MEMORY_LIMIT_EXCEEDED)")
    monkeypatch.setattr(sve, "execute_clickhouse", _ClickHouse(error=failure))

    with pytest.raises(ClickHouseError, match="MEMORY_LIMIT_EXCEEDED"):
        asyncio.run(sve.fetch_structural_variant_records(_NO_SESSION, proband_family(), "sv1"))


def test_the_evidence_read_counts_the_genes_on_the_assembly_the_family_is_in(monkeypatch) -> None:
    # The genes are counted on the context's assembly, for the row that was read, and the
    # number is the one the dialog shows (``exon_hit_gene_count``).
    asked: list = []

    async def _locations(_session, *, assembly_id, records):
        asked.append((assembly_id, [record.variant_id for record in records]))
        return {record.variant_id: LOCATION for record in records}

    monkeypatch.setattr(sve, "fetch_sv_gene_locations", _locations)
    record = sv_record()

    evidence = asyncio.run(sve.read_structural_evidence(_NO_SESSION, FAMILY_CONTEXT, record))

    assert asked == [("assembly-uuid", [record.variant_id])]
    assert evidence == sv_evidence(record, 1)


def test_an_sv_the_assembly_holds_no_transcripts_for_is_read_without_a_gene_count(monkeypatch) -> None:
    async def _nothing(_session, *, assembly_id, records):
        return {}

    monkeypatch.setattr(sve, "fetch_sv_gene_locations", _nothing)

    evidence = asyncio.run(sve.read_structural_evidence(_NO_SESSION, FAMILY_CONTEXT, sv_record()))

    assert (evidence["gene_count"], evidence["dosage"]["genes"]) == (None, None)


# --- the comparison ----------------------------------------------------------------------------


def test_unchanged_evidence_is_current() -> None:
    diff = sve.diff_structural_evidence(frozen_snapshot(), sv_evidence())
    assert (diff["status"], diff["changed"]) == ("current", [])


@pytest.mark.parametrize(
    ("changed_record", "changed"),
    [
        (sv_record(gene_symbols=["TCF4"]), ["gene_symbols"]),
        # The caller's pLI is read by no criterion: only the annotation moved.
        (sv_record(info={"pLI": "0.12"}), ["annotations"]),
        # NeedlR's own label is no inheritance: only the annotation moved.
        (sv_record(info={"Inheritance": "maternal"}), ["annotations"]),
        # The mother's call now carries it: maternal, no longer de novo.
        (
            sv_record(calls=[sv_call("FATHER", "./.", 0), sv_call("MOTHER", "0/1", 6), sv_call("PROBAND", "0/1", 9)]),
            ["inheritance"],
        ),
        (sv_record(info={"OMIM_phenotype": "none"}), ["annotations"]),
        (sv_record(end=55_600_000), ["locus"]),
        # A duplication of the region ClinGen scores for its loss alone.
        (sv_record(sv_type="DUP"), ["sv_type", "copy_change", "dosage_regions"]),
        # Another caller's row: its parents have no call of it, which shows nothing and is frozen.
        (sv_record(source="hificnv"), ["source", "inheritance", "parents"]),
    ],
)
def test_changed_evidence_is_drifted_and_says_what_moved(changed_record, changed) -> None:
    diff = sve.diff_structural_evidence(frozen_snapshot(), sv_evidence(changed_record))
    assert diff["status"] == "drifted"
    assert diff["changed"] == changed
    assert diff["evidence_from"]["gene_symbols"] == ["TCF4", "TXNL1"]
    assert diff["evidence_to"] == sv_evidence(changed_record)


def test_a_gene_count_that_moves_within_its_tier_is_no_drift() -> None:
    diff = sve.diff_structural_evidence(frozen_snapshot(), sv_evidence(gene_count=2))
    assert (diff["status"], diff["changed"]) == ("current", [])


@pytest.mark.parametrize("count", [25, None])
def test_a_gene_count_that_leaves_its_tier_is_drifted_on_its_own(count) -> None:
    # A new gene reference places the SV over other transcripts, or the assembly holds none: the
    # row of section 3 the classification rested on is not the row now, whatever the caller lists.
    diff = sve.diff_structural_evidence(frozen_snapshot(), sv_evidence(gene_count=count))
    assert (diff["status"], diff["changed"]) == ("drifted", ["gene_count_tier"])
    assert (diff["evidence_from"]["gene_count"], diff["evidence_to"]["gene_count"]) == (1, count)


_NEWER = SnapshotClinicalCnvRelease(**{**KNOWLEDGEBASE.model_dump(), "release": "v2.2", "loaded_at": "2026-12-20"})


@pytest.mark.parametrize(
    "dosage",
    [
        # A newer knowledgebase and a newer dosage file that say the same.
        {"knowledgebase": _NEWER},
        {"references": {**REFERENCES, "TCF4": gene_reference("TCF4", 0.99, hi=3, dosage_release="2026-12-01")}},
        # The region moved, and is still covered whole.
        {"regions": [known_region(55_000_001, 55_420_000)]},
    ],
)
def test_a_dosage_fact_that_moves_without_moving_a_suggestion_is_no_drift(dosage: dict[str, Any]) -> None:
    now = sv_evidence(**dosage)
    assert now["dosage"] != sv_evidence()["dosage"]
    assert sve.diff_structural_evidence(frozen_snapshot(), now)["status"] == "current"


@pytest.mark.parametrize(
    ("dosage", "changed"),
    [
        # Another score, a region no longer covered whole, one the CNV did not match, none at all.
        ({"regions": [known_region(score=2)]}, ["dosage_regions"]),
        ({"regions": [known_region(end=55_900_000)]}, ["dosage_regions"]),
        ({"regions": [known_region(), known_region(label="REGION_B")]}, ["dosage_regions"]),
        ({"regions": None}, ["dosage_regions"]),
        ({"regions": [known_region(), known_region(54_000_000, 56_000_000, 40, "REGION_40")]}, ["benign_regions"]),
        # The gene lost its score, or is cut from another side.
        ({"references": {**REFERENCES, "TCF4": gene_reference("TCF4", 0.99, hi=2, dosage_release="2026-11-01")}}, ["dosage_genes"]),
        ({"location": SvGeneLocation("exonic", [gene_overlap("TCF4", exons=(1, 2)), gene_overlap("TXNL1", exons=())])}, ["dosage_genes"]),
    ],
)
def test_a_changed_score_region_or_gene_is_drifted_and_named(dosage: dict[str, Any], changed: list[str]) -> None:
    diff = sve.diff_structural_evidence(frozen_snapshot(), sv_evidence(**dosage))
    assert (diff["status"], diff["changed"]) == ("drifted", changed)


def test_a_constrained_gene_is_compared_where_the_classification_reads_it() -> None:
    # A loss that hits no gene or region ClinGen scores 3 reads the pLI of its genes.
    unscored = {"TCF4": gene_reference("TCF4", 0.99), "TXNL1": gene_reference("TXNL1", 0.4)}
    frozen = as_stored(
        sve.build_structural_evidence_snapshot(
            sv_evidence(regions=[], references=unscored), VERSIONS, captured_at=WHEN
        )
    )
    assert frozen["evidence"]["dosage"]["constrained_genes"] == [{"gene": "TCF4", "pli": 0.99}]
    still = {**unscored, "TCF4": gene_reference("TCF4", 0.93)}
    assert sve.diff_structural_evidence(frozen, sv_evidence(regions=[], references=still))["status"] == "current"
    tolerant = {**unscored, "TCF4": gene_reference("TCF4", 0.2)}
    diff = sve.diff_structural_evidence(frozen, sv_evidence(regions=[], references=tolerant))
    assert (diff["status"], diff["changed"]) == ("drifted", ["constrained_genes"])


def test_an_sv_no_longer_in_the_data_is_missing() -> None:
    diff = sve.diff_structural_evidence(frozen_snapshot(), None)
    assert diff["status"] == "variant_missing"
    assert diff["evidence_from"]["gene_symbols"] == ["TCF4", "TXNL1"]
    assert diff["evidence_to"] is None


@pytest.mark.parametrize(
    "unreadable",
    [
        ["a", "list"],
        {"evidence_hash": "h"},  # no evidence
        {"evidence": {"sv_type": "DEL"}},  # no hash
        {"evidence": "text", "evidence_hash": "h"},
    ],
)
def test_frozen_evidence_that_cannot_be_read_is_unknown_never_current(unreadable) -> None:
    # Unreadable is not unchanged: the gate must not pass it.
    assert sve.diff_structural_evidence(unreadable, sv_evidence())["status"] == "unknown"


def test_evidence_without_a_field_coga_freezes_cannot_be_compared() -> None:
    # Such a snapshot does not hold what the classification rested on, so it is never current.
    partial = frozen_snapshot()
    partial["evidence"].pop("dosage")
    assert sve.diff_structural_evidence(partial, sv_evidence())["status"] == "unknown"


def test_the_snapshot_names_the_caller_whose_row_it_was_frozen_from() -> None:
    assert sve.frozen_evidence_source(frozen_snapshot()) == "needlr"
    assert sve.frozen_evidence_source(frozen_snapshot(sv_record(source="sniffles"))) == "sniffles"
    for unreadable in (None, ["a", "list"], {"evidence": "text"}, {"evidence": {"source": 3}}):
        assert sve.frozen_evidence_source(unreadable) is None


def test_evidence_that_names_no_caller_cannot_be_compared() -> None:
    # Every snapshot CoGA froze names its caller. One that does not cannot say which
    # caller's row it is to be compared with, so it is never current.
    nameless = frozen_snapshot()
    nameless["evidence"].pop("source")
    assert sve.diff_structural_evidence(nameless, sv_evidence())["status"] == "unknown"
    assert sve.diff_structural_evidence(nameless, None)["status"] == "variant_missing"
