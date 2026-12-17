"""Async NIPT family/trio loading, cached whole-family analysis, recurrence counting, and de novo triage."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Sequence

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from .access_control import CurrentUser
from .clickhouse_family_annotations import (
    _hydrate_small_variant_outs,
    _small_variant_outs,
    annotate_small_variant_records,
)
from .clickhouse_family_cfdna import (
    CfdnaRecurrence,
    CfdnaRecurrenceRules,
    count_cfdna_recurrence,
    count_other_cfdna_samples,
)
from .clickhouse_family_shared import _family_small_variant_data_version
from .clickhouse_family_small_reads import _fetch_small_variant_rows
from .clickhouse_interval_tracks import fetch_interval_track_rows
from .clickhouse_variant_records import SmallVariantRecord
from .clinvar_coga import ClinvarCogaRead, attach_clinvar_coga, clinvar_coga_by_variant, clinvar_coga_read
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_variant_filters import SmallVariantQueryFilters
from .kept_computations import KeptComputations
from .metadata_service import get_family_record
from .nipt import (
    MONOGENIC_NIPT_ANALYSIS_TYPE,
    NIPT_TRIO_UNRESOLVED,
    NiptTrio,
    is_monogenic_nipt_family,
    nipt_analysis_of,
    nipt_assay_key,
    resolve_nipt_trio,
)
from .nipt_analysis import FetalFractionEstimate, NiptAnalysisResult, NiptQualityThresholds, model_fetal_sex
from .nipt_analysis_cache import MAX_KEPT_ANALYSES, NiptAnalysisInputs, NiptAnalysisKey
from .nipt_artifact_pg import (
    assay_cfdna_carrier_samples,
    assay_father_samples,
    load_nipt_artifacts,
    recurrence_rules,
    sample_families,
    sample_family_projects,
)
from .nipt_observations import (
    NiptCounterparts,
    artifact_protection,
    family_artifact_ids,
    nipt_counterparts,
    triage_annotation,
)
from .nipt_qc_gate import load_nipt_gate_bound
from .nipt_target_coverage import TARGET_COVERAGE_TRACK_TYPE, TargetCoverageRow, target_row_from_track
from .nipt_triage import de_novo_window, triage_de_novo
from .nipt_views import (
    _DE_NOVO_PRIORITY_LABELS,
    NiptArtifactCounts,
    NiptClassifiedVariant,
    NiptFamilySummary,
    NiptRecurrence,
    _analyse_family_sites,
    _analysis_key,
    _classify_candidates,
    _de_novo_candidates,
    _pairing_father_state,
    _plasma_carries,
    _summarize_family,
    nipt_coverage_source,
)

if TYPE_CHECKING:
    from ..schemas import FamilyOut

async def _load_family_records(context: FamilyMetadataContext) -> list[SmallVariantRecord]:
    # No filters: the summary/FF estimation spans the whole family cohort (FF
    # needs every category-7 site and the category counts are cohort-wide). Without their
    # annotation: the analysis reads the calls, and a plasma callset holds every low-level
    # call, a million rows or more. A record whose annotation is read is annotated apart.
    filters = SmallVariantQueryFilters(page=1, page_size=100)
    return await _fetch_small_variant_rows(context, filters, limit=None, annotated=False)


async def _resolve_family_trio_context(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis: str | None,
) -> tuple[FamilyOut, NiptTrio, FamilyMetadataContext]:
    """The family, the trio of its monogenic NIPT ``analysis`` (one pregnancy's, by its key;
    without one the family's only monogenic NIPT, ``nipt_analysis_of``) and its metadata
    context; 400 when the family is not configured for monogenic NIPT."""
    family = await get_family_record(session, family_id, user)
    if not is_monogenic_nipt_family(family):
        raise HTTPException(
            status_code=400,
            detail="Family is not configured for monogenic NIPT analysis",
        )
    own = nipt_analysis_of(family.metadata, MONOGENIC_NIPT_ANALYSIS_TYPE, analysis)
    trio = resolve_nipt_trio(family, own)
    if trio is None:
        raise HTTPException(status_code=400, detail=NIPT_TRIO_UNRESOLVED)
    # The monogenic NIPT is read from its own analysis's callset: a family that also holds
    # another analysis with small variants of its own (another pregnancy's, the couple's carrier
    # screening) never lends it its rows (analysis_scope.py).
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
        analysis=own,
    )
    return family, trio, context


async def _resolve_trio_and_context(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None,
    analysis: str | None,
) -> tuple[NiptTrio, FamilyMetadataContext, str]:
    family, trio, context = await _resolve_family_trio_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    return trio, context, nipt_assay_key(family, trio)


async def _load_listed_artifacts(
    session: AsyncSession, context: FamilyMetadataContext, assay_key: str
) -> dict[str, int]:
    return await load_nipt_artifacts(
        session, assembly_id=context.assembly_id, assay_key=assay_key
    )


async def _load_target_rows(
    context: FamilyMetadataContext,
    trio: NiptTrio,
    sample_id: str,
    *,
    with_metadata: bool,
    genes: Sequence[str] | None = None,
) -> list[TargetCoverageRow]:
    """A sample's per-target coverage (its ``target_coverage`` track) of the trio's pregnancy,
    or only the targets of ``genes`` (case-insensitive); [] without one."""
    sample_uuid = context.sample_name_to_uuid.get(sample_id)
    if not sample_uuid or not context.assembly_name:
        return []
    rows = await fetch_interval_track_rows(
        context.assembly_name,
        sample_uuid=sample_uuid,
        family_uuid=context.family_uuid,
        track_type=TARGET_COVERAGE_TRACK_TYPE,
        chromosomes=[],
        source=nipt_coverage_source(trio),
        include_metadata=with_metadata,
        record_ids=genes,
    )
    return [target_row_from_track(row) for row in rows]


async def _load_family_inputs(
    session: AsyncSession, context: FamilyMetadataContext, trio: NiptTrio, assay_key: str
) -> NiptAnalysisInputs:
    """What the family's analysis is computed from besides its records (``NiptAnalysisInputs``),
    read for each request."""
    # The data version first: a write of the family's variants after it moves it.
    data_version = await _family_small_variant_data_version(context)
    listed = await _load_listed_artifacts(session, context, assay_key)
    gate_bound = await load_nipt_gate_bound(session)
    plasma_targets, father_targets = await asyncio.gather(
        # With each target's covered share: a target with bases without coverage is weak, in
        # the summary and the record as on the coverage page.
        _load_target_rows(context, trio, trio.cfdna_sample_id, with_metadata=True),
        _load_target_rows(context, trio, trio.father_sample_id, with_metadata=False),
    )
    return NiptAnalysisInputs(
        data_version=data_version,
        scope=context.scope,
        samples=dict(context.sample_name_to_uuid),
        listed=listed,
        gate_bound=gate_bound,
        plasma_targets=plasma_targets,
        father_targets=father_targets,
        clinvar_coga=await clinvar_coga_read(session, context.assembly_name),
    )


@dataclass(slots=True)
class _FamilyAnalysis:
    """A family's NIPT callset analysed (``_analyse_family``), kept without its records
    (``nipt_analysis_cache``): the inputs it was computed from (the assay's artifact list, each
    allele with its recurrence on it, and the per-target coverage among them), what the list
    removed from the analysis and what stayed in (variant id -> reason), what the family's
    records give each other's observations, and the summary."""

    inputs: NiptAnalysisInputs
    removed: set[str]
    protected: dict[str, str]
    counterparts: NiptCounterparts
    summary: NiptFamilySummary

    @property
    def fetal_sex(self) -> str:
        """The fetal sex chrX is classified with, as the summary classifies its sites: the
        summary's call in a singleton pregnancy, ``indeterminate`` in a multiple one
        (``model_fetal_sex``)."""
        return model_fetal_sex(self.summary.analysis.fetal_sex_call, len(self.summary.trio.fetus_sample_ids))

    async def classify(
        self,
        records: list[SmallVariantRecord],
        trio: NiptTrio,
        qc: NiptQualityThresholds,
        *,
        min_confidence: float | None = None,
    ) -> list[NiptClassifiedVariant]:
        """``records``, some of the family's, classified as the summary classifies its sites
        (``_classify_candidates``): against its fetal fraction and fetal sex, without the
        listed artefacts it removed and with those it kept flagged, with the per-target
        coverage and CoGA's ClinVar release it read, each observed as the family's every record
        observes it. The values of the release are read once for them all; the classification,
        pure CPU work, runs in a worker thread."""
        clinvar_coga = await clinvar_coga_by_variant(self.inputs.clinvar_coga, records)
        return await asyncio.to_thread(
            _classify_candidates,
            records,
            trio,
            self.summary.analysis.fetal_fraction,
            qc,
            min_confidence,
            removed=self.removed,
            protected=self.protected,
            plasma_targets=self.inputs.plasma_targets,
            father_targets=self.inputs.father_targets,
            counterparts=self.counterparts,
            fetal_sex=self.fetal_sex,
            clinvar_coga=clinvar_coga,
        )


async def _analyse_family(
    context: FamilyMetadataContext,
    trio: NiptTrio,
    qc: NiptQualityThresholds,
    inputs: NiptAnalysisInputs,
) -> _FamilyAnalysis:
    """The family's analysis of its every record, read without its annotation
    (``_load_family_records``); the listed records' protection reads theirs."""
    records = await _load_family_records(context)
    counterparts = await asyncio.to_thread(
        nipt_counterparts,
        records,
        father_sample_id=trio.father_sample_id,
        cfdna_sample_id=trio.cfdna_sample_id,
    )
    listed_records = await annotate_small_variant_records(
        context, [record for record in records if record.variant_id in inputs.listed]
    )
    removed, protected = family_artifact_ids(
        listed_records,
        inputs.listed,
        clinvar_coga=await clinvar_coga_by_variant(inputs.clinvar_coga, listed_records),
        father_sample_id=trio.father_sample_id,
        cfdna_sample_id=trio.cfdna_sample_id,
        qc=qc,
        counterparts=counterparts,
    )
    # The whole family callset goes through the analysis: pure CPU work, so it runs in a
    # worker thread and other requests are served meanwhile.
    counterparts, analysis = await asyncio.to_thread(
        _analyse_family_sites,
        records,
        trio,
        qc,
        inputs,
        removed.__contains__,
        counterparts=counterparts,
    )
    return _FamilyAnalysis(
        inputs=inputs,
        removed=removed,
        protected=protected,
        counterparts=counterparts,
        summary=_summarize_family(analysis, trio, inputs),
    )


# The analyses this worker process keeps (nipt_analysis_cache).
_KEPT_ANALYSES: KeptComputations[NiptAnalysisKey, NiptAnalysisInputs, _FamilyAnalysis] = KeptComputations(
    MAX_KEPT_ANALYSES
)


async def _kept_family_analysis(
    session: AsyncSession,
    context: FamilyMetadataContext,
    trio: NiptTrio,
    assay_key: str,
    qc: NiptQualityThresholds,
) -> _FamilyAnalysis:
    """The family's analysis, kept by this worker process from equal inputs or computed."""
    inputs = await _load_family_inputs(session, context, trio, assay_key)
    return await _KEPT_ANALYSES.result(
        _analysis_key(context, trio, assay_key, qc),
        inputs,
        lambda: _analyse_family(context, trio, qc, inputs),
        lambda: _family_small_variant_data_version(context),
    )


class SharedNiptAnalysis:
    """A family's NIPT analysis read once for everything one sign-out builds: the Sample
    QC's NIPT checks and the signed record's NIPT section.

    Read for each, its inputs would be read twice per sign-out, and the two could read
    different inputs: the assay's artifact list is curated apart from the family's data, and
    a change between the two reads would make the Sample QC and the NIPT section of one record
    disagree. Shared, they read the same values. An analysis is shared only with a caller
    asking for the same one (``NiptAnalysisKey``); one that failed fails for both, so neither
    reports what the other could not read.
    """

    def __init__(self) -> None:
        self._outcomes: dict[NiptAnalysisKey, _FamilyAnalysis | Exception] = {}
        self._locks: dict[NiptAnalysisKey, asyncio.Lock] = {}

    async def analysis(
        self,
        session: AsyncSession,
        context: FamilyMetadataContext,
        trio: NiptTrio,
        assay_key: str,
        qc: NiptQualityThresholds,
    ) -> _FamilyAnalysis:
        key = _analysis_key(context, trio, assay_key, qc)
        outcome = self._outcomes.get(key)
        if outcome is None:
            lock = self._locks.setdefault(key, asyncio.Lock())
            async with lock:
                outcome = self._outcomes.get(key)
                if outcome is None:
                    try:
                        outcome = await _kept_family_analysis(session, context, trio, assay_key, qc)
                    except Exception as exc:  # noqa: BLE001 — kept and raised again, to each caller
                        outcome = exc
                    self._outcomes[key] = outcome
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _family_analysis(
    session: AsyncSession,
    context: FamilyMetadataContext,
    trio: NiptTrio,
    assay_key: str,
    qc: NiptQualityThresholds,
    shared: SharedNiptAnalysis | None,
) -> _FamilyAnalysis:
    if shared is None:
        return await _kept_family_analysis(session, context, trio, assay_key, qc)
    return await shared.analysis(session, context, trio, assay_key, qc)


async def run_family_nipt_analysis(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    qc: NiptQualityThresholds | None = None,
    shared_nipt: SharedNiptAnalysis | None = None,
    analysis: str | None = None,
) -> NiptAnalysisResult:
    summary = await get_family_nipt_summary(
        session,
        family_id=family_id,
        user=user,
        project_id=project_id,
        qc=qc,
        shared_nipt=shared_nipt,
        analysis=analysis,
    )
    return summary.analysis


async def get_family_nipt_summary(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    qc: NiptQualityThresholds | None = None,
    shared_nipt: SharedNiptAnalysis | None = None,
    analysis: str | None = None,
) -> NiptFamilySummary:
    """The NIPT analysis of the whole callset of the monogenic NIPT ``analysis`` (one
    pregnancy's), with the plasma's target coverage QC and sex-chromosome profile;
    ``shared_nipt``'s, when it holds this analysis."""
    trio, context, assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    computed = await _family_analysis(
        session, context, trio, assay_key, qc or NiptQualityThresholds(), shared_nipt
    )
    return computed.summary


async def get_family_nipt_summary_with_artifacts(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    qc: NiptQualityThresholds | None = None,
    analysis: str | None = None,
) -> tuple[NiptFamilySummary, NiptArtifactCounts]:
    """The NIPT summary of the family's monogenic NIPT ``analysis`` (``get_family_nipt_summary``)
    and what the artifact list did to it, for the variant summary's NIPT-M tab."""
    trio, context, assay_key = await _resolve_trio_and_context(
        session, family_id=family_id, user=user, project_id=project_id, analysis=analysis
    )
    computed = await _kept_family_analysis(session, context, trio, assay_key, qc or NiptQualityThresholds())
    protected: dict[str, int] = {}
    for reason in computed.protected.values():
        protected[reason] = protected.get(reason, 0) + 1
    counts = NiptArtifactCounts(
        listed=len(computed.inputs.listed),
        in_family=len(computed.removed) + len(computed.protected),
        removed=len(computed.removed),
        protected=protected,
    )
    return computed.summary, counts


@dataclass(slots=True)
class _RecurrenceScope:
    """The other cfDNA samples of the family's assay that a recurrence count reads; how
    many of them have a call on the assembly is read once, on the first count."""

    assembly_name: str | None
    carrier_samples: Sequence[str]
    # The fathers of the assay's families (``assay_father_samples``), whose calls the cohort
    # count of a father's allele reads.
    father_samples: Sequence[str]
    # The families that own those samples (``sample_families``): the rows the counts read.
    families: Sequence[str]
    family_uuid: str
    rules: CfdnaRecurrenceRules
    qc: NiptQualityThresholds
    # The partitions those families' rows are stored under (``sample_family_projects``).
    project_ids: Sequence[str] = ()
    other_samples: int | None = None


async def _recurrence_scope(
    session: AsyncSession, context: FamilyMetadataContext, assay_key: str, qc: NiptQualityThresholds
) -> _RecurrenceScope:
    carrier_samples = await assay_cfdna_carrier_samples(session, assay_key=assay_key)
    father_samples = await assay_father_samples(session, cfdna_samples=carrier_samples)
    families = await sample_families(session, sample_ids=[*carrier_samples, *father_samples])
    project_ids = await sample_family_projects(session, family_ids=families)
    return _RecurrenceScope(
        assembly_name=context.assembly_name,
        carrier_samples=carrier_samples,
        father_samples=father_samples,
        families=families,
        project_ids=project_ids,
        family_uuid=context.family_uuid,
        rules=recurrence_rules(qc),
        qc=qc,
    )


async def _attach_recurrence(items: Sequence[NiptClassifiedVariant], scope: _RecurrenceScope) -> None:
    """Give each of ``items`` that has none its recurrence in the family's assay (its other cfDNA
    samples and fathers, and the family's own plasma and father), in one count."""
    pending = [item for item in items if item.recurrence is None]
    if not pending:
        return
    counts: dict[str, CfdnaRecurrence] = {}
    if scope.assembly_name and scope.carrier_samples:
        counts = await count_cfdna_recurrence(
            scope.assembly_name,
            [item.record.variant_id for item in pending],
            carrier_samples=scope.carrier_samples,
            father_samples=scope.father_samples,
            families=scope.families,
            exclude_family_uuid=scope.family_uuid,
            rules=scope.rules,
            project_ids=scope.project_ids,
        )
        if scope.other_samples is None:
            scope.other_samples = await count_other_cfdna_samples(
                scope.assembly_name,
                carrier_samples=scope.carrier_samples,
                exclude_family_uuid=scope.family_uuid,
            )
    for item in pending:
        item.recurrence = NiptRecurrence(
            other_samples=scope.other_samples or 0,
            counts=counts.get(item.record.variant_id, CfdnaRecurrence()),
            protection=artifact_protection(item.record, item.clinvar_coga),
            plasma_calls=_plasma_carries(item.site, scope.rules),
            father_carries=_pairing_father_state(item, scope.qc) in ("het", "hom_alt"),
        )


async def _serve_variant_outs(
    session: AsyncSession,
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    items: Sequence[NiptClassifiedVariant],
    clinvar_coga: ClinvarCogaRead,
) -> None:
    """Give each of ``items`` its full small-variant payload (``variant_out``), hydrated as the
    small-variant list hydrates it (review, internal cohort, gene constraint), so a NIPT list
    shows a variant as the small-variant view does, classification aside, each naming the
    transcript the annotation filters held on when its primary one does not. Its ClinVar (CoGA)
    per ALT is read in ``clinvar_coga``, the release the analysis read: the page, its export and
    the ACMG evaluation show the value the analysis's decisions read (``clinvar_read``)."""
    variant_outs = await _small_variant_outs(context, filters, [item.record for item in items])
    await _hydrate_small_variant_outs(session, context=context, variants=variant_outs)
    await attach_clinvar_coga(clinvar_coga, variant_outs)
    for item, variant_out in zip(items, variant_outs):
        item.variant_out = variant_out


async def _triage_de_novo_candidates(
    classified: list[NiptClassifiedVariant],
    ff_estimate: FetalFractionEstimate,
    *,
    scope: _RecurrenceScope,
) -> list[NiptClassifiedVariant]:
    """The de novo candidates among ``classified``, each given its triage (nipt_triage) in
    the family's fetal window, whatever its label; [] without a window. The triage reads how
    many other cfDNA samples of the assay carry the allele from the candidate's recurrence.
    The de novo view lists them from a priority up; the signed record freezes the triage of
    each reported one."""
    window = de_novo_window(ff_estimate)
    candidates = _de_novo_candidates(classified)
    if window is None or not candidates:
        return []
    await _attach_recurrence(candidates, scope)
    triaged: list[NiptClassifiedVariant] = []
    for item in candidates:
        assert item.site is not None and item.recurrence is not None
        triage = triage_de_novo(
            item.site,
            window,
            triage_annotation(item.record, item.clinvar_coga),
            other_cfdna_carriers=item.recurrence.counts.carriers,
        )
        if triage is None:  # pragma: no cover - a window always gives a triage
            continue
        item.de_novo = triage
        triaged.append(item)
    return triaged


async def _de_novo_view(
    classified: list[NiptClassifiedVariant],
    ff_estimate: FetalFractionEstimate,
    *,
    scope: _RecurrenceScope,
    min_priority: str,
) -> list[NiptClassifiedVariant]:
    """The de novo candidates in the family's fetal window, triaged (nipt_triage) and
    ranked by score, from ``min_priority`` up."""
    wanted = _DE_NOVO_PRIORITY_LABELS.get(min_priority, _DE_NOVO_PRIORITY_LABELS["low"])
    triaged = await _triage_de_novo_candidates(classified, ff_estimate, scope=scope)
    kept: list[NiptClassifiedVariant] = []
    for item in triaged:
        if item.de_novo is None or item.de_novo.label not in wanted:
            item.de_novo = None
            continue
        kept.append(item)
    kept.sort(key=lambda item: -(item.de_novo.score if item.de_novo else 0))
    return kept
