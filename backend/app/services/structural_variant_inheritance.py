"""An SV's inheritance, read from the calls the SV list shows: the child's and its parents'.

NeedlR writes, on each SV of its query sample, an ``Inheritance`` label (de novo, maternal,
paternal, inherited) beside the parents' calls (``Maternal_GT``, ``Paternal_GT`` and their
alt-read counts). The label often disagrees with those calls: an SV labelled de novo that a
parent carries, or that the query sample has no call for. CoGA does not read the label. It
reads the inheritance of each child the pedigree gives parents, whose call carries the SV,
from its mother's and its father's calls, as the genotype table shows them:

* a parent with an ALT call carries the SV;
* a parent whose call has no ALT allele and no read supporting the SV lacks it: NeedlR
  writes no reference call for a parent, and ``./.`` with 0 alt reads is its "not found";
* any other call, or none, says neither.

From those:

* ``inherited`` when both parents carry it;
* ``maternal`` when the mother carries it and the father does not, or cannot be read;
  ``paternal`` the other way round;
* ``de_novo`` when both parents lack it, and the child is heterozygous or carries a single
  copy there (a male on chrX or chrY outside the PARs). A homozygous call both parents
  lack would take two independent events, as for a small variant, and is none;
* none otherwise.

Only NeedlR's SVs are read so: another caller's no-call does not mean "not found", and an
SV of another caller has no inheritance. The SV list's inheritance
(``annotation_extra.inheritance``), its inheritance filter, the ranking's segregation, the
report's sentence, the CNV classification's 5B and 5F suggestions and the evidence a CNV
classification freezes all read it here.
"""

from __future__ import annotations

from typing import Collection, Literal

from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .compound_het_phase import (
    CARRIER,
    NON_CARRIER,
    UNKNOWN_CARRIAGE,
    Carriage,
    FamilyPedigree,
)
from .genotypes import ALT_CLASSES, HET, classify_genotype
from .variant_prioritization import (
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
)

# The source the NeedlR reader stores its SVs under.
NEEDLR_SOURCE = "needlr"

StructuralInheritance = Literal["de_novo", "maternal", "paternal", "inherited"]
# In the order the SV list names them.
STRUCTURAL_INHERITANCES: tuple[StructuralInheritance, ...] = (
    "de_novo",
    "maternal",
    "paternal",
    "inherited",
)

# The parents an inherited SV may have come from, by its inheritance.
_TRANSMITTING_ROLES: dict[StructuralInheritance, tuple[str, ...]] = {
    "maternal": ("mother",),
    "paternal": ("father",),
    "inherited": ("mother", "father"),
}
# The ranking's modes, strongest first: an SV keeps the strongest any affected child gives it.
_MODES_BY_STRENGTH = (MODE_DE_NOVO, MODE_DOMINANT, MODE_DOMINANT_INCOMPLETE_PENETRANCE)


def _carriage(call: StructuralVariantCall | None) -> Carriage:
    """Whether a NeedlR call carries the SV, lacks it (no ALT allele, no supporting read), or
    cannot say."""
    if call is None:
        return UNKNOWN_CARRIAGE
    if classify_genotype(call.gt) in ALT_CLASSES:
        return CARRIER
    if call.read_support == 0:
        return NON_CARRIER
    return UNKNOWN_CARRIAGE


def _child_inheritance(
    child_call: StructuralVariantCall,
    mother: Carriage,
    father: Carriage,
    *,
    single_copy: bool,
) -> StructuralInheritance | None:
    if mother == CARRIER and father == CARRIER:
        return "inherited"
    if mother == CARRIER:
        return "maternal"
    if father == CARRIER:
        return "paternal"
    if (
        mother == NON_CARRIER
        and father == NON_CARRIER
        and (single_copy or classify_genotype(child_call.gt) == HET)
    ):
        return "de_novo"
    return None


def structural_inheritance_by_child(
    record: StructuralVariantRecord, pedigree: FamilyPedigree
) -> dict[str, StructuralInheritance]:
    """The inheritance of ``record`` in each child that carries it and has one, by child."""
    if record.source != NEEDLR_SOURCE:
        return {}
    calls = {call.sample: call for call in record.calls}
    single_copy = pedigree.single_copy_samples([(record.chr, record.start)])
    by_child: dict[str, StructuralInheritance] = {}
    for child in pedigree.parents_of:
        child_call = calls.get(child)
        if child_call is None or _carriage(child_call) != CARRIER:
            continue
        mother = pedigree.parent_with_role(child, "mother")
        father = pedigree.parent_with_role(child, "father")
        inheritance = _child_inheritance(
            child_call,
            _carriage(calls.get(mother)) if mother else UNKNOWN_CARRIAGE,
            _carriage(calls.get(father)) if father else UNKNOWN_CARRIAGE,
            single_copy=child in single_copy,
        )
        if inheritance is not None:
            by_child[child] = inheritance
    return by_child


def structural_inheritance_text(
    record: StructuralVariantRecord, pedigree: FamilyPedigree
) -> str | None:
    """The inheritances of ``record`` in its children, comma-joined in the list's order: the
    value the SV list shows and a CNV classification freezes."""
    found = set(structural_inheritance_by_child(record, pedigree).values())
    return ", ".join(value for value in STRUCTURAL_INHERITANCES if value in found) or None


def structural_segregation_modes(
    record: StructuralVariantRecord,
    pedigree: FamilyPedigree,
    affected: Collection[str],
) -> list[str]:
    """The ranking's segregation mode of ``record``: the strongest its inheritance gives it in
    an affected child, or none.

    De novo is the strong de novo mode. An inherited SV supports a dominant model when a
    parent it may have come from is affected, and fits dominant with incomplete penetrance,
    the weaker mode, when none is: the rules the small-variant matcher applies, an unaffected
    carrier leaving the dominant pattern for the incomplete-penetrance one. Its inheritance in
    an unaffected child does not count.
    """
    modes: set[str] = set()
    for child, inheritance in structural_inheritance_by_child(record, pedigree).items():
        if child not in affected:
            continue
        if inheritance == "de_novo":
            modes.add(MODE_DE_NOVO)
            continue
        transmitting = (
            pedigree.parent_with_role(child, role) for role in _TRANSMITTING_ROLES[inheritance]
        )
        modes.add(
            MODE_DOMINANT
            if any(parent in affected for parent in transmitting)
            else MODE_DOMINANT_INCOMPLETE_PENETRANCE
        )
    return [mode for mode in _MODES_BY_STRENGTH if mode in modes][:1]
