from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .access_control import CurrentUser
from .clinical_audit_service import audit_actor, record_clinical_event
from .family_identifiers import visible as visible_text


async def list_family_hpo_annotations(
    session: AsyncSession,
    *,
    family_uuid: str,
    sample_id: str | None = None,
) -> list[dict[str, Any]]:
    params: dict[str, Any] = {"family_uuid": family_uuid}
    sample_clause = ""
    if sample_id:
        sample_clause = "AND s.sample_id = :sample_id"
        params["sample_id"] = sample_id
    query = f"""
        SELECT
            ih.id::text AS id,
            s.sample_id AS sample_id,
            ih.hpo_id AS hpo_id,
            COALESCE(t.label, ih.hpo_id) AS label,
            t.definition AS definition,
            ih.status AS status,
            ih.onset AS onset,
            ih.evidence AS evidence,
            ih.source AS source,
            ih.note AS note,
            ih.created_at AS created_at,
            ih.updated_at AS updated_at
        FROM individual_hpo ih
        JOIN samples s ON s.id = ih.sample_id
        LEFT JOIN hpo_term t ON t.hpo_id = ih.hpo_id
        WHERE ih.family_id = CAST(:family_uuid AS uuid)
          {sample_clause}
        ORDER BY s.sample_id, ih.status DESC, COALESCE(t.label, ih.hpo_id)
        """
    result = await session.execute(text(query), params)
    return [dict(row) for row in result.mappings().all()]


# What a phenotype's clinical audit event records of the annotation: the member, the term and
# every field an edit can change. The label is the term's name in the loaded HPO release.
_PHENOTYPE_AUDIT_FIELDS = ("sample_id", "hpo_id", "label", "status", "onset", "evidence", "source", "note")
# The free-text fields, which a summary names without quoting them.
_PHENOTYPE_TEXT_FIELDS = ("onset", "evidence", "source", "note")


async def _lock_family_phenotypes(session: AsyncSession, family_uuid: str) -> None:
    """One phenotype change of a family at a time until this transaction ends, so the state an
    audit event records as before is the one the change replaced."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"),
        {"k": f"hpo:{family_uuid}"},
    )


def phenotype_audit_state(annotation: Mapping[str, Any] | None) -> dict[str, Any] | None:
    """The audited content of a phenotype annotation, each field as text or None; None is no
    annotation."""
    if annotation is None:
        return None
    state: dict[str, Any] = {}
    for name in _PHENOTYPE_AUDIT_FIELDS:
        value = annotation.get(name)
        text_value = str(value).strip() if value is not None else ""
        state[name] = text_value or None
    return state


def _phenotype_term(state: Mapping[str, Any]) -> str:
    label = state.get("label")
    return f"{state['hpo_id']} {label}" if label and label != state["hpo_id"] else str(state["hpo_id"])


def phenotype_change_summary(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> str:
    """The one-line summary of a phenotype change on the audit trail."""
    if before is None and after is not None:
        return f"Phenotype added for {after['sample_id']}: {_phenotype_term(after)} ({after['status']})"
    if after is None and before is not None:
        return f"Phenotype removed for {before['sample_id']}: {_phenotype_term(before)} ({before['status']})"
    assert before is not None and after is not None
    changes: list[str] = []
    if before["hpo_id"] != after["hpo_id"]:
        changes.append(f"term {_phenotype_term(before)} → {_phenotype_term(after)}")
    if before["status"] != after["status"]:
        changes.append(f"status {before['status']} → {after['status']}")
    for name in _PHENOTYPE_TEXT_FIELDS:
        was, now = before.get(name), after.get(name)
        if was != now:
            changes.append(f"{name} {'added' if not was else 'removed' if not now else 'edited'}")
    return f"Phenotype changed for {after['sample_id']}: {_phenotype_term(after)}: {'; '.join(changes)}"


async def _record_phenotype_change(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    annotation_id: str,
    before: Mapping[str, Any] | None,
    after: Mapping[str, Any] | None,
    user: CurrentUser,
) -> None:
    """Record a phenotype change on the family's hash-chained clinical audit trail, in the
    transaction of the change: what it was and what it is, and a summary that names
    the fields that changed. A save that changes nothing records nothing."""
    before_state, after_state = phenotype_audit_state(before), phenotype_audit_state(after)
    if before_state == after_state:
        return
    changed = after_state or before_state
    assert changed is not None
    await record_clinical_event(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=getattr(user, "id", None),
        action="phenotype",
        summary=phenotype_change_summary(before_state, after_state),
        before=before_state,
        after=after_state,
        metadata={"sample_id": changed["sample_id"], "annotation_id": annotation_id},
    )


# --- Phenotypes an import changes ------------------------------------------------------------
#
# A package import brings a family's phenotypes in (and a failed one puts them back as they
# were, or removes the family it had created), and a PED upload or the Family Builder that
# replaces a family deletes them with it, as does an administrator's deletion of the family or
# of a sample with its data. Each such change is on the family's clinical audit
# trail like an edit on screen: ``phenotype`` events, in the transaction of the change, under
# the family's phenotype lock. One event per member whose phenotypes changed, so the trail
# reads as the edits do (each of their events concerns one member), while an import of many
# terms does not bury it in one event per term: before is each of the member's phenotypes the
# change altered or removed, as it was, and after each it added or altered, as it is.

# How an import came to change a family's phenotypes (``source`` in the events' metadata).
PACKAGE_IMPORT = "package_import"
PED_UPLOAD = "ped_upload"
FAMILY_BUILDER = "family_builder"
# Not an import: an administrator's deletion of a family or a sample with its data (Admin → Data).
ADMIN_DELETION = "admin_deletion"

# What it did to them (``change`` in the metadata).
PHENOTYPES_IMPORTED = "imported"  # a package's phenotypes added or changed
PHENOTYPES_PUT_BACK = "put_back"  # a failed import's restore put them back as they were
PHENOTYPES_ROLLED_BACK = "rolled_back"  # deleted with the family a failed import had created
PHENOTYPES_REPLACED = "replaced"  # deleted with the family a PED upload or the Family Builder replaced
PHENOTYPES_DELETED_WITH_FAMILY = "deleted_with_family"  # an administrator deleted the family
PHENOTYPES_DELETED_WITH_SAMPLE = "deleted_with_sample"  # an administrator deleted the sample

# A summary names at most this many changes; the event's before and after hold them all.
_MAX_SUMMARY_PHENOTYPES = 5

# A family's phenotype by member, term and status: what an import writes it by.
PhenotypeKey = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class PhenotypeImport:
    """An import that changes a family's phenotypes, as their clinical audit events name it:
    who ran it, how (``via``: ``PACKAGE_IMPORT``, ``PED_UPLOAD``, ``FAMILY_BUILDER`` or, for a
    deletion, ``ADMIN_DELETION``), what
    it read (``source``: the package's folder, or the uploaded PED file's name;
    ``files``: the package's phenotype files) and the import job that ran it, if any."""

    # None for an administrator's deletion made without a signed-in user (a script).
    user: CurrentUser | None
    via: str
    source: str | None = None
    files: tuple[str, ...] = ()
    job_id: str | None = None


async def family_phenotype_states(session: AsyncSession, family_uuid: str) -> dict[PhenotypeKey, dict[str, Any]]:
    """The family's phenotypes as their audit events record them (``phenotype_audit_state``),
    by member, term and status."""
    states: dict[PhenotypeKey, dict[str, Any]] = {}
    for annotation in await list_family_hpo_annotations(session, family_uuid=family_uuid):
        state = phenotype_audit_state(annotation)
        assert state is not None
        states[(str(state["sample_id"]), str(state["hpo_id"]), str(state["status"]))] = state
    return states


async def lock_family_phenotype_states(
    session: AsyncSession, family_uuid: str
) -> dict[PhenotypeKey, dict[str, Any]]:
    """Take the family's phenotype lock, the one each edit takes, until this transaction ends,
    and read the family's phenotypes: what a change made in the transaction replaces."""
    await _lock_family_phenotypes(session, family_uuid)
    return await family_phenotype_states(session, family_uuid)


def _without_label(state: Mapping[str, Any]) -> dict[str, Any]:
    # The label is the term's name in the loaded HPO release, not part of the annotation.
    return {name: value for name, value in state.items() if name != "label"}


def imported_phenotype_changes(
    before: Mapping[PhenotypeKey, Mapping[str, Any]],
    after: Mapping[PhenotypeKey, Mapping[str, Any]],
) -> dict[str, dict[str, list[Any]]]:
    """What changed between two readings of a family's phenotypes, per member whose
    phenotypes changed, in a fixed order: ``before``, each annotation that changed or went, as
    it was; ``after``, each that changed or came, as it is; ``phrases``, one per change."""
    changes: dict[str, dict[str, list[Any]]] = {}
    for key in sorted(before.keys() | after.keys()):
        was, now = before.get(key), after.get(key)
        if was is not None and now is not None and _without_label(was) == _without_label(now):
            continue
        member = changes.setdefault(key[0], {"before": [], "after": [], "phrases": []})
        if was is not None:
            member["before"].append(dict(was))
        if now is not None:
            member["after"].append(dict(now))
        if was is None:
            assert now is not None
            member["phrases"].append(f"added {_phenotype_term(now)} ({now['status']})")
        elif now is None:
            member["phrases"].append(f"removed {_phenotype_term(was)} ({was['status']})")
        else:
            fields = [
                f"{name} {'added' if not was.get(name) else 'removed' if not now.get(name) else 'edited'}"
                for name in _PHENOTYPE_TEXT_FIELDS
                if was.get(name) != now.get(name)
            ]
            member["phrases"].append(f"changed {_phenotype_term(now)} ({now['status']}): {', '.join(fields)}")
    return changes


def _bounded_phrases(phrases: list[str]) -> str:
    if len(phrases) > _MAX_SUMMARY_PHENOTYPES:
        hidden = len(phrases) - _MAX_SUMMARY_PHENOTYPES
        phrases = [*phrases[:_MAX_SUMMARY_PHENOTYPES], f"and {hidden} more"]
    return "; ".join(phrases)


def _package_name(source: str | None) -> str:
    """The package as a summary names it: its folder's name (the whole path is in the event's
    metadata)."""
    text_value = visible_text(source or "").rstrip("/")
    return text_value.rsplit("/", 1)[-1] or "unknown package"


def imported_phenotypes_summary(sample_id: str, phrases: list[str], origin: PhenotypeImport, change: str) -> str:
    """The one-line summary of what an import changed of a member's phenotypes."""
    changes = _bounded_phrases(phrases)
    package = f"a package import of {_package_name(origin.source)}"
    if change == PHENOTYPES_IMPORTED:
        files = f" ({', '.join(visible_text(name) for name in origin.files)})" if origin.files else ""
        return f"Phenotypes imported for {sample_id} by {package}{files}: {changes}"
    if change == PHENOTYPES_PUT_BACK:
        return f"Phenotypes put back for {sample_id} after a failed {package.removeprefix('a ')}: {changes}"
    if change == PHENOTYPES_ROLLED_BACK:
        return (
            f"Phenotypes removed for {sample_id} with the family a failed "
            f"{package.removeprefix('a ')} had created: {changes}"
        )
    if change == PHENOTYPES_DELETED_WITH_FAMILY:
        return f"Phenotypes removed for {sample_id}: an administrator deleted the family with its data: {changes}"
    if change == PHENOTYPES_DELETED_WITH_SAMPLE:
        return f"Phenotypes removed for {sample_id}: an administrator deleted the sample with its data: {changes}"
    if origin.via == PED_UPLOAD:
        upload = f"a PED upload ({visible_text(origin.source)})" if origin.source else "a PED upload"
        return f"Phenotypes removed for {sample_id}: the family was replaced by {upload}: {changes}"
    return f"Phenotypes removed for {sample_id}: the family was replaced in the Family Builder: {changes}"


def _imported_phenotypes_metadata(sample_id: str, origin: PhenotypeImport, change: str) -> dict[str, Any]:
    metadata: dict[str, Any] = {"sample_id": sample_id, "source": origin.via, "change": change}
    if origin.source:
        metadata["package" if origin.via == PACKAGE_IMPORT else "file"] = visible_text(origin.source)
    if origin.files:
        metadata["files"] = [visible_text(name) for name in origin.files]
    if origin.job_id:
        metadata["job_id"] = origin.job_id
    return metadata


def imported_phenotypes_side(sample_id: str, annotations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One side of an import's ``phenotype`` event, as the trail serves every event's before
    and after (``ClinicalAuditEventOut``: an object, or none): the member and its annotations
    the change touched (``phenotype_audit_state`` each). None when it touched none, as an
    edit's event has no before for a term added and no after for one removed."""
    if not annotations:
        return None
    return {"sample_id": sample_id, "phenotypes": annotations}


async def record_imported_phenotype_changes(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    before: Mapping[PhenotypeKey, Mapping[str, Any]],
    after: Mapping[PhenotypeKey, Mapping[str, Any]],
    origin: PhenotypeImport,
    change: str,
) -> int:
    """Record what an import changed of a family's phenotypes, ``before`` to ``after``, on the
    family's hash-chained clinical audit trail, in the import's transaction (no commit): one
    ``phenotype`` event per member whose phenotypes it changed, as the user who ran it, its
    before and after each the member with the annotations it altered or removed, as they were,
    and those it added or altered, as they are (``imported_phenotypes_side``). Returns how many
    events it wrote: an import that changed no phenotype writes none."""
    changes = imported_phenotype_changes(before, after)
    for sample_id, member in changes.items():
        await record_clinical_event(
            session,
            family_uuid=family_uuid,
            family_identifier=family_identifier,
            variant_id=None,
            actor=audit_actor(origin.user),
            actor_id=getattr(origin.user, "id", None),
            action="phenotype",
            summary=imported_phenotypes_summary(sample_id, member["phrases"], origin, change),
            before=imported_phenotypes_side(sample_id, member["before"]),
            after=imported_phenotypes_side(sample_id, member["after"]),
            metadata=_imported_phenotypes_metadata(sample_id, origin, change),
        )
    return len(changes)


async def record_phenotypes_deleted_with_family(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    origin: PhenotypeImport,
    change: str,
) -> int:
    """Before a family is deleted (``change``: ``PHENOTYPES_ROLLED_BACK`` or
    ``PHENOTYPES_REPLACED``), record the phenotypes it goes with as removed, under the family's
    phenotype lock, in the transaction of the deletion (no commit). The deletion unlinks the
    events from the family as it does every event of its trail; the chain, on the family's ID,
    keeps them."""
    before = await lock_family_phenotype_states(session, family_uuid)
    return await record_imported_phenotype_changes(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        before=before,
        after={},
        origin=origin,
        change=change,
    )


async def record_phenotypes_deleted_with_sample(
    session: AsyncSession,
    *,
    family_uuid: str,
    family_identifier: str,
    sample_id: str,
    origin: PhenotypeImport,
    change: str,
) -> int:
    """Before a sample is deleted, record the phenotypes it goes with as removed, as
    ``record_phenotypes_deleted_with_family`` does for a family's: under the family's
    phenotype lock, in the transaction of the deletion (no commit). ``sample_id`` is the
    sample's ID, as the events name members."""
    before = await lock_family_phenotype_states(session, family_uuid)
    return await record_imported_phenotype_changes(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        before={key: state for key, state in before.items() if key[0] == sample_id},
        after={},
        origin=origin,
        change=change,
    )
