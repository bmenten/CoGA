"""A switch in a parent's phase, read from the couple's children and undone.

A switch error in a parent's phasing makes every child of the couple seem to cross over
at the same place on that parent's side; the haplotype blocks undo it, the family keeps
where, and the views that read the parents' phase from the genotypes swap that parent's
alleles there. These tests pin the reading (enough children, together, not by chance),
the swap, and the blocks of a simulated family; and a short swap in a parent's phase, which
every child's blocks read through at the same place, read and swapped back. A child sampled
twice is one child in both. Every identifier and number is synthetic.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Mapping, Sequence

import pytest

from backend.app.services import phased_marker_service
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.haplotype_block_builder import HaplotypeBlockBuilder
from backend.app.services.haplotype_phase_correction import (
    PhaseSwitch,
    corrected_genotype_rows,
    corrections_from_metadata,
    expected_chance_clusters,
    find_phase_swaps,
    find_phase_switches,
    required_switching_children,
)

MB = 1_000_000


@pytest.mark.parametrize(("children", "needed"), [(1, None), (2, None), (3, 3), (4, 3), (5, 4), (8, 7)])
def test_a_phase_switch_needs_all_but_one_child_and_at_least_three(children: int, needed: int | None) -> None:
    assert required_switching_children(children) == needed


def _extents(children: list[str], length: int = 200 * MB) -> dict[str, int]:
    return {child: length for child in children}


def test_children_switching_together_are_read_as_one_phase_switch() -> None:
    children = ["E1", "E2", "E3", "E4", "E5"]
    switches = {
        "E1": [40 * MB, 120 * MB],  # the second is E1's own crossover
        "E2": [40 * MB + 150_000],
        "E3": [40 * MB + 600_000, 41 * MB],
        "E4": [40 * MB + 20_000],
        "E5": [40 * MB + 900_000, 160 * MB],
    }

    found = find_phase_switches(switches, informative_children=5, extents_by_child=_extents(children))

    assert found == [PhaseSwitch(position=40 * MB, end=40 * MB + 900_000, children_switching=5)]


def test_a_cluster_of_all_but_one_child_is_read_and_fewer_are_not() -> None:
    children = ["E1", "E2", "E3", "E4", "E5"]
    four = {"E1": [70 * MB], "E2": [70 * MB + 100_000], "E3": [70 * MB + 300_000], "E4": [70 * MB + 50_000], "E5": [150 * MB]}
    three = {**four, "E4": [10 * MB]}

    assert [switch.children_switching for switch in find_phase_switches(four, informative_children=5, extents_by_child=_extents(children))] == [4]
    assert find_phase_switches(three, informative_children=5, extents_by_child=_extents(children)) == []


def test_two_children_cannot_tell_a_phase_switch_from_crossovers() -> None:
    switches = {"E1": [5 * MB], "E2": [5 * MB]}

    assert find_phase_switches(switches, informative_children=2, extents_by_child=_extents(["E1", "E2"])) == []


def test_clusters_as_likely_by_chance_are_not_read() -> None:
    # Three children with switches every few hundred kilobases: all three fall within
    # a megabase of each other somewhere by chance.
    children = ["E1", "E2", "E3"]
    switches = {child: [index * 700_000 + offset for index in range(1, 7)] for child, offset in zip(children, (0, 200_000, 400_000))}

    chance = expected_chance_clusters(switches, _extents(children, 5 * MB), children_switching=3, spread=400_000)

    assert chance > 1
    assert find_phase_switches(switches, informative_children=3, extents_by_child=_extents(children, 5 * MB)) == []


def test_a_childs_own_crossover_next_to_the_phase_switch_is_left_alone() -> None:
    # E1 crossed over 1.5 Mb before the phase switch: its switch nearest the others' is taken.
    children = ["E1", "E2", "E3", "E4"]
    switches = {
        "E1": [58_500_000, 60_000_000 + 80_000],
        "E2": [60_000_000],
        "E3": [60_000_000 + 40_000],
        "E4": [60_000_000 + 120_000],
    }

    found = find_phase_switches(switches, informative_children=4, extents_by_child=_extents(children))

    assert found == [PhaseSwitch(position=60_000_000, end=60_000_000 + 120_000, children_switching=4)]


def test_children_reading_through_one_stretch_are_read_as_a_short_swap() -> None:
    # Each child's stretch runs from its own first site read on the other homolog to one past
    # its last: the swap covers them all, from the earliest start to the latest end.
    children = ["E1", "E2", "E3", "E4", "E5"]
    stretches = {
        "E1": [(30 * MB, 30 * MB + 400_000), (90 * MB, 90 * MB + 50_000)],  # the second is E1's own
        "E2": [(30 * MB + 10_000, 30 * MB + 390_000)],
        "E3": [(30 * MB + 5_000, 30 * MB + 410_000)],
        "E4": [(30 * MB + 20_000, 30 * MB + 400_000)],
        "E5": [(30 * MB, 30 * MB + 420_000)],
    }

    found = find_phase_swaps(stretches, informative_children=5, extents_by_child=_extents(children))

    assert found == [
        PhaseSwitch(position=30 * MB, end=30 * MB + 20_000, children_switching=5),
        PhaseSwitch(position=30 * MB + 420_000, end=30 * MB + 420_000, children_switching=5),
    ]


def test_a_child_that_crossed_over_inside_a_short_swap_does_not_cut_it_short() -> None:
    # E2 crossed over 100 kb into the swap: it reads through only the part before its
    # crossover. The swap still ends where the others' stretches do.
    children = ["E1", "E2", "E3", "E4", "E5"]
    stretches = {child: [(30 * MB, 30 * MB + 400_000)] for child in children}
    stretches["E2"] = [(30 * MB, 30 * MB + 100_000)]

    found = find_phase_swaps(stretches, informative_children=5, extents_by_child=_extents(children))

    assert [(switch.position, switch.children_switching) for switch in found] == [
        (30 * MB, 5),
        (30 * MB + 400_000, 5),
    ]


def test_each_short_swap_on_a_chromosome_is_read_with_its_own_stretches() -> None:
    # The second swap has a child fewer; each child's stretch counts towards one swap only.
    children = ["E1", "E2", "E3", "E4", "E5"]
    stretches = {
        child: [(30 * MB + shift, 30 * MB + 200_000 + shift), (80 * MB + shift, 80 * MB + 100_000)]
        for shift, child in enumerate(children[:4])
    }
    stretches["E5"] = [(30 * MB, 30 * MB + 200_000)]

    found = find_phase_swaps(stretches, informative_children=5, extents_by_child=_extents(children))

    assert [(switch.position, switch.children_switching) for switch in found] == [
        (30 * MB, 5),
        (30 * MB + 200_003, 5),  # E4's, the latest end
        (80 * MB, 4),
        (80 * MB + 100_000, 4),
    ]


def test_a_short_swap_needs_as_many_children_as_a_phase_switch() -> None:
    children = ["E1", "E2", "E3", "E4", "E5"]
    stretch = (12 * MB, 12 * MB + 300_000)
    four = {"E1": [stretch], "E2": [stretch], "E3": [stretch], "E4": [stretch], "E5": [(80 * MB, 80 * MB + 300_000)]}
    three = {**four, "E4": [(50 * MB, 50 * MB + 300_000)]}

    assert [switch.children_switching for switch in find_phase_swaps(four, informative_children=5, extents_by_child=_extents(children))] == [4, 4]
    assert find_phase_swaps(three, informative_children=5, extents_by_child=_extents(children)) == []
    assert find_phase_swaps({"E1": [stretch], "E2": [stretch]}, informative_children=2, extents_by_child=_extents(["E1", "E2"])) == []


def test_stretches_that_do_not_overlap_are_no_short_swap() -> None:
    children = ["E1", "E2", "E3"]
    stretches = {"E1": [(10 * MB, 10 * MB + 200_000)], "E2": [(10 * MB + 250_000, 10 * MB + 400_000)], "E3": [(10 * MB, 10 * MB + 200_000)]}

    assert find_phase_swaps(stretches, informative_children=3, extents_by_child=_extents(children)) == []


def test_short_swaps_as_likely_by_chance_are_not_read() -> None:
    # Children reading through a stretch every few hundred kilobases overlap all three somewhere.
    children = ["E1", "E2", "E3"]
    stretches = {
        child: [(index * 700_000 + offset, index * 700_000 + offset + 300_000) for index in range(1, 7)]
        for child, offset in zip(children, (0, 100_000, 200_000))
    }

    assert find_phase_swaps(stretches, informative_children=3, extents_by_child=_extents(children, 5 * MB)) == []


def test_the_parents_alleles_are_swapped_from_each_correction_on() -> None:
    rows = [
        (100, ["F", "M", "C"], ["0|1", "1|0", "0|1"]),
        (200, ["F", "M", "C"], ["0|1", "1|0", "0|1"]),
        (300, ["F", "M", "C"], ["0|1", "1|0", "0|1"]),
        (400, ["F", "M", "C"], ["0/1", "1|0", "0|1"]),
    ]
    corrections = [
        {"parent": "F", "chr": "1", "position": 150},
        {"parent": "F", "chr": "1", "position": 250},  # swapped back
        {"parent": "M", "chr": "2", "position": 0},  # another chromosome
    ]

    corrected = corrected_genotype_rows(rows, corrections, chrom="chr1")

    assert [row[-1] for row in corrected] == [
        ["0|1", "1|0", "0|1"],
        ["1|0", "1|0", "0|1"],
        ["0|1", "1|0", "0|1"],
        ["0/1", "1|0", "0|1"],  # unphased: nothing to swap
    ]
    # The fetched rows themselves are left as called.
    assert rows[1][-1] == ["0|1", "1|0", "0|1"]
    # A correction of a parent the rows do not hold, or one whose call is not phased, swaps
    # nothing.
    untouched = corrected_genotype_rows(
        rows, [{"parent": "F", "chr": "1", "position": 350}, {"parent": "Z", "chr": "1", "position": 0}], chrom="1"
    )
    assert [row[-1] for row in untouched] == [row[-1] for row in rows]


def test_only_well_formed_corrections_are_read_from_the_family() -> None:
    value = [{"parent": "F", "chr": "1", "position": 10}, {"parent": "F", "chr": "1"}, "junk"]

    assert corrections_from_metadata(value) == [{"parent": "F", "chr": "1", "position": 10}]
    assert corrections_from_metadata({"not": "a list"}) == []


# ---------------------------------------------------------------------------
# The blocks of a simulated family
# ---------------------------------------------------------------------------

EMBRYOS = ["E1", "E2", "E3", "E4", "E5"]
SAMPLES_OF = {embryo: [embryo] for embryo in EMBRYOS}


@dataclass
class _Call:
    sample: str
    gt: str
    ps: int | None = None


def _builder(samples_of: Mapping[str, Sequence[str]] = SAMPLES_OF) -> HaplotypeBlockBuilder:
    """A builder for the couple and its embryos, ``samples_of`` naming each embryo's samples: all
    linked to the parents, an embryo's second sample as the same individual as its first."""
    embryo_samples = [sample for samples in samples_of.values() for sample in samples]
    names = ["F", "M", *embryo_samples]
    context = FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=[],
        sample_rows=[
            {"sample_id": name, "role": "father" if name == "F" else "mother" if name == "M" else "embryo"}
            for name in names
        ],
        sample_uuid_to_name={f"{name}-uuid": name for name in names},
        sample_name_to_uuid={name: f"{name}-uuid" for name in names},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
            for child in embryo_samples
            for parent, role in (("F", "father"), ("M", "mother"))
        ]
        + [
            {"relationship_type": "same_individual", "sample_id_a": samples[0], "sample_id_b": other}
            for samples in samples_of.values()
            for other in samples[1:]
        ],
    )
    sample_contexts = {
        name: SampleMetadataContext(
            sample_uuid=f"{name}-uuid",
            sample_id=name,
            family_uuid="family-uuid",
            family_id="FAM1",
            sex="und",
            project_ids=[],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        )
        for name in names
    }
    builder = HaplotypeBlockBuilder(
        context=context, sample_contexts=sample_contexts, chromosome_sizes={"1": 60 * MB}, metadata_json="{}"
    )
    for name in names:
        builder.add_sample(name)
    return builder


def _simulate(
    builder: HaplotypeBlockBuilder,
    *,
    phase_switch_at: int | None,
    crossovers: Mapping[str, int],
    split_at: int | None = None,
    phase_swap: tuple[int, int] | None = None,
    samples_of: Mapping[str, Sequence[str]] = SAMPLES_OF,
    uncalled: Mapping[str, float] = {},
    dropout: Mapping[str, float] = {},
) -> None:
    """Feed a 60 Mb chromosome: the father's genotypes swap their phase from
    ``phase_switch_at`` on (a switch error of his phasing), and over the stretch
    ``phase_swap`` (two switch errors close together), and each embryo ``crossovers`` names
    crosses over on the father's side there. ``samples_of`` names each embryo's samples, which
    show the same homologs; one call in 200 is wrong, a sample ``uncalled`` names misses that
    share of its calls, and one ``dropout`` names loses one allele of that share of them, so that
    a heterozygous call shows the other allele twice. With ``split_at``, the records from there on come after another
    chromosome's, as in an unsorted file."""
    rng = random.Random(4)
    paternal = {embryo: rng.randint(0, 1) for embryo in samples_of}
    maternal = {embryo: rng.randint(0, 1) for embryo in samples_of}
    names = ["F", "M", *(sample for samples in samples_of.values() for sample in samples)]
    later: list[tuple[int, list[_Call]]] = []
    for pos in range(5_000, 60 * MB, 5_000):
        father = (rng.randint(0, 1), rng.randint(0, 1))
        mother = (rng.randint(0, 1), rng.randint(0, 1))
        gts = {}
        for embryo, samples in samples_of.items():
            homolog = paternal[embryo]
            if pos >= crossovers.get(embryo, 60 * MB):
                homolog = 1 - homolog
            for sample in samples:
                alleles = [father[homolog], mother[maternal[embryo]]]
                if rng.random() < 0.005:
                    alleles[0] = 1 - alleles[0]
                if sample in dropout and rng.random() < dropout[sample]:
                    alleles = [rng.choice(alleles)] * 2
                missing = sample in uncalled and rng.random() < uncalled[sample]
                gts[sample] = ".|." if missing else f"{alleles[0]}|{alleles[1]}"
        switched = phase_switch_at is not None and pos >= phase_switch_at
        swapped = phase_swap is not None and phase_swap[0] <= pos < phase_swap[1]
        shown_father = father[::-1] if switched != swapped else father
        gts["F"] = f"{shown_father[0]}|{shown_father[1]}"
        gts["M"] = f"{mother[0]}|{mother[1]}"
        calls = [_Call(name, gts[name]) for name in names]
        if split_at is not None and pos >= split_at:
            later.append((pos, calls))
            continue
        builder.observe(chrom="1", start=pos, sample_names=names, calls=calls, calls_by_sample={c.sample: c for c in calls})
    if later:
        between = [_Call(name, "0|1") for name in names]
        builder.observe(chrom="2", start=1_000, sample_names=names, calls=between, calls_by_sample={c.sample: c for c in between})
        for pos, calls in later:
            builder.observe(chrom="1", start=pos, sample_names=names, calls=calls, calls_by_sample={c.sample: c for c in calls})


def _paternal_switches(rows: list[dict], embryo: str) -> list[int]:
    """Where ``embryo``'s blocks change the father's homolog, once one is read (``?`` before)."""
    read = (row for row in rows if row["sample_id"] == f"{embryo}-uuid" and row["hap1"] != "?")
    blocks = sorted(read, key=lambda row: row["start"])
    return [right["start"] for left, right in zip(blocks, blocks[1:]) if left["hap1"] != right["hap1"]]


def test_a_phase_switch_in_the_father_is_undone_and_a_real_crossover_kept() -> None:
    builder = _builder()
    _simulate(builder, phase_switch_at=30 * MB, crossovers={"E3": 45 * MB})

    rows = builder.finish()

    [correction] = builder.phase_corrections
    assert (correction.parent, correction.side, correction.chrom) == ("F", "father", "1")
    assert 30 * MB <= correction.position < 30 * MB + 500_000
    assert (correction.children_switching, correction.children) == (5, 5)
    for embryo in EMBRYOS:
        switches = _paternal_switches(rows, embryo)
        if embryo == "E3":
            assert len(switches) == 1 and abs(switches[0] - 45 * MB) < 500_000, switches
        else:
            assert switches == [], (embryo, switches)


def test_a_chromosome_an_unsorted_file_splits_keeps_its_phase_corrections() -> None:
    builder = _builder()
    _simulate(builder, phase_switch_at=30 * MB, crossovers={}, split_at=40 * MB)

    rows = builder.finish()

    # One correction, found in the first part; the second part is swapped as well, as the
    # views swap every site after it.
    assert [(c.chrom, 30 * MB <= c.position < 30 * MB + 500_000) for c in builder.phase_corrections] == [("1", True)]
    for embryo in EMBRYOS:
        chrom1 = [row for row in rows if row["sample_id"] == f"{embryo}-uuid" and row["chr"] == "1"]
        assert len({row["hap1"] for row in chrom1}) == 1, (embryo, [(r["start"], r["hap1"]) for r in chrom1])


def test_a_short_swap_in_the_fathers_phase_is_swapped_back_and_the_blocks_read_through_it() -> None:
    # 1 Mb holds about 100 sites read on the father's side per embryo: fewer than two switches
    # cost, so no embryo's blocks switch there, and the switch detector alone does not see it.
    builder = _builder()
    _simulate(builder, phase_switch_at=None, crossovers={"E3": 45 * MB}, phase_swap=(20 * MB, 21 * MB))

    rows = builder.finish()

    into, back = builder.phase_corrections
    assert all((c.parent, c.side, c.chrom, c.children_switching, c.children) == ("F", "father", "1", 5, 5) for c in (into, back))
    assert 20 * MB <= into.position < 20 * MB + 50_000
    assert 21 * MB - 50_000 < back.position <= 21 * MB
    assert len(_paternal_switches(rows, "E3")) == 1
    assert all(_paternal_switches(rows, embryo) == [] for embryo in EMBRYOS if embryo != "E3")


def test_an_embryo_that_crossed_over_inside_a_short_swap_keeps_its_crossover_there() -> None:
    # E3 crosses over 300 kb into the swap: its blocks switch at the swap's end, where that
    # costs fewer sites, and read through only the part before its crossover. The swap is
    # swapped back over its whole length all the same, so E3's crossover is read where it is.
    builder = _builder()
    _simulate(builder, phase_switch_at=None, crossovers={"E3": 20 * MB + 300_000}, phase_swap=(20 * MB, 21 * MB))

    rows = builder.finish()

    into, back = builder.phase_corrections
    assert 20 * MB <= into.position < 20 * MB + 50_000
    assert 21 * MB - 50_000 < back.position <= 21 * MB
    [switch] = _paternal_switches(rows, "E3")
    assert abs(switch - (20 * MB + 300_000)) < 50_000, switch
    assert all(_paternal_switches(rows, embryo) == [] for embryo in EMBRYOS if embryo != "E3")


def test_an_embryo_with_too_few_sites_to_show_a_switch_does_not_count() -> None:
    builder = _builder()
    _simulate(builder, phase_switch_at=30 * MB, crossovers={}, uncalled={"E1": 0.99})

    builder.finish()

    [correction] = builder.phase_corrections
    assert (correction.children_switching, correction.children) == (4, 4)


def test_without_a_phase_switch_the_embryos_keep_their_own_crossovers() -> None:
    builder = _builder()
    _simulate(builder, phase_switch_at=None, crossovers={"E3": 45 * MB})

    rows = builder.finish()

    assert builder.phase_corrections == []
    assert len(_paternal_switches(rows, "E3")) == 1
    assert all(_paternal_switches(rows, embryo) == [] for embryo in EMBRYOS if embryo != "E3")


# ---------------------------------------------------------------------------
# A child sampled twice is one child
# ---------------------------------------------------------------------------


def _assert_only_crossover(rows: list[dict], sample: str, position: int) -> None:
    [switch] = _paternal_switches(rows, sample)
    assert abs(switch - position) < 500_000, (sample, switch)


def test_the_crossovers_of_two_of_three_children_are_not_read_as_a_phase_switch() -> None:
    # E1 was sampled twice. It and E2 crossed over within 2 Mb of each other, E3 did not: three
    # of four samples switch together, but two of three children, which is no phase switch.
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"]}
    crossovers = {"E1": 30 * MB, "E2": 30 * MB + 200_000}
    builder = _builder(samples_of)
    _simulate(builder, phase_switch_at=None, crossovers=crossovers, samples_of=samples_of)

    rows = builder.finish()

    assert builder.phase_corrections == []
    for sample, position in (("E1", 30 * MB), ("E1B", 30 * MB), ("E2", 30 * MB + 200_000)):
        _assert_only_crossover(rows, sample, position)
    assert _paternal_switches(rows, "E3") == []


def test_a_phase_switch_counts_a_child_sampled_twice_once_and_is_undone_in_both_samples() -> None:
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"]}
    builder = _builder(samples_of)
    _simulate(builder, phase_switch_at=30 * MB, crossovers={"E1": 45 * MB}, samples_of=samples_of)

    rows = builder.finish()

    [correction] = builder.phase_corrections
    assert (correction.children_switching, correction.children) == (3, 3)
    _assert_only_crossover(rows, "E1", 45 * MB)
    _assert_only_crossover(rows, "E1B", 45 * MB)
    assert _paternal_switches(rows, "E2") == _paternal_switches(rows, "E3") == []


def test_the_one_child_that_crossed_over_at_a_phase_switch_may_be_sampled_twice() -> None:
    # E1 crossed over where the father's phase switched, so neither of its samples shows a
    # switch there: three of four children do, though only three of five samples.
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"], "E4": ["E4"]}
    builder = _builder(samples_of)
    _simulate(builder, phase_switch_at=30 * MB, crossovers={"E1": 30 * MB}, samples_of=samples_of)

    rows = builder.finish()

    [correction] = builder.phase_corrections
    assert (correction.children_switching, correction.children) == (3, 4)
    _assert_only_crossover(rows, "E1", 30 * MB)
    _assert_only_crossover(rows, "E1B", 30 * MB)


@pytest.mark.parametrize("sparse", ["E1", "E1B"])
def test_a_child_one_of_whose_samples_has_too_few_sites_is_read_from_the_other(sparse: str) -> None:
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"]}
    builder = _builder(samples_of)
    _simulate(builder, phase_switch_at=30 * MB, crossovers={}, samples_of=samples_of, uncalled={sparse: 0.99})

    builder.finish()

    [correction] = builder.phase_corrections
    assert (correction.children_switching, correction.children) == (3, 3)


@pytest.mark.parametrize("noisy", ["E1", "E1B"])
def test_a_child_is_read_from_the_better_of_its_samples_not_the_one_with_the_most_sites(noisy: str) -> None:
    # Seven in ten of the noisy sample's calls lost an allele. That gives it more sites than the
    # other sample has, many of them wrong: a short swap in the father's phase does not stand out
    # in it.
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"]}
    builder = _builder(samples_of)
    _simulate(
        builder, phase_switch_at=None, crossovers={}, phase_swap=(20 * MB, 20 * MB + 360_000),
        samples_of=samples_of, dropout={noisy: 0.7},
    )
    sites = {sample: sum(homolog != 2 for homolog in builder.transmissions[sample].paternal) for sample in ("E1", "E1B")}

    builder.finish()

    assert max(sites, key=lambda sample: sites[sample]) == noisy
    assert [(c.children_switching, c.children) for c in builder.phase_corrections] == [(3, 3), (3, 3)]


def test_a_short_swap_counts_a_child_sampled_twice_once() -> None:
    samples_of = {"E1": ["E1", "E1B"], "E2": ["E2"], "E3": ["E3"]}
    builder = _builder(samples_of)
    _simulate(builder, phase_switch_at=None, crossovers={}, phase_swap=(20 * MB, 21 * MB), samples_of=samples_of)

    builder.finish()

    assert [(c.children_switching, c.children) for c in builder.phase_corrections] == [(3, 3), (3, 3)]


# ---------------------------------------------------------------------------
# The phased markers read the corrected phase
# ---------------------------------------------------------------------------


def test_the_phased_markers_read_the_corrected_phase_and_show_the_genotypes_as_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        (1000, "A", "G", ["FATHER", "MOTHER", "CHILD"], ["0|1", "0|0", "0|0"]),
        (2000, "C", "T", ["FATHER", "MOTHER", "CHILD"], ["0|1", "0|0", "1|0"]),
    ]

    async def fetch(context, *, chrom, start, end, limit):
        return rows

    async def shade_maps(context, *, chr, father, mother, start, end):
        return {}, {}

    monkeypatch.setattr(phased_marker_service, "fetch_imputed_phased_genotypes", fetch)
    monkeypatch.setattr(phased_marker_service, "_parent_block_shade_maps", shade_maps)
    context = FamilyMetadataContext(
        family_uuid="fam-uuid",
        family_id="fam",
        project_ids=[],
        sample_rows=[
            {"sample_id": "FATHER", "role": "father"},
            {"sample_id": "MOTHER", "role": "mother"},
            {"sample_id": "CHILD", "role": "embryo"},
        ],
        sample_uuid_to_name={},
        sample_name_to_uuid={"FATHER": "f-uuid", "MOTHER": "m-uuid", "CHILD": "c-uuid"},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": "FATHER", "sample_id_b": "CHILD", "role_a": "father"},
            {"relationship_type": "parent_child", "sample_id_a": "MOTHER", "sample_id_b": "CHILD", "role_a": "mother"},
        ],
        phase_corrections=[{"parent": "FATHER", "chr": "1", "position": 1500}],
    )

    response = asyncio.run(
        phased_marker_service.get_family_phased_markers_response(context, chr="1", start=0, end=10_000)
    )

    child = next(sample for sample in response.samples if sample.sample == "CHILD")
    # The child inherited the father's first homolog at both sites once his phase is
    # swapped back from 1500; uncorrected, the second site would read as a switch.
    assert [marker.hap1 for marker in child.markers] == [0, 0]
    father = next(sample for sample in response.samples if sample.sample == "FATHER")
    assert [(marker.hap1, marker.hap2) for marker in father.markers] == [(0, 1), (1, 0)]
    # The tooltip shows the genotypes as called.
    assert response.sites[1].gts[0] == "0|1"
