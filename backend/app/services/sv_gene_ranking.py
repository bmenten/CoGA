"""Which of the genes a structural variant overlaps to read first.

The genes are those the SV overlaps by the assembly's transcripts (``sv_gene_location``), not
its caller's gene list, which can name the genes beside it as well. The SV page serves them
ranked (``gene_location``), each with what the gene reference says of it: the first heads the
SV's card, and the card, the table's Gene location and the CSV's Exons or introns list them in
this order. A gene ranks by, in this order (the owner's decisions of 1 December 2026):

1. Whether the SV overlaps its exons: a gene whose exons it overlaps before a gene it lies in an
   intron of.
2. ClinGen's dosage score for what the SV does to the gene (``ranked_dosage``): its
   triplosensitivity for a gene an SV that adds a copy (``copy_change`` "gain") spans whole, its
   haploinsufficiency for any other (a loss; a gain's breakpoint in the gene, which can disrupt
   it; an SV that changes no copy, whose breakpoints can). Sufficient evidence (3) before
   emerging (2) before little (1); any other score (0, 30, 40) ranks as none.
3. A disease: a curated dominant mode of inheritance (AD, XLD), then any disease (a curated mode,
   a causal Monarch link or an OMIM entry), then none.
4. gnomAD's pLI, highest first; a gene without one after every gene with one.
5. Genomic order.

The ranking orders what is read first, and the signed record freezes that order; no score,
filter or classification reads it: the CNV classification names the genes whose exons the SV hits in
this order and counts them (``sv_gene_location.exon_hit_gene_count``). The SV's own ``gene`` and
``gene_symbols`` stay its annotation's: the table's and the CSV's Gene, the report and the frozen
evidence read those. The signed record freezes both: the genes the annotation names,
and the genes the SV overlaps in this order (``signed_record_sections``). The facts are the gene
reference's, as the variant cards read them (``list_gene_disease_links``), and the pLI the
family's assembly's gene profile's (``fetch_gene_constraint_metrics``), as on a small variant's
card.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    GeneAcmgSecondaryFindingOut,
    GeneDiseaseLinksOut,
    SvGeneLocationOut,
    SvGeneOverlapBase,
    SvGeneOverlapOut,
)
from ..schemas.common import CopyChange
from ..schemas.genes import InheritanceMode
from ..schemas.variants import SvDiseaseReading, SvRankedDosage
from .gene_constraint_metrics import fetch_gene_constraint_metrics
from .gene_metadata_service import list_gene_disease_links
from .sv_gene_location import SvGeneLocation

# The ClinGen dosage scores that rank a gene; 0, 30 and 40 rank as no score.
_RANKED_DOSAGE_SCORES = frozenset({1, 2, 3})
_DOMINANT_MODES: frozenset[InheritanceMode] = frozenset({"AD", "XLD"})
_DISEASE_RANK: dict[SvDiseaseReading, int] = {"dominant": 2, "any": 1, "none": 0}


@dataclass(frozen=True, slots=True)
class GeneReference:
    """What the gene reference says of one gene: its disease links, dosage, inheritance and
    ACMG SF place, and gnomAD's pLI in the family's assembly."""

    links: GeneDiseaseLinksOut
    pli: float | None


def gene_key(symbol: str) -> str:
    """A gene's key, as list_gene_disease_links keys the genes it is asked for."""
    return symbol.strip().upper()


async def fetch_gene_references(
    session: AsyncSession, *, assembly_id: str | None, symbols: Iterable[str]
) -> dict[str, GeneReference]:
    """The gene reference's facts on ``symbols``, keyed by their upper case, every gene asked
    holding an entry: one lookup of the disease links (one entry per gene, whatever its case) and
    one of the constraint. A gene the lookup does not answer for, such as a name that is only
    whitespace, holds none of the facts."""
    asked = list(symbols)
    if not asked:
        return {}
    links = await list_gene_disease_links(session, symbols=asked)
    constraint = await fetch_gene_constraint_metrics(
        session, [(gene_key(entry.symbol), entry.symbol, None) for entry in links], assembly_id=assembly_id
    )
    references = {
        gene_key(entry.symbol): GeneReference(entry, constraint.get(gene_key(entry.symbol), {}).get("gene_pli"))
        for entry in links
    }
    for symbol in asked:
        references.setdefault(gene_key(symbol), GeneReference(_no_links(symbol), None))
    return references


def _no_links(symbol: str) -> GeneDiseaseLinksOut:
    """No fact on ``symbol``: no disease, inheritance or dosage, and the ACMG SF list not consulted."""
    return GeneDiseaseLinksOut(
        symbol=symbol,
        monarch=[],
        omim=[],
        inheritance=[],
        dosage=None,
        dosage_release=None,
        acmg_secondary_finding=GeneAcmgSecondaryFindingOut(status="not_consulted"),
    )


def ranked_dosage(gene: SvGeneOverlapBase, copy_change: CopyChange | None) -> SvRankedDosage:
    """The ClinGen curation the ranking reads for ``gene`` of an SV making ``copy_change``."""
    return "triplosensitivity" if copy_change == "gain" and gene.whole_transcript else "haploinsufficiency"


def _disease_reading(links: GeneDiseaseLinksOut, diseases: Sequence[str]) -> SvDiseaseReading:
    if any(entry.mode in _DOMINANT_MODES for entry in links.inheritance):
        return "dominant"
    return "any" if links.inheritance or diseases else "none"


def _ranked_dosage_score(links: GeneDiseaseLinksOut, curation: SvRankedDosage) -> int | None:
    """The gene's ClinGen score on ``curation`` as the ranking counts it: 3, 2 or 1, else None."""
    if links.dosage is None:
        return None
    score = (
        links.dosage.triplosensitivity_score
        if curation == "triplosensitivity"
        else links.dosage.haploinsufficiency_score
    )
    return score if score in _RANKED_DOSAGE_SCORES else None


def gene_with_reference(
    gene: SvGeneOverlapBase, reference: GeneReference, copy_change: CopyChange | None
) -> SvGeneOverlapOut:
    """One overlapped gene as the SV page serves it: its overlap and the gene reference's facts."""
    links = reference.links
    # Each name once, whatever its case: Monarch's causal links first, then OMIM's entries.
    diseases: dict[str, str] = {}
    for name in [entry.disease_label for entry in links.monarch if entry.causal] + [entry.label for entry in links.omim]:
        if name.strip():
            diseases.setdefault(name.strip().lower(), name.strip())
    curation = ranked_dosage(gene, copy_change)
    return SvGeneOverlapOut(
        **gene.model_dump(),
        dosage=links.dosage,
        ranked_dosage=curation,
        ranked_dosage_score=_ranked_dosage_score(links, curation),
        inheritance=links.inheritance,
        diseases=list(diseases.values()),
        disease=_disease_reading(links, list(diseases.values())),
        pli=reference.pli,
        acmg_secondary_finding=links.acmg_secondary_finding,
    )


def rank_sv_genes(genes: Sequence[SvGeneOverlapOut]) -> list[SvGeneOverlapOut]:
    """``genes``, in genomic order, ranked by the module's rule."""

    def rank(indexed: tuple[int, SvGeneOverlapOut]) -> tuple[int, int, int, float, int]:
        index, gene = indexed
        return (
            0 if gene.exons else 1,
            -(gene.ranked_dosage_score or 0),
            -_DISEASE_RANK[gene.disease],
            -(gene.pli if gene.pli is not None else -1.0),
            index,
        )

    return [gene for _index, gene in sorted(enumerate(genes), key=rank)]


def ranked_location(
    location: SvGeneLocation,
    references: Mapping[str, GeneReference],
    copy_change: CopyChange | None,
) -> SvGeneLocationOut:
    """``location`` as the SV page serves it: its genes with the gene reference's facts, ranked
    for an SV making ``copy_change``. ``references`` holds every gene of the page."""
    genes = [gene_with_reference(gene, references[gene_key(gene.gene)], copy_change) for gene in location.genes]
    return SvGeneLocationOut(location=location.location, genes=rank_sv_genes(genes))
