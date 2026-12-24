"""An SV's inheritance, read from the calls of the child and of its parents.

An SV's inheritance is that of each child the pedigree gives parents, who carries the SV. It reads
people, not samples (``FamilyPeople``, the owner's decision of 2026-12-02): samples linked as the
same individual are one person, so a child is a person the pedigree names a parent of for one of
their samples, and its mother and father are the people the pedigree names
(``FamilyPedigree.children``, ``FamilyPedigree.parent_with_role``). A person carries the SV when one
of their samples' calls has an ALT allele. What a parent without such a call shows depends on the
caller:

* **NeedlR** states the parents' calls on each SV of its query sample (``Maternal_GT``,
  ``Paternal_GT`` and their alt-read counts). A parent lacks the SV when their samples' calls all
  have no ALT allele and no read supporting it: NeedlR writes no reference call for a parent, and
  ``./.`` with 0 alt reads is its "not found". Any other call says neither. NeedlR's own
  ``Inheritance`` label often disagrees with those calls, and CoGA does not read it.
* **HiFiCNV, WisecondorX, QDNAseq, Sniffles, Spectre and a manual file** (``PARENT_CALL_SOURCES``)
  call each sample apart. A parent's own call of the same SV by the same caller
  (``StructuralVariantRecord.relative_calls``, read by ``sv_parent_evidence``) shows that the parent
  carries it, wherever the caller placed its breakpoints. A missing call shows nothing: the parent
  may carry an SV the caller missed. So these SVs are never de novo. An SV typed only ``CNV`` is not
  read: one call of it may be a loss and the other a gain.
* **Any other caller's SVs** have no inheritance: ccnv reads the maternal plasma, a mixture of two
  people, and a chrM SV has no parental copy to trace.

From what the parents show:

* ``inherited`` when both parents carry it;
* ``maternal`` when the mother carries it and the father does not, or cannot be read;
  ``paternal`` the other way round;
* ``de_novo`` when both parents lack it, and the child is heterozygous in one of their samples
  or carries a single copy there. A homozygous call both parents lack would take two independent
  events, as for a small variant, and is none;
* none otherwise.

A son has his chrX outside the PARs from his mother and his chrY from his father. There the other
parent's SV is not the one he inherited, but it rules de novo out: it points to an artefact, or to a
sample problem (the laboratory's decision of 2026-09-29, as for a small variant). So it is maternal
on X when the mother carries it, whatever the father does, and none when he alone does.

The SV list's inheritance (``annotation_extra.inheritance``), its inheritance filter, the ranking's
segregation, the report's sentence, the CNV classification's de novo suggestion (5A) and the
evidence a CNV classification freezes all read it here, and what each parent shows beside it
(``structural_parents``). The phase of a small variant's second hit (``sv_second_hit_phase``) reads who
carries the SV by the same rule (``sv_carriage``), so it never contradicts the list's inheritance.
"""

from __future__ import annotations

from typing import Iterable, Literal, Mapping, Sequence

from ..schemas.sv_parents import ParentRole, SvParentCallOut, SvParentDepthOut, SvParentOut
from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .compound_het_phase import (
    CARRIER,
    NON_CARRIER,
    UNKNOWN_CARRIAGE,
    Carriage,
    FamilyPedigree,
)
from .family_people import Person
from .family_variant_filters import is_translocation_sv_type
from .genotypes import ALT_CLASSES, HET, classify_genotype
from .sex_chromosomes import sex_chromosome
from .sv_copy_change import COPY_NUMBER_SV_TYPE, sv_kind
from .variant_prioritization import (
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
)

# The source the NeedlR reader stores its SVs under.
NEEDLR_SOURCE = "needlr"
# The callers a parent's own call of the SV is read of: the package import's copy-number callers and
# the formats of an SV upload, each under the source its SVs are stored under.
PARENT_CALL_SOURCES = frozenset({"hificnv", "wisecondorx", "qdnaseq", "sniffles", "spectre", "manual_upload"})

StructuralInheritance = Literal["de_novo", "maternal", "paternal", "inherited"]
# In the order the SV list names them.
STRUCTURAL_INHERITANCES: tuple[StructuralInheritance, ...] = (
    "de_novo",
    "maternal",
    "paternal",
    "inherited",
)
# What the inheritance filter keeps: an inheritance, or the SVs no parent is shown to have passed on.
NO_PARENT_CALL = "no_parent_call"
StructuralInheritanceFilter = Literal[StructuralInheritance, "no_parent_call"]

_PARENT_ROLES: tuple[ParentRole, ...] = ("mother", "father")
_INHERITED_FROM: dict[ParentRole, StructuralInheritance] = {"mother": "maternal", "father": "paternal"}
# The parent a son has his single copy of each sex chromosome from.
_SONS_COPY_FROM: dict[str | None, ParentRole] = {"X": "mother", "Y": "father"}
# The parents an inherited SV may have come from, by its inheritance.
_TRANSMITTING_ROLES: dict[StructuralInheritance, tuple[ParentRole, ...]] = {
    "maternal": ("mother",),
    "paternal": ("father",),
    "inherited": _PARENT_ROLES,
}
# The ranking's modes, strongest first: an SV keeps the strongest any affected child gives it.
_MODES_BY_STRENGTH = (MODE_DE_NOVO, MODE_DOMINANT, MODE_DOMINANT_INCOMPLETE_PENETRANCE)


def _carries(call: StructuralVariantCall) -> bool:
    return classify_genotype(call.gt) in ALT_CLASSES


def carrying_children(record: StructuralVariantRecord, pedigree: FamilyPedigree) -> list[Person]:
    """The children the pedigree gives a parent whose own calls in ``record``'s row carry the SV."""
    carriers = {call.sample for call in record.calls if _carries(call)}
    return [child for child in pedigree.children if not carriers.isdisjoint(child)] if carriers else []


def parent_samples(pedigree: FamilyPedigree, children: Iterable[Person]) -> dict[str, ParentRole]:
    """The samples of the mothers, then of the fathers, of ``children``, each with its role."""
    named = list(children)
    return {
        sample: role
        for role in _PARENT_ROLES
        for child in named
        for sample in pedigree.parent_with_role(child, role) or ()
    }


def reads_parent_calls(record: StructuralVariantRecord) -> bool:
    """Whether a parent's own call of ``record`` by its caller, or another relative's, shows that they
    carry it: an SV of ``PARENT_CALL_SOURCES`` whose type says what it is."""
    return record.source in PARENT_CALL_SOURCES and sv_kind(record.sv_type) != COPY_NUMBER_SV_TYPE


def sv_carriage(record: StructuralVariantRecord, person: Person | None) -> Carriage:
    """Whether ``person`` carries the SV, lacks it (in NeedlR's calls alone) or cannot be read: a
    parent the pedigree does not name, or a person without a call, cannot."""
    samples = person or ()
    calls = [call for call in record.calls if call.sample in samples]
    if any(map(_carries, calls)) or any(call.sample in samples for call in record.relative_calls):
        return CARRIER
    not_found = record.source == NEEDLR_SOURCE and calls and all(call.read_support == 0 for call in calls)
    return NON_CARRIER if not_found else UNKNOWN_CARRIAGE


def _child_inheritance(
    parents: Mapping[ParentRole, Carriage], *, one_copy: bool, sons_copy_from: ParentRole | None
) -> StructuralInheritance | None:
    """The inheritance of a child who carries the SV, from its parents' carriage. ``one_copy`` when
    the child is heterozygous or carries a single copy there; ``sons_copy_from`` the parent a son has
    that single copy from, None where the child has a copy from each parent."""
    carriers = [role for role in _PARENT_ROLES if parents[role] == CARRIER]
    if sons_copy_from in carriers:
        return _INHERITED_FROM[sons_copy_from]
    if carriers and sons_copy_from is not None:
        return None
    if carriers:
        return "inherited" if len(carriers) == len(_PARENT_ROLES) else _INHERITED_FROM[carriers[0]]
    if one_copy and all(carriage == NON_CARRIER for carriage in parents.values()):
        return "de_novo"
    return None


def structural_inheritance_by_child(
    record: StructuralVariantRecord, pedigree: FamilyPedigree
) -> dict[Person, StructuralInheritance]:
    """The inheritance of ``record`` in each child that carries it and has one, by child: the
    person, as their samples."""
    if record.source != NEEDLR_SOURCE and not reads_parent_calls(record):
        return {}
    single_copy = pedigree.single_copy_samples([(record.chr, record.start), (record.chr, record.end)])
    heterozygous = {call.sample for call in record.calls if classify_genotype(call.gt) == HET}
    by_child: dict[Person, StructuralInheritance] = {}
    for child in carrying_children(record, pedigree):
        single = not single_copy.isdisjoint(child)
        inheritance = _child_inheritance(
            {role: sv_carriage(record, pedigree.parent_with_role(child, role)) for role in _PARENT_ROLES},
            one_copy=single or not heterozygous.isdisjoint(child),
            sons_copy_from=_SONS_COPY_FROM[sex_chromosome(record.chr)] if single else None,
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


def inheritance_filter_keeps(
    record: StructuralVariantRecord, pedigree: FamilyPedigree, wanted: StructuralInheritanceFilter
) -> bool:
    """Whether the inheritance filter keeps ``record``: an SV with the inheritance ``wanted`` in a
    child or, for ``no_parent_call``, one a child carries that no parent is shown to have passed on
    to them, de novo or not known. So every SV of a child with a parent in the family is in one of
    the two halves, whatever its caller."""
    by_child = structural_inheritance_by_child(record, pedigree)
    if wanted == NO_PARENT_CALL:
        return any(by_child.get(child, "de_novo") == "de_novo" for child in carrying_children(record, pedigree))
    return wanted in by_child.values()


def structural_segregation_modes(record: StructuralVariantRecord, pedigree: FamilyPedigree) -> list[str]:
    """The ranking's segregation mode of ``record``: the strongest its inheritance gives it in
    an affected child (``pedigree.people.affected``), or none.

    De novo is the strong de novo mode. An inherited SV supports a dominant model when a
    parent it may have come from is affected, and fits dominant with incomplete penetrance,
    the weaker mode, when none is: the rules the small-variant matcher applies, an unaffected
    carrier leaving the dominant pattern for the incomplete-penetrance one. Only NeedlR's SVs get
    that weaker mode: another caller's SV is never de novo, so a CNV an unaffected parent carries
    would rank above one that may be. Its inheritance in an unaffected child does not count.
    """
    affected = pedigree.people.affected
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
        if any(parent in affected for parent in transmitting):
            modes.add(MODE_DOMINANT)
        elif record.source == NEEDLR_SOURCE:
            modes.add(MODE_DOMINANT_INCOMPLETE_PENETRANCE)
    return [mode for mode in _MODES_BY_STRENGTH if mode in modes][:1]


def _overlap_percent(record: StructuralVariantRecord, start: int, end: int) -> int | None:
    """How much of the longer of the two spans they share, rounded down; None for an insertion or a
    breakend, which a breakpoint places."""
    if sv_kind(record.sv_type) == "INS" or is_translocation_sv_type(sv_kind(record.sv_type)):
        return None
    (first, last), (other_first, other_last) = sorted((record.start, record.end)), sorted((start, end))
    shared = min(last, other_last) - max(first, other_first) + 1
    return 100 * max(shared, 0) // max(last - first + 1, other_last - other_first + 1)


def _parent_call(record: StructuralVariantRecord, sample: str) -> SvParentCallOut | None:
    """The call of ``record`` a parent's ``sample`` has: the one in its own row, else the closest of
    those under another ID."""
    if any(call.sample == sample and _carries(call) for call in record.calls):
        places = [(record.variant_id, record.start, record.end)]
    else:
        places = [(call.variant_id, call.start, call.end) for call in record.relative_calls if call.sample == sample]
    calls = [
        SvParentCallOut(variant_id=variant_id, start=start, end=end, overlap_percent=_overlap_percent(record, start, end))
        for variant_id, start, end in places
    ]
    return min(
        calls,
        key=lambda call: (-(call.overlap_percent or 0), abs(call.start - record.start), call.variant_id),
        default=None,
    )


def structural_parents(record: StructuralVariantRecord, pedigree: FamilyPedigree) -> list[SvParentOut]:
    """What each parent of a child who carries ``record`` shows of it, a sample each, the mothers
    first: their caller's own call, and their depth over it where it was read
    (``StructuralVariantRecord.parent_depths``). Empty for an SV whose parents' own calls are not
    read (``reads_parent_calls``)."""
    if not reads_parent_calls(record):
        return []
    parents: list[SvParentOut] = []
    for sample, role in parent_samples(pedigree, carrying_children(record, pedigree)).items():
        depth = record.parent_depths.get(sample)
        parents.append(
            SvParentOut(
                role=role,
                sample=sample,
                call=_parent_call(record, sample),
                depth=None if depth is None else SvParentDepthOut(log2=depth.log2, bins=depth.bins),
            )
        )
    return parents


def _call_text(chrom: str, call: SvParentCallOut | None) -> str:
    if call is None:
        return "no matching call"
    return f"{chrom}:{call.start}-{call.end}" + (
        "" if call.overlap_percent is None else f" ({call.overlap_percent}% overlap)"
    )


def parents_text(chrom: str, parents: Sequence[SvParentOut]) -> str:
    """What the parents of an SV on ``chrom`` show of it (``structural_parents``), as the export
    writes it: the call of each, or that they have none, as a call of the mother alone does not show
    that the father lacks the SV; without a call in any, that this shows nothing, with their depth."""
    if not parents or any(parent.call for parent in parents):
        return "; ".join(f"{parent.role} {parent.sample}: {_call_text(chrom, parent.call)}" for parent in parents)
    roles = {parent.role for parent in parents}
    depths = [
        f"{parent.role} {parent.sample} "
        + ("not measured" if parent.depth.log2 is None else f"{parent.depth.log2:+.2f} ({parent.depth.bins} bins)")
        for parent in parents
        if parent.depth
    ]
    return (
        f"No matching call in the {'parents' if len(roles) > 1 else parents[0].role}."
        " This does not show it is de novo."
        + (f" Depth (log2): {', '.join(depths)}" if depths else "")
    )
