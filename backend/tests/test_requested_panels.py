"""The gene panels requested for an analysis (REQ-DIAG-018): which analyses have them, which one a
carrier screen reads, what a change is refused for, and what the report and the signed record say of
each. The rows, the audit events and the order are read on real Postgres in
``integration/test_requested_panels_integration.py``. Synthetic values only."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.schemas import GeneLocation
from backend.app.schemas.families import RequestedPanelOut, RequestedPanelsUpdate
from backend.app.schemas.signed_record_base import Unavailable
from backend.app.schemas.signed_record_requested_panels import SnapshotRequestedPanels
from backend.app.schemas.signed_record_searches import SnapshotMarkedSearch, SnapshotMarkedSearches
from backend.app.services import (
    marked_search_genes,
    requested_panel_update,
    requested_panels,
    signed_record_requested_panels as section,
)
from backend.app.services.analysis_gene_panel import AnalysisGenePanel
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.gene_coverage import _Coverage
from backend.app.services.gene_depth import GeneCoverageLimits, GeneDepth
from backend.app.services.gene_depth_pg import SampleGeneDepths
from backend.app.services.gene_names import ReadGeneName
from backend.app.services.marked_searches import search_filters
from backend.app.services.panel_gene_regions import _GeneResolution
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests._signed_record_fixture import NO_REQUESTED_PANELS, SNAPSHOT_BODY

_SCREEN = "expanded_carrier_screening"
_MARK = SNAPSHOT_BODY["marked_searches"]["searches"][0]
_ASSEMBLY, _OTHER_ASSEMBLY = "assembly-1", "assembly-2"


@pytest.mark.parametrize(
    ("analysis", "takes"),
    [
        (None, True),
        ("", True),
        ("long_read_wgs", True),
        (_SCREEN, True),
        ("pgt", False),
        ("monogenic_nipt:ZW1", False),
        ("conventional_nipt:ZW1", False),
    ],
)
def test_which_analyses_panels_are_requested_for(analysis: str | None, takes: bool) -> None:
    assert requested_panels.takes_requested_panels(analysis) is takes


class _Rows:
    """One answer to every query, with the parameters each was sent."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows
        self.asked: list[Any] = []

    async def execute(self, _statement: Any, params: Any = None) -> _Rows:
        self.asked.append(params)
        return self

    def mappings(self) -> _Rows:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


def _row(name: str, **fields: Any) -> dict[str, Any]:
    return {"panel_id": f"id-{name}", "name": name, "version": 2, "gene_count": 7, **fields}


@pytest.mark.parametrize(
    ("analyses", "asked", "held"),
    [
        pytest.param([], [""], [""], id="none: the family's own"),
        pytest.param(["short_read_wgs", "long_read_wgs"], ["long_read_wgs", "short_read_wgs"], ["long_read_wgs", "short_read_wgs"], id="each"),
        pytest.param(["pgt", "long_read_wgs"], ["long_read_wgs"], ["long_read_wgs", "pgt"], id="not a PGT"),
        pytest.param(["monogenic_nipt:ZW1"], [], ["monogenic_nipt:ZW1"], id="not a NIPT"),
    ],
)
def test_the_analyses_a_familys_requested_panels_are_read_for(analyses: list[str], asked: list[str], held: list[str]) -> None:
    """``held`` tells a panel requested before one of them was there, which is each one's."""
    stored = _Rows([_row("Epilepsy", analysis="", set_by="analyst", set_at=datetime(2026, 11, 19, tzinfo=UTC))])
    read = asyncio.run(requested_panels.family_requested_panels(stored, "family", {"analyses": analyses}))  # type: ignore[arg-type]
    assert read == [RequestedPanelOut(panel_id="id-Epilepsy", name="Epilepsy", version=2, gene_count=7, analysis=None)]
    (params,) = stored.asked
    assert (params["analyses"], params["held"]) == (asked, held)


@pytest.mark.parametrize(
    ("analyses", "requested", "read"),
    [
        pytest.param([_SCREEN, "long_read_wgs"], [(_SCREEN, "Couple")], "Couple", id="the one requested for the screen"),
        pytest.param([_SCREEN, "long_read_wgs"], [("long_read_wgs", "Epilepsy")], "BeGECS v3", id="another analysis's is not the screen's"),
        pytest.param([], [(None, "First"), (None, "Second")], "First", id="a family without an analysis: the first set"),
        pytest.param([], [], "BeGECS v3", id="none requested"),
    ],
)
def test_the_panel_a_carrier_screen_reads(analyses: list[str], requested: list[tuple[str | None, str]], read: str) -> None:
    stored = _Rows([_row("BeGECS v3")])
    panel = asyncio.run(
        requested_panels.carrier_screen_panel(
            stored,  # type: ignore[arg-type]
            [RequestedPanelOut(**_row(name, analysis=analysis)) for analysis, name in requested],
            {"analyses": analyses},
        )
    )
    assert panel is not None and panel.model_dump() == _row(read)
    assert stored.asked == ([{"name": "BeGECS v3"}] if read == "BeGECS v3" else [])


def test_a_carrier_screen_without_a_requested_panel_and_without_begecs_has_none() -> None:
    assert asyncio.run(requested_panels.carrier_screen_panel(_Rows([]), [], {})) is None  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("analyses", "roles", "analysis", "panels", "detail"),
    [
        (["long_read_wgs"], ["proband"], None, 1, "Name one of the analyses the family holds."),
        ([], ["proband"], "long_read_wgs", 1, "Name one of the analyses the family holds."),
        (["pgt"], ["embryo"], "pgt", 1, requested_panel_update.NOT_TAKEN),
        (["monogenic_nipt:ZW1"], ["mother"], "monogenic_nipt:ZW1", 1, requested_panel_update.NOT_TAKEN),
        ([], ["mother", "father", "embryo"], None, 1, requested_panel_update.NOT_TAKEN),
        ([_SCREEN], ["mother", "father"], _SCREEN, 2, requested_panel_update.ONE_FOR_A_SCREEN),
        ([], ["mother", "father"], None, 2, requested_panel_update.ONE_FOR_A_SCREEN),
        ([_SCREEN], ["mother", "father"], _SCREEN, 1, None),
        ([], ["proband"], None, 2, None),
        (["long_read_wgs", _SCREEN], ["proband"], "long_read_wgs", 2, None),
    ],
)
def test_what_a_change_is_refused_for(
    monkeypatch: pytest.MonkeyPatch,
    analyses: list[str],
    roles: list[str],
    analysis: str | None,
    panels: int,
    detail: str | None,
) -> None:
    context: Any = SimpleNamespace(
        family_metadata={"analyses": analyses}, sample_rows=[{"sample_id": role, "role": role} for role in roles]
    )
    # The shape of the family alone tells a couple of a family without an analysis (sample_integrity_qc).
    monkeypatch.setattr(
        requested_panel_update,
        "_qc_plan",
        lambda *_args: SimpleNamespace(profile=SimpleNamespace(application="couple" if len(roles) == 2 else "single")),
    )
    if detail is None:
        requested_panel_update._check_analysis(context, analysis, panels)
        return
    with pytest.raises(HTTPException) as refused:
        requested_panel_update._check_analysis(context, analysis, panels)
    assert (refused.value.status_code, refused.value.detail) == (422, detail)


def test_a_change_names_the_panels_it_was_made_from() -> None:
    with pytest.raises(ValueError, match="replaces"):
        RequestedPanelsUpdate.model_validate({"analysis": None, "panel_ids": []})


# --------------------------------------------------------------------------- #
# What the report and the record say of a panel
# --------------------------------------------------------------------------- #


def _panel(name: str, *genes: str, **symbols: str) -> AnalysisGenePanel:
    return AnalysisGenePanel(
        identity={
            **{key: None for key in ("source", "external_id", "external_version", "external_version_created")},
            **_row(name),
            "confidence_levels": None,
            "source_updated_at": None,
        },
        symbols={**{gene: gene for gene in genes}, **symbols},
        set_by="analyst",
        set_at=datetime(2026, 11, 19, 9, tzinfo=UTC),
    )


def _marked(name: str, kind: str = "small_variants", *, panel: int | None = None, **filters: Any) -> SnapshotMarkedSearch:
    names = [{"filter": "gene", "name": filters["gene"], "state": "as_written", "genes": []}] if "gene" in filters else []
    held = {**_MARK["inputs"]["panel"], "version": panel} if panel else None
    inputs = {**_MARK["inputs"], "panel": held, "gene_names": names}
    values = [entry.model_dump() for entry in search_filters(filters)]
    return SnapshotMarkedSearch.model_validate(
        {**_MARK, "kind": kind, "name": name, "count": "exact", "filters": values, "inputs": inputs}
    )


def _locus(gene: str, assembly: str = _ASSEMBLY) -> GeneLocation:
    return GeneLocation(gene=gene, chr="1", start=100, end=200, assembly_id=assembly)


def _depths(sample: str, **means: float) -> SampleGeneDepths:
    return SampleGeneDepths(
        sample=sample,
        filename="regions.bed.gz",
        region_length=500,
        loaded_at=datetime(2026, 11, 1, tzinfo=UTC),
        genes={gene: GeneDepth(mean, mean, mean, 500, 500) for gene, mean in means.items()},
    )


@pytest.fixture
def read(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The section of an analysis with these panels and marked searches. The reference holds SYNA and
    SYNB, SYNC in another assembly alone, and SYND is stored with its panel; PROBAND was read deep in
    SYNA and not in SYNB, FATHER1 has no depth. Version 1 of the marks' panel holds SYNA."""

    def section_of(panels: list[AnalysisGenePanel], marked: Any) -> Any:
        async def load(_session: Any, *, family_uuid: str, metadata: Any, analysis: str) -> list[AnalysisGenePanel]:
            assert (family_uuid, metadata, analysis) == ("family", {"analyses": ["long_read_wgs"]}, "long_read_wgs")
            return panels

        async def stored(_session: Any, panel_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
            assert panel_ids == [panel.panel_id for panel in panels]
            row = {"gene": "SYND", "chr": "2", "start": 1, "end": 9}
            return {panel_ids[0]: [{**row, "assembly_id": _ASSEMBLY}]}

        async def resolve(_session: Any, names: list[str], *, stated_symbols: Any) -> Any:
            assert set(names) == {gene for panel in panels for gene in panel.symbols}
            regions = [_locus("SYNA"), _locus("ENSG2"), _locus("SYNC", _OTHER_ASSEMBLY)]
            return _GeneResolution(names=names, regions=regions, missing=[], symbols={})

        async def coverage(_session: Any, _context: Any, _scope: Any, genes: Any) -> _Coverage:
            assert genes == {symbol: [symbol] for panel in panels for symbol in panel.gene_symbols}
            return _Coverage(
                genes=genes,
                limits=GeneCoverageLimits(20, 5, None, None),
                samples=[_depths("PROBAND", SYNA=40.0, SYNB=1.0)],
                without_depth=["FATHER1"],
            )

        async def versions(_session: Any, asked: Any) -> Any:
            return {key: {"SYNA": "SYNA"} for key in asked if key[1] == 1}

        serve_gene_names(monkeypatch)
        monkeypatch.setattr(section, "load_requested_panels", load)
        monkeypatch.setattr(section, "_fetch_panel_regions", stored)
        monkeypatch.setattr(section, "_resolve_gene_regions", resolve)
        monkeypatch.setattr(section, "_read_coverage", coverage)
        monkeypatch.setattr(marked_search_genes, "panel_version_genes", versions)
        context: Any = SimpleNamespace(
            family_uuid="family",
            family_metadata={"analyses": ["long_read_wgs"]},
            assembly_id=_ASSEMBLY,
            scope=AnalysisScope(analysis="long_read_wgs"),
        )
        searches = marked if isinstance(marked, Unavailable) else SnapshotMarkedSearches(searches=marked)
        session: Any = None
        return asyncio.run(section.requested_panels_read(session, context, searches))

    return section_of


_EPILEPSY = _panel("Epilepsy", "SYNA", "SYNC", "SYND", ENSG2="SYNB")


def test_each_panel_says_what_was_searched_and_what_was_not_read_of_its_genes(read: Any) -> None:
    found = read(
        [_EPILEPSY, _panel("Ataxia", "SYNC")],
        [
            _marked("Epilepsy, version 1", panel=1),
            _marked("By name", gene="SYNB"),
            _marked("Off the panel", gene="SYNZ"),
            _marked("Tagged", review_tags=["report"]),
            _marked("Deleted panel", panel=9),
            _marked("Every SV", "structural_variants"),
        ],
    )
    assert isinstance(found, SnapshotRequestedPanels)
    epilepsy, ataxia = found.panels
    assert (epilepsy.name, epilepsy.set_by, epilepsy.set_at) == ("Epilepsy", "analyst", "2026-11-19T09:00:00+00:00")
    assert epilepsy.genes_digest == _EPILEPSY.frozen()["genes_digest"]
    # SYNC has a place in another assembly only; SYND's is the one stored with the panel.
    assert epilepsy.genes_without_coordinates == ["SYNC"]
    assert epilepsy.small_variants.model_dump() == {
        "searches": ["Epilepsy, version 1", "By name"],
        "genes_not_read": ["SYNC", "SYND"],
    }
    assert epilepsy.structural_variants.model_dump() == {"searches": ["Every SV"], "genes_not_read": []}
    assert [entry.model_dump() for entry in epilepsy.coverage] == [
        {"sample": "PROBAND", "partly": [], "not_assessed": ["SYNB", "SYNC", "SYND"]}
    ]
    # No marked small-variant search reads a gene of it: said once, not gene by gene.
    assert ataxia.small_variants.model_dump() == {"searches": [], "genes_not_read": []}
    assert (found.searches_not_told, found.without_depth) == (["Deleted panel"], ["FATHER1"])


def test_two_searches_of_one_name_are_told_apart(read: Any) -> None:
    found = read([_EPILEPSY], [_marked("Panel", panel=1), _marked("Panel", gene="SYNZ")])
    assert found.panels[0].small_variants.searches == ["Panel"]


def test_an_analysis_without_a_requested_panel_says_so_and_reads_nothing_more(read: Any) -> None:
    assert read([], Unavailable(unavailable="not read")).model_dump() == NO_REQUESTED_PANELS


def test_marks_that_could_not_be_read_are_never_read_as_no_search(read: Any) -> None:
    assert read([_EPILEPSY], Unavailable(unavailable="not read")) == section.MARKS_NOT_READ


def test_a_gene_stored_by_a_former_symbol_has_the_place_of_its_present_one(monkeypatch: pytest.MonkeyPatch) -> None:
    async def stored(*_args: Any) -> dict[str, Any]:
        return {}

    async def resolve(_session: Any, _names: list[str], *, stated_symbols: Any) -> _GeneResolution:
        read = [ReadGeneName("SYNOLD", "read", (named("SYNA", "former", former=["SYNOLD"]),))]
        return _GeneResolution(names=["SYNA"], regions=[_locus("SYNA")], missing=[], symbols={}, read=read)

    monkeypatch.setattr(section, "_fetch_panel_regions", stored)
    monkeypatch.setattr(section, "_resolve_gene_regions", resolve)
    session: Any = None
    loci = asyncio.run(section._gene_loci(session, [_panel("Epilepsy", "SYNOLD")], _ASSEMBLY))
    assert list(loci) == ["SYNOLD"]


def test_without_an_assembly_no_gene_has_a_place() -> None:
    session: Any = None
    assert asyncio.run(section._gene_loci(session, [_EPILEPSY], None)) == {}
