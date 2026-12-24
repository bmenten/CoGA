"""What ClinGen's dosage curation says of a CNV: the facts the CNV (ClinGen) classification suggests
section 2 from.

Served with the SV (``VariantOut.cnv_dosage``) and frozen with its classification
(``structural_variant_evidence``), by the one function, so the dialog is given the facts that are
frozen. The rows they suggest, and the words, are the dialog's (``frontend/src/lib/cnvAcmg/dosage.ts``):
nothing here scores.

* Only the CNV's own copy change is read, the one its row serves (``VariantOut.copy_change``,
  ``sv_copy_change``, over the calls that row lists): a loss by ClinGen's haploinsufficiency (HI)
  scores, a gain by its triplosensitivity (TS) scores, with HI for the genes it cuts or holds. An SV
  that changes no copy has no facts. Whether a carrier of a loss has a copy left is read over every
  call of the SV, so no carrier the row leaves out is missed.
* Established is ClinGen's score 3 (``ESTABLISHED_DOSAGE_SCORE``). A recurrent region without it is
  named, with the score its dosage curation gives it, and gives no criterion. A gene's score is
  ClinGen's own dosage file's, never the copy in dbNSFP.
* A region counts as complete from ``COMPLETE_REGION_SHARE`` of it.
* Which part of a gene the CNV takes is read from its ends and the gene's strand
  (``SvGeneOverlapBase.ends_inside``, ``covers_five_prime_end``), never from its exons alone.
* A CNV wholly inside a region ClinGen scores 40 (dosage sensitivity unlikely) can be benign; why it is
  not called so is a fact too: on chrX or chrY, where a carrier has no copy left or its call does not
  say so, and where the CNV hits a gene or region scored 3 for its change, or CoGA cannot say that it
  does not.
* What could not be read is stated, never left out: no knowledgebase for the assembly, genes that
  could not be read, genes ClinGen's file was not read for, and regions whose merged records disagree.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    CnvBenignRegionsOut,
    CnvConstrainedGeneOut,
    CnvDosageGeneOut,
    CnvDosageOut,
    CnvDosageRegionOut,
    GeneDosageSensitivityOut,
    GeneSourceReleaseOut,
    SvGeneOverlapBase,
)
from ..schemas.cnv_dosage import CnvBenignWithheld, CnvGenePart
from ..schemas.common import CopyChange
from ..schemas.signed_record_base import SnapshotClinicalCnvRelease
from .clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord
from .compound_het_phase import FamilyPedigree
from .data_scope import normalize_chromosome
from .genotypes import HOM_ALT, classify_genotype, genotype_alleles, genotype_has_alt
from .sv_copy_change import COPY_GAIN, COPY_LOSS, copy_change
from .sv_gene_location import SvGeneLocation
from .sv_gene_ranking import GeneReference, fetch_gene_references, gene_key
from .sv_known_cnv_regions import (
    COMPLETE_REGION_SHARE,
    ESTABLISHED_DOSAGE_SCORE,
    KnownCnvRegion,
    clinical_cnv_release,
    fetch_known_cnv_regions,
)
from .variant_prioritization import PLI_CONSTRAINED

# ClinGen's score for a region whose loss or gain is unlikely to cause disease.
UNLIKELY_DOSAGE_SCORE = 40
_SEX_CHROMOSOMES = frozenset({"X", "Y"})

# The regions the CNV overlaps, each with how many of its bases.
_Overlaps = Sequence[tuple[KnownCnvRegion, int]]


def dosage_established(dosage: GeneDosageSensitivityOut | None, change: CopyChange) -> bool:
    """Whether ClinGen holds sufficient evidence that a ``change`` of the gene's copies causes disease,
    by its own dosage file: the release named beside the genes is that file's, not of the copy of its
    scores in dbNSFP."""
    if dosage is None or dosage.source != "clingen":
        return False
    score = dosage.haploinsufficiency_score if change == COPY_LOSS else dosage.triplosensitivity_score
    return score == ESTABLISHED_DOSAGE_SCORE


def dosage_releases(releases: Iterable[GeneSourceReleaseOut | None]) -> list[GeneSourceReleaseOut]:
    """Each release of ClinGen's dosage file among ``releases`` once; more than one after a partial
    refresh. A gene the file was not read for has none."""
    named = {(entry.release or "", entry.checksum or ""): entry for entry in releases if entry is not None}
    return [named[key] for key in sorted(named)]


def _gene_part(gene: SvGeneOverlapBase) -> CnvGenePart:
    """What a CNV takes of ``gene``."""
    if not gene.exons:
        return "intron"
    if gene.whole_transcript:
        return "whole"
    if gene.within_transcript:
        return "inside"
    if gene.covers_five_prime_end:
        return "five_prime"
    return "last_exon" if gene.exons == [gene.exon_count] else "three_prime"


def _keeps_a_copy(call: StructuralVariantCall) -> bool | None:
    """Whether a carrier of a loss has a copy left of what it removes; None where its call does not say
    (``./1`` without a copy number)."""
    if call.copy_number == 0 or classify_genotype(call.gt) == HOM_ALT:
        return False
    return True if call.copy_number is not None or "0" in genotype_alleles(call.gt) else None


def _region_out(region: KnownCnvRegion, change: CopyChange, overlap: int) -> CnvDosageRegionOut:
    share, whole = COMPLETE_REGION_SHARE
    return CnvDosageRegionOut(
        label=region.label,
        chr=region.chr,
        start=region.start,
        end=region.end,
        score=region.score(change),
        disputed=region.disputed(change),
        covered=overlap / region.length,
        complete=overlap * whole >= region.length * share,
    )


def _benign_for(region: KnownCnvRegion, change: CopyChange, *, overlap: int, size: int) -> bool:
    """Whether ClinGen scores ``region`` 40 for ``change`` and it holds the whole CNV, of ``size`` bases."""
    return overlap == size and region.score(change) == UNLIKELY_DOSAGE_SCORE


def _named_regions(overlaps: _Overlaps, change: CopyChange, *, size: int) -> list[CnvDosageRegionOut]:
    """The regions scored 3 for ``change``, the recurrent ones without that score and those whose
    records disagree, the most covered first. The knowledgebase can hold a syndrome twice, as ClinGen's
    recurrent region, which has no score, and as its dosage curation: it is named by the one that has a
    score. One scored 40 that holds the whole CNV is ``_benign_regions``' to state."""
    recurrent = {region.label for region, _overlap in overlaps if region.recurrent}
    scored = {region.label for region, _overlap in overlaps if region.score(change) is not None}

    def named(region: KnownCnvRegion, overlap: int) -> bool:
        if _benign_for(region, change, overlap=overlap, size=size):
            return False
        if region.score(change) is None:
            return region.disputed(change) or (region.recurrent and region.label not in scored)
        return region.score(change) == ESTABLISHED_DOSAGE_SCORE or region.label in recurrent

    return sorted(
        (_region_out(region, change, overlap) for region, overlap in overlaps if named(region, overlap)),
        key=lambda region: (-region.covered, region.start, region.end, region.label),
    )


def _benign_regions(
    overlaps: _Overlaps,
    change: CopyChange,
    *,
    chrom: str,
    size: int,
    calls: Sequence[StructuralVariantCall],
    genes: Sequence[SvGeneOverlapBase],
    established: bool,
    all_read: bool,
) -> CnvBenignRegionsOut | None:
    """The regions ClinGen scores 40 for ``change`` that hold the whole CNV, and why they make it no
    benign one: None where none holds it."""
    holding = [
        _region_out(region, change, overlap)
        for region, overlap in overlaps
        if _benign_for(region, change, overlap=overlap, size=size)
    ]
    if not holding:
        return None
    withheld: list[CnvBenignWithheld] = []
    if chrom in _SEX_CHROMOSOMES:
        withheld.append("sex_chromosome")
    if change == COPY_LOSS:
        left = {_keeps_a_copy(call) for call in calls if genotype_has_alt(call.gt)} or {None}
        if False in left:
            withheld.append("no_copy_left")
        elif None in left:
            withheld.append("copies_not_known")
    if established:
        withheld.append("established")
    elif not all_read:
        withheld.append("not_read")
    return CnvBenignRegionsOut(
        regions=sorted(holding, key=lambda region: (region.start, region.end, region.label)),
        cuts_gene=any(gene.ends_inside for gene in genes),
        withheld=withheld,
    )


def record_copy_change(record: StructuralVariantRecord, pedigree: FamilyPedigree) -> CopyChange | None:
    """The copy change of ``record`` over every call it holds, as the SV page reads the change of a
    row that lists them all (``variant_record_builders._structural_variant_out``)."""
    return copy_change(
        record.sv_type,
        [(call.sample, call.gt, call.copy_number) for call in record.calls],
        chrom=record.chr,
        start=record.start,
        end=record.end,
        pedigree=pedigree,
    )


def cnv_dosage(
    record: StructuralVariantRecord,
    *,
    change: CopyChange | None,
    location: SvGeneLocation | None,
    references: Mapping[str, GeneReference],
    regions: Sequence[KnownCnvRegion] | None,
    knowledgebase: SnapshotClinicalCnvRelease | None,
) -> CnvDosageOut | None:
    """The facts of ``record`` (see the module docstring): None for an SV that changes no copy.
    ``change`` is the copy change its row serves, so the card's known regions and the dialog's
    section 2 read the one change; ``location`` is where it lies against the genes, ``references``
    what the gene reference says of them, and ``regions`` the assembly's knowledgebase."""
    if change is None:
        return None
    chrom = normalize_chromosome(record.chr)
    start, end = min(record.start, record.end), max(record.start, record.end)
    overlapped = None if location is None or not location.complete else location.genes
    links = [references[gene_key(gene.gene)].links for gene in overlapped or ()]
    # A gain can also break or hold a gene whose loss causes disease (criteria 2H to 2K).
    curations: tuple[CopyChange, ...] = (COPY_LOSS,) if change == COPY_LOSS else (COPY_LOSS, COPY_GAIN)
    genes = [
        CnvDosageGeneOut(
            gene=gene.gene,
            established=established,
            part=_gene_part(gene),
            exons=list(gene.exons),
            exon_count=gene.exon_count,
        )
        for gene, link in zip(overlapped or (), links, strict=True)
        if (established := [curation for curation in curations if dosage_established(link.dosage, curation)])
    ]
    overlaps = [(region, overlap) for region in regions or () if (overlap := region.overlap(chrom, start, end))]
    size = end - start + 1
    found = None if regions is None else _named_regions(overlaps, change, size=size)
    hits_established = any(change in gene.established for gene in genes) or any(
        region.score == ESTABLISHED_DOSAGE_SCORE for region in found or ()
    )
    not_read = sum(link.dosage_release is None for link in links)
    return CnvDosageOut(
        change=change,
        regions=found,
        genes=None if overlapped is None else genes,
        genes_not_read=not_read,
        constrained_genes=[
            CnvConstrainedGeneOut(gene=gene.gene, pli=pli)
            for gene in overlapped or ()
            if gene.exons
            and (pli := references[gene_key(gene.gene)].pli) is not None
            and PLI_CONSTRAINED <= pli <= 1.0
        ]
        if change == COPY_LOSS and not hits_established
        else [],
        benign=_benign_regions(
            overlaps,
            change,
            chrom=chrom,
            size=size,
            calls=record.calls,
            genes=overlapped or (),
            established=hits_established,
            all_read=overlapped is not None
            and not not_read
            and not any(region.disputed for region in found or ()),
        ),
        knowledgebase=knowledgebase,
        dosage_releases=dosage_releases(link.dosage_release for link in links),
    )


async def read_cnv_dosage(
    session: AsyncSession,
    record: StructuralVariantRecord,
    pedigree: FamilyPedigree,
    *,
    assembly_id: str | None,
    location: SvGeneLocation | None,
) -> CnvDosageOut | None:
    """``cnv_dosage`` of one SV, on what its assembly holds now and over every call of the SV."""
    genes = location.genes if location is not None else []
    return cnv_dosage(
        record,
        change=record_copy_change(record, pedigree),
        location=location,
        references=await fetch_gene_references(
            session, assembly_id=assembly_id, symbols=[gene.gene for gene in genes]
        ),
        regions=await fetch_known_cnv_regions(session, assembly_id=assembly_id),
        knowledgebase=await clinical_cnv_release(session, assembly_id),
    )


def compared_dosage(dosage: Mapping[str, Any] | None) -> dict[str, Any]:
    """The facts of a frozen or current ``dosage`` that decide what is suggested, which is what a drift
    compares: a region by its name, its score and whether it is covered whole, a gene by its score and
    the part of it the CNV takes. The coordinates, shares, exons, pLI values and releases beside them
    are recorded, and move without moving a suggestion."""
    if dosage is None:
        return dict.fromkeys(("copy_change", "dosage_regions", "dosage_genes", "constrained_genes", "benign_regions"))
    regions, genes, benign = dosage["regions"], dosage["genes"], dosage["benign"]
    return {
        "copy_change": dosage["change"],
        "dosage_regions": None
        if regions is None
        else sorted(
            ([region["label"], region["score"], region["disputed"], region["complete"]] for region in regions), key=str
        ),
        "dosage_genes": None
        if genes is None
        else sorted(([gene["gene"], gene["established"], gene["part"]] for gene in genes), key=str),
        "constrained_genes": sorted(gene["gene"] for gene in dosage["constrained_genes"]),
        "benign_regions": None
        if benign is None
        else [sorted(region["label"] for region in benign["regions"]), benign["cuts_gene"], benign["withheld"]],
    }
