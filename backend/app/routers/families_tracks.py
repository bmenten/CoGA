from typing import Dict, List

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_session
from ..dependencies import get_current_user
from ..schemas import (
    FamilyMitoDNAAnalysisOut,
    FamilyParaphaseTableOut,
    FamilyRepeatExpansionTableOut,
    FamilyTrackAvailabilityOut,
    FindingReviewOut,
    FindingReviewSummaryOut,
    HaplotypeResponse,
    ParaphaseReviewUpdate,
    PhasedMarkerResponse,
    RepeatExpansionReviewUpdate,
    RepeatExpansionTrackResponse,
    ServedPgtAnalysisOut,
    SharedStructuralVariantCountsOut,
    StructuralVariantSampleCountsOut,
    StructuralVariantSummaryOut,
)
from ..schemas.pgt_conclusion import PgtEmbryoConclusionUpdate
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.family_metadata_context import build_family_metadata_context
from ..services.family_service import (
    get_family_haplotypes_batch_for_user,
    get_family_haplotypes_for_user,
    get_family_phased_markers_for_user,
    get_family_structural_variant_summary_for_user,
    get_family_structural_variant_sample_counts_for_user,
    get_family_track_availability_for_user,
    get_shared_family_structural_variant_counts_for_user,
)
from ..services.access_control import CurrentUser
from ..services.finding_review_pg import (
    PARAPHASE_REGION,
    REPEAT,
    attach_paraphase_reviews,
    attach_repeat_reviews,
    finding_review_summary,
    upsert_finding_review,
)
from ..services.small_variant_callsets import MITO_CALLSET
from ..services.mitochondrial_analysis import get_family_mitochondrial_analysis_response
from ..services.pgt_analysis import conclude_pgt_embryo, served_pgt_analysis
from ..services.paraphase_pg import get_family_paraphase_table_response
from ..services.repeat_expansion_pg import (
    get_family_repeat_expansion_table_response,
    get_sample_repeat_expansion_track_response,
)


router = APIRouter()


@router.get("/{family_id}/haplotypes", response_model=HaplotypeResponse)
async def get_family_haplotypes(
    family_id: str,
    chr: str,
    start: int | None = None,
    end: int | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> HaplotypeResponse:
    return await get_family_haplotypes_for_user(
        session,
        family_id=family_id,
        user=user,
        chr=chr,
        start=start,
        end=end,
    )


@router.get("/{family_id}/phased-markers", response_model=PhasedMarkerResponse)
async def get_family_phased_markers(
    family_id: str,
    chr: str,
    start: int | None = None,
    end: int | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> PhasedMarkerResponse:
    return await get_family_phased_markers_for_user(
        session,
        family_id=family_id,
        user=user,
        chr=chr,
        start=start,
        end=end,
    )


@router.get("/{family_id}/pgt-analysis", response_model=ServedPgtAnalysisOut)
async def get_family_pgt_analysis(
    family_id: str,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ServedPgtAnalysisOut:
    """The PGT analysis at the family's region of interest: the disease haplotype and each
    embryo's call with what it rests on (REQ-PGT-005). The family page and the haplotype tracks
    show these calls, and a sign-out of the family freezes the same analysis into its signed record."""
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
    )
    return await served_pgt_analysis(session, context)


@router.put("/{family_id}/pgt-analysis/conclusion", response_model=ServedPgtAnalysisOut)
async def put_family_pgt_embryo_conclusion(
    family_id: str,
    payload: PgtEmbryoConclusionUpdate,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> ServedPgtAnalysisOut:
    """Save an analyst's conclusion of one PGT embryo, or remove it (``conclusion`` null), and answer the
    analysis with it (REQ-PGT-017). It stands beside CoGA's calls, which it never changes. A reader is refused
    (403) by the family context; a conclusion or a result that changed since it was loaded, 409; one that may
    not follow from the call, or lacks the note it needs, 422."""
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
    )
    return await conclude_pgt_embryo(session, context, payload, user)


@router.get("/{family_id}/haplotypes/batch", response_model=HaplotypeResponse)
async def get_family_haplotypes_batch(
    family_id: str,
    chroms: List[str] = Query(..., alias="chr"),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> HaplotypeResponse:
    return await get_family_haplotypes_batch_for_user(
        session,
        family_id=family_id,
        user=user,
        chromosomes=chroms,
    )


@router.get("/{family_id}/repeat-expansions", response_model=FamilyRepeatExpansionTableOut)
async def get_family_repeat_expansions(
    family_id: str,
    project_id: str | None = None,
    count_only: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyRepeatExpansionTableOut:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
    )
    table = await get_family_repeat_expansion_table_response(
        session,
        context=context,
        count_only=count_only,
    )
    # Each locus with its review in the family's assembly (a presence check needs none).
    return table if count_only else await attach_repeat_reviews(session, context, table)


@router.put("/{family_id}/repeat-expansions/{locus_id:path}/review", response_model=FindingReviewOut)
async def upsert_repeat_expansion_review(
    family_id: str,
    locus_id: str,
    payload: RepeatExpansionReviewUpdate,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FindingReviewOut:
    """Save the review of a repeat locus (its catalogue ``locus_id``) in the family's assembly
    (docs/repeat-paraphase-review-design.md). A reader is refused (403) by the family context."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    return await upsert_finding_review(
        session, kind=REPEAT, context=context, key=locus_id, payload=payload, user=user
    )


@router.get("/{family_id}/paraphase", response_model=FamilyParaphaseTableOut)
async def get_family_paraphase(
    family_id: str,
    project_id: str | None = None,
    count_only: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyParaphaseTableOut:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
    )
    table = await get_family_paraphase_table_response(
        session,
        context=context,
        count_only=count_only,
    )
    # Each region with its review in the family's assembly (a presence check needs none).
    return table if count_only else await attach_paraphase_reviews(session, context, table)


@router.put("/{family_id}/paraphase/{gene_symbol:path}/review", response_model=FindingReviewOut)
async def upsert_paraphase_review(
    family_id: str,
    gene_symbol: str,
    payload: ParaphaseReviewUpdate,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FindingReviewOut:
    """Save the review of a Paraphase region (its ``gene_symbol`` key) in the family's
    assembly. A reader is refused (403) by the family context."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    return await upsert_finding_review(
        session, kind=PARAPHASE_REGION, context=context, key=gene_symbol, payload=payload, user=user
    )


@router.get("/{family_id}/finding-review-summary", response_model=FindingReviewSummaryOut)
async def get_family_finding_review_summary(
    family_id: str,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FindingReviewSummaryOut:
    """The family's repeat and Paraphase reviews in its assembly, counted for the workspace."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    return await finding_review_summary(session, context)


@router.get("/{family_id}/mitochondrial-dna", response_model=FamilyMitoDNAAnalysisOut)
async def get_family_mitochondrial_dna(
    family_id: str,
    project_id: str | None = None,
    count_only: bool = False,
    analysis: str | None = Query(
        default=None,
        max_length=ANALYSIS_KEY_MAX_LENGTH,
        description="The family's analysis whose chrM calls are read (its key).",
    ),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyMitoDNAAnalysisOut:
    # Of a family with several analyses with small variants, the analysis named, else the one
    # whose package holds the mtDNA calls (analysis_scope.py).
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
        analysis=analysis,
        holding=("small_variants", MITO_CALLSET),
    )
    return await get_family_mitochondrial_analysis_response(
        session,
        context=context,
        count_only=count_only,
    )


@router.get(
    "/{family_id}/repeat-expansions/sample/{sample_id}",
    response_model=RepeatExpansionTrackResponse,
)
async def get_sample_repeat_expansions(
    family_id: str,
    sample_id: str,
    chroms: List[str] = Query(default_factory=list, alias="chr"),
    start: int | None = None,
    end: int | None = None,
    project_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> RepeatExpansionTrackResponse:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=project_id,
    )
    return await get_sample_repeat_expansion_track_response(
        session,
        context=context,
        sample_name=sample_id,
        chromosomes=chroms,
        start=start,
        end=end,
    )


@router.get("/{family_id}/track-availability", response_model=FamilyTrackAvailabilityOut)
async def get_family_track_availability(
    family_id: str,
    chroms: List[str] = Query(default_factory=list, alias="chrom"),
    start: int | None = None,
    end: int | None = None,
    type: str | None = None,
    source: str | None = None,
    length: int | None = None,
    min_length: int | None = None,
    remote_chr: str | None = None,
    remote_start: int | None = None,
    panel_id: str | None = None,
    ps: int | None = None,
    sample_filters: List[str] = Query(default_factory=list, alias="sample_filter"),
    project_id: str | None = None,
    include_small_variants: bool = True,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyTrackAvailabilityOut:
    if not chroms:
        chroms = [str(value) for value in range(1, 23)] + ["X", "Y", "MT"]
    return await get_family_track_availability_for_user(
        session,
        family_id=family_id,
        user=user,
        chromosomes=chroms,
        start=start,
        end=end,
        variant_type=type,
        source=source,
        length=length,
        min_length=min_length,
        remote_chr=remote_chr,
        remote_start=remote_start,
        panel_id=panel_id,
        phase_set=ps,
        sample_filters=sample_filters,
        project_id=project_id,
        include_small_variants=include_small_variants,
    )


@router.get("/{family_id}/structural-variant-summary", response_model=StructuralVariantSummaryOut)
async def get_structural_variant_summary(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> StructuralVariantSummaryOut:
    return await get_family_structural_variant_summary_for_user(
        session,
        family_id=family_id,
        user=user,
    )


@router.get(
    "/{family_id}/structural-variant-sample-counts", response_model=List[StructuralVariantSampleCountsOut]
)
async def get_structural_variant_sample_counts(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[StructuralVariantSampleCountsOut]:
    return await get_family_structural_variant_sample_counts_for_user(
        session,
        family_id=family_id,
        user=user,
    )


@router.get("/{family_id}/shared-structural-variant-counts", response_model=SharedStructuralVariantCountsOut)
async def get_shared_structural_variant_counts(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Dict[str, Dict[str, int]]:
    return await get_shared_family_structural_variant_counts_for_user(
        session,
        family_id=family_id,
        user=user,
    )
