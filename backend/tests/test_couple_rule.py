"""Which genes put a couple's children at risk, whatever data type each finding is of (REQ-CARR-005):
the pure rule (``couple_rule``) and the matching of a finding to its gene (``couple_genes``). Genes and
findings are synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection
from typing import Any

import pytest

from backend.app.services.couple_genes import ALWAYS_READ_GENES, couple_gene_names, match_couple_genes
from backend.app.services.couple_rule import CoupleFinding, CoupleVerdict, judge_couple
from backend.tests._gene_name_fakes import named, serve_gene_names

_GENE = ("gene", "GENEA")
_WOMAN, _MAN = 0, 1


def _finding(weight: Any = "known", *carriers: int, names: Any = (_GENE,), **fields: Any) -> CoupleFinding:
    values: dict[str, Any] = {
        "kind": "small_variant",
        "key": "1-100-A-G",
        "name": "GENEA c.1A>G",
        "basis": "ClinVar Pathogenic",
        "x_linked": False,
        **fields,
    }
    return CoupleFinding(weight=weight, gene_names=names, carriers={partner: "0/1" for partner in carriers}, **values)


def _judged(*findings: CoupleFinding) -> CoupleVerdict:
    return judge_couple([(_GENE, finding) for finding in findings])


def _groups(verdict: CoupleVerdict) -> set[str]:
    return {name for name in ("at_risk", "uncertain", "one_partner", "set_aside") if _GENE in getattr(verdict, name)}


@pytest.mark.parametrize(
    ("findings", "groups"),
    [
        # Two data types make one gene.
        ([_finding("known", _WOMAN), _finding("known", _MAN, kind="structural_variant")], {"at_risk"}),
        ([_finding("known", _WOMAN), _finding("uncertain", _MAN)], {"uncertain"}),
        ([_finding("uncertain", _WOMAN, _MAN)], {"uncertain"}),
        # One partner alone, however many findings: no finding for the couple.
        ([_finding("known", _WOMAN), _finding("known", _WOMAN)], {"one_partner"}),
        ([_finding("uncertain", _WOMAN)], set()),
        # X-linked: one partner is enough, the woman or the man.
        ([_finding("known", _WOMAN, x_linked=True)], {"at_risk"}),
        ([_finding("known", _MAN, x_linked=True)], {"at_risk"}),
        ([_finding("uncertain", _MAN, x_linked=True)], {"uncertain"}),
        # Not counted: it makes no gene a finding, and only a review that sets it aside is named.
        ([_finding("known", _WOMAN), _finding("not_counted", _MAN)], {"one_partner"}),
        ([_finding("known", _WOMAN), _finding("not_counted", _MAN, set_aside=True)], {"one_partner", "set_aside"}),
        ([_finding("known", _WOMAN, _MAN), _finding("not_counted", _MAN, set_aside=True)], {"at_risk"}),
    ],
)
def test_a_gene_is_judged_on_its_findings_together(findings: list[CoupleFinding], groups: set[str]) -> None:
    assert _groups(_judged(*findings)) == groups


@pytest.mark.parametrize(
    ("man", "groups"),
    [
        # HBA1 and HBA2: two partners with three of the four copies leave a child at least two.
        (_finding("known", _MAN, minor=True), set()),
        (_finding("known", _MAN), {"at_risk"}),
        (_finding("uncertain", _MAN), {"uncertain"}),
    ],
)
def test_a_minor_loss_counts_only_beside_a_finding_that_is_not_minor(man: CoupleFinding, groups: set[str]) -> None:
    assert _groups(_judged(_finding("known", _WOMAN, minor=True), man)) == groups


def _matched(
    panel: dict[str, str], one_gene: Collection[Any], *findings: CoupleFinding
) -> tuple[list[str], list[bool]]:
    genes, keys = match_couple_genes(panel, list(one_gene), findings)
    return [genes[key].label for key in keys], [genes[key].on_panel for key in keys]


def test_a_gene_is_one_whatever_name_a_source_gives_it() -> None:
    # The panel names it by its Ensembl gene ID, the annotation by an earlier symbol, Paraphase by the new.
    one_gene = [(("gene_id", "ENSG00000000001"), ("gene", "NEWNAME"), ("gene", "OLDNAME"))]
    labels, on_panel = _matched(
        {"ENSG00000000001": "NEWNAME"},
        one_gene,
        _finding("known", _WOMAN, names=(("gene", "OLDNAME"),)),
        _finding("known", _MAN, names=(("gene", "NEWNAME"),)),
        _finding("known", _MAN, names=(("gene_id", "ENSG00000000001"), ("gene", "OTHERNAME"))),
    )
    assert labels == ["NEWNAME"] * 3
    assert on_panel == [True] * 3


def test_the_panel_s_genes_are_known_by_every_name_the_register_reads_as_one_gene(monkeypatch: pytest.MonkeyPatch) -> None:
    session: Any = None
    serve_gene_names(
        monkeypatch,
        {
            "OLDNAME": [named("NEWNAME", "former", former=["OLDNAME"], ensembl_gene_id="ENSG00000000001")],
            "SHARED": [named("GENEA", "former"), named("GENEB", "alias")],
        },
    )
    # A name of several genes joins none of them, and a name the register does not hold only itself.
    assert asyncio.run(couple_gene_names(session, ["OLDNAME", "SHARED", "CLONE1"])) == [
        (("gene", "OLDNAME"), ("gene", "NEWNAME"), ("gene_id", "ENSG00000000001"))
    ]


def test_a_gene_nothing_matches_keeps_its_own_name_off_the_panel() -> None:
    labels, on_panel = _matched({"GENEB": "GENEB"}, [], _finding("known", _WOMAN), _finding("known", _WOMAN, names=(("gene", "SMN1"),)))
    assert labels == ["GENEA", "SMN1"]
    assert on_panel == [False, False]


def test_the_genes_always_read_are_among_those_read_without_a_finding() -> None:
    genes, _ = match_couple_genes({"SMN1": "SMN1"}, [], [])
    assert {gene.label: gene.on_panel for gene in genes.values()} == {
        symbol: symbol == "SMN1" for symbol in ALWAYS_READ_GENES
    }


def test_two_panel_genes_one_finding_joins_are_one_gene_under_both_names() -> None:
    labels, _ = _matched({"HBA1": "HBA1", "HBA2": "HBA2"}, [], _finding(names=(("gene", "HBA1"), ("gene", "HBA2"))))
    assert labels == ["HBA1/HBA2"]
