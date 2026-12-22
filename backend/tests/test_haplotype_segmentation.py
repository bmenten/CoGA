"""The homolog a child inherited from a parent, read from its sites as the reading that
disagrees with the fewest of them, each switch counting as ``SWITCH_PENALTY`` disagreeing
sites (``haplotype_segmentation.homolog_segments``), the stretches that reading reads
through (``read_through_stretches``), the ends it leaves unread (``unread_ends``), and how well
the sites bear it out (``reading_support``)."""

from __future__ import annotations

import random

import pytest

from backend.app.services import haplotype_segmentation
from backend.app.services.haplotype_segmentation import (
    SWITCH_PENALTY,
    UNREAD_END_MIN_SITES,
    homolog_segments,
    read_through_stretches,
    reading_support,
    unread_ends,
)


def test_the_support_of_a_reading_weighs_its_sites_and_its_switches() -> None:
    clean = [0] * 300 + [1] * 300
    assert reading_support(clean, homolog_segments(clean)) == 600 - SWITCH_PENALTY
    # More sites, a fifth of them on the other homolog, bear their reading out less.
    noisy = [0, 0, 0, 0, 1] * 150
    assert reading_support(noisy, homolog_segments(noisy)) == 750 - 2 * 150


def test_no_sites_read_no_homolog() -> None:
    assert homolog_segments([]) == []


def test_sites_of_one_homolog_are_one_segment() -> None:
    assert homolog_segments([1] * 500) == [(0, 1)]


def test_a_crossover_lies_at_the_first_site_read_on_the_other_homolog() -> None:
    assert homolog_segments([0] * 300 + [1] * 300) == [(0, 0), (300, 1)]


def test_a_stray_site_neither_moves_a_crossover_nor_stops_it_being_read() -> None:
    # One site of the old homolog among the new one's sites restarted a rule that switches only
    # after a run of agreeing sites; it does not move this reading.
    homologs = [0] * 300 + [1] * 40 + [0] + [1] * 300
    assert homolog_segments(homologs) == [(0, 0), (300, 1)]


def test_a_short_run_of_the_other_homolog_is_read_as_noise() -> None:
    # A run that outweighs no more disagreeing sites than a switch counts as is not a switch.
    run = SWITCH_PENALTY // 2
    homologs = [0] * 300 + [1] * run + [0] * 300
    assert homolog_segments(homologs) == [(0, 0)]


def test_a_run_longer_than_two_switches_cost_is_read() -> None:
    run = 2 * SWITCH_PENALTY + 1
    homologs = [0] * 300 + [1] * run + [0] * 300
    assert homolog_segments(homologs) == [(0, 0), (300, 1), (300 + run, 0)]


def test_the_first_homolog_is_the_one_its_sites_name() -> None:
    # A wrong first site does not open the chromosome on the wrong homolog.
    assert homolog_segments([0, 1, 1, 1, 1]) == [(0, 1)]


def test_noisy_sites_are_read_as_their_homologs() -> None:
    # One site in ten names the other homolog: each crossover is read, at the first site read
    # on the other homolog, within a few sites of it (the sites right after it can be noise).
    rng = random.Random(5)
    truth = [0] * 2_000 + [1] * 1_500 + [0] * 2_500
    homologs = [homolog if rng.random() >= 0.1 else 1 - homolog for homolog in truth]
    segments = homolog_segments(homologs)
    assert [homolog for _, homolog in segments] == [0, 1, 0]
    assert [start for start, _ in segments][0] == 0
    for (start, homolog), crossover in zip(segments[1:], (2_000, 3_500)):
        assert crossover <= start <= crossover + 5
        assert homologs[start] == homolog


def test_with_no_switch_penalty_each_site_is_read_as_its_own_homolog(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(haplotype_segmentation, "SWITCH_PENALTY", 0)
    assert homolog_segments([0, 1, 1, 0]) == [(0, 0), (1, 1), (3, 0)]


def _stretches(homologs: list[int], min_sites: int = 20) -> list[tuple[int, int]]:
    return read_through_stretches(homologs, homolog_segments(homologs), min_sites=min_sites)


def test_a_short_run_of_the_other_homolog_is_a_stretch_read_through() -> None:
    run = SWITCH_PENALTY // 2
    assert _stretches([0] * 300 + [1] * run + [0] * 300) == [(300, 300 + run)]


def test_a_stretch_keeps_a_stray_site_of_its_segments_homolog() -> None:
    homologs = [1] * 300 + [0] * 20 + [1] + [0] * 20 + [1] * 300
    assert _stretches(homologs) == [(300, 341)]


def test_scattered_noise_and_runs_shorter_than_the_minimum_are_not_stretches() -> None:
    rng = random.Random(7)
    noisy = [0 if rng.random() >= 0.1 else 1 for _ in range(5_000)]
    assert _stretches(noisy) == []
    assert _stretches([0] * 300 + [1] * 19 + [0] * 300) == []


def test_each_segment_is_read_against_its_own_homolog() -> None:
    # A crossover is read, not read through; the stretch inside the second segment is.
    run = SWITCH_PENALTY // 2
    homologs = [0] * 500 + [1] * 500 + [0] * run + [1] * 500
    assert homolog_segments(homologs) == [(0, 0), (500, 1)]
    assert _stretches(homologs) == [(1_000, 1_000 + run)]


def test_a_stretch_can_run_to_the_last_site() -> None:
    homologs = [0] * 1_000 + [1] * 30
    assert homolog_segments(homologs) == [(0, 0)]
    assert _stretches(homologs) == [(1_000, 1_030)]


# --- The ends a crossover too close to them may have put on the other homolog ---------------


def _unread(homologs: list[int]) -> list[tuple[int, int]]:
    return unread_ends(homologs, homolog_segments(homologs))


@pytest.mark.parametrize("past", [UNREAD_END_MIN_SITES, 60, SWITCH_PENALTY])
def test_a_crossover_too_close_to_an_end_to_be_read_leaves_that_end_unread(past: int) -> None:
    # Up to SWITCH_PENALTY sites past it do not outweigh a switch: the reading keeps the
    # homolog of the sites before it up to the end, so that end is left unread, not read wrong.
    assert homolog_segments([0] * 300 + [1] * past) == [(0, 0)]
    assert _unread([0] * 300 + [1] * past) == [(300, 300 + past)]
    assert homolog_segments([1] * past + [0] * 300) == [(0, 0)]
    assert _unread([1] * past + [0] * 300) == [(0, past)]


def test_a_crossover_far_enough_from_the_end_is_read_and_leaves_no_end_unread() -> None:
    homologs = [0] * 300 + [1] * (SWITCH_PENALTY + 2)
    assert homolog_segments(homologs) == [(0, 0), (300, 1)]
    assert _unread(homologs) == []


def test_fewer_sites_on_the_other_homolog_at_an_end_are_read_as_noise() -> None:
    assert _unread([0] * 300 + [1] * (UNREAD_END_MIN_SITES - 1)) == []
    # From the end on they lead the end's own homolog by three at most.
    assert _unread([0] * 300 + [1] * 3 + [0] * 3 + [1] * 3) == []


def test_an_unread_end_reaches_as_far_as_the_other_homolog_leads_most() -> None:
    # A stray site of the end's own homolog does not cut the end short.
    homologs = [0] * 300 + [1] * 20 + [0] + [1] * 20
    assert _unread(homologs) == [(300, 341)]
    # Noise at the end: one site in ten names the other homolog, never six more than its own.
    rng = random.Random(7)
    noisy = [1 if rng.random() < 0.1 else 0 for _ in range(2_000)]
    assert _unread(noisy) == []


def test_both_ends_of_a_reading_can_be_unread() -> None:
    homologs = [1] * 20 + [0] * 300 + [1] * 30
    assert _unread(homologs) == [(0, 20), (320, 350)]


def test_an_unread_end_is_read_past_a_crossover_the_reading_does_read() -> None:
    # The start's segment ends where the crossover is read; its unread stretch lies within it.
    homologs = [1] * 20 + [0] * 300 + [1] * 300
    assert homolog_segments(homologs) == [(0, 0), (320, 1)]
    assert _unread(homologs) == [(0, 20)]


def test_unread_ends_that_meet_leave_the_whole_reading_unread() -> None:
    # A short stretch whose middle names the other homolog: from each end it leads, and the
    # two unread ends reach over each other.
    homologs = [1] * 15 + [0] * 22 + [1] * 15
    assert homolog_segments(homologs) == [(0, 1)]
    assert _unread(homologs) == [(0, len(homologs))]


def test_no_sites_leave_no_end_unread() -> None:
    assert unread_ends([], []) == []
