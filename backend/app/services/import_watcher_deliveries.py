"""The list and the single delivery of the import watcher as the API serves them
(``import_watcher``)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    ApiId,
    ImportDeliveryIssue,
    ImportDeliveryOut,
    PackageSourceChangeOut,
)
from .import_watcher_common import _json_object, _text, warnings_sha256
from .stored_values import list_or_empty

# The deliveries the list shows at most.
DELIVERY_LIST_LIMIT = 200


# Whether the delivery ``d`` is the one a family's package record names as its analysis's last
# import, made with update, while that record's reference delivery (the analysis's data's last
# import as a new family or with overwrite) is ``changed_after_import``: an administrator may then
# approve it again, to overwrite (the owner's decision of 2026-11-11;
# ``import_delivery_review.approve_delivery``). Read from the records' links
# (``family_package_deliveries``, one per analysis), by the delivery's id.
UPDATE_IMPORT_UNDER_A_CHANGE = """
    EXISTS (
        SELECT 1 FROM family_package_deliveries l
        JOIN import_deliveries r ON r.id = l.reference_delivery_id
        WHERE l.delivery_id = d.id AND l.import_mode = 'update' AND r.state = 'changed_after_import'
    )
"""


# The deliveries the list gives first, before the decided ones: those that wait for a person or
# for their import, an imported one whose folder changed since, a failed one until it is offered
# again, and one an administrator may approve again to overwrite. So none drops off a list of the
# latest changes behind the superseded deliveries of a slow copy.
LISTED_FIRST_STATES = ("incomplete", "ready", "needs_attention", "queued", "changed_after_import", "failed")


# A fixed column list (never input), with the delivery's import job's status.
_DELIVERY_COLUMNS = f"""
    (d.state = 'imported' AND {UPDATE_IMPORT_UNDER_A_CHANGE}) AS overwrite_approvable,
    (SELECT r.package FROM import_delivery_revisions r WHERE r.delivery_id = d.id
     ORDER BY r.revision DESC LIMIT 1) AS revised_package,
    d.id::text AS id, d.watch_root, d.folder_path, d.folder_name, d.state, d.package_fingerprint,
    d.marker_sha256, d.marker, d.run_id, d.family_id, d.project_id::text AS project_id, d.issues,
    d.warnings, d.manifest_sha256, d.job_id::text AS job_id, d.first_seen_at, d.last_seen_at,
    d.state_changed_at, d.origin, d.package, d.source_change, j.status AS job_status, j.dry_run AS job_dry_run,
    (SELECT COALESCE(max(r.revision), 0) FROM import_delivery_revisions r WHERE r.delivery_id = d.id) AS revision
"""


def _delivery_out(row: Any) -> ImportDeliveryOut:
    # What the package file says; for a folder added by hand, which has none, the package CoGA made.
    marker: dict[str, Any] = (
        row["marker"]
        if isinstance(row["marker"], dict)
        else (row["package"] if isinstance(row["package"], dict) else {})
    )
    pipeline: dict[str, Any] = marker["pipeline"] if isinstance(marker.get("pipeline"), dict) else {}
    # Where the package belongs as the import reads it: as last corrected in CoGA (the project, the
    # analysis, the pregnancy are the laboratory's), else as delivered.
    revised = _json_object(row.get("revised_package"))
    described: dict[str, Any] = revised if revised is not None else marker
    return ImportDeliveryOut(
        id=ApiId(row["id"]),
        watch_root=row["watch_root"],
        folder_path=row["folder_path"],
        folder_name=row["folder_name"],
        state=row["state"],
        package_fingerprint=row["package_fingerprint"],
        marker_sha256=row["marker_sha256"],
        run_id=row["run_id"],
        family_id=row["family_id"],
        project_id=ApiId(row["project_id"]) if row["project_id"] else None,
        project=_text(described.get("project")),
        analysis_type=_text(described.get("analysis_type")),
        pregnancy_id=_text(described.get("pregnancy_id")),
        pipeline_name=_text(pipeline.get("name")),
        pipeline_version=_text(pipeline.get("version")),
        request_id=_text(marker.get("request_id")),
        issues=[ImportDeliveryIssue.model_validate(item) for item in list_or_empty(row["issues"])],
        warnings=[ImportDeliveryIssue.model_validate(item) for item in list_or_empty(row["warnings"])],
        warnings_sha256=warnings_sha256(row["warnings"]),
        manifest_sha256=row["manifest_sha256"],
        revision=int(row["revision"]),
        origin=row["origin"],
        job_id=ApiId(row["job_id"]) if row["job_id"] else None,
        job_status=row["job_status"],
        job_dry_run=row["job_dry_run"],
        first_seen_at=row["first_seen_at"],
        last_seen_at=row["last_seen_at"],
        state_changed_at=row["state_changed_at"],
        source_change=_source_change(row.get("source_change")),
        overwrite_approvable=bool(row.get("overwrite_approvable")),
    )


def _source_change(value: Any) -> PackageSourceChangeOut | None:
    """What changed of an imported delivery's folder after its import; None while it is as imported."""
    change = _json_object(value)
    return PackageSourceChangeOut.model_validate(change) if change is not None else None


async def list_import_deliveries(
    session: AsyncSession, *, states: list[str] | None, limit: int, offset: int = 0
) -> list[ImportDeliveryOut]:
    """The deliveries, those in ``LISTED_FIRST_STATES`` (and an imported one an administrator may
    approve again) first, then the latest change first; with ``states``, those in one of them."""
    rows = (
        await session.execute(
            text(
                f"""
                SELECT {_DELIVERY_COLUMNS}
                FROM import_deliveries d
                LEFT JOIN family_import_jobs j ON j.id = d.job_id
                WHERE CAST(:states AS text[]) IS NULL OR d.state = ANY(CAST(:states AS text[]))
                ORDER BY (
                    d.state = ANY(CAST(:first AS text[])) OR (d.state = 'imported' AND {UPDATE_IMPORT_UNDER_A_CHANGE})
                ) DESC, d.state_changed_at DESC, d.id
                LIMIT :limit
                OFFSET :offset
                """
            ),
            {
                "states": states,
                "first": list(LISTED_FIRST_STATES),
                "limit": max(1, min(int(limit), DELIVERY_LIST_LIMIT)),
                "offset": max(0, int(offset)),
            },
        )
    ).mappings().all()
    return [_delivery_out(row) for row in rows]


async def get_import_delivery(session: AsyncSession, delivery_id: str) -> ImportDeliveryOut | None:
    """The delivery ``delivery_id`` (a canonical UUID), or None."""
    row = (
        await session.execute(
            text(
                f"""
                SELECT {_DELIVERY_COLUMNS}
                FROM import_deliveries d
                LEFT JOIN family_import_jobs j ON j.id = d.job_id
                WHERE d.id = CAST(:id AS uuid)
                """
            ),
            {"id": delivery_id},
        )
    ).mappings().first()
    return _delivery_out(row) if row is not None else None
