"""What every part of the import watcher shares: the audit chain of the deliveries and its actor, the
states a round reads, the issue and assessment of a check, and the helpers that write an event or
read a stored value (``import_watcher``)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from .clinical_audit_service import record_clinical_event
from .coga_package_issues import PackageIssue
from .stored_values import list_or_empty

# The clinical audit chain of the deliveries, and who writes it.
IMPORT_INBOX_CHAIN = "system:import-inbox"


WATCHER_ACTOR = "system:import-watcher"


# A delivery is open while nobody has decided on it.
OPEN_STATES = ("incomplete", "ready", "needs_attention")


# The open deliveries checked again when what CoGA holds changes (an incomplete one's folder
# changes once its copy has finished, which is a new delivery).
_CHECKED_AGAIN_STATES = ("ready", "needs_attention")


# The deliveries a round set aside, not a person, that are offered again when their folder is as
# they were checked again: superseded by a newer state of the folder, or gone.
_REOPENED_STATES = ("superseded", "gone")


# The states of a delivery seen again whose stored check a round reads: it may be checked again.
_LOOKED_AGAIN_STATES = (*_CHECKED_AGAIN_STATES, *_REOPENED_STATES)


class DeliveryIssue(BaseModel):
    """Why a delivery needs attention, or what an approver should see: a code and a fixed
    sentence; ``path`` a path in the package when it is about one file."""

    code: str
    message: str
    path: str | None = None
    # The sample it is about, where the delivery offers it: a sample the package's files name and
    # no member is (import_delivery_revisions.ADDABLE_SAMPLE_ISSUE), added in Correct….
    sample_id: str | None = None


@dataclass(slots=True)
class DeliveryAssessment:
    """A new delivery as checked: its state, issues and warnings, and what the row keeps (``marker``
    and ``marker_sha256``: the package file as written, and its bytes' SHA-256)."""

    state: str
    issues: list[DeliveryIssue] = field(default_factory=list)
    warnings: list[DeliveryIssue] = field(default_factory=list)
    marker_sha256: str | None = None
    marker: dict[str, Any] | None = None
    run_id: str | None = None
    family_id: str | None = None
    project_id: str | None = None
    validation: dict[str, Any] | None = None
    manifest_text: str | None = None
    # The package as checked (the file, with what it leaves out proposed by Discover), and what
    # reading the folder found, which a check again reuses (``assess_content``).
    package: dict[str, Any] | None = None
    package_check: dict[str, Any] | None = None
    # The listing the delivery's fingerprint was taken over (``package_listing``), kept with it.
    file_listing: dict[str, list[object]] | None = None


def _issue(code: str, message: str, path: str | None = None) -> DeliveryIssue:
    return DeliveryIssue(code=code, message=message, path=path)


def _as_issue(issue: Any) -> DeliveryIssue:
    """A validation or Discover issue as a delivery keeps it: its code and message, and the sample
    of one that offers a sample as a member to add."""
    sample_id = getattr(issue, "sample_id", None) if issue.code == "dataset_vcf_sample_unknown" else None
    return DeliveryIssue(
        code=str(issue.code), message=str(issue.message), path=None, sample_id=str(sample_id) if sample_id else None
    )


def _package_issue(issue: PackageIssue) -> DeliveryIssue:
    """An issue of the package file: one about a listed file names its path."""
    path = issue.location if issue.code.startswith("file_") else None
    return DeliveryIssue(code=issue.code, message=issue.message, path=path)


async def _record(session: AsyncSession, *, action: str, delivery_id: str, after: dict[str, Any], summary: str) -> None:
    await record_clinical_event(
        session,
        family_uuid=None,
        family_identifier=IMPORT_INBOX_CHAIN,
        variant_id=None,
        actor=WATCHER_ACTOR,
        actor_id=None,
        action=action,
        summary=summary,
        after=after,
        metadata={"delivery_id": delivery_id},
    )


def _issues_json(issues: list[DeliveryIssue]) -> str:
    return json.dumps([issue.model_dump() for issue in issues])


def _json_object(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def warnings_sha256(warnings: Any) -> str:
    """The SHA-256 of a delivery's warnings as the list gives them (each one's code, message, path
    and sample, in their order): an approval names the one its approver saw, and one whose warnings
    changed since is refused (``import_delivery_review.approve_delivery``)."""
    listed = [
        [item.get("code"), item.get("message"), item.get("path"), item.get("sample_id")]
        for item in list_or_empty(warnings)
        if isinstance(item, dict)
    ]
    return hashlib.sha256(json.dumps(listed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
