"""The mitochondrial datasets of a package: the chrM calls and the mtDNA structural variants."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
from typing import Any
from sqlalchemy.ext.asyncio import AsyncSession
from ..schemas import FamilyImportDatasetSummary
from .clickhouse_column_bounds import UINT32, column_int
from .clickhouse_variant_storage import (
    StructuralVariantsNotRestored,
    count_family_small_variants,
    fetch_family_structural_variant_rows,
    rewrite_family_structural_variants,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import SampleMetadataContext
from .family_variant_write_lock import STRUCTURAL_VARIANTS, lock_family_variant_writes
from .annotation_table_parser import (
    VepAnnotationLookup,
    parse_mutserve_annotation_lines,
    parse_mutserve_annotation_path,
)
from .variant_upload_service import upload_family_small_variant_file
from .family_package_common import (
    DatasetLeftMissing,
    ImportRefused,
    MITO_SOURCE,
    MITO_SV_SOURCE,
    _display_path,
    _read_package_text,
    _resolve_package_path,
    known_vcf_sample_ids,
    per_sample_vcf_column,
    read_vcf_sample_columns,
)
from .family_package_mito_table import mito_sample_calls, read_mito_table
from .family_package_qc import record_sample_mtdna_metadata
from .family_package_registration import _register_only
from .structural_variant_ingest import SkippedRecords
from .family_package_variants import (
    _iter_mito_sv_records,
    _merge_sv_records_by_id,
    _mito_sv_rows_after_import,
    _update_sv_file_metadata,
)
from .family_package_dataset_job import (
    DatasetImportJob,
    _PER_SAMPLE_COLUMN_REMEDY,
    _dataset_importer,
    _local_upload,
    _without_extent_clause,
    _without_extent_count,
    _without_extent_note,
)


async def _record_mtdna_sample_metadata(
    session: AsyncSession,
    *,
    sample_context: SampleMetadataContext,
    annotations: Any,
) -> None:
    """Store the sample's mtDNA haplogroup on the sample record.

    The mtDNA workspace reads ``samples.metadata["mtdna"]["haplogroup"]`` and otherwise
    reports that no haplogroup is available. mutserve assigns haplogroups per *variant*
    (each row lists the Phylotree clades that variant defines), so the sample-level
    haplogroup is taken as the most frequently reported one across the callset.
    """
    if annotations is None or annotations.conn is None:
        return
    counts: dict[str, int] = {}
    for (payload,) in annotations.conn.execute("SELECT json FROM annotations"):
        try:
            entry = json.loads(payload)
        except json.JSONDecodeError:
            continue
        haplogroup = entry.get("haplogroup")
        if not haplogroup:
            continue
        for token in str(haplogroup).split(","):
            name = token.strip()
            if name:
                counts[name] = counts.get(name, 0) + 1
    if not counts:
        return
    haplogroup = max(counts.items(), key=lambda item: (item[1], item[0]))[0]
    await record_sample_mtdna_metadata(
        session,
        sample_context=sample_context,
        mtdna={"haplogroup": haplogroup, "haplogroup_support": counts[haplogroup]},
    )


@dataclass(frozen=True)
class _MitoTableCalls:
    """A member's rows of the mtDNA-Server table, written as the chrM VCF the loader reads."""

    vcf: Path
    annotation_lines: list[str]
    # The table and the ID, for what the dataset says of the file.
    display: str


def _mito_table_calls(job: DatasetImportJob, scratch: Path) -> dict[str, _MitoTableCalls]:
    """Each mito entry that reads its member's rows of an mtDNA-Server table (``table`` and
    ``table_id``, no chrM VCF), its rows written as a chrM VCF under ``scratch``
    (``family_package_mito_table``); the owner's decision of 2026-10-30."""
    calls: dict[str, _MitoTableCalls] = {}
    tables: dict[Path, Any] = {}
    for number, (sample_id, raw_entry) in enumerate((job.dataset.per_sample or {}).items()):
        if (
            sample_id not in job.sample_contexts
            or not isinstance(raw_entry, dict)
            or not raw_entry.get("table")
            or raw_entry.get("vcf")
            or raw_entry.get("file")
        ):
            continue
        path = _resolve_package_path(job.bundle.root, raw_entry.get("table"))
        if path is None:
            continue
        table = tables.get(path) or tables.setdefault(path, read_mito_table(path))
        table_id = str(raw_entry.get("table_id") or sample_id)
        display = f"{_display_path(job.bundle.root, path)}, ID {table_id}"
        sample_calls = mito_sample_calls(table, table_id=table_id, sample_id=sample_id, source=display)
        vcf = scratch / f"{number}.chrM.vcf"
        vcf.write_text(sample_calls.vcf_text, encoding="utf-8")
        calls[sample_id] = _MitoTableCalls(vcf=vcf, annotation_lines=sample_calls.annotation_lines, display=display)
    return calls


def _mito_vcf_path(job: DatasetImportJob, sample_id: str, raw_entry: Any, table_calls: dict[str, _MitoTableCalls]) -> Path | None:
    """The chrM VCF a mito entry is read from: the one it names, or its rows of the table."""
    if sample_id in table_calls:
        return table_calls[sample_id].vcf
    return _resolve_package_path(job.bundle.root, raw_entry.get("vcf") or raw_entry.get("file"))


@_dataset_importer("mito")
async def _import_mito_dataset(job: DatasetImportJob) -> FamilyImportDatasetSummary:
    """Import mitochondrial calls (``_import_mito_calls``). A member's rows of an mtDNA-Server
    table are written first to a temporary chrM VCF, removed afterwards whatever happens."""
    with tempfile.TemporaryDirectory(prefix="coga-mito-table-") as scratch:
        return await _import_mito_calls(job, _mito_table_calls(job, Path(scratch)))


async def _import_mito_calls(
    job: DatasetImportJob, table_calls: dict[str, _MitoTableCalls]
) -> FamilyImportDatasetSummary:
    """Import mitochondrial calls.

    chrM SNVs go into the ordinary small-variant store under a dedicated ``mito``
    source, which is what the existing mtDNA workspace reads (it queries by
    chromosome, not source) and what keeps a nuclear re-import from deleting them.
    The mutserve annotation TSV supplies heteroplasmy and haplogroup context.

    Each sample's file replaces that sample's calls only: every other sample's stay as
    stored, one row per variant holding every sample's call, which is what the maternal
    transmission reads. A file without a variant record (a header alone, records none of
    which can be read, nothing at all) is a failed analysis, not a sample without
    mitochondrial variants: every sample's file is checked for a record before any call is
    replaced, and one without fails the dataset with the family's mitochondrial calls as
    they were (``_mito_files_without_a_record``; the owner's decision).

    A member without a chrM VCF may have its rows of one mtDNA-Server table for all samples
    (``table``, ``table_id``; the PGT pipeline's): ``table_calls`` holds them, written as the
    chrM VCF and the mutserve annotation of that member alone.

    The chrM SV calls (``sv_vcf``, Sniffles2 ``--mosaic``) go into the structural-variant
    store under their own ``mito_sv`` source, where the mtDNA workspace and the SV views
    read them: a large heteroplasmic mtDNA deletion is one of them.

    Only the sample's own column is read (``per_sample_vcf_column``), in the chrM VCF and
    in the chrM SV VCF alike: a file whose column names another sample -- a family member,
    or another family's -- fails the dataset before anything of it is written, unless the
    entry's ``vcf_sample`` confirms it, and a joint chrM VCF gives each member's entry that
    member's calls only.
    """
    session, bundle, dataset, summary = job.session, job.bundle, job.dataset, job.summary
    family_context, sample_contexts = job.family_context, job.sample_contexts
    conflict_mode = job.conflict_mode
    if not family_context.assembly_name:
        return await _register_only(summary, "Registered only; family is not linked to a single assembly")
    if not dataset.per_sample:
        return await _register_only(summary, "Registered only; mito dataset has no per_sample entries")
    if conflict_mode == "update":
        existing_count = await count_family_small_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            project_ids=family_context.project_ids,
            source=MITO_SOURCE,
        )
        if existing_count:
            return summary.model_copy(
                update={
                    "status": "skipped",
                    "message": "Skipped mito import in update mode because mitochondrial variants already exist",
                    "summary": {"existing": existing_count},
                }
            )

    # Every file's sample column -- the chrM calls and the chrM SVs of every sample -- is
    # checked before anything is written, so a refused file fails the dataset with none
    # of it stored.
    columns = await _mito_sample_columns(job, table_calls)
    # And that every chrM VCF holds a record: a file without one fails the dataset before
    # any sample's calls are replaced.
    empty = _mito_files_without_a_record(job, columns, table_calls)
    if empty:
        raise ImportRefused(
            "No mitochondrial call was replaced: "
            + "; ".join(
                f"the chrM VCF of {sample_id} ({name}) holds no variant record" for sample_id, name in empty
            )
        )
    # And every chrM SV VCF is read before any chrM call is replaced: a file that cannot be
    # read, or one whose records all lie on other chromosomes, fails the dataset before any
    # SNV file is written, and never removes the sample's chrM SVs as if it called none.
    sv_read = _read_mito_structural_variants(
        job,
        sv_columns={
            sample_id: int(entry["sv_vcf"]) for sample_id, entry in columns.items() if "sv_vcf" in entry
        },
    )
    sample_results: dict[str, Any] = {}
    imported_any = False
    for sample_id, raw_entry in dataset.per_sample.items():
        sample_context = sample_contexts.get(sample_id)
        if sample_context is None or not isinstance(raw_entry, dict):
            continue
        vcf_path = _mito_vcf_path(job, sample_id, raw_entry, table_calls)
        if vcf_path is None:
            continue
        sample_column = str(columns[sample_id]["vcf"])
        aliases = {sample_column: sample_id}
        # The annotation is an SQLite file in the temporary directory, which on Cloud Run is
        # memory. The upload leaves it open for the haplogroup read below, and the finally
        # removes it whatever happens. A member read from the table has its own rows of it.
        annotation_path = _resolve_package_path(bundle.root, raw_entry.get("annotation_tsv"))
        mutserve_annotations: VepAnnotationLookup | None
        if sample_id in table_calls:
            mutserve_annotations = parse_mutserve_annotation_lines(table_calls[sample_id].annotation_lines)
            if mutserve_annotations.row_count == 0:
                mutserve_annotations.close()
                mutserve_annotations = None
        else:
            mutserve_annotations = (
                parse_mutserve_annotation_path(annotation_path) if annotation_path is not None else None
            )
        try:
            # A file whose records the check above passed but the loader stores none of
            # (400) fails the dataset here, as any refused file does.
            async with _local_upload(vcf_path) as upload:
                result = await upload_family_small_variant_file(
                    session,
                    context=family_context,
                    sample_contexts=sample_contexts,
                    file=upload,
                    overwrite=True,
                    format_hint=MITO_SOURCE,
                    sample_aliases=aliases,
                    sample_column=sample_column,
                    vep_annotations=mutserve_annotations,
                    overwrite_scope="samples",
                    analysis=job.analysis,
                )
            imported_any = True
            sample_results[sample_id] = result
            await _record_mtdna_sample_metadata(
                session,
                sample_context=sample_context,
                annotations=mutserve_annotations,
            )
        finally:
            if mutserve_annotations is not None:
                mutserve_annotations.close()

    sv_summary = await _import_mito_structural_variants(job, sv_read)
    if sv_summary is not None:
        sample_results = {**sample_results, "structural_variants": sv_summary}
    sv_count = int(sv_summary["processed"]) if sv_summary else 0
    if not imported_any and not sv_count:
        return summary.model_copy(
            update={
                "status": "imported",
                "message": "No mitochondrial variants were called for this family",
                "summary": sample_results,
            }
        )
    message = "Imported mitochondrial variants into small-variant storage" if imported_any else (
        "No mitochondrial small variants were called for this family"
    )
    if sv_count:
        message += f"; {sv_count} chrM structural variant(s) into structural-variant storage"
    if sv_summary:
        message += _without_extent_note(
            SkippedRecords(
                without_extent=sum(
                    int(result.get("skipped_without_extent") or 0)
                    for result in (sv_summary.get("samples") or {}).values()
                    if isinstance(result, dict)
                )
            )
        )
    return summary.model_copy(
        update={"status": "imported", "message": message, "summary": sample_results}
    )


def _vcf_holds_a_record(text_value: str) -> bool:
    """Whether a one-sample VCF's text holds a record the small-variant loader stores
    (``upload_family_small_variant_file``): a data line with the nine fixed columns and a
    sample column for each one its ``#CHROM`` line names, at a position the POS column holds.
    The loader reads the same lines; this reads them up to the first such record."""
    header_columns: int | None = None
    for line in text_value.splitlines():
        if line.startswith("#CHROM"):
            header_columns = len(line.rstrip().split("\t")[9:])
            continue
        if not line or line.startswith("#"):
            continue
        fields = line.rstrip().split("\t")
        if len(fields) < 10:
            continue
        if header_columns is not None and len(fields) - 9 != header_columns:
            continue
        if column_int(fields[1], UINT32) is None:
            continue
        return True
    return False


def _mito_files_without_a_record(
    job: DatasetImportJob,
    columns: dict[str, dict[str, str | int]],
    table_calls: dict[str, _MitoTableCalls] | None = None,
) -> list[tuple[str, str]]:
    """Each (sample, file name) of a ``mito`` entry whose chrM VCF holds no record the loader
    stores (``_vcf_holds_a_record``), checked before any sample's calls are replaced; each file
    is read whole, as a chrM VCF is small (the loader reads it again).

    The chrM callers report every mitochondrial variant of a sample against the reference
    (rCRS), and practically every person carries some, so a file without a record is an
    analysis that failed or a file cut short, not a sample without mitochondrial variants
    (the owner's decision)."""
    empty: list[tuple[str, str]] = []
    for sample_id, raw_entry in (job.dataset.per_sample or {}).items():
        if sample_id not in columns or not isinstance(raw_entry, dict):
            continue
        vcf_path = _mito_vcf_path(job, sample_id, raw_entry, table_calls or {})
        if vcf_path is None:
            continue
        if not _vcf_holds_a_record(_read_package_text(vcf_path)):
            table = (table_calls or {}).get(sample_id)
            empty.append((sample_id, table.display if table else vcf_path.name))
    return empty


async def _mito_sample_columns(
    job: DatasetImportJob, table_calls: dict[str, _MitoTableCalls] | None = None
) -> dict[str, dict[str, str | int]]:
    """Each mito entry's sample column, checked by ``per_sample_vcf_column``: the chrM
    VCF's column name (``vcf``) and the chrM SV VCF's column index (``sv_vcf``).

    The entry's ``vcf_sample`` confirms the SV file only where it names that file's column
    or the entry's own sample; it was written for the chrM VCF, whose column the SV caller
    may name differently."""
    bundle, family_context = job.bundle, job.family_context
    columns: dict[str, dict[str, str | int]] = {}
    for sample_id, raw_entry in (job.dataset.per_sample or {}).items():
        if sample_id not in job.sample_contexts or not isinstance(raw_entry, dict):
            continue
        declared = raw_entry.get("vcf_sample") or raw_entry.get("sample_name")
        entry: dict[str, str | int] = {}
        for role, label in (("vcf", "Mito VCF"), ("sv_vcf", "Mito SV VCF")):
            if role == "vcf" and sample_id in (table_calls or {}):
                # Its rows of the table, written under its own name.
                entry[role] = sample_id
                continue
            value = raw_entry.get(role) or (raw_entry.get("file") if role == "vcf" else None)
            path = _resolve_package_path(bundle.root, value)
            if path is None:
                continue
            header = read_vcf_sample_columns(path, label=f"The {label} of {sample_id}")
            confirmed = declared if role == "vcf" or (declared and (declared in header or declared == sample_id)) else None
            index = per_sample_vcf_column(
                header,
                target_sample_id=sample_id,
                known_sample_ids=await known_vcf_sample_ids(
                    job.session,
                    family_uuid=family_context.family_uuid,
                    header_samples=header,
                ),
                declared=confirmed,
                label=f"{label} of {sample_id}",
                remedy=_PER_SAMPLE_COLUMN_REMEDY,
            )
            entry[role] = header[index] if role == "vcf" else index
        columns[sample_id] = entry
    return columns


@dataclass
class _MitoStructuralVariantsRead:
    """Every sample's chrM SV calls, read before anything of the mito dataset is written."""

    records: list[Any]
    per_sample: dict[str, Any]
    header_lines: list[str]


def _records_off_chrM(text_value: str) -> int:
    """How many records of a VCF lie on another chromosome than chrM, or 0 when one lies
    on chrM: a chrM SV file holds the calls of chrM alone."""
    off = 0
    for line in text_value.splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t", 1)
        if normalize_chromosome(parts[0]).upper() in {"M", "MT"}:
            return 0
        off += 1
    return off


def _read_mito_structural_variants(
    job: DatasetImportJob,
    *,
    sv_columns: dict[str, int] | None = None,
) -> _MitoStructuralVariantsRead | None:
    """Each sample's chrM SV VCF, read and checked before any of the mito dataset is written;
    None when no sample declares one.

    A file with no call (no record on chrM, or none Sniffles called) is the sample's answer:
    no chrM SV. A file whose records all lie on other chromosomes is no chrM callset, and
    fails the dataset: read as one without a call, it would remove the sample's chrM SVs.
    """
    bundle, dataset = job.bundle, job.dataset
    if not job.family_context.assembly_name:
        return None
    records: list[Any] = []
    per_sample: dict[str, Any] = {}
    sv_lines: list[str] = []
    for sample_id, raw_entry in (dataset.per_sample or {}).items():
        if sample_id not in job.sample_contexts or not isinstance(raw_entry, dict):
            continue
        sv_path = _resolve_package_path(bundle.root, raw_entry.get("sv_vcf"))
        if sv_path is None:
            continue
        text_value = _read_package_text(sv_path)
        elsewhere = _records_off_chrM(text_value)
        if elsewhere:
            raise ImportRefused(
                f"No mitochondrial call was replaced: the chrM SV VCF of {sample_id} ({sv_path.name}) "
                f"holds {elsewhere} record(s), none on chrM, so it is no chrM SV callset"
            )
        skipped = SkippedRecords()
        sample_records = _iter_mito_sv_records(
            text_value, sample_id=sample_id, sample_column=(sv_columns or {}).get(sample_id, 0), skipped=skipped
        )
        if not sample_records and skipped.without_extent:
            # Records were called, none of them readable: no answer that the sample carries no
            # chrM SV, which would remove its earlier ones.
            raise ImportRefused(
                f"No mitochondrial call was replaced: the chrM SV VCF of {sample_id} ({sv_path.name}) "
                f"holds no call it can read{_without_extent_clause(skipped)}"
            )
        records.extend(sample_records)
        per_sample[sample_id] = {
            "calls": len(sample_records),
            "filename": sv_path.name,
            **_without_extent_count(skipped),
        }
        if not sv_lines:
            sv_lines = [line for line in text_value.splitlines() if line.startswith("#")]
    if not per_sample:
        return None
    return _MitoStructuralVariantsRead(records=records, per_sample=per_sample, header_lines=sv_lines)


async def _import_mito_structural_variants(
    job: DatasetImportJob,
    read: _MitoStructuralVariantsRead | None,
) -> dict[str, Any] | None:
    """Each sample's chrM SV calls, as ``_read_mito_structural_variants`` read them, into the
    SV store under the ``mito_sv`` source.

    None when no sample declares a file. Only the samples with a file are replaced; the
    others' calls stay as stored. A declared file with no call removes that sample's
    earlier chrM SVs.
    """
    session = job.session
    family_context, sample_contexts = job.family_context, job.sample_contexts
    if read is None or not family_context.assembly_name:
        return None
    records, per_sample, sv_lines = read.records, read.per_sample, read.header_lines
    merged = _merge_sv_records_by_id(records)
    # Held from the read below until the commit that records the SV files (the import
    # holds it for its whole run), so no other SV write falls between read and rewrite.
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples={sample.sample_uuid: sample.sample_id for sample in sample_contexts.values()},
    )
    stored_rows = await fetch_family_structural_variant_rows(
        family_context.assembly_name,
        family_context.family_uuid,
        source=MITO_SV_SOURCE,
    )
    replaced_samples = set(per_sample)
    rows = _mito_sv_rows_after_import(
        stored_rows,
        merged,
        replaced_samples=replaced_samples,
        project_ids=list(family_context.project_ids),
    )
    try:
        # The rewrite deletes every sample's chrM SVs before it writes them back, and puts
        # the stored rows back when it fails after that delete: an update takes no
        # snapshot of the family.
        await rewrite_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            rows,
            source=MITO_SV_SOURCE,
            stored=stored_rows,
        )
    except StructuralVariantsNotRestored as exc:
        # The chrM SVs of the samples this dataset does not name may be missing too: the
        # dataset is flagged for them as well.
        raise DatasetLeftMissing(
            "The chrM structural variants could not be written, nor put back as they were: "
            "those of every sample may be partly written or missing",
            samples={call.sample for row in (*stored_rows, *rows) for call in row.record.calls},
        ) from exc
    await _update_sv_file_metadata(
        session,
        family_uuid=family_context.family_uuid,
        sample_contexts={sample_id: sample_contexts[sample_id] for sample_id in per_sample},
        source=MITO_SV_SOURCE,
        filename=", ".join(str(entry["filename"]) for entry in per_sample.values()),
    )
    from .annotation_manifest_service import merge_vcf_header_provenance
    from .vcf_header_provenance import extract_header_provenance

    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=extract_header_provenance(sv_lines, modality="sv").as_modules(),
        analysis=job.analysis,
        modality="sv",
    )
    return {"processed": len(merged), "source": MITO_SV_SOURCE, "samples": per_sample}
