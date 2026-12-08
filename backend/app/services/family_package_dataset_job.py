"""What every dataset importer shares: the job an importer is handed, the registry of importers by dataset type, and the helpers of the update-skip and interval-track flows."""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterator, Mapping, Sequence
from fastapi import HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession
from ..schemas import FamilyImportDatasetSummary
from .clickhouse_interval_tracks import count_interval_track_rows
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .family_package_common import (
    DatasetProgressCallback,
    FamilyPackageBundle,
    ImportRefused,
    ManifestDataset,
)
from .family_package_records import suffixed_source
from .family_package_registration import _interval_track_count
from .family_package_tracks import _delete_sample_interval_source
from .structural_variant_ingest import SkippedRecords


# What a per-sample file refused by ``per_sample_vcf_column`` asks of the operator.
_PER_SAMPLE_COLUMN_REMEDY = (
    "Point the manifest entry at this sample's own file, or set vcf_sample on the entry "
    "to confirm the column."
)


@dataclass(frozen=True, slots=True)
class DatasetImportJob:
    """What a dataset importer is handed: the package, the dataset's manifest entry, the
    summary to fill in, the family and sample contexts, how to treat data already there,
    and where to report progress. Each importer reads the fields it needs.

    ``skipped_samples`` is where an importer that goes sample by sample records each sample
    an update left as it was, its rows being there (all of them, or one of its tracks): an
    import that imported the dataset for other samples counts it as imported again for
    those only (``imported_dataset_scopes``), so a skip completes no earlier failure.
    A dataset an update skips whole ends ``skipped``, and counts for none.

    ``scope`` is what the import's bookkeeping records the dataset as replacing, from
    before its first write (``dataset_scopes``), or None for an import without it. The SNV
    importer stores its family VCF as the callset the scope names, and nothing else."""

    session: AsyncSession
    bundle: FamilyPackageBundle
    dataset: ManifestDataset
    summary: FamilyImportDatasetSummary
    family_context: FamilyMetadataContext
    sample_contexts: dict[str, SampleMetadataContext]
    conflict_mode: str = "overwrite"
    progress: DatasetProgressCallback | None = None
    skipped_samples: set[str] = field(default_factory=set)
    scope: Mapping[str, Any] | None = None


    @property
    def analysis(self) -> str:
        """The key of the package record of the analysis the import is of
        (``PackageManifest.analysis_key``): its annotation manifest is the one the dataset's
        versions go into."""
        return self.bundle.manifest.analysis_key

    def own_source(self, source: str) -> str:
        """The source a dataset a pregnancy keeps as its own (``family_package_records.
        PREGNANCY_DATASETS``) stores under that another analysis stores under ``source``: the
        pregnancy's (``suffixed_source``), so an import of one of a family's pregnancies never
        replaces another's data; ``source`` itself for an analysis of no pregnancy."""
        return suffixed_source(source, self.bundle.manifest.pregnancy)


DatasetImporter = Callable[[DatasetImportJob], Awaitable[FamilyImportDatasetSummary]]


# One importer per manifest dataset type, registered where it is defined. A type
# in SUPPORTED_DATASETS with no importer here is a bug; the registry test and
# _import_dataset both say so.
DATASET_IMPORTERS: dict[str, DatasetImporter] = {}


def _dataset_importer(dataset_type: str) -> Callable[[DatasetImporter], DatasetImporter]:
    def register(importer: DatasetImporter) -> DatasetImporter:
        if dataset_type in DATASET_IMPORTERS:
            raise RuntimeError(f"Two importers are registered for dataset type '{dataset_type}'")
        DATASET_IMPORTERS[dataset_type] = importer
        return importer

    return register


@asynccontextmanager
async def _local_upload(path: Path):
    handle = path.open("rb")
    upload = UploadFile(file=handle, filename=path.name)
    try:
        yield upload
    finally:
        await upload.close()


@contextmanager
def _refusal_naming(file_of: str) -> Iterator[None]:
    """A loader's refusal of a package file (a 4xx) as the dataset's failure, ``file_of``
    before the loader's words: "The coverage BED of S2 (coverage/S2.bed): No valid BED records
    found". The BED and TRGT loaders answer the single-file uploads too, whose user chose the
    sample and the file, so their refusals name neither, and a dataset of one file per sample
    names here whose file it was. A family file is named by its path alone: "The family TRGT VCF (trgt/family.vcf): No valid TRGT
    records found for S2", the loader's words naming the samples. Any other error passes as
    it is."""
    try:
        yield
    except HTTPException as exc:
        if not 400 <= exc.status_code < 500:
            raise
        raise ImportRefused(f"{file_of}: {exc.detail}") from exc


async def _stored_track_rows(
    sample_context: SampleMetadataContext, *, track_type: str, source: str
) -> int:
    """The rows of one sample's ``track_type`` track of ``source`` in the store: what an
    update reads to see whether the sample holds the track, as the small-variant and SV
    loaders read their own rows. Not what Postgres records of the track
    (``sample_interval_track_sources``): a failed overwrite's restore that stopped part-way
    can leave that record for rows it deleted. Only the dataset's own source: a
    sample can hold several callers' tracks of one type, and another caller's track is no
    reason to skip this one's. A family with no single assembly has no track
    rows."""
    if not sample_context.assembly_name:
        return 0
    return await count_interval_track_rows(
        sample_context.assembly_name,
        family_uuid=sample_context.family_uuid,
        sample_uuid=sample_context.sample_uuid,
        track_type=track_type,
        source=source,
    )


async def _skip_stored_sample(
    job: DatasetImportJob,
    sample_id: str,
    sample_context: SampleMetadataContext,
    *,
    track_type: str,
    source: str,
) -> dict[str, Any] | None:
    """An update's skip of a sample whose ``track_type`` track of ``source`` is stored:
    ``{"skipped": True, "existing": <rows>}``, the sample recorded in
    ``job.skipped_samples``. None when the sample is to be imported: not an update, or no
    row of its track from that source is stored."""
    if job.conflict_mode != "update":
        return None
    existing = await _stored_track_rows(sample_context, track_type=track_type, source=source)
    if not existing:
        return None
    job.skipped_samples.add(sample_id)
    return {"skipped": True, "existing": existing}


def _is_update_skip(result: Any) -> bool:
    """Whether a sample's result, or one of its tracks', is an update's skip of rows that
    were there (``{"skipped": True, "existing": <rows>}``), not a loader's count of the
    lines it left out (``{"skipped": 3}``)."""
    return isinstance(result, dict) and result.get("existing") is not None


def _sample_by_sample_outcome(
    summary: FamilyImportDatasetSummary,
    sample_results: dict[str, Any],
    *,
    skipped: Sequence[str],
    imported_any: bool,
    imported: str,
    partly: str,
    skipped_all: str,
) -> FamilyImportDatasetSummary:
    """How a dataset imported sample by sample ends, when an update may have skipped some
    of its samples, or of their tracks (``skipped``), their rows being there: ``imported``
    when it imported any of them, ``skipped`` when it imported none, never ``imported`` for
    a dataset an update skipped whole. The message is ``imported`` when nothing
    was skipped, else ``partly`` or ``skipped_all``, followed by what was skipped."""
    names = ", ".join(skipped)
    if not skipped:
        status, message = "imported", imported
    elif imported_any:
        status, message = "imported", f"{partly} {names}"
    else:
        status, message = "skipped", f"{skipped_all} {names}"
    return summary.model_copy(
        update={"status": status, "message": message, "summary": sample_results}
    )


def _without_extent_count(skipped: SkippedRecords) -> dict[str, int]:
    """A dataset's or a sample's count of the records left out as their extent is not stated
    (``SkippedRecords``), when there are any."""
    return {"skipped_without_extent": skipped.without_extent} if skipped.without_extent else {}


def _without_extent_clause(skipped: SkippedRecords) -> str:
    """What a refusal says of the records left out as their extent is not stated."""
    if not skipped.without_extent:
        return ""
    return (
        f": {skipped.without_extent} record(s) of a deletion, duplication, inversion or CNV state "
        "neither END nor SVLEN, so how far they reach is not known, and were left out"
    )


def _without_extent_note(skipped: SkippedRecords) -> str:
    """What a dataset's message says of the records left out as their extent is not stated
    (the owner's decision of 2026-10-27: left out and counted)."""
    if not skipped.without_extent:
        return ""
    return (
        f"; left out {skipped.without_extent} record(s) of a deletion, duplication, inversion or "
        "CNV that state neither END nor SVLEN"
    )


async def _import_interval_track_unless_present(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    conflict_mode: str,
    importer: Callable[..., Awaitable[dict[str, int]]],
) -> dict[str, Any]:
    """Run ``importer`` unless update mode must leave existing rows alone. ``importer`` is
    one of the track importers with its file bound, which takes ``check_only``.

    ``update`` means "add what is missing, touch nothing that is there"; the
    importers themselves always replace their (track_type, source, filename)
    triple, so the guard has to sit outside them. Shared by the WisecondorX and
    QDNAseq bins and segments and the three HiFiCNV signal tracks, which differ
    only in what they read and where it lands. What is there is what the store
    holds (``_stored_track_rows``): Postgres's record of a track can outlive the
    rows a failed overwrite's restore deleted, and an update imports such a track
    again.

    When the import does run, the whole (track_type, source) pair is cleared
    first rather than just the incoming filename. A source owns a track for a
    sample; a filename-scoped replace would silently accumulate rows whenever the
    file that feeds a track changes, and the earlier file's rows would be averaged
    into the new values. It is cleared when Postgres records the track, which also
    removes a record whose rows are gone, or when the store holds rows of it that no
    record names, so none of them survives beside the new ones.

    Before that, ``importer`` reads its file up to the first row it stores
    (``check_only``): a file without one, or one it cannot read, is refused there
    (``EmptyTrackFileError``), and the dataset fails with the track as it was.
    """

    if conflict_mode == "update":
        stored = await _stored_track_rows(sample_context, track_type=track_type, source=source)
        if stored:
            return {"skipped": True, "existing": stored}
    await importer(check_only=True)
    existing = await _interval_track_count(
        session,
        sample_context=sample_context,
        track_type=track_type,
        source=source,
    ) or await _stored_track_rows(sample_context, track_type=track_type, source=source)
    if existing:
        await _delete_sample_interval_source(
            session,
            sample_context=sample_context,
            track_type=track_type,
            source=source,
        )
    return await importer()


async def _check_track_unless_present(
    *,
    sample_context: SampleMetadataContext,
    track_type: str,
    source: str,
    conflict_mode: str,
    importer: Callable[..., Awaitable[dict[str, int]]],
) -> None:
    """``importer``'s file read up to its first row (``check_only``), as
    ``_import_interval_track_unless_present`` reads it before it clears the track, unless an
    update leaves the track as stored. A per-sample dataset checks every sample's files so
    before it clears any sample's track: a later sample's file without a row fails the
    dataset with every sample's track as it was."""
    if conflict_mode == "update" and await _stored_track_rows(
        sample_context, track_type=track_type, source=source
    ):
        return
    await importer(check_only=True)
