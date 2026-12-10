from __future__ import annotations

import gzip
import hashlib
import logging
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from fastapi import HTTPException, UploadFile
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text, scrub_log
from ..core.config import SEGMENTAL_DUPLICATIONS_PINNED_SHA256, settings
from ..core.html_sanitize import sanitize_reference_html
from ..core.sql import require_uuid
from ..schemas import (
    AssemblyReferenceStatusOut,
    BlacklistRegionOut,
    ClinicalCnvOut,
    ChromosomeOut,
    ChromosomeSizeOut,
    DgvDensityBin,
    DgvTrackOut,
    DgvVariantOut,
    GeneOut,
    ReferenceDatasetImportOut,
    ReferenceImportActivityOut,
    ReferenceUploadResult,
    SegmentalDuplicationOut,
)
from .cytoband_labels import fetch_cytoband_labels
from .data_scope import chromosome_aliases
from .reference_parsers import (
    REFERENCE_DATASET_LOADERS,
    ReferenceDatasetType,
    _CLINICAL_CNV_FIELD_ALIASES as _CLINICAL_CNV_FIELD_ALIASES,
    _DGV_INSERT_CHUNK as _DGV_INSERT_CHUNK,
    _GENE_INSERT_SQL as _GENE_INSERT_SQL,
    _clinical_cnv_header_index as _clinical_cnv_header_index,
    _clinvar_accessions as _clinvar_accessions,
    _clinvar_count as _clinvar_count,
    _is_black_rgb as _is_black_rgb,
    _is_interval_header_row as _is_interval_header_row,
    _reader_from_text as _reader_from_text,
    dgv_variant_class as dgv_variant_class,
    get_reference_dataset_loader,
    insert_dgv_batch as insert_dgv_batch,
    parse_dgv_row as parse_dgv_row,
)
from .sex_chromosomes import grc_build
from .stored_values import dict_or_empty
from .upload_safety import decode_upload_text

_TRUE_TEXT_VALUES = {"1", "true", "yes", "y", "mane", "mane_select", "select", "canonical"}
logger = logging.getLogger(__name__)

REPO_SEGMENTAL_DUPLICATIONS_PATH = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "ref-data"
    / "clinical_cnv_syndromes_hg38_bundle"
    / "ClinGen_recurrent_CNV_V2.1-hg38.bed"
)


def _text_value(value: object) -> str | None:
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _normalized_transcript(value: object) -> str | None:
    text_value = _text_value(value)
    if not text_value:
        return None
    return text_value.split(".", 1)[0].upper()


def _transcript_id_from_gene_row(row: dict[str, Any]) -> str:
    extra = dict_or_empty(row.get("extra"))
    return str(extra.get("transcript_id") or row.get("gene_id") or row.get("hgnc_symbol") or "")


def _field_marks_transcript(value: object, transcript_id: str) -> bool:
    if isinstance(value, bool):
        return value
    text_value = _text_value(value)
    if not text_value:
        return False
    if text_value.lower() in _TRUE_TEXT_VALUES:
        return True
    normalized_value = _normalized_transcript(text_value)
    normalized_transcript = _normalized_transcript(transcript_id)
    return bool(normalized_value and normalized_transcript and normalized_value == normalized_transcript)


def _transcript_matches_reference(value: object, transcript_id: str) -> bool:
    normalized_value = _normalized_transcript(value)
    normalized_transcript = _normalized_transcript(transcript_id)
    return bool(normalized_value and normalized_transcript and normalized_value == normalized_transcript)


# The tag GENCODE gives a gene's Ensembl canonical transcript, kept in a row's ``tags`` by its
# import (``gencode_import``).
_ENSEMBL_CANONICAL_TAG = "Ensembl_canonical"


def _gene_transcript_priority(row: dict[str, Any]) -> tuple[int, int, int, str]:
    """A transcript row's rank among its gene's: MANE Select first, then the Ensembl
    canonical transcript, then the longest, the one with most exons.

    Read from what the gene-reference imports write: GENCODE's ``mane_select`` and its
    ``Ensembl_canonical`` tag on the transcript's row, and HGNC's MANE Select accessions for
    the gene (``hgnc_identifiers.mane_select`` in ``gene_info``), an Ensembl transcript and a
    RefSeq one, so that a RefSeq row of an uploaded reference is recognised too."""
    extra = dict_or_empty(row.get("extra"))
    transcript_id = _transcript_id_from_gene_row(row)
    mane_accessions = row.get("gene_mane_select")
    is_mane = _field_marks_transcript(extra.get("mane_select"), transcript_id) or any(
        _transcript_matches_reference(accession, transcript_id)
        for accession in (mane_accessions if isinstance(mane_accessions, list) else [mane_accessions])
    )
    tags = extra.get("tags")
    is_canonical = isinstance(tags, list) and _ENSEMBL_CANONICAL_TAG in tags
    rank = 0 if is_mane else 1 if is_canonical else 2
    length = int(row.get("end") or 0) - int(row.get("start") or 0)
    exon_count = len(row.get("exons") or [])
    return (rank, -length, -exon_count, transcript_id)


def _select_preferred_gene_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    # Cache each gene's winning priority tuple so the stored winner is not
    # re-scored against every later candidate (priority is computed once per row).
    preferred_by_gene: dict[tuple[str, str], tuple[tuple, dict[str, Any]]] = {}
    for row in rows:
        gene_key = (str(row.get("chr") or ""), str(row.get("hgnc_symbol") or "").upper())
        priority = _gene_transcript_priority(row)
        current = preferred_by_gene.get(gene_key)
        if current is None or priority < current[0]:
            preferred_by_gene[gene_key] = (priority, row)
    return sorted(
        (row for _priority, row in preferred_by_gene.values()),
        key=lambda row: (int(row.get("start") or 0), int(row.get("end") or 0), str(row.get("hgnc_symbol") or "")),
    )


async def _get_assembly_by_id(
    session: AsyncSession,
    assembly_id: str,
) -> dict[str, str]:
    assembly_uuid = require_uuid(assembly_id, "Invalid assembly id")
    result = await session.execute(
        text(
            """
            SELECT id::text AS id, assembly_name, version
            FROM assemblies
            WHERE id = CAST(:assembly_id AS uuid)
            """
        ),
        {"assembly_id": assembly_uuid},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Assembly not found")
    return dict(row)


async def _get_assembly_by_name(
    session: AsyncSession,
    assembly_name: str,
) -> dict[str, str]:
    result = await session.execute(
        text(
            """
            SELECT id::text AS id, assembly_name, version
            FROM assemblies
            WHERE assembly_name = :assembly_name
            """
        ),
        {"assembly_name": assembly_name},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Assembly not found")
    return dict(row)


async def decode_reference_upload(file: UploadFile) -> str:
    return await decode_upload_text(file, kind="Reference")


def _configured_reference_path(primary: str | None, fallback: Path) -> Path | None:
    candidates: list[Path] = []
    if primary:
        candidates.append(Path(primary))
    candidates.append(fallback)
    seen: set[Path] = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate.exists():
            return candidate
    return None


def _reference_text(raw: bytes) -> str:
    try:
        return raw.decode()
    except UnicodeDecodeError:
        return gzip.decompress(raw).decode()


class ReferenceFileRefused(RuntimeError):
    """A reference file the startup would load is not the shipped file, so it was not loaded.

    The message names the file, both SHA-256 digests and the fix."""


_SEGMENTAL_DUPLICATIONS_REMEDY = (
    "Copy the repository's "
    "data/ref-data/clinical_cnv_syndromes_hg38_bundle/ClinGen_recurrent_CNV_V2.1-hg38.bed there "
    "unchanged (on Cloud Run: gcloud storage cp "
    "data/ref-data/clinical_cnv_syndromes_hg38_bundle/ClinGen_recurrent_CNV_V2.1-hg38.bed "
    "gs://<reference-data bucket>/clinical_cnv_syndromes_hg38_bundle/), or set "
    "REFERENCE_SEGMENTAL_DUPLICATIONS_PATH to such a copy. Another file needs a reviewed change "
    "that moves SEGMENTAL_DUPLICATIONS_PINNED_SHA256 with the shipped file "
    "(COGA-PROVENANCE.md beside it)."
)


def read_shipped_segmental_duplications(path: Path) -> bytes:
    """The segmental-duplication file's bytes, if it is the shipped file byte for byte.

    The shipped file is ClinGen's V2.1 recurrent-CNV file for GRCh38, pinned by its SHA-256
    (``SEGMENTAL_DUPLICATIONS_PINNED_SHA256``). An identical copy passes wherever it lies; any
    other file, and one that cannot be read, raises ``ReferenceFileRefused``. The bytes checked
    are the bytes returned, so the track is loaded from exactly what was checked."""
    shown = scrub_log(path)
    try:
        payload = path.read_bytes()
    except OSError as exc:
        raise ReferenceFileRefused(
            f"The segmental-duplication file {shown} cannot be read ({type(exc).__name__}), so it "
            "cannot be checked against the shipped file (SHA-256 "
            f"{SEGMENTAL_DUPLICATIONS_PINNED_SHA256}). The segmental duplications were not "
            f"loaded; the start goes on without them. {_SEGMENTAL_DUPLICATIONS_REMEDY}"
        ) from exc
    digest = hashlib.sha256(payload).hexdigest()
    if digest != SEGMENTAL_DUPLICATIONS_PINNED_SHA256:
        raise ReferenceFileRefused(
            f"The segmental-duplication file {shown} is not the shipped file, ClinGen's V2.1 "
            f"recurrent-CNV file for GRCh38: its SHA-256 is {digest}, the shipped file's is "
            f"{SEGMENTAL_DUPLICATIONS_PINNED_SHA256}. The segmental duplications were not "
            f"loaded; the start goes on without them. {_SEGMENTAL_DUPLICATIONS_REMEDY}"
        )
    return payload


# Per-dataset row-count queries by assembly — single source of truth shared by
# _assembly_dataset_count, apply_reference_dataset_text, and (imported) by
# reference_source_service.
_DATASET_COUNT_QUERY: dict[str, str] = {
    dataset_type: loader.count_sql
    for dataset_type, loader in REFERENCE_DATASET_LOADERS.items()
}


async def _assembly_dataset_count(
    session: AsyncSession,
    *,
    assembly_id: str,
    dataset_type: ReferenceDatasetType,
) -> int:
    loader = get_reference_dataset_loader(dataset_type)
    result = await session.execute(
        text(loader.count_sql), {"assembly_id": assembly_id}
    )
    return int(result.scalar_one() or 0)


# What `reference_dataset_imports.source_version` holds when the source states no release
# of its own: a UCSC table dump, a GTF without a preamble, a file uploaded or loaded by
# script. `source_release_date` is then NULL. The row still says where the data came from
# (`source`, `source_url`) and when it was loaded (`performed_at`). A clinical-CNV
# knowledgebase rebuild, built from the ClinGen curation, ClinVar and UCSC data current on the
# day, records the one pinned file it read instead: ClinGen's recurrent CNV file, by release
# and SHA-256 (clinical_cnv_kb_jobs).
SOURCE_VERSION_NOT_STATED = "not stated"


async def record_reference_import(
    session: AsyncSession,
    *,
    assembly_id: str,
    dataset_type: str,
    inserted: int,
    replaced: bool,
    source: str | None,
    performed_by: str | None,
    source_url: str | None = None,
    source_version: str | None = None,
    source_release_date: date | None = None,
) -> None:
    """Write the `reference_dataset_imports` row for one import of a reference dataset.

    Every import path writes through here, so each row carries the release its source
    states (`source_version`, `source_release_date`), or `SOURCE_VERSION_NOT_STATED`
    when the source states none. `source` stays the label the readers show (the
    annotation manifest reads a gene import's version from it, e.g.
    ``gencode v50 (Ensembl 116)``).
    """
    version = (source_version or "").strip() or SOURCE_VERSION_NOT_STATED
    await session.execute(
        text(
            """
            INSERT INTO reference_dataset_imports (
                assembly_id, dataset_type, inserted, replaced, source, source_url,
                source_version, source_release_date, performed_by
            )
            VALUES (
                CAST(:assembly_id AS uuid), :dataset_type, :inserted, :replaced, :source,
                :source_url, :source_version, :source_release_date, :performed_by
            )
            """
        ),
        {
            "assembly_id": assembly_id,
            "dataset_type": dataset_type,
            "inserted": inserted,
            "replaced": replaced,
            "source": source,
            "source_url": source_url,
            "source_version": version,
            "source_release_date": source_release_date,
            "performed_by": performed_by,
        },
    )


async def list_reference_statuses(
    session: AsyncSession,
) -> list[AssemblyReferenceStatusOut]:
    result = await session.execute(
        text(
            """
            SELECT
                a.id::text AS assembly_id,
                a.assembly_name,
                COALESCE(chr_counts.count, 0) AS chromosomes,
                COALESCE(gene_counts.count, 0) AS genes,
                COALESCE(blacklist_counts.count, 0) AS blacklist_regions,
                COALESCE(cnv_counts.count, 0) AS clinical_cnvs,
                COALESCE(segdup_counts.count, 0) AS segmental_duplications,
                COALESCE(dgv_counts.count, 0) AS dgv
            FROM assemblies a
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM chromosomes
                GROUP BY assembly_id
            ) AS chr_counts ON chr_counts.assembly_id = a.id
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM genes
                GROUP BY assembly_id
            ) AS gene_counts ON gene_counts.assembly_id = a.id
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM blacklist
                GROUP BY assembly_id
            ) AS blacklist_counts ON blacklist_counts.assembly_id = a.id
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM clinical_cnvs
                GROUP BY assembly_id
            ) AS cnv_counts ON cnv_counts.assembly_id = a.id
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM segmental_duplications
                GROUP BY assembly_id
            ) AS segdup_counts ON segdup_counts.assembly_id = a.id
            LEFT JOIN (
                SELECT assembly_id, COUNT(*) AS count
                FROM dgv_variants
                GROUP BY assembly_id
            ) AS dgv_counts ON dgv_counts.assembly_id = a.id
            ORDER BY a.assembly_name, a.version
            """
        )
    )
    # Latest import per (assembly, dataset_type) for "last updated / by / count".
    imports_result = await session.execute(
        text(
            """
            SELECT DISTINCT ON (assembly_id, dataset_type)
                assembly_id::text AS assembly_id,
                dataset_type,
                inserted,
                replaced,
                source,
                performed_by,
                performed_at
            FROM reference_dataset_imports
            ORDER BY assembly_id, dataset_type, performed_at DESC
            """
        )
    )
    imports_by_assembly: dict[str, list[ReferenceDatasetImportOut]] = {}
    for row in imports_result.mappings().all():
        imports_by_assembly.setdefault(row["assembly_id"], []).append(
            ReferenceDatasetImportOut(
                dataset_type=row["dataset_type"],
                inserted=int(row["inserted"] or 0),
                replaced=bool(row["replaced"]),
                source=row.get("source"),
                performed_by=row.get("performed_by"),
                performed_at=row["performed_at"],
            )
        )
    return [
        AssemblyReferenceStatusOut(
            assembly_id=row["assembly_id"],
            assembly_name=row["assembly_name"],
            chromosomes=int(row["chromosomes"]),
            genes=int(row["genes"]),
            blacklist_regions=int(row["blacklist_regions"]),
            clinical_cnvs=int(row["clinical_cnvs"]),
            segmental_duplications=int(row["segmental_duplications"]),
            dgv=int(row["dgv"]),
            last_imports=imports_by_assembly.get(row["assembly_id"], []),
        )
        for row in result.mappings().all()
    ]


async def list_recent_reference_imports(
    session: AsyncSession,
    *,
    limit: int = 20,
) -> list[ReferenceImportActivityOut]:
    """Chronological feed of dataset imports across all assemblies for the
    "Recent reference activity" panel — every upload, UCSC import, and CNV-KB
    rebuild is recorded uniformly via reference_dataset_imports."""
    result = await session.execute(
        text(
            """
            SELECT
                i.assembly_id::text AS assembly_id,
                a.assembly_name,
                s.name AS species_name,
                i.dataset_type,
                i.inserted,
                i.replaced,
                i.source,
                i.performed_by,
                i.performed_at
            FROM reference_dataset_imports i
            JOIN assemblies a ON a.id = i.assembly_id
            JOIN species s ON s.id = a.species_id
            ORDER BY i.performed_at DESC
            LIMIT :limit
            """
        ),
        {"limit": limit},
    )
    return [
        ReferenceImportActivityOut(
            assembly_id=row["assembly_id"],
            assembly_name=row["assembly_name"],
            species_name=row["species_name"],
            dataset_type=row["dataset_type"],
            inserted=int(row["inserted"] or 0),
            replaced=bool(row["replaced"]),
            source=row.get("source"),
            performed_by=row.get("performed_by"),
            performed_at=row["performed_at"],
        )
        for row in result.mappings().all()
    ]


async def seed_builtin_reference_tracks(session: AsyncSession) -> None:
    """Load the segmental duplications of the bootstrap assembly from their file, only while
    the assembly holds none.

    The file is loaded only if it is the shipped file, byte for byte
    (``read_shipped_segmental_duplications``). Another file is refused before
    anything is written, with one logged error that names the file, both digests and the fix;
    the import is skipped and the start goes on: the track is shown for orientation, no
    classification reads it, and the rows an earlier start loaded are never replaced here.

    The shipped file holds GRCh38 coordinates, so it is loaded only into an assembly whose
    name is GRCh38's (``grc_build``: GRCh38 or hg38, with or without a patch suffix).
    For another assembly the bootstrap is skipped before the file is read or anything is
    written, with one logged warning that names the assembly and the fix: an administrator
    uploads that assembly's own file.

    The clinical CNVs are not loaded at startup. The knowledgebase rebuild loads them from its
    pinned sources and records them, and an administrator can upload a file."""
    if not settings.reference_bootstrap_enabled:
        return

    assembly_name = settings.reference_bootstrap_assembly_name.strip()
    if not assembly_name:
        return

    try:
        assembly = await _get_assembly_by_name(session, assembly_name)
    except HTTPException as exc:
        if exc.status_code == 404:
            logger.info("Skipping reference track bootstrap: assembly '%s' not found", assembly_name)
            return
        raise

    if grc_build(assembly["assembly_name"]) != "GRCh38":
        # Loaded here, every cluster would sit at its GRCh38 place on another assembly.
        logger.warning(
            "Skipping the segmental-duplication bootstrap: REFERENCE_BOOTSTRAP_ASSEMBLY_NAME names "
            "assembly '%s', which is not GRCh38, and the shipped file %s holds GRCh38 "
            "coordinates. Nothing was loaded. An administrator can upload a segmental-duplication "
            "file for that assembly on the admin page Species & assemblies; the start loads the "
            "shipped file only while REFERENCE_BOOTSTRAP_ASSEMBLY_NAME names a GRCh38 assembly "
            "(GRCh38, the default).",
            scrub_log(assembly_name),
            REPO_SEGMENTAL_DUPLICATIONS_PATH.name,
        )
        return

    assembly_id = str(assembly["id"])
    dataset_type: ReferenceDatasetType = "segmental_duplications"
    path = _configured_reference_path(
        settings.reference_segmental_duplications_path,
        REPO_SEGMENTAL_DUPLICATIONS_PATH,
    )
    if path is None:
        logger.info("Skipping reference track bootstrap: no source files found")
        return

    existing = await _assembly_dataset_count(
        session,
        assembly_id=assembly_id,
        dataset_type=dataset_type,
    )
    if existing == 0:
        try:
            text_value = _reference_text(read_shipped_segmental_duplications(path))
            result = await apply_reference_dataset_text(
                session,
                assembly_id=assembly_id,
                dataset_type=dataset_type,
                text_value=text_value,
                overwrite=False,
                commit=False,
                # The file is all this import knows about its source; its name carries the
                # release (ClinGen_recurrent_CNV_V2.1-hg38.bed).
                source=path.name,
            )
            logger.info(
                "Bootstrapped %s for %s from %s (%d rows)",
                dataset_type,
                assembly_name,
                path,
                result.inserted,
            )
        except ReferenceFileRefused as exc:
            # An expected refusal, logged once without a traceback: its message is the fix.
            logger.error("%s", error_text(exc))
        except Exception:
            logger.exception(
                "Failed to bootstrap %s for assembly %s from %s",
                dataset_type,
                assembly_name,
                path,
            )
    await session.commit()


async def upload_reference_dataset(
    session: AsyncSession,
    *,
    assembly_id: str,
    dataset_type: ReferenceDatasetType,
    file: UploadFile,
    overwrite: bool,
    performed_by: str | None = None,
) -> ReferenceUploadResult:
    text_value = await decode_reference_upload(file)
    return await apply_reference_dataset_text(
        session,
        assembly_id=assembly_id,
        dataset_type=dataset_type,
        text_value=text_value,
        overwrite=overwrite,
        performed_by=performed_by,
        source="upload",
    )


async def apply_reference_dataset_text(
    session: AsyncSession,
    *,
    assembly_id: str,
    dataset_type: ReferenceDatasetType,
    text_value: str,
    overwrite: bool,
    commit: bool = True,
    performed_by: str | None = None,
    source: str | None = None,
    source_url: str | None = None,
    source_version: str | None = None,
    source_release_date: date | None = None,
) -> ReferenceUploadResult:
    """Load one reference dataset from text and record the import.

    ``source_version`` and ``source_release_date`` are the release the source states;
    left out, the import is recorded as one whose source states none.
    """
    loader = get_reference_dataset_loader(dataset_type)
    assembly = await _get_assembly_by_id(session, assembly_id)
    assembly_id = assembly["id"]

    existing_count = await _assembly_dataset_count(
        session, assembly_id=assembly_id, dataset_type=dataset_type
    )
    replaced = existing_count > 0
    if replaced and not overwrite:
        raise HTTPException(
            status_code=409,
            detail=f"{dataset_type.replace('_', ' ')} already exist for this assembly",
        )

    if replaced:
        await session.execute(text(loader.delete_sql), {"assembly_id": assembly_id})

    inserted = await loader.load(session, assembly_id, text_value)

    await record_reference_import(
        session,
        assembly_id=assembly_id,
        dataset_type=dataset_type,
        inserted=inserted,
        replaced=replaced,
        source=source,
        source_url=source_url,
        source_version=source_version,
        source_release_date=source_release_date,
        performed_by=performed_by,
    )
    if commit:
        await session.commit()
    return ReferenceUploadResult(
        assembly_id=assembly["id"],
        assembly_name=assembly["assembly_name"],
        dataset_type=dataset_type,
        inserted=inserted,
        replaced=replaced,
    )


# GENCODE is ~350k transcripts; building one parameter list for all of them costs
# hundreds of megabytes before a single row reaches Postgres, so rows are streamed
# through in batches instead.
GENE_IMPORT_BATCH_SIZE = 5_000


async def apply_reference_gene_rows(
    session: AsyncSession,
    *,
    assembly_id: str,
    rows: Iterable[dict[str, Any]],
    overwrite: bool,
    commit: bool = True,
    performed_by: str | None = None,
    source: str | None = None,
    source_url: str | None = None,
    source_version: str | None = None,
    source_release_date: date | None = None,
) -> ReferenceUploadResult:
    """Import gene rows that are already structured, rather than via the 12-column text.

    The text import exists for hand-uploaded UCSC-style exports and flattens everything
    it does not have a column for — it hardcodes ``biotype`` to ``unknown`` and the
    source to ``refgene``. GENCODE carries real biotypes, Ensembl and HGNC identifiers
    and MANE tags, so it is imported as rows and keeps them. ``source_version`` and
    ``source_release_date`` are the release its GTF states (see record_reference_import).
    """
    assembly = await _get_assembly_by_id(session, assembly_id)
    assembly_id = assembly["id"]
    existing_count = await _assembly_dataset_count(
        session, assembly_id=assembly_id, dataset_type="genes"
    )
    replaced = existing_count > 0
    if replaced and not overwrite:
        raise HTTPException(status_code=409, detail="genes already exist for this assembly")
    if replaced:
        await session.execute(
            text("DELETE FROM genes WHERE assembly_id = CAST(:assembly_id AS uuid)"),
            {"assembly_id": assembly_id},
        )

    inserted = 0
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append(row)
        if len(batch) >= GENE_IMPORT_BATCH_SIZE:
            await session.execute(_GENE_INSERT_SQL, batch)
            inserted += len(batch)
            batch = []
    if batch:
        await session.execute(_GENE_INSERT_SQL, batch)
        inserted += len(batch)

    if not inserted:
        raise HTTPException(status_code=400, detail="No valid gene rows found")

    await record_reference_import(
        session,
        assembly_id=assembly_id,
        dataset_type="genes",
        inserted=inserted,
        replaced=replaced,
        source=source,
        source_url=source_url,
        source_version=source_version,
        source_release_date=source_release_date,
        performed_by=performed_by,
    )
    if commit:
        await session.commit()
    return ReferenceUploadResult(
        assembly_id=assembly["id"],
        assembly_name=assembly["assembly_name"],
        dataset_type="genes",
        inserted=inserted,
        replaced=replaced,
    )


def _require_region_window(start: int, end: int) -> None:
    """Region queries must be bounded by a genomic window; a missing window
    (start >= end) would otherwise materialize a whole chromosome's rows."""
    if end <= start:
        raise HTTPException(
            status_code=400,
            detail="A genomic window with start < end is required for region queries.",
        )


async def get_gene_region_records(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
    start: int,
    end: int,
) -> list[GeneOut]:
    _require_region_window(start, end)
    assembly_row = await _get_assembly_by_name(session, assembly)
    stmt = text(
        """
        SELECT
            g.id::text AS id,
            g.gene_id,
            g.hgnc_symbol,
            g.chr,
            g.start,
            g."end",
            g.exons,
            g.strand,
            g.extra,
            gi.extra #> '{hgnc_identifiers,mane_select}' AS gene_mane_select
        FROM genes g
        LEFT JOIN gene_info gi
          ON gi.assembly_id = g.assembly_id
         AND upper(gi.hgnc_symbol) = upper(g.hgnc_symbol)
        WHERE g.assembly_id = CAST(:assembly_id AS uuid)
          AND g.chr IN :chromosomes
          AND g.start < :end
          AND g."end" > :start
        ORDER BY g.start, g."end", g.hgnc_symbol
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "chromosomes": chromosome_aliases(chrom),
            "start": start,
            "end": end,
        },
    )
    rows = [dict(row) for row in result.mappings().all()]
    preferred_rows = _select_preferred_gene_rows(rows)
    return [
        GeneOut(
            id=row["id"],
            gene_id=row["gene_id"],
            hgnc_symbol=row["hgnc_symbol"],
            chr=row["chr"],
            start=int(row["start"]),
            end=int(row["end"]),
            exons=row.get("exons") or [],
            strand=int(row["strand"]),
        )
        for row in preferred_rows
    ]


async def get_blacklist_regions_data(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
    start: int,
    end: int,
) -> list[BlacklistRegionOut]:
    _require_region_window(start, end)
    assembly_row = await _get_assembly_by_name(session, assembly)
    stmt = text(
        """
        SELECT id::text AS id, chr, start, "end", label
        FROM blacklist
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chromosomes
          AND start < :end
          AND "end" > :start
        ORDER BY start, "end", label
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "chromosomes": chromosome_aliases(chrom),
            "start": start,
            "end": end,
        },
    )
    return [
        BlacklistRegionOut(
            id=row["id"],
            chr=row["chr"],
            start=int(row["start"]),
            end=int(row["end"]),
            label=row["label"],
        )
        for row in result.mappings().all()
    ]


async def get_segmental_duplications_data(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
    start: int,
    end: int,
) -> list[SegmentalDuplicationOut]:
    _require_region_window(start, end)
    assembly_row = await _get_assembly_by_name(session, assembly)
    stmt = text(
        """
        SELECT id::text AS id, chr, start, "end", label, source
        FROM segmental_duplications
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chromosomes
          AND start < :end
          AND "end" > :start
        ORDER BY start, "end", label
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "chromosomes": chromosome_aliases(chrom),
            "start": start,
            "end": end,
        },
    )
    return [
        SegmentalDuplicationOut(
            id=row["id"],
            chr=row["chr"],
            start=int(row["start"]),
            end=int(row["end"]),
            label=row["label"],
            source=row.get("source"),
        )
        for row in result.mappings().all()
    ]


_DGV_LINE_CAP = 1500
# Target bin count in density mode. bin_size = span // bin_count, so a higher
# target means smaller (finer) bins at every resolution.
_DGV_DENSITY_BINS = 400
_DGV_CLASSES = ("gain", "loss", "mixed", "other")


async def get_dgv_track_data(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
    start: int,
    end: int,
    line_cap: int = _DGV_LINE_CAP,
    bins: int = _DGV_DENSITY_BINS,
) -> DgvTrackOut:
    """DGV track payload for the Chromosome View. Returns individual variants
    when the in-view count is small enough to draw as stacked lines, otherwise a
    per-bin gain/loss/mixed density profile for a zoomed-out heat strip."""
    assembly_row = await _get_assembly_by_name(session, assembly)
    apply_window = end > start
    region_clause = (
        'assembly_id = CAST(:assembly_id AS uuid) '
        'AND chr IN :chromosomes '
        'AND (:apply_window = false OR (start < :end AND "end" > :start))'
    )
    common_params: dict[str, Any] = {
        "assembly_id": assembly_row["id"],
        "chromosomes": chromosome_aliases(chrom),
        "apply_window": apply_window,
        "start": start,
        "end": end,
    }

    count_stmt = text(f"SELECT COUNT(*) FROM dgv_variants WHERE {region_clause}").bindparams(
        bindparam("chromosomes", expanding=True)
    )
    total = int((await session.execute(count_stmt, common_params)).scalar_one() or 0)
    if total == 0:
        return DgvTrackOut(total=0, mode="lines")

    if total <= line_cap:
        detail_stmt = text(
            f"""
            SELECT chr, start, "end", accession, variant_type, variant_subtype,
                   variant_class, frequency, observed_gains, observed_losses, source
            FROM dgv_variants
            WHERE {region_clause}
            ORDER BY start, "end"
            LIMIT :limit
            """
        ).bindparams(bindparam("chromosomes", expanding=True))
        result = await session.execute(detail_stmt, {**common_params, "limit": line_cap})
        variants = [
            DgvVariantOut(
                chr=row["chr"],
                start=int(row["start"]),
                end=int(row["end"]),
                accession=row.get("accession"),
                variant_type=row.get("variant_type"),
                variant_subtype=row.get("variant_subtype"),
                variant_class=row.get("variant_class") or "other",
                frequency=row.get("frequency"),
                observed_gains=row.get("observed_gains"),
                observed_losses=row.get("observed_losses"),
                source=row.get("source"),
            )
            for row in result.mappings().all()
        ]
        return DgvTrackOut(total=total, mode="lines", variants=variants)

    # Density mode: bucket clamped start positions into `bins` and count per class.
    span = end - start
    if not apply_window or span <= 0:
        return DgvTrackOut(total=total, mode="density")
    bin_count = max(1, min(bins, span))
    bin_size = max(span // bin_count, 1)
    density_stmt = text(
        f"""
        SELECT
            LEAST(
                GREATEST(CAST((GREATEST(start, :start) - :start) / :bin_size AS int), 0),
                :max_bin
            ) AS bin,
            variant_class,
            COUNT(*) AS n
        FROM dgv_variants
        WHERE {region_clause}
        GROUP BY 1, variant_class
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    rows = (
        await session.execute(
            density_stmt,
            {**common_params, "bin_size": bin_size, "max_bin": bin_count - 1},
        )
    ).mappings().all()

    buckets = [dict.fromkeys(_DGV_CLASSES, 0) for _ in range(bin_count)]
    for row in rows:
        klass = row["variant_class"] if row["variant_class"] in _DGV_CLASSES else "other"
        buckets[int(row["bin"])][klass] += int(row["n"])
    density = [
        DgvDensityBin(
            start=start + i * bin_size,
            end=start + (i + 1) * bin_size,
            gain=b["gain"],
            loss=b["loss"],
            mixed=b["mixed"],
            other=b["other"],
        )
        for i, b in enumerate(buckets)
    ]
    return DgvTrackOut(total=total, mode="density", bins=density, bin_size=bin_size)


_CLINICAL_CNV_COLUMNS = (
    'id::text AS id, chr, start, "end", type, label, details_html, '
    "omim_id, omim_title, decipher_id, description, "
    "cytoband, source_id, orpha_id, orpha_name, "
    "clinvar_pathogenic_loss_count, clinvar_pathogenic_gain_count, clinvar_pathogenic_accessions"
)


def _clinical_cnv_out(
    row: Mapping[Any, Any], *, assembly: str | None, track_cytoband: str | None = None
) -> ClinicalCnvOut:
    return ClinicalCnvOut(
        id=row["id"],
        chr=row["chr"],
        start=int(row["start"]),
        end=int(row["end"]),
        type=row.get("type"),
        label=row["label"],
        # Sanitise again on the way out (defence in depth): a row written by a path that
        # bypassed ingest sanitisation can never serve unsafe HTML to the render sink.
        details_html=sanitize_reference_html(row.get("details_html")),
        assembly=assembly,
        omim_id=row.get("omim_id"),
        omim_title=row.get("omim_title"),
        decipher_id=row.get("decipher_id"),
        description=row.get("description"),
        cytoband=row.get("cytoband") or track_cytoband,
        source_id=row.get("source_id"),
        orpha_id=row.get("orpha_id"),
        orpha_name=row.get("orpha_name"),
        clinvar_pathogenic_loss_count=row.get("clinvar_pathogenic_loss_count"),
        clinvar_pathogenic_gain_count=row.get("clinvar_pathogenic_gain_count"),
        clinvar_pathogenic_accessions=row.get("clinvar_pathogenic_accessions"),
    )


async def _clinical_cnv_outs(
    session: AsyncSession,
    rows: Sequence[Mapping[Any, Any]],
    *,
    assembly_id: str,
    assembly: str,
) -> list[ClinicalCnvOut]:
    """The CNVs as served, each with its cytoband: the one its file stated, else the bands its
    region spans on the assembly's cytoband track, the one the ideogram draws. The knowledgebase
    build leaves the band empty when it could not read the cytobands, and a CNV loaded before
    the assembly's cytobands had none; both are read from the track as it is now. Start and end
    are read as stored, 1-based."""
    unlabelled = [
        (str(row["id"]), str(row["chr"]), int(row["start"]), int(row["end"]))
        for row in rows
        if not str(row.get("cytoband") or "").strip()
    ]
    track_cytobands = await fetch_cytoband_labels(session, assembly_id=assembly_id, loci=unlabelled)
    return [
        _clinical_cnv_out(row, assembly=assembly, track_cytoband=track_cytobands.get(str(row["id"])))
        for row in rows
    ]


async def get_clinical_cnvs_data(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
    start: int,
    end: int,
) -> list[ClinicalCnvOut]:
    assembly_row = await _get_assembly_by_name(session, assembly)
    stmt = text(
        f"""
        SELECT {_CLINICAL_CNV_COLUMNS}
        FROM clinical_cnvs
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chromosomes
          AND (:apply_window = false OR (start < :end AND "end" > :start))
        ORDER BY start, "end", label
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "chromosomes": chromosome_aliases(chrom),
            "apply_window": end > start,
            "start": start,
            "end": end,
        },
    )
    return await _clinical_cnv_outs(
        session,
        list(result.mappings().all()),
        assembly_id=assembly_row["id"],
        assembly=assembly_row["assembly_name"],
    )


async def list_clinical_cnvs_catalog_data(
    session: AsyncSession,
    *,
    assembly: str,
    search: str | None = None,
    limit: int = 500,
) -> list[ClinicalCnvOut]:
    """Region-independent clinical CNV catalog for the explorer view."""
    assembly_row = await _get_assembly_by_name(session, assembly)
    params: dict[str, Any] = {"assembly_id": assembly_row["id"]}
    where = ["assembly_id = CAST(:assembly_id AS uuid)"]
    cleaned = (search or "").strip()
    if cleaned:
        params["search"] = f"%{cleaned.lower()}%"
        where.append(
            "(lower(label) LIKE :search OR lower(chr) LIKE :search "
            "OR lower(COALESCE(type, '')) LIKE :search)"
        )
    params["limit"] = max(1, min(limit, 2000))
    stmt = text(
        f"""
        SELECT {_CLINICAL_CNV_COLUMNS}
        FROM clinical_cnvs
        WHERE {' AND '.join(where)}
        ORDER BY chr, start, "end", label
        LIMIT :limit
        """
    )
    result = await session.execute(stmt, params)
    return await _clinical_cnv_outs(
        session,
        list(result.mappings().all()),
        assembly_id=assembly_row["id"],
        assembly=assembly_row["assembly_name"],
    )


async def get_clinical_cnv_by_id_data(
    session: AsyncSession,
    *,
    cnv_id: str,
) -> ClinicalCnvOut:
    cnv_uuid = require_uuid(cnv_id, "Invalid clinical CNV id")
    result = await session.execute(
        text(
            f"""
            SELECT {_CLINICAL_CNV_COLUMNS}, assembly_id::text AS assembly_id
            FROM clinical_cnvs
            WHERE id = CAST(:cnv_id AS uuid)
            """
        ),
        {"cnv_id": cnv_uuid},
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Clinical CNV not found")
    assembly_row = await _get_assembly_by_id(session, row["assembly_id"])
    [cnv] = await _clinical_cnv_outs(
        session, [row], assembly_id=assembly_row["id"], assembly=assembly_row["assembly_name"]
    )
    return cnv


async def list_chromosome_sizes_data(
    session: AsyncSession,
    *,
    assembly: str,
    chroms: list[str] | None = None,
) -> list[ChromosomeSizeOut]:
    assembly_row = await _get_assembly_by_name(session, assembly)
    normalized_chroms = chroms or []
    stmt = text(
        """
        SELECT chr, size
        FROM chromosomes
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND (:apply_filter = false OR chr IN :chromosomes)
        ORDER BY chr
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "apply_filter": bool(normalized_chroms),
            "chromosomes": list(
                dict.fromkeys(
                    alias
                    for chrom in normalized_chroms
                    for alias in chromosome_aliases(chrom)
                )
            ) or [""],
        },
    )
    return [
        ChromosomeSizeOut(chr=row["chr"], size=int(row["size"]))
        for row in result.mappings().all()
    ]


async def list_chromosome_details_data(
    session: AsyncSession,
    *,
    assembly: str,
    chroms: list[str] | None = None,
) -> list[ChromosomeOut]:
    assembly_row = await _get_assembly_by_name(session, assembly)
    normalized_chroms = chroms or []
    stmt = text(
        """
        SELECT id::text AS id, assembly_id::text AS assembly_id, chr, size, bands
        FROM chromosomes
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND (:apply_filter = false OR chr IN :chromosomes)
        ORDER BY chr
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "apply_filter": bool(normalized_chroms),
            "chromosomes": list(
                dict.fromkeys(
                    alias
                    for chrom in normalized_chroms
                    for alias in chromosome_aliases(chrom)
                )
            ) or [""],
        },
    )
    return [
        ChromosomeOut(
            id=row["id"],
            assembly_id=row["assembly_id"],
            chr=row["chr"],
            size=int(row["size"]),
            bands=row.get("bands") or [],
        )
        for row in result.mappings().all()
    ]


async def get_chromosome_data(
    session: AsyncSession,
    *,
    assembly: str,
    chrom: str,
) -> ChromosomeOut:
    assembly_row = await _get_assembly_by_name(session, assembly)
    stmt = text(
        """
        SELECT id::text AS id, assembly_id::text AS assembly_id, chr, size, bands
        FROM chromosomes
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chromosomes
        LIMIT 1
        """
    ).bindparams(bindparam("chromosomes", expanding=True))
    result = await session.execute(
        stmt,
        {
            "assembly_id": assembly_row["id"],
            "chromosomes": chromosome_aliases(chrom),
        },
    )
    row = result.mappings().first()
    if row is None:
        raise HTTPException(status_code=404, detail="Chromosome not found")
    return ChromosomeOut(
        id=row["id"],
        assembly_id=row["assembly_id"],
        chr=row["chr"],
        size=int(row["size"]),
        bands=row.get("bands") or [],
    )
