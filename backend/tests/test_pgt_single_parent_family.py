"""A PGT family with one known parent (a donor gamete, or a single parent), from the phased file to
the embryo calls: the known parent's homologs are named by their number in the file, each child's
known-parent homolog stands on that parent's lane (the father's ``hap1``, the mother's ``hap2``)
whatever the child's own phase, and the marker gates judge it there. The donor side is not read.

Only the stores are stubbed (``_pgt_haplotype_pipeline``). Synthetic IDs and genotypes only.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any

import pytest

from backend.app.schemas.pgt import PgtEmbryoOut, PgtIndicationOut
from backend.app.services import haplotype_view_service
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._pgt_haplotype_pipeline import Genotypes, analysed_indication, pgt_context, stored_blocks

MB = 1_000_000
ROI_START, ROI_END = 30_500_000, 30_600_000
SEX = {"father": "male", "mother": "female"}
SIDE = {"father": "paternal", "mother": "maternal"}


@dataclass(frozen=True)
class Child:
    """A child in the file: the known parent's homolog it carries (the other one from ``crossover``
    on, up to ``back`` where it crosses over again), and where its two alleles change places in the
    file: its own phase switches."""

    homolog: int
    crossover: int | None = None
    back: int = 60 * MB
    phase_switch: int | None = None
    # Both of the known parent's homologs, as in a trisomy: imputation forced into two copies
    # reads either of them at each site.
    both: bool = False
    sex: str = "female"

    def homolog_at(self, pos: int) -> int:
        crossed = self.crossover is not None and self.crossover <= pos < self.back
        return 1 - self.homolog if crossed else self.homolog

    def in_file_order(self, pos: int, known: int, donor: int) -> tuple[int, int]:
        switched = self.phase_switch is not None and pos >= self.phase_switch
        return (donor, known) if switched else (known, donor)


# The affected parent and index share the parent's homolog 1: the dominant haplotype, which E1
# carries and E2 does not.
CARRIED = {"INDEX": Child(1), "E1": Child(1), "E2": Child(0)}


def _context(role: str, children: dict[str, Child], *, twice: bool = False) -> FamilyMetadataContext:
    """The known parent, KNOWN (with ``twice`` also KNOWN2, the sample no child names), and the
    children."""
    parents = ["KNOWN", *(["KNOWN2"] if twice else [])]
    members = dict.fromkeys(parents, (role, SEX[role])) | {
        name: ("proband" if name == "INDEX" else "embryo", child.sex) for name, child in children.items()
    }
    links: list[dict[str, Any]] = [
        {"relationship_type": "parent_child", "sample_id_a": "KNOWN", "sample_id_b": name, "role_a": role}
        for name in children
    ]
    if twice:
        links.append({"relationship_type": "same_individual", "sample_id_a": "KNOWN", "sample_id_b": "KNOWN2"})
    return pgt_context(members, links, affected=[*parents, "INDEX"])


def _analysis(
    monkeypatch: pytest.MonkeyPatch,
    role: str,
    children: dict[str, Child],
    *,
    first_alleles: tuple[int, int] = (0, 1),
    step: int = 5_000,
) -> PgtIndicationOut:
    """The family's analysis at its autosomal indication, from a phased file of 60 Mb with a site
    every ``step``. ``first_alleles``: the known parent's at the file's first site, which are what its
    stored blocks hold."""
    rng = random.Random(7)
    names = ["KNOWN", *children]
    genotypes: Genotypes = []
    for pos in range(step, 60 * MB, step):
        known = first_alleles if not genotypes else (rng.randint(0, 1), rng.randint(0, 1))
        calls = [f"{known[0]}|{known[1]}"]
        for child in children.values():
            homolog = rng.randint(0, 1) if child.both else child.homolog_at(pos)
            one, other = child.in_file_order(pos, known[homolog], rng.randint(0, 1))
            calls.append(f"{one}|{other}")
        genotypes.append((pos, names, calls))
    context = _context(role, children)
    blocks = stored_blocks(context, genotypes, chrom="1", chrom_size=60 * MB)
    roi = {"roi_query": "GENE1", "roi_label": "GENE1", "roi_source": "gene", "roi_chr": "1",
           "roi_start": ROI_START, "roi_end": ROI_END}
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="AD", roi=roi)


def _embryo(indication: PgtIndicationOut, name: str) -> PgtEmbryoOut:
    return next(embryo for embryo in indication.embryos if embryo.sample == name)


@pytest.mark.parametrize("role", ["father", "mother"])
@pytest.mark.parametrize("first_alleles", [(0, 0), (0, 1), (1, 0), (1, 1)])
def test_the_embryos_are_called_with_their_markers_on_their_blocks(
    monkeypatch, role: str, first_alleles: tuple[int, int]
) -> None:
    # The parent's stored blocks hold its alleles at the first site: they name no homolog, so
    # whatever they are, the blocks and the markers give the same one.
    indication = _analysis(monkeypatch, role, CARRIED, first_alleles=first_alleles)

    assert [(h.origin, h.homolog) for h in indication.disease_haplotypes] == [(SIDE[role], "1")]
    assert indication.gated_members == []
    called = [_embryo(indication, name) for name in ("E1", "E2")]
    assert [embryo.call for embryo in called] == ["affected_or_at_risk", "unaffected_non_carrier"]
    for embryo, homolog in zip(called, ("1", "0")):
        assert embryo.qc is not None and embryo.qc_verdict is not None
        discordance = {"father": embryo.qc.paternal_block_discordance, "mother": embryo.qc.maternal_block_discordance}
        assert (embryo.qc_verdict.status, discordance[role]) == ("pass", 0.0)
        assert (embryo.mixed_homologs, embryo.markers_off_block, embryo.sides_without_markers) == ([], [], [])
        assert [(h.origin, h.homolog) for h in embryo.inherited] == [(SIDE[role], homolog)]


@pytest.mark.parametrize("role", ["father", "mother"])
def test_an_embryo_carrying_both_homologs_of_the_known_parent_is_not_called(monkeypatch, role: str) -> None:
    indication = _analysis(monkeypatch, role, {**CARRIED, "E1": Child(1, both=True), "E2": Child(0, both=True)})

    assert indication.disease_haplotype_resolved is True
    assert [(embryo.call, embryo.mixed_homologs) for embryo in indication.embryos] == [
        ("uninformative", [SIDE[role]]),
        ("uninformative", [SIDE[role]]),
    ]


@pytest.mark.parametrize("role", ["father", "mother"])
def test_a_child_s_own_phase_switch_is_no_crossover(monkeypatch, role: str) -> None:
    # In the file E1's two alleles change places 100 kb before the ROI, and E2's 100 kb after it:
    # nothing the known parent passed on changes there.
    indication = _analysis(
        monkeypatch, role,
        {**CARRIED, "E1": Child(1, phase_switch=ROI_START - 100_000), "E2": Child(0, phase_switch=ROI_END + 100_000)},
    )

    assert [(embryo.call, embryo.recombinations) for embryo in indication.embryos] == [
        ("affected_or_at_risk", []),
        ("unaffected_non_carrier", []),
    ]


@pytest.mark.parametrize("role", ["father", "mother"])
def test_a_crossover_of_the_known_parent_near_the_roi_is_reported(monkeypatch, role: str) -> None:
    crossover = ROI_START - 200_000
    indication = _analysis(
        monkeypatch, role, {**CARRIED, "E1": Child(0, crossover=crossover, phase_switch=20 * MB)}
    )

    embryo = _embryo(indication, "E1")
    assert embryo.call == "affected_or_at_risk"
    [position] = embryo.recombinations
    assert abs(position - crossover) <= 100_000


@pytest.mark.parametrize("role", ["father", "mother"])
def test_an_embryo_s_block_is_held_against_at_least_its_nearest_twenty_markers(monkeypatch, role: str) -> None:
    # A site every 15 kb. E2 has the disease haplotype over 1.5 Mb around the ROI, too few markers for its
    # block to change: it names the other homolog. Fewer than 20 of the markers lie within 250 kb of the ROI.
    crossed = Child(0, crossover=ROI_START - 700_000, back=ROI_END + 700_000)
    indication = _analysis(monkeypatch, role, {**CARRIED, "E2": crossed}, step=15_000)

    assert [(embryo.call, embryo.markers_off_block) for embryo in indication.embryos] == [
        ("affected_or_at_risk", []),
        ("uninformative", [SIDE[role]]),
    ]
    qc = _embryo(indication, "E2").qc
    assert qc is not None
    markers = {"father": qc.paternal_block_markers, "mother": qc.maternal_block_markers}[role]
    discordance = {"father": qc.paternal_block_discordance, "mother": qc.maternal_block_discordance}[role]
    assert (markers, discordance) == (20, 1.0)


# --- chrX, the X-linked dominant haplotype on the known parent's X ------------------------------

X_ROI = {"roi_query": "GENEX", "roi_label": "GENEX", "roi_source": "gene", "roi_chr": "X",
         "roi_start": ROI_START, "roi_end": ROI_END}
X_CHILDREN = {
    "INDEX": Child(0), "E1": Child(0), "E2": Child(1), "E3": Child(0, sex="male"), "E4": Child(1, sex="male"),
}


def _x_analysis(
    monkeypatch: pytest.MonkeyPatch, role: str, *, his_x: str = "{x}", twice: bool = False
) -> PgtIndicationOut:
    """The analysis at an X-linked indication outside the PARs. ``his_x``: how a man's one X is
    written; with ``twice`` the file holds the known parent's sample no child names."""
    rng = random.Random(11)
    known_sample = "KNOWN2" if twice else "KNOWN"
    names = [known_sample, *X_CHILDREN]
    genotypes: Genotypes = []
    for pos in range(20 * MB, 40 * MB, 5_000):
        known = (rng.randint(0, 1), rng.randint(0, 1))
        calls = [his_x.format(x=known[0]) if role == "father" else f"{known[0]}|{known[1]}"]
        for child in X_CHILDREN.values():
            donor = rng.randint(0, 1)
            if role == "father":  # his X goes to his daughters; a son's is the donor's
                calls.append(f"{known[0]}|{donor}" if child.sex == "female" else his_x.format(x=donor))
            else:
                carried = known[child.homolog]
                calls.append(f"{donor}|{carried}" if child.sex == "female" else his_x.format(x=carried))
        genotypes.append((pos, names, calls))
    context = _context(role, X_CHILDREN, twice=twice)
    blocks = stored_blocks(context, genotypes, chrom="X", chrom_size=156_040_895)
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="XLD", roi=X_ROI)


@pytest.mark.parametrize("his_x", ["{x}", "{x}|{x}"])
def test_a_known_mother_s_embryos_are_called_at_an_x_linked_indication(monkeypatch, his_x: str) -> None:
    indication = _x_analysis(monkeypatch, "mother", his_x=his_x)

    assert indication.gated_members == []
    assert {embryo.sample: embryo.call for embryo in indication.embryos} == {
        "E1": "affected_or_at_risk", "E2": "unaffected_non_carrier",
        "E3": "affected_or_at_risk", "E4": "unaffected_non_carrier",
    }


@pytest.mark.parametrize("twice", [False, True])
@pytest.mark.parametrize("his_x", ["{x}", "{x}|{x}"])
def test_a_known_father_s_daughters_carry_his_one_x_whichever_of_his_samples_the_file_holds(
    monkeypatch, his_x: str, twice: bool
) -> None:
    # Written as one allele his X gives him no block: his sample is the one with genotypes.
    indication = _x_analysis(monkeypatch, "father", his_x=his_x, twice=twice)

    assert [(h.origin, h.homolog) for h in indication.disease_haplotypes] == [("paternal", "0")]
    calls = {embryo.sample: embryo.call for embryo in indication.embryos}
    assert {name: calls[name] for name in ("E1", "E2")} == dict.fromkeys(("E1", "E2"), "affected_or_at_risk")
    # A son's X is the donor's, which nothing in the family tells of.
    assert {name: calls[name] for name in ("E3", "E4")} == dict.fromkeys(("E3", "E4"), "uninformative")


PAR1_END = 2_781_479


def _past_par1(
    monkeypatch: pytest.MonkeyPatch, role: str, children: dict[str, Child], *, start: int, step: int
) -> PgtIndicationOut:
    """The analysis of daughters at an X-linked dominant indication that starts at ``start``, past PAR1, where the
    known father gives his one X, written as one allele; in PAR1 he has two homologs, as a mother has throughout."""
    rng = random.Random(5)
    genotypes: Genotypes = []
    for pos in range(step, 8 * MB, step):
        one_x = role == "father" and pos > PAR1_END
        known = (rng.randint(0, 1), rng.randint(0, 1))
        calls = [str(known[0]) if one_x else f"{known[0]}|{known[1]}"]
        for child in children.values():
            carried, donor = known[0 if one_x else child.homolog_at(pos)], rng.randint(0, 1)
            calls.append(f"{carried}|{donor}" if role == "father" else f"{donor}|{carried}")
        genotypes.append((pos, ["KNOWN", *children], calls))
    context = _context(role, children)
    blocks = stored_blocks(context, genotypes, chrom="X", chrom_size=156_040_895)
    roi = {**X_ROI, "roi_start": start, "roi_end": start + 30_000}
    return analysed_indication(monkeypatch, context, genotypes, blocks, model="XLD", roi=roi)


@pytest.mark.parametrize("crossed", ["E1", "INDEX"])
def test_a_father_s_crossover_in_the_par_says_nothing_of_the_one_x_he_gives(monkeypatch, crossed: str) -> None:
    # The block of the daughter who crossed over reads through it, off her markers in PAR1, which are her nearest.
    children = {name: Child(0) for name in ("INDEX", "E1", "E2")}
    children[crossed] = Child(1, crossover=2_500_000)
    indication = _past_par1(monkeypatch, "father", children, start=2_935_000, step=5_000)

    assert indication.gated_members == []
    assert [(embryo.call, embryo.markers_off_block) for embryo in indication.embryos] == [
        ("affected_or_at_risk", []),
        ("affected_or_at_risk", []),
    ]


def test_markers_in_a_par_whose_block_is_not_read_are_not_held_against_the_block_past_it(monkeypatch) -> None:
    # A site every 20 kb: too few markers lie in the window's part of PAR1 for a block to be read there.
    indication = _past_par1(monkeypatch, "mother", CARRIED, start=3_200_000, step=20_000)

    assert indication.gated_members == []
    assert [(embryo.call, embryo.markers_off_block) for embryo in indication.embryos] == [
        ("affected_or_at_risk", []),
        ("unaffected_non_carrier", []),
    ]


def test_the_tracks_draw_the_known_parent_s_homolog_on_its_lane(monkeypatch) -> None:
    # What the views read: E1's homolog of the known mother on hap2 throughout, though its two
    # alleles change places in the file, and the donor's on hap1.
    seen: dict[str, list[dict[str, Any]]] = {}
    annotate = haplotype_view_service.annotate_lineage

    def spy(**kwargs: Any) -> dict[str, list[dict[str, Any]]]:
        seen.update(annotated := annotate(**kwargs))
        return annotated

    monkeypatch.setattr(haplotype_view_service, "annotate_lineage", spy)
    _analysis(monkeypatch, "mother", {**CARRIED, "E1": Child(1, phase_switch=ROI_START - 100_000)})

    [block] = seen["E1"]
    assert (block["hap1_lineage"], block["hap2"], block["hap2_lineage"]) == ("untransmitted", "1", "maternal")
