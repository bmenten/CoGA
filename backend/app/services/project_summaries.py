"""The projects a user can see, without their families: what the pickers, the breadcrumbs and
a family page's reference read (``GET /projects/summaries``). The catalogue's project list, with
members and counts, is ``family_catalog.list_project_catalog``."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_values
from ..schemas import ProjectSummaryOut
from .access_control import (
    CurrentUser,
    has_superuser_rights,
    user_can_change_metadata_projects,
    user_metadata_project_ids,
)
from .assembly_scope import is_validated_assembly

_SELECT = """
    SELECT
        p.id::text AS id,
        p.name,
        s.name AS species_name,
        p.assembly_id::text AS assembly_id,
        a.assembly_name,
        a.version AS assembly_version
    FROM projects p
    JOIN species s ON s.id = p.species_id
    JOIN assemblies a ON a.id = p.assembly_id
"""
_ORDER = "ORDER BY lower(p.name)"
_EVERY_PROJECT = text(f"{_SELECT} {_ORDER}")
_MEMBER_PROJECTS = text(f"{_SELECT} WHERE p.id = ANY(CAST(:project_ids AS uuid[])) {_ORDER}")


async def list_project_summaries(session: AsyncSession, user: CurrentUser) -> list[ProjectSummaryOut]:
    """A superuser's are every project; anyone else's the projects they are a member of."""
    if has_superuser_rights(user):
        result = await session.execute(_EVERY_PROJECT)
    else:
        project_ids = uuid_values(user_metadata_project_ids(user))
        result = await session.execute(_MEMBER_PROJECTS, {"project_ids": project_ids})
    return [
        ProjectSummaryOut(
            id=row["id"],
            name=row["name"],
            species_name=row["species_name"],
            assembly_id=row["assembly_id"],
            assembly_name=row["assembly_name"],
            assembly_version=row["assembly_version"],
            assembly_validated=is_validated_assembly(row["assembly_name"]),
            read_only=not user_can_change_metadata_projects([row["id"]], user),
        )
        for row in result.mappings().all()
    ]
