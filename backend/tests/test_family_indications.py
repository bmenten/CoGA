"""The family's indications (``family_indications``) and their editor (``family_indication_editor``).

An indication's region of interest: a query that reads as a region
(``chr7:117,480,000-117,670,000``, one position, the bounds in either order) is stored as that
region without a look-up; any other query is a gene, looked up in the family's assembly with
exact symbol matches first, then the largest span, then the symbol; a gene the assembly lacks is
refused (404). The region drives what a PGT family's calls, lineage and QC read, so a query never
resolves to a guess.

The indications as stored: a write replaces the family's list in order, each with its members;
a read gives them back, a region only once it resolved. The editor saves the whole list in the
assembly the family is read in (a family with none is refused, 400), under the family's pedigree
lock, refuses a member the family does not hold or one listed twice, keeps the evidence of a
member whose statuses it keeps, and records the list before and after on the family's clinical
audit trail. Sessions are faked; all values are synthetic.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.tests._query_results import FragmentSession, MappingRows, SingleRow
from backend.app.schemas import (
    FamilyIndicationMemberOut,
    FamilyIndicationOut,
    FamilyIndicationsUpdate,
    FamilyRegionOfInterestOut,
)
from backend.app.schemas.causal_variants import CarrierTest, CausalVariant
from backend.app.schemas.families import indications_version
from backend.app.services import (
    family_indication_editor,
    family_indication_writer,
    family_indications,
    family_service,
    roi_gene_lookup,
)
from backend.app.services.roi_gene_lookup import roi_region
from backend.app.services.sv_gene_location import Locus
from backend.tests._gene_name_fakes import named, serve_gene_names


@pytest.fixture(autouse=True)
def _no_gene_is_renamed(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch)


class _RecordingSession:
    def __init__(self, row) -> None:
        self.row = row
        self.sql: str | None = None
        self.params = None

    async def execute(self, statement, params=None):
        self.sql = str(statement)
        self.params = params
        return SingleRow(self.row)


@pytest.mark.asyncio
async def test_a_gene_query_is_ordered_by_exact_symbol_then_span() -> None:
    session = _RecordingSession(
        {
            "hgnc_symbol": "BRCA1",
            "gene_id": "ENSG00000012048",
            "chr": "17",
            "start": 43_044_295,
            "end": 43_125_482,
        }
    )

    payload = await family_indication_editor.resolve_indication_roi(
        session,
        assembly_id="assembly-uuid",
        query="BRCA1",
    )

    assert payload == {
        "query": "BRCA1",
        "label": "BRCA1",
        "source": "gene",
        "assembly_id": "assembly-uuid",
        "chr": "17",
        "start": 43_044_295,
        "end": 43_125_482,
    }
    assert session.sql is not None
    # Exact symbol matches rank first, then largest span, then symbol name.
    normalized_sql = " ".join(session.sql.split())
    assert "CASE WHEN" in normalized_sql
    assert '("end" - start) DESC, hgnc_symbol' in normalized_sql
    assert session.params == {"assembly_id": "assembly-uuid", "names": ["brca1"], "ensembl_gene_id": None, "hgnc_id": None}


@pytest.mark.parametrize(
    ("query", "region"),
    [
        ("chr7:117,480,000-117,670,000", ("7", 117_480_000, 117_670_000)),
        ("  7:117480000-117670000 ", ("7", 117_480_000, 117_670_000)),
        # The bounds in the other order are the same region.
        ("chrX:2000-1000", ("X", 1000, 2000)),
        # One position is a region of one base.
        ("CHR1:12345", ("1", 12_345, 12_345)),
    ],
)
def test_a_query_that_reads_as_a_region_is_that_region(query: str, region: tuple[str, int, int]) -> None:
    assert roi_region(query) == region


@pytest.mark.parametrize("query", ["CFTR", "chr7", "chr7:", "chr7:12-", "7:-5-10", "chr7:1.5-2"])
def test_a_query_that_is_no_region_is_left_to_the_gene_lookup(query: str) -> None:
    assert roi_region(query) is None


@pytest.mark.asyncio
async def test_a_region_is_stored_as_given_and_named_by_the_genes_it_lies_in(monkeypatch: pytest.MonkeyPatch) -> None:
    looked_up: list[Any] = []

    async def genes(session: Any, *, assembly_id: str, locus: Any) -> list[str]:
        looked_up.append((assembly_id, locus))
        return ["GENE7"]

    monkeypatch.setattr(roi_gene_lookup, "fetch_locus_genes", genes)

    payload = await family_indication_editor.resolve_indication_roi(
        _RecordingSession(None), assembly_id="assembly-uuid", query=" chr7:2,000-1,000 "
    )

    assert payload == {
        "query": "chr7:2,000-1,000",
        "label": "GENE7",
        "source": "region",
        "assembly_id": "assembly-uuid",
        "chr": "7",
        "start": 1000,
        "end": 2000,
    }
    assert looked_up == [("assembly-uuid", Locus("7", 1000, 2000))]


@pytest.mark.parametrize(
    ("genes", "name"),
    [
        ([], "chr7:1000-2000"),
        (["GENE1"], "GENE1"),
        (["GENE1", "GENE2", "GENE3"], "GENE1, GENE2, GENE3"),
        (["GENE1", "GENE2", "GENE3", "GENE4", "GENE5"], "GENE1, GENE2, GENE3 +2"),
    ],
)
def test_a_region_is_named_by_at_most_three_of_its_genes_else_as_written(genes: list[str], name: str) -> None:
    assert roi_gene_lookup.region_name("chr7:1000-2000", genes) == name


@pytest.mark.asyncio
async def test_a_gene_the_assembly_lacks_is_refused() -> None:
    with pytest.raises(HTTPException) as refused:
        await family_indication_editor.resolve_indication_roi(_RecordingSession(None), assembly_id="assembly-uuid", query="NOTAGENE")

    assert (refused.value.status_code, refused.value.detail) == (
        404,
        "The region of interest NOTAGENE was not found: no gene of the assembly has that name, and it is not a "
        "region such as chr7:117480025-117668665.",
    )


@pytest.mark.asyncio
async def test_an_earlier_name_is_refused_and_the_present_symbol_named(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch, {"GBA": [named("GBA1", "former")]})
    held = {"hgnc_symbol": "GBA", "gene_id": "ENST1", "chr": "1", "start": 10, "end": 20}
    with pytest.raises(HTTPException) as refused:
        await family_indication_editor.resolve_indication_roi(
            _RecordingSession(held), assembly_id="assembly-uuid", query="GBA"
        )
    assert (refused.value.status_code, refused.value.detail) == (
        404,
        "The region of interest GBA was not found: GBA is a former name of GBA1: enter GBA1.",
    )


# --- The indications as stored --------------------------------------------------------------


class _WritingSession:
    """Records each statement and its parameters; an inserted indication's id is ``ind-<n>``."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]] | None = None) -> None:
        self.answers = answers or {}
        self.executed: list[tuple[str, Any]] = []
        self.commits = 0

    async def execute(self, statement: Any, params: Any = None) -> Any:
        sql = " ".join(str(statement).split())
        self.executed.append((sql, params))
        for fragment, rows in self.answers.items():
            if fragment in sql:
                return _Rows(rows)
        return _Rows([{"id": f"ind-{len(self.executed)}"}])

    async def commit(self) -> None:
        self.commits += 1

    def ran(self, start: str) -> list[Any]:
        return [params for sql, params in self.executed if sql.startswith(start)]


class _Rows(MappingRows):
    def scalar_one(self) -> Any:
        return next(iter(self.all()[0].values()))


_CFTR = {"query": "CFTR", "label": "CFTR", "source": "gene", "assembly_id": "assembly-38", "chr": "7",
         "start": 117_480_025, "end": 117_668_665}


@pytest.mark.asyncio
async def test_a_write_replaces_the_familys_indications_in_order_with_their_members() -> None:
    session = _WritingSession()
    member = family_indications.IndicationMember(
        sample_id="FATHER1", carrier_status="carrier", carrier_type="proven", carrier_evidence={"b": 2, "a": 1},
        pgt_role="affected_parent", carrier_test=CarrierTest(variants=[1], report="R-1"),
    )

    await family_indication_writer._write_indications(
        session,  # type: ignore[arg-type]
        "family-uuid",
        [
            family_indications.Indication(label="CFTR", roi_query="CFTR", roi=_CFTR, inheritance_model="AR", causal_variants=(CausalVariant(name="A deletion"),), members=(member,)),
            family_indications.Indication(label="Disorder B", inheritance_model="XLR", clear_donor="egg"),
        ],
    )

    assert session.ran("DELETE FROM family_indications") == [{"family_uuid": "family-uuid"}]
    assert session.ran("INSERT INTO family_indications") == [
        {"family_uuid": "family-uuid", "position": 1, "label": "CFTR", "roi_query": "CFTR", "roi_label": "CFTR",
         "roi_source": "gene", "roi_assembly_id": "assembly-38", "roi_chr": "7", "roi_start": 117_480_025,
         "roi_end": 117_668_665, "inheritance_model": "AR", "clear_donor": None,
         "causal_variants": '[{"alt":null,"carried_by":null,"chr":null,"name":"A deletion","pos":null,"ref":null}]'},
        {"family_uuid": "family-uuid", "position": 2, "label": "Disorder B", "roi_query": None, "roi_label": None,
         "roi_source": None, "roi_assembly_id": None, "roi_chr": None, "roi_start": None, "roi_end": None,
         "inheritance_model": "XLR", "clear_donor": "egg", "causal_variants": "[]"},
    ]
    [members] = session.ran("INSERT INTO family_indication_members")
    # A member is inserted only when the family holds it (the SELECT from family_members).
    assert members == [
        {"indication_id": "ind-2", "family_uuid": "family-uuid", "sample_id": "FATHER1", "clinical_status": "unknown",
         "carrier_status": "carrier", "carrier_type": "proven",
         # The test under a key of its own, beside what the status was derived from.
         "carrier_evidence": '{"a":1,"b":2,"test":{"report":"R-1","variants":[1]}}',
         "pgt_role": "affected_parent"}
    ]
    # The caller owns the transaction.
    assert session.commits == 0


@pytest.mark.asyncio
async def test_a_write_of_more_indications_than_a_family_may_have_is_refused() -> None:
    session = _WritingSession()
    many = [family_indications.Indication(label=f"I{n}") for n in range(family_indications.MAX_INDICATIONS + 1)]

    with pytest.raises(ValueError):
        await family_indication_writer._write_indications(session, "family-uuid", many)  # type: ignore[arg-type]

    assert session.executed == []


@pytest.mark.asyncio
async def test_the_indications_are_read_in_order_with_their_members_and_a_region_only_once_resolved() -> None:
    session = FragmentSession(
        {
            "FROM family_indications": [
                {"id": "i1", "position": 1, "label": "CFTR", "roi_query": "CFTR", "roi_label": None,
                 "roi_source": "gene", "roi_assembly_id": "assembly-38", "roi_chr": "7", "roi_start": 1,
                 "roi_end": 2, "inheritance_model": "AR", "clear_donor": None,
                 "causal_variants": [{"chr": "7", "pos": 2, "ref": "G", "alt": "A", "name": None, "carried_by": "both"},
                                     {"chr": "7", "pos": 9, "ref": "G", "alt": "A", "name": None, "carried_by": None}]},
            ],
            "FROM family_indication_members": [
                {"indication_id": "i1", "sample_id": "FATHER1", "clinical_status": "unknown",
                 "carrier_status": "carrier", "carrier_type": "proven", "pgt_role": None,
                 "carrier_evidence": {"inheritance_model": "AR", "test": {"variants": [1], "report": "R-1"}}},
                {"indication_id": "i1", "sample_id": "INDEX1", "clinical_status": "affected",
                 "carrier_status": "unknown", "carrier_type": None, "carrier_evidence": None, "pgt_role": "index"},
            ],
        }
    )

    [indication] = await family_indications.read_family_indications(session, "family-uuid")  # type: ignore[arg-type]

    assert (indication.position, indication.label, indication.inheritance_model) == (1, "CFTR", "AR")
    # A region without its own label is named by its query.
    assert indication.roi is not None and (indication.roi.label, indication.roi.chr) == ("CFTR", "7")
    assert indication.causal_variants == [
        CausalVariant(chr="7", pos=2, ref="G", alt="A", carried_by="both"), CausalVariant(chr="7", pos=9, ref="G", alt="A"),
    ]
    # The second lies outside the region (7:1-2).
    assert indication.causal_variants_outside == [2]
    assert [
        (m.sample_id, m.clinical_status, m.pgt_role, m.carrier_evidence, m.carrier_test) for m in indication.members
    ] == [
        ("FATHER1", "unknown", None, {"inheritance_model": "AR"}, CarrierTest(variants=[1], report="R-1")),
        ("INDEX1", "affected", "index", {}, None),
    ]

    unresolved = FragmentSession({"FROM family_indications": [{
        "id": "i1", "position": 1, "label": "NOT_A_GENE", "roi_query": "NOT_A_GENE", "roi_label": None,
        "roi_source": None, "roi_assembly_id": None, "roi_chr": None, "roi_start": None, "roi_end": None,
        "inheritance_model": "XLR", "clear_donor": "sperm", "causal_variants": [],
    }]})
    [without] = await family_indications.read_family_indications(unresolved, "family-uuid")  # type: ignore[arg-type]
    assert (without.roi_query, without.roi, without.members) == ("NOT_A_GENE", None, [])
    assert (indication.clear_donor, without.clear_donor) == (None, "sperm")
    # A family without indications reads no members.
    empty = FragmentSession()
    assert await family_indications.read_family_indications(empty, "family-uuid") == []  # type: ignore[arg-type]
    assert len(empty.executed) == 1


def test_an_indication_is_named_by_its_region_else_its_query() -> None:
    assert family_indications.indication_label("cftr", _CFTR) == "CFTR"
    assert family_indications.indication_label(" NOT_A_GENE ", None) == "NOT_A_GENE"
    assert family_indications.indication_label(None, None) == "Indication"


# --- The indication editor --------------------------------------------------------------------


def _held(position: int = 1, label: str = "CFTR", **member: Any) -> FamilyIndicationOut:
    return FamilyIndicationOut(
        position=position,
        label=label,
        roi_query=label,
        inheritance_model="AR",
        members=[FamilyIndicationMemberOut(sample_id="FATHER1", **member)],
    )


def _editor(
    monkeypatch: pytest.MonkeyPatch,
    *,
    held: list[FamilyIndicationOut] | None = None,
    after: list[FamilyIndicationOut] | None = None,
) -> dict[str, Any]:
    """The editor with its reads, writes, look-ups and audit faked: the family holds ``held``
    before the save and ``after`` it (one indication by default). Returns what they saw."""
    seen: dict[str, Any] = {"written": [], "events": [], "reads": 0, "held": list(held or [])}

    async def read(_session: Any, _family_uuid: str) -> list[FamilyIndicationOut]:
        seen["reads"] += 1
        if seen["reads"] == 1:
            return list(held or [])
        return list(after) if after is not None else [_held(clinical_status="affected")]

    async def write(_session: Any, family_uuid: str, indications: Any) -> None:
        seen["written"].append((family_uuid, list(indications)))

    async def resolve(_session: Any, *, assembly_id: str, query: str) -> dict[str, Any] | None:
        seen["resolved"] = (assembly_id, query)
        return dict(_CFTR, query=query) if query == "CFTR" else None

    async def event(_session: Any, **kwargs: Any) -> None:
        seen["events"].append(kwargs)

    # The editor reads the list it saves over; the writer writes, reads the list after and audits.
    monkeypatch.setattr(family_indication_editor, "read_family_indications", read)
    monkeypatch.setattr(family_indication_writer, "read_family_indications", read)
    monkeypatch.setattr(family_indication_writer, "_write_indications", write)
    monkeypatch.setattr(family_indication_editor, "resolve_roi", resolve)
    monkeypatch.setattr(family_indication_writer, "record_clinical_event", event)
    return seen


def _save(seen: dict[str, Any], update: dict[str, Any], *, assembly_id: str | None = "assembly-38") -> _WritingSession:
    """Save ``update`` made from the indications the family holds (``_editor``), at their version."""
    session = _WritingSession()
    update = {"indications_version": indications_version(seen["held"]), **update}
    asyncio.run(
        family_indication_editor.save_family_indications(
            session,  # type: ignore[arg-type]
            family_uuid="family-uuid",
            family_identifier="FAM1",
            member_ids=["FATHER1", "MOTHER1", "EMB1"],
            assembly_id=assembly_id,
            assembly_name="GRCh38",
            update=FamilyIndicationsUpdate.model_validate(update),
            actor="admin",
            actor_id="admin-1",
        )
    )
    return session


def test_the_editor_saves_the_list_looked_up_on_the_assembly_and_audits_it(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _editor(monkeypatch)

    session = _save(
        seen,
        {"indications": [{"label": " CF ", "roi_query": " CFTR ", "inheritance_model": "AR", "members": [
            {"sample_id": "FATHER1", "carrier_status": "carrier", "carrier_type": "proven", "pgt_role": "affected_parent"},
            # A carrier type only for a carrier.
            {"sample_id": "MOTHER1", "carrier_status": "unknown", "carrier_type": "obligate"},
        ]}]}
    )

    assert seen["resolved"] == ("assembly-38", "CFTR")
    [(family_uuid, [indication])] = seen["written"]
    assert (family_uuid, indication.label, indication.roi_query, indication.inheritance_model) == (
        "family-uuid", "CF", "CFTR", "AR",
    )
    assert indication.roi["chr"] == "7"
    assert [(m.sample_id, m.carrier_status, m.carrier_type, m.pgt_role) for m in indication.members] == [
        ("FATHER1", "carrier", "proven", "affected_parent"),
        ("MOTHER1", "unknown", None, None),
    ]
    [event] = seen["events"]
    assert (event["action"], event["family_identifier"], event["summary"]) == (
        family_indication_writer.INDICATIONS_ACTION, "FAM1", "Indications set by the indication editor: CFTR",
    )
    assert event["before"] == {"indications": []} and event["after"]["indications"][0]["label"] == "CFTR"
    assert event["metadata"] == {"source": "editor"}
    assert session.commits == 1


def test_an_indication_saved_without_a_label_is_named_by_its_region(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _editor(monkeypatch)

    _save(seen, {"indications": [{"label": " ", "roi_query": "CFTR", "members": []}, {"roi_query": None, "members": []}]})

    [(_family_uuid, indications)] = seen["written"]
    assert [indication.label for indication in indications] == ["CFTR", "Indication"]


def test_the_status_an_indication_states_of_a_donor_is_saved_and_audited(monkeypatch: pytest.MonkeyPatch) -> None:
    before = _held().model_copy(update={"inheritance_model": "XLR"})
    after = before.model_copy(update={"clear_donor": "egg"})
    seen = _editor(monkeypatch, held=[before], after=[after])
    _save(seen, {"indications": [{"position": 1, "label": "CFTR", "inheritance_model": "XLR", "clear_donor": "egg"}]})

    [(_uuid, [written])] = seen["written"]
    assert (written.inheritance_model, written.clear_donor) == ("XLR", "egg")
    [event] = seen["events"]
    assert [event[side]["indications"][0]["clear_donor"] for side in ("before", "after")] == [None, "egg"]
    # The version a save names follows the statement: a list read before it is refused.
    assert indications_version([before]) != indications_version([after])


def test_the_causal_variants_and_a_members_test_are_saved_and_audited(monkeypatch: pytest.MonkeyPatch) -> None:
    evidence = {"derived_from": "indications[0].affected_parents"}
    before = _held(carrier_status="carrier", carrier_type="proven", carrier_evidence=evidence)
    test = {"variants": [2], "report": "R-1"}
    variants = [
        {"name": "Deletion of exons 2 and 3", "carried_by": "mother"},
        {"chr": "chr7", "pos": 117_559_590, "ref": "ATCT", "alt": "A", "name": "c.1521_1523del", "carried_by": "father"},
    ]
    after = before.model_copy(update={"causal_variants": [CausalVariant.model_validate(one) for one in variants]})
    seen = _editor(monkeypatch, held=[before], after=[after])

    _save(seen, {"indications": [{"position": 1, "label": "CFTR", "roi_query": "CFTR", "inheritance_model": "AR",
        "causal_variants": variants,
        "members": [
            {"sample_id": "FATHER1", "carrier_status": "carrier", "carrier_type": "proven", "carrier_test": test},
        ],
    }]})

    [(_family_uuid, [written])] = seen["written"]
    assert list(written.causal_variants) == after.causal_variants
    # The test leaves what the status was derived from as it was.
    [father] = written.members
    assert (father.carrier_test, father.carrier_evidence) == (CarrierTest.model_validate(test), evidence)
    [event] = seen["events"]
    assert [len(event[side]["indications"][0]["causal_variants"]) for side in ("before", "after")] == [0, 2]


def test_an_empty_list_clears_the_indications(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _editor(monkeypatch, held=[_held()], after=[])

    _save(seen, {"indications": []})

    assert seen["written"] == [("family-uuid", [])]
    assert seen["events"][0]["summary"] == "Indications cleared by the indication editor"


def test_a_save_that_leaves_the_indications_as_they_were_records_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    # The list is written again, and the trail records no change: there was none.
    seen = _editor(monkeypatch, held=[_held()], after=[_held()])

    _save(seen, {"indications": [{"position": 1, "label": "CFTR", "roi_query": "CFTR", "members": []}]})

    assert len(seen["written"]) == 1 and seen["events"] == []


def test_a_member_whose_statuses_the_save_keeps_keeps_its_evidence(monkeypatch: pytest.MonkeyPatch) -> None:
    held = _held(carrier_status="carrier", carrier_type="proven", carrier_evidence={"source": "manifest"})
    for position, statuses, evidence in (
        (1, {"carrier_status": "carrier", "carrier_type": "proven"}, {"source": "manifest"}),
        (1, {"carrier_status": "carrier", "carrier_type": "obligate"}, {}),
        # A new indication keeps no evidence, whatever its statuses.
        (None, {"carrier_status": "carrier", "carrier_type": "proven"}, {}),
    ):
        seen = _editor(monkeypatch, held=[held])
        _save(seen, {"indications": [
            {"position": position, "label": "CFTR", "members": [{"sample_id": "FATHER1", **statuses}]}
        ]})
        [(_uuid, [indication])] = seen["written"]
        assert indication.members[0].carrier_evidence == evidence


def test_an_indication_moved_up_keeps_its_own_evidence_not_that_of_the_one_it_replaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Indication 1 removed: indication 2 is written at position 1 with its own members' evidence,
    # never that of the indication that had position 1, though their statuses are alike.
    statuses = {"carrier_status": "carrier", "carrier_type": "proven"}
    first = _held(1, "CFTR", **statuses, carrier_evidence={"source": "first"})
    second = _held(2, "HBB", **statuses, carrier_evidence={"source": "second"})
    seen = _editor(monkeypatch, held=[first, second])

    _save(seen, {"indications": [
        {"position": 2, "label": "HBB", "roi_query": "HBB", "members": [{"sample_id": "FATHER1", **statuses}]}
    ]})

    [(_uuid, [indication])] = seen["written"]
    assert indication.label == "HBB"
    assert indication.members[0].carrier_evidence == {"source": "second"}


def test_an_indication_whose_query_the_save_keeps_keeps_its_region_as_it_was_looked_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A region that was not found stays not found, and a found one stays as found: neither is
    # looked up again, so saving another indication never refuses or moves this one.
    found = _held(1, "CFTR").model_copy(update={"roi": FamilyRegionOfInterestOut(**_CFTR)})
    unresolved = _held(2, "NOTAGENE")
    seen = _editor(monkeypatch, held=[found, unresolved])

    _save(seen, {"indications": [
        {"position": 1, "label": "CFTR", "roi_query": "CFTR"},
        {"position": 2, "label": "NOTAGENE", "roi_query": "NOTAGENE"},
    ]})

    assert "resolved" not in seen
    [(_uuid, [first, second])] = seen["written"]
    assert (first.roi["chr"], first.roi["start"]) == (_CFTR["chr"], _CFTR["start"])
    assert second.roi is None


@pytest.mark.parametrize(
    ("update", "assembly_id", "refusal"),
    [
        ({"indications": [{"label": f"I{n}"} for n in range(6)]}, "assembly-38",
         (400, "A family has at most 5 indications.")),
        ({"indications": [{"position": 2, "label": "A"}]}, "assembly-38", (400, "The family has no indication 2")),
        ({"indications": [{"position": 1, "label": "A"}, {"position": 1, "label": "B"}]}, "assembly-38",
         (400, "Indication 1 is listed twice")),
        ({"indications": [{"label": "CF", "roi_query": "CFTR"}]}, None, (400, "Family does not define an assembly")),
        ({"indications": [{"label": "X", "roi_query": "NOTAGENE"}]}, "assembly-38",
         (404, "The region of interest NOTAGENE was not found: no gene of the assembly has that name, and it is "
          "not a region such as chr7:117480025-117668665.")),
        ({"indications": [{"label": "X", "members": [{"sample_id": "STRANGER"}]}]}, "assembly-38",
         (400, "STRANGER is not a member of the family")),
        ({"indications": [{"label": "X", "members": [{"sample_id": "EMB1"}, {"sample_id": "EMB1"}]}]}, "assembly-38",
         (400, "EMB1 is listed twice")),
        # Only an X-linked recessive disorder's calls read what is stated of a donor.
        ({"indications": [{"label": "X", "inheritance_model": "AR", "clear_donor": "egg"}]}, "assembly-38",
         (400, "Only an XLR indication states a donor's status")),
        ({"indications": [{"label": "X", "clear_donor": "sperm"}]}, "assembly-38",
         (400, "Only an XLR indication states a donor's status")),
        ({"indications": [{"label": "X", "roi_query": "CFTR", "causal_variants": [
            {"chr": "8", "pos": 1_000, "ref": "G", "alt": "A"},
        ]}]}, "assembly-38", (400, "Causal variant 1 is not on the chromosome of the region of interest.")),
        ({"indications": [{"label": "X", "members": [
            {"sample_id": "EMB1", "carrier_status": "carrier", "carrier_test": {"variants": [1], "report": "R-1"}},
        ]}]}, "assembly-38", (400, "EMB1 has a test for causal variant 1, which the indication does not name")),
        # Made from another version of the family's indications than it holds: another save or an
        # import changed them since the list was read, and the save would put back what they changed.
        ({"indications": [], "indications_version": indications_version([])}, "assembly-38",
         (409, "The family's indications changed since they were read: reload the family page and make the change again.")),
    ],
    ids=[
        "too-many", "unknown-position", "position-twice", "no-assembly", "unresolved", "not-a-member", "twice",
        "donor-of-another-model", "donor-without-a-model", "variant-elsewhere", "test-of-no-variant", "another-version",
    ],
)
def test_the_editor_refuses_what_it_cannot_save_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, update: dict[str, Any], assembly_id: str | None, refusal: tuple[int, str]
) -> None:
    seen = _editor(monkeypatch, held=[_held()])

    with pytest.raises(HTTPException) as refused:
        _save(seen, update, assembly_id=assembly_id)

    assert (refused.value.status_code, refused.value.detail) == refusal
    assert seen["written"] == [] and seen["events"] == []


@pytest.mark.asyncio
async def test_the_family_page_saves_in_the_assembly_the_family_is_read_in_under_its_pedigree_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    steps: list[Any] = []

    async def context(_session: Any, **kwargs: Any) -> Any:
        steps.append(("context", kwargs["project_id"]))
        return SimpleNamespace(
            family_uuid="family-uuid", family_id="FAM1", assembly_id="assembly-38", assembly_name="GRCh38",
            sample_rows=[{"sample_id": "FATHER1"}, {"sample_id": "EMB1"}],
        )

    async def lock(_session: Any, family_identifier: str) -> None:
        steps.append(("lock", family_identifier))

    async def save(_session: Any, **kwargs: Any) -> None:
        steps.append(("save", kwargs["assembly_id"], kwargs["assembly_name"], kwargs["member_ids"], kwargs["actor_id"]))

    async def family_record(*_args: Any, **_kwargs: Any) -> str:
        return "the family"

    monkeypatch.setattr(family_service, "build_family_metadata_context", context)
    monkeypatch.setattr(family_service, "lock_family_pedigree", lock)
    monkeypatch.setattr(family_service, "save_family_indications", save)
    monkeypatch.setattr(family_service, "get_family_record", family_record)

    result = await family_service.update_family_indications_for_admin(
        object(),  # type: ignore[arg-type]
        "FAM1",
        FamilyIndicationsUpdate(indications=[], indications_version="v1", project_id="project-1"),
        SimpleNamespace(id="admin-1", username="admin"),  # type: ignore[arg-type]
    )

    assert result == "the family"
    # The project asked for is the one the family's context, and so its assembly, is read for.
    assert steps == [
        ("context", "project-1"),
        ("lock", "FAM1"),
        ("save", "assembly-38", "GRCh38", ["FATHER1", "EMB1"], "admin-1"),
    ]


@pytest.mark.parametrize(
    ("held", "indications", "confirmed", "refused"),
    [
        # A second beside the family's one keeps indication 1's statuses, which an import or a PED
        # upload of one indication took from the members' own: refused unless confirmed.
        ([_held()], [{"position": 1, "label": "CFTR"}, {"label": "HBB"}], False, True),
        ([_held()], [{"position": 1, "label": "CFTR"}, {"label": "HBB"}], True, False),
        # Nothing is kept from a sole indication: two new in its place, two beside none, a third.
        ([_held()], [{"label": "A"}, {"label": "B"}], False, False),
        ([], [{"label": "A"}, {"label": "B"}], False, False),
        (
            [_held(1), _held(2, "HBB")],
            [{"position": 1, "label": "CFTR"}, {"position": 2, "label": "HBB"}, {"label": "C"}],
            False,
            False,
        ),
    ],
    ids=["second-unconfirmed", "second-confirmed", "two-in-place", "two-beside-none", "third"],
)
def test_a_second_indication_beside_the_familys_one_needs_its_statuses_confirmed(
    monkeypatch: pytest.MonkeyPatch,
    held: list[FamilyIndicationOut],
    indications: list[dict[str, Any]],
    confirmed: bool,
    refused: bool,
) -> None:
    seen = _editor(monkeypatch, held=held)
    update = {"indications": indications, "first_indication_confirmed": confirmed}

    if refused:
        with pytest.raises(HTTPException) as refusal:
            _save(seen, update)
        assert (refusal.value.status_code, refusal.value.detail) == (
            400, family_indication_editor.FIRST_INDICATION_UNCONFIRMED,
        )
        assert seen["written"] == []
    else:
        _save(seen, update)
        [(_uuid, written)] = seen["written"]
        assert len(written) == len(indications)
