"""Which parent each repeat allele of a child fits, by its length (REQ-DIAG-016).

A child has one allele from each parent. So of its two alleles at a repeat locus one must fit the
mother and the other the father, and where only one parent can be compared, one must fit that parent.
What fits is read here of the calls the family table classified, at every locus of the catalogue, for
each sample of a child the pedigree names a parent of (``FamilyPedigree``: people, not samples, so a
parent sampled twice is one parent with the alleles of both samples). It answers two questions:

* where an expanded allele comes from (``RepeatExpansionAlleleOut.parents``);
* whether the child's repeat file is of this child (``RepeatExpansionSampleCallOut.parental_fit``,
  counted over the loci on the repeat page). Short, common alleles fit two unrelated people by
  chance, so a good fit proves nothing.

It compares lengths in bases, not counts: an interruption changes the count and not the length.
What an allele of a parent says of a child's, closest first:

* ``fits``: within the tolerance (``TOLERANCE_UNITS``), and both abnormal or neither;
* ``changed``: both are abnormal and differ more, as such an allele grows or shrinks when it is
  passed on; or they are within the tolerance on either side of a cut-off, as a parent's 26 and a
  child's 27. An allele is abnormal from the grey zone on, or when it is as long as a pathogenic
  one (``pathogenic_length``: RFC1's ACAGG expansion counts 0 of the motif CoGA counts). Its length
  says nothing where the reference allele is that long: RAI1's 9 pathogenic TTTCA repeats are an
  insertion in some 100 bases of TTTTA, and MIR7-2 is pathogenic by contraction.
* ``one_length``: neither, but the parent's calls show a single length. The parent then looks like
  someone with two equal alleles, but may have one that was not read, often a long one. CoGA
  abstains: the fit is ``not_told``. The same holds of a child whose call shows a single length that
  only one parent has.

An allele none of these explains is in neither parent. That is never "de novo": a parent's allele
that was not read, a new change and a sample mix-up all look so.

On chrX outside the pseudo-autosomal regions a son has his one allele from his mother, and a father
has one to pass on to a daughter. Not compared, and so without a reading: a child of unknown sex on
chrX, a man with two different alleles there, a call without a length, a parent without a call, and
a parent whose file read the locus over another region than the child's.

The reading changes no status and asks nothing at sign-out. The signed record freezes it with the
call.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from itertools import permutations
from typing import Literal

from ..schemas.sv_parents import ParentRole
from ..schemas.tracks import (
    RepeatAlleleMatch,
    RepeatAlleleParentOut,
    RepeatExpansionAlleleOut,
    RepeatExpansionRowOut,
    RepeatExpansionSampleCallOut,
    RepeatParentalFitOut,
)
from .compound_het_phase import FamilyPedigree
from .repeat_expansion_classifier import pathogenic_length
from .sex_chromosomes import hemizygous_chromosome

# How far a child's allele may differ from a parent's and still be the same allele, in repeat units of
# the locus's motif. Provisional: QA confirms it on the laboratory's own trios (CLIN-90).
TOLERANCE_UNITS = 1

# Where a call was read: the first and the last base of the locus in the member's file.
Region = tuple[int, int]

_ABNORMAL_STATUSES = frozenset({"intermediate", "premutation", "pathogenic"})
# The copies of chrX outside the pseudo-autosomal regions, by the recorded sex.
_COPIES_OF_X = {"male": 1, "female": 2}
# How much an explanation assumes: the one that assumes least is read.
_ASSUMES: dict[RepeatAlleleMatch, int] = {"fits": 0, "not_compared": 0, "changed": 1, "one_length": 2}


@dataclass(frozen=True, slots=True)
class _Alleles:
    """The alleles read of a person at a locus, by length, and whether each of their calls shows
    fewer lengths than the person has copies, so that an allele may not have been read."""

    by_length: Mapping[int, RepeatExpansionAlleleOut]
    one_length: bool


def _alleles(calls: Iterable[RepeatExpansionSampleCallOut], copies: int) -> _Alleles | None:
    """The alleles of a person with ``copies`` of the locus; None without a length, and for a call
    with more lengths than that."""
    read = [
        {allele.bp_length: allele for allele in call.alleles if allele.bp_length is not None} for call in calls
    ]
    by_length = {length: allele for call in read for length, allele in call.items()}
    if not by_length or any(len(call) > copies for call in read):
        return None
    return _Alleles(by_length, one_length=all(len(call) < copies for call in read))


@dataclass(frozen=True, slots=True)
class _Locus:
    """How alleles are compared at a locus, in bases."""

    tolerance: int
    # The length from which an allele is as long as a pathogenic one; None where that says nothing.
    long_from: int | None

    def abnormal(self, length: int, allele: RepeatExpansionAlleleOut) -> bool:
        as_long = self.long_from is not None and length >= self.long_from
        return allele.status in _ABNORMAL_STATUSES or as_long

    def match(
        self, role: ParentRole, length: int, allele: RepeatExpansionAlleleOut, parent: _Alleles | None
    ) -> RepeatAlleleParentOut | None:
        """How the parent explains a child's ``allele``: by the closest of the parent's alleles among
        those that assume least. None when nothing of the parent does."""
        if parent is None:
            return RepeatAlleleParentOut(role=role, match="not_compared", repeat_count=None, bp_length=None)
        abnormal = self.abnormal(length, allele)
        found: list[tuple[int, int, int, RepeatAlleleMatch]] = []
        for other_length, other in parent.by_length.items():
            distance = abs(length - other_length)
            alike = self.abnormal(other_length, other) == abnormal
            match: RepeatAlleleMatch
            if distance <= self.tolerance:
                match = "fits" if alike else "changed"
            elif alike and abnormal:
                match = "changed"
            elif parent.one_length:
                match = "one_length"
            else:
                continue
            found.append((_ASSUMES[match], distance, other_length, match))
        if not found:
            return None
        _assumes, _distance, parent_length, match = min(found)
        return RepeatAlleleParentOut(
            role=role,
            match=match,
            repeat_count=parent.by_length[parent_length].repeat_count,
            bp_length=parent_length,
        )


def _locus(row: RepeatExpansionRowOut, motif: str) -> _Locus:
    long_from = pathogenic_length(row.pathogenic_min, motif)
    if long_from is not None and row.end - row.start >= long_from:
        long_from = None  # The reference allele is that long.
    return _Locus(tolerance=TOLERANCE_UNITS * len(motif), long_from=long_from)


# The parents each allele of a child may be from, by its length.
AlleleParents = Mapping[int, list[RepeatAlleleParentOut]]


def _compare(
    locus: _Locus, child: _Alleles, parents: Mapping[ParentRole, _Alleles | None]
) -> tuple[Literal["fits", "does_not_fit", "not_told"], AlleleParents]:
    """The child's alleles laid at the parents, one at each, in every way that explains them; read
    from the ways that assume least."""
    matches = {
        (length, role): locus.match(role, length, allele, parent)
        for length, allele in child.by_length.items()
        for role, parent in parents.items()
    }
    lengths = list(child.by_length)
    # A call with one length: the same allele from each parent, or a second one that was not read.
    orders: Iterable[Sequence[int]] = permutations(lengths) if len(lengths) > 1 else [lengths * len(parents)]
    ways: list[tuple[int, list[tuple[int, ParentRole]]]] = []
    for order in orders:
        way = list(zip(order, parents, strict=True))
        assumed = [_ASSUMES[match.match] for laid in way if (match := matches[laid])]
        if len(assumed) == len(way):
            ways.append((max(assumed), way))
        elif assumed and child.one_length:
            ways.append((_ASSUMES["one_length"], way))

    def parents_of(length: int, laid: Iterable[tuple[int, ParentRole]]) -> list[RepeatAlleleParentOut]:
        return [match for role in parents if (length, role) in laid and (match := matches[length, role])]

    if not ways:
        # An allele in no parent, or none in one of them: what each allele is in still stands.
        found = {laid for laid, match in matches.items() if match and match.match != "not_compared"}
        return "does_not_fit", {length: parents_of(length, found) for length in lengths}
    least = min(assumed for assumed, _way in ways)

    def may_be_the_compared_parents(way: list[tuple[int, ParentRole]]) -> bool:
        """Beside a parent who is not compared, an abnormal allele may still be the other parent's,
        whose allele changed length or was not read."""
        return None in parents.values() and any(
            parents[role] is not None and locus.abnormal(length, child.by_length[length]) for length, role in way
        )

    kept = {laid for assumed, way in ways if assumed == least or may_be_the_compared_parents(way) for laid in way}
    result: Literal["fits", "not_told"] = "not_told" if least == _ASSUMES["one_length"] else "fits"
    return result, {length: parents_of(length, kept) for length in lengths}


def read_parental_alleles(
    rows: Iterable[RepeatExpansionRowOut],
    pedigree: FamilyPedigree,
    regions: Mapping[tuple[str, str], Region],
) -> None:
    """Set, on the calls in ``rows`` of each child of ``pedigree``, whether its alleles fit the
    parents' and which parent each may be from. ``regions``: where each member's file read each
    locus, by locus ID and sample. A locus outside the catalogue has no cut-off and is left out."""
    for row in rows:
        if row.strchive_id is None or not row.motif:
            continue
        locus = _locus(row, row.motif)
        single_x = hemizygous_chromosome(pedigree.assembly_name, row.chr, row.start) == "X"
        for person in pedigree.children:
            for call in [row.calls[sample] for sample in person if sample in row.calls]:
                copies = _COPIES_OF_X.get(call.sex or "") if single_x else 2
                child = _alleles([call], copies) if copies else None
                if child is None:
                    continue
                roles: tuple[ParentRole, ...] = ("mother",) if copies == 1 else ("mother", "father")
                region = regions[row.locus_id, call.sample]
                parents = {
                    role: _alleles(
                        [
                            row.calls[sample]
                            for sample in pedigree.parent_with_role(person, role) or ()
                            if sample in row.calls and regions[row.locus_id, sample] == region
                        ],
                        1 if single_x and role == "father" else 2,
                    )
                    for role in roles
                }
                compared = [role for role in roles if parents[role] is not None]
                if not compared:
                    continue
                result, allele_parents = _compare(locus, child, parents)
                call.parental_fit = RepeatParentalFitOut(compared_with=compared, result=result)
                for allele in call.alleles:
                    if allele.bp_length is not None:
                        allele.parents = allele_parents[allele.bp_length]
