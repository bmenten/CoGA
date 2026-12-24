"""Where an SV lies against the genes, read from real Postgres (``sv_gene_location``).

The transcript a gene is read on, and which genes are read, are the SQL's: a gene's MANE
Select over a transcript with more exons, another of its transcripts where the SV misses the
MANE Select, protein-coding genes only, a RefSeq reference without gene types read on its
NM_ mRNAs, and a gene longer than the stretch the SV sits in found from its far-away start.
So are the genes beside an SV: the nearest read gene on each side, within 1 Mb, the genes
a region of interest lies in, which name it, and where a named gene lies.

Synthetic genes on an assembly of their own, deleted afterwards. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.services.clickhouse_variant_records import StructuralVariantRecord
from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_INSERT_GENE = text(
    """
    INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand,
                       biotype, description, source, extra)
    VALUES (CAST(:assembly AS uuid), :transcript, :gene, :chr, :start, :end, CAST(:exons AS jsonb),
            1, 'protein_coding', '', 'test', CAST(:extra AS jsonb))
    """
)

# (gene, transcript, chromosome, exons, extra): each transcript spans its exons.
_TRANSCRIPTS = [
    # GENEA: its MANE Select (3 exons) and a longer transcript with 5.
    ("GENEA", "TXA-MANE", "7", [(10_000, 10_100), (15_000, 15_100), (19_900, 20_000)],
     {"gene_type": "protein_coding", "tags": ["MANE_Select", "Ensembl_canonical"]}),
    ("GENEA", "TXA-LONG", "7",
     [(5_000, 5_100), (10_000, 10_100), (15_000, 15_100), (19_900, 20_000), (29_900, 30_000)],
     {"gene_type": "protein_coding"}),
    # A non-coding gene is not read.
    ("LNCA", "TXL", "7", [(40_000, 40_400), (40_600, 41_000)], {"gene_type": "lncRNA"}),
    # A RefSeq reference states no gene types: its NM_ mRNAs are read, its NR_ RNAs not.
    ("GENER", "NM_000001.1", "7", [(50_000, 50_400), (50_600, 51_000)], {}),
    ("NCRR", "NR_000002.1", "7", [(60_000, 60_400), (60_600, 61_000)], {}),
    # The mitochondrial genome in such a reference: no NM_ mRNA, so no gene of it is read.
    ("MTGENE", "unassigned_transcript_1", "M", [(3_000, 4_000)], {}),
    # A 3 Mb gene, its first intron 3 Mb long.
    ("GENEL", "TXLONGGENE", "8", [(1_000, 1_100), (2_999_900, 3_000_000)],
     {"gene_type": "protein_coding"}),
    # Two transcripts of a gene the reference names no symbol for: one gene, named by its Ensembl
    # gene ID, read on the transcript with the most exons.
    ("", "TXNONAME", "9", [(70_000, 70_400), (70_600, 71_000)],
     {"gene_type": "protein_coding", "ensembl_gene_id": "ENSGNONAME"}),
    ("", "TXNONAME-SHORT", "9", [(70_000, 70_400)], {"gene_type": "protein_coding", "ensembl_gene_id": "ENSGNONAME"}),
]


def _deletion(variant_id: str, chrom: str, start: int, end: int) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=start,
        end=end,
        sv_type="DEL",
        source="needlr",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        annotations=[],
        calls=[],
    )


async def _seeded_assembly(session) -> tuple[str, str]:
    """A species and an assembly of their own holding ``_TRANSCRIPTS``."""
    species = await fresh_species(session, f"sv-gene-location {uuid4()}")
    assembly = await fresh_assembly(session, species, f"sv-gene-location-{uuid4()}")
    for gene, transcript, chrom, exons, extra in _TRANSCRIPTS:
        await session.execute(
            _INSERT_GENE,
            {
                "assembly": assembly,
                "transcript": transcript,
                "gene": gene,
                "chr": chrom,
                "start": exons[0][0],
                "end": exons[-1][1],
                "exons": json.dumps(
                    [{"name": f"exon{i}", "start": s, "end": e} for i, (s, e) in enumerate(exons, 1)]
                ),
                "extra": json.dumps(extra),
            },
        )
    await session.commit()
    return species, assembly


async def _drop(session, species: str, assembly: str) -> None:
    await session.execute(text("DELETE FROM assemblies WHERE id = CAST(:a AS uuid)"), {"a": assembly})
    await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": species})
    await session.commit()


def test_sv_gene_location_reads_the_chosen_transcripts_of_the_counted_genes() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.sv_gene_location import fetch_sv_gene_locations

    async def _run() -> dict[str, tuple[str, list[tuple[str, str, bool, list[int], list[int], int]]]]:
        sessionmaker = get_postgres_sessionmaker()
        async with sessionmaker() as session:
            species, assembly = await _seeded_assembly(session)
            try:
                locations = await fetch_sv_gene_locations(
                    session,
                    assembly_id=assembly,
                    records=[
                        _deletion("over-mane-exon", "chr7", 14_000, 16_000),
                        _deletion("past-mane", "chr7", 29_000, 29_950),
                        _deletion("in-lncrna", "chr7", 40_100, 40_200),
                        _deletion("in-refseq-mrna", "chr7", 50_450, 50_550),
                        _deletion("in-refseq-ncrna", "chr7", 60_450, 60_550),
                        _deletion("deep-in-long-gene", "chr8", 1_500_000, 1_500_100),
                        _deletion("over-unnamed", "chr9", 70_000, 71_000),
                    ],
                )
            finally:
                await _drop(session, species, assembly)
        return {
            variant_id: (
                location.location,
                [
                    (gene.gene, gene.transcript_id, gene.mane_select, gene.exons, gene.introns, gene.exon_count)
                    for gene in location.genes
                ],
            )
            for variant_id, location in locations.items()
        }

    located = run_closing_stores(_run, init_schema=True)

    # The MANE Select, though the other transcript has more exons.
    assert located["over-mane-exon"] == ("exonic", [("GENEA", "TXA-MANE", True, [2], [], 3)])
    # Past the MANE Select's end: the transcript the SV does overlap.
    assert located["past-mane"] == ("exonic", [("GENEA", "TXA-LONG", False, [5], [], 5)])
    assert located["in-lncrna"] == ("intergenic", [])
    assert located["in-refseq-mrna"] == ("intronic", [("GENER", "NM_000001.1", False, [], [1], 2)])
    assert located["in-refseq-ncrna"] == ("intergenic", [])
    assert located["deep-in-long-gene"] == ("intronic", [("GENEL", "TXLONGGENE", False, [], [1], 2)])
    assert located["over-unnamed"] == ("exonic", [("ENSGNONAME", "TXNONAME", False, [1, 2], [], 2)])


def test_the_cnv_classifications_gene_count_is_the_read_genes_an_exon_of_which_is_hit() -> None:
    """What the gene content (1A, 1B) and the gene count (section 3) of a CNV classification read:
    the protein-coding genes of the reference an SV hits an exon of, never its caller's gene list."""
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.sv_gene_location import exon_hit_gene_count, fetch_sv_gene_locations

    async def _run() -> dict[str, int | None]:
        async with get_postgres_sessionmaker()() as session:
            species, assembly = await _seeded_assembly(session)
            try:
                records = [
                    # Over an exon of GENEA and, further on, of GENER too; the lncRNA between
                    # them is no protein-coding gene and is not counted.
                    _deletion("over-two-genes", "chr7", 14_000, 50_450),
                    _deletion("over-one-gene", "chr7", 14_000, 16_000),
                    # In an intron of a gene it does not leave, and between the genes.
                    _deletion("in-an-intron", "chr8", 1_500_000, 1_500_100),
                    _deletion("between-genes", "chr7", 42_000, 43_000),
                    # On a chromosome the reference holds only an RNA without a gene type of, and on
                    # one it holds nothing of: the genes there are not known, which is not "none".
                    _deletion("no-read-transcripts", "chrM", 1_000, 5_000),
                    _deletion("unplaced-contig", "Un_1", 1_000, 5_000),
                ]
                locations = await fetch_sv_gene_locations(session, assembly_id=assembly, records=records)
                counts = {
                    record.variant_id: exon_hit_gene_count(locations.get(record.variant_id))
                    for record in records
                }
                # An assembly without transcripts gives no count at all.
                empty = await fetch_sv_gene_locations(session, assembly_id=str(uuid4()), records=records)
                counts["no-transcripts"] = exon_hit_gene_count(empty.get("over-one-gene"))
            finally:
                await _drop(session, species, assembly)
        return counts

    assert run_closing_stores(_run, init_schema=True) == {
        "over-two-genes": 2,
        "over-one-gene": 1,
        "in-an-intron": 0,
        "between-genes": 0,
        "no-read-transcripts": None,
        "unplaced-contig": None,
        "no-transcripts": None,
    }


def test_the_genes_beside_an_sv_are_the_nearest_read_gene_on_each_side_within_1_mb() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.sv_gene_location import fetch_flanking_genes

    async def _run() -> dict[str, list[str]]:
        async with get_postgres_sessionmaker()() as session:
            species, assembly = await _seeded_assembly(session)
            try:
                return await fetch_flanking_genes(
                    session,
                    assembly_id=assembly,
                    records=[
                        # Between GENEA's longer transcript (to 30 kb) and GENER; the lncRNA beside
                        # it is not read.
                        _deletion("between", "chr7", 42_000, 43_000),
                        # 949 kb past GENER, the NR_ RNA between them not read.
                        _deletion("within-reach", "chr7", 1_000_000, 1_000_100),
                        _deletion("beyond-reach", "chr7", 2_000_000, 2_000_100),
                        # Past the 3 Mb gene, found from its far-away start.
                        _deletion("past-long-gene", "chr8", 3_100_000, 3_100_100),
                        _deletion("before-unnamed", "chr9", 60_000, 60_100),
                    ],
                )
            finally:
                await _drop(session, species, assembly)

    assert run_closing_stores(_run, init_schema=True) == {
        "between": ["GENEA", "GENER"],
        "within-reach": ["GENER"],
        "past-long-gene": ["GENEL"],
        "before-unnamed": ["ENSGNONAME"],
    }


def test_a_named_gene_lies_where_its_read_transcript_does_and_one_not_read_nowhere() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.sv_gene_location import Locus, fetch_gene_places

    async def _run() -> dict[str, Locus]:
        async with get_postgres_sessionmaker()() as session:
            species, assembly = await _seeded_assembly(session)
            try:
                return await fetch_gene_places(
                    session, assembly_id=assembly, symbols={"GENEA", "LNCA", "GENER", "NCRR", "UNKNOWN"}
                )
            finally:
                await _drop(session, species, assembly)

    assert run_closing_stores(_run, init_schema=True) == {
        "GENEA": Locus("7", 10_000, 20_000),
        "GENER": Locus("7", 50_000, 51_000),
    }


def test_a_region_of_interest_is_named_by_the_read_genes_it_lies_in() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.roi_gene_lookup import resolve_roi

    async def _run() -> list[str]:
        async with get_postgres_sessionmaker()() as session:
            species, assembly = await _seeded_assembly(session)
            try:
                return [
                    region["label"]
                    for query in (
                        "chr7:15050",  # one base in GENEA
                        "chr7:25000-55000",  # GENEA's longer transcript, the lncRNA, GENER
                        "chr8:1500000",  # deep in the 3 Mb gene, found from its far-away start
                        "chr7:40100-40200",  # in the lncRNA only: no read gene
                    )
                    if (region := await resolve_roi(session, assembly_id=assembly, query=query))
                ]
            finally:
                await _drop(session, species, assembly)

    assert run_closing_stores(_run, init_schema=True) == ["GENEA", "GENEA, GENER", "GENEL", "chr7:40100-40200"]
