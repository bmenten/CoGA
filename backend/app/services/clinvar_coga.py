"""A small variant's ClinVar: its classification in the ClinVar release CoGA loaded itself (the
owner's decision of 2026-11-27). It is the ClinVar every view shows and every reader uses: the
filters, the P/LP override, the ranking, the genome track, the ACMG criteria, the mtDNA and NIPT
criteria and the drift check. The ClinVar in a callset's annotation (a ClinVar file, or VEP's
cache) is neither shown nor used; the import compares it with CoGA's copy of its release
(``clinvar_concordance``). An allele the release does not hold has no ClinVar.

A request reads the assembly's current release once (``clinvar_coga_read``), passes it to every
ClickHouse query it runs (``SmallVariantQueryFilters.clinvar_coga_release``) and serves it with
its answer, so one page never reads two releases, even while a newer one is released; the
monogenic NIPT page reads and serves the release its analysis read
(``NiptAnalysisInputs.clinvar_coga``). The variants a page shows are looked up by the allele key
of each of their ALTs (``record_allele_keys``), as the import keys its rows: each ALT gets its
classification, review status, stars, conditions, conflicting classifications and VariationID,
or the reason it has none
(``ClinvarCogaOut.status``), and the variant's own ClinVar fields hold its shown ALT's
(``attach_clinvar_coga``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import ClinvarCogaOut, VariantOut, VariantPage
from .clickhouse_small_variants import SmallVariantFamilyRecord
from .clickhouse_variant_records import SmallVariantRecord
from .clickhouse_variant_ids import minimal_allele_id, small_allele_key
from .clinvar_release_store import ClinvarStoredAllele, clinvar_alleles
from .clinvar_releases import CLINVAR_ASSEMBLY_FOLDERS, current_clinvar_release
from .clinvar_review_status import clinvar_stars


@dataclass(frozen=True, slots=True)
class ClinvarCogaRead:
    """The CoGA ClinVar release one request reads: ``release`` None when the assembly has none
    loaded, ``available`` False when ClinVar publishes no VCF for it."""

    assembly_name: str
    release: date | None
    available: bool


async def clinvar_coga_read(session: AsyncSession, assembly_name: str | None) -> ClinvarCogaRead:
    """The assembly's current ClinVar release, read once for a request."""
    if not assembly_name or assembly_name not in CLINVAR_ASSEMBLY_FOLDERS:
        return ClinvarCogaRead(assembly_name or "", None, False)
    current = await current_clinvar_release(session, assembly_name)
    return ClinvarCogaRead(assembly_name, current.release if current is not None else None, True)


# A small variant as the lookup reads it: its chromosome, position, REF and ALT as stored.
Locus = tuple[str, int, str | None, str | None]

# The read of a request that reads no release (an assembly ClinVar publishes no VCF for).
NO_CLINVAR_COGA = ClinvarCogaRead("", None, False)


def locus_allele_keys(assembly_name: str, locus: Locus) -> list[tuple[str, int | None]]:
    """Each ALT of a small variant with its allele key (None for one that names no allele)."""
    chrom, pos, ref, alts = locus
    if not ref or not alts:
        return []
    alleles: list[tuple[str, int | None]] = []
    for alt in alts.split(","):
        allele = minimal_allele_id(chrom, pos, ref, alt)
        alleles.append((alt, small_allele_key(assembly_name, allele) if allele is not None else None))
    return alleles


def clinvar_coga_value(read: ClinvarCogaRead, alt: str, stored: ClinvarStoredAllele | None) -> ClinvarCogaOut:
    if not read.available:
        return ClinvarCogaOut(alt=alt, status="not_available")
    if read.release is None:
        return ClinvarCogaOut(alt=alt, status="no_release")
    if stored is None:
        return ClinvarCogaOut(alt=alt, status="not_in_release", release=read.release)
    return ClinvarCogaOut(
        alt=alt,
        status="in_release",
        release=read.release,
        classification=stored.classification or None,
        review_status=stored.review_status or None,
        stars=clinvar_stars(stored.review_status),
        conditions=list(stored.conditions),
        conflicting=list(stored.conflicting),
        variation_id=stored.variation_id,
        included_only=stored.included_only,
    )


async def clinvar_coga_values(read: ClinvarCogaRead, loci: Sequence[Locus]) -> list[list[ClinvarCogaOut]]:
    """Each small variant's ClinVar (CoGA), one value per ALT, in the order of ``loci``: from the
    release ``read`` names, looked up for these alleles alone."""
    alleles = [locus_allele_keys(read.assembly_name, locus) for locus in loci]
    keys = {key for pairs in alleles for _alt, key in pairs if key is not None}
    stored = await clinvar_alleles(read.assembly_name, read.release, keys) if read.release is not None else {}
    return [[clinvar_coga_value(read, alt, stored.get(key) if key is not None else None) for alt, key in pairs] for pairs in alleles]


def clinvar_coga_of(alt: str | None, alt_allele: str | None, values: Sequence[ClinvarCogaOut]) -> ClinvarCogaOut | None:
    """The value of the ALT a variant is shown with (its annotation's ``alt_allele``, else its
    ALT), or its only ALT's; as the frontend reads it (``clinvarCogaOf``, ``lib/clinvar.ts``)."""
    shown = alt_allele or alt
    return next((value for value in values if value.alt == shown), values[0] if len(values) == 1 else None)


def clinvar_classification(coga: ClinvarCogaOut | None) -> str | None:
    """An allele's ClinVar classification: CoGA's release's, None where the release does not hold
    it, or holds it only as part of a combination."""
    return coga.classification if coga is not None and coga.status == "in_release" else None


def locus_of_variant_id(variant_id: str) -> Locus | None:
    """The locus a stored small-variant id names (``build_small_variant_id``'s
    ``chrom-pos-ref-alt``), or None for one a contig or an ALT with a ``-`` makes ambiguous:
    ClinVar holds no allele there."""
    parts = str(variant_id).split("-")
    if len(parts) != 4 or not parts[1].isdigit():
        return None
    chrom, pos, ref, alt = parts
    return (chrom, int(pos), ref, alt)


async def clinvar_coga_by_variant_id(read: ClinvarCogaRead, variant_ids: Sequence[str]) -> dict[str, ClinvarCogaOut]:
    """Each of ``variant_ids``' value of its ALT in the release ``read`` names, where it has one
    (an id that names no locus has none): one lookup for them all."""
    loci = {variant_id: locus for variant_id in variant_ids if (locus := locus_of_variant_id(variant_id)) is not None}
    values = await clinvar_coga_values(read, list(loci.values()))
    found = {variant_id: clinvar_coga_of(locus[3], None, value) for (variant_id, locus), value in zip(loci.items(), values)}
    return {variant_id: value for variant_id, value in found.items() if value is not None}


async def clinvar_coga_by_variant(
    read: ClinvarCogaRead, records: Sequence[SmallVariantRecord]
) -> dict[str, ClinvarCogaOut | None]:
    """Each record's value of its ALT in the release ``read`` names, by its variant id: one
    lookup for them all."""
    values = await clinvar_coga_values(read, [(r.chr, r.start, r.ref, r.alt) for r in records])
    return {record.variant_id: clinvar_coga_of(record.alt, None, found) for record, found in zip(records, values)}


async def clinvar_coga_by_id(
    read: ClinvarCogaRead, records: Mapping[str, SmallVariantFamilyRecord]
) -> dict[str, list[ClinvarCogaOut]]:
    """Each family record's ClinVar (CoGA), one value per ALT, by the key ``records`` names it
    under: what a classification freezes (``build_evidence_snapshot``) and the drift check reads
    now."""
    values = await clinvar_coga_values(read, [(r.chrom, r.pos, r.ref, r.alt) for r in records.values()])
    return dict(zip(records, values))


async def attach_clinvar_coga(read: ClinvarCogaRead, variants: Sequence[VariantOut]) -> None:
    """Each served small variant's ClinVar from the release ``read`` names, one lookup for them
    all: one value per ALT (``clinvar_coga``), and the variant's own ClinVar fields (its
    classification, review status, stars, conditions, conflicting classifications and
    VariationID) its shown ALT's
    (``clinvar_coga_of``); none where the release does not hold that allele."""
    values = await clinvar_coga_values(read, [(v.chr, v.start, v.ref, v.alt) for v in variants])
    for variant, value in zip(variants, values):
        shown = clinvar_coga_of(variant.alt, variant.alt_allele, value)
        held = shown if shown is not None and shown.status == "in_release" else None
        variant.clinvar_coga = value
        variant.clinvar = held.classification if held is not None else None
        variant.clinvar_review_status = held.review_status if held is not None else None
        variant.clinvar_stars = held.stars if held is not None else None
        variant.clinvar_conditions = list(held.conditions) if held is not None else []
        variant.clinvar_conflicting = list(held.conflicting) if held is not None else []
        variant.clinvar_variation_id = (
            str(held.variation_id) if held is not None and held.variation_id is not None else None
        )


async def serve_clinvar_coga(read: ClinvarCogaRead, page: VariantPage) -> None:
    """A family's small-variant page with its ClinVar: each variant's from the release the
    request read (``attach_clinvar_coga``), and that release."""
    variants = [*page.variants, *(variant for group in page.variant_groups for variant in group.variants)]
    page.clinvar_coga_release = read.release
    if variants:
        await attach_clinvar_coga(read, variants)
