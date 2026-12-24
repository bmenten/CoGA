"""Gene-panel coordinates are resolved and stored per assembly (TF-06 H12).

A panel is a gene list; its coordinates depend on the assembly. A gene is resolved in every
assembly that has it, each region is stored with its assembly, PanelApp's coordinates are kept
for the assembly requested only, and the family filter (``_fetch_panel_constraints``) reads
the panel's genes, the regions stored for the family's own assembly and the genes' loci in
that assembly's gene reference.
Without a resolved assembly it reads no coordinates at all, as no stored region can be trusted
then (test_panel_resolution_cache.py). The real-database behaviour (storage and the family
filter) is covered by ``integration/test_panel_regions_per_assembly.py``.
"""

from __future__ import annotations

import asyncio
import types
from datetime import datetime, timezone

import pytest

from backend.app.schemas import GeneLocation, PanelAppImportRequest
from backend.app.services import panel_panelapp_mendeliome as ppm
from backend.app.services.clickhouse_family_panels import (
    _fetch_gene_loci_for_terms,
    _fetch_panel_constraints,
)
from backend.app.services.panel_catalog import _PanelMember
from backend.app.services.panel_gene_regions import _resolve_gene_regions, _resolved_gene_count
from backend.app.services.panel_metadata_service import _replace_panel_members
from backend.app.services.panelapp_service import PanelAppImportContent
from backend.tests._gene_name_fakes import serve_gene_names

GRCH38 = "11111111-1111-1111-1111-111111111111"
T2T = "22222222-2222-2222-2222-222222222222"
PANEL = "33333333-3333-3333-3333-333333333333"


@pytest.fixture(autouse=True)
def _no_gene_is_renamed(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)


class _Result:
    def __init__(self, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def one(self):
        return self._rows[0]

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._scalar


def _gene_row(symbol, assembly_id, assembly_name, chr_, start, end):
    return {
        "symbol_key": symbol.upper(),
        "assembly_id": assembly_id,
        "assembly_name": assembly_name,
        "chr": chr_,
        "start": start,
        "end": end,
    }


_GENE_ROWS = [
    # Deliberately T2T first: the result must still list GRCh38 first.
    _gene_row("BRCA1", T2T, "T2T-CHM13v2.0", "17", 44_000_000, 44_100_000),
    _gene_row("BRCA1", GRCH38, "GRCh38", "17", 43_044_295, 43_125_483),
    _gene_row("TTN", GRCH38, "GRCh38", "2", 178_525_989, 178_830_802),
]


class _PanelSession:
    """Answers the SQL a panel create/import issues; records the region inserts."""

    def __init__(self, *, loaded_assemblies=None) -> None:
        self.loaded = loaded_assemblies or {"GRCh38": GRCH38, "T2T-CHM13v2.0": T2T}
        self.inserted_regions: list[dict] = []
        self.panel_row = {
            "id": PANEL,
            "name": "PanelApp 245",
            "version": 1,
            "created_by": "44444444-4444-4444-4444-444444444444",
            "created_at": datetime(2026, 9, 28, tzinfo=timezone.utc),
            "description": "Imported",
            "source": "panelapp",
            "external_id": "245",
            "external_version": "3.1",
            "external_url": "https://panelapp.example/245",
            "source_updated_at": None,
            "source_metadata": {},
            "created_by_email": "admin@example.org",
        }

    async def execute(self, statement, params=None):
        sql = str(statement)
        if "FROM assemblies WHERE assembly_name" in sql:
            return _Result(scalar=self.loaded.get(params["name"]))
        if "FROM genes g" in sql:
            wanted = set(params["symbols"])
            return _Result(rows=[row for row in _GENE_ROWS if row["symbol_key"] in wanted])
        if "INSERT INTO gene_panel_regions" in sql:
            self.inserted_regions.extend(params)
            return _Result()
        if "RETURNING" in sql or "FROM gene_panels gp" in sql:
            return _Result(rows=[self.panel_row])
        return _Result()

    async def commit(self) -> None:
        return None


def test_a_gene_is_resolved_in_every_assembly_that_has_it() -> None:
    resolution = asyncio.run(_resolve_gene_regions(_PanelSession(), ["BRCA1", "TTN", "NOPE"]))
    regions = resolution.regions

    assert resolution.missing == ["NOPE"]
    assert [(r.gene, r.assembly, r.chr, r.start) for r in regions] == [
        ("BRCA1", "GRCh38", "17", 43_044_295),
        ("BRCA1", "T2T-CHM13v2.0", "17", 44_000_000),
        ("TTN", "GRCh38", "2", 178_525_989),
    ]
    assert all(region.assembly_id for region in regions)
    # Counts speak of genes, not of per-assembly rows.
    assert _resolved_gene_count(regions) == 2


def test_regions_are_stored_with_their_assembly() -> None:
    session = _PanelSession()
    regions = asyncio.run(_resolve_gene_regions(session, ["BRCA1"])).regions
    unscoped = GeneLocation(gene="LOOSE", chr="1", start=1, end=2)

    asyncio.run(
        _replace_panel_members(
            session, panel_id=PANEL, members=[_PanelMember("BRCA1")], regions=[*regions, unscoped]
        )
    )

    assert {(row["gene"], row["assembly_id"]) for row in session.inserted_regions} == {
        ("BRCA1", GRCH38),
        ("BRCA1", T2T),
    }, "a region without an assembly cannot be scoped, so it is not stored"


def _import(monkeypatch, session, *, assembly="GRCh38"):
    content = PanelAppImportContent(
        genes=["BRCA1", "TTN"],
        gene_symbols={},
        regions=[
            # PanelApp's own coordinates for a gene, and a region entity with no gene record.
            GeneLocation(gene="BRCA1", chr="17", start=43_000_000, end=43_200_000),
            GeneLocation(gene="ISCA-37404-Loss", chr="22", start=18_900_000, end=21_500_000),
        ],
        metadata={},
    )

    async def _fetch(panelapp_id, version=None):
        return {"id": 245, "name": "Hereditary cancer", "version": "3.1"}

    monkeypatch.setattr(ppm, "fetch_panelapp_panel", _fetch)
    monkeypatch.setattr(ppm, "extract_panelapp_import_content", lambda payload, **kwargs: content)
    request = PanelAppImportRequest(panelapp_id=245, assembly=assembly)
    user = types.SimpleNamespace(id="44444444-4444-4444-4444-444444444444", email="a@x.org", role="admin")
    return asyncio.run(ppm.import_panelapp_panel_data(session, request, user))


def test_panelapp_coordinates_are_kept_for_the_requested_assembly_only(monkeypatch) -> None:
    session = _PanelSession()
    out = _import(monkeypatch, session)

    stored = {(row["gene"], row["assembly_id"], row["start"]) for row in session.inserted_regions}
    assert stored == {
        # PanelApp's GRCh38 coordinates win for GRCh38 ...
        ("BRCA1", GRCH38, 43_000_000),
        ("ISCA-37404-Loss", GRCH38, 18_900_000),
        # ... every other gene/assembly pair comes from the gene reference.
        ("BRCA1", T2T, 44_000_000),
        ("TTN", GRCH38, 178_525_989),
    }
    assert out.missing_genes == []
    assert "not kept" not in out.message


def test_panelapp_coordinates_for_an_unloaded_assembly_are_not_kept(monkeypatch) -> None:
    # GRCh37 coordinates apply to no family here; stored assembly-less they would be
    # applied to every family's filter.
    session = _PanelSession()
    out = _import(monkeypatch, session, assembly="GRCh37")

    stored = {(row["gene"], row["assembly_id"]) for row in session.inserted_regions}
    assert stored == {("BRCA1", GRCH38), ("BRCA1", T2T), ("TTN", GRCH38)}
    assert "GRCh37 coordinates were not kept" in out.message


# --- the family filter reads the family's own assembly ----------------------------------------


class _MappingResult:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self):
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows

    def scalar_one_or_none(self) -> object | None:
        return self._rows[0] if self._rows else None


class _PanelConstraintSession:
    def __init__(self) -> None:
        self.statements: list[str] = []

    async def execute(self, statement, params: dict[str, object]):
        sql = str(statement)
        self.statements.append(sql)
        if "FROM gene_panel_genes" in sql:
            return _MappingResult([{"gene": "GENE1", "symbol": None}])
        if "FROM gene_panel_regions" in sql:
            return _MappingResult([{"gene": "GENE1", "chr": "1", "start": 10, "end": 20}])
        if "FROM genes" in sql:
            return _MappingResult([{"chr": "2", "start": 100, "end": 200, "hgnc_symbol": "GENE1", "gene_id": "ENST01", "ensembl_gene_id": None}])
        return _MappingResult([])


@pytest.mark.asyncio
async def test_panel_constraints_include_family_assembly_gene_regions() -> None:
    session = _PanelConstraintSession()

    constraints = await _fetch_panel_constraints(
        session,
        "d67e635c-7d98-4495-8b3c-153f5007561b",
        assembly_id="5ddde908-e97d-4f60-95cb-3a6f9f8173d3",
    )

    assert constraints.genes == ("GENE1",)
    assert [(region.chr, region.start, region.end) for region in constraints.regions] == [
        ("1", 10, 20),
        ("2", 100, 200),
    ]
    assert any("FROM genes" in statement for statement in session.statements)
    # Stored regions are read for the family's own assembly only.
    stored = next(s for s in session.statements if "FROM gene_panel_regions" in s)
    assert "assembly_id = CAST(:assembly_id AS uuid)" in stored


class _EnsemblPanelSession:
    """A panel that names BRCA1 by its Ensembl gene ID and TTN by its symbol; records what the
    gene-reference lookup is asked."""

    def __init__(self) -> None:
        self.lookups: list[tuple[str, dict[str, object]]] = []

    async def execute(self, statement, params: dict[str, object]):
        sql = str(statement)
        if "FROM gene_panel_genes" in sql:
            return _MappingResult(
                [{"gene": "ENSG00000012048", "symbol": "BRCA1"}, {"gene": "TTN", "symbol": None}]
            )
        if "FROM gene_panel_regions" in sql:
            return _MappingResult([{"gene": "ENSG00000012048", "chr": "17", "start": 10, "end": 20}])
        if "FROM genes" in sql:
            self.lookups.append((sql, dict(params)))
            return _MappingResult([])
        return _MappingResult([])


@pytest.mark.asyncio
async def test_an_ensembl_gene_id_is_matched_by_id_and_symbol_and_its_loci_read_by_id() -> None:
    session = _EnsemblPanelSession()

    constraints = await _fetch_panel_constraints(
        session,
        "d67e635c-7d98-4495-8b3c-153f5007561b",
        assembly_id="5ddde908-e97d-4f60-95cb-3a6f9f8173d3",
    )

    # The variants' annotations are matched on the ID and on its symbol (an SV's annotation
    # names genes by symbol only).
    assert constraints.genes == ("ENSG00000012048", "TTN", "BRCA1")
    [(sql, params)] = session.lookups
    # The loci: by the ID, and by the symbol only among genes the reference gives no Ensembl
    # ID; the symbol is no term of its own, which would read another gene of that symbol.
    assert params["terms"] == ["ENSG00000012048", "TTN"]
    assert params["ensembl_gene_ids"] == ["ENSG00000012048"]
    assert params["stand_in_symbols"] == ["BRCA1"]
    assert "(extra ->> 'ensembl_gene_id') = ANY(CAST(:ensembl_gene_ids AS text[]))" in sql
    assert (
        "(upper(hgnc_symbol) = ANY(CAST(:stand_in_symbols AS text[])) "
        "AND (extra ->> 'ensembl_gene_id') IS NULL)"
    ) in sql


@pytest.mark.asyncio
async def test_a_panel_of_symbols_alone_reads_no_ensembl_gene_id() -> None:
    session = _EnsemblPanelSession()

    await _fetch_gene_loci_for_terms(session, terms=["BRCA1", "TTN"], assembly_id=None)

    [(sql, params)] = session.lookups
    assert "ensembl_gene_id" not in sql.split("WHERE")[1]
    assert set(params) == {"terms"}
