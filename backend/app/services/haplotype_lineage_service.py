"""Pedigree-aware haplotype lineage colouring orchestration.

Propagates founder haplotype colours outward through the pedigree from the nuclear core
(``haplotype_pedigree``) using IBD homolog matching and recombination smoothing
(``haplotype_ibd_matching``). Pure (no DB/IO): callers in ``haplotype_view_service`` handle fetching.
"""

from __future__ import annotations

import logging
from typing import AbstractSet, Any, Collection, Mapping

from .data_scope import is_autosome
from .haplotype_ibd_matching import (
    GREY,
    RELATIVE_LOCUS_FLANK,
    UNTRACED,
    ColouredMember,
    HomologAssignment,
    HomologResolver,
    MatchResult,
    _anchor_index_pins,
    _collapse_assignment_runs,
    _colour_across,
    _homolog_block,
    _homolog_consistency,
    _locus_share_blocks,
    _merge_adjacent_blocks,
    _merge_lane_claims,
    _one_copy_homologs,
    _one_copy_relative_blocks,
    _pin_shared_index,
    _relative_index_pins,
    _runs_value_at,
    _same_colouring,
    _segment_relative_blocks,
    _smooth_runs,
    match_shared_homolog,
    one_copy_share_runs,
    parent_or_child_links,
    relative_link_matches,
    relative_links,
    relative_share_at_locus,
)
from .haplotype_pedigree import (
    LINEAGE_SWITCH_MIN_MARKERS,
    LINEAGE_SWITCH_MIN_SPAN,
    MATERNAL,
    MIN_HOMOLOG_MARGIN,
    MIN_INFORMATIVE_PER_MB,
    MIN_INFORMATIVE_SITES,
    MIN_SHARED_CONSISTENCY,
    PATERNAL,
    UNKNOWN,
    UNTRANSMITTED,
    NuclearCore,
    Pedigree,
    _allele_int,
    _alleles_by_member,
    _embryos_parent,
    _normalize_role,
    _one_copy_alleles,
    _phased_alleles,
    _segment_value_on_lane,
    build_pedigree,
    founder_shade_map,
    identify_core,
)
from .pgt_embryo_calls import normalize_sex
from .sex_chromosomes import X_STRETCH_LAST_POSITION, hemizygous_chromosome, x_stretches

logger = logging.getLogger(__name__)

__all__ = [
    "GREY",
    "LINEAGE_SWITCH_MIN_MARKERS",
    "LINEAGE_SWITCH_MIN_SPAN",
    "MATERNAL",
    "MIN_HOMOLOG_MARGIN",
    "MIN_INFORMATIVE_PER_MB",
    "MIN_INFORMATIVE_SITES",
    "MIN_SHARED_CONSISTENCY",
    "PATERNAL",
    "RELATIVE_LOCUS_FLANK",
    "UNKNOWN",
    "UNTRACED",
    "UNTRANSMITTED",
    "ColouredMember",
    "HomologAssignment",
    "HomologResolver",
    "MatchResult",
    "NuclearCore",
    "Pedigree",
    "_allele_int",
    "_anchor_index_pins",
    "_collapse_assignment_runs",
    "_colour_across",
    "_embryos_parent",
    "_homolog_consistency",
    "_locus_share_blocks",
    "_merge_adjacent_blocks",
    "_merge_lane_claims",
    "_normalize_role",
    "_one_copy_alleles",
    "_one_copy_homologs",
    "_one_copy_relative_blocks",
    "_phased_alleles",
    "_pin_shared_index",
    "_relative_index_pins",
    "_runs_value_at",
    "_same_colouring",
    "_segment_relative_blocks",
    "_segment_value_on_lane",
    "_smooth_runs",
    "annotate_lineage",
    "build_pedigree",
    "founder_shade_map",
    "identify_core",
    "match_shared_homolog",
    "one_copy_share_runs",
    "parent_or_child_links",
    "relative_link_matches",
    "relative_links",
    "relative_share_at_locus",
]

# --- orchestration ------------------------------------------------------------


def _shade_assignments(origin: str, shade: dict[int, int]) -> dict[int, HomologAssignment]:
    """Per raw homolog of an embryos' parent, its founder assignment when the shade is known, else
    UNTRACED: a missing shade (no stored block resolved it on this chromosome) never falls back to
    the raw index, which would fabricate an orientation, so a relative sharing that homolog is
    unknown there."""
    out: dict[int, HomologAssignment] = {}
    for i in (0, 1):
        value = shade.get(i)
        out[i] = HomologAssignment(origin, value) if value in (0, 1) else UNTRACED
    return out


def annotate_lineage(
    *,
    sample_rows: list[dict[str, Any]],
    relationship_rows: list[dict[str, Any]],
    segments_by_name: dict[str, list[dict[str, Any]]],
    genotype_rows: list[tuple[int, list[str], list[str]]],
    chrom: str,
    region_start: int | None = None,
    region_end: int | None = None,
    genotype_truncated: bool = False,
    parent_or_child: Collection[tuple[str, str]] = (),
    relative_loci: Mapping[str, tuple[tuple[int, int], ...]] | None = None,
    assembly_name: str | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Return segments with per-lane lineage tags.

    ``parent_or_child`` holds the ``relative`` links (member, linked member) whose
    member was found to be the linked member's parent or child genome-wide (see
    "relatives of unknown degree"). A member of any other such link is read at each of its
    ``relative_loci``: the regions of interest on this chromosome of the indications that
    record a status for it, each from its flanks (:func:`relative_share_at_locus`). It is
    grey elsewhere and where the flanks do not agree.

    Nuclear-core members keep their stored blocks, tagged by role. Relatives have
    their stored (meaningless) blocks replaced by lineage-tagged blocks computed
    from IBD matching against the pedigree. Members we cannot place are tagged
    ``unknown`` (rendered grey), never mis-coloured.

    ``genotype_truncated`` signals that the per-chromosome phased-genotype fetch hit
    its row cap, so ``genotype_rows`` only covers the lowest-coordinate sites (the
    fetch is ``ORDER BY pos`` ascending). Relatives must NOT be coloured past the last
    fetched site — there is no IBD evidence there — so their coloured blocks are
    clamped to ``max(genotype pos)`` and a grey tail covers the rest of the
    chromosome, mirroring the marker path's truncation guard.

    On chrX of an assembly whose PARs ``sex_chromosomes`` knows (``assembly_name``) each
    stretch is coloured on its own (``_lineage_stretches``): a PAR as an autosome, the X
    between the PARs by the members' recorded sexes (see the module's docstring). A
    relative coloured in one stretch and not another is grey (unknown) in the other.
    """
    pedigree = build_pedigree(sample_rows, relationship_rows)
    # Of a parent sampled twice, the sample the blocks were built from: one with genotypes, as a
    # man's one-allele X in a donor family gives him no block.
    with_blocks = {name for name, segments in segments_by_name.items() if segments}
    core = identify_core(pedigree, holding=with_blocks.union(*(row[-2] for row in genotype_rows)))
    result: dict[str, list[dict[str, Any]] | None] = {}

    two_parent = bool(core.father) and bool(core.mother)
    # Single-parent (donor) family: exactly one known parent of the embryos. The
    # other side is a donor/unknown and its lane is greyed.
    single_known = (
        (core.father or core.mother)
        if (bool(core.father) != bool(core.mother)) and core.children
        else None
    )
    single_origin = PATERNAL if (single_known and core.father) else MATERNAL

    # 1) Tag the nuclear core from stored blocks, by role (two-parent families only).
    # In a single-parent family the embryos are coloured by IBD against the known
    # parent below — the donor lane is greyed — so they are NOT role-tagged here.
    for name, segments in segments_by_name.items():
        if two_parent and name == core.father:
            result[name] = _tag_segments(segments, PATERNAL, PATERNAL)
        elif two_parent and name == core.mother:
            result[name] = _tag_segments(segments, MATERNAL, MATERNAL)
        elif two_parent and name in core.children:
            result[name] = _tag_segments(segments, PATERNAL, MATERNAL)
        else:
            result[name] = None  # placeholder; filled below or greyed

    if not two_parent and single_known is None:
        # No identifiable parent at all — cannot ground founder colours.
        return _grey_remaining(result, segments_by_name)

    stretches = _lineage_stretches(chrom, assembly_name)
    if stretches is None:
        # chrY and chrM, and chrX of an assembly whose PARs are not known: the two-homolog
        # reading does not hold there, and nothing else is read. Rather than mis-colour,
        # leave relatives grey. The core itself keeps its role-based stored-block tags from
        # step 1.
        return _grey_remaining(result, segments_by_name)

    eff_start, eff_end = _region_bounds(
        segments_by_name, genotype_rows, chrom, region_start, region_end
    )
    # When the genotype fetch was truncated, there is no IBD evidence beyond the last
    # fetched site. Clamp the coloured-block span to that position so no relative gets a
    # colour across a region the data never confirmed; the un-evidenced tail is greyed
    # below. ``region_full_end`` is the span we still want fully covered (with grey).
    region_full_end = eff_end
    if genotype_truncated and genotype_rows:
        max_evidence_pos = max(row[0] for row in genotype_rows)
        eff_end = min(eff_end, max_evidence_pos + 1)

    males = {
        str(row.get("sample_id") or "")
        for row in sample_rows
        if normalize_sex(row.get("sex")) == "male"
    }
    if single_known is not None:
        # The known parent's own two homologs span the region (its own chromosomes do
        # not recombine within themselves): one dark, one light of its origin colour; a
        # man's one X, one homolog, where he has one.
        result[single_known] = [
            block
            for first, last, one_copy in stretches
            if max(eff_start, first) < min(region_full_end, last + 1)
            for block in _founder_parent_blocks(
                chrom,
                single_origin,
                max(eff_start, first),
                min(region_full_end, last + 1),
                one_copy=one_copy and single_known in males,
            )
        ]

    # 2) Colour the relatives, one stretch at a time.
    coloured_by_stretch: list[tuple[int, int, dict[str, list[dict[str, Any]]]]] = []
    for first, last, one_copy in stretches:
        lo, hi = max(eff_start, first), min(eff_end, last + 1)
        if lo >= hi:
            continue
        rows = genotype_rows if len(stretches) == 1 else [row for row in genotype_rows if lo <= row[0] < hi]
        stretch_males = frozenset(males) if one_copy else frozenset()
        coloured_by_stretch.append(
            (
                lo,
                hi,
                _colour_stretch(
                    pedigree=pedigree,
                    core=core,
                    single_known=single_known,
                    single_origin=single_origin,
                    segments_by_name=segments_by_name,
                    alleles=_alleles_by_member(rows, one_copy=stretch_males),
                    one_copy=stretch_males,
                    chrom=chrom,
                    region_start=lo,
                    region_end=hi,
                    parent_or_child=parent_or_child,
                    relative_loci=relative_loci or {},
                ),
            )
        )
    for name in sorted({name for _lo, _hi, coloured in coloured_by_stretch for name in coloured}):
        segs = [
            block
            for lo, hi, coloured in coloured_by_stretch
            for block in coloured.get(name) or [_unknown_block(chrom, lo, hi)]
        ]
        if genotype_truncated and region_full_end > eff_end:
            # No genotype evidence past the truncation point: grey the tail so the
            # coloured block does not imply a share we never observed.
            segs = segs + [_unknown_block(chrom, eff_end, region_full_end)]
        result[name] = segs

    return _grey_remaining(result, segments_by_name)


def _lineage_stretches(chrom: str, assembly_name: str | None) -> list[tuple[int, int, bool]] | None:
    """The stretches of ``chrom`` coloured one at a time, ``(first, last, one_copy)``,
    inclusive, ``one_copy`` where a man has one X: an autosome whole, chrX of an assembly
    whose PARs are known by its stretches (``sex_chromosomes.x_stretches``). None where
    nothing is coloured: chrY, chrM, and chrX of an assembly whose PARs are not known."""
    if is_autosome(chrom):
        return [(0, X_STRETCH_LAST_POSITION, False)]
    stretches = x_stretches(assembly_name, chrom)
    if stretches is None:
        return None
    # The first from 0, as an autosome's: a region starts there.
    return [
        (0 if index == 0 else first, last, hemizygous_chromosome(assembly_name, chrom, first) == "X")
        for index, (first, last) in enumerate(stretches)
    ]


def _colour_stretch(
    *,
    pedigree: Pedigree,
    core: NuclearCore,
    single_known: str | None,
    single_origin: str,
    segments_by_name: dict[str, list[dict[str, Any]]],
    alleles: dict[str, dict[int, tuple[int, int]]],
    one_copy: frozenset[str],
    chrom: str,
    region_start: int,
    region_end: int,
    parent_or_child: Collection[tuple[str, str]],
    relative_loci: Mapping[str, tuple[tuple[int, int], ...]],
) -> dict[str, list[dict[str, Any]]]:
    """The relatives coloured across ``[region_start, region_end)``, one stretch of the
    chromosome, by IBD matching outward from the core's parents: each one's blocks there.
    ``one_copy`` holds the men where the stretch is the X between the PARs."""
    out: dict[str, list[dict[str, Any]]] = {}
    # Seed the BFS roots, then colour neighbours by IBD matching.
    # A couple's homologs take the shades of the stored blocks. The one known parent of a donor
    # family has no second parent to orient against: its homologs are named by their number in the
    # file, and its children (the embryos) are read from it as relatives are.
    founders = {
        parent: _shade_assignments(
            origin,
            founder_shade_map(segments_by_name.get(parent, [])) if single_known is None else {0: 0, 1: 1},
        )
        for parent, origin in ((core.father, PATERNAL), (core.mother, MATERNAL))
        if parent
    }
    coloured = {
        parent: ColouredMember(
            name=parent,
            resolver=HomologResolver.from_flat(_one_copy_homologs(homologs) if parent in one_copy else homologs),
            alleles=alleles.get(parent, {}),
        )
        for parent, homologs in founders.items()
    }
    # Another sample of a core parent is no relative: read by the one homolog a relative shares
    # with it, it would count as a person carrying only that one. It stays grey.
    visited = {sample for parent in founders for sample in pedigree.samples_of(parent)}
    if single_known is None:
        visited |= core.children
    line = pedigree.line_of(founders, one_copy)
    kin = pedigree.kin_of(line)

    def blocks_from(
        relative: str, anchor: ColouredMember, unshared: HomologAssignment
    ) -> list[dict[str, Any]] | None:
        return _colour_relative(
            chrom=chrom,
            relative=relative,
            rel_alleles=alleles[relative],
            anchor=anchor,
            unshared=unshared,
            one_copy=one_copy,
            region_start=region_start,
            region_end=region_end,
        )

    frontier = list(founders)
    while frontier:
        anchor_name = frontier.pop(0)
        if not coloured[anchor_name].alleles:
            continue
        for neighbor in sorted(pedigree.neighbors(anchor_name)):
            if neighbor in visited or not alleles.get(neighbor):
                continue
            # From every coloured parent and child of it (an aunt from both grandparents): each tells
            # of the one lane it shares.
            readings = [
                blocks_from(neighbor, anchor, _unshared_homolog(pedigree, neighbor, anchor.name, line - one_copy, kin))
                for anchor in _coloured_persons(pedigree, pedigree.neighbors(neighbor), coloured)
            ]
            claims = [blocks for blocks in readings if blocks is not None]
            if not claims:
                continue
            out[neighbor] = _merge_lane_claims(chrom, claims, region_start, region_end)
            coloured[neighbor] = ColouredMember(
                name=neighbor,
                resolver=HomologResolver.from_blocks(out[neighbor]),
                alleles=alleles[neighbor],
            )
            visited.add(neighbor)
            frontier.append(neighbor)

    # Relatives of unknown degree run AFTER the parent-child BFS finishes, so that every member
    # they can be read from is coloured; nothing is coloured through an unknown-degree relative.
    unknown_degree_candidates = sorted(
        {
            neighbor
            for anchor_name in coloured
            if coloured[anchor_name].alleles
            for neighbor in pedigree.relatives(anchor_name)
        }
    )
    for neighbor in unknown_degree_candidates:
        if neighbor in visited or not alleles.get(neighbor):
            continue
        readings = []
        for anchor in _coloured_persons(pedigree, pedigree.relatives(neighbor), coloured):
            # The one homolog it shares with an embryos' parent is the only one of that parent's it
            # has. Of any other member it may be the parent's own brother, sister or parent.
            unshared = GREY if anchor.name in founders else UNTRACED
            if (neighbor, anchor.name) in parent_or_child or (anchor.name, neighbor) in parent_or_child:
                readings.append(blocks_from(neighbor, anchor, unshared))
                continue
            readings.extend(
                _locus_claim(
                    chrom=chrom,
                    rel_alleles=alleles[neighbor],
                    anchor=anchor,
                    locus=locus,
                    unshared=unshared,
                    region_start=region_start,
                    region_end=region_end,
                    one_copy=neighbor in one_copy,
                )
                for locus in relative_loci.get(neighbor, ())
            )
        claims = [blocks for blocks in readings if blocks is not None]
        if claims:
            out[neighbor] = _merge_lane_claims(chrom, claims, region_start, region_end)
    if single_known is not None:
        for child in core.children & out.keys():
            out[child] = _on_parental_lanes(out[child], single_origin)
    return out


def _coloured_persons(
    pedigree: Pedigree, names: Collection[str], coloured: Mapping[str, ColouredMember]
) -> list[ColouredMember]:
    """The members of ``names`` a relative can be read from (coloured, with genotypes), one sample
    of each person."""
    persons = {
        pedigree.person.get(name, name): coloured[name]
        for name in sorted(names)
        if name in coloured and coloured[name].alleles
    }
    return list(persons.values())


def _unshared_homolog(
    pedigree: Pedigree,
    relative: str,
    anchor: str,
    two_homolog_line: AbstractSet[str],
    kin: AbstractSet[str],
) -> HomologAssignment:
    """What the lane a relative does not share with ``anchor``, its parent or child, holds.
    ``two_homolog_line`` is the embryos' parents and the ancestors their homologs came from, less
    the men where a man has one X; ``kin`` is that line, those men too, and its descendants.

    A child of ``anchor`` has that lane from its other parent. One who is kin to the embryos'
    parents may have given it a homolog of theirs, and nothing ``anchor`` holds tells: the lane is
    unknown. So it is for an aunt read from the grandmother (the grandfather gave the parent a
    homolog too), and for a cousin whose father is the other parent's brother. A son's one X is his
    mother's alone, so there the grandfather is not of the line. A parent outside the family gave
    it none of theirs (a half-aunt's, a half-sibling's, a cousin's), but two children of ``anchor``
    are told apart as half-siblings only where the other parent of each is recorded. The homolog a
    grandparent did not pass on is none of theirs either."""
    if relative in pedigree.parents_of_person(anchor):
        return GREY

    def other_parent(child: str) -> set[str]:
        return pedigree.parents_of_person(child) - pedigree.samples_of(anchor)

    theirs = other_parent(relative)
    if theirs & kin:
        return UNTRACED
    in_line = pedigree.children_of_person(anchor) & two_homolog_line
    half_sibling = theirs and all(other_parent(child) for child in in_line)
    return UNTRACED if in_line and not half_sibling else GREY


def _on_parental_lanes(segments: list[dict[str, Any]], origin: str) -> list[dict[str, Any]]:
    """The blocks of a donor family's child with the known parent's homolog on the lane a couple's
    child has it on (``hap1`` the father's, ``hap2`` the mother's) and the donor's on the other, as
    the phased markers, the marker gates and the tracks read a child. IBD matching colours the lane
    of the child's own phase, which names no parent and may switch along the chromosome without a
    crossover."""
    donor_lane = "hap2" if origin == PATERNAL else "hap1"
    return _merge_adjacent_blocks(
        [
            segment
            if segment[f"{donor_lane}_lineage"] == UNTRANSMITTED
            else {
                **segment,
                "hap1": segment["hap2"],
                "hap2": segment["hap1"],
                "hap1_lineage": segment["hap2_lineage"],
                "hap2_lineage": segment["hap1_lineage"],
            }
            for segment in segments
        ]
    )


def _locus_claim(
    *,
    chrom: str,
    rel_alleles: dict[int, tuple[int, int]],
    anchor: ColouredMember,
    locus: tuple[int, int],
    unshared: HomologAssignment,
    region_start: int,
    region_end: int,
    one_copy: bool,
) -> list[dict[str, Any]] | None:
    """A relative of unknown degree's blocks from the anchor's homolog it shares across
    ``locus`` and its flanks (:func:`_locus_share_blocks`), or None where the flanks do not say
    which, or the anchor's colour of it changes there."""
    shared = relative_share_at_locus(rel_alleles, anchor.alleles, start=locus[0], end=locus[1])
    if shared is None:
        return None
    window = (locus[0] - RELATIVE_LOCUS_FLANK, locus[1] + RELATIVE_LOCUS_FLANK)
    colour = _colour_across(anchor.resolver, shared, *window)
    if colour is None or not colour.is_founder:
        return None
    return _locus_share_blocks(
        chrom=chrom,
        rel_alleles=rel_alleles,
        anc_alleles=anchor.alleles,
        anchor_homolog=shared,
        colour=colour,
        window=window,
        unshared=unshared,
        region_start=region_start,
        region_end=region_end,
        one_copy=one_copy,
    )


def _colour_relative(
    *,
    chrom: str,
    relative: str,
    rel_alleles: dict[int, tuple[int, int]],
    anchor: ColouredMember,
    unshared: HomologAssignment,
    one_copy: frozenset[str],
    region_start: int,
    region_end: int,
) -> list[dict[str, Any]] | None:
    """A relative's blocks from a coloured anchor it is the parent or child of, or None when
    the two are not read to share a haplotype; ``unshared`` is the homolog on the lane it does
    not share (:func:`_unshared_homolog`). Two men (``one_copy``) share no X; a man and a member
    with two X's are read from the runs of her homolog he carries (``one_copy_share_runs``); two
    members with two copies as on the autosomes."""
    relative_one, anchor_one = relative in one_copy, anchor.name in one_copy
    if relative_one and anchor_one:
        return None
    if relative_one or anchor_one:
        two_copies, man = (anchor.alleles, rel_alleles) if relative_one else (rel_alleles, anchor.alleles)
        runs = one_copy_share_runs(two_copies, man, start=region_start)
        if runs is None:
            return None
        return _one_copy_relative_blocks(
            chrom=chrom,
            runs=runs,
            relative_has_one_copy=relative_one,
            anchor_homologs=anchor.resolver,
            unshared=unshared,
            region_start=region_start,
            region_end=region_end,
        )
    match = match_shared_homolog(rel_alleles, anchor.alleles)
    if match is None:
        return None
    return _segment_relative_blocks(
        chrom=chrom,
        positions=sorted(pos for pos in rel_alleles if pos in anchor.alleles),
        rel_alleles=rel_alleles,
        anc_alleles=anchor.alleles,
        # Position-aware anchor colour: if this anchor is itself a relative that
        # crossed over, its resolver hands the next hop the correct shade per
        # position instead of one chromosome-wide shade.
        anchor_homologs=anchor.resolver,
        match=match,
        unshared=unshared,
        region_start=region_start,
        region_end=region_end,
    )


def _normalize_chrom(value: Any) -> str:
    return str(value or "").strip().lower().removeprefix("chr")


def _region_bounds(
    segments_by_name: dict[str, list[dict[str, Any]]],
    genotype_rows: list[tuple[int, list[str], list[str]]],
    chrom: str,
    region_start: int | None,
    region_end: int | None,
) -> tuple[int, int]:
    """The span to lay relative blocks across. Uses the explicit region when given
    (region-of-interest view); otherwise falls back to the union of stored block
    extents on this chromosome (the whole-chromosome batch view), then to the
    genotype positions."""
    if region_start is not None and region_end is not None and region_end > region_start:
        return int(region_start), int(region_end)
    target = _normalize_chrom(chrom)
    starts: list[int] = []
    ends: list[int] = []
    for segments in segments_by_name.values():
        for seg in segments:
            if target and _normalize_chrom(seg.get("chr")) not in (target, ""):
                continue
            starts.append(int(seg["start"]))
            ends.append(int(seg["end"]))
    if genotype_rows:
        positions = [row[0] for row in genotype_rows]
        starts.append(min(positions))
        ends.append(max(positions) + 1)
    if not starts or not ends:
        return 0, 0
    return min(starts), max(ends)


def _tag_segments(
    segments: list[dict[str, Any]],
    hap1_lineage: str,
    hap2_lineage: str,
) -> list[dict[str, Any]]:
    tagged: list[dict[str, Any]] = []
    for seg in segments:
        new = dict(seg)
        new["hap1_lineage"] = hap1_lineage
        new["hap2_lineage"] = hap2_lineage
        tagged.append(new)
    return tagged


def _unknown_block(chrom: str, start: int, end: int) -> dict[str, Any]:
    """A block of both lanes grey (unknown) across ``[start, end)``, where a relative was not
    read: a stretch of chrX, or the region past a truncated genotype fetch, so that a coloured
    block never extends beyond the data that confirmed it."""
    return _homolog_block(chrom, start, end, UNTRACED, UNTRACED)


def _founder_parent_blocks(
    chrom: str, origin: str, start: int, end: int, *, one_copy: bool = False
) -> list[dict[str, Any]]:
    """Display block for a single-parent family's one known parent: its two raw
    homologs as a dark (hap1='0') and light (hap2='1') lane of ``origin`` colour,
    spanning ``[start, end)``. The absolute dark/light labels are arbitrary (the raw
    GLIMPSE phasing); consistency is what matters, and the affected grandparent
    identifies which homolog carries the disease. A man's ``one_copy`` X is his homolog 0,
    dark on both lanes."""
    return [
        _homolog_block(
            chrom, start, end, HomologAssignment(origin, 0), HomologAssignment(origin, 0 if one_copy else 1)
        )
    ]


def _grey_remaining(
    result: dict[str, list[dict[str, Any]] | None],
    segments_by_name: dict[str, list[dict[str, Any]]],
) -> dict[str, list[dict[str, Any]]]:
    """Any member still without lineage (a relative we couldn't place) keeps its stored
    segments, both lanes tagged ``unknown`` (rendered grey) — never mis-coloured."""
    final: dict[str, list[dict[str, Any]]] = {}
    for name, segs in result.items():
        if segs is not None:
            final[name] = segs
            continue
        stored = segments_by_name.get(name, [])
        final[name] = _tag_segments(stored, UNKNOWN, UNKNOWN)
    return final
