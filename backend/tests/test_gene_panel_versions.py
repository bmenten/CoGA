from __future__ import annotations

import asyncio
import json
import types
import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from fastapi import HTTPException

from backend.tests._query_results import SingleRow
from backend.tests._second_hit_fakes import NO_SVS
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE
from backend.app.schemas import GeneLocation, GenePanelCreate, GenePanelUpdate, PanelAppImportRequest
from backend.app.services import (
    panel_catalog,
    panel_gene_regions,
    panel_metadata_service as pms,
    panel_panelapp_mendeliome as ppm,
)
from backend.app.services import variant_ranking_cache as vrc
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services.panelapp_service import PanelAppImportContent
from backend.tests._gene_name_fakes import serve_gene_names


@pytest.fixture(autouse=True)
def _no_gene_is_renamed(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)


def _admin():
    return types.SimpleNamespace(role="admin", id=str(uuid.uuid4()), email="admin@x.org")


def test_mendeliome_predicates_are_causal_plus_associated() -> None:
    # The clinical choice: disease-causing + disease-associated, excluding risk modifiers.
    assert ppm._MENDELIOME_PREDICATES == ("causes", "gene_associated_with_condition")


class _Session:
    def __init__(self, row):
        self._row = row

    async def execute(self, *args, **kwargs):
        return SingleRow(self._row)


def test_update_panel_data_404_when_missing() -> None:
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            pms.update_panel_data(
                _Session(None), str(uuid.uuid4()), GenePanelUpdate(genes=["BRCA1"]), _admin()
            )
        )
    assert excinfo.value.status_code == 404


def test_regenerate_mendeliome_409_without_monarch(monkeypatch) -> None:
    async def _empty(session):
        return [], None

    monkeypatch.setattr(ppm, "_select_mendeliome_genes", _empty)
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(ppm.regenerate_mendeliome(_Session(None), _admin()))
    assert excinfo.value.status_code == 409


def test_non_admin_cannot_regenerate_or_update() -> None:
    viewer = types.SimpleNamespace(role="viewer", id=str(uuid.uuid4()), email="v@x.org")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(ppm.regenerate_mendeliome(_Session(None), viewer))
    assert excinfo.value.status_code == 403
    with pytest.raises(HTTPException) as excinfo2:
        asyncio.run(
            pms.update_panel_data(
                _Session(None), str(uuid.uuid4()), GenePanelUpdate(genes=[]), viewer
            )
        )
    assert excinfo2.value.status_code == 403


# ---------------------------------------------------------------------------
# The version history (REQ-CARR-003): what is archived, when, and how it reads back.
# The same, on the real schema: integration/test_gene_panel_version_history.py.
# ---------------------------------------------------------------------------

GRCH38 = "11111111-1111-1111-1111-111111111111"
T2T = "22222222-2222-2222-2222-222222222222"
_ARCHIVED_AT = datetime(2026, 10, 8, 12, 0, tzinfo=timezone.utc)
_ASSEMBLY_NAMES = {GRCH38: "GRCh38", T2T: "T2T-CHM13v2.0"}

# The gene reference `_resolve_gene_regions` reads: BRCA1 in two assemblies. GRCh38's is
# GENCODE's, which gives each gene its Ensembl gene ID; T2T's is RefSeq-derived, which gives none.
_BRCA1_ID = "ENSG00000012048"
_TTN_ID = "ENSG00000155657"
_CFTR_ID = "ENSG00000001626"
_REFERENCE_GENES = [
    ("BRCA1", GRCH38, "17", 43_044_295, 43_125_483, _BRCA1_ID),
    ("BRCA1", T2T, "17", 44_000_000, 44_100_000, None),
    ("TTN", GRCH38, "2", 178_525_989, 178_830_802, _TTN_ID),
    ("CFTR", GRCH38, "7", 117_480_025, 117_668_665, _CFTR_ID),
]

# A parameter of an UPDATE of gene_panels, and the column it sets.
_UPDATED_COLUMN = {
    "version": "version",
    "description": "description",
    "name": "name",
    "external_id": "external_id",
    "external_version": "external_version",
    "release": "external_version",
    "external_url": "external_url",
    "source_updated_at": "source_updated_at",
    "now": "source_updated_at",
    "source_metadata": "source_metadata",
    "source_metadata_json": "source_metadata",
}


_JSONB_COLUMNS = ("genes", "gene_symbols", "regions", "source_metadata")


def _decoded(row: dict[str, Any]) -> dict[str, Any]:
    """A stored row as the driver reads it: each jsonb column decoded from the text bound."""
    return {key: json.loads(value) if key in _JSONB_COLUMNS and isinstance(value, str) else value for key, value in row.items()}


class _Rows:
    def __init__(self, rows: list[dict[str, Any]] | None = None, scalar: Any = None) -> None:
        self._rows = [dict(row) for row in rows or []]
        self._scalar = scalar

    def mappings(self) -> _Rows:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def one(self) -> dict[str, Any]:
        assert len(self._rows) == 1
        return self._rows[0]

    def scalar(self) -> Any:
        return self._scalar

    def scalar_one_or_none(self) -> Any:
        return self._scalar


class _PanelDb:
    """The panel tables in memory, answering the statements the panel service sends.

    jsonb comes back decoded, as the application's asyncpg connection returns it: a column is
    stored as the JSON text the service binds and read back as the value it holds. A statement
    this stand-in does not know fails the test rather than answering nothing.
    """

    def __init__(self, admin: Any, *, monarch: tuple[list[str], str] | None = None) -> None:
        self.emails = {admin.id: admin.email}
        self.monarch = monarch
        self.reference_genes = list(_REFERENCE_GENES)
        self.panels: dict[str, dict[str, Any]] = {}
        self.genes: dict[str, list[str]] = {}
        # gene_panel_genes.symbol: the symbol of each gene named by its Ensembl gene ID.
        self.symbols: dict[str, dict[str, str]] = {}
        self.regions: dict[str, list[dict[str, Any]]] = {}
        self.versions: list[dict[str, Any]] = []
        self.statements: list[str] = []
        self.fail_on: str | None = None

    def writes(self, since: int = 0) -> list[str]:
        """The writes sent (from statement ``since`` on), each as its verb and table, and
        the commits."""
        writes = []
        for sql in self.statements[since:]:
            words = sql.split()
            if words[0] == "SELECT":
                continue
            writes.append(" ".join(words[:2] if words[0] == "UPDATE" else words[:3]))
        return writes

    def add_panel(self, *, name: str, source: str, version: int, genes: list[str]) -> str:
        panel_id = str(uuid.uuid4())
        self.panels[panel_id] = {
            "id": panel_id,
            "name": name,
            "description": None,
            "source": source,
            "external_id": None,
            "external_selection": None,
            "external_version": None,
            "external_url": None,
            "source_updated_at": None,
            "source_metadata": "{}",
            "version": version,
            "created_by": next(iter(self.emails)),
            "created_at": _ARCHIVED_AT,
        }
        self.genes[panel_id] = list(genes)
        self.regions[panel_id] = []
        return panel_id

    async def commit(self) -> None:
        self.statements.append("COMMIT")

    async def execute(self, statement: Any, params: Any = None) -> _Rows:
        sql = " ".join(str(statement).split())
        self.statements.append(sql)
        if self.fail_on and sql.startswith(self.fail_on):
            raise RuntimeError(f"simulated failure: {self.fail_on}")
        return self._read(sql, params) if sql.startswith("SELECT") else self._write(sql, params)

    def _panel_row(self, panel_id: str) -> dict[str, Any]:
        row = _decoded(self.panels[panel_id])
        row["created_by_email"] = self.emails.get(row["created_by"])
        return row

    def _write(self, sql: str, params: Any) -> _Rows:
        if sql.startswith("INSERT INTO gene_panel_versions"):
            self.versions.append({**params, "created_at": _ARCHIVED_AT})
            return _Rows()
        if sql.startswith("INSERT INTO gene_panels"):
            panel_id = str(uuid.uuid4())
            self.panels[panel_id] = {
                "id": panel_id,
                "name": params["name"],
                "description": params.get("description"),
                "source": params.get("source") or ("panelapp" if "'panelapp'" in sql else "local"),
                "external_id": params.get("external_id"),
                "external_selection": params.get("external_selection"),
                "external_version": params.get("external_version"),
                "external_url": params.get("external_url"),
                "source_updated_at": params.get("source_updated_at"),
                "source_metadata": params.get("source_metadata") or params.get("source_metadata_json") or "{}",
                "version": 1,
                "created_by": params["created_by"],
                "created_at": params["created_at"],
            }
            return _Rows([self._panel_row(panel_id)])
        if sql.startswith("UPDATE gene_panels"):
            panel = self.panels[params["panel_id"]]
            for name, value in params.items():
                if name != "panel_id":
                    panel[_UPDATED_COLUMN[name]] = value
            return _Rows([self._panel_row(params["panel_id"])] if "RETURNING" in sql else [])
        if sql.startswith("DELETE FROM gene_panel_genes"):
            self.genes[params["panel_id"]] = []
            self.symbols[params["panel_id"]] = {}
            return _Rows()
        if sql.startswith("DELETE FROM gene_panel_regions"):
            self.regions[params["panel_id"]] = []
            return _Rows()
        if sql.startswith("INSERT INTO gene_panel_genes"):
            for row in params:
                self.genes.setdefault(row["panel_id"], []).append(row["gene"])
                if row["symbol"] is not None:
                    self.symbols.setdefault(row["panel_id"], {})[row["gene"]] = row["symbol"]
            return _Rows()
        if sql.startswith("INSERT INTO gene_panel_regions"):
            for row in params:
                self.regions.setdefault(row["panel_id"], []).append(
                    {key: row[key] for key in ("gene", "chr", "start", "end", "assembly_id")}
                )
            return _Rows()
        raise AssertionError(f"write the stand-in does not know: {sql}")

    def _read(self, sql: str, params: Any) -> _Rows:
        if "FROM gene_panel_versions" in sql:
            rows = [row for row in self.versions if row["panel_id"] == params["panel_id"]]
            if "AND version = :version" in sql:
                return _Rows([_decoded(row) for row in rows if row["version"] == params["version"]])
            if "ORDER BY version DESC" in sql:
                rows.sort(key=lambda row: row["version"], reverse=True)
            columns = ("version", "name", "source", "external_version", "gene_count", "created_by_email", "created_at")
            return _Rows([{column: row[column] for column in columns} for row in rows])
        if sql.startswith("SELECT version FROM gene_panels"):
            panel = self.panels.get(params["panel_id"])
            return _Rows(scalar=panel["version"] if panel else None)
        if sql.startswith("SELECT version, external_version FROM gene_panels WHERE id ="):
            # The panel's part of the prioritised-ranking cache key (variant_ranking_cache).
            panel = self.panels.get(params["id"])
            return _Rows([{key: panel[key] for key in ("version", "external_version")}] if panel else [])
        if "FROM genes g" in sql and "gene_ids" in params:
            # The genes of these Ensembl gene IDs, in the references that give IDs.
            wanted = set(params["gene_ids"])
            return _Rows(
                [
                    {
                        "ensembl_gene_id": gene_id,
                        "hgnc_symbol": symbol,
                        "assembly_id": assembly_id,
                        "assembly_name": _ASSEMBLY_NAMES[assembly_id],
                        "chr": chr_,
                        "start": start,
                        "end": end,
                    }
                    for symbol, assembly_id, chr_, start, end, gene_id in self.reference_genes
                    if gene_id in wanted
                ]
            )
        if "FROM genes g" in sql:
            wanted = set(params["symbols"])
            # A symbol standing in for an Ensembl gene ID reads only the genes without one.
            without_id = "(g.extra ->> 'ensembl_gene_id') IS NULL" in sql
            return _Rows(
                [
                    {
                        "symbol_key": symbol.upper(),
                        "assembly_id": assembly_id,
                        "assembly_name": _ASSEMBLY_NAMES[assembly_id],
                        "chr": chr_,
                        "start": start,
                        "end": end,
                    }
                    for symbol, assembly_id, chr_, start, end, gene_id in self.reference_genes
                    if symbol.upper() in wanted and not (without_id and gene_id)
                ]
            )
        if sql.startswith("SELECT id::text FROM assemblies"):
            loaded = [assembly_id for assembly_id, name in _ASSEMBLY_NAMES.items() if name == params["name"]]
            return _Rows(scalar=loaded[0] if loaded else None)
        if sql.startswith("SELECT id::text FROM gene_panels WHERE name = :name"):
            clash = [
                panel_id
                for panel_id, panel in self.panels.items()
                if panel["name"] == params["name"] and panel_id != params.get("existing_panel_id")
            ]
            return _Rows(scalar=clash[0] if clash else None)
        if sql.startswith("SELECT name FROM gene_panels WHERE source = 'local'"):
            other = [
                panel["name"]
                for panel_id, panel in self.panels.items()
                if (panel["source"], panel["external_id"]) == ("local", params["number"])
                and panel_id != params["existing_panel_id"]
            ]
            return _Rows(scalar=other[0] if other else None)
        if sql.startswith("SELECT id::text") and "FROM gene_panels WHERE source = 'panelapp'" in sql:
            # The panel a PanelApp id and choice of confidence levels name: its id, and its
            # version.
            assert "AND external_selection = :external_selection" in sql
            found = [
                panel_id
                for panel_id, panel in self.panels.items()
                if panel["source"] == "panelapp"
                and panel["external_id"] == params["external_id"]
                and panel["external_selection"] == params["external_selection"]
            ]
            return _Rows(
                [{"id": found[0], "version": self.panels[found[0]]["version"]}] if found else [],
                scalar=found[0] if found else None,
            )
        if sql.startswith("SELECT id::text AS id, version FROM gene_panels WHERE source = :source"):
            found = [panel for panel in self.panels.values() if panel["source"] == params["source"]]
            return _Rows([{"id": found[0]["id"], "version": found[0]["version"]}] if found else [])
        if sql.startswith("SELECT id::text AS id, name, version"):
            panel = self.panels.get(params["panel_id"])
            return _Rows([dict(panel)] if panel else [])
        if "FROM gene_panels gp" in sql:
            wanted_ids = {str(value) for value in params["panel_ids"]}
            return _Rows([self._panel_row(panel_id) for panel_id in self.panels if panel_id in wanted_ids])
        if "FROM gene_panel_genes" in sql:
            wanted_ids = {str(value) for value in params["panel_ids"]}
            return _Rows(
                [
                    {"panel_id": panel_id, "gene": gene, "symbol": self.symbols.get(panel_id, {}).get(gene)}
                    for panel_id in wanted_ids
                    for gene in sorted(self.genes.get(panel_id, []))
                ]
            )
        if "FROM gene_panel_regions r" in sql:
            wanted_ids = {str(value) for value in params["panel_ids"]}
            return _Rows(
                [
                    {**region, "panel_id": panel_id, "assembly": _ASSEMBLY_NAMES[region["assembly_id"]]}
                    for panel_id in wanted_ids
                    for region in self.regions.get(panel_id, [])
                ]
            )
        if sql.startswith("SELECT DISTINCT gene_symbol FROM monarch_gene_disease"):
            genes = self.monarch[0] if self.monarch else []
            return _Rows([{"gene_symbol": symbol} for symbol in genes])
        if sql.startswith("SELECT max(release_version) FROM monarch_gene_disease"):
            return _Rows(scalar=self.monarch[1] if self.monarch else None)
        raise AssertionError(f"query the stand-in does not know: {sql}")


def _create(db: _PanelDb, admin: Any, genes: list[str], description: str | None = None):
    return asyncio.run(
        pms.create_panel_data(db, GenePanelCreate(name="Cardiac", genes=genes, description=description), admin)
    )


def _edit(db: _PanelDb, admin: Any, panel_id: str, genes: list[str], description: str | None = None):
    return asyncio.run(
        pms.update_panel_data(db, panel_id, GenePanelUpdate(genes=genes, description=description), admin)
    )


def test_creating_a_panel_archives_it_as_version_1() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    out = _create(db, admin, [" TTN ", "BRCA1", "TTN", "NOTAGENE1"], description="  Curated  ")

    assert out.panel.version == 1
    [archived] = db.versions
    assert (archived["panel_id"], archived["version"], archived["name"]) == (out.panel.id, 1, "Cardiac")
    assert archived["description"] == "Curated"
    assert (archived["source"], archived["external_version"]) == ("local", None)
    # The genes as the panel holds them: trimmed, once each, in the order given, the one
    # without coordinates included.
    assert json.loads(archived["genes"]) == ["TTN", "BRCA1", "NOTAGENE1"]
    assert archived["gene_count"] == 3
    assert json.loads(archived["regions"]) == [
        {"gene": "TTN", "chr": "2", "start": 178_525_989, "end": 178_830_802, "assembly": "GRCh38"},
        {"gene": "BRCA1", "chr": "17", "start": 43_044_295, "end": 43_125_483, "assembly": "GRCh38"},
        {"gene": "BRCA1", "chr": "17", "start": 44_000_000, "end": 44_100_000, "assembly": "T2T-CHM13v2.0"},
    ]
    assert json.loads(archived["source_metadata"]) == {}
    assert (archived["created_by"], archived["created_by_email"]) == (admin.id, admin.email)
    # Archived in the transaction that creates the panel, before it is committed.
    assert db.writes() == [
        "INSERT INTO gene_panels",
        "DELETE FROM gene_panel_genes",
        "DELETE FROM gene_panel_regions",
        "INSERT INTO gene_panel_genes",
        "INSERT INTO gene_panel_regions",
        "INSERT INTO gene_panel_versions",
        "COMMIT",
    ]


def test_an_edit_archives_the_next_version_and_leaves_the_earlier_one_as_it_was() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    created = _create(db, admin, ["TTN", "BRCA1"], description="Curated")
    first = dict(db.versions[0])
    before_edit = len(db.statements)

    out = _edit(db, admin, created.panel.id, ["TTN", "CFTR"])

    assert out.panel.version == 2
    assert out.message.startswith("Panel updated to version 2")
    assert db.panels[created.panel.id]["version"] == 2
    assert [entry["version"] for entry in db.versions] == [1, 2]
    assert db.versions[0] == first, "an archived version is never rewritten"
    second = db.versions[1]
    assert json.loads(second["genes"]) == ["TTN", "CFTR"]
    assert second["gene_count"] == 2
    # An edit that sends no description keeps the panel's.
    assert second["description"] == "Curated"
    assert db.writes(since=before_edit) == [
        "UPDATE gene_panels",
        "DELETE FROM gene_panel_genes",
        "DELETE FROM gene_panel_regions",
        "INSERT INTO gene_panel_genes",
        "INSERT INTO gene_panel_regions",
        "INSERT INTO gene_panel_versions",
        "COMMIT",
    ]


def test_an_edit_of_the_description_alone_is_a_new_version() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    created = _create(db, admin, ["TTN", "BRCA1"], description="Curated")

    out = _edit(db, admin, created.panel.id, ["BRCA1", "TTN"], description="Curated, reviewed")

    assert out.panel.version == 2
    assert [entry["version"] for entry in db.versions] == [1, 2]
    assert db.versions[1]["description"] == "Curated, reviewed"
    assert json.loads(db.versions[1]["genes"]) == ["BRCA1", "TTN"]


def test_an_edit_that_changes_nothing_archives_nothing() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    created = _create(db, admin, ["TTN", "BRCA1"])
    before_edit = len(db.statements)

    # The same genes, in another order, once more and padded.
    out = _edit(db, admin, created.panel.id, ["BRCA1", " TTN", "BRCA1"])

    assert out.message == "No changes — panel already at version 1."
    assert out.panel.version == 1
    assert len(db.versions) == 1
    assert db.writes(since=before_edit) == []


def test_a_panel_holds_the_document_that_lays_it_down_and_a_change_of_it_is_a_new_version() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    def create(name: str, **document: str) -> Any:
        return asyncio.run(pms.create_panel_data(db, GenePanelCreate(name=name, genes=["TTN"], **document), admin)).panel

    def edit(panel_id: str, **document: str | None) -> Any:
        return asyncio.run(
            pms.update_panel_data(db, panel_id, GenePanelUpdate(genes=["TTN"], **document), admin)
        ).panel

    panel = create("Cardiac", external_id=" P-12 ", external_version="1")
    assert (panel.version, panel.external_id, panel.external_version) == (1, "P-12", "1")
    # An edit that does not name the document leaves it; the document's next version is the panel's too.
    assert edit(panel.id).version == 1
    changed = edit(panel.id, external_version="2")
    assert (changed.version, changed.external_id, changed.external_version) == (2, "P-12", "2")
    assert [entry["external_version"] for entry in db.versions] == ["1", "2"]

    # One document lays down one panel, and a version is of a document.
    before = len(db.statements)
    for refused, status, reason in (
        (lambda: create("Heart", external_id="P-12"), 409, "The panel Cardiac already has document number P-12."),
        (lambda: create("Heart", external_version="1"), 422, "Give the document number the version is of."),
        (lambda: edit(panel.id, external_id=None), 422, "Give the document number the version is of."),
    ):
        with pytest.raises(HTTPException) as excinfo:
            refused()
        assert (excinfo.value.status_code, excinfo.value.detail) == (status, reason)
    assert db.writes(since=before) == []
    cleared = edit(panel.id, external_id=None, external_version=None)
    assert (cleared.version, cleared.external_id, cleared.external_version) == (3, None, None)


def test_an_edit_made_on_an_older_version_is_refused_and_writes_nothing() -> None:
    # The genes an edit sends replace the panel's whole list: saved over a version the editor
    # never saw, they would undo its changes unseen.
    admin = _admin()
    db = _PanelDb(admin)
    created = _create(db, admin, ["TTN", "BRCA1"])
    _edit(db, admin, created.panel.id, ["TTN", "BRCA1", "CFTR"])
    before_stale_edit = len(db.statements)

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(
            pms.update_panel_data(
                db, created.panel.id, GenePanelUpdate(genes=["TTN"], expected_version=1), admin
            )
        )

    assert excinfo.value.status_code == 409
    assert "now at version 2, not 1" in excinfo.value.detail
    assert db.writes(since=before_stale_edit) == []
    assert db.panels[created.panel.id]["version"] == 2
    # Its row is read FOR UPDATE: a second edit waits for the first one's commit.
    assert any(
        sql.startswith("SELECT id::text AS id, name, version") and sql.endswith("FOR UPDATE")
        for sql in db.statements[before_stale_edit:]
    )

    out = asyncio.run(
        pms.update_panel_data(db, created.panel.id, GenePanelUpdate(genes=["TTN"], expected_version=2), admin)
    )
    assert out.panel.version == 3
    assert out.panel.genes == ["TTN"]


def test_the_gene_check_names_what_a_panel_would_get_no_coordinates_for() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    out = asyncio.run(panel_gene_regions.check_gene_symbols(db, [" ttn", "NOTAGENE1", "BRCA1", "TTN ", "", "ttn"]))

    # Each name once in any letter case, trimmed, in the order given.
    assert out.found == ["ttn", "BRCA1"]
    assert out.missing == ["NOTAGENE1"]
    assert db.writes() == []


def test_a_panel_change_whose_version_cannot_be_archived_is_not_committed() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    db.fail_on = "INSERT INTO gene_panel_versions"
    with pytest.raises(RuntimeError):
        _create(db, admin, ["TTN"])
    assert "COMMIT" not in db.writes()

    db = _PanelDb(admin)
    created = _create(db, admin, ["TTN"])
    before_edit = len(db.statements)
    db.fail_on = "INSERT INTO gene_panel_versions"
    with pytest.raises(RuntimeError):
        _edit(db, admin, created.panel.id, ["TTN", "CFTR"])
    assert "COMMIT" not in db.writes(since=before_edit)


def test_the_history_lists_each_version_newest_first_and_each_reads_back() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    panel_id = _create(db, admin, ["TTN", "BRCA1"]).panel.id
    _edit(db, admin, panel_id, ["TTN", "BRCA1", "CFTR"])
    _edit(db, admin, panel_id, ["CFTR"], description="Narrowed")

    # A request may name the panel in braces and capitals: the same panel, its id canonical.
    history = asyncio.run(panel_catalog.list_panel_versions(db, "{" + panel_id.upper() + "}"))

    assert history.panel_id == panel_id
    assert history.current_version == 3
    assert [(entry.version, entry.gene_count) for entry in history.versions] == [(3, 1), (2, 3), (1, 2)]
    assert {entry.created_by_email for entry in history.versions} == {admin.email}
    # Each version the history lists reads back as that version, with its own genes.
    genes = {}
    for entry in history.versions:
        detail = asyncio.run(panel_catalog.get_panel_version(db, panel_id, entry.version))
        assert (detail.version, detail.name, detail.gene_count, detail.created_at) == (
            entry.version,
            entry.name,
            entry.gene_count,
            entry.created_at,
        )
        genes[detail.version] = detail.genes
    assert genes == {1: ["TTN", "BRCA1"], 2: ["TTN", "BRCA1", "CFTR"], 3: ["CFTR"]}

    first = asyncio.run(panel_catalog.get_panel_version(db, panel_id, 1))
    assert [(region.gene, region.assembly, region.chr, region.start, region.end) for region in first.regions] == [
        ("TTN", "GRCh38", "2", 178_525_989, 178_830_802),
        ("BRCA1", "GRCh38", "17", 43_044_295, 43_125_483),
        ("BRCA1", "T2T-CHM13v2.0", "17", 44_000_000, 44_100_000),
    ]
    assert first.description is None
    last = asyncio.run(panel_catalog.get_panel_version(db, panel_id, 3))
    assert (last.description, last.source, last.source_metadata) == ("Narrowed", "local", {})


def test_an_unknown_panel_or_version_is_404_and_an_id_that_is_no_uuid_400() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    panel_id = _create(db, admin, ["TTN"]).panel.id

    def _refusal(call) -> tuple[int, str]:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(call())
        return refused.value.status_code, refused.value.detail

    assert _refusal(lambda: panel_catalog.get_panel_version(db, panel_id, 2)) == (404, "Panel version not found")
    assert _refusal(lambda: panel_catalog.list_panel_versions(db, str(uuid.uuid4()))) == (404, "Panel not found")
    assert _refusal(lambda: panel_catalog.list_panel_versions(db, "panel-1")) == (400, "Invalid panel id")
    assert _refusal(lambda: panel_catalog.get_panel_version(db, "panel-1", 1)) == (400, "Invalid panel id")


def test_the_mendeliome_is_archived_when_built_and_again_only_when_its_genes_change() -> None:
    admin = _admin()
    db = _PanelDb(admin, monarch=(["BRCA1", "TTN"], "2026-07-01"))

    built = asyncio.run(ppm.regenerate_mendeliome(db, admin))

    panel_id = built.panel.id
    assert (built.version, built.changed) == (1, True)
    [first] = db.versions
    assert (first["version"], first["source"], first["external_version"]) == (1, "mendeliome", "2026-07-01")
    assert json.loads(first["genes"]) == ["BRCA1", "TTN"]
    assert json.loads(first["source_metadata"])["monarch_release"] == "2026-07-01"

    # A new Monarch release with the same genes re-stamps the panel and archives nothing.
    db.monarch = (["BRCA1", "TTN"], "2026-09-01")
    same = asyncio.run(ppm.regenerate_mendeliome(db, admin))
    assert (same.version, same.changed) == (1, False)
    assert len(db.versions) == 1
    assert (db.panels[panel_id]["version"], db.panels[panel_id]["external_version"]) == (1, "2026-09-01")

    # Forced, the same genes are a new version.
    forced = asyncio.run(ppm.regenerate_mendeliome(db, admin, force=True))
    assert (forced.version, forced.changed) == (2, True)

    # Other genes are a new version that holds them.
    db.monarch = (["BRCA1", "CFTR", "TTN"], "2026-10-01")
    grown = asyncio.run(ppm.regenerate_mendeliome(db, admin))
    assert (grown.version, grown.changed) == (3, True)
    assert db.panels[panel_id]["version"] == 3
    assert [entry["version"] for entry in db.versions] == [1, 2, 3]
    assert json.loads(db.versions[-1]["genes"]) == ["BRCA1", "CFTR", "TTN"]
    assert db.versions[-1]["external_version"] == "2026-10-01"


@pytest.mark.parametrize("source", ["mendeliome", "panelapp"])
def test_a_generated_or_imported_panel_is_never_edited_into_a_version(source: str) -> None:
    # Editing genes by hand is only for locally-curated panels.
    admin = _admin()
    db = _PanelDb(admin)
    panel_id = db.add_panel(name="Generated", source=source, version=4, genes=["BRCA1"])

    with pytest.raises(HTTPException) as refused:
        _edit(db, admin, panel_id, ["BRCA1", "TTN"])

    assert refused.value.status_code == 400
    assert "generated/imported" in refused.value.detail
    assert db.versions == []
    assert db.writes() == []
    assert (db.panels[panel_id]["version"], db.genes[panel_id]) == (4, ["BRCA1"])


# ---------------------------------------------------------------------------
# PanelApp imports (REQ-CARR-003): the first import is version 1, an import that gives the
# panel other genes or regions is the next version, and one that changes neither keeps the
# version. The prioritised-ranking cache keys a panel on that version.
# ---------------------------------------------------------------------------

# PanelApp's own GRCh38 coordinates for a gene, and a region entity with no gene record.
_BRCA1_IN_PANELAPP = GeneLocation(gene="BRCA1", chr="17", start=43_000_000, end=43_200_000)
_REGION_ENTITY = GeneLocation(gene="ISCA-37404-Loss", chr="22", start=18_900_000, end=21_500_000)


class _PanelApp:
    """PanelApp as the import sees it: panel 245 in one release, and what the import options
    select from it (``extract_panelapp_import_content`` is replaced; the metadata records
    the release and the confidence levels the import asked for)."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        genes: list[str],
        regions: list[GeneLocation] | None = None,
        gene_symbols: dict[str, str] | None = None,
    ) -> None:
        self.release = "3.1"
        self.genes = list(genes)
        self.gene_symbols = dict(gene_symbols or {})
        self.regions = list(regions or [])

        async def _fetch(panelapp_id: int, version: str | None = None) -> dict[str, Any]:
            return {"id": panelapp_id, "name": "Hereditary cancer", "version": self.release}

        def _extract(payload: dict[str, Any], **options: Any) -> PanelAppImportContent:
            return PanelAppImportContent(
                genes=list(self.genes),
                gene_symbols=dict(self.gene_symbols),
                regions=list(self.regions),
                metadata={
                    "version": payload["version"],
                    "import_options": {"confidence_levels": sorted(options["confidence_levels"])},
                },
            )

        monkeypatch.setattr(ppm, "fetch_panelapp_panel", _fetch)
        monkeypatch.setattr(ppm, "extract_panelapp_import_content", _extract)


def _import_panelapp(db: _PanelDb, admin: Any, **options: Any):
    return asyncio.run(ppm.import_panelapp_panel_data(db, PanelAppImportRequest(panelapp_id=245, **options), admin))


_MEMBERS_REPLACED_AND_ARCHIVED = [
    "DELETE FROM gene_panel_genes",
    "DELETE FROM gene_panel_regions",
    "INSERT INTO gene_panel_genes",
    "INSERT INTO gene_panel_regions",
    "INSERT INTO gene_panel_versions",
    "COMMIT",
]


def test_a_panelapp_import_is_archived_as_version_1(monkeypatch) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    _PanelApp(monkeypatch, genes=["BRCA1", "TTN", "NOTAGENE1"], regions=[_REGION_ENTITY])

    out = _import_panelapp(db, admin)

    assert out.panel.version == 1
    assert out.panel.external_version == "3.1"
    assert out.message == (
        "PanelApp panel imported as version 1 with 3 genes and 4 regions (green)"
        "; no coordinates for: NOTAGENE1"
    )
    assert (out.panel.external_id, out.panel.external_selection) == ("245", "3")
    [archived] = db.versions
    assert (archived["panel_id"], archived["version"], archived["name"]) == (
        out.panel.id,
        1,
        "PanelApp 245: Hereditary cancer (green)",
    )
    assert (archived["source"], archived["external_version"]) == ("panelapp", "3.1")
    assert archived["description"] == "Imported from PanelApp 245 version 3.1, confidence green."
    # The genes as PanelApp gave them, the one without coordinates included.
    assert json.loads(archived["genes"]) == ["BRCA1", "TTN", "NOTAGENE1"]
    assert archived["gene_count"] == 3
    # PanelApp's coordinates for the requested assembly, then each gene in every loaded one.
    assert json.loads(archived["regions"]) == [
        {"gene": "ISCA-37404-Loss", "chr": "22", "start": 18_900_000, "end": 21_500_000, "assembly": "GRCh38"},
        {"gene": "BRCA1", "chr": "17", "start": 43_044_295, "end": 43_125_483, "assembly": "GRCh38"},
        {"gene": "BRCA1", "chr": "17", "start": 44_000_000, "end": 44_100_000, "assembly": "T2T-CHM13v2.0"},
        {"gene": "TTN", "chr": "2", "start": 178_525_989, "end": 178_830_802, "assembly": "GRCh38"},
    ]
    assert json.loads(archived["source_metadata"]) == {
        "version": "3.1",
        "import_options": {"confidence_levels": ["3"]},
        "missing_coordinate_genes": ["NOTAGENE1"],
    }
    assert (archived["created_by"], archived["created_by_email"]) == (admin.id, admin.email)
    # Archived in the transaction that creates the panel, before it is committed.
    assert db.writes() == ["INSERT INTO gene_panels", *_MEMBERS_REPLACED_AND_ARCHIVED]
    history = asyncio.run(panel_catalog.list_panel_versions(db, out.panel.id))
    assert history.current_version == 1
    assert [(entry.version, entry.source, entry.external_version) for entry in history.versions] == [
        (1, "panelapp", "3.1")
    ]


# The gene a later release rates green: one with coordinates, and one no loaded assembly has,
# which changes the genes the panel filters on but none of its regions.
@pytest.mark.parametrize("added_gene", ["CFTR", "NOTAGENE1"])
def test_a_panelapp_reimport_with_other_genes_archives_the_next_version(monkeypatch, added_gene: str) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1", "TTN", "MLH1"])
    first = _import_panelapp(db, admin, confidence_levels=["3", "2"])
    first_archived = dict(db.versions[0])
    before = len(db.statements)

    # A later release, with another green or amber gene, imported with the same levels.
    panelapp.release = "3.2"
    panelapp.genes.remove("MLH1")
    panelapp.genes.append(added_gene)
    again = _import_panelapp(db, admin, confidence_levels=["2", "3"])

    assert again.panel.id == first.panel.id
    assert (first.panel.version, again.panel.version) == (1, 2)
    assert again.message.startswith("PanelApp panel updated to version 2 with 3 genes")
    # The panel's own version moves; PanelApp's is the release imported.
    assert again.panel.external_version == "3.2"
    assert sorted(db.genes[first.panel.id]) == sorted(["BRCA1", "TTN", added_gene])
    assert [entry["version"] for entry in db.versions] == [1, 2]
    assert db.versions[0] == first_archived, "an archived version is never rewritten"
    second = db.versions[1]
    assert json.loads(second["genes"]) == ["BRCA1", "TTN", added_gene]
    assert (second["source"], second["external_version"], second["gene_count"]) == ("panelapp", "3.2", 3)
    assert json.loads(second["source_metadata"])["import_options"] == {"confidence_levels": ["2", "3"]}
    # The panel is read locked, and the new version archived before the commit.
    [lookup] = [sql for sql in db.statements[before:] if "WHERE source = 'panelapp'" in sql]
    assert lookup.endswith("FOR UPDATE")
    assert db.writes(since=before) == ["UPDATE gene_panels", *_MEMBERS_REPLACED_AND_ARCHIVED]

    history = asyncio.run(panel_catalog.list_panel_versions(db, first.panel.id))
    assert (history.current_version, [entry.version for entry in history.versions]) == (2, [2, 1])
    assert asyncio.run(panel_catalog.get_panel_version(db, first.panel.id, 1)).genes == ["BRCA1", "TTN", "MLH1"]
    assert asyncio.run(panel_catalog.get_panel_version(db, first.panel.id, 2)).genes == ["BRCA1", "TTN", added_gene]


def test_a_panelapp_import_with_other_confidence_levels_is_a_panel_of_its_own(monkeypatch) -> None:
    # Green only, then green and amber, then green, amber and red: three panels to filter on,
    # each with its own name and versions. An import of one leaves the others as they are.
    admin = _admin()
    db = _PanelDb(admin)
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1", "TTN"])
    green = _import_panelapp(db, admin)
    green_archived = dict(db.versions[0])

    panelapp.genes.append("CFTR")
    green_amber = _import_panelapp(db, admin, confidence_levels=["3", "2"])
    panelapp.genes.append("MLH1")
    every_rated = _import_panelapp(db, admin, confidence_levels=["1", "2", "3"])

    assert len({green.panel.id, green_amber.panel.id, every_rated.panel.id}) == 3
    assert [
        (out.panel.name, out.panel.external_id, out.panel.external_selection, out.panel.version)
        for out in (green, green_amber, every_rated)
    ] == [
        ("PanelApp 245: Hereditary cancer (green)", "245", "3", 1),
        ("PanelApp 245: Hereditary cancer (green + amber)", "245", "2,3", 1),
        ("PanelApp 245: Hereditary cancer (green + amber + red)", "245", "1,2,3", 1),
    ]
    assert green_amber.message == "PanelApp panel imported as version 1 with 3 genes and 4 regions (green + amber)"
    assert db.panels[green_amber.panel.id]["description"] == (
        "Imported from PanelApp 245 version 3.1, confidence green + amber."
    )
    assert sorted(db.genes[green.panel.id]) == ["BRCA1", "TTN"]
    assert sorted(db.genes[green_amber.panel.id]) == ["BRCA1", "CFTR", "TTN"]
    assert sorted(db.genes[every_rated.panel.id]) == ["BRCA1", "CFTR", "MLH1", "TTN"]
    assert [(entry["panel_id"], entry["version"]) for entry in db.versions] == [
        (green.panel.id, 1),
        (green_amber.panel.id, 1),
        (every_rated.panel.id, 1),
    ]
    assert db.versions[0] == green_archived
    assert db.panels[green.panel.id]["version"] == 1

    # Green and amber again, from a later release that adds a gene: that panel moves to
    # version 2; the green panel, and the one with red, stay as they were.
    panelapp.release = "3.2"
    panelapp.genes.remove("MLH1")
    panelapp.genes.append("PMS2")
    before = len(db.statements)
    again = _import_panelapp(db, admin, confidence_levels=["2", "3"])
    assert (again.panel.id, again.panel.version) == (green_amber.panel.id, 2)
    assert db.writes(since=before) == ["UPDATE gene_panels", *_MEMBERS_REPLACED_AND_ARCHIVED]
    assert sorted(db.genes[green.panel.id]) == ["BRCA1", "TTN"]
    assert sorted(db.genes[every_rated.panel.id]) == ["BRCA1", "CFTR", "MLH1", "TTN"]
    assert [db.panels[panel]["version"] for panel in (green.panel.id, every_rated.panel.id)] == [1, 1]


def test_a_panelapp_import_named_as_a_panel_of_another_choice_is_refused(monkeypatch) -> None:
    # A panel's name is unique: an import of another choice of levels under the name of the
    # panel the first choice made is refused, and the first panel stays as it was.
    admin = _admin()
    db = _PanelDb(admin)
    _PanelApp(monkeypatch, genes=["BRCA1", "TTN"])
    green = _import_panelapp(db, admin, name="Hereditary cancer")
    before = len(db.statements)

    with pytest.raises(HTTPException) as refused:
        _import_panelapp(db, admin, name="Hereditary cancer", confidence_levels=["2", "3"])

    assert refused.value.status_code == 409
    assert db.writes(since=before) == []
    assert list(db.panels) == [green.panel.id]


def _take_in_a_region_entity(panelapp: _PanelApp, db: _PanelDb) -> None:
    panelapp.regions.append(_REGION_ENTITY)


def _move_panelapps_coordinates_of_a_gene(panelapp: _PanelApp, db: _PanelDb) -> None:
    panelapp.regions[0] = panelapp.regions[0].model_copy(update={"end": 43_250_000})


def _find_a_gene_in_another_loaded_assembly(panelapp: _PanelApp, db: _PanelDb) -> None:
    # At the coordinates it has in GRCh38, as an mtDNA gene has them in GRCh38 and T2T:
    # only the assembly tells the new region apart.
    db.reference_genes.append(("TTN", T2T, "2", 178_525_989, 178_830_802, None))


@pytest.mark.parametrize(
    "change",
    [_take_in_a_region_entity, _move_panelapps_coordinates_of_a_gene, _find_a_gene_in_another_loaded_assembly],
)
def test_a_panelapp_reimport_with_other_regions_archives_the_next_version(monkeypatch, change) -> None:
    # The genes stay the same; the coordinates the panel filters on do not.
    admin = _admin()
    db = _PanelDb(admin)
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1", "TTN"], regions=[_BRCA1_IN_PANELAPP])
    first = _import_panelapp(db, admin)
    first_regions = json.loads(db.versions[0]["regions"])

    change(panelapp, db)
    again = _import_panelapp(db, admin)

    assert (first.panel.version, again.panel.version) == (1, 2)
    assert [entry["version"] for entry in db.versions] == [1, 2]
    second = db.versions[1]
    assert json.loads(second["genes"]) == ["BRCA1", "TTN"]
    assert json.loads(second["regions"]) != first_regions
    # The panel holds the regions the new version archives.
    assert {
        (row["gene"], _ASSEMBLY_NAMES[row["assembly_id"]], row["chr"], row["start"], row["end"])
        for row in db.regions[first.panel.id]
    } == {
        (region["gene"], region["assembly"], region["chr"], region["start"], region["end"])
        for region in json.loads(second["regions"])
    }


def test_a_panelapp_reimport_that_changes_neither_genes_nor_regions_keeps_the_version(monkeypatch) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1", "TTN"], regions=[_REGION_ENTITY])
    first = _import_panelapp(db, admin)
    archived = dict(db.versions[0])
    before = len(db.statements)

    # A later release whose green genes are the ones the panel holds, listed in another order.
    panelapp.release = "3.2"
    panelapp.genes.reverse()
    again = _import_panelapp(db, admin, confidence_levels=["3"])

    assert again.panel.id == first.panel.id
    assert again.panel.version == 1
    assert again.message == "PanelApp panel kept at version 1: the same 2 genes and 4 regions (green)"
    assert db.versions == [archived], "nothing is archived and the version stays as it was"
    # The genes and regions are not rewritten; the panel records the import all the same.
    assert db.writes(since=before) == ["UPDATE gene_panels", "COMMIT"]
    assert again.panel.external_version == "3.2"
    assert json.loads(db.panels[first.panel.id]["source_metadata"])["version"] == "3.2"
    assert json.loads(db.panels[first.panel.id]["source_metadata"])["import_options"] == {
        "confidence_levels": ["3"]
    }
    history = asyncio.run(panel_catalog.list_panel_versions(db, first.panel.id))
    assert (history.current_version, [entry.version for entry in history.versions]) == (1, [1])


def test_a_panelapp_import_whose_version_cannot_be_archived_is_not_committed(monkeypatch) -> None:
    admin = _admin()
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1"])
    db = _PanelDb(admin)
    db.fail_on = "INSERT INTO gene_panel_versions"
    with pytest.raises(RuntimeError):
        _import_panelapp(db, admin)
    assert "COMMIT" not in db.writes()

    db = _PanelDb(admin)
    _import_panelapp(db, admin)
    before = len(db.statements)
    panelapp.genes.append("TTN")
    db.fail_on = "INSERT INTO gene_panel_versions"
    with pytest.raises(RuntimeError):
        _import_panelapp(db, admin)
    assert "COMMIT" not in db.writes(since=before)


def test_the_ranking_cache_key_moves_when_a_panelapp_reimport_changes_the_genes(monkeypatch) -> None:
    """The prioritised-ranking cache keys a panel on its version (``_panel_version``).

    After a re-import, from a later PanelApp release, that changes the genes, the ranking
    cached on the earlier genes must not be an exact hit; after one that changes nothing it
    still is. Every other input of the key is held fixed; the panel's part is read from the
    panel tables.
    """
    admin = _admin()
    db = _PanelDb(admin)
    panelapp = _PanelApp(monkeypatch, genes=["BRCA1", "TTN"])
    panel_id = _import_panelapp(db, admin).panel.id

    async def _pedigree(session: Any, context: Any) -> dict[str, str]:
        return {"structure_hash": "pedigree-1"}

    async def _monarch(session: Any) -> str:
        return "2026-07-01"

    async def _reference(session: Any, context: Any) -> dict[str, Any]:
        return {"hpo_release": "2026-04-01", "hpo_imported_at": None, "gene_info_updated_at": None}

    monkeypatch.setattr(vrc, "_pedigree_signature", _pedigree)
    monkeypatch.setattr(vrc, "_monarch_release", _monarch)
    monkeypatch.setattr(vrc, "_reference_versions", _reference)

    def _exact_key() -> str:
        inputs_hash, _base_hash = asyncio.run(
            vrc.compute_ranking_hashes(
                db,
                context=types.SimpleNamespace(assembly_name="GRCh38", scope=WHOLE_FAMILY_SCOPE),
                filters=SmallVariantQueryFilters(page=1, page_size=100, panel_id=panel_id),
                patient_terms=["HP:0001250"],
                variant_data_version="1:1",
                second_hits=NO_SVS,
            )
        )
        return inputs_hash

    cached = _exact_key()

    # The same release again: the same genes.
    _import_panelapp(db, admin)
    assert _exact_key() == cached, "nothing changed, so the cached ranking still serves"

    # Another panel of the same PanelApp panel, green and amber, leaves this one's key.
    panelapp.genes.append("CFTR")
    _import_panelapp(db, admin, confidence_levels=["3", "2"])
    assert _exact_key() == cached, "another choice of levels is another panel"

    # A later release that rates another gene green: the ranking on the earlier genes is stale.
    panelapp.release = "3.2"
    _import_panelapp(db, admin)
    assert _exact_key() != cached, "a ranking built on the earlier genes must not be an exact hit"


# ---------------------------------------------------------------------------
# A gene named by its Ensembl gene ID: kept by the ID, looked up by the ID, and shown with the
# symbol the gene reference gives it.
# ---------------------------------------------------------------------------


def test_a_panel_keeps_a_gene_named_by_its_ensembl_gene_id_with_its_symbol() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    # In any capitals and with its version; an ID no loaded assembly knows is kept too.
    out = _create(db, admin, ["ensg00000012048.24", "TTN", "ENSG99999999999"])

    assert out.panel.genes == [_BRCA1_ID, "TTN", "ENSG99999999999"]
    assert out.panel.gene_symbols == {_BRCA1_ID: "BRCA1"}
    assert out.missing_genes == ["ENSG99999999999"]
    assert out.message == "Panel created with 2 of 3 genes; missing genes: ENSG99999999999"
    assert db.symbols[out.panel.id] == {_BRCA1_ID: "BRCA1"}
    [archived] = db.versions
    assert json.loads(archived["genes"]) == [_BRCA1_ID, "TTN", "ENSG99999999999"]
    assert json.loads(archived["gene_symbols"]) == {_BRCA1_ID: "BRCA1"}
    # GRCh38's reference gives the ID; T2T's gives none, so the ID's symbol stands in there.
    # Both regions are the ID's.
    assert json.loads(archived["regions"]) == [
        {"gene": _BRCA1_ID, "chr": "17", "start": 43_044_295, "end": 43_125_483, "assembly": "GRCh38"},
        {"gene": _BRCA1_ID, "chr": "17", "start": 44_000_000, "end": 44_100_000, "assembly": "T2T-CHM13v2.0"},
        {"gene": "TTN", "chr": "2", "start": 178_525_989, "end": 178_830_802, "assembly": "GRCh38"},
    ]
    detail = asyncio.run(panel_catalog.get_panel_version(db, out.panel.id, 1))
    assert (detail.genes, detail.gene_symbols) == ([_BRCA1_ID, "TTN", "ENSG99999999999"], {_BRCA1_ID: "BRCA1"})


def test_a_symbol_stands_in_for_an_ensembl_gene_id_only_among_genes_without_one() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    # A gene GRCh38 gives another ID than the panel's, under the symbol the source gave the
    # panel's ID: not the panel's gene. T2T's TTN, without an ID, is.
    db.reference_genes.append(("TTN", T2T, "2", 180_000_000, 180_300_000, None))

    resolution = asyncio.run(
        panel_gene_regions._resolve_gene_regions(db, ["ENSG00000000001"], stated_symbols={"ENSG00000000001": "TTN"})
    )

    assert resolution.symbols == {"ENSG00000000001": "TTN"}
    assert [(region.gene, region.assembly, region.start) for region in resolution.regions] == [
        ("ENSG00000000001", "T2T-CHM13v2.0", 180_000_000),
    ]
    assert resolution.missing == []


def test_a_symbol_and_the_ensembl_gene_id_of_its_gene_are_one_gene_kept_by_the_id() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    created = _create(db, admin, ["BRCA1", "TTN", _BRCA1_ID])

    # Kept where the ID was given; the symbol's place is left.
    assert created.panel.genes == ["TTN", _BRCA1_ID]
    assert created.panel.gene_count == 2
    assert {region.gene for region in created.panel.regions} == {_BRCA1_ID, "TTN"}

    # The symbol of a gene the panel holds by its ID, added again, changes nothing.
    out = _edit(db, admin, created.panel.id, [_BRCA1_ID, "TTN", "brca1"])
    assert out.message == "No changes — panel already at version 1."


def test_a_symbol_kept_as_an_ensembl_gene_id_brings_none_of_its_own_loci() -> None:
    # The symbol may be another gene's in a reference: only the ID's loci are the gene's.
    admin = _admin()
    db = _PanelDb(admin)
    db.reference_genes.append(("BRCA1", GRCH38, "4", 1_000_000, 9_000_000, "ENSG00000000002"))

    out = _create(db, admin, ["BRCA1", _BRCA1_ID])

    assert out.panel.genes == [_BRCA1_ID]
    assert [(r.gene, r.assembly, r.chr, r.start) for r in out.panel.regions] == [
        (_BRCA1_ID, "GRCh38", "17", 43_044_295),
        (_BRCA1_ID, "T2T-CHM13v2.0", "17", 44_000_000),
    ]


def test_an_ensembl_gene_id_whose_symbol_the_reference_changed_is_saved_as_a_new_version() -> None:
    # The panel's filter reads the ID's symbol too, so the same ID under another symbol is
    # another panel.
    admin = _admin()
    db = _PanelDb(admin)
    created = _create(db, admin, [_CFTR_ID])
    db.reference_genes = [
        ("ABCC7", assembly_id, chr_, start, end, gene_id) if gene_id == _CFTR_ID else row
        for row in db.reference_genes
        for (_symbol, assembly_id, chr_, start, end, gene_id) in [row]
    ]

    out = _edit(db, admin, created.panel.id, [_CFTR_ID])

    assert out.panel.version == 2
    assert out.panel.gene_symbols == {_CFTR_ID: "ABCC7"}
    assert json.loads(db.versions[1]["gene_symbols"]) == {_CFTR_ID: "ABCC7"}


def test_the_gene_check_gives_each_ensembl_gene_id_as_kept_and_its_symbol() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    out = asyncio.run(panel_gene_regions.check_gene_symbols(db, ["ensg00000155657.30", "ENSG99999999999", "ENSA", "BRCA1"]))

    # ENSA is a gene symbol, not an Ensembl ID.
    assert out.found == [_TTN_ID, "BRCA1"]
    assert out.missing == ["ENSG99999999999", "ENSA"]
    assert out.symbols == {_TTN_ID: "TTN"}


def test_a_panelapp_gene_is_kept_by_its_ensembl_gene_id_with_the_reference_symbol(monkeypatch) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    # PanelApp names BRCA1 by its ID, with its own coordinates, an ID no loaded assembly knows
    # with the symbol PanelApp gives it, and a repeat in BRCA1 by the symbol alone.
    _PanelApp(
        monkeypatch,
        genes=[_BRCA1_ID, "TTN", "ENSG99999999999", "BRCA1"],
        gene_symbols={_BRCA1_ID: "BRCA1-AS-PANELAPP", "ENSG99999999999": "OLDNAME"},
        regions=[
            _BRCA1_IN_PANELAPP.model_copy(update={"gene": _BRCA1_ID}),
            GeneLocation(gene="BRCA1", chr="17", start=43_100_000, end=43_100_090),
        ],
    )

    out = _import_panelapp(db, admin)

    # The reference's symbol wins; PanelApp's is kept for the ID no reference knows.
    assert out.panel.gene_symbols == {_BRCA1_ID: "BRCA1", "ENSG99999999999": "OLDNAME"}
    # The repeat's symbol is BRCA1's: one gene, kept by its ID, with the repeat's coordinates.
    assert out.panel.genes == [_BRCA1_ID, "TTN", "ENSG99999999999"]
    assert out.missing_genes == ["ENSG99999999999"]
    [archived] = db.versions
    assert json.loads(archived["regions"]) == [
        {"gene": _BRCA1_ID, "chr": "17", "start": 43_000_000, "end": 43_200_000, "assembly": "GRCh38"},
        {"gene": _BRCA1_ID, "chr": "17", "start": 43_100_000, "end": 43_100_090, "assembly": "GRCh38"},
        {"gene": _BRCA1_ID, "chr": "17", "start": 44_000_000, "end": 44_100_000, "assembly": "T2T-CHM13v2.0"},
        {"gene": "TTN", "chr": "2", "start": 178_525_989, "end": 178_830_802, "assembly": "GRCh38"},
    ]
