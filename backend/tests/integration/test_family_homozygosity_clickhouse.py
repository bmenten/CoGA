"""The one pass over a family's genotypes that its homozygous stretches and parental origin rest on
(``clickhouse_family_homozygosity``, REQ-QC-012), against real ClickHouse.

A trio whose child holds four synthetic 6 Mb chromosomes: one outbred, one where it shows the
mother's alleles alone and is homozygous throughout (isodisomy), one where it shows them at half the
depth (a deletion of the father's copy) and one where it shows them while staying heterozygous
(heterodisomy). Read twice: from a joint callset, and from one of one file per sample, where a
member's reference call is no row at all. Beside it: what a call must be to count, a family linked
to two projects, the reading kept per data version, and the deletions CoGA holds over a region.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job
sets it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import uuid4

import pytest

from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.homozygosity import MemberReading, OneParentRegion
from backend.tests.integration._datastores import run_closing_stores, write_small_variants

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SAMPLES = ("PROBAND", "FATHER1", "MOTHER")
_TRIO = ("PROBAND", "FATHER1", "MOTHER")
_SOURCE = "haplotypecaller"
MB = 1_000_000
# Windows of 100 kb; a stretch is listed from 5 Mb up, so each chromosome holds 60 of them.
_WINDOWS = 60
_WINDOW = 100_000

# What the child shows per window, by chromosome: at the sites where the father alone carries the
# ALT allele, where the mother alone does, and where both parents are heterozygous.
_CHILD: dict[str, tuple[str, str, tuple[str, ...]]] = {
    # Outbred: one allele of each parent everywhere.
    "chr1": ("0/1", "0/1", ("0/1",)),
    # Both copies from the mother, the same one twice: homozygous throughout.
    "chr2": ("0/0", "1/1", ("1/1", "0/0")),
    # Both maternal copies, one of each: the mother's alleles alone, and heterozygous all the same.
    "chr4": ("0/0", "1/1", ("0/1",)),
}
# The child's depth per chromosome: a deletion of the father's copy leaves half of it (chr3, whose
# genotypes are chr2's).
_DEPTH = {"chr1": 30, "chr2": 30, "chr3": 14, "chr4": 30}
_SITES = 8


def _call(sample: str, gt: str, *, depth: int = 30, quality: float = 99.0, own_filter: bool) -> SmallVariantCall:
    return SmallVariantCall(
        sample=sample, gt=gt, gq=quality, dp=depth, af=[0.5], ad=[depth // 2, depth // 2], ps=None,
        filters=["."] if own_filter else [],
    )


def _genotypes(chromosome: str, window: int) -> list[tuple[str, str, str]]:
    """The window's sites, each as the child's, the father's and the mother's genotype."""
    father_alone, mother_alone, both_het = _CHILD["chr2" if chromosome == "chr3" else chromosome]
    sites = [(father_alone, "1/1", "0/0") for _ in range(_SITES)]
    sites += [(mother_alone, "0/0", "1/1") for _ in range(_SITES)]
    sites += [(both_het[index % len(both_het)], "0/1", "0/1") for index in range(_SITES)]
    return sites


def _records(
    *, per_sample: bool, quality: float = 99.0, filters: Sequence[str] = ("PASS",), depth: int | None = None
) -> list[SmallVariantRecord]:
    """The family's genotypes. In a callset of one file per sample a row holds the calls of the
    samples whose file records the variant, and each call its own FILTER; a joint one calls every
    sample at every site, the reference ones included."""
    records = []
    for chromosome, own_depth in _DEPTH.items():
        for window in range(_WINDOWS):
            for index, (child, father, mother) in enumerate(_genotypes(chromosome, window)):
                position = window * _WINDOW + 1 + index * 1_000
                read = depth if depth is not None else own_depth
                genotypes = {"PROBAND": (child, read), "FATHER1": (father, depth or 30), "MOTHER": (mother, depth or 30)}
                calls = [
                    _call(sample, gt, depth=sample_depth, quality=quality, own_filter=per_sample)
                    for sample, (gt, sample_depth) in genotypes.items()
                    if not per_sample or gt != "0/0"
                ]
                if not calls:
                    continue
                records.append(
                    SmallVariantRecord(
                        variant_key=None, variant_id=f"{chromosome}-{position}-A-G", chr=chromosome,
                        start=position, end=position, ref="A", alt="G", source=_SOURCE, rsid=None,
                        filters=list(filters), gene_symbols=[], annotations=[], calls=calls, qual=50.0,
                    )
                )
    return records


def _context(family_uuid: str, projects: Sequence[str]) -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id="FAM1",
        project_ids=list(projects),
        sample_rows=[{"sample_id": sample, "role": "", "sex": ""} for sample in _SAMPLES],
        sample_uuid_to_name={sample: sample for sample in _SAMPLES},
        sample_name_to_uuid={sample: sample for sample in _SAMPLES},
        affected_sample_names=["PROBAND"],
        assembly_id=None,
        assembly_name=_ASSEMBLY,
    )


async def _read(context: FamilyMetadataContext) -> Any:
    from backend.app.services.clickhouse_family_homozygosity import read_family_genotypes

    return await read_family_genotypes(
        context, assembly_name=_ASSEMBLY, source=_SOURCE, members=list(_SAMPLES), trios=[_TRIO]
    )


def _places(reading: Any) -> list[tuple[str, int, int]]:
    return [(item.chromosome, item.start, item.end) for item in reading]


@pytest.mark.parametrize("per_sample", [False, True], ids=["joint", "one file per sample"])
def test_the_genotypes_give_the_stretches_and_the_regions_of_one_parents_alleles(per_sample: bool) -> None:
    async def body() -> None:
        family, project = str(uuid4()), str(uuid4())
        # One file per sample: a sample taken out of the family failed its filter at every site, and
        # the members' files state none.
        filters = ("PASS", "lowQUAL") if per_sample else ("PASS",)
        await write_small_variants(_ASSEMBLY, family, [project], _records(per_sample=per_sample, filters=filters))
        reading = await _read(_context(family, [project]))

        # The child is homozygous over the chromosome it holds twice from its mother, and over the
        # one of which it holds her copy alone; nowhere else.
        child = reading.members["PROBAND"]
        assert _places(child.stretches) == [("2", 1, 6 * MB), ("3", 1, 6 * MB)]
        assert [stretch.het_share for stretch in child.stretches] == [0.0, 0.0]
        assert [stretch.depth_ratio for stretch in child.stretches] == [1.0, round(14 / 30, 2)]
        # Of the 22 autosomes four were read, and the stretches are their own length.
        assert child.read_length == 4 * 6 * MB
        assert child.not_read == tuple(str(number) for number in range(5, 23))
        assert not reading.members["FATHER1"].stretches and not reading.members["MOTHER"].stretches

        regions = reading.trios[_TRIO].regions
        assert _places(regions) == [("2", 1, 6 * MB), ("3", 1, 6 * MB), ("4", 1, 6 * MB)]
        assert {region.parent for region in regions} == {"mother"}
        # Every site that can tell supports it: the father's alleles are nowhere on them.
        assert [(region.sites, region.supporting) for region in regions] == [(2 * _SITES * _WINDOWS,) * 2] * 3
        # The depth tells a deletion of the father's copy from uniparental disomy; the child that
        # holds both of its mother's copies keeps a heterozygous chromosome 4.
        assert [region.fits_deletion for region in regions] == [False, True, False]
        assert reading.trios[_TRIO].not_read == tuple(str(number) for number in range(5, 23))

    run_closing_stores(body)


def test_a_call_counts_only_when_it_passed_its_filter_at_quality_and_depth() -> None:
    async def body() -> None:
        async def reading(**how: Any) -> Any:
            family, project = str(uuid4()), str(uuid4())
            await write_small_variants(_ASSEMBLY, family, [project], _records(per_sample=False, **how))
            return await _read(_context(family, [project]))

        filtered = await reading(filters=["lowQUAL"])
        low_quality = await reading(quality=19.0)
        thin = await reading(depth=7)
        every_autosome = tuple(str(number) for number in range(1, 23))

        for unread in (filtered, low_quality, thin):
            # The calls are there and none of them is read: not the same as a sample without one.
            assert unread.members["PROBAND"] == MemberReading(stretches=(), read_length=0, not_read=every_autosome)
            assert unread.trios[_TRIO].not_read == every_autosome

    run_closing_stores(body)


def test_a_family_in_two_projects_counts_each_variant_once() -> None:
    async def body() -> None:
        family, projects = str(uuid4()), [str(uuid4()), str(uuid4())]
        await write_small_variants(_ASSEMBLY, family, projects, _records(per_sample=False))

        both = await _read(_context(family, projects))
        one = await _read(_context(family, projects[:1]))

        assert both.members["PROBAND"] == one.members["PROBAND"]
        assert both.trios[_TRIO] == one.trios[_TRIO]

    run_closing_stores(body)


def test_the_reading_is_kept_until_the_familys_variants_change() -> None:
    async def body() -> None:
        from backend.app.services import clickhouse_family_homozygosity as reads

        family, project = str(uuid4()), str(uuid4())
        records = _records(per_sample=False)
        await write_small_variants(_ASSEMBLY, family, [project], records)
        context = _context(family, [project])

        first = await _read(context)
        # The same reading, not read again.
        assert await _read(context) is first
        reads._KEPT_READINGS.clear()
        assert await _read(context) is not first

        # A write of the family's variants moves its data version: read afresh.
        kept = await _read(context)
        await write_small_variants(_ASSEMBLY, family, [project], records)
        assert await _read(context) is not kept

    run_closing_stores(body)


def test_a_deletion_the_family_holds_over_a_region_is_found_and_a_smaller_one_is_not() -> None:
    async def body() -> None:
        from backend.app.services.clickhouse_family_homozygosity import deletions_over
        from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

        family, project = str(uuid4()), str(uuid4())
        context = _context(family, [project])

        def sv(sample: str, start: int, end: int, sv_type: str = "DEL") -> StructuralVariantRecord:
            return StructuralVariantRecord(
                variant_key=None, variant_id=f"3-{start}-{end}-{sv_type}-{sample}", chr="3", start=start, end=end,
                sv_type=sv_type, source="manta", remote_chr=None, remote_start=None, remote_end=None,
                sv_len=end - start, filters=["PASS"], gene_symbols=[], annotations=[{}],
                calls=[StructuralVariantCall(sample=sample, gt="0/1", qual=None, read_support=12, filter="PASS")],
            )

        await insert_structural_variant_records(
            _ASSEMBLY,
            family,
            [project],
            [
                sv("PROBAND", 1, 5 * MB),
                # Too small, another member's, and no loss of a copy.
                sv("PROBAND", 1, 2 * MB),
                sv("MOTHER", 1, 5 * MB),
                sv("PROBAND", 1, 5 * MB, "DUP"),
            ],
        )
        region = OneParentRegion("3", 1, 6 * MB, "mother", sites=960, supporting=960, depth_ratio=0.47)

        assert await deletions_over(context, "PROBAND", region) == ["DEL 3:1-5,000,000 (manta)"]
        assert await deletions_over(context, "FATHER1", region) == []

    run_closing_stores(body)
