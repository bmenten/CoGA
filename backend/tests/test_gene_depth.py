"""How deep a sample was read over each gene, from mosdepth's per-region depth (``gene_depth``).

A gene's mean is over the measured bases of its exons, its lowest and highest the depths of its
shallowest and deepest region, and its status fails safe: no measured region, or none that reaches
the lower limit, is not assessed; an unmeasured exon base or a region under the upper limit is at
most partly assessed. A row that is no region, and a file without one over an exon, are refused.
Synthetic genes only.
"""

from __future__ import annotations

import pytest

from backend.app.services.gene_depth import (
    GeneCoverageLimits,
    GeneDepth,
    GeneExons,
    RegionDepthFormatError,
    coverage_status,
    region_gene_depths,
)

LIMITS = GeneCoverageLimits(
    assessed_from=20.0, not_assessed_below=10.0, assessed_profile=None, not_assessed_profile=None
)

# Two exons of 100 bases each, 1-based and inclusive; and one on the X chromosome.
GENEA = GeneExons("GENEA", "1", ((1_001, 1_100), (5_001, 5_100)))
GENEX = GeneExons("GENEX", "X", ((200, 299),))


def _depth(*, lowest: float, highest: float, measured: int = 200) -> GeneDepth:
    return GeneDepth(mean=lowest, lowest=lowest, highest=highest, measured_bases=measured, exon_bases=200)


def test_a_gene_is_read_over_its_exons_in_the_windows_of_a_whole_genome_run() -> None:
    # Windows of 500 bases, as mosdepth writes them: 0-based starts, the end not included. The
    # window from 1,500 lies between the exons and counts for no gene.
    lines = ["chr1\t1000\t1500\t30.00\n", "chr1\t1500\t2000\t2.00\n", "chr1\t5000\t5050\t10.00\n", "chr1\t5050\t5550\t20.00\n"]

    read = region_gene_depths(lines, [GENEA, GENEX])

    # 100 bases at 30x, 50 at 10x and 50 at 20x.
    assert read.genes == {
        "GENEA": GeneDepth(mean=22.5, lowest=10.0, highest=30.0, measured_bases=200, exon_bases=200)
    }
    # Of the three regions over exons: 50, 500 and 500 bases.
    assert read.region_length == 500


def test_the_targets_of_a_targeted_run_are_read_with_their_names_and_an_overlap_measured_once() -> None:
    # Two targets that share 20 bases of the first exon; the second exon is no target.
    lines = ["1\t1000\t1060\tGENEA_1a\t40.0\r\n", "1\t1040\t1100\tGENEA_1b\t20.0\r\n", "\n", "chrX\t199\t299\tX1\t12.5\n"]

    read = region_gene_depths(lines, [GENEA, GENEX])

    gene = read.genes["GENEA"]
    assert (gene.mean, gene.lowest, gene.highest) == (30.0, 20.0, 40.0)
    assert (gene.measured_bases, gene.exon_bases, gene.measured_percent) == (100, 200, 50.0)
    assert read.genes["GENEX"].measured_percent == 100.0
    assert read.region_length == 60


def test_an_exon_longer_than_the_lookup_stretch_is_read_over_its_whole_length() -> None:
    long_exon = GeneExons("GENEL", "2", ((1, 20_000),))
    read = region_gene_depths(["chr2\t0\t10000\t10\n", "chr2\t10000\t20000\t30\n"], [long_exon])
    assert read.genes["GENEL"] == GeneDepth(20.0, 10.0, 30.0, 20_000, 20_000)


def test_the_measured_part_of_the_exons_is_never_rounded_up_to_all_of_them() -> None:
    assert GeneDepth(30.0, 30.0, 30.0, 199_999, 200_000).measured_percent == 99.9


@pytest.mark.parametrize(
    ("depth", "status"),
    [
        (None, "not_assessed"),
        # No region reaches the lower limit.
        (_depth(lowest=0.0, highest=9.99), "not_assessed"),
        # One region reaches it: the gene is read in part.
        (_depth(lowest=0.0, highest=10.0), "partly"),
        (_depth(lowest=19.99, highest=40.0), "partly"),
        (_depth(lowest=20.0, highest=20.0), "assessed"),
        # Every region deep enough, one exon base not measured.
        (_depth(lowest=30.0, highest=30.0, measured=199), "partly"),
    ],
)
def test_a_gene_is_assessed_only_where_every_region_over_its_exons_was_read_deep_enough(
    depth: GeneDepth | None, status: str
) -> None:
    assert coverage_status(depth, LIMITS) == status


@pytest.mark.parametrize(
    "row",
    [
        "chr1\t1000\t1500",
        "chr1\t1000\tend\t30.0",
        "chr1\t1500\t1500\t30.0",
        "chr1\t-1\t1500\t30.0",
        "chr1\t1000\t1500\tnan",
        "chr1\t1000\t1500\t-1",
        "chr1\t1000\t1500\tinf",
        "not a table",
    ],
)
def test_a_row_that_is_no_region_is_refused_by_its_line_without_its_values(row: str) -> None:
    with pytest.raises(RegionDepthFormatError) as refused:
        region_gene_depths(["chr1\t0\t1000\t30.0", row], [GENEA])
    assert str(refused.value) == "line 2 is not a region with its mean depth"


@pytest.mark.parametrize("lines", [[], ["chr1\t0\t1000\t30.0"], ["scaffold_1\t1000\t1100\t30.0"]])
def test_a_file_without_a_region_over_an_exon_is_refused(lines: list[str]) -> None:
    with pytest.raises(RegionDepthFormatError, match="no region lies over an exon of the gene reference"):
        region_gene_depths(lines, [GENEA])
