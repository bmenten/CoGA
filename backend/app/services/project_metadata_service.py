"""Species, reference assembly, and project metadata repository."""

from __future__ import annotations

from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import ApiId, AssemblyOut, ProjectOut, SpeciesOut
from .access_control import ANALYST, READER, unique_strings
from .small_variant_review_tags import deactivate_project_tag_definitions
from .stored_values import dict_or_empty
from .user_account_service import _lock_project_memberships


def _api_id_list(values: Iterable[Any] | None) -> list[ApiId]:
    return [ApiId(value) for value in unique_strings(values)]

def _species_out_from_mapping(mapping: dict[str, Any]) -> SpeciesOut:
    return SpeciesOut(
        id=ApiId(str(mapping["id"])),
        name=mapping["name"],
        common_name=mapping["common_name"],
        tax_id=int(mapping["tax_id"]),
    )


def _assembly_out_from_mapping(mapping: dict[str, Any]) -> AssemblyOut:
    return AssemblyOut(
        id=ApiId(str(mapping["id"])),
        species_id=ApiId(str(mapping["species_id"])),
        assembly_name=mapping["assembly_name"],
        version=mapping["version"],
        release_date=mapping["release_date"],
    )


def _project_out_from_mapping(mapping: dict[str, Any]) -> ProjectOut:
    return ProjectOut(
        id=ApiId(str(mapping["id"])),
        name=mapping["name"],
        description=mapping.get("description"),
        species_id=ApiId(str(mapping["species_id"])),
        assembly_id=ApiId(str(mapping["assembly_id"])),
        user_ids=_api_id_list(mapping.get("user_ids")),
        reader_user_ids=_api_id_list(mapping.get("reader_user_ids")),
        metadata=dict_or_empty(mapping.get("metadata")),
    )


# A project with its species, its assembly and the users that can use it.
_PROJECT_SELECT = """SELECT
                p.id::text AS id,
                p.name,
                p.description,
                p.species_id::text AS species_id,
                p.assembly_id::text AS assembly_id,
                p.metadata,
                s.name AS species_name,
                a.assembly_name,
                a.version AS assembly_version,
                COALESCE(
                    ARRAY_AGG(DISTINCT pu.user_id::text)
                    FILTER (WHERE pu.user_id IS NOT NULL),
                    '{}'::text[]
                ) AS user_ids,
                COALESCE(
                    ARRAY_AGG(DISTINCT pu.user_id::text)
                    FILTER (WHERE pu.user_id IS NOT NULL AND pu.access_level = 'reader'),
                    '{}'::text[]
                ) AS reader_user_ids
            FROM projects p
            JOIN species s ON s.id = p.species_id
            JOIN assemblies a ON a.id = p.assembly_id
            LEFT JOIN project_users pu ON pu.project_id = p.id"""

_SPECIES_COLUMNS = "id::text AS id, name, common_name, tax_id"
_ASSEMBLY_COLUMNS = "id::text AS id, species_id::text AS species_id, assembly_name, version, release_date"


async def list_species_records(session: AsyncSession) -> list[SpeciesOut]:
    result = await session.execute(
        text(
            f"""
            SELECT {_SPECIES_COLUMNS}
            FROM species
            ORDER BY lower(name)
            """
        )
    )
    return [_species_out_from_mapping(dict(row)) for row in result.mappings().all()]


async def create_species_record(
    session: AsyncSession,
    *,
    name: str,
    common_name: str,
    tax_id: int,
) -> SpeciesOut:
    existing = await session.execute(
        text("SELECT id FROM species WHERE name = :name OR tax_id = :tax_id"),
        {"name": name, "tax_id": tax_id},
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Species already exists")

    created = await session.execute(
        text(
            """
            INSERT INTO species (name, common_name, tax_id)
            VALUES (:name, :common_name, :tax_id)
            RETURNING id::text AS id, name, common_name, tax_id
            """
        ),
        {"name": name, "common_name": common_name, "tax_id": tax_id},
    )
    await session.commit()
    return _species_out_from_mapping(dict(created.mappings().one()))


async def get_species_mapping(session: AsyncSession, species_id: str) -> dict[str, Any]:
    result = await session.execute(
        text(
            f"""
            SELECT {_SPECIES_COLUMNS}
            FROM species
            WHERE id = CAST(:species_id AS uuid)
            """
        ),
        {"species_id": species_id},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Species not found")
    return dict(row)


async def get_assembly_mapping(session: AsyncSession, assembly_id: str) -> dict[str, Any]:
    result = await session.execute(
        text(
            f"""
            SELECT {_ASSEMBLY_COLUMNS}
            FROM assemblies
            WHERE id = CAST(:assembly_id AS uuid)
            """
        ),
        {"assembly_id": assembly_id},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Assembly not found")
    return dict(row)


async def list_assembly_records(session: AsyncSession) -> list[AssemblyOut]:
    result = await session.execute(
        text(
            f"""
            SELECT {_ASSEMBLY_COLUMNS}
            FROM assemblies
            ORDER BY assembly_name
            """
        )
    )
    return [_assembly_out_from_mapping(dict(row)) for row in result.mappings().all()]


async def create_assembly_record(
    session: AsyncSession,
    *,
    species_id: str,
    assembly_name: str,
    version: str,
    release_date: Any,
) -> AssemblyOut:
    """An assembly is its name (``assemblies.assembly_name`` is unique): 409 when one of that
    name exists, whatever its species or version."""
    await get_species_mapping(session, species_id)
    created = (
        await session.execute(
            text(
                """
                INSERT INTO assemblies (species_id, assembly_name, version, release_date)
                VALUES (CAST(:species_id AS uuid), :assembly_name, :version, :release_date)
                ON CONFLICT (assembly_name) DO NOTHING
                RETURNING id::text AS id, species_id::text AS species_id, assembly_name, version, release_date
                """
            ),
            {
                "species_id": species_id,
                "assembly_name": assembly_name,
                "version": version,
                "release_date": release_date,
            },
        )
    ).mappings().first()
    if created is None:
        await session.rollback()
        raise HTTPException(status_code=409, detail=f"An assembly named {assembly_name} already exists")
    await session.commit()
    return _assembly_out_from_mapping(dict(created))


async def _validate_project_user_ids(session: AsyncSession, user_ids: list[str]) -> list[str]:
    deduped = list(dict.fromkeys(user_ids))
    if not deduped:
        return []
    stmt = text("SELECT id::text AS id FROM users WHERE id IN :user_ids").bindparams(
        uuid_list_bindparam("user_ids")
    )
    result = await session.execute(stmt, {"user_ids": uuid_values(deduped)})
    found = {str(row.id) for row in result}
    if len(found) != len(deduped):
        raise HTTPException(status_code=404, detail="One or more users were not found")
    return deduped


async def _validate_species_and_assembly(
    session: AsyncSession,
    species_id: str,
    assembly_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    species = await get_species_mapping(session, species_id)
    assembly = await get_assembly_mapping(session, assembly_id)
    if assembly["species_id"] != species["id"]:
        raise HTTPException(status_code=404, detail="Assembly not found")
    return species, assembly


def _project_reader_ids(user_ids: list[str], reader_user_ids: list[str]) -> list[str]:
    """The readers among a project's members, refused unless each one is a member."""
    readers = list(dict.fromkeys(reader_user_ids))
    outsiders = [user_id for user_id in readers if user_id not in set(user_ids)]
    if outsiders:
        raise HTTPException(
            status_code=400,
            detail="A reader must be a member of the project: add them to its users too",
        )
    return readers


async def _set_project_user_links(
    session: AsyncSession,
    project_id: str,
    user_ids: list[str],
    reader_user_ids: list[str],
) -> None:
    """Make these users the project's members: the readers among them read its records, the
    others are analysts, who read and change them."""
    readers = set(_project_reader_ids(user_ids, reader_user_ids))
    await session.execute(
        text("DELETE FROM project_users WHERE project_id = CAST(:project_id AS uuid)"),
        {"project_id": project_id},
    )
    if not user_ids:
        return
    for user_id in user_ids:
        await session.execute(
            text(
                """
                INSERT INTO project_users (project_id, user_id, access_level)
                VALUES (CAST(:project_id AS uuid), CAST(:user_id AS uuid), :access_level)
                ON CONFLICT DO NOTHING
                """
            ),
            {
                "project_id": project_id,
                "user_id": user_id,
                "access_level": READER if user_id in readers else ANALYST,
            },
        )


async def fetch_project_mappings(
    session: AsyncSession,
    *,
    project_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    if project_ids is None:
        result = await session.execute(
            text(
                f"""
                {_PROJECT_SELECT}
                GROUP BY p.id, s.name, a.assembly_name, a.version
                ORDER BY lower(p.name)
                """
            )
        )
    else:
        if not project_ids:
            return []
        stmt = text(
            f"""
            {_PROJECT_SELECT}
            WHERE p.id IN :project_ids
            GROUP BY p.id, s.name, a.assembly_name, a.version
            ORDER BY lower(p.name)
            """
        ).bindparams(uuid_list_bindparam("project_ids"))
        result = await session.execute(stmt, {"project_ids": uuid_values(project_ids)})
    return [dict(row) for row in result.mappings().all()]


async def _fetch_project_mapping(session: AsyncSession, project_id: str) -> dict[str, Any]:
    rows = await fetch_project_mappings(session, project_ids=[project_id])
    if not rows:
        raise HTTPException(status_code=404, detail="Project not found")
    return rows[0]


async def create_project_record(
    session: AsyncSession,
    *,
    name: str,
    description: str | None,
    species_id: str,
    assembly_id: str,
    user_ids: list[str],
    reader_user_ids: list[str],
) -> ProjectOut:
    await _lock_project_memberships(session)
    await _validate_species_and_assembly(session, species_id, assembly_id)
    validated_user_ids = await _validate_project_user_ids(session, user_ids)
    reader_ids = _project_reader_ids(validated_user_ids, reader_user_ids)

    existing = await session.execute(
        text("SELECT id FROM projects WHERE name = :name"),
        {"name": name},
    )
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=409, detail="Project already exists")

    created = await session.execute(
        text(
            """
            INSERT INTO projects (name, description, species_id, assembly_id, metadata)
            VALUES (:name, :description, CAST(:species_id AS uuid), CAST(:assembly_id AS uuid), '{}'::jsonb)
            RETURNING id::text
            """
        ),
        {
            "name": name,
            "description": description,
            "species_id": species_id,
            "assembly_id": assembly_id,
        },
    )
    project_id = str(created.scalar_one())
    await _set_project_user_links(session, project_id, validated_user_ids, reader_ids)
    await session.commit()
    return _project_out_from_mapping(await _fetch_project_mapping(session, project_id))


async def update_project_record(
    session: AsyncSession,
    *,
    project_id: str,
    name: str | None,
    description: str | None,
    species_id: str | None,
    assembly_id: str | None,
    user_ids: list[str] | None,
    reader_user_ids: list[str] | None,
) -> ProjectOut:
    # Before the members are read: an account's save on Users may change them meanwhile.
    await _lock_project_memberships(session)
    existing = await _fetch_project_mapping(session, project_id)

    updates: dict[str, Any] = {}
    if name is not None:
        name_lookup = await session.execute(
            text("SELECT id::text AS id FROM projects WHERE name = :name"),
            {"name": name},
        )
        existing_name_match = name_lookup.mappings().first()
        if existing_name_match is not None and existing_name_match["id"] != project_id:
            raise HTTPException(status_code=409, detail="Project already exists")
        updates["name"] = name
    if description is not None:
        updates["description"] = description
    if species_id is not None or assembly_id is not None:
        if not species_id or not assembly_id:
            raise HTTPException(
                status_code=400,
                detail="Species and assembly must be updated together",
            )
        await _validate_species_and_assembly(session, species_id, assembly_id)
        updates["species_id"] = species_id
        updates["assembly_id"] = assembly_id

    if updates:
        set_clause = []
        params: dict[str, Any] = {"project_id": project_id}
        for index, (field, value) in enumerate(updates.items()):
            placeholder = f"value_{index}"
            if field in {"species_id", "assembly_id"}:
                set_clause.append(f"{field} = CAST(:{placeholder} AS uuid)")
            else:
                set_clause.append(f"{field} = :{placeholder}")
            params[placeholder] = value
        await session.execute(
            text(f"UPDATE projects SET {', '.join(set_clause)} WHERE id = CAST(:project_id AS uuid)"),
            params,
        )

    validated_user_ids = (
        await _validate_project_user_ids(session, user_ids)
        if user_ids is not None
        else unique_strings(existing.get("user_ids"))
    )
    # Without a reader list, each member keeps their level and one added is an analyst.
    reader_ids = (
        _project_reader_ids(validated_user_ids, reader_user_ids)
        if reader_user_ids is not None
        else [
            user_id
            for user_id in unique_strings(existing.get("reader_user_ids"))
            if user_id in set(validated_user_ids)
        ]
    )
    await _set_project_user_links(session, project_id, validated_user_ids, reader_ids)
    await session.commit()
    return _project_out_from_mapping(await _fetch_project_mapping(session, project_id))


def _project_families_refusal(families: int) -> str:
    """Why a project linked to ``families`` families is not deleted, for the administrator."""
    held = "1 family is" if families == 1 else f"{families} families are"
    each = "it" if families == 1 else "each"
    return (
        f"{held} linked to this project. Move {each} to other projects, or to none, or delete "
        f"{'it' if families == 1 else 'them'} in Admin → Family & sample data first: a family's "
        "small and structural variants are stored per project, and would stay behind under "
        "the deleted one."
    )


async def delete_project_record(session: AsyncSession, *, project_id: str) -> None:
    """Delete an administrator's project that no family is linked to; refused (409) while one is.

    A family's small and structural variants are stored once per project it is linked to, and
    the deletion would drop the links (``ON DELETE CASCADE``) but leave the rows under the
    deleted project, where none of the family's reads looks: a family in no other project
    would show none (the owner's decision, 2026-11-10). A change of the family's projects
    moves its rows (``update_family_project_assignments``), so each family is moved, or
    deleted, first.
    """
    # Its memberships go with it: not while an account's save gives access to it.
    await _lock_project_memberships(session)
    await _fetch_project_mapping(session, project_id)
    # The project's row is locked before its families are counted: a link to it being written
    # holds a share lock on the row (its foreign-key check) and commits before the count, and
    # one written after waits for the deletion, then finds no project.
    await session.execute(
        text("SELECT 1 FROM projects WHERE id = CAST(:project_id AS uuid) FOR UPDATE"),
        {"project_id": project_id},
    )
    families = (
        await session.execute(
            text("SELECT count(*) FROM family_projects WHERE project_id = CAST(:project_id AS uuid)"),
            {"project_id": project_id},
        )
    ).scalar_one()
    if families:
        raise HTTPException(status_code=409, detail=_project_families_refusal(int(families)))
    # Its review tags stay, deactivated, and the deletion detaches them: the
    # reviews, signed records and audit events that hold a tag's key keep reading it as
    # that tag, and no new tag takes the key. One transaction, so neither goes alone.
    await deactivate_project_tag_definitions(session, project_id=project_id)
    await session.execute(
        text("DELETE FROM projects WHERE id = CAST(:project_id AS uuid)"),
        {"project_id": project_id},
    )
    await session.commit()
