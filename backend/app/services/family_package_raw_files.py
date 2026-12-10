from __future__ import annotations

from collections.abc import Mapping
import asyncio
import json
import logging
import os
from pathlib import Path
import re
from typing import Any

from sqlalchemy import String, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error
from ..core.sql import canonical_uuid
from .ccnv_output import CCNV_ROLES
from .family_package_fingerprint import PackageFolderTooLarge, package_fingerprint
from .family_analysis_types import (
    SAMPLE_ASSAY_PANELS_KEY,
    SAMPLE_ASSAYS_KEY,
)
from .family_package_records import (
    PACKAGE_IMPORTS_KEY,
    link_package_record_deliveries,
)
from .raw_import_files_pg import (
    record_raw_import_file,
    store_managed_file,
    unlink_managed_files,
)

from .family_package_common import HAPLOTYPE_ORIGIN_ROLES, LONG_READ_DATASET_ROLES, MANIFEST_KEPT_IN_COGA, PCF_ROLE_KEYS, QC_FAMILY_ROLES, FamilyPackageBundle, ManifestDataset, _resolve_package_path, manifest_text_sha256
from .family_package_members import (
    _json_object,
)


logger = logging.getLogger(__name__)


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
    except Exception as exc:  # noqa: BLE001 - provenance is non-critical
        logger.warning("Failed to record raw import file provenance (%s)", describe_error(exc))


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
