"""The label *One of two alleles (recessive disease)*: one copy of a small variant in a gene known for
recessive disease alone (the owner's decision of 2026-12-23).

A variant on the family's list has it when all of this holds:

- every affected person who carries it has one copy beside a reference allele, in each of their samples
  that holds it. A half call (``./1``) or two different ALTs (``1/2``) is not one copy;
- every gene it is annotated with is curated for autosomal recessive disease alone
  (``gene_inheritance_fit.recessive_only``). A gene without a curated mode, or with another mode
  beside it, gives no label;
- it lies on an autosome;
- it is in no compound-het pair: the search lists it alone, its ranking pairs it with no other, and no
  analyst has reviewed it as one of a pair.

A family without an affected member has none, and neither has a carrier screening, a NIPT or a PGT
(a family that holds no analysis is one by its embryos), where one copy is the question itself.

The label states what is known of the gene and what this search did about the second hit. It changes
no filter, ranking or ACMG criterion, and hides no variant.
"""

from __future__ import annotations

from collections.abc import Collection

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import OneOfTwoAllelesOut, RecessiveGeneOut, VariantOut, VariantPage
from .data_scope import is_autosome
from .family_analysis_types import PREGNANCY_ANALYSIS_TYPES, analysis_types_read
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .gene_inheritance_fit import recessive_only
from .gene_metadata_service import list_gene_disease_links
from .genotypes import call_alleles, genotype_has_alt
from .pgt_analysis import is_pgt_family
from .variant_prioritization import MODE_COMPOUND_HET
from .variant_query_common import _PAIR_BASED_SMALL_INHERITANCE

_NO_LABEL_IN = frozenset({*PREGNANCY_ANALYSIS_TYPES, "pgt", "expanded_carrier_screening"})


def _one_copy_is_the_question(context: FamilyMetadataContext, filters: SmallVariantQueryFilters) -> bool:
    """Whether the search is a carrier screening, a NIPT or a PGT."""
    if filters.expanded_carrier_screening or (context.scope.analysis is None and is_pgt_family(context)):
        return True
    return not _NO_LABEL_IN.isdisjoint(analysis_types_read(context.scope.analysis, context.family_metadata))


def _paired_elsewhere(variant: VariantOut) -> bool:
    """Whether ``variant``, listed alone, is one of a compound-het pair all the same: its card says so.
    A ranked search whose mode does not pair names the pair in the modes a variant fits, and any search
    lists a variant with the review of its pair."""
    return (variant.priority is not None and MODE_COMPOUND_HET in variant.priority.segregation_modes) or (
        variant.review is not None and variant.review.compound_het is not None
    )


def _one_copy_each(variant: VariantOut, affected_samples: Collection[str]) -> bool:
    """Whether an affected person carries ``variant``, and each who does has one copy of it in every
    sample that holds it."""
    carried = [call.gt for call in variant.genotypes if call.sample in affected_samples and genotype_has_alt(call.gt)]
    return bool(carried) and all("0" in (call_alleles(gt) or ()) for gt in carried)


def _genes(variant: VariantOut) -> list[str]:
    return list(dict.fromkeys(gene for gene in (variant.gene, *variant.gene_symbols) if gene))


async def attach_one_of_two_alleles(
    session: AsyncSession, *, context: FamilyMetadataContext, filters: SmallVariantQueryFilters, page: VariantPage
) -> None:
    """Give the label to the variants of a family's small-variant search that have it."""
    if _one_copy_is_the_question(context, filters):
        return
    affected = context.people.affected_samples
    single = [
        (variant, genes)
        for variant in page.variants
        if is_autosome(variant.chr)
        and _one_copy_each(variant, affected)
        and not _paired_elsewhere(variant)
        and (genes := _genes(variant))
    ]
    links = await list_gene_disease_links(session, symbols=sorted({gene for _, genes in single for gene in genes}))
    recessive = {
        link.symbol: RecessiveGeneOut(
            gene=link.symbol,
            recessive=[curation for entry in link.inheritance for curation in entry.evidence],
            limited_dominant=link.limited_dominant,
        )
        for link in links
        if recessive_only([entry.mode for entry in link.inheritance])
    }
    # A ranking looks for the pairs among the variants it ranks, whatever the search's mode.
    pairs_sought = page.ranked_by is not None or filters.inheritance in _PAIR_BASED_SMALL_INHERITANCE
    cut_short = page.candidates_capped or page.ranking_truncated
    for variant, genes in single:
        if all(gene in recessive for gene in genes):
            variant.one_of_two_alleles = OneOfTwoAllelesOut(
                genes=[recessive[gene] for gene in genes],
                second_small_variant=(
                    "not_sought" if not pairs_sought else "search_cut_short" if cut_short else "none_found"
                ),
                svs_not_read=page.sv_second_hit_unavailable,
            )
