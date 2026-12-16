"""The ISCN code an SV's card names it by (``sv_iscn``): the bands, the coordinates and the copies
its carriers' calls say they have, never assumed. Synthetic samples and loci."""

from __future__ import annotations

import pytest

from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.cytoband_labels import CytobandSpan
from backend.app.services.segment_calls import PROVISIONAL, PROVISIONAL_BOUNDS, Segment, SegmentCallBounds, segment_annotation
from backend.app.services.sv_copy_change import CopyChange
from backend.app.services.sv_iscn import (
    genotype_copies,
    iscn_bands,
    segment_copies,
    segment_log2_ratios,
    structural_variant_iscn,
)
from backend.app.services.variant_record_builders import _structural_variant_out

A_SON = FamilyPedigree(males=frozenset({"PROBAND"}), assembly_name="GRCh38")
AUTOSOME = ("16", 29_567_296, 30_177_916)
X_OUTSIDE_PARS = ("X", 50_000_000, 50_100_000)
BOUNDS = SegmentCallBounds(
    gain_log2=0.35, loss_log2=-0.35, min_length_kb=10.0, profiles={key: PROVISIONAL for key in PROVISIONAL_BOUNDS}
)


def _call(sample: str, gt: str, copies: int | None = None) -> StructuralVariantCall:
    return StructuralVariantCall(sample=sample, gt=gt, qual=None, read_support=None, filter=None, copy_number=copies)


def _record(
    calls: list[StructuralVariantCall],
    *,
    sv_type: str = "DEL",
    locus: tuple[str, int, int] = AUTOSOME,
    source: str = "test",
    ratios: dict[str, float] | None = None,
) -> StructuralVariantRecord:
    chrom, start, end = locus
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=f"{chrom}-{start}-{end}-{sv_type}",
        chr=chrom,
        start=start,
        end=end,
        sv_type=sv_type,
        source=source,
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        # A segment call's annotation as the import writes it (``segment_calls``).
        annotations=[
            {
                "source": source,
                "sample": sample,
                "segment": segment_annotation(Segment(chrom, start, end, ratio), level=0.0, sex=None, bounds=BOUNDS),
            }
            for sample, ratio in (ratios or {}).items()
        ],
        calls=calls,
    )


BAND = CytobandSpan("16p11.2", whole_chromosome=False)

def _iscn(
    record: StructuralVariantRecord,
    change: CopyChange | None = "loss",
    cytoband: str | None = "16p11.2",
    *,
    whole_chromosome: bool = False,
) -> str | None:
    return structural_variant_iscn(
        record,
        record.calls,
        change=change,
        cytoband=None if cytoband is None else CytobandSpan(cytoband, whole_chromosome),
        log2_ratios=segment_log2_ratios(record),
        pedigree=A_SON,
    )


@pytest.mark.parametrize(
    ("chrom", "cytoband", "bands"),
    [
        ("16", "16p11.2", "16p11.2"),
        ("16", "16p12.1-16p11.2", "16p12.1p11.2"),
        ("chrX", "Xp22.31-Xp22.2", "Xp22.31p22.2"),
        ("9", "9p13.1-9q21.11", "9p13.1q21.11"),
    ],
)
def test_the_bands_are_written_with_the_chromosome_once(chrom: str, cytoband: str, bands: str) -> None:
    assert iscn_bands(chrom, cytoband) == bands


@pytest.mark.parametrize(
    ("gt", "change", "single_copy", "copies"),
    [
        ("0/1", "loss", False, "1"),
        ("1/0", "loss", False, "1"),
        ("1/1", "loss", False, "0"),
        ("0/1", "gain", False, "3"),
        # A homozygous gain does not say how many copies it adds.
        ("1/1", "gain", False, None),
        # A male's one copy of chrX or chrY outside the PARs, however his call is written.
        ("1", "loss", True, "0"),
        ("0/1", "loss", True, "0"),
        ("1", "gain", True, "2"),
        # A haploid call where the carrier has two copies, a missing allele, two ALT alleles.
        ("1", "loss", False, None),
        ("./1", "loss", False, None),
        ("1/2", "loss", False, None),
    ],
)
def test_a_genotype_says_the_copies_left_or_made(
    gt: str, change: CopyChange, single_copy: bool, copies: str | None
) -> None:
    assert genotype_copies(gt, change, single_copy=single_copy) == copies


@pytest.mark.parametrize(
    ("ratio", "copies"),
    [
        (0.0, "2"),
        (-1.0, "1"),
        (-0.85, "1"),  # 1.11 copies
        (0.5, "3"),  # 2.83 copies
        (0.585, "3"),
        (-0.5, "1~2"),  # 1.41 copies: a mosaic loss
        (0.35, "2~3"),  # 2.55 copies
        (-6.0, "0"),
    ],
)
def test_a_segment_reads_whole_copies_or_the_two_around_its_level(ratio: float, copies: str) -> None:
    assert segment_copies(ratio, source="qdnaseq", chrom="16") == copies


def test_a_segment_against_two_copies_reads_chrx_and_one_against_the_samples_own_sex_does_not() -> None:
    # QDNAseq reads every chromosome against two copies: a male's chrX at −1 is his one copy.
    assert segment_copies(-1.0, source="qdnaseq", chrom="X") == "1"
    # WisecondorX reads chrX and chrY against a reference of the sample's own sex.
    assert segment_copies(-1.0, source="wisecondorx", chrom="X") is None
    assert segment_copies(-1.0, source="wisecondorx", chrom="chr16") == "1"


def test_the_code_names_the_assembly_the_bands_the_coordinates_and_the_copies() -> None:
    record = _record([_call("PROBAND", "0/1"), _call("MOTHER", "0/0")])
    assert _iscn(record) == "seq[GRCh38] 16p11.2(29567296_30177916)x1"
    assert _iscn(record, cytoband="16p12.1-16p11.2") == "seq[GRCh38] 16p12.1p11.2(29567296_30177916)x1"


def test_an_sv_that_spans_its_chromosome_is_written_as_the_whole_chromosome() -> None:
    record = _record([_call("EMB1", "./1")], source="qdnaseq", ratios={"EMB1": 0.58})
    assert _iscn(record, "gain", "16p13.3-16q24.3", whole_chromosome=True) == "seq[GRCh38] (16)x3"
    # Carriers with different copies: the chromosome alone.
    mixed = _record([_call("EMB1", "./1"), _call("EMB2", "./1")], source="qdnaseq", ratios={"EMB1": 0.58, "EMB2": 0.3})
    assert _iscn(mixed, "gain", "16p13.3-16q24.3", whole_chromosome=True) == "seq[GRCh38] (16)"


def test_a_copy_number_the_caller_states_is_read_before_the_genotype() -> None:
    record = _record([_call("PROBAND", "0/1", copies=4)], sv_type="CNV")
    assert _iscn(record, change="gain") == "seq[GRCh38] 16p11.2(29567296_30177916)x4"


def test_a_segment_call_reads_its_log2_ratio() -> None:
    record = _record([_call("EMB1", "./1")], source="qdnaseq", ratios={"EMB1": -0.5})
    assert _iscn(record) == "seq[GRCh38] 16p11.2(29567296_30177916)x1~2"
    # Without the ratio of the carrier the copies are not read.
    assert _iscn(_record([_call("EMB1", "./1")], source="qdnaseq")) == "seq[GRCh38] 16p11.2(29567296_30177916)"


def test_a_males_loss_on_chrx_outside_the_pars_leaves_none() -> None:
    record = _record([_call("PROBAND", "1")], locus=X_OUTSIDE_PARS)
    assert _iscn(record, cytoband="Xq21.1") == "seq[GRCh38] Xq21.1(50000000_50100000)x0"


def test_carriers_with_different_copies_or_one_not_read_leave_the_copies_out() -> None:
    region = "seq[GRCh38] 16p11.2(29567296_30177916)"
    assert _iscn(_record([_call("PROBAND", "1/1"), _call("MOTHER", "0/1")])) == region
    assert _iscn(_record([_call("PROBAND", "0/1"), _call("MOTHER", "./1")])) == region
    assert _iscn(_record([_call("PROBAND", "1/1")]), change="gain") == region
    # Carriers alike: their copies are named once.
    assert _iscn(_record([_call("PROBAND", "0/1"), _call("MOTHER", "0/1")])) == f"{region}x1"
    # No carrier among the calls listed.
    assert _iscn(_record([_call("MOTHER", "0/0")])) == region


def test_no_code_without_a_copy_change_bands_or_an_assembly() -> None:
    record = _record([_call("PROBAND", "0/1")], sv_type="INV")
    assert _iscn(record, change=None) is None
    assert _iscn(_record([_call("PROBAND", "0/1")]), cytoband=None) is None
    no_assembly = structural_variant_iscn(
        record, record.calls, change="loss", cytoband=BAND, log2_ratios={}, pedigree=FamilyPedigree()
    )
    assert no_assembly is None


def test_the_sv_row_serves_its_code_and_each_segment_calls_ratio() -> None:
    record = _record([_call("EMB1", "./1")], sv_type="DEL", source="qdnaseq", ratios={"EMB1": -1.02})
    row = _structural_variant_out(record, [], cytoband=BAND, pedigree=A_SON)
    assert row.iscn == "seq[GRCh38] 16p11.2(29567296_30177916)x1"
    assert row.genotypes[0].log2_ratio == pytest.approx(-1.02)
    # A track reads no cytoband: no code, but the ratio of its sample's call.
    track = _structural_variant_out(record, ["EMB1"], track_mode=True, pedigree=A_SON)
    assert track.iscn is None
    assert track.genotypes[0].log2_ratio == pytest.approx(-1.02)
    # Another caller's SV has no ratio.
    other = _structural_variant_out(_record([_call("PROBAND", "0/1")]), [], cytoband=BAND, pedigree=A_SON)
    assert other.genotypes[0].log2_ratio is None
    assert other.iscn == "seq[GRCh38] 16p11.2(29567296_30177916)x1"
