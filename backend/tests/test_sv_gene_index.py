"""The family's SV→gene index: what is read into it, when it is built again and how it is read back.

ClickHouse, the transcripts and Postgres are stood in for here; ``test_sv_second_hit_integration.py``
builds and reads the index on the real stores. The families and the SVs are synthetic.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.services import sv_gene_index_service as index
from backend.app.services.clickhouse_variant_records import RelativeSvCall, StructuralVariantRecord
from backend.app.services.sv_gene_index_service import GeneSv, IndexedSv, SvGenesUnknown
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.tests._second_hit_fakes import family, in_gene

FAMILY = family("PROBAND", parents={"PROBAND": ["MOTHER"]})


def _row(key: int = 11, *, calls: Sequence[tuple[Any, ...]] = (("PROBAND", "0|1", 9, "PASS", 1000, 1),), **fields: Any) -> tuple[Any, ...]:
    """An SV as the scan selects it; ``calls`` are (sample, genotype, reads, filter, phase set, copies)."""
    values = {
        "id": f"1-{key}-DEL", "type": "DEL", "chrom": "chr1", "start": 100, "end": 200, "source": "needlr",
        "af": 0.002, "sv_len": -100, "remote_chrom": None, "remote_start": None, **fields,
    }
    return (key, *values.values(), *(list(column) for column in zip(*calls)))


class _Session:
    """Postgres as the index uses it: the status it holds, and each statement run."""

    def __init__(self, *, current: bool = False, in_savepoint: bool = False) -> None:
        self.current = current
        self.in_savepoint = in_savepoint
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0
        self.rows: list[tuple[Any, ...]] = []

    async def execute(self, statement: Any, params: Any = None) -> Any:
        sql = " ".join(str(statement).split())
        self.executed.append((sql, params))
        return SimpleNamespace(one=lambda: ("2 2026-12-01", self.current), all=lambda: self.rows)

    def in_nested_transaction(self) -> bool:
        return self.in_savepoint

    async def commit(self) -> None:
        self.commits += 1

    def written(self, table: str) -> list[dict[str, Any]]:
        return [
            row
            for sql, params in self.executed
            if sql.startswith(f"INSERT INTO {table} ")
            for row in (params if isinstance(params, list) else [params])
        ]


def _build(
    monkeypatch: pytest.MonkeyPatch,
    session: _Session,
    rows: Sequence[tuple[Any, ...]],
    *,
    genes: dict[str, list[Any]] | None = None,
    transcripts: bool = True,
) -> dict[str, Any]:
    """Run the lazy build over the SV ``rows``, each in the ``genes`` of its variant ID (GENEA)."""
    seen: dict[str, Any] = {"scans": 0}

    async def tables(_assembly: str) -> None:
        return None

    async def version(assembly: str, family_uuid: str) -> str:
        assert (assembly, family_uuid) == ("GRCh38", "family-uuid")
        return "3:9"

    async def scan(_query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        assert params == {"family_guid": "family-uuid"}
        seen["scans"] += 1
        return list(rows)

    async def longest(_session: Any, _assembly: str) -> int | None:
        return 1_000 if transcripts else None

    async def locations(_session: Any, *, assembly_id: str, records: Sequence[StructuralVariantRecord]) -> Any:
        placed = genes or {}
        return {
            record.variant_id: SvGeneLocation("exonic", placed.get(record.variant_id, [in_gene(2)]))
            for record in records
        }

    async def family_calls(_context: Any, records: Sequence[StructuralVariantRecord], samples: Any) -> Any:
        seen["samples"] = samples
        own = RelativeSvCall(sample="MOTHER", variant_id="1-110-200-DEL", start=110, end=200)
        return [replace(record, relative_calls=(own,)) for record in records]

    monkeypatch.setattr(index, "ensure_clickhouse_variant_tables", tables)
    monkeypatch.setattr(index, "get_family_structural_variant_data_version", version)
    monkeypatch.setattr(index, "execute_clickhouse", scan)
    monkeypatch.setattr(index, "longest_transcript", longest)
    monkeypatch.setattr(index, "fetch_sv_gene_locations", locations)
    monkeypatch.setattr(index, "with_family_calls", family_calls)
    asyncio.run(index.ensure_family_sv_gene_index(session, FAMILY))  # type: ignore[arg-type]
    return seen


def test_an_index_built_from_the_current_svs_and_genes_is_reused(monkeypatch) -> None:
    session = _Session(current=True)
    assert _build(monkeypatch, session, [_row()])["scans"] == 0
    [(sql, params)] = session.executed
    # It is current only by both: the family's SVs and the assembly's gene reference.
    assert "built.sv_data_version IS NOT DISTINCT FROM" in sql
    assert "built.gene_reference IS NOT DISTINCT FROM" in sql
    assert params == {"assembly_id": "assembly-uuid", "fid": "family-uuid", "sv_data_version": "3:9"}


def test_an_index_out_of_date_is_replaced_and_stamped_with_what_it_was_built_from(monkeypatch) -> None:
    session = _Session()
    assert _build(monkeypatch, session, [_row()])["scans"] == 1
    statements = [sql.split(" WHERE")[0].split("(")[0].strip() for sql, _params in session.executed[1:]]
    assert statements == [
        "SELECT pg_advisory_xact_lock",
        "DELETE FROM family_sv_gene_index_status",  # the rest goes with it
        "INSERT INTO family_sv_gene_index_status",
        "INSERT INTO family_sv_gene_index_svs",
        "INSERT INTO family_sv_gene_index",
    ]
    assert session.written("family_sv_gene_index_status") == [
        {"fid": "family-uuid", "sv_data_version": "3:9", "gene_reference": "2 2026-12-01"}
    ]
    assert session.commits == 1


def test_an_index_built_inside_a_callers_savepoint_leaves_the_transaction_open(monkeypatch) -> None:
    """A sign-out reads the couple's SVs while it holds the family's locks: a commit would let them go."""
    session = _Session(in_savepoint=True)
    assert _build(monkeypatch, session, [_row()])["scans"] == 1
    assert session.written("family_sv_gene_index_status") and session.commits == 0


def test_each_sv_is_stored_once_and_read_back_as_it_was(monkeypatch) -> None:
    session = _Session()
    rows = [
        _row(
            11,
            calls=[("PROBAND", "0|1", 9, " LowQual ", 1000, 1), ("MOTHER", "./.", 0, None, None, None)],
        ),
        _row(2**63 + 5, id="1-9-BND", type="BND", af=None, sv_len=None, remote_chrom="chr7", remote_start=70),
        _row(13, id="1-13-OUT"),  # outside every gene
        _row(14, id="1-14-NONE", calls=[("PROBAND", "0/0", 0, None, None, None)]),  # carried by nobody
    ]
    seen = _build(
        monkeypatch, session, rows, genes={"1-11-DEL": [in_gene(2), in_gene(introns=[1], gene="geneB")], "1-13-OUT": []}
    )
    # A relative's own call is looked for in every sample the family's SVs name.
    assert seen["samples"] == {"PROBAND", "MOTHER"}

    svs = session.written("family_sv_gene_index_svs")
    hits = session.written("family_sv_gene_index")
    assert [(row["gene"], row["number"]) for row in hits] == [("GENEA", 0), ("GENEA", 1), ("GENEB", 0)]
    stored = {row["number"]: json.loads(row["sv"]) for row in svs}
    session.rows = [(row["gene"], row["number"], json.loads(row["overlap"]), stored[row["number"]]) for row in hits]
    read = asyncio.run(index.read_gene_svs(session, family_uuid="family-uuid", genes=None))  # type: ignore[arg-type]

    [deletion, breakend] = read["GENEA"]
    assert deletion.sv.record == replace(
        index._scanned_sv(rows[0]).record,
        relative_calls=(RelativeSvCall(sample="MOTHER", variant_id="1-110-200-DEL", start=110, end=200),),
    )
    assert (deletion.sv.record.chr, deletion.sv.record.calls[0].filter, deletion.sv.population_af) == ("1", "LowQual", 0.002)
    assert (breakend.sv.record.variant_key, breakend.sv.record.remote_chr, breakend.sv.record.remote_start) == (
        2**63 + 5, "7", 70,
    )
    assert breakend.sv.population_af is None
    assert read["GENEB"] == [GeneSv(sv=deletion.sv, overlap=in_gene(introns=[1], gene="geneB"))]


def test_svs_without_a_gene_reference_have_no_known_genes(monkeypatch) -> None:
    session = _Session()
    with pytest.raises(SvGenesUnknown):
        _build(monkeypatch, session, [_row()], transcripts=False)
    # Nothing is stored that would read as "no gene hit".
    assert session.commits == 0
    # A family without an SV has none in any gene, whatever the reference.
    _build(monkeypatch, session, [], transcripts=False)
    assert session.written("family_sv_gene_index") == []
    assert session.commits == 1


def test_a_family_without_an_assembly_has_no_index(monkeypatch) -> None:
    session = _Session()
    asyncio.run(index.ensure_family_sv_gene_index(session, replace(FAMILY, assembly_id=None)))  # type: ignore[arg-type]
    assert session.executed == []


def test_the_genes_asked_for_go_as_one_parameter() -> None:
    session = _Session()
    asyncio.run(index.read_gene_svs(session, family_uuid="family-uuid", genes={"brca2", "BRCA2", "FGR"}))  # type: ignore[arg-type]
    # A CSV export's genes can pass the 32,767 parameters asyncpg takes in one statement.
    [(sql, params)] = session.executed
    assert "gene_symbol = ANY(CAST(:genes AS text[]))" in sql
    assert params == {"fid": "family-uuid", "genes": ["BRCA2", "FGR"]}


def test_no_gene_asked_reads_nothing() -> None:
    session = _Session()
    assert asyncio.run(index.read_gene_svs(session, family_uuid="family-uuid", genes=set())) == {}  # type: ignore[arg-type]
    assert session.executed == []


def test_an_indexed_sv_is_its_record_and_its_frequency() -> None:
    scanned = index._scanned_sv(_row(calls=[("PROBAND", "0/1", None, "", None, None)]))
    assert isinstance(scanned, IndexedSv)
    [call] = scanned.record.calls
    assert (call.read_support, call.filter, call.phase_set, call.copy_number) == (None, None, None, None)
