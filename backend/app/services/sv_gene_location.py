"""Where a structural variant lies against the genes of its assembly: over exons, which ones
and how many (``exonic``), only in introns (``intronic``), or outside every gene
(``intergenic``).

Read from the assembly's stored transcripts (``genes``) when the SV is shown, as its cytoband
is (``cytoband_labels``): the SV's own gene list is its caller's annotation, which can name the
genes beside it as well.

* The genes read are the protein-coding ones, by the gene type the reference states (GENCODE's
  ``gene_type``). A reference that states no gene types (a RefSeq-derived GTF, T2T's; a text
  upload) is read on its curated mRNAs, the transcripts with an ``NM_`` accession.
* A transcript whose gene the reference does not name is read as a gene named by its Ensembl
  gene ID, else by its own ID.
* A gene is read on one transcript, of its transcripts the SV overlaps: its MANE Select, else
  its Ensembl canonical one, else the one with the most exons, else the longest.
* An SV is read over its span, Start to End. A breakend (BND, TRA) spans nothing: it is read at
  its own position and at its mate's.
* Exons are numbered along the transcript, exon 1 at its 5' end (the right-most on the minus
  strand), and intron n lies between exon n and exon n + 1.

An assembly that holds no transcripts gives no SV a location: without them, none can be
called intergenic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import SvGeneOverlapBase
from ..schemas.variants import SvGeneLocationKind
from .clickhouse_variant_records import StructuralVariantRecord
from .data_scope import normalize_chromosome
from .family_variant_filters import is_translocation_sv_type


@dataclass(frozen=True, slots=True)
class Locus:
    """A stretch of one chromosome, 1-based and inclusive, as the ``genes`` rows store theirs."""

    chrom: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Transcript:
    """A stored transcript, its exons ``(start, end)`` as stored, 1-based and inclusive."""

    gene: str
    transcript_id: str
    chrom: str
    start: int
    strand: int
    mane_select: bool
    exons: tuple[tuple[int, int], ...]


@dataclass(frozen=True, slots=True)
class SvGeneLocation:
    """Where an SV lies against the genes, its genes in genomic order; the SV page serves it
    with them ranked (``sv_gene_ranking``)."""

    location: SvGeneLocationKind
    genes: list[SvGeneOverlapBase] = field(default_factory=list)


def sv_loci(record: StructuralVariantRecord) -> list[Locus]:
    """Where ``record`` is read: its span, or a breakend's own position and its mate's."""
    chrom = normalize_chromosome(record.chr)
    if not is_translocation_sv_type(record.sv_type):
        return [Locus(chrom, min(record.start, record.end), max(record.start, record.end))]
    loci = [Locus(chrom, record.start, record.start)]
    if record.remote_chr and record.remote_start is not None:
        mate = normalize_chromosome(record.remote_chr)
        loci.append(Locus(mate, record.remote_start, record.remote_start))
    return loci


def transcript_overlap(transcript: Transcript, loci: Sequence[Locus]) -> SvGeneOverlapBase | None:
    """The exons of ``transcript`` that ``loci`` overlap, else the introns they lie in; None
    when they lie outside its exons."""
    ordered = sorted(transcript.exons)
    count = len(ordered)

    def number(index: int) -> int:
        """The number along the transcript of the exon at ``index`` in coordinate order."""
        return count - index if transcript.strand < 0 else index + 1

    exons: set[int] = set()
    introns: set[int] = set()
    for locus in (locus for locus in loci if locus.chrom == transcript.chrom):
        hit = {
            number(index)
            for index, (start, end) in enumerate(ordered)
            if start <= locus.end and end >= locus.start
        }
        if hit:
            exons |= hit
            continue
        # A locus that overlaps no exon lies in one gap between two of them, or outside them.
        introns |= {
            min(number(index), number(index + 1))
            for index in range(count - 1)
            if ordered[index][1] < locus.start and locus.end < ordered[index + 1][0]
        }
    if not exons and not introns:
        return None
    return SvGeneOverlapBase(
        gene=transcript.gene,
        transcript_id=transcript.transcript_id,
        mane_select=transcript.mane_select,
        exon_count=count,
        exons=sorted(exons),
        introns=[] if exons else sorted(introns),
        # A locus over the transcript's first exon to its last; a breakend's point loci never are.
        whole_transcript=any(
            locus.chrom == transcript.chrom and locus.start <= ordered[0][0] and locus.end >= ordered[-1][1]
            for locus in loci
        ),
    )


def _number_runs(numbers: Sequence[int]) -> str:
    """Ascending numbers with each run of consecutive ones written as its ends: ``1-3, 5``."""
    runs: list[list[int]] = []
    for number in numbers:
        if runs and number == runs[-1][-1] + 1:
            runs[-1].append(number)
        else:
            runs.append([number])
    return ", ".join(str(run[0]) if len(run) == 1 else f"{run[0]}-{run[-1]}" for run in runs)


def gene_overlap_text(gene: SvGeneOverlapBase) -> str:
    """One gene's overlap in words, as the SV export writes it:
    ``GENEA exons 2-3 of 4 (TXA, MANE Select)`` or ``GENEA intron 2 of 3 (TXA)``."""
    transcript = f"{gene.transcript_id}, MANE Select" if gene.mane_select else gene.transcript_id
    if gene.exons:
        numbers, noun, total = gene.exons, "exon", gene.exon_count
    else:
        numbers, noun, total = gene.introns, "intron", gene.exon_count - 1
    plural = "" if len(numbers) == 1 else "s"
    return f"{gene.gene} {noun}{plural} {_number_runs(numbers)} of {total} ({transcript})"


def gene_location(loci: Sequence[Locus], transcripts: Sequence[Transcript]) -> SvGeneLocation:
    """Where an SV read at ``loci`` lies against ``transcripts``, one per gene it overlaps:
    the genes on the SV's own chromosome first (a breakend's mate's after them), in genomic
    order."""
    own_chrom = loci[0].chrom if loci else ""
    genes = [
        overlap
        for transcript in sorted(
            transcripts, key=lambda item: (item.chrom != own_chrom, item.start, item.gene)
        )
        if (overlap := transcript_overlap(transcript, loci)) is not None
    ]
    if any(gene.exons for gene in genes):
        return SvGeneLocation(location="exonic", genes=genes)
    if genes:
        return SvGeneLocation(location="intronic", genes=genes)
    return SvGeneLocation(location="intergenic")


def kept_over_exons(location: SvGeneLocation | None) -> bool:
    """Whether the SV search's exon filter (``exonic_only``) keeps an SV at ``location``: one over
    an exon, and one without a location (an assembly without transcripts), which no transcript
    places outside the exons."""
    return location is None or location.location == "exonic"


# Each locus's genes, one transcript per gene by the order the module states. A transcript
# overlaps [start, end] when it starts no later than the end and ends no earlier than the
# start; as no transcript is longer than the assembly's longest, it starts no earlier than
# start − longest, which bounds the read of the (assembly_id, chr, start, end) index.
_OVERLAPPING_TRANSCRIPTS_SQL = text(
    """
    WITH locus AS (
        SELECT *
        FROM unnest(
            CAST(:keys AS text[]),
            CAST(:chroms AS text[]),
            CAST(:starts AS bigint[]),
            CAST(:ends AS bigint[])
        ) AS locus(key, chr, start, "end")
    )
    SELECT DISTINCT ON (locus.key, COALESCE(NULLIF(btrim(g.hgnc_symbol), ''), g.extra ->> 'ensembl_gene_id', g.gene_id))
        locus.key,
        -- A transcript whose gene the reference does not name: its Ensembl gene, else itself.
        COALESCE(NULLIF(btrim(g.hgnc_symbol), ''), g.extra ->> 'ensembl_gene_id', g.gene_id) AS gene,
        g.gene_id,
        g.chr,
        g.start,
        g.strand,
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["MANE_Select"]'::jsonb AS mane_select,
        ARRAY(
            SELECT (exon ->> 'start')::bigint FROM jsonb_array_elements(g.exons) AS exon
        ) AS exon_starts,
        ARRAY(
            SELECT (exon ->> 'end')::bigint FROM jsonb_array_elements(g.exons) AS exon
        ) AS exon_ends
    FROM locus
    JOIN genes AS g
      ON g.assembly_id = CAST(:assembly_id AS uuid)
     AND g.chr = locus.chr
     AND g.start BETWEEN locus.start - CAST(:longest AS bigint) AND locus."end"
     AND g."end" >= locus.start
    WHERE jsonb_array_length(g.exons) > 0
      AND (
        g.extra ->> 'gene_type' = 'protein_coding'
        OR (g.extra ->> 'gene_type' IS NULL AND left(g.gene_id, 3) = 'NM_')
      )
    ORDER BY
        locus.key,
        COALESCE(NULLIF(btrim(g.hgnc_symbol), ''), g.extra ->> 'ensembl_gene_id', g.gene_id),
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["MANE_Select"]'::jsonb DESC,
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["Ensembl_canonical"]'::jsonb DESC,
        jsonb_array_length(g.exons) DESC,
        g."end" - g.start DESC,
        g.gene_id
    """
)


async def fetch_sv_gene_locations(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    records: Sequence[StructuralVariantRecord],
) -> dict[str, SvGeneLocation]:
    """Each record's location, keyed by its variant id; empty when the assembly holds no
    transcripts."""
    if not assembly_id or not records:
        return {}
    longest = (
        await session.execute(
            text('SELECT max("end" - start) FROM genes WHERE assembly_id = CAST(:assembly_id AS uuid)'),
            {"assembly_id": assembly_id},
        )
    ).scalar()
    if longest is None:
        return {}
    loci_by_variant = {record.variant_id: sv_loci(record) for record in records}
    located = [(variant_id, locus) for variant_id, loci in loci_by_variant.items() for locus in loci]
    rows = (
        await session.execute(
            _OVERLAPPING_TRANSCRIPTS_SQL,
            {
                "assembly_id": assembly_id,
                "longest": int(longest),
                "keys": [variant_id for variant_id, _locus in located],
                "chroms": [locus.chrom for _variant_id, locus in located],
                "starts": [locus.start for _variant_id, locus in located],
                "ends": [locus.end for _variant_id, locus in located],
            },
        )
    ).mappings().all()
    transcripts: dict[str, list[Transcript]] = {variant_id: [] for variant_id in loci_by_variant}
    for row in rows:
        transcripts[row["key"]].append(
            Transcript(
                gene=str(row["gene"]),
                transcript_id=str(row["gene_id"]),
                chrom=str(row["chr"]),
                start=int(row["start"]),
                strand=int(row["strand"]),
                mane_select=bool(row["mane_select"]),
                exons=tuple(zip(row["exon_starts"], row["exon_ends"], strict=True)),
            )
        )
    return {
        variant_id: gene_location(loci, transcripts[variant_id])
        for variant_id, loci in loci_by_variant.items()
    }
