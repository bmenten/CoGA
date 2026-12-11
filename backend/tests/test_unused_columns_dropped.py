"""The schema keeps no column that nothing reads, and no writer fills one.

- Postgres: the baselines create no ``auth_login_attempts.last_success_at``, no
  ``small_variant_reviews.compound_het_partner_variant_keys`` and no
  ``structural_variant_reviews.variant_key``: the sign-out neither reads an SV review's key nor
  freezes it.
- ClickHouse: the variant tables are created without lifted-over positions, a sample type, the
  annotation index's transcript, SIFT and PolyPhen arrays and the SV calls' ``calls.gq``, and no
  writer names one.
- A manifest's ROI the import cannot resolve writes nothing to the family's metadata.

All values are synthetic.
"""

from __future__ import annotations

import asyncio
import re
import types
from pathlib import Path
from typing import Any

import pytest

from backend.tests._query_results import MappingRows
from backend.app.core.clickhouse import _parse_insert_query
from backend.app.core.postgres import _split_sql_script
from backend.app.services import clickhouse_variant_storage as cvs
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services import family_package_roi
from backend.app.services.signout_reviews import read_signout_reviews, reported_structural_variants
from backend.tests._signed_record_fixture import json_of
from backend.app.services import structural_variant_review_pg as svr
from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantCall,
    StructuralVariantRecord,
)

_SCHEMA_DIR = Path(__file__).resolve().parents[1] / "db" / "schema" / "postgres"

# The ClickHouse columns no code reads, per table (the suffix under the assembly).
_DROPPED = {
    "SNV_INDEL/variants/details": ("liftedOverChrom", "liftedOverPos"),
    "SNV_INDEL/variants/annotation_index": ("transcript_ids", "sift_terms", "polyphen_terms"),
    "SNV_INDEL/entries": ("sample_type",),
    "SNV_INDEL/entries_staging": ("sample_type",),
    "SV/entries": ("sample_type", "calls.gq"),
}


# --- Postgres: the baselines ------------------------------------------------------------------


def _baseline_statements() -> list[str]:
    return [
        " ".join(statement.split())
        for path in sorted(_SCHEMA_DIR.glob("*.sql"))
        for statement in _split_sql_script(path.read_text())
    ]


def _create_table(table: str) -> str:
    return next(s for s in _baseline_statements() if s.startswith(f"CREATE TABLE {table} "))


def _columns(create: str) -> set[str]:
    """The column names a ``CREATE TABLE`` statement defines (not its constraints)."""
    body = create[create.index("(") + 1 : create.rindex(")")]
    return {
        part.strip().split()[0]
        for part in re.split(r",(?![^(]*\))", body)
        if part.strip() and not part.strip().startswith(("CONSTRAINT", "PRIMARY KEY"))
    }


@pytest.mark.parametrize(
    ("table", "column"),
    [
        ("auth_login_attempts", "last_success_at"),
        ("small_variant_reviews", "compound_het_partner_variant_keys"),
        ("structural_variant_reviews", "variant_key"),
    ],
)
def test_the_baselines_create_no_column_nothing_reads(table: str, column: str) -> None:
    assert column not in _columns(_create_table(table))
    # Nor does any other statement name it (an index, a grant).
    assert not [s for s in _baseline_statements() if f"{table} " in s and re.search(rf"\b{column}\b", s)]


def test_the_columns_the_reviews_still_use_are_kept() -> None:
    small = _columns(_create_table("small_variant_reviews"))
    # A small-variant review's key is written and read; the pair's partners are kept by id.
    assert {"variant_key", "variant_id", "compound_het_partner_variant_ids"} <= small
    assert {"variant_id", "cnv_evidence_snapshot"} <= _columns(_create_table("structural_variant_reviews"))
    assert {"failure_count", "last_failure_at", "locked_until"} <= _columns(_create_table("auth_login_attempts"))
    assert not [s for s in _baseline_statements() if "idx_structural_variant_reviews_family_variant_key" in s]
    assert [s for s in _baseline_statements() if "idx_small_variant_reviews_family_variant_key" in s]


# --- Postgres: the readers of the SV review's key ----------------------------------------------


class _Session:
    """Answers every statement with ``rows`` and records its SQL."""

    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self.rows = rows or []
        self.sql: list[str] = []
        self.params: list[Any] = []
        self.commits = 0

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        self.sql.append(" ".join(str(statement).split()))
        self.params.append(params)
        return MappingRows(self.rows)

    async def commit(self) -> None:
        self.commits += 1


# An SV review as the table holds it: no ``variant_key``.
_SV_REVIEW = {
    "variant_id": "1-30000-31000-DEL---",
    "classification": "Pathogenic - class 5",
    "cnv_class": "cnv_class_5",
    "cnv_point_total": 1.0,
    "cnv_acmg": {"kind": "loss", "criteria": [], "point_total": 1.0},
    "tags": ["report"],
    "note": None,
    "cnv_evidence_snapshot": None,
}


def test_the_sign_out_freezes_each_reported_sv_without_reading_its_key() -> None:
    session = _Session([dict(_SV_REVIEW)])
    context = types.SimpleNamespace(family_uuid="00000000-0000-0000-0000-00000000f001", scope=AnalysisScope(), assembly_id=None, assembly_name=None)
    reviews = asyncio.run(read_signout_reviews(session, context, ()))  # type: ignore[arg-type]
    frozen = json_of(reported_structural_variants(reviews.structural))

    [_small, sql] = session.sql
    assert "FROM structural_variant_reviews" in sql and "variant_key" not in sql
    # Nor does the record hold the key.
    assert frozen == [
        {
            "variant_id": "1-30000-31000-DEL---",
            "classification": "Pathogenic - class 5",
            "cnv_class": "cnv_class_5",
            "cnv_point_total": 1.0,
            # The scoring as the review's own model holds it (CnvAcmgClassificationPayload).
            "cnv_acmg": {"kind": "loss", "criteria": [], "point_total": 1.0, "classification": None},
            "tags": ["report"],
            "note": None,
            "evidence_snapshot": None,
            "class_shown": "Pathogenic - class 5",
        }
    ]


def test_an_sv_review_is_read_without_the_key() -> None:
    session = _Session([{"id": "r-1", "analysis": "", **_SV_REVIEW}])
    row = asyncio.run(
        svr._fetch_scoped_review(
            session,
            family_uuid="00000000-0000-0000-0000-00000000f001",
            variant_id="1-30000-31000-DEL---",
            scope=AnalysisScope(),
        )
    ).own

    assert row is not None and row["variant_id"] == "1-30000-31000-DEL---"
    assert "FROM structural_variant_reviews" in session.sql[0] and "variant_key" not in session.sql[0]


# --- The manifest's ROI ------------------------------------------------------------------------


def _bundle(roi: str) -> Any:
    return types.SimpleNamespace(manifest=types.SimpleNamespace(roi=roi, metadata={}))


_FAMILY = types.SimpleNamespace(family_uuid="00000000-0000-0000-0000-00000000f001", assembly_id="00000000-0000-0000-0000-0000000000a1")


def test_an_roi_the_import_cannot_resolve_writes_nothing_to_the_familys_metadata() -> None:
    # No gene of the assembly has the name: nothing is written to the family's metadata, which no
    # screen or check read. (Its region of interest is cleared, and the import warns of it:
    # test_manifest_roi_unresolved.py.)
    session = _Session([])
    asyncio.run(family_package_roi._apply_manifest_roi(session, bundle=_bundle("NOT_A_GENE"), context=_FAMILY))

    [update] = [sql for sql in session.sql if "families" in sql and not sql.startswith("SELECT")]
    assert update.startswith("UPDATE families SET roi_query = :query") and "metadata" not in update
    assert "unresolved_roi" not in " ".join(session.sql)


def test_an_roi_the_import_resolves_is_the_familys() -> None:
    session = _Session([])
    asyncio.run(family_package_roi._apply_manifest_roi(session, bundle=_bundle("chr1:1000-2000"), context=_FAMILY))

    [update] = [sql for sql in session.sql if sql.startswith("UPDATE families")]
    assert "SET roi_query = :query" in update and "metadata" not in update
    assert session.params[-1]["chr"] == "1" and (session.params[-1]["start"], session.params[-1]["end"]) == (1000, 2000)


# --- ClickHouse: the tables and their writers ----------------------------------------------------


def _recording():
    statements: list[tuple[str, Any]] = []

    async def fake_execute(query: str, params: Any = None, data: Any = None) -> Any:
        statements.append((" ".join(query.split()), data if data is not None else params))
        return []

    return statements, fake_execute


def _create_statements(statements: list[tuple[str, Any]]) -> dict[str, str]:
    return {
        sql.split("`")[1].split("/", 1)[1]: sql
        for sql, _params in statements
        if sql.startswith("CREATE TABLE IF NOT EXISTS")
    }


def test_the_variant_tables_are_created_without_the_unused_columns(monkeypatch) -> None:
    from backend.app.services import clickhouse_variant_ddl

    statements, fake_execute = _recording()
    monkeypatch.setattr(cvs, "_execute", fake_execute)
    monkeypatch.setattr(clickhouse_variant_ddl, "_execute", fake_execute)
    monkeypatch.setattr(clickhouse_variant_ddl, "_ensured_variant_table_assemblies", set())

    asyncio.run(cvs.ensure_clickhouse_variant_tables("GRCh38"))

    creates = _create_statements(statements)
    for table, columns in _DROPPED.items():
        assert not [column for column in columns if f"`{column}`" in creates[table]], table
    # The small variants' genotype quality is a call's own and stays.
    assert "`calls.gq` Array(Nullable(UInt16))" in creates["SNV_INDEL/entries"]
    assert "sample_type" not in cvs.SMALL_VARIANT_ENTRY_COLUMNS


def _small_record() -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id="1-3000-G-A",
        chr="1",
        start=3000,
        end=3000,
        ref="G",
        alt="A",
        source="clair3",
        rsid=None,
        filters=["PASS"],
        gene_symbols=["GENE1"],
        annotations=[
            {"gene": "GENE1", "transcript_id": "ENST0001", "sift": "deleterious", "polyphen": "benign"}
        ],
        calls=[SmallVariantCall(sample="S1", gt="0/1", gq=40, dp=30, af=[], ad=[15, 15], ps=None)],
    )


def _sv_record() -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id="1-30000-31000-DEL---",
        chr="1",
        start=30000,
        end=31000,
        sv_type="DEL",
        source="sniffles",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-1000,
        filters=["PASS"],
        gene_symbols=["GENE1"],
        annotations=[],
        calls=[StructuralVariantCall(sample="S1", gt="0/1", qual=50.0, read_support=12, filter="PASS")],
    )


def test_no_writer_names_a_dropped_column_and_each_row_fills_the_columns_it_names(monkeypatch) -> None:
    from backend.app.services import clickhouse_variant_ddl

    statements, fake_execute = _recording()
    monkeypatch.setattr(cvs, "_execute", fake_execute)
    monkeypatch.setattr(clickhouse_variant_ddl, "_execute", fake_execute)

    async def ensured(_assembly: str) -> None:
        return None

    monkeypatch.setattr(cvs, "ensure_clickhouse_variant_tables", ensured)
    monkeypatch.setattr(clickhouse_variant_ddl, "ensure_clickhouse_variant_tables", ensured)

    async def write() -> None:
        await cvs.insert_small_variant_records("GRCh38", "fam-1", ["project-1"], [_small_record()])
        await cvs.insert_structural_variant_records("GRCh38", "fam-1", ["project-1"], [_sv_record()])
        # A per-sample upload's rows, staged for its rewrite.
        await cvs.insert_small_variant_records("GRCh38", "fam-1", ["project-1"], [_small_record()], staged_from=0)

    asyncio.run(write())

    inserts = [(sql, data) for sql, data in statements if sql.startswith("INSERT INTO") and isinstance(data, list)]
    written: dict[str, list[str]] = {}
    for sql, rows in inserts:
        table, _database, columns = _parse_insert_query(sql)
        suffix = table.split("/", 1)[1]
        written.setdefault(suffix, columns)
        assert all(len(row) == len(columns) for row in rows), suffix
        assert not [column for column in _DROPPED.get(suffix, ()) if column in columns], suffix
    assert {
        "SNV_INDEL/variants/details",
        "SNV_INDEL/variants/annotation_index",
        "SNV_INDEL/entries",
        "SNV_INDEL/entries_staging",
        "SV/entries",
    } <= set(written)


def test_the_row_builders_fill_no_dropped_column() -> None:
    from backend.app.services.clickhouse_variant_rows import _small_variant_entry_rows, _structural_variant_entry_rows

    details, entries, _annotations, index, _genes = _small_variant_entry_rows("GRCh38", "fam-1", ["p1"], [_small_record()])
    # The insert columns, in order: no lifted-over position, no sample type, no index arrays
    # of transcripts, SIFT or PolyPhen terms.
    assert len(details[0]) == 10
    assert entries[0][6] != "WGS" and "WGS" not in entries[0]
    assert len(entries[0]) == len(cvs.SMALL_VARIANT_ENTRY_COLUMNS)
    assert ["ENST0001"] not in index[0] and ["deleterious"] not in index[0] and ["benign"] not in index[0]
    _details, _lookups, sv_entries = _structural_variant_entry_rows("GRCh38", "fam-1", ["p1"], [_sv_record()])
    assert "WGS" not in sv_entries[0]
