"""Which of a parent's homologs a child inherited along a chromosome, read from its sites.

At each site where it can be read, a child's genotype names the homolog it inherited from a
parent (``haplotype_block_builder._transmitted_parent_haplotype``). Genotyping and imputation
noise makes some sites name the other one, so the homolog is not read site by site. The reading
is the one sequence of homologs that disagrees with the fewest sites, each switch between them
(a crossover, or a switch in the parent's phase) counted as ``SWITCH_PENALTY`` disagreeing
sites. A switch is read where the sites after it name the other homolog by more than that many
over those that do not, and it lies where they begin to: at the first site read on the other
homolog. A stray site, or a short run of them, does not move a switch, nor stop one being read.

A switch within ``SWITCH_PENALTY`` sites of either end of the sites is not read: an end's few
sites on the other homolog do not outweigh it, so the reading takes the homolog of the sites
beyond them up to the end. Where they lead the end's homolog by ``UNREAD_END_MIN_SITES`` or
more, that end is left unread (``unread_ends``).

Pure logic: the block builder reads the children's blocks with it, the stretches those read
through, and the ends they leave unread.
"""

from __future__ import annotations

from typing import Iterable, Sequence

# The disagreeing sites a switch counts as. Calibrated on two PGT families' embryos (not in the
# repository, five each) against the per-site reading of the laboratory's PGT pipeline, over
# every autosome, in the 250 kb bins where at least 10 of its sites read one homolog by 80% or
# more. Of those bins, a penalty of 100 to 200 read 0.84 to 0.89% on the other homolog over both
# families, the fewest; 20 read 1.4% and 500 read 1.5%. Of 100 to 200, 100 reads the family whose
# embryos are clean best (0.50%; 20 reads 0.38% there, but 2.8% in the family with noisy
# embryos, which it splits into thousands of short blocks).
SWITCH_PENALTY = 100

# How many more of an end's sites must name the other homolog than the end's own for the end to
# be left unread (``unread_ends``). Sites that name the other homolog by error lead an end's own
# by this many, from the end on, at a rate of (e / (1 - e)) ** 6 for a share e of such sites: under
# two ends in a million at 10%, the share above which the marker gate leaves an embryo uncalled
# (``pgt_embryo_qc.MAX_MARKER_DISCORDANCE``). A crossover closer to the end is not seen.
UNREAD_END_MIN_SITES = 6


def homolog_segments(homologs: Sequence[int]) -> list[tuple[int, int]]:
    """The reading of ``homologs`` (0 or 1, one per site in position order) that disagrees
    with the fewest sites, each switch counting as ``SWITCH_PENALTY`` of them: its segments,
    each as the index of its first site and its homolog. Of two readings that disagree with
    as many, the one that keeps its homolog longer, and then the one that starts on 0."""
    if not homologs:
        return []
    penalty = SWITCH_PENALTY
    # The fewest disagreeing sites of a reading up to the site that ends on each homolog,
    # and, per site, whether the best reading ending there on 0 (on 1) came from the other.
    cost = [0, 0]
    switched = (bytearray(len(homologs)), bytearray(len(homologs)))
    for index, homolog in enumerate(homologs):
        stay0, stay1 = cost
        from1, from0 = stay1 + penalty, stay0 + penalty
        if from1 < stay0:
            switched[0][index] = 1
        if from0 < stay1:
            switched[1][index] = 1
        cost = [min(stay0, from1) + (homolog != 0), min(stay1, from0) + (homolog != 1)]
    current = 0 if cost[0] <= cost[1] else 1
    starts: list[tuple[int, int]] = []
    for index in range(len(homologs) - 1, 0, -1):
        if switched[current][index]:
            starts.append((index, current))
            current ^= 1
    starts.append((0, current))
    return starts[::-1]


def reading_support(homologs: Sequence[int], segments: Sequence[tuple[int, int]]) -> int:
    """How well ``homologs`` bear their reading ``segments`` (``homolog_segments``) out: the sites
    that name its homolog, less those that name the other, less ``SWITCH_PENALTY`` a switch. Of two
    samples of one child, the better one has more. The number of sites alone does not tell: allele
    dropout makes a site readable that is not, as often as not on the wrong homolog."""
    stops = [offset for offset, _homolog in segments[1:]] + [len(homologs)]
    agreeing = sum(homologs[first:stop].count(homolog) for (first, homolog), stop in zip(segments, stops))
    return 2 * agreeing - len(homologs) - SWITCH_PENALTY * (len(segments) - 1)


def read_through_stretches(
    homologs: Sequence[int], segments: Sequence[tuple[int, int]], *, min_sites: int
) -> list[tuple[int, int]]:
    """The stretches the reading ``segments`` of ``homologs`` (``homolog_segments``) reads
    through: where a segment's sites read the other homolog by at least ``min_sites`` (1 or
    more) over those that read its own, each as the index of its first site and of the first
    site after it. Of each run of sites on the other homolog that outnumbers its segment's,
    the stretch that outnumbers it most.

    Two switches cost twice ``SWITCH_PENALTY``, so a shorter stretch is read through. In one
    child it is a run of noise, or two crossovers close together; in all the couple's
    children at once, a short swap in a parent's phase
    (``haplotype_phase_correction.find_phase_swaps``)."""
    stretches: list[tuple[int, int]] = []
    stops = [offset for offset, _homolog in segments[1:]] + [len(homologs)]
    for (first, homolog), stop in zip(segments, stops):
        lead = best = 0
        start, stretch = first, (first, first)
        for index in range(first, stop):
            lead += 1 if homologs[index] != homolog else -1
            if lead > best:
                best, stretch = lead, (start, index + 1)
            elif lead <= 0:
                if best >= min_sites:
                    stretches.append(stretch)
                lead = best = 0
                start = index + 1
        if best >= min_sites:
            stretches.append(stretch)
    return stretches


def _end_lead(homologs: Iterable[int], homolog: int) -> tuple[int, int]:
    """From an end on (``homologs`` in order away from it): the most its sites that name the
    other homolog lead those that name ``homolog``, and over how many sites they lead by that."""
    lead = best = reach = 0
    for count, site in enumerate(homologs, 1):
        lead += 1 if site != homolog else -1
        if lead > best:
            best, reach = lead, count
    return best, reach


def unread_ends(homologs: Sequence[int], segments: Sequence[tuple[int, int]]) -> list[tuple[int, int]]:
    """The ends of ``homologs`` the reading ``segments`` (``homolog_segments``) leaves unread:
    from either end, the stretch of the end's segment whose sites name its other homolog by the
    most over those that name its own, when by ``UNREAD_END_MIN_SITES`` or more. There a
    crossover too close to the end to be read may have put the end on the other homolog. Each as
    the index of its first site and of the first site after it, in order; two that meet are one."""
    if not segments:
        return []
    total = len(homologs)
    first_stop = segments[1][0] if len(segments) > 1 else total
    start_lead, start_reach = _end_lead(homologs[:first_stop], segments[0][1])
    end_lead, end_reach = _end_lead(reversed(homologs[segments[-1][0] :]), segments[-1][1])
    ends = []
    if start_lead >= UNREAD_END_MIN_SITES:
        ends.append((0, start_reach))
    if end_lead >= UNREAD_END_MIN_SITES:
        ends.append((total - end_reach, total))
    if len(ends) == 2 and ends[1][0] <= ends[0][1]:
        return [(0, total)]
    return ends
