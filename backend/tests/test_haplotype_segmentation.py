"""The homolog a child inherited from a parent, read from its sites as the reading that
disagrees with the fewest of them, each switch counting as ``SWITCH_PENALTY`` disagreeing
sites (``haplotype_segmentation.homolog_segments``), and the stretches that reading reads
through (``read_through_stretches``)."""

from __future__ import annotations

import random

import pytest

from backend.app.services import haplotype_segmentation
from backend.app.services.haplotype_segmentation import SWITCH_PENALTY, homolog_segments, read_through_stretches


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
