"""The signed record's check for small variants ClinVar calls (likely) pathogenic (REQ-TRACE-016): what a
rare-disease analysis holds of them, and which nobody reviewed (the owner's decisions of 2026-12-23).

Every allele the affected members carry is read, or every member's where none is affected: of the
analysis's own callsets, imputed ones left out, in the ClinVar release the sign-out holds. Nothing else
leaves one out: a common, a poorly read or a mosaic one, or one that failed its caller's filter, is
named with what it is. Each allele of a record is judged on its own.

The section names an allele with at least ``MIN_STARS`` stars when

- it lies in the genes of the searches marked for the analysis (``marked_search_genes``), or on the
  mtDNA, which every such analysis reads;
- and it is not one copy of a gene known for recessive disease alone (GenCC, ClinGen:
  ``recessive_only``) without a possible second hit.

A reviewed one with that many stars is named, as reviewed, wherever it lies. One nobody reviewed that is
not named is counted, once, under the first reason that holds: fewer stars, outside the marked searches,
one recessive copy. ``unfinished_reviews`` lists the named ones nobody reviewed, and that the check could
not be made, at gate 8. A person read of whom no call is held is named (``without_calls``): of them
nothing is known.

A second hit is possible when the gene holds, in one of the people read, another variant ClinVar calls
(likely) pathogenic, a small variant by the cut-offs of ``second_hit_small_variants``, a reviewed one that
is not classed 1 or 2, or an SV that damages the gene and counts for a patient
(``sv_second_hit_partners``) or was reviewed so, and is not shown to lie on the same copy
(``sv_second_hit_phase``). What could not be read rules none out: SVs that cannot be read leave a second
hit possible, and so do a parent without a call and a call without a depth.

A variant in a gene of the ACMG list of secondary findings is marked with the list's version and the
variants it asks to report, in the list's words. Where those ask for two and an affected member holds
one, it is marked as not asked for.

The number of queries does not grow with the variants. Which genes are recessive, how common a second hit
is and what ClinVar says of a variant can change without a change of the analysis: the sign-out check
compares the variants named, not those values (``signout_check``).
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from itertools import chain, groupby
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_sessionmaker
from ..schemas.genes import GeneDiseaseLinksOut
from ..schemas.signed_record import Unavailable
from ..schemas.signed_record_known_pathogenic import (
    KnownPathogenicStatus,
    SnapshotKnownPathogenic,
    SnapshotKnownPathogenicCarrier,
    SnapshotKnownPathogenicClinvar,
    SnapshotKnownPathogenicLeftOut,
    SnapshotKnownPathogenicVariant,
    SnapshotSecondaryFinding,
    SnapshotSecondHit,
)
from ..schemas.signed_record_searches import SnapshotMarkedSearches
from .acmg_points import CLASS_LABELS
from .clickhouse_family_genotypes import family_called_samples
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_variant_ids import record_alleles
from .clickhouse_variant_records import (
    CLINVAR_OVERRIDE_TERMS,
    SmallVariantCall,
    SmallVariantRecord,
    _annotation_gene,
    _annotation_gene_id,
)
from .clinvar_coga import ClinvarCogaRead, clinvar_coga_read, locus_allele_keys
from .clinvar_new_pathogenic import MIN_STARS
from .clinvar_release_store import ClinvarStoredAllele, clinvar_alleles
from .clinvar_review_status import clinvar_stars
from .compound_het_phase import PHASE_CIS
from .data_scope import is_autosome, is_mitochondrial_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_people import Person
from .family_purpose import uncounted_families
from .family_variant_filters import (
    SmallVariantQueryFilters,
    SmallVariantSampleFilter,
    parse_small_variant_sample_filter,
)
from .gene_inheritance_fit import recessive_only
from .gene_metadata_service import list_gene_disease_links
from .genotypes import HOM_ALT, call_alleles, classify_genotype, genotype_alleles
from .hash_chain import jsonb_float
from .marked_search_genes import marked_search_genes
from .mito_heteroplasmy import read_depth
from .review_pg_utils import review_class_label
from .second_hit_small_variants import second_hit_small_variant_filters
from .signed_record_variants import small_record_annotation, small_record_name, structural_variant_name
from .small_variant_inheritance_pairs import _family_pedigree
from .small_variant_locus_filters import _PASSING_FILTER_VALUES
from .small_variant_review_repository import _review_document_has_any_content
from .structural_variant_review_pg import _review_has_content
from .sv_second_hit_partners import PATIENT, SecondHitSv, read_second_hit_svs
from .sv_second_hit_phase import SmallVariantSite, second_hit_phase

logger = logging.getLogger(__name__)

_BENIGN_LABELS = frozenset({CLASS_LABELS["acmg_class_1"], CLASS_LABELS["acmg_class_2"]})
# The ACMG list's words for the genes it asks two variants of: its other words ask for one, or say
# themselves which.
_TWO_VARIANTS = frozenset(
    {"P and LP (2 variants)", "HFE p.C282Y homozygotes only", "All hemi, homozygous or 2 het. P and/or LP"}
)


@dataclass(frozen=True, slots=True)
class _Found:
    """An allele ClinVar calls (likely) pathogenic, and who carries it."""

    # Its record, with every member's call (``_called``).
    record: SmallVariantRecord
    alt: str
    # The number of its ALT in the record's calls.
    index: int
    key: int
    clinvar: ClinvarStoredAllele
    stars: int
    carriers: tuple[SmallVariantCall, ...]
    reviewed: bool

    @property
    def genes(self) -> tuple[str, ...]:
        """The genes it is judged in: ClinVar's, else those of its annotation."""
        return self.clinvar.genes or tuple(self.record.gene_symbols)

    @property
    def one_copy(self) -> bool:
        """Whether every carrier's call holds the reference allele beside it."""
        return all("0" in (call_alleles(call.gt) or ()) for call in self.carriers)


def _carrying_people(context: FamilyMetadataContext) -> Sequence[Person]:
    """The people whose variants are read: the affected ones, or everyone where none is."""
    return context.people.affected or context.people.people


def _names(genes: Collection[str]) -> frozenset[str]:
    return frozenset(gene.upper() for gene in genes)


def _record_gene_names(record: SmallVariantRecord) -> frozenset[str]:
    """Every name, in capitals, of the genes a variant's annotation puts it in."""
    annotated = (name(entry) for entry in record.annotations for name in (_annotation_gene, _annotation_gene_id))
    return _names([*record.gene_symbols, *filter(None, annotated)])


def _called(rows: Sequence[SmallVariantRecord]) -> SmallVariantRecord:
    """One variant from its row in each callset that holds it: the first by the callset's name, with
    each member's call from the callset that finds the most copies of the variant, the first of those. A
    call's ``filters`` are those it failed: its own where its callset gives calls a filter of their own,
    else its row's."""
    ordered = sorted(rows, key=lambda row: row.source or "")
    calls: dict[str, SmallVariantCall] = {}
    for row in ordered:
        own = any(call.filters for call in row.calls)
        for call in row.calls:
            failed = [name for name in (call.filters if own else row.filters) if name not in _PASSING_FILTER_VALUES]
            if call.sample not in calls or len(_alt_copies(call)) > len(_alt_copies(calls[call.sample])):
                calls[call.sample] = replace(call, filters=failed)
    return replace(ordered[0], calls=list(calls.values()))


def _alt_copies(call: SmallVariantCall) -> list[str]:
    """The number of the ALT on each copy that holds one: ``["1", "1"]`` for ``1/1``, none for ``0/0``."""
    return [allele for allele in genotype_alleles(call.gt) if allele not in ("0", ".")]


def _allele_fraction(call: SmallVariantCall, index: int, alleles: int) -> float | None:
    """The share of a call's reads that hold ALT number ``index`` of ``alleles``."""
    if len(call.af) == alleles:
        return jsonb_float(call.af[index - 1])
    if len(call.ad) == alleles + 1 and (reads := sum(call.ad)) > 0:
        return jsonb_float(call.ad[index] / reads)
    return None


async def _found_alleles(
    context: FamilyMetadataContext, read: ClinvarCogaRead, small_reviews: Sequence[dict[str, Any]]
) -> list[_Found]:
    """Every allele the release calls (likely) pathogenic that one of the people read carries, in the
    order of their place. A variant is reviewed however its review writes it."""
    if read.release is None:
        return []
    filters = SmallVariantQueryFilters(page=1, page_size=1, clinvar=list(CLINVAR_OVERRIDE_TERMS))
    filters.clinvar_coga_release = read.release
    rows = await _fetch_small_variant_rows(context, filters, every_callset=True)
    records = [_called(list(held)) for _key, held in groupby(rows, key=lambda row: row.variant_key)]
    alleles = [
        (record, locus_allele_keys(read.assembly_name, (record.chr, record.start, record.ref, record.alt)))
        for record in records
    ]
    stored = await clinvar_alleles(
        read.assembly_name, read.release, {key for _record, alts in alleles for _alt, key in alts if key is not None}
    )
    reviewed = {record_alleles(row["variant_id"]) for row in small_reviews if _review_document_has_any_content(row)}
    samples = tuple(chain.from_iterable(_carrying_people(context)))
    found: list[_Found] = []
    for record, alts in alleles:
        calls = {call.sample: call for call in record.calls}
        for index, (alt, key) in enumerate(alts, start=1):
            clinvar = stored.get(key) if key is not None else None
            carriers = tuple(calls[name] for name in samples if name in calls and str(index) in _alt_copies(calls[name]))
            if key is None or clinvar is None or clinvar.pathogenic_since is None or not carriers:
                continue
            found.append(
                _Found(
                    record=record,
                    alt=alt,
                    index=index,
                    key=key,
                    clinvar=clinvar,
                    stars=clinvar_stars(clinvar.review_status) or 0,
                    carriers=carriers,
                    reviewed=record_alleles(record.variant_id) in reviewed,
                )
            )
    return found


class _GeneReference:
    """What the gene reference says of the genes of the alleles found, by symbol in capitals."""

    def __init__(self, links: Sequence[GeneDiseaseLinksOut]) -> None:
        self._links = {link.symbol.upper(): link for link in links}

    def recessive_alone(self, found: _Found) -> bool:
        """Whether every gene of the allele is known for autosomal recessive disease alone."""
        return is_autosome(found.record.chr) and bool(found.genes) and all(
            recessive_only([entry.mode for entry in self._links[gene.upper()].inheritance]) for gene in found.genes
        )

    def on_acmg_list(self, found: _Found) -> GeneDiseaseLinksOut | None:
        """The first of the allele's genes that the ACMG list of secondary findings holds."""
        held = (self._links[gene.upper()] for gene in found.genes)
        return next((link for link in held if link.acmg_secondary_finding.status == "listed"), None)

    def list_asks_for_two(self, found: _Found) -> bool:
        listed = self.on_acmg_list(found)
        return listed is not None and listed.acmg_secondary_finding.variants_to_report in _TWO_VARIANTS

    def not_known_on_list(self, found: _Found) -> list[str]:
        """The allele's genes of which it is not known whether the list holds them."""
        return [
            gene
            for gene in found.genes
            if self._links[gene.upper()].acmg_secondary_finding.status in ("unread", "not_consulted")
        ]


def _meets_where_given(call: SmallVariantCall, asked: SmallVariantSampleFilter) -> bool:
    """Whether a call meets the minimums ``asked`` of it; a value it does not give fails none."""
    given = (
        (call.gq, asked.minimum_genotype_quality),
        (call.dp, asked.minimum_depth),
        (max(call.af, default=None), asked.minimum_allele_frequency),
        (max(call.ad[1:], default=None), asked.minimum_alt_depth),
    )
    return all(value is None or minimum is None or value >= minimum for value, minimum in given)


async def _small_second_hits(
    session: AsyncSession,
    context: FamilyMetadataContext,
    read: ClinvarCogaRead,
    genes: Collection[str],
    small_reviews: Sequence[dict[str, Any]],
) -> list[SmallVariantRecord]:
    """The small variants that can be a second hit in ``genes``, in one row per callset: by the shared
    cut-offs, or reviewed and not classed 1 or 2.

    The search of the shared cut-offs asks every affected person for the variant and every value of a
    call. Here one of the people read is enough, with one copy or two; only an unaffected person called
    with two copies rules it out."""
    filters = second_hit_small_variant_filters(context, genes)
    asked = [
        parsed
        for entry in filters.sample_filters
        if (parsed := parse_small_variant_sample_filter(entry)) is not None and parsed.person
    ]
    filters.sample_filters = []
    filters.clinvar_coga_release = read.release
    filters.uncounted_families = await uncounted_families(session)
    carrying = set(chain.from_iterable(_carrying_people(context)))
    unaffected = set(context.people.unaffected_samples)
    records = [
        record
        for record in await _fetch_small_variant_rows(context, filters, every_callset=True)
        if any(
            call.sample in carrying and _alt_copies(call) and all(_meets_where_given(call, minimum) for minimum in asked)
            for call in record.calls
        )
        and not any(call.sample in unaffected and classify_genotype(call.gt) == HOM_ALT for call in record.calls)
    ]
    kept = [
        row["variant_id"]
        for row in small_reviews
        if _review_document_has_any_content(row)
        and review_class_label(row["classification"], row["tags"]) not in _BENIGN_LABELS
    ]
    if not kept:
        return records
    reviewed = await _fetch_small_variant_rows(
        context, SmallVariantQueryFilters(page=1, page_size=1), include_variant_ids=kept, every_callset=True
    )
    return records + [
        record for record in reviewed if any(call.sample in carrying and _alt_copies(call) for call in record.calls)
    ]


async def _second_hit_svs(context: FamilyMetadataContext, genes: Collection[str]) -> dict[str, list[SecondHitSv]] | None:
    """The family's SVs in ``genes`` (``read_second_hit_svs``); None when they could not be read.

    On a session of its own: the reading builds the family's SV index where that is out of date and
    commits it, which on the sign-out's session would end its transaction and let go of its locks."""
    try:
        async with get_postgres_sessionmaker()() as own:
            return await read_second_hit_svs(
                own, context, use=PATIENT, carriers=_carrying_people(context), genes=genes
            )
    except Exception:  # the variants then stay named: one of them may be the second hit
        logger.warning("The SVs could not be read for a possible second hit", exc_info=True)
        return None


async def _second_hits(
    session: AsyncSession,
    context: FamilyMetadataContext,
    read: ClinvarCogaRead,
    singles: Sequence[_Found],
    *,
    found: Sequence[_Found],
    small_reviews: Sequence[dict[str, Any]],
    structural_reviews: Sequence[dict[str, Any]],
) -> dict[int, SnapshotSecondHit]:
    """By allele key, what may hit the other copy of the gene of each of ``singles``, among them the
    alleles ``found``; one reading of the small variants and one of the SVs of all their genes."""
    if not singles:
        return {}
    genes = _names([gene for single in singles for gene in single.genes])
    small = await _small_second_hits(session, context, read, genes, small_reviews)
    svs = await _second_hit_svs(context, genes)
    reviewed_svs = {
        row["variant_id"]
        for row in structural_reviews
        if _review_has_content(row) and review_class_label(row["classification"], row["tags"]) not in _BENIGN_LABELS
    }
    pedigree = _family_pedigree(context)

    def on_the_other_copy(single: _Found, sv: SecondHitSv) -> bool:
        if not sv.damages_gene or (sv.not_counted is not None and reviewed_svs.isdisjoint(sv.variant_ids)):
            return False
        record = single.record
        site = SmallVariantSite(
            record.chr, record.start, record.end, record.alt, {call.sample: call for call in record.calls}
        )
        phase = second_hit_phase(site, sv, pedigree)
        return phase.contradiction is None and phase.phase != PHASE_CIS

    def names(single: _Found) -> set[str]:
        in_genes, itself = _names(single.genes), record_alleles(single.record.variant_id)
        return {
            *(
                small_record_name(other.record, other.alt)
                for other in found
                if other.key != single.key and not in_genes.isdisjoint(_names(other.genes))
            ),
            *(
                small_record_name(record)
                for record in small
                if record_alleles(record.variant_id) != itself and not in_genes.isdisjoint(_record_gene_names(record))
            ),
            *(
                structural_variant_name(sv.record.sv_type, sv.record.chr, sv.record.start, sv.record.end, [])
                for gene in in_genes
                for sv in (svs or {}).get(gene, ())
                if on_the_other_copy(single, sv)
            ),
        }

    return {
        single.key: SnapshotSecondHit(variants=sorted(names(single)), structural_variants_read=svs is not None)
        for single in singles
    }


def _possible(second_hit: SnapshotSecondHit | None) -> bool:
    """Whether a second hit is possible; also of a variant whose gene needs none (None)."""
    return second_hit is None or bool(second_hit.variants) or not second_hit.structural_variants_read


def _secondary_finding(
    found: _Found, reference: _GeneReference, second_hit: SnapshotSecondHit | None
) -> SnapshotSecondaryFinding | None:
    listed = reference.on_acmg_list(found)
    if listed is None:
        return None
    entry = listed.acmg_secondary_finding
    return SnapshotSecondaryFinding(
        gene=listed.symbol,
        list_version=entry.version,
        variants_to_report=entry.variants_to_report,
        possible=not reference.list_asks_for_two(found) or _possible(second_hit),
    )


def _named(
    found: _Found, reference: _GeneReference, second_hit: SnapshotSecondHit | None
) -> SnapshotKnownPathogenicVariant:
    alleles = found.record.alt.count(",") + 1
    return SnapshotKnownPathogenicVariant(
        variant_id=found.record.variant_id,
        gene=_annotation_gene(small_record_annotation(found.record, found.alt)),
        name=small_record_name(found.record, found.alt),
        genes=list(found.genes),
        carriers=[
            SnapshotKnownPathogenicCarrier(
                sample=call.sample,
                genotype=call.gt,
                depth=read_depth(call),
                fraction=_allele_fraction(call, found.index, alleles),
                failed_filters=call.filters,
            )
            for call in found.carriers
        ],
        clinvar=SnapshotKnownPathogenicClinvar(classification=found.clinvar.classification, stars=found.stars),
        second_hit=second_hit,
        secondary_finding=_secondary_finding(found, reference, second_hit),
        reviewed=found.reviewed,
    )


async def known_pathogenic_variants(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    searches: SnapshotMarkedSearches | Unavailable,
    small_reviews: Sequence[dict[str, Any]],
    structural_reviews: Sequence[dict[str, Any]],
) -> SnapshotKnownPathogenic:
    """The check of the analysis ``context`` is read for (see the module docstring), with the searches
    marked for it and its reviews as the sign-out read them (``SignoutReviews.small``, ``.structural``)."""
    marked = await marked_search_genes(session, searches)
    read = await clinvar_coga_read(session, context.assembly_name)
    found = await _found_alleles(context, read, small_reviews)
    starred = [allele for allele in found if allele.stars >= MIN_STARS]
    reference = _GeneReference(
        await list_gene_disease_links(session, symbols=sorted({gene for allele in starred for gene in allele.genes}))
    )
    covered = [
        allele
        for allele in starred
        if allele.reviewed
        or is_mitochondrial_chromosome(allele.record.chr)
        or marked.cover(
            allele.record.chr,
            allele.record.start,
            allele.record.end,
            _names(allele.genes) | _record_gene_names(allele.record),
        )
    ]
    second_hits = await _second_hits(
        session,
        context,
        read,
        [
            allele
            for allele in covered
            if allele.one_copy and (reference.recessive_alone(allele) or reference.list_asks_for_two(allele))
        ],
        found=found,
        small_reviews=small_reviews,
        structural_reviews=structural_reviews,
    )
    named = [
        allele
        for allele in covered
        if allele.reviewed or not reference.recessive_alone(allele) or _possible(second_hits.get(allele.key))
    ]
    called = await family_called_samples(context, source=None) or frozenset()
    called |= {call.sample for allele in found for call in allele.carriers}
    people = _carrying_people(context)
    not_called = [person for person in people if called.isdisjoint(person)]
    status: KnownPathogenicStatus
    if len(not_called) == len(people):
        status = "no_small_variants"
    else:
        status = "checked" if read.release is not None else "no_clinvar_release"
    return SnapshotKnownPathogenic(
        status=status,
        without_calls=list(chain.from_iterable(not_called)),
        clinvar_release=read.release.isoformat() if read.release is not None else None,
        min_stars=MIN_STARS,
        every_gene=marked.every_gene,
        panels_not_held=list(marked.panels_not_held),
        variants=[_named(allele, reference, second_hits.get(allele.key)) for allele in named],
        left_out=SnapshotKnownPathogenicLeftOut(
            fewer_stars=sum(not allele.reviewed for allele in found) - sum(not allele.reviewed for allele in starred),
            outside_searches=len(starred) - len(covered),
            recessive_carriers=len(covered) - len(named),
        ),
        secondary_finding_not_known=sorted({gene for allele in named for gene in reference.not_known_on_list(allele)}),
    )
