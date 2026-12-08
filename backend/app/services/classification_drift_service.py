"""Classification evidence drift (clinical traceability, Phase 1).

For each ACMG-classified small variant, compare the evidence frozen at
classification time (``small_variant_reviews.acmg_evidence_snapshot``) against the
variant's *current* annotation. When the annotation set changed since the
classification was made — a new ClinVar/gnomAD/annotation release — the
classification may be stale, so surface it as "evidence changed since you
classified this" (see docs/clinical-traceability.md).

The annotation-set hash is the authoritative drift key (it changes whenever any
annotation changes); the ClinVar significance is reported as the human-readable
specific when it is what moved, and so is each value the snapshot froze: the consequence,
impact and LoF call, each population frequency and in-silico score, and, for a
missense variant, the gene's missense Z PP2 reads and its source, the gene profile's, which
is not under the hash, else the VCF's own: ``changed`` names what moved,
``evidence_from`` and ``evidence_to`` hold the values. Each field the snapshot froze is
compared: the gene's missense Z only for a missense variant, which alone has it, so one of a
variant that is not a missense variant never drifts on its gene's profile; a group that is
not a mapping cannot be verified (``unknown``). The current values are read as a
classification saved now would freeze them, so a missense variant no longer called missense
names its consequence and its missense Z as gone.

Structural-variant / CNV classifications are checked the same way, under ``structural``:
each CNV (ClinGen) scoring's frozen ``cnv_evidence_snapshot`` against the row of the
caller it was frozen from as it is now (``structural_variant_evidence``), the evidence
hash being the drift key and the inputs that moved (genes, pLI, inheritance, type, locus)
the specifics.
"""

from __future__ import annotations

from datetime import datetime
import json
from typing import Any, Iterable, Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import ClinvarCogaOut

from .analysis_reviews import read_scoped_reviews
from .clickhouse_small_variants import get_small_variant_family_record
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .access_control import CurrentUser
from .small_variant_inheritance_pairs import _family_pedigree
from .clickhouse_variant_records import _status_terms
from .clinvar_coga import clinvar_coga_by_id, clinvar_coga_read
from .hash_chain import canonical_json
from .small_variant_review_acmg import (
    EVIDENCE_ALLELE_FIELD,
    EVIDENCE_CONSEQUENCE_FIELDS,
    EVIDENCE_FREQUENCY_FIELDS,
    EVIDENCE_GENE_CONSTRAINT_FIELDS,
    EVIDENCE_IN_SILICO_FIELDS,
    EVIDENCE_MITO_FREQUENCY_FIELDS,
    build_evidence_snapshot,
    evidence_gene_missense_z,
)
from .structural_variant_evidence import (
    diff_structural_evidence,
    fetch_structural_variant_records,
    frozen_evidence_source,
)

# The snapshot's groups of values, each compared field by field.
_EVIDENCE_GROUPS = ("consequence", "frequencies", "in_silico", "gene_constraint")
# The order a drift names the frozen values in: the transcript they are read from, its
# consequence, the frequencies, the in-silico scores, then the gene's missense Z
# (``build_evidence_snapshot``).
_EVIDENCE_ORDER = {
    field: index
    for index, field in enumerate(
        (
            "transcript_id",
            EVIDENCE_ALLELE_FIELD,
            *EVIDENCE_CONSEQUENCE_FIELDS,
            *EVIDENCE_FREQUENCY_FIELDS,
            *EVIDENCE_MITO_FREQUENCY_FIELDS,
            *EVIDENCE_IN_SILICO_FIELDS,
            *EVIDENCE_GENE_CONSTRAINT_FIELDS,
        )
    )
}


# A drift entry the sign-out does not count: nothing moved but the review status or the stars of
# CoGA's same ClinVar classification (the owner's decision B5). It is listed with the others.
NOTED = "noted"


def counted_drift(entries: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The drift entries the sign-out gate counts and lists: every one but a ``noted`` one."""
    return [entry for entry in entries if entry.get("status") != NOTED]


def _current_evidence(
    record: Any, *, gene_missense_z: float | None, clinvar_coga: Sequence[ClinvarCogaOut]
) -> dict[str, Any]:
    # Reuse the snapshot builder so "current" is extracted exactly like "frozen".
    # captured_at is irrelevant here; pass a sentinel that we never read.
    from datetime import timezone

    return build_evidence_snapshot(
        record, datetime.now(timezone.utc), gene_missense_z=gene_missense_z, clinvar_coga=clinvar_coga
    )


def clinvar_coga_move(frozen: Any, now: Any) -> str | None:
    """What moved in an allele's ClinVar in CoGA's own release between a frozen value and now
    (each a list of one value per ALT, ``build_evidence_snapshot``): ``classification`` when an
    ALT's classification differs (its terms as ``_status_terms`` reads them; none on one side
    and one on the other included), ``review`` when only a review status or the stars do (the
    owner's decision B5: shown, never held against the sign-out), else None."""
    by_alt = {str(value.get("alt")): value for value in now if isinstance(value, Mapping)}
    review = False
    for value in frozen:
        current = by_alt.get(str(value.get("alt")), {})
        if _status_terms(value.get("classification")) != _status_terms(current.get("classification")):
            return "classification"
        if (value.get("review_status"), value.get("stars")) != (current.get("review_status"), current.get("stars")):
            review = True
    return "review" if review else None


def _evidence_values(snapshot: Mapping[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """The transcript and the consequence, frequencies, in-silico scores and gene missense
    Z a snapshot froze, as one mapping of field to value (None when it holds none of them),
    and whether all of it can be read: the writer (``small_variant_evidence``) always writes
    the transcript and every group, so a snapshot without one, or with a group that is not a
    mapping, is not a valid snapshot: its values cannot be shown unchanged.
    """
    values: dict[str, Any] = {}
    readable = "transcript_id" in snapshot
    if readable:
        values["transcript_id"] = snapshot["transcript_id"]
    for group in _EVIDENCE_GROUPS:
        if group not in snapshot:
            readable = False
            continue
        frozen = snapshot[group]
        if frozen is None:
            # A group the snapshot froze as none: the gene constraint of any variant but a
            # missense one.
            continue
        if isinstance(frozen, Mapping):
            values.update({str(field): value for field, value in frozen.items()})
        else:
            readable = False
    return (values or None), readable


def _same(left: Any, right: Any) -> bool:
    """Whether a frozen value and the current one are the same: numbers by value (JSONB
    keeps a number's digits, not whether it was an int or a float), anything else through
    the JSON encoding the stored snapshot went through."""
    if (
        isinstance(left, (int, float))
        and isinstance(right, (int, float))
        and not isinstance(left, bool)
        and not isinstance(right, bool)
    ):
        return float(left) == float(right)
    return canonical_json(json.loads(json.dumps(left, default=str))) == canonical_json(
        json.loads(json.dumps(right, default=str))
    )


def _moved_values(frozen: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """The frozen values that are not the same now, in the order a reviewer reads them."""
    moved = [field for field, value in frozen.items() if not _same(value, current.get(field))]
    return sorted(moved, key=lambda field: (_EVIDENCE_ORDER.get(field, len(_EVIDENCE_ORDER)), field))


def _diff(snapshot: dict[str, Any], current: dict[str, Any] | None) -> dict[str, Any]:
    """Compare a frozen snapshot against current evidence.

    status is one of: ``current`` (unchanged), ``drifted`` (the annotation set, an ALT's ClinVar
    classification in CoGA's release (``clinvar_coga``; the annotation's ClinVar is not read) or
    a frozen value changed: the consequence, impact or LoF call, a frequency or in-silico score,
    or a missense variant's gene missense Z; ``changed`` names each, ``annotations`` for the
    annotation set), ``noted`` (nothing moved but the review status or the stars of CoGA's same
    classification: shown, not counted at sign-out, the owner's decision B5), ``unknown``
    (nothing is seen to have moved, but a hash is missing or a frozen group cannot be read, so
    the match cannot be verified) and ``variant_missing`` (the variant is no longer present in
    the dataset).
    Each value the snapshot froze is compared: one of a variant that is not a missense
    variant holds no missense Z, and is compared on the rest.
    """
    snap_hash = snapshot.get("annotation_set_hash")
    snap_version = snapshot.get("annotation_version")
    evidence_from, readable = _evidence_values(snapshot)
    # Every snapshot freezes each ALT's ClinVar from CoGA's release; one that does not, or not as a
    # list of mappings, cannot be verified.
    coga_from = snapshot.get("clinvar_coga")
    if not isinstance(coga_from, list) or not all(isinstance(value, Mapping) for value in coga_from):
        coga_from, readable = None, False

    if current is None:
        return {
            "status": "variant_missing",
            "annotation_version_from": snap_version,
            "annotation_version_to": None,
            "clinvar_coga_from": coga_from,
            "clinvar_coga_to": None,
            "changed": [],
            "evidence_from": evidence_from,
            "evidence_to": None,
        }

    cur_hash = current.get("annotation_set_hash")
    cur_version = current.get("annotation_version")
    evidence_to = _evidence_values(current)[0] or {}
    coga_to = current.get("clinvar_coga") or []
    coga_move = clinvar_coga_move(coga_from, coga_to) if coga_from is not None else None

    changed: list[str] = []
    if coga_move == "classification":
        changed.append("clinvar_coga")
    if evidence_from:
        changed.extend(_moved_values(evidence_from, evidence_to))
    if snap_hash and cur_hash and snap_hash != cur_hash:
        changed.append("annotations")

    # A signed report must be verifiably bound to the evidence behind each reported
    # classification. When either hash is absent, or a frozen group cannot be read, the
    # binding CANNOT be verified as unchanged, so fail safe to "unknown" — which the
    # sign-out drift gate counts like a real drift (requiring acknowledgement) — rather
    # than silently reporting "current". A value seen to move is a drift whatever else is
    # missing.
    # Another review status or other stars of CoGA's same classification is ``noted``: the
    # drift check shows it, and the sign-out does not count it (B5).
    if changed:
        status = "drifted"
    elif not snap_hash or not cur_hash or not readable:
        status = "unknown"
    elif coga_move == "review":
        status = NOTED
    else:
        status = "current"
    return {
        "status": status,
        "annotation_version_from": snap_version,
        "annotation_version_to": cur_version,
        "clinvar_coga_from": coga_from,
        "clinvar_coga_to": coga_to,
        "changed": changed,
        "evidence_from": evidence_from,
        "evidence_to": evidence_to,
    }


# The columns of a review each drift check reads (``read_scoped_reviews``).
SMALL_VARIANT_DRIFT_COLUMNS = "variant_id, acmg_class, acmg_evidence_snapshot, updated_by"
STRUCTURAL_DRIFT_COLUMNS = "variant_id, classification, cnv_class, cnv_evidence_snapshot, updated_by"


async def evaluate_classification_drift(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis: str | None = None,
) -> dict[str, Any]:
    """The evidence drift of the family's classifications in its analysis ``analysis``: the
    small variants', and the SV and CNV ones' (``structural``). Each variant's classification is
    the one the analysis reads (``analysis_reviews``): its own review, else the shared one; a
    review of another analysis is neither checked nor counted. Without an analysis, the one a
    reading of the family's variants is about (``analysis_scope``)."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id, analysis=analysis
    )
    # A family with several analyses with small variants of their own names the one whose
    # drift is read (``AnalysisNotNamed``, 422), as its variant list does: never read across them.
    scope = context.scope.require_named()
    small_reviews = await read_scoped_reviews(
        session,
        table="small_variant_reviews",
        columns=SMALL_VARIANT_DRIFT_COLUMNS,
        family_uuid=context.family_uuid,
        scope=scope,
    )
    structural_reviews = await read_scoped_reviews(
        session,
        table="structural_variant_reviews",
        columns=STRUCTURAL_DRIFT_COLUMNS,
        family_uuid=context.family_uuid,
        scope=scope,
    )
    return {
        "family_id": context.family_id,
        **await classification_drift(
            session, context, small_reviews=small_reviews, structural_reviews=structural_reviews
        ),
    }


async def classification_drift(
    session: AsyncSession,
    context: FamilyMetadataContext,
    *,
    small_reviews: Sequence[Mapping[str, Any]],
    structural_reviews: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """The evidence drift of the classifications in ``small_reviews`` and ``structural_reviews``
    (``structural``), the reviews of the analysis ``context`` is read for, as their reader read
    them: a sign-out's gate checks the rows its record freezes (``signout_reviews``)."""
    return {
        **await small_variant_drift(session, context, small_reviews),
        "structural": await structural_classification_drift(context, structural_reviews),
    }


async def small_variant_drift(
    session: AsyncSession, context: FamilyMetadataContext, reviews: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """The evidence drift of the small-variant classifications in ``reviews`` (the analysis's
    effective review of each variant, each with ``SMALL_VARIANT_DRIFT_COLUMNS`` and its
    ``updated_at``): every one whose ACMG classification froze an evidence snapshot, compared
    with the variant as it is now, most recently classified first."""
    scope = context.scope.require_named()
    # Each variant's evidence now is read from the analysis's own callsets, as its review froze
    # it (``small_variant_review_pg``): the other analyses' rows are left out.
    left_out_sources = scope.left_out_sources("small_variants")
    # Most recently classified first: the live drift page's order.
    rows = sorted(
        (review for review in reviews if review["acmg_evidence_snapshot"] is not None),
        key=lambda review: review["updated_at"],
        reverse=True,
    )

    compared: list[tuple[Any, dict[str, Any], Any]] = []
    for row in rows:
        stored = row["acmg_evidence_snapshot"]
        # A snapshot that is not a JSON object, which the writer never stores, froze nothing
        # that can be read: it is compared as one that froze nothing, so it reads as unknown
        # (or as variant_missing), as an unreadable SV/CNV snapshot does. Skipped, it would
        # count neither as checked nor, at sign-out, as without a snapshot, and clear the
        # drift gate unexamined.
        snapshot = stored if isinstance(stored, dict) else {}
        current_record = None
        if context.assembly_name:
            current_record = await get_small_variant_family_record(
                assembly_name=context.assembly_name,
                family_guid=context.family_uuid,
                variant_id=row["variant_id"],
                left_out_sources=left_out_sources,
            )
        compared.append((row, snapshot, current_record))
    # The genes' missense Z as the variant list serves it now, read at once for every variant
    # that is a missense variant now (no other variant's gene is looked up).
    present = {str(row["variant_id"]): record for row, _snapshot, record in compared if record is not None}
    missense_z = await evidence_gene_missense_z(session, present, assembly_id=context.assembly_id)
    # Each variant's ClinVar in CoGA's current release, read once for them all.
    coga_values = await clinvar_coga_by_id(await clinvar_coga_read(session, context.assembly_name), present)

    drifted: list[dict[str, Any]] = []
    for row, snapshot, current_record in compared:
        current = (
            _current_evidence(
                current_record,
                gene_missense_z=missense_z.get(str(row["variant_id"])),
                clinvar_coga=coga_values[str(row["variant_id"])],
            )
            if current_record is not None
            else None
        )
        diff = _diff(snapshot, current)
        if diff["status"] == "current":
            continue
        drifted.append(
            {
                "variant_id": row["variant_id"],
                "acmg_class": row["acmg_class"],
                "classified_by": row["updated_by"],
                # As the signed record stores every time: ISO 8601 text.
                "classified_at": row["updated_at"].isoformat(),
                **diff,
            }
        )

    return {
        "checked": len(compared),
        "drifted_count": len(counted_drift(drifted)),
        "drifted": drifted,
    }


def _structural_drift_entry(row: dict[str, Any], diff: dict[str, Any]) -> dict[str, Any]:
    """One SV/CNV drift entry: the review's identity, then the comparison."""
    return {
        "variant_id": str(row.get("variant_id") or ""),
        "classification": row.get("classification"),
        "cnv_class": row.get("cnv_class"),
        "classified_by": row.get("updated_by"),
        "classified_at": row["updated_at"].isoformat() if row.get("updated_at") else None,
        **diff,
    }


async def structural_classification_drift(
    context: FamilyMetadataContext, reviews: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """Evidence drift of the SV/CNV classifications in ``reviews`` (the analysis's effective
    review of each SV, each with ``STRUCTURAL_DRIFT_COLUMNS`` and its ``updated_at``): every
    review whose CNV scoring froze an evidence snapshot, compared with the SV as it is now, in
    the row of the caller the snapshot was frozen from.

    A snapshot that cannot be read counts as ``unknown`` rather than being skipped, so it
    can never clear the sign-out gate unexamined. Entries are sorted by variant id, which
    the signed record needs for a stable content hash.
    """
    # The pedigree an SV's inheritance is read through, as when the evidence was frozen.
    pedigree = _family_pedigree(context)
    drifted: list[dict[str, Any]] = []
    checked = 0
    for row in reviews:
        snapshot = row.get("cnv_evidence_snapshot")
        if snapshot is None:
            continue
        checked += 1
        # The row of the caller the evidence was frozen from: another caller's call of the
        # SV, under the same id, has evidence of its own. A snapshot that names
        # none cannot be read, so any row only tells it apart from an SV no longer there.
        current_records = await fetch_structural_variant_records(
            context, str(row["variant_id"]), source=frozen_evidence_source(snapshot)
        )
        diff = diff_structural_evidence(
            snapshot, current_records[0] if current_records else None, pedigree
        )
        if diff["status"] == "current":
            continue
        drifted.append(_structural_drift_entry(dict(row), diff))
    drifted.sort(key=lambda item: item["variant_id"])
    return {"checked": checked, "drifted_count": len(drifted), "drifted": drifted}
