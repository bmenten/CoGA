from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
import logging
from typing import Any

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
    FamilyPackageValidationOut,
)
from .clickhouse_interval_tracks import (
    count_interval_track_source_rows,
    delete_interval_tracks,
)
from .clickhouse_variant_storage import (
    delete_family_small_variants,
    delete_family_structural_variants,
)
from .clinical_audit_service import audit_actor
from .coga_package import PACKAGE_FILE_NAME
from .family_identifiers import visible
from .family_structure_audit import (
    IMPORT_FAILED,
    PACKAGE_IMPORT,
    lock_family_pedigree,
    read_structure_snapshot,
    record_family_deleted,
    record_structure_change,
)
from .family_analysis_types import (
    FETUS_ROLE,
    SAMPLE_ASSAY_PANELS_KEY,
    SAMPLE_ASSAYS_KEY,
    added_to,
    pregnancy_of,
    sample_assays,
)
from .family_package_records import (
    PACKAGE_IMPORTS_KEY,
    SOURCES_KEY,
    PackageRecordShapeError,
    analysis_label,
    family_package_records,
    link_package_record_deliveries,
    merged_sources,
    package_sources,
    record_members,
    source_collision_message,
    source_collisions,
)
from .family_metadata_context import (
    FamilyMetadataContext,
    SampleMetadataContext,
    build_family_metadata_context,
)
from .family_project_variants import refuse_project_on_other_assembly
from .family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes
from .hpo_service import PHENOTYPES_ROLLED_BACK, PhenotypeImport, record_phenotypes_deleted_with_family
from .family_package_ccnv import CCNV_DATASET
from .family_package_nipt import nipt_package_cfdna_sample
from .nipt import CNIPT_CFDNA_ASSAY, MONOGENIC_NIPT_ANALYSIS_TYPE, NIPT_CFDNA_ASSAY
from .access_control import CurrentUser
from . import ped_service
from .raw_import_files_pg import (
    family_managed_files,
)
from .vcf_header_provenance import reference_name

from .family_package_common import MANIFEST_KEPT_IN_COGA, FamilyPackageBundle, ImportRefused, _display_path, _issue, _resolve_package_path
from .family_package_manifest import _manifest_carrier_types, _manifest_member_status_overrides, _manifest_pgt_metadata, _manifest_relationships, _normalize_manifest_samples, _ped_members_for_import
from .family_package_members import (
    MEMBER_STATUS_FIELDS,
    OtherAnalyses,
    SAME_INDIVIDUAL_NOT_MADE,
    _fetch_existing_family,
    _held_member_statuses,
    _json_object,
    family_member_differences,
    family_samples_held,
    member_values_conflict_message,
    members_differ_message,
    merge_member_values,
    other_analyses_of,
    package_same_individual_links,
    same_individual_not_made,
    same_individual_not_made_message,
    same_individual_outside_message,
    same_individual_statuses_message,
)
from .family_package_raw_files import (
    PACKAGE_SAMPLE_METADATA_KEY,
    PREVIOUS_SAMPLES_KEY,
    REGISTERED_SAMPLE_KEYS,
    _PROVENANCE_PATH_KEYS,
    _record_package_raw_files,
)
from .family_package_roi import (
    _apply_manifest_roi,
    _keeps_family_roi,
    roi_conflict_message,
)
from .family_package_flags import (
    IMPORT_UNFINISHED_KEY,
    ImportMark,
    ImportStateLeft,
    MARK_ANALYSIS_KEY,
    UNRESOLVED_SNV_SOURCE,
    _completes,
    _scope_covers,
    dataset_scopes,
    failures_left_after,
    is_whole_family_entry,
    merged_imported_scopes,
    pending_datasets,
    read_unfinished_entries,
    whole_family_entry,
    whole_family_left,
)
from .family_package_marks import (
    _FAILURE_ROW_BY_UUID,
    _WITH_IMPORT_STATE,
    _mark_family_import_unfinished,
    _record_family_import_finished,
    _write_import_failure,
)


logger = logging.getLogger(__name__)


def _dataset_provenance(validation: FamilyPackageValidationOut) -> dict[str, Any]:
    return {
        summary.dataset_type: {
            "enabled": summary.enabled,
            "status": summary.status,
            "files": summary.files,
            "samples": summary.samples,
            "summary": summary.summary,
            "message": summary.message,
        }
        for summary in validation.datasets
        if summary.enabled
    }


def _package_record_sources(bundle: FamilyPackageBundle) -> dict[str, list[str]]:
    """The storage sources the package's import writes, per kind (``family_package_records.
    package_sources``): its enabled datasets, with the callset its ``snv`` dataset is stored as
    (``dataset_scopes``, read from the package as the loader reads it)."""
    enabled = [name for name, dataset in bundle.manifest.datasets.items() if dataset.enabled]
    snv_callset = dataset_scopes(bundle, ["snv"])["snv"]["source"] if "snv" in enabled else None
    return package_sources(
        enabled, None if snv_callset == UNRESOLVED_SNV_SOURCE else snv_callset, bundle.manifest.pregnancy
    )


def _shared_source_message(family_metadata: Any, bundle: FamilyPackageBundle) -> str | None:
    """Why the package cannot be imported into the family whose metadata is
    ``family_metadata``: a storage source its import would write that another analysis's
    package record of the family lists (``family_package_records.source_collisions``). None
    when it shares none. Checked before the family is marked or written."""
    key = bundle.manifest.analysis_key
    records = family_package_records(family_metadata if isinstance(family_metadata, Mapping) else None)
    snv = bundle.manifest.datasets.get("snv")
    if (
        snv is not None
        and snv.enabled
        and any(other != key for other in records)
        and dataset_scopes(bundle, ["snv"])["snv"]["source"] == UNRESOLVED_SNV_SOURCE
    ):
        # The callset it would be stored as cannot be told now: never imported unchecked beside
        # another analysis, whose callset it might be.
        return (
            "CoGA could not read which caller made the package's small-variant callset, so it cannot "
            "check that callset against the family's other analyses. Check the package's VCF and import it again."
        )
    try:
        collisions = source_collisions(records, key, _package_record_sources(bundle))
    except PackageRecordShapeError:
        return (
            "The family's package records are not in the shape the import writes, so CoGA cannot "
            "tell which data are each analysis's."
        )
    return source_collision_message(key, collisions) if collisions else None


def _pregnancy_samples(bundle: FamilyPackageBundle) -> dict[str, str]:
    """The samples of a pregnancy's package that are its pregnancy's own, by sample ID, each named
    by what it is: a maternal plasma or a fetus (a ``fetus`` member). A plasma is read as the
    import reads it, the ``assay`` tag being optional: a sample its manifest entry tags
    ``nipt_cfdna`` or ``cnipt_cfdna``, the monogenic NIPT's plasma (``nipt_package_cfdna_sample``:
    else the PED's mother) and each sample of the ``ccnv`` dataset (a conventional NIPT's)."""
    entries = _normalize_manifest_samples(bundle.manifest.samples)
    plasmas = {
        sample_id
        for sample_id, entry in entries.items()
        if (entry or {}).get("assay") in (NIPT_CFDNA_ASSAY, CNIPT_CFDNA_ASSAY)
    }
    if bundle.manifest.analysis_type == MONOGENIC_NIPT_ANALYSIS_TYPE:
        plasma = nipt_package_cfdna_sample(bundle)
        if plasma is not None:
            plasmas.add(plasma)
    ccnv = bundle.manifest.datasets.get(CCNV_DATASET)
    if ccnv is not None and ccnv.enabled:
        plasmas.update(ccnv.per_sample)
    own: dict[str, str] = {}
    for member in _package_members(bundle):
        sample_id = str(member["sample_id"])
        if sample_id in plasmas:
            own[sample_id] = "maternal plasma"
        elif member.get("role") == FETUS_ROLE:
            own[sample_id] = "fetus"
    return own


# The issue of a delivery whose import would share a storage source, or a pregnancy's plasma or
# fetus, with another of the family's analyses (``shared_with_another_analysis``).
SHARED_WITH_ANOTHER_ANALYSIS = "package_shared_with_another_analysis"


def shared_with_another_analysis(family_metadata: Any, bundle: FamilyPackageBundle) -> str | None:
    """Why the package cannot be imported into the family whose metadata is ``family_metadata``:
    a storage source another analysis's record lists (``_shared_source_message``), or a maternal
    plasma or a fetus of another pregnancy (``_shared_pregnancy_sample_message``). None when it
    shares neither. The import refuses it before the family is marked; a delivery's check names
    it (``import_watcher``)."""
    return _shared_source_message(family_metadata, bundle) or _shared_pregnancy_sample_message(family_metadata, bundle)


def _shared_pregnancy_sample_message(family_metadata: Any, bundle: FamilyPackageBundle) -> str | None:
    """Why the package of a pregnancy's NIPT cannot be imported into the family whose metadata
    is ``family_metadata``: a maternal plasma or a fetus it lists that the package of another
    pregnancy's NIPT lists. A plasma and a fetus are one pregnancy's (the owner's decision of
    2026-11-21): the monogenic and the conventional NIPT of one pregnancy may share them, the
    analyses of two pregnancies never, whose results stay apart. None when it shares none, or
    names no pregnancy. Checked before the family is marked or written."""
    pregnancy = bundle.manifest.pregnancy
    if pregnancy is None:
        return None
    own = _pregnancy_samples(bundle)
    records = family_package_records(family_metadata if isinstance(family_metadata, Mapping) else None)
    shared: list[str] = []
    for key, record in sorted(records.items()):
        other = pregnancy_of(key)
        if other is None or other == pregnancy:
            continue
        shared.extend(
            f"{own[sample_id]} {visible(sample_id)}, which the {analysis_label(key) or key} lists"
            for sample_id in sorted(set(own) & set(record_members(record)))
        )
    if not shared:
        return None
    return (
        f"The package of pregnancy {visible(pregnancy)} lists the {'; the '.join(shared)}. A maternal "
        "plasma and a fetus are one pregnancy's: give this pregnancy's samples IDs of their own, or "
        "correct its pregnancy_id if it is that pregnancy."
    )


def _sample_provenance(bundle: FamilyPackageBundle) -> dict[str, dict[str, Any]]:
    sample_payloads: dict[str, dict[str, Any]] = {}
    for dataset_type, dataset in bundle.manifest.datasets.items():
        if not dataset.enabled:
            continue
        for sample_id, raw_entry in dataset.per_sample.items():
            if not isinstance(raw_entry, dict):
                continue
            files = {
                key: _display_path(bundle.root, resolved)
                for key, value in raw_entry.items()
                if key in _PROVENANCE_PATH_KEYS
                for resolved in [_resolve_package_path(bundle.root, str(value))]
                if resolved is not None
            }
            sample_payloads.setdefault(sample_id, {})[dataset_type] = files
    return sample_payloads


async def _register_package_provenance(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    validation: FamilyPackageValidationOut,
    family_uuid: str,
    family_identifier: str,
    user: CurrentUser,
    import_mode: str,
) -> None:
    """Record the package's provenance on the family and refresh its members' affected and
    carrier status from the PED and the manifest. A refresh that changes the pedigree is
    stored as the family's next structure version and recorded on its clinical audit
    trail as made by ``user``.

    A family that holds only this analysis takes the package's statuses and PED text: the
    package is its pedigree's source. One that holds another analysis (a package record of
    another key, ``other_analyses_of``) keeps every status it knows of a member: the package
    fills only an unknown one, and a known one it states otherwise refuses the import
    (``ImportRefused``, nothing written; ``family_member_differences`` refused it before the
    import marked the family, this reads it again under the pedigree lock). Its PED text stays
    the family's: the package lists its own analysis's members only.

    ``import_mode`` is the import's: ``new_family`` (it created the family), ``update`` or
    ``overwrite``. The record keeps it, and, for an import of a delivery, the reference delivery:
    the one the family's data was last imported from whole (``package_changed_after_import.
    reference_delivery``), whose fingerprint the folder CoGA serves the family's source files
    from is compared with after the import. It keeps too what the registration replaced: the
    record of the same analysis (``previous_import``), the family's analyses
    (``previous_analyses``) and each sample's registered keys (``previous_samples``), which
    an import undone puts back (``put_back_family_package_record``)."""
    now = datetime.now(timezone.utc).isoformat()
    await lock_family_pedigree(session, family_identifier)
    pedigree_before = await read_structure_snapshot(session, family_uuid)
    # The keys this writes are merged into the family's metadata as it is stored rather than
    # written back whole from a copy read here first: that copy would put back what another
    # writer changed in between, such as the import-state keys an import of the family records
    # (`import_unfinished`, `import_incomplete`).
    pgt_metadata = _manifest_pgt_metadata(bundle.manifest)
    # The record of the package's analysis (``family_package_records``), keyed by the analysis's
    # key: an import replaces its own analysis's record and keeps the others' (the NIPTs of each
    # pregnancy, short-read and then long-read WGS, each from a package of its own).
    record_key = bundle.manifest.analysis_key
    record: dict[str, Any] = {
        "source": "family_package",
        # The folder the package was imported from.
        "folder_path": str(bundle.root),
        # The manifest the import read, the text CoGA kept for the import's job (the family's
        # raw files hold its copy), with its SHA-256.
        "manifest_source": MANIFEST_KEPT_IN_COGA,
        "manifest_sha256": bundle.manifest_sha256,
        # The fingerprint of the package folder the import read, taken before it read the folder
        # (family_package_fingerprint.py).
        "package_fingerprint": bundle.package_fingerprint,
        "schema_version": bundle.manifest.schema_version,
        "family_id": validation.family_id,
        "metadata": bundle.manifest.metadata,
        "datasets": _dataset_provenance(validation),
        # The members the package listed: an import of another analysis keeps them
        # (family_structure_service.take_package_pedigree).
        "members": sorted({member.iid for member in bundle.ped.members}),
        # The storage sources its import writes, per kind of data: a sign-out of the analysis is
        # scoped by them (report_signout_service). An import of an analysis the family holds keeps
        # too the sources its record listed: the data of a dataset the package leaves out stay.
        SOURCES_KEY: _package_record_sources(bundle),
        "registered_at": now,
    }
    # Imported here: the module follows the import watcher, which imports this one.
    from .package_changed_after_import import IMPORT_MODE_KEY, REFERENCE_KEY, reference_delivery

    # How the import read the family's data: as a new family, with update (the datasets the family
    # holds are skipped) or with overwrite.
    record[IMPORT_MODE_KEY] = import_mode
    if bundle.delivery is not None:
        # The delivery of a watched import folder it came from: its id, the pipeline's run, the
        # package file's SHA-256 and the package fingerprint the delivery was checked with.
        record["delivery"] = bundle.delivery
        # The delivery the analysis's data was last imported from whole: this one for a new family
        # or an overwrite, the one the analysis's record named for an update (the owner's decision
        # of 2026-11-11). Read under the family's pedigree lock, which every import's registration
        # takes.
        previous_reference = (
            await session.execute(
                text(
                    "SELECT metadata -> 'package_imports' -> CAST(:key AS text) -> 'reference_delivery' "
                    "FROM families WHERE id = CAST(:family_uuid AS uuid)"
                ),
                {"family_uuid": family_uuid, "key": record_key},
            )
        ).scalar_one_or_none()
        record[REFERENCE_KEY] = reference_delivery(
            import_mode=import_mode, delivery=bundle.delivery, previous_reference=previous_reference
        )
    # The sources the analysis's record listed, read under the pedigree lock: an import replaces
    # the datasets it imports and leaves the others' rows, which stay the analysis's
    # (``merged_sources``), so another analysis's import can never take them over.
    previous_sources = (
        await session.execute(
            text(
                "SELECT metadata -> 'package_imports' -> CAST(:key AS text) -> 'sources' "
                "FROM families WHERE id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid, "key": record_key},
        )
    ).scalar_one_or_none()
    if previous_sources is not None:
        record[SOURCES_KEY] = merged_sources(record[SOURCES_KEY], previous_sources)
    # The family's other analyses, read under the pedigree lock: with one, the members the family
    # holds keep the values it knows.
    others = await other_analyses_of(session, family_id=family_identifier, analysis=record_key)
    record[PREVIOUS_SAMPLES_KEY] = await _register_package_samples(
        session,
        bundle=bundle,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        record_key=record_key,
        registered_at=now,
        others=others,
    )
    # The package's analysis (its key: monogenic_nipt:ZW1) is added to the family's in the update
    # below: a family may hold several, each imported from a package of its own. A package that
    # names no analysis type adds none.
    analysis = record_key if (bundle.manifest.analysis_type or "").strip() else None
    # The manifest's PGT context is merged into the family's, key by key.
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = metadata
                    -- The analysis's record replaced by this import's, the records of the family's
                    -- other analyses kept. The new record keeps, for an import undone to put back,
                    -- the record it replaces (without its own previous record) and the family's
                    -- analyses as they were.
                    || jsonb_build_object(
                        'package_imports',
                        CASE
                            WHEN jsonb_typeof(metadata -> 'package_imports') = 'object' THEN metadata -> 'package_imports'
                            ELSE '{}'::jsonb
                        END
                        || jsonb_build_object(
                            CAST(:record_key AS text),
                            CAST(:record AS jsonb)
                                || jsonb_build_object('previous_analyses', metadata -> 'analyses')
                                || CASE
                                    WHEN jsonb_typeof(metadata -> 'package_imports' -> CAST(:record_key AS text)) = 'object'
                                        THEN jsonb_build_object(
                                            'previous_import',
                                            (metadata -> 'package_imports' -> CAST(:record_key AS text)) - 'previous_import'
                                        )
                                    ELSE '{}'::jsonb
                                END
                        )
                    )
                    -- The package's analysis added to the family's, sorted, without repeats.
                    || CASE
                        WHEN CAST(:analysis AS text) IS NULL THEN '{}'::jsonb
                        ELSE jsonb_build_object(
                            'analyses',
                            (
                                SELECT jsonb_agg(DISTINCT held.value ORDER BY held.value)
                                FROM jsonb_array_elements_text(
                                    CASE
                                        WHEN jsonb_typeof(metadata -> 'analyses') = 'array'
                                            THEN metadata -> 'analyses'
                                        ELSE '[]'::jsonb
                                    END || jsonb_build_array(CAST(:analysis AS text))
                                ) AS held(value)
                            )
                        )
                    END
                    || CASE
                        WHEN CAST(:pgt AS jsonb) IS NULL THEN '{}'::jsonb
                        ELSE jsonb_build_object(
                            'pgt',
                            CASE
                                WHEN jsonb_typeof(metadata -> 'pgt') = 'object'
                                    THEN metadata -> 'pgt'
                                ELSE '{}'::jsonb
                            END || CAST(:pgt AS jsonb)
                        )
                    END,
                -- The package's PED text, unless the family holds another analysis: the package
                -- then lists its own analysis's members only, and the family's text, written from
                -- its structure (take_package_pedigree), stays.
                pedigree = COALESCE(CAST(:pedigree AS text), pedigree)
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "pgt": json.dumps(pgt_metadata) if pgt_metadata else None,
            "record_key": record_key,
            "record": json.dumps(record),
            "analysis": analysis,
            "pedigree": None if others else bundle.ped.text,
        },
    )
    await link_package_record_deliveries(session, family_uuid, record_key)
    await record_structure_change(
        session,
        family_uuid=family_uuid,
        family_identifier=family_identifier,
        before_snapshot=pedigree_before,
        user=user,
        source=PACKAGE_IMPORT,
    )
    await _record_package_raw_files(
        session, bundle=bundle, family_uuid=family_uuid, family_identifier=family_identifier
    )
    await session.commit()


async def _register_package_samples(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    family_uuid: str,
    family_identifier: str,
    record_key: str,
    registered_at: str,
    others: OtherAnalyses,
) -> dict[str, dict[str, Any]]:
    """Write what the package says of the family's samples it lists: each member's statuses
    (``family_members``), and the registered keys of each sample's metadata
    (``REGISTERED_SAMPLE_KEYS``): the manifest's entry, the assay it names added to the sample's
    assays, the capture panel it names kept under the package's analysis (``assay_panels``,
    beside another analysis's), and the sample's package record of the analysis (its files per
    dataset). The samples are read under their rows' lock, and only those changed are written.

    With another analysis held (``others``) a member keeps every status the family knows, the
    package filling only an unknown one (``merge_member_values``); a known status it states
    otherwise refuses the import before anything is written (``ImportRefused``).

    The samples of one person agree on their statuses, as a structure edit has them agree. Each
    member's statuses are read as the import leaves them (the package's, or those the member
    keeps), with the family's same-individual links, read here after the family's pedigree took
    the package's links (``_take_package_pedigree``): a known clinical or carrier status of one
    sample that differs from another's of the same person refuses the import before anything is
    written (``same_individual_statuses_message``). A link a later structure edit makes is checked
    by that edit against the statuses written here.

    Returns, per sample whose metadata it changed, the registered keys' values before (None for
    a key the sample lacked)."""
    entries = _normalize_manifest_samples(bundle.manifest.samples)
    sample_provenance = _sample_provenance(bundle)
    given = {str(member["sample_id"]): member for member in _package_members(bundle)}
    if not (entries or sample_provenance or given):
        return {}
    rows = (
        await session.execute(
            text(
                """
                SELECT s.id::text AS sample_uuid, s.sample_id, s.metadata,
                       fm.family_id IS NOT NULL AS is_member,
                       fm.clinical_status, fm.carrier_status, fm.carrier_type, fm.carrier_evidence
                FROM samples s
                LEFT JOIN family_members fm ON fm.sample_id = s.id AND fm.family_id = s.family_id
                WHERE s.family_id = CAST(:family_uuid AS uuid)
                ORDER BY s.sample_id
                FOR UPDATE OF s
                """
            ),
            {"family_uuid": family_uuid},
        )
    ).mappings().all()
    status_writes: list[tuple[str, dict[str, Any]]] = []
    sample_writes: list[tuple[str, dict[str, Any]]] = []
    previous: dict[str, dict[str, Any]] = {}
    conflicts: list[tuple[str, str]] = []
    # Each member's statuses once written: those the package gives it, or those it keeps.
    statuses: dict[str, dict[str, Any]] = {}
    for row in rows:
        sample_id = str(row["sample_id"])
        if row.get("is_member"):
            statuses[sample_id] = _held_member_statuses(dict(row))
        if sample_id in given and row.get("is_member"):
            held = statuses[sample_id]
            wanted = {field: given[sample_id].get(field) for field in MEMBER_STATUS_FIELDS}
            if others:
                values = merge_member_values(sample_id, given=wanted, held=held, fields=MEMBER_STATUS_FIELDS)
                conflicts.extend(values.conflicts)
                wanted = values.merged
            wanted = _coherent_statuses(wanted)
            statuses[sample_id] = wanted
            if wanted != held:
                status_writes.append((str(row["sample_uuid"]), wanted))
        metadata = _json_object(row.get("metadata"))
        changed = _registered_sample_metadata(
            metadata,
            entry=entries.get(sample_id),
            listed=sample_id in given or sample_id in entries,
            files=sample_provenance.get(sample_id),
            record_key=record_key,
            registered_at=registered_at,
        )
        if changed != metadata:
            previous[sample_id] = {key: metadata.get(key) for key in REGISTERED_SAMPLE_KEYS}
            sample_writes.append((str(row["sample_uuid"]), changed))
    if conflicts:
        raise ImportRefused(member_values_conflict_message(family_identifier, others, conflicts))
    held_links = (await family_samples_held(session, family_id=family_identifier)).links
    disagreeing = same_individual_statuses_message(family_identifier, statuses, held_links)
    if disagreeing is not None:
        raise ImportRefused(disagreeing)
    for sample_uuid, wanted in status_writes:
        await session.execute(
            text(
                """
                UPDATE family_members
                SET clinical_status = :clinical_status,
                    carrier_status = :carrier_status,
                    carrier_type = :carrier_type,
                    carrier_evidence = CAST(:carrier_evidence AS jsonb),
                    updated_at = timezone('utc', now())
                WHERE family_id = CAST(:family_uuid AS uuid)
                  AND sample_id = CAST(:sample_uuid AS uuid)
                """
            ),
            {
                "family_uuid": family_uuid,
                "sample_uuid": sample_uuid,
                "clinical_status": wanted["clinical_status"],
                "carrier_status": wanted["carrier_status"],
                "carrier_type": wanted["carrier_type"],
                "carrier_evidence": json.dumps(wanted["carrier_evidence"]),
            },
        )
    for sample_uuid, metadata in sample_writes:
        await session.execute(
            text("UPDATE samples SET metadata = CAST(:metadata AS jsonb) WHERE id = CAST(:sample_uuid AS uuid)"),
            {"sample_uuid": sample_uuid, "metadata": json.dumps(metadata)},
        )
    return previous


def _coherent_statuses(statuses: Mapping[str, Any]) -> dict[str, Any]:
    """Statuses as a member row stores them: a carrier type only for a carrier, and a value not
    given as unknown."""
    carrier_type = statuses.get("carrier_type") or None
    carrier_status = "carrier" if carrier_type is not None else (statuses.get("carrier_status") or "unknown")
    return {
        "clinical_status": statuses.get("clinical_status") or "unknown",
        "carrier_status": carrier_status,
        "carrier_type": carrier_type if carrier_status == "carrier" else None,
        "carrier_evidence": dict(statuses.get("carrier_evidence") or {}),
    }


def _registered_sample_metadata(
    metadata: Mapping[str, Any],
    *,
    entry: Mapping[str, Any] | None,
    listed: bool,
    files: Mapping[str, Any] | None,
    record_key: str,
    registered_at: str,
) -> dict[str, Any]:
    """A sample's metadata with what a package of the analysis ``record_key`` says of it: its
    manifest entry (``entry``) kept whole; the assay it names added to the sample's assays, so
    resolve_nipt_trio can identify the maternal-plasma cfDNA sample (one plasma may be the sample
    of a monogenic and of a conventional NIPT); the capture panel it names kept as the analysis's
    (``assay_panels``: for a sample the package lists, none named removes the analysis's); and the
    sample's files per dataset as its package record of the analysis (``files``). The other
    analyses' panels and records stay."""
    changed = _json_object(dict(metadata))
    if entry is not None:
        changed[PACKAGE_SAMPLE_METADATA_KEY] = dict(entry)
        assay = entry.get("assay")
        if isinstance(assay, str) and assay.strip():
            changed[SAMPLE_ASSAYS_KEY] = added_to(sample_assays(changed), assay)
    if listed:
        panel = entry.get("assay_panel") if entry is not None else None
        held_panels = changed.get(SAMPLE_ASSAY_PANELS_KEY)
        panels = dict(held_panels) if isinstance(held_panels, dict) else {}
        if isinstance(panel, str) and panel.strip():
            panels[record_key] = panel.strip()
        else:
            panels.pop(record_key, None)
        if panels:
            changed[SAMPLE_ASSAY_PANELS_KEY] = panels
        else:
            changed.pop(SAMPLE_ASSAY_PANELS_KEY, None)
    if files is not None:
        records = changed.get(PACKAGE_IMPORTS_KEY)
        changed[PACKAGE_IMPORTS_KEY] = {
            **(records if isinstance(records, dict) else {}),
            record_key: {"source": "family_package", "datasets": files, "registered_at": registered_at},
        }
    return changed


async def _record_package_reference(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
) -> None:
    """Record the reference genome the package names (its ``reference``, the FASTA the pipeline
    aligned to) as the Reference assembly of its analysis's annotation manifest, under the modality
    ``package``, beside the ``##reference`` its VCF headers give. The project names the build
    (GRCh38), the FASTA what the calls were made on (an analysis set, with or without ALT contigs,
    decoys or masked regions), and the manifest is frozen into every sign-out.

    The import calls it in its dataset loop, once the first dataset of the package is the
    family's: with the data it describes, so a failed import that removes the family or puts it
    back (``postgres_family_snapshot``) takes it away too."""
    name = reference_name(bundle.manifest.reference)
    if not name:
        return
    # Imported here, as the dataset importers do: the manifest service reads the family record.
    from .annotation_manifest_service import merge_vcf_header_provenance

    await merge_vcf_header_provenance(
        session,
        family_uuid=context.family_uuid,
        assembly_id=context.assembly_id,
        modules={"assembly": {"version": name, "detail": f"from {PACKAGE_FILE_NAME}"}},
        analysis=bundle.manifest.analysis_key,
        modality="package",
        recorded_by=f"import ({PACKAGE_FILE_NAME})",
        source="manifest",
    )
    await session.commit()


def _package_family_id(validation: FamilyPackageValidationOut, bundle: FamilyPackageBundle) -> str:
    """The family a validated package writes: the manifest's family (by default its
    folder's), which every PED row matches."""
    return validation.family_id or bundle.ped.family_ids[0]


def _package_members(bundle: FamilyPackageBundle) -> list[dict[str, Any]]:
    """The package's members as the family's members: its pedigree with the carriers and
    statuses its manifest names."""
    return _ped_members_for_import(
        bundle.ped,
        carrier_types=_manifest_carrier_types(bundle.manifest),
        member_overrides=_manifest_member_status_overrides(bundle.manifest, bundle.ped),
    )


def _package_relationships(bundle: FamilyPackageBundle, members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The package's links between its ``members``: those its pedigree makes, and the couples and
    parents its manifest names besides, each once."""
    relationships = ped_service._relationships_from_members(members)
    seen_relationships = {
        ped_service._relationship_key(
            relationship["relationship_type"],
            relationship["sample_id_a"],
            relationship["sample_id_b"],
            relationship.get("role_a"),
            relationship.get("role_b"),
        )
        for relationship in relationships
    }
    for relationship in _manifest_relationships(bundle.manifest):
        key = ped_service._relationship_key(
            relationship["relationship_type"],
            relationship["sample_id_a"],
            relationship["sample_id_b"],
            relationship.get("role_a"),
            relationship.get("role_b"),
        )
        if key not in seen_relationships:
            seen_relationships.add(key)
            relationships.append(relationship)
    return relationships


async def _take_package_pedigree(
    session: AsyncSession,
    *,
    family_id: str,
    bundle: FamilyPackageBundle,
    user: CurrentUser,
    overwrite: bool,
) -> None:
    """Give the existing family the package's pedigree (``family_structure_service.
    take_package_pedigree``): an update adds the members the family lacks, an overwrite makes the
    package's members and links the family's. A family that holds another analysis
    (``other_analyses_of``) keeps the members the import keeps, active with their links, and every
    value it knows of a member it holds: the package adds members and links, and fills unknown
    values. Committed; a structure change it cannot make (one made since it read the family, a
    sample ID another family holds) refuses the import."""
    # Imported here: family_structure_service imports this module.
    from .family_structure_service import take_package_pedigree

    members = _package_members(bundle)
    others = await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key)
    try:
        await take_package_pedigree(
            session,
            family_id=family_id,
            members=members,
            relationships=_package_relationships(bundle, members),
            user=user,
            replace=overwrite,
            kept=others.kept,
            merge=bool(others),
        )
    except HTTPException as refused:
        raise ImportRefused(f"The family's pedigree could not take the package's members: {refused.detail}") from None


async def _ensure_family_from_ped(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    project_id: str | None,
    user: CurrentUser,
    validation: FamilyPackageValidationOut,
    conflict_mode: str = "cancel",
    import_mark: ImportMark | None = None,
    warnings: list[FamilyImportValidationIssue] | None = None,
) -> tuple[FamilyMetadataContext, bool]:
    """Create the package's family, or check the existing one may take the import, then
    register the package (provenance, ROI). Returns the family and whether it was created.
    What the import is to warn of (a region of interest that did not resolve) is added to
    ``warnings``.

    ``import_mark``, when given, is recorded before anything of the family is written: a
    new family is created with it, an existing one marked (committed) once its checks
    pass. If that cannot be done the import stops here, having written nothing."""
    resolved_project_id = await ped_service._resolve_accessible_project_id(session, user, project_id)
    family_id = _package_family_id(validation, bundle)
    existing = await _fetch_existing_family(session, family_id=family_id)
    created = existing is None
    if existing is None:
        outside = await same_individual_outside_message(session, family_id=family_id, bundle=bundle)
        if outside is not None:
            raise ImportRefused(outside)
        await ped_service._ensure_sample_ids_are_available(session, bundle.ped.sample_ids)
        members = _package_members(bundle)
        relationships = _package_relationships(bundle, members)
        # Imported here: family_structure_service imports this module.
        from .family_structure_service import refuse_package_same_individual_conflicts

        try:
            refuse_package_same_individual_conflicts(members, relationships)
        except HTTPException as refused:
            raise ImportRefused(f"The package's members cannot be the family's pedigree: {refused.detail}") from None
        await ped_service._create_family(
            session,
            family_id=family_id,
            pedigree=bundle.ped.text,
            members=members,
            relationships=relationships,
            project_id=resolved_project_id,
            # Created with the import's entry: the family never exists without it.
            family_metadata=(
                {IMPORT_UNFINISHED_KEY: {import_mark.key: import_mark.entry()}}
                if import_mark is not None
                else None
            ),
            created_by=user.id,
            actor=audit_actor(user),
        )
        await session.commit()
    else:
        if conflict_mode == "cancel":
            raise ImportRefused(
                f"Family '{family_id}' already exists; choose update or overwrite to import data."
            )
        # The package's members are the pedigree the import reads (the owner's decision of
        # 2026-11-10): an update adds the members the family lacks and is refused when the
        # package changes one it holds (another sex or other parents) or lacks one; an
        # overwrite makes the package's members the family's pedigree. A family that holds
        # another analysis keeps every value it knows of a member (the owner's decision of
        # 2026-11-20): a package that states one otherwise is refused, whatever the mode,
        # before anything of the family is written.
        differences = await family_member_differences(
            session,
            family_id=family_id,
            ped=bundle.ped,
            analysis=bundle.manifest.analysis_key,
            members=_package_members(bundle),
        )
        if differences.conflicting:
            raise ImportRefused(member_values_conflict_message(family_id, differences.others, differences.conflicting))
        overwrite = conflict_mode == "overwrite"
        if not overwrite and not differences.kept_by_an_update:
            raise ImportRefused(members_differ_message(family_id, differences))
        outside = await same_individual_outside_message(
            session, family_id=family_id, bundle=bundle, overwrite=overwrite
        )
        if outside is not None:
            raise ImportRefused(outside)
        shared = shared_with_another_analysis(existing.get("metadata"), bundle)
        if shared is not None:
            raise ImportRefused(shared)
        roi_conflict = await roi_conflict_message(
            session, family_id=family_id, bundle=bundle, project_id=resolved_project_id
        )
        if roi_conflict is not None:
            raise ImportRefused(roi_conflict)
        # A member the package adds whose sample ID another family holds: refused here, before
        # the family is marked, not when the pedigree takes the members (which would leave the
        # import's datasets flagged as failed).
        held_ids = {str(sample_id) for sample_id in existing.get("sample_ids") or []}
        try:
            await ped_service._ensure_sample_ids_are_available(
                session, [sample_id for sample_id in bundle.ped.sample_ids if sample_id not in held_ids]
            )
        except HTTPException as refused:
            raise ImportRefused(f"The package's members cannot be the family's: {refused.detail}") from None
        # The package's same-individual links between two members the family holds already,
        # which the family lacks: an overwrite makes them (the links are the package's), an
        # update does not and says so.
        links = package_same_individual_links(bundle)
        not_made = (
            same_individual_not_made(links, held=await family_samples_held(session, family_id=family_id))
            if links
            else []
        )
        if not_made and not overwrite and warnings is not None:
            warnings.append(
                _issue(SAME_INDIVIDUAL_NOT_MADE, same_individual_not_made_message(not_made, family_id=family_id))
            )
        if resolved_project_id is not None:
            # The family is linked to the import's project below: one on another assembly
            # than its stored variants is refused, as for a change of its projects, before
            # the family is marked or linked (the owner's decision of 2026-11-10).
            try:
                await refuse_project_on_other_assembly(
                    session, str(existing["family_uuid"]), resolved_project_id
                )
            except HTTPException as refused:
                raise ImportRefused(str(refused.detail)) from None
        if import_mark is not None:
            # Before the first write of the family.
            await _mark_family_import_unfinished(
                session, family_uuid=str(existing["family_uuid"]), mark=import_mark
            )
        if differences or (overwrite and not_made):
            await _take_package_pedigree(session, family_id=family_id, bundle=bundle, user=user, overwrite=overwrite)
        if resolved_project_id is not None:
            await session.execute(
                text(
                    """
                    INSERT INTO family_projects (family_id, project_id)
                    VALUES (CAST(:family_uuid AS uuid), CAST(:project_id AS uuid))
                    ON CONFLICT DO NOTHING
                    """
                ),
                {"family_uuid": existing["family_uuid"], "project_id": resolved_project_id},
            )
            await session.commit()

    context = await build_family_metadata_context(
        session,
        family_identifier=family_id,
        user=user,
        project_id=resolved_project_id,
    )
    await _register_package_provenance(
        session,
        bundle=bundle,
        validation=validation,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        user=user,
        import_mode="new_family" if created else conflict_mode,
    )
    roi_issue = await _apply_manifest_roi(
        session,
        bundle=bundle,
        context=context,
        keep_family_roi=await _keeps_family_roi(session, family_id=context.family_id, bundle=bundle),
    )
    if roi_issue is not None and warnings is not None:
        warnings.append(roi_issue)
    return context, created


async def _delete_family_shell(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    user: CurrentUser | None = None,
    *,
    phenotype_import: PhenotypeImport,
) -> list[tuple[str, str]]:
    """Compensating cleanup for a failed import that created a fresh family.

    Removes the family's ClickHouse variant rows and the Postgres family shell
    (samples / members / other family-scoped rows cascade via ``ON DELETE
    CASCADE``) so a failed import leaves no orphan partial state. Mirrors the
    deletion recipe in ``ped_service``. The deletion is the family's last clinical audit
    event, as made by ``user``, the import's; the phenotypes the family goes with are
    recorded as removed just before it, as made by ``phenotype_import``, the failed import.

    Returns the kept copies of the family's files (a manifest CoGA kept for the import), read
    before its rows go: the caller unlinks them once the deletion has committed
    (``unlink_managed_files``), as an administrator's deletion does.
    """
    assembly_name = family_context.assembly_name
    family_uuid = family_context.family_uuid
    # The import that calls this holds the lock already; any other caller takes it here.
    await lock_family_variant_writes(session, family_uuid, VARIANT_TYPES)
    # Before anything of the family goes, in the transaction that deletes it: the
    # phenotypes it goes with, then its deletion, the last event of its chain.
    await record_phenotypes_deleted_with_family(
        session,
        family_uuid=family_uuid,
        family_identifier=family_context.family_id,
        origin=phenotype_import,
        change=PHENOTYPES_ROLLED_BACK,
    )
    await record_family_deleted(
        session,
        family_uuid=family_uuid,
        family_identifier=family_context.family_id,
        user=user,
        source=IMPORT_FAILED,
    )
    if assembly_name:
        try:
            await delete_family_small_variants(assembly_name, family_uuid)
            await delete_family_structural_variants(assembly_name, family_uuid)
            # Coverage/segment/haplotype interval tracks are keyed by family_guid in
            # a separate ClickHouse table; without this they survive the family delete
            # as orphan rows pointing at a now-deleted family.
            await delete_interval_tracks(assembly_name, family_uuid=family_uuid)
        except Exception:  # best-effort store cleanup
            logger.warning(
                "Failed to clear ClickHouse rows during import compensation for family %s",
                family_uuid,
                exc_info=True,
            )
    managed_files = await family_managed_files(session, family_uuid)
    await session.execute(
        text("DELETE FROM families WHERE id = CAST(:family_uuid AS uuid)"),
        {"family_uuid": family_uuid},
    )
    return managed_files


async def _flag_family_import_incomplete(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    failed_datasets: list[str],
    imported_datasets: list[str],
    scopes: Mapping[str, Any],
    analysis_type: str,
    job_id: str | None = None,
    import_key: str | None = None,
    imported_scopes: Mapping[str, Any] | None = None,
) -> None:
    """Stamp a family as import-incomplete after an import of the package record
    ``analysis_type`` that failed for some datasets and left the family in place: each
    failure records that analysis, whose sign-out it then gates (``MARK_ANALYSIS_KEY``).

    The family is left in place by an import that imported some datasets (a new family is
    deleted only when none imported), a failed update (it takes no snapshot: it skips what
    is there, so it replaced nothing), an overwrite whose snapshot could not be taken, and
    one whose restore was refused before its first delete (``FamilyRestoreRefused``). A
    restore that puts the family back leaves no flag, and one that fails part-way flags it
    through ``_flag_family_restore_failed``. Rather than let that state be silently
    queryable as if complete, record it in the family metadata so it is explicit and
    auditable.
    Best-effort and self-committing: a flag-write failure must not mask the original
    import failure.

    The flag names the import job (``job_id``, None for an import run outside a job):
    the job's record holds each dataset's error. The error texts are not copied here, as
    they can carry file paths and grow long. It records each failed dataset's scope (from
    ``scopes``, as ``dataset_scopes`` gives it) and, merged with a flag already there, keeps
    an earlier import's failures this import did not import again (``imported_scopes``),
    those of the same dataset under another scope too, each with the job that holds its
    error (``failed_scopes``; ``failed_jobs`` names each dataset's latest): the flag clears
    only once each failure has been imported again, for its scope, by an import that can
    complete it (``failures_left_after``).

    The import has ended, so its ``import_unfinished`` entry (``import_key``) goes in the
    same transaction: the family is never without one or the other. If the write fails,
    the entry stays and still marks the family. What it imported is added to the family's
    ``imported_scopes`` in the same transaction.

    Read back by report sign-out (``report_signout_service._import_incomplete_state``),
    which refuses a flagged family -- a sign-out of one of its analyses, for that analysis's
    failures and those of no analysis -- unless the signer acknowledges it with a reason, and
    by the family pages, which warn while it is set. Keep the payload's keys in step.
    """
    try:
        await _write_import_failure(
            session,
            family_uuid=family_context.family_uuid,
            failed_datasets=failed_datasets,
            imported_datasets=imported_datasets,
            job_id=job_id,
            analysis_type=analysis_type,
            import_key=import_key,
            scopes=scopes,
            imported_scopes=imported_scopes or {},
        )
    except Exception:  # flag write must not mask the import failure
        logger.warning(
            "Failed to flag family %s as import-incomplete",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


async def _mark_family_import_restoring(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    mark: ImportMark,
) -> None:
    """Before a failed overwrite's restore: this import's entry becomes the whole-family
    one (``whole_family_entry``, over the family's active members: those of every analysis it
    holds, not only the package's), read and written under the family row's lock. The restore
    rewrites every table, whichever import wrote its rows, so a restore that fails part-way
    -- or a process that stops in it -- leaves the family marked until it has been
    imported again in full; one that puts the family back, or refuses to start, removes the
    entry. Best-effort: if it cannot be written, every dataset of this import is recorded
    as pending instead, and the flag of a restore that fails keeps the entry whole-family
    all the same (``_flag_family_restore_failed``)."""
    try:
        row = (
            await session.execute(
                text(_FAILURE_ROW_BY_UUID), {"family_uuid": family_context.family_uuid}
            )
        ).mappings().first()
        if row is None:
            raise LookupError("The family's row is gone")
        entry = whole_family_entry(
            mark,
            imported=row.get("imported_scopes"),
            unfinished=read_unfinished_entries(row["unfinished"]),
            family_samples=row.get("family_samples"),
        )
        await _mark_family_import_unfinished(
            session, family_uuid=family_context.family_uuid, mark=mark, entry=entry
        )
    except Exception:  # every dataset of the import recorded as pending instead
        logger.warning(
            "Failed to mark the restore of family %s as rewriting all of its data",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        await _record_family_import_finished(session, family_context, mark, ())


async def _flag_family_restore_failed(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    failed_datasets: list[str],
    job_id: str | None,
    mark: ImportMark,
    scopes: Mapping[str, Any],
) -> list[str] | None:
    """Flag a family whose failed overwrite's restore failed part-way (any way but
    refusing to start): ``failed_datasets`` (every dataset of the import) as failed and
    none as imported, and keep the import's ``import_unfinished`` entry as the
    whole-family one -- the restore may have removed the family's rows of any dataset,
    whichever import wrote them -- in one transaction under the row's lock. The gate then
    holds until each dataset the entry lists has been imported again with ``overwrite``.

    Returns the datasets the entry lists, or None when nothing could be written; the entry
    written before the restore (``_mark_family_import_restoring``) then stays. Best-effort,
    as ``_flag_family_import_incomplete``: a write that fails must not mask the import's
    failure."""
    try:
        entries = await _write_import_failure(
            session,
            family_uuid=family_context.family_uuid,
            failed_datasets=failed_datasets,
            imported_datasets=[],
            job_id=job_id,
            analysis_type=mark.analysis_type,
            import_key=mark.key,
            scopes=scopes,
            imported_scopes={},
            keep=mark,
        )
    except Exception:  # the flag write must not mask the import failure
        logger.warning(
            "Failed to flag family %s as import-incomplete after its restore failed",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return None
    entry = (entries or {}).get(mark.key)
    return sorted(entry["datasets"]) if entry is not None else None


async def _clear_family_import_incomplete(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    *,
    analysis_type: str,
    import_key: str | None = None,
    rewritten: Mapping[str, Any] | None = None,
    imported: Mapping[str, Any] | None = None,
) -> ImportStateLeft | None:
    """After a fully-successful (re)import of the package record ``analysis_type``: remove
    what of the ``import_incomplete`` flag it imported again, and this import's
    ``import_unfinished`` entry (``import_key``).

    The flag shrinks by each failure this import imported again, in any mode, for the
    scope the failure records (``imported``: the scope of each dataset it imported, as
    ``dataset_scopes`` gives it), of its own analysis or of none (``_completes``), and goes
    with the last (``failures_left_after``); an import that does not import a failed
    dataset, or not for each scope it failed for, leaves it flagged, as does another
    analysis's import.

    An earlier import's entry goes when this import completed what that one may have left
    partly written: every dataset it had not finished is one this import imported again,
    replacing all of what that one was writing (``rewritten``: as ``imported``, but only
    for an ``overwrite``; an ``update`` replaces nothing, so passes none), an import of the
    same analysis (``_completes``), or it had finished them all. Any other entry stays. The
    whole-family entry of an import whose
    restore did not finish shrinks instead by what this import replaced, one dataset (and
    sample) at a time, and goes with the last (``whole_family_left``). Returns what is
    left, so the import can say why the family stays marked, or None when nothing could be
    cleared.

    What this import imported, and what an entry it removes had finished, is added to the
    family's ``imported_scopes``.

    Read and written under the row's lock, so no other mark written meanwhile is lost.
    Best-effort: a flag or an entry left in place keeps the family marked, the safe side.
    """
    replaced = dict(rewritten or {})
    try:
        row = (
            await session.execute(
                text(
                    "SELECT metadata -> 'import_incomplete' AS flag, "
                    "metadata -> 'import_unfinished' AS unfinished, "
                    "metadata -> 'imported_scopes' AS imported_scopes "
                    "FROM families WHERE id = CAST(:family_uuid AS uuid) FOR UPDATE"
                ),
                {"family_uuid": family_context.family_uuid},
            )
        ).mappings().first()
        stored_flag = row["flag"] if row is not None else None
        remaining: dict[str, Any] = {}
        recorded: list[tuple[str, Any]] = list((imported or {}).items())
        for key, entry in read_unfinished_entries(row["unfinished"] if row is not None else None).items():
            if key == import_key:
                continue
            if is_whole_family_entry(entry):
                left = whole_family_left(entry, replaced)
                if left is not None:
                    remaining[key] = left
                continue
            scopes = entry["scopes"]
            pending = pending_datasets(entry)
            if not pending or (
                _completes(analysis_type, entry[MARK_ANALYSIS_KEY])
                and all(_scope_covers(replaced.get(name), scopes.get(name)) for name in pending)
            ):
                # What it had finished stays the family's: this import replaced the rest.
                recorded.extend((name, scopes.get(name)) for name in sorted(set(entry["finished_datasets"])))
                continue
            remaining[key] = entry
        failures = failures_left_after(stored_flag, dict(imported or {}), analysis_type=analysis_type)
        holds = merged_imported_scopes(row.get("imported_scopes") if row is not None else None, recorded)
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITH_IMPORT_STATE}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {
                "family_uuid": family_context.family_uuid,
                "flag": json.dumps(failures.flag),
                "unfinished": json.dumps(remaining or None),
                "imported_scopes": json.dumps(holds or None),
            },
        )
        await session.commit()
        return ImportStateLeft(unfinished=remaining, failures=failures)
    except Exception:  # best-effort flag clear
        logger.warning(
            "Failed to clear import-incomplete flag for family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return None


def _enabled_dataset_summaries(validation: FamilyPackageValidationOut) -> list[FamilyImportDatasetSummary]:
    return [
        summary
        for summary in validation.datasets
        if summary.enabled and summary.status in {"valid", "warning"}
    ]


async def _register_only(summary: FamilyImportDatasetSummary, message: str) -> FamilyImportDatasetSummary:
    return summary.model_copy(
        update={
            "status": "registered",
            "message": message,
        }
    )


def _normalized_conflict_mode(value: str | None) -> str:
    return value if value in {"cancel", "update", "overwrite"} else "cancel"


def _execution_metadata(
    *,
    requested_family_id: str | None,
    conflict_mode: str,
) -> dict[str, Any]:
    return {
        "requested_family_id": requested_family_id,
        "conflict_mode": conflict_mode,
    }


def _merge_validation_metadata(
    validation: FamilyPackageValidationOut,
    metadata: dict[str, Any],
) -> FamilyPackageValidationOut:
    return validation.model_copy(
        update={
            "metadata": {
                **validation.metadata,
                **metadata,
            }
        }
    )


async def _existing_sample_ids(
    session: AsyncSession,
    sample_ids: list[str],
) -> list[str]:
    if not sample_ids:
        return []
    result = await session.execute(
        text(
            """
            SELECT sample_id
            FROM samples
            WHERE sample_id IN :sample_ids
            ORDER BY sample_id
            """
        ).bindparams(bindparam("sample_ids", expanding=True)),
        {"sample_ids": list(dict.fromkeys(sample_ids))},
    )
    return [str(row["sample_id"]) for row in result.mappings().all()]


async def _existing_package_entity_warnings(
    session: AsyncSession,
    *,
    family_id: str | None,
    sample_ids: list[str],
) -> list[FamilyImportValidationIssue]:
    warnings: list[FamilyImportValidationIssue] = []
    if family_id:
        existing_family = await _fetch_existing_family(session, family_id=family_id)
        if existing_family is not None:
            warnings.append(
                _issue(
                    "existing_family",
                    f"Family '{family_id}' already exists. Choose update, overwrite, or cancel before importing data.",
                )
            )
    existing_samples = await _existing_sample_ids(session, sample_ids)
    if existing_samples:
        preview = ", ".join(existing_samples[:10])
        suffix = "" if len(existing_samples) <= 10 else f", and {len(existing_samples) - 10} more"
        warnings.append(
            _issue(
                "existing_samples",
                f"Sample ID(s) already exist in the system: {preview}{suffix}.",
            )
        )
    return warnings


async def _interval_track_count(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str | None = None,
) -> int:
    return await count_interval_track_source_rows(
        session,
        sample_uuid=sample_context.sample_uuid,
        track_type=track_type,
        source=source,
    )


async def _repeat_expansion_count(
    session: AsyncSession,
    *,
    sample_contexts: dict[str, SampleMetadataContext],
) -> int:
    sample_uuids = [context.sample_uuid for context in sample_contexts.values()]
    if not sample_uuids:
        return 0
    result = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM repeat_expansions
            WHERE sample_id::text IN :sample_uuids
              AND source = 'trgt'
            """
        ).bindparams(bindparam("sample_uuids", expanding=True)),
        {"sample_uuids": sample_uuids},
    )
    return int(result.scalar_one() or 0)


async def _paraphase_count(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
) -> int:
    result = await session.execute(
        text(
            """
            SELECT COUNT(*)
            FROM sample_paraphase_results
            WHERE sample_id = CAST(:sample_id AS uuid)
            """
        ),
        {"sample_id": sample_context.sample_uuid},
    )
    return int(result.scalar_one() or 0)
