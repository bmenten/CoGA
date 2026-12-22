"""E-mail about an analysis handed over for sign-out: to the family's reviewer when an analyst
submits it, and to who submitted it when a supervisor sends it back.

As the mail of a family assignment (``family_assignment_mail.py``) it goes out after the change
is committed, names the family by its ID and no patient data, and its subject names no family.
The reason of a return is on the report page, never in the mail: it is free text on a case.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from urllib.parse import quote

from .family_package_records import analysis_label
from .outgoing_mail import app_url, mail_field, new_message, send_to_person

logger = logging.getLogger(__name__)

SUBMITTED_SUBJECT = "CoGA: an analysis waits for your sign-out"
RETURNED_SUBJECT = "CoGA: an analysis was sent back to you"


@dataclass(frozen=True)
class SignoutNotice:
    """A submission, or its return, and the person it is told to."""

    returned: bool
    family_id: str
    analysis: str | None
    actor: str
    at: datetime
    email: str
    name: str


def signout_notice_message(notice: SignoutNotice, recipient: str) -> EmailMessage:
    """The mail that tells a person an analysis waits for them."""
    family = mail_field(notice.family_id)
    url = app_url(f"/families/{quote(notice.family_id, safe='')}/report")
    if notice.returned:
        subject, by = RETURNED_SUBJECT, "Sent back"
        told = "An analysis you submitted for sign-out was sent back. The reason is on its report."
        why = "You receive this mail because you submitted the analysis."
    else:
        subject, by = SUBMITTED_SUBJECT, "Submitted"
        told = "An analysis was submitted for sign-out."
        why = "You receive this mail because the family names you under Reviewed by."
    analysis = [f"Analysis: {mail_field(analysis_label(notice.analysis) or notice.analysis)}"] if notice.analysis else []
    return new_message(
        subject,
        [recipient],
        [
            f"Dear {mail_field(notice.name)},",
            "",
            told,
            "",
            f"Family: {family}",
            *analysis,
            f"{by} by: {mail_field(notice.actor)}",
            f"{by} on: {notice.at.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC",
            "",
            *(["Open its report:", url] if url else [f"Open it in CoGA: Families, then {family}, then Report."]),
            "",
            why,
        ],
    )


def notify_signout_handover(notice: SignoutNotice) -> bool:
    """Tell the other party of a submission or a return. Best-effort: returns whether the mail
    went out, and never raises."""
    return send_to_person(
        lambda recipient: signout_notice_message(notice, recipient),
        notice.email,
        about="the sign-out hand-over",
        reader="recipient",
        log=logger,
    )
