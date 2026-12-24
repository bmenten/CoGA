"""Where a structural variant lies against the genes of its assembly: over exons, which ones
and how many (``exonic``), only in introns (``intronic``), or outside every gene
(``intergenic``).

Read from the assembly's stored transcripts (``genes``) when the SV is shown, as its cytoband
is (``cytoband_labels``): the SV's own gene list is its caller's annotation, which can name the
genes beside it as well. A segment call, which no caller annotates, takes its gene list from here
when it is made (``family_package_datasets_copy_number._replace_segment_calls``).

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
* The genes beside an SV (``fetch_flanking_genes``), which the SV ranking matches the phenotype
  on for an SV outside every gene: at each of its loci, the read gene whose transcript ends
  nearest before it and the one that starts nearest after it, each within 1 Mb.
* How many of them the SV hits an exon of (``exon_hit_gene_count``): the number the CNV (ClinGen)
  classification reads, served with the SV and frozen with its classification. It is not known
  where a part of the SV could not be read (``SvGeneLocation.complete``).
* The genes a region of interest written as a region lies in (``fetch_locus_genes``), which
  name it (``roi_gene_lookup``), and those of a conventional NIPT's segmental CNVs
  (``fetch_genes_by_locus``, ``cnipt_finding_names``).
* Where a named gene lies (``fetch_gene_places``), and so whether an SV is read in it at all: a
  carrier screen says in which of its genes none is (``couple_screen``).

An assembly that holds no transcripts gives no SV a location: without them, none can be
called intergenic.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace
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
    # Whether the genes could be read at all of the SV. Not for a breakend whose mate its call does
    # not name, nor on a chromosome the reference holds none of the read transcripts of (an unplaced
    # contig; chrM in a RefSeq-derived reference): it can then hit genes that are not among these.
    complete: bool = True


# How far beside an SV outside every gene its genes are looked for: the nearest gene on each
# side within this reach, whose regulation (a promoter, an enhancer) the SV may disturb (the
# owner's decision of 2 December 2026).
FLANKING_REACH = 1_000_000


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
    first, last = ordered[0][0], ordered[-1][1]
    five_prime_end = last if transcript.strand < 0 else first
    on_chrom = [locus for locus in loci if locus.chrom == transcript.chrom]

    def number(index: int) -> int:
        """The number along the transcript of the exon at ``index`` in coordinate order."""
        return count - index if transcript.strand < 0 else index + 1

    exons: set[int] = set()
    introns: set[int] = set()
    for locus in on_chrom:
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
        whole_transcript=any(locus.start <= first and locus.end >= last for locus in on_chrom),
        # A locus that starts at the transcript's first base, or ends at its last, takes it from that
        # side. Counted by position, so that an insertion's or a breakend's one position is one end.
        ends_inside=len(
            {locus.start for locus in on_chrom if first < locus.start <= last}
            | {locus.end for locus in on_chrom if first <= locus.end < last}
        ),
        covers_five_prime_end=any(locus.start <= five_prime_end <= locus.end for locus in on_chrom),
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


def exon_hit_gene_count(location: SvGeneLocation | None) -> int | None:
    """How many protein-coding genes an SV at ``location`` hits an exon of: the gene count (section
    3) its CNV classification is suggested. None where its genes are not known: without a location
    (an assembly without transcripts), and with one read in part (``complete``). The caller's own
    list never stands in: it can name non-coding genes and the genes beside the SV."""
    if location is None or not location.complete:
        return None
    return sum(1 for gene in location.genes if gene.exons)


# A gene as the module names it: its symbol, else its Ensembl gene ID, else its transcript's ID.
GENE_NAME_SQL = "COALESCE(NULLIF(btrim(g.hgnc_symbol), ''), g.extra ->> 'ensembl_gene_id', g.gene_id)"
# The order that puts a gene's main transcript first, by the rule the module states.
MAIN_TRANSCRIPT_ORDER_SQL = """
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["MANE_Select"]'::jsonb DESC,
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["Ensembl_canonical"]'::jsonb DESC,
        jsonb_array_length(g.exons) DESC,
        g."end" - g.start DESC,
        g.gene_id"""
# A transcript's exons as two columns, ``exon_starts`` and ``exon_ends``.
EXON_COLUMNS_SQL = """
        ARRAY(
            SELECT (exon ->> 'start')::bigint FROM jsonb_array_elements(g.exons) AS exon
        ) AS exon_starts,
        ARRAY(
            SELECT (exon ->> 'end')::bigint FROM jsonb_array_elements(g.exons) AS exon
        ) AS exon_ends"""
# The transcripts the module reads: a protein-coding gene's, or, where the reference states no
# gene types, a curated mRNA's (NM_).
_READ_TRANSCRIPT_SQL = """jsonb_array_length(g.exons) > 0
      AND (
        g.extra ->> 'gene_type' = 'protein_coding'
        OR (g.extra ->> 'gene_type' IS NULL AND left(g.gene_id, 3) = 'NM_')
      )"""
# The loci read, each an SV's variant id with one of its loci, in the order given.
_LOCUS_SQL = """locus AS (
        SELECT *
        FROM unnest(
            CAST(:keys AS text[]),
            CAST(:chroms AS text[]),
            CAST(:starts AS bigint[]),
            CAST(:ends AS bigint[])
        ) WITH ORDINALITY AS locus(key, chr, start, "end", ord)
    )"""

# Which of :chroms the assembly holds a read transcript on.
_CHROMOSOMES_READ_SQL = text(
    f"""
    SELECT asked.chr
    FROM unnest(CAST(:chroms AS text[])) AS asked(chr)
    WHERE EXISTS (
        SELECT 1
        FROM genes AS g
        WHERE g.assembly_id = CAST(:assembly_id AS uuid)
          AND g.chr = asked.chr
          AND {_READ_TRANSCRIPT_SQL}
    )
    """
)

_LONGEST_TRANSCRIPT_SQL = text('SELECT max("end" - start) FROM genes WHERE assembly_id = CAST(:assembly_id AS uuid)')

# Each locus's genes, one transcript per gene by the order the module states. A transcript
# overlaps [start, end] when it starts no later than the end and ends no earlier than the
# start; as no transcript is longer than the assembly's longest, it starts no earlier than
# start − longest, which bounds the read of the (assembly_id, chr, start, end) index.
_OVERLAPPING_TRANSCRIPTS_SQL = text(
    f"""
    WITH {_LOCUS_SQL}
    SELECT DISTINCT ON (locus.key, {GENE_NAME_SQL})
        locus.key,
        -- A transcript whose gene the reference does not name: its Ensembl gene, else itself.
        {GENE_NAME_SQL} AS gene,
        g.gene_id,
        g.chr,
        g.start,
        g.strand,
        COALESCE(g.extra -> 'tags', '[]'::jsonb) @> '["MANE_Select"]'::jsonb AS mane_select,
        {EXON_COLUMNS_SQL}
    FROM locus
    JOIN genes AS g
      ON g.assembly_id = CAST(:assembly_id AS uuid)
     AND g.chr = locus.chr
     AND g.start BETWEEN locus.start - CAST(:longest AS bigint) AND locus."end"
     AND g."end" >= locus.start
    WHERE {_READ_TRANSCRIPT_SQL}
    ORDER BY
        locus.key,
        {GENE_NAME_SQL},
        {MAIN_TRANSCRIPT_ORDER_SQL}
    """
)


# The place of each gene of :symbols, on the transcript the module reads it on before any other.
_GENE_PLACES_SQL = text(
    f"""
    SELECT DISTINCT ON (upper(g.hgnc_symbol)) upper(g.hgnc_symbol) AS symbol, g.chr, g.start, g."end"
    FROM genes AS g
    WHERE g.assembly_id = CAST(:assembly_id AS uuid)
      AND upper(g.hgnc_symbol) = ANY(CAST(:symbols AS text[]))
      AND {_READ_TRANSCRIPT_SQL}
    ORDER BY
        upper(g.hgnc_symbol),
        {MAIN_TRANSCRIPT_ORDER_SQL}
    """
)


# The nearest gene on each side of each locus, within :reach. A gene ending before the locus
# starts no earlier than its end − longest, which bounds the read of the index as above.
_FLANKING_GENES_SQL = text(
    f"""
    WITH {_LOCUS_SQL}
    SELECT locus.key, beside.gene
    FROM locus
    CROSS JOIN LATERAL (
        (
            SELECT 0 AS side, {GENE_NAME_SQL} AS gene
            FROM genes AS g
            WHERE g.assembly_id = CAST(:assembly_id AS uuid)
              AND g.chr = locus.chr
              AND g.start BETWEEN locus.start - CAST(:reach AS bigint) - CAST(:longest AS bigint)
                              AND locus.start - 1
              AND g."end" BETWEEN locus.start - CAST(:reach AS bigint) AND locus.start - 1
              AND {_READ_TRANSCRIPT_SQL}
            ORDER BY g."end" DESC, gene
            LIMIT 1
        )
        UNION ALL
        (
            SELECT 1 AS side, {GENE_NAME_SQL} AS gene
            FROM genes AS g
            WHERE g.assembly_id = CAST(:assembly_id AS uuid)
              AND g.chr = locus.chr
              AND g.start BETWEEN locus."end" + 1 AND locus."end" + CAST(:reach AS bigint)
              AND {_READ_TRANSCRIPT_SQL}
            ORDER BY g.start, gene
            LIMIT 1
        )
    ) AS beside
    ORDER BY locus.ord, beside.side
    """
)


# Where a session keeps the longest transcript of each assembly it read (``longest_transcript``).
_LONGEST_TRANSCRIPT_INFO = "sv_gene_location.longest_transcript"


async def longest_transcript(session: AsyncSession, assembly_id: str) -> int | None:
    """The length of the assembly's longest transcript, which bounds every read of its genes by
    locus; None when it holds none. Read once per session, a request's: the exon filter, the
    ranking's genes and the page's genes of one SV search all bound their reads with the one
    value, kept in ``session.info``. A gene reference load replaces the ``genes`` rows in a
    session of its own."""
    known: dict[str, int | None] = session.info.setdefault(_LONGEST_TRANSCRIPT_INFO, {})
    if assembly_id not in known:
        longest = (await session.execute(_LONGEST_TRANSCRIPT_SQL, {"assembly_id": assembly_id})).scalar()
        known[assembly_id] = None if longest is None else int(longest)
    return known[assembly_id]


def _loci_params(loci_by_variant: dict[str, list[Locus]]) -> dict[str, list[str] | list[int]]:
    """The loci as ``_LOCUS_SQL`` reads them: each variant id once per locus, in order."""
    located = [(variant_id, locus) for variant_id, loci in loci_by_variant.items() for locus in loci]
    return {
        "keys": [variant_id for variant_id, _locus in located],
        "chroms": [locus.chrom for _variant_id, locus in located],
        "starts": [locus.start for _variant_id, locus in located],
        "ends": [locus.end for _variant_id, locus in located],
    }


async def _chromosomes_without_transcripts(
    session: AsyncSession, assembly_id: str, chroms: set[str]
) -> set[str]:
    """Those of ``chroms`` the assembly holds none of the read transcripts on: nothing is known
    of the genes there."""
    if not chroms:
        return set()
    read = (
        await session.execute(_CHROMOSOMES_READ_SQL, {"assembly_id": assembly_id, "chroms": sorted(chroms)})
    ).mappings().all()
    return chroms - {str(row["chr"]) for row in read}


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
    longest = await longest_transcript(session, assembly_id)
    if longest is None:
        return {}
    loci_by_variant = {record.variant_id: sv_loci(record) for record in records}
    rows = (
        await session.execute(
            _OVERLAPPING_TRANSCRIPTS_SQL,
            {"assembly_id": assembly_id, "longest": longest, **_loci_params(loci_by_variant)},
        )
    ).mappings().all()
    unread = await _chromosomes_without_transcripts(
        session,
        assembly_id,
        {locus.chrom for loci in loci_by_variant.values() for locus in loci} - {str(row["chr"]) for row in rows},
    )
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
    located: dict[str, SvGeneLocation] = {}
    for record in records:
        loci = loci_by_variant[record.variant_id]
        mate_unknown = is_translocation_sv_type(record.sv_type) and len(loci) == 1
        located[record.variant_id] = replace(
            gene_location(loci, transcripts[record.variant_id]),
            complete=not mate_unknown and unread.isdisjoint(locus.chrom for locus in loci),
        )
    return located


async def fetch_flanking_genes(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    records: Sequence[StructuralVariantRecord],
) -> dict[str, list[str]]:
    """The genes beside each record: at each of its loci, the nearest gene the module reads on
    each side, within ``FLANKING_REACH``. Keyed by variant id, each gene once, a locus's left
    gene before its right one; a record with none beside it is left out, and so is every
    record where the assembly holds no transcripts."""
    if not assembly_id or not records:
        return {}
    longest = await longest_transcript(session, assembly_id)
    if longest is None:
        return {}
    loci_by_variant = {record.variant_id: sv_loci(record) for record in records}
    rows = (
        await session.execute(
            _FLANKING_GENES_SQL,
            {
                "assembly_id": assembly_id,
                "longest": longest,
                "reach": FLANKING_REACH,
                **_loci_params(loci_by_variant),
            },
        )
    ).mappings().all()
    flanking: dict[str, list[str]] = {}
    for row in rows:
        genes = flanking.setdefault(row["key"], [])
        if str(row["gene"]) not in genes:
            genes.append(str(row["gene"]))
    return flanking


async def fetch_genes_by_locus(
    session: AsyncSession, *, assembly_id: str | None, loci: Mapping[str, Locus]
) -> dict[str, list[str]] | None:
    """The genes the module reads that each of ``loci`` overlaps, by its key: each gene once, in
    the order their read transcripts start. None where the assembly holds no transcripts, so that
    no locus of it reads as one without genes."""
    longest = await longest_transcript(session, assembly_id) if assembly_id else None
    if longest is None:
        return None
    rows = (
        await session.execute(
            _OVERLAPPING_TRANSCRIPTS_SQL,
            {
                "assembly_id": assembly_id,
                "longest": longest,
                **_loci_params({key: [locus] for key, locus in loci.items()}),
            },
        )
    ).mappings().all()
    found: dict[str, set[tuple[int, str]]] = {key: set() for key in loci}
    for row in rows:
        found[row["key"]].add((int(row["start"]), str(row["gene"])))
    return {key: [gene for _start, gene in sorted(genes)] for key, genes in found.items()}


async def fetch_locus_genes(session: AsyncSession, *, assembly_id: str, locus: Locus) -> list[str]:
    """The genes the module reads that ``locus`` overlaps (``fetch_genes_by_locus``); none where
    the assembly holds no transcripts."""
    genes = await fetch_genes_by_locus(session, assembly_id=assembly_id, loci={"locus": locus})
    return genes["locus"] if genes else []


async def fetch_gene_places(
    session: AsyncSession, *, assembly_id: str | None, symbols: Collection[str]
) -> dict[str, Locus]:
    """Where each gene of ``symbols`` (in capitals) lies, by its symbol. One the module does not read
    is left out: a non-coding gene, and one the assembly holds no transcript of."""
    rows = await session.execute(_GENE_PLACES_SQL, {"assembly_id": assembly_id, "symbols": sorted(symbols)})
    return {
        row["symbol"]: Locus(str(row["chr"]), int(row["start"]), int(row["end"])) for row in rows.mappings().all()
    }
