"""Haplotype blocks from phased (glimpse2) genotypes, built record by record.

Two builders, as the loader chooses. With both parents in the callset, each child's
blocks follow which parental homolog it inherited (segregation haplotypes), read on each
side as the homologs that disagree with the fewest of its sites (``haplotype_segmentation``);
the parents' labels are then oriented by the affected child. Otherwise each sample's blocks
follow its own phase sets. Pure logic: the loader in ``variant_upload_service`` feeds it
records and stores what it returns.

With segregation haplotypes, a chromosome's transmissions are kept until the chromosome
ends, so that a switch in a parent's phase, which every child of the couple shows at the
same place, and a short swap in it, which every child's blocks read through at the same
place, are read and undone before the children's blocks are built (see
``haplotype_phase_correction``).

On chrX outside the pseudo-autosomal regions of the family's assembly a male has one X, and
the segregation haplotypes read it by the rule of the phasing QC (``phased_marker_service``),
with the same helpers. A member recorded as male is read as one copy there: his
call written as one allele (``1``) or as the same allele twice (``1|1``) is that allele, and
a call of two different alleles is no call. A son's X is his mother's: the homolog he
inherited from her is read where she is heterozygous, and he has no paternal side (his
father gives him a Y). A daughter's maternal homolog is read where her father's one allele is
known, and her paternal side is her father's one X: every daughter receives the same one, so
it carries no segregation information and is set rather than read. A member whose sex is not
recorded is read as two copies, as everywhere else. Each block lies in one stretch of chrX:
PAR1, the X between the PARs, or PAR2. A child's homologs are read afresh in each stretch, so
none read in a PAR is carried over the X, and a man's block outside the PARs is marked one
copy (``bed_service._mark_hemizygous_blocks``). On an assembly whose PAR bounds
``sex_chromosomes`` does not list (T2T-CHM13) every member is read as two copies and no block
is cut.
"""

from __future__ import annotations

import bisect
import json
from array import array
from itertools import groupby
from typing import Any, Collection, Iterable, Mapping, Sequence

from .data_scope import is_autosome, normalize_chromosome
from .genotypes import one_copy_alleles, phased_haplotype_alleles
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .haplotype_lineage_service import build_pedigree, identify_core
from .haplotype_phase_correction import PHASE_SWAP_MIN_SITES, PhaseCorrection, find_phase_swaps, find_phase_switches
from .haplotype_segmentation import (
    SWITCH_PENALTY,
    homolog_segments,
    read_through_stretches,
    reading_support,
    unread_ends,
)
from .pgt_embryo_calls import normalize_sex
from .same_individual import persons, same_individual_pairs
from .sex_chromosomes import X_STRETCH_LAST_POSITION, hemizygous_chromosome, x_stretches


# A child counts towards reading a parent's phase switch on a chromosome with at least this many
# sites where the homolog it inherited from that parent is known: with fewer it can show no
# switch (``haplotype_segmentation``).
PHASE_SWITCH_MIN_CHILD_MARKERS = SWITCH_PENALTY + 1

# The bytearray code of a site where no homolog was read on a side.
_NO_HAPLOTYPE = 2

# A lane's homolog where none is read: a lane not yet read, and an end the reading leaves unread
# (``haplotype_segmentation.unread_ends``). The calls read it as missing data.
_UNREAD = "?"

# A daughter's paternal side outside the PARs: her father's one X, the homolog his own blocks
# show there (``pgt_embryo_calls.renderable_lanes`` reads a father's one X on ``hap1``).
_FATHER_ONE_X = "0"
# The end of the stretch of chrX after PAR2, which no position reaches.
_LAST_POSITION = X_STRETCH_LAST_POSITION


class _ChildTransmissions:
    """One child's transmissions on one chromosome, in record order: the site, the homolog
    read on each parent's side (``_NO_HAPLOTYPE`` for none) and, where the call has one,
    its phase set. Compact, as a chromosome holds a few hundred thousand sites."""

    __slots__ = ("positions", "paternal", "maternal", "phase_sets")

    def __init__(self) -> None:
        self.positions = array("q")
        self.paternal = bytearray()
        self.maternal = bytearray()
        self.phase_sets: dict[int, int] = {}

    def append(self, pos: int, paternal: str | None, maternal: str | None, ps: int | None) -> None:
        if ps is not None:
            self.phase_sets[len(self.positions)] = ps
        self.positions.append(pos)
        self.paternal.append(_NO_HAPLOTYPE if paternal is None else int(paternal))
        self.maternal.append(_NO_HAPLOTYPE if maternal is None else int(maternal))


def _read_homologs(
    record: _ChildTransmissions, values: bytearray, run: Sequence[int], flips: Sequence[int]
) -> tuple[list[int], list[int]]:
    """The sites of ``run`` where a homolog was read on one side (``values``: the record's
    ``paternal`` or ``maternal``), and the homolog read at each, swapped where an odd number
    of the parent's corrections (``flips``, sorted) lie at or before the site, as
    ``corrected_genotype_rows`` swaps the parent's alleles."""
    sites = [index for index in run if values[index] != _NO_HAPLOTYPE]
    homologs = [values[index] ^ (bisect.bisect_right(flips, record.positions[index]) % 2) for index in sites]
    return sites, homologs


def _haplotype_state_end(
    state: dict[str, Any],
    *,
    next_chrom: str | None,
    next_start: int | None,
    chromosome_sizes: dict[str, int],
) -> int:
    state_start = int(state["start"])
    state_last_pos = int(state["last_pos"] or state_start)
    state_chrom = normalize_chromosome(str(state["chr"]))
    if next_chrom is not None and normalize_chromosome(next_chrom) == state_chrom:
        end = max(int(next_start or state_start), state_start + 1)
    else:
        chrom_size = chromosome_sizes.get(state_chrom)
        if chrom_size is not None:
            end = max(chrom_size, state_last_pos + 1)
        else:
            end = max(state_last_pos + 1, state_start + 1)
    end_limit = state.get("end_limit")
    if end_limit is not None:
        # A block on chrX ends with its stretch (PAR1, the X between the PARs, PAR2), so it
        # is marked one copy in males exactly where it lies outside the PARs.
        end = max(min(end, int(end_limit)), state_start)
    return end


def is_one_copy_x_site(assembly_name: str | None, chrom: str | None, pos: int) -> bool:
    """Is this site on chrX outside the pseudo-autosomal regions of the assembly, where a
    male carries one copy of the X? False in a PAR, off chrX, and on an assembly whose PAR
    bounds ``sex_chromosomes`` does not list (T2T-CHM13): every member is then read as two
    copies, by the haplotype blocks and the phasing QC alike."""
    return hemizygous_chromosome(assembly_name, chrom, pos) == "X"


def _new_haplotype_state(
    *,
    chrom: str,
    start: int,
    hap1: str,
    hap2: str,
    ps: int | None,
    end_limit: int | None = None,
) -> dict[str, Any]:
    return {
        "start": start,
        "hap1": hap1,
        "hap2": hap2,
        "ps": ps,
        "chr": chrom,
        "last_pos": start,
        # The last position the block may reach: the end of its stretch of chrX.
        "end_limit": end_limit,
    }


def _empty_haplotype_state() -> dict[str, Any]:
    return {
        "start": None,
        "hap1": None,
        "hap2": None,
        "ps": None,
        "chr": None,
        "last_pos": None,
        "end_limit": None,
    }


def _haplotype_state_matches_block(
    state: dict[str, Any],
    *,
    chrom: str,
    ps: int | None,
) -> bool:
    if state["chr"] != chrom:
        return False
    if state["ps"] is not None or ps is not None:
        return state["ps"] == ps
    return True


def _haplotype_state_matches_segment(
    state: dict[str, Any],
    *,
    chrom: str,
    hap1: str,
    hap2: str,
    ps: int | None,
) -> bool:
    return (
        state["chr"] == chrom
        and state["hap1"] == hap1
        and state["hap2"] == hap2
        and state["ps"] == ps
    )


def _append_haplotype_state_row(
    rows: list[dict[str, Any]],
    sample_context: SampleMetadataContext,
    state: dict[str, Any],
    *,
    next_chrom: str | None,
    next_start: int | None,
    chromosome_sizes: dict[str, int],
    metadata_json: str,
) -> None:
    if state["start"] is None:
        return
    end_limit = state.get("end_limit")
    if end_limit is not None and int(state["start"]) >= int(end_limit):
        # Opened at its stretch's last position, a block cannot reach past its one site
        # without leaving its stretch, as every other block does (``_haplotype_state_end``):
        # it would end where it begins, so it is not kept. The member's block before it in
        # the stretch, where there is one, already reaches that site.
        return
    rows.append(
        _haplotype_row(
            sample_context,
            chrom=str(state["chr"]),
            start=int(state["start"]),
            end=_haplotype_state_end(
                state,
                next_chrom=next_chrom,
                next_start=next_start,
                chromosome_sizes=chromosome_sizes,
            ),
            hap1=str(state["hap1"]),
            hap2=str(state["hap2"]),
            ps=state["ps"],
            metadata_json=metadata_json,
        )
    )


def _update_haplotype_state(
    *,
    states: dict[str, dict[str, Any]],
    rows: list[dict[str, Any]],
    sample_contexts: dict[str, SampleMetadataContext],
    sample_name: str,
    chrom: str,
    start: int,
    hap1: str,
    hap2: str,
    ps: int | None,
    chromosome_sizes: dict[str, int],
    metadata_json: str,
    split_on_haplotype_change: bool,
    end_limit: int | None = None,
) -> None:
    state = states[sample_name]
    if state["start"] is None:
        states[sample_name] = _new_haplotype_state(
            chrom=chrom,
            start=start,
            hap1=hap1,
            hap2=hap2,
            ps=ps,
            end_limit=end_limit,
        )
        return
    if split_on_haplotype_change:
        matches = _haplotype_state_matches_segment(
            state,
            chrom=chrom,
            hap1=hap1,
            hap2=hap2,
            ps=ps,
        )
    else:
        matches = _haplotype_state_matches_block(state, chrom=chrom, ps=ps)
    if matches:
        state["last_pos"] = start
        return
    _append_haplotype_state_row(
        rows,
        sample_contexts[sample_name],
        state,
        next_chrom=chrom,
        next_start=start,
        chromosome_sizes=chromosome_sizes,
        metadata_json=metadata_json,
    )
    states[sample_name] = _new_haplotype_state(
        chrom=chrom,
        start=start,
        hap1=hap1,
        hap2=hap2,
        ps=ps,
        end_limit=end_limit,
    )


def _close_haplotype_state(
    *,
    states: dict[str, dict[str, Any]],
    rows: list[dict[str, Any]],
    sample_contexts: dict[str, SampleMetadataContext],
    sample_name: str,
    next_chrom: str | None,
    next_start: int | None,
    chromosome_sizes: dict[str, int],
    metadata_json: str,
) -> None:
    state = states[sample_name]
    _append_haplotype_state_row(
        rows,
        sample_contexts[sample_name],
        state,
        next_chrom=next_chrom,
        next_start=next_start,
        chromosome_sizes=chromosome_sizes,
        metadata_json=metadata_json,
    )
    states[sample_name] = _empty_haplotype_state()


def _role_first_parent_names(
    context: FamilyMetadataContext,
) -> tuple[str | None, str | None]:
    """First sample (in ``sample_rows`` order) tagged with the flat ``father`` /
    ``mother`` role. Used only as a fallback when the pedigree cannot resolve the
    index couple."""
    father_name: str | None = None
    mother_name: str | None = None
    for row in context.sample_rows:
        role = str(row.get("role") or "").strip().lower()
        sample_name = str(row.get("sample_id") or "")
        if role == "father" and sample_name:
            father_name = father_name or sample_name
        elif role == "mother" and sample_name:
            mother_name = mother_name or sample_name
    return father_name, mother_name


def _couple_children(
    context: FamilyMetadataContext, father: str | None, mother: str | None, holding: Collection[str]
) -> list[list[str]]:
    """The children of the couple ``father`` and ``mother`` (``_parent_sample_names``) among the
    samples ``holding`` (those whose phased genotypes are read), who alone tell a parent's phase
    switch from crossovers. Each child is given as its samples: samples linked as the same
    individual show one child's crossovers, whichever of them records the parents. Where the
    couple is known by its roles only, everyone but the couple is taken as a child. None without
    both parents."""
    if father is None or mother is None:
        return []
    pedigree = build_pedigree(context.sample_rows, context.relationship_rows)

    def person(name: str) -> str:
        return pedigree.person.get(name, name)

    children = {person(name) for name in identify_core(pedigree, holding).children} or (
        {person(name) for name in holding} - {person(father), person(mother)}
    )
    samples = [name for name in sorted(holding) if person(name) in children]
    return persons(samples, same_individual_pairs(context.relationship_rows))


def haplotype_block_basis(context: FamilyMetadataContext, samples: Iterable[str]) -> dict[str, Any]:
    """What blocks built from the phased genotypes of ``samples`` rest on besides those
    genotypes: the index couple, the couple's children among the samples (each child as its
    samples), and each sample's recorded sex. The blocks are built when the genotypes are
    imported, and the loader keeps this beside them (``pedigree_basis``). A later edit of the
    pedigree or of a sex changes it, and the blocks no longer match the pedigree until the
    genotypes are imported again (``pgt_analysis.blocks_outdated``). The affected statuses are
    not in it: the embryo calls read them when they are made, and they only orient the parents'
    labels."""
    names = sorted({str(name) for name in samples})
    father, mother = _parent_sample_names(context, set(names))
    sexes = {str(row.get("sample_id")): normalize_sex(row.get("sex")) for row in context.sample_rows}
    return {
        "father": father,
        "mother": mother,
        "children": _couple_children(context, father, mother, set(names)),
        "sexes": {name: sexes.get(name, "unknown") for name in names},
    }


def blocks_outdated(context: FamilyMetadataContext, rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a member's stored haplotype blocks rest on another pedigree than the family's:
    the loader keeps, beside each member's blocks, the couple, the couple's children and the
    sexes they were built for (``haplotype_block_basis``), and the pedigree or a sex has changed
    since. Blocks without a readable record count as outdated.
    The blocks are then read for the inputs' digest, but no embryo is called from them until
    the phased genotypes are imported again."""
    for row in rows:
        try:
            basis = json.loads(row.get("pedigree_basis") or "null")
        except (TypeError, ValueError):
            return True
        if not isinstance(basis, dict) or not isinstance(basis.get("sexes"), dict):
            return True
        if haplotype_block_basis(context, basis["sexes"]) != basis:
            return True
    return False


def _parent_sample_names(
    context: FamilyMetadataContext, holding: Collection[str] | None = None
) -> tuple[str | None, str | None]:
    """Resolve the *index couple* — the father/mother who co-parent the index
    children — so the marker overlay and the upload block builder agree with the
    pedigree-aware lineage path (``identify_core``).

    The flat role model reuses ``father`` / ``mother`` for *any* parent (a paternal
    grandfather and the index father can both be ``role = "father"``), so the naive
    role-first match can pick the wrong individual. We instead derive the index
    parent(s) from the pedigree graph: ``identify_core`` selects the parents of the
    embryos. This returns ``None`` for the donor side of a SINGLE-PARENT family — we
    must preserve that ``None`` (not back-fill it with a role-first match, which would
    grab a grandparent). We fall back to the role-first match only when no index
    parent can be identified from the pedigree at all (missing relationships). ``holding``: the
    samples whose phased genotypes are read, which of a parent sampled twice is the core's."""
    if context.relationship_rows:
        pedigree = build_pedigree(context.sample_rows, context.relationship_rows)
        core = identify_core(pedigree, holding)
        if core.children and (core.father or core.mother):
            return core.father, core.mother
    return _role_first_parent_names(context)


def _transmitted_parent_haplotype(
    parent_alleles: tuple[str, str] | None,
    other_parent_alleles: tuple[str, str] | None,
    child_alleles: tuple[str, str] | None,
) -> str | None:
    if parent_alleles is None or other_parent_alleles is None or child_alleles is None:
        return None
    child_state = tuple(sorted(child_alleles))
    possible: set[int] = set()
    for parent_index, parent_allele in enumerate(parent_alleles):
        for other_allele in other_parent_alleles:
            if tuple(sorted((parent_allele, other_allele))) == child_state:
                possible.add(parent_index)
    if len(possible) != 1:
        return None
    return str(next(iter(possible)))


def _transmitted_single_parent_haplotype(
    parent_alleles: tuple[str, str] | None,
    child_alleles: tuple[str, str] | None,
) -> str | None:
    """With only ONE known parent (donor family), which parent homolog (0/1) the
    child inherited is resolvable only where the parent is heterozygous AND the child
    is homozygous: the child's duplicated allele is the transmitted one and exactly
    one parent homolog carries it. Parent-homozygous or child-heterozygous sites are
    ambiguous — the absent/donor parent could supply either allele — so they yield
    ``None``. A son's one X, read as ``(1, 1)``, is read against his mother so."""
    if parent_alleles is None or child_alleles is None:
        return None
    p0, p1 = parent_alleles
    c0, c1 = child_alleles
    if p0 == p1 or c0 != c1:
        return None
    allele = c0
    if p0 == allele and p1 != allele:
        return "0"
    if p1 == allele and p0 != allele:
        return "1"
    return None


def _flip_parent_haplotype(value: str, *, flip: bool) -> str:
    if not flip:
        return value
    if value == "0":
        return "1"
    if value == "1":
        return "0"
    return value


def _orient_haplotype_rows_by_affected_child(
    rows: list[dict[str, Any]],
    *,
    sample_contexts: dict[str, SampleMetadataContext],
    father_name: str,
    mother_name: str,
    affected_parent_counts: dict[str, dict[str, int]],
) -> None:
    father_counts = affected_parent_counts["father"]
    mother_counts = affected_parent_counts["mother"]
    father_flip = father_counts.get("0", 0) > father_counts.get("1", 0)
    mother_flip = mother_counts.get("0", 0) > mother_counts.get("1", 0)
    if not father_flip and not mother_flip:
        return
    sample_name_by_uuid = {
        sample_context.sample_uuid: sample_name
        for sample_name, sample_context in sample_contexts.items()
    }
    for row in rows:
        sample_name = sample_name_by_uuid.get(str(row.get("sample_id")))
        if sample_name == father_name:
            row["hap1"] = _flip_parent_haplotype(str(row["hap1"]), flip=father_flip)
            row["hap2"] = _flip_parent_haplotype(str(row["hap2"]), flip=father_flip)
        elif sample_name == mother_name:
            row["hap1"] = _flip_parent_haplotype(str(row["hap1"]), flip=mother_flip)
            row["hap2"] = _flip_parent_haplotype(str(row["hap2"]), flip=mother_flip)
        else:
            row["hap1"] = _flip_parent_haplotype(str(row["hap1"]), flip=father_flip)
            row["hap2"] = _flip_parent_haplotype(str(row["hap2"]), flip=mother_flip)


def _haplotype_row(
    sample_context: SampleMetadataContext,
    *,
    chrom: str,
    start: int,
    end: int,
    hap1: str,
    hap2: str,
    ps: int | None,
    metadata_json: str,
) -> dict[str, Any]:
    return {
        "sample_id": sample_context.sample_uuid,
        "family_id": sample_context.family_uuid,
        "assembly_id": sample_context.assembly_id or "",
        "track_type": "haplotype",
        "source": "glimpse2",
        "chr": normalize_chromosome(chrom),
        "start": start,
        "end": end,
        "hap1": hap1,
        "hap2": hap2,
        "ps": ps,
        "metadata_json": metadata_json,
    }


class HaplotypeBlockBuilder:
    """The haplotype blocks of one glimpse2 upload, fed its records in file order.

    ``add_sample`` for each sample column of the ``#CHROM`` line, ``observe`` for each
    record, and ``finish`` for the blocks: the open blocks closed, and with segregation
    haplotypes the parents' labels oriented by the affected child.
    """

    def __init__(
        self,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        chromosome_sizes: dict[str, int],
        metadata_json: str,
    ) -> None:
        self.context = context
        self.sample_contexts = sample_contexts
        self.chromosome_sizes = chromosome_sizes
        self.metadata_json = metadata_json
        self.states: dict[str, dict[str, Any]] = {}
        self._read_couple()
        self.affected_sample_names = set(context.affected_sample_names)
        self.affected_parent_counts = {
            "father": {"0": 0, "1": 0},
            "mother": {"0": 0, "1": 0},
        }
        self.rows: list[dict[str, Any]] = []
        # Segregation haplotypes: the current chromosome's transmissions per child, and
        # the parents' phase switches found so far.
        self.transmission_chrom: str | None = None
        self.transmissions: dict[str, _ChildTransmissions] = {}
        self.phase_corrections: list[PhaseCorrection] = []
        # Per chromosome, where each parent's phase is swapped back: a chromosome an
        # unsorted file splits keeps the swaps its first part found, as the views do.
        self.phase_flips_by_chrom: dict[str, dict[str, list[int]]] = {}
        # chrX outside the PARs: the members recorded as male have one X there, and a
        # daughter (recorded as female) receives her father's. A member whose sex is not
        # recorded is read as two copies.
        self.assembly_name = context.assembly_name
        sexes = {str(row.get("sample_id")): normalize_sex(row.get("sex")) for row in context.sample_rows}
        self.males = {name for name, sex in sexes.items() if sex == "male"}
        self.females = {name for name, sex in sexes.items() if sex == "female"}
        self._stretches_by_chrom: dict[str, tuple[tuple[int, int], ...] | None] = {}

    def _stretch(self, chrom: str, pos: int) -> tuple[int, int] | None:
        """The stretch of chrX (``x_stretches``) that holds ``pos``; None off chrX and on an
        assembly whose PAR bounds are not known, where no block is cut."""
        if chrom not in self._stretches_by_chrom:
            self._stretches_by_chrom[chrom] = x_stretches(self.assembly_name, chrom)
        stretches = self._stretches_by_chrom[chrom]
        if stretches is None:
            return None
        index = bisect.bisect_right(stretches, (pos, _LAST_POSITION)) - 1
        return stretches[max(index, 0)]

    def _close_block_outside(self, sample_name: str, *, chrom: str, stretch: tuple[int, int]) -> bool:
        """End ``sample_name``'s open block on ``chrom`` when it lies in another stretch of
        chrX than ``stretch``: it ends with its own. Whether a block was ended."""
        state = self.states.get(sample_name)
        if state is None or state["start"] is None or state["chr"] != chrom:
            return False
        if self._stretch(chrom, int(state["start"])) == stretch:
            return False
        _close_haplotype_state(
            states=self.states,
            rows=self.rows,
            sample_contexts=self.sample_contexts,
            sample_name=sample_name,
            next_chrom=chrom,
            next_start=stretch[0],
            chromosome_sizes=self.chromosome_sizes,
            metadata_json=self.metadata_json,
        )
        return True

    def _parent_alleles(self, name: str | None, call: Any, *, one_copy: bool) -> tuple[str, str] | None:
        """A parent's genotype as the transmissions read it: where a male has one X, a
        parent recorded as male is one allele, written once or twice (a call of two
        different alleles is no call); otherwise two phased copies."""
        gt_value = call.gt if call is not None else None
        if one_copy and name in self.males:
            return one_copy_alleles(gt_value)
        return phased_haplotype_alleles(gt_value)

    def basis(self) -> dict[str, Any]:
        """What these blocks rest on besides the genotypes of the samples added
        (``haplotype_block_basis``), which the loader keeps beside them."""
        return haplotype_block_basis(self.context, self.states)

    def _read_couple(self) -> None:
        """The index couple and their children, of the samples added (``identify_core``'s
        ``holding``): of a parent sampled twice, the sample the callset holds. The samples are
        added from the file's header before any record is read, and the blocks' basis
        (:meth:`basis`) reads the same samples."""
        self.father_name, self.mother_name = _parent_sample_names(self.context, set(self.states))
        # Segregation haplotypes need both parents in the callset; otherwise each sample's
        # blocks follow its own phase sets.
        self.use_segregation = (
            self.father_name in self.sample_contexts and self.mother_name in self.sample_contexts
        )
        self.couple_children = _couple_children(self.context, self.father_name, self.mother_name, set(self.states))

    def add_sample(self, name: str) -> None:
        self.states[name] = _empty_haplotype_state()
        self._read_couple()

    def observe(
        self,
        *,
        chrom: str,
        start: int,
        sample_names: list[str],
        calls: list[Any],
        calls_by_sample: dict[str, Any],
    ) -> None:
        """One record: ``calls`` in sample-column order, ``calls_by_sample`` by sample."""
        if not self.use_segregation:
            for call in calls:
                self._observe_own_phase(call, chrom=chrom, start=start)
        elif self.father_name and self.mother_name:
            self._observe_segregation(
                chrom=chrom,
                start=start,
                sample_names=sample_names,
                calls_by_sample=calls_by_sample,
            )

    def _observe_own_phase(self, call: Any, *, chrom: str, start: int) -> None:
        sample_name = call.sample
        gt_val = call.gt
        state = self.states[sample_name]
        ps_val = call.ps
        phased_alleles = phased_haplotype_alleles(gt_val)
        if phased_alleles is not None:
            hap1, hap2 = phased_alleles
            _update_haplotype_state(
                states=self.states,
                rows=self.rows,
                sample_contexts=self.sample_contexts,
                sample_name=sample_name,
                chrom=chrom,
                start=start,
                hap1=hap1,
                hap2=hap2,
                ps=ps_val,
                chromosome_sizes=self.chromosome_sizes,
                metadata_json=self.metadata_json,
                split_on_haplotype_change=False,
            )
        elif state["start"] is not None:
            _close_haplotype_state(
                states=self.states,
                rows=self.rows,
                sample_contexts=self.sample_contexts,
                sample_name=sample_name,
                next_chrom=chrom,
                next_start=start,
                chromosome_sizes=self.chromosome_sizes,
                metadata_json=self.metadata_json,
            )

    def _observe_segregation(
        self,
        *,
        chrom: str,
        start: int,
        sample_names: list[str],
        calls_by_sample: dict[str, Any],
    ) -> None:
        father_name, mother_name = self.father_name, self.mother_name
        father_call = calls_by_sample.get(father_name) if father_name is not None else None
        mother_call = calls_by_sample.get(mother_name) if mother_name is not None else None
        # On chrX each block lies in one stretch, and outside the PARs a male has one X.
        stretch = self._stretch(chrom, start)
        one_copy = stretch is not None and is_one_copy_x_site(self.assembly_name, chrom, start)
        end_limit = stretch[1] if stretch is not None else None
        father_alleles = self._parent_alleles(father_name, father_call, one_copy=one_copy)
        mother_alleles = self._parent_alleles(mother_name, mother_call, one_copy=one_copy)

        for parent_name, parent_call, parent_alleles in (
            (father_name, father_call, father_alleles),
            (mother_name, mother_call, mother_alleles),
        ):
            if parent_name is None:
                continue
            if stretch is not None:
                self._close_block_outside(parent_name, chrom=chrom, stretch=stretch)
            if parent_call is not None and parent_alleles is not None:
                _update_haplotype_state(
                    states=self.states,
                    rows=self.rows,
                    sample_contexts=self.sample_contexts,
                    sample_name=parent_name,
                    chrom=chrom,
                    start=start,
                    hap1="0",
                    hap2="1",
                    ps=parent_call.ps,
                    chromosome_sizes=self.chromosome_sizes,
                    metadata_json=self.metadata_json,
                    split_on_haplotype_change=True,
                    end_limit=end_limit,
                )

        if chrom != self.transmission_chrom:
            self._build_child_blocks()
            self.transmission_chrom = chrom
        for sample_name in sample_names:
            if sample_name in {father_name, mother_name}:
                continue
            child_call = calls_by_sample.get(sample_name)
            child_gt = child_call.gt if child_call else None
            if one_copy and sample_name in self.males:
                # A son's one X is his mother's: the homolog he inherited from her is read
                # where she is heterozygous. His father gives him a Y: no paternal side.
                paternal_hap = None
                maternal_hap = _transmitted_single_parent_haplotype(mother_alleles, one_copy_alleles(child_gt))
            else:
                # Two copies: where a daughter's father has one X, his one allele makes her
                # maternal homolog readable, and no homolog of his is told apart.
                child_alleles = phased_haplotype_alleles(child_gt)
                paternal_hap = _transmitted_parent_haplotype(
                    father_alleles,
                    mother_alleles,
                    child_alleles,
                )
                maternal_hap = _transmitted_parent_haplotype(
                    mother_alleles,
                    father_alleles,
                    child_alleles,
                )
            if paternal_hap is None and maternal_hap is None:
                continue
            self.transmissions.setdefault(sample_name, _ChildTransmissions()).append(
                start, paternal_hap, maternal_hap, child_call.ps if child_call else None
            )

    def _build_child_blocks(self) -> None:
        """The children's blocks of the chromosome whose transmissions are kept: the
        parents' phase switches found and undone, then each child's homologs read on each
        side, a stretch of chrX at a time, and its blocks made from them."""
        chrom = self.transmission_chrom
        transmissions, self.transmissions = self.transmissions, {}
        if chrom is None or not transmissions:
            return
        flips = self._phase_flips(chrom, transmissions)
        father_flips, mother_flips = sorted(flips["father"]), sorted(flips["mother"])
        for sample_name, record in transmissions.items():
            for stretch, run in self._stretch_runs(chrom, record.positions):
                if stretch is not None:
                    self._close_block_outside(sample_name, chrom=chrom, stretch=stretch)
                paternal_sites, paternal = _read_homologs(record, record.paternal, run, father_flips)
                maternal_sites, maternal = _read_homologs(record, record.maternal, run, mother_flips)
                if sample_name in self.affected_sample_names:
                    for side, homologs in (("father", paternal), ("mother", maternal)):
                        ones = sum(homologs)
                        self.affected_parent_counts[side]["0"] += len(homologs) - ones
                        self.affected_parent_counts[side]["1"] += ones
                lanes: dict[int, dict[str, str]] = {}
                if stretch is not None and self._father_one_x(sample_name, chrom, stretch):
                    # Outside the PARs a daughter's paternal side is her father's one X: every
                    # daughter receives the same one, so it is set, not read, and it does not
                    # orient his labels.
                    lanes[run[0]] = {"hap1": _FATHER_ONE_X}
                for lane, sites, homologs in (("hap1", paternal_sites, paternal), ("hap2", maternal_sites, maternal)):
                    segments = homolog_segments(homologs)
                    for offset, homolog in segments:
                        lanes.setdefault(sites[offset], {})[lane] = str(homolog)
                    # An end a crossover too close to it may have put on the other homolog is
                    # unread; past an unread start the lane takes its first segment's homolog.
                    for first, after in unread_ends(homologs, segments):
                        lanes.setdefault(sites[first], {})[lane] = _UNREAD
                        if after < len(sites):
                            lanes.setdefault(sites[after], {}).setdefault(lane, str(segments[0][1]))
                self._add_child_blocks(
                    sample_name,
                    chrom=chrom,
                    record=record,
                    lanes=lanes,
                    last=run[-1],
                    end_limit=stretch[1] if stretch is not None else None,
                )

    def _phase_flips(self, chrom: str, transmissions: dict[str, _ChildTransmissions]) -> dict[str, list[int]]:
        """Where each parent's phase is swapped back on ``chrom``: its switches and its short
        swaps (each bounded by two switches), found from the couple's children on an
        autosome (and kept as the parent's phase corrections), none on chrX. A chromosome an
        unsorted file splits keeps the swaps its first part found."""
        chrom_key = normalize_chromosome(chrom)
        known = self.phase_flips_by_chrom.get(chrom_key)
        if known is not None:
            return known
        flips: dict[str, list[int]] = {"father": [], "mother": []}
        if is_autosome(chrom):
            for side, parent in (("father", self.father_name), ("mother", self.mother_name)):
                if parent is None:
                    continue
                switches, stretches, extents = self._child_readings(transmissions, side)
                informative = len(switches)
                found = [
                    *find_phase_switches(switches, informative_children=informative, extents_by_child=extents),
                    *find_phase_swaps(stretches, informative_children=informative, extents_by_child=extents),
                ]
                for switch in sorted(found, key=lambda switch: switch.position):
                    flips[side].append(switch.position)
                    self.phase_corrections.append(
                        PhaseCorrection(
                            parent=parent,
                            side=side,
                            chrom=chrom_key,
                            position=switch.position,
                            end=switch.end,
                            children_switching=switch.children_switching,
                            children=informative,
                        )
                    )
        self.phase_flips_by_chrom[chrom_key] = flips
        return flips

    def _stretch_runs(
        self, chrom: str, positions: Sequence[int]
    ) -> list[tuple[tuple[int, int] | None, Sequence[int]]]:
        """A child's sites on ``chrom`` (indices into ``positions``) by the stretch of chrX
        that holds them, in order: one run, with no stretch, off chrX and on an assembly whose
        PAR bounds are not known."""
        indices = range(len(positions))
        if self._stretch(chrom, 1) is None:
            return [(None, indices)]
        return [
            (stretch, list(run))
            for stretch, run in groupby(indices, key=lambda index: self._stretch(chrom, positions[index]))
        ]

    def _father_one_x(self, sample_name: str, chrom: str, stretch: tuple[int, int]) -> bool:
        """Is ``sample_name`` a daughter of a father who has one X in this stretch of chrX?"""
        return (
            sample_name in self.females
            and self.father_name in self.males
            and is_one_copy_x_site(self.assembly_name, chrom, stretch[0])
        )

    def _child_readings(
        self, transmissions: dict[str, _ChildTransmissions], side: str
    ) -> tuple[dict[str, list[int]], dict[str, list[tuple[int, int]]], dict[str, int]]:
        """For each of the couple's children with ``PHASE_SWITCH_MIN_CHILD_MARKERS`` sites on
        ``side``, as its blocks read the homolog it inherited there: where it switches, the
        stretches it reads through (``read_through_stretches``, as the position of a
        stretch's first site and one past its last), and the stretch its sites cover. A child
        counts once, under its first sample's name, however often it was sampled: it is read
        from the sample whose sites bear their reading out best (``reading_support``)."""
        switches: dict[str, list[int]] = {}
        stretches: dict[str, list[tuple[int, int]]] = {}
        extents: dict[str, int] = {}
        for samples in self.couple_children:
            readings = []
            for record in (transmissions[name] for name in samples if name in transmissions):
                values = record.paternal if side == "father" else record.maternal
                sites, homologs = _read_homologs(record, values, range(len(record.positions)), ())
                if len(sites) >= PHASE_SWITCH_MIN_CHILD_MARKERS:
                    segments = homolog_segments(homologs)
                    positions = [record.positions[index] for index in sites]
                    readings.append((reading_support(homologs, segments), positions, homologs, segments))
            if not readings:
                continue
            child = samples[0]
            _support, positions, homologs, segments = max(readings, key=lambda reading: reading[0])
            # The first segment is the chromosome's first homolog, not a switch.
            switches[child] = [positions[offset] for offset, _ in segments[1:]]
            stretches[child] = [
                (positions[first], positions[stop - 1] + 1)
                for first, stop in read_through_stretches(homologs, segments, min_sites=PHASE_SWAP_MIN_SITES)
            ]
            extents[child] = positions[-1] - positions[0]
        return switches, stretches, extents

    def _add_child_blocks(
        self,
        sample_name: str,
        *,
        chrom: str,
        record: _ChildTransmissions,
        lanes: dict[int, dict[str, str]],
        last: int,
        end_limit: int | None,
    ) -> None:
        """A child's blocks over one run of its sites: a block from each site where
        ``lanes`` sets the homolog of a lane, up to the run's ``last`` site. A lane not yet
        read keeps the homolog of the child's open block on the chromosome (an unsorted file
        split it), else ``?``."""
        state = self.states[sample_name]
        open_block = state["chr"] == chrom and state["start"] is not None
        haplotypes = {lane: str(state[lane]) if open_block else _UNREAD for lane in ("hap1", "hap2")}
        for index in sorted(lanes):
            haplotypes.update(lanes[index])
            _update_haplotype_state(
                states=self.states,
                rows=self.rows,
                sample_contexts=self.sample_contexts,
                sample_name=sample_name,
                chrom=chrom,
                start=record.positions[index],
                hap1=haplotypes["hap1"],
                hap2=haplotypes["hap2"],
                ps=record.phase_sets.get(index),
                chromosome_sizes=self.chromosome_sizes,
                metadata_json=self.metadata_json,
                split_on_haplotype_change=True,
                end_limit=end_limit,
            )
        state = self.states[sample_name]
        if state["chr"] == chrom and state["start"] is not None:
            state["last_pos"] = max(int(state["last_pos"]), record.positions[last])

    def finish(self) -> list[dict[str, Any]]:
        if self.use_segregation:
            self._build_child_blocks()
        for sample_name, state in self.states.items():
            if state["start"] is None:
                continue
            _append_haplotype_state_row(
                self.rows,
                self.sample_contexts[sample_name],
                state,
                next_chrom=None,
                next_start=None,
                chromosome_sizes=self.chromosome_sizes,
                metadata_json=self.metadata_json,
            )
        if self.use_segregation and self.father_name and self.mother_name:
            _orient_haplotype_rows_by_affected_child(
                self.rows,
                sample_contexts=self.sample_contexts,
                father_name=self.father_name,
                mother_name=self.mother_name,
                affected_parent_counts=self.affected_parent_counts,
            )
        return self.rows
