"""Monogenic NIPT result dataclasses, pure view selectors, recessive pairing, and diagnostic-candidate filtering."""

from __future__ import annotations

from dataclasses import astuple, dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Callable, Collection, Iterable, Iterator, Mapping, Sequence

from ..schemas import ClinvarCogaOut, FamilyIndicationOut, GeneNameNoteOut
from .clickhouse_family_cfdna import CfdnaRecurrence, CfdnaRecurrenceRules
from .clickhouse_variant_records import SmallVariantRecord
from .data_scope import normalize_chromosome
from .family_analysis_types import pregnancy_of
from .family_metadata_context import FamilyMetadataContext
from .family_package_records import suffixed_source
from .nipt import MONOGENIC_NIPT_ANALYSIS_TYPE, NiptTrio
from .nipt_analysis import (
    FATHER_X_HET_FLAG,
    MATERNAL_ALLELE_VAF_BOUNDARY,
    PATERNAL_X_IN_SON_FLAG,
    PLASMA_CALL_OVERLAPS,
    FetalFractionEstimate,
    NiptAnalysisResult,
    NiptClassification,
    NiptQualityThresholds,
    NiptSiteObservation,
    classify_site,
    run_nipt_analysis,
    trusted_father_state,
)
from .nipt_analysis_cache import NiptAnalysisInputs, NiptAnalysisKey
from .nipt_coverage import NiptCoverageSummary, TargetRegion
from .nipt_diagnostic_filters import (
    DiagnosticAnnotation,
    NiptDiagnosticCriteria,
    clinvar_override,
    clinvar_strictly_pathogenic,
    dominant_failures,
    is_repeat_context_indel,
    recessive_failures,
)
from .nipt_observations import (
    ARTIFACT_LIST_PROTECTED_FLAG,
    NiptCandidateConfidence,
    NiptCounterparts,
    NiptNotClassifiedReason,
    NiptProtection,
    build_nipt_observations,
    clinvar_read,
    nipt_counterparts,
    triage_annotation,
)
from .nipt_qc_gate import NiptGateBound, fetal_read_depth
from .nipt_target_coverage import (
    TARGET_COVERAGE_SOURCE,
    SexChromosomeCoverage,
    TargetCoverageRow,
    TargetCoverageSummary,
    TargetDepthLookup,
    sex_chromosome_coverage,
    summarize_target_coverage,
)
from .nipt_triage import (
    DeNovoTriage,
    RecessiveCandidate,
    RecessiveGeneRisk,
    is_de_novo_candidate,
    mother_carries,
    recessive_gene_risks,
    recessive_listing_order,
    recessive_mode,
    repeat_units,
)
from .small_variant_gene_keys import _gene_match_keys, _joined_genes, _primary_gene_keys

if TYPE_CHECKING:
    from ..schemas import VariantOut

# The inheritance views of the variant list (the "Inheritance" control of the NIPT page).
DE_NOVO = "de_novo"
PATERNAL_INHERITED = "paternal_dominant"
MATERNAL_INHERITED = "maternal_dominant"
RECESSIVE_AT_RISK = "recessive_at_risk"
_INHERITANCE_VIEWS = (DE_NOVO, PATERNAL_INHERITED, MATERNAL_INHERITED, RECESSIVE_AT_RISK)
# The views that read only the mother's alleles (``mother_carries``) or the parents' alleles:
# their variant load keeps only the rows such an allele can be read from (``CarrierCallRows``).
# The plasma's low-level calls, most of a cfDNA callset, would otherwise fill the load's limit
# before the rest of the genome.
_CARRIER_ROW_VIEWS = frozenset({MATERNAL_INHERITED, RECESSIVE_AT_RISK})
# The de novo labels each minimum priority keeps.
_DE_NOVO_PRIORITY_LABELS: dict[str, frozenset[str]] = {
    "high": frozenset({"high"}),
    "medium": frozenset({"high", "medium"}),
    "low": frozenset({"high", "medium", "low"}),
}


REPEAT_CONTEXT_FLAG = "repeat_context"
CLINVAR_PATHOGENIC_FLAG = "clinvar_pathogenic"


# Why a reported variant, or one the variant list's review-tag filter selects, has no NIPT
# classification.
NOT_IN_DATA: NiptNotClassifiedReason = "not_in_data"
ON_ARTIFACT_LIST: NiptNotClassifiedReason = "artifact_list"
NO_PLASMA_CALL: NiptNotClassifiedReason = "no_plasma_call"
# The de novo triage's positions inside the family's fetal window.
_FETAL_WINDOWS = frozenset({"strict", "loose"})


@dataclass(slots=True)
class NiptRecurrence:
    """How a variant's allele recurs in the family's assay: in its other cfDNA samples and
    other families' fathers (``count_cfdna_recurrence``), and whether this family's plasma shows
    it (``plasma_calls``, its call read as the other plasmas' are) and its father carries it
    (``father_carries``), which the cohort count of an unannotated allele includes
    (``nipt_diagnostic_filters.cohort_count``). ``other_samples`` is how many of the other cfDNA
    samples have a call on the assembly, and ``protection`` why the recurrence filter keeps the
    variant whatever its count (``artifact_protection``: ``clinvar`` or ``common``)."""

    other_samples: int
    counts: CfdnaRecurrence
    protection: NiptProtection | None
    plasma_calls: bool
    father_carries: bool


@dataclass(slots=True)
class NiptClassifiedVariant:
    """A family variant record paired with its NIPT classification.

    ``variant_out`` is the full small-variant serialization (with review/cohort
    hydrated), attached for the page slice so the variant list carries the same
    payload as the small-variant view."""

    record: SmallVariantRecord
    classification: NiptClassification
    # The value of its ALT in CoGA's ClinVar release, which the NIPT readers read where the
    # release holds it (``clinvar_read``); None where none is.
    clinvar_coga: ClinvarCogaOut | None
    variant_out: "VariantOut | None" = None
    site: NiptSiteObservation | None = None
    de_novo: DeNovoTriage | None = None
    recurrence: NiptRecurrence | None = None


@dataclass(slots=True)
class NiptVariantsResult:
    fetal_fraction: FetalFractionEstimate
    total: int
    variants: list[NiptClassifiedVariant]
    # The samples the analysis read as the plasma and the father, and the fetus's placeholder
    # (no data): the list shows each sample's reads by its part in the analysis.
    trio: NiptTrio
    # True when more variants matched the scope than the list classifies
    # (count_limit): the total is then a lower bound, and the list stops part-way
    # through the genome.
    total_is_estimated: bool = False
    count_limit: int | None = None
    # The recessive view's results are its genes, each with its carrier variants (``variants``
    # holds none): ``total`` counts the genes, ``gene_total`` and ``variant_total`` the genes
    # and their variants on every page (None in the other views).
    recessive_genes: list[NiptRecessiveGene] = field(default_factory=list)
    gene_total: int | None = None
    variant_total: int | None = None
    # The variants the review-tag filter selects that the analysis does not classify, so
    # that no list shows them, whatever the other filters, and why (variant id -> reason,
    # as the signed record names a reported one); empty without a review-tag filter.
    not_classified: dict[str, NiptNotClassifiedReason] = field(default_factory=dict)
    # The ClinVar release CoGA loaded that the analysis read, which the listed variants' ClinVar
    # is from. None where the search ends before its variants are read (a review-tag filter or a
    # gene panel that selects none).
    clinvar_coga_release: date | None = None
    # What the search read the typed gene names as (``gene_names``).
    gene_name_notes: list[GeneNameNoteOut] = field(default_factory=list)


@dataclass(slots=True)
class NiptFamilySummary:
    """The NIPT summary: the analysis, the QC gate's bound, and the plasma's coverage QC and
    sex profile from its per-target coverage (None without one)."""

    analysis: NiptAnalysisResult
    # The trio of the pregnancy the analysis is of: its monogenic NIPT, samples and fetuses.
    trio: NiptTrio
    # The bound of the QC gate on the expected fetal reads (nipt_qc_gate): QA's or provisional.
    gate_bound: NiptGateBound
    target_coverage: TargetCoverageSummary | None = None
    sex_chromosomes: SexChromosomeCoverage | None = None


@dataclass(slots=True)
class NiptArtifactCounts:
    """What the assay's recurrent-artifact list did to one family's analysis: the alleles it
    lists, the family's alleles among them, those removed from the analysis and those the
    family's annotation kept in, by reason (``clinvar``, ``common``)."""

    listed: int
    in_family: int
    removed: int
    protected: dict[str, int]


@dataclass(slots=True)
class NiptRecessiveGene:
    """A gene of the recessive view (``_recessive_view``): the fetal status and its
    probabilities (``RecessiveGeneRisk``), the card gene's id, and the gene's carrier variants
    in genomic order."""

    risk: RecessiveGeneRisk
    gene_id: str | None
    variants: list[NiptClassifiedVariant]


@dataclass(slots=True)
class NiptDiagnosticCandidate:
    """A variant the locked criteria leave for further investigation in a view: its
    classification, what the criteria read of it, its confidence (``low`` for a de novo indel
    in a repeat) and its flags (``repeat_context``, ``clinvar_pathogenic``)."""

    item: NiptClassifiedVariant
    annotation: DiagnosticAnnotation
    confidence: NiptCandidateConfidence = "standard"
    flags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class NiptDiagnosticCandidates:
    """The diagnostic candidates of each view, by the locked criteria: de novo, paternal and
    maternal alleles the fetus inherited, and the recessive genes with their qualifying alleles.
    ``capped``: the scope held more rows the criteria can keep (``nipt_diagnostic_bound``) than
    the analysis classifies at once."""

    criteria: NiptDiagnosticCriteria
    de_novo: list[NiptDiagnosticCandidate]
    paternal: list[NiptDiagnosticCandidate]
    maternal: list[NiptDiagnosticCandidate]
    recessive_variants: list[NiptDiagnosticCandidate]
    recessive_genes: list[RecessiveGeneRisk]
    capped: bool = False

    def all_items(self) -> list[NiptClassifiedVariant]:
        seen: dict[str, NiptClassifiedVariant] = {}
        for candidate in [*self.de_novo, *self.paternal, *self.maternal, *self.recessive_variants]:
            seen.setdefault(candidate.item.record.variant_id, candidate.item)
        return list(seen.values())


@dataclass(slots=True)
class NiptDiagnosticCandidatesResult:
    """The diagnostic candidates of a NIPT report's scope, with the trio and the fetal fraction
    they were read against."""

    candidates: NiptDiagnosticCandidates
    trio: NiptTrio
    fetal_fraction: FetalFractionEstimate
    gene_name_notes: list[GeneNameNoteOut]


@dataclass(slots=True)
class NiptFamilyRecord:
    """What the signed analysis record freezes of a family's NIPT analysis
    (``signed_record_nipt``): the summary the NIPT page shows, the artifact list it ran
    with, and each reported variant as the NIPT variant list classifies it."""

    summary: NiptFamilySummary
    # The assay's artifact list (each allele id with its recurrence on the list), what it
    # removed from the family's analysis, and what stayed in (variant id -> reason: the
    # family's own annotation, or its father carrying the allele).
    listed_artifacts: dict[str, int]
    removed_artifacts: set[str]
    protected_artifacts: dict[str, str]
    # Each reported variant the analysis classifies, with its de novo triage when it is a
    # candidate in the fetal window (the ones the de novo view leaves out as recurrent too).
    variants: list[NiptClassifiedVariant]
    # Each reported variant it does not classify, and why: not_in_data, artifact_list or
    # no_plasma_call.
    unclassified: dict[str, NiptNotClassifiedReason]
    # The recessive fetal risk of the genes the reported variants make both parents carriers
    # in, as the recessive view computes it over them.
    recessive_genes: list[RecessiveGeneRisk]
    # The plasma's per-target coverage table ([] without one): the record reads the coverage
    # of the diagnostic panel's targets from it.
    plasma_targets: list[TargetCoverageRow] = field(default_factory=list)
    # The locked diagnostic candidates of the analysis's diagnostic panel (every variant
    # without one), as the NIPT report lists them (REQ-NIPT-020).
    diagnostic_candidates: NiptDiagnosticCandidates | None = None


@dataclass(slots=True)
class NiptCoverageResult:
    """The coverage QC: the target table's when the plasma has one (``targets``), else the
    coverage track's over the gene or panel spans (``regions``), with a note for each of the
    plasma's coverage tracks not read as depth (``notes``), and what the typed gene names were read
    as (``gene_name_notes``)."""

    regions: NiptCoverageSummary
    targets: TargetCoverageSummary | None = None
    notes: list[str] = field(default_factory=list)
    gene_name_notes: list[GeneNameNoteOut] = field(default_factory=list)


@dataclass(slots=True)
class NiptGeneTargets:
    """Every capture target of one gene in the plasma's target table, in genomic order."""

    gene: str
    critical_mean_depth: float
    rows: list[TargetCoverageRow]


def nipt_coverage_source(trio: NiptTrio) -> str:
    """The source the per-target coverage tables of the trio's pregnancy are stored under: the
    pregnancy's own (``family_package_records.suffixed_source``), so a father sampled for each
    pregnancy is read with the table its pregnancy's package gave."""
    return suffixed_source(TARGET_COVERAGE_SOURCE, pregnancy_of(trio.analysis))


def nipt_analysis_key(trio: NiptTrio) -> str:
    """The key the trio's analysis is stored and audited under: its pregnancy's key, or the
    analysis type for a family that names no pregnancy (one made in the Family Builder)."""
    return trio.analysis or MONOGENIC_NIPT_ANALYSIS_TYPE


def indication_target_regions(indications: Sequence[FamilyIndicationOut]) -> list[TargetRegion]:
    """The regions of interest of the family's indications that resolved, in order: the coverage
    check's target regions when no gene or panel is given, each labelled as the NIPT page labels
    it (the region's label, else its query)."""
    return [
        TargetRegion(label=roi.label, chrom=normalize_chromosome(roi.chr), start=roi.start, end=roi.end)
        for roi in (indication.roi for indication in indications)
        if roi is not None
    ]


def _family_sites(
    records: Sequence[SmallVariantRecord],
    trio: NiptTrio,
    qc: NiptQualityThresholds,
    *,
    plasma_targets: list[TargetCoverageRow],
    father_targets: list[TargetCoverageRow],
    counterparts: NiptCounterparts,
) -> Iterator[NiptSiteObservation]:
    return build_nipt_observations(
        records,
        father_sample_id=trio.father_sample_id,
        cfdna_sample_id=trio.cfdna_sample_id,
        qc=qc,
        plasma_depth=TargetDepthLookup(plasma_targets) if plasma_targets else None,
        father_depth=TargetDepthLookup(father_targets) if father_targets else None,
        counterparts=counterparts,
    )


def _analysis_key(
    context: FamilyMetadataContext, trio: NiptTrio, assay_key: str, qc: NiptQualityThresholds
) -> NiptAnalysisKey:
    return NiptAnalysisKey(
        family_uuid=context.family_uuid,
        assembly_name=context.assembly_name,
        project_ids=tuple(sorted(context.project_ids)),
        analysis=trio.analysis,
        father_sample_id=trio.father_sample_id,
        cfdna_sample_id=trio.cfdna_sample_id,
        fetus_sample_ids=tuple(trio.fetus_sample_ids),
        assay_key=assay_key,
        thresholds=astuple(qc),
    )


def _summarize_family(
    analysis: NiptAnalysisResult, trio: NiptTrio, inputs: NiptAnalysisInputs
) -> NiptFamilySummary:
    """The summary of the family's analysis, the NIPT page's and the signed record's. The
    coverage QC counts the targets too thin for the QC gate's fetal reads at the estimated
    fetal fraction."""
    plasma_targets = inputs.plasma_targets
    target_coverage = (
        summarize_target_coverage(
            plasma_targets,
            fetal_read_depth=fetal_read_depth(analysis.fetal_fraction.ff_computed, inputs.gate_bound),
        )
        if plasma_targets
        else None
    )
    return NiptFamilySummary(
        analysis=analysis,
        trio=trio,
        gate_bound=inputs.gate_bound,
        target_coverage=target_coverage,
        sex_chromosomes=sex_chromosome_coverage(plasma_targets) if plasma_targets else None,
    )


def _analyse_family_sites(
    records: Sequence[SmallVariantRecord],
    trio: NiptTrio,
    qc: NiptQualityThresholds,
    inputs: NiptAnalysisInputs,
    artifact_lookup: Callable[[str], bool],
    *,
    counterparts: NiptCounterparts | None = None,
) -> tuple[NiptCounterparts, NiptAnalysisResult]:
    """What the family's records give each other's observations, and the analysis of their
    observations, read one at a time."""
    counterparts = counterparts or nipt_counterparts(
        records, father_sample_id=trio.father_sample_id, cfdna_sample_id=trio.cfdna_sample_id
    )
    plasma_targets = inputs.plasma_targets
    return counterparts, run_nipt_analysis(
        _family_sites(
            records,
            trio,
            qc,
            plasma_targets=plasma_targets,
            father_targets=inputs.father_targets,
            counterparts=counterparts,
        ),
        qc,
        artifact_lookup=artifact_lookup,
        # The plasma's sex-chromosome profile: with the father's X alleles it reads the fetal
        # sex chrX is classified with.
        chry_profile=sex_chromosome_coverage(plasma_targets).profile if plasma_targets else None,
        fetuses=len(trio.fetus_sample_ids),
    )


def _classify_candidates(
    records: list[SmallVariantRecord],
    trio: NiptTrio,
    ff_estimate: FetalFractionEstimate,
    qc: NiptQualityThresholds,
    min_confidence: float | None,
    *,
    removed: Collection[str],
    protected: Collection[str],
    plasma_targets: list[TargetCoverageRow],
    father_targets: list[TargetCoverageRow],
    counterparts: NiptCounterparts,
    clinvar_coga: Mapping[str, ClinvarCogaOut | None],
    fetal_sex: str | None = None,
) -> list[NiptClassifiedVariant]:
    """``records`` classified, but for the listed artefacts the family's analysis ``removed``;
    those it ``protected`` are flagged (``family_artifact_ids``). The analysis decides once,
    over the family's every record, so every list shows what it keeps."""
    # The filtered records are observed with the family's every record's ``counterparts``:
    # the other representation of an allele, or a split record's sibling, need not pass the
    # filter.
    observations = {
        observation.variant_id: observation
        for observation in _family_sites(
            records,
            trio,
            qc,
            plasma_targets=plasma_targets,
            father_targets=father_targets,
            counterparts=counterparts,
        )
    }
    classified: list[NiptClassifiedVariant] = []
    for record in records:
        observation = observations.get(record.variant_id)
        if record.variant_id in removed or observation is None:
            continue
        classification = classify_site(observation, ff_estimate, qc, fetal_sex=fetal_sex)
        if record.variant_id in protected:
            # Listed, but the family's annotation or father says it is no artefact.
            classification.flags.append(ARTIFACT_LIST_PROTECTED_FLAG)
        if min_confidence is not None and (
            classification.category is None or classification.confidence < min_confidence
        ):
            continue
        classified.append(
            NiptClassifiedVariant(
                record=record,
                classification=classification,
                clinvar_coga=clinvar_coga.get(record.variant_id),
                site=observation,
            )
        )
    return classified


def _trusted_father(item: NiptClassifiedVariant, qc: NiptQualityThresholds) -> str:
    return trusted_father_state(item.site, qc) if item.site is not None else "missing"


def _pairing_father_state(item: NiptClassifiedVariant, qc: NiptQualityThresholds) -> str:
    """The father's genotype as the recessive pairing reads it: his trusted state, a het call of
    a man's X (an artefact, ``classify_site``) read as no call."""
    return "missing" if FATHER_X_HET_FLAG in item.classification.flags else _trusted_father(item, qc)


def _plasma_carries(site: NiptSiteObservation | None, rules: CfdnaRecurrenceRules) -> bool:
    """Whether the family's own plasma shows the allele, its call read as the recurrence count
    reads another plasma's (``clickhouse_family_cfdna._cfdna_sample_calls``): at least
    ``rules.min_alt_reads`` alt reads and ``rules.min_alt_fraction`` of its reads, or, without
    allele depths, a call."""
    if site is None or not site.cf_present or site.cf_depth_estimated:
        return False
    if site.cf_alt_reads is None or not site.cf_dp:
        return True
    return site.cf_alt_reads >= rules.min_alt_reads and site.cf_alt_reads >= rules.min_alt_fraction * site.cf_dp


def _is_paternal_allele(item: NiptClassifiedVariant, qc: NiptQualityThresholds) -> bool:
    """The father carries the allele and the mother does not (the fetal band, or no plasma
    call): what a paternal-dominant variant looks like in the plasma."""
    if _trusted_father(item, qc) not in ("het", "hom_alt") or item.site is None:
        return False
    site = item.site
    if site.cf_depth_estimated or not site.cf_present:
        return True
    vaf = site.cf_vaf if site.cf_vaf is not None else 0.0
    return vaf <= MATERNAL_ALLELE_VAF_BOUNDARY


def _paternal_view(
    classified: list[NiptClassifiedVariant], qc: NiptQualityThresholds, *, include_not_inherited: bool
) -> list[NiptClassifiedVariant]:
    """The paternal alleles, with whether the fetus inherited each: by default only those it
    did (transmission probability 0.5 or more), and those the plasma calls in part in
    another representation, where whether it did is uncertain."""
    kept: list[NiptClassifiedVariant] = []
    for item in classified:
        if not _is_paternal_allele(item, qc):
            continue
        probability = item.classification.paternal_transmission_probability
        uncertain = item.site is not None and item.site.representation == PLASMA_CALL_OVERLAPS
        if include_not_inherited or uncertain or (probability is not None and probability >= 0.5):
            kept.append(item)
    return kept


def _maternal_view(
    classified: list[NiptClassifiedVariant], *, include_not_inherited: bool
) -> list[NiptClassifiedVariant]:
    """The mother's alleles (categories 2-6 on a plasma call of 25% or more, ``mother_carries``),
    with whether the fetus inherited each: by default only those it did (probability 0.5 or
    more)."""
    kept: list[NiptClassifiedVariant] = []
    for item in classified:
        classification = item.classification
        if not mother_carries(classification):
            continue
        probability = classification.maternal_allele_probability
        if include_not_inherited or (probability is not None and probability >= 0.5):
            kept.append(item)
    return kept


def _technically_retained(item: NiptClassifiedVariant) -> bool:
    """The R validation's technical filter: the site's plasma call passes the cfDNA quality
    filter inside a capture target. A father's allele the plasma does not call has no call to
    fail; whether the fetus inherited it is the classification's."""
    if item.classification.quality_failures:
        return False
    return item.site is None or item.site.in_target is not False



def _recessive_view(
    classified: list[NiptClassifiedVariant],
    qc: NiptQualityThresholds,
    *,
    technical: bool = False,
    not_paternal: Collection[str] = frozenset(),
) -> list[NiptRecessiveGene]:
    """The genes in which both parents carry an allele, and on chrX outside the
    pseudo-autosomal regions those in which a son's mother carries one, one parent of a
    daughter, or either parent of a fetus whose sex is not known, each with the fetal status
    and its probabilities (``nipt_triage.recessive_gene_risks``) and its carrier variants, in
    the order of ``nipt_triage.recessive_listing_order``.

    A variant is read in its card's gene, as the expanded carrier screen reads it: the gene id
    and symbol of its primary annotation (``_gene_match_keys``), the variants that share either
    one gene (``_joined_genes``). Another gene its annotation names (one it lies up- or
    downstream of) pairs nothing, and a variant without a gene is in none.

    A variant marks the mother a carrier when her inferred genotype is het or hom (categories
    2-6) on a plasma call of 25% or more (``nipt_triage.mother_carries``), and the father when
    his genotype is het or hom-alt (a homozygous or hemizygous parent always passes the
    allele). Run the gene, consequence and frequency filters first so the carriers are
    plausibly causal. ``technical`` applies the technical filter (``_technically_retained``),
    as the locked diagnostic candidates do. An allele of ``not_paternal`` (by variant id) does
    not count as the father's: one the cohort count of a father's allele reads as an
    unannotated common allele (``nipt_diagnostic_filters.is_cohort_common``, the father's side).
    """
    keyed = [(item, keys) for item in classified if (keys := _gene_match_keys(item.record))]
    genes: dict[tuple[str, str], list[NiptClassifiedVariant]] = {}
    for (item, _keys), gene in zip(keyed, _joined_genes([keys for _item, keys in keyed]), strict=True):
        genes.setdefault(gene, []).append(item)
    recessive: list[NiptRecessiveGene] = []
    for items in genes.values():
        symbols = [_primary_gene_keys(item.record) for item in items]
        gene_id = next((gene_id for _symbol, gene_id in symbols if gene_id), None)
        name = next((symbol for symbol, _gene_id in symbols if symbol), None) or gene_id
        assert name is not None  # _gene_match_keys keys a variant by its symbol or its gene id
        candidates = [
            RecessiveCandidate(
                variant_id=item.record.variant_id,
                father_state=_pairing_father_state(item, qc),
                paternal_counted=item.record.variant_id not in not_paternal,
                classification=item.classification,
                mode=mode,
                variant_class=item.site.variant_class if item.site is not None else "SNV",
                has_population_af=triage_annotation(item.record, item.clinvar_coga).max_population_af is not None,
                plasma_call_retained=not technical or _technically_retained(item),
            )
            for item in items
            if (mode := recessive_mode(item.classification, item.record.chr)) is not None
        ]
        for risk in recessive_gene_risks(name, candidates):
            carried = {allele.variant_id for allele in [*risk.maternal, *risk.paternal]}
            variants = [item for item in items if item.record.variant_id in carried]
            recessive.append(NiptRecessiveGene(risk=risk, gene_id=gene_id, variants=variants))
    recessive.sort(key=lambda gene: recessive_listing_order(gene.risk))
    return recessive


def hidden_as_recurrent(item: NiptClassifiedVariant, max_unexplained: int) -> bool:
    """Whether the recurrence filter leaves ``item`` out: an unexplained low-VAF call in
    more than ``max_unexplained`` other cfDNA samples of the assay, and nothing protects it
    (``artifact_protection``: ClinVar calls it (likely) pathogenic, such as a de novo hotspot,
    or it is a common allele)."""
    recurrence = item.recurrence
    if recurrence is None:
        raise RuntimeError("NIPT variant was filtered on recurrence before its count")
    return recurrence.protection is None and recurrence.counts.unexplained_low_vaf > max_unexplained


def _de_novo_candidates(classified: Iterable[NiptClassifiedVariant]) -> list[NiptClassifiedVariant]:
    """The de novo candidates among ``classified`` (``is_de_novo_candidate``), whatever their
    triage."""
    return [
        item for item in classified if item.site is not None and is_de_novo_candidate(item.site, item.classification)
    ]


def _page_of[T](items: list[T], page: int, page_size: int | None) -> list[T]:
    """``items`` on ``page`` of ``page_size`` (every item without a page size)."""
    if page_size is None:
        return items
    offset = max(0, (page - 1) * page_size)
    return items[offset : offset + page_size]


def diagnostic_annotation(item: NiptClassifiedVariant) -> DiagnosticAnnotation:
    """What the locked criteria read of a classified variant: its annotation
    (``triage_annotation``), whether ClinVar strictly calls it pathogenic (in CoGA's release,
    ``clinvar_read``), and how it recurs in the assay: in how many other cfDNA samples it is
    called and other families' fathers carry it, and whether the family's own plasma shows it
    and its father carries it (its recurrence, counted first: ``_attach_recurrence``)."""
    base = triage_annotation(item.record, item.clinvar_coga)
    recurrence = item.recurrence
    assert recurrence is not None  # counted first (_attach_recurrence)
    return DiagnosticAnnotation(
        max_population_af=base.max_population_af,
        impact=base.impact,
        spliceai_max=base.spliceai_max,
        clinvar_pathogenic=clinvar_strictly_pathogenic(clinvar_read(item.clinvar_coga)),
        other_cfdna_carriers=recurrence.counts.carriers,
        other_fathers=recurrence.counts.fathers,
        plasma_calls=recurrence.plasma_calls,
        father_carries=recurrence.father_carries,
    )

def select_diagnostic_candidates(
    classified: list[NiptClassifiedVariant],
    triaged_de_novo: Sequence[NiptClassifiedVariant],
    qc: NiptQualityThresholds,
    *,
    criteria: NiptDiagnosticCriteria | None = None,
) -> NiptDiagnosticCandidates:
    """Apply the locked diagnostic criteria (REQ-NIPT-020) over pre-classified variants with
    attached recurrence and triaged de novo candidates."""
    criteria = criteria or NiptDiagnosticCriteria()
    annotations = {item.record.variant_id: diagnostic_annotation(item) for item in classified}

    def flags_of(annotation: DiagnosticAnnotation) -> list[str]:
        return [CLINVAR_PATHOGENIC_FLAG] if clinvar_override(annotation, criteria) else []

    de_novo: list[NiptDiagnosticCandidate] = []
    for item in triaged_de_novo:
        site = item.site
        annotation = annotations[item.record.variant_id]
        if item.de_novo is None or item.de_novo.window not in _FETAL_WINDOWS or site is None:
            continue
        if site.cf_vaf is not None and site.cf_vaf > MATERNAL_ALLELE_VAF_BOUNDARY:
            continue
        if annotation.other_cfdna_carriers > 0 and not clinvar_override(annotation, criteria):
            continue
        if dominant_failures(annotation, criteria):
            continue
        flags = flags_of(annotation)
        if is_repeat_context_indel(item.record.ref, item.record.alt, repeat_units(site), criteria):
            flags.insert(0, REPEAT_CONTEXT_FLAG)
        if PATERNAL_X_IN_SON_FLAG in item.classification.flags:
            flags.insert(0, PATERNAL_X_IN_SON_FLAG)
        low = REPEAT_CONTEXT_FLAG in flags or PATERNAL_X_IN_SON_FLAG in flags
        de_novo.append(
            NiptDiagnosticCandidate(
                item=item,
                annotation=annotation,
                confidence="low" if low else "standard",
                flags=flags,
            )
        )

    def dominant(items: list[NiptClassifiedVariant]) -> list[NiptDiagnosticCandidate]:
        kept = []
        for item in items:
            annotation = annotations[item.record.variant_id]
            if not dominant_failures(annotation, criteria):
                kept.append(NiptDiagnosticCandidate(item=item, annotation=annotation, flags=flags_of(annotation)))
        return kept

    retained = [item for item in classified if _technically_retained(item)]
    paternal = dominant(_paternal_view(retained, qc, include_not_inherited=False))
    maternal = dominant(_maternal_view(retained, include_not_inherited=True))
    qualifying = [item for item in classified if not recessive_failures(annotations[item.record.variant_id], criteria)]
    not_paternal = {
        item.record.variant_id
        for item in qualifying
        if recessive_failures(annotations[item.record.variant_id], criteria, "father")
    }
    recessive_genes = _recessive_view(qualifying, qc, technical=True, not_paternal=not_paternal)
    carried = {item.record.variant_id for gene in recessive_genes for item in gene.variants}
    carriers = [item for item in qualifying if item.record.variant_id in carried]
    genes = [gene.risk for gene in recessive_genes]
    recessive = [
        NiptDiagnosticCandidate(
            item=item,
            annotation=annotations[item.record.variant_id],
            flags=flags_of(annotations[item.record.variant_id]),
        )
        for item in carriers
    ]
    return NiptDiagnosticCandidates(
        criteria=criteria,
        de_novo=de_novo,
        paternal=paternal,
        maternal=maternal,
        recessive_variants=recessive,
        recessive_genes=genes,
    )

