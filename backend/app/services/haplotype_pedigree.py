"""Pedigree graph, nuclear core identification, and founder shade extraction for haplotype lineage colouring."""

from __future__ import annotations

import logging
import re
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any, Callable, Collection, Iterable, Literal, Mapping, TypedDict

from .genotypes import one_copy_alleles, phased_haplotype_alleles
from .pgt_haplotype_blocks import normalize_sex
from .same_individual import person_of, same_individual_pairs

logger = logging.getLogger(__name__)

_RELATED = re.compile(r"(?<![\w-])(consanguin|related)", re.IGNORECASE)
_DENIED = re.compile(r"\b(no|non|not|none|denied|excluded)\b", re.IGNORECASE)

ParentSide = Literal["paternal", "maternal"]
ParentRole = Literal["father", "mother"]
# On which chromosomes a homolog of a relative two people share may have come down to both.
SharedAncestry = Literal["any", "autosomes"]
_OTHER_SIDE: Mapping[ParentSide, ParentSide] = {"paternal": "maternal", "maternal": "paternal"}

# Lineage tags written onto each haplotype lane. The frontend maps:
#   paternal -> blue palette (shade by hap value 0/1)
#   maternal -> green palette (shade by hap value 0/1)
#   untransmitted / unknown -> grey: a lane that holds none of the parents' homologs, and one
#   nothing tells of, which may hold either of a parent's
PATERNAL = "paternal"
MATERNAL = "maternal"
UNTRANSMITTED = "untransmitted"
UNKNOWN = "unknown"

# A parent and child share one whole haplotype, so on the side that did NOT
# recombine to connect them, one homolog is present in the other individual at
# essentially every informative site (consistency ~1.0) while the unshared homolog
# is only there by chance (~0.5). We confirm the relationship — and which homolog
# is shared — from that clearly-resolved side. Crucially this stays true even when
# the OTHER side recombined mid-chromosome (its homologs then split ~50/50); the
# per-block pin segmentation handles that side. Demanding a single genome-stable
# pair instead would wrongly drop a relative on chromosomes where their shared
# homolog crosses over.
MIN_SHARED_CONSISTENCY = 0.90
# Need at least this many informative (distinguishing) sites to trust a match.
MIN_INFORMATIVE_SITES = 10
# The chosen shared homolog must out-score its sibling homolog by at least this
# margin. On het-rich imputed data a biallelic double-het site carries no
# transmission direction, so both homologs can score high by chance; a true
# parent-child share is asymmetric (one homolog ~1.0, the other ~0.5). Demanding
# a clear margin rejects unrelated / mislabelled pairs that score symmetrically
# high (the false-confirm failure mode), the way PLINK/Haplarithmisis restrict to
# informative sites and look for a directional signal.
MIN_HOMOLOG_MARGIN = 0.30
# A handful of informative sites smeared over a huge span carry no real linkage
# signal. Require at least this many informative (opposite-zygosity) sites per
# megabase of the matched span before trusting the share — a per-Mb density floor.
MIN_INFORMATIVE_PER_MB = 0.5

# Recombination smoothing. A relative's shared homolog (or the anchor's, for a
# downstream relative) switches at meiotic crossovers; isolated single-site
# disagreements are imputation/phasing noise, not crossovers. A switch is only
# committed once a run of contradicting pins is both long enough and wide enough,
# matching the segregation-block builder in variant_upload_service so the
# recombination boundaries line up with the children's tracks.
LINEAGE_SWITCH_MIN_MARKERS = 50
LINEAGE_SWITCH_MIN_SPAN = 500_000


# The diploid IBD logic here assumes two homologs at every site, as on the autosomes
# (``is_autosome``), in the PARs and between two members with two X's; chrX is read one
# stretch at a time (``_lineage_stretches``), and chrY and chrM not at all, so relatives on
# them are left grey rather than mis-coloured.


def _normalize_role(role: str | None) -> str:
    return str(role or "").strip().lower()


def _allele_int(allele: str) -> int | None:
    return int(allele) if allele.isdigit() else None


def _one_copy_alleles(gt: str | None) -> tuple[int, int] | None:
    """A man's call where he has one X, as the integer pair the matching reads
    (``genotypes.one_copy_alleles``)."""
    alleles = one_copy_alleles(gt)
    return None if alleles is None else (int(alleles[0]), int(alleles[0]))


def _phased_alleles(gt: str | None) -> tuple[int, int] | None:
    """Parse a phased ``a|b`` genotype into integer alleles, or ``None`` if it is
    unphased / missing / multi-allelic-with-dots."""
    alleles = phased_haplotype_alleles(gt)
    if alleles is None or not all(allele.isdigit() for allele in alleles):
        return None
    return int(alleles[0]), int(alleles[1])


@dataclass(slots=True)
class Pedigree:
    """Minimal pedigree graph derived from family member + relationship rows."""

    roles: dict[str, str]
    # child sample name -> {"father": name, "mother": name} (parents by role_a)
    parents_of: dict[str, dict[str, str]]
    # parent sample name -> set of child sample names
    children_of: dict[str, set[str]]
    # sample name -> the members it is related to by an unknown degree (``relative`` edges)
    relatives_of: dict[str, set[str]] = field(default_factory=dict)
    # sample name -> the person it is (``same_individual.person_of``): two samples of one person
    # linked as the same individual name one person; a sample no link names is its own.
    person: dict[str, str] = field(default_factory=dict)
    # The members whose recorded sex is male, and those whose is female.
    men: frozenset[str] = frozenset()
    women: frozenset[str] = frozenset()
    # The two partners of each couple whose context marks them as related (``marks_related``).
    consanguineous: frozenset[frozenset[str]] = frozenset()

    def parents(self, name: str) -> set[str]:
        return set(self.parents_of.get(name, {}).values())

    def parent_role(self, name: str) -> ParentRole | None:
        """Whether a parent-child link names the person ``name`` is a sample of as the father or as the mother,
        whatever the member's own role. One without a recorded sex whose link says ``parent`` alone is the other
        of the two than the child's other parent is named. None where no link tells it, or where two differ."""
        samples = self.samples_of(name)
        links = [parents for parents in self.parents_of.values() if not samples.isdisjoint(parents.values())]
        others: dict[ParentRole, ParentRole] = {"father": "mother", "mother": "father"}
        told = {role for role in others if any(parents.get(role) in samples for parents in links)}
        if samples.isdisjoint(self.men | self.women):
            told |= {
                role
                for role, other in others.items()
                if any(other in parents and parents.get("parent") in samples for parents in links)
            }
        return told.pop() if len(told) == 1 else None

    def neighbors(self, name: str) -> set[str]:
        """Every sample of the parents and the children of the person ``name`` is a sample of:
        the members reachable by a single parent-child edge, whichever samples it names."""
        return self.parents_of_person(name) | self.children_of_person(name)

    def relatives(self, name: str) -> set[str]:
        """Every sample of the members the person ``name`` is a sample of is related to by an unknown
        degree, whichever samples the links name."""
        return {
            sample
            for one in self.samples_of(name)
            for other in self.relatives_of.get(one, set())
            for sample in self.samples_of(other)
        }

    def samples_of(self, name: str) -> set[str]:
        """Every sample of the person ``name`` is a sample of."""
        person = self.person.get(name, name)
        return {name} | {sample for sample, other in self.person.items() if other == person}

    def people(self, samples: Iterable[str]) -> set[str]:
        """The people ``samples`` are of."""
        return {self.person.get(sample, sample) for sample in samples}

    def parents_of_person(self, name: str) -> set[str]:
        """Every sample of the parents of the person ``name`` is a sample of, whichever samples of
        the parent and of the child the parent-child links name."""
        return {
            sample
            for child in self.samples_of(name)
            for parent in self.parents(child)
            for sample in self.samples_of(parent)
        }

    def line_of(self, names: Iterable[str], one_copy: AbstractSet[str]) -> set[str]:
        """``names`` and every sample of their parents, grandparents and so on whose homolog can have
        come down to them. A man of ``one_copy`` (one X) has none of his father's."""
        return _reached(
            names,
            lambda name: self.parents_of_person(name) - (one_copy if name in one_copy else frozenset()),
        )

    def kin_of(self, line: Iterable[str]) -> set[str]:
        """``line`` and every sample of the children, grandchildren and so on of its members."""
        return _reached(line, self.children_of_person)

    def children_of_person(self, name: str) -> set[str]:
        """Every sample of the children of the person ``name`` is a sample of, whichever samples
        of the parent and of the child the parent-child links name."""
        return {
            sample
            for parent in self.samples_of(name)
            for child in self.children_of.get(parent, set())
            for sample in self.samples_of(child)
        }

    def with_full_siblings(self, line: Iterable[str]) -> set[str]:
        """``line`` and every sample of those who may be a full sibling of one of it: with a recorded parent
        in common, and not two different others."""
        found = set(line)
        for name in list(found):
            parents = self.parents_of_person(name)
            found |= {
                sibling
                for parent in parents
                for sibling in self.children_of_person(parent)
                if len(self.people(parents | self.parents_of_person(sibling))) < 3
            }
        return found

    def children_of_couple(self, *parents: str) -> set[str]:
        """Every sample of the children all of ``parents`` have together (:meth:`children_of_person`):
        a couple's, or those of the one known parent of a donor family."""
        return set.intersection(*(self.children_of_person(parent) for parent in parents))


def _reached(names: Iterable[str], step: Callable[[str], set[str]]) -> set[str]:
    """``names`` and all that ``step`` leads to from them, taken again and again."""
    found = set(names)
    frontier = list(found)
    while frontier:
        new = step(frontier.pop()) - found
        found |= new
        frontier.extend(new)
    return found


def marks_related(context: object) -> bool:
    """Whether a couple's context marks the two as related ("consanguineous", "related, first cousins")
    in a clause that does not deny it ("unrelated", "no known consanguinity"). The drawn pedigree gives
    the same couples a double line (``marksRelated`` in ``frontend/src/lib/coupleContext.ts``)."""
    return any(
        _RELATED.search(clause) and not _DENIED.search(clause) for clause in re.split("[,;.]", str(context or ""))
    )


def build_pedigree(
    sample_rows: Iterable[dict[str, Any]],
    relationship_rows: Iterable[dict[str, Any]],
) -> Pedigree:
    relationship_rows = list(relationship_rows)
    roles: dict[str, str] = {}
    by_sex: dict[str, set[str]] = {"male": set(), "female": set(), "unknown": set()}
    for row in sample_rows:
        name = str(row.get("sample_id") or "")
        if name:
            roles[name] = _normalize_role(row.get("role"))
            by_sex[normalize_sex(row.get("sex"))].add(name)
    parents_of: dict[str, dict[str, str]] = {}
    children_of: dict[str, set[str]] = {}
    relatives_of: dict[str, set[str]] = {}
    for rel in relationship_rows:
        if str(rel.get("relationship_type")) == "relative":
            one, other = str(rel.get("sample_id_a") or ""), str(rel.get("sample_id_b") or "")
            if one and other and one != other:
                relatives_of.setdefault(one, set()).add(other)
                relatives_of.setdefault(other, set()).add(one)
            continue
        if str(rel.get("relationship_type")) != "parent_child":
            continue
        parent = str(rel.get("sample_id_a") or "")
        child = str(rel.get("sample_id_b") or "")
        if not parent or not child or parent == child:
            continue
        role_a = _normalize_role(rel.get("role_a"))
        side = "father" if role_a == "father" else "mother" if role_a == "mother" else role_a or "parent"
        parents_of.setdefault(child, {})[side] = parent
        children_of.setdefault(parent, set()).add(child)
    return Pedigree(
        roles=roles,
        parents_of=parents_of,
        children_of=children_of,
        relatives_of=relatives_of,
        person=person_of(same_individual_pairs(relationship_rows)),
        men=frozenset(by_sex["male"]),
        women=frozenset(by_sex["female"]),
        consanguineous=frozenset(
            frozenset((str(rel.get("sample_id_a") or ""), str(rel.get("sample_id_b") or "")))
            for rel in relationship_rows
            if str(rel.get("relationship_type")) == "couple"
            and marks_related((rel.get("metadata") or {}).get("context"))
        ),
    )


@dataclass(slots=True)
class NuclearCore:
    father: str | None
    mother: str | None
    children: set[str]


def _embryos_parent(
    pedigree: Pedigree, side: str, embryos: list[str], holding: Collection[str] | None
) -> str | None:
    """The embryos' parent of ``side`` (``father``/``mother``), as one sample (:func:`_read_sample`).
    None when they name none, or two people."""
    named: dict[str, int] = {}
    for embryo in embryos:
        parent = pedigree.parents_of.get(embryo, {}).get(side)
        if parent:
            named[parent] = named.get(parent, 0) + 1
    if len({pedigree.person.get(parent, parent) for parent in named}) != 1:
        return None
    return _read_sample(pedigree, named, holding)


def _read_sample(pedigree: Pedigree, named: dict[str, int], holding: Collection[str] | None) -> str:
    """The sample a parent is read as. ``named`` holds the samples children name as their parent,
    all of one person, each with how many do. Of every sample of that person (linked as the same
    individual), one that holds the data read (``holding``, the samples with phased genotypes or
    blocks), else one a child names; the parent of the most children first, then by sample ID."""
    samples = {sample for parent in named for sample in pedigree.samples_of(parent)}
    pool = sorted(samples.intersection(holding or ())) or sorted(named)
    return max(pool, key=lambda parent: named.get(parent, 0))


def _parents_by_role(pedigree: Pedigree, side: str, holding: Collection[str] | None) -> list[str]:
    """The members whose role is ``side`` (``father``/``mother``) and who have a child, each person
    as one sample (:func:`_read_sample`), in the order of the members."""
    named_by_person: dict[str, dict[str, int]] = {}
    for name, role in pedigree.roles.items():
        if role == side and name in pedigree.children_of:
            named_by_person.setdefault(pedigree.person.get(name, name), {})[name] = len(pedigree.children_of[name])
    return [_read_sample(pedigree, named, holding) for named in named_by_person.values()]


def identify_core(pedigree: Pedigree, holding: Collection[str] | None = None) -> NuclearCore:
    """Identify the index nuclear family.

    PGT classifies the EMBRYOS, so the index parents are the embryos' parents. This
    anchors on the youngest generation and (a) avoids mistaking grandparents for the
    index couple, and (b) supports SINGLE-PARENT (donor) families where the embryos
    have only one recorded parent — the other side is a donor/unknown and is left
    ``None`` (its lane is greyed downstream). Families with no embryos fall back to
    the couple sharing the most children.

    A parent sampled twice is one parent, whichever sample the children name: the sample that holds
    the data read (``holding``) is the core's (:func:`_read_sample`). The core's children are
    the persons' (``Pedigree.children_of_couple``), whichever sample of a parent they are recorded
    under: a family's phased genotypes come from one file, whose blocks and markers read every
    child against the parent's sample in it.
    """
    embryos = sorted(name for name, role in pedigree.roles.items() if role == "embryo")
    if embryos:
        father = _embryos_parent(pedigree, "father", embryos, holding)
        mother = _embryos_parent(pedigree, "mother", embryos, holding)
        parents = [parent for parent in (father, mother) if parent]
        if parents:
            return NuclearCore(father=father, mother=mother, children=pedigree.children_of_couple(*parents))

    # No embryos (or no recorded embryo parents): the couple sharing the most children.
    fathers = _parents_by_role(pedigree, "father", holding)
    mothers = _parents_by_role(pedigree, "mother", holding)
    if not fathers or not mothers:
        return NuclearCore(father=None, mother=None, children=set())
    couples = [
        NuclearCore(father=father, mother=mother, children=shared)
        for father in fathers
        for mother in mothers
        if (shared := pedigree.children_of_couple(father, mother))
    ]
    if not couples:
        # No couple shares a child (single-parent data): the first father and mother and the
        # children of each.
        father, mother = fathers[0], mothers[0]
        children = pedigree.children_of_person(father) | pedigree.children_of_person(mother)
        return NuclearCore(father=father, mother=mother, children=children)
    counts = [len({pedigree.person.get(child, child) for child in couple.children}) for couple in couples]
    most = max(counts)
    if counts.count(most) > 1:
        # Counts only: the couples and their children are named by their sample IDs, which
        # a log line never carries.
        logger.warning(
            "identify_core: ambiguous nuclear core — %d couples each share %d "
            "child(ren); picking the first found. Lineage colouring may be grounded on the "
            "wrong couple.",
            counts.count(most),
            most,
        )
    return couples[counts.index(most)]


def core_parent_sides(pedigree: Pedigree) -> dict[str, ParentSide]:
    """Which parent of the core's children (:func:`identify_core`; a PGT family's embryos) each sample
    of its father and mother is. No other member is one: a grandparent's role is father or mother too.

    Where the embryos name one parent by role, whoever else they are recorded under is the other one: a
    parent whose link says neither father nor mother, or each of two people. No lane names their
    homologs, but what is recorded of them counts in the calls."""
    core = identify_core(pedigree)
    sides: dict[str, ParentSide] = {}
    if core.father:
        sides |= dict.fromkeys(pedigree.samples_of(core.father), "paternal")
    if core.mother:
        sides |= dict.fromkeys(pedigree.samples_of(core.mother), "maternal")
    if bool(core.father) != bool(core.mother):
        embryos = [name for name, role in pedigree.roles.items() if role == "embryo"]
        named = set().union(*(pedigree.parents_of_person(embryo) for embryo in embryos))
        sides |= dict.fromkeys(named - sides.keys(), "maternal" if core.father else "paternal")
    return sides


def _partners(pedigree: Pedigree, sides: Mapping[str, ParentSide]) -> set[str]:
    """Who is recorded with one of the embryos' parents (``sides``) as a parent of a child, but for the
    embryos' parents themselves."""
    children = {child for parent in sides for child in pedigree.children_of_person(parent)}
    return {parent for child in children for parent in pedigree.parents_of_person(child)} - sides.keys()


def possible_fathers(pedigree: Pedigree, sides: Mapping[str, ParentSide]) -> set[str]:
    """Where the embryos have no father recorded (:func:`core_parent_sides`), who may be theirs: whoever
    is recorded with their mother as a parent of a child (the owner's decision of 2026-12-22), and a
    father by his role whom no recorded link joins to her."""
    if "paternal" in sides.values():
        return set()
    joined = _reached(sides, lambda name: pedigree.neighbors(name) | pedigree.relatives(name))
    strangers = {name for name, role in pedigree.roles.items() if role == "father"} - joined
    return _partners(pedigree, sides) | strangers


def mothers_family(pedigree: Pedigree, sides: Mapping[str, ParentSide]) -> set[str]:
    """The members who can have no homolog of the father, given the parents (:func:`core_parent_sides`):
    the mother and everyone the recorded links join to her, but through her children with him, or with
    whoever may be him (:func:`possible_fathers`); a child without another father recorded is one. She
    alone where they join her to him too."""
    mother = {name for name, side in sides.items() if side == "maternal"}
    father = (sides.keys() - mother) | possible_fathers(pedigree, sides)
    theirs = pedigree.kin_of(
        child
        for parent in mother
        for child in pedigree.children_of_person(parent)
        if pedigree.parents_of_person(child) <= mother | father
    )
    family = _reached(mother, lambda name: (pedigree.neighbors(name) | pedigree.relatives(name)) - theirs)
    return family if family.isdisjoint(father) else mother


def open_sides(pedigree: Pedigree, sides: Mapping[str, ParentSide]) -> dict[str, list[ParentSide]]:
    """The relatives of the embryos' parents (``sides``: :func:`core_parent_sides`) who may have a homolog
    of a parent's line that the record does not give them, each with the sides of those parents:

    * recorded with one parent (the owner's decision of 2026-12-23): the other one may be of the line this
      one is not of. Read alike: of either where this one is of both lines, or of an ancestor of both;
    * a child of the embryos' one recorded parent with a partner, who may be the embryos' other parent
      (the owner's decision of 2026-12-23);
    * recorded with a parent whom a link of unknown degree relates to that line;
    * a relative of a parent whose homologs no block names, as the blocks read the other one alone
      (:func:`identify_core`).

    No ancestor of the embryos' parents: who an ancestor's other parent is says nothing of a line."""
    lines = {
        side: pedigree.line_of((name for name, own in sides.items() if own == side), frozenset())
        for side in _OTHER_SIDE
    }
    ancestors = set().union(*lines.values())
    # An ancestor of both parents places a member on neither side.
    own_lines = {side: line - lines[_OTHER_SIDE[side]] for side, line in lines.items()}
    kin = {side: pedigree.kin_of(line) for side, line in own_lines.items()}
    partners = _partners(pedigree, sides) if len(set(sides.values())) == 1 else set()
    core = identify_core(pedigree)
    unread = {side for side, parent in (("paternal", core.father), ("maternal", core.mother)) if parent is None}
    open_to: dict[str, list[ParentSide]] = {}
    for name in pedigree.roles.keys() - ancestors:
        parents = pedigree.parents_of_person(name)
        line = pedigree.line_of([name], frozenset())
        links = {other for one in line - ancestors for other in pedigree.relatives(one)}
        linked = {side for side in _OTHER_SIDE if not links.isdisjoint(kin[side])}
        if line.isdisjoint(ancestors) and not linked:
            continue
        descends = {side for side in _OTHER_SIDE if not line.isdisjoint(own_lines[side])}
        given = descends or linked
        may_have = (given & unread) | (linked - given)
        if len(pedigree.people(parents)) == 1 or not parents.isdisjoint(partners):
            may_have |= _OTHER_SIDE.keys() - (given if len(given) == 1 else set())
        if may_have:
            open_to[name] = sorted(may_have)
    return open_to


def shared_ancestry(pedigree: Pedigree, sides: Mapping[str, ParentSide]) -> SharedAncestry | None:
    """Whether the record relates the embryos' two parents (``sides``: :func:`core_parent_sides`), and
    on which chromosomes a homolog may have come down to both: a recorded ancestor of both, a link of
    unknown degree between a blood relative of the one and one of the other, or a couple whose context
    says so. ``autosomes`` where only a man's father relates them, of whom he has no X, and no sister
    or brother of his line in the other's may have his mother too. A member descended from both, as a
    child of his brother and her sister is, or linked to both does not relate them."""
    parents = {side: {name for name, own in sides.items() if own == side} for side in _OTHER_SIDE}
    if not all(parents.values()):
        return None

    def related(one_copy: AbstractSet[str]) -> bool:
        one, other = (pedigree.with_full_siblings(pedigree.line_of(names, one_copy)) for names in parents.values())
        kin, others_kin = pedigree.kin_of(one), pedigree.kin_of(other)
        return (
            not one.isdisjoint(other)
            or any(not pedigree.relatives(name).isdisjoint(others_kin - kin) for name in kin - others_kin)
        )

    marked = any({sides.get(name) for name in couple} == set(_OTHER_SIDE) for couple in pedigree.consanguineous)
    # A father is a man where his sex is not recorded too.
    fathers = {name for name in pedigree.roles if pedigree.parent_role(name) == "father"}
    if marked or related(pedigree.men | fathers):
        return "any"
    return "autosomes" if related(frozenset()) else None


class MemberPlace(TypedDict):
    """A member's place in the pedigree of the embryos, as the calls and the tracks read it."""

    parent_side: ParentSide | None
    parent_role: ParentRole | None
    parents: list[str]
    mothers_family: bool
    open_sides: list[ParentSide]
    parents_related: SharedAncestry | None


def member_places(pedigree: Pedigree) -> dict[str, MemberPlace]:
    """Each member's :class:`MemberPlace` (:func:`core_parent_sides`, :meth:`Pedigree.parent_role`, every
    sample of its recorded parents, :func:`mothers_family`, :func:`open_sides`, and of the embryos' parents
    :func:`shared_ancestry`)."""
    sides = core_parent_sides(pedigree)
    family = mothers_family(pedigree, sides)
    open_to = open_sides(pedigree, sides)
    related = shared_ancestry(pedigree, sides)
    return {
        name: {
            "parent_side": sides.get(name),
            "parent_role": pedigree.parent_role(name),
            "parents": sorted(pedigree.parents_of_person(name)),
            "mothers_family": name in family,
            "open_sides": open_to.get(name, []),
            "parents_related": related if name in sides else None,
        }
        for name in pedigree.roles
    }


# --- founder shade recovery ---------------------------------------------------

def _segment_value_on_lane(segments: list[dict[str, Any]], lane: str) -> int | None:
    """The displayed shade (0/1) a parent shows on a haplotype lane.

    A parent's stored blocks carry constant homolog labels (``hap1`` for raw
    homolog 0, ``hap2`` for raw homolog 1) whose *value* is the post-orientation
    shade — exactly what the frontend palette indexes. We read it straight off the
    stored block, so the relative's shade always agrees with the parent's,
    genome-wide, with no need to recompute the orientation flip."""
    for seg in segments:
        value = _allele_int(str(seg.get(lane) or ""))
        if value in (0, 1):
            return value
    return None


def _alleles_by_member(
    genotype_rows: Iterable[tuple[Any, ...]],
    one_copy: Collection[str] = frozenset(),
) -> dict[str, dict[int, tuple[int, int]]]:
    """Per member, the phased alleles at each site: {name: {pos: (a0, a1)}}. Rows
    are ``(pos, ..., sample_ids, gts)`` — the optional middle holds ref/alt, which
    this colouring path ignores. A member of ``one_copy`` (a man, on the X between the
    PARs) is read as one allele (``_one_copy_alleles``)."""
    out: dict[str, dict[int, tuple[int, int]]] = {}
    for row in genotype_rows:
        pos, sample_ids, gts = row[0], row[-2], row[-1]
        for name, gt in zip(sample_ids, gts):
            alleles = _one_copy_alleles(gt) if name in one_copy else _phased_alleles(gt)
            if alleles is None:
                continue
            out.setdefault(name, {})[pos] = alleles
    return out


def founder_shade_map(parent_segments: list[dict[str, Any]]) -> dict[int, int]:
    """Map a parent's raw homolog index (0/1) to its displayed shade (0/1).

    Raw homolog 0 -> lane ``hap1``; raw homolog 1 -> lane ``hap2``."""
    shade: dict[int, int] = {}
    h1 = _segment_value_on_lane(parent_segments, "hap1")
    h2 = _segment_value_on_lane(parent_segments, "hap2")
    if h1 is not None:
        shade[0] = h1
    if h2 is not None:
        shade[1] = h2
    return shade

