"""The tissue a sample's DNA was taken from: one of a fixed list, always optional.

A person may be sampled more than once (blood, then a muscle and a liver biopsy, for a
mitochondrial disorder): each DNA is a member of its own, linked to the others as the same
individual, and its tissue tells the samples apart wherever one is named. The list is CoGA's,
the same in the package file (``coga_package``), the family's members (``samples.tissue``,
whose CHECK constraint names the same values) and the pages; a value it lacks is refused, and
the list grows with a release (the owner's decision of 2026-12-02).
"""

from __future__ import annotations

from typing import Final, Literal, cast, get_args

Tissue = Literal[
    "blood",
    "cord_blood",
    "saliva",
    "buccal_swab",
    "hair_follicles",
    "urine",
    "skin_fibroblasts",
    "muscle",
    "liver",
    "heart",
    "kidney",
    "brain",
    "amniotic_fluid",
    "chorionic_villi",
    "placenta",
    "fetal_tissue",
    "trophectoderm",
]

TISSUES: Final[tuple[str, ...]] = get_args(Tissue)


def known_tissue(value: object) -> Tissue | None:
    """``value`` as a tissue of the list, or None when it is none (not given, or not one)."""
    return cast(Tissue, value) if isinstance(value, str) and value in TISSUES else None
