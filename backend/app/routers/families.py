from typing import Any, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from ..core.postgres import get_postgres_session
from ..core.sql import require_uuid
from ..dependencies import get_current_admin_user, get_current_user
from ..schemas import (
    FamilyCatalogPageOut,
    FamilyCatalogSort,
    FamilyOut,
    FamilyMemberDeleteOut,
    FamilyMemberDetailOut,
    FamilyMemberUpdate,
    FamilyMemberUpdateOut,
    FamilyMetadataUpdate,
    FamilyIndicationsUpdate,
    FamilyStructureUpdate,
    FamilyStructureUpdateOut,
    FamilyGenePhenotypeScoreOut,
    FamilyPhenotypeMatchOut,
    FamilySignoutState,
    HpoAnnotationCreate,
    HpoAnnotationOut,
    HpoAnnotationUpdate,
    PhenotypeMatchResultOut,
    PhenotypeTermRefOut,
    UserRefOut,
)
from ..schemas.families import AnalysisRequestUpdate, FamilyPurpose
from ..schemas.pregnancy import PregnancyFactsUpdate, PregnancyOut
from ..services.analysis_pregnancy import get_analysis_pregnancy, update_pregnancy_facts_for_user
from ..services.analysis_request import update_analysis_request_for_user
from ..services.family_analysis_types import ANALYSIS_KEY_MAX_LENGTH
from ..services.family_assignment_mail import notify_family_assignment
from ..services.family_metadata_context import build_family_metadata_context
from ..services.family_service import update_family_indications_for_admin
from ..services.family_member_management_service import (
    delete_family_member_for_admin,
    get_family_member_detail_for_user,
    update_family_member_for_admin,
    update_family_structure_with_renames_for_admin,
)
from ..services.family_status_service import (
    list_family_assignable_users,
    update_family_metadata_for_user,
)
from ..services.hpo_service import (
    create_individual_hpo_annotation,
    delete_individual_hpo_annotation,
    list_family_hpo_annotations,
    update_individual_hpo_annotation,
)
from ..services.family_catalog import FAMILY_CATALOG_MAX_PAGE_SIZE, FamilyCatalogQuery, list_family_catalog_page
from ..services.metadata_service import get_family_record
from ..services.monarch_ingest import gene_phenotype_breakdown, phenotype_closure
from ..services.monarch_semsim import (
    DEFAULT_GROUP,
    DEFAULT_LIMIT,
    MAX_LIMIT,
    SEMSIM_GROUPS,
    MonarchSemsimError,
    semsim_search,
)
from ..services.access_control import CurrentUser
from ..services.bed_service import precompute_family_lineage_safe
from ..services.clickhouse_family_phenotype import family_gene_phenotype_score, phenotype_match_terms
from ..services.clickhouse_family_small_prioritized import precompute_family_ranking_safe

router = APIRouter(prefix="/families", tags=["families"])


def _assignee(assigned_to: str | None, user: CurrentUser) -> str | None:
    """The account the catalogue's assignee filter names: the caller's for ``me``."""
    if assigned_to is None or assigned_to == "nobody":
        return None
    return user.id if assigned_to == "me" else require_uuid(assigned_to, "Invalid user id")


@router.get("", response_model=FamilyCatalogPageOut)
async def list_families(
    page: int = Query(1, ge=1, le=100_000),
    page_size: int = Query(50, ge=1, le=FAMILY_CATALOG_MAX_PAGE_SIZE),
    search: str = Query(
        "", max_length=200, description="Part of a family ID, a sample ID, a request number or a project name."
    ),
    project_id: Optional[str] = Query(None, description="Only the families of this project."),
    unassigned: bool = Query(False, description="Only the families linked to no project."),
    purpose: Optional[FamilyPurpose] = Query(None, description="Only the families of this purpose."),
    status: Optional[str] = Query(
        None, min_length=1, max_length=200, description="Only the families with this status key."
    ),
    assigned_to: Optional[str] = Query(
        None, description="Only the families assigned to this user, to the caller (`me`) or to `nobody`."
    ),
    reviewed_by: Optional[str] = Query(None, description="Only the families this user reviewed."),
    analysis_type: Optional[str] = Query(
        None, min_length=1, max_length=ANALYSIS_KEY_MAX_LENGTH, description="Only the families with an analysis of this type."
    ),
    signout: Optional[FamilySignoutState] = Query(
        None, description="Only the families with an analysis, of the type asked for, that is signed or not."
    ),
    import_incomplete: bool = Query(False, description="Only the families whose last import did not complete."),
    sort: FamilyCatalogSort = "family_id",
    descending: bool = False,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyCatalogPageOut:
    """The family catalogue: one page of the families the caller can see, with a slim row each.
    A family's full record is ``GET /families/{family_id}``."""
    query = FamilyCatalogQuery(
        page=page,
        page_size=page_size,
        search=search,
        project_id=None if project_id is None else require_uuid(project_id, "Project not found", status_code=404),
        unassigned=unassigned,
        purpose=purpose,
        status=status,
        assigned_to=_assignee(assigned_to, user),
        without_assignee=assigned_to == "nobody",
        reviewed_by=None if reviewed_by is None else require_uuid(reviewed_by, "Invalid user id"),
        analysis_type=analysis_type,
        signout=signout,
        import_incomplete=import_incomplete,
        sort=sort,
        descending=descending,
    )
    return await list_family_catalog_page(session, query, user)


@router.get("/{family_id}", response_model=FamilyOut)
async def get_family(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyOut:
    return await get_family_record(session, family_id, user)


@router.put("/{family_id}/metadata", response_model=FamilyOut)
async def update_family_metadata(
    family_id: str,
    update: FamilyMetadataUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyOut:
    # Whom the save newly assigns the family to is e-mailed after the answer
    # (family_assignment_mail.py).
    return await update_family_metadata_for_user(
        session,
        family_id=family_id,
        update=update,
        user=user,
        on_assignment=lambda assignment: background_tasks.add_task(
            notify_family_assignment, assignment
        ),
    )


@router.put("/{family_id}/request", response_model=FamilyOut)
async def update_analysis_request(
    family_id: str,
    update: AnalysisRequestUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyOut:
    return await update_analysis_request_for_user(session, family_id=family_id, update=update, user=user)


@router.get("/{family_id}/pregnancy", response_model=PregnancyOut)
async def get_nipt_pregnancy(
    family_id: str,
    analysis: str = Query(
        max_length=ANALYSIS_KEY_MAX_LENGTH, description="The NIPT, by the analysis's key (monogenic_nipt:ZW1)."
    ),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> PregnancyOut:
    """What is stated of the pregnancy one of the family's NIPTs is of, and whether it lies within
    the population the test is validated for."""
    return await get_analysis_pregnancy(session, family_id=family_id, analysis=analysis, user=user)


@router.put("/{family_id}/pregnancy", response_model=PregnancyOut)
async def update_nipt_pregnancy(
    family_id: str,
    update: PregnancyFactsUpdate,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> PregnancyOut:
    """Correct what is stated; a clinical audit event of the analysis."""
    return await update_pregnancy_facts_for_user(session, family_id=family_id, update=update, user=user)


# The users the family's "Assigned to" and "Reviewed by" pickers offer: its projects' active
# analysts and the active administrators, never a reader. Answered like the family: 404 for
# one outside the caller's projects.
@router.get("/{family_id}/assignable-users", response_model=List[UserRefOut])
async def get_family_assignable_users(
    family_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> List[UserRefOut]:
    return await list_family_assignable_users(session, family_id=family_id, user=user)


@router.put("/{family_id}/indications", response_model=FamilyOut)
async def update_family_indications(
    family_id: str,
    update: FamilyIndicationsUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyOut:
    family = await update_family_indications_for_admin(
        session,
        family_id=family_id,
        update=update,
        user=user,
    )
    # A relative of unknown degree is coloured at an indication's ROI, so the genome-overview
    # lineage is read again for the new one (grey until then, by the hash guard).
    background_tasks.add_task(precompute_family_lineage_safe, family_id, user)
    return family


@router.put("/{family_id}/structure", response_model=FamilyStructureUpdateOut)
async def update_family_structure(
    family_id: str,
    update: FamilyStructureUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyStructureUpdateOut:
    result = await update_family_structure_with_renames_for_admin(
        session,
        family_id=family_id,
        update=update,
        user=user,
    )
    # The family members editor's save changes members, their IDs, roles, affected and
    # carrier status and relationships: the same pedigree edit as the member routes below, so it
    # refreshes the genome-overview lineage (grey until then, by the hash guard) and
    # warms the prioritised ranking whose key it changed.
    background_tasks.add_task(precompute_family_lineage_safe, family_id, user)
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return result


@router.get("/{family_id}/members/{sample_id}", response_model=FamilyMemberDetailOut)
async def get_family_member_detail(
    family_id: str,
    sample_id: str,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyMemberDetailOut:
    return await get_family_member_detail_for_user(
        session,
        family_id=family_id,
        sample_id=sample_id,
        user=user,
    )


@router.put("/{family_id}/members/{sample_id}", response_model=FamilyMemberUpdateOut)
async def update_family_member(
    family_id: str,
    sample_id: str,
    update: FamilyMemberUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyMemberUpdateOut:
    result = await update_family_member_for_admin(
        session,
        family_id=family_id,
        sample_id=sample_id,
        update=update,
        user=user,
    )
    # Role / affected status feed the haplotype lineage colours — refresh the
    # precomputed genome-overview lineage in the background.
    background_tasks.add_task(precompute_family_lineage_safe, family_id, user)
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return result


@router.delete("/{family_id}/members/{sample_id}", response_model=FamilyMemberDeleteOut)
async def delete_family_member(
    family_id: str,
    sample_id: str,
    background_tasks: BackgroundTasks,
    confirm: bool = Query(False),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_admin_user),
) -> FamilyMemberDeleteOut:
    result = await delete_family_member_for_admin(
        session,
        family_id=family_id,
        sample_id=sample_id,
        confirmed=confirm,
        user=user,
    )
    # Removing a member changes the pedigree — refresh the precomputed
    # genome-overview lineage in the background.
    background_tasks.add_task(precompute_family_lineage_safe, family_id, user)
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return result


@router.get("/{family_id}/hpo", response_model=List[HpoAnnotationOut])
async def list_family_hpo(
    family_id: str,
    sample_id: str | None = None,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> list[dict[str, Any]]:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    return await list_family_hpo_annotations(
        session,
        family_uuid=context.family_uuid,
        sample_id=sample_id,
    )


@router.get("/{family_id}/gene-phenotype-score", response_model=FamilyGenePhenotypeScoreOut)
async def get_family_gene_phenotype_score(
    family_id: str,
    symbol: str = Query(..., min_length=1, max_length=64),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyGenePhenotypeScoreOut:
    """How well the gene ``symbol`` matches the family's phenotype: the score the
    phenotype-prioritised ranking gives it, read by the ACMG dialog for a variant no ranking
    scored (PP4 and the de novo criteria)."""
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    return await family_gene_phenotype_score(session, context, symbol=symbol)


@router.get("/{family_id}/phenotype-match", response_model=FamilyPhenotypeMatchOut)
async def family_phenotype_match(
    family_id: str,
    sample_id: str | None = None,
    group: str = Query(default=DEFAULT_GROUP),
    limit: int = Query(default=DEFAULT_LIMIT, ge=1, le=MAX_LIMIT),
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> FamilyPhenotypeMatchOut:
    """Rank candidate genes/diseases by phenotypic similarity to observed HPO terms.

    Uses the Monarch Initiative semsim service against the `present` HPO annotations of the
    family's affected members, the terms the ranking reads (``phenotype_match_terms``), or of
    the one member ``sample_id`` names. Genes are linkable to the gene profile,
    closing the loop with the gene->disease and disease->phenotype views.
    """
    if group not in SEMSIM_GROUPS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported group. Choose one of: {', '.join(SEMSIM_GROUPS)}",
        )
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    present = await phenotype_match_terms(session, context, sample_id=sample_id)
    if not present:
        return FamilyPhenotypeMatchOut(
            group=group, sample_id=sample_id, query_hpo_ids=[], results=[]
        )

    try:
        raw_results = await semsim_search(present, group=group, limit=limit)
    except MonarchSemsimError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Monarch phenotype matching is unavailable: {error_text(exc)}",
        ) from exc

    # For gene results, flag which symbols exist in this platform so the UI can link
    # straight to the gene profile (where Monarch gene->disease + overlap render).
    gene_symbols = {
        str(r.get("name"))
        for r in raw_results
        if (r.get("category") or "").endswith("Gene") and r.get("name")
    }
    in_platform: set[str] = set()
    if gene_symbols:
        platform_result = await session.execute(
            text(
                """
                SELECT DISTINCT hgnc_symbol
                FROM genes
                WHERE hgnc_symbol = ANY(:symbols)
                """
            ),
            {"symbols": list(gene_symbols)},
        )
        in_platform = {row["hgnc_symbol"] for row in platform_result.mappings().all()}

    # Enrich each gene with which of its Monarch phenotypes the family exhibits
    # (matching) versus the rest (extra), using the local Monarch tables. The match
    # is against the ancestor closure of the family's present terms, so a general
    # gene phenotype counts when the family has it or a more specific descendant.
    observed_closure = await phenotype_closure(session, present)
    breakdown = await gene_phenotype_breakdown(
        session, symbols=gene_symbols, observed_closure=observed_closure
    )

    results = []
    for entry in raw_results:
        is_gene = (entry.get("category") or "").endswith("Gene")
        symbol = entry.get("name") if is_gene else None
        gene_terms = breakdown.get(symbol.upper(), {}) if symbol else {}
        matching = [PhenotypeTermRefOut.model_validate(term) for term in gene_terms.get("matching", [])]
        extra = [PhenotypeTermRefOut.model_validate(term) for term in gene_terms.get("extra", [])]
        results.append(
            PhenotypeMatchResultOut(
                rank=entry["rank"],
                score=entry.get("score"),
                id=entry["id"],
                name=entry["name"],
                category=entry.get("category"),
                symbol=symbol,
                gene_in_platform=bool(symbol and symbol in in_platform),
                matching_phenotypes=matching,
                extra_phenotypes=extra,
            )
        )

    return FamilyPhenotypeMatchOut(
        group=group,
        sample_id=sample_id,
        query_hpo_ids=present,
        results=results,
    )


# A family's phenotypes are changed by an analyst of its project or an admin: the family
# checkpoint refuses a reader, and each change is on the clinical audit trail.
@router.post("/{family_id}/members/{sample_id}/hpo", response_model=HpoAnnotationOut)
async def create_family_member_hpo(
    family_id: str,
    sample_id: str,
    annotation: HpoAnnotationCreate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    result = await create_individual_hpo_annotation(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        sample_id=sample_id,
        payload=annotation,
        user=user,
    )
    # Phenotypes changed: warm the prioritised-ranking cache so the next open is fast.
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return result


@router.put("/{family_id}/hpo/{annotation_id}", response_model=HpoAnnotationOut)
async def update_family_hpo(
    family_id: str,
    annotation_id: str,
    annotation: HpoAnnotationUpdate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    result = await update_individual_hpo_annotation(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        annotation_id=annotation_id,
        payload=annotation,
        user=user,
    )
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return result


@router.delete("/{family_id}/hpo/{annotation_id}", status_code=204)
async def delete_family_hpo(
    family_id: str,
    annotation_id: str,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_postgres_session),
    user: CurrentUser = Depends(get_current_user),
) -> Response:
    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
    )
    await delete_individual_hpo_annotation(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        annotation_id=annotation_id,
        user=user,
    )
    background_tasks.add_task(precompute_family_ranking_safe, family_id, user)
    return Response(status_code=204)


# --- Sub-resource routers -----------------------------------------------------
# The small-variant / structural-variant / NIPT / reports / track endpoints were
# extracted into sibling modules for maintainability. They mount here under the
# same prefix ("/families") so every route path is unchanged.
from . import (  # noqa: E402
    families_cnipt,
    families_chromosome_depth,
    families_couple_screen,
    families_gene_coverage,
    families_homozygosity,
    families_marked_searches,
    families_nipt,
    families_reports,
    families_requested_panels,
    families_small_variants,
    families_structural_variants,
    families_submissions,
    families_tracks,
)

for _sub_router in (
    families_small_variants.router,
    families_structural_variants.router,
    families_marked_searches.router,
    families_requested_panels.router,
    families_nipt.router,
    families_cnipt.router,
    families_chromosome_depth.router,
    families_couple_screen.router,
    families_gene_coverage.router,
    families_homozygosity.router,
    families_reports.router,
    families_submissions.router,
    families_tracks.router,
):
    router.include_router(_sub_router, tags=["families"])
