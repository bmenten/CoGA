"""An import never puts its causal variants or carrier tests over the family's (REQ-PGT-016). Pure.

An import that names indications replaces the family's whole list of them (``family_package_roi``),
statuses included. The causal variants and the tests are what a person entered from the request and
the reports, so they are kept: the import fills them in only where the family's indication of that
number holds none. What it did not take, what it had to take away because the package's region of
interest, carrier status or members are others, and that what it kept now stands beside another region,
is a warning in its result.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ..schemas import FamilyImportValidationIssue, FamilyIndicationOut, FamilyRegionOfInterestOut
from .causal_variants import misplaced_variant
from .data_scope import normalize_chromosome
from .family_identifiers import visible
from .family_indications import Indication
from .family_package_common import _issue

MANIFEST_CAUSAL_VARIANTS_KEPT = "manifest_causal_variants_kept"
MANIFEST_CAUSAL_VARIANTS_REMOVED = "manifest_causal_variants_removed"
MANIFEST_CAUSAL_VARIANTS_REGION = "manifest_causal_variants_region"


def same_region(roi: Mapping[str, Any], held: FamilyRegionOfInterestOut) -> bool:
    """Whether the region ``resolve_roi`` found is the locus the family's indication holds."""
    locus = (normalize_chromosome(str(roi["chr"])), int(roi["start"]), int(roi["end"]))
    return locus == (normalize_chromosome(held.chr), held.start, held.end)


def with_the_familys(
    indication: Indication, held: FamilyIndicationOut | None, *, number: int, assembly_name: str | None
) -> tuple[Indication, list[FamilyImportValidationIssue]]:
    """The package's ``indication`` with the causal variants and the carrier tests of the family's
    indication of that ``number`` (``held``) in place of its own, and the warnings. The family's
    variants stay while they lie on the chromosome of the package's region of interest; a member's
    test, while the package gives the member the carrier status it had and the variants it names stay.
    A test the package states for variants the family does not keep is not taken."""
    if held is None:
        return indication, []
    stated, variants = indication.causal_variants, tuple(held.causal_variants)
    stay = bool(variants) and misplaced_variant(variants, indication.roi, assembly_name) is None
    entered = {member.sample_id: member.carrier_test for member in held.members if member.carrier_test is not None}
    given = {member.sample_id: member.carrier_test for member in indication.members if member.carrier_test is not None}
    # A member the package's indication does not list has no status there.
    statuses = {(member.sample_id, member.carrier_status) for member in indication.members}
    kept = {
        member.sample_id: entered[member.sample_id]
        for member in held.members
        if member.sample_id in entered
        and (member.sample_id, member.carrier_status) in statuses
        and (stay or not entered[member.sample_id].variants)
    }
    # The package's variants are not the indication's then, so its tests for them are of no variant here.
    others = stay and stated != variants
    tests = {**{one: test for one, test in given.items() if not (others and test.variants)}, **kept}
    not_taken = [one for one, test in given.items() if tests.get(one) != test]
    removed = [one for one in entered if one not in kept]
    moved = indication.roi is not None and held.roi is not None and not same_region(indication.roi, held.roi)
    merged = replace(
        indication,
        causal_variants=variants if stay else stated,
        members=tuple(replace(member, carrier_test=tests.get(member.sample_id)) for member in indication.members),
    )
    return merged, _warnings(
        number,
        not_taken=_named(others and bool(stated), not_taken),
        removed=_named(bool(variants) and not stay, removed),
        beside_another_region=moved and (stay or bool(kept)),
    )


def _named(variants: bool, tests: Sequence[str]) -> list[str]:
    """The indication's ``variants``, and the tests of these members, as a warning names them."""
    return [*(["the causal variants"] if variants else []), *(f"the carrier test of {visible(one)}" for one in tests)]


def _warnings(
    number: int, *, not_taken: Sequence[str], removed: Sequence[str], beside_another_region: bool
) -> list[FamilyImportValidationIssue]:
    issues = []
    if not_taken:
        issues.append(
            _issue(
                MANIFEST_CAUSAL_VARIANTS_KEPT,
                f"The package states otherwise than the family's indication {number} holds: {', '.join(not_taken)}. "
                "The family's are kept: change them on the family page if the package is right.",
            )
        )
    if removed:
        issues.append(
            _issue(
                MANIFEST_CAUSAL_VARIANTS_REMOVED,
                f"The import removed from the family's indication {number}: {', '.join(removed)}. The package gives "
                "another region of interest or carrier status, to which they do not belong, or does not list the member.",
            )
        )
    if beside_another_region:
        issues.append(
            _issue(
                MANIFEST_CAUSAL_VARIANTS_REGION,
                f"The package gives the family's indication {number} another region of interest, and the causal "
                "variants or carrier tests it holds are kept: check on the family page that they belong to that region.",
            )
        )
    return issues
