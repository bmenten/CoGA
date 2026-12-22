"""Identity-by-descent (IBD) homolog matching, recombination smoothing, and relative block segmentation."""

from __future__ import annotations

import bisect
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

from .data_scope import is_autosome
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
    _alleles_by_member,
)
from .same_individual import links_per_person, same_individual_pairs

# --- IBD homolog matching -----------------------------------------------------

@dataclass(frozen=True, slots=True)
class HomologAssignment:
    """The colour identity of a single homolog: an origin + shade, or grey."""

    origin: str  # PATERNAL / MATERNAL / UNTRANSMITTED / UNKNOWN
    shade: int | None  # 0/1 for coloured lanes; None for grey

    @property
    def is_founder(self) -> bool:
        return self.origin in (PATERNAL, MATERNAL) and self.shade is not None


# A homolog that is none of the parents', and one nothing tells of: it may be either of a parent's.
GREY = HomologAssignment(origin=UNTRANSMITTED, shade=None)
UNTRACED = HomologAssignment(origin=UNKNOWN, shade=None)


def _homolog_block(
    chrom: str, start: int, end: int, hap1: HomologAssignment, hap2: HomologAssignment
) -> dict[str, Any]:
    """A lineage-tagged block across ``[start, end)`` with each lane's homolog."""
    return {
        "chr": chrom,
        "start": int(start),
        "end": int(end),
        "ps": None,
        "hap1": str(hap1.shade or 0),
        "hap2": str(hap2.shade or 0),
        "hap1_lineage": hap1.origin,
        "hap2_lineage": hap2.origin,
    }


def _lane_homolog(block: dict[str, Any], lane: str) -> HomologAssignment:
    """The homolog a lane of a lineage-tagged block names (:func:`_homolog_block`)."""
    origin = block[f"{lane}_lineage"]
    return HomologAssignment(origin, int(block[lane]) if origin in (PATERNAL, MATERNAL) else None)


@dataclass(slots=True)
class HomologResolver:
    """Position-aware lookup of an anchor's homolog colour.

    A founder (nuclear-core parent) has a genome-stable colour per raw homolog, so
    its resolver is built from a flat ``{idx: assignment}`` map. A *relative* used as
    a downstream anchor may itself have crossed over mid-chromosome, so the founder
    colour carried by one of its raw homologs *changes with position*; its resolver
    is built from per-homolog runs ``{idx: [(start_pos, assignment), ...]}``, read off its
    blocks (:meth:`from_blocks`). Resolving by position is what lets a 3rd-
    generation relative track the 2nd-generation anchor's crossover instead of
    inheriting one wrong shade across the whole region."""

    # raw homolog index (0/1) -> runs [(start_pos, assignment), ...], ascending by start.
    runs: dict[int, list[tuple[int, HomologAssignment]]]

    @classmethod
    def from_flat(cls, homologs: dict[int, HomologAssignment]) -> "HomologResolver":
        """A position-independent resolver (founders, or a plain test fixture)."""
        return cls(runs={idx: [(0, a)] for idx, a in homologs.items()})

    @classmethod
    def from_blocks(cls, blocks: list[dict[str, Any]]) -> "HomologResolver":
        """A relative's resolver, from its lineage-tagged blocks in position order: lane ``hap1``
        is its raw homolog 0, ``hap2`` its raw homolog 1."""
        return cls(
            runs={
                idx: _collapse_assignment_runs(
                    [(int(block["start"]), _lane_homolog(block, lane)) for block in blocks]
                )
                for idx, lane in ((0, "hap1"), (1, "hap2"))
            }
        )

    def at(self, idx: int, pos: int) -> HomologAssignment:
        runs = self.runs[idx]
        value = runs[0][1]
        for start, assignment in runs:
            if start <= pos:
                value = assignment
            else:
                break
        return value


@dataclass(slots=True)
class ColouredMember:
    """A member whose homologs have been assigned colours, usable as an anchor to
    colour its pedigree neighbours."""

    name: str
    # Position-aware homolog colour: flat for a founder; for a relative its per-segment
    # crossover runs, so the NEXT hop reads the correct shade at each position.
    resolver: HomologResolver
    # pos -> (allele0, allele1) phased genotype, for IBD matching
    alleles: dict[int, tuple[int, int]]


@dataclass(slots=True)
class MatchResult:
    relative_idx: int
    anchor_idx: int
    informative: int
    confidence: float


def _homolog_consistency(
    who: dict[int, tuple[int, int]],
    other: dict[int, tuple[int, int]],
    het_positions: list[int],
) -> tuple[tuple[float, float], int]:
    """For each homolog of ``who``, the fraction of *phase-informative* sites where
    that allele is the one ``other`` carries.

    Phase-informative here means a directional opposite-zygosity site: ``who`` is
    heterozygous (the candidate ``het_positions``) **and** ``other`` is homozygous.
    At such a site exactly one of ``who``'s homologs carries ``other``'s single
    allele, so the homolog ``who`` transmitted to (or inherited from) ``other``
    scores ~1.0 while the other scores ~0.0 — a clean directional signal.

    Biallelic *double-het* sites (both individuals heterozygous) are deliberately
    excluded: there both of ``who``'s alleles are present in ``other``, so both
    homologs would score 1.0, carrying no transmission information and inflating
    confidence on het-rich imputed data (the false-match failure mode for
    unrelated / mislabelled samples). This mirrors how PLINK/Haplarithmisis
    restrict IBD scoring to informative sites.

    Returns ``((cons0, cons1), n_informative)`` so callers can apply a density gate
    on the number of informative sites actually used.
    """
    present = [0, 0]
    informative = 0
    for pos in het_positions:
        o = other[pos]
        if o[0] != o[1]:
            continue  # double-het: not phase-informative, no transmission direction
        w = who[pos]
        informative += 1
        for idx in (0, 1):
            if w[idx] == o[0]:
                present[idx] += 1
    if informative == 0:
        return (0.0, 0.0), 0
    return (present[0] / informative, present[1] / informative), informative


def match_shared_homolog(
    relative_alleles: dict[int, tuple[int, int]],
    anchor_alleles: dict[int, tuple[int, int]],
) -> MatchResult | None:
    """Confirm a parent-child sharing and identify each side's shared homolog.

    Of the relative and the anchor, the one that did not recombine to connect them
    has a homolog present in the other at ~every informative site; that side
    resolves cleanly (consistency ~1.0) and confirms the relationship. The other
    side may have recombined mid-chromosome (its homologs then split ~50/50) — that
    is fine here, the returned index is only a seed and the per-block pin
    segmentation tracks where it switches.

    Returns ``None`` unless a side resolves *clearly and asymmetrically*: its shared
    homolog must score above ``MIN_SHARED_CONSISTENCY`` AND out-score the other
    homolog by at least ``MIN_HOMOLOG_MARGIN`` (a directional signal, not two
    symmetrically-high double-het scores), over enough informative sites both in
    absolute count (``MIN_INFORMATIVE_SITES``) and in per-Mb density
    (``MIN_INFORMATIVE_PER_MB``). These guard against false confirms on het-rich
    imputed data from unrelated / mislabelled samples.
    """
    shared_pos = [pos for pos in relative_alleles if pos in anchor_alleles]
    if not shared_pos:
        return None
    rel_het = [pos for pos in shared_pos if relative_alleles[pos][0] != relative_alleles[pos][1]]
    anc_het = [pos for pos in shared_pos if anchor_alleles[pos][0] != anchor_alleles[pos][1]]

    rel_cons, rel_informative = _homolog_consistency(relative_alleles, anchor_alleles, rel_het)
    anc_cons, anc_informative = _homolog_consistency(anchor_alleles, relative_alleles, anc_het)

    relative_idx = 0 if rel_cons[0] >= rel_cons[1] else 1
    anchor_idx = 0 if anc_cons[0] >= anc_cons[1] else 1

    # Span over which informative sites are spread, for the per-Mb density floor.
    span_bp = max(shared_pos) - min(shared_pos)
    span_mb = max(span_bp, 1) / 1_000_000

    # Each side is a candidate; pick the better-supported one, but only if it clears
    # all gates. A side qualifies only with a clear winner→loser margin (rejects the
    # symmetric double-het inflation), enough informative sites, and enough density.
    def _side(cons: tuple[float, float], idx: int, informative: int) -> tuple[float, float] | None:
        chosen, sibling = cons[idx], cons[1 - idx]
        if informative < MIN_INFORMATIVE_SITES:
            return None
        if informative / span_mb < MIN_INFORMATIVE_PER_MB:
            return None
        if chosen < MIN_SHARED_CONSISTENCY:
            return None
        if chosen - sibling < MIN_HOMOLOG_MARGIN:
            return None
        return chosen, chosen - sibling

    rel_side = _side(rel_cons, relative_idx, rel_informative)
    anc_side = _side(anc_cons, anchor_idx, anc_informative)
    if rel_side is None and anc_side is None:
        return None

    # Confidence is the consistency of whichever qualifying side resolved most cleanly.
    confidence = max(
        rel_side[0] if rel_side is not None else 0.0,
        anc_side[0] if anc_side is not None else 0.0,
    )
    return MatchResult(
        relative_idx=relative_idx,
        anchor_idx=anchor_idx,
        informative=max(rel_informative, anc_informative),
        confidence=confidence,
    )


# --- recombination-aware segmentation -----------------------------------------

def _pin_shared_index(
    het_alleles: tuple[int, int],
    hom_allele: int,
) -> int | None:
    """At a site where one individual is heterozygous and the other homozygous for
    ``hom_allele``, the shared homolog of the heterozygous individual is the one
    carrying ``hom_allele`` (the allele that was transmitted). Returns that homolog
    index, or ``None`` if both of its alleles equal ``hom_allele`` (not
    distinguishing)."""
    matches = [idx for idx in (0, 1) if het_alleles[idx] == hom_allele]
    return matches[0] if len(matches) == 1 else None


def _relative_index_pins(
    positions: list[int],
    rel_alleles: dict[int, tuple[int, int]],
    anc_alleles: dict[int, tuple[int, int]],
) -> list[tuple[int, int]]:
    """Per position, which *relative* homolog is the shared one — pinned at sites
    where the relative is het and the anchor is homozygous."""
    pins: list[tuple[int, int]] = []
    for pos in positions:
        r0, r1 = rel_alleles[pos]
        a0, a1 = anc_alleles[pos]
        if r0 != r1 and a0 == a1:
            idx = _pin_shared_index((r0, r1), a0)
            if idx is not None:
                pins.append((pos, idx))
    return pins


def _anchor_index_pins(
    positions: list[int],
    rel_alleles: dict[int, tuple[int, int]],
    anc_alleles: dict[int, tuple[int, int]],
) -> list[tuple[int, int]]:
    """Per position, which *anchor* homolog is the shared one — pinned at sites
    where the anchor is het and the relative is homozygous."""
    pins: list[tuple[int, int]] = []
    for pos in positions:
        r0, r1 = rel_alleles[pos]
        a0, a1 = anc_alleles[pos]
        if a0 != a1 and r0 == r1:
            idx = _pin_shared_index((a0, a1), r0)
            if idx is not None:
                pins.append((pos, idx))
    return pins


def _smooth_runs(
    pins: list[tuple[int, int]],
    *,
    fallback: int,
    start_pos: int,
) -> list[tuple[int, int]]:
    """Collapse a noisy sequence of index pins into runs ``[(run_start, idx), ...]``.

    The first run is seeded from the value of the *first pin* (so the chromosome
    *start* is read from local evidence, not from a possibly-arbitrary global seed
    — the side that recombined has no meaningful genome-wide index). A switch away
    from the current index is only committed once the contradicting pins form a run
    of at least ``LINEAGE_SWITCH_MIN_MARKERS`` markers spanning at least
    ``LINEAGE_SWITCH_MIN_SPAN`` bases — so a real crossover splits the track but
    isolated noise does not. Seeding from the first pin (rather than a fixed
    head-window majority vote) keeps the seed *symmetric* with the switch
    criterion: a short leading tract followed by a sustained switch is read as
    ``seed -> switch`` (both crossovers represented) instead of being swallowed
    into the seed and hiding the early breakpoint. Any stray leading pins are
    corrected by the same commit logic, since the first *sustained* run forces a
    committed switch. Within a region of interest (few pins) this yields a single
    run, exactly the no-recombination case."""
    if not pins:
        return [(start_pos, fallback)]
    # Seed from the majority of a short head window (up to 5 pins) so one stray noisy
    # pin at the chromosome start does not flip the leading tract, while preserving
    # genuine short leading tracts (<50 pins) before an early crossover.
    head = [idx for _, idx in pins[:5]]
    initial = max(dict.fromkeys(head), key=head.count)
    runs: list[tuple[int, int]] = [(start_pos, initial)]
    current = initial
    pending_idx: int | None = None
    pending_start = 0
    pending_last = 0
    pending_count = 0
    # Tolerate isolated single-pin noise inside a sustained crossover run; reset only
    # after 2 consecutive pins reverting to ``current``.
    interrupts = 0
    for pos, idx in pins:
        if idx == current:
            if pending_idx is not None:
                interrupts += 1
                if interrupts >= 2:
                    pending_idx = None
                    pending_count = 0
                    interrupts = 0
            continue
        interrupts = 0
        if pending_idx == idx:
            pending_count += 1
            pending_last = pos
        else:
            pending_idx = idx
            pending_start = pos
            pending_last = pos
            pending_count = 1
        if pending_count >= LINEAGE_SWITCH_MIN_MARKERS and pending_last - pending_start >= LINEAGE_SWITCH_MIN_SPAN:
            runs.append((pending_start, idx))
            current = idx
            pending_idx = None
            pending_count = 0
            interrupts = 0
    return runs


def _runs_value_at(runs: list[tuple[int, int]], pos: int) -> int:
    value = runs[0][1]
    for start, idx in runs:
        if start <= pos:
            value = idx
        else:
            break
    return value


def _any_pos_in_range(sorted_positions: list[int], start: int, end: int) -> bool:
    """True if any position in the ascending ``sorted_positions`` lies in ``[start, end)``.

    Used to check whether a relative-block segment is backed by at least one
    anchor-informative pin; a segment with none has a guessed (coin-flip) anchor
    shade and must be greyed rather than coloured a definite founder shade."""
    lo = bisect.bisect_left(sorted_positions, start)
    return lo < len(sorted_positions) and sorted_positions[lo] < end


def _collapse_assignment_runs(
    runs: list[tuple[int, HomologAssignment]],
) -> list[tuple[int, HomologAssignment]]:
    """Drop consecutive runs that carry the same colour (origin + shade), keeping the
    earliest start — so a homolog's run list only records *real* colour changes."""
    collapsed: list[tuple[int, HomologAssignment]] = []
    for start, assignment in runs:
        if collapsed:
            prev = collapsed[-1][1]
            if prev.origin == assignment.origin and prev.shade == assignment.shade:
                continue
        collapsed.append((start, assignment))
    return collapsed


def _segment_relative_blocks(
    *,
    chrom: str,
    positions: list[int],
    rel_alleles: dict[int, tuple[int, int]],
    anc_alleles: dict[int, tuple[int, int]],
    anchor_homologs: HomologResolver,
    match: MatchResult,
    unshared: HomologAssignment,
    region_start: int,
    region_end: int,
) -> list[dict[str, Any]]:
    """Build recombination-segmented, lineage-tagged blocks for one relative on one
    chromosome.

    Two independent step functions are recovered from the genotypes: which
    *relative* homolog is shared (switches when the relative transmits a recombinant
    to the anchor — an upstream crossover) and which *anchor* homolog is shared
    (switches when the anchor transmits a recombinant to the relative — a downstream
    crossover). At every base the shared relative lane takes the anchor's colour for the
    matched anchor homolog; the other lane is ``unshared``. Adjacent blocks with the same
    colouring are merged.

    The anchor's colour is resolved *per position*: ``anchor_homologs`` is a
    :class:`HomologResolver`, whose colour for a raw homolog changes mid-chromosome when
    the anchor itself crossed over (a founder's is flat: ``HomologResolver.from_flat``)."""
    rel_runs = _smooth_runs(
        _relative_index_pins(positions, rel_alleles, anc_alleles),
        fallback=match.relative_idx,
        start_pos=region_start,
    )
    anchor_pins = _anchor_index_pins(positions, rel_alleles, anc_alleles)
    anc_runs = _smooth_runs(
        anchor_pins,
        fallback=match.anchor_idx,
        start_pos=region_start,
    )
    # Positions where the anchor-informative sites actually pin WHICH founder homolog
    # the relative shares. Where no such pin exists, ``anc_idx`` is only the coin-flip
    # ``match.anchor_idx`` fallback (e.g. only the relative side resolved the match, so
    # every site where the founder is het is a double-het carrying no transmission
    # direction). Trusting it would paint the shared lane with an arbitrary founder
    # shade (dark vs light blue) — a wrong dominant signature. So the shared lane of a
    # segment with no supporting anchor pin is unknown rather than coloured.
    anchor_pin_positions = sorted(pos for pos, _ in anchor_pins)
    raw_blocks: list[dict[str, Any]] = []
    for start, end in _segment_spans(
        [rel_runs, anc_runs, *anchor_homologs.runs.values()], region_start, region_end
    ):
        shared = (
            anchor_homologs.at(_runs_value_at(anc_runs, start), start)
            if _any_pos_in_range(anchor_pin_positions, start, end)
            else UNTRACED
        )
        lanes = (shared, unshared) if _runs_value_at(rel_runs, start) == 0 else (unshared, shared)
        raw_blocks.append(_homolog_block(chrom, start, end, *lanes))
    return _merge_adjacent_blocks(raw_blocks)


def _segment_spans(
    step_functions: Iterable[Sequence[tuple[int, Any]]], region_start: int, region_end: int
) -> list[tuple[int, int]]:
    """The spans of ``[region_start, region_end)`` over which none of the step functions (runs
    ``[(run_start, value), ...]``) changes. An anchor's colour is one of them: it may itself be a
    relative that crossed over, and sampling its colour once would drop that crossover for this
    relative and every one read from it."""
    starts = sorted(
        {region_start}
        | {start for runs in step_functions for start, _ in runs if region_start < start < region_end}
    )
    return list(zip(starts, [*starts[1:], region_end]))


def _merge_adjacent_blocks(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for block in blocks:
        if merged and _same_colouring(merged[-1], block) and merged[-1]["end"] == block["start"]:
            merged[-1]["end"] = block["end"]
        else:
            merged.append(block)
    return merged


def _same_colouring(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return all(a[k] == b[k] for k in ("hap1", "hap2", "hap1_lineage", "hap2_lineage"))


# --- the X between the PARs ---------------------------------------------------------------------
#
# A man has one X there. Of a man and a member with two X's who are parent and child, his X is
# one of hers: one of her homologs whole when he is her father, a mosaic of the two, switching
# at her crossovers, when he is her son. At each site where she is heterozygous his allele
# names the homolog it lies on (a pin); smoothed by the rule the autosomes' runs follow, the
# pins give the homolog he shares, run by run, whichever of the two is the parent. The test
# the autosomes use cannot read a son: he has no heterozygous site, and her side splits at her
# crossovers. So the pair is read from the runs: they must agree with nearly every pin, over
# enough pins, as only his true share does (an unrelated man's allele names one of her
# homologs at random, and the runs then agree with about half the pins).


def one_copy_share_runs(
    two_copies: dict[int, tuple[int, int]],
    one_copy: dict[int, tuple[int, int]],
    *,
    start: int,
) -> list[tuple[int, int]] | None:
    """Which homolog of a member with two X's (``two_copies``) a man (``one_copy``) carries,
    as runs ``[(run_start, homolog), ...]`` from ``start``; None unless they share one along
    the stretch. The pins must number at least ``MIN_INFORMATIVE_SITES``, at a density of at
    least ``MIN_INFORMATIVE_PER_MB``, and the runs must agree with at least
    ``MIN_SHARED_CONSISTENCY`` of them."""
    pins: list[tuple[int, int]] = []
    for pos in sorted(pos for pos in two_copies if pos in one_copy):
        a0, a1 = two_copies[pos]
        if a0 == a1:
            continue
        idx = _pin_shared_index((a0, a1), one_copy[pos][0])
        if idx is not None:
            pins.append((pos, idx))
    if len(pins) < MIN_INFORMATIVE_SITES:
        return None
    span_mb = max(pins[-1][0] - pins[0][0], 1) / 1_000_000
    if len(pins) / span_mb < MIN_INFORMATIVE_PER_MB:
        return None
    runs = _smooth_runs(pins, fallback=pins[0][1], start_pos=start)
    agreeing = sum(1 for pos, idx in pins if _runs_value_at(runs, pos) == idx)
    if agreeing < MIN_SHARED_CONSISTENCY * len(pins):
        return None
    return runs


def _one_copy_relative_blocks(
    *,
    chrom: str,
    runs: list[tuple[int, int]],
    relative_has_one_copy: bool,
    anchor_homologs: HomologResolver,
    unshared: HomologAssignment,
    region_start: int,
    region_end: int,
) -> list[dict[str, Any]]:
    """A relative's blocks on the X between the PARs, where one of it and its anchor is a man:
    ``runs`` (``one_copy_share_runs``) name the homolog of the one with two X's that he
    carries, run by run.

    A relative that is the man carries the anchor's homolog of each run: his one X takes its
    colour, on both lanes, as the views draw a man's one X on one lane of their choosing. A
    relative with two X's carries the anchor's one X on the lane of each run's homolog, which
    takes his colour; her other lane is ``unshared``. The anchor's colour is read per
    position, as ``_segment_relative_blocks`` reads it."""
    raw_blocks: list[dict[str, Any]] = []
    for start, end in _segment_spans([runs, *anchor_homologs.runs.values()], region_start, region_end):
        idx = _runs_value_at(runs, start)
        if relative_has_one_copy:
            lanes = (anchor_homologs.at(idx, start),) * 2
        else:
            # The man's one X is homolog 0 of a coloured man (``_one_copy_homologs``).
            shared = anchor_homologs.at(0, start)
            lanes = (shared, unshared) if idx == 0 else (unshared, shared)
        raw_blocks.append(_homolog_block(chrom, start, end, *lanes))
    return _merge_adjacent_blocks(raw_blocks)


def _one_copy_homologs(homologs: dict[int, HomologAssignment]) -> dict[int, HomologAssignment]:
    """A man's homologs where he has one X: that X, his homolog 0 (the haplotype blocks show
    a father's one X on ``hap1``, his homolog 0), on both."""
    return {0: homologs[0], 1: homologs[0]}


# --- relatives of unknown degree -------------------------------------------------
#
# A member linked to the family by a ``relative`` edge -- related through that member by
# a degree nobody recorded, such as a PGT index known only to be on the mother's side --
# is coloured along the genome when it turns out to be that member's parent or child: when
# it shares one of the member's haplotypes along (nearly) every autosome, which the
# parent-child share test above confirms one chromosome at a time. It is then coloured as
# a parent or child is. A more distant relative shares a haplotype only in stretches, and
# on imputed low-pass genotypes a stretch cannot be found site by site: it cannot be told
# apart from the long runs unrelated people share by state, nor from stretches where a
# sibling shares both haplotypes (in an example family, a model reading such stretches
# site by site called a share at most sites of an unrelated pair and called both
# haplotypes shared at a third of a parent and child's sites). Such a relative is read at
# the region of interest only, as PGT-M reads a distant reference: from the informative
# sites on both sides of it, which must name the same haplotype of the member (see
# ``relative_share_at_locus``); it is grey elsewhere. Both decisions are taken in the
# genome-wide precompute (``bed_service``); the windows read its colours.

# A relative of unknown degree is read as the linked member's parent or child when it
# shares one of the member's haplotypes along at least this share of the autosomes the
# test could read, and the test could read at least this many.
RELATIVE_PARENT_OR_CHILD_MIN_FRACTION = 0.9
RELATIVE_PARENT_OR_CHILD_MIN_CHROMOSOMES = 15


def relative_links(relationship_rows: Iterable[dict[str, Any]]) -> list[tuple[str, str]]:
    """``(member, linked member)`` of each ``relative`` edge: ``sample_id_b`` is related
    through ``sample_id_a``. An edge holds for every sample of each of the two persons."""
    rows = list(relationship_rows)
    links: list[tuple[str, str, None]] = []
    for rel in rows:
        if str(rel.get("relationship_type")) != "relative":
            continue
        linked, member = str(rel.get("sample_id_a") or ""), str(rel.get("sample_id_b") or "")
        if linked and member and linked != member:
            links.append((member, linked, None))
    return [(member, linked) for member, linked, _ in links_per_person(links, same_individual_pairs(rows))]


def relative_link_matches(
    genotype_rows: list[tuple[Any, ...]],
    links: Iterable[tuple[str, str]],
    *,
    chrom: str,
) -> dict[tuple[str, str], bool]:
    """Per link, whether the member shares one of the linked member's haplotypes along
    this chromosome (the parent-child share test). A link the chromosome cannot test --
    not an autosome, or either member without phased genotypes here -- is left out."""
    if not is_autosome(chrom):
        return {}
    alleles = _alleles_by_member(genotype_rows)
    results: dict[tuple[str, str], bool] = {}
    for member, linked in links:
        member_alleles, linked_alleles = alleles.get(member, {}), alleles.get(linked, {})
        if not member_alleles or not linked_alleles:
            continue
        results[(member, linked)] = match_shared_homolog(member_alleles, linked_alleles) is not None
    return results


def parent_or_child_links(counts: dict[tuple[str, str], tuple[int, int]]) -> set[tuple[str, str]]:
    """The links whose member is the linked member's parent or child, from
    ``{link: (autosomes sharing, autosomes tested)}``."""
    return {
        link
        for link, (sharing, tested) in counts.items()
        if tested >= RELATIVE_PARENT_OR_CHILD_MIN_CHROMOSOMES
        and sharing >= RELATIVE_PARENT_OR_CHILD_MIN_FRACTION * tested
    }


# A relative of unknown degree that is not the linked member's parent or child (a sibling,
# an aunt, a cousin) is read at the region of interest only, the way PGT-M reads a distant
# reference: from the informative sites on both sides of the region. On each flank of this
# width, the sites where the member is heterozygous and the relative homozygous (pins) must
# number at least this many, be at least this share of the member's heterozygous sites (in
# a stretch where the relative carries both of the member's haplotypes, nearly none are),
# and name one of the member's haplotypes at least this consistently; both flanks must name
# the same one. On the phased genotypes of an example family's embryo pairs (siblings, whose
# sharing the trios give), this read the shared haplotype at 84% of the loci where one was
# shared, never the other one, and none where none was; it read one at 9 of 5,768 loci
# where the trios give both shared (likely where their reading is off), and at a single
# locus of an unrelated pair, likely a stretch shared from distant ancestry.
RELATIVE_LOCUS_FLANK = 3_000_000
RELATIVE_LOCUS_MIN_PINS = 100
RELATIVE_LOCUS_MIN_PIN_FRACTION = 0.15
RELATIVE_LOCUS_MIN_CONSISTENCY = 0.96


def relative_share_at_locus(
    rel_alleles: dict[int, tuple[int, int]],
    anc_alleles: dict[int, tuple[int, int]],
    *,
    start: int,
    end: int,
) -> int | None:
    """The member's homolog (0 or 1) the relative shares across ``[start, end)``, read
    from both flanks of it, or ``None`` when either flank does not say so clearly."""
    homologs: list[int] = []
    for lo, hi in ((start - RELATIVE_LOCUS_FLANK, start), (end, end + RELATIVE_LOCUS_FLANK)):
        pins = [0, 0]
        heterozygous = 0
        for pos, (a0, a1) in anc_alleles.items():
            if not lo <= pos < hi or a0 == a1:
                continue
            heterozygous += 1
            relative = rel_alleles.get(pos)
            if relative is None or relative[0] != relative[1]:
                continue
            if relative[0] == a0:
                pins[0] += 1
            elif relative[0] == a1:
                pins[1] += 1
        total = pins[0] + pins[1]
        if (
            total < RELATIVE_LOCUS_MIN_PINS
            or total < RELATIVE_LOCUS_MIN_PIN_FRACTION * heterozygous
            or max(pins) < RELATIVE_LOCUS_MIN_CONSISTENCY * total
        ):
            return None
        homologs.append(0 if pins[0] > pins[1] else 1)
    return homologs[0] if homologs[0] == homologs[1] else None


def _colour_across(resolver: HomologResolver, idx: int, start: int, end: int) -> HomologAssignment | None:
    """The colour homolog ``idx`` has throughout ``[start, end)``, or ``None`` where it
    changes there (an anchor that is itself a relative may cross over)."""
    colour = resolver.at(idx, start)
    for run_start, assignment in resolver.runs.get(idx, []):
        if start < run_start < end and assignment != colour:
            return None
    return colour


def _locus_share_blocks(
    *,
    chrom: str,
    rel_alleles: dict[int, tuple[int, int]],
    anc_alleles: dict[int, tuple[int, int]],
    anchor_homolog: int,
    colour: HomologAssignment,
    window: tuple[int, int],
    unshared: HomologAssignment,
    region_start: int,
    region_end: int,
    one_copy: bool = False,
) -> list[dict[str, Any]]:
    """A relative's blocks when it shares the member's homolog ``anchor_homolog`` across
    ``window`` (the region of interest and its flanks): there, the lane carrying it -- the
    one holding that homolog's allele at most of the relative's heterozygous sites -- takes
    the member's colour and the other is ``unshared``; elsewhere both are unknown. A relative
    with ``one_copy`` (a man, on the X between the PARs) carries it on both lanes."""
    lo = min(max(window[0], region_start), region_end)
    hi = max(min(window[1], region_end), lo)
    votes = [0, 0]
    for pos, (r0, r1) in rel_alleles.items():
        if not lo <= pos < hi or r0 == r1 or pos not in anc_alleles:
            continue
        shared = anc_alleles[pos][anchor_homolog]
        if r0 == shared:
            votes[0] += 1
        elif r1 == shared:
            votes[1] += 1
    other = colour if one_copy else unshared
    lanes = (colour, other) if votes[0] >= votes[1] else (other, colour)
    return [
        _homolog_block(chrom, start, end, *homologs)
        for start, end, homologs in (
            (region_start, lo, (UNTRACED, UNTRACED)),
            (lo, hi, lanes),
            (hi, region_end, (UNTRACED, UNTRACED)),
        )
        if start < end
    ]


def _merge_lane_claims(
    chrom: str,
    claims: list[list[dict[str, Any]]],
    region_start: int,
    region_end: int,
) -> list[dict[str, Any]]:
    """One relative's blocks from its colourings (each tells of the lane it shares with one
    member): one per member it is read from, and one per region of interest it is read at. A
    lane takes the colour they give it, else it is untransmitted where one of them says so. A
    lane none of them tells of is unknown, and so is one they give two colours, as nothing
    tells which is right."""
    raw: list[dict[str, Any]] = []
    for start, end in _segment_spans(
        [[(int(block["start"]), None) for block in blocks] for blocks in claims], region_start, region_end
    ):
        here = [block for blocks in claims for block in blocks if block["start"] <= start and end <= block["end"]]
        hap1, hap2 = (_told_homolog({_lane_homolog(block, lane) for block in here}) for lane in ("hap1", "hap2"))
        raw.append(_homolog_block(chrom, start, end, hap1, hap2))
    return _merge_adjacent_blocks(raw)


def _told_homolog(read: set[HomologAssignment]) -> HomologAssignment:
    """The homolog several readings of one lane name together (:func:`_merge_lane_claims`)."""
    coloured = {homolog for homolog in read if homolog.is_founder}
    if len(coloured) == 1:
        return coloured.pop()
    return GREY if GREY in read and not coloured else UNTRACED
