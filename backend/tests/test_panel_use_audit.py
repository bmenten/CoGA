"""The gene panels a family's searches apply, on its clinical audit trail (REQ-CARR-003).

A search that applies a panel records it before it runs, the first time a search of its analysis
applies that version of the panel (local version and the release of its source); a sign-out freezes
the panels recorded for its analysis, so the signed record says which panel version it used.
"""

from __future__ import annotations

from backend.tests._nipt_service_fakes import patch_nipt_attr

import asyncio
import types
from datetime import datetime, timezone
from typing import Any

import pytest

from backend.app.schemas import VariantPage

from backend.app.services import panel_use_audit as pua
from backend.app.services.analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisNotNamed, AnalysisScope
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.tests._query_results import MappingRows as _Rows

_PANEL_ID = "33333333-3333-3333-3333-333333333333"
_SR, _LR = "short_read_wgs", "long_read_wgs"


def _scope(analysis: str | None) -> AnalysisScope:
    """The reading for ``analysis`` of a family sequenced short-read and long-read."""
    return AnalysisScope(analysis=analysis, held=frozenset({_SR, _LR}))


def _panel_row(**overrides: Any) -> dict[str, Any]:
    return {
        "panel_id": _PANEL_ID,
        "name": "Epilepsy",
        "version": 2,
        "source": "panelapp",
        "external_id": "402",
        "external_version": "3.1",
        "source_updated_at": datetime(2026, 9, 1, 8, 0, tzinfo=timezone.utc),
        "source_metadata": {
            "version_created": "2026-08-01T00:00:00Z",
            "import_options": {"confidence_levels": ["3", "2"]},
        },
        "gene_count": 120,
        **overrides,
    }


class _Session:
    """A panel table of one row and a clinical audit trail held in memory."""

    def __init__(self, panel: dict[str, Any] | None) -> None:
        self.panel = panel
        self.events: list[dict[str, Any]] = []
        self.steps: list[str] = []

    async def execute(self, statement: Any, params: Any = None) -> _Rows:
        sql = str(statement)
        if "FROM gene_panels" in sql:
            self.steps.append("panel read")
            return _Rows([self.panel] if self.panel else [])
        if "pg_advisory_xact_lock" in sql:
            self.steps.append(f"locked {params['k']}")
            return _Rows([])
        if "FOR KEY SHARE" in sql:
            self.steps.append("family shared")
            return _Rows([])
        if "SELECT 1" in sql:
            self.steps.append("looked up")
            recorded = [
                event
                for event in self.events
                if event["metadata"]["analysis"] == params["analysis"]
                and event["after"]["panel_id"] == params["panel_id"]
                and str(event["after"]["version"]) == params["version"]
                and (event["after"]["external_version"] or "") == params["external_version"]
            ]
            return _Rows([{"?column?": 1}] if recorded else [])
        raise AssertionError(f"unexpected statement: {sql}")

    async def commit(self) -> None:
        self.steps.append("commit")


def _context(scope: AnalysisScope = WHOLE_FAMILY_SCOPE) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_id="FAM1",
        scope=scope,
        assembly_name=None,
    )


def _user() -> types.SimpleNamespace:
    return types.SimpleNamespace(username="analyst", email="a@example.org", id=None)


@pytest.fixture
def recorded(monkeypatch) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    async def _record(session, **kwargs):
        session.steps.append("recorded")
        session.events.append(kwargs)
        events.append(kwargs)

    monkeypatch.setattr(pua, "record_clinical_event", _record)
    return events


def _apply(
    session: _Session,
    panel_id: str | None = _PANEL_ID,
    search: str = "small_variants",
    scope: AnalysisScope = WHOLE_FAMILY_SCOPE,
) -> None:
    asyncio.run(
        pua.record_family_panel_use(
            session, context=_context(scope), panel_id=panel_id, user=_user(), search=search
        )
    )


def _applied(rows: list[dict[str, Any]], scope: AnalysisScope = WHOLE_FAMILY_SCOPE) -> list[dict[str, Any]]:
    """The panels the record of ``scope`` lists, of the family's ``panel_applied`` events ``rows``."""

    class _AuditSession:
        async def execute(self, statement: Any, params: Any = None) -> _Rows:
            assert "action = :action" in str(statement)
            assert params == {"family_uuid": _context().family_uuid, "action": "panel_applied"}
            return _Rows(rows)

    return asyncio.run(pua.applied_gene_panels(_AuditSession(), _context(scope)))


def _use(day: int, analysis: str, **panel: Any) -> dict[str, Any]:
    """A ``panel_applied`` event as the trail's read returns it: the panel, first applied on ``day``
    of October 2026 by a search of ``analysis``."""
    return {
        "created_at": datetime(2026, 10, day, 9, 0, tzinfo=timezone.utc),
        "actor": f"analyst-{day}",
        "analysis": analysis,
        "after": {**pua.panel_identity(_panel_row(**panel)), "search": "small_variants"},
    }


def test_the_first_search_with_a_panel_version_records_it(recorded) -> None:
    session = _Session(_panel_row())
    _apply(session)

    [event] = recorded
    assert event["action"] == "panel_applied"
    assert (event["family_uuid"], event["family_identifier"], event["variant_id"]) == (
        "11111111-1111-1111-1111-111111111111",
        "FAM1",
        None,
    )
    assert event["actor"] == "analyst"
    assert event["after"] == {
        "panel_id": _PANEL_ID,
        "name": "Epilepsy",
        "version": 2,
        "source": "panelapp",
        "gene_count": 120,
        "external_id": "402",
        "external_version": "3.1",
        "external_version_created": "2026-08-01T00:00:00Z",
        "confidence_levels": ["2", "3"],
        "source_updated_at": "2026-09-01T08:00:00+00:00",
        "search": "small_variants",
    }
    # The family holds no analysis.
    assert event["metadata"] == {"analysis": ""}
    assert event["summary"] == (
        "Gene panel Epilepsy version 2 (PanelApp panel 402, version 3.1) first applied to the "
        "small-variant search"
    )
    # Looked up, then again under the family's audit-chain lock, then recorded and committed.
    assert session.steps == [
        "panel read",
        "looked up",
        "family shared",
        "locked cae:FAM1",
        "looked up",
        "recorded",
        "commit",
    ]


def test_a_panel_version_already_recorded_is_not_recorded_again(recorded) -> None:
    session = _Session(_panel_row())
    _apply(session)
    _apply(session, search="structural_variants")
    _apply(session, search="small_variants_export")
    assert len(recorded) == 1
    # Nothing written, nothing locked, for a version the trail already holds.
    assert session.steps[-2:] == ["panel read", "looked up"]


def test_a_panel_version_is_recorded_once_per_analysis(recorded) -> None:
    session = _Session(_panel_row())
    for search in ("small_variants", "small_variants_export"):
        for analysis in (_SR, _LR, None):
            _apply(session, search=search, scope=_scope(analysis))
    assert [event["metadata"] for event in recorded] == [{"analysis": _SR}, {"analysis": _LR}, {"analysis": ""}]
    # The trail names the analysis of each.
    assert [event["summary"].partition("first applied ")[2] for event in recorded] == [
        "to the small-variant search of the short-read WGS",
        "to the small-variant search of the long-read WGS",
        "to the small-variant search",
    ]


def test_a_search_that_must_name_an_analysis_and_names_none_records_nothing(recorded) -> None:
    session = _Session(_panel_row())
    with pytest.raises(AnalysisNotNamed):
        _apply(session, scope=AnalysisScope(unnamed_among=(_SR, _LR), held=frozenset({_SR, _LR})))
    assert recorded == [] and session.steps == ["panel read"]


def test_a_new_version_or_a_new_panelapp_release_is_recorded_again(recorded) -> None:
    session = _Session(_panel_row())
    _apply(session)
    # The panel edited since (version 3), then PanelApp's next release
    # imported with the same genes: the local version stays, the source's release moves.
    session.panel = _panel_row(version=3)
    _apply(session)
    session.panel = _panel_row(version=3, external_version="3.2")
    _apply(session)
    assert [(event["after"]["version"], event["after"]["external_version"]) for event in recorded] == [
        (2, "3.1"),
        (3, "3.1"),
        (3, "3.2"),
    ]


def test_a_second_search_that_recorded_it_first_under_the_lock_records_nothing(recorded) -> None:
    session = _Session(_panel_row())
    looks = iter([False, True])

    async def _execute(statement: Any, params: Any = None):
        sql = str(statement)
        if "SELECT 1" in sql and "FOR KEY SHARE" not in sql:
            session.steps.append("looked up")
            return _Rows([{"?column?": 1}] if next(looks) else [])
        return await _Session.execute(session, statement, params)

    session.execute = _execute  # type: ignore[method-assign]
    _apply(session)
    assert recorded == []
    assert session.steps == ["panel read", "looked up", "family shared", "locked cae:FAM1", "looked up", "commit"]


@pytest.mark.parametrize("panel_id", [None, "", "not-a-uuid", "1; DROP TABLE gene_panels"])
def test_a_value_that_names_no_panel_records_nothing(recorded, panel_id) -> None:
    session = _Session(_panel_row())
    _apply(session, panel_id=panel_id)
    assert recorded == [] and session.steps == []


def test_a_panel_that_does_not_exist_records_nothing(recorded) -> None:
    session = _Session(None)
    _apply(session)
    assert recorded == [] and session.steps == ["panel read"]


def test_a_local_panel_names_no_source_release(recorded) -> None:
    session = _Session(
        _panel_row(source="local", external_id=None, external_version=None, source_updated_at=None, source_metadata={})
    )
    _apply(session)
    assert recorded[0]["summary"] == "Gene panel Epilepsy version 2 first applied to the small-variant search"
    assert recorded[0]["after"]["external_version"] is None
    assert recorded[0]["after"]["confidence_levels"] is None


@pytest.mark.parametrize(
    ("version", "document"), [("2", "document P-12, version 2"), (None, "document P-12")], ids=["with its version", "without"]
)
def test_a_local_panel_names_the_document_that_lays_it_down(recorded, version: str | None, document: str) -> None:
    session = _Session(_panel_row(source="local", external_id="P-12", external_version=version, source_metadata={}))
    _apply(session)
    assert recorded[0]["summary"] == (
        f"Gene panel Epilepsy version 2 ({document}) first applied to the small-variant search"
    )


def test_the_mendeliome_names_its_monarch_release(recorded) -> None:
    session = _Session(_panel_row(name="Mendeliome", source="mendeliome", external_id="mendeliome", external_version="2026-09-01"))
    _apply(session)
    assert recorded[0]["summary"] == (
        "Gene panel Mendeliome version 2 (mendeliome release 2026-09-01) first applied to the "
        "small-variant search"
    )


def test_the_signed_record_lists_each_panel_version_once_with_its_first_use() -> None:
    rows = [
        _use(10, _SR),
        _use(11, _SR, version=3),
        # A later PanelApp version of the same genes: a line of its own.
        _use(11, _SR, version=3, external_version="3.2"),
        _use(11, _SR, panel_id="44444444-4444-4444-4444-444444444444", name="Cardiomyopathy"),
        {**_use(11, _SR), "after": {"name": "no panel id"}},
        # Another analysis of the family applied version 2 later: still one line.
        _use(12, _LR),
    ]
    applied = _applied(rows)
    assert [(panel["name"], panel["version"], panel["external_version"]) for panel in applied] == [
        ("Cardiomyopathy", 2, "3.1"),
        ("Epilepsy", 2, "3.1"),
        ("Epilepsy", 3, "3.1"),
        ("Epilepsy", 3, "3.2"),
    ]
    epilepsy_v2 = applied[1]
    assert epilepsy_v2["first_applied_at"] == "2026-10-10T09:00:00+00:00"
    assert epilepsy_v2["first_applied_by"] == "analyst-10"
    assert (epilepsy_v2["first_search"], epilepsy_v2["analysis"]) == ("small_variants", _SR)
    assert (epilepsy_v2["external_id"], epilepsy_v2["external_version"]) == ("402", "3.1")


def test_an_analysis_lists_its_own_panels_and_those_of_no_analysis_the_family_holds() -> None:
    rows = [
        _use(1, "", name="Before any analysis"),
        _use(2, _SR, name="Short read"),
        _use(3, _LR, name="Long read"),
        # An analysis the family no longer holds: its panel vanishes from no record.
        _use(4, "monogenic_nipt:ZW1", name="No longer held"),
    ]
    rows = [{**row, "after": {**row["after"], "panel_id": f"p{index}"}} for index, row in enumerate(rows)]

    def listed(analysis: str) -> list[tuple[str, str | None]]:
        return [(panel["name"], panel["analysis"]) for panel in _applied(rows, _scope(analysis))]

    shared = [("Before any analysis", None), ("No longer held", "monogenic_nipt:ZW1")]
    assert listed(_SR) == [*shared, ("Short read", _SR)]
    assert listed(_LR) == [shared[0], ("Long read", _LR), shared[1]]


def test_a_later_use_of_a_panel_leaves_what_the_record_says_of_its_first() -> None:
    shared, own = _use(1, ""), _use(2, _SR)
    # So a sign-out check made after the later use still matches the record made before it.
    assert _applied([shared, own], _scope(_SR)) == _applied([shared], _scope(_SR))
    assert [panel["analysis"] for panel in _applied([own, _use(3, "")], _scope(_SR))] == [_SR]


def test_an_event_whose_record_is_no_object_names_no_panel() -> None:
    [panel] = _applied([_use(10, ""), {**_use(11, ""), "after": ["not an object"]}])
    assert (panel["name"], panel["version"], panel["external_version"]) == ("Epilepsy", 2, "3.1")
    assert panel["confidence_levels"] == ["2", "3"]


# --- The searches record the panel before they run -------------------------------------


@pytest.fixture
def order(monkeypatch) -> list[str]:
    steps: list[str] = []

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None, variant_kind=None):
        return _context()

    async def _record(session, *, context, panel_id, user, search):
        steps.append(f"recorded {panel_id} for {search}")

    from backend.app.routers import families_small_variants as small
    from backend.app.routers import families_structural_variants as structural

    async def _no_members_without_calls(context, *, source):
        return []

    for module in (small, structural):
        monkeypatch.setattr(module, "build_family_metadata_context", _ctx)
        monkeypatch.setattr(module, "record_family_panel_use", _record)
    monkeypatch.setattr(small, "family_members_without_calls", _no_members_without_calls)
    return steps


def test_the_small_variant_search_records_its_panel_before_it_runs(monkeypatch, order) -> None:
    from backend.app.routers import families_small_variants as small

    async def _search(session, **kwargs):
        order.append(f"searched {kwargs['panel_id']}")
        return VariantPage(total=0)

    monkeypatch.setattr(small, "get_family_small_variants_clickhouse", _search)
    filters = small._family_small_variant_filters(panel_id=_PANEL_ID)
    asyncio.run(
        small.get_family_small_variants(
            "FAM1",
            page=1,
            page_size=10,
            project_id=None,
            overlap=False,
            prioritize=False,
            track_mode=False,
            track_result_limit=None,
            count_only=False,
            filters=filters,
            session=object(),
            user=_user(),
        )
    )
    assert order == [f"recorded {_PANEL_ID} for small_variants", f"searched {_PANEL_ID}"]


def _export(rows: list[Any]) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        rows=rows, truncated=False, limit=50_000, truncated_reason=None, svs_not_read=False, gene_name_notes=[]
    )


def test_the_exports_record_their_panel_before_they_run(monkeypatch, order) -> None:
    from backend.app.routers import families_small_variants as small
    from backend.app.routers import families_structural_variants as structural

    async def _small_export(session, **kwargs):
        order.append(f"exported small {kwargs['panel_id']}")
        return _export([])

    async def _sv_export(session, **kwargs):
        order.append(f"exported sv {kwargs['filters'].panel_id}")
        return _export([])

    monkeypatch.setattr(small, "export_family_small_variants", _small_export)
    monkeypatch.setattr(structural, "export_family_structural_variants", _sv_export)
    asyncio.run(
        small.export_family_small_variants_csv(
            "FAM1",
            project_id=None,
            prioritize=False,
            filters=small._family_small_variant_filters(panel_id=_PANEL_ID),
            session=object(),
            user=_user(),
        )
    )
    asyncio.run(
        structural.export_family_structural_variants_csv(
            "FAM1",
            project_id=None,
            prioritize=False,
            filters=StructuralVariantQueryFilters(page=1, page_size=0, panel_id=_PANEL_ID),
            session=object(),
            user=_user(),
        )
    )
    assert order == [
        f"recorded {_PANEL_ID} for small_variants_export",
        f"exported small {_PANEL_ID}",
        f"recorded {_PANEL_ID} for structural_variants_export",
        f"exported sv {_PANEL_ID}",
    ]


def test_the_nipt_coverage_records_its_panel_before_it_reads_the_panel(monkeypatch) -> None:
    from backend.app.services import nipt_service

    steps: list[str] = []

    async def _trio_context(session, *, family_id, user, project_id=None, analysis=None):
        return object(), types.SimpleNamespace(cfdna_sample_id="CFDNA"), _context()

    async def _record(session, *, context, panel_id, user, search):
        steps.append(f"recorded {panel_id} for {search}")

    async def _targets(context, trio, sample_id, with_metadata=False):
        steps.append("targets read")
        return []

    async def _stop(*args, **kwargs):
        steps.append("panel regions read")
        raise RuntimeError("stop here")

    patch_nipt_attr(monkeypatch, "_resolve_family_trio_context", _trio_context)
    patch_nipt_attr(monkeypatch, "record_family_panel_use", _record)
    patch_nipt_attr(monkeypatch, "_load_target_rows", _targets)
    patch_nipt_attr(monkeypatch, "_resolve_nipt_target_regions", _stop)
    with pytest.raises(RuntimeError):
        asyncio.run(
            nipt_service.get_family_nipt_coverage(object(), family_id="FAM1", user=_user(), panel_id=_PANEL_ID)
        )
    assert steps == [f"recorded {_PANEL_ID} for nipt_coverage", "targets read", "panel regions read"]


def test_the_structural_variant_search_records_its_panel_before_it_runs(monkeypatch, order) -> None:
    from backend.app.routers import families_structural_variants as structural

    async def _search(session, **kwargs):
        order.append(f"searched {kwargs['filters'].panel_id}")
        return types.SimpleNamespace(total=0)

    monkeypatch.setattr(structural, "get_family_structural_variants_clickhouse", _search)
    asyncio.run(
        structural.get_family_structural_variants(
            "FAM1",
            page=1,
            page_size=10,
            filters=StructuralVariantQueryFilters(page=1, page_size=0, panel_id=_PANEL_ID),
            project_id=None,
            overlap=False,
            prioritize=False,
            track_mode=False,
            count_only=False,
            session=object(),
            user=_user(),
        )
    )
    assert order == [f"recorded {_PANEL_ID} for structural_variants", f"searched {_PANEL_ID}"]
