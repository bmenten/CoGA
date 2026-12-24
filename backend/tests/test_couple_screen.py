"""The *Carrier couple* reading put together (``couple_screen``, REQ-CARR-005): the groups, what was not
read, the criteria, and a family that is not read as a couple. The reads of each store are stood in for
(``integration/test_couple_screen_integration.py`` makes them); the rule and the gene matching are real.

Most cases here are of a false reassurance: a data type, a gene or a partner that was not read, which
must never look like a gene without a finding. Samples, genes and values are synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from backend.app.schemas import FamilyParaphaseTableOut, FamilyRepeatExpansionTableOut
from backend.app.schemas.couple_screen import CoupleGeneOut, CoupleScreenOut
from backend.app.schemas.signed_record_base import PanelVersionOut, Unavailable
from backend.app.schemas.tracks import UnansweredLociOut, UnansweredLocusOut
from backend.app.services import couple_screen
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints
from backend.app.services.couple_findings import SmallVariantFindings
from backend.app.services.couple_rule import CoupleFinding
from backend.app.services.gene_coverage import _Coverage
from backend.app.services.gene_depth import GeneCoverageLimits, GeneDepth
from backend.app.services.gene_depth_pg import SampleGeneDepths
from backend.app.services.signed_record_findings import FINDING_KINDS
from backend.app.services.signout_scope import WHOLE_FAMILY
from backend.app.services.sv_gene_index_service import SvGenesUnknown
from backend.app.services.sv_gene_location import Locus
from backend.app.services.unanswered_loci import CatalogueLocus
from backend.tests._second_hit_fakes import family

_NO_SESSION: Any = None
_WOMAN, _MAN = 0, 1
_DEEP = GeneDepth(mean=40.0, lowest=35.0, highest=45.0, measured_bases=900, exon_bases=900)
_SHALLOW = GeneDepth(mean=5.0, lowest=2.0, highest=8.0, measured_bases=900, exon_bases=900)
_READ = ("GENEA", "GENEB", "SMN1", "CYP21A2", "DMD", "FMR1")


def _couple_family(*samples: str) -> Any:
    context = family(*(samples or ("WOMAN", "MAN")), males=["MAN"])
    context.relationship_rows.append({"relationship_type": "couple", "sample_id_a": "WOMAN", "sample_id_b": "MAN"})
    return context


def _answered(**not_answered: tuple[str, ...]) -> UnansweredLociOut:
    """What Paraphase or the repeat caller left open: by region or locus, the samples without an answer."""
    return UnansweredLociOut(
        loci=[
            UnansweredLocusOut(
                locus_id=locus, name=locus, genes=[_GENES_OF[locus]], disease="", no_call=list(samples), not_in_file=[]
            )
            for locus, samples in not_answered.items()
        ],
        weak_evidence_loci=[],
        without_calls=[],
        targeted=False,
    )


_GENES_OF = {"smn1_smn2": "SMN1", "FXS_FMR1": "FMR1", "HD_HTT": "FMR1"}


@dataclass
class _Stores:
    """What the couple's data hold; as set up, both partners are fully read and carry nothing."""

    panel: dict[str, str] = field(default_factory=lambda: {"GENEA": "GENEA", "GENEB": "GENEB", "SMN1": "SMN1"})
    reference: list[Any] = field(default_factory=list)
    small: list[CoupleFinding] = field(default_factory=list)
    svs: list[CoupleFinding] = field(default_factory=list)
    # The gene names the small variants were read by.
    small_read_in: tuple[str, ...] = ()
    cut_short: bool = False
    paraphase: UnansweredLociOut | None = field(default_factory=_answered)
    repeats: UnansweredLociOut | None = field(default_factory=_answered)
    kinds: frozenset[str] = FINDING_KINDS
    small_loaded: bool = True
    without_calls: Collection[str] = ()
    with_svs: Collection[str] = ("WOMAN", "MAN")
    coding: Collection[str] | None = _READ
    depth: dict[str, dict[str, GeneDepth]] = field(
        default_factory=lambda: {sample: dict.fromkeys(_READ, _DEEP) for sample in ("WOMAN", "MAN")}
    )


@pytest.fixture
def stores(monkeypatch: pytest.MonkeyPatch) -> _Stores:
    held = _Stores()

    def answers(name: str, reply: Any) -> None:
        async def read(*args: Any, **named: Any) -> Any:
            return reply(*args, **named)

        monkeypatch.setattr(couple_screen, name, read)

    def structural(*_args: Any) -> list[CoupleFinding]:
        if held.coding is None:
            raise SvGenesUnknown("The assembly holds no gene transcripts.")
        return held.svs

    def small_variants(_session: Any, _context: Any, _partners: Any, panel: PanelFilterConstraints) -> SmallVariantFindings:
        held.small_read_in = panel.genes
        return SmallVariantFindings(held.small, held.cut_short)

    async def panel(_session: Any, _context: Any) -> Any:
        return PanelVersionOut(panel_id="panel", name="BeGECS v3", version=2, gene_count=len(held.panel))

    monkeypatch.setattr(couple_screen, "_couple_panel", panel)
    answers("panel_version_genes", lambda _session, _versions: {("panel", 2): held.panel})
    answers("couple_gene_names", lambda *_args: held.reference)
    answers("_fetch_panel_constraints", lambda *_args, **_named: PanelFilterConstraints(genes=tuple(held.panel)))
    answers("small_variant_findings", small_variants)
    answers("structural_variant_findings", structural)
    answers("fetch_gene_places", lambda *_args, **_named: dict.fromkeys(held.coding or (), Locus("1", 1, 2)))
    answers("finding_kinds_held", lambda *_args: held.kinds)
    answers("get_family_paraphase_table_response", lambda *_a, **_n: FamilyParaphaseTableOut(unanswered=held.paraphase))
    answers("get_family_repeat_expansion_table_response", lambda *_a, **_n: FamilyRepeatExpansionTableOut(unanswered=held.repeats))
    answers(
        "repeat_catalogue_loci",
        lambda _session: [
            CatalogueLocus("FXS_FMR1", "FMR1", ("FMR1",), "", inheritance="XD"),
            CatalogueLocus("HD_HTT", "FMR1", ("FMR1",), "", inheritance="AD"),
        ],
    )
    answers("family_members_without_calls", lambda *_a, **_n: [SimpleNamespace(sample_id=name) for name in held.without_calls])
    answers("_family_has_small_variants", lambda _context: held.small_loaded)
    answers("samples_with_structural_calls", lambda *_a, **_n: set(held.with_svs))
    answers(
        "_read_coverage",
        lambda _session, _context, _scope, genes: _Coverage(
            genes=genes,
            limits=GeneCoverageLimits(20.0, 10.0, None, None),
            samples=[
                SampleGeneDepths(sample, "d.bed", 100, datetime(2026, 1, 1, tzinfo=UTC), depths)
                for sample, depths in held.depth.items()
            ],
            without_depth=[],
        ),
    )
    return held


def _finding(gene: str, *carriers: int, weight: Any = "known", **fields: Any) -> CoupleFinding:
    values: dict[str, Any] = {
        "kind": "small_variant",
        "key": f"{gene}-{carriers}",
        "name": f"{gene} c.1A>G",
        "basis": "ClinVar Pathogenic",
        "x_linked": False,
        **fields,
    }
    return CoupleFinding(
        weight=weight, gene_names=(("gene", gene),), carriers={partner: "0/1" for partner in carriers}, **values
    )


def _record(context: Any = None) -> CoupleScreenOut:
    out = asyncio.run(couple_screen.couple_screen_record(_NO_SESSION, context or _couple_family(), WHOLE_FAMILY))
    assert isinstance(out, CoupleScreenOut)
    return out


def _listed(genes: list[CoupleGeneOut]) -> dict[str, str]:
    return {gene.gene: gene.reason for gene in genes}


def test_a_couple_fully_read_without_a_finding_lists_nothing(stores: _Stores) -> None:
    out = _record()
    assert (out.at_risk, out.to_assess, out.unmatched, out.set_aside, out.not_read) == ([], [], [], [], [])
    assert [(partner.samples, partner.sex) for partner in out.partners] == [(["WOMAN"], "female"), (["MAN"], "male")]


def test_the_findings_of_every_data_type_make_one_gene_at_risk(stores: _Stores) -> None:
    stores.small = [_finding("GENEA", _WOMAN), _finding("GENEB", _WOMAN), _finding("DMD", _MAN, x_linked=True)]
    stores.svs = [_finding("GENEA", _MAN, kind="structural_variant", locus="1:1-2", other_families=4)]
    out = _record()
    assert _listed(out.at_risk) == {
        "DMD": "X-linked: the finding of one partner is enough",
        "GENEA": "Both partners carry a disease-causing finding",
    }
    # GENEB: one partner alone, the other fully read.
    assert out.to_assess == []
    dmd, gene_a = out.at_risk
    assert (dmd.on_panel, gene_a.on_panel) == (False, True)
    assert [[finding.kind for finding in partner.findings] for partner in gene_a.partners] == [
        ["small_variant"],
        ["structural_variant"],
    ]
    assert gene_a.partners[1].findings[0].other_families == 4


def test_an_uncertain_finding_is_to_assess_before_a_gene_that_was_not_fully_read(stores: _Stores) -> None:
    stores.small = [
        _finding("GENEA", _WOMAN),
        _finding("GENEB", _WOMAN),
        _finding("GENEB", _MAN, weight="uncertain"),
    ]
    stores.depth["MAN"]["GENEA"] = _SHALLOW
    assert _listed(_record().to_assess) == {
        "GENEB": "At risk if the uncertain findings are disease-causing",
        "GENEA": "One partner carries a disease-causing finding, and the other was not fully read in this gene",
    }


@pytest.mark.parametrize(
    ("gap", "not_read", "sentence"),
    [
        ({"small_loaded": False}, "small variants not loaded", "MAN: no small variants loaded."),
        ({"without_calls": ["MAN"]}, "small variants not loaded", "MAN: no small variants loaded."),
        (
            {"cut_short": True},
            "not every small variant read",
            "More than 5,000 small variants pass the limits: not all were read.",
        ),
        ({"with_svs": ["WOMAN"]}, "SVs not loaded", "MAN: no SVs loaded."),
        ({"depth": {"WOMAN": dict.fromkeys(_READ, _DEEP)}}, "depth per gene not loaded", "MAN: no depth per gene loaded."),
        (
            {"depth": {"WOMAN": dict.fromkeys(_READ, _DEEP), "MAN": dict.fromkeys(_READ, _SHALLOW)}},
            "not assessed by depth",
            "MAN: 6 of 6 genes not fully assessed by depth.",
        ),
        (
            {"depth": {"WOMAN": dict.fromkeys(_READ, _DEEP), "MAN": {}}},
            "not assessed by depth",
            "MAN: 6 of 6 genes not fully assessed by depth.",
        ),
        (
            {"coding": None},
            "SVs not read: no coding transcript",
            "No SV was read: the assembly holds no coding transcript of the genes.",
        ),
        (
            {"coding": [gene for gene in _READ if gene != "SMN1"]},
            "SVs not read: no coding transcript",
            "No SV was read in SMN1: the assembly holds no coding transcript there.",
        ),
        ({"paraphase": None}, "no Paraphase result", "MAN: no Paraphase results loaded."),
        ({"kinds": frozenset()}, "no Paraphase result", "MAN: no Paraphase results, repeat results loaded."),
        ({"paraphase": _answered(smn1_smn2=("MAN",))}, "no Paraphase result", "MAN: no Paraphase result for SMN1."),
    ],
)
def test_a_carriers_partner_who_was_not_read_is_named_and_never_reads_as_nothing_found(
    stores: _Stores, gap: dict[str, Any], not_read: str, sentence: str
) -> None:
    """One partner carries SMN1, whatever was not read of the other: the gene is to assess, the other
    partner's cell says why, and the page opens with it."""
    stores.small = [_finding("SMN1", _WOMAN)]
    for name, value in gap.items():
        setattr(stores, name, value)
    out = _record()
    assert sentence in out.not_read
    [smn1] = out.to_assess
    assert smn1.partners[1].findings == []
    assert not_read in smn1.partners[1].not_read


def test_a_repeat_locus_without_an_answer_is_not_read(stores: _Stores) -> None:
    stores.repeats = _answered(FXS_FMR1=("WOMAN",))
    assert _record().not_read == ["WOMAN: no repeat result for FMR1."]
    # A dominant locus of the gene is not read for a couple, so its silence says nothing.
    stores.repeats = _answered(HD_HTT=("WOMAN",))
    assert _record().not_read == []


def test_an_sv_call_too_weak_to_count_keeps_the_gene_to_assess(stores: _Stores) -> None:
    stores.small = [_finding("GENEA", _WOMAN)]
    weak = _finding("GENEA", _MAN, weight="not_counted", basis="not classified; not counted: 2 supporting reads")
    stores.svs = [weak]
    [gene] = _record().to_assess
    assert [finding.basis for finding in gene.partners[1].findings] == [weak.basis]
    # He was fully read: the page does not say otherwise.
    assert gene.partners[1].not_read == []
    assert gene.reason == "One partner carries a disease-causing finding, and the other an SV here that is not counted"
    # One a review sets aside is read, and answered.
    stores.svs = [replace(weak, set_aside=True)]
    out = _record()
    assert (out.to_assess, out.set_aside) == ([], ["GENEA"])


def test_a_gene_still_shown_is_not_named_among_those_a_review_left_out(stores: _Stores) -> None:
    benign = {"weight": "not_counted", "basis": "Benign - class 1", "set_aside": True}
    stores.small = [
        finding for gene in ("GENEA", "GENEX") for finding in (_finding(gene, _WOMAN), _finding(gene, _MAN, **benign))
    ]
    out = _record()
    assert (_listed(out.to_assess), [gene.gene for gene in out.unmatched]) == ({}, ["GENEX"])
    assert out.set_aside == ["GENEA"]
    # He was not fully read there: his benign variant does not answer for the rest of the gene.
    stores.depth["MAN"]["GENEA"] = _SHALLOW
    out = _record()
    assert [gene.gene for gene in out.to_assess] == ["GENEA"]
    assert out.set_aside == []


def test_a_partner_sampled_twice_is_read_when_one_of_the_samples_is(stores: _Stores) -> None:
    stores.small = [_finding("SMN1", _MAN)]
    stores.without_calls = ["SALIVA"]
    stores.paraphase = _answered(smn1_smn2=("SALIVA",))
    stores.depth["SALIVA"] = dict.fromkeys(_READ, _SHALLOW)
    context = _couple_family("WOMAN", "SALIVA", "MAN")
    context.relationship_rows.append(
        {"relationship_type": "same_individual", "sample_id_a": "WOMAN", "sample_id_b": "SALIVA"}
    )
    out = _record(context)
    assert out.partners[0].samples == ["WOMAN", "SALIVA"]
    assert (out.to_assess, out.not_read) == ([], [])
    stores.paraphase = _answered(smn1_smn2=("WOMAN", "SALIVA"))
    assert _record(context).not_read == ["WOMAN / SALIVA: no Paraphase result for SMN1."]


def test_a_finding_off_the_panel_is_shown_apart_and_not_dropped(stores: _Stores) -> None:
    stores.small = [_finding("GENEX", _WOMAN), _finding("GENEY", _WOMAN, weight="uncertain")]
    stores.svs = [_finding("GENEZ", _WOMAN, kind="repeat", weight="uncertain")]
    out = _record()
    assert [gene.gene for gene in out.unmatched] == ["GENEX", "GENEZ"]
    assert not any(gene.on_panel for gene in out.unmatched)
    # Neither partner was read in the rest of the gene, for that reason and no other.
    assert [partner.not_read for gene in out.unmatched for partner in gene.partners] == [
        ["not a gene of the panel, so not read as a whole"]
    ] * 4
    assert out.to_assess == []
    # Both partners carry one there: at risk, whatever the panel holds, and said to be off it.
    stores.small.append(_finding("GENEX", _MAN))
    out = _record()
    assert [(gene.gene, gene.on_panel) for gene in out.at_risk] == [("GENEX", False)]
    assert [gene.gene for gene in out.unmatched] == ["GENEZ"]


def test_a_gene_two_sources_name_differently_is_one_row(stores: _Stores) -> None:
    stores.reference = [(("gene", "GENEA"), ("gene", "GENEAOLD"))]
    stores.small = [_finding("GENEAOLD", _WOMAN), _finding("GENEA", _MAN)]
    assert list(_listed(_record().at_risk)) == ["GENEA"]


def test_small_variants_are_read_by_every_name_of_a_gene(stores: _Stores) -> None:
    """The panel may hold an earlier symbol of a gene whose annotation gives the present one."""
    stores.reference = [(("gene", "GENEANEW"), ("gene", "GENEA"))]
    _record()
    assert {"GENEA", "GENEANEW", "GENEB", "CYP21A2", "DMD", "FMR1", "SMN1"} <= set(stores.small_read_in)


def _with_alpha_globin(stores: _Stores, *depth: str) -> None:
    """HBA1 and HBA2 on the panel, with the depth of ``depth`` in the man."""
    stores.panel |= {"HBA1": "HBA1", "HBA2": "HBA2"}
    stores.coding = (*_READ, "HBA1", "HBA2")
    stores.depth["WOMAN"] |= {"HBA1": _DEEP, "HBA2": _DEEP}
    stores.depth["MAN"] |= dict.fromkeys(depth, _DEEP)


def test_the_alpha_globin_genes_are_one_whatever_was_found_there(stores: _Stores) -> None:
    """Whether her HBA1 variant and his HBA2 variant meet does not hang on a Paraphase finding of either."""
    _with_alpha_globin(stores, "HBA1", "HBA2")
    stores.small = [_finding("HBA1", _WOMAN), _finding("HBA2", _MAN)]
    assert list(_listed(_record().at_risk)) == ["HBA1/HBA2"]
    stores.small = [_finding("HBA1", _WOMAN)]
    assert (_record().to_assess, _record().not_read) == ([], [])


def test_one_alpha_globin_gene_read_deeply_does_not_stand_for_the_other(stores: _Stores) -> None:
    _with_alpha_globin(stores, "HBA1")
    stores.small = [_finding("HBA1", _WOMAN)]
    out = _record()
    [gene] = out.to_assess
    assert gene.partners[1].not_read == ["not assessed by depth"]
    # Of the panel's five genes, HBA1 and HBA2 one, and the three read beside it.
    assert out.not_read == ["MAN: 1 of 7 genes not fully assessed by depth."]


def test_an_earlier_name_the_depth_does_not_hold_is_no_gap(stores: _Stores) -> None:
    stores.reference = [(("gene", "GENEA"), ("gene", "GENEAOLD"))]
    assert _record().not_read == []


def test_an_sv_of_two_genes_read_together_is_shown_once_as_it_weighs_most(stores: _Stores) -> None:
    _with_alpha_globin(stores, "HBA1", "HBA2")
    deletion: dict[str, Any] = {"kind": "structural_variant", "key": "16-1-9-DEL", "locus": "16:1-9"}
    stores.small = [_finding("HBA2", _WOMAN)]
    stores.svs = [
        _finding("HBA1", _MAN, weight="not_counted", **deletion),
        _finding("HBA2", _MAN, weight="uncertain", **deletion),
    ]
    [gene] = _record().to_assess
    assert [(finding.key, finding.weight) for finding in gene.partners[1].findings] == [("16-1-9-DEL", "uncertain")]


def test_the_criteria_name_the_panel_version_and_the_genes_read_beside_it(stores: _Stores) -> None:
    criteria = "\n".join(_record().criteria)
    assert "BeGECS v3 version 2 (3 genes), with CYP21A2, DMD, FMR1, SMN1 (not on the panel: CYP21A2, DMD, FMR1)." in criteria
    assert "FMR1: from 55 repeats" in criteria
    assert "FMR1: 52 to 54" in criteria
    assert "up to 5% in the population" in criteria
    assert "assessed from 20x, not assessed below 10x" in criteria
    assert "(2+0)" in criteria
    assert "the other was not fully read in the gene, or has an SV there that is not counted" in criteria
    stores.panel = {symbol: symbol for symbol in _READ}
    assert "(all on the panel)" in "\n".join(_record().criteria)


@pytest.mark.parametrize(
    ("context", "analysis", "reason"),
    [
        (_couple_family(), "rare_disease", "Only an expanded carrier screening is read as a couple."),
        (family("WOMAN"), "expanded_carrier_screening", "The two partners are not known"),
    ],
)
def test_a_family_that_is_no_couple_is_refused_with_the_reason(
    stores: _Stores, context: Any, analysis: str, reason: str
) -> None:
    scope = replace(WHOLE_FAMILY, analysis=analysis)
    record = asyncio.run(couple_screen.couple_screen_record(_NO_SESSION, context, scope))
    assert isinstance(record, Unavailable)
    assert record.unavailable.startswith(reason)
    context.scope = replace(context.scope, analysis=analysis)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(couple_screen.family_couple_screen(_NO_SESSION, context, user=SimpleNamespace(id="u")))  # type: ignore[arg-type]
    assert (refused.value.status_code, refused.value.detail) == (409, record.unavailable)


def test_without_the_panel_the_couple_is_not_read(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none_requested(_session: Any, _family_uuid: str, _metadata: Any) -> list[Any]:
        return []

    async def not_held(_session: Any, _requested: Any, _metadata: Any) -> None:
        return None

    monkeypatch.setattr(couple_screen, "family_requested_panels", none_requested)
    monkeypatch.setattr(couple_screen, "carrier_screen_panel", not_held)
    record = asyncio.run(couple_screen.couple_screen_record(_NO_SESSION, _couple_family(), WHOLE_FAMILY))
    assert record == Unavailable(
        unavailable="No gene panel was requested for this carrier screen, and BeGECS v3 is not in CoGA, so the "
        "couple was not read."
    )


def test_the_page_records_the_use_of_the_panel(stores: _Stores, monkeypatch: pytest.MonkeyPatch) -> None:
    used: list[tuple[str, str]] = []

    async def record(_session: Any, *, context: Any, panel_id: str, user: Any, search: str) -> None:
        used.append((panel_id, search))

    monkeypatch.setattr(couple_screen, "record_family_panel_use", record)
    page = asyncio.run(
        couple_screen.family_couple_screen(_NO_SESSION, _couple_family(), user=SimpleNamespace(id="u"))  # type: ignore[arg-type]
    )
    assert page == _record()
    assert used == [("panel", "couple_screen")]


@pytest.mark.parametrize("projects", [None, frozenset({"project-uuid", "another-project"})])
def test_the_page_is_the_same_for_every_reader(
    stores: _Stores, monkeypatch: pytest.MonkeyPatch, projects: frozenset[str] | None
) -> None:
    """A superuser (None) and a user of several projects may open the reviews of other families; no class of
    theirs lets an SV count."""
    read_for: list[Any] = []

    async def structural(_session: Any, context: Any, *_args: Any) -> list[CoupleFinding]:
        read_for.append(context.user_project_ids)
        return []

    async def record(*_args: Any, **_named: Any) -> None:
        return None

    monkeypatch.setattr(couple_screen, "structural_variant_findings", structural)
    monkeypatch.setattr(couple_screen, "record_family_panel_use", record)
    asyncio.run(
        couple_screen.family_couple_screen(
            _NO_SESSION, replace(_couple_family(), user_project_ids=projects), user=SimpleNamespace(id="u")  # type: ignore[arg-type]
        )
    )
    assert read_for == [frozenset()]
