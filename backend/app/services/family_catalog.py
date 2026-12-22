"""The catalogue the dashboard and the Projects page read: the caller's projects with their
family and sample counts (``GET /projects``), one page of the families the caller can see,
searched, scoped, filtered and ordered in SQL (``GET /families``), and what its filters offer
(``GET /family-catalog/filters``). A family's full record is ``GET /families/{family_id}``; the
pickers' light project list is ``project_summaries``.

Every family query applies the caller's projects in its WHERE clause, so a family outside them
is never listed and never counted."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_values
from ..schemas import (
    ApiId,
    FamilyCatalogAnalysisOut,
    FamilyCatalogFiltersOut,
    FamilyCatalogPageOut,
    FamilyCatalogRowOut,
    FamilyCatalogSort,
    FamilySignoutState,
    FamilyStatusRef,
    ProjectCatalogOut,
    UserRefOut,
)
from ..schemas.families import FamilyPurpose
from .access_control import (
    CurrentUser,
    RecordNotVisible,
    has_superuser_rights,
    unique_strings,
    user_can_access_metadata_projects,
    user_can_change_metadata_projects,
    user_metadata_project_ids,
    visible_metadata_project_ids,
)
from .assembly_scope import is_validated_assembly
from .family_analysis_types import PREGNANCY_SEPARATOR
from .metadata_service import family_status_ref_from_mapping, fetch_project_mappings, user_ref_from_mapping
from .stored_values import dict_or_empty

FAMILY_CATALOG_MAX_PAGE_SIZE = 200

# The ORDER BY of each sort: the only text a request puts into the statement.
_SORT_EXPRESSIONS: dict[FamilyCatalogSort, str] = {
    "family_id": "lower(f.family_id)",
    "created_at": "f.created_at",
    "samples": "m.sample_count",
}

# The analyses of the family ``f``, by their key; one '' for a family that holds none.
_ANALYSES = """
    SELECT COALESCE(held.name, '') AS name
    FROM (SELECT 1) AS family
    LEFT JOIN LATERAL jsonb_array_elements_text(f.metadata -> 'analyses') AS held(name) ON TRUE
"""

# The signed versions of the analysis ``analysis`` of the family ``f``: '' names a sign-out of no
# analysis, as ``idx_report_signouts_family_analysis`` holds it.
_SIGNED_VERSIONS = """
    FROM report_signouts signed
    WHERE signed.family_id = f.id AND COALESCE(signed.snapshot->>'analysis_type', '') = analysis.name
"""

# Its last import did not complete, or is still running (family_package_import.py).
_IMPORT_INCOMPLETE = "(f.metadata -> 'import_incomplete' IS NOT NULL OR f.metadata -> 'import_unfinished' IS NOT NULL)"

# Which families a page reads. Each condition is off when its parameter is NULL (or false), so
# the statement is one text for every request:
# - the caller's projects (NULL for a superuser, who sees every family);
# - one project the caller can see;
# - only the families linked to no project;
# - the search: a family ID, an active member's sample ID, the request number of one of the
#   family's analyses or the name of one of its projects the caller can see holds the term, in
#   any case;
# - the family's status (by key), its assignee, or that it has none, and its reviewer;
# - one of its analyses is of a type, and has a signed version or none;
# - its last import did not complete.
_FAMILY_FILTER = f"""
    WHERE (
        CAST(:visible_project_ids AS uuid[]) IS NULL
        OR EXISTS (
            SELECT 1 FROM family_projects vp
            WHERE vp.family_id = f.id AND vp.project_id = ANY(CAST(:visible_project_ids AS uuid[]))
        )
    )
    AND (
        CAST(:project_id AS uuid) IS NULL
        OR EXISTS (
            SELECT 1 FROM family_projects sp
            WHERE sp.family_id = f.id AND sp.project_id = CAST(:project_id AS uuid)
        )
    )
    AND (
        NOT CAST(:unassigned AS boolean)
        OR NOT EXISTS (SELECT 1 FROM family_projects up WHERE up.family_id = f.id)
    )
    AND (
        CAST(:pattern AS text) IS NULL
        OR f.family_id ILIKE CAST(:pattern AS text) ESCAPE '!'
        OR EXISTS (
            SELECT 1 FROM family_members sm
            JOIN samples ss ON ss.id = sm.sample_id
            WHERE sm.family_id = f.id AND sm.active
              AND ss.sample_id ILIKE CAST(:pattern AS text) ESCAPE '!'
        )
        OR EXISTS (
            SELECT 1 FROM family_analysis_requests rq
            WHERE rq.family_id = f.id AND rq.request_id ILIKE CAST(:pattern AS text) ESCAPE '!'
        )
        OR EXISTS (
            SELECT 1 FROM family_projects pp
            JOIN projects pj ON pj.id = pp.project_id
            WHERE pp.family_id = f.id
              AND (
                  CAST(:visible_project_ids AS uuid[]) IS NULL
                  OR pp.project_id = ANY(CAST(:visible_project_ids AS uuid[]))
              )
              AND pj.name ILIKE CAST(:pattern AS text) ESCAPE '!'
        )
    )
    AND (CAST(:purpose AS text) IS NULL OR f.purpose = CAST(:purpose AS text))
    AND (
        CAST(:status AS text) IS NULL
        OR EXISTS (
            SELECT 1 FROM family_statuses st
            WHERE st.id = f.status_id AND st.key = CAST(:status AS text)
        )
    )
    AND (CAST(:assigned_to AS uuid) IS NULL OR f.assigned_to_id = CAST(:assigned_to AS uuid))
    AND (NOT CAST(:without_assignee AS boolean) OR f.assigned_to_id IS NULL)
    AND (CAST(:reviewed_by AS uuid) IS NULL OR f.reviewed_by_id = CAST(:reviewed_by AS uuid))
    AND (
        (CAST(:analysis_type AS text) IS NULL AND CAST(:signed AS boolean) IS NULL)
        OR EXISTS (
            SELECT 1 FROM ({_ANALYSES}) AS analysis
            WHERE (
                CAST(:analysis_type AS text) IS NULL
                OR split_part(analysis.name, '{PREGNANCY_SEPARATOR}', 1) = CAST(:analysis_type AS text)
            )
            AND (
                CAST(:signed AS boolean) IS NULL
                OR EXISTS (SELECT 1 {_SIGNED_VERSIONS}) = CAST(:signed AS boolean)
            )
        )
    )
    AND (NOT CAST(:import_incomplete AS boolean) OR {_IMPORT_INCOMPLETE})
"""

_TOTALS = text(
    f"""
    WITH matched AS (SELECT f.id FROM families f {_FAMILY_FILTER})
    SELECT
        (SELECT count(*) FROM matched) AS total,
        (
            SELECT count(DISTINCT fm.sample_id)
            FROM family_members fm
            JOIN matched ON matched.id = fm.family_id
            WHERE fm.active
        ) AS sample_total
    """
)

_PAGE_SELECT = f"""
    SELECT
        f.family_id,
        f.created_at,
        f.purpose,
        fs.key AS status_key,
        fs.label AS status_label,
        fs.color AS status_color,
        au.id::text AS assigned_to_id,
        au.username AS assigned_to_username,
        au.email AS assigned_to_email,
        au.first_name AS assigned_to_first_name,
        au.last_name AS assigned_to_last_name,
        ru.id::text AS reviewed_by_id,
        ru.username AS reviewed_by_username,
        ru.email AS reviewed_by_email,
        ru.first_name AS reviewed_by_first_name,
        ru.last_name AS reviewed_by_last_name,
        m.sample_ids,
        (
            SELECT COALESCE(array_agg(fp.project_id::text ORDER BY fp.project_id), '{{}}'::text[])
            FROM family_projects fp
            WHERE fp.family_id = f.id
        ) AS project_ids,
        (
            SELECT jsonb_agg(
                jsonb_build_object(
                    'analysis', NULLIF(analysis.name, ''),
                    'request_id', request.request_id,
                    'signed_version', latest.version,
                    'signed_at', latest.signed_out_at
                )
                ORDER BY analysis.name
            )
            FROM ({_ANALYSES}) AS analysis
            LEFT JOIN family_analysis_requests request
              ON request.family_id = f.id AND request.analysis = analysis.name
            LEFT JOIN LATERAL (
                SELECT signed.version, signed.signed_out_at {_SIGNED_VERSIONS}
                ORDER BY signed.version DESC
                LIMIT 1
            ) AS latest ON TRUE
        ) AS analyses,
        {_IMPORT_INCOMPLETE} AS import_incomplete
"""

_PAGE_FROM = """
    FROM families f
    LEFT JOIN family_statuses fs ON fs.id = f.status_id
    LEFT JOIN users au ON au.id = f.assigned_to_id
    LEFT JOIN users ru ON ru.id = f.reviewed_by_id
    CROSS JOIN LATERAL (
        SELECT
            COALESCE(array_agg(s.sample_id ORDER BY lower(s.sample_id), s.sample_id), '{}'::text[])
                AS sample_ids,
            count(*) AS sample_count
        FROM family_members fm
        JOIN samples s ON s.id = fm.sample_id
        WHERE fm.family_id = f.id AND fm.active
    ) m
"""

# What the filters offer, over every family the caller can see (the filter with only its
# visibility condition bound).
_FILTER_PURPOSES = text(f"SELECT DISTINCT f.purpose FROM families f {_FAMILY_FILTER} ORDER BY f.purpose")

_FILTER_STATUSES = text(
    f"""
    SELECT DISTINCT fs.key, fs.label, fs.color, fs.sort_order
    FROM families f
    JOIN family_statuses fs ON fs.id = f.status_id
    {_FAMILY_FILTER}
    ORDER BY fs.sort_order, fs.label, fs.key
    """
)

_FILTER_PEOPLE = {
    role: text(
        f"""
        SELECT DISTINCT u.id::text AS id, u.username, u.email, u.first_name, u.last_name
        FROM families f
        JOIN users u ON u.id = f.{role}_id
        {_FAMILY_FILTER}
        ORDER BY u.first_name, u.last_name, u.username, u.email
        """
    )
    for role in ("assigned_to", "reviewed_by")
}

_FILTER_ANALYSIS_TYPES = text(
    f"""
    SELECT DISTINCT split_part(analysis.name, '{PREGNANCY_SEPARATOR}', 1) AS analysis_type
    FROM families f
    CROSS JOIN LATERAL ({_ANALYSES}) AS analysis
    {_FAMILY_FILTER}
    AND analysis.name <> ''
    ORDER BY analysis_type
    """
)

_PROJECT_COUNTS = text(
    """
    SELECT
        fp.project_id::text AS project_id,
        count(DISTINCT fp.family_id) AS family_count,
        count(DISTINCT fm.sample_id) FILTER (WHERE fm.active) AS sample_count
    FROM family_projects fp
    LEFT JOIN family_members fm ON fm.family_id = fp.family_id
    WHERE fp.project_id = ANY(CAST(:project_ids AS uuid[]))
    GROUP BY fp.project_id
    """
)

# A project no family is linked to has no counts row.
_NO_FAMILIES = {"family_count": 0, "sample_count": 0}

_PROJECT_EXISTS = text("SELECT 1 FROM projects WHERE id = CAST(:project_id AS uuid)")


@dataclass(frozen=True)
class FamilyCatalogQuery:
    """One request for a page of the catalogue. ``project_id``, ``assigned_to`` and
    ``reviewed_by`` are canonical UUIDs, ``status`` a status key; ``search`` is the term as typed,
    matched once stripped. ``analysis_type`` and ``signout`` hold of one analysis of the family
    together: an unsigned PGT, not a PGT beside an unsigned analysis."""

    page: int
    page_size: int
    search: str = ""
    project_id: str | None = None
    unassigned: bool = False
    purpose: FamilyPurpose | None = None
    status: str | None = None
    assigned_to: str | None = None
    without_assignee: bool = False
    reviewed_by: str | None = None
    analysis_type: str | None = None
    signout: FamilySignoutState | None = None
    import_incomplete: bool = False
    sort: FamilyCatalogSort = "family_id"
    descending: bool = False


def _like_pattern(term: str) -> str | None:
    """The ILIKE pattern that finds ``term`` anywhere, its wildcards escaped with ``!``."""
    term = term.strip()
    if not term:
        return None
    escaped = term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
    return f"%{escaped}%"


# A request with no condition: every family the caller can see (what the filters offer reads).
_EVERY_FAMILY = FamilyCatalogQuery(page=1, page_size=1)


def _visible_project_ids(user: CurrentUser) -> list[str] | None:
    return None if has_superuser_rights(user) else uuid_values(user_metadata_project_ids(user))


def _filter_params(query: FamilyCatalogQuery, user: CurrentUser) -> dict[str, Any]:
    """The parameters of ``_FAMILY_FILTER``: the caller's projects and the query's conditions."""
    return {
        "visible_project_ids": _visible_project_ids(user),
        "project_id": query.project_id,
        "unassigned": query.unassigned,
        "pattern": _like_pattern(query.search),
        "purpose": query.purpose,
        "status": query.status,
        "assigned_to": query.assigned_to,
        "without_assignee": query.without_assignee,
        "reviewed_by": query.reviewed_by,
        "analysis_type": query.analysis_type,
        "signed": None if query.signout is None else query.signout == "signed",
        "import_incomplete": query.import_incomplete,
    }


async def _require_visible_project(session: AsyncSession, project_id: str, user: CurrentUser) -> None:
    """A project outside the caller's projects answers as an unknown one does: 404."""
    if not user_can_access_metadata_projects([project_id], user):
        raise RecordNotVisible("project", "Project not found")
    if (await session.execute(_PROJECT_EXISTS, {"project_id": project_id})).first() is None:
        raise HTTPException(status_code=404, detail="Project not found")


def _row_out(row: dict[str, Any], user: CurrentUser) -> FamilyCatalogRowOut:
    return FamilyCatalogRowOut(
        family_id=row["family_id"],
        created_at=row["created_at"],
        purpose=row["purpose"],
        status=family_status_ref_from_mapping(row),
        assigned_to=user_ref_from_mapping(row, "assigned_to_"),
        reviewed_by=user_ref_from_mapping(row, "reviewed_by_"),
        sample_ids=list(row["sample_ids"]),
        project_ids=[ApiId(project_id) for project_id in visible_metadata_project_ids(row["project_ids"], user)],
        analyses=[FamilyCatalogAnalysisOut.model_validate(analysis) for analysis in row["analyses"]],
        import_incomplete=row["import_incomplete"],
    )


async def list_family_catalog_page(
    session: AsyncSession, query: FamilyCatalogQuery, user: CurrentUser
) -> FamilyCatalogPageOut:
    """One page of the families the caller can see that match ``query``, in its order, family ID
    breaking ties, with the totals of every match."""
    if query.project_id is not None:
        await _require_visible_project(session, query.project_id, user)
    params = _filter_params(query, user)
    totals = (await session.execute(_TOTALS, params)).mappings().one()
    direction = "DESC" if query.descending else "ASC"
    page = text(
        f"{_PAGE_SELECT} {_PAGE_FROM} {_FAMILY_FILTER} "
        f"ORDER BY {_SORT_EXPRESSIONS[query.sort]} {direction}, f.family_id {direction} "
        "LIMIT :limit OFFSET :offset"
    )
    result = await session.execute(
        page,
        {**params, "limit": int(query.page_size), "offset": int((query.page - 1) * query.page_size)},
    )
    return FamilyCatalogPageOut(
        total=totals["total"],
        sample_total=totals["sample_total"],
        page=query.page,
        page_size=query.page_size,
        items=[_row_out(dict(row), user) for row in result.mappings().all()],
    )


async def list_family_catalog_filters(session: AsyncSession, user: CurrentUser) -> FamilyCatalogFiltersOut:
    """Each purpose, status, assignee and reviewer of at least one family the caller can see, and
    each analysis type one of them holds."""
    params = _filter_params(_EVERY_FAMILY, user)
    purposes = (await session.execute(_FILTER_PURPOSES, params)).scalars().all()
    statuses = (await session.execute(_FILTER_STATUSES, params)).mappings().all()
    people = {
        role: [UserRefOut.model_validate(row) for row in (await session.execute(statement, params)).mappings().all()]
        for role, statement in _FILTER_PEOPLE.items()
    }
    analysis_types = (await session.execute(_FILTER_ANALYSIS_TYPES, params)).scalars().all()
    return FamilyCatalogFiltersOut(
        purposes=list(purposes),
        statuses=[FamilyStatusRef.model_validate(row) for row in statuses],
        assigned_to=people["assigned_to"],
        reviewed_by=people["reviewed_by"],
        analysis_types=list(analysis_types),
    )


async def list_project_catalog(session: AsyncSession, user: CurrentUser) -> list[ProjectCatalogOut]:
    """The caller's projects (a superuser's: every project), each with its family and sample
    counts."""
    project_ids = None if has_superuser_rights(user) else unique_strings(user.metadata_project_ids)
    rows = await fetch_project_mappings(session, project_ids=project_ids)
    counts_result = await session.execute(
        _PROJECT_COUNTS, {"project_ids": uuid_values([row["id"] for row in rows])}
    )
    counts: dict[str, Any] = {row["project_id"]: row for row in counts_result.mappings().all()}
    return [
        ProjectCatalogOut(
            id=row["id"],
            name=row["name"],
            description=row.get("description"),
            species_id=row["species_id"],
            assembly_id=row["assembly_id"],
            user_ids=[ApiId(user_id) for user_id in unique_strings(row.get("user_ids"))],
            reader_user_ids=[ApiId(user_id) for user_id in unique_strings(row.get("reader_user_ids"))],
            read_only=not user_can_change_metadata_projects([row["id"]], user),
            metadata=dict_or_empty(row.get("metadata")),
            species_name=row["species_name"],
            assembly_name=row["assembly_name"],
            assembly_version=row["assembly_version"],
            assembly_validated=is_validated_assembly(row["assembly_name"]),
            family_count=counts.get(row["id"], _NO_FAMILIES)["family_count"],
            sample_count=counts.get(row["id"], _NO_FAMILIES)["sample_count"],
        )
        for row in rows
    ]
