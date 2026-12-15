from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Iterable, Literal

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import (
    SmallVariantTagDefinitionCreate,
    SmallVariantTagDefinitionOut,
    SmallVariantTagDefinitionUpdate,
)
from .access_control import CurrentUser, RecordNotVisible, has_superuser_rights
from .stored_values import unique_strings as _string_list


DEFAULT_SMALL_VARIANT_TAGS: list[dict[str, str]] = [
    {
        "key": "review",
        "label": "Review",
        "group": "collaboration",
        "color": "#2563eb",
        "sort_order": "10",
        "description": "Marked for active analyst review.",
    },
    {
        "key": "send_for_validation",
        "label": "Send for validation",
        "group": "collaboration",
        "color": "#b7791f",
        "sort_order": "20",
        "description": "Needs orthogonal validation or confirmation.",
    },
    {
        "key": "validated",
        "label": "Validated",
        "group": "collaboration",
        "color": "#2f855a",
        "sort_order": "30",
        "description": "Variant has been validated successfully.",
    },
    {
        "key": "validation_not_confirmed",
        "label": "Validation did not confirm",
        "group": "collaboration",
        "color": "#7c2034",
        "sort_order": "40",
        "description": "Follow-up validation did not confirm the call.",
    },
    {
        "key": "confident_ar_single_hit",
        "label": "Confident AR single hit",
        "group": "collaboration",
        "color": "#7c3aed",
        "sort_order": "50",
        "description": "Strong recessive single-hit candidate kept for follow-up.",
    },
    {
        "key": "excluded",
        "label": "Excluded",
        "group": "collaboration",
        "color": "#6b7280",
        "sort_order": "60",
        "description": "Reviewed and excluded from reporting. Add a note with the reason.",
    },
    {
        "key": "report",
        "label": "Report",
        "group": "collaboration",
        "color": "#0f766e",
        "sort_order": "70",
        "description": "Selected for the clinical report. Appears on the family report template.",
    },
    {
        "key": "acmg_class_5",
        "label": "Pathogenic - class 5",
        "group": "classification",
        "color": "#b42318",
        "sort_order": "110",
        "description": "ACMG/AMP class 5 pathogenic classification.",
    },
    {
        "key": "acmg_class_4",
        "label": "Likely pathogenic - class 4",
        "group": "classification",
        "color": "#ea580c",
        "sort_order": "120",
        "description": "ACMG/AMP class 4 likely pathogenic classification.",
    },
    {
        "key": "acmg_class_3",
        "label": "VUS - class 3",
        "group": "classification",
        "color": "#db2777",
        "sort_order": "130",
        "description": "ACMG/AMP class 3 variant of uncertain significance.",
    },
    {
        "key": "acmg_class_2",
        "label": "Likely benign - class 2",
        "group": "classification",
        "color": "#7dd3fc",
        "sort_order": "140",
        "description": "ACMG/AMP class 2 likely benign classification.",
    },
    {
        "key": "acmg_class_1",
        "label": "Benign - class 1",
        "group": "classification",
        "color": "#2563eb",
        "sort_order": "150",
        "description": "ACMG/AMP class 1 benign classification.",
    },
    # The VUS temperature, one tier per point of the VUS band (``acmg_points.vus_tier_for_points``).
    {
        "key": "acmg_vus_hot",
        "label": "VUS — hot",
        "group": "classification",
        "color": "#e11d48",
        "sort_order": "131",
        "description": "VUS of 5 points, one short of likely pathogenic (posterior 81–90%): hot.",
    },
    {
        "key": "acmg_vus_warm",
        "label": "VUS — warm",
        "group": "classification",
        "color": "#f97316",
        "sort_order": "132",
        "description": "VUS of 4 points (posterior 67.5–81%): warm.",
    },
    {
        "key": "acmg_vus_tepid",
        "label": "VUS — tepid",
        "group": "classification",
        "color": "#eab308",
        "sort_order": "133",
        "description": "VUS of 3 points (posterior 50–67.5%): tepid.",
    },
    {
        "key": "acmg_vus_cool",
        "label": "VUS — cool",
        "group": "classification",
        "color": "#2dd4bf",
        "sort_order": "134",
        "description": "VUS of 2 points (posterior 32.5–50%): cool.",
    },
    {
        "key": "acmg_vus_cold",
        "label": "VUS — cold",
        "group": "classification",
        "color": "#38bdf8",
        "sort_order": "135",
        "description": "VUS of 1 point (posterior 19–32.5%): cold.",
    },
    {
        "key": "acmg_vus_ice_cold",
        "label": "VUS — ice cold",
        "group": "classification",
        "color": "#bae6fd",
        "sort_order": "136",
        "description": "VUS of 0 points, at the prior (posterior 10–19%): ice cold.",
    },
    {
        "key": "secondary_finding",
        "label": "Secondary finding",
        "group": "classification",
        "color": "#d4a017",
        "sort_order": "160",
        "description": "Potential ACMG secondary finding or incidental reportable finding.",
    },
]


DEFAULT_SMALL_VARIANT_TAG_KEYS = {entry["key"] for entry in DEFAULT_SMALL_VARIANT_TAGS}


def _label_slug(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")


def _slugify_tag(label: str) -> str:
    cleaned = _label_slug(label)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Tag label does not contain usable characters")
    return cleaned


# A custom tag must not read as a built-in one, by the built-in's key ("acmg_class_5") or by
# its label ("Pathogenic - class 5").
_BUILT_IN_TAG_SLUGS = DEFAULT_SMALL_VARIANT_TAG_KEYS | {
    _label_slug(entry["label"]) for entry in DEFAULT_SMALL_VARIANT_TAGS
}


def _refuse_a_built_in_label(slug: str) -> None:
    if slug in _BUILT_IN_TAG_SLUGS:
        raise HTTPException(status_code=409, detail="That tag label conflicts with a built-in variant tag")


async def _lock_tag_definitions(session: AsyncSession) -> None:
    """One write of the tag definitions at a time, until this transaction ends.

    The label and key checks of a create or an edit then see every earlier write: two
    admins creating one label at once get one tag and a 409, not two tags that read alike.
    """
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": "small_variant_tag_definitions"},
    )


async def _refuse_a_label_in_use(session: AsyncSession, *, slug: str, tag_id: str | None = None) -> None:
    """Refuse a label that reads as another active tag's: the two could not be told apart.

    Labels compare by their slug, so case, spacing and punctuation do not make them differ.
    A deleted tag's label may be used again; the new tag gets a key of its own.
    """
    result = await session.execute(
        text(
            """
            SELECT id::text AS id, label
            FROM small_variant_tag_definitions
            WHERE is_active = TRUE
            """
        )
    )
    for row in result.mappings().all():
        if row["id"] != tag_id and _label_slug(str(row["label"])) == slug:
            raise HTTPException(status_code=409, detail="A variant tag with that label already exists")


async def _free_tag_key(session: AsyncSession, slug: str) -> str:
    """The key of a new tag: its label's slug, numbered when another tag holds that key.

    A tag keeps its key for good (an edit changes its label only, a delete deactivates it),
    so the slug of a new label can be the key of a tag since renamed or deleted. The new tag
    then gets the first free numbered key: it never takes over the other tag's reviews.
    """
    result = await session.execute(
        text(
            """
            SELECT key
            FROM small_variant_tag_definitions
            WHERE key = :slug OR starts_with(key, :prefix)
            """
        ),
        {"slug": slug, "prefix": f"{slug}_"},
    )
    taken = {str(row["key"]) for row in result.mappings().all()} | DEFAULT_SMALL_VARIANT_TAG_KEYS
    key, number = slug, 2
    while key in taken:
        key = f"{slug}_{number}"
        number += 1
    return key


def _normalize_hex_color(color: str | None) -> str:
    value = str(color or "").strip().lower()
    if not re.fullmatch(r"#[0-9a-f]{6}", value):
        raise HTTPException(status_code=400, detail="Tag color must be a 6-digit hex code")
    return value


def _tag_group(value: str | None) -> Literal["collaboration", "classification", "custom"]:
    if value == "collaboration":
        return "collaboration"
    if value == "classification":
        return "classification"
    return "custom"


def _preset_tag_definitions() -> list[SmallVariantTagDefinitionOut]:
    return [
        SmallVariantTagDefinitionOut(
            key=entry["key"],
            label=entry["label"],
            description=entry.get("description"),
            group=_tag_group(entry.get("group")),
            color=entry.get("color", "#5b6b79"),
            sort_order=int(entry.get("sort_order", "500")),
            scope="system",
            is_custom=False,
        )
        for entry in DEFAULT_SMALL_VARIANT_TAGS
    ]


def _serialize_custom_tag_definition_row(row: dict[str, Any]) -> SmallVariantTagDefinitionOut:
    scope = str(row.get("scope") or "global")
    project_id = str(row["project_id"]) if row.get("project_id") else None
    shared_project_ids = [
        project for project in _string_list(row.get("shared_project_ids")) if project != project_id
    ]
    return SmallVariantTagDefinitionOut(
        key=row["key"],
        label=row["label"],
        description=row.get("description"),
        group=row.get("group", "custom"),
        color=row.get("color", "#5b6b79"),
        sort_order=int(row.get("sort_order", 500)),
        scope="project" if scope == "project" else "global",
        project_id=project_id,
        shared_project_ids=shared_project_ids,
        is_custom=True,
        is_active=bool(row.get("is_active", True)),
    )


def _normalize_project_scope_ids(project_ids: Iterable[str] | None) -> list[str]:
    normalized: list[str] = []
    for project_id in project_ids or []:
        candidate = str(project_id).strip()
        if not candidate:
            continue
        canonical = require_uuid(candidate, f"Invalid project id: {candidate}")
        if canonical not in normalized:
            normalized.append(canonical)
    return normalized


async def _ensure_projects_visible(
    session: AsyncSession,
    *,
    project_ids: Iterable[str],
    user: CurrentUser,
) -> list[str]:
    normalized = _normalize_project_scope_ids(project_ids)
    if not normalized:
        return []

    if not has_superuser_rights(user):
        visible = set(_string_list(getattr(user, "metadata_project_ids", [])))
        unauthorized = [project_id for project_id in normalized if project_id not in visible]
        if unauthorized:
            raise RecordNotVisible("project", "Project not found")

    result = await session.execute(
        text(
            """
            SELECT id::text AS id
            FROM projects
            WHERE id IN :project_ids
            """
        ).bindparams(bindparam("project_ids", expanding=True)),
        {"project_ids": normalized},
    )
    existing = {str(row["id"]) for row in result.mappings().all()}
    missing = [project_id for project_id in normalized if project_id not in existing]
    if missing:
        raise HTTPException(status_code=400, detail="One or more selected projects do not exist")
    return normalized


async def list_small_variant_tag_definitions(
    session: AsyncSession,
    *,
    family_uuid: str,
    project_ids: list[str],
    project_id: str | None = None,
    include_all_project_tags: bool = False,
    include_inactive: bool = False,
    include_held_by_family: bool = False,
) -> list[SmallVariantTagDefinitionOut]:
    """The built-in tags, then the custom tags the given projects may use.

    ``include_inactive`` adds the deleted custom tags of the same scope, flagged inactive, so
    the reviews that still hold one can show it by its label. A review save checks the tags
    it adds against the active tags only: a deleted tag is never added again.

    ``include_held_by_family`` (with ``include_inactive``; the family's own tag list) adds,
    after them, each custom tag the family's own reviews hold that the scope does not list,
    flagged inactive whatever its state, without the projects it belongs to: a tag of a
    project the family left, or of a deleted project, so the reviews show its label and
    colour, never its bare key. No tag the family's reviews do not hold is added.
    """
    activity = {"include_inactive": include_inactive}
    listed = await _list_scoped_tag_definitions(
        session,
        project_ids=project_ids,
        project_id=project_id,
        include_all_project_tags=include_all_project_tags,
        activity=activity,
    )
    if include_inactive and include_held_by_family and family_uuid:
        listed_keys = {tag.key for tag in listed}
        listed += [
            tag
            for tag in await _tag_definitions_held_by_family(session, family_uuid=family_uuid)
            if tag.key not in listed_keys
        ]
    return listed


# Each custom tag a family's reviews hold: the small-variant reviews' own and compound-het pair
# tags, the SV reviews' and the repeat and Paraphase reviews'. A value that is no list adds none.
_FAMILY_HELD_TAG_DEFINITIONS = """
    WITH held(tags) AS (
        SELECT r.tags FROM small_variant_reviews r WHERE r.family_id = CAST(:family_uuid AS uuid)
        UNION ALL
        SELECT r.compound_het_tags FROM small_variant_reviews r WHERE r.family_id = CAST(:family_uuid AS uuid)
        UNION ALL
        SELECT r.tags FROM structural_variant_reviews r WHERE r.family_id = CAST(:family_uuid AS uuid)
        UNION ALL
        SELECT r.tags FROM repeat_expansion_reviews r WHERE r.family_id = CAST(:family_uuid AS uuid)
        UNION ALL
        SELECT r.tags FROM paraphase_reviews r WHERE r.family_id = CAST(:family_uuid AS uuid)
    )
    SELECT
        d.key,
        d.label,
        d.description,
        d.scope,
        d."group",
        d.color,
        d.sort_order
    FROM small_variant_tag_definitions d
    WHERE d.key IN (
        SELECT jsonb_array_elements_text(
            CASE WHEN jsonb_typeof(held.tags) = 'array' THEN held.tags ELSE '[]'::jsonb END
        )
        FROM held
    )
    ORDER BY d."group", d.sort_order, lower(d.label)
"""


async def _tag_definitions_held_by_family(
    session: AsyncSession, *, family_uuid: str
) -> list[SmallVariantTagDefinitionOut]:
    """The custom tags the family's own reviews hold, each flagged inactive, without projects."""
    result = await session.execute(
        text(_FAMILY_HELD_TAG_DEFINITIONS),
        {"family_uuid": require_uuid(family_uuid, "Invalid family id")},
    )
    # The projects a tag belongs to are other projects' business: only the tag is shown.
    return [
        _serialize_custom_tag_definition_row(
            {**dict(row), "project_id": None, "shared_project_ids": [], "is_active": False}
        )
        for row in result.mappings().all()
    ]


async def _list_scoped_tag_definitions(
    session: AsyncSession,
    *,
    project_ids: list[str],
    project_id: str | None,
    include_all_project_tags: bool,
    activity: dict[str, bool],
) -> list[SmallVariantTagDefinitionOut]:
    if include_all_project_tags:
        result = await session.execute(
            text(
                """
                SELECT
                    d.key,
                    d.label,
                    d.description,
                    d.scope,
                    d.project_id::text AS project_id,
                    d."group",
                    d.color,
                    d.sort_order,
                    d.is_active,
                    COALESCE(
                        ARRAY_AGG(DISTINCT l.project_id::text) FILTER (WHERE l.project_id IS NOT NULL),
                        '{}'::text[]
                    ) AS shared_project_ids
                FROM small_variant_tag_definitions d
                LEFT JOIN small_variant_tag_definition_project_links l ON l.tag_id = d.id
                WHERE (d.is_active OR CAST(:include_inactive AS boolean))
                GROUP BY d.id
                ORDER BY d."group", d.sort_order, lower(d.label)
                """
            ),
            activity,
        )
        custom_tags = [_serialize_custom_tag_definition_row(dict(row)) for row in result.mappings().all()]
        return _preset_tag_definitions() + custom_tags

    target_project_ids = _normalize_project_scope_ids([project_id] if project_id else project_ids)
    if target_project_ids:
        result = await session.execute(
            text(
                """
                SELECT
                    d.key,
                    d.label,
                    d.description,
                    d.scope,
                    d.project_id::text AS project_id,
                    d."group",
                    d.color,
                    d.sort_order,
                    d.is_active,
                    COALESCE(
                        ARRAY_AGG(DISTINCT l.project_id::text) FILTER (WHERE l.project_id IS NOT NULL),
                        '{}'::text[]
                    ) AS shared_project_ids
                FROM small_variant_tag_definitions d
                LEFT JOIN small_variant_tag_definition_project_links l ON l.tag_id = d.id
                WHERE (d.is_active OR CAST(:include_inactive AS boolean))
                  AND (
                    d.scope = 'global'
                    OR (
                        d.scope = 'project'
                        AND (
                            d.project_id IN :project_ids
                            OR EXISTS (
                                SELECT 1
                                FROM small_variant_tag_definition_project_links x
                                WHERE x.tag_id = d.id
                                  AND x.project_id IN :project_ids
                            )
                        )
                    )
                  )
                GROUP BY d.id
                ORDER BY d."group", d.sort_order, lower(d.label)
                """
            ).bindparams(bindparam("project_ids", expanding=True)),
            {"project_ids": target_project_ids, **activity},
        )
    else:
        result = await session.execute(
            text(
                """
                SELECT
                    d.key,
                    d.label,
                    d.description,
                    d.scope,
                    d.project_id::text AS project_id,
                    d."group",
                    d.color,
                    d.sort_order,
                    d.is_active,
                    '{}'::text[] AS shared_project_ids
                FROM small_variant_tag_definitions d
                WHERE (d.is_active OR CAST(:include_inactive AS boolean))
                  AND d.scope = 'global'
                ORDER BY d."group", d.sort_order, lower(d.label)
                """
            ),
            activity,
        )
    custom_tags = [_serialize_custom_tag_definition_row(dict(row)) for row in result.mappings().all()]
    return _preset_tag_definitions() + custom_tags


async def create_small_variant_tag_definition(
    session: AsyncSession,
    *,
    payload: SmallVariantTagDefinitionCreate,
    user: CurrentUser,
    default_project_id: str | None = None,
) -> SmallVariantTagDefinitionOut:
    if not has_superuser_rights(user):
        raise HTTPException(status_code=403, detail="Only superusers and admins can create variant tags")
    slug = _slugify_tag(payload.label)
    _refuse_a_built_in_label(slug)

    await _lock_tag_definitions(session)
    await _refuse_a_label_in_use(session, slug=slug)
    key = await _free_tag_key(session, slug)

    scope = payload.scope
    primary_project_id = payload.project_id or default_project_id
    shared_project_ids = _string_list(payload.shared_project_ids)
    if scope == "project":
        if not primary_project_id:
            raise HTTPException(status_code=400, detail="Project-scoped tags require a project id")
        visible_project_ids = await _ensure_projects_visible(
            session,
            project_ids=[primary_project_id, *shared_project_ids],
            user=user,
        )
        primary_project_id = visible_project_ids[0]
        shared_project_ids = [project_id for project_id in visible_project_ids[1:] if project_id != primary_project_id]
    else:
        primary_project_id = None
        shared_project_ids = []

    now = datetime.now(timezone.utc)
    created_row = await session.execute(
        text(
            """
            INSERT INTO small_variant_tag_definitions (
                key,
                label,
                description,
                scope,
                project_id,
                "group",
                color,
                sort_order,
                created_by,
                created_at,
                updated_at,
                is_active
            )
            VALUES (
                :key,
                :label,
                :description,
                :scope,
                CAST(:project_id AS uuid),
                :group_name,
                :color,
                500,
                :created_by,
                :created_at,
                :updated_at,
                TRUE
            )
            RETURNING id::text AS id
            """
        ),
        {
            "key": key,
            "label": payload.label.strip(),
            "description": (payload.description or "").strip() or None,
            "scope": scope,
            "project_id": primary_project_id,
            "group_name": payload.group,
            "color": _normalize_hex_color(payload.color),
            "created_by": user.username,
            "created_at": now,
            "updated_at": now,
        },
    )
    created_id = created_row.scalar_one()
    if shared_project_ids:
        await session.execute(
            text(
                """
                INSERT INTO small_variant_tag_definition_project_links (tag_id, project_id)
                VALUES (CAST(:tag_id AS uuid), CAST(:project_id AS uuid))
                """
            ),
            [{"tag_id": created_id, "project_id": project_id} for project_id in shared_project_ids],
        )
    await session.commit()
    return SmallVariantTagDefinitionOut(
        key=key,
        label=payload.label.strip(),
        description=(payload.description or "").strip() or None,
        group=payload.group,
        color=_normalize_hex_color(payload.color),
        sort_order=500,
        scope=scope,
        project_id=primary_project_id,
        shared_project_ids=shared_project_ids,
        is_custom=True,
    )


async def update_small_variant_tag_definition(
    session: AsyncSession,
    *,
    tag_key: str,
    payload: SmallVariantTagDefinitionUpdate,
    user: CurrentUser,
    default_project_id: str | None = None,
) -> SmallVariantTagDefinitionOut:
    if not has_superuser_rights(user):
        raise HTTPException(status_code=403, detail="Only superusers and admins can edit variant tags")

    normalized_tag_key = str(tag_key).strip().lower()
    if not normalized_tag_key:
        raise HTTPException(status_code=404, detail="Variant tag not found")
    if normalized_tag_key in DEFAULT_SMALL_VARIANT_TAG_KEYS:
        raise HTTPException(status_code=400, detail="Built-in variant tags cannot be edited")

    await _lock_tag_definitions(session)
    # Every column is qualified: the links table has a project_id too, and Postgres refuses
    # an unqualified one as ambiguous, which failed every edit with a 500.
    result = await session.execute(
        text(
            """
            SELECT
                d.id::text AS id,
                d.key,
                d.label,
                d.description,
                d.scope,
                d.project_id::text AS project_id,
                d."group",
                d.color,
                d.sort_order,
                COALESCE(
                    ARRAY_AGG(DISTINCT l.project_id::text) FILTER (WHERE l.project_id IS NOT NULL),
                    '{}'::text[]
                ) AS shared_project_ids
            FROM small_variant_tag_definitions d
            LEFT JOIN small_variant_tag_definition_project_links l ON l.tag_id = d.id
            WHERE d.key = :key
              AND d.is_active = TRUE
            GROUP BY d.id
            """
        ),
        {"key": normalized_tag_key},
    )
    existing_row = result.mappings().first()
    if existing_row is None:
        raise HTTPException(status_code=404, detail="Variant tag not found")

    existing = dict(existing_row)

    if not payload.model_fields_set:
        raise HTTPException(status_code=400, detail="No tag fields were provided")

    # The key is the tag's identity and never changes: reviews, saved filter presets, search
    # URLs and the clinical audit trail hold it, so an edit of the label renames the tag
    # everywhere at once. A label that reads as another tag's is refused.
    next_label = existing["label"]
    if "label" in payload.model_fields_set:
        next_label = (payload.label or "").strip()
        if not next_label:
            raise HTTPException(status_code=400, detail="Tag label cannot be blank")
        next_slug = _slugify_tag(next_label)
        _refuse_a_built_in_label(next_slug)
        await _refuse_a_label_in_use(session, slug=next_slug, tag_id=existing["id"])

    next_description = existing.get("description")
    if "description" in payload.model_fields_set:
        next_description = (payload.description or "").strip() or None

    next_scope = existing.get("scope") or "global"
    if "scope" in payload.model_fields_set and payload.scope is not None:
        next_scope = payload.scope

    next_project_id = existing.get("project_id")
    if "project_id" in payload.model_fields_set:
        next_project_id = (payload.project_id or "").strip() or None

    if next_scope == "project" and not next_project_id and default_project_id:
        next_project_id = default_project_id
    if next_scope == "global":
        next_project_id = None

    if payload.shared_project_ids is not None:
        requested_shared_project_ids = _string_list(payload.shared_project_ids)
    else:
        requested_shared_project_ids = _string_list(existing.get("shared_project_ids"))
    if next_scope == "project":
        if not next_project_id:
            raise HTTPException(status_code=400, detail="Project-scoped tags require a project id")
        project_scope_ids = await _ensure_projects_visible(
            session,
            project_ids=[next_project_id, *requested_shared_project_ids],
            user=user,
        )
        next_project_id = project_scope_ids[0]
        next_shared_project_ids = [project_id for project_id in project_scope_ids[1:] if project_id != next_project_id]
    else:
        next_shared_project_ids = []

    next_group = existing.get("group", "custom")
    if "group" in payload.model_fields_set:
        next_group = payload.group or "custom"

    next_color = _normalize_hex_color(existing.get("color"))
    if "color" in payload.model_fields_set:
        next_color = _normalize_hex_color(payload.color)

    now = datetime.now(timezone.utc)
    await session.execute(
        text(
            """
            UPDATE small_variant_tag_definitions
            SET
                label = :label,
                description = :description,
                scope = :scope,
                project_id = CAST(:project_id AS uuid),
                "group" = :group_name,
                color = :color,
                updated_at = :updated_at
            WHERE id = CAST(:tag_id AS uuid)
            """
        ),
        {
            "tag_id": existing["id"],
            "label": next_label,
            "description": next_description,
            "scope": next_scope,
            "project_id": next_project_id,
            "group_name": next_group,
            "color": next_color,
            "updated_at": now,
        },
    )
    await session.execute(
        text(
            """
            DELETE FROM small_variant_tag_definition_project_links
            WHERE tag_id = CAST(:tag_id AS uuid)
            """
        ),
        {"tag_id": existing["id"]},
    )
    if next_shared_project_ids:
        await session.execute(
            text(
                """
                INSERT INTO small_variant_tag_definition_project_links (tag_id, project_id)
                VALUES (CAST(:tag_id AS uuid), CAST(:project_id AS uuid))
                """
            ),
            [{"tag_id": existing["id"], "project_id": project_id} for project_id in next_shared_project_ids],
        )
    await session.commit()
    return _serialize_custom_tag_definition_row(
        {
            **existing,
            "label": next_label,
            "description": next_description,
            "scope": next_scope,
            "project_id": next_project_id,
            "group": next_group,
            "color": next_color,
            "shared_project_ids": next_shared_project_ids,
        }
    )


async def delete_small_variant_tag_definition(
    session: AsyncSession,
    *,
    tag_key: str,
    user: CurrentUser,
) -> None:
    if not has_superuser_rights(user):
        raise HTTPException(status_code=403, detail="Only superusers and admins can delete variant tags")

    normalized_tag_key = str(tag_key).strip().lower()
    if not normalized_tag_key:
        raise HTTPException(status_code=404, detail="Variant tag not found")
    if normalized_tag_key in DEFAULT_SMALL_VARIANT_TAG_KEYS:
        raise HTTPException(status_code=400, detail="Built-in variant tags cannot be deleted")

    await _lock_tag_definitions(session)
    result = await session.execute(
        text(
            """
            SELECT id::text AS id
            FROM small_variant_tag_definitions
            WHERE key = :key
              AND is_active = TRUE
            """
        ),
        {"key": normalized_tag_key},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Variant tag not found")

    row_data = dict(row)

    # Deactivated, not removed, and its project links kept: the reviews that hold the tag
    # keep it and still show it by its label, in every project it was shared with. It can
    # no longer be added to a review. A project's deletion deactivates its tags the same way
    # (deactivate_project_tag_definitions).
    await session.execute(
        text(
            """
            UPDATE small_variant_tag_definitions
            SET is_active = FALSE, updated_at = :updated_at
            WHERE id = CAST(:tag_id AS uuid)
            """
        ),
        {"tag_id": row_data["id"], "updated_at": datetime.now(timezone.utc)},
    )
    await session.commit()


async def deactivate_project_tag_definitions(session: AsyncSession, *, project_id: str) -> None:
    """Deactivate the tags defined for a project, in the transaction that deletes it.

    The project's deletion then detaches them (``ON DELETE SET NULL``), and its links go with
    it; a tag's links to other projects stay. Each tag is kept as a delete keeps it: inactive,
    a project tag without a project, so no list offers it again or reads it as global, and its
    key stays taken, so a new tag with its label gets a key of its own and the reviews, signed
    records and audit events that hold the old key never read it as the new tag. The caller
    commits. The definitions lock keeps a create or an edit from moving a tag onto the project
    between this and the deletion; the check of ``small_variant_tag_definitions`` refuses the
    deletion if an active tag were still on it.
    """
    await _lock_tag_definitions(session)
    await session.execute(
        text(
            """
            UPDATE small_variant_tag_definitions
            SET is_active = FALSE, updated_at = :updated_at
            WHERE project_id = CAST(:project_id AS uuid)
              AND is_active = TRUE
            """
        ),
        {"project_id": project_id, "updated_at": datetime.now(timezone.utc)},
    )
