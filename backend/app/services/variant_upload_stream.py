"""Streaming VCF record parser for small-variant uploads (``variant_upload_service``)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Generator, Iterable, Literal, Protocol, Sequence

from fastapi import HTTPException, UploadFile

from ..core.coga_logging import scrub_log
from .annotation_table_parser import VepAnnotationLookup
from .assembly_lengths import refuse_another_assembly
from .clickhouse_column_bounds import UINT32, column_int
from .clickhouse_variant_ids import build_small_variant_id
from .clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from .clinvar_concordance import ClinvarConcordance
from .data_scope import normalize_chromosome
from .family_identifiers import visible
from .family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from .genotypes import genotype_notation_refusal, is_vcf_genotype
from .import_progress import bytes_read_on_disk, read_stats
from .variant_annotation_parser import extract_small_variant_annotations
from .variant_upload_files import (
    ResolvedSmallVariantFormat,
    SnvMetaHeader,
    _LoopStep,
    _iter_upload_text_lines,
    _parse_qual,
    _read_off_the_event_loop,
    all_filters_excluded,
    no_small_variant_records_detail,
    small_variant_call,
)
from .vcf_fields import parse_format, parse_info

SmallVariantRecordFilter = Callable[[str, int, int, Sequence[SmallVariantCall]], bool]
InsertBatchFn = Callable[[list[SmallVariantRecord], int | None], Awaitable[None]]


class StreamRecordObserver(Protocol):
    def start_pass(
        self,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        metadata_json: str,
    ) -> None: ...

    def add_sample(self, name: str) -> None: ...

    def observe(
        self,
        *,
        chrom: str,
        start: int,
        sample_names: list[str],
        calls: list[SmallVariantCall],
        calls_by_sample: dict[str, SmallVariantCall],
    ) -> None: ...


def sample_call_ids(samples: Iterable[SampleMetadataContext]) -> set[str]:
    """The IDs the stored calls of these samples name them by."""
    return {sample.sample_id for sample in samples if sample.sample_id}


@dataclass(frozen=True)
class SmallVariantUploadConfig:
    """Resolved immutable configuration for a single small-variant VCF upload."""

    resolved_format: ResolvedSmallVariantFormat
    annotation_version: str
    metadata_json: str
    alias_map: dict[str, str]
    excluded_filters: set[str]
    vep_annotations: VepAnnotationLookup | None
    overwrite: bool
    overwrite_scope: Literal["source", "samples"]
    record_filter: SmallVariantRecordFilter | None
    sample_column: str | None
    check_before_replacing: bool
    analysis: str
    bytes_total: int | None
    progress: Callable[[dict[str, Any]], Awaitable[None]] | None
    batch_size: int
    progress_interval: int


@dataclass
class SmallVariantFileRead:
    """What one read of a small-variant VCF found: its samples, meta-header, and counts."""

    sample_names: list[str] = field(default_factory=list)
    header: SnvMetaHeader = field(default_factory=SnvMetaHeader)
    replaced_call_ids: set[str] = field(default_factory=set)
    inserted: int = 0
    skipped_malformed: int = 0
    skipped_filtered: int = 0
    skipped_by_filter: int = 0


class VcfRecordStreamParser:
    """Streams a VCF upload line-by-line, parsing records and yielding async batch flushes."""

    def __init__(
        self,
        *,
        context: FamilyMetadataContext,
        sample_contexts: dict[str, SampleMetadataContext],
        file: UploadFile,
        config: SmallVariantUploadConfig,
        observer: StreamRecordObserver,
        concordance: ClinvarConcordance,
        stored_samples: set[str],
        insert_batch: InsertBatchFn,
    ) -> None:
        self._context = context
        self._sample_contexts = sample_contexts
        self._file = file
        self._config = config
        self._observer = observer
        self._concordance = concordance
        self._stored_samples = stored_samples
        self._insert_batch = insert_batch
        self._vep_pass_started = False

    def _parse_header_columns(
        self, line: str, read: SmallVariantFileRead
    ) -> tuple[int, int | None]:
        header_columns = line.strip().split("\t")[9:]
        header_column_count = len(header_columns)
        selected_column: int | None = None
        if self._config.sample_column is not None:
            if self._config.sample_column not in header_columns:
                raise HTTPException(
                    status_code=400,
                    detail=f"The VCF has no sample column '{visible(self._config.sample_column)}'",
                )
            selected_column = header_columns.index(self._config.sample_column)
            header_columns = [self._config.sample_column]
        read.sample_names = [self._config.alias_map.get(name, name) for name in header_columns]
        unique_names = list(dict.fromkeys(read.sample_names))
        for name in unique_names:
            if name not in self._sample_contexts:
                raise HTTPException(status_code=400, detail=f"Sample '{visible(name)}' not found in family")
            self._observer.add_sample(name)
        if self._config.overwrite_scope == "samples":
            read.replaced_call_ids = sample_call_ids(
                self._sample_contexts[name] for name in unique_names
            )
            if not self._config.overwrite and self._stored_samples & read.replaced_call_ids:
                raise HTTPException(
                    status_code=409,
                    detail="Small variants already exist for this file's samples in this callset",
                )
        return header_column_count, selected_column

    def _parse_record_line(
        self,
        *,
        line: str,
        line_number: int,
        header_column_count: int,
        selected_column: int | None,
        read: SmallVariantFileRead,
    ) -> SmallVariantRecord | None:
        fields = line.strip().split("\t")
        if len(fields) < 10:
            return None
        if self._config.overwrite_scope == "samples" and not read.sample_names:
            raise HTTPException(
                status_code=400, detail="The VCF has no #CHROM line naming its samples"
            )
        chrom, pos, _vid, ref, alt, qual, filt, info_field, fmt = fields[:9]
        if self._config.excluded_filters and all_filters_excluded(filt, self._config.excluded_filters):
            read.skipped_filtered += 1
            return None
        sample_fields = fields[9:]
        if read.sample_names and len(sample_fields) != header_column_count:
            read.skipped_malformed += 1
            return None
        if selected_column is not None:
            sample_fields = [sample_fields[selected_column]]
        chrom = normalize_chromosome(chrom)
        start = column_int(pos, UINT32)
        if start is None:
            read.skipped_malformed += 1
            return None
        end = start + len(ref) - 1

        calls: list[SmallVariantCall] = []
        calls_by_sample: dict[str, SmallVariantCall] = {}
        # A joint VCF read for one sample gives that sample's call the record's FILTER and QUAL, as
        # a file of its own does; its INFO describes every sample.
        single_sample = len(read.sample_names) == 1
        call_info = info_field if header_column_count == 1 else "."
        for sample_name, sample_field in zip(read.sample_names, sample_fields):
            fmt_vals = parse_format(fmt, sample_field)
            gt_val = fmt_vals.get("GT", "./.")
            if not is_vcf_genotype(gt_val):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"The VCF {scrub_log(self._file.filename or 'upload', max_len=120)}, line "
                        f"{line_number}: the genotype (GT) of {sample_name} "
                        f"{genotype_notation_refusal(gt_val)}"
                    ),
                )
            call = small_variant_call(
                sample_name, fmt_vals, filt=filt, info=call_info, qual=qual, single_sample=single_sample
            )
            calls.append(call)
            calls_by_sample[sample_name] = call

        if self._config.record_filter is not None and not self._config.record_filter(chrom, start, end, calls):
            read.skipped_by_filter += 1
            return None

        info = parse_info(info_field)
        variant_id = build_small_variant_id(chrom, start, ref, alt)
        vep = self._config.vep_annotations
        annotations = (
            vep.get(variant_id, chrom, start, ref, alt) if vep else None
        ) or extract_small_variant_annotations(info, read.header.annotation_state, ref=ref, alt=alt)
        self._observer.observe(
            chrom=chrom,
            start=start,
            sample_names=read.sample_names,
            calls=calls,
            calls_by_sample=calls_by_sample,
        )
        return SmallVariantRecord(
            variant_key=None,
            variant_id=variant_id,
            chr=chrom,
            start=start,
            end=end,
            ref=ref,
            alt=alt,
            source=self._config.resolved_format,
            rsid=info.get("RS") or info.get("dbSNP") or None,
            filters=[] if filt in {"", "."} else [filt],
            gene_symbols=[],
            annotations=annotations,
            calls=calls,
            qual=_parse_qual(qual),
        )

    def _stream(self, *, write: bool) -> Generator[_LoopStep, None, SmallVariantFileRead]:
        vep = self._config.vep_annotations
        if vep is not None:
            if self._vep_pass_started:
                vep.reset()
            self._vep_pass_started = True

        self._observer.start_pass(
            context=self._context,
            sample_contexts=self._sample_contexts,
            metadata_json=self._config.metadata_json,
        )
        read = SmallVariantFileRead()
        header_column_count = 0
        selected_column: int | None = None
        records_read = 0
        last_reported = 0
        variant_batch: list[SmallVariantRecord] = []
        samples_scope = self._config.overwrite_scope == "samples"

        async def report_read_progress() -> None:
            nonlocal last_reported
            last_reported = records_read
            if self._config.progress is None or not write:
                return
            await self._config.progress(
                {
                    "processed": records_read,
                    "inserted": read.inserted - len(variant_batch),
                    "annotation_rows": vep.row_count if vep else 0,
                    **read_stats(bytes_read_on_disk(self._file.file), self._config.bytes_total),
                }
            )

        async def flush_variant_batch() -> None:
            if not variant_batch:
                return
            if write:
                self._concordance.observe(variant_batch)
                staged_from = read.inserted - len(variant_batch) if samples_scope else None
                await self._insert_batch(variant_batch, staged_from)
            variant_batch.clear()

        for line_number, line in enumerate(_iter_upload_text_lines(self._file, kind="VCF"), start=1):
            if line.startswith("##"):
                read.header.observe(line)
            if line.startswith("#CHROM"):
                refuse_another_assembly(read.header.contig_lengths, self._context.assembly_name, label="The VCF")
                header_column_count, selected_column = self._parse_header_columns(line, read)
                continue
            if not line or line.startswith("#"):
                continue
            records_read += 1
            if (
                self._config.progress is not None
                and records_read - last_reported >= self._config.progress_interval
            ):
                yield report_read_progress
            record = self._parse_record_line(
                line=line,
                line_number=line_number,
                header_column_count=header_column_count,
                selected_column=selected_column,
                read=read,
            )
            if record is None:
                continue
            variant_batch.append(record)
            read.inserted += 1
            if len(variant_batch) >= self._config.batch_size:
                yield flush_variant_batch

        if read.inserted == 0:
            raise HTTPException(
                status_code=400,
                detail=no_small_variant_records_detail(
                    skipped_filtered=read.skipped_filtered,
                    skipped_by_filter=read.skipped_by_filter,
                    excluded_filters=self._config.excluded_filters,
                ),
            )
        if vep is not None:
            vep.finish()
        yield flush_variant_batch
        return read

    async def read_file(self, *, write: bool) -> SmallVariantFileRead:
        return await _read_off_the_event_loop(self._stream(write=write))
