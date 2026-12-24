"""The rules that read long homozygous stretches, regions with one parent's alleles alone and the
parents' relatedness off counts per window (``services/homozygosity.py``, REQ-QC-012). Synthetic
windows only."""

from __future__ import annotations

from collections.abc import Iterable, Sequence

import pytest

from backend.app.services.homozygosity import (
    AUTOSOMES,
    FIRST_COUSINS,
    FIRST_DEGREE,
    MAX_GAP,
    MIN_LENGTH,
    MIN_NAMED_SHARE,
    MIN_WINDOW_SNVS,
    RELATIONSHIPS,
    SECOND_DEGREE,
    WARNING_SHARE,
    WINDOW,
    MemberReading,
    MemberWindow,
    Relatedness,
    Stretch,
    TrioReading,
    TrioWindow,
    maximal_runs,
    parents_relatedness,
    read_member,
    read_trio,
)

MB = 1_000_000
# A chromosome of 100 Mb: outbred windows with 40 % of the SNVs homozygous, at 30 reads.
WINDOWS = 1000


def _windows(homozygous: Iterable[range] = (), *, depth: dict[int, float] | None = None, count: int = WINDOWS) -> list[MemberWindow]:
    inside = {index for part in homozygous for index in part}
    return [
        MemberWindow(index, 0 if index in inside else 12, 20 if index in inside else 8, (depth or {}).get(index, 30.0))
        for index in range(count)
    ]


def _genome(**chromosomes: list[MemberWindow]) -> dict[str, list[MemberWindow]]:
    """A genome of outbred autosomes, but for the ``chromosomes`` given (``chr7=...``)."""
    return {name: _windows() for name in AUTOSOMES} | {name.removeprefix("chr"): given for name, given in chromosomes.items()}


def _places(reading: MemberReading) -> list[tuple[str, int, int]]:
    return [(stretch.chromosome, stretch.start, stretch.end) for stretch in reading.stretches]


# --- Runs ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("scores", "runs"),
    [
        ([], []),
        ([-1, -1], []),
        ([1, 1, -1], [(0, 1)]),
        # A dip that what follows makes up for stays inside; one that it does not splits.
        ([2, -1, 2], [(0, 2)]),
        ([2, -3, 2], [(0, 0), (2, 2)]),
        ([1, -2, 5, -1, 5, -9, 3], [(0, 0), (2, 4), (6, 6)]),
        # A later, higher end joins every run it reaches over.
        ([3, -2, 1, -0.5, 4], [(0, 4)]),
    ],
)
def test_the_maximal_runs_of_a_row_of_scores(scores: Sequence[float], runs: list[tuple[int, int]]) -> None:
    assert maximal_runs(scores) == runs


# --- Homozygous stretches -----------------------------------------------------------------------


def test_an_outbred_genome_has_no_stretch_and_is_read_whole() -> None:
    reading = read_member(_genome(), {})

    assert reading == MemberReading(stretches=(), read_length=22 * WINDOWS * WINDOW, not_read=())


def test_a_stretch_is_named_by_its_place_its_heterozygous_share_and_its_depth() -> None:
    reading = read_member(_genome(chr7=_windows([range(100, 200)])), {})

    assert reading.stretches == (Stretch("7", 10 * MB + 1, 20 * MB, het_share=0.0, depth_ratio=1.0),)
    assert reading.stretches[0].length == 10 * MB


def test_a_stretch_shorter_than_five_megabases_is_not_listed() -> None:
    assert not read_member(_genome(chr7=_windows([range(100, 149)])), {}).stretches
    assert _places(read_member(_genome(chr7=_windows([range(100, 150)])), {})) == [("7", 10 * MB + 1, 15 * MB)]


def test_a_stretch_ends_where_its_chromosome_does() -> None:
    reading = read_member(_genome(chr7=_windows([range(900, 1000)])), {"7": 100 * MB - 12_345})

    assert _places(reading) == [("7", 90 * MB + 1, 100 * MB - 12_345)]


def test_a_few_wrong_heterozygous_calls_do_not_break_a_stretch() -> None:
    windows = _windows([range(100, 200)])
    windows[150] = MemberWindow(150, 6, 14, 30.0)

    (stretch,) = read_member(_genome(chr7=windows), {}).stretches

    assert (stretch.start, stretch.end) == (10 * MB + 1, 20 * MB)
    assert stretch.het_share == round(6 / 2000, 4)


def test_two_stretches_with_a_heterozygous_region_between_them_stay_two() -> None:
    reading = read_member(_genome(chr7=_windows([range(100, 200), range(300, 400)])), {})

    assert _places(reading) == [("7", 10 * MB + 1, 20 * MB), ("7", 30 * MB + 1, 40 * MB)]


def test_a_stretch_bridges_a_centromere_but_no_wider_gap() -> None:
    def over_a_gap(length: int) -> list[MemberWindow]:
        return [window for window in _windows([range(200, 800)]) if not 400 <= window.index < 400 + length // WINDOW]

    bridged = read_member(_genome(chr7=over_a_gap(MAX_GAP)), {})
    cut = read_member(_genome(chr7=over_a_gap(MAX_GAP + WINDOW)), {})

    assert _places(bridged) == [("7", 20 * MB + 1, 80 * MB)]
    assert _places(cut) == [("7", 20 * MB + 1, 40 * MB), ("7", 50 * MB + WINDOW + 1, 80 * MB)]
    # The bridged gap counts as read, as part of the stretch; the cut one does not.
    assert bridged.read_length - cut.read_length == MAX_GAP + WINDOW


def test_a_window_with_few_snvs_is_not_read() -> None:
    few = [MemberWindow(index, 0, MIN_WINDOW_SNVS - 1, 30.0) for index in range(WINDOWS)]

    reading = read_member(_genome(chr7=few), {})

    assert reading.not_read == ("7",)
    assert not reading.stretches
    assert reading.read_length == 21 * WINDOWS * WINDOW


def test_a_stretch_with_one_copy_shows_its_depth() -> None:
    windows = _windows([range(100, 200)], depth=dict.fromkeys(range(100, 200), 15.0))

    (stretch,) = read_member(_genome(chr7=windows), {}).stretches

    assert stretch.depth_ratio == 0.5


def test_a_caller_without_depth_gives_no_depth() -> None:
    genome = {
        name: [MemberWindow(window.index, window.het, window.hom, None) for window in windows]
        for name, windows in _genome(chr7=_windows([range(100, 200)])).items()
    }

    assert read_member(genome, {}).stretches[0].depth_ratio is None


# --- One parent's alleles alone -----------------------------------------------------------------


def _telling(both: Iterable[int] = range(WINDOWS), *, father: Iterable[int] = (), mother: Iterable[int] = ()) -> list[TrioWindow]:
    """Two sites that tell per window: where the child shows both alleles, but for the windows where
    it shows one parent's alone."""
    only_father, only_mother = set(father), set(mother)
    return [
        TrioWindow(index, 0, 2, 0) if index in only_father
        else TrioWindow(index, 0, 0, 2) if index in only_mother
        else TrioWindow(index, 2, 0, 0)
        for index in both
    ]


def _trio(**chromosomes: list[TrioWindow]) -> dict[str, list[TrioWindow]]:
    return {name: _telling() for name in AUTOSOMES} | {name.removeprefix("chr"): given for name, given in chromosomes.items()}


def test_a_child_that_shows_both_parents_alleles_has_no_region() -> None:
    reading = read_trio(_trio(), _genome(), {})

    assert (reading.regions, reading.not_read) == ((), ())


@pytest.mark.parametrize("parent", ["father", "mother"])
def test_a_whole_chromosome_from_one_parent_is_one_region_naming_the_parent(parent: str) -> None:
    alone = _telling(**{parent: range(WINDOWS)})

    # Heterodisomy leaves no homozygous stretch: the child's own windows are as anyone's.
    (region,) = read_trio(_trio(chr15=alone), _genome(), {"15": 99 * MB}).regions

    assert (region.chromosome, region.start, region.end, region.parent) == ("15", 1, 99 * MB, parent)
    assert (region.sites, region.supporting) == (2 * WINDOWS, 2 * WINDOWS)
    assert region.depth_ratio == 1.0
    assert not region.fits_deletion


def test_a_segment_from_one_parent_is_marked_by_its_own_place() -> None:
    (region,) = read_trio(_trio(chr11=_telling(father=range(0, 300))), _genome(), {}).regions

    assert (region.start, region.end) == (1, 30 * MB)


def test_scattered_errors_and_a_mix_of_both_parents_mark_nothing() -> None:
    # One window in four without the one parent's allele, and a stretch that takes turns.
    scattered = _telling(mother=range(0, WINDOWS, 4))
    turns = _telling(father=range(0, WINDOWS, 2), mother=range(1, WINDOWS, 2))

    assert not read_trio(_trio(chr3=scattered, chr4=turns), _genome(), {}).regions


def test_a_region_needs_enough_sites_that_tell() -> None:
    def alone(windows: int) -> TrioReading:
        return read_trio(_trio(chr7=[TrioWindow(index, 0, 0, 1) for index in range(windows)]), _genome(), {})

    few = MIN_LENGTH // WINDOW - 1
    assert (alone(few).regions, alone(few).not_read) == ((), ("7",))
    assert [region.supporting for region in alone(few + 1).regions] == [few + 1]


def test_a_region_with_one_copy_fits_a_deletion_and_not_uniparental_disomy() -> None:
    child = _genome(chr22=_windows([range(100, 200)], depth=dict.fromkeys(range(100, 200), 16.0)))

    (region,) = read_trio(_trio(chr22=_telling(mother=range(100, 200))), child, {}).regions

    assert region.depth_ratio == round(16 / 30, 2)
    assert region.fits_deletion


def test_a_region_without_depth_fits_no_deletion() -> None:
    child = {name: [MemberWindow(w.index, w.het, w.hom, None) for w in windows] for name, windows in _genome().items()}

    (region,) = read_trio(_trio(chr22=_telling(mother=range(100, 200))), child, {}).regions

    assert region.depth_ratio is None
    assert not region.fits_deletion


def test_a_chromosome_without_sites_that_tell_is_not_read() -> None:
    trio = _trio(chr21=[TrioWindow(index, 0, 0, 0) for index in range(WINDOWS)])
    del trio["22"]

    assert read_trio(trio, _genome(), {}).not_read == ("21", "22")


# --- The parents' relatedness -------------------------------------------------------------------


def _reading(*stretches: tuple[str, float], read: float = 1000.0, not_read: tuple[str, ...] = ()) -> MemberReading:
    """A reading of ``read`` Mb whose stretches lie on the chromosomes given, each of so many Mb."""
    return MemberReading(
        stretches=tuple(Stretch(name, 1, round(length * MB), 0.0, 1.0) for name, length in stretches),
        read_length=round(read * MB),
        not_read=not_read,
    )


def _spread(share: float) -> MemberReading:
    """A reading that holds ``share`` of the genome, over four chromosomes."""
    return _reading(*((name, share * 250) for name in ("1", "4", "9", "13")))


def test_the_expected_share_halves_with_each_degree() -> None:
    assert [relationship.expected_share for relationship in RELATIONSHIPS] == [1 / 4, 1 / 8, 1 / 16, 1 / 32, 1 / 64]
    assert (FIRST_DEGREE.expected_share, SECOND_DEGREE.expected_share, FIRST_COUSINS.expected_share) == (0.25, 0.125, 0.0625)
    assert WARNING_SHARE == 0.125


def test_no_relationship_is_ever_named_alone_up_to_first_degree_relatives() -> None:
    share = MIN_NAMED_SHARE
    while share <= FIRST_DEGREE.expected_share:
        named = parents_relatedness(_spread(share))
        assert named is not None and len(named.relationships) >= 2, share
        share += 0.001


def test_first_cousins_are_named_in_a_range_and_without_a_warning() -> None:
    named = parents_relatedness(_spread(0.06))

    assert named is not None and not named.sensitive
    assert FIRST_COUSINS in named.relationships and len(named.relationships) == 2


def test_second_degree_relatives_and_closer_are_marked_sensitive() -> None:
    below, at, above = (parents_relatedness(_spread(share)) for share in (0.12, 0.125, 0.25))

    assert below is not None and SECOND_DEGREE in below.relationships and not below.sensitive
    assert at is not None and at.relationships == (FIRST_DEGREE, SECOND_DEGREE, FIRST_COUSINS) and at.sensitive
    assert above is not None and above.relationships == (FIRST_DEGREE, SECOND_DEGREE) and above.sensitive


def test_a_share_no_relationship_lets_expect_names_none_and_is_sensitive() -> None:
    named = parents_relatedness(_spread(0.6))

    assert named is not None
    assert (named.relationships, named.above_all, named.sensitive) == ((), True, True)


def test_a_small_share_names_no_relationship() -> None:
    named = parents_relatedness(_reading(("1", 5), ("2", 5)))

    assert named is not None
    assert (named.why_not, named.relationships, named.sensitive) == ("too_little", (), False)


@pytest.mark.parametrize(
    "stretches",
    [
        # One whole chromosome, the pattern of uniparental isodisomy.
        [("7", 159)],
        # Three chromosomes, one of which holds half of the length.
        [("7", 60), ("2", 30), ("3", 30)],
        # Two chromosomes alone.
        [("7", 60), ("2", 60)],
    ],
)
def test_stretches_on_one_chromosome_fit_uniparental_disomy_better(stretches: list[tuple[str, float]]) -> None:
    named = parents_relatedness(_reading(*stretches))

    assert named is not None
    assert (named.why_not, named.relationships, named.sensitive) == ("one_chromosome", (), False)


@pytest.mark.parametrize(("length", "sensitive"), [(2, False), (30, False), (60, True)])
def test_a_genome_with_an_autosome_not_read_names_no_relationship(length: float, sensitive: bool) -> None:
    reading = _reading(("1", length), ("4", length), ("9", length), not_read=("7",))

    named = parents_relatedness(reading)

    # However little it holds: what the unread one holds is not known. A share as large as
    # second-degree relatives' child's stays the sensitive finding it is.
    assert named is not None
    assert (named.why_not, named.relationships, named.sensitive) == ("not_whole_genome", (), sensitive)


def test_a_stretch_whose_depth_fits_a_deletion_does_not_count() -> None:
    def named(depth: float | None) -> Relatedness | None:
        return parents_relatedness(
            MemberReading(
                stretches=tuple(Stretch(name, 1, 60 * MB, 0.0, depth) for name in ("1", "4", "9")),
                read_length=1000 * MB,
                not_read=(),
            )
        )

    one_copy, two_copies, unknown = named(0.5), named(1.0), named(None)

    assert one_copy is not None and (one_copy.share, one_copy.why_not) == (0.0, "too_little")
    assert two_copies is not None and two_copies == unknown and two_copies.sensitive


def test_a_member_without_a_read_window_says_nothing_of_its_parents() -> None:
    assert parents_relatedness(_reading(read=0)) is None
