"""Where an SV lies against the genes (``sv_gene_location``): over exons, by number and how
many, only in introns, or outside every gene.

The exons are numbered along the transcript, so on the minus strand exon 1 is the right-most;
a breakend is read at its two breakpoints, never over the stretch between them; an assembly
without transcripts gives no SV a location; and the genes beside an SV are read at each of its
loci. Synthetic genes only (``GENEA``…).
"""

from __future__ import annotations

from dataclasses import asdict, replace
from typing import Any

import pytest

from backend.app.routers.families_structural_variants import _family_sv_export_cell
from backend.app.schemas import GeneAcmgSecondaryFindingOut, SvGeneLocationOut, SvGeneOverlapOut, VariantOut
from backend.app.services.clickhouse_variant_records import StructuralVariantRecord
from backend.app.services.sv_gene_location import (
    FLANKING_REACH,
    Locus,
    Transcript,
    fetch_flanking_genes,
    fetch_locus_genes,
    fetch_sv_gene_locations,
    gene_location,
    exon_hit_gene_count,
    kept_over_exons,
    sv_loci,
)

# Four exons on each strand, 1-based and inclusive as the genes table stores them.
_EXONS = ((1_000, 1_100), (2_000, 2_100), (3_000, 3_100), (4_000, 4_100))
PLUS = Transcript("GENEA", "TXA", "1", 1_000, 1, True, _EXONS)
MINUS = Transcript("GENEB", "TXB", "1", 1_000, -1, False, _EXONS)


def _record(
    sv_type: str,
    start: int,
    end: int,
    *,
    remote_chr: str | None = None,
    remote_start: int | None = None,
) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=f"{sv_type}-{start}",
        chr="chr1",
        start=start,
        end=end,
        sv_type=sv_type,
        source="needlr",
        remote_chr=remote_chr,
        remote_start=remote_start,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        annotations=[],
        calls=[],
    )


def test_deletion_over_two_exons_names_them_by_number() -> None:
    location = gene_location([Locus("1", 1_950, 3_050)], [PLUS])

    assert location.location == "exonic"
    [gene] = location.genes
    assert (gene.gene, gene.transcript_id, gene.mane_select) == ("GENEA", "TXA", True)
    assert gene.exons == [2, 3]
    assert gene.exon_count == 4
    assert gene.introns == []
    # Over two of its four exons: not the whole transcript.
    assert gene.whole_transcript is False


def test_minus_strand_numbers_exons_from_the_right() -> None:
    # The same stretch over the same coordinates: on the minus strand the right-most exon is 1.
    location = gene_location([Locus("1", 3_950, 4_200)], [MINUS])

    assert location.genes[0].exons == [1]


def test_sv_within_one_intron_is_intronic_with_its_number() -> None:
    plus = gene_location([Locus("1", 2_200, 2_800)], [PLUS])
    minus = gene_location([Locus("1", 2_200, 2_800)], [MINUS])

    assert plus.location == "intronic"
    assert plus.genes[0].exons == []
    # Between exons 2 and 3 on the plus strand; between exons 3 and 2 on the minus strand.
    assert plus.genes[0].introns == [2]
    assert minus.genes[0].introns == [2]
    left = gene_location([Locus("1", 1_200, 1_300)], [MINUS])
    assert left.genes[0].introns == [3]


def test_deletion_of_the_whole_gene_holds_every_exon() -> None:
    location = gene_location([Locus("1", 500, 5_000)], [MINUS])

    assert location.genes[0].exons == [1, 2, 3, 4]
    # It spans the transcript from its first exon to its last.
    assert location.genes[0].whole_transcript is True


@pytest.mark.parametrize(
    ("start", "end", "ends", "side"),
    [
        (1_020, 1_080, 2, None),  # both ends in the first exon
        (1_020, 4_050, 2, None),  # from the first exon to the last
        (2_200, 2_800, 2, None),  # in an intron
        (1_000, 1_080, 1, "left"),  # from the first base on
        (900, 2_050, 1, "left"),
        (900, 4_050, 1, "left"),  # over every exon, ending in the last
        (900, 1_000, 1, "left"),  # the first base alone
        (3_050, 4_100, 1, "right"),  # to the last base
        (1_050, 5_000, 1, "right"),  # over every exon, starting in the first
        (4_100, 5_000, 1, "right"),  # the last base alone
        (900, 5_000, 0, "both"),
        (1_000, 4_100, 0, "both"),  # exactly the transcript
    ],
)
def test_the_ends_of_an_sv_inside_a_transcript_are_counted_and_its_5_prime_end_told(
    start: int, end: int, ends: int, side: str | None
) -> None:
    [plus] = gene_location([Locus("1", start, end)], [PLUS]).genes
    [minus] = gene_location([Locus("1", start, end)], [MINUS]).genes

    assert (plus.ends_inside, minus.ends_inside) == (ends, ends)
    assert plus.within_transcript is (ends == 2)
    assert plus.whole_transcript is (ends == 0)
    # The 5' end is the left one on the plus strand and the right one on the minus strand: over
    # every exon, the side the gene is cut from is not in the exons it hits.
    assert (plus.covers_five_prime_end, minus.covers_five_prime_end) == (
        side in ("left", "both"),
        side in ("right", "both"),
    )


def test_an_insertion_and_each_breakend_count_one_end() -> None:
    [insertion] = gene_location([Locus("1", 2_050, 2_050)], [PLUS]).genes
    [one] = gene_location(sv_loci(_record("BND", 2_500, 2_500, remote_chr="5", remote_start=9)), [PLUS]).genes
    [both] = gene_location(sv_loci(_record("BND", 1_200, 1_200, remote_chr="1", remote_start=3_500)), [PLUS]).genes

    assert (insertion.ends_inside, one.ends_inside, both.ends_inside) == (1, 1, 2)


def test_sv_outside_every_gene_is_intergenic() -> None:
    assert asdict(gene_location([Locus("1", 10_000, 20_000)], [])) == {
        "location": "intergenic",
        "genes": [],
        "complete": True,
    }


def test_sv_beside_a_transcript_names_no_gene() -> None:
    # A transcript whose exons the SV neither overlaps nor lies between is not hit.
    location = gene_location([Locus("1", 5_000, 6_000)], [PLUS])

    assert location.location == "intergenic"


def test_exonic_wins_over_intronic_across_genes_listed_in_genomic_order() -> None:
    # GENEC starts after GENEA and holds the stretch in its first intron.
    later = Transcript("GENEC", "TXC", "1", 1_500, 1, False, ((1_500, 1_510), (9_000, 9_100)))
    location = gene_location([Locus("1", 2_200, 2_800)], [later, PLUS])

    assert location.location == "intronic"
    deletion = gene_location([Locus("1", 2_050, 2_800)], [later, PLUS])
    assert deletion.location == "exonic"
    assert [gene.gene for gene in deletion.genes] == ["GENEA", "GENEC"]
    assert deletion.genes[1].introns == [1]


def test_the_exon_filter_keeps_an_sv_over_an_exon_or_without_a_location() -> None:
    # Over an exon of GENEA: kept; in its intron or beside it: left out.
    assert kept_over_exons(gene_location([Locus("1", 2_050, 2_800)], [PLUS]))
    assert not kept_over_exons(gene_location([Locus("1", 2_200, 2_800)], [PLUS]))
    assert not kept_over_exons(gene_location([Locus("1", 5_000, 6_000)], [PLUS]))
    # An assembly without transcripts places no SV outside the exons.
    assert kept_over_exons(None)


def test_the_cnv_classification_counts_the_genes_an_sv_hits_an_exon_of() -> None:
    # What the CNV classification's gene content (1A, 1B) and gene count (section 3) rest on.
    # GENEC holds the stretch in its first intron, GENEA an exon over it: one gene is hit.
    later = Transcript("GENEC", "TXC", "1", 1_500, 1, False, ((1_500, 1_510), (9_000, 9_100)))
    assert exon_hit_gene_count(gene_location([Locus("1", 2_050, 2_800)], [later, PLUS])) == 1
    # Both strands' genes count, each once, whatever its transcript.
    assert exon_hit_gene_count(gene_location([Locus("1", 2_050, 2_800)], [PLUS, MINUS])) == 2
    # An SV in an intron hits none, and one outside every gene hits none.
    assert exon_hit_gene_count(gene_location([Locus("1", 2_200, 2_800)], [PLUS])) == 0
    assert exon_hit_gene_count(gene_location([Locus("1", 5_000, 6_000)], [PLUS])) == 0
    # An assembly without transcripts gives no number: the classification suggests neither the
    # gene content nor the gene count, and the caller's gene list never stands in.
    assert exon_hit_gene_count(None) is None
    # Nor does an SV whose genes were read in part, whatever the part that was read hits.
    part = gene_location([Locus("1", 2_050, 2_800)], [PLUS])
    assert exon_hit_gene_count(replace(part, complete=False)) is None


def test_spanning_types_are_read_over_their_span() -> None:
    for sv_type in ("DEL", "DUP", "INV", "CNV", "INS"):
        assert sv_loci(_record(sv_type, 2_000, 9_000)) == [Locus("1", 2_000, 9_000)]


def test_breakend_is_read_at_its_two_breakpoints_not_between_them() -> None:
    bnd = _record("BND", 2_500, 2_501, remote_chr="chr5", remote_start=3_050)
    assert sv_loci(bnd) == [Locus("1", 2_500, 2_500), Locus("5", 3_050, 3_050)]

    mate_gene = Transcript("GENED", "TXD", "5", 1_000, 1, False, _EXONS)
    location = gene_location(sv_loci(bnd), [mate_gene, PLUS])
    # Its own breakpoint lies in an intron of GENEA, its mate in exon 3 of GENED: the genes
    # of its own chromosome first.
    assert location.location == "exonic"
    assert [(gene.gene, gene.exons, gene.introns) for gene in location.genes] == [
        ("GENEA", [], [2]),
        ("GENED", [3], []),
    ]
    # A breakend spans no gene whole.
    assert not any(gene.whole_transcript for gene in location.genes)
    # A breakend without a mate is read at its own breakpoint only.
    assert sv_loci(_record("BND", 2_500, 2_500)) == [Locus("1", 2_500, 2_500)]


def test_intrachromosomal_breakend_does_not_cover_the_exons_between_its_ends() -> None:
    bnd = _record("BND", 1_200, 1_200, remote_chr="1", remote_start=3_500)

    location = gene_location(sv_loci(bnd), [PLUS])

    assert location.location == "intronic"
    assert location.genes[0].introns == [1, 3]


def _served(gene: str, transcript_id: str, mane_select: bool, exon_count: int, **overlap: Any) -> SvGeneOverlapOut:
    """An overlapped gene as the page serves it, the gene reference knowing nothing of it."""
    return SvGeneOverlapOut(
        gene=gene,
        transcript_id=transcript_id,
        mane_select=mane_select,
        exon_count=exon_count,
        whole_transcript=False,
        ends_inside=1,
        covers_five_prime_end=True,
        dosage=None,
        ranked_dosage="haploinsufficiency",
        ranked_dosage_score=None,
        inheritance=[],
        diseases=[],
        disease="none",
        pli=None,
        acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_consulted"),
        **overlap,
    )


def test_export_writes_the_location_and_each_gene_in_words() -> None:
    located = VariantOut(
        id="SV-1",
        chr="1",
        start=1_000,
        end=90_000,
        type="DEL",
        # The gene its annotation names first, beside the genes it overlaps.
        gene="NEIGHBOUR",
        gene_location=SvGeneLocationOut(
            location="exonic",
            genes=[
                _served("GENEA", "TXA", True, 12, exons=[1, 2, 3, 5]),
                _served("GENEB", "TXB", False, 4, introns=[2]),
                _served("GENEC", "TXC", False, 9, exons=[9]),
            ],
        ),
    )
    unlocated = located.model_copy(update={"gene_location": None})

    assert _family_sv_export_cell(located, "gene_location") == "exonic"
    assert _family_sv_export_cell(located, "gene_location_genes") == (
        "GENEA exons 1-3, 5 of 12 (TXA, MANE Select); GENEB intron 2 of 3 (TXB); "
        "GENEC exon 9 of 9 (TXC)"
    )
    # The Gene stays the one the annotation names, as the report and the signed record read it.
    assert _family_sv_export_cell(located, "gene") == "NEIGHBOUR"
    # Where the assembly holds no transcripts, nothing is said about the genes.
    assert _family_sv_export_cell(unlocated, "gene_location") == ""
    assert _family_sv_export_cell(unlocated, "gene_location_genes") == ""


class _Result:
    def __init__(self, *, scalar: Any = None, rows: list[dict[str, Any]] | None = None) -> None:
        self._scalar = scalar
        self._rows = rows or []

    def scalar(self) -> Any:
        return self._scalar

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Session:
    """Answers the longest-transcript read, then the overlap read with ``rows``; and, apart from
    those, which of the chromosomes asked for the assembly holds transcripts on (``with_genes``)."""

    def __init__(
        self, longest: int | None, rows: list[dict[str, Any]], with_genes: tuple[str, ...] = ("1", "5")
    ) -> None:
        self._answers = [_Result(scalar=longest), _Result(rows=rows)]
        self._with_genes = with_genes
        self.params: list[dict[str, Any]] = []
        self.chroms_asked: list[list[str]] = []
        self.info: dict[str, Any] = {}

    async def execute(self, _query: Any, params: dict[str, Any]) -> _Result:
        if set(params) == {"assembly_id", "chroms"}:
            self.chroms_asked.append(params["chroms"])
            return _Result(rows=[{"chr": chrom} for chrom in params["chroms"] if chrom in self._with_genes])
        self.params.append(params)
        return self._answers[len(self.params) - 1]


@pytest.mark.asyncio
async def test_fetch_reads_each_sv_at_its_loci_and_locates_it() -> None:
    deletion = _record("DEL", 1_950, 3_050)
    bnd = _record("BND", 20_000, 20_000, remote_chr="5", remote_start=30_000)
    session = _Session(
        2_000_000,
        [
            {
                "key": deletion.variant_id,
                "gene": "GENEA",
                "gene_id": "TXA",
                "chr": "1",
                "start": 1_000,
                "strand": 1,
                "mane_select": True,
                "exon_starts": [start for start, _end in _EXONS],
                "exon_ends": [end for _start, end in _EXONS],
            }
        ],
    )

    locations = await fetch_sv_gene_locations(
        session,  # type: ignore[arg-type]
        assembly_id="assembly",
        records=[deletion, bnd],
    )

    assert locations[deletion.variant_id].genes[0].exons == [2, 3]
    assert locations[bnd.variant_id].location == "intergenic"
    overlap_params = session.params[1]
    assert overlap_params["longest"] == 2_000_000
    assert overlap_params["keys"] == [deletion.variant_id, bnd.variant_id, bnd.variant_id]
    assert overlap_params["chroms"] == ["1", "1", "5"]
    assert overlap_params["starts"] == [1_950, 20_000, 30_000]
    assert overlap_params["ends"] == [3_050, 20_000, 30_000]
    # Both ends of the breakend were read, and only the chromosome no gene was found on is asked for.
    assert session.chroms_asked == [["5"]]
    assert [location.complete for location in locations.values()] == [True, True]


@pytest.mark.asyncio
async def test_an_sv_whose_genes_were_not_all_read_has_no_gene_count() -> None:
    """Nothing found is not "no gene" where nothing could be read: 1B (-0.60) is not suggested for
    an SV on a chromosome the reference holds no transcripts of, nor for a breakend whose other end
    its call does not name."""
    contig = replace(_record("DEL", 1_000, 2_000), chr="chrM")
    onto_contig = _record("TRA", 20_000, 20_000, remote_chr="Un_1", remote_start=5)
    no_mate = _record("BND", 30_000, 30_000)
    intergenic = _record("DEL", 40_000, 41_000)
    session = _Session(2_000_000, [])

    locations = await fetch_sv_gene_locations(
        session,  # type: ignore[arg-type]
        assembly_id="assembly",
        records=[contig, onto_contig, no_mate, intergenic],
    )

    assert session.chroms_asked == [["1", "M", "Un_1"]]
    assert {variant_id: exon_hit_gene_count(location) for variant_id, location in locations.items()} == {
        contig.variant_id: None,
        onto_contig.variant_id: None,
        no_mate.variant_id: None,
        intergenic.variant_id: 0,
    }


@pytest.mark.asyncio
async def test_assembly_without_transcripts_locates_no_sv() -> None:
    session = _Session(None, [])

    locations = await fetch_sv_gene_locations(
        session,  # type: ignore[arg-type]
        assembly_id="assembly",
        records=[_record("DEL", 1_000, 2_000)],
    )

    # Never "intergenic": without transcripts nothing is known about the genes.
    assert locations == {}
    assert len(session.params) == 1


@pytest.mark.asyncio
async def test_no_assembly_or_no_records_reads_nothing() -> None:
    session = _Session(1, [])

    assert await fetch_sv_gene_locations(session, assembly_id=None, records=[_record("DEL", 1, 2)]) == {}  # type: ignore[arg-type]
    assert await fetch_sv_gene_locations(session, assembly_id="assembly", records=[]) == {}  # type: ignore[arg-type]
    assert session.params == []


@pytest.mark.asyncio
async def test_the_genes_a_locus_lies_in_are_read_each_once_in_the_order_they_start() -> None:
    session = _Session(
        2_000_000,
        [
            {"key": "locus", "gene": "LATER", "start": 5_000},
            {"key": "locus", "gene": "EARLIER", "start": 1_000},
        ],
    )

    genes = await fetch_locus_genes(session, assembly_id="assembly", locus=Locus("17", 4_000, 6_000))  # type: ignore[arg-type]

    assert genes == ["EARLIER", "LATER"]
    params = session.params[1]
    assert (params["longest"], params["chroms"], params["starts"], params["ends"]) == (2_000_000, ["17"], [4_000], [6_000])


@pytest.mark.asyncio
async def test_an_assembly_without_transcripts_names_no_gene_at_a_locus() -> None:
    session = _Session(None, [])

    assert await fetch_locus_genes(session, assembly_id="assembly", locus=Locus("1", 1, 2)) == []  # type: ignore[arg-type]
    assert len(session.params) == 1


@pytest.mark.asyncio
async def test_the_genes_beside_each_sv_are_read_at_each_of_its_loci_each_once() -> None:
    deletion = _record("DEL", 50_000, 52_000)
    bnd = _record("BND", 20_000, 20_000, remote_chr="5", remote_start=30_000)
    session = _Session(
        2_000_000,
        [
            {"key": deletion.variant_id, "gene": "LEFT"},
            {"key": deletion.variant_id, "gene": "RIGHT"},
            {"key": bnd.variant_id, "gene": "GENEB"},
            # The gene beside the breakend's own end and its mate's: named once.
            {"key": bnd.variant_id, "gene": "GENEB"},
            {"key": bnd.variant_id, "gene": "MATE"},
        ],
    )

    flanking = await fetch_flanking_genes(
        session,  # type: ignore[arg-type]
        assembly_id="assembly",
        records=[deletion, bnd],
    )

    assert flanking == {deletion.variant_id: ["LEFT", "RIGHT"], bnd.variant_id: ["GENEB", "MATE"]}
    params = session.params[1]
    assert (params["reach"], params["longest"]) == (FLANKING_REACH, 2_000_000) == (1_000_000, 2_000_000)
    assert params["keys"] == [deletion.variant_id, bnd.variant_id, bnd.variant_id]
    assert params["chroms"] == ["1", "1", "5"]
    assert params["starts"] == [50_000, 20_000, 30_000]
    assert params["ends"] == [52_000, 20_000, 30_000]


@pytest.mark.asyncio
async def test_the_longest_transcript_is_read_once_per_session_and_assembly() -> None:
    deletion = _record("DEL", 50_000, 52_000)
    session = _Session(2_000_000, [])
    session._answers = [
        _Result(scalar=2_000_000),
        _Result(rows=[]),
        _Result(rows=[{"key": deletion.variant_id, "gene": "LEFT"}]),
        _Result(rows=[]),
        _Result(scalar=3_000_000),
        _Result(rows=[]),
    ]

    # The exon filter's, the ranking's and the page's reads of one request share one session.
    assert (await fetch_sv_gene_locations(session, assembly_id="assembly", records=[deletion]))[  # type: ignore[arg-type]
        deletion.variant_id
    ].location == "intergenic"
    assert await fetch_flanking_genes(session, assembly_id="assembly", records=[deletion]) == {  # type: ignore[arg-type]
        deletion.variant_id: ["LEFT"]
    }
    await fetch_sv_gene_locations(session, assembly_id="assembly", records=[deletion])  # type: ignore[arg-type]
    # Another assembly's is read for it.
    await fetch_sv_gene_locations(session, assembly_id="other-assembly", records=[deletion])  # type: ignore[arg-type]

    assert [set(params) for params in session.params] == [
        {"assembly_id"},
        {"assembly_id", "longest", "keys", "chroms", "starts", "ends"},
        {"assembly_id", "longest", "reach", "keys", "chroms", "starts", "ends"},
        {"assembly_id", "longest", "keys", "chroms", "starts", "ends"},
        {"assembly_id"},
        {"assembly_id", "longest", "keys", "chroms", "starts", "ends"},
    ]
    assert [params.get("longest") for params in session.params] == [None, 2_000_000, 2_000_000, 2_000_000, None, 3_000_000]


@pytest.mark.asyncio
async def test_no_genes_are_read_beside_an_sv_without_transcripts_an_assembly_or_records() -> None:
    session = _Session(None, [])
    assert await fetch_flanking_genes(session, assembly_id="assembly", records=[_record("DEL", 1, 2)]) == {}  # type: ignore[arg-type]
    assert len(session.params) == 1
    idle = _Session(1, [])
    assert await fetch_flanking_genes(idle, assembly_id=None, records=[_record("DEL", 1, 2)]) == {}  # type: ignore[arg-type]
    assert await fetch_flanking_genes(idle, assembly_id="assembly", records=[]) == {}  # type: ignore[arg-type]
    assert idle.params == []
