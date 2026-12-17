from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import (
    FamilyPackageValidationOut,
)
from .coga_package import PACKAGE_FILE_NAME
from .family_identifiers import visible
from .family_structure_audit import (
    PACKAGE_IMPORT,
    lock_family_pedigree,
    read_structure_snapshot,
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
)
from .family_package_ccnv import CCNV_DATASET
from .family_package_nipt import nipt_package_cfdna_sample
from .nipt import CNIPT_CFDNA_ASSAY, MONOGENIC_NIPT_ANALYSIS_TYPE, NIPT_CFDNA_ASSAY
from .access_control import CurrentUser
from . import ped_service
from .vcf_header_provenance import reference_name

from .family_package_common import MANIFEST_KEPT_IN_COGA, FamilyPackageBundle, ImportRefused, _display_path, _resolve_package_path
from .family_package_manifest import _manifest_relationships, _normalize_manifest_samples, _ped_members_for_import
from .family_package_pgt_metadata import _manifest_carrier_types, _manifest_member_status_overrides, _manifest_pgt_metadata
from .family_package_members import (
    MEMBER_STATUS_FIELDS,
    OtherAnalyses,
    _held_member_statuses,
    _json_object,
    family_samples_held,
    member_values_conflict_message,
    merge_member_values,
    other_analyses_of,
    same_individual_statuses_message,
)
from .family_package_raw_files import (
    PACKAGE_SAMPLE_METADATA_KEY,
    PREVIOUS_SAMPLES_KEY,
    REGISTERED_SAMPLE_KEYS,
    _PROVENANCE_PATH_KEYS,
    _record_package_raw_files,
)
from .family_package_flags import (
    UNRESOLVED_SNV_SOURCE,
    dataset_scopes,
)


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
