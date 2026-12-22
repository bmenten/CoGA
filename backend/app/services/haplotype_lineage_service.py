"""Pedigree-aware haplotype lineage colouring orchestration.

Propagates founder haplotype colours outward through the pedigree from the nuclear core
(``haplotype_pedigree``) using IBD homolog matching and recombination smoothing
(``haplotype_ibd_matching``). Pure (no DB/IO): callers in ``haplotype_view_service`` handle fetching.
"""

from __future__ import annotations

import logging
from typing import Any, Collection, Mapping

from .data_scope import is_autosome
from .haplotype_ibd_matching import (
    GREY,
    RELATIVE_LOCUS_FLANK,
    ColouredMember,
    HomologAssignment,
    HomologResolver,
    MatchResult,
    _anchor_index_pins,
    _collapse_assignment_runs,
    _colour_across,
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


def _core_homologs(
    name: str,
    core: NuclearCore,
    father_shade: dict[int, int],
    mother_shade: dict[int, int],
) -> dict[int, HomologAssignment]:
    """Raw homolog -> assignment for a nuclear-core *parent* (used as an anchor).

    Children are deliberately not exposed as anchors: their raw homolog order is
    not trivially origin-labelled, and every relative of interest connects to the
    core through a parent or grandparent, not through a proband's own child.

    A founder shade is read from the parent's stored blocks. If a shade is missing
    for a homolog (no stored block resolved it on this chromosome), we must NOT fall
    back to the raw homolog index — that silently invents an orientation and can
    flip dark/light. Instead the unresolved homolog is greyed, so a relative whose
    shared homolog maps to it inherits grey rather than a guessed colour."""
    if name == core.father:
        return _shade_assignments(PATERNAL, father_shade)
    if name == core.mother:
        return _shade_assignments(MATERNAL, mother_shade)
    return {}


def _shade_assignments(origin: str, shade: dict[int, int]) -> dict[int, HomologAssignment]:
    """Per raw homolog, a founder assignment when the shade is known, else GREY.

    Never defaults a missing shade to the raw index (which would fabricate an
    orientation); an unresolved founder homolog stays grey."""
    out: dict[int, HomologAssignment] = {}
    for i in (0, 1):
        value = shade.get(i)
        out[i] = HomologAssignment(origin, value) if value in (0, 1) else GREY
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
    core = identify_core(pedigree, holding={name for name, segments in segments_by_name.items() if segments})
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
            segs = segs + [_grey_tail_block(chrom, eff_end, region_full_end)]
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
    coloured: dict[str, ColouredMember] = {}
    # Another sample of a core parent is no relative: read by the one homolog a relative shares
    # with it, it would count as a person carrying only that one. It stays grey.
    visited = {sample for parent in (core.father, core.mother) if parent for sample in pedigree.samples_of(parent)}
    if single_known is None:
        father_shade = founder_shade_map(segments_by_name.get(core.father or "", []))
        mother_shade = founder_shade_map(segments_by_name.get(core.mother or "", []))
        parents = [parent for parent in (core.father, core.mother) if parent]
        for parent in parents:
            homologs = _core_homologs(parent, core, father_shade, mother_shade)
            coloured[parent] = ColouredMember(
                name=parent,
                homologs=_one_copy_homologs(homologs) if parent in one_copy else homologs,
                alleles=alleles.get(parent, {}),
            )
        frontier = list(parents)
        visited |= core.children
    else:
        # Single-parent (donor) family: root at the one known parent. Its two raw
        # GLIMPSE homologs are the founders (one per grandparent), grounded by raw
        # homolog index — there is no second parent to orient against, and the
        # affected grandparent identifies which homolog carries the disease. The
        # embryos are this root's children, so the BFS IBD-matches them: the
        # known-parent-derived lane is coloured and the donor lane greyed automatically.
        homologs = {i: HomologAssignment(single_origin, i) for i in (0, 1)}
        coloured[single_known] = ColouredMember(
            name=single_known,
            homologs=_one_copy_homologs(homologs) if single_known in one_copy else homologs,
            alleles=alleles.get(single_known, {}),
        )
        frontier = [single_known]
    while frontier:
        anchor_name = frontier.pop(0)
        anchor = coloured.get(anchor_name)
        if anchor is None or not anchor.alleles:
            continue
        for neighbor in sorted(pedigree.neighbors(anchor_name)):
            if neighbor in visited or neighbor in coloured:
                continue
            rel_alleles = alleles.get(neighbor, {})
            if not rel_alleles:
                continue
            read = _colour_relative(
                chrom=chrom,
                relative=neighbor,
                rel_alleles=rel_alleles,
                anchor=anchor,
                one_copy=one_copy,
                region_start=region_start,
                region_end=region_end,
            )
            if read is None:
                continue
            segs, assignment, rel_resolver = read
            out[neighbor] = segs
            coloured[neighbor] = ColouredMember(
                name=neighbor,
                homologs=assignment,
                alleles=rel_alleles,
                resolver=rel_resolver,
            )
            visited.add(neighbor)
            frontier.append(neighbor)

    # Relatives of unknown degree run AFTER the parent-child BFS finishes so every
    # parent-child member is already coloured and ``linked`` sees all coloured anchors
    # deterministically; nothing is coloured through an unknown-degree relative.
    unknown_degree_candidates = sorted(
        {
            neighbor
            for anchor_name in coloured
            if coloured[anchor_name].alleles
            for neighbor in pedigree.relatives(anchor_name)
        }
    )
    for neighbor in unknown_degree_candidates:
        if neighbor in visited or neighbor in coloured:
            continue
        rel_alleles = alleles.get(neighbor, {})
        if not rel_alleles:
            continue
        linked = [
            name
            for name in sorted(pedigree.relatives(neighbor))
            if name in coloured and coloured[name].alleles
        ]
        if not linked:
            continue
        visited.add(neighbor)
        claims: list[list[dict[str, Any]]] = []
        for name in linked:
            anchor_member = coloured[name]
            if (neighbor, name) in parent_or_child or (name, neighbor) in parent_or_child:
                read = _colour_relative(
                    chrom=chrom,
                    relative=neighbor,
                    rel_alleles=rel_alleles,
                    anchor=anchor_member,
                    one_copy=one_copy,
                    region_start=region_start,
                    region_end=region_end,
                )
                if read is not None:
                    claims.append(read[0])
                continue
            for start, end in relative_loci.get(neighbor, ()):
                claim = _locus_claim(
                    chrom=chrom,
                    rel_alleles=rel_alleles,
                    anchor=anchor_member,
                    locus=(start, end),
                    region_start=region_start,
                    region_end=region_end,
                    one_copy=neighbor in one_copy,
                )
                if claim is not None:
                    claims.append(claim)
        if not claims:
            continue
        out[neighbor] = (
            claims[0] if len(claims) == 1 else _merge_lane_claims(chrom, claims, region_start, region_end)
        )
    return out


def _locus_claim(
    *,
    chrom: str,
    rel_alleles: dict[int, tuple[int, int]],
    anchor: ColouredMember,
    locus: tuple[int, int],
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
    colour = _colour_across(anchor.homolog_resolver(), shared, *window)
    if colour is None or not colour.is_founder:
        return None
    return _locus_share_blocks(
        chrom=chrom,
        rel_alleles=rel_alleles,
        anc_alleles=anchor.alleles,
        anchor_homolog=shared,
        colour=colour,
        window=window,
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
    one_copy: frozenset[str],
    region_start: int,
    region_end: int,
) -> tuple[list[dict[str, Any]], dict[int, HomologAssignment], HomologResolver] | None:
    """A relative's blocks, global assignment and resolver from a coloured anchor it is the
    parent or child of, or None when the two are not read to share a haplotype. Two men
    (``one_copy``) share no X; a man and a member with two X's are read from the runs of
    her homolog he carries (``one_copy_share_runs``); two members with two copies as on the
    autosomes."""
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
            anchor_homologs=anchor.homolog_resolver(),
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
        # position instead of one chromosome-wide shade (fix H3).
        anchor_homologs=anchor.homolog_resolver(),
        match=match,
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


def _grey_tail_block(chrom: str, start: int, end: int) -> dict[str, Any]:
    """A single grey (untransmitted) block spanning ``[start, end)`` — used to cover a
    region with no genotype evidence (e.g. past a truncated per-chromosome fetch) so a
    coloured relative block never extends beyond the data that confirmed it."""
    return {
        "chr": chrom,
        "start": int(start),
        "end": int(end),
        "ps": None,
        "hap1": "0",
        "hap2": "0",
        "hap1_lineage": UNTRANSMITTED,
        "hap2_lineage": UNTRANSMITTED,
    }


def _unknown_block(chrom: str, start: int, end: int) -> dict[str, Any]:
    """A block of both lanes grey (unknown) across ``[start, end)``: a stretch of chrX where
    a relative coloured in another one was not read."""
    return {**_grey_tail_block(chrom, start, end), "hap1_lineage": UNKNOWN, "hap2_lineage": UNKNOWN}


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
        {
            "chr": chrom,
            "start": int(start),
            "end": int(end),
            "ps": None,
            "hap1": "0",
            "hap2": "0" if one_copy else "1",
            "hap1_lineage": origin,
            "hap2_lineage": origin,
        }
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
