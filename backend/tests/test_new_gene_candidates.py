"""The variants of the signed analyses in genes linked to a disease since their sign-out (the
owner's decisions of 2026-12-22): which genes are new for an analysis, which analyses are
searched and with which cut-offs, and on which gene a variant is a candidate.

The versions of the Mendeliome are compared by every name of a gene, so a renamed gene is not a
new one. The cut-offs are those of the small-variant page's *Phenotype priority* preset,
read here from its source. The search itself and the inheritance fit run on real Postgres and
ClickHouse in ``integration/test_new_gene_candidates_integration.py``. Synthetic values only.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas import NewGeneOut
from backend.app.services import new_gene_candidates as listing
from backend.app.services.clickhouse_variant_rows import _annotation_payload_hash
from backend.app.services.family_people import FamilyPeople
from backend.app.services.new_gene_candidates import _Mendeliome
from backend.tests._gene_name_fakes import named, serve_gene_names
from backend.tests.integration._datastores import small_variant

PROJECT = "00000000-0000-4000-8000-00000000000a"
_FRONTEND = Path(__file__).parents[2] / "frontend/src"


def _month(month: int) -> datetime:
    return datetime(2026, month, 1, tzinfo=timezone.utc)


def _mendeliome(version: int, **genes: str) -> _Mendeliome:
    """A version of the genes ``genes``: the symbol of each, by the name the panel holds it under."""
    by_name = {held.upper(): symbol for name, symbol in genes.items() for held in (name, symbol)}
    return _Mendeliome(version=version, release=f"release-{version}", created_at=_month(version), genes=by_name)


def _signed(family: str, month: int, *, analysis: str | None = None, held: tuple[str, ...] = ()) -> Any:
    return SimpleNamespace(
        family_identifier=family,
        analysis=analysis,
        family_metadata={"analyses": list(held)},
        signed_out_at=_month(month),
    )


def test_a_gene_the_earlier_version_held_under_either_name_is_not_new() -> None:
    earlier = _mendeliome(1, ENSG1="SYNA", SYNB="SYNB", ENSG3="SYNOLD")
    current = _mendeliome(2, ENSG1="SYNA", ENSG2="synb", ENSG3="SYNRENAMED", ENSG4="SYNNEW", SYNPLAIN="SYNPLAIN")
    assert current.added_since(earlier) == {"ENSG4": "SYNNEW", "SYNNEW": "SYNNEW", "SYNPLAIN": "SYNPLAIN"}
    assert current.added_since(current) == {}


def test_a_renamed_gene_is_not_new_and_a_new_one_is_searched_by_every_name(monkeypatch: pytest.MonkeyPatch) -> None:
    # The version at the sign-out holds SYNA by its former symbol. SYNNEW is new, and an annotation
    # may still name it by its own former symbol.
    serve_gene_names(
        monkeypatch,
        {
            "OLDA": [named("SYNA", "former", former=["OLDA"])],
            "SYNA": [named("SYNA", former=["OLDA"])],
            "SYNNEW": [named("SYNNEW", former=["OLDNEW"], ensembl_gene_id="ENSG4")],
        },
    )
    panels = [{"OLDA": "OLDA"}, {"SYNA": "SYNA", "ENSG4": "SYNNEW"}]
    earlier, current = (
        _Mendeliome(version=number, release=None, created_at=_month(number), genes=genes)
        for number, genes in enumerate(asyncio.run(listing._present_symbols(None, panels)), start=1)  # type: ignore[arg-type]
    )
    assert current.added_since(earlier) == {"SYNNEW": "SYNNEW", "OLDNEW": "SYNNEW", "ENSG4": "SYNNEW"}


def test_an_analysis_is_compared_with_the_version_of_its_sign_out() -> None:
    versions = [_mendeliome(2), _mendeliome(4)]
    assert [listing._mendeliome_at(versions, _month(month)).version for month in (1, 2, 3, 4, 5)] == [2, 2, 2, 4, 4]


@pytest.mark.parametrize(
    ("signed", "searched"),
    [
        (_signed("FAM", 1), True),
        (_signed("FAM", 1, analysis="long_read_wgs"), True),
        # An unnamed analysis is of the types the family holds.
        (_signed("FAM", 1, held=("pgt",)), False),
        (_signed("FAM", 1, analysis="pgt"), False),
        (_signed("FAM", 1, analysis="monogenic_nipt:ZW1", held=("long_read_wgs", "monogenic_nipt:ZW1")), False),
    ],
)
def test_only_rare_disease_analyses_are_searched(signed: Any, searched: bool) -> None:
    assert listing._rare_disease(signed) is searched


def test_the_search_uses_the_cut_offs_of_the_phenotype_priority_preset() -> None:
    source = (_FRONTEND / "pages/families/smallVariantPresets.ts").read_text(encoding="utf-8")
    preset = source.split("preset === 'phenotype_priority'")[1].split("} else if")[0]
    for helper in ("leaveOutCallsetRecurrent", "keepSpliceVariants"):
        assert f"{helper}();" in preset
        preset += source.split(f"const {helper} = () => {{")[1].split("};")[0]
    assert "const SPLICE_RESCUE_SCORE = String(SPLICEAI_PP3_SUPPORTING);" in source
    acmg = (_FRONTEND / "lib/acmg/inSilico.ts").read_text(encoding="utf-8")
    [splice] = re.findall(r"SPLICEAI_PP3_SUPPORTING = ([\d.]+);", acmg)
    expected = dict(re.findall(r"filters\.(\w+) = '([^']*)'", preset))
    # What orders and groups the page's list, not what it keeps.
    assert (expected.pop("prioritize"), expected.pop("inheritance")) == ("true", "all_compound_het_grouped")
    thresholds = dict(re.findall(r"(qual|dp|af|ad_alt): '([\d.]+)'", preset))

    context: Any = SimpleNamespace(people=FamilyPeople(affected=(("PROBAND", "PROBAND-BLOOD"), ("SIBLING",))))
    filters = listing._preset_filters(context, {"SYNB", "SYNA"})
    assert filters.gene == "SYNA, SYNB"
    assert {
        "impact": ", ".join(filters.impact),
        "exclude_clinvar": ", ".join(filters.exclude_clinvar),
        "clinvar_pathogenic_override": str(filters.clinvar_pathogenic_override).lower(),
        **{name: str(getattr(filters, name)) for name in expected if name.startswith("max_")},
    } == expected
    assert str(filters.keep_spliceai) == splice
    minima = ":".join(thresholds[name] for name in ("qual", "dp", "af", "ad_alt"))
    assert filters.sample_filters == [f"PROBAND:het|hom:{minima}:person", f"SIBLING:het|hom:{minima}:person"]


def test_a_variant_is_a_candidate_on_the_gene_its_effect_lies_in() -> None:
    new = NewGeneOut(symbol="SYNNEW", diseases=[], inheritance=[])
    genes = {"SYNNEW": new, "ENSG4": new}
    intronic = {"gene": "SYNNEW", "effect": "intron_variant", "transcript_id": "ENST1"}
    missense = {"gene": "SYNOTHER", "effect": "missense_variant", "transcript_id": "ENST2"}
    renamed = {"gene": "SYNBEFORE", "gene_id": "ENSG4", "effect": "stop_gained", "transcript_id": "ENST3"}
    record = small_variant("1-100-G-A", [intronic, missense, renamed])

    def _effects(*matched: dict[str, str]) -> dict[str, Any]:
        return listing._effects_in(record, frozenset(_annotation_payload_hash(entry) for entry in matched), genes)

    assert _effects(missense) == {}
    # By its Ensembl gene ID, under a symbol the annotation names otherwise.
    assert _effects(missense, renamed) == {"SYNNEW": renamed}
    # Kept by the ClinVar override alone: no transcript meets the filters.
    assert _effects().keys() == {"SYNNEW"}


@pytest.fixture()
def project(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The project's signed analyses and the Mendeliome's versions, and what each search is asked
    for; no search finds a candidate."""
    held: dict[str, Any] = {"signed": [], "versions": [], "searched": [], "svs_not_read": []}

    async def _visible(_session: Any, project_id: str, _user: Any) -> str:
        return project_id

    async def _signed_analyses(_session: Any, _project: str) -> list[Any]:
        return held["signed"]

    async def _versions(_session: Any) -> list[_Mendeliome]:
        return held["versions"]

    async def _links(_session: Any, *, symbols: list[str]) -> list[Any]:
        return [SimpleNamespace(symbol=symbol, monarch=[], inheritance=[]) for symbol in symbols]

    async def _candidates(_session: Any, _user: Any, _project: str, signed: Any, genes: dict[str, Any]) -> tuple[list[Any], bool]:
        held["searched"].append((signed.family_identifier, sorted(genes)))
        return [], signed.family_identifier in held["svs_not_read"]

    monkeypatch.setattr(listing, "require_visible_project", _visible)
    monkeypatch.setattr(listing, "latest_signed_analyses", _signed_analyses)
    monkeypatch.setattr(listing, "_mendeliomes", _versions)
    monkeypatch.setattr(listing, "list_gene_disease_links", _links)
    monkeypatch.setattr(listing, "_candidates", _candidates)
    return held


def _list(offset: int = 0) -> Any:
    session: Any = None
    user: Any = None
    return asyncio.run(listing.new_gene_candidates(session, project_id=PROJECT, user=user, offset=offset))


def test_the_analyses_are_searched_a_batch_at_a_time(project: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(listing, "ANALYSES_AT_ONCE", 2)
    project["versions"] = [_mendeliome(2, SYNA="SYNA"), _mendeliome(4, SYNA="SYNA", ENSG4="SYNNEW")]
    project["signed"] = [_signed("FAM3", 1), _signed("FAM1", 3), _signed("SINCE", 5), _signed("FAM2", 3)]
    first = _list()
    assert (first.analyses, first.next, first.mendeliome.version) == (3, 2, 4)
    last = _list(offset=first.next)
    assert (last.analyses, last.next) == (3, None)
    assert project["searched"] == [(family, ["ENSG4", "SYNNEW"]) for family in ("FAM1", "FAM2", "FAM3")]


def test_the_families_whose_svs_were_not_read_are_named(project: dict[str, Any]) -> None:
    # Their pairs with an SV are missing from the list.
    project["versions"] = [_mendeliome(2, SYNA="SYNA"), _mendeliome(4, SYNA="SYNA", ENSG4="SYNNEW")]
    project["signed"] = [_signed("FAM2", 1), _signed("FAM2", 1, analysis="long_read_wgs"), _signed("FAM1", 1)]
    assert _list().svs_not_read == []
    project["svs_not_read"] = ["FAM2"]
    assert _list().svs_not_read == ["FAM2"]


def test_without_a_mendeliome_nothing_is_searched(project: dict[str, Any]) -> None:
    project["signed"] = [_signed("FAM1", 1)]
    out = _list()
    assert (out.mendeliome, out.analyses, out.next, out.items) == (None, 0, None, [])
    assert project["searched"] == []
