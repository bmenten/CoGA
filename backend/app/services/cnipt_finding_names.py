"""What a conventional NIPT's findings are, named as the SV card names an SV: the cytogenetic
bands each lies in and, for a segmental CNV, its genes and the known CNV regions it matches.

The names stand beside the result, which never reads them (``cnipt_result`` is pure). An
aneuploidy is named by its chromosome, so it holds its bands alone. ``None`` says that the
assembly cannot answer (no named bands, no transcripts, no clinical CNV knowledgebase), and the
genes ClinGen's dosage file was not read for are counted, so that no answer never reads as no
gene, no dosage-sensitive gene or no known region.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import CniptFindingGenesOut, GeneDiseaseLinksOut, GeneDosageSensitivityOut
from .cytoband_labels import fetch_cytoband_labels
from .gene_metadata_service import list_gene_disease_links
from .sv_copy_change import COPY_LOSS, CopyChange
from .sv_gene_location import Locus, fetch_genes_by_locus
from .sv_gene_ranking import gene_key
from .sv_known_cnv_regions import (
    ESTABLISHED_DOSAGE_SCORE,
    fetch_known_cnv_regions,
    known_cnv_region_overlaps,
)


def _dosage_sensitive(dosage: GeneDosageSensitivityOut | None, change: CopyChange) -> bool:
    """Whether ClinGen holds sufficient evidence that a ``change`` of the gene's copies causes disease,
    by its own dosage file: the release named beside the genes is that file's, not of the copy of its
    scores in dbNSFP."""
    if dosage is None or dosage.source != "clingen":
        return False
    score = dosage.haploinsufficiency_score if change == COPY_LOSS else dosage.triplosensitivity_score
    return score == ESTABLISHED_DOSAGE_SCORE


async def _finding_genes(
    session: AsyncSession, *, assembly_id: str | None, loci: Mapping[str, Locus], changes: Mapping[str, CopyChange]
) -> dict[str, CniptFindingGenesOut]:
    """The genes of each locus, by its key; empty where the assembly holds no transcripts."""
    genes = await fetch_genes_by_locus(session, assembly_id=assembly_id, loci=loci) or {}
    links = await list_gene_disease_links(session, symbols=[gene for found in genes.values() for gene in found])
    by_key = {gene_key(entry.symbol): entry for entry in links}
    return {
        key: _named_genes([by_key[gene_key(gene)] for gene in found], changes[key]) for key, found in genes.items()
    }


def _named_genes(genes: Sequence[GeneDiseaseLinksOut], change: CopyChange) -> CniptFindingGenesOut:
    releases = {
        (gene.dosage_release.release or "", gene.dosage_release.checksum or ""): gene.dosage_release
        for gene in genes
        if gene.dosage_release is not None
    }
    return CniptFindingGenesOut(
        count=len(genes),
        dosage_sensitive=[gene.symbol for gene in genes if _dosage_sensitive(gene.dosage, change)],
        dosage_unread=sum(gene.dosage_release is None for gene in genes),
        dosage_releases=[releases[key] for key in sorted(releases)],
    )


async def named_cnipt_findings(
    session: AsyncSession, *, assembly_id: str | None, findings: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """``findings`` (``cnipt_result.evaluate_cnipt``'s, in its order), each with its names."""
    keyed = {str(index): finding for index, finding in enumerate(findings)}
    # ccnv's segments are zero-based and half-open, as BED is; every lookup is 1-based and inclusive.
    loci = {
        key: Locus(finding["chrom"], finding["start"] + 1, finding["end"]) for key, finding in keyed.items()
    }
    segmental = {key: loci[key] for key, finding in keyed.items() if finding["kind"] == "segmental"}
    bands = await fetch_cytoband_labels(
        session,
        assembly_id=assembly_id,
        loci=[(key, locus.chrom, locus.start, locus.end) for key, locus in loci.items()],
    )
    genes: dict[str, CniptFindingGenesOut] = {}
    regions = None
    if segmental:
        genes = await _finding_genes(
            session,
            assembly_id=assembly_id,
            loci=segmental,
            changes={key: keyed[key]["direction"] for key in segmental},
        )
        regions = await fetch_known_cnv_regions(session, assembly_id=assembly_id)
    return [
        {
            **finding,
            "cytoband": bands.get(key),
            "genes": genes.get(key),
            "known_cnv_regions": known_cnv_region_overlaps(
                chrom=loci[key].chrom,
                start=loci[key].start,
                end=loci[key].end,
                change=finding["direction"],
                regions=regions,
            )
            if key in segmental
            else None,
        }
        for key, finding in keyed.items()
    ]
