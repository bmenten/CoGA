"""What a marked search holds of the search (``marked_searches``, REQ-TRACE-032): its filters by the
names of the list's query, what it read, and its count.

Every query parameter of the two variant lists is sent to the marking routes, and each is held under
its own name with its value: a filter the mark dropped would leave a signed search wider than the
one the analyst ran. The database reads are stubbed; ``test_e2e_marked_searches.py`` marks real
searches on real stores.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, get_args

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.app.core.postgres import get_postgres_session
from backend.app.dependencies import get_current_user
from backend.app.main import app as coga
from backend.app.routers import families_marked_searches as routes
from backend.app.schemas import MemberWithoutCallsOut, VariantPage
from backend.app.schemas.signed_record_base import SnapshotClinicalCnvRelease
from backend.app.schemas.signed_record_searches import MarkedSearchOut, MarkedSearchParameterName, SnapshotSearchInputs
from backend.app.services import marked_searches as marks
from backend.tests._gene_name_fakes import named, serve_gene_names

_LISTS = ("small-variants", "structural-variants")
# The parts of a list's query that are no filter and no order: which page or track, and whose variants.
_NOT_MARKED = {
    "page", "page_size", "count_only", "overlap", "track_mode", "track_result_limit", "project_id", "analysis",
}
# Filters of the API that neither variant page sends.
_REFUSED = {"salient_only", "sample"}

# One search per query parameter and list, which the frontend puts into words
# (``markedSearches.test.ts``): a parameter without one fails here, one without words there.
_EXAMPLES: dict[str, dict[str, dict[str, str]]] = json.loads(
    (
        Path(__file__).parents[2] / "frontend/src/pages/families/__tests__/fixtures/markedSearchExamples.json"
    ).read_text(encoding="utf-8")
)


def _query_names(path: str, method: str) -> set[str]:
    operation = coga.openapi()["paths"][path][method]
    return {parameter["name"] for parameter in operation["parameters"] if parameter["in"] == "query"}


def _marked(monkeypatch: pytest.MonkeyPatch, kind: str, params: dict[str, str], name: str = "S") -> Any:
    """The answer to marking the search ``params``, its filters as the mark would hold them."""

    async def _context(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(scope=SimpleNamespace(require_named=lambda: None))

    async def _mark(_session: Any, _context: Any, _user: Any, mark_kind: Any, name: str, filters: Any, _search: Any) -> Any:
        return MarkedSearchOut.model_validate(
            {
                **_CONTENT, "filters": [entry.model_dump() for entry in filters], "id": "m1", "kind": mark_kind,
                "name": name, "marked_by": "analyst", "marked_at": "2026-12-23T10:00:00+00:00",
                "variants_changed": False, "pedigree_changed": False,
            }
        )

    monkeypatch.setattr(routes, "build_family_metadata_context", _context)
    monkeypatch.setattr(marks, "_mark", _mark)
    app = FastAPI()
    app.include_router(routes.router, prefix="/api/families")
    app.dependency_overrides[get_postgres_session] = lambda: None
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(username="analyst")
    return TestClient(app).post(f"/api/families/F1/{kind}/marked-searches", params=params, json={"name": name})


_CNV_RELEASE = SnapshotClinicalCnvRelease(
    source="clingen", release="2026-09-01", release_date="2026-09-01", source_url=None, loaded_at=None, records=500
)
_CONTENT: dict[str, Any] = {
    "filters": [],
    "inputs": {
        "assembly": "GRCh38", "panel": None, "gene_names": [], "clinvar_release": None, "clinical_cnvs": None, "phenotype": None,
        "same_person": [], "without_calls": [], "tag_labels": {},
    },
    "variants": 3, "count": "exact", "candidate_limit": None, "genes": 2, "known_cnvs_unavailable": False,
}


def test_a_search_is_marked_by_every_parameter_of_its_list() -> None:
    marked: set[str] = set()
    for kind in _LISTS:
        of_list = _query_names(f"/api/families/{{family_id}}/{kind}", "get") - _NOT_MARKED
        of_mark = _query_names(f"/api/families/{{family_id}}/{kind}/marked-searches", "post") - _NOT_MARKED
        assert of_mark == of_list, kind
        assert set(_EXAMPLES[kind.replace("-", "_")]) == of_mark - _REFUSED, kind
        marked |= of_mark
    assert marked - _REFUSED == set(get_args(MarkedSearchParameterName))


@pytest.mark.parametrize(
    ("kind", "name"), [(kind, name) for kind in _LISTS for name in _EXAMPLES[kind.replace("-", "_")]]
)
def test_each_filter_is_held_under_its_query_name_with_its_value(
    monkeypatch: pytest.MonkeyPatch, kind: str, name: str
) -> None:
    sent = _EXAMPLES[kind.replace("-", "_")][name]
    answer = _marked(monkeypatch, kind, sent)
    assert answer.status_code == 201, answer.text
    held = {entry["name"]: entry["values"] for entry in answer.json()["filters"]}
    # A sort is held with its direction, also when the query leaves that at its default.
    assert held == {**({"order": ["asc"]} if "sort" in sent else {}), **{key: [value] for key, value in sent.items()}}


@pytest.mark.parametrize("name", sorted(_REFUSED))
def test_a_filter_no_page_searches_by_is_refused_not_dropped(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    kind = "small-variants" if name == "salient_only" else "structural-variants"
    answer = _marked(monkeypatch, kind, {name: "true"})
    assert answer.status_code == 422
    assert answer.json()["detail"] == f"A search with {name} is not marked."


@pytest.mark.parametrize("name", ["  ", "x" * 81, "De\x00novo", "De\nnovo"])
def test_a_mark_is_named_by_one_line_of_text(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    assert _marked(monkeypatch, "small-variants", {}, name).status_code == 422
    assert _marked(monkeypatch, "small-variants", {}, " De novo ").json()["name"] == "De novo"


def test_values_are_held_as_they_are_read() -> None:
    held = marks.search_filters(
        {
            "gene": " BRCA1, TTN ", "intervals": "chr7:100-200; X:1-5", "max_gnomad_af": 0.00001, "min_cadd": 20.0,
            "max_gnomad_ac": 0, "canonical_only": False, "source": None, "transcript": "  ", "impact": ["HIGH", " "],
        }
    )
    assert {entry.name: entry.values for entry in held} == {
        "gene": ["BRCA1", "TTN"], "intervals": ["7:100-200", "X:1-5"], "max_gnomad_af": ["0.00001"],
        "min_cadd": ["20"], "max_gnomad_ac": ["0"], "impact": ["HIGH"],
    }


@pytest.mark.parametrize(
    ("page", "held"),
    [
        ({"total": 12}, (12, "exact", None)),
        # A pairing search: its variants, not its pairs.
        ({"total": 4, "variant_total": 9}, (9, "exact", None)),
        # Counted to one past the limit: more than it. The limit itself is a count.
        ({"total": 10_001, "total_is_estimated": True, "count_limit": 10_000}, (10_000, "more_than", None)),
        ({"total": 10_000, "count_limit": 10_000}, (10_000, "exact", None)),
        # Only the first candidates were read.
        ({"total": 70, "total_is_estimated": True, "candidate_limit": 5_000}, (70, "at_least", 5_000)),
    ],
)
def test_the_count_is_the_pages_and_as_exact(page: dict[str, Any], held: tuple[Any, ...]) -> None:
    content = marks._content(
        VariantPage(variants=[], gene_total=3, **page), [], SnapshotSearchInputs.model_validate(_CONTENT["inputs"])
    )
    assert (content.variants, content.count, content.candidate_limit, content.genes) == (*held, 3)


# --- What the search read -----------------------------------------------------------------------


class _Session:
    commits = 0

    async def commit(self) -> None:
        self.commits += 1


def _reads(monkeypatch: pytest.MonkeyPatch, *, active: Any = None, shared: bool = True) -> dict[str, Any]:
    """Stub every read of ``_read``, each by what the test sets in the dict returned."""
    now: dict[str, Any] = {
        "small": "3:77", "structural": "1:5", "pedigree": "hash-1", "clinvar": None, "metadata": {},
    }

    def _answer(name: str) -> Any:
        async def _read(*_args: Any, **_kwargs: Any) -> Any:
            return now[name]

        return _read

    async def _active(*_args: Any) -> Any:
        return active

    async def _shared(*_args: Any) -> bool:
        return shared

    async def _clinvar(*_args: Any) -> Any:
        return SimpleNamespace(release=now["clinvar"])

    async def _cnv(*_args: Any) -> Any:
        return _CNV_RELEASE

    async def _hpo(*_args: Any) -> Any:
        return ["HP:0002", "HP:0001"], {"HP:0001": "Seizure"}

    async def _release(*_args: Any) -> Any:
        return {"release_version": "2026-09-01"}

    async def _monarch(*_args: Any) -> str:
        return "2026-10"

    async def _tags(*_args: Any, **_kwargs: Any) -> Any:
        return [SimpleNamespace(key="to_check", label="To check"), SimpleNamespace(key="report", label="Report")]

    async def _without_calls(_context: Any, *, source: str | None) -> Any:
        assert source == now.get("source")
        return [MemberWithoutCallsOut(sample_id="FATHER1", role="father", inheritance_reading="unaffected")]

    for name, stub in {
        "active_import_job": _active,
        "try_share_family_variant_writes": _shared,
        "get_family_small_variant_data_version": _answer("small"),
        "get_family_structural_variant_data_version": _answer("structural"),
        "_pedigree_hash": _answer("pedigree"),
        "fetch_family_metadata": _answer("metadata"),
        "clinical_cnv_release": _cnv,
        "clinvar_coga_read": _clinvar,
        "_affected_present_hpo": _hpo,
        "get_loaded_hpo_release": _release,
        "_monarch_release": _monarch,
        "list_small_variant_tag_definitions": _tags,
        "family_members_without_calls": _without_calls,
    }.items():
        monkeypatch.setattr(marks, name, stub)
    return now


def _context(**fields: Any) -> Any:
    return SimpleNamespace(
        **{
            "assembly_name": "GRCh38", "assembly_id": None, "family_uuid": "u1", "family_id": "F1", "project_ids": ["p1"],
            "scope": SimpleNamespace(review_analysis="wgs"),
            "people": SimpleNamespace(samples_of=lambda sample: (sample, f"{sample}_LR")),
            **fields,
        }
    )


def _read(kind: Any, context: Any = None, **filters: Any) -> Any:
    return asyncio.run(marks._read(_Session(), context or _context(), kind, marks.search_filters(filters)))


def test_a_ranked_search_of_persons_holds_what_it_read(monkeypatch: pytest.MonkeyPatch) -> None:
    now = _reads(monkeypatch)
    now.update(clinvar=datetime(2026, 11, 1, tzinfo=timezone.utc).date(), source="clair3")
    read = _read(
        "small_variants", prioritize=True, source="clair3", review_tags=["to_check"],
        sample_filters=["PROBAND:het,hom:20::::person", "MOTHER:ref"],
    )
    inputs = read.inputs.model_dump()
    assert inputs["clinvar_release"] == "2026-11-01"
    assert inputs["phenotype"] == {
        "terms": [{"hpo_id": "HP:0001", "label": "Seizure"}, {"hpo_id": "HP:0002", "label": None}],
        "hpo_release": "2026-09-01",
        "monarch_release": "2026-10",
    }
    assert inputs["same_person"] == [["PROBAND", "PROBAND_LR"]]
    assert [member["sample_id"] for member in inputs["without_calls"]] == ["FATHER1"]
    # Only the tags the search names.
    assert inputs["tag_labels"] == {"to_check": "To check"}
    assert (read.variants_version, read.structure_hash) == ("3:77", "hash-1")


def test_a_search_follows_the_variants_it_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    _reads(monkeypatch)
    assert _read("small_variants").variants_version == "3:77"
    assert _read("structural_variants").variants_version == "1:5"
    # A second hit by an SV reads the SVs too, and which of them are known syndromes.
    second_hit = _read("small_variants", require_sv_second_hit=True)
    assert (second_hit.variants_version, second_hit.inputs.clinical_cnvs) == ("3:77 1:5", _CNV_RELEASE)


def test_a_search_holds_each_gene_name_with_the_genes_it_was_read_as(monkeypatch: pytest.MonkeyPatch) -> None:
    _reads(monkeypatch)
    names = {
        "OLDA": [named("GENEA", "former")],
        "GENEB": [named("GENEB")],
        "OLDC": [named("GENEC", "former"), named("GENED", "alias")],
    }
    serve_gene_names(monkeypatch, names, unknown=["FOO1"])
    read = _read("small_variants", gene="OLDA, GENEB", exclude_gene="OLDC FOO1")
    # The filters stay as typed; beside them the genes, which no later renaming changes.
    assert [(entry.name, entry.state, [gene.symbol for gene in entry.genes]) for entry in read.inputs.gene_names] == [
        ("OLDA", "read", ["GENEA"]),
        ("GENEB", "read", ["GENEB"]),
        ("OLDC", "read", ["GENEC", "GENED"]),
        ("FOO1", "unknown", []),
    ]
    assert [entry.filter for entry in read.inputs.gene_names] == ["gene", "gene", "exclude_gene", "exclude_gene"]
    assert read.inputs.gene_names[0].genes[0].hgnc_id == "HGNC:GENEA"

    serve_gene_names(monkeypatch, names, loaded=False)
    [unchecked] = _read("structural_variants", gene="OLDA").inputs.gene_names
    assert (unchecked.state, unchecked.genes) == ("not_loaded", [])


def test_a_plain_sv_search_reads_nothing_beside_the_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    _reads(monkeypatch)
    assert _read("structural_variants").inputs.model_dump() == _CONTENT["inputs"]


@pytest.mark.parametrize("stubs", [{"active": {"id": "j1"}}, {"shared": False}, {"version": "3:77:being-written:ab"}])
def test_a_search_of_variants_being_written_is_refused(monkeypatch: pytest.MonkeyPatch, stubs: dict[str, Any]) -> None:
    version = stubs.pop("version", None)
    now = _reads(monkeypatch, **stubs)
    if version is not None:
        now["small"] = version
    with pytest.raises(HTTPException) as refused:
        _read("small_variants")
    assert (refused.value.status_code, refused.value.detail) == (409, marks.BEING_WRITTEN)


def _stopped(datasets: list[str], finished: list[str]) -> dict[str, Any]:
    """The family's metadata after a write of ``datasets`` that stopped once ``finished`` were written."""
    entry = {
        "job_id": None, "at": "2026-12-23T10:00:00+00:00", "analysis_type": None, "datasets": datasets,
        "finished_datasets": finished, "scopes": {},
    }
    return {"import_unfinished": {"run-1": entry}}


@pytest.mark.parametrize(
    ("kind", "filters", "datasets", "finished", "refused"),
    [
        ("structural_variants", {}, ["sv_needlr"], [], True),
        ("structural_variants", {}, ["mito"], [], True),
        ("small_variants", {}, ["snv"], [], True),
        # The SVs a second hit is looked for among.
        ("small_variants", {"require_sv_second_hit": True}, ["cnv"], [], True),
        # Not what the search reads, or written before the import stopped.
        ("small_variants", {}, ["sv_needlr", "qc"], [], False),
        ("structural_variants", {}, ["sv_needlr", "qc"], ["sv_needlr"], False),
    ],
)
def test_a_search_of_variants_a_stopped_write_left_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    kind: str, filters: dict[str, Any], datasets: list[str], finished: list[str], refused: bool,
) -> None:
    _reads(monkeypatch).update(metadata=_stopped(datasets, finished))
    if not refused:
        assert _read(kind, **filters).structure_hash == "hash-1"
        return
    with pytest.raises(HTTPException) as answer:
        _read(kind, **filters)
    assert (answer.value.status_code, answer.value.detail) == (409, marks.BEING_WRITTEN)


def test_a_family_without_an_assembly_has_no_search_to_mark(monkeypatch: pytest.MonkeyPatch) -> None:
    _reads(monkeypatch)
    with pytest.raises(HTTPException) as refused:
        _read("small_variants", _context(assembly_name=None))
    assert refused.value.status_code == 409


@pytest.mark.parametrize("changed", [{"small": "4:80"}, {"pedigree": "hash-2"}, {"clinvar": datetime(2026, 12, 1).date()}])
def test_a_search_during_which_what_it_read_changed_is_not_marked(
    monkeypatch: pytest.MonkeyPatch, changed: dict[str, Any]
) -> None:
    now = _reads(monkeypatch)

    async def _nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(marks, "record_family_panel_use", _nothing)
    monkeypatch.setattr(marks, "lock_clinical_audit_chain", _nothing)
    session = _Session()

    async def _search() -> VariantPage:
        now.update(changed)
        return VariantPage(total=1, variants=[])

    with pytest.raises(HTTPException) as refused:
        asyncio.run(marks._mark(session, _context(), SimpleNamespace(), "small_variants", "S", [], _search))  # type: ignore[arg-type]
    assert (refused.value.status_code, refused.value.detail) == (409, marks.CHANGED_MEANWHILE)
    assert session.commits == 0
