"""A manifest's region of interest that does not resolve is reported, and its indication has none.

The PGT calls (``pgt_analysis.family_pgt_analysis``) and the NIPT coverage check read the region of
the family's indication. Kept when the import cannot find the one its manifest names, the family's
earlier region would have the embryos called at a region the package does not name. So:

- the import gives the family's indication the manifest's region or none, and its result warns
  ``manifest_roi_unresolved``;
- the manifest's indication gives the family's its inheritance model, and its members their
  statuses and roles;
- the dry run looks the region up as the import will, in the
  assembly of the import's project or of the existing family, and warns the same; with no
  assembly to look it up in it warns ``manifest_roi_not_checked``;
- a gene is looked up on its chromosome before a copy on an ALT contig, as the family page does.

All values are synthetic.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import types
from typing import Any

import pytest

from backend.tests._package_dataset_fakes import patch_import_modules

from backend.app.core.config import settings
from backend.app.schemas import FamilyImportValidationIssue, FamilyIndicationOut
from backend.app.services import family_package_import as package_import
from backend.app.services import family_indication_writer, family_package_roi
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_package_common import PackageManifest
from backend.app.services.family_package_manifest import _parse_ped_text_strict
from backend.app.services.family_package_pgt_metadata import _manifest_indication_statuses
from backend.tests._family_import_fakes import admin_user, no_family_import_hold, no_interrupted_overwrites
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._kept_manifest import kept_manifest

FAMILY_UUID = "00000000-0000-0000-0000-00000000f001"
ASSEMBLY = "00000000-0000-0000-0000-0000000000a1"
PROJECT = "00000000-0000-0000-0000-0000000000b1"

class _Rows:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> "_Rows":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None

    def all(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def scalar_one_or_none(self) -> Any:
        return next(iter(self._rows[0].values())) if self._rows else None

    def scalar_one(self) -> Any:
        return "indication-1"


class _Session:
    """Answers each statement with the rows of the first table it names in ``tables``, and
    records its SQL and parameters."""

    def __init__(self, tables: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.tables = tables or {}
        self.statements: list[tuple[str, Any]] = []
        self.commits = 0

    async def execute(self, statement: Any, params: Any = None) -> _Rows:
        sql = " ".join(str(statement).split())
        self.statements.append((sql, params))
        for marker, rows in self.tables.items():
            if marker in sql:
                return _Rows(rows)
        return _Rows([])

    async def commit(self) -> None:
        self.commits += 1

    def updates(self) -> list[Any]:
        return [params for sql, params in self.statements if sql.startswith("UPDATE")]

    def deletes(self) -> list[Any]:
        return [params for sql, params in self.statements if sql.startswith("DELETE FROM family_indications")]

    def indications(self) -> list[Any]:
        return [params for sql, params in self.statements if sql.startswith("INSERT INTO family_indications")]

    def sql(self) -> str:
        return " ".join(sql for sql, _params in self.statements)


_COUPLE = "FAM001 FATHER1 0 0 1 -9\nFAM001 MOTHER1 0 0 2 -9\n"


def _bundle(roi: str | None, *, indication: dict[str, Any] | None = None, ped: str = _COUPLE) -> Any:
    """A package whose manifest names one indication, with ``roi`` and the fields of
    ``indication``, or none when it is given neither; its PED ``ped``."""
    given = {**({"roi": roi} if roi else {}), **(indication or {})}
    parsed, errors = _parse_ped_text_strict(ped)
    assert parsed is not None and errors == []
    return types.SimpleNamespace(
        manifest=PackageManifest.model_validate({"indications": [given] if given else []}), ped=parsed
    )


def _context(assembly_id: str | None = ASSEMBLY) -> Any:
    return types.SimpleNamespace(
        family_uuid=FAMILY_UUID, family_id="FAM001", assembly_id=assembly_id, assembly_name="GRCh38"
    )


# The family's indication before the import, as the family's indications are read, with its
# region of interest; and the statement that reads them.
_EARLIER = {
    "id": "indication-1",
    "position": 1,
    "label": "CFTR",
    "roi_query": "CFTR",
    "roi_label": "CFTR",
    "roi_source": "gene",
    "roi_assembly_id": ASSEMBLY,
    "roi_chr": "7",
    "roi_start": 117480025,
    "roi_end": 117668665,
    "inheritance_model": "AR",
    "clear_donor": None,
    "causal_variants": [],
}
_READ_INDICATIONS = "FROM family_indications WHERE"


@pytest.fixture(autouse=True)
def _no_gene_is_renamed(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)


@pytest.fixture(autouse=True)
def audit_events(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The clinical audit events the import records of the indications it sets."""
    events: list[dict[str, Any]] = []

    async def record(_session: Any, **event: Any) -> None:
        events.append(event)

    monkeypatch.setattr(family_indication_writer, "record_clinical_event", record)
    return events


def _apply(
    session: _Session, roi: str | None, *, assembly_id: str | None = ASSEMBLY, **bundle: Any
) -> list[FamilyImportValidationIssue]:
    return asyncio.run(
        family_package_roi._apply_manifest_indications(
            session, bundle=_bundle(roi, **bundle), context=_context(assembly_id), actor="admin", actor_id="admin-1"
        )
    )


def _indication(**region: Any) -> dict[str, Any]:
    """The indication the import writes: the family's first, with ``region``."""
    return {
        "family_uuid": FAMILY_UUID,
        "position": 1,
        "roi_label": None,
        "roi_source": None,
        "roi_assembly_id": None,
        "roi_chr": None,
        "roi_start": None,
        "roi_end": None,
        "inheritance_model": None,
        "clear_donor": None,
        "causal_variants": "[]",
        **region,
    }


# --- The import: the indication's region is the manifest's, or none --------------------------


def test_an_roi_the_import_does_not_find_leaves_the_indication_without_one_and_names_the_one_cleared() -> None:
    session = _Session({"FROM genes": [], _READ_INDICATIONS: [dict(_EARLIER)]})

    [issue] = _apply(session, "NOT_A_GENE")

    # The import replaces the family's earlier indication, so the PGT calls and the coverage check
    # have no region to read.
    assert session.deletes() == [{"family_uuid": FAMILY_UUID}]
    assert session.indications() == [_indication(label="NOT_A_GENE", roi_query="NOT_A_GENE")]
    assert session.commits == 1
    assert issue.code == family_package_roi.MANIFEST_ROI_UNRESOLVED
    assert issue.message == (
        "The region of interest of indication 1 (NOT_A_GENE) was not found: no gene of the assembly "
        "has that name, and it is not a region such as chr7:117480025-117668665. The region of "
        "interest of the family's indication 1 (CFTR, 7:117480025-117668665) was cleared, so no "
        "embryo is called and the NIPT coverage check reads no region: set it on the family page."
    )
    # Nothing goes into the family's metadata.
    assert "UPDATE families" not in session.sql() and "unresolved_roi" not in session.sql()


def test_the_import_records_the_change_and_names_an_indication_it_removed(
    monkeypatch: pytest.MonkeyPatch, audit_events: list[dict[str, Any]]
) -> None:
    # The family held two indications and the manifest names one: the import removes the second,
    # says so in its result, and the family's clinical audit trail records the indications before
    # and after as the import's change.
    second = {**_EARLIER, "id": "indication-2", "position": 2, "label": "Disorder B", "roi_query": None, "roi_chr": None}
    gene = {"hgnc_symbol": "CFTR", "gene_id": "ENST1", "chr": "chr7", "start": 10, "end": 20}
    session = _Session({"FROM genes": [gene], _READ_INDICATIONS: [dict(_EARLIER), second]})

    async def written(_session: Any, _family_uuid: str) -> list[FamilyIndicationOut]:
        return [FamilyIndicationOut(position=1, label="CFTR", roi_query="CFTR")]

    monkeypatch.setattr(family_indication_writer, "read_family_indications", written)

    [issue] = _apply(session, "CFTR")

    assert issue.code == family_package_roi.MANIFEST_INDICATION_REMOVED
    assert issue.message == (
        "The family's indication 2 (Disorder B) is not among the package's indications: the import "
        "removes it. Set it again on the family page if the family is still analysed for it."
    )
    [event] = audit_events
    assert (event["action"], event["family_identifier"], event["actor"], event["actor_id"]) == (
        "family_indications_set", "FAM001", "admin", "admin-1",
    )
    assert event["summary"].startswith("Indications set by an import: ")
    assert [item["label"] for item in event["before"]["indications"]] == ["CFTR", "Disorder B"]
    assert [item["label"] for item in event["after"]["indications"]] == ["CFTR"]
    assert event["metadata"] == {"source": "import"}


def test_an_roi_the_import_does_not_find_for_a_family_without_one_says_so() -> None:
    session = _Session({"FROM genes": []})

    [issue] = _apply(session, "NOT_A_GENE")

    assert issue.message.endswith(
        "The family's indication 1 has no region of interest, so no embryo is called and the NIPT "
        "coverage check reads no region: set it on the family page."
    )


def test_an_roi_of_a_family_in_no_project_with_an_assembly_is_not_looked_up() -> None:
    session = _Session()

    [issue] = _apply(session, "chr7:117480025-117668665", assembly_id=None)

    assert "FROM genes" not in session.sql()
    assert session.indications() == [
        _indication(label="chr7:117480025-117668665", roi_query="chr7:117480025-117668665")
    ]
    assert issue.message.startswith(
        "The region of interest of indication 1 (chr7:117480025-117668665) was not looked up: the "
        "family is in no project with an assembly. The family's indication 1 has no region of "
        "interest, "
    )


def test_an_roi_the_import_finds_is_the_indications_without_a_warning() -> None:
    session = _Session({"FROM genes": [{"hgnc_symbol": "CFTR", "gene_id": "ENST1", "chr": "chr7", "start": 10, "end": 20}]})

    assert _apply(session, "cftr") == []
    assert session.indications() == [
        _indication(
            label="CFTR",
            roi_query="cftr",
            roi_label="CFTR",
            roi_source="gene",
            roi_assembly_id=ASSEMBLY,
            roi_chr="7",
            roi_start=10,
            roi_end=20,
        )
    ]


def test_a_manifest_without_an_indication_leaves_the_familys_indications_as_they_are() -> None:
    session = _Session()

    assert _apply(session, None) == []
    assert session.statements == []


def test_the_indication_gives_the_familys_its_model_and_its_members_statuses_and_roles() -> None:
    # Without a region too: the only indication takes the members' statuses as the import left them, and
    # the affected parent and the index the manifest names.
    session = _Session(
        {
            "FROM family_members": [
                {"sample_id": "FATHER1", "clinical_status": "unknown", "carrier_status": "carrier",
                 "carrier_type": "proven", "carrier_evidence": {"source": "manifest"}},
                {"sample_id": "INDEX1", "clinical_status": "affected", "carrier_status": "unknown",
                 "carrier_type": None, "carrier_evidence": {}},
            ]
        }
    )

    issues = _apply(
        session,
        None,
        indication={"inheritance_model": "AR", "affected_parents": ["FATHER1"], "indexes": ["INDEX1"]},
        ped=f"{_COUPLE}FAM001 EMB1 FATHER1 MOTHER1 1 -9\nFAM001 INDEX1 0 0 2 -9\n",
    )

    assert issues == []
    assert session.indications() == [_indication(label="Indication", roi_query=None, inheritance_model="AR")]
    [asked] = [params for sql, params in session.statements if sql.startswith("SELECT s.sample_id")]
    assert asked["sample_ids"] == ["EMB1", "FATHER1", "INDEX1", "MOTHER1"]
    [members] = [params for sql, params in session.statements if sql.startswith("INSERT INTO family_indication_members")]
    assert [
        (member["sample_id"], member["clinical_status"], member["carrier_status"], member["carrier_type"],
         member["carrier_evidence"], member["pgt_role"])
        for member in members
    ] == [
        ("FATHER1", "unknown", "carrier", "proven", '{"source":"manifest"}', "affected_parent"),
        ("INDEX1", "affected", "unknown", None, "{}", "index"),
    ]


def test_an_indication_without_an_roi_clears_the_region_the_family_had_and_says_so() -> None:
    # The indication is the manifest's whole: an earlier region is not kept beside its model.
    session = _Session({_READ_INDICATIONS: [dict(_EARLIER)]})

    [issue] = _apply(session, None, indication={"inheritance_model": "AD"})

    assert session.indications() == [_indication(label="Indication", roi_query=None, inheritance_model="AD")]
    assert issue.code == family_package_roi.MANIFEST_ROI_UNRESOLVED
    assert issue.message == (
        "Indication 1 names no region of interest. The region of interest of the family's "
        "indication 1 (CFTR, 7:117480025-117668665) was cleared, so no embryo is called and the "
        "NIPT coverage check reads no region: set it on the family page."
    )


def test_an_indication_names_its_label_and_its_members_statuses_for_the_indication() -> None:
    # The label the package gives wins over the region's; a status the indication states for a
    # member wins over the member's own, and the statuses its model derives fill only what is
    # still unknown, in the indication alone (the members' own are written before, untouched).
    session = _Session(
        {
            "FROM genes": [{"hgnc_symbol": "CFTR", "gene_id": "ENST1", "chr": "chr7", "start": 10, "end": 20}],
            "FROM family_members": [
                {"sample_id": "FATHER1", "clinical_status": "unknown", "carrier_status": "unknown",
                 "carrier_type": None, "carrier_evidence": {}},
                {"sample_id": "MOTHER1", "clinical_status": "affected", "carrier_status": "unknown",
                 "carrier_type": None, "carrier_evidence": {}},
            ],
        }
    )

    issues = _apply(
        session,
        "CFTR",
        indication={
            "label": "Cystic fibrosis",
            "inheritance_model": "AD",
            "affected_parents": ["FATHER1"],
            "members": {"MOTHER1": {"clinical_status": "unaffected"}},
        },
        ped=f"{_COUPLE}FAM001 EMB1 FATHER1 MOTHER1 1 -9\n",
    )

    assert issues == []
    assert [indication["label"] for indication in session.indications()] == ["Cystic fibrosis"]
    [members] = [params for sql, params in session.statements if sql.startswith("INSERT INTO family_indication_members")]
    assert [(member["sample_id"], member["clinical_status"], member["pgt_role"]) for member in members] == [
        ("FATHER1", "affected", "affected_parent"),
        ("MOTHER1", "unaffected", None),
    ]
    assert not any(sql.startswith("UPDATE family_members") for sql, _params in session.statements)


@pytest.mark.parametrize(("carrier_status", "clinical_status"), [("not_carrier", "unknown"), ("unknown", "affected")])
def test_an_index_the_family_knows_as_tested_is_not_made_affected(carrier_status: str, clinical_status: str) -> None:
    # The package of a second analysis states no status of the grandmother; the family holds her test, which the
    # import kept (``merge_member_values``).
    session = _Session(
        {
            "FROM family_members": [
                {"sample_id": "PGM", "clinical_status": "unknown", "carrier_status": carrier_status,
                 "carrier_type": None, "carrier_evidence": {}},
            ],
        }
    )

    issues = _apply(
        session,
        None,
        indication={"inheritance_model": "AD", "indexes": ["PGM"]},
        ped=(
            "FAM001 PGM 0 0 2 -9\nFAM001 FATHER1 0 PGM 1 -9\nFAM001 MOTHER1 0 0 2 -9\n"
            "FAM001 EMB1 FATHER1 MOTHER1 1 -9\n"
        ),
    )

    [members] = [params for sql, params in session.statements if sql.startswith("INSERT INTO family_indication_members")]
    assert [(member["sample_id"], member["clinical_status"], member["carrier_status"]) for member in members] == [
        ("PGM", clinical_status, carrier_status)
    ]
    assert issues == []


_AR_CHILD = f"{_COUPLE}FAM001 CHILD FATHER1 MOTHER1 1 -9\nFAM001 EMB1 FATHER1 MOTHER1 1 -9\n"


@pytest.mark.parametrize(
    ("known", "told"),
    [
        ({}, ["pgt_index_status", "pgt_index_parent_status", "pgt_index_parent_status"]),
        ({"clinical_status": "unaffected", "carrier_status": "carrier", "carrier_type": "proven"}, ["pgt_index_tested_relative"]),
    ],
    ids=["nothing known", "an unaffected carrier"],
)
def test_the_result_tells_the_statuses_the_import_derived(known: dict[str, Any], told: list[str]) -> None:
    # The validation read the package alone, and announced the index as affected and both parents as proven carriers.
    row = {"clinical_status": "unknown", "carrier_status": "unknown", "carrier_type": None, "carrier_evidence": {}}
    session = _Session({"FROM family_members": [{"sample_id": "CHILD", **row, **known}]})
    ped, _errors = _parse_ped_text_strict(_AR_CHILD)
    assert ped is not None
    manifest = PackageManifest.model_validate(
        {
            "indications": [{"inheritance_model": "AR", "indexes": ["CHILD"]}],
            "family": {"members": {"EMB1": {"role": "embryo"}}},
        }
    )
    _derived, _errors, announced = _manifest_indication_statuses(manifest, ped)
    other = FamilyImportValidationIssue(code="other", message="Another warning.")

    warnings = asyncio.run(
        family_package_roi.warnings_as_imported(
            session,  # type: ignore[arg-type]
            family_id="FAM001",
            bundle=types.SimpleNamespace(manifest=manifest, ped=ped),  # type: ignore[arg-type]
            warnings=[other, *announced],
        )
    )

    assert [warning.code for warning in warnings] == ["other", *told]


def test_beside_another_indication_none_takes_the_members_own_statuses() -> None:
    # The mother is affected by indication 2's disorder (her own status, as the PED gives it).
    # Indication 1, for another disorder, does not read her as affected: with more than one
    # indication each holds only what it states and what its model derives (the owner's decision
    # of 2026-12-18), so her own status never makes a disease haplotype of indication 1.
    session = _Session(
        {
            "FROM family_members": [
                {"sample_id": "FATHER1", "clinical_status": "unknown", "carrier_status": "unknown",
                 "carrier_type": None, "carrier_evidence": {}},
                {"sample_id": "MOTHER1", "clinical_status": "affected", "carrier_status": "unknown",
                 "carrier_type": None, "carrier_evidence": {}},
            ]
        }
    )
    ped, errors = _parse_ped_text_strict(f"{_COUPLE}FAM001 EMB1 FATHER1 MOTHER1 1 -9\n")
    assert ped is not None and errors == []
    manifest = PackageManifest.model_validate(
        {"indications": [
            {"label": "Disorder A", "inheritance_model": "AR", "affected_parents": ["FATHER1"]},
            {"label": "Disorder B", "inheritance_model": "AD", "affected_parents": ["MOTHER1"]},
        ]}
    )

    issues = asyncio.run(
        family_package_roi._apply_manifest_indications(
            session,
            bundle=types.SimpleNamespace(manifest=manifest, ped=ped),
            context=_context(),
            actor="admin",
            actor_id="admin-1",
        )
    )

    assert issues == []
    first, second = [
        [(member["sample_id"], member["clinical_status"], member["carrier_status"]) for member in members]
        for sql, members in session.statements
        if sql.startswith("INSERT INTO family_indication_members")
    ]
    assert first == [("FATHER1", "unknown", "carrier"), ("MOTHER1", "unknown", "unknown")]
    assert second == [("FATHER1", "unknown", "unknown"), ("MOTHER1", "affected", "unknown")]


def test_a_gene_is_looked_up_on_its_chromosome_before_an_alt_contig() -> None:
    # As the family page does (family_indication_editor.resolve_indication_roi): a gene with a longer
    # copy on an ALT contig is the ROI on its chromosome, where the embryos are called.
    session = _Session({"FROM genes": []})

    _apply(session, "NOT_A_GENE")

    [genes] = [sql for sql, _params in session.statements if "FROM genes" in sql]
    order_by = genes[genes.index("ORDER BY") :]
    assert order_by.index("(CASE WHEN chr ~* '^(chr)?([0-9]{1,2}|X|Y|M|MT)$' THEN 0 ELSE 1 END)") < order_by.index(
        '("end" - start) DESC'
    )


def test_the_import_and_the_family_page_look_a_gene_up_with_one_query() -> None:
    # both run roi_gene_lookup's, and resolve a gene to the same region.
    from backend.app.services import family_indication_editor

    gene = {"hgnc_symbol": "CFTR", "gene_id": "ENSG00000001626", "chr": "chr7", "start": 117480025, "end": 117668665}
    page, manifest = _Session({"FROM genes": [gene]}), _Session({"FROM genes": [gene]})

    on_the_page = asyncio.run(family_indication_editor.resolve_indication_roi(page, assembly_id=ASSEMBLY, query=" cftr "))  # type: ignore[arg-type]
    in_the_manifest = asyncio.run(family_package_roi.resolve_roi(manifest, assembly_id=ASSEMBLY, query="cftr"))  # type: ignore[arg-type]

    assert page.statements == manifest.statements
    assert on_the_page == in_the_manifest == {
        "query": "cftr",
        "label": "CFTR",
        "source": "gene",
        "assembly_id": ASSEMBLY,
        "chr": "7",
        "start": 117480025,
        "end": 117668665,
    }


def test_a_value_the_message_names_shows_its_control_characters() -> None:
    session = _Session({"FROM genes": []})

    [issue] = _apply(session, "GENE\x1b[2J")

    assert "(GENE\\x1b[2J)" in issue.message


# --- The validation and the dry run: looked up as the import will ----------------------------


def _check(
    session: _Session, roi: str | None, *, project_id: str | None = PROJECT, family_id: str | None = "FAM001"
) -> FamilyImportValidationIssue | None:
    """The warning of the check of a manifest naming one indication with ``roi`` (or none)."""
    issues = asyncio.run(
        family_package_roi.manifest_indication_issues(
            session, bundle=_bundle(roi), project_id=project_id, family_id=family_id
        )
    )
    assert len(issues) <= 1
    return issues[0] if issues else None


def test_the_validation_warns_of_an_roi_the_projects_assembly_does_not_have() -> None:
    session = _Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}], "FROM genes": []})

    issue = _check(session, "NOT_A_GENE")

    assert issue is not None and issue.code == family_package_roi.MANIFEST_ROI_UNRESOLVED
    assert issue.message == (
        "The region of interest of indication 1 (NOT_A_GENE) was not found: no gene of the assembly "
        "has that name, and it is not a region such as chr7:117480025-117668665. The import gives "
        "the indication no region of interest, so no embryo is called and the NIPT coverage check "
        "reads no region: correct the package's indication, or set the region on the family page "
        "after the import."
    )
    assert [params for sql, params in session.statements if "FROM projects" in sql] == [{"project_id": PROJECT}]
    assert [params for sql, params in session.statements if "FROM genes" in sql] == [
        {"assembly_id": ASSEMBLY, "names": ["not_a_gene"], "ensembl_gene_id": None, "hgnc_id": None}
    ]
    # A check writes nothing.
    assert session.updates() == [] and session.commits == 0


def test_an_earlier_name_sets_no_region_and_the_present_symbol_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    # An embryo's calls rest on the region, so the gene itself is entered: the package imports
    # without the region, though the assembly's gene reference still holds the former name.
    serve_gene_names(
        monkeypatch,
        {"GBA": [named("GBA1", "former")], "MLL2": [named("KMT2D", "former"), named("KMT2B", "alias")]},
    )
    gene = {"hgnc_symbol": "GBA", "gene_id": "ENST1", "chr": "1", "start": 10, "end": 20}
    tables = {"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}], "FROM genes": [gene]}

    issue = _check(_Session(tables), "GBA")
    assert issue is not None and issue.code == family_package_roi.MANIFEST_ROI_UNRESOLVED
    assert issue.message.startswith(
        "The region of interest of indication 1 (GBA) was not found: GBA is a former name of GBA1: enter GBA1. "
        "The import gives the indication no region of interest"
    )
    several = _check(_Session(tables), "MLL2")
    assert several is not None
    assert "MLL2 is a former name of KMT2D and another name of KMT2B: enter the one meant." in several.message

    session = _Session({"FROM genes": [gene]})
    [left_out] = _apply(session, "GBA")
    assert "enter GBA1" in left_out.message
    assert session.indications() == [_indication(label="GBA", roi_query="GBA")]


def test_a_present_symbol_finds_a_reference_that_is_older_than_it(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch, {"GBA1": [named("GBA1", former=["GBA"], ensembl_gene_id="ENSG00000177628")]})
    session = _Session({"FROM genes": [{"hgnc_symbol": "GBA", "gene_id": "ENST1", "chr": "1", "start": 10, "end": 20}]})

    roi = asyncio.run(family_package_roi.resolve_roi(session, assembly_id=ASSEMBLY, query="GBA1"))  # type: ignore[arg-type]

    assert roi is not None and (roi["label"], roi["start"]) == ("GBA1", 10)
    [(_sql, params)] = session.statements
    assert params["names"] == ["gba1", "ensg00000177628"]


def test_without_the_gene_names_the_message_says_a_former_name_could_not_be_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serve_gene_names(monkeypatch, loaded=False)
    issue = _check(_Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}]}), "GBA")
    assert issue is not None
    assert "The gene names are not loaded, so a former name could not be checked." in issue.message


def test_the_validation_says_nothing_of_an_roi_it_finds(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services import roi_gene_lookup

    async def no_genes(session: Any, *, assembly_id: str, locus: Any) -> list[str]:
        return []

    monkeypatch.setattr(roi_gene_lookup, "fetch_locus_genes", no_genes)
    gene = {"hgnc_symbol": "CFTR", "gene_id": "ENST1", "chr": "7", "start": 1, "end": 2}
    assert _check(_Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}], "FROM genes": [gene]}), "CFTR") is None
    assert _check(_Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}]}), "chr7:1-2") is None
    assert _check(_Session(), None) is None


def test_without_a_project_the_validation_looks_the_roi_up_in_the_existing_familys_assembly() -> None:
    session = _Session(
        {
            "FROM families": [{"family_uuid": FAMILY_UUID, "metadata": {}, "sample_ids": ["S1"]}],
            "FROM family_projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}],
            "FROM genes": [],
        }
    )

    issue = _check(session, "NOT_A_GENE", project_id=None)

    assert issue is not None and issue.code == family_package_roi.MANIFEST_ROI_UNRESOLVED
    assert [params for sql, params in session.statements if "FROM genes" in sql] == [
        {"assembly_id": ASSEMBLY, "names": ["not_a_gene"], "ensembl_gene_id": None, "hgnc_id": None}
    ]


def test_with_no_assembly_to_look_it_up_in_the_validation_says_the_roi_was_not_checked() -> None:
    # A new family and no project, or a project id that names none.
    for project_id in (None, "not-a-uuid"):
        session = _Session({"FROM families": []})

        issue = _check(session, "CFTR", project_id=project_id)

        assert issue is not None and issue.code == family_package_roi.MANIFEST_ROI_NOT_CHECKED
        assert issue.message == (
            "The region of interest of indication 1 (CFTR) was not checked: it is looked up in the "
            "assembly of the family's project, and none is chosen. Choose the project the family "
            "is imported into."
        )
        assert "FROM projects" not in session.sql() and "FROM genes" not in session.sql()


def test_an_unknown_project_leaves_the_roi_unchecked() -> None:
    session = _Session({"FROM projects": []})

    issue = _check(session, "CFTR")

    assert issue is not None and issue.code == family_package_roi.MANIFEST_ROI_NOT_CHECKED


# --- The import job: the dry run and the import's result ---------------------------------------


@pytest.fixture
def package(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    root = tmp_path / "FAM001"
    root.mkdir()
    (root / "family.ped").write_text("FAM001 S1 0 0 1 2\nFAM001 S2 0 0 2 1\n", encoding="utf-8")
    (root / "manifest.yaml").write_text(
        "schema_version: 1\nfamily_id: FAM001\nped: family.ped\nindications:\n  - roi: NOT_A_GENE\n", encoding="utf-8"
    )

    async def no_warnings(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    @asynccontextmanager
    async def hold(_family_uuid: str, **_kwargs: Any):
        yield

    patch_import_modules(monkeypatch, "_existing_package_entity_warnings", no_warnings)
    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold)
    patch_import_modules(monkeypatch, "hold_family_import", no_family_import_hold)
    patch_import_modules(monkeypatch, "record_interrupted_overwrites", no_interrupted_overwrites)
    for name in (
        "_mark_family_import_unfinished",
        "_end_import_failed_before_datasets",
        "_record_family_import_finished",
        "_end_family_import_unfinished",
    ):
        patch_import_modules(monkeypatch, name, nothing)
    return root


def _roi_warnings(warnings: list[FamilyImportValidationIssue]) -> list[str]:
    return [issue.code for issue in warnings if issue.code.startswith("manifest_roi_")]


@pytest.mark.asyncio
async def test_the_dry_run_warns_of_an_roi_the_import_will_not_find(package: Path) -> None:
    session = _Session({"FROM projects": [{"assembly_id": ASSEMBLY, "assembly_name": "GRCh38"}], "FROM genes": []})

    result = await package_import.execute_family_package_import(
        session,  # type: ignore[arg-type]
        folder_path=package,
        manifest_text=kept_manifest(package),
        project_id=PROJECT,
        dry_run=True,
        user=admin_user(),
    )

    assert (result.completed, result.error) == (True, None)
    assert _roi_warnings(result.validation.warnings) == [family_package_roi.MANIFEST_ROI_UNRESOLVED]
    assert session.updates() == []


@pytest.mark.asyncio
async def test_the_import_puts_the_roi_warning_in_its_result(monkeypatch: pytest.MonkeyPatch, package: Path) -> None:
    warning = FamilyImportValidationIssue(code=family_package_roi.MANIFEST_ROI_UNRESOLVED, message="The indication has no region of interest.")
    seen: list[list[FamilyImportValidationIssue]] = []

    async def register(_session: Any, *, validation: Any, warnings: list[FamilyImportValidationIssue], **_kwargs: Any) -> Any:
        warnings.append(warning)
        context = FamilyMetadataContext(
            family_uuid=FAMILY_UUID,
            family_id="FAM001",
            project_ids=[PROJECT],
            sample_rows=[],
            sample_uuid_to_name={},
            sample_name_to_uuid={},
            affected_sample_names=[],
            assembly_id=ASSEMBLY,
            assembly_name="GRCh38",
        )
        return context, False

    async def progress(validation: Any, *_args: Any) -> None:
        seen.append(list(validation.warnings) if validation is not None else [])

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", lambda _validation: [])

    result = await package_import.execute_family_package_import(
        _Session(),  # type: ignore[arg-type]
        folder_path=package,
        manifest_text=kept_manifest(package),
        project_id=PROJECT,
        dry_run=False,
        user=admin_user(),
        progress=progress,
    )

    assert result.completed is True and result.error is None
    assert result.validation.warnings[-1] == warning
    assert "The family's indications need checking: see the warnings." in result.logs
    # The job shows it from the progress after the family's registration on.
    assert warning not in seen[0] and warning in seen[-1]




def test_the_import_and_the_family_page_read_a_region_with_one_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    # Both resolve a written region with roi_gene_lookup.resolve_roi: the same record, and no
    # gene looked up by name; a region in no gene keeps its name as written.
    from backend.app.services import family_indication_editor, roi_gene_lookup

    async def no_genes(session: Any, *, assembly_id: str, locus: Any) -> list[str]:
        return []

    monkeypatch.setattr(roi_gene_lookup, "fetch_locus_genes", no_genes)
    page, manifest = _Session({}), _Session({})

    on_the_page = asyncio.run(family_indication_editor.resolve_indication_roi(page, assembly_id=ASSEMBLY, query=" chr7:2,000-1,000 "))  # type: ignore[arg-type]
    in_the_manifest = asyncio.run(family_package_roi.resolve_roi(manifest, assembly_id=ASSEMBLY, query="chr7:2,000-1,000"))  # type: ignore[arg-type]

    assert on_the_page == in_the_manifest == {
        "query": "chr7:2,000-1,000",
        "label": "chr7:2,000-1,000",
        "source": "region",
        "assembly_id": ASSEMBLY,
        "chr": "7",
        "start": 1000,
        "end": 2000,
    }
    assert page.statements == manifest.statements == []
