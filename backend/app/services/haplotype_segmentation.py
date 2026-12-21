"""Which of a parent's homologs a child inherited along a chromosome, read from its sites.

At each site where it can be read, a child's genotype names the homolog it inherited from a
parent (``haplotype_block_builder._transmitted_parent_haplotype``). Genotyping and imputation
noise makes some sites name the other one, so the homolog is not read site by site. The reading
is the one sequence of homologs that disagrees with the fewest sites, each switch between them
(a crossover, or a switch in the parent's phase) counted as ``SWITCH_PENALTY`` disagreeing
sites. A switch is read where the sites after it name the other homolog by more than that many
over those that do not, and it lies where they begin to: at the first site read on the other
homolog. A stray site, or a short run of them, does not move a switch, nor stop one being read.

Pure logic: the block builder reads the children's blocks with it, and the stretches those
read through.
"""

from __future__ import annotations

from typing import Sequence

# The disagreeing sites a switch counts as. Calibrated on two PGT families' embryos (not in the
# repository, five each) against the per-site reading of the laboratory's PGT pipeline, over
# every autosome, in the 250 kb bins where at least 10 of its sites read one homolog by 80% or
# more. Of those bins, a penalty of 100 to 200 read 0.84 to 0.89% on the other homolog over both
# families, the fewest; 20 read 1.4% and 500 read 1.5%. Of 100 to 200, 100 reads the family whose
# embryos are clean best (0.50%; 20 reads 0.38% there, but 2.8% in the family with noisy
# embryos, which it splits into thousands of short blocks). Switching only after a run of 50
# agreeing sites over 500 kb, which one stray site restarts, read 6.2% on the other homolog.
SWITCH_PENALTY = 100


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
