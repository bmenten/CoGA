"""A couple's carrier screen over every data type at once: the *Carrier couple* page, and what a sign-out
freezes of it (REQ-CARR-005).

The screen is fixed: the genes of the panel ``CARRIER_PANEL`` in its current version and those always
read, the findings of ``couple_findings``, matched to their genes by ``couple_genes`` and judged by
``couple_rule``. Two groups come out: *At risk* and *To assess*. A gene in which one partner carries a
disease-causing finding while the other was not fully read, or has an SV there that does not count, is to
assess: the screen does not exclude it.
What was not loaded, not called or not covered is said first, by partner, and never reads as nothing
found. A finding whose gene the panel does not hold is shown apart.

A couple that cannot be read (no such panel, no two partners, another analysis) is refused with
``CoupleNotRead``: the page shows its sentence, and the record holds it in place of the section.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from ..schemas import FamilyParaphaseTableOut, FamilyRepeatExpansionTableOut
from ..schemas.couple_screen import (
    CoupleFindingWeight,
    CoupleGeneOut,
    CouplePanelOut,
    CouplePartnerOut,
    CouplePartnerReadingOut,
    CoupleScreenOut,
)
from ..schemas.signed_record_base import Unavailable
from ..schemas.tracks import UnansweredLociOut
from .access_control import CurrentUser
from .clickhouse_family_genotypes import family_members_without_calls
from .clickhouse_family_panels import _fetch_panel_constraints
from .clickhouse_family_small_reads import _family_has_small_variants, samples_with_structural_calls
from .couple_findings import (
    CARRIER_MAX_AF,
    CARRIER_MAX_CALLSET_FAMILIES,
    Partners,
    paraphase_couple_genes,
    paraphase_couple_regions,
    paraphase_findings,
    read_for_a_couple,
    repeat_findings,
    small_variant_findings,
    structural_variant_findings,
)
from .couple_genes import ALWAYS_READ_GENES, CoupleGene, couple_gene_names, match_couple_genes
from .couple_rule import CoupleFinding, GeneKey, judge_couple
from .family_metadata_context import FamilyMetadataContext
from .gene_coverage import _WORST_FIRST, _Coverage, _read_coverage
from .gene_depth import GeneCoverageStatus
from .gene_depth_pg import SampleGeneDepths
from .panel_use_audit import panel_version_genes, record_family_panel_use, stored_panel
from .paraphase_pg import get_family_paraphase_table_response
from .repeat_count_units import COUNT_UNIT_MARGIN
from .repeat_expansion_catalog import PREMUTATION_MIN_BY_GENE
from .repeat_expansion_queries import get_family_repeat_expansion_table_response, repeat_catalogue_loci
from .sample_integrity_service import _qc_plan
from .segment_calls import SEGMENT_CALLERS
from .signed_record_findings import PARAPHASE_FINDINGS, REPEAT_FINDINGS, finding_kinds_held
from .signed_record_unreported import is_carrier_screen
from .signout_scope import SignoutScope, signout_scope
from .small_variant_inheritance_pairs import _carrier_partners
from .sv_gene_index_service import SvGenesUnknown
from .sv_gene_location import fetch_gene_places
from .sv_second_hit_partners import COUPLE
from .unanswered_loci import samples_without_answer
from .variant_query_common import _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS

# The panel of the *Expanded carrier screening* preset, by its name, in the version CoGA holds.
CARRIER_PANEL = "BeGECS v3"

_PANEL_ID_SQL = text("SELECT id::text FROM gene_panels WHERE name = :name")

_BOTH_PARTNERS = "Both partners carry a disease-causing finding"
_X_LINKED = "X-linked: the finding of one partner is enough"
_UNCERTAIN = "At risk if the uncertain findings are disease-causing"
_NOT_FULLY_READ = "One partner carries a disease-causing finding, and the other was not fully read in this gene"
_NOT_COUNTED = "One partner carries a disease-causing finding, and the other an SV here that is not counted"
_OFF_PANEL = "Not a gene of the panel: only the findings shown were read, not the whole gene"
_OFF_PANEL_GAP = "not a gene of the panel, so not read as a whole"

_HEAVIEST_FIRST: tuple[CoupleFindingWeight, ...] = ("known", "uncertain", "not_counted")

_DEPTH_GAPS: Mapping[GeneCoverageStatus, str] = {
    "not_assessed": "not assessed by depth",
    "partly": "partly assessed by depth",
}


class CoupleNotRead(Exception):
    """Why a family is not read as a carrier couple: a whole sentence, without a value of the family."""


@dataclass(frozen=True, slots=True)
class _Method:
    """Paraphase or the repeat caller: the genes a couple is read on by it, and what it left open."""

    label: str
    genes: frozenset[str]
    unanswered: UnansweredLociOut | None

    def silent_in(self, person: Sequence[str], symbols: Collection[str]) -> bool:
        """Whether it reads a gene of ``symbols`` and gave no answer there in any sample of ``person``."""
        return any(
            len(samples_without_answer(self.unanswered, symbol, person)) == len(person)
            for symbol in self.genes & set(symbols)
        )


@dataclass(frozen=True, slots=True)
class _Gaps:
    """What was not read of the couple."""

    partners: Partners
    with_small_variants: frozenset[str]
    # More small variants pass the limits than are read.
    small_variants_cut_short: bool
    with_svs: frozenset[str]
    # The gene symbols an SV is read in: those of a gene with a coding transcript in the assembly.
    sv_genes: frozenset[str]
    coverage: _Coverage
    methods: tuple[_Method, ...]
    # The genes whose copies are read together: each is one of its own, not another name of the other.
    read_together: frozenset[str]

    def data_not_loaded(self, partner: int) -> list[str]:
        """What every gene is read on and the partner has no call or depth of."""
        person = self.partners[partner]
        return [
            label
            for label, loaded in (
                ("small variants", not self.with_small_variants.isdisjoint(person)),
                ("SVs", not self.with_svs.isdisjoint(person)),
                ("depth per gene", any(sample.sample in person for sample in self.coverage.samples)),
            )
            if not loaded
        ]

    def without_results(self, partner: int, method: _Method) -> bool:
        """Whether the partner has no result of ``method`` in any gene."""
        return method.unanswered is None or set(self.partners[partner]) <= set(method.unanswered.without_calls)

    def _least_assessed(self, sample: SampleGeneDepths, gene: CoupleGene) -> GeneCoverageStatus:
        """The status of ``gene`` by a sample's depth: the worst of the genes read together. Another name
        of a gene, which the depth does not hold, says nothing."""
        symbols = gene.symbols & (sample.genes.keys() | self.read_together)
        return min(
            (self.coverage.status(sample, symbol) for symbol in symbols),
            key=_WORST_FIRST.__getitem__,
            default="not_assessed",
        )

    def depth_gap(self, partner: int, gene: CoupleGene) -> str | None:
        """Why the partner's depth does not cover ``gene``, None when it does in one of their samples or
        no depth was delivered at all (``data_not_loaded``)."""
        statuses = {
            self._least_assessed(sample, gene)
            for sample in self.coverage.samples
            if sample.sample in self.partners[partner]
        }
        if not statuses or "assessed" in statuses:
            return None
        return _DEPTH_GAPS["partly" if "partly" in statuses else "not_assessed"]

    def in_gene(self, partner: int, gene: CoupleGene) -> list[str]:
        """What was not read of ``gene`` in the partner."""
        if not gene.read_whole:
            return [_OFF_PANEL_GAP]
        missing = self.data_not_loaded(partner)
        gaps = [f"{label} not loaded" for label in missing]
        if self.small_variants_cut_short and "small variants" not in missing:
            gaps.append("not every small variant read")
        if "SVs" not in missing and self.sv_genes.isdisjoint(gene.symbols):
            gaps.append("SVs not read: no coding transcript")
        if depth := self.depth_gap(partner, gene):
            gaps.append(depth)
        gaps += [
            f"no {method.label} result"
            for method in self.methods
            if method.silent_in(self.partners[partner], gene.symbols)
        ]
        return gaps


def _names(genes: Iterable[str]) -> str:
    return ", ".join(sorted(genes))


def _not_read(gaps: _Gaps, genes: Sequence[CoupleGene]) -> list[str]:
    """What was not read, as the sentences the page opens with."""
    sentences: list[str] = []
    for index, person in enumerate(gaps.partners):
        name = " / ".join(person)
        with_results = [method for method in gaps.methods if not gaps.without_results(index, method)]
        if missing := [
            *gaps.data_not_loaded(index),
            *(f"{method.label} results" for method in gaps.methods if method not in with_results),
        ]:
            sentences.append(f"{name}: no {', '.join(missing)} loaded.")
        if shallow := sum(gaps.depth_gap(index, gene) is not None for gene in genes):
            sentences.append(f"{name}: {shallow:,} of {len(genes):,} genes not fully assessed by depth.")
        for method in with_results:
            if silent := [gene.label for gene in genes if method.silent_in(person, gene.symbols)]:
                sentences.append(f"{name}: no {method.label} result for {_names(silent)}.")
    if not gaps.sv_genes:
        sentences.append("No SV was read: the assembly holds no coding transcript of the genes.")
    elif unknown := [gene.label for gene in genes if gaps.sv_genes.isdisjoint(gene.symbols)]:
        sentences.append(f"No SV was read in {_names(unknown)}: the assembly holds no coding transcript there.")
    if gaps.small_variants_cut_short:
        sentences.append(
            f"More than {_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS:,} small variants pass the limits: not all were read."
        )
    return sentences


def _criteria(panel: CouplePanelOut, genes: Collection[CoupleGene], coverage: _Coverage) -> list[str]:
    """How the couple was read: the fixed limits, as the page states them and the record keeps them."""
    off_panel = [gene.label for gene in genes if not gene.on_panel and gene.label in ALWAYS_READ_GENES]
    limits = coverage.limits
    fmr1 = PREMUTATION_MIN_BY_GENE["FMR1"]
    return [
        f"Genes: {panel.name} version {panel.version} ({panel.gene_count:,} genes), with {_names(ALWAYS_READ_GENES)} "
        + (f"(not on the panel: {_names(off_panel)})." if off_panel else "(all on the panel)."),
        "At risk: both partners carry a disease-causing finding in the gene, or either partner, man or woman, "
        "carries one on the X chromosome.",
        "To assess: the same with an uncertain finding, or one partner carries a disease-causing finding and the "
        "other was not fully read in the gene, or has an SV there that is not counted. A finding of one partner "
        "alone is otherwise not listed.",
        f"Small variants: ClinVar (likely) pathogenic, or high or moderate impact up to {CARRIER_MAX_AF:.0%} in the "
        f"population, in at most {CARRIER_MAX_CALLSET_FAMILIES} other family of the callset and not (likely) benign in "
        "ClinVar; class 4 and 5 always. Disease-causing: class 4 or 5, or ClinVar (likely) pathogenic without a "
        "class of your own.",
        f"SVs: those that damage the gene, up to {COUPLE.population_af:.0%} in the population. Disease-causing: class 4 or "
        "5. An SV seen by depth alone, flagged by its caller or with too few reads does not count.",
        "Paraphase: carrier and pathogenic are disease-causing, review is uncertain. HBA1 and HBA2: one partner has "
        "at most 2 of the 4 copies, or carries another finding there.",
        "Repeats: recessive and X-linked loci. Disease-causing: a pathogenic allele or a premutation (FMR1: from "
        f"{fmr1} repeats); up to {COUNT_UNIT_MARGIN} repeats below one is uncertain (FMR1: {fmr1 - COUNT_UNIT_MARGIN} to "
        f"{fmr1 - 1}).",
        f"Depth: assessed from {limits.assessed_from:g}x, not assessed below {limits.not_assessed_below:g}x.",
        "Two copies of SMN1 do not exclude a carrier with both copies on one chromosome (2+0).",
        "Not read: a condition from one variant in each of two genes (GJB2 with a GJB6 deletion), and mitochondrial "
        "DNA.",
    ]


async def _couple_panel(session: AsyncSession) -> CouplePanelOut:
    panel_id = (await session.execute(_PANEL_ID_SQL, {"name": CARRIER_PANEL})).scalar_one_or_none()
    panel = await stored_panel(session, panel_id)
    if panel is None:
        raise CoupleNotRead(f"The gene panel {CARRIER_PANEL} is not in CoGA, so the couple was not read.")
    return CouplePanelOut(
        panel_id=panel["panel_id"], name=panel["name"], version=panel["version"], gene_count=panel["gene_count"]
    )


def _couple(context: FamilyMetadataContext, scope: SignoutScope) -> Partners:
    """The two partners of the carrier screen ``context`` is read for."""
    if not is_carrier_screen(scope.analysis, _qc_plan(context, ()).profile.application):
        raise CoupleNotRead("Only an expanded carrier screening is read as a couple.")
    partners = _carrier_partners(
        context.sample_rows, context.relationship_rows, left_out=context.scope.left_out_members
    )
    if partners is None:
        raise CoupleNotRead("The two partners are not known: link them as a couple in the family's structure.")
    return partners


async def _paraphase_and_repeats(
    session: AsyncSession, context: FamilyMetadataContext, partners: Partners, scope: SignoutScope
) -> tuple[list[CoupleFinding], tuple[_Method, _Method]]:
    held = await finding_kinds_held(session, context, scope)
    paraphase = (
        await get_family_paraphase_table_response(session, context=context)
        if PARAPHASE_FINDINGS in held
        else FamilyParaphaseTableOut()
    )
    repeats = (
        await get_family_repeat_expansion_table_response(session, context=context)
        if REPEAT_FINDINGS in held
        else FamilyRepeatExpansionTableOut()
    )
    catalogue = await repeat_catalogue_loci(session)
    loci = [locus for locus in catalogue if read_for_a_couple(locus.inheritance) and not locus.weak_evidence]
    regions = paraphase_couple_regions()
    return [
        *paraphase_findings(paraphase, partners),
        *repeat_findings(repeats, catalogue, partners, context.assembly_name),
    ], (
        _Method(
            "Paraphase",
            frozenset(gene.upper() for region in regions.values() for gene in region["couple"]["genes"]),
            _of_loci(paraphase.unanswered, regions),
        ),
        _Method(
            "repeat",
            frozenset(gene.upper() for locus in loci for gene in locus.genes),
            _of_loci(repeats.unanswered, {locus.locus_id for locus in loci}),
        ),
    )


def _of_loci(unanswered: UnansweredLociOut | None, loci: Collection[str]) -> UnansweredLociOut | None:
    """``unanswered`` for ``loci`` alone: a gene's other loci are not read for a couple."""
    if unanswered is None:
        return None
    return unanswered.model_copy(
        update={"loci": [locus for locus in unanswered.loci if locus.locus_id in loci], "weak_evidence_loci": []}
    )


def _grouped(
    genes: Mapping[GeneKey, CoupleGene], matched: Sequence[tuple[GeneKey, CoupleFinding]], gaps: _Gaps
) -> dict[str, Any]:
    """The groups of ``CoupleScreenOut``, each gene in one at most."""
    verdict = judge_couple(matched)
    findings: dict[GeneKey, list[CoupleFinding]] = {}
    for gene, finding in matched:
        findings.setdefault(gene, []).append(finding)

    def carried_by(partner: int, gene: GeneKey) -> list[CoupleFinding]:
        """The partner's findings of the gene, each once, as it weighs most: an SV may hit two genes read
        together, and two callers may give the same SV."""
        once: dict[tuple[str, str], CoupleFinding] = {}
        for finding in sorted(findings[gene], key=lambda finding: _HEAVIEST_FIRST.index(finding.weight)):
            if partner in finding.carriers:
                once.setdefault((finding.kind, finding.key), finding)
        return list(once.values())

    def entry(gene: GeneKey, reason: str) -> CoupleGeneOut:
        return CoupleGeneOut(
            gene=genes[gene].label,
            on_panel=genes[gene].on_panel,
            reason=reason,
            partners=[
                CouplePartnerReadingOut(
                    findings=[finding.shown(index) for finding in carried_by(index, gene)],
                    not_read=gaps.in_gene(index, genes[gene]),
                )
                for index in range(len(gaps.partners))
            ],
        )

    def by_name(keys: Iterable[GeneKey]) -> list[GeneKey]:
        return sorted(keys, key=lambda gene: genes[gene].label)

    def both_carry(gene: GeneKey) -> bool:
        return len({index for finding in findings[gene] if finding.weight == "known" for index in finding.carriers}) == 2

    def not_excluded(gene: GeneKey, carrier: int) -> str | None:
        """Why the other partner than ``carrier`` may carry a finding of the gene all the same."""
        other = 1 - carrier
        if gaps.in_gene(other, genes[gene]):
            return _NOT_FULLY_READ
        if any(finding.weight == "not_counted" and not finding.set_aside for finding in carried_by(other, gene)):
            return _NOT_COUNTED
        return None

    listed = verdict.at_risk | verdict.uncertain
    unexcluded = {
        gene: reason
        for gene, carrier in verdict.one_partner.items()
        if genes[gene].read_whole and (reason := not_excluded(gene, carrier))
    }
    off_panel = {
        gene
        for gene in findings.keys() - listed
        if not genes[gene].read_whole
        and (gene in verdict.one_partner or any(finding.kind in ("paraphase", "repeat") for finding in findings[gene]))
    }
    return {
        "at_risk": [
            entry(gene, _BOTH_PARTNERS if both_carry(gene) else _X_LINKED) for gene in by_name(verdict.at_risk)
        ],
        "to_assess": [
            *(entry(gene, _UNCERTAIN) for gene in by_name(verdict.uncertain)),
            *(entry(gene, unexcluded[gene]) for gene in by_name(unexcluded)),
        ],
        "unmatched": [entry(gene, _OFF_PANEL) for gene in by_name(off_panel)],
        # Those a review took off the page: a gene it still lists is not among them.
        "set_aside": [genes[gene].label for gene in by_name(verdict.set_aside - unexcluded.keys() - off_panel)],
    }


async def _read_couple(
    session: AsyncSession, context: FamilyMetadataContext, partners: Partners, scope: SignoutScope, panel: CouplePanelOut
) -> CoupleScreenOut:
    version = (panel.panel_id, panel.version)
    panel_genes = (await panel_version_genes(session, [version]))[version]
    asked = {symbol.upper() for symbol in panel_genes.values()} | set(ALWAYS_READ_GENES)
    together = paraphase_couple_genes()
    one_gene = [*await couple_gene_names(session, asked), *together]
    asked_genes, _ = match_couple_genes(panel_genes, one_gene, [])
    symbols = {symbol for gene in asked_genes.values() for symbol in gene.symbols}

    constraints = await _fetch_panel_constraints(session, panel.panel_id, assembly_id=context.assembly_id)
    # The genes read beside the panel too, by every name: an annotation may give another than the panel's.
    small = await small_variant_findings(
        session, context, partners, replace(constraints, genes=(*constraints.genes, *sorted(symbols)))
    )
    try:
        svs = await structural_variant_findings(session, context, partners, symbols)
    except SvGenesUnknown:
        svs = []  # Said among what was not read: no gene has a coding transcript (``_Gaps.sv_genes``).
    others, methods = await _paraphase_and_repeats(session, context, partners, scope)
    findings = [*small.findings, *svs, *others]
    genes, matched = match_couple_genes(panel_genes, one_gene, findings)

    without_calls = {member.sample_id for member in await family_members_without_calls(context, source=None)}
    small_loaded = await _family_has_small_variants(context)
    gaps = _Gaps(
        partners=partners,
        with_small_variants=frozenset(
            sample for person in partners for sample in person if small_loaded and sample not in without_calls
        ),
        small_variants_cut_short=small.cut_short,
        with_svs=frozenset(await samples_with_structural_calls(context, but_from=SEGMENT_CALLERS)),
        sv_genes=frozenset(await fetch_gene_places(session, assembly_id=context.assembly_id, symbols=symbols)),
        # Each name on its own: ``_least_assessed`` weighs those of a gene together.
        coverage=await _read_coverage(
            session, context, scope, {symbol: [symbol] for gene in genes.values() for symbol in gene.symbols}
        ),
        methods=methods,
        read_together=frozenset(symbol for names in together if len(names) > 1 for _, symbol in names),
    )
    sexes = {row["sample_id"]: row.get("sex") for row in context.sample_rows}
    read = list(asked_genes.values())
    return CoupleScreenOut(
        panel=panel,
        partners=[
            CouplePartnerOut(samples=list(person), sex=next((sexes[sample] for sample in person if sexes[sample]), None))
            for person in partners
        ],
        criteria=_criteria(panel, read, gaps.coverage),
        not_read=_not_read(gaps, read),
        **_grouped(genes, list(zip(matched, findings, strict=True)), gaps),
    )


async def family_couple_screen(
    session: AsyncSession, context: FamilyMetadataContext, *, user: CurrentUser
) -> CoupleScreenOut:
    """The *Carrier couple* page of the family; the use of the panel is recorded as any search's is. 409
    with the reason for a family that is not read as a couple.

    It reads no review of another family, which one reader may open and another not: the page is the one the
    sign-out freezes, the same for every reader."""
    context = replace(context, user_project_ids=frozenset())
    scope = signout_scope(context.family_metadata, context.scope.require_named().analysis)
    try:
        partners = _couple(context, scope)
        panel = await _couple_panel(session)
    except CoupleNotRead as reason:
        raise HTTPException(status_code=409, detail=error_text(reason)) from reason
    await record_family_panel_use(
        session, context=context, panel_id=panel.panel_id, user=user, search="couple_screen"
    )
    return await _read_couple(session, context, partners, scope, panel)


async def couple_screen_record(
    session: AsyncSession, context: FamilyMetadataContext, scope: SignoutScope
) -> CoupleScreenOut | Unavailable:
    """What a sign-out of a carrier screen freezes: the page as it stands, or why the couple is not read."""
    try:
        return await _read_couple(session, context, _couple(context, scope), scope, await _couple_panel(session))
    except CoupleNotRead as reason:
        return Unavailable(unavailable=error_text(reason))
