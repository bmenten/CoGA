"""How much of a sample's DNA comes from someone else, estimated from its own callset.

A site where a sample is homozygous for the alternate allele holds no read of the reference
allele but by error, or from another person's DNA. That person carries the reference allele with
its population frequency, so of a share ``c`` of foreign DNA the site shows ``c`` times that
frequency as reference reads. The mean over the sites of that read share divided by the frequency
is the estimate: CHARR (Lu et al., AJHG 2023), over common autosomal SNVs of a sure genotype and at
least 20 reads. Its authors leave out sites of more than 100 reads; here the ceiling follows the
sample. The frequencies are bounded as in Hail's implementation (0.05 to 0.95; the authors' default
is 0.1 to 0.9).

It is shown and never judged: no cut-off is validated (REQ-QC-011). Read errors and misplaced
reads count too, so a clean sample does not read 0 %, and how far from it depends on the
sequencing, its depth and the caller. DNA of a parent or a child reads about half its share (that
person holds one of the two alternate alleles).

A low estimate never rules contamination out: with more foreign DNA, or fewer reads a site, more of
the sites that show it are called heterozygous or with an unsure genotype, and no longer count. At
30 reads a site the estimate holds up to about 2 %, reads about 6 % at 10 %, and falls back to that
of a clean sample towards 50 %; at 18 reads it reads 5 % as about 3 %
(``test_contamination_estimate.py``). The message says so, on the page and in the signed record.

Pure: the sites come from ``clickhouse_family_genotypes.fetch_common_site_depths``.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass

from .genotypes import HOM_ALT, classify_genotype

# The gnomAD frequency an alternate allele must lie between, the bounds left out: a rarer
# reference allele tells nothing of foreign DNA, and one that nearly everyone else holds is
# often an error of the reference.
MIN_ALT_FREQUENCY = 0.05
MAX_ALT_FREQUENCY = 0.95
# The method's own minimum. Below about 16 reads, one read of the reference allele takes a homozygous
# call under GQ 20: such a site counts only when it shows no foreign DNA, and pulls the estimate down.
MIN_SITE_DEPTH = 20
# A site deeper than this many times the median of the sample's homozygous-alternate sites, the
# shallow ones among them, gathers reads of more than one place in the genome. Relative to the
# sample, so that it holds for a genome of 30x and a panel of 300x.
MAX_DEPTH_OF_MEDIAN = 2
# Below this no estimate is given. With 30 reads a site, 1 % of foreign DNA shows about 75
# reference reads at 500 sites: known to about a tenth.
MIN_CONTAMINATION_SITES = 500


@dataclass(frozen=True, slots=True)
class SampleSiteDepths:
    """One sample's call at a common SNV: its genotype, the reads of both alleles, and the
    alternate allele's frequency."""

    sample_id: str
    genotype: str
    ref_reads: int
    alt_reads: int
    alt_frequency: float


@dataclass(frozen=True, slots=True)
class ContaminationEstimate:
    """A sample's estimated share of foreign DNA; ``estimate`` is None with too few usable sites."""

    sample_id: str
    estimate: float | None
    sites: int
    message: str


def contamination_estimates(
    calls: Iterable[SampleSiteDepths], samples: Collection[str]
) -> list[ContaminationEstimate]:
    """The estimate of each of ``samples``, in their order. The order of ``calls`` does not matter
    (``math.fsum``): the signed record compares the estimate."""
    homozygous: dict[str, list[SampleSiteDepths]] = defaultdict(list)
    for call in calls:
        if classify_genotype(call.genotype) == HOM_ALT:
            homozygous[call.sample_id].append(call)
    return [_estimate(sample, homozygous[sample]) for sample in samples]


def _estimate(sample: str, sites: list[SampleSiteDepths]) -> ContaminationEstimate:
    depths = [site.ref_reads + site.alt_reads for site in sites]
    ceiling = MAX_DEPTH_OF_MEDIAN * statistics.median(depths or [0])
    shares = [
        site.ref_reads / depth / (1 - site.alt_frequency)
        for site, depth in zip(sites, depths, strict=True)
        if MIN_SITE_DEPTH <= depth <= ceiling
    ]
    if len(shares) < MIN_CONTAMINATION_SITES:
        return ContaminationEstimate(
            sample,
            None,
            len(shares),
            f"Contamination not estimated: {len(shares)} usable homozygous-alternate sites, "
            f"at least {MIN_CONTAMINATION_SITES} are needed. A usable site has at least {MIN_SITE_DEPTH} reads, "
            "at most twice the median depth of all the sample's homozygous-alternate sites, and a gnomAD frequency.",
        )
    estimate = math.fsum(shares) / len(shares)
    return ContaminationEstimate(
        sample,
        estimate,
        len(shares),
        f"About {estimate:.1%} of the DNA is estimated to be someone else's, from the reference reads at "
        f"{len(shares):,} homozygous-alternate sites. No cut-off is set: read errors count too, so compare "
        "it with samples of the same sequencing, depth and caller. A low estimate does not rule contamination "
        "out: with much foreign DNA, or few reads a site, the sites that show it are no longer called homozygous "
        "with a sure genotype and do not count, and the DNA of a parent or child reads about half.",
    )
