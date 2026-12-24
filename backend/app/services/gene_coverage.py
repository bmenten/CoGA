"""Which genes of an analysis's panels each member was read deep enough in: the *Gene coverage*
page, and what a sign-out freezes of it (REQ-QC-008).

The genes are those of one gene panel, or of every panel version the analysis applied
(``panel_use_audit``), which are the ones the record holds. Each is read per member by
``gene_depth.coverage_status`` from the depth its package's QC delivered. A negative result in a gene
that is not fully assessed does not rule a variant out there: the page puts first the genes in
which a member carries a (likely) pathogenic small variant while a member, the same one or a partner,
is not fully assessed, then the least assessed ones. At a gene Paraphase or the repeat caller reads
too, whose result a depth does not judge, it says which members that method gave an answer in.

A gene is listed by the symbol its panel holds, and read under every name it is matched by
(``matching_names``): the gene reference its depth was read by, the annotation of a variant and
the catalogue of another method may each give an earlier or a later one.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas.gene_coverage import (
    FamilyGeneCoverageOut,
    GeneCoverageCellOut,
    GeneCoverageGeneOut,
    GeneCoverageLimitsOut,
    GeneCoverageSampleOut,
    GeneMethod,
    GeneMethodOut,
)
from ..schemas.signed_record import (
    SnapshotGeneCoverage,
    SnapshotGeneCoverageGene,
    SnapshotGeneCoverageLimits,
    SnapshotGeneCoverageSample,
)
from ..schemas.tracks import UnansweredLociOut
from .access_control import CurrentUser
from .acmg_points import PATHOGENIC_CLASS_LABELS
from .analysis_reviews import read_scoped_reviews
from .analysis_scope import AnalysisScope
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_variant_records import CLINVAR_OVERRIDE_TERMS, _annotation_gene
from .clinvar_coga import clinvar_coga_read
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import SmallVariantQueryFilters
from .gene_depth import GeneCoverageLimits, GeneCoverageStatus, GeneDepth, coverage_status
from .gene_depth_pg import SampleGeneDepths, family_gene_depths, resolve_gene_coverage_limits
from .gene_names import matching_names
from .genotypes import genotype_has_alt
from .panel_use_audit import applied_gene_panels, panel_version_genes, record_family_panel_use, stored_panel
from .paraphase_pg import get_family_paraphase_table_response, paraphase_catalogue_loci
from .repeat_expansion_queries import get_family_repeat_expansion_table_response, repeat_catalogue_loci
from .review_pg_utils import review_class_label
from .signout_scope import WHOLE_FAMILY, SignoutScope
from .stored_values import iso_or_text
from .unanswered_loci import CatalogueLocus, samples_without_answer
from .variant_query_common import _select_primary_annotation

_WORST_FIRST: Mapping[GeneCoverageStatus, int] = {"not_assessed": 0, "partly": 1, "assessed": 2}


@dataclass(frozen=True, slots=True)
class _PanelGenes:
    """The genes read, each by its symbol with every name it is read under, in capitals; the panel
    versions they are of and those CoGA no longer holds the genes of."""

    genes: dict[str, list[str]]
    panels: list[str]
    missing: list[str]


@dataclass(frozen=True, slots=True)
class _Coverage:
    genes: Mapping[str, Sequence[str]]
    limits: GeneCoverageLimits
    samples: list[SampleGeneDepths]
    without_depth: list[str]

    def depth(self, sample: SampleGeneDepths, gene: str) -> GeneDepth | None:
        """The depth of ``gene`` under the name the gene reference holds it by; the least assessed
        one, should it hold two of its names."""
        held = [sample.genes[name] for name in self.genes[gene] if name in sample.genes]
        return min(held, key=lambda depth: _WORST_FIRST[coverage_status(depth, self.limits)], default=None)

    def status(self, sample: SampleGeneDepths, gene: str) -> GeneCoverageStatus:
        return coverage_status(self.depth(sample, gene), self.limits)


async def names_read_under(session: AsyncSession, symbols: Collection[str]) -> dict[str, list[str]]:
    """Each of ``symbols`` with every name its gene is read under, in capitals."""
    names = await matching_names(session, symbols)
    return {symbol: [name.upper() for name in names[symbol.upper()]] for symbol in symbols}


async def _panel_genes(session: AsyncSession, panels: Iterable[Mapping[str, Any]]) -> _PanelGenes:
    """The genes of ``panels``, panel versions as ``panel_use_audit`` names them: each gene once,
    whatever the case a panel writes it in."""
    labels = {(panel["panel_id"], panel["version"]): f"{panel['name']} version {panel['version']}" for panel in panels}
    held = await panel_version_genes(session, labels)
    symbols = {symbol.upper(): symbol for genes in held.values() for symbol in sorted(genes.values())}
    return _PanelGenes(
        genes=await names_read_under(session, [symbols[gene] for gene in sorted(symbols)]),
        panels=sorted(label for version, label in labels.items() if version in held),
        missing=sorted(label for version, label in labels.items() if version not in held),
    )


async def _read_coverage(
    session: AsyncSession,
    context: FamilyMetadataContext,
    scope: AnalysisScope | SignoutScope,
    genes: Mapping[str, Sequence[str]],
) -> _Coverage:
    samples = await family_gene_depths(
        session,
        context,
        analysis=scope.analysis,
        held=scope.held,
        genes={name for names in genes.values() for name in names},
    )
    measured = {sample.sample for sample in samples}
    return _Coverage(
        genes=genes,
        limits=await resolve_gene_coverage_limits(session, family_uuid=context.family_uuid, analysis=scope.analysis),
        samples=samples,
        without_depth=sorted(
            sample for person in context.people.people for sample in person if sample not in measured
        ),
    )


async def _pathogenic_carriers(session: AsyncSession, context: FamilyMetadataContext) -> dict[str, set[str]]:
    """By its gene in capitals, the members who carry a small variant that ClinVar or the review the
    analysis reads calls (likely) pathogenic: the gene of the variant's primary annotation, as the
    carrier screen reads it."""
    if not context.assembly_name:
        return {}
    clinvar = SmallVariantQueryFilters(page=1, page_size=1, clinvar=list(CLINVAR_OVERRIDE_TERMS))
    clinvar.clinvar_coga_release = (await clinvar_coga_read(session, context.assembly_name)).release
    records = await _fetch_small_variant_rows(context, clinvar)
    reviews = await read_scoped_reviews(
        session,
        table="small_variant_reviews",
        columns="variant_id, classification, tags",
        family_uuid=context.family_uuid,
        scope=context.scope,
    )
    classified = [
        review["variant_id"]
        for review in reviews
        if review_class_label(review["classification"], review["tags"]) in PATHOGENIC_CLASS_LABELS
    ]
    if classified:
        records += await _fetch_small_variant_rows(
            context, SmallVariantQueryFilters(page=1, page_size=1), include_variant_ids=classified
        )
    carriers: dict[str, set[str]] = defaultdict(set)
    for record in records:
        if gene := _annotation_gene(_select_primary_annotation(record.annotations)):
            carriers[gene.upper()].update(call.sample for call in record.calls if genotype_has_alt(call.gt))
    return carriers


async def _other_methods(
    session: AsyncSession, context: FamilyMetadataContext, genes: Mapping[str, Sequence[str]], samples: list[str]
) -> dict[str, list[GeneMethodOut]]:
    """Each of ``genes`` (its names in capitals, by its symbol) that Paraphase or the repeat caller
    reads too, and in which of ``samples`` it gave an answer (``unanswered_loci``)."""
    paraphase = await get_family_paraphase_table_response(session, context=context)
    repeats = await get_family_repeat_expansion_table_response(session, context=context)
    read_by: tuple[tuple[GeneMethod, list[CatalogueLocus], UnansweredLociOut | None], ...] = (
        ("paraphase", paraphase_catalogue_loci(), paraphase.unanswered),
        ("repeats", await repeat_catalogue_loci(session), repeats.unanswered),
    )
    methods: dict[str, list[GeneMethodOut]] = defaultdict(list)
    for method, catalogue, unanswered in read_by:
        read_genes = {name.upper() for locus in catalogue for name in locus.genes}
        for gene, names in genes.items():
            read_as = read_genes.intersection(names)
            if not read_as:
                continue
            silent = {sample for name in read_as for sample in samples_without_answer(unanswered, name, samples)}
            without = [sample for sample in samples if sample in silent]
            methods[gene].append(
                GeneMethodOut(
                    method=method,
                    read_in=[sample for sample in samples if sample not in silent],
                    no_result_in=without,
                )
            )
    return methods


def _cell(sample: SampleGeneDepths, status: GeneCoverageStatus, depth: GeneDepth | None) -> GeneCoverageCellOut:
    return GeneCoverageCellOut(
        sample_id=sample.sample,
        status=status,
        mean=depth.mean if depth else None,
        lowest=depth.lowest if depth else None,
        measured_percent=depth.measured_percent if depth else 0.0,
    )


def _reading_order(gene: GeneCoverageGeneOut) -> tuple[bool, int, float, str]:
    """A gene someone carries a pathogenic variant in and someone is not fully assessed in first,
    then by its least assessed member, its shallowest region and its name."""
    worst = min(_WORST_FIRST[cell.status] for cell in gene.samples)
    incomplete = worst < _WORST_FIRST["assessed"]
    return (
        not (incomplete and gene.pathogenic_in),
        worst,
        min(cell.lowest if cell.lowest is not None else -1.0 for cell in gene.samples),
        gene.gene,
    )


async def family_gene_coverage(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    user: CurrentUser,
    panel_id: str | None,
    include_assessed: bool,
    count_only: bool,
) -> FamilyGeneCoverageOut:
    """The coverage of the genes of ``panel_id``, whose use is recorded as any search's is, or of
    every panel the analysis applied: the genes some member is not fully assessed in, and with
    ``include_assessed`` the others. ``count_only`` names the members with a per-gene depth and reads
    no gene."""
    scope = context.scope.require_named()
    panels: list[dict[str, Any]] = []
    if panel_id:
        await record_family_panel_use(session, context=context, panel_id=panel_id, user=user, search="gene_coverage")
        chosen = await stored_panel(session, panel_id)
        if chosen is None:
            raise HTTPException(status_code=404, detail="Panel not found")
        panels = [chosen]
    elif not count_only:
        panels = await applied_gene_panels(session, context)
    genes = await _panel_genes(session, panels)
    coverage = await _read_coverage(session, context, scope, genes.genes)
    counts = {
        sample.sample: Counter(coverage.status(sample, gene) for gene in genes.genes) for sample in coverage.samples
    }
    listed = {
        gene: names
        for gene, names in genes.genes.items()
        if coverage.samples
        and (include_assessed or any(coverage.status(sample, gene) != "assessed" for sample in coverage.samples))
    }
    carriers = await _pathogenic_carriers(session, context) if listed else {}
    methods = (
        await _other_methods(session, context, listed, [sample.sample for sample in coverage.samples]) if listed else {}
    )
    return FamilyGeneCoverageOut(
        limits=GeneCoverageLimitsOut(**asdict(coverage.limits)),
        panels=genes.panels,
        missing_panels=genes.missing,
        gene_count=len(genes.genes),
        samples=[
            GeneCoverageSampleOut(
                sample_id=sample.sample,
                file=sample.filename,
                region_length=sample.region_length,
                assessed=counts[sample.sample]["assessed"],
                partly=counts[sample.sample]["partly"],
                not_assessed=counts[sample.sample]["not_assessed"],
            )
            for sample in coverage.samples
        ],
        without_depth=coverage.without_depth,
        genes=sorted(
            (
                GeneCoverageGeneOut(
                    gene=gene,
                    samples=[
                        _cell(sample, coverage.status(sample, gene), coverage.depth(sample, gene))
                        for sample in coverage.samples
                    ],
                    pathogenic_in=sorted({carrier for name in names for carrier in carriers.get(name, ())}),
                    other_methods=methods.get(gene, []),
                )
                for gene, names in listed.items()
            ),
            key=_reading_order,
        ),
    )


async def gene_coverage_record(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope = WHOLE_FAMILY
) -> SnapshotGeneCoverage:
    """What a sign-out freezes: the limits and, per member with a per-gene depth, how many genes of
    the panels the analysis applied were assessed and which were not, or partly, with their depth."""
    genes = await _panel_genes(session, await applied_gene_panels(session, context))
    coverage = await _read_coverage(session, context, scope, genes.genes)
    samples = []
    for sample in coverage.samples:
        by_status: dict[GeneCoverageStatus, list[str]] = defaultdict(list)
        for gene in genes.genes:
            by_status[coverage.status(sample, gene)].append(gene)
        samples.append(
            SnapshotGeneCoverageSample(
                sample=sample.sample,
                file=sample.filename,
                region_length=sample.region_length,
                loaded_at=iso_or_text(sample.loaded_at),
                assessed=len(by_status["assessed"]),
                partly=[
                    SnapshotGeneCoverageGene(
                        gene=gene, mean=depth.mean, lowest=depth.lowest, measured_percent=depth.measured_percent
                    )
                    for gene in by_status["partly"]
                    if (depth := coverage.depth(sample, gene)) is not None
                ],
                not_assessed=by_status["not_assessed"],
            )
        )
    return SnapshotGeneCoverage(
        limits=SnapshotGeneCoverageLimits(**asdict(coverage.limits)),
        gene_count=len(genes.genes),
        missing_panels=genes.missing,
        samples=samples,
        without_depth=coverage.without_depth,
    )
