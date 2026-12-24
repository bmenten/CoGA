"""What an indication's causal variants and its members' tests must agree with (REQ-PGT-016). Pure.

A variant with a position lies on the chromosome of the indication's region of interest, or it is
refused (``misplaced_variant``); one on that chromosome but outside the region is taken with a warning
(``variants_outside``), as a causal variant may lie beside the region the haplotypes are read at. A
member's test belongs to a carrier status, and names variants the indication has (``carrier_test_refusal``).

The indication editor and the package import both read these rules. No sentence here repeats a
variant: a refusal names it by its number.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..schemas.causal_variants import CarrierTest, CausalVariant
from .assembly_lengths import chromosome_lengths
from .data_scope import chromosome_aliases


def misplaced_variant(
    variants: Sequence[CausalVariant], region: Mapping[str, Any] | None, assembly_name: str | None
) -> str | None:
    """Why the indication cannot take these variants, or None: one is on another chromosome than its
    ``region`` of interest (the record ``roi_gene_lookup.resolve_roi`` gives; None: the indication has
    none, so it tells no chromosome), one lies beyond the end of its chromosome, or two are one."""
    lengths = chromosome_lengths(assembly_name) or {}
    for number, variant in enumerate(variants, start=1):
        if variant.chr is None or variant.pos is None:
            continue
        if region is not None and variant.chr not in chromosome_aliases(str(region["chr"]).upper()):
            return f"causal variant {number} is not on the chromosome of the region of interest"
        if variant.pos > lengths.get(variant.chr, variant.pos):
            return f"causal variant {number} lies beyond the end of its chromosome"
        if any(_allele(variant) == _allele(other) for other in variants[: number - 1]):
            return f"causal variant {number} is causal variant 1 again: name it once, carried by both parents"
    return None


def _allele(variant: CausalVariant) -> tuple[str | None, int | None, str | None, str | None]:
    return variant.chr, variant.pos, variant.ref, variant.alt


def variants_outside(variants: Sequence[CausalVariant], region: Mapping[str, Any] | None) -> list[int]:
    """The numbers of the variants with a position that do not overlap the region of interest."""
    if region is None:
        return []
    return [
        number
        for number, variant in enumerate(variants, start=1)
        if variant.pos is not None
        and variant.ref is not None
        and (variant.pos > int(region["end"]) or variant.pos + len(variant.ref) <= int(region["start"]))
    ]


def carrier_test_refusal(test: CarrierTest, carrier_status: str | None, variants: int) -> str | None:
    """Why a member cannot have this test for an indication of so many ``variants``, or None: no carrier
    status the test could have given is recorded, or it names a variant the indication does not have."""
    if carrier_status not in ("carrier", "not_carrier"):
        return "a carrier test, but no carrier status it gave"
    unknown = [number for number in test.variants if number > variants]
    return f"a test for causal variant {unknown[0]}, which the indication does not name" if unknown else None
