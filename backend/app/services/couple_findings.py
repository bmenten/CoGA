"""The findings of a carrier screen's two partners, from each data type (REQ-CARR-005): what
``couple_rule`` reads, each with its weight and why.

* **Small variants**: those the *Expanded carrier screening* filter keeps (``_small_variant_limits``, the
  same limits as the page's preset), so that every variant on one of that screen's gene cards is read here
  too; and every variant the analysis classes 4 or 5, whatever its impact or frequency.
* **SVs**: those that damage a gene, by the one rule of an SV that is a second hit
  (``sv_second_hit_partners``, for a couple). One it does not count is shown with the reason; where the
  analysis classes such an SV 4 or 5, class and rule disagree, and the finding is uncertain. It is
  X-linked by the place of the gene it hits, not by its own: a translocation's row may lie on the other
  chromosome, and a deletion may start in the regions X and Y share.
* **Paraphase**: the status CoGA gives a region that names the genes to read a couple on (``couple`` in the
  region catalogue): *carrier* and *pathogenic* are known, *review* is uncertain. A result that does not
  answer its region is no finding: ``couple_screen`` says that it was not read.
* **Repeats**: the loci STRchive lists as recessive or X-linked alone. A pathogenic allele or a
  premutation is known; a count at most ``COUNT_UNIT_MARGIN`` below one, a call to review and a locus with
  weak evidence are uncertain.

The analysis's own class of a variant goes before ClinVar's. A class 1 or 2, or the tag Exclude, sets the
finding aside. The review of a repeat locus or a Paraphase region is of the family and does not say which
partner it is of: *Normal* or Exclude sets the calls of both aside, any other class is shown beside them.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import FamilyParaphaseTableOut, FamilyRepeatExpansionTableOut, FindingReviewOut
from ..schemas.couple_screen import CoupleFindingWeight
from ..schemas.tracks import ParaphaseSampleResultOut, RepeatExpansionRowOut, RepeatExpansionSampleCallOut
from .acmg_points import CLASS_LABELS, PATHOGENIC_CLASS_LABELS
from .analysis_reviews import read_scoped_reviews
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_family_sv_search import _fetch_structural_variant_rows
from .clickhouse_variant_records import PanelFilterConstraints, SmallVariantRecord, StructuralVariantRecord
from .clinvar_coga import clinvar_classification, clinvar_coga_by_variant, clinvar_coga_read
from .couple_rule import CoupleFinding
from .data_scope import is_mitochondrial_chromosome
from .family_metadata_context import FamilyMetadataContext
from .family_people import Person
from .family_purpose import uncounted_families
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .finding_review_pg import PARAPHASE_CLASSIFICATION_LABELS, REPEAT_CLASSIFICATION_LABELS
from .genotypes import genotype_has_alt
from .nipt_diagnostic_filters import clinvar_strictly_pathogenic
from .paraphase_pg import load_paraphase_medical_regions
from .repeat_count_units import COUNT_UNIT_MARGIN
from .review_pg_utils import review_class_label
from .sex_chromosomes import hemizygous_chromosome, sex_chromosome
from .signed_record_unreported import _small_name
from .signed_record_variants import structural_variant_name
from .small_variant_gene_keys import GeneMatchKeys, _gene_match_keys
from .small_variant_inheritance_pairs import carried_variant
from .sv_gene_location import Locus, fetch_gene_places, fetch_sv_gene_locations
from .sv_second_hit_partners import COUPLE, SecondHitSv, read_second_hit_svs
from .unanswered_loci import CatalogueLocus
from .variant_query_common import _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS

Partners = tuple[Person, Person]

# The limits of the page's *Expanded carrier screening* preset (the owner's decision of 2026-11-26), which
# a test holds equal (``carrier-screen-limits.json``).
CARRIER_MAX_AF = 0.05
CARRIER_MAX_CALLSET_FAMILIES = 1
CARRIER_IMPACTS = ("HIGH", "MODERATE")
CARRIER_EXCLUDED_CLINVAR = ("Benign", "Likely benign")

_BENIGN_CLASS_LABELS = frozenset({CLASS_LABELS["acmg_class_1"], CLASS_LABELS["acmg_class_2"]})
_EXCLUDED_TAG = "excluded"
_DISEASE_ALLELES = ("pathogenic", "premutation")
_REPEAT_STATUS_WORDS = {"pathogenic": "pathogenic expansion", "premutation": "premutation"}


@dataclass(frozen=True, slots=True)
class SmallVariantFindings:
    findings: list[CoupleFinding]
    # More variants pass the limits than are read.
    cut_short: bool


@dataclass(frozen=True, slots=True)
class _VariantReview:
    """What the analysis's review says of a variant or SV: the class it shows and whether it excludes it."""

    class_shown: str | None
    excluded: bool

    @property
    def pathogenic(self) -> bool:
        return self.class_shown in PATHOGENIC_CLASS_LABELS and not self.excluded


async def _variant_reviews(
    session: AsyncSession, context: FamilyMetadataContext, table: str
) -> dict[str, _VariantReview]:
    """The analysis's reviews that give a class or exclude the variant, by its ID."""
    rows = await read_scoped_reviews(
        session,
        table=table,
        columns="variant_id, classification, tags",
        family_uuid=context.family_uuid,
        scope=context.scope,
    )
    reviews = {
        row["variant_id"]: _VariantReview(
            class_shown=review_class_label(row["classification"], row["tags"]),
            excluded=_EXCLUDED_TAG in (row["tags"] or []),
        )
        for row in rows
    }
    return {key: review for key, review in reviews.items() if review.class_shown or review.excluded}


def _weighed(
    review: _VariantReview | None, *, unreviewed: tuple[CoupleFindingWeight, str]
) -> tuple[CoupleFindingWeight, str, bool]:
    """A variant's weight, why, and whether its review sets it aside: by the class the review shows, else
    as ``unreviewed`` says."""
    if review is None:
        return (*unreviewed, False)
    if review.excluded or review.class_shown is None:
        return "not_counted", "excluded in the review", True
    if review.class_shown in _BENIGN_CLASS_LABELS:
        return "not_counted", review.class_shown, True
    return "known" if review.pathogenic else "uncertain", review.class_shown, False


def _in_capitals(keys: GeneMatchKeys) -> GeneMatchKeys:
    return tuple((kind, value.upper()) for kind, value in keys)


def _genotypes(
    record: SmallVariantRecord | StructuralVariantRecord, partners: Partners, carriers: Iterable[int]
) -> dict[int, str | None]:
    """The genotype each partner in ``carriers`` carries the allele with, the first of their samples'."""
    calls = {call.sample: call.gt for call in record.calls}
    return {
        index: next(calls[sample] for sample in partners[index] if genotype_has_alt(calls.get(sample, "./.")))
        for index in sorted(carriers)
    }


# --- Small variants -----------------------------------------------------------------------------------


def _small_variant_limits() -> SmallVariantQueryFilters:
    return SmallVariantQueryFilters(
        page=1,
        page_size=1,
        expanded_carrier_screening=True,
        impact=list(CARRIER_IMPACTS),
        max_gnomad_af=CARRIER_MAX_AF,
        max_gnomad_popmax_af=CARRIER_MAX_AF,
        clinvar_pathogenic_override=True,
        exclude_clinvar=list(CARRIER_EXCLUDED_CLINVAR),
        max_callset_families=CARRIER_MAX_CALLSET_FAMILIES,
    )


async def small_variant_findings(
    session: AsyncSession, context: FamilyMetadataContext, partners: Partners, panel: PanelFilterConstraints
) -> SmallVariantFindings:
    limits = _small_variant_limits()
    clinvar = await clinvar_coga_read(session, context.assembly_name)
    limits.clinvar_coga_release = clinvar.release
    limits.uncounted_families = await uncounted_families(session)
    most = _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS
    records = await _fetch_small_variant_rows(context, limits, limit=most + 1, panel_constraints=panel)
    cut_short = len(records) > most
    reviews = await _variant_reviews(session, context, "small_variant_reviews")
    classed = sorted(variant_id for variant_id, review in reviews.items() if review.pathogenic)
    if classed:
        records += await _fetch_small_variant_rows(
            context, SmallVariantQueryFilters(page=1, page_size=1), include_variant_ids=classed
        )
    values = await clinvar_coga_by_variant(clinvar, records)
    findings: dict[str, CoupleFinding] = {}
    for record in records:
        keys = _in_capitals(_gene_match_keys(record))
        if not keys or is_mitochondrial_chromosome(record.chr):
            continue
        carried = carried_variant(record, keys, partners, context.assembly_name)
        classification = clinvar_classification(values.get(record.variant_id))
        weight, basis, set_aside = _weighed(
            reviews.get(record.variant_id),
            unreviewed=(
                "known" if clinvar_strictly_pathogenic([classification]) else "uncertain",
                f"ClinVar {classification.replace('_', ' ')}" if classification else "not classified",
            ),
        )
        same = findings.get(record.variant_id)
        # A variant has a record per callset: one finding, of the partners any of them gives a call.
        findings[record.variant_id] = CoupleFinding(
            kind="small_variant",
            key=record.variant_id,
            name=_small_name(record),
            weight=weight,
            basis=basis,
            gene_names=keys,
            carriers={**_genotypes(record, partners, carried.carriers), **(same.carriers if same else {})},
            x_linked=carried.x_linked,
            set_aside=set_aside,
            locus=f"{record.chr}:{record.start}-{record.end}",
        )
    return SmallVariantFindings(
        findings=[finding for finding in findings.values() if finding.carriers], cut_short=cut_short
    )


# --- Structural variants ---------------------------------------------------------------------------------


def _sv_finding(
    sv: SecondHitSv,
    gene: str,
    place: Locus | None,
    reviews: Mapping[str, _VariantReview],
    partners: Partners,
    assembly_name: str | None,
) -> CoupleFinding | None:
    """``sv`` as a finding of ``gene``, which lies at ``place`` (None: not known by its symbol). None for one
    that does not damage it, or is more common than a couple's SV may be, unless the analysis classes it 4
    or 5."""
    record = sv.record
    if is_mitochondrial_chromosome(record.chr):
        return None
    # A review names the SV by the place of the row it was made on, which may be the other partner's.
    names = [record.variant_id, *sorted(call.variant_id for call in record.relative_calls)]
    review = next((reviews[name] for name in names if name in reviews), None)
    if (not sv.damages_gene or COUPLE.too_frequent(sv.population_af) and sv.not_counted) and not (
        review and review.pathogenic
    ):
        return None
    weight, basis, set_aside = _weighed(review, unreviewed=("uncertain", "not classified"))
    if sv.not_counted is not None:
        weight = "uncertain" if weight == "known" else "not_counted"
        basis = f"{basis}; not counted: {sv.not_counted}"
    keys = (("gene", gene),)
    carried = carried_variant(record, keys, partners, assembly_name)
    if not carried.carriers:
        return None
    return CoupleFinding(
        kind="structural_variant",
        key=record.variant_id,
        name=structural_variant_name(record.sv_type, record.chr, record.start, record.end, []),
        weight=weight,
        basis=basis,
        gene_names=keys,
        carriers=_genotypes(record, partners, carried.carriers),
        x_linked=(
            carried.x_linked if place is None else hemizygous_chromosome(assembly_name, place.chrom, place.start) == "X"
        ),
        set_aside=set_aside,
        locus=f"{record.chr}:{record.start}-{record.end}",
        other_families=sv.other_families,
    )


async def structural_variant_findings(
    session: AsyncSession, context: FamilyMetadataContext, partners: Partners, genes: Collection[str]
) -> list[CoupleFinding]:
    """The SVs of ``genes`` (symbols in capitals), and an SV the analysis classes 4 or 5 that hits none of
    them, in the genes it lies in (never the caller's list, which may name none, or its neighbours). Raises
    ``SvGenesUnknown`` where the assembly holds no transcripts."""
    reviews = await _variant_reviews(session, context, "structural_variant_reviews")
    classed = sorted(variant_id for variant_id, review in reviews.items() if review.pathogenic)
    records = (
        await _fetch_structural_variant_rows(
            context, StructuralVariantQueryFilters(page=1, page_size=1), include_variant_ids=classed
        )
        if classed
        else []
    )
    locations = await fetch_sv_gene_locations(session, assembly_id=context.assembly_id, records=records)
    elsewhere = {overlap.gene.upper() for location in locations.values() for overlap in location.genes}
    asked = set(genes)
    found = await read_second_hit_svs(
        session, context, use=COUPLE, carriers=partners, genes=sorted(asked | elsewhere)
    )
    places = await fetch_gene_places(session, assembly_id=context.assembly_id, symbols=found.keys())
    findings = [
        finding
        for gene, svs in found.items()
        for sv in svs
        if (finding := _sv_finding(sv, gene, places.get(gene), reviews, partners, context.assembly_name)) is not None
    ]
    in_asked = {finding.key for finding in findings if finding.gene_names[0][1] in asked}
    return [
        finding for finding in findings if finding.gene_names[0][1] in asked or finding.key not in in_asked
    ]


# --- Paraphase and repeats ------------------------------------------------------------------------------


def _with_family_review(
    finding: CoupleFinding, review: FindingReviewOut | None, labels: Mapping[str, str]
) -> CoupleFinding:
    """``finding`` with the family's review of its locus or region."""
    if review is None:
        return finding
    if _EXCLUDED_TAG in review.tags:
        return replace(finding, weight="not_counted", basis=f"{finding.basis}; excluded in the review", set_aside=True)
    if review.classification is None:
        return finding
    basis = f"{finding.basis}; reviewed as {labels[review.classification]}"
    if review.classification == "normal":
        return replace(finding, weight="not_counted", basis=basis, set_aside=True)
    return replace(finding, basis=basis)


# Paraphase's status of a region as a finding, the worst first.
_PARAPHASE_WEIGHTS: Mapping[str, CoupleFindingWeight] = {
    "pathogenic": "known",
    "carrier": "known",
    "review": "uncertain",
}


def paraphase_couple_regions() -> dict[str, dict[str, Any]]:
    """The regions of the catalogue a couple is read on, by their ID."""
    return {region["region_id"]: region for region in load_paraphase_medical_regions() if region["couple"]}


def _region_genes(region: Mapping[str, Any]) -> GeneMatchKeys:
    return tuple(("gene", gene.upper()) for gene in region["couple"]["genes"])


def paraphase_couple_genes() -> list[GeneMatchKeys]:
    """The genes of each region a couple is read on: several where one region reads their copies together."""
    return [_region_genes(region) for region in paraphase_couple_regions().values()]


def _copies(result: ParaphaseSampleResultOut, region: Mapping[str, Any]) -> float | None:
    """The copy number the region's status is read from; None where it is read from no single one."""
    field = (region["status_rule"] or {}).get("field")
    return next((metric.value for metric in result.copy_number_metrics if metric.key == field), None)


def paraphase_findings(table: FamilyParaphaseTableOut, partners: Partners) -> list[CoupleFinding]:
    regions = paraphase_couple_regions()
    without_answer = {locus.locus_id: locus.no_call for locus in (table.unanswered.loci if table.unanswered else [])}
    findings: list[CoupleFinding] = []
    for entry in table.genes:
        region = regions.get(entry.region_info.region_id) if entry.region_info else None
        if region is None:
            continue
        for index, samples in enumerate(partners):
            results = [
                entry.samples[sample]
                for sample in samples
                if sample in entry.samples and sample not in without_answer.get(region["region_id"], ())
            ]
            status, result = next(
                ((status, result) for status in _PARAPHASE_WEIGHTS for result in results if result.clinical_status == status),
                (None, None),
            )
            if status is None or result is None:
                continue
            copies = _copies(result, region)
            most = region["couple"].get("one_partner_copies_at_most")
            genes = "/".join(region["couple"]["genes"])
            findings.append(
                _with_family_review(
                    CoupleFinding(
                        kind="paraphase",
                        key=entry.gene_symbol,
                        name=genes if copies is None else f"{genes}: {copies:g} cop{'y' if copies == 1 else 'ies'}",
                        weight=_PARAPHASE_WEIGHTS[status],
                        basis=f"Paraphase: {status}",
                        gene_names=_region_genes(region),
                        carriers={index: None},
                        x_linked=sex_chromosome(region["chromosome"]) == "X",
                        minor=most is not None and copies is not None and copies > most,
                    ),
                    entry.review,
                    PARAPHASE_CLASSIFICATION_LABELS,
                )
            )
    return findings


def read_for_a_couple(inheritance: str | None) -> bool:
    """Whether a repeat locus counts for a couple: STRchive lists it as recessive or X-linked, and as
    nothing else."""
    modes = [mode.strip().upper() for mode in (inheritance or "").split(",")]
    return all(mode == "AR" or mode.startswith("X") for mode in modes)


def _repeat_reading(
    row: RepeatExpansionRowOut, call: RepeatExpansionSampleCallOut
) -> tuple[CoupleFindingWeight, str] | None:
    """What a call's alleles say; None for a call without a disease allele or a doubt."""
    statuses = {allele.status for allele in call.alleles}
    for status in _DISEASE_ALLELES:
        if status in statuses:
            return "known", _REPEAT_STATUS_WORDS[status]
    for status, first in (("premutation", row.premutation_min), ("pathogenic", row.pathogenic_min)):
        if first is not None and any(
            allele.repeat_count is not None and 0 < first - allele.repeat_count <= COUNT_UNIT_MARGIN
            for allele in call.alleles
        ):
            return "uncertain", f"within {COUNT_UNIT_MARGIN} repeats of a {_REPEAT_STATUS_WORDS[status]}"
    return ("uncertain", "to review") if call.status == "review" else None


def _repeat_finding(
    row: RepeatExpansionRowOut, index: int, calls: Sequence[RepeatExpansionSampleCallOut], *, x_linked: bool, weak: bool
) -> CoupleFinding | None:
    readings = [(reading, call) for call in calls if (reading := _repeat_reading(row, call)) is not None]
    if not readings:
        return None
    # Of a partner sampled twice, the call that says most.
    (weight, words), call = min(readings, key=lambda entry: entry[0][0] != "known")
    if weak:
        # At a locus not known to cause its disease only a disease allele is worth a look.
        if weight != "known":
            return None
        weight, words = "uncertain", f"{words}; weak evidence for the locus"
    counts = " / ".join("?" if allele.repeat_count is None else str(allele.repeat_count) for allele in call.alleles)
    if x_linked and call.sex == "male":
        words = f"{words}, in a man"
    return CoupleFinding(
        kind="repeat",
        key=row.locus_id,
        name=f"{row.gene}: {counts} repeats",
        weight=weight,
        basis=words,
        gene_names=(("gene", row.gene.upper()),),
        carriers={index: None},
        x_linked=x_linked,
    )


def repeat_findings(
    table: FamilyRepeatExpansionTableOut,
    catalogue: Iterable[CatalogueLocus],
    partners: Partners,
    assembly_name: str | None,
) -> list[CoupleFinding]:
    weak = {locus.locus_id for locus in catalogue if locus.weak_evidence}
    findings: list[CoupleFinding] = []
    for row in table.loci:
        if not read_for_a_couple(row.inheritance):
            continue
        x_linked = hemizygous_chromosome(assembly_name, row.chr, row.start) == "X"
        for index, samples in enumerate(partners):
            finding = _repeat_finding(
                row,
                index,
                [row.calls[sample] for sample in samples if sample in row.calls],
                x_linked=x_linked,
                weak=row.strchive_id in weak,
            )
            if finding is not None:
                findings.append(_with_family_review(finding, row.review, REPEAT_CLASSIFICATION_LABELS))
    return findings
