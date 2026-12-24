"""A Postgres session for the PGT analysis's unit tests (``pgt_analysis.family_pgt_analysis``
reads the family's indication, its ROI, inheritance model and members' statuses, and the record
of each member's haplotype blocks): it answers each statement by a fragment of its SQL and
records what ran; ``indication_answers`` gives the answers of an indication. Used by
``test_pgt_analysis.py``, ``test_pgt_copy_number.py``, ``test_outdated_haplotype_blocks.py`` and
``_pgt_haplotype_pipeline.py``. Synthetic rows only.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from contextlib import nullcontext
from typing import Any

from backend.tests._query_results import MappingRows

__all__ = ["AnsweringSession", "MappingRows", "indication_answers"]

# The fragments of the statements that read a family's indications and their members
# (``family_indications.read_family_indications``).
INDICATIONS_SQL = "FROM family_indications"
INDICATION_MEMBERS_SQL = "FROM family_indication_members"


def indication_answers(
    roi: Mapping[str, Any] | None,
    *,
    model: str | None = None,
    members: Iterable[Mapping[str, Any]] = (),
    roles: Mapping[str, str] | None = None,
    position: int = 1,
    clear_donor: str | None = None,
    causal_variants: Sequence[Mapping[str, Any]] = (),
) -> dict[str, list[dict[str, Any]]]:
    """The answers of one indication of a family, at ``position``: its region (``roi_query``,
    ``roi_label``, ``roi_source``, ``roi_chr``, ``roi_start``, ``roi_end``; None for none), its
    inheritance ``model``, the donor it states to be without its disease (``clear_donor``), its
    ``causal_variants``, and
    ``members`` (rows with ``sample_id`` and their statuses, as a context's sample rows) with each
    one's PGT role in ``roles``. Two indications' answers are joined fragment by fragment."""
    region = dict(roi or {})
    indication_id = f"indication-{position}"
    return {
        INDICATIONS_SQL: [
            {
                "id": indication_id,
                "position": position,
                "label": region.get("roi_label") or region.get("roi_query") or "Indication",
                "roi_query": region.get("roi_query"),
                "roi_label": region.get("roi_label"),
                "roi_source": region.get("roi_source"),
                "roi_assembly_id": None,
                "roi_chr": region.get("roi_chr"),
                "roi_start": region.get("roi_start"),
                "roi_end": region.get("roi_end"),
                "inheritance_model": model,
                "clear_donor": clear_donor,
                "causal_variants": list(causal_variants),
            }
        ],
        INDICATION_MEMBERS_SQL: [
            {
                "indication_id": indication_id,
                "sample_id": member["sample_id"],
                "clinical_status": member.get("clinical_status") or "unknown",
                "carrier_status": member.get("carrier_status") or "unknown",
                "carrier_type": member.get("carrier_type"),
                "carrier_evidence": member.get("carrier_evidence") or {},
                "pgt_role": (roles or {}).get(str(member["sample_id"])),
            }
            for member in members
        ],
    }


class AnsweringSession:
    """Answers each statement with the rows of the first fragment of ``answers`` its SQL
    holds, else none; ``executed`` holds each statement's SQL and parameters."""

    def __init__(self, answers: dict[str, list[dict[str, Any]]]) -> None:
        self.answers = answers
        self.executed: list[tuple[str, Any]] = []

    def begin_nested(self) -> Any:
        return nullcontext()

    async def execute(self, statement: Any, params: Any = None) -> MappingRows:
        sql = str(statement)
        self.executed.append((sql, params))
        for fragment, rows in self.answers.items():
            if fragment in sql:
                return MappingRows(rows)
        return MappingRows([])
