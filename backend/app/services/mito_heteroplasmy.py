"""One mtDNA call's heteroplasmy, and how it differs between a person's samples and from a
mother to her child.

A call's level is the caller's allele fraction, else its alternate reads over its depth. Its
interval is the Wilson 95 % interval of that fraction at the call's depth: the sampling of the
reads alone, not the assay's bias. Two samples' levels differ when their intervals do not
overlap and the two are not both homoplasmic, nor both below the level a heteroplasmy is shown
from: a difference inside either band says nothing.

A variant a sequenced sample has no call of was below that level there: the callers write a
record for a sample that carries it alone. A no-call, or a heteroplasmy without its reads, has no
level to compare.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations
from typing import Iterable, Literal, Mapping

from .clickhouse_variant_records import SmallVariantCall
from .family_people import Person
from .genotypes import HET, HOM_ALT, NO_CALL, classify_genotype
from .wilson_interval import wilson_interval

# The level a heteroplasmy is shown from, and the one homoplasmy starts at.
HETEROPLASMY_THRESHOLD = 0.02
HOMOPLASMY_THRESHOLD = 0.95

MitoZygosity = Literal["homoplasmic", "heteroplasmic", "low_level", "reference", "no_call", "unknown"]


def alt_depth(call: SmallVariantCall) -> int | None:
    if len(call.ad) > 1:
        return sum(value for value in call.ad[1:] if value is not None)
    return None


def read_depth(call: SmallVariantCall) -> int | None:
    if call.dp is not None:
        return int(call.dp)
    depths = [int(value) for value in call.ad if value is not None]
    if depths:
        return sum(depths)
    return None


def heteroplasmy_fraction(call: SmallVariantCall) -> float | None:
    af_values = [float(value) for value in call.af if value is not None]
    if af_values:
        return max(af_values)
    depth = read_depth(call)
    alt = alt_depth(call)
    if depth and alt is not None:
        return alt / depth
    return None


def heteroplasmy_interval(call: SmallVariantCall) -> tuple[float, float] | None:
    """The Wilson 95 % interval of the call's fraction at its depth; None without either."""
    fraction = heteroplasmy_fraction(call)
    depth = read_depth(call)
    if fraction is None or not depth:
        return None
    return wilson_interval(round(fraction * depth), depth)


def zygosity(call: SmallVariantCall) -> MitoZygosity:
    af = heteroplasmy_fraction(call)
    if af is not None:
        if af >= HOMOPLASMY_THRESHOLD:
            return "homoplasmic"
        if af >= HETEROPLASMY_THRESHOLD:
            return "heteroplasmic"
        if af > 0:
            return "low_level"
        return "reference"
    genotype_class = classify_genotype(call.gt)
    if genotype_class == NO_CALL:
        return "no_call"
    if genotype_class == HOM_ALT:  # "1", "1/1", and a "2/2" at a multi-allelic site
        return "homoplasmic"
    if genotype_class == HET:
        return "heteroplasmic"
    return "reference"


def call_display(call: SmallVariantCall) -> str:
    call_zygosity = zygosity(call)
    af = heteroplasmy_fraction(call)
    if af is not None:
        return f"{af * 100:.1f}%"
    if call_zygosity == "reference":
        return "ref"
    if call_zygosity == "no_call":
        return "no-call"
    return call.gt or call_zygosity.replace("_", " ")


@dataclass(frozen=True, slots=True)
class HeteroplasmyLevel:
    """The range a sample's level lies in, and its band."""

    low: float
    high: float
    band: Literal["homoplasmic", "heteroplasmic", "below"]

    def above(self, other: HeteroplasmyLevel) -> bool:
        """Whether this level is higher than ``other``: the ranges apart, and not both in one of
        the two outer bands."""
        same_outer_band = self.band == other.band != "heteroplasmic"
        return self.low > other.high and not same_outer_band


def _level(call: SmallVariantCall) -> HeteroplasmyLevel | None:
    """The call's level: its interval, else, for a genotype written without its reads, the band
    itself. None for a no-call and for a heteroplasmy without its reads."""
    interval = heteroplasmy_interval(call)
    match zygosity(call):
        case "homoplasmic":
            return HeteroplasmyLevel(*(interval or (HOMOPLASMY_THRESHOLD, 1.0)), "homoplasmic")
        case "reference" | "low_level":
            return HeteroplasmyLevel(*(interval or (0.0, HETEROPLASMY_THRESHOLD)), "below")
        case "heteroplasmic" if interval is not None:
            return HeteroplasmyLevel(*interval, "heteroplasmic")
    return None


def heteroplasmy_levels(
    calls: Iterable[SmallVariantCall], *, sequenced: Iterable[str]
) -> dict[str, HeteroplasmyLevel]:
    """Each sample's level at a variant: its call's, or below the level a heteroplasmy is shown
    from for one ``sequenced`` whose callset has no record of it. A sample without a level is
    left out."""
    not_called = HeteroplasmyLevel(0.0, HETEROPLASMY_THRESHOLD, "below")
    levels: dict[str, HeteroplasmyLevel | None] = dict.fromkeys(sequenced, not_called)
    levels.update({call.sample: _level(call) for call in calls})
    return {sample: level for sample, level in levels.items() if level is not None}


def differs_between_tissues(
    levels: Mapping[str, HeteroplasmyLevel], people: Iterable[Person], tissues: Mapping[str, str | None]
) -> bool:
    """Whether two samples of one person differ in level. Two samples recorded as the same tissue
    are not compared; one without a recorded tissue is."""
    return any(
        levels[one].above(levels[other]) or levels[other].above(levels[one])
        for person in people
        for one, other in combinations([sample for sample in person if sample in levels], 2)
        if tissues.get(one) is None or tissues.get(one) != tissues.get(other)
    )


def rises_from_mother(
    levels: Mapping[str, HeteroplasmyLevel], mothers_and_children: Iterable[tuple[Person, Person]]
) -> bool:
    """Whether a child has a sample whose level is above that of every sample of their mother."""
    for mother, child in mothers_and_children:
        mother_levels = [levels[sample] for sample in mother if sample in levels]
        if mother_levels and any(
            all(levels[sample].above(level) for level in mother_levels) for sample in child if sample in levels
        ):
            return True
    return False
