"""How much of a sample's DNA comes from someone else (REQ-QC-011): the estimate against the
simulated reads of a known mixture, called as a caller calls them; whose DNA and how much of it
it reads low; and the sites it leaves out."""

from __future__ import annotations

import math
import random
from itertools import product

import pytest

from backend.app.services.contamination_estimate import (
    MIN_CONTAMINATION_SITES,
    SampleSiteDepths,
    contamination_estimates,
)
from backend.app.services.sample_integrity_qc import MIN_GENOTYPE_QUALITY

_SITES = 6_000
# The share of wrong reads the simulated caller expects.
_CALLER_ERROR = 0.003


def _called(ref_reads: int, alt_reads: int) -> tuple[str, float]:
    """The genotype a caller gives these reads, the likeliest of the three, and its GQ: how much
    likelier it is than the next, on the phred scale."""
    wrong, right, half = (math.log10(share) for share in (_CALLER_ERROR, 1 - _CALLER_ERROR, 0.5))
    likelihoods = {
        "0/0": ref_reads * right + alt_reads * wrong,
        "0/1": (ref_reads + alt_reads) * half,
        "1/1": ref_reads * wrong + alt_reads * right,
    }
    best, second, _ = sorted(likelihoods, key=likelihoods.__getitem__, reverse=True)
    return best, 10 * (likelihoods[best] - likelihoods[second])


def _mixture(
    share: float, *, error: float = 0.0, relative: bool = False, mean_depth: int = 30
) -> list[SampleSiteDepths]:
    """The calls ``fetch_common_site_depths`` gives of a sample at common SNVs it is homozygous for,
    ``share`` of its reads another person's DNA: an unrelated one, whose two alleles are drawn with
    their population frequency, or a parent, who holds one of the sample's alternate alleles."""
    rng = random.Random(7)
    calls = []
    for _ in range(_SITES):
        alt_frequency = rng.uniform(0.1, 0.9)
        alleles = [relative or rng.random() < alt_frequency, rng.random() < alt_frequency]
        reference = share * alleles.count(False) / 2
        depth = max(1, round(rng.gauss(mean_depth, math.sqrt(mean_depth))))
        ref_reads = sum(rng.random() < reference + error for _ in range(depth))
        genotype, gq = _called(ref_reads, depth - ref_reads)
        if gq >= MIN_GENOTYPE_QUALITY:
            calls.append(SampleSiteDepths("PROBAND", genotype, ref_reads, depth - ref_reads, alt_frequency))
    return calls


def _estimated(calls: list[SampleSiteDepths]) -> float:
    (result,) = contamination_estimates(calls, ["PROBAND"])
    assert result.estimate is not None
    return result.estimate


@pytest.mark.parametrize("share", [0.0, 0.01, 0.02])
def test_the_estimate_is_the_share_of_a_little_of_an_unrelated_persons_dna(share: float) -> None:
    assert _estimated(_mixture(share)) == pytest.approx(share, abs=0.003)


def test_more_foreign_dna_reads_low_and_half_of_it_reads_clean() -> None:
    # The sites its reads turn heterozygous no longer count: why a low estimate rules nothing out,
    # as the message says.
    estimates = {share: _estimated(_mixture(share)) for share in (0.05, 0.1, 0.5)}
    assert estimates[0.05] == pytest.approx(0.04, abs=0.005)
    assert estimates[0.1] == pytest.approx(0.06, abs=0.005)
    assert estimates[0.5] < 0.01


def test_foreign_dna_reads_lower_with_fewer_reads_a_site() -> None:
    # The usual mean depth of a long-read genome. A site that shows two foreign reads in 20 has no
    # sure genotype, and does not count.
    estimates = [_estimated(_mixture(share, mean_depth=18)) for share in (0.0, 0.02, 0.05, 0.1, 0.5)]
    assert estimates == pytest.approx([0.0, 0.016, 0.03, 0.041, 0.004], abs=0.004)


def test_the_dna_of_a_parent_reads_about_half_its_share() -> None:
    assert _estimated(_mixture(0.04, relative=True)) == pytest.approx(0.02, abs=0.003)


def test_read_errors_count_too() -> None:
    # Why no cut-off holds for every caller, and why the message says to compare like with like.
    assert 0.003 < _estimated(_mixture(0.0, error=0.002)) < 0.008


def test_the_estimate_does_not_depend_on_the_order_the_sites_are_read_in() -> None:
    calls = _mixture(0.02)
    shuffled = random.Random(1).sample(calls, len(calls))
    assert contamination_estimates(calls, ["PROBAND"]) == contamination_estimates(shuffled, ["PROBAND"])


def test_only_sure_homozygous_alternate_sites_of_enough_and_no_excess_depth_count() -> None:
    clean = [SampleSiteDepths("PROBAND", "1|1", 0, 30, 0.5)] * MIN_CONTAMINATION_SITES
    left_out = [
        SampleSiteDepths("PROBAND", genotype, ref, alt, 0.5)
        for genotype, (ref, alt) in [
            *product(["0/1", "0/0", "./.", "./1"], [(15, 15)]),
            ("1/1", (0, 19)),  # 19 reads
            ("1/1", (30, 31)),  # more than twice the median depth
        ]
    ]
    (result,) = contamination_estimates([*clean, *left_out], ["PROBAND"])
    assert (result.estimate, result.sites) == (0.0, MIN_CONTAMINATION_SITES)


def test_a_deep_panel_is_read_at_its_own_depth() -> None:
    calls = [SampleSiteDepths("PROBAND", "1/1", 3, 297, 0.5)] * MIN_CONTAMINATION_SITES
    assert _estimated(calls) == pytest.approx(0.02)


def test_the_deep_sites_of_a_shallow_sample_do_not_count() -> None:
    # Clean, at 12 reads a site; its few deep sites gather reads of more than one place in the genome.
    shallow = [SampleSiteDepths("PROBAND", "1/1", 0, 12, 0.5)] * 9_000
    misplaced = [SampleSiteDepths("PROBAND", "1/1", 2, 34, 0.5)] * 600
    (result,) = contamination_estimates([*shallow, *misplaced], ["PROBAND"])
    assert (result.estimate, result.sites) == (None, 0)


def test_too_few_usable_sites_or_none_are_said_to_give_no_estimate() -> None:
    calls = [SampleSiteDepths("MOTHER", "1/1", 0, 30, 0.5)] * (MIN_CONTAMINATION_SITES - 1)
    results = contamination_estimates(calls, ["FATHER1", "MOTHER"])
    assert [(result.sample_id, result.estimate, result.sites) for result in results] == [
        ("FATHER1", None, 0),
        ("MOTHER", None, 499),
    ]
    assert results[1].message == (
        "Contamination not estimated: 499 usable homozygous-alternate sites, at least 500 are needed. A "
        "usable site has at least 20 reads, at most twice the median depth of all the sample's "
        "homozygous-alternate sites, and a gnomAD frequency."
    )


def test_the_message_gives_the_estimate_without_a_verdict() -> None:
    calls = [SampleSiteDepths("PROBAND", "1/1", 1, 99, 0.5)] * 1_200
    (result,) = contamination_estimates(calls, ["PROBAND"])
    assert result.message == (
        "About 2.0% of the DNA is estimated to be someone else's, from the reference reads at 1,200 "
        "homozygous-alternate sites. No cut-off is set: read errors count too, so compare it with samples "
        "of the same sequencing, depth and caller. A low estimate does not rule contamination out: with "
        "much foreign DNA, or few reads a site, the sites that show it are no longer called homozygous with "
        "a sure genotype and do not count, and the DNA of a parent or child reads about half."
    )
