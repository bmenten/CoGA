"""Upload of one sample's structural-variant VCF (``upload_structural_variant_file``)."""

from __future__ import annotations

import asyncio
import bisect
from dataclasses import replace
import io
import itertools
from typing import Any, Iterable, Literal, Sequence

from fastapi import HTTPException, UploadFile
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from .access_control import CurrentUser
from .upload_safety import decode_upload_text
from .assembly_lengths import refuse_another_assembly
from .clickhouse_variant_records import (
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from .clickhouse_variant_ids import build_structural_variant_id, event_discriminators
from .clickhouse_variant_rows import entry_project_ids
from .clickhouse_variant_storage import (
    StructuralVariantsNotRestored,
    fetch_family_structural_variant_rows,
    rewrite_family_structural_variants,
)
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .family_package_records import UNSPECIFIED_ANALYSIS
from .family_package_common import (
    VcfSampleColumnError,
    known_vcf_sample_ids,
    per_sample_vcf_column,
)
from .family_package_variants import record_sample_sv_file
from .family_package_marks import (
    FamilyWriteMark,
    end_family_write_mark,
    mark_family_upload,
    record_family_upload,
    structural_variant_upload_scope,
)
from .family_variant_write_lock import (
    STRUCTURAL_VARIANTS,
    lock_family_variant_writes,
)
from .reviewed_variant_changes import record_interrupted_overwrites
from .structural_variant_ingest import (
    ParsedStructuralVariant,
    SkippedRecords,
    StructuralVariantRecordFormat,
    iter_structural_variant_records,
    sv_event,
)
from .variant_upload_files import _first_present_int, _text_lines
from .vcf_content import contig_lengths
from .vcf_fields import parse_info as _parse_info
from .vcf_header_provenance import (
    extract_header_provenance,
    extract_info_description_provenance,
    merge_module_maps,
)

StructuralVariantFormat = Literal["auto", "manual", "sniffles", "spectre"]
# The ClickHouse ``source`` label each per-sample SV upload format is stored under. The
# upload's "already exists" check, its merge and its delete all match this label exactly,
# so one upload reads and rewrites only its own callset's rows and never the package
# imports' ("needlr", "hificnv") or another upload format's.
STRUCTURAL_VARIANT_SOURCE_LABELS: dict[str, str] = {
    "manual": "manual_upload",
    "sniffles": "sniffles",
    "spectre": "spectre",
}
# How a refusal names an uploaded SV VCF whose sample columns do not hold the sample, and
# what it asks of the admin (the TRGT upload's words).
_STRUCTURAL_VARIANT_VCF_LABELS: dict[str, str] = {
    "sniffles": "Sniffles VCF",
    "spectre": "Spectre VCF",
}
_SV_UPLOAD_COLUMN_REMEDY = "Upload this sample's own file."


def _detect_structural_variant_format(
    text: str,
    filename: str | None,
    format_hint: StructuralVariantFormat,
) -> StructuralVariantRecordFormat:
    if format_hint != "auto":
        # The router passes the query value through unchecked, and the label it maps to
        # scopes this upload's read and delete: accept the upload's own formats only.
        if format_hint not in STRUCTURAL_VARIANT_SOURCE_LABELS:
            raise HTTPException(
                status_code=400,
                detail="Unsupported structural-variant source_format; use auto, manual, sniffles or spectre",
            )
        return format_hint
    file_name = (filename or "").lower()
    if file_name.endswith(".tsv") or file_name.endswith(".txt"):
        return "manual"

    header_preview = "\n".join(line.lower() for line in itertools.islice(_text_lines(text), 20))
    if "spectre" in file_name or "##source=spectre" in header_preview:
        return "spectre"
    if "sniffles" in file_name or "##source=sniffles" in header_preview:
        return "sniffles"

    for line in _text_lines(text):
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 8:
            return "manual"
        pos = parts[1]
        info = _parse_info(parts[7])
        end_val = info.get("END", "")
        if ":" in pos or ":" in end_val:
            return "spectre"
        return "sniffles"
    raise HTTPException(status_code=400, detail="No valid structural variant records found")


async def _fetch_genes_for_chroms(
    session: AsyncSession,
    *,
    assembly_id: str | None,
    chroms: list[str],
) -> dict[str, list[tuple[int, int, str]]]:
    """Load (start, end, hgnc_symbol) for every gene on the given (normalized)
    chromosomes, grouped by chromosome, for in-memory interval overlap. One query
    replaces the previous per-structural-variant-record range query."""
    genes_by_chrom: dict[str, list[tuple[int, int, str]]] = {}
    if not assembly_id or not chroms:
        return genes_by_chrom
    stmt = text(
        """
        SELECT chr, start, "end", hgnc_symbol
        FROM genes
        WHERE assembly_id = CAST(:assembly_id AS uuid)
          AND chr IN :chroms
          AND hgnc_symbol IS NOT NULL
        """
    ).bindparams(bindparam("chroms", expanding=True))
    result = await session.execute(
        stmt,
        {"assembly_id": assembly_id, "chroms": chroms},
    )
    for chr_value, start, end, symbol in result.all():
        if not symbol:
            continue
        genes_by_chrom.setdefault(str(chr_value), []).append((int(start), int(end), str(symbol)))
    return genes_by_chrom


class _GeneIndex:
    """One chromosome's genes sorted by start, for the overlap lookup of a window without a
    scan of every gene. A gene overlaps ``[start, end)`` when it starts before ``end`` and
    ends after ``start``: bisect bounds the first by the sorted starts, and the longest gene
    bounds how far back one can start and still reach ``start``."""

    def __init__(self, genes: Iterable[tuple[int, int, str]]) -> None:
        self._genes = sorted(genes)
        self._starts = [gene[0] for gene in self._genes]
        self._longest = max((gene_end - gene_start for gene_start, gene_end, _ in self._genes), default=0)

    def symbols_overlapping(self, start: int, end: int) -> list[str]:
        low = bisect.bisect_right(self._starts, start - self._longest)
        high = bisect.bisect_left(self._starts, end)
        return sorted(
            {
                symbol
                for gene_start, gene_end, symbol in self._genes[low:high]
                if gene_start < end and gene_end > start
            }
        )


def _gene_symbols_for_window(
    genes_by_chrom: dict[str, list[tuple[int, int, str]]],
    *,
    chrom: str,
    start: int,
    end: int,
) -> list[str]:
    """Distinct, sorted gene symbols overlapping [start, end) on ``chrom`` —
    the in-memory equivalent of the range query ``start < window_end AND end > window_start``.
    A scan of every gene: the reference ``_GeneIndex.symbols_overlapping`` must agree with.
    """
    return sorted(
        {
            symbol
            for gene_start, gene_end, symbol in genes_by_chrom.get(chrom, ())
            if gene_start < end and gene_end > start
        }
    )


def _structural_record_call(
    sample_id: str,
    record: ParsedStructuralVariant,
) -> StructuralVariantCall:
    """The uploaded sample's call of ``record``, with its copy number (FORMAT/CN): without it
    a CNV would name no direction, count as a possible deletion in the second-hit badge and
    rank as a loss whatever it called."""
    return StructuralVariantCall(
        sample=sample_id,
        gt=str(record.gt or "./."),
        qual=record.qual,
        read_support=_first_present_int(record.info, "SUPPORT", "RE", "READS"),
        filter=None if record.filter in (None, "", ".") else str(record.filter),
        phase_set=record.phase_set,
        copy_number=record.copy_number,
    )


def _with_uploaded_calls(
    record: StructuralVariantRecord, uploaded: StructuralVariantRecord
) -> StructuralVariantRecord:
    """``record`` with the uploaded sample's calls added. Its own fields are kept, the
    filters and genes are joined, and the calls are sorted by sample."""
    return replace(
        record,
        filters=list(dict.fromkeys([*record.filters, *uploaded.filters])),
        gene_symbols=list(dict.fromkeys([*record.gene_symbols, *uploaded.gene_symbols])),
        calls=sorted([*record.calls, *uploaded.calls], key=lambda item: item.sample),
    )


def _rows_with_uploaded_calls(
    stored_rows: Sequence[StoredStructuralVariantRow],
    other_calls_by_row: Sequence[list[StructuralVariantCall]],
    uploaded: dict[str, StructuralVariantRecord],
    *,
    project_ids: Sequence[str],
) -> list[StoredStructuralVariantRow]:
    """The source's rows after a per-sample upload.

    Each stored row keeps its project and the other samples' calls as stored, and takes the
    uploaded calls for its SV; a row with no other call is replaced by the uploaded record,
    or dropped when the upload does not have that SV. An uploaded SV gets a row in each of
    the family's projects that has none, with the stored record's fields when another
    project holds it.
    """
    rows: list[StoredStructuralVariantRow] = []
    covered: set[tuple[str, str]] = set()
    templates: dict[str, StructuralVariantRecord] = {}
    for row, other_calls in zip(stored_rows, other_calls_by_row):
        variant_id = row.record.variant_id
        new = uploaded.get(variant_id)
        if other_calls:
            record = replace(row.record, calls=other_calls)
            templates.setdefault(variant_id, record)
            if new is not None:
                record = _with_uploaded_calls(record, new)
        elif new is not None:
            record = replace(new, variant_key=row.record.variant_key)
        else:
            continue
        if new is not None:
            covered.add((row.project_id, variant_id))
        rows.append(replace(row, record=record))
    for project_id in project_ids:
        for variant_id, new in uploaded.items():
            if (project_id, variant_id) in covered:
                continue
            template = templates.get(variant_id)
            record = new if template is None else _with_uploaded_calls(replace(template, calls=[]), new)
            rows.append(StoredStructuralVariantRow(project_id=project_id, record=record))
    return rows


def _structural_variant_upload_items(
    record_format: StructuralVariantRecordFormat,
    rows: Sequence[StoredStructuralVariantRow],
) -> list[tuple[str, dict[str, Any]]]:
    """What a structural-variant upload's rewrite may leave partly written or missing if it
    stops, or fails without putting the stored rows back: the caller's calls of each sample
    the rewritten rows hold, the upload's own sample among them, each as an upload of that
    sample's file from that caller records it (``structural_variant_upload_scope``)."""
    samples = {call.sample for row in rows for call in row.record.calls if call.sample}
    return [structural_variant_upload_scope(record_format, sample) for sample in sorted(samples)]


def _meta_lines(text_value: str) -> list[str]:
    """The ``##`` lines a VCF begins with; a manual TSV has none."""
    return list(itertools.takewhile(lambda line: line.startswith("##"), io.StringIO(text_value)))


def _structural_variant_header_provenance(text_value: str) -> dict[str, dict[str, Any]]:
    """The tool and database versions a structural-variant VCF's meta-header names: the
    caller (``##source=Sniffles2_2.2``, ``##source=Spectre``), ``##reference``, and the
    database releases in the ``##INFO`` descriptions, as the NeedlR package import reads
    them. A manual TSV has no meta-header and yields nothing."""
    header_lines = _meta_lines(text_value)
    return merge_module_maps(
        extract_header_provenance(header_lines, modality="sv").as_modules(),
        extract_info_description_provenance(header_lines),
    )


def _structural_variant_vcf_columns(text_value: str, *, label: str) -> list[str]:
    """The sample columns an uploaded SV VCF's ``#CHROM`` line names. The line must come
    once, before every record the reader reads (a line of ten fields or more), so that it
    describes them all. A file without it, with a record before it or with a second one is
    refused (400): whose calls the file holds cannot be checked."""
    columns: list[str] | None = None
    record_before_header = False
    for line in _text_lines(text_value):
        if line.startswith("#CHROM"):
            if columns is not None:
                raise HTTPException(status_code=400, detail=f"{label} has more than one #CHROM line")
            columns = line.strip().split("\t")[9:]
        elif columns is None and not line.startswith("#") and len(line.strip().split("\t")) >= 10:
            record_before_header = True
    if columns is None:
        raise HTTPException(status_code=400, detail=f"{label} has no #CHROM line")
    if record_before_header:
        raise HTTPException(status_code=400, detail=f"{label} has a record before its #CHROM line")
    return columns


async def _structural_variant_sample_column(
    session: AsyncSession,
    *,
    text_value: str,
    record_format: StructuralVariantRecordFormat,
    sample_context: SampleMetadataContext,
) -> int:
    """The ``#CHROM`` column of an uploaded Sniffles or Spectre VCF that holds the sample's
    calls, by the rule of the TRGT upload and a package's per-sample files
    (``per_sample_vcf_column``): the column named after the sample, at any position; a lone
    column that names no known sample. A file whose columns name other samples and none
    this one -- another member's, or a joint VCF without it -- or two columns for it, is
    refused (400). A manual TSV has no sample column: each row is the sample's call."""
    if record_format == "manual":
        return 0
    label = _STRUCTURAL_VARIANT_VCF_LABELS[record_format]
    columns = _structural_variant_vcf_columns(text_value, label=label)
    try:
        return per_sample_vcf_column(
            columns,
            target_sample_id=sample_context.sample_id,
            known_sample_ids=await known_vcf_sample_ids(
                session,
                family_uuid=sample_context.family_uuid,
                header_samples=columns,
            ),
            label=label,
            remedy=_SV_UPLOAD_COLUMN_REMEDY,
        )
    except VcfSampleColumnError as exc:
        raise HTTPException(status_code=400, detail=error_text(exc)) from exc


async def upload_structural_variant_file(
    session: AsyncSession,
    *,
    family_context: FamilyMetadataContext,
    sample_context: SampleMetadataContext,
    file: UploadFile,
    overwrite: bool,
    format_hint: StructuralVariantFormat,
    uploaded_by: CurrentUser | None = None,
) -> dict[str, Any]:
    """Store one sample's SV calls from one caller's file, replacing (with ``overwrite``)
    that sample's calls from that source only. A Sniffles or Spectre VCF is read from the
    sample's own column (``_structural_variant_sample_column``).

    ``uploaded_by`` is the user of a single-file upload: what it brought is recorded for the
    family, and with ``overwrite`` struck off a whole-family entry, in the transaction that
    commits its records (``record_family_upload``).

    The upload rewrites the source's rows of every sample: it deletes them, then writes
    them back with this sample's calls changed. A rewrite that fails after its delete puts
    the stored rows back (``rewrite_family_structural_variants``). A single-file
    upload also marks the family before it, for the source's calls of every sample the rows
    hold (``mark_family_upload``): a process that stops in the rewrite, or a rewrite that
    could not put the rows back, leaves the family marked, which gates its sign-out until
    each sample's calls have been uploaded again with ``overwrite``. The upload's commit
    removes the mark, and so does a failure that changed nothing of the family's SVs."""
    if not family_context.assembly_name:
        raise HTTPException(
            status_code=400,
            detail="Could not resolve a single assembly for this family",
        )

    text_value = await decode_upload_text(file, kind="Structural variant")
    resolved_format = _detect_structural_variant_format(text_value, file.filename, format_hint)
    source_label = STRUCTURAL_VARIANT_SOURCE_LABELS[resolved_format]
    refuse_another_assembly(
        contig_lengths(_meta_lines(text_value)), family_context.assembly_name, label="The structural variant VCF"
    )
    # The file's column for this sample, chosen before anything is read or written: a joint
    # VCF, or another member's file, must never be stored as this sample's calls.
    sample_column = await _structural_variant_sample_column(
        session,
        text_value=text_value,
        record_format=resolved_format,
        sample_context=sample_context,
    )
    # One write of the family's SVs at a time, from the read below until the commit at the
    # end: no other write's read, delete or insert falls in between. The sample must still
    # be stored, under the ID its calls are stored under, once it is this upload's turn.
    await lock_family_variant_writes(
        session,
        family_context.family_uuid,
        [STRUCTURAL_VARIANTS],
        samples={sample_context.sample_uuid: sample_context.sample_id},
    )
    sample_ids = {sample_context.sample_id}
    # This source's rows as stored, in every project and with every call: the conflict
    # check is about them, and they are exactly what the source-scoped rewrite below
    # deletes. Everything in them but this sample's calls is written back unchanged.
    stored_rows = await fetch_family_structural_variant_rows(
        family_context.assembly_name,
        family_context.family_uuid,
        source=source_label,
    )
    sample_has_existing = any(
        call.sample in sample_ids for row in stored_rows for call in row.record.calls
    )
    if sample_has_existing and not overwrite:
        raise HTTPException(
            status_code=409,
            detail="Structural variants already exist for this sample and source",
        )
    other_calls_by_row = [
        [call for call in row.record.calls if call.sample not in sample_ids] for row in stored_rows
    ]
    variants_with_other_calls = {
        row.record.variant_id for row, calls in zip(stored_rows, other_calls_by_row) if calls
    }

    uploaded: dict[str, StructuralVariantRecord] = {}
    # A deletion, duplication, inversion or CNV that states neither END nor SVLEN is left out
    # and counted: stored on its POS it would read as 0 bp, and a gene or panel search would
    # miss the genes it spans (the owner's decision, 2026-10-27).
    skipped = SkippedRecords()
    # In a worker thread: parsing a file of tens of thousands of records would hold the event
    # loop, and with it every other request.
    parsed_records = await asyncio.to_thread(
        lambda: list(
            iter_structural_variant_records(text_value, resolved_format, sample_column=sample_column, skipped=skipped)
        )
    )
    # Resolve overlapping gene symbols up front: one query for the genes on the
    # chromosomes this file touches, then in-memory interval overlap, instead of a
    # per-record range query against `genes`.
    genes_by_chrom = {
        chrom: _GeneIndex(genes)
        for chrom, genes in (
            await _fetch_genes_for_chroms(
                session,
                assembly_id=sample_context.assembly_id,
                chroms=sorted({normalize_chromosome(record.chrom) for record in parsed_records}),
            )
        ).items()
    }
    no_genes = _GeneIndex(())
    gene_symbol_cache: dict[tuple[str, int, int], list[str]] = {}

    processed = 0
    created = 0
    merged_count = 0

    def base_id(parsed: ParsedStructuralVariant, discriminator: str | None = None) -> str:
        return build_structural_variant_id(
            parsed.chrom,
            parsed.start,
            parsed.end,
            parsed.svtype,
            remote_chr=parsed.remote_chr,
            remote_start=parsed.remote_start,
            remote_end=parsed.remote_end,
            discriminator=discriminator,
        )

    # Two calls of one position, type and mate with other alleles or another length are two
    # SVs, as a package's NeedlR calls are (``event_discriminators``), not one with the first
    # one's length and both calls of the sample. The SV this source already
    # stores under the id keeps it, by its length, so another sample's file of it attaches
    # to it; an upload stores no alleles, so a call of that length is that SV.
    events = [
        (
            base_id(parsed),
            sv_event(ref=parsed.ref, alt=parsed.alt, sv_len=parsed.svlen, start=parsed.start, end=parsed.end),
        )
        for parsed in parsed_records
    ]
    discriminators = event_discriminators(
        events,
        plain_lengths={
            row.record.variant_id: abs(
                row.record.sv_len if row.record.sv_len is not None else row.record.end - row.record.start
            )
            for row in stored_rows
        },
    )
    for parsed, (parsed_base_id, event) in zip(parsed_records, events):
        processed += 1
        discriminator = discriminators[(parsed_base_id, event)]
        variant_id = parsed_base_id if discriminator is None else base_id(parsed, discriminator)
        call = _structural_record_call(sample_context.sample_id, parsed)
        window_key = (normalize_chromosome(parsed.chrom), int(parsed.start), int(parsed.end))
        gene_symbols = gene_symbol_cache.get(window_key)
        if gene_symbols is None:
            gene_symbols = genes_by_chrom.get(window_key[0], no_genes).symbols_overlapping(
                window_key[1], window_key[2]
            )
            gene_symbol_cache[window_key] = gene_symbols
        record = uploaded.get(variant_id)
        if record is None:
            uploaded[variant_id] = StructuralVariantRecord(
                variant_key=None,
                variant_id=variant_id,
                chr=normalize_chromosome(parsed.chrom),
                start=int(parsed.start),
                end=int(parsed.end),
                sv_type=str(parsed.svtype or ""),
                source=source_label,
                remote_chr=normalize_chromosome(parsed.remote_chr) if parsed.remote_chr else None,
                remote_start=parsed.remote_start,
                remote_end=parsed.remote_end,
                sv_len=parsed.svlen,
                filters=[] if parsed.filter in (None, "", ".") else [str(parsed.filter)],
                gene_symbols=gene_symbols,
                annotations=[{"info": parsed.info}] if parsed.info else [],
                calls=[call],
            )
            if variant_id in variants_with_other_calls:
                merged_count += 1
            else:
                created += 1
            continue
        # The same event again in the sample's file: one call of the sample, the later line's.
        updated_calls = [*(item for item in record.calls if item.sample != call.sample), call]
        uploaded[variant_id] = replace(
            record,
            filters=list(dict.fromkeys([*record.filters, *([] if parsed.filter in (None, "", ".") else [str(parsed.filter)])])),
            gene_symbols=list(dict.fromkeys([*record.gene_symbols, *gene_symbols])),
            calls=sorted(updated_calls, key=lambda item: item.sample),
        )
        merged_count += 1

    if processed == 0:
        detail = "No valid structural-variant records found"
        if skipped.without_extent:
            detail += (
                f": {skipped.without_extent} record(s) of a deletion, duplication, inversion or CNV "
                "state neither END nor SVLEN, so how far they reach is not known"
            )
        raise HTTPException(status_code=400, detail=detail)

    rows = _rows_with_uploaded_calls(
        stored_rows,
        other_calls_by_row,
        uploaded,
        project_ids=entry_project_ids(family_context.project_ids),
    )
    upload_mark: FamilyWriteMark | None = None
    if uploaded_by is not None:
        # Before the rewrite, which deletes every sample's calls of this caller before it
        # writes them back, committed whatever becomes of this transaction: a process that
        # stops in the rewrite leaves the family marked for each of them. Before
        # the record below too, which locks the family row this write needs. An upload that
        # cannot mark the family writes nothing.
        upload_mark = await mark_family_upload(
            family_uuid=family_context.family_uuid,
            items=_structural_variant_upload_items(resolved_format, rows),
        )
    try:
        if uploaded_by is not None:
            if overwrite:
                # The upload may end the mark of an import that stopped while putting the family back.
                await record_interrupted_overwrites(session, context=family_context, user=uploaded_by)
            # What the upload brings, recorded for the family before its rows are
            # rewritten, in the transaction that commits them: a rewrite that fails takes the
            # record with it, and a record that cannot be written stops the upload first.
            dataset, scope = structural_variant_upload_scope(resolved_format, sample_context.sample_id)
            await record_family_upload(
                session,
                family_uuid=family_context.family_uuid,
                dataset=dataset,
                scope=scope,
                overwrite=overwrite,
                mark=upload_mark,
            )
        await rewrite_family_structural_variants(
            family_context.assembly_name,
            family_context.family_uuid,
            rows,
            source=source_label,
            stored=stored_rows,
        )
    except StructuralVariantsNotRestored:
        # The stored rows could not be put back: the mark stays, naming each sample's calls.
        raise
    except Exception:
        if upload_mark is not None:
            # Nothing of the family's SVs changed: the upload failed before its rewrite, or
            # its rewrite put the stored rows back. (A failure after the rewrite keeps the
            # mark: the new calls are stored, but this transaction does not record them.)
            await end_family_write_mark(
                session,
                family_uuid=family_context.family_uuid,
                mark=upload_mark,
            )
        raise
    await record_sample_sv_file(
        session, sample_uuid=sample_context.sample_uuid, source=source_label, filename=file.filename or ""
    )
    # The caller and database versions the VCF header names go into the family's
    # annotation manifest, as for a small-variant upload (best-effort; never fails the
    # upload). It joins this transaction, so it commits with the upload's records.
    from .annotation_manifest_service import merge_vcf_header_provenance

    annotation_provenance = _structural_variant_header_provenance(text_value)
    await merge_vcf_header_provenance(
        session,
        family_uuid=family_context.family_uuid,
        assembly_id=family_context.assembly_id,
        modules=annotation_provenance,
        analysis=UNSPECIFIED_ANALYSIS,
        modality="sv",
    )
    await session.commit()
    return {
        "processed": processed,
        "created": created,
        "merged": merged_count,
        "skipped_without_extent": skipped.without_extent,
        "source_format": resolved_format,
        "annotation_provenance": annotation_provenance,
    }
