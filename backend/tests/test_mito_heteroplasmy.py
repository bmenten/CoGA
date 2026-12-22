"""One mtDNA call's heteroplasmy and its comparison between samples (``mito_heteroplasmy``).

A call's band and level are its caller's fraction, else its reads, else its genotype, with the
Wilson 95 % interval at its depth. Two samples differ when their intervals do not overlap and
the two are not both homoplasmic or both below the level a heteroplasmy is shown from. A
sequenced sample without a record of the variant was below it; a no-call compares with none. All
samples and values are synthetic.
"""

from __future__ import annotations

import pytest

from backend.app.services import mito_heteroplasmy
from backend.app.services.clickhouse_variant_records import SmallVariantCall
from backend.app.services.mito_heteroplasmy import (
    differs_between_tissues,
    heteroplasmy_interval,
    heteroplasmy_levels,
    rises_from_mother,
)
from backend.app.services.wilson_interval import wilson_interval


def test_the_wilson_interval_of_a_proportion_of_reads() -> None:
    assert wilson_interval(10, 100) == pytest.approx((0.0552, 0.1744), abs=1e-4)
    assert wilson_interval(0, 0) == (0.0, 0.0)


def test_read_depth_ignores_none_entries_in_ad() -> None:
    partial = SmallVariantCall(sample="PROBAND", gt="0/1", gq=None, dp=None, af=[], ad=[120, None], ps=None)
    missing = SmallVariantCall(sample="PROBAND", gt="./.", gq=None, dp=None, af=[], ad=[None, None], ps=None)
    assert mito_heteroplasmy.read_depth(partial) == 120
    assert mito_heteroplasmy.read_depth(missing) is None


# --- each call's heteroplasmy -------------------------------------------------------------------
# HOMOPLASMY_THRESHOLD is 0.95 and HETEROPLASMY_THRESHOLD 0.02: the class at and either side of
# each, from the call's allele fraction, else from its allele depths, else from its genotype.


@pytest.mark.parametrize(
    ("call", "zygosity", "display"),
    [
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=400, af=[0.95], ad=[], ps=None), "homoplasmic", "95.0%"),
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=400, af=[0.949], ad=[], ps=None), "heteroplasmic", "94.9%"),
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=400, af=[0.02], ad=[], ps=None), "heteroplasmic", "2.0%"),
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=400, af=[0.019], ad=[], ps=None), "low_level", "1.9%"),
        (SmallVariantCall(sample="S", gt="0/0", gq=None, dp=400, af=[0.0], ad=[], ps=None), "reference", "0.0%"),
        # The highest fraction of a multi-allelic call.
        (SmallVariantCall(sample="S", gt="1/2", gq=None, dp=400, af=[0.3, 0.6], ad=[], ps=None), "heteroplasmic", "60.0%"),
        # No fraction: the alternate reads over the depth, the depth the reads' sum without DP.
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=None, af=[], ad=[90, 10], ps=None), "heteroplasmic", "10.0%"),
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=200, af=[], ad=[100, 100], ps=None), "heteroplasmic", "50.0%"),
        # Neither: the genotype.
        (SmallVariantCall(sample="S", gt="1", gq=None, dp=None, af=[], ad=[], ps=None), "homoplasmic", "1"),
        (SmallVariantCall(sample="S", gt="0/1", gq=None, dp=None, af=[], ad=[], ps=None), "heteroplasmic", "0/1"),
        (SmallVariantCall(sample="S", gt="0/0", gq=None, dp=30, af=[], ad=[], ps=None), "reference", "ref"),
        (SmallVariantCall(sample="S", gt="./.", gq=None, dp=None, af=[], ad=[], ps=None), "no_call", "no-call"),
    ],
    ids=[
        "at homoplasmy", "just below homoplasmy", "at heteroplasmy", "just below heteroplasmy", "a fraction of 0",
        "multi-allelic", "from the reads", "from the reads and DP", "haploid genotype", "het genotype",
        "reference genotype", "no call",
    ],
)
def test_a_calls_heteroplasmy_reads_its_fraction_else_its_reads_else_its_genotype(
    call: SmallVariantCall, zygosity: str, display: str
) -> None:
    assert mito_heteroplasmy.zygosity(call) == zygosity
    assert mito_heteroplasmy.call_display(call) == display


def _call(sample: str, *, af: float | None = None, dp: int | None = None, gt: str = "0/1") -> SmallVariantCall:
    return SmallVariantCall(sample=sample, gt=gt, gq=None, dp=dp, af=[] if af is None else [af], ad=[], ps=None)


def test_the_interval_covers_the_sampling_of_the_reads_at_the_calls_depth() -> None:
    low, high = heteroplasmy_interval(_call("S", af=0.3, dp=100)) or (0.0, 0.0)
    assert (round(low, 3), round(high, 3)) == (0.219, 0.396)
    deeper = heteroplasmy_interval(_call("S", af=0.3, dp=10_000)) or (0.0, 1.0)
    assert low < deeper[0] < 0.3 < deeper[1] < high
    # Without a fraction or a depth there is no interval.
    assert heteroplasmy_interval(_call("S", af=0.3)) is None
    assert heteroplasmy_interval(_call("S", dp=100)) is None
    assert heteroplasmy_interval(_call("S", af=0.3, dp=0)) is None


BLOOD_AND_MUSCLE = [("PROBAND", "PROBAND_M"), ("MOTHER",)]


@pytest.mark.parametrize(
    ("muscle", "blood", "differs"),
    [
        (_call("PROBAND_M", af=0.62, dp=900), _call("PROBAND", af=0.18, dp=1100), True),
        # The lower in muscle: the order of the samples says nothing.
        (_call("PROBAND_M", af=0.18, dp=900), _call("PROBAND", af=0.62, dp=1100), True),
        # The same two fractions at a depth that cannot tell them apart.
        (_call("PROBAND_M", af=0.62, dp=8), _call("PROBAND", af=0.18, dp=11), False),
        # Both homoplasmic, or both below the level shown: apart, but no difference.
        (_call("PROBAND_M", af=0.999, dp=9000), _call("PROBAND", af=0.96, dp=9000), False),
        (_call("PROBAND_M", af=0.015, dp=9000), _call("PROBAND", af=0.0, dp=9000, gt="0/0"), False),
        # Homoplasmic beside heteroplasmic.
        (_call("PROBAND_M", af=0.99, dp=900), _call("PROBAND", af=0.60, dp=900), True),
        # In the muscle alone: the blood was sequenced and has no record of the variant.
        (_call("PROBAND_M", af=0.10, dp=900), None, True),
        (_call("PROBAND_M", af=0.03, dp=100), None, False),
        # A no-call, and a heteroplasmy without its reads, compare with nothing.
        (_call("PROBAND_M", af=0.62, dp=900), _call("PROBAND", gt="./."), False),
        (_call("PROBAND_M", gt="0/1"), _call("PROBAND", af=0.18, dp=1100), False),
        # A genotype alone names its band.
        (_call("PROBAND_M", gt="1"), _call("PROBAND", gt="0/0"), True),
    ],
)
def test_a_persons_samples_differ_when_their_intervals_are_apart(
    muscle: SmallVariantCall, blood: SmallVariantCall | None, differs: bool
) -> None:
    levels = heteroplasmy_levels(
        [call for call in (muscle, blood) if call is not None], sequenced=["PROBAND", "PROBAND_M", "MOTHER"]
    )
    tissues = {"PROBAND": "blood", "PROBAND_M": "muscle", "MOTHER": "blood"}
    assert differs_between_tissues(levels, BLOOD_AND_MUSCLE, tissues) is differs


def test_only_samples_of_one_person_that_may_be_of_two_tissues_are_compared() -> None:
    levels = heteroplasmy_levels(
        [_call("PROBAND", af=0.2, dp=900), _call("PROBAND_M", af=0.6, dp=900)], sequenced=["MOTHER"]
    )
    # Two samples of blood; then one without a recorded tissue.
    assert not differs_between_tissues(levels, BLOOD_AND_MUSCLE, {"PROBAND": "blood", "PROBAND_M": "blood"})
    assert differs_between_tissues(levels, BLOOD_AND_MUSCLE, {"PROBAND": "blood", "PROBAND_M": None})
    # Three people, one sample each.
    assert not differs_between_tissues(levels, [("PROBAND",), ("PROBAND_M",), ("MOTHER",)], {})


@pytest.mark.parametrize(
    ("mother_blood", "mother_urine", "child", "rises"),
    [
        (0.10, 0.20, 0.60, True),
        # Above her blood alone.
        (0.10, 0.60, 0.60, False),
        (0.60, None, 0.10, False),
        # Not seen in any of her samples.
        (None, None, 0.10, True),
        (0.97, None, 0.999, False),
    ],
)
def test_a_level_rises_when_a_childs_sample_is_above_every_sample_of_the_mother(
    mother_blood: float | None, mother_urine: float | None, child: float, rises: bool
) -> None:
    fractions = {"MOTHER": mother_blood, "MOTHER_U": mother_urine, "PROBAND": child}
    levels = heteroplasmy_levels(
        [_call(sample, af=af, dp=2000) for sample, af in fractions.items() if af is not None],
        sequenced=fractions,
    )
    assert rises_from_mother(levels, [(("MOTHER", "MOTHER_U"), ("PROBAND",))]) is rises


def test_a_mother_without_mtdna_data_is_not_compared() -> None:
    levels = heteroplasmy_levels([_call("PROBAND", af=0.6, dp=900)], sequenced=["PROBAND"])
    assert not rises_from_mother(levels, [(("MOTHER",), ("PROBAND",))])
