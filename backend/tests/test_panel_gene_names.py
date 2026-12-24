"""A panel's genes, named by a former name or an alias (REQ-DATA-020).

A panel keeps the present symbol of a name of one gene and its version records the name it was given,
so a paper's GBA is found as GBA1. A name several genes have is refused where a person saves the
panel, and kept without coordinates where PanelApp or Monarch gives it. A gene is found in a gene
reference older than its symbol too, and the gene coverage reads it there. The rule itself is tested in ``test_gene_names.py``; the panel
tables here are the stand-in of ``test_gene_panel_versions.py``.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.schemas import GeneLocation, GeneNameChoiceOut, GeneNameNoteOut
from backend.app.services import gene_coverage, panel_gene_regions, panel_panelapp_mendeliome as ppm
from backend.app.services.gene_depth import GeneCoverageLimits, GeneDepth
from backend.app.services.gene_depth_pg import SampleGeneDepths
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests.test_gene_panel_versions import (
    _BRCA1_ID,
    GRCH38,
    T2T,
    _admin,
    _create,
    _edit,
    _import_panelapp,
    _PanelApp,
    _PanelDb,
)

_BRCA1 = {"former": ["OLDBRCA1"], "ensembl_gene_id": _BRCA1_ID}
_NAMES = {
    "BRCA1": [named("BRCA1", **_BRCA1)],
    "OLDBRCA1": [named("BRCA1", "former", **_BRCA1)],
    "TTN": [named("TTN"), named("CFTR", "alias")],
    "SHARED": [named("CFTR", "former"), named("TTN", "alias")],
}
_SHARED = "SHARED is a former name of CFTR and another name of TTN"


@pytest.fixture(autouse=True)
def _names(monkeypatch: pytest.MonkeyPatch) -> None:
    serve_gene_names(monkeypatch, _NAMES)


def _loci(regions: list[GeneLocation]) -> list[tuple[str, str | None, int]]:
    return [(region.gene, region.assembly, region.start) for region in regions]


def test_a_panel_keeps_the_present_symbol_and_its_version_the_name_given() -> None:
    admin = _admin()
    db = _PanelDb(admin)

    out = _create(db, admin, ["OLDBRCA1", "NOTAGENE1", "brca1"])

    assert out.panel.genes == ["BRCA1", "NOTAGENE1"]
    assert "OLDBRCA1 is saved as BRCA1" in (out.message or "")
    assert _loci(out.panel.regions) == [("BRCA1", "GRCh38", 43_044_295), ("BRCA1", "T2T-CHM13v2.0", 44_000_000)]
    [archived] = db.versions
    assert json.loads(archived["genes"]) == ["BRCA1", "NOTAGENE1"]
    assert json.loads(archived["source_metadata"]) == {"replaced_names": {"OLDBRCA1": "BRCA1"}}


def test_a_saved_panel_changes_only_when_it_is_saved_again(monkeypatch: pytest.MonkeyPatch) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    serve_gene_names(monkeypatch)
    db.reference_genes.append(("OLDBRCA1", GRCH38, "17", 1, 2, None))
    panel_id = _create(db, admin, ["OLDBRCA1"]).panel.id

    # HGNC renames the gene: the panel stays as it was saved, until a superuser saves it again.
    serve_gene_names(monkeypatch, _NAMES)
    assert db.genes[panel_id] == ["OLDBRCA1"]
    out = _edit(db, admin, panel_id, ["OLDBRCA1"])
    assert (out.panel.version, out.panel.genes) == (2, ["BRCA1"])
    assert json.loads(db.versions[0]["genes"]) == ["OLDBRCA1"]


def test_a_gene_is_found_in_a_reference_that_has_another_symbol_for_it() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    db.reference_genes = [
        # By the Ensembl gene ID, whatever the reference calls the gene, before its symbol there.
        ("CLONE1", GRCH38, "17", 10, 20, _BRCA1_ID),
        ("BRCA1", GRCH38, "4", 70, 80, "ENSG00000000002"),
        # By the former symbol, in a reference that gives no IDs.
        ("OLDBRCA1", T2T, "17", 30, 40, None),
        ("SHARED", GRCH38, "9", 1, 2, None),
    ]

    out = _create(db, admin, ["BRCA1"])

    assert _loci(out.panel.regions) == [("BRCA1", "GRCh38", 10), ("BRCA1", "T2T-CHM13v2.0", 30)]


def test_a_former_name_and_the_ensembl_gene_id_of_its_gene_are_one_gene() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    # The reference still has the former symbol for the ID.
    db.reference_genes = [("OLDBRCA1", GRCH38, "17", 10, 20, _BRCA1_ID)]

    out = _create(db, admin, ["OLDBRCA1", _BRCA1_ID])

    assert out.panel.genes == [_BRCA1_ID]
    assert _loci(out.panel.regions) == [(_BRCA1_ID, "GRCh38", 10)]


def test_a_name_several_genes_have_is_refused_and_nothing_is_saved() -> None:
    admin = _admin()
    db = _PanelDb(admin)
    db.reference_genes.append(("SHARED", GRCH38, "9", 1, 2, None))
    refusals: list[tuple[int, str]] = []
    with pytest.raises(HTTPException) as refused:
        _create(db, admin, ["TTN", "SHARED"])
    refusals.append((refused.value.status_code, refused.value.detail))
    assert db.writes() == []

    panel_id = _create(db, admin, ["TTN"]).panel.id
    saved = len(db.statements)
    with pytest.raises(HTTPException) as refused:
        _edit(db, admin, panel_id, ["TTN", "SHARED"])
    refusals.append((refused.value.status_code, refused.value.detail))
    assert db.writes(since=saved) == []
    assert refusals == [(400, f"{_SHARED}: enter the one meant.")] * 2


def test_the_check_says_what_each_name_is_saved_as_and_asks_which_gene_is_meant() -> None:
    db = _PanelDb(_admin())

    out = asyncio.run(panel_gene_regions.check_gene_symbols(db, ["OLDBRCA1", "SHARED", "TTN", "NOTAGENE1"]))  # type: ignore[arg-type]

    assert (out.found, out.missing) == (["BRCA1", "TTN"], ["NOTAGENE1"])
    assert out.saved_as == {"OLDBRCA1": "BRCA1"}
    assert out.to_choose == [GeneNameChoiceOut(name="SHARED", meaning=_SHARED, symbols=["CFTR", "TTN"])]
    assert out.name_notes == [
        GeneNameNoteOut(text="OLDBRCA1 is a former name of BRCA1: the panel keeps BRCA1.", warning=False),
        GeneNameNoteOut(text="TTN is also another name of CFTR.", warning=False),
    ]


def test_without_the_gene_names_a_panel_keeps_each_name_and_says_it_was_not_checked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    serve_gene_names(monkeypatch, _NAMES, loaded=False)
    admin = _admin()
    db = _PanelDb(admin)

    out = _create(db, admin, ["OLDBRCA1", "TTN"])
    check: Any = asyncio.run(panel_gene_regions.check_gene_symbols(db, ["OLDBRCA1"]))  # type: ignore[arg-type]

    assert out.panel.genes == ["OLDBRCA1", "TTN"]
    assert "The gene names are not loaded, so a former name could not be checked" in (out.message or "")
    assert check.name_notes == [
        GeneNameNoteOut(
            text="The gene names are not loaded, so a former name could not be checked. Kept as typed: OLDBRCA1.",
            warning=True,
        )
    ]


def test_a_panelapp_import_replaces_a_former_name_and_lists_a_name_of_several_genes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admin = _admin()
    db = _PanelDb(admin)
    db.reference_genes.append(("SHARED", GRCH38, "9", 1, 2, None))
    _PanelApp(
        monkeypatch,
        genes=["OLDBRCA1", "SHARED"],
        regions=[GeneLocation(gene="OLDBRCA1", chr="17", start=43_000_000, end=43_200_000)],
    )

    out = _import_panelapp(db, admin)

    assert out.panel.genes == ["BRCA1", "SHARED"]
    assert out.missing_genes == ["SHARED"]
    # PanelApp's own coordinates are the gene's under the symbol the panel keeps.
    assert _loci(out.panel.regions)[0] == ("BRCA1", "GRCh38", 43_000_000)
    assert {region.gene for region in out.panel.regions} == {"BRCA1"}
    assert (out.message or "").endswith(f"; OLDBRCA1 is saved as BRCA1; {_SHARED}, so it is kept as given")
    assert json.loads(db.versions[0]["source_metadata"])["replaced_names"] == {"OLDBRCA1": "BRCA1"}


def test_the_mendeliome_replaces_a_former_name_and_lists_a_name_of_several_genes() -> None:
    admin = _admin()
    db = _PanelDb(admin, monarch=(["OLDBRCA1", "SHARED", "TTN"], "2026-10-01"))

    built = asyncio.run(ppm.regenerate_mendeliome(db, admin))  # type: ignore[arg-type]

    assert db.genes[built.panel.id] == ["BRCA1", "SHARED", "TTN"]
    assert built.message.endswith(f"; OLDBRCA1 is saved as BRCA1; {_SHARED}, so it is kept as given.")
    assert json.loads(db.versions[0]["source_metadata"])["replaced_names"] == {"OLDBRCA1": "BRCA1"}


def _depth(lowest: float) -> GeneDepth:
    return GeneDepth(mean=lowest, lowest=lowest, highest=lowest, measured_bases=100, exon_bases=100)


def test_the_gene_coverage_reads_a_gene_under_every_name_it_alone_has(monkeypatch: pytest.MonkeyPatch) -> None:
    # The panel holds the present symbols; the gene reference the depths were read by, and the
    # annotation of the mother's pathogenic variant, are older.
    reference = {"OLDBRCA1": _depth(30), "CFTR": _depth(15), "OTHER": _depth(1)}
    limits = GeneCoverageLimits(
        assessed_from=20, not_assessed_below=10, assessed_profile=None, not_assessed_profile=None
    )

    async def panels(*_args: Any) -> list[dict[str, Any]]:
        return [{"panel_id": "panel-1", "version": 1, "name": "A panel"}]

    async def genes(*_args: Any) -> dict[tuple[str, int], dict[str, str]]:
        return {("panel-1", 1): {"BRCA1": "BRCA1", "CFTR": "CFTR", "TTN": "TTN"}}

    async def depths(*_args: Any, genes: set[str], **_options: Any) -> list[SampleGeneDepths]:
        held = {name: depth for name, depth in reference.items() if name in genes}
        return [SampleGeneDepths("MOTHER", "regions.bed.gz", 500, datetime(2026, 12, 1, tzinfo=timezone.utc), held)]

    async def of_the_profile(*_args: Any, **_options: Any) -> GeneCoverageLimits:
        return limits

    async def carriers(*_args: Any) -> dict[str, set[str]]:
        return {"OLDBRCA1": {"MOTHER"}, "SHARED": {"MOTHER"}}

    async def no_other_method(*_args: Any) -> dict[str, Any]:
        return {}

    for name, stand_in in {
        "applied_gene_panels": panels,
        "panel_version_genes": genes,
        "family_gene_depths": depths,
        "resolve_gene_coverage_limits": of_the_profile,
        "_pathogenic_carriers": carriers,
        "_other_methods": no_other_method,
    }.items():
        monkeypatch.setattr(gene_coverage, name, stand_in)
    scope = SimpleNamespace(analysis=None, held=())
    context: Any = SimpleNamespace(
        scope=SimpleNamespace(require_named=lambda: scope), people=SimpleNamespace(people=[("MOTHER",)]), family_uuid="f"
    )

    page = asyncio.run(
        gene_coverage.family_gene_coverage(
            None, context, user=None, panel_id=None, include_assessed=True, count_only=False  # type: ignore[arg-type]
        )
    )
    assert {gene.gene: (gene.samples[0].status, gene.samples[0].lowest, gene.pathogenic_in) for gene in page.genes} == {
        "BRCA1": ("assessed", 30, ["MOTHER"]),
        # A former name another gene has too says nothing of either gene.
        "CFTR": ("partly", 15, []),
        "TTN": ("not_assessed", None, []),
    }

    record = asyncio.run(gene_coverage.gene_coverage_record(None, context, scope))  # type: ignore[arg-type]
    [mother] = record.samples
    assert (mother.assessed, [gene.gene for gene in mother.partly], mother.not_assessed) == (1, ["CFTR"], ["TTN"])

    # A gene reference that holds two of the gene's names: the least assessed one counts.
    reference["BRCA1"] = _depth(5)
    [mother] = asyncio.run(gene_coverage.gene_coverage_record(None, context, scope)).samples  # type: ignore[arg-type]
    assert mother.not_assessed == ["BRCA1", "TTN"]
