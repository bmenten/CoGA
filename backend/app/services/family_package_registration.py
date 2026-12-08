from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Collection, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import asyncio
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.postgres import get_postgres_sessionmaker
from ..core.sql import canonical_uuid
from ..schemas import (
    FamilyImportDatasetSummary,
    FamilyImportValidationIssue,
    FamilyPackageValidationOut,
)
from .ccnv_output import CCNV_ROLES
from .coverage_content import COVERAGE_CONTENT_KEY, declared_coverage_content
from .clickhouse_interval_tracks import (
    count_interval_track_source_rows,
    delete_interval_tracks,
)
from .clickhouse_variant_storage import (
    SmallVariantsNotRestored,
    StructuralVariantsNotRestored,
    delete_family_small_variants,
    delete_family_structural_variants,
)
from .clinical_audit_service import audit_actor
from .coga_package import PACKAGE_FILE_NAME
from .data_scope import normalize_chromosome
from .family_identifiers import identifier_problem, visible
from .family_package_fingerprint import PackageFolderTooLarge, package_fingerprint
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
    _resolve_family_assembly,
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
    record_raw_import_file,
    store_managed_file,
    unlink_managed_files,
)
from .roi_gene_lookup import resolve_roi
from .same_individual import PERSON_STATUS_FIELDS, person_of, person_value_conflict, same_individual_groups, same_individual_pairs
from .vcf_header_provenance import reference_name

from .family_package_common import HAPLOTYPE_ORIGIN_ROLES, LONG_READ_DATASET_ROLES, MANIFEST_KEPT_IN_COGA, PCF_ROLE_KEYS, QC_FAMILY_ROLES, FamilyPackageBundle, ImportRefused, ParsedPed, ManifestDataset, _display_path, _issue, _resolve_package_path, manifest_text_sha256
from .family_package_manifest import _manifest_carrier_types, _manifest_member_status_overrides, _manifest_pgt_metadata, _manifest_relationships, _manifest_roi_value, _normalize_manifest_samples, _parse_ped_text_strict, _ped_members_for_import


logger = logging.getLogger(__name__)


async def _fetch_existing_family(
    session: AsyncSession,
    *,
    family_id: str,
) -> dict[str, Any] | None:
    result = await session.execute(
        text(
            """
            SELECT
                f.id::text AS family_uuid,
                f.metadata,
                COALESCE(
                    ARRAY_AGG(DISTINCT s.sample_id) FILTER (WHERE s.sample_id IS NOT NULL),
                    '{}'::text[]
                ) AS sample_ids
            FROM families f
            LEFT JOIN samples s ON s.family_id = f.id
            WHERE f.family_id = :family_id
            GROUP BY f.id
            """
        ),
        {"family_id": family_id},
    )
    row = result.mappings().first()
    return dict(row) if row is not None else None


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


# The keys under which a dataset of the manifest names a package file, per sample or at
# the dataset's top level: each file named under one gets its raw_import_files row and is
# listed in its sample's package record. A key validation checks a file under that this set
# lacks lets the file validate and import with neither, and the traceability record would
# not name a file a released interpretation rests on; test_family_package_raw_files.py
# explores every key validation reads as a file. The role lists are the ones discovery,
# validation and the importers use.
_PROVENANCE_PATH_KEYS = frozenset(
    {
        # ManifestDataset's own file fields (``json`` is its ``json_path``), which the
        # per-sample entries use too.
        "family_vcf",
        "annotation_tsv",
        "index",
        "bed",
        "vcf",
        "file",
        "json",
        # The copy-number callers' bins and segments, and a GLIMPSE2 BCF's index.
        "bins",
        "segments",
        "bcf_index",
        # A capture panel's per-target coverage table (monogenic NIPT), which gives the
        # NIPT analysis its depths.
        "target_table",
        # Each parent's PCF segment table, under any of its names.
        *(key for keys in PCF_ROLE_KEYS.values() for key in keys),
        # The Paraphase BAM Discover lists beside the JSON.
        "bam",
        # A conventional NIPT's ccnv output: its bins, segments, calls VCF and QC file.
        *CCNV_ROLES,
        # The long-read datasets' files, and each sample's QC files of either pipeline.
        *(role for required, optional in LONG_READ_DATASET_ROLES.values() for role in (*required, *optional)),
        # The mtDNA-Server table a mito entry reads its sample's rows from, without a chrM VCF.
        "table",
        # An embryo's segregation table (nf-cmgg/copgtm), read beside its APCAD.
        "segregation",
        # The PGT pipeline's (nf-cmgg/copgtm) family files: its QC tables and its reading
        # of the affected haplotype.
        *QC_FAMILY_ROLES,
        *HAPLOTYPE_ORIGIN_ROLES,
        # The Nextflow run record.
        "params",
        "versions",
        "execution_trace",
        "execution_report",
    }
)


def _dataset_top_level_files(dataset: ManifestDataset) -> dict[str, str]:
    """Top-level (family-scoped) file references on a dataset, excluding per-sample
    entries. Includes manifest extras so non-standard keys are still captured."""
    payload: dict[str, Any] = dict(dataset.model_extra or {})
    payload.update(
        {
            "family_vcf": dataset.family_vcf,
            "annotation_tsv": dataset.annotation_tsv,
            "index": dataset.index,
            "bed": dataset.bed,
            "vcf": dataset.vcf,
            "file": dataset.file,
            "json": dataset.json_path,
        }
    )
    return {
        key: str(value)
        for key, value in payload.items()
        if key in _PROVENANCE_PATH_KEYS and isinstance(value, str) and value.strip()
    }


_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


def _package_relative_path(root: Path, resolved: Path) -> str | None:
    """``resolved`` as a path in the package folder ``root``, as the package file names it."""
    try:
        return resolved.relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None


async def _delivery_checked_sha256(session: AsyncSession, bundle: FamilyPackageBundle) -> dict[str, str]:
    """The SHA-256 the check of the delivery the import came from computed for each file of the
    package folder (``import_deliveries.package_check.sha256``, by the path the package file
    names), when the folder is as that check read it: its fingerprint now, taken as the watcher
    takes a delivery's (of the folder alone, ``kept_manifest_sha256=None``; the import's own
    fingerprint also covers the manifest CoGA keeps, so it never equals a delivery's), is the
    delivery's. Empty otherwise (a folder added by hand, whose check reads no file, or one that
    changed or cannot be listed)."""
    delivery = bundle.delivery
    if not isinstance(delivery, dict):
        return {}
    delivery_id = canonical_uuid(delivery.get("id"))
    fingerprint = delivery.get("package_fingerprint")
    if delivery_id is None or not isinstance(fingerprint, str):
        return {}
    try:
        now = (await asyncio.to_thread(package_fingerprint, bundle.root, kept_manifest_sha256=None)).sha256
    except (OSError, PackageFolderTooLarge):
        return {}
    if now != fingerprint:
        return {}
    checked = (
        await session.execute(
            text(
                "SELECT package_check -> 'sha256' FROM import_deliveries "
                "WHERE id = CAST(:delivery_id AS uuid) AND package_fingerprint = :fingerprint"
            ),
            {"delivery_id": delivery_id, "fingerprint": fingerprint},
        )
    ).scalar_one_or_none()
    if isinstance(checked, str):
        checked = json.loads(checked)
    if not isinstance(checked, dict):
        return {}
    return {
        str(path): value for path, value in checked.items() if isinstance(value, str) and _SHA256_HEX.match(value)
    }


async def _record_package_raw_files(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    family_uuid: str,
    family_identifier: str,
) -> None:
    """Record provenance rows for every raw file referenced by the package manifest,
    grouped into family-level and individual-level scope. Files are referenced in
    place (not copied). Best-effort: never fails the import.

    A manifest CoGA kept for the import's job, read instead of the folder's own, is no file
    of the package: it is stored as a managed copy (``data/raw_imports``), as an uploaded file
    is, and recorded as the family's ``manifest`` with its SHA-256, for download and Verify.
    The copy is written before the registration commits, so a commit that fails leaves it
    without a record.

    Each row names its file where it lies in the package folder, with its SHA-256: the one the
    check of the delivery the import came from computed, when the folder is as that check read it
    (``_delivery_checked_sha256``), else hashed where it lies. So a file is read once, by the
    check, not again by the import."""
    try:
        checked_sha256 = await _delivery_checked_sha256(session, bundle)
        result = await session.execute(
            text(
                "SELECT id::text AS sample_uuid, sample_id "
                "FROM samples WHERE family_id = CAST(:family_uuid AS uuid)"
            ),
            {"family_uuid": family_uuid},
        )
        sample_uuid_by_id = {
            str(row["sample_id"]): str(row["sample_uuid"]) for row in result.mappings().all()
        }

        async def _record(
            resolved: Path,
            *,
            scope: str,
            dataset_type: str,
            sample_uuid: str | None,
        ) -> None:
            sha256 = checked_sha256.get(_package_relative_path(bundle.root, resolved) or "")
            file_size = (await asyncio.to_thread(os.path.getsize, resolved)) if sha256 else None
            await record_raw_import_file(
                session,
                family_uuid=family_uuid,
                sample_uuid=sample_uuid,
                scope=scope,
                dataset=dataset_type,
                file_name=resolved.name,
                storage_path=str(resolved),
                managed=False,
                source="family_package",
                sha256=sha256,
                file_size=file_size,
            )

        for dataset_type, dataset in bundle.manifest.datasets.items():
            if not dataset.enabled:
                continue
            for value in _dataset_top_level_files(dataset).values():
                resolved = _resolve_package_path(bundle.root, value)
                if resolved is None or not resolved.is_file():
                    continue
                await _record(resolved, scope="family", dataset_type=dataset_type, sample_uuid=None)
            for sample_id, raw_entry in dataset.per_sample.items():
                if not isinstance(raw_entry, dict):
                    continue
                sample_uuid = sample_uuid_by_id.get(str(sample_id))
                for key, value in raw_entry.items():
                    if (
                        key not in _PROVENANCE_PATH_KEYS
                        or not isinstance(value, str)
                        or not value.strip()
                    ):
                        continue
                    resolved = _resolve_package_path(bundle.root, value)
                    if resolved is None or not resolved.is_file():
                        continue
                    await _record(
                        resolved,
                        scope="individual",
                        dataset_type=dataset_type,
                        sample_uuid=sample_uuid,
                    )
        await _record_kept_manifest(
            session, bundle=bundle, family_uuid=family_uuid, family_identifier=family_identifier
        )
    except Exception:  # pragma: no cover - provenance is non-critical
        logger.warning("Failed to record raw import file provenance", exc_info=True)


# The keys of a package record (``family_package_records``) that keep what the family had before
# this import registered it: the record of the same analysis, itself without one; and, per
# sample whose metadata the registration changed, the registered keys' values
# (``REGISTERED_SAMPLE_KEYS``, None for a key the sample lacked). The family's analyses are kept
# beside them under ``previous_analyses``, which only the SQL of the registration and of its
# undoing names. An import undone puts them back (``put_back_family_package_record``).
PREVIOUS_IMPORT_KEY = "previous_import"
PREVIOUS_SAMPLES_KEY = "previous_samples"


async def put_back_family_package_record(session: AsyncSession, family_uuid: str, record_key: str) -> None:
    """Put back what the import that registered the family's package record of the analysis
    ``record_key`` last changed of the family's records, and commit: the record as it was before
    (its ``previous_import``; none, when it had none), the family's analyses as they were
    then, the registered keys of each sample's metadata (its assays, its capture panels, its
    package records: ``previous_samples``), and the raw-file rows of the package folder no record
    names any more, with the copy of the manifest CoGA kept for the import (unlinked once the rows
    are gone). An import undone, because its package changed while it was read or because it failed
    and was put back from its snapshot, leaves the family naming the package it was imported from
    before, not the one undone. The records of the family's other analyses stay as they are.

    The pedigree stays: a member the import added and a value it filled are structure changes on
    the family's clinical audit trail, as an edit's are."""
    row = (
        await session.execute(
            text(
                "SELECT metadata -> 'package_imports' AS records FROM families "
                "WHERE id = CAST(:family_uuid AS uuid) FOR UPDATE"
            ),
            {"family_uuid": family_uuid},
        )
    ).mappings().first()
    records = _json_object(row.get("records")) if row is not None else {}
    undone = records.get(record_key)
    if not isinstance(undone, dict):
        await session.commit()
        return
    previous_samples = undone.get(PREVIOUS_SAMPLES_KEY)
    if isinstance(previous_samples, dict) and previous_samples:
        await _put_back_sample_keys(session, family_uuid, previous_samples)
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = (metadata - 'analyses' - 'package_imports')
                || CASE
                    WHEN jsonb_typeof(metadata -> 'package_imports' -> CAST(:key AS text) -> 'previous_analyses') = 'array'
                        THEN jsonb_build_object(
                            'analyses', metadata -> 'package_imports' -> CAST(:key AS text) -> 'previous_analyses'
                        )
                    ELSE '{}'::jsonb
                END
                || jsonb_build_object(
                    'package_imports',
                    ((metadata -> 'package_imports') - CAST(:key AS text))
                        || CASE
                            WHEN jsonb_typeof(metadata -> 'package_imports' -> CAST(:key AS text) -> 'previous_import') = 'object'
                                THEN jsonb_build_object(
                                    CAST(:key AS text), metadata -> 'package_imports' -> CAST(:key AS text) -> 'previous_import'
                                )
                            ELSE '{}'::jsonb
                        END
                )
            WHERE id = CAST(:family_uuid AS uuid)
              AND jsonb_typeof(metadata -> 'package_imports' -> CAST(:key AS text)) = 'object'
            """
        ),
        {"family_uuid": family_uuid, "key": record_key},
    )
    await link_package_record_deliveries(session, family_uuid, record_key)
    remaining = {analysis: record for analysis, record in records.items() if analysis != record_key}
    if isinstance(undone.get(PREVIOUS_IMPORT_KEY), dict):
        remaining[record_key] = undone[PREVIOUS_IMPORT_KEY]
    kept_copies = await _remove_raw_files_of_undone_import(session, family_uuid, undone=undone, remaining=remaining)
    await session.commit()
    await unlink_managed_files(kept_copies)


async def _put_back_sample_keys(
    session: AsyncSession, family_uuid: str, previous_samples: Mapping[str, Any]
) -> None:
    """Give each of the family's samples ``previous_samples`` names its registered keys' values
    back (a key whose value was None removed), under the samples' rows' lock."""
    rows = (
        await session.execute(
            text(
                "SELECT id::text AS sample_uuid, sample_id, metadata FROM samples "
                "WHERE family_id = CAST(:family_uuid AS uuid) ORDER BY sample_id FOR UPDATE"
            ),
            {"family_uuid": family_uuid},
        )
    ).mappings().all()
    for row in rows:
        before = previous_samples.get(str(row["sample_id"]))
        if not isinstance(before, dict):
            continue
        metadata = _json_object(row.get("metadata"))
        for key in REGISTERED_SAMPLE_KEYS:
            if key not in before:
                continue
            if before[key] is None:
                metadata.pop(key, None)
            else:
                metadata[key] = before[key]
        await session.execute(
            text("UPDATE samples SET metadata = CAST(:metadata AS jsonb) WHERE id = CAST(:sample_uuid AS uuid)"),
            {"sample_uuid": str(row["sample_uuid"]), "metadata": json.dumps(metadata)},
        )


def _within(path: str, folder: str) -> bool:
    """Whether the recorded path ``path`` is the folder ``folder`` or lies inside it, told from the
    strings, as the import recorded both (real paths)."""
    return path == folder or Path(folder) in Path(path).parents


async def _remove_raw_files_of_undone_import(
    session: AsyncSession,
    family_uuid: str,
    *,
    undone: Mapping[str, Any],
    remaining: Mapping[str, Any],
) -> list[tuple[str, str]]:
    """Delete the family's raw-file rows an undone import recorded that no record left names: the
    files of its package folder (``folder_path``) outside every folder a remaining record names,
    and the copy of the manifest CoGA kept for its job (its ``manifest_sha256``) when no remaining
    record names that manifest. Returns the managed copies the deleted rows name, ``(storage_path,
    record id)``, for ``unlink_managed_files`` once the deletion has committed."""
    folder = undone.get("folder_path")
    remaining_records = [record for record in remaining.values() if isinstance(record, dict)]
    remaining_folders = [str(record["folder_path"]) for record in remaining_records if isinstance(record.get("folder_path"), str)]
    remaining_manifests = {record.get("manifest_sha256") for record in remaining_records}
    manifest_sha256 = undone.get("manifest_sha256")
    rows = (
        await session.execute(
            text(
                """
                SELECT id::text AS id, storage_path, managed, dataset, sha256
                FROM raw_import_files
                WHERE family_id = CAST(:family_uuid AS uuid) AND source = 'family_package'
                """
            ),
            {"family_uuid": family_uuid},
        )
    ).mappings().all()
    gone: list[str] = []
    kept_copies: list[tuple[str, str]] = []
    for row in rows:
        path = str(row["storage_path"] or "")
        if row["managed"]:
            if (
                row["dataset"] == "manifest"
                and isinstance(manifest_sha256, str)
                and row["sha256"] == manifest_sha256
                and manifest_sha256 not in remaining_manifests
            ):
                gone.append(str(row["id"]))
                kept_copies.append((path, str(row["id"])))
        elif (
            isinstance(folder, str)
            and _within(path, folder)
            and not any(_within(path, other) for other in remaining_folders)
        ):
            gone.append(str(row["id"]))
    if gone:
        await session.execute(
            text("DELETE FROM raw_import_files WHERE id::text IN :ids").bindparams(
                bindparam("ids", expanding=True, type_=String())
            ),
            {"ids": gone},
        )
    return kept_copies


# The file name a manifest CoGA kept for an import is recorded and stored under.
KEPT_MANIFEST_FILE_NAME = "manifest.yaml"


async def _record_kept_manifest(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    family_uuid: str,
    family_identifier: str,
) -> None:
    """Store the manifest CoGA kept for the import's job as a managed copy and record it as the
    family's ``manifest`` file, with the SHA-256 the job and the package record name it by."""
    text_value = bundle.kept_manifest_text
    content = text_value.encode("utf-8")
    stored = await store_managed_file(family_identifier, KEPT_MANIFEST_FILE_NAME, content)
    await record_raw_import_file(
        session,
        family_uuid=family_uuid,
        sample_uuid=None,
        scope="family",
        dataset="manifest",
        file_name=KEPT_MANIFEST_FILE_NAME,
        storage_path=str(stored),
        managed=True,
        source="family_package",
        file_size=len(content),
        sha256=bundle.manifest_sha256 or manifest_text_sha256(text_value),
        compute_checksum=False,
        metadata={"manifest_source": MANIFEST_KEPT_IN_COGA},
    )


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
        if isinstance(previous_reference, str):
            previous_reference = json.loads(previous_reference)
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
    if isinstance(previous_sources, str):
        previous_sources = json.loads(previous_sources)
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


# The keys of a sample's metadata an import's registration writes (``_register_package_samples``):
# the manifest's entry for the sample, kept whole; its assays; the capture panel each analysis
# named; and the sample's package record of each analysis. The family's package record keeps each
# sample's values from before (``previous_samples``), which an import undone puts back.
PACKAGE_SAMPLE_METADATA_KEY = "package_sample_metadata"
REGISTERED_SAMPLE_KEYS: tuple[str, ...] = (
    PACKAGE_SAMPLE_METADATA_KEY,
    SAMPLE_ASSAYS_KEY,
    SAMPLE_ASSAY_PANELS_KEY,
    PACKAGE_IMPORTS_KEY,
)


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
                    affected = :affected,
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
                "affected": wanted["clinical_status"] == "affected",
            },
        )
    for sample_uuid, metadata in sample_writes:
        await session.execute(
            text("UPDATE samples SET metadata = CAST(:metadata AS jsonb) WHERE id = CAST(:sample_uuid AS uuid)"),
            {"sample_uuid": sample_uuid, "metadata": json.dumps(metadata)},
        )
    return previous


def _json_object(value: Any) -> dict[str, Any]:
    """A jsonb object as a dict of its own (a deep copy), whether the driver gave it decoded or
    as text; {} for anything else."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return {}
    return json.loads(json.dumps(value, default=str)) if isinstance(value, dict) else {}


def _held_member_statuses(row: Mapping[str, Any]) -> dict[str, Any]:
    """A member's statuses as the family holds them, named as ``_package_members`` names a
    package's."""
    return {
        "clinical_status": row.get("clinical_status") or "unknown",
        "carrier_status": row.get("carrier_status") or "unknown",
        "carrier_type": row.get("carrier_type") or None,
        "carrier_evidence": _json_object(row.get("carrier_evidence")),
    }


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


# A manifest's region of interest that does not resolve. The PGT calls and the NIPT
# coverage check read the family's region of interest, so an import whose manifest names one
# leaves the family with that region or with none, never with a region the package does not
# name. The warning is in the validation, the dry run and the import's result.
MANIFEST_ROI_UNRESOLVED = "manifest_roi_unresolved"
# A validation or dry run with no assembly to look the manifest's region up in: no project,
# and no existing family in one.
MANIFEST_ROI_NOT_CHECKED = "manifest_roi_not_checked"

_ROI_UNREAD = "so no embryo is called and the NIPT coverage check reads no region"


def _roi_not_found(roi_query: str) -> str:
    return (
        f"The manifest's region of interest ({visible(roi_query)}) was not found: no gene of the "
        "assembly has that name, and it is not a region such as chr7:117480025-117668665."
    )


def _roi_text(row: Mapping[str, Any]) -> str:
    """A family's region of interest as the family page names it: its label and its locus."""
    label = visible(str(row.get("roi_label") or row.get("roi_query") or ""))
    if row.get("roi_chr") is None or row.get("roi_start") is None or row.get("roi_end") is None:
        return label
    return f"{label}, {row['roi_chr']}:{row['roi_start']}-{row['roi_end']}"


async def _package_roi_assembly(
    session: AsyncSession,
    *,
    project_id: str | None,
    family_id: str | None,
) -> str | None:
    """The assembly an import looks the manifest's region of interest up in, as its family's
    context reads it (``build_family_metadata_context``): its project's, else the existing
    family's. None when there is neither, or the family's projects span several."""
    project_uuid = canonical_uuid((project_id or "").strip())
    if project_uuid is not None:
        found = await session.execute(
            text("SELECT assembly_id::text FROM projects WHERE id = CAST(:project_id AS uuid)"),
            {"project_id": project_uuid},
        )
        assembly_id = found.scalar_one_or_none()
        return str(assembly_id) if assembly_id else None
    family_id = (family_id or "").strip()
    if not family_id or identifier_problem(family_id) is not None:
        return None
    existing = await _fetch_existing_family(session, family_id=family_id)
    if existing is None:
        return None
    try:
        assembly_id, _assembly_name = await _resolve_family_assembly(
            session, family_uuid=str(existing["family_uuid"])
        )
    except HTTPException:
        return None
    return assembly_id


async def manifest_roi_issue(
    session: AsyncSession,
    *,
    roi_query: str | None,
    project_id: str | None,
    family_id: str | None,
    bundle: FamilyPackageBundle | None = None,
) -> FamilyImportValidationIssue | None:
    """The warning of a validation or dry run whose manifest names a region of interest the
    import will not resolve, looked up as the import looks it up (``_package_roi_assembly``):
    the import leaves the family without one, or, of a family that holds another analysis and a
    region (``_keeps_family_roi`` of ``bundle``), keeps the family's. None when the manifest
    names none, or it resolves."""
    roi_query = (roi_query or "").strip()
    if not roi_query:
        return None
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    if assembly_id is None:
        return _issue(
            MANIFEST_ROI_NOT_CHECKED,
            f"The manifest's region of interest ({visible(roi_query)}) was not checked: it is "
            "looked up in the assembly of the family's project, and none is chosen. Choose the "
            "project the family is imported into.",
        )
    if await resolve_roi(session, assembly_id=assembly_id, query=roi_query) is not None:
        return None
    if bundle is not None and family_id and await _keeps_family_roi(session, family_id=family_id, bundle=bundle):
        return _issue(
            MANIFEST_ROI_UNRESOLVED,
            f"{_roi_not_found(roi_query)} The family holds another analysis and keeps its region of "
            "interest: correct the manifest's roi.",
        )
    return _issue(
        MANIFEST_ROI_UNRESOLVED,
        f"{_roi_not_found(roi_query)} The import leaves the family without a region of interest, "
        f"{_ROI_UNREAD}: correct the manifest's roi, or set the region on the family page after "
        "the import.",
    )


# The issue of a package that names another region of interest than the one a family holding
# another analysis has (``roi_conflict_message``).
ROI_CONFLICT = "package_roi_conflict"


async def _family_roi_row(session: AsyncSession, family_id: str) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                """
                SELECT roi_query, roi_label, roi_chr, roi_start, roi_end
                FROM families
                WHERE family_id = :family_id
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    return dict(row) if row is not None and row.get("roi_chr") is not None else None


async def _keeps_family_roi(session: AsyncSession, *, family_id: str, bundle: FamilyPackageBundle) -> bool:
    """Whether an import of ``bundle`` leaves the family's region of interest as it is: the
    family holds another analysis and has a region (``roi_conflict_message``)."""
    if not _manifest_roi_value(bundle.manifest):
        return False
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return False
    return await _family_roi_row(session, family_id) is not None


async def roi_conflict_message(
    session: AsyncSession, *, family_id: str | None, bundle: FamilyPackageBundle, project_id: str | None
) -> str | None:
    """Why a package cannot be imported into the family ``family_id`` that holds another
    analysis: its manifest names a region of interest that resolves to another locus than the
    one the family holds. As a member's known values (the owner's decision of 2026-11-20), a
    family holding another analysis keeps the region it has, and a package only gives one to a
    family without one; a package that states another is refused before anything is written.
    None when the family holds no other analysis, has no region, or the package names none, the
    same one, or one that does not resolve (the import keeps the family's; a delivery's check and
    a dry run say so, ``manifest_roi_issue``)."""
    roi_query = _manifest_roi_value(bundle.manifest)
    if not roi_query or not family_id or identifier_problem(family_id) is not None:
        return None
    if not await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key):
        return None
    held = await _family_roi_row(session, family_id)
    if held is None:
        return None
    assembly_id = await _package_roi_assembly(session, project_id=project_id, family_id=family_id)
    roi = await resolve_roi(session, assembly_id=assembly_id, query=roi_query)
    if roi is None:
        return None
    if (normalize_chromosome(str(roi["chr"])), int(roi["start"]), int(roi["end"])) == (
        normalize_chromosome(str(held["roi_chr"])),
        int(held["roi_start"]),
        int(held["roi_end"]),
    ):
        return None
    return (
        f"The package names the region of interest {visible(roi_query)} ({roi['chr']}:{roi['start']}-{roi['end']}), "
        f"but family '{visible(family_id)}' holds another analysis and its region is {_roi_text(held)}. "
        "A package of one of its analyses does not change the family's region: correct the package's roi "
        "(Correct…), or change the region on the family page first."
    )


async def _apply_manifest_roi(
    session: AsyncSession,
    *,
    bundle: FamilyPackageBundle,
    context: FamilyMetadataContext,
    keep_family_roi: bool = False,
) -> FamilyImportValidationIssue | None:
    """Give the family the region of interest its manifest names. One that does not resolve
    clears the family's: the PGT calls and the NIPT coverage check read the family's
    region, and the one it had need not be the one this package names. The warning returned
    then says so and names the region cleared; the import puts it in its result.
    ``keep_family_roi``: the family holds another analysis and a region (``_keeps_family_roi``),
    which it keeps whatever the manifest names."""
    roi_query = _manifest_roi_value(bundle.manifest)
    if not roi_query:
        return None
    # A family that holds another analysis keeps the region it has (``roi_conflict_message``
    # refused one that states another before the import began): a package gives one only to a
    # family without one, and one that does not resolve clears nothing.
    if keep_family_roi:
        return None
    roi = await resolve_roi(
        session,
        assembly_id=context.assembly_id,
        query=roi_query,
    )
    issue: FamilyImportValidationIssue | None = None
    if roi is None:
        earlier = (
            await session.execute(
                text(
                    """
                    SELECT roi_query, roi_label, roi_chr, roi_start, roi_end
                    FROM families
                    WHERE id = CAST(:family_uuid AS uuid)
                    """
                ),
                {"family_uuid": context.family_uuid},
            )
        ).mappings().first()
        reason = (
            _roi_not_found(roi_query)
            if context.assembly_id
            else (
                f"The manifest's region of interest ({visible(roi_query)}) was not looked up: "
                "the family is in no project with an assembly."
            )
        )
        if earlier is not None and earlier.get("roi_query"):
            outcome = (
                f"The family's region of interest ({_roi_text(dict(earlier))}) was cleared, "
                f"{_ROI_UNREAD}: set it on the family page."
            )
        else:
            outcome = f"The family has no region of interest, {_ROI_UNREAD}: set it on the family page."
        issue = _issue(MANIFEST_ROI_UNRESOLVED, f"{reason} {outcome}")
        # Cleared, and nothing goes into the family's metadata: the warning is in the
        # import's result.
        roi = dict.fromkeys(("query", "label", "source", "assembly_id", "chr", "start", "end"))
    await session.execute(
        text(
            """
            UPDATE families
            SET roi_query = :query,
                roi_label = :label,
                roi_source = :source,
                roi_assembly_id = CAST(:assembly_id AS uuid),
                roi_chr = :chr,
                roi_start = :start,
                roi_end = :end
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": context.family_uuid,
            "query": roi["query"],
            "label": roi["label"],
            "source": roi["source"],
            "assembly_id": roi["assembly_id"],
            "chr": roi["chr"],
            "start": roi["start"],
            "end": roi["end"],
        },
    )
    await session.commit()
    return issue


def _package_family_id(validation: FamilyPackageValidationOut, bundle: FamilyPackageBundle) -> str:
    """The family a validated package writes: the manifest's family (by default its
    folder's), which every PED row matches."""
    return validation.family_id or bundle.ped.family_ids[0]


# `families.metadata.import_unfinished`: the package imports that have begun writing the
# family and not finished, one entry per import (``ImportMark``). An import records its
# entry before it writes anything of the family -- a new family is created with it -- and
# removes it when it ends: completed, failed and flagged `import_incomplete`, or put back
# to its state before the import. An entry that outlives its import marks one that stopped
# part-way, its process ended by a restart, a crash or running out of memory: what it was
# importing may be partly written. Only a later import that completes and imports again,
# replacing it (`overwrite`), what that import had not finished -- the same SNV callset (as
# stored: `auto` as each resolved it), the same samples -- removes the entry. An `update`
# cannot: it skips a dataset that already holds data, partial data included.
#
# A failed overwrite's restore is the exception. It rewrites the family's rows in every
# variant and track table, whichever import or single-file upload wrote them, so once it
# begins, its import's entry lists every dataset the family holds in ClickHouse
# (`imported_scopes`: ``merged_imported_scopes``, which the uploads add to as the imports
# do) besides its own, under `whole_family`, each with its scope (``whole_family_entry``). A restore that puts
# the family back, or that refuses to start, removes the entry too. One that fails
# part-way, or whose process stops in it, leaves it: any dataset of the family may then be
# partly written or missing, whichever import or upload wrote it. Each later import that
# completes with `overwrite` removes from it what it imported again, and each upload with
# `overwrite` what it brought again (``record_family_upload``); the entry goes with the
# last: the family has then been imported again in full. Nothing else removes it.
IMPORT_UNFINISHED_KEY = "import_unfinished"
WHOLE_FAMILY_KEY = "whole_family"

# Every import mark records the analysis it is of (`analysis_type`): each `import_unfinished`
# entry, and each failure the `import_incomplete` flag records. A package import's mark records
# the key of its package's record (``PackageManifest.analysis_key``: the analysis the package
# names, a NIPT's with its pregnancy, or `unspecified` for one that names none); a single-file upload's or a deletion's records none
# (None). The family's analyses share dataset types (`snv`, `qc`, `alignments`…), so the dataset
# a mark names cannot say whose it is. A sign-out of one analysis is gated by its own imports'
# marks and by those of no analysis the family holds (``signout_scope.SignoutScope.holds_mark``),
# and a restore's whole-family entry by every analysis's. A mark of an analysis is completed only
# by an import of that analysis, or by an upload (``_completes``): each analysis's sequencing QC,
# alignments and pipeline record are its own, so another analysis's import of the same dataset
# for the same samples does not bring them again.
MARK_ANALYSIS_KEY = "analysis_type"


class ImportMarkShapeError(ValueError):
    """A family's import mark in a shape no writer writes: its ``import_incomplete`` flag
    (``_flag_payload``), an ``import_unfinished`` entry (``ImportMark``,
    ``whole_family_entry``, ``FamilyWriteMark``), its ``imported_scopes``
    (``merged_imported_scopes``), or a dataset's scope in any of them (``dataset_scopes``).
    Each is written in one shape, and read only in that shape: any other value raises,
    and is never read as something it does not say. A sign-out that meets one fails, so its
    import gate stays closed. The message names the mark, never a value."""

    def __init__(self, mark: str) -> None:
        super().__init__(f"The family's {mark} is not in the shape CoGA writes.")


def _is_name_list(value: Any) -> bool:
    """Whether ``value`` is a list of names (datasets, samples), as every mark writes them."""
    return isinstance(value, list) and all(isinstance(name, str) and name for name in value)


def _is_job(value: Any) -> bool:
    """Whether ``value`` is a job as a mark records it: its id, or None outside a job."""
    return value is None or isinstance(value, str)


def _is_analysis(value: Any) -> bool:
    """Whether ``value`` is the analysis a mark records (``MARK_ANALYSIS_KEY``): the key of the
    imported package's record, or None for an upload's or a deletion's mark."""
    return value is None or (isinstance(value, str) and bool(value))


def _completes(bringer: str | None, mark: str | None) -> bool:
    """Whether what an import of the package record ``bringer`` brings again -- or an upload's,
    None -- can complete a mark of ``mark`` (each as ``MARK_ANALYSIS_KEY`` records it): an
    upload's or a deletion's mark by any, a mark of an analysis by an import of the same
    analysis or by an upload. An upload brings data stored by source alone (small variants,
    structural variants, tracks, repeat calls), as any import does; an analysis's sequencing
    QC, alignments and pipeline record are kept under its own record's key, so another
    analysis's import of the same dataset brings none of them again."""
    return bringer is None or mark is None or bringer == mark


def _written_scope(scope: Any) -> Mapping[str, Any] | None:
    """``scope`` as ``dataset_scopes`` (and an upload, ``small_variant_upload_scope`` and
    the functions after it) writes it: ``source``, text or None, and ``samples``, a list of
    sample IDs or None for a family-level file. None where no scope is recorded: a dataset
    an import did not bring, or an import run without its bookkeeping (no ``ImportMark``).
    Raises ``ImportMarkShapeError`` for any other value."""
    if scope is None:
        return None
    if (
        isinstance(scope, Mapping)
        and "source" in scope
        and "samples" in scope
        and (scope["source"] is None or isinstance(scope["source"], str))
        and (scope["samples"] is None or _is_name_list(scope["samples"]))
    ):
        return scope
    raise ImportMarkShapeError("dataset scope")


# A dataset an import ended with one of these left nothing partly written: it imported
# completely, or with warnings (rows its input got wrong left out), skipped (update mode:
# data was there), or registered its files only. This says only what the import's own
# entry no longer lists as pending: what counts as importing a dataset again is
# ``datasets_brought_again``, which a skip never is.
_FINISHED_DATASET_STATUSES = frozenset({"imported", "warning", "skipped", "registered"})

# A dataset an import ended with one of these brought its data again: completely, or with
# warnings (the rows its input got wrong left out, each named in the job's record).
_IMPORTED_DATASET_STATUSES = frozenset({"imported", "warning"})

# The key of a scope (``dataset_scopes``) whose dataset carries nothing CoGA imports: no file
# or sample entry, or only a file CoGA does not import (``dataset_carries_nothing``). Such a
# dataset brings nothing, so nothing of it can be missing: a failure or entry of it is
# completed by any import or upload that brings the dataset again, its registration included,
# and its registration completes nothing else. Set only when true.
EMPTY_SCOPE_KEY = "empty"


def _carries_nothing(scope: Any) -> bool:
    return isinstance(scope, Mapping) and scope.get(EMPTY_SCOPE_KEY) is True


def datasets_brought_again(endings: Iterable[tuple[str, str]], scopes: Mapping[str, Any]) -> list[str]:
    """The datasets an import brought again, by how it ended each (``endings``: the dataset
    and its status): imported, or imported with warnings; and registered when its package
    carries nothing for it (its scope ``empty``, ``scopes``), so nothing of it can be missing.
    Never one it registered for want of an assembly or of a file it could find or
    read, which may lack data, nor one an update skipped, its rows being there."""
    return sorted(
        {
            str(name)
            for name, status in endings
            if status in _IMPORTED_DATASET_STATUSES
            or (status == "registered" and _carries_nothing(scopes.get(name)))
        }
    )

# The source of an SNV scope whose callset was never resolved: what the manifest's
# `source_format: auto` (the default) says before the file is read. A scope records the
# callset the import stores, `auto` as it resolves; one that still reads `auto`
# names no callset: the import could not read its family VCF when it began
# (``snv_dataset_callset``). It covers nothing, and nothing covers it: two scopes that read
# `auto` may stand for different callsets, and either may have stored another callset than
# an import or upload that names one.
UNRESOLVED_SNV_SOURCE = "auto"


def dataset_scopes(
    bundle: FamilyPackageBundle, dataset_types: Iterable[str]
) -> dict[str, dict[str, Any]]:
    """What an overwrite of each dataset replaces, as its loader replaces it: ``source``,
    the callset the SNV dataset is stored as (its rows of other callsets stay; every other
    dataset has one source of its own), and ``samples``, the samples a per-sample dataset
    names (its other samples' rows stay), or None for one family-level file.

    The SNV callset is the one the import stores (``snv_dataset_callset``): the
    ``source_format`` the dataset declares, or with ``auto`` the callset the loader works
    out from the family VCF, read from the file here, before the import's first write.
    Two imports that leave ``source_format`` at ``auto`` then replace each other's rows only
    when their files are the same callset, and their scopes say so.

    A dataset that carries nothing CoGA imports (``dataset_carries_nothing``) is marked
    ``empty`` (``EMPTY_SCOPE_KEY``): it brings nothing, and nothing of it can be missing."""
    # Imported here: family_package_datasets imports this module.
    from .family_package_datasets import dataset_carries_nothing, snv_dataset_callset

    scopes: dict[str, dict[str, Any]] = {}
    for dataset_type in dataset_types:
        dataset = bundle.manifest.datasets.get(dataset_type)
        samples: list[str] | None = None
        if dataset is not None and not dataset.family_vcf and dataset.per_sample:
            samples = sorted(
                str(sample_id)
                for sample_id, entry in dataset.per_sample.items()
                if isinstance(entry, dict)
            )
        source: str | None = None
        if dataset_type == "snv" and dataset is not None:
            source = snv_dataset_callset(bundle)
        scope: dict[str, Any] = {"source": source, "samples": samples}
        if dataset_type == "coverage" and dataset is not None and samples:
            # What each sample's coverage BED declares it holds, as the import
            # stores it: `unknown` without the manifest's `content`. A per-target table
            # declares nothing.
            contents = {
                str(sample_id): declared_coverage_content(entry.get(COVERAGE_CONTENT_KEY))
                for sample_id, entry in dataset.per_sample.items()
                if isinstance(entry, dict)
                and not entry.get("target_table")
                and (entry.get("bed") or entry.get("file"))
            }
            if contents:
                scope[COVERAGE_CONTENT_KEY] = contents
        if dataset_carries_nothing(bundle, dataset_type):
            scope[EMPTY_SCOPE_KEY] = True
        scopes[dataset_type] = scope
    return scopes


def _scope_covers(replaced: Any, wanted: Any) -> bool:
    """Whether an overwrite that replaced ``replaced`` replaced all of ``wanted``: the same
    source, and every sample of a per-sample dataset (a family-level file covers only a
    family-level file). Never where either is None (nothing brought, or no scope recorded:
    ``_written_scope``), nor for an SNV scope that names no callset
    (``UNRESOLVED_SNV_SOURCE``), on either side.

    A dataset that carried nothing (``empty``) is covered by any scope of it brought again,
    as nothing of it can be missing; one that brings nothing covers only such a dataset,
    never data another import or upload brought."""
    have_scope, want_scope = _written_scope(replaced), _written_scope(wanted)
    if have_scope is None or want_scope is None:
        return False
    if _carries_nothing(want_scope):
        return True
    if _carries_nothing(have_scope):
        return False
    source = have_scope["source"]
    if source == UNRESOLVED_SNV_SOURCE or source != want_scope["source"]:
        return False
    have, want = have_scope["samples"], want_scope["samples"]
    if have is None or want is None:
        return have is None and want is None
    return set(want) <= set(have)


def imported_dataset_scopes(
    imported: Iterable[str],
    scopes: Mapping[str, Any],
    skipped: Mapping[str, Collection[str]],
) -> dict[str, Any]:
    """What an import imported again: each dataset it brought again (``imported``, as
    ``datasets_brought_again`` gives them), with its scope (``scopes``, as ``dataset_scopes``
    gives it) less the samples an update left as they were, their rows being there
    (``skipped``). A skip imports nothing again, so it completes no failure the flag records
    and no entry: a dataset left with no sample, or one whose scope is not split by sample
    and that skipped any, is not listed. A dataset an update skipped whole ends
    ``skipped``, and is not in ``imported``."""
    result: dict[str, Any] = {}
    for name in imported:
        scope = _written_scope(scopes.get(name))
        left_out = {str(sample) for sample in skipped.get(name, ())}
        if not left_out:
            result[name] = scope
            continue
        if scope is None or scope["samples"] is None:
            continue
        kept = sorted(set(scope["samples"]) - left_out)
        if kept:
            result[name] = {**scope, "samples": kept}
    return result


def scope_with_samples(scope: Any, samples: Iterable[str]) -> Any:
    """``scope`` (as ``dataset_scopes`` gives it) with ``samples`` added to the samples it
    names: what a failed dataset is flagged for when its failure may have removed the data
    of samples it does not name (``DatasetLeftMissing``), so that the flag holds until the
    dataset has been imported again for them too. A family-level scope (no samples) covers
    every sample already, and no scope (None) stays none."""
    written = _written_scope(scope)
    if written is None or written["samples"] is None:
        return written
    return {**written, "samples": sorted(set(written["samples"]) | {str(sample) for sample in samples if sample})}


def _names_sample(scope: Any, sample: str) -> bool:
    """Whether ``scope`` (as ``dataset_scopes`` gives it) names ``sample`` among its samples:
    never a family-level file's, which names none."""
    written = _written_scope(scope)
    return written is not None and written["samples"] is not None and sample in written["samples"]


def _scope_without_sample(scope: Mapping[str, Any], sample: str) -> dict[str, Any] | None:
    """A scope that names ``sample`` (``_names_sample``) without it, and without what its
    coverage BED was declared to hold (``content``); None when it named that sample alone.
    The reverse of ``scope_with_samples``, for a sample that is deleted."""
    samples = [named for named in scope["samples"] if named != sample]
    if not samples:
        return None
    narrowed: dict[str, Any] = {**scope, "samples": samples}
    content = scope.get(COVERAGE_CONTENT_KEY)
    if isinstance(content, Mapping):
        declared = {key: value for key, value in content.items() if str(key) != sample}
        if declared:
            narrowed[COVERAGE_CONTENT_KEY] = declared
        else:
            del narrowed[COVERAGE_CONTENT_KEY]
    return narrowed


def _failure_imported_again(
    imported: Mapping[str, Any], name: str, failure: Mapping[str, Any], bringer: str | None
) -> bool:
    """Whether a failure of a dataset was imported again: an import that imported the
    dataset (in any mode -- the failing loader's rows were rolled back or cleaned up, so an
    update finds none and imports it whole, while one whose clean-up left rows is skipped)
    for the scope the failure records (``_scope_covers``), by an import of the package
    record ``bringer`` (None: an upload) that can complete it (``_completes``)."""
    return (
        name in imported
        and _completes(bringer, failure[MARK_ANALYSIS_KEY])
        and _scope_covers(imported[name], failure["scope"])
    )


# `import_incomplete.failed_scopes`: for each failed dataset, every scope it failed for --
# each callset of the small variants, each set of samples of a per-sample dataset, each
# analysis's -- oldest first, each with the import job whose record holds its error (None: an
# upload, or an import run outside a job), the analysis it is of (``MARK_ANALYSIS_KEY``), when
# it failed (`at`) and the datasets the import it failed in did import (`imported_datasets`). A
# later failure of the same dataset under another scope, or of another analysis, never replaces
# an earlier one: each leaves the flag only once an import or upload that can complete it has
# brought that scope again.
FAILED_SCOPES_KEY = "failed_scopes"

# `import_incomplete.failed_analysis_types`: for each failed dataset, the analyses its failures
# are of (``MARK_ANALYSIS_KEY``), each once, None (an upload's) first, then by name.
FAILED_ANALYSES_KEY = "failed_analysis_types"


def _is_failure(item: Any) -> bool:
    """Whether ``item`` is one failure as ``_flag_payload`` writes it: its scope
    (``_written_scope``, which raises for a scope in another shape), its job, its analysis,
    when it failed and what its import did import."""
    if not (
        isinstance(item, Mapping)
        and "scope" in item
        and _is_job(item.get("job_id"))
        and MARK_ANALYSIS_KEY in item
        and _is_analysis(item[MARK_ANALYSIS_KEY])
        and isinstance(item.get("at"), str)
        and _is_name_list(item.get("imported_datasets"))
    ):
        return False
    _written_scope(item["scope"])
    return True


def _is_failure_list(items: Any) -> bool:
    """Whether ``items`` lists a failed dataset's failures as ``_flag_payload`` writes them:
    at least one, each a failure (``_is_failure``)."""
    return isinstance(items, list) and bool(items) and all(_is_failure(item) for item in items)


def _analyses_listed(analyses: Iterable[str | None]) -> list[str | None]:
    """``analyses`` (as ``MARK_ANALYSIS_KEY`` records them) each once, None first, then by
    name: how ``failed_analysis_types`` lists a dataset's."""
    return sorted(set(analyses), key=lambda analysis: (analysis is not None, analysis or ""))


def read_import_flag(flag: Any) -> Mapping[str, Any] | None:
    """A family's stored ``import_incomplete`` flag, None when it has none. The flag is
    as ``_flag_payload`` writes it: when (``at``), the failed and the imported datasets,
    the flag's job (``job_id``), the job of each failed dataset's latest failure
    (``failed_jobs``), the analyses of each one's failures (``failed_analysis_types``) and
    each of its failures (``failed_scopes``). Raises ``ImportMarkShapeError`` for any other
    value."""
    if flag is None:
        return None
    if isinstance(flag, Mapping):
        failed: Any = flag.get("failed_datasets")
        jobs = flag.get("failed_jobs")
        analyses = flag.get(FAILED_ANALYSES_KEY)
        listed = flag.get(FAILED_SCOPES_KEY)
        if (
            isinstance(flag.get("at"), str)
            and _is_name_list(failed)
            and _is_name_list(flag.get("imported_datasets"))
            and _is_job(flag.get("job_id"))
            and isinstance(jobs, Mapping)
            and set(jobs) == set(failed)
            and all(_is_job(job) for job in jobs.values())
            and isinstance(listed, Mapping)
            and set(listed) == set(failed)
            and all(_is_failure_list(items) for items in listed.values())
            and isinstance(analyses, Mapping)
            and set(analyses) == set(failed)
            and all(
                analyses[name]
                == _analyses_listed(item[MARK_ANALYSIS_KEY] for item in listed[name])
                for name in failed
            )
        ):
            return flag
    raise ImportMarkShapeError("import_incomplete flag")


# The keys of one failure, as ``_flag_payload`` writes it.
_FAILURE_KEYS = ("scope", "job_id", MARK_ANALYSIS_KEY, "at", "imported_datasets")


def _flag_failures(flag: Mapping[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The datasets a flag (as ``read_import_flag`` reads it) names as failed, each with
    every failure of it the flag records, oldest first (``failed_scopes``)."""
    return {
        str(name): [{key: item[key] for key in _FAILURE_KEYS} for item in items]
        for name, items in flag[FAILED_SCOPES_KEY].items()
    }


def _flag_payload(
    failures: Mapping[str, list[dict[str, Any]]],
    *,
    at: Any,
    job_id: Any,
    imported: Iterable[str],
) -> dict[str, Any]:
    """The ``import_incomplete`` flag naming ``failures`` (each failed dataset with every
    failure of it, oldest first). ``failed_jobs`` names, for each, the job of its latest
    failure: the one job the family pages and a sign-out name for it;
    ``failed_analysis_types`` the analyses its failures are of."""
    names = sorted(failures)
    return {
        "at": at,
        "failed_datasets": names,
        "imported_datasets": sorted({str(name) for name in imported}),
        "job_id": job_id,
        "failed_jobs": {name: failures[name][-1]["job_id"] for name in names},
        FAILED_ANALYSES_KEY: {
            name: _analyses_listed(item[MARK_ANALYSIS_KEY] for item in failures[name]) for name in names
        },
        FAILED_SCOPES_KEY: {
            name: [{key: item[key] for key in _FAILURE_KEYS} for item in failures[name]]
            for name in names
        },
    }


def _failures_not_imported_again(
    failures: Mapping[str, list[dict[str, Any]]],
    imported_scopes: Mapping[str, Any],
    bringer: str | None,
) -> dict[str, list[dict[str, Any]]]:
    """``failures`` without each one an import of the package record ``bringer`` (None: an
    upload) brought again (``imported_scopes``: the scope of each dataset it brought), and
    without a dataset once none of its failures is left."""
    left: dict[str, list[dict[str, Any]]] = {}
    for name, items in failures.items():
        kept = [
            item for item in items if not _failure_imported_again(imported_scopes, name, item, bringer)
        ]
        if kept:
            left[name] = kept
    return left


def merged_import_failure(
    stored: Any,
    *,
    at: str,
    job_id: str | None,
    analysis_type: str | None,
    failed: Iterable[str],
    imported: Iterable[str],
    scopes: Mapping[str, Any],
    imported_scopes: Mapping[str, Any],
) -> dict[str, Any]:
    """The ``import_incomplete`` flag after an import of the package record ``analysis_type``
    (None: an upload) that failed for ``failed``: its own failures, each recording that
    analysis, and those of the flag already stored (``stored``, None when there is none)
    that it did not import again (``imported_scopes``: the scope of each dataset it
    imported). A later failure never drops an earlier one, of another dataset or of the
    same dataset under another scope (another callset, other samples) or of another
    analysis: each failure keeps its scope, its analysis and the job whose record holds its
    error, and leaves the flag only once an import or upload that can complete it
    (``_completes``) has brought its scope again. The same scope of the same analysis failing
    again is one failure, with its latest job. Raises ``ImportMarkShapeError`` for a stored
    flag in another shape."""
    flag = read_import_flag(stored)
    did_import = sorted({str(name) for name in imported})
    failures = _failures_not_imported_again(
        _flag_failures(flag) if flag is not None else {}, imported_scopes, analysis_type
    )
    for name in sorted({str(name) for name in failed}):
        scope = scopes.get(name)
        earlier = [
            item
            for item in failures.get(name, [])
            if _canonical(item["scope"]) != _canonical(scope) or item[MARK_ANALYSIS_KEY] != analysis_type
        ]
        failures[name] = [
            *earlier,
            {
                "scope": scope,
                "job_id": job_id,
                MARK_ANALYSIS_KEY: analysis_type,
                "at": at,
                "imported_datasets": did_import,
            },
        ]
    return _flag_payload(failures, at=at, job_id=job_id, imported=did_import)


def analysis_import_flag(stored: Any, holds: Callable[[str | None], bool]) -> Mapping[str, Any] | None:
    """The ``import_incomplete`` flag a sign-out of one of the family's analyses reads: the
    failures of the stored flag whose analysis ``holds`` takes
    (``signout_scope.SignoutScope.holds_mark``), and with them alone the flag's time, job and
    imported datasets, those of its latest failure. Built from those failures alone, so that
    another analysis's failure, or the striking of one, leaves it as it is. A flag that names
    no failure (an import that failed after marking the family and before its first dataset)
    did not record what it left out, or whose: it is every sign-out's, as stored. None when no
    failure of the scope is left, or there is no flag. Raises ``ImportMarkShapeError`` for a
    stored flag in another shape."""
    flag = read_import_flag(stored)
    if flag is None:
        return None
    failures = _flag_failures(flag)
    if not failures:
        return flag
    kept: dict[str, list[dict[str, Any]]] = {}
    for name, items in failures.items():
        held = [item for item in items if holds(item[MARK_ANALYSIS_KEY])]
        if held:
            kept[name] = held
    if not kept:
        return None
    latest = max(
        (item for items in kept.values() for item in items),
        key=lambda item: (item["at"], item["job_id"] or ""),
    )
    return _flag_payload(
        kept, at=latest["at"], job_id=latest["job_id"], imported=latest["imported_datasets"]
    )


@dataclass(frozen=True)
class FailuresLeft:
    """What of an ``import_incomplete`` flag a completed import, or an upload, leaves: the
    flag to store (None: none), whether that changes the flag stored (``changed``), and the
    failed datasets still to bring again, each with the job of its latest failure
    (``failed``) and the job of each of its failures, oldest first (``jobs``)."""

    flag: Mapping[str, Any] | None
    failed: dict[str, str | None]
    jobs: dict[str, list[str | None]] = field(default_factory=dict)
    changed: bool = False


def failures_left_after(
    stored: Any, imported_scopes: Mapping[str, Any], *, analysis_type: str | None
) -> FailuresLeft:
    """The ``import_incomplete`` flag after an import of the package record ``analysis_type``
    that completed, or an upload (None), having brought ``imported_scopes``: each failure it
    brought again, for the scope the failure records, and that it can complete
    (``_completes``), leaves the flag; a dataset leaves it with its last failure, and the flag
    goes with the last dataset. A flag nothing left stays as it was stored. Raises
    ``ImportMarkShapeError`` for a stored flag in another shape.

    When the failures left are all one job's (or all of no job: uploads), that job becomes
    the flag's ``job_id``, the job the family pages and a sign-out name when one job holds
    every error: the failure that set the flag may have been brought again, and its job then
    holds none of them. Its time (``at``) stays."""
    flag = read_import_flag(stored)
    if flag is None:
        return FailuresLeft(flag=None, failed={})
    failures = _flag_failures(flag)
    left = _failures_not_imported_again(failures, imported_scopes, analysis_type)
    if not left:
        return FailuresLeft(flag=None, failed={}, changed=True)
    changed = sum(map(len, left.values())) != sum(map(len, failures.values()))
    return FailuresLeft(
        flag=_flag_with_failures(flag, left) if changed else flag,
        failed={name: left[name][-1]["job_id"] for name in sorted(left)},
        jobs={name: [item["job_id"] for item in left[name]] for name in sorted(left)},
        changed=changed,
    )


def _flag_with_failures(
    stored: Mapping[str, Any], left: Mapping[str, list[dict[str, Any]]]
) -> dict[str, Any]:
    """``stored`` (a flag as ``read_import_flag`` reads it) naming only the failures
    ``left``, none of them empty: its time (``at``) and the datasets it says imported kept,
    and its ``job_id`` the job of the failures left when they are all one job's (or all of
    no job: uploads), else as it was (``failures_left_after``)."""
    jobs_left = {item["job_id"] for items in left.values() for item in items}
    return _flag_payload(
        left,
        at=stored["at"],
        job_id=next(iter(jobs_left)) if len(jobs_left) == 1 else stored["job_id"],
        imported=stored["imported_datasets"],
    )


def flag_without_sample(stored: Any, sample: str) -> Mapping[str, Any] | None:
    """The ``import_incomplete`` flag once ``sample`` is deleted
    (``FamilyDeletion.finished``): each failure's scope without the sample
    (``_scope_without_sample``). A failure that named it alone goes, as nothing of a sample
    that is gone can be missing; one that named other samples too keeps them, as their data
    may still be; one of a family-level file names no sample and stays, as the others' part
    of it may still be missing. A dataset goes with its last failure, and the flag (None)
    with its last dataset. ``stored`` itself when no failure names the sample, or when there
    is none. Raises ``ImportMarkShapeError`` for a stored flag in another shape.

    No import or upload can bring a deleted sample's data again, so a failure naming it would
    never leave the flag, which would gate sign-out for good."""
    flag = read_import_flag(stored)
    if flag is None:
        return None
    failures = _flag_failures(flag)
    left: dict[str, list[dict[str, Any]]] = {}
    struck = False
    for name, items in failures.items():
        kept: list[dict[str, Any]] = []
        for item in items:
            if not _names_sample(item["scope"], sample):
                kept.append(item)
                continue
            struck = True
            scope = _scope_without_sample(item["scope"], sample)
            if scope is not None:
                kept.append({**item, "scope": scope})
        if kept:
            left[name] = kept
    if not struck:
        return flag
    return _flag_with_failures(flag, left) if left else None


@dataclass(frozen=True)
class ImportStateLeft:
    """What a completed import leaves marking the family: other imports' unfinished
    entries, and what of the ``import_incomplete`` flag it did not import again."""

    unfinished: dict[str, Any]
    failures: FailuresLeft


@dataclass(frozen=True)
class ImportMark:
    """One import's entry in ``families.metadata.import_unfinished``.

    Keyed by its job's id, or, run outside a job, by an id of its own run. ``at`` is when
    it began writing the family, ``datasets`` what it set out to import, ``analysis_type``
    the key of its package's record (``package_record_key``: the analysis whose sign-out the
    entry gates, ``MARK_ANALYSIS_KEY``) and ``scopes`` what an overwrite of each replaces
    (``dataset_scopes``); the entry also records the datasets it has finished
    (``finished_datasets``), so after a stop the others (``pending_datasets``) are those that
    may be partly written or missing. The failures it flags record the same analysis.
    """

    key: str
    job_id: str | None
    at: str
    datasets: tuple[str, ...]
    analysis_type: str
    scopes: Mapping[str, Mapping[str, Any]] = field(default_factory=dict, hash=False)

    @classmethod
    def begin(
        cls,
        *,
        job_id: str | None,
        datasets: Iterable[str],
        analysis_type: str,
        scopes: Mapping[str, Mapping[str, Any]] | None = None,
    ) -> "ImportMark":
        return cls(
            key=job_id or f"run-{uuid4().hex}",
            job_id=job_id,
            at=datetime.now(timezone.utc).isoformat(),
            datasets=tuple(sorted(set(datasets))),
            analysis_type=analysis_type,
            scopes=dict(scopes or {}),
        )

    def entry(self, finished: Iterable[str] = ()) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "at": self.at,
            MARK_ANALYSIS_KEY: self.analysis_type,
            "datasets": list(self.datasets),
            "finished_datasets": sorted(set(finished)),
            "scopes": {name: dict(scope) for name, scope in sorted(self.scopes.items())},
        }


def pending_datasets(entry: Mapping[str, Any]) -> set[str]:
    """What an unfinished import had not finished, so may have left partly written or
    missing: the datasets it set out to import less those it finished (an entry as
    ``read_unfinished_entries`` reads it)."""
    return set(entry["datasets"]) - set(entry["finished_datasets"])


def _written_item(item: Any) -> Mapping[str, Any]:
    """An item of a whole-family entry as ``_scope_items`` and ``reached_items`` write it:
    its dataset and its scope (``_written_scope``), and with ``sample`` the one sample's
    part of a family-level file it stands for (``ITEM_SAMPLE_KEY``). Raises
    ``ImportMarkShapeError`` for any other value."""
    if (
        isinstance(item, Mapping)
        and isinstance(item.get("dataset"), str)
        and item["dataset"]
        and "scope" in item
        and (ITEM_SAMPLE_KEY not in item or (isinstance(item[ITEM_SAMPLE_KEY], str) and item[ITEM_SAMPLE_KEY]))
    ):
        _written_scope(item["scope"])
        return item
    raise ImportMarkShapeError("import_unfinished entry")


def _written_entry(entry: Any) -> Mapping[str, Any]:
    """An ``import_unfinished`` entry as its writers write it: its job (None outside one),
    when it began (``at``), the analysis it is of (``MARK_ANALYSIS_KEY``: an import's
    package record, None for an upload's or a deletion's), its datasets and those it
    finished, and its datasets' scopes (an import's own entry, ``ImportMark.entry``:
    ``scopes``, each as ``dataset_scopes`` gives it), its items (a whole-family one,
    ``whole_family_entry``, and the mark of an upload or a deletion, ``FamilyWriteMark``:
    ``whole_family``), or both. Raises ``ImportMarkShapeError`` for any other value."""
    if (
        isinstance(entry, Mapping)
        and _is_job(entry.get("job_id"))
        and isinstance(entry.get("at"), str)
        and MARK_ANALYSIS_KEY in entry
        and _is_analysis(entry[MARK_ANALYSIS_KEY])
        and _is_name_list(entry.get("datasets"))
        and _is_name_list(entry.get("finished_datasets"))
        and ("scopes" in entry or WHOLE_FAMILY_KEY in entry)
    ):
        scopes = entry.get("scopes", {})
        listed = entry.get(WHOLE_FAMILY_KEY, [])
        if (
            isinstance(scopes, Mapping)
            and all(isinstance(scope, Mapping) for scope in scopes.values())
            and isinstance(listed, list)
        ):
            for scope in scopes.values():
                _written_scope(scope)
            for item in listed:
                _written_item(item)
            return entry
    raise ImportMarkShapeError("import_unfinished entry")


def read_unfinished_entries(raw: Any) -> dict[str, Mapping[str, Any]]:
    """A family's stored ``import_unfinished`` map, by key, each entry as its writers write
    it (``_written_entry``); empty when it has none. Raises ``ImportMarkShapeError`` for a
    value, or an entry, in another shape."""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ImportMarkShapeError("import_unfinished map")
    return {str(key): _written_entry(entry) for key, entry in raw.items()}


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str)


def _scope_items(dataset: str, scope: Any) -> list[dict[str, Any]]:
    """A dataset's scope as ``imported_scopes`` and a whole-family entry list it: a
    per-sample scope one sample at a time, as an overwrite of each sample replaces it. No
    scope (None, ``_written_scope``) is listed as none: no import can be shown to cover it.
    A dataset that carries nothing stays marked so (``EMPTY_SCOPE_KEY``).

    A coverage BED's scope also says what each sample's BED declared it holds
    (``content``: one value for an upload's sample, or sample -> value for a package's
    ``coverage`` dataset), and each sample's item keeps its own. It says what the
    data is, not what an overwrite replaces: ``_scope_covers`` does not read it."""
    written = _written_scope(scope)
    if written is None:
        return [{"dataset": dataset, "scope": None}]
    source, samples = written["source"], written["samples"]
    empty = {EMPTY_SCOPE_KEY: True} if _carries_nothing(written) else {}
    content = written.get(COVERAGE_CONTENT_KEY)

    def item(item_samples: Any, name: str | None = None) -> dict[str, Any]:
        item_scope: dict[str, Any] = {"source": source, "samples": item_samples, **empty}
        declared = content.get(name) if isinstance(content, Mapping) else content
        if declared is not None and not isinstance(declared, Mapping):
            item_scope[COVERAGE_CONTENT_KEY] = declared
        return {"dataset": dataset, "scope": item_scope}

    if samples:
        return [item([name], name) for name in sorted(set(samples))]
    return [item(samples)]


def _scope_identity(scope: Any) -> Any:
    """A scope as an overwrite replaces it: without what its data was declared to hold
    (``content``), so that a later record of the same dataset and sample replaces an
    earlier one's declaration rather than standing beside it."""
    if isinstance(scope, Mapping) and COVERAGE_CONTENT_KEY in scope:
        return {key: value for key, value in scope.items() if key != COVERAGE_CONTENT_KEY}
    return scope


def merged_imported_scopes(
    stored: Any, additions: Iterable[tuple[str, Any]]
) -> dict[str, list[dict[str, Any]]]:
    """``families.metadata.imported_scopes`` with each (dataset, scope) of ``additions``
    added: by dataset, each scope once, one sample at a time, sorted.

    The key holds what the family's imports imported, and its single-file uploads brought,
    each dataset with its scope as ``dataset_scopes`` gives it: what a restore may remove
    that its own import did not carry. An import adds what it imported when it ends, under
    the family row's lock, with its flag or its clear, and what an earlier import that
    stopped had finished once that one's entry goes; an upload adds what it brought with
    its own commit (``record_family_upload``). An addition without a scope (an import run
    without its bookkeeping) adds nothing, nor does one of a dataset that carried nothing
    (``EMPTY_SCOPE_KEY``): the family holds nothing of it. A coverage BED's item says what
    the BED declared it holds (``content``), and a later addition for the same sample
    replaces it. Raises ``ImportMarkShapeError`` for a stored value in another shape: the
    map this writes, of lists of scopes (``_written_scope``), or none."""
    if stored is not None and not (
        isinstance(stored, Mapping)
        and all(
            isinstance(scopes, list) and all(isinstance(scope, Mapping) for scope in scopes)
            for scopes in stored.values()
        )
    ):
        raise ImportMarkShapeError("imported_scopes record")
    pairs: list[tuple[str, Any]] = [
        (str(dataset), scope) for dataset, scopes in (stored or {}).items() for scope in scopes
    ]
    pairs.extend(
        (str(dataset), scope)
        for dataset, scope in additions
        if scope is not None and not _carries_nothing(scope)
    )
    merged: dict[str, dict[str, Any]] = {}
    for dataset, scope in pairs:
        for item in _scope_items(dataset, scope):
            merged.setdefault(dataset, {})[_canonical(_scope_identity(item["scope"]))] = item["scope"]
    return {
        dataset: [scopes[key] for key in sorted(scopes)]
        for dataset, scopes in sorted(merged.items())
    }


def whole_family_entry(
    mark: ImportMark,
    *,
    imported: Any,
    unfinished: Mapping[str, Any],
    family_samples: Collection[str] | None = None,
) -> dict[str, Any]:
    """This import's ``import_unfinished`` entry once its restore begins: the restore
    rewrites the family's rows in every variant and track table, whichever import or upload
    wrote them, so until the family has been imported again in full, any of its datasets may
    be partly written or missing. It lists, under ``whole_family``, every dataset the family
    holds -- what its imports imported and its single-file uploads brought (``imported``:
    ``imported_scopes``) and what the other imports that have not finished set out to
    import -- and every dataset of this import, each with its scope, one sample at a time;
    ``datasets`` names them all and none is finished. A sample that is no longer the
    family's (``family_samples``) is left out: no import of the family can name it.

    Of the datasets this import did not carry, only those ClickHouse holds are listed
    (``dataset_clickhouse_stores``): the restore rewrites ClickHouse table by table, but puts
    Postgres back in one transaction, which a failure rolls back whole, so it cannot leave a
    dataset held in Postgres alone (repeats, Paraphase, QC, phenotypes) partly written. Those
    of this import are all listed, as its flag names each as failed."""
    pairs: list[tuple[str, Any]] = [(name, mark.scopes.get(name)) for name in mark.datasets]
    for dataset, held in merged_imported_scopes(imported, ()).items():
        pairs.extend((dataset, scope) for scope in held if dataset_clickhouse_stores(dataset))
    for key, other in unfinished.items():
        if key == mark.key:
            continue
        if is_whole_family_entry(other):
            pairs.extend(
                (item["dataset"], item["scope"])
                for item in other[WHOLE_FAMILY_KEY]
                if dataset_clickhouse_stores(item["dataset"])
            )
            continue
        scopes = other["scopes"]
        pairs.extend(
            (name, scopes.get(name))
            for name in sorted(set(other["datasets"]))
            if dataset_clickhouse_stores(name)
        )
    members = {str(sample) for sample in family_samples} if family_samples else None
    items: dict[str, dict[str, Any]] = {}
    for dataset, scope in pairs:
        for item in _scope_items(dataset, scope):
            samples = item["scope"]["samples"] if item["scope"] is not None else None
            if members is not None and samples and not set(samples) <= members:
                continue
            items[_canonical(item)] = item
    listed_items = [items[key] for key in sorted(items)]
    entry = mark.entry()
    entry["datasets"] = sorted({item["dataset"] for item in listed_items})
    entry[WHOLE_FAMILY_KEY] = listed_items
    return entry


def whole_family_left(entry: Mapping[str, Any], replaced: Mapping[str, Any]) -> dict[str, Any] | None:
    """A whole-family entry after an import that completed with ``overwrite``, or a
    single-file upload with ``overwrite``, replacing ``replaced`` (each dataset it imported
    or brought, with its scope): without what it covered (``_scope_covers``), or None when
    it covered all that was left (an entry as ``read_unfinished_entries`` reads it)."""
    left = [
        item
        for item in entry[WHOLE_FAMILY_KEY]
        if not _scope_covers(replaced.get(item["dataset"]), item["scope"])
    ]
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted({item["dataset"] for item in left}),
        "finished_datasets": [],
        WHOLE_FAMILY_KEY: left,
    }


def is_whole_family_entry(entry: Mapping[str, Any]) -> bool:
    """Whether an ``import_unfinished`` entry lists its items under ``whole_family``: the
    one a restore leaves, or the mark of an upload or a deletion (``FamilyWriteMark``)."""
    return WHOLE_FAMILY_KEY in entry


async def _mark_family_import_unfinished(
    session: AsyncSession,
    *,
    family_uuid: str,
    mark: ImportMark,
    finished: Iterable[str] = (),
    entry: Mapping[str, Any] | None = None,
) -> None:
    """Write this import's entry into ``import_unfinished`` (created if the map or the
    entry is missing), and commit: ``mark``'s entry with ``finished``, or ``entry`` as
    given. Raises: the caller decides whether the import may go on without it."""
    await _write_unfinished_entry(
        session,
        family_uuid=family_uuid,
        key=mark.key,
        entry=dict(entry) if entry is not None else mark.entry(finished),
    )


async def _write_unfinished_entry(
    session: AsyncSession,
    *,
    family_uuid: str,
    key: str,
    entry: Mapping[str, Any],
) -> None:
    """Write ``entry`` under ``key`` into the family's ``import_unfinished`` (created if the
    map or the entry is missing), and commit. Raises."""
    await session.execute(
        text(
            """
            UPDATE families
            SET metadata = jsonb_set(
                metadata,
                '{import_unfinished}',
                COALESCE(metadata -> 'import_unfinished', '{}'::jsonb)
                    || jsonb_build_object(CAST(:import_key AS text), CAST(:entry AS jsonb)),
                true
            )
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": family_uuid,
            "import_key": key,
            "entry": json.dumps(dict(entry)),
        },
    )
    await session.commit()


async def _record_family_import_finished(
    session: AsyncSession,
    family_context: FamilyMetadataContext,
    mark: ImportMark,
    finished: Iterable[str],
) -> None:
    """Record in this import's entry the datasets it has finished. Best-effort: one it
    fails to record counts as not finished, which only keeps more of the import pending."""
    try:
        await _mark_family_import_unfinished(
            session, family_uuid=family_context.family_uuid, mark=mark, finished=finished
        )
    except Exception:  # an unrecorded dataset stays pending: the safe side
        logger.warning(
            "Failed to record the finished datasets of the import of family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


# `metadata` without the entry `:import_key` in import_unfinished, and without the map once
# that empties it; unchanged when there is no such entry (or no key: an import outside
# the bookkeeping, as a test runs one).
_WITHOUT_IMPORT_ENTRY = """
CASE
    WHEN CAST(:import_key AS text) IS NULL
         OR metadata -> 'import_unfinished' IS NULL
         OR NOT ((metadata -> 'import_unfinished') ? CAST(:import_key AS text))
        THEN metadata
    WHEN (metadata -> 'import_unfinished') - CAST(:import_key AS text) = '{}'::jsonb
        THEN metadata - 'import_unfinished'
    ELSE jsonb_set(
        metadata,
        '{import_unfinished}',
        (metadata -> 'import_unfinished') - CAST(:import_key AS text)
    )
END
"""


# The row an import's failure (or its restore) is written to, read under its lock: by the
# family's uuid, or by its identifier (an import that failed before it had the family's
# context).
# The family's import state, read under its row's lock, with the sample IDs of its active members
# (``family_samples``): every analysis's, whichever import's package listed them, as a restore
# rewrites the rows of each (``whole_family_entry``).
_FAILURE_ROW = """
SELECT f.id::text AS family_uuid,
       f.metadata -> 'import_incomplete' AS flag,
       f.metadata -> 'import_unfinished' AS unfinished,
       f.metadata -> 'imported_scopes' AS imported_scopes,
       ARRAY(
           SELECT s.sample_id
           FROM family_members fm
           JOIN samples s ON s.id = fm.sample_id
           WHERE fm.family_id = f.id AND fm.active
           ORDER BY s.sample_id
       ) AS family_samples
FROM families f
WHERE {where}
FOR UPDATE OF f
"""
_FAILURE_ROW_BY_UUID = _FAILURE_ROW.format(where="f.id = CAST(:family_uuid AS uuid)")
_FAILURE_ROW_BY_FAMILY_ID = _FAILURE_ROW.format(where="f.family_id = :family_id")


async def _write_import_failure(
    session: AsyncSession,
    *,
    family_uuid: str | None = None,
    family_id: str | None = None,
    failed_datasets: Iterable[str],
    imported_datasets: Iterable[str],
    job_id: str | None,
    analysis_type: str | None,
    import_key: str | None,
    scopes: Mapping[str, Any],
    imported_scopes: Mapping[str, Any],
    only_with_entry: bool = False,
    keep: ImportMark | None = None,
) -> dict[str, Any] | None:
    """Write an import's failure into the family's ``import_incomplete`` flag, each failure
    recording the import's package record (``analysis_type``; None: an upload), merged with
    the flag already there (``merged_import_failure``), add what it imported to
    ``imported_scopes``, and remove the import's ``import_unfinished`` entry -- or, with
    ``keep`` (its mark), write that entry as the whole-family one a restore that failed
    part-way leaves (``whole_family_entry``, over the family's active members, those of each of
    its analyses) -- in one transaction under the row's lock.
    With ``only_with_entry``, only where the import's entry is. Raises on a database error;
    returns the family's ``import_unfinished`` as written ({}: none), or None when there
    was nothing to write."""
    if family_uuid is not None:
        row_sql, params = _FAILURE_ROW_BY_UUID, {"family_uuid": family_uuid}
    elif family_id is not None:
        row_sql, params = _FAILURE_ROW_BY_FAMILY_ID, {"family_id": family_id}
    else:
        raise ValueError("An import failure is written to a family, and none was named")
    row = (await session.execute(text(row_sql), params)).mappings().first()
    entries = read_unfinished_entries(row["unfinished"]) if row is not None else {}
    if row is None or (only_with_entry and (import_key is None or import_key not in entries)):
        await session.rollback()
        return None
    payload = merged_import_failure(
        row["flag"],
        at=datetime.now(timezone.utc).isoformat(),
        job_id=job_id,
        analysis_type=analysis_type,
        failed=failed_datasets,
        imported=imported_datasets,
        scopes=scopes,
        imported_scopes=imported_scopes,
    )
    if keep is not None:
        entries[keep.key] = whole_family_entry(
            keep,
            imported=row.get("imported_scopes"),
            unfinished=entries,
            family_samples=row.get("family_samples"),
        )
    elif import_key is not None:
        entries.pop(import_key, None)
    recorded = merged_imported_scopes(row.get("imported_scopes"), imported_scopes.items())
    await session.execute(
        text(
            f"""
            UPDATE families
            SET metadata = {_WITH_IMPORT_STATE}
            WHERE id = CAST(:family_uuid AS uuid)
            """
        ),
        {
            "family_uuid": row["family_uuid"],
            "flag": json.dumps(payload),
            "unfinished": json.dumps(entries or None),
            "imported_scopes": json.dumps(recorded or None),
        },
    )
    await session.commit()
    return entries


async def _end_import_failed_before_datasets(
    session: AsyncSession, *, family_id: str, mark: ImportMark
) -> bool:
    """Swap this import's entry for the ``import_incomplete`` flag, naming every dataset it
    set out to import as failed: it failed after it marked the family and before its first
    dataset, so it wrote none of them. Merged with a flag already there. Only where its
    entry is -- not when it failed before marking the family. Best-effort: an entry left
    in place keeps the family marked. True when the swap was made."""
    try:
        # What failed may have left a failed transaction behind.
        await session.rollback()
        written = await _write_import_failure(
            session,
            family_id=family_id,
            failed_datasets=mark.datasets,
            imported_datasets=(),
            job_id=mark.job_id,
            analysis_type=mark.analysis_type,
            import_key=mark.key,
            scopes=mark.scopes,
            imported_scopes={},
            only_with_entry=True,
        )
        return written is not None
    except Exception:  # the entry stays: the family stays marked
        # Named by the import (its job, or its own run), not the family's ID.
        logger.warning("Failed to record the failed import %s on its family", mark.key, exc_info=True)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass
        return False


async def _end_family_import_unfinished(
    session: AsyncSession, family_context: FamilyMetadataContext, *, import_key: str
) -> None:
    """Remove this import's entry: it ended with the family as it was before it (a failed
    overwrite put back). Best-effort: an entry left in place keeps the family marked,
    the safe side."""
    try:
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITHOUT_IMPORT_ENTRY}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {"family_uuid": family_context.family_uuid, "import_key": import_key},
        )
        await session.commit()
    except Exception:  # the entry stays: the family stays marked
        logger.warning(
            "Failed to remove the unfinished-import entry of family %s",
            family_context.family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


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
            await session.execute(
                text(
                    """
                    INSERT INTO sample_projects (sample_id, project_id)
                    SELECT id, CAST(:project_id AS uuid)
                    FROM samples
                    WHERE family_id = CAST(:family_uuid AS uuid)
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


# The family's metadata with each import-state key set to its new value: :flag for
# import_incomplete and :unfinished for import_unfinished (a JSON null removes the key), and
# :imported_scopes for imported_scopes (a JSON null leaves it as it is).
_WITH_IMPORT_STATE = """
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb THEN {recorded} - 'import_unfinished'
    ELSE jsonb_set({recorded}, '{{import_unfinished}}', CAST(:unfinished AS jsonb), true)
END
""".format(
    recorded="""(
    CASE
        WHEN CAST(:imported_scopes AS jsonb) = 'null'::jsonb THEN {flagged}
        ELSE jsonb_set({flagged}, '{{imported_scopes}}', CAST(:imported_scopes AS jsonb), true)
    END
)""".format(
        flagged="""(
    CASE
        WHEN CAST(:flag AS jsonb) = 'null'::jsonb
            THEN metadata - 'import_incomplete'
        ELSE jsonb_set(metadata, '{import_incomplete}', CAST(:flag AS jsonb), true)
    END
)"""
    )
)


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


# A single-file upload records what it brought in `imported_scopes`, as an import records
# what it imported: a restore that fails part-way rewrites the family's rows whichever
# import or upload wrote them, so its whole-family entry must name an upload's data too.
# Each upload records under the dataset, and with the scope, that a package import of the
# same data records: the package dataset whose loader replaces the same rows, where there
# is one, so that an overwrite of either brings again what the other brought; a name of its
# own where there is none.


def small_variant_upload_scope(callset: str) -> tuple[str, dict[str, Any]]:
    """What a family small-variant upload of ``callset`` brought (the source its rows are
    stored under, ``auto`` as the upload resolved it). Imputed genotypes (``glimpse2``),
    with the haplotype blocks made from them, are what a package ``haplotypes`` dataset
    brings; any other callset is what a package ``snv`` dataset stored as that callset
    brings (its ``source_format``, or ``auto`` as the import resolved it:
    ``dataset_scopes``). Each loads its family VCF through the same loader, which replaces
    the family's rows of that callset."""
    if callset == "glimpse2":
        return "haplotypes", {"source": None, "samples": None}
    return "snv", {"source": callset, "samples": None}


def structural_variant_upload_scope(record_format: str, sample_id: str) -> tuple[str, dict[str, Any]]:
    """What an upload of one sample's structural variants from one caller (``sniffles``,
    ``spectre``, ``manual``) brought. No package dataset stores that caller's calls, so it
    has a dataset of its own, ``sv_<caller>``."""
    return f"sv_{record_format}", {"source": None, "samples": [sample_id]}


def repeat_upload_scope(sample_id: str) -> tuple[str, dict[str, Any]]:
    """What a TRGT upload of one sample's calls brought: what a package ``repeats_trgt``
    dataset's file for that sample brings, which replaces the sample's TRGT calls as the
    upload does."""
    return "repeats_trgt", {"source": None, "samples": [sample_id]}


def interval_track_upload_scope(
    bed_type: str, sample_id: str, *, content: str | None = None
) -> tuple[str, dict[str, Any]]:
    """What a BED upload of one sample's ``bed_type`` track brought; it replaces the
    sample's track of that type that a BED brought (source ``web``), and no other caller's.
    A package dataset that writes such a track may read another kind of file, or
    write another track (a coverage dataset's target table, an APCAD VCF), so neither can
    show that it replaced what the other wrote: the upload has a dataset of its own,
    ``bed_<type>``. A coverage BED's scope also says what it declared it holds
    (``content``), which no overwrite compares."""
    scope: dict[str, Any] = {"source": None, "samples": [sample_id]}
    if content is not None:
        scope[COVERAGE_CONTENT_KEY] = content
    return f"bed_{bed_type}", scope


# A write of the family's data made outside a package import marks the family as an import
# does. ClickHouse has no transactions, and such a write deletes rows before it
# writes them again: a process that stops in between -- a restart, a crash, running out of
# memory -- runs no clean-up, and a failure that cannot put back what it deleted leaves it
# missing. So the write leaves an entry in ``import_unfinished`` (``FamilyWriteMark``), under
# a key of its own whose prefix says what wrote it, listing each dataset it may leave partly
# written or missing, with its scope, one sample at a time, in the shape of the whole-family
# entry a restore that did not finish leaves (``WHOLE_FAMILY_KEY``): sign-out is gated as for
# an import that stopped, and each item goes once an import or an upload with overwrite has
# brought it again (``whole_family_left``), the entry with the last. A later restore lists
# its items among the family's (``whole_family_entry``).
#
# A single-file upload that writes ClickHouse -- the small-variant, structural-variant and
# interval-track uploads; the repeat-expansion upload writes Postgres alone, in the
# transaction that deletes what it replaces -- writes its mark before its first ClickHouse
# write, committed on a connection of its own (``mark_family_upload``). The upload's commit
# removes it (``record_family_upload``), and so does a failure that left nothing missing
# (``end_family_write_mark``); an upload that flags its failure turns it into the flag
# (``record_family_upload_failure``).
#
# So does every deletion of the family's data that deletes or rewrites ClickHouse rows
# (``FamilyDeletion``): an admin's deletion of a sample with its data, of a sample's
# structural variants or of the family, a PED upload or a manual family that replaces the
# family, and a structure change that clears its data. Its mark lists what it may leave
# partly written or missing if it stops anywhere after its first ClickHouse write; it goes
# with the deletion's commit (with the family, for one that deletes the family), and a
# deletion that fails leaves it listing exactly what it may have left so, given how far it
# got (``FamilyDeletion.failed``), or removes it when that is nothing.
UPLOAD_MARK_PREFIX = "upload-"
DELETION_MARK_PREFIX = "deletion-"


def unfinished_entry_writer(key: Any) -> str:
    """What wrote an ``import_unfinished`` entry, read from its key: ``upload`` (a
    single-file upload, ``UPLOAD_MARK_PREFIX``), ``deletion`` (a deletion of the family's
    data, ``DELETION_MARK_PREFIX``: an admin's deletion of a sample, of its structural
    variants or of the family, the replacement of the family by a PED upload or a manual
    family, or a structure change that clears its data), or else ``import`` (a package
    import, keyed by its job or by a run of its own)."""
    if isinstance(key, str):
        if key.startswith(UPLOAD_MARK_PREFIX):
            return "upload"
        if key.startswith(DELETION_MARK_PREFIX):
            return "deletion"
    return "import"


# An item of a deletion's mark that stands for one sample's part of a dataset that holds every
# sample's data in one file (its scope names no sample: a family VCF), as against the whole
# dataset: the deletion of that sample removed its part, and nothing of the others'. An
# upload or an import that brings the dataset again with overwrite strikes it as any item
# (``_scope_covers`` reads the scope alone), and so does the deletion of that sample once it
# commits (``FamilyDeletion.finished``): nothing of a sample that is gone can be missing.
ITEM_SAMPLE_KEY = "sample"


def _listed_items(items: Iterable[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Each item once, in a stable order."""
    listed: dict[str, dict[str, Any]] = {}
    for item in items:
        listed[_canonical(item)] = dict(item)
    return tuple(listed[key] for key in sorted(listed))


@dataclass(frozen=True)
class FamilyWriteMark:
    """The ``import_unfinished`` entry of a write of the family's data made outside a
    package import: its key (``UPLOAD_MARK_PREFIX`` or ``DELETION_MARK_PREFIX``, and an id
    of its own), when it was written, and what the write may leave partly written or
    missing (``items``), each dataset with its scope, one sample at a time."""

    key: str
    at: str
    items: tuple[Mapping[str, Any], ...]

    @classmethod
    def begin(cls, prefix: str, items: Iterable[tuple[str, Any]]) -> "FamilyWriteMark":
        return cls.listing(
            prefix, (item for dataset, scope in items for item in _scope_items(str(dataset), scope))
        )

    @classmethod
    def listing(cls, prefix: str, items: Iterable[Mapping[str, Any]]) -> "FamilyWriteMark":
        """A mark listing ``items`` as given (``{"dataset": …, "scope": …}``)."""
        return cls(
            key=f"{prefix}{uuid4().hex}",
            at=datetime.now(timezone.utc).isoformat(),
            items=_listed_items(items),
        )

    def entry(self) -> dict[str, Any]:
        return {
            "job_id": None,
            "at": self.at,
            # Of no analysis: what an upload brought, or a deletion reached, is every analysis's.
            MARK_ANALYSIS_KEY: None,
            "datasets": sorted({str(item["dataset"]) for item in self.items}),
            "finished_datasets": [],
            WHOLE_FAMILY_KEY: [dict(item) for item in self.items],
        }


async def mark_family_upload(
    *, family_uuid: str, items: Iterable[tuple[str, Any]]
) -> FamilyWriteMark:
    """Mark the family before a single-file upload's first ClickHouse write, with what the
    upload may leave partly written or missing if it stops or fails after that write
    (``items``: each dataset with its scope, as ``small_variant_upload_scope`` and the
    functions after it give them).

    Written and committed on a connection of its own, so that it stands whatever becomes of
    the upload's transaction, which holds the family's variant-write locks until it commits.
    Call it before that transaction locks the family row (``record_family_upload``): this
    write would wait for that lock. Raises: an upload that cannot mark the family writes
    nothing."""
    mark = FamilyWriteMark.begin(UPLOAD_MARK_PREFIX, items)
    await _write_mark(family_uuid, mark)
    return mark


async def _write_mark(family_uuid: str, mark: FamilyWriteMark) -> None:
    """Write ``mark`` into the family's ``import_unfinished``, committed on a connection of
    its own. Raises."""
    async with get_postgres_sessionmaker()() as session:
        await _write_unfinished_entry(
            session, family_uuid=family_uuid, key=mark.key, entry=mark.entry()
        )


async def end_family_write_mark(
    session: AsyncSession, *, family_uuid: str, mark: FamilyWriteMark
) -> None:
    """Remove the mark of a write that failed leaving nothing missing: what it deleted was
    put back, or it deleted nothing and what it wrote was removed again, or it failed before
    its first ClickHouse write. The caller's transaction, which failed, is rolled back first.
    Best-effort: a mark left in place keeps the family marked, the safe side."""
    try:
        await session.rollback()
        await session.execute(
            text(
                f"""
                UPDATE families
                SET metadata = {_WITHOUT_IMPORT_ENTRY}
                WHERE id = CAST(:family_uuid AS uuid)
                """
            ),
            {"family_uuid": family_uuid, "import_key": mark.key},
        )
        await session.commit()
    except Exception:  # the mark stays: the family stays marked
        logger.warning(
            "Failed to remove the mark of a failed write of family %s", family_uuid, exc_info=True
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


# Where ClickHouse holds a family's data, store by store: its small variants, its structural
# variants, and its interval tracks (each sample's).
SMALL_VARIANT_DATA = "small_variants"
STRUCTURAL_VARIANT_DATA = "structural_variants"
INTERVAL_TRACK_DATA = "interval_tracks"
_CLICKHOUSE_STORES = frozenset({SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA, INTERVAL_TRACK_DATA})

# Which of those stores hold each dataset's data, as ``imported_scopes`` names the dataset: a
# package's dataset (an upload of small variants or imputed genotypes records ``snv`` or
# ``haplotypes``), and an upload's own (``sv_<caller>``, ``bed_<type>``:
# ``dataset_clickhouse_stores``). The repeat calls, the paraphase results, the QC, the
# alignments' registration, the pipeline's run record and the phenotypes are Postgres's alone.
_DATASET_CLICKHOUSE_STORES: dict[str, frozenset[str]] = {
    "snv": frozenset({SMALL_VARIANT_DATA}),
    # The imputed genotypes, and the haplotype blocks made from them.
    "haplotypes": frozenset({SMALL_VARIANT_DATA, INTERVAL_TRACK_DATA}),
    # The chrM calls, and the chrM structural variants.
    "mito": frozenset({SMALL_VARIANT_DATA, STRUCTURAL_VARIANT_DATA}),
    "sv_needlr": frozenset({STRUCTURAL_VARIANT_DATA}),
    # HiFiCNV's calls, and its copy-number, depth and allele-fraction tracks.
    "cnv": frozenset({STRUCTURAL_VARIANT_DATA, INTERVAL_TRACK_DATA}),
    "wisecondorx": frozenset({INTERVAL_TRACK_DATA}),
    "qdnaseq": frozenset({INTERVAL_TRACK_DATA}),
    # ccnv's bins and segments, and its gain and loss calls.
    "ccnv": frozenset({INTERVAL_TRACK_DATA, STRUCTURAL_VARIANT_DATA}),
    "apcad": frozenset({INTERVAL_TRACK_DATA}),
    "pcf": frozenset({INTERVAL_TRACK_DATA}),
    "coverage": frozenset({INTERVAL_TRACK_DATA}),
    "repeats_trgt": frozenset(),
    "paraphase": frozenset(),
    "qc": frozenset(),
    "alignments": frozenset(),
    "pipeline_info": frozenset(),
    "phenotypes": frozenset(),
}


def dataset_clickhouse_stores(dataset: str) -> frozenset[str]:
    """The ClickHouse stores that hold ``dataset``'s data (``_DATASET_CLICKHOUSE_STORES``). A
    dataset of no known kind counts as held in each: a deletion marks it rather than miss
    it."""
    known = _DATASET_CLICKHOUSE_STORES.get(dataset)
    if known is not None:
        return known
    if dataset.startswith("sv_"):
        return frozenset({STRUCTURAL_VARIANT_DATA})
    if dataset.startswith("bed_"):
        return frozenset({INTERVAL_TRACK_DATA})
    return _CLICKHOUSE_STORES


@dataclass(frozen=True)
class DataReach:
    """What a deletion's write reaches of the family's data in one ClickHouse store
    (``store``): every sample's data of each dataset the store holds; with ``sample``, that
    sample's alone -- its own items, and its part of a dataset whose scope names no sample
    (``ITEM_SAMPLE_KEY``); with ``but``, every sample's but that one's own items, a
    deletion of whose data was to remove them."""

    store: str
    sample: str | None = None
    but: str | None = None


def _item_samples(item: Mapping[str, Any]) -> set[str] | None:
    """The samples an item's scope names, or None for a dataset of one family-level file (or
    an item with no scope, which may hold any sample's data)."""
    scope = _written_scope(item["scope"])
    samples = scope["samples"] if scope is not None else None
    return set(samples) if samples else None


def reached_items(
    items: Iterable[Mapping[str, Any]], reaches: Iterable[DataReach]
) -> tuple[dict[str, Any], ...]:
    """Of ``items`` (as a whole-family entry lists them), what ``reaches`` reach: each item of
    a dataset held in a reached store, and of a reached sample. An item reached for one
    sample's part alone (a dataset whose scope names no sample, reached for that sample)
    names it (``ITEM_SAMPLE_KEY``); one that already names a sample's part is reached for
    that part or not at all. Never more than ``items``: what a mark lists only shrinks."""
    reaches = tuple(reaches)
    reached: list[dict[str, Any]] = []
    for item in items:
        dataset = str(item["dataset"])
        stores = dataset_clickhouse_stores(dataset)
        samples = _item_samples(item)
        part = item.get(ITEM_SAMPLE_KEY)
        whole = False
        parts: set[str] = set()
        for reach in reaches:
            if reach.store not in stores:
                continue
            if reach.sample is not None:
                if samples is None:
                    parts.add(reach.sample)
                elif reach.sample in samples:
                    whole = True
            elif not (reach.but is not None and samples is not None and samples <= {reach.but}):
                whole = True
        base = {"dataset": dataset, "scope": item["scope"]}
        if part is not None:
            if whole or str(part) in parts:
                reached.append({**base, ITEM_SAMPLE_KEY: str(part)})
        elif whole:
            reached.append(base)
        else:
            reached.extend({**base, ITEM_SAMPLE_KEY: sample} for sample in sorted(parts))
    return _listed_items(reached)


def _import_entry_without_sample(entry: Mapping[str, Any], sample: str) -> Mapping[str, Any] | None:
    """An import's own ``import_unfinished`` entry (``ImportMark.entry``) once ``sample`` is
    deleted: each dataset's scope without the sample (``_scope_without_sample``). A dataset
    whose scope named it alone goes from the entry, finished or not: nothing of it can be
    partly written or missing, and none of it is the family's to record. The entry goes
    (None) with its last dataset; one left with finished datasets only stays, for the import
    that completes it to record them (``_clear_family_import_incomplete``). The entry itself
    when no scope names the sample.

    Only an import of a dataset for every sample its scope names removes the entry, and none
    can name a deleted sample, so an entry naming one would stay for good."""
    scopes = entry["scopes"]
    datasets, finished = set(entry["datasets"]), set(entry["finished_datasets"])
    if not any(_names_sample(scope, sample) for scope in scopes.values()):
        return entry
    left_scopes: dict[str, Any] = {}
    gone: set[str] = set()
    for name, scope in scopes.items():
        if not _names_sample(scope, sample):
            left_scopes[str(name)] = scope
            continue
        narrowed = _scope_without_sample(scope, sample)
        if narrowed is None:
            gone.add(str(name))
        else:
            left_scopes[str(name)] = narrowed
    left = datasets - gone
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted(left),
        "finished_datasets": sorted(finished - gone),
        "scopes": {name: left_scopes[name] for name in sorted(left_scopes)},
    }


def _without_sample(entry: Mapping[str, Any], sample: str) -> Mapping[str, Any] | None:
    """An ``import_unfinished`` entry without what it names of ``sample``, a sample that is
    deleted. A whole-family entry loses the sample's items: its own items and its part of a
    family-level dataset (``ITEM_SAMPLE_KEY``); None when nothing is left of a list that had
    items. An import's own entry, which lists datasets with their scopes, loses the sample
    from each scope (``_import_entry_without_sample``). The entry itself when none
    is struck."""
    if not is_whole_family_entry(entry):
        return _import_entry_without_sample(entry, sample)
    listed = entry[WHOLE_FAMILY_KEY]
    left = [
        item
        for item in listed
        if not (item.get(ITEM_SAMPLE_KEY) == sample or _item_samples(item) == {sample})
    ]
    if len(left) == len(listed):
        return entry
    if not left:
        return None
    return {
        **entry,
        "datasets": sorted({item["dataset"] for item in left}),
        "finished_datasets": [],
        WHOLE_FAMILY_KEY: left,
    }


_UNFINISHED_ROW = """
SELECT metadata -> 'import_unfinished' AS unfinished,
       metadata -> 'import_incomplete' AS flag
FROM families
WHERE id = CAST(:family_uuid AS uuid)
FOR NO KEY UPDATE
"""
# The family's metadata with import_unfinished set to :unfinished (a JSON null removes it).
_WITH_UNFINISHED = """
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb
        THEN metadata - 'import_unfinished'
    ELSE jsonb_set(metadata, '{import_unfinished}', CAST(:unfinished AS jsonb), true)
END
"""


@dataclass
class FamilyDeletion:
    """A deletion of a family's data that deletes or rewrites its rows in ClickHouse,
    from its mark to its end.

    ``begin`` writes the deletion's mark (``FamilyWriteMark``, ``DELETION_MARK_PREFIX``)
    before its first ClickHouse write, committed on a connection of its own, listing each
    dataset the family holds (``imported_scopes``) that the deletion may leave partly
    written or missing (``DataReach``): a process that stops anywhere after that write
    leaves the family marked for all of it. As it writes, the deletion records what each
    write reached (``reach``, ``rewrite``). It removes the mark in its own transaction, which
    commits it with everything the deletion changed (``finished``; a deletion of the family
    removes the family, and the mark with it). One that fails leaves the mark listing exactly
    what it may have left partly written or missing, given how far it got, or removes it
    when that is nothing (``failed``)."""

    family_uuid: str
    family_id: str
    mark: FamilyWriteMark
    _reached: list[DataReach] = field(default_factory=list)

    @classmethod
    async def begin(
        cls,
        session: AsyncSession,
        *,
        family_uuid: str,
        family_id: str,
        reaches: Iterable[DataReach],
    ) -> "FamilyDeletion":
        """Mark the family for what the deletion may reach (``reaches``). The family's
        ``imported_scopes`` is read in the caller's transaction, which must hold the
        family's variant-write locks and must not yet have locked the family row: the mark
        is written on a connection of its own, which would wait for that lock. An item of a
        sample that is no longer the family's is left out, as a restore's entry leaves it
        out (``whole_family_entry``): nothing can bring it again. Raises: a deletion that
        cannot mark the family deletes nothing."""
        row = (
            await session.execute(
                text(
                    "SELECT f.metadata -> 'imported_scopes' AS imported_scopes, "
                    "ARRAY(SELECT s.sample_id FROM samples s WHERE s.family_id = f.id) AS sample_ids "
                    "FROM families f WHERE f.id = CAST(:family_uuid AS uuid)"
                ),
                {"family_uuid": family_uuid},
            )
        ).mappings().first()
        members = row.get("sample_ids") if row is not None else None
        family_samples = {str(sample) for sample in members} if isinstance(members, (list, tuple)) else None
        held = [
            {"dataset": dataset, "scope": scope}
            for dataset, scopes in merged_imported_scopes(
                row.get("imported_scopes") if row is not None else None, ()
            ).items()
            for scope in scopes
        ]
        if family_samples is not None:
            held = [
                item
                for item in held
                if (samples := _item_samples(item)) is None or samples & family_samples
            ]
        mark = FamilyWriteMark.listing(DELETION_MARK_PREFIX, reached_items(held, reaches))
        await _write_mark(family_uuid, mark)
        return cls(family_uuid=family_uuid, family_id=family_id, mark=mark)

    def reach(self, reach: DataReach) -> None:
        """A write that may leave ``reach`` partly written or missing begins (a delete): it
        counts from now on, whatever becomes of it."""
        self._reached.append(reach)

    @asynccontextmanager
    async def rewrite(self, *, failed: DataReach, done: DataReach | None = None) -> AsyncIterator[None]:
        """A rewrite that deletes rows and writes them back changed, putting them back when
        it fails (``rewrite_family_structural_variants``; the admin's rewrite of a sample's
        small variants). While it runs, and once it could not put them back, it may leave
        ``failed`` partly written or missing; once it completes, ``done`` (what it
        removed); once it put them back, nothing."""
        self._reached.append(failed)
        try:
            yield
        except (StructuralVariantsNotRestored, SmallVariantsNotRestored):
            raise
        except Exception:
            self._reached.remove(failed)
            raise
        self._reached.remove(failed)
        if done is not None:
            self._reached.append(done)

    async def finished(self, session: AsyncSession, *, deleted_sample: str | None = None) -> None:
        """Remove the mark, in the deletion's own transaction (no commit), which commits it
        with everything the deletion changed. With ``deleted_sample`` (a sample the deletion
        removed), what every other entry and the ``import_incomplete`` flag name of it goes
        too (``_without_sample``, ``flag_without_sample``): nothing of a sample that is gone
        can be missing, and no import or upload can bring its data again to clear them.
        Raises: a deletion whose mark cannot be removed fails."""
        row = (
            await session.execute(text(_UNFINISHED_ROW), {"family_uuid": self.family_uuid})
        ).mappings().first()
        if row is None:  # the family is gone, and the mark with it
            return
        entries = read_unfinished_entries(row["unfinished"])
        changed = entries.pop(self.mark.key, None) is not None
        flag = row["flag"]
        flag_left = flag
        if deleted_sample is not None:
            for key, entry in list(entries.items()):
                left = _without_sample(entry, deleted_sample)
                if left is entry:
                    continue
                changed = True
                if left is None:
                    del entries[key]
                else:
                    entries[key] = left
            flag_left = flag_without_sample(flag, deleted_sample)
        if not changed and flag_left is flag:
            return
        metadata = _WITH_UNFINISHED
        params = {"family_uuid": self.family_uuid, "unfinished": json.dumps(entries or None)}
        if flag_left is not flag:
            metadata = _with_import_flag(_WITH_UNFINISHED)
            params["flag"] = json.dumps(flag_left)
        await session.execute(
            text(f"UPDATE families SET metadata = {metadata} WHERE id = CAST(:family_uuid AS uuid)"),
            params,
        )

    async def failed(self, session: AsyncSession) -> None:
        """After the deletion failed: its transaction is rolled back, and its mark lists
        exactly what its writes may have left partly written or missing (``reached_items``
        of what they reached), or goes when that is nothing (it failed before its first
        ClickHouse write, or each rewrite put back what it deleted). The mark is read and
        written under the family row's lock, and only ever shrinks, so it never lists again
        what a write since struck off. Best-effort: a mark left as written lists more, the
        safe side; the deletion's own error is what the caller raises."""
        try:
            await session.rollback()
            row = (
                await session.execute(text(_UNFINISHED_ROW), {"family_uuid": self.family_uuid})
            ).mappings().first()
            entries = read_unfinished_entries(row["unfinished"] if row is not None else None)
            entry = entries.get(self.mark.key)
            if entry is None:  # the family is gone, or the mark is
                await session.rollback()
                return
            items = reached_items(entry[WHOLE_FAMILY_KEY], self._reached)
            if items:
                entries[self.mark.key] = replace(self.mark, at=entry["at"], items=items).entry()
            else:
                del entries[self.mark.key]
            await session.execute(
                text(f"UPDATE families SET metadata = {_WITH_UNFINISHED} WHERE id = CAST(:family_uuid AS uuid)"),
                {"family_uuid": self.family_uuid, "unfinished": json.dumps(entries or None)},
            )
            await session.commit()
        except Exception:  # the mark stays as written: the family stays marked
            logger.warning(
                "Failed to narrow the mark of a failed deletion of family %s's data",
                self.family_uuid,
                exc_info=True,
            )
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001 - best-effort; nothing else to do
                pass


async def end_failed_deletions(session: AsyncSession, deletions: Iterable[FamilyDeletion]) -> None:
    """``FamilyDeletion.failed`` for each deletion a failed request began."""
    for deletion in deletions:
        await deletion.failed(session)


# The family row an upload's bookkeeping reads, locked as an UPDATE of its metadata locks
# it: every other writer of the family's metadata waits for it, and it for them (a package
# import's bookkeeping reads the row FOR UPDATE). Unlike FOR UPDATE, it does not wait for
# the key-share locks that inserts of rows referencing the family take (a sample, a repeat
# call, the annotation manifest) in transactions that have not committed.
_UPLOAD_ROW = """
SELECT metadata -> 'import_unfinished' AS unfinished,
       metadata -> 'imported_scopes' AS imported_scopes,
       metadata -> 'import_incomplete' AS flag
FROM families
WHERE id = CAST(:family_uuid AS uuid)
FOR NO KEY UPDATE
"""
# The family's metadata with imported_scopes set to :imported_scopes, and, in the second,
# import_unfinished to :unfinished (a JSON null removes it).
_WITH_IMPORTED_SCOPES = (
    "jsonb_set(metadata, '{imported_scopes}', "
    "CAST(:imported_scopes AS jsonb), true)"
)
_WITH_IMPORTED_SCOPES_AND_UNFINISHED = f"""
CASE
    WHEN CAST(:unfinished AS jsonb) = 'null'::jsonb
        THEN {_WITH_IMPORTED_SCOPES} - 'import_unfinished'
    ELSE jsonb_set({_WITH_IMPORTED_SCOPES}, '{{import_unfinished}}', CAST(:unfinished AS jsonb), true)
END
"""


def _with_import_flag(metadata: str) -> str:
    """``metadata`` (an expression of the family's metadata) with import_incomplete set to
    :flag, or removed where :flag is a JSON null."""
    return f"""
CASE
    WHEN CAST(:flag AS jsonb) = 'null'::jsonb THEN ({metadata}) - 'import_incomplete'
    ELSE jsonb_set(({metadata}), '{{import_incomplete}}', CAST(:flag AS jsonb), true)
END
"""


async def record_family_upload(
    session: AsyncSession,
    *,
    family_uuid: str,
    dataset: str,
    scope: Mapping[str, Any],
    overwrite: bool,
    mark: FamilyWriteMark | None = None,
) -> None:
    """A single-file upload's bookkeeping, as an import's: add what it brought
    (``dataset``, with its ``scope``, as ``small_variant_upload_scope`` and the functions
    after it give them) to the family's ``imported_scopes``, so that the whole-family entry
    of a restore that fails part-way later names it; and, with ``overwrite``, remove it
    from each whole-family entry already there (``whole_family_left``), which goes once
    nothing is left on it -- the marks other uploads that stopped or failed left included
    (``FamilyWriteMark``). An upload without ``overwrite`` removes nothing, as an import's
    ``update`` removes nothing. The upload's own mark (``mark``, written before its first
    ClickHouse write: ``mark_family_upload``) goes in either mode, with its commit.

    In either mode it also removes from the ``import_incomplete`` flag each failure it
    brought again, for the scope the failure records (``failures_left_after``), as an
    import that imports it again does, and the flag goes with the last: an upload that
    completes has brought its scope whole, since one without ``overwrite`` is refused while
    any of it is stored. A failed upload that had deleted what it replaces leaves such a
    failure (``record_family_upload_failure``).

    Read and written under the family row's lock, in the upload's own transaction, which
    the caller commits with what the upload wrote: the record stands or falls with the
    upload, and an upload whose record cannot be written fails. The caller holds the
    family's variant-write locks from before its first read until that commit, so the
    upload never falls between a package import's snapshot and its restore: no restore
    removes what it struck off, or misses what it recorded. Called before the upload takes
    the annotation manifest's lock, as the imputed small-variant upload takes the row (for
    its phase corrections) before it: two uploads of the family that run at once (a
    small-variant and a structural-variant upload) take the two in one order."""
    row = (
        await session.execute(text(_UPLOAD_ROW), {"family_uuid": family_uuid})
    ).mappings().first()
    if row is None:  # the family is gone, and with it what the upload brought
        return
    params: dict[str, Any] = {
        "family_uuid": family_uuid,
        "imported_scopes": json.dumps(
            merged_imported_scopes(row["imported_scopes"], [(dataset, scope)])
        ),
    }
    entries = read_unfinished_entries(row["unfinished"])
    struck = False
    if mark is not None and mark.key in entries:
        # The upload is about to commit what it wrote: nothing of it is left to mark.
        del entries[mark.key]
        struck = True
    if overwrite:
        for key, entry in list(entries.items()):
            if not is_whole_family_entry(entry):
                continue
            left = whole_family_left(entry, {dataset: scope})
            if left is None:
                del entries[key]
            elif left != entry:
                entries[key] = left
            else:
                continue
            struck = True
    metadata = _WITH_IMPORTED_SCOPES
    if struck:
        metadata = _WITH_IMPORTED_SCOPES_AND_UNFINISHED
        params["unfinished"] = json.dumps(entries or None)
    stored_flag = read_import_flag(row["flag"])
    if stored_flag is not None and _flag_failures(stored_flag):
        # Rewritten once it strikes a failure off: a dataset that failed for several
        # scopes stays, for the others.
        failures = failures_left_after(stored_flag, {dataset: scope}, analysis_type=None)
        if failures.changed:
            metadata = _with_import_flag(metadata)
            params["flag"] = json.dumps(failures.flag)
    await session.execute(
        text(f"UPDATE families SET metadata = {metadata} WHERE id = CAST(:family_uuid AS uuid)"),
        params,
    )


async def record_family_upload_failure(
    session: AsyncSession,
    *,
    family_uuid: str,
    dataset: str,
    scope: Mapping[str, Any],
    mark: FamilyWriteMark | None = None,
) -> None:
    """A single-file upload that failed after it had begun deleting the rows it replaces:
    ClickHouse has no transactions, so what it was to bring (``dataset``, with
    ``scope``, as ``small_variant_upload_scope`` gives them) is missing or partly written.
    The family is flagged import-incomplete for it, as an import that failed for a dataset
    flags it (``_write_import_failure``): merged with a flag already there, under no import
    job, as an upload runs in none, and of no analysis, as what it brings is every
    analysis's: it gates the sign-out of each (``MARK_ANALYSIS_KEY``). The flag clears once the dataset has been brought
    again, by an upload (``record_family_upload``) or an import. The upload's mark
    (``mark``: ``mark_family_upload``) goes in the same transaction, as an import's entry
    goes with its flag: the family is never without one or the other.

    The upload's own transaction is rolled back first: it failed, and nothing of it is to
    commit. The flag is written, and committed, in a transaction of its own under the
    family row's lock. Best-effort: a flag that cannot be written is logged, the mark
    stays and still marks the family, and the caller raises the upload's own error."""
    try:
        await session.rollback()
        await _write_import_failure(
            session,
            family_uuid=family_uuid,
            failed_datasets=[dataset],
            imported_datasets=(),
            job_id=None,
            # Of no analysis: an upload's data is every analysis's.
            analysis_type=None,
            import_key=mark.key if mark is not None else None,
            scopes={dataset: dict(scope)},
            imported_scopes={},
        )
    except Exception:  # the upload's own error is what the caller raises
        logger.warning(
            "Failed to flag family %s as import-incomplete after a failed upload",
            family_uuid,
            exc_info=True,
        )
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001 - best-effort; nothing else to do
            pass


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


_SEX_NAMES = {"1": "male", "2": "female"}


def _member_described(member: Any) -> tuple[str, str | None, str | None]:
    """A member's sex and parents, as two pedigrees are compared."""
    return (
        _SEX_NAMES.get(member.sex, "unknown"),
        member.pid if member.pid not in {"", "0"} else None,
        member.mid if member.mid not in {"", "0"} else None,
    )


def _shown(described: tuple[str, str | None, str | None]) -> str:
    sex, father, mother = described
    return f"{sex}, father {father or 'none'}, mother {mother or 'none'}"


# A member's values an import of one of several analyses compares with the family's, named as a
# message names them: its sex and parents (the pedigree), and its statuses.
MEMBER_PEDIGREE_FIELDS: tuple[str, ...] = ("sex", "father_id", "mother_id")
MEMBER_STATUS_FIELDS: tuple[str, ...] = ("clinical_status", "carrier_status", "carrier_type", "carrier_evidence")
_MEMBER_VALUE_NAMES: dict[str, str] = {
    "sex": "sex",
    "father_id": "father",
    "mother_id": "mother",
    "clinical_status": "clinical status",
    "carrier_status": "carrier status",
    "carrier_type": "carrier type",
    "carrier_evidence": "carrier evidence",
}


def _known_member_value(value: Any) -> bool:
    """Whether a member's value is known: not unknown, none, or empty."""
    if isinstance(value, Mapping):
        return bool(value)
    return value is not None and str(value).strip() not in {"", "0", "unknown", "und"}


def _member_value_text(value: Any) -> str:
    if isinstance(value, Mapping):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value) if _known_member_value(value) else "unknown"


@dataclass(frozen=True)
class MemberValues:
    """A member's values after an import of one of several analyses (``merge_member_values``):
    the family's known ones kept, its unknown ones filled from the package (``merged``), with a
    sentence for each known value the package states otherwise (``conflicts``) and for each it
    fills (``filled``), each as ``(sample ID, sentence)``."""

    merged: dict[str, Any]
    conflicts: tuple[tuple[str, str], ...] = ()
    filled: tuple[tuple[str, str], ...] = ()


def merge_member_values(
    sample_id: str, *, given: Mapping[str, Any], held: Mapping[str, Any], fields: Iterable[str]
) -> MemberValues:
    """A member's ``fields`` as an import of one of a family's several analyses leaves them (the
    owner's decision of 2026-11-20): each value the family holds known (``held``) is kept, one it
    holds unknown takes the package's (``given``), and a known value of the package that differs
    from a known one of the family is a conflict, which refuses the import."""
    merged: dict[str, Any] = {}
    conflicts: list[tuple[str, str]] = []
    filled: list[tuple[str, str]] = []
    for field_name in fields:
        wanted, kept = given.get(field_name), held.get(field_name)
        merged[field_name] = kept
        if not _known_member_value(wanted) or wanted == kept:
            continue
        name = _MEMBER_VALUE_NAMES.get(field_name, field_name)
        if _known_member_value(kept):
            conflicts.append(
                (
                    sample_id,
                    f"{sample_id}'s {name} is {_member_value_text(wanted)} in the package, "
                    f"{_member_value_text(kept)} in CoGA",
                )
            )
        else:
            merged[field_name] = wanted
            filled.append((sample_id, f"{sample_id}'s {name}, unknown in CoGA, is {_member_value_text(wanted)} in the package"))
    return MemberValues(merged=merged, conflicts=tuple(conflicts), filled=tuple(filled))


@dataclass(frozen=True)
class OtherAnalyses:
    """What a family holds of analyses other than the one a package import is for
    (``other_analyses_of``): the keys of their package records (``analyses``), and the members an
    import of this analysis keeps though its package does not list them (``kept``). False when the
    family holds no other analysis: the package is then the source of its pedigree."""

    analyses: tuple[str, ...] = ()
    kept: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.analyses)


async def other_analyses_of(session: AsyncSession, *, family_id: str, analysis: str) -> OtherAnalyses:
    """The family's analyses other than ``analysis`` (an analysis's key; its package records of
    other keys, ``family_package_records``): a monogenic NIPT, for an import of the conventional
    NIPT of the same pregnancy, or of an earlier one. With one, an import of ``analysis`` keeps every active member of the family
    but those only its own analysis's record lists: the other packages' members, and those added
    or renamed in the members editor, whom no record lists. Empty for a family that does not exist,
    or holds no other analysis."""
    row = (
        await session.execute(
            text(
                """
                SELECT f.metadata -> 'package_imports' AS package_imports,
                       ARRAY(
                           SELECT s.sample_id
                           FROM family_members fm
                           JOIN samples s ON s.id = fm.sample_id
                           WHERE fm.family_id = f.id AND fm.active
                           ORDER BY s.sample_id
                       ) AS active_members
                FROM families f
                WHERE f.family_id = :family_id
                """
            ),
            {"family_id": family_id},
        )
    ).mappings().first()
    if row is None:
        return OtherAnalyses()
    records = family_package_records({PACKAGE_IMPORTS_KEY: _json_object(row.get("package_imports"))})
    key = analysis
    analyses = tuple(sorted(other for other in records if other != key))
    if not analyses:
        return OtherAnalyses()
    listed_by_others = set().union(*(record_members(records[analysis]) for analysis in analyses))
    own_only = set(record_members(records.get(key))) - listed_by_others
    active = {str(sample_id) for sample_id in row.get("active_members") or ()}
    return OtherAnalyses(analyses=analyses, kept=frozenset(active - own_only))


@dataclass(frozen=True)
class MemberDifferences:
    """How the members of a package differ from its family in CoGA (``family_member_differences``):
    the sample IDs of the package's members the family lacks (``added``) and of the family's
    members the package lacks (``missing``), and a sentence for each member whose sex or parents
    differ (``changed``). For a family that holds another analysis, a member it holds is compared
    value by value instead (``merge_member_values``): a sentence for each known value of the
    package that differs from a known one of the family (``conflicting``, which refuses the import
    whatever its mode) and for each unknown one it fills (``filled``); ``others`` names those
    analyses. False when they agree, or the family does not exist."""

    added: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    changed: tuple[tuple[str, str], ...] = ()
    conflicting: tuple[tuple[str, str], ...] = ()
    filled: tuple[tuple[str, str], ...] = ()
    others: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.added or self.missing or self.changed or self.conflicting or self.filled)

    @property
    def kept_by_an_update(self) -> bool:
        """An update takes the package: it adds members, and changes none the family holds."""
        return not self.missing and not self.changed

    def sentences(self) -> list[str]:
        """One sentence per member that differs, in sample-ID order."""
        described = [
            *((sample_id, f"{sample_id} is a member of the package, not of the family") for sample_id in self.added),
            *((sample_id, f"{sample_id} is a member of the family, not of the package") for sample_id in self.missing),
            *self.changed,
        ]
        return [sentence for _sample_id, sentence in sorted(described)]


# The issue of a package whose same-individual link names a sample the import cannot link, and
# the warning of one whose link an update does not make.
SAME_INDIVIDUAL_OUTSIDE = "package_same_individual_outside"
SAME_INDIVIDUAL_NOT_MADE = "package_same_individual_not_made"


def package_same_individual_links(bundle: FamilyPackageBundle) -> list[tuple[str, str]]:
    """The package's same-individual links (``family.relationships.same_individual``), as pairs of
    sample IDs as the package writes them."""
    return same_individual_pairs(_manifest_relationships(bundle.manifest))


@dataclass(frozen=True)
class FamilySamplesHeld:
    """What the family ``family_id`` holds of the samples a package's same-individual links name:
    its active members' sample IDs (``members``) and its same-individual links between them
    (``links``). Empty for a family that does not exist."""

    family_id: str | None
    members: frozenset[str] = frozenset()
    links: tuple[tuple[str, str], ...] = ()


async def family_samples_held(session: AsyncSession, *, family_id: str | None) -> FamilySamplesHeld:
    """The family's active members and its same-individual links (``FamilySamplesHeld``)."""
    if not family_id or identifier_problem(family_id) is not None:
        return FamilySamplesHeld(family_id)
    members = await session.execute(
        text(
            """
            SELECT s.sample_id
            FROM family_members fm
            JOIN families f ON f.id = fm.family_id
            JOIN samples s ON s.id = fm.sample_id
            WHERE f.family_id = :family_id AND fm.active
            """
        ),
        {"family_id": family_id},
    )
    links = await session.execute(
        text(
            """
            SELECT sa.sample_id, sb.sample_id
            FROM family_relationships fr
            JOIN families f ON f.id = fr.family_id
            JOIN samples sa ON sa.id = fr.sample_id_a
            JOIN samples sb ON sb.id = fr.sample_id_b
            WHERE f.family_id = :family_id AND fr.active AND fr.relationship_type = 'same_individual'
            """
        ),
        {"family_id": family_id},
    )
    return FamilySamplesHeld(
        family_id,
        frozenset(str(row[0]) for row in members),
        tuple((str(row[0]), str(row[1])) for row in links),
    )


def same_individual_outside(
    links: Iterable[tuple[str, str]],
    *,
    package_ids: Collection[str],
    held: FamilySamplesHeld,
    kept: Collection[str] | None = None,
) -> str | None:
    """Why a package's same-individual ``links`` cannot be made: a sample one names is neither a
    member of the package (``package_ids``) nor an active member of the family (the plasma of the
    monogenic NIPT, whose package was not imported yet). ``kept``, for an overwrite: the members
    the packages of the family's other analyses listed, the only members of the family it keeps
    beside its own; a member neither lists is made inactive, and a link to it cannot be made
    either. A sample is named as its ID is written, case included. None when every sample is
    held."""
    named = sorted({sample_id for link in links for sample_id in link if sample_id not in package_ids})
    staying = held.members if kept is None else held.members & set(kept)
    missing = [sample_id for sample_id in named if sample_id not in staying]
    if not missing:
        return None
    family = f"family '{visible(held.family_id or '')}'"
    shown = ", ".join(map(visible, missing))
    one = len(missing) == 1
    left_out = [sample_id for sample_id in missing if sample_id in held.members]
    if left_out:
        return (
            f"The package links {shown} to one of its members as the same individual, but the overwrite makes "
            f"{'that member' if one else 'those members'} of {family} inactive: neither this package nor "
            "another analysis's lists "
            f"{'it' if one else 'them'}. Add {'it' if one else 'them'} to the package, or take the link out."
        )
    other_case = sorted(
        {
            visible(held_id)
            for held_id in [*held.members, *package_ids]
            for sample_id in missing
            if held_id.lower() == sample_id.lower()
        }
    )
    return (
        f"The package links {shown} to one of its members as the same individual, but {family} does not hold "
        f"{'that sample' if one else 'those samples'}: import the package that lists "
        f"{'it' if one else 'them'} first, or link the samples in the family's members editor "
        "once both are in the family."
        + (
            f" A sample is named as its ID is written: the package or the family holds {', '.join(other_case)}."
            if other_case
            else ""
        )
    )


def same_individual_not_made(
    links: Iterable[tuple[str, str]], *, held: FamilySamplesHeld
) -> list[tuple[str, str]]:
    """The package's same-individual ``links`` between two samples the family holds already that
    the family does not link (directly or through another sample): an update, which adds only the
    links of the members it adds, does not make them; an overwrite does."""
    person = person_of(held.links)
    return [
        (first, second)
        for first, second in dict.fromkeys((min(link), max(link)) for link in links)
        if first in held.members
        and second in held.members
        and person.get(first, first) != person.get(second, second)
    ]


def same_individual_not_made_message(links: list[tuple[str, str]], *, family_id: str) -> str:
    """The warning that an update does not make the package's same-individual ``links``
    (``same_individual_not_made``)."""
    shown = "; ".join(f"{visible(first)} and {visible(second)}" for first, second in links)
    return (
        f"The package links {shown} as the same individual, and family '{visible(family_id)}' holds "
        f"{'both samples' if len(links) == 1 else 'those samples'} without that link: an update adds only the "
        "links of the members it adds. Link them in the family's members editor, or overwrite, which makes the "
        "package's links the family's."
    )


async def same_individual_outside_message(
    session: AsyncSession, *, family_id: str | None, bundle: FamilyPackageBundle, overwrite: bool = False
) -> str | None:
    """Why a package's same-individual links cannot be made (``same_individual_outside``), for an
    import into the family ``family_id``, an ``overwrite`` or not. None when they can."""
    links = package_same_individual_links(bundle)
    if not links:
        return None
    kept = (
        (await other_analyses_of(session, family_id=family_id, analysis=bundle.manifest.analysis_key)).kept
        if overwrite and family_id
        else None
    )
    return same_individual_outside(
        links,
        package_ids={sample_id.strip() for sample_id in bundle.ped.sample_ids},
        held=await family_samples_held(session, family_id=family_id),
        kept=kept,
    )


async def _held_member_values(session: AsyncSession, *, family_id: str) -> dict[str, dict[str, Any]]:
    """The statuses of the family's active members, by sample ID."""
    rows = await session.execute(
        text(
            """
            SELECT s.sample_id, fm.clinical_status, fm.carrier_status, fm.carrier_type, fm.carrier_evidence
            FROM families f
            JOIN family_members fm ON fm.family_id = f.id
            JOIN samples s ON s.id = fm.sample_id
            WHERE f.family_id = :family_id AND fm.active
            """
        ),
        {"family_id": family_id},
    )
    return {str(row["sample_id"]): _held_member_statuses(dict(row)) for row in rows.mappings().all()}


async def family_member_differences(
    session: AsyncSession,
    *,
    family_id: str,
    ped: ParsedPed,
    analysis: str,
    members: Iterable[Mapping[str, Any]] | None = None,
) -> MemberDifferences:
    """How the members of a package (``ped``, made of its ``family.add_members``; ``members``, the
    package's members with the statuses its manifest gives them, ``_package_members``, else read
    from ``ped`` alone) of the analysis ``analysis`` (its key) differ from the family ``family_id`` as CoGA holds it
    (``ped_service.build_pedigree_text``): a member of the one the other lacks, or one whose sex or
    parents differ. Empty when the family does not exist, or agrees. The package's members are the
    pedigree an import reads (the owner's decision of 2026-11-10): an update adds the members the
    family lacks and changes none it holds; an overwrite makes the package's members the pedigree
    of its analysis (``take_package_pedigree``).

    A family that holds another analysis (``other_analyses_of``) is more than this package's
    pedigree: a member the package lacks that the import keeps is not missing (the monogenic NIPT's
    trio, for a conventional NIPT package that lists the plasma alone), and a member the family
    holds keeps every value it knows (the owner's decision of 2026-11-20): its sex, parents and
    statuses are compared value by value (``merge_member_values``), the package filling an unknown
    one, and a known one it states otherwise refusing the import, whatever its mode."""
    if identifier_problem(family_id) is not None:
        return MemberDifferences()
    if await _fetch_existing_family(session, family_id=family_id) is None:
        return MemberDifferences()
    others = await other_analyses_of(session, family_id=family_id, analysis=analysis)
    try:
        stored_text = await ped_service.build_pedigree_text(session, family_id=family_id)
    except HTTPException:
        return MemberDifferences()
    stored, _errors = _parse_ped_text_strict(stored_text) if stored_text.strip() else (None, [])
    held = {member.iid: _member_described(member) for member in (stored.members if stored is not None else [])}
    given = {member.iid: _member_described(member) for member in ped.members}
    added = tuple(sorted(given.keys() - held.keys()))
    missing = tuple(sorted(held.keys() - given.keys() - others.kept))
    shared = sorted(held.keys() & given.keys())
    if not others:
        return MemberDifferences(
            added=added,
            missing=missing,
            changed=tuple(
                (sample_id, f"{sample_id} is {_shown(given[sample_id])} in the package, {_shown(held[sample_id])} in CoGA")
                for sample_id in shared
                if held[sample_id] != given[sample_id]
            ),
        )
    package_members = {
        str(member["sample_id"]): member for member in (members if members is not None else _ped_members_for_import(ped))
    }
    held_statuses = await _held_member_values(session, family_id=family_id)
    conflicting: list[tuple[str, str]] = []
    filled: list[tuple[str, str]] = []
    for sample_id in shared:
        values = merge_member_values(
            sample_id,
            given={
                **dict(zip(MEMBER_PEDIGREE_FIELDS, given[sample_id])),
                **{
                    field_name: (package_members.get(sample_id) or {}).get(field_name)
                    for field_name in MEMBER_STATUS_FIELDS
                },
            },
            held={**dict(zip(MEMBER_PEDIGREE_FIELDS, held[sample_id])), **held_statuses.get(sample_id, {})},
            fields=(*MEMBER_PEDIGREE_FIELDS, *MEMBER_STATUS_FIELDS),
        )
        conflicting.extend(values.conflicts)
        filled.extend(values.filled)
    return MemberDifferences(
        added=added,
        missing=missing,
        conflicting=tuple(conflicting),
        filled=tuple(filled),
        others=others.analyses,
    )


def _listed(sentences: list[str]) -> str:
    return "; ".join(sentences[:5]) + (f"; and {len(sentences) - 5} more" if len(sentences) > 5 else "")


def members_differ_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says how a package's members differ from its family in CoGA, beyond the
    members it adds, and what the import can do with it."""
    return (
        f"The package's members differ from family '{family_id}' in CoGA: {_listed(differences.sentences())}. "
        "An update adds members and changes none the family holds: correct the package to the family's "
        "members, or overwrite, which makes the package's members the family's pedigree."
    )


def members_added_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says which members a package adds to its family in CoGA."""
    return (
        f"The package adds members to family '{family_id}': {_listed(list(differences.added))}. "
        "The import adds them to the family's pedigree."
    )


def _analyses_named(analyses: Iterable[str]) -> str:
    return ", ".join(analyses) or "another analysis"


def same_individual_statuses_message(
    family_id: str, statuses: Mapping[str, Mapping[str, Any]], links: Iterable[tuple[str, str]]
) -> str | None:
    """The sentence that refuses an import after which two samples of one person (the family's
    same-individual ``links``, joined directly or through another sample) would differ on a known
    clinical or carrier status (``same_individual.PERSON_STATUS_FIELDS``; a status not known agrees
    with any), each member's ``statuses`` as the import leaves them. None when they agree."""
    for group in same_individual_groups(links):
        conflict = person_value_conflict((statuses.get(sample_id, {}) for sample_id in group), PERSON_STATUS_FIELDS)
        if conflict is not None:
            label, known = conflict
            named = ", ".join(map(visible, group[:-1])) + f" and {visible(group[-1])}"
            return (
                f"The package's statuses cannot be those of family '{visible(family_id)}': {named} are linked as "
                f"the same individual but their {label} differs ({', '.join(known)}). The samples of one person "
                "agree on their statuses: correct the package, or the members in the family's members editor first."
            )
    return None


def member_values_conflict_message(
    family_id: str, others: OtherAnalyses | Iterable[str], conflicts: Iterable[tuple[str, str]]
) -> str:
    """The sentence that refuses an import of one of a family's several analyses whose package
    states a known value of a member otherwise than the family: the member and both values."""
    analyses = others.analyses if isinstance(others, OtherAnalyses) else tuple(others)
    sentences = [sentence for _sample_id, sentence in sorted(conflicts)]
    return (
        f"The package gives members of family '{family_id}' values other than those CoGA holds: "
        f"{_listed(sentences)}. The family holds another analysis ({_analyses_named(analyses)}), whose "
        "members keep every value the family knows: an import, with update or overwrite, only fills "
        "a value the family does not know. Correct the package, or change the member in the family's "
        "members editor first."
    )


def members_filled_message(family_id: str, differences: MemberDifferences) -> str:
    """The sentence that says which values a package fills of the members its family holds."""
    sentences = [sentence for _sample_id, sentence in sorted(differences.filled)]
    return (
        f"The package gives members of family '{family_id}' values CoGA does not know yet: "
        f"{_listed(sentences)}. The import fills them in, and keeps every value the family knows."
    )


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
