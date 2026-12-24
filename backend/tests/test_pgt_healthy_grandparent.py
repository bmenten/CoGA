"""A dominant disorder whose affected grandparent was not sequenced: the disease haplotype of the embryos' affected
parent read from the healthy grandparent, from the phased genotypes to the calls (REQ-PGT-005, TF-06 H5;
``pgt_disease_haplotype._gave_it_unread``).

Which families are told, and which are not, is in the shared cases ("dominant, the healthy grandparent", run by
``test_pgt_embryo_calls.py``). Here is what the analysis serves beside the calls: whom the haplotype was read from,
whose carrier test it rests on, and that a grandparent whose block cannot be relied on is not used. Synthetic IDs
and genotypes only (``test_pgt_carrier_relatives.analysis``).
"""

from __future__ import annotations

import pytest

from backend.app.schemas.pgt import PgtIndicationOut
from backend.tests._pgt_haplotype_pipeline import Genotypes, phased_genotypes
from backend.tests.test_pgt_aunts_and_uncles import Homologs
from backend.tests.test_pgt_carrier_relatives import (
    AT_RISK,
    COUPLE,
    EMBRYOS,
    MB,
    NOT_CALLED,
    ROI,
    UNAFFECTED,
    analysis,
)

# The father has F0 of his healthy mother and F1, with the disease, of his affected father: P1 and P2.
PGM, PGF = ("F0", "PM1"), ("F1", "PF1")
FAMILY: Homologs = {"PGM": PGM, **COUPLE, **EMBRYOS}
CALLS = {"E1": UNAFFECTED, "E2": AT_RISK, "E3": UNAFFECTED, "E4": AT_RISK}
NOT_A_CARRIER = {"PGM": "not_carrier"}


def _genotypes(homologs: Homologs, step: int = 10_000) -> Genotypes:
    return phased_genotypes(homologs, start=4_000, end=30 * MB, step=step)


def _switching(homologs: Homologs, name: str, to: tuple[str, str], *, beside: int, step: int = 10_000) -> Genotypes:
    """The phased file, with a site at each ``step``, in which ``name`` has the homologs ``to`` from ``beside`` base
    pairs before the region on."""
    before, after = _genotypes(homologs, step), _genotypes({**homologs, name: to}, step)
    return [early if early[0] < ROI["roi_start"] - beside else late for early, late in zip(before, after)]


def _dominant(
    monkeypatch: pytest.MonkeyPatch,
    homologs: Homologs = FAMILY,
    *,
    affected: tuple[str, ...] = ("PGF", "FATHER"),
    genotypes: Genotypes | None = None,
) -> PgtIndicationOut:
    return analysis(
        monkeypatch, homologs, NOT_A_CARRIER, affected=affected, genotypes=genotypes, model="AD",
        not_in_the_file=tuple(name for name in ("PGF", "PGM") if name not in homologs),
    )


def _calls(indication: PgtIndicationOut) -> dict[str, str | None]:
    return {embryo.sample: embryo.call for embryo in indication.embryos}


def _read_from(indication: PgtIndicationOut) -> list[tuple[str, str | None, list[str]]]:
    [haplotype] = indication.disease_haplotypes
    assert (haplotype.origin, haplotype.homolog, haplotype.kind) == ("paternal", "1", "dominant")
    return [(member.sample, member.status, member.homologs) for member in haplotype.read_from]


def test_the_healthy_grandmother_tells_the_haplotype_the_affected_grandfather_tells(monkeypatch) -> None:
    # A solved family: the affected grandfather is sequenced. Then the same family with his healthy wife in his place.
    solved = _dominant(monkeypatch, {"PGF": PGF, **COUPLE, **EMBRYOS})
    hidden = _dominant(monkeypatch)

    assert _calls(solved) == _calls(hidden) == CALLS
    assert _read_from(solved) == [("FATHER", "affected", ["0", "1"]), ("PGF", "affected", ["1"])]
    # He is named with her: that he has the disease is what tells it apart from a new variant.
    assert _read_from(hidden) == [
        ("FATHER", "affected", ["0", "1"]), ("PGF", "affected", []), ("PGM", "not_carrier", ["0"])
    ]
    # Every call rests on her test, which a sign-out asks for; the solved family needs none.
    assert (solved.carrier_tests_of, hidden.carrier_tests_of) == ([], ["PGM"])


def test_without_the_record_of_the_affected_grandfather_no_embryo_is_called(monkeypatch) -> None:
    # The variant may be new in the father, on either homolog.
    indication = _dominant(monkeypatch, affected=("FATHER",))

    assert (indication.disease_haplotypes, _calls(indication), indication.carrier_tests_of) == ([], NOT_CALLED, [])


def test_beside_an_affected_child_the_record_of_the_grandfather_does_not_count(monkeypatch) -> None:
    # The child is the second person who was read, and tells the haplotype whatever the grandmother's test says.
    indication = _dominant(
        monkeypatch, {**FAMILY, "CHILD": ("F1", "GF0")}, affected=("PGF", "FATHER", "CHILD")
    )

    assert _read_from(indication) == [
        ("CHILD", "affected", ["1"]), ("FATHER", "affected", ["0", "1"]), ("PGM", "not_carrier", ["0"])
    ]
    assert (_calls(indication), indication.carrier_tests_of) == (CALLS, [])


def test_a_healthy_grandmother_who_switches_homolog_beside_the_region_tells_it_still(monkeypatch) -> None:
    # With many sites the switch is seen, and the markers between it and the region bear out what she has there.
    genotypes = _switching({**FAMILY, "PGM": ("F1", "PM1")}, "PGM", PGM, beside=100_000, step=2_500)
    indication = _dominant(monkeypatch, genotypes=genotypes)

    assert (indication.unused_relatives, _calls(indication)) == ([], CALLS)
    # The crossover is named beside her, at her first marker past it.
    [haplotype] = indication.disease_haplotypes
    [her] = [member for member in haplotype.read_from if member.recombinations]
    [crossover] = her.recombinations
    assert her.sample == "PGM" and 0 <= crossover - (ROI["roi_start"] - 100_000) < 20_000


def test_a_healthy_grandmother_whose_switch_beside_the_region_is_not_seen_is_not_used(monkeypatch) -> None:
    # With few sites her block goes on naming the homolog it began with, and her markers do not bear that out.
    genotypes = _switching({**FAMILY, "PGM": ("F1", "PM1")}, "PGM", PGM, beside=100_000)
    indication = _dominant(monkeypatch, genotypes=genotypes)

    assert [(one.sample, one.side, one.reason) for one in indication.unused_relatives] == [
        ("PGM", "paternal", "markers_off_block")
    ]
    assert (indication.disease_haplotypes, _calls(indication)) == ([], NOT_CALLED)


def test_she_tells_it_still_where_the_block_of_the_affected_grandfather_cannot_be_relied_on(monkeypatch) -> None:
    homologs = {"PGF": PGF, **FAMILY}
    genotypes = _switching(homologs, "PGF", ("F0", "PF1"), beside=300_000)
    indication = _dominant(monkeypatch, homologs, genotypes=genotypes)

    assert [(one.sample, one.reason) for one in indication.unused_relatives] == [("PGF", "markers_off_block")]
    # He is named without a homolog, as one who was not sequenced: the calls rest on the record that he is affected.
    assert _read_from(indication) == [
        ("FATHER", "affected", ["0", "1"]), ("PGF", "affected", []), ("PGM", "not_carrier", ["0"])
    ]
    assert (_calls(indication), indication.carrier_tests_of) == (CALLS, ["PGM"])
