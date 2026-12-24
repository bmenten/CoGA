"""The alleles ClinVar has classified (likely) pathogenic since an analysis was signed, that its
members carry and nobody reviewed (the owner's decision of 2026-12-22, which widens B10): a
read-only list per project, beside the reclassified variants the analyses did review
(``clinvar_reanalysis``).

Each signed analysis is read in its latest version. An allele counts for it when

- CoGA's current ClinVar release classifies it (likely) pathogenic with at least
  ``MIN_STARS`` stars, and has done so only since a release newer than the one the version was
  signed with (``pathogenic_since``, ``clinvar_release_store``); a version signed without a
  ClinVar release saw none of them;
- the analysis's own callsets hold it, imputed ones left out, and an affected member carries it;
  any member, where the analysis has none affected (a carrier screening);
- the record does not report the variant, and the review the analysis reads holds no
  classification of it. Classifying it, also after the sign-out, so takes it off the list.

An allele in a gene of the panels the version froze is an item; the others of the analysis are
only counted. Every gene counts for a version signed without a panel, or whose panels CoGA no
longer holds. An item is marked as one recessive carrier when its genes are curated for recessive
disease only, each carrier is heterozygous, and the analysis lists or reports no other variant of
the gene. Where no member is affected it is not marked when two people carry it: a couple's child
can inherit it from both.

A filter the call failed is named, not applied: whether to trust it is the reader's. Nothing of
the analysis changes and no mail goes out: who follows the list up, and how, is the laboratory's
procedure.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from itertools import batched
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..schemas import (
    SignedVariantCarrierOut,
    ClinvarNewPathogenicItemOut,
    ClinvarNewPathogenicOffPanelOut,
    ClinvarNewPathogenicOut,
)
from ..schemas.signed_record import SnapshotMembers, Unavailable
from .access_control import CurrentUser
from .clickhouse_variant_ids import _small_table_name, record_alleles
from .clinvar_coga import ClinvarCogaRead, clinvar_coga_read, clinvar_coga_value, locus_allele_keys, locus_of_variant_id
from .clinvar_release_store import ClinvarStoredAllele, clinvar_allele_where_condition, clinvar_alleles
from .clinvar_review_status import clinvar_stars
from .gene_inheritance_fit import recessive_only
from .gene_metadata_service import list_gene_disease_links
from .gene_names import matching_names
from .genotypes import genotype_alleles
from .panel_use_audit import panel_version_genes
from .signed_analyses import (
    SignedAnalysis,
    classified_variant_reviews,
    latest_signed_analyses,
    require_visible_project,
)
from .variant_query_common import IMPUTED_SMALL_VARIANT_SOURCES
from .vcf_call_metrics import failed_call_filters

# The least ClinVar stars an allele is listed with (the owner's decision of 2026-12-22): two or
# more submitters who agree, or an expert panel.
MIN_STARS = 2
# The families one query reads: their rows' allele keys are read whole.
_FAMILIES_PER_QUERY = 25
# The release of a version signed without one: before every ClinVar release.
_NO_RELEASE = date(1970, 1, 1)


def _signed_with(signed: SignedAnalysis) -> date:
    return signed.clinvar_release or _NO_RELEASE


@dataclass(frozen=True, slots=True)
class _Row:
    """A stored call record of a family that holds an allele the query asks for."""

    variant_id: str
    source: str
    gene_symbols: tuple[str, ...]
    filters: tuple[str, ...]
    genotypes: Mapping[str, str]
    call_filters: Mapping[str, Sequence[str]]


@dataclass(frozen=True, slots=True)
class _Hit:
    """An allele of the list, in one signed analysis."""

    signed: SignedAnalysis
    assembly: str
    variant_id: str
    alt: str
    allele: ClinvarStoredAllele
    pathogenic_since: date
    genes: tuple[str, ...]
    failed_filters: tuple[str, ...]
    carriers: Mapping[str, str]
    # Each carrier holds one copy, and no couple shares it (``_couple_shares``).
    one_copy: bool
    # The variants the record reports or the analysis's review classifies, by ID.
    reviewed: frozenset[str]


async def _rows(
    assembly: str, release: date, project: str, signed: Sequence[SignedAnalysis]
) -> dict[str, list[_Row]]:
    """By family, the stored records of the signed analyses' families that hold an allele the
    release classifies (likely) pathogenic since a release newer than the oldest they were signed
    with. The allele keys are read first, so the other columns only of the records that match."""
    by_family: dict[str, list[_Row]] = defaultdict(list)
    for families in batched(sorted({item.family_uuid for item in signed}), _FAMILIES_PER_QUERY):
        params: dict[str, Any] = {
            "project_guid": project,
            "families": families,
            "imputed": IMPUTED_SMALL_VARIANT_SOURCES,
            "since": min(_signed_with(item) for item in signed if item.family_uuid in families),
        }
        newly = clinvar_allele_where_condition(
            assembly, release, "pathogenic_since > %(since)s", params=params, prefix="new_pathogenic"
        )
        rows = await execute_clickhouse(
            f"""
            SELECT e.family_guid, e.variantId, e.source, e.gene_symbols, e.filters,
                e.`calls.sampleId`, e.`calls.gt`, e.`calls.filters`
            FROM {_small_table_name(assembly, 'entries')} AS e
            PREWHERE e.project_guid = %(project_guid)s AND e.family_guid IN %(families)s AND {newly}
            WHERE e.sign = 1 AND e.source NOT IN %(imputed)s
            ORDER BY e.family_guid, e.xpos, e.key, e.source
            """,
            params,
        )
        for family, variant_id, source, gene_symbols, filters, samples, genotypes, call_filters in rows or []:
            by_family[str(family)].append(
                _Row(
                    variant_id=str(variant_id),
                    source=str(source),
                    gene_symbols=tuple(gene_symbols),
                    filters=tuple(filters),
                    genotypes=dict(zip(samples, genotypes)),
                    call_filters=dict(zip(samples, call_filters)),
                )
            )
    return by_family


def _carrying_members(signed: SignedAnalysis) -> frozenset[str] | None:
    """The samples whose calls count: the analysis's affected members, or every member where none
    is affected. None (every sample) where the record could not name its members."""
    if not isinstance(signed.members, SnapshotMembers):
        return None
    members = signed.members.members
    affected = [member.sample_id for member in members if member.clinical_status == "affected"]
    return frozenset(affected or [member.sample_id for member in members])


def _couple_shares(signed: SignedAnalysis, carriers: Collection[str]) -> bool:
    """Whether two people of an analysis without an affected member carry an allele: a couple's
    child can inherit it from both. Two samples of one person are one carrier; every sample is a
    person where the record could not name its members."""
    if not isinstance(signed.members, SnapshotMembers):
        return len(carriers) > 1
    members = signed.members.members
    if any(member.clinical_status == "affected" for member in members):
        return False
    people = {frozenset((member.sample_id, *member.same_individual_as)) for member in members if member.sample_id in carriers}
    return len(people) > 1


def _hits(
    assembly: str,
    signed: SignedAnalysis,
    reviewed: frozenset[str],
    rows: Sequence[_Row],
    alleles: Mapping[int, ClinvarStoredAllele],
) -> list[_Hit]:
    """The alleles of ``rows`` listed for the analysis, one per record and ALT. The same record in
    two of the analysis's callsets is one, with the genotypes and filters of the first."""
    members = _carrying_members(signed)
    other_callsets = signed.scope.left_out_sources("small_variants")
    # A variant is one however a callset's VCF writes it.
    reviewed_alleles = {record_alleles(variant_id) for variant_id in reviewed}
    hits: dict[tuple[str, str], _Hit] = {}
    for row in rows:
        locus = locus_of_variant_id(row.variant_id)
        if locus is None or row.source in other_callsets or record_alleles(row.variant_id) in reviewed_alleles:
            continue
        for index, (alt, key) in enumerate(locus_allele_keys(assembly, locus), start=1):
            allele = alleles.get(key) if key is not None else None
            if allele is None or allele.pathogenic_since is None or (row.variant_id, alt) in hits:
                continue
            if allele.pathogenic_since <= _signed_with(signed):
                continue
            carriers = {
                sample: genotype
                for sample, genotype in sorted(row.genotypes.items())
                if (members is None or sample in members) and str(index) in genotype_alleles(genotype)
            }
            if not carriers:
                continue
            hits[row.variant_id, alt] = _Hit(
                signed=signed,
                assembly=assembly,
                variant_id=row.variant_id,
                alt=alt,
                allele=allele,
                pathogenic_since=allele.pathogenic_since,
                genes=allele.genes or row.gene_symbols,
                failed_filters=tuple(
                    dict.fromkeys(
                        name for sample in carriers for name in failed_call_filters(row.call_filters[sample], row.filters)
                    )
                ),
                carriers=carriers,
                one_copy=all(set(genotype_alleles(genotype)) != {str(index)} for genotype in carriers.values())
                and not _couple_shares(signed, carriers),
                reviewed=reviewed,
            )
    return list(hits.values())


async def _panel_genes(
    session: AsyncSession, signed: Sequence[SignedAnalysis]
) -> dict[tuple[str, str | None], frozenset[str] | None]:
    """Per signed analysis, the genes of the panel versions it froze, each by every name an
    annotation may give it, in capitals (``matching_names``); None, every gene, for one signed
    without a panel, or one of whose panel versions CoGA no longer holds or could not record."""
    applied = {
        item.key: [] if isinstance(item.gene_panels, Unavailable) else item.gene_panels.applied for item in signed
    }
    versions = await panel_version_genes(
        session, {(panel.panel_id, panel.version) for panels in applied.values() for panel in panels}
    )
    names = await matching_names(session, {symbol for genes in versions.values() for symbol in genes.values()})
    genes = {
        version: frozenset(
            name.upper() for gene, symbol in symbols.items() for name in (gene, *names[symbol.upper()])
        )
        for version, symbols in versions.items()
    }
    held = {
        key: [genes.get((panel.panel_id, panel.version)) for panel in panels] for key, panels in applied.items()
    }
    return {
        key: frozenset().union(*(found for found in panels if found is not None)) if panels and None not in panels else None
        for key, panels in held.items()
    }


async def _recessive_genes(session: AsyncSession, genes: Collection[str]) -> frozenset[str]:
    """Those of ``genes`` whose curated diseases (GenCC, ClinGen) are all autosomal recessive."""
    links = await list_gene_disease_links(session, symbols=sorted(genes))
    return frozenset(link.symbol for link in links if recessive_only([entry.mode for entry in link.inheritance]))


async def _reviewed_genes(assembly: str, project: str, reviewed: Mapping[str, Collection[str]]) -> dict[str, set[str]]:
    """By family, the genes of its ``reviewed`` variants (IDs), as their calls are annotated."""
    genes: dict[str, set[str]] = defaultdict(set)
    for families in batched(sorted(reviewed), _FAMILIES_PER_QUERY):
        rows = await execute_clickhouse(
            f"""
            SELECT e.family_guid, groupUniqArrayArray(e.gene_symbols)
            FROM {_small_table_name(assembly, 'entries')} AS e
            WHERE e.project_guid = %(project_guid)s AND e.family_guid IN %(families)s AND e.sign = 1
              AND (e.family_guid, e.variantId) IN %(variants)s
            GROUP BY e.family_guid
            """,
            {
                "project_guid": project,
                "families": families,
                "variants": tuple((family, variant) for family in families for variant in sorted(reviewed[family])),
            },
        )
        for family, symbols in rows or []:
            genes[str(family)].update(symbols)
    return genes


async def _assembly_hits(
    session: AsyncSession, read: ClinvarCogaRead, project: str, analyses: Sequence[SignedAnalysis]
) -> list[_Hit]:
    """The alleles listed for the signed analyses of one assembly, off their panels included."""
    release = read.release
    signed = [item for item in analyses if release is not None and _signed_with(item) < release]
    if release is None or not signed:
        return []
    rows = await _rows(read.assembly_name, release, project, signed)
    loci = [locus for held in rows.values() for row in held if (locus := locus_of_variant_id(row.variant_id))]
    keys = {key for locus in loci for _alt, key in locus_allele_keys(read.assembly_name, locus) if key is not None}
    alleles = {
        key: allele
        for key, allele in (await clinvar_alleles(read.assembly_name, release, keys)).items()
        if (clinvar_stars(allele.review_status) or 0) >= MIN_STARS
    }
    classified = await classified_variant_reviews(session, signed)
    return [
        hit
        for item in signed
        for hit in _hits(
            read.assembly_name,
            item,
            frozenset(classified[item.key]) | {entry.variant_id for entry in item.reported_variants},
            rows.get(item.family_uuid, []),
            alleles,
        )
    ]


async def _recessive_carriers(session: AsyncSession, project: str, listed: Sequence[_Hit]) -> set[int]:
    """The positions in ``listed`` of the alleles that make their carriers one recessive carrier:
    one copy, in genes curated for recessive disease only, with no other allele of the list and no
    reviewed variant of the analysis in the gene, which could be the second."""
    recessive = await _recessive_genes(session, {gene for hit in listed if hit.one_copy for gene in hit.genes})
    in_gene = Counter((hit.signed.key, gene) for hit in listed for gene in hit.genes)
    single = {
        index: hit
        for index, hit in enumerate(listed)
        if hit.one_copy
        and recessive.issuperset(hit.genes)
        and hit.genes
        and all(in_gene[hit.signed.key, gene] == 1 for gene in hit.genes)
    }
    reviewed: dict[str, dict[str, frozenset[str]]] = defaultdict(dict)
    for hit in single.values():
        of_assembly, family = reviewed[hit.assembly], hit.signed.family_uuid
        of_assembly[family] = of_assembly.get(family, frozenset()) | hit.reviewed
    genes: dict[str, set[str]] = {}
    for assembly, by_family in reviewed.items():
        genes.update(await _reviewed_genes(assembly, project, by_family))
    # ClinVar and the annotation may each give a gene's present symbol or an earlier one.
    names = await matching_names(session, {gene for hit in single.values() for gene in hit.genes})
    return {
        index
        for index, hit in single.items()
        if {gene.upper() for gene in genes.get(hit.signed.family_uuid, ())}.isdisjoint(
            name.upper() for gene in hit.genes for name in names[gene.upper()]
        )
    }


async def clinvar_new_pathogenic_list(
    session: AsyncSession, *, project_id: str, user: CurrentUser
) -> ClinvarNewPathogenicOut:
    """The project's signed analyses with an allele ClinVar classifies (likely) pathogenic since
    their sign-out, carried and not reviewed; 404 for a project outside the caller's, as for an
    unknown one."""
    project = await require_visible_project(session, project_id, user)
    by_assembly: dict[str, list[SignedAnalysis]] = defaultdict(list)
    for item in await latest_signed_analyses(session, project):
        if item.assembly is not None:
            by_assembly[item.assembly].append(item)
    reads = {assembly: await clinvar_coga_read(session, assembly) for assembly in sorted(by_assembly)}
    hits = [
        hit
        for assembly, read in reads.items()
        for hit in await _assembly_hits(session, read, project, by_assembly[assembly])
    ]

    panels = await _panel_genes(session, list({hit.signed.key: hit.signed for hit in hits}.values()))
    listed: list[_Hit] = []
    off_panel: dict[tuple[str, str | None], ClinvarNewPathogenicOffPanelOut] = {}
    for hit in hits:
        signed, genes = hit.signed, panels[hit.signed.key]
        if genes is None or not genes.isdisjoint(gene.upper() for gene in hit.genes):
            listed.append(hit)
            continue
        off_panel.setdefault(
            signed.key,
            ClinvarNewPathogenicOffPanelOut(
                family_id=signed.family_identifier, analysis=signed.analysis, version=signed.version, alleles=0
            ),
        ).alleles += 1
    carriers = await _recessive_carriers(session, project, listed)
    return ClinvarNewPathogenicOut(
        project_id=project,
        releases={assembly: read.release for assembly, read in reads.items()},
        items=sorted(
            (
                ClinvarNewPathogenicItemOut(
                    family_id=hit.signed.family_identifier,
                    analysis=hit.signed.analysis,
                    version=hit.signed.version,
                    signed_out_at=hit.signed.signed_out_at,
                    report_code=hit.signed.report_code,
                    variant_id=hit.variant_id,
                    genes=list(hit.genes),
                    carriers=[
                        SignedVariantCarrierOut(sample_id=sample, genotype=genotype)
                        for sample, genotype in hit.carriers.items()
                    ],
                    failed_filters=list(hit.failed_filters),
                    clinvar_release_signed=hit.signed.clinvar_release,
                    clinvar_coga=clinvar_coga_value(reads[hit.assembly], hit.alt, hit.allele),
                    pathogenic_since=hit.pathogenic_since,
                    recessive_carrier=index in carriers,
                )
                for index, hit in enumerate(listed)
            ),
            key=lambda item: (item.family_id, item.analysis or "", item.recessive_carrier, item.variant_id),
        ),
        off_panel=sorted(off_panel.values(), key=lambda item: (item.family_id, item.analysis or "")),
    )
