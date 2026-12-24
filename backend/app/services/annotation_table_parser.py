"""Annotation tables uploaded beside a small-variant VCF: VEP TSV and mutserve.

Each is parsed into a :class:`VepAnnotationLookup`, a temporary SQLite index keyed by
variant id (and, for VEP, by its normalised Location + Allele), which the VCF loader
queries record by record. The upload plumbing that feeds these parsers their lines is in
``variant_upload_files``.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from typing import Any, Callable, Iterator

from fastapi import HTTPException

from .clickhouse_variant_ids import build_small_variant_id
from .data_scope import chromosome_sort_key, normalize_chromosome
from .family_package_common import _normalize_header_key
from .variant_annotation_parser import (
    ALT_ALLELE_KEY,
    CLINVAR_FILE_ALIASES,
    declared_gnomad_datasets,
    entry_alt_allele,
    file_in_description,
    normalize_small_variant_annotation_entry,
    vep_allele_forms,
)
from .vcf_fields import field_int
from .vcf_header_provenance import extract_vep_tab_provenance

logger = logging.getLogger(__name__)

_VEP_TEMPFILE_PREFIX = "coga-vep-"
_VEP_TEMPFILE_SUFFIX = ".sqlite3"
# Sliding window around the current VCF position for coordinate-sorted streaming VEP joins.
# Covers VEP indel left-alignment/trimming shifts without buffering whole chromosomes.
_STREAMING_LOOKBACK_BASES = 2_000
_STREAMING_LOOKAHEAD_BASES = 2_000

# A multi-allelic record's table rows are stored by the name VEP gives the record (its
# alleles after VEP's trimming, ``_vep_record_name``) with each row's own allele, which the
# lookup ties to the VCF's ALT: neither its variant id (``G,T``, VEP writes ``G/T``) nor a
# single allele's position matches a row.
_ROW_ALLELE = "_vep_allele"
_ROW_ALLELE_NUM = "_vep_allele_num"


def _vep_record_name(chrom: str, pos: int, ref: str, alts: list[str]) -> str:
    """A multi-allelic VCF record as VEP names it in a table's Uploaded_variation, chromosome
    normalised: ``{chrom}:{start}:{REF}/{ALT}/{ALT}``, after VEP trims an indel's shared first
    base (``vep_allele_forms``), which moves the start one base on."""
    forms = vep_allele_forms(ref, alts)
    if forms != list(alts):
        pos, ref = pos + 1, ref[1:] or "-"
    return f"{chrom}:{pos}:{ref}/{'/'.join(forms)}"


@dataclass(slots=True)
class VepAnnotationLookup:
    row_count: int
    conn: sqlite3.Connection | None = None
    temp_path: str | None = None
    # Rows not yet written: the load is batched, and the key index is built after it.
    pending_annotations: list[tuple[int, str]] = field(default_factory=list)
    pending_keys: list[tuple[str, str, int]] = field(default_factory=list)
    annotation_count: int = 0
    # Annotation/DB versions parsed from the VEP TSV's ``## … version …`` header
    # (where VEP/gnomAD/ClinVar/… releases live for TSV-annotated families).
    provenance_modules: dict[str, Any] | None = None

    def _annotations_for_key(self, key_type: str, key_value: str) -> list[str]:
        """The stored annotation JSON of a key, one per row, in the order the rows were read."""
        assert self.conn is not None
        return [
            row[0]
            for row in self.conn.execute(
                "SELECT a.json FROM keys k JOIN annotations a ON a.id = k.annotation_id"
                " WHERE k.key_type = ? AND k.key_value = ? ORDER BY k.annotation_id",
                (key_type, key_value),
            )
        ]

    def get(
        self, variant_id: str, chrom: str, start: int, ref: str, alt: str
    ) -> list[dict[str, Any]] | None:
        if self.conn is None:
            return None
        if "," in alt:
            return self._multi_allelic(chrom, start, ref, alt.split(","))
        rows = self._annotations_for_key("variant_id", variant_id)
        if rows:
            return [json.loads(row) for row in rows]
        # VEP left-aligns/trims indels, so its reported coordinate (and the
        # Uploaded_variation behind ``variant_id``) is shifted relative to the VCF
        # POS. Fall back to VEP's normalized Location + Allele representation, which
        # we can reconstruct from the VCF allele without a reference genome.
        locus_key = _vep_location_allele_key(chrom, start, ref, alt)
        if locus_key is None:
            return None
        rows = self._annotations_for_key("locus_allele", locus_key)
        return [json.loads(row) for row in rows] or None

    def _multi_allelic(
        self, chrom: str, start: int, ref: str, alts: list[str]
    ) -> list[dict[str, Any]] | None:
        """A multi-allelic record's rows, each naming the ALT it is of (``alt_allele``)."""
        rows = [json.loads(row) for row in self._annotations_for_key("record_name", _vep_record_name(chrom, start, ref, alts))]
        return _attach_multi_allelic_alts(rows, ref, alts)

    def reset(self) -> None:
        return None

    def finish(self) -> None:
        return None

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None
        if self.temp_path:
            try:
                os.unlink(self.temp_path)
            except FileNotFoundError:
                pass
            self.temp_path = None


def _attach_multi_allelic_alts(
    annotations_in: list[dict[str, Any]], ref: str, alts: list[str]
) -> list[dict[str, Any]] | None:
    annotations: list[dict[str, Any]] = []
    for raw in annotations_in:
        annotation = dict(raw)
        entry = {
            "Allele": annotation.pop(_ROW_ALLELE, None),
            "ALLELE_NUM": annotation.pop(_ROW_ALLELE_NUM, None),
        }
        allele = entry_alt_allele(entry, ref, alts)
        if allele is not None:
            annotation[ALT_ALLELE_KEY] = allele
        annotations.append(annotation)
    return annotations or None


def cleanup_stale_vep_tempfiles(
    tmp_dir: Path | None = None,
    *,
    max_age_seconds: float = 0.0,
) -> int:
    """Remove leftover ``coga-vep-*.sqlite3`` files from crashed processes.

    Called at API and import-worker startup (with ``max_age_seconds=0`` when no upload is
    running yet) so orphaned SQLite fallback files never accumulate on Cloud Run's tmpfs.
    """
    directory = Path(tmp_dir) if tmp_dir is not None else Path(tempfile.gettempdir())
    if not directory.is_dir():
        return 0
    now = time.time()
    removed = 0
    for entry in directory.iterdir():
        name = entry.name
        if not (name.startswith(_VEP_TEMPFILE_PREFIX) and name.endswith(_VEP_TEMPFILE_SUFFIX)):
            continue
        try:
            if max_age_seconds > 0 and (now - entry.stat().st_mtime) < max_age_seconds:
                continue
            entry.unlink()
            removed += 1
        except OSError:
            continue
    if removed:
        logger.info("Removed %d stale VEP annotation temporary file(s)", removed)
    return removed


def _parse_vep_uploaded_variation(value: str) -> tuple[str, int, str | None, str | None] | None:
    parts = value.strip().split("_", 2)
    if len(parts) < 2:
        return None
    chrom = normalize_chromosome(parts[0])
    try:
        start = int(parts[1])
    except ValueError:
        return None
    ref: str | None = None
    alt: str | None = None
    if len(parts) == 3 and "/" in parts[2]:
        ref_value, alt_value = parts[2].split("/", 1)
        ref = ref_value or None
        alt = alt_value or None
    return chrom, start, ref, alt


def _parse_vep_location(value: str) -> tuple[str, int] | None:
    if not value or ":" not in value:
        return None
    chrom_value, position_value = value.split(":", 1)
    start_text = position_value.split("-", 1)[0].replace(",", "")
    try:
        return normalize_chromosome(chrom_value), int(start_text)
    except ValueError:
        return None


def _vep_location_allele_key(chrom: str, pos: int, ref: str, alt: str) -> str | None:
    """Reproduce VEP's ``{chrom}:{location}:{allele}`` for a VCF allele.

    VEP normalizes (left-aligns and trims the shared anchor base) before
    reporting a variant, so for indels its Location/Allele — and the
    Uploaded_variation it derives — sit at a different coordinate than the VCF
    POS. A VCF insertion ``A>AT`` is reported with Allele ``T`` and a deletion
    ``AC>A`` with Allele ``-`` at the shifted position. Reconstructing the same
    key here (no reference genome required) lets the annotation join find indels
    that the exact ``variant_id`` match misses.
    """
    if not ref or not alt:
        return None
    # Trim any shared suffix, keeping at least one base on each side.
    while len(ref) > 1 and len(alt) > 1 and ref[-1] == alt[-1]:
        ref, alt = ref[:-1], alt[:-1]
    prefix = 0
    while prefix < len(ref) and prefix < len(alt) and ref[prefix] == alt[prefix]:
        prefix += 1
    ref_rem, alt_rem = ref[prefix:], alt[prefix:]
    if not ref_rem and alt_rem:
        # Insertion: bases inserted just after the last shared base.
        return f"{chrom}:{pos + prefix - 1}:{alt_rem}"
    if ref_rem and not alt_rem:
        # Deletion: VEP marks the deleted span with a dash allele.
        return f"{chrom}:{pos + prefix}:-"
    if alt_rem:
        # SNV / MNV / substitution.
        return f"{chrom}:{pos + prefix}:{alt_rem}"
    return None


def _sqlite_annotation_lookup() -> VepAnnotationLookup:
    temp_file = tempfile.NamedTemporaryFile(
        prefix=_VEP_TEMPFILE_PREFIX, suffix=_VEP_TEMPFILE_SUFFIX, delete=False
    )
    temp_file.close()
    conn = sqlite3.connect(temp_file.name, check_same_thread=False)
    # A throwaway file, removed with the lookup: no journal, no sync.
    conn.execute("PRAGMA journal_mode = OFF")
    conn.execute("PRAGMA synchronous = OFF")
    conn.execute("CREATE TABLE annotations (id INTEGER PRIMARY KEY, json TEXT NOT NULL)")
    conn.execute("CREATE TABLE keys (key_type TEXT NOT NULL, key_value TEXT NOT NULL, annotation_id INTEGER NOT NULL)")
    return VepAnnotationLookup(
        row_count=0,
        conn=conn,
        temp_path=temp_file.name,
    )


def _indexed_lookup(
    index_lines: Callable[[VepAnnotationLookup, Any], None], lines: Any
) -> VepAnnotationLookup:
    """A new lookup filled from ``lines`` by ``index_lines``. A parse that fails closes it:
    its SQLite file is in the temporary directory, which on Cloud Run is memory."""
    lookup = _sqlite_annotation_lookup()
    try:
        index_lines(lookup, lines)
    except BaseException:
        lookup.close()
        raise
    return lookup


_LOAD_BATCH_ROWS = 50_000


def _flush_vep_batches(lookup: VepAnnotationLookup) -> None:
    if lookup.conn is None:
        return
    lookup.conn.executemany("INSERT INTO annotations (id, json) VALUES (?, ?)", lookup.pending_annotations)
    lookup.conn.executemany(
        "INSERT INTO keys (key_type, key_value, annotation_id) VALUES (?, ?, ?)", lookup.pending_keys
    )
    lookup.pending_annotations.clear()
    lookup.pending_keys.clear()


def _store_vep_annotation(
    lookup: VepAnnotationLookup,
    *,
    keys: list[tuple[str, str]],
    annotation: dict[str, Any],
) -> None:
    """Store ``annotation`` once, reachable under every ``(key_type, key_value)`` of ``keys``."""
    if lookup.conn is None or not keys:
        return
    lookup.annotation_count += 1
    annotation_id = lookup.annotation_count
    lookup.pending_annotations.append((annotation_id, json.dumps(annotation)))
    lookup.pending_keys.extend((key_type, key_value, annotation_id) for key_type, key_value in keys)
    if len(lookup.pending_annotations) >= _LOAD_BATCH_ROWS:
        _flush_vep_batches(lookup)


def _finish_vep_load(lookup: VepAnnotationLookup) -> None:
    """Write the last rows, then index the keys (after the load, not row by row)."""
    if lookup.conn is None:
        return
    _flush_vep_batches(lookup)
    lookup.conn.execute("CREATE INDEX idx_keys ON keys (key_type, key_value, annotation_id)")
    lookup.conn.commit()


def _vep_extra_fields(value: str) -> dict[str, str]:
    """The fields VEP's default output writes in its ``Extra`` column, as ``KEY=VALUE``
    pairs joined by ``;`` (``IMPACT=MODERATE;SYMBOL=GENE1;SIFT=deleterious(0.01)``), which
    ``--tab`` output writes as columns of their own. A key without a value is a flag."""
    fields: dict[str, str] = {}
    for item in value.split(";"):
        key, sep, field_value = item.partition("=")
        key = key.strip()
        if key and key != "-":
            fields[key] = field_value.strip() if sep else "1"
    return fields


def _parse_vep_tsv_annotation_lines(lines: Any) -> VepAnnotationLookup:
    return _indexed_lookup(_index_vep_tsv_lines, lines)


# A VEP table's description of a column or an Extra key, in its ``## Column descriptions`` or
# ``## Extra column keys`` block: ``## ClinVar_CLNSIG : … CLNSIG field from [PATH]/clinvar_….vcf.gz``.
_VEP_TAB_FIELD_DESCRIPTION = re.compile(r"^##\s*(\S+)\s*:\s*(.*)$")


@dataclass(slots=True)
class _VepHeaderState:
    header: list[str] | None = None
    provenance_header: list[str] = field(default_factory=list)
    clinvar_file_annotated: bool = False
    clinvar_file_name: str | None = None
    described_files: dict[str, str] = field(default_factory=dict)
    described_fields: set[str] = field(default_factory=set)
    gnomad_annotated: tuple[str, ...] = ()

    def observe_header_line(self, line: str) -> bool:
        """Consume a ``##`` or ``#`` header line; returns True if consumed."""
        if line.startswith("##"):
            if len(self.provenance_header) < 80:
                self.provenance_header.append(line)
            described = _VEP_TAB_FIELD_DESCRIPTION.match(line)
            if described:
                self.described_fields.add(described.group(1))
                described_file = file_in_description(described.group(2))
                if described_file:
                    self.described_files.setdefault(described.group(1), described_file)
            if described and described.group(1) in CLINVAR_FILE_ALIASES:
                self.clinvar_file_annotated = True
                self.clinvar_file_name = self.clinvar_file_name or self.described_files.get(described.group(1))
            return True
        if line.startswith("#"):
            self.header = line.lstrip("#").split("\t")
            self.clinvar_file_annotated = self.clinvar_file_annotated or not set(self.header).isdisjoint(
                CLINVAR_FILE_ALIASES
            )
            self.gnomad_annotated = declared_gnomad_datasets(
                self.described_fields.union(self.header), self.described_files
            )
            return True
        return False

    def provenance_modules(self) -> dict[str, Any] | None:
        return (
            extract_vep_tab_provenance(
                self.provenance_header,
                clinvar_file_annotated=self.clinvar_file_annotated,
                clinvar_file_name=self.clinvar_file_name,
            )
            or None
        )


def vep_table_fields(lines: Iterable[str]) -> frozenset[str]:
    """The annotation fields a VEP table's rows hold, by its header (its first ``lines``): its
    columns, and the fields its ``##`` lines describe, which VEP's default output writes in its
    Extra column."""
    state = _VepHeaderState()
    for line in lines:
        if not state.observe_header_line(line.rstrip("\r\n")):
            break
    return frozenset(state.described_fields).union(state.header or ())


@dataclass(slots=True)
class _ParsedVepRow:
    chrom: str
    pos: int
    entries: list[tuple[list[tuple[str, str]], dict[str, Any]]]


def _parse_vep_data_line(line: str, state: _VepHeaderState) -> _ParsedVepRow | None:
    if state.header is None:
        return None
    values = line.split("\t")
    row = {key: value for key, value in zip(state.header, values)}
    # VEP's default output (not ``--tab``) writes SYMBOL, IMPACT, CANONICAL, MANE, HGVS,
    # SIFT, PolyPhen, CLIN_SIG and the frequencies in its Extra column: read as the
    # columns ``--tab`` writes, a column of the row's own winning.
    for key, value in _vep_extra_fields(row.pop("Extra", "")).items():
        row.setdefault(key, value)
    annotation = normalize_small_variant_annotation_entry(
        row,
        clinvar_file_annotated=state.clinvar_file_annotated,
        gnomad_annotated=state.gnomad_annotated,
    )
    if not annotation:
        return None

    uploaded = _parse_vep_uploaded_variation(row.get("Uploaded_variation", ""))
    allele = row.get("Allele") or None
    location = _parse_vep_location(row.get("Location", ""))

    entries: list[tuple[list[tuple[str, str]], dict[str, Any]]] = []
    keys: list[tuple[str, str]] = []
    row_chrom = ""
    row_pos = 0
    if uploaded is not None:
        chrom, start, ref, alt = uploaded
        row_chrom, row_pos = chrom, start
        if ref and alt and "/" in alt:
            # A multi-allelic record (``A/G/T``): stored by VEP's name for it, with the
            # row's allele (``VepAnnotationLookup._multi_allelic``).
            entries.append(
                (
                    [("record_name", f"{chrom}:{start}:{ref}/{alt}")],
                    {
                        **annotation,
                        _ROW_ALLELE: row.get("Allele"),
                        _ROW_ALLELE_NUM: row.get("ALLELE_NUM"),
                    },
                )
            )
        elif ref and alt:
            keys.append(("variant_id", build_small_variant_id(chrom, start, ref, alt)))

    # Index by VEP's normalized Location + Allele. VEP shifts/trims indels, so
    # the Uploaded_variation position differs from the VCF POS; keying on the
    # Location column (not the Uploaded_variation position) is what lets the
    # join recover indels — see _vep_location_allele_key for the lookup side.
    if location is not None and allele:
        loc_chrom, loc_start = location
        if not row_chrom:
            row_chrom, row_pos = loc_chrom, loc_start
        else:
            row_pos = min(row_pos, loc_start)
        keys.append(("locus_allele", f"{loc_chrom}:{loc_start}:{allele}"))
    elif uploaded is not None:
        # No usable Location column: fall back to the Uploaded_variation
        # position (correct for SNVs, the best available for indels).
        chrom, start, ref, alt = uploaded
        fallback_allele = allele or alt
        if fallback_allele:
            keys.append(("locus_allele", f"{chrom}:{start}:{fallback_allele}"))
    if keys:
        entries.append((keys, annotation))
    return _ParsedVepRow(chrom=row_chrom, pos=row_pos, entries=entries)


def _index_vep_tsv_lines(lookup: VepAnnotationLookup, lines: Any) -> None:
    state = _VepHeaderState()
    row_count = 0

    for raw_line in lines:
        line = raw_line.rstrip("\n\r")
        if not line:
            continue
        if state.observe_header_line(line):
            continue
        parsed = _parse_vep_data_line(line, state)
        if parsed is None:
            continue
        row_count += 1
        for keys, annotation in parsed.entries:
            _store_vep_annotation(lookup, keys=keys, annotation=annotation)

    if state.header is None:
        raise HTTPException(status_code=400, detail="VEP TSV annotation file is missing a header row")
    lookup.row_count = row_count
    lookup.provenance_modules = state.provenance_modules()
    _finish_vep_load(lookup)


class StreamingVepAnnotationLookup(VepAnnotationLookup):
    """Coordinate-sorted streaming join for VEP TSV annotations (O(1) RAM, zero tmpfs disk).

    Streams the VEP table in lockstep with a coordinate-sorted VCF using a narrow sliding
    window around the current genomic position (covering VEP indel shifts). If either the
    VCF or VEP stream violates coordinate order, transparently falls back to the SQLite index
    so unsorted small uploads remain exact.
    """

    def __init__(self, open_lines: Callable[[], Iterator[str]]) -> None:
        super().__init__(row_count=0)
        self._open_lines = open_lines
        self._state = _VepHeaderState()
        self._iter: Iterator[str] | None = None
        self._peek: _ParsedVepRow | None = None
        self._exhausted = False
        self._current_chrom: str | None = None
        self._last_vep_pos: int = -1
        self._evicted_before: int = -1
        self._finished_contigs: set[str] = set()
        self._window_rows: deque[tuple[int, list[tuple[str, str]], dict[str, Any]]] = deque()
        self._window_index: dict[tuple[str, str], list[dict[str, Any]]] = {}
        self._fallback: VepAnnotationLookup | None = None
        self._open_and_read_header()

    def _open_and_read_header(self) -> None:
        self._close_iter()
        self._state = _VepHeaderState()
        self._peek = None
        self._exhausted = False
        self._current_chrom = None
        self._last_vep_pos = -1
        self._evicted_before = -1
        self._finished_contigs.clear()
        self._window_rows.clear()
        self._window_index.clear()
        self.row_count = 0

        iterator = iter(self._open_lines())
        self._iter = iterator
        try:
            for raw_line in iterator:
                line = raw_line.rstrip("\n\r")
                if not line:
                    continue
                if self._state.observe_header_line(line):
                    if self._state.header is not None:
                        break
                    continue
                break
            if self._state.header is None:
                raise HTTPException(status_code=400, detail="VEP TSV annotation file is missing a header row")
            self.provenance_modules = self._state.provenance_modules()
            self._peek = self._next_parsed_row()
        except BaseException:
            self._close_iter()
            raise

    def _close_iter(self) -> None:
        iterator = self._iter
        self._iter = None
        close = getattr(iterator, "close", None)
        if callable(close):
            close()

    def _next_parsed_row(self) -> _ParsedVepRow | None:
        if self._exhausted or self._iter is None:
            return None
        for raw_line in self._iter:
            line = raw_line.rstrip("\n\r")
            if not line:
                continue
            if line.startswith("#"):
                continue
            parsed = _parse_vep_data_line(line, self._state)
            if parsed is not None:
                return parsed
        self._exhausted = True
        self._close_iter()
        return None

    def _clear_window(self) -> None:
        self._window_rows.clear()
        self._window_index.clear()
        self._evicted_before = -1
        self._last_vep_pos = -1

    def _insert_row_into_window(self, row: _ParsedVepRow) -> None:
        self.row_count += 1
        for keys, annotation in row.entries:
            self._window_rows.append((row.pos, keys, annotation))
            for key in keys:
                self._window_index.setdefault(key, []).append(annotation)

    def _evict_before(self, cutoff: int) -> None:
        while self._window_rows and self._window_rows[0][0] < cutoff:
            pos, keys, annotation = self._window_rows.popleft()
            self._evicted_before = max(self._evicted_before, pos + 1)
            for key in keys:
                bucket = self._window_index.get(key)
                if not bucket:
                    continue
                if bucket[0] is annotation:
                    bucket.pop(0)
                else:
                    try:
                        bucket.remove(annotation)
                    except ValueError:
                        pass
                if not bucket:
                    self._window_index.pop(key, None)

    def _switch_to_fallback(self) -> VepAnnotationLookup:
        self._close_iter()
        self._clear_window()
        fallback = _parse_vep_tsv_annotation_lines(self._open_lines())
        self._fallback = fallback
        self.row_count = fallback.row_count
        self.provenance_modules = fallback.provenance_modules
        return fallback

    def _advance_to_contig(self, q_chrom: str) -> bool:
        """Align the stream to ``q_chrom``. Returns False when the query is out of order."""
        if q_chrom == self._current_chrom:
            return True
        if q_chrom in self._finished_contigs:
            return False
        if self._current_chrom is not None:
            # Drain any trailing rows of the previous contig before moving on.
            while self._peek is not None and self._peek.chrom == self._current_chrom:
                self.row_count += 1
                self._peek = self._next_parsed_row()
            self._finished_contigs.add(self._current_chrom)
            self._clear_window()
            self._current_chrom = None

        q_sort = chromosome_sort_key(q_chrom)
        while self._peek is not None and self._peek.chrom != q_chrom:
            p_chrom = self._peek.chrom
            if p_chrom in self._finished_contigs:
                return False
            if chromosome_sort_key(p_chrom) > q_sort:
                # VEP is already past q_chrom: no rows for q_chrom without consuming _peek.
                return True
            # VEP has an earlier contig not queried by the VCF: skip it.
            while self._peek is not None and self._peek.chrom == p_chrom:
                self.row_count += 1
                self._peek = self._next_parsed_row()
            self._finished_contigs.add(p_chrom)

        if self._peek is not None and self._peek.chrom == q_chrom:
            self._current_chrom = q_chrom
        return True

    def get(
        self, variant_id: str, chrom: str, start: int, ref: str, alt: str
    ) -> list[dict[str, Any]] | None:
        if self._fallback is not None:
            return self._fallback.get(variant_id, chrom, start, ref, alt)
        q_chrom = normalize_chromosome(chrom)
        if not self._advance_to_contig(q_chrom):
            return self._switch_to_fallback().get(variant_id, chrom, start, ref, alt)
        if self._current_chrom != q_chrom:
            return None
        if start < self._evicted_before:
            return self._switch_to_fallback().get(variant_id, chrom, start, ref, alt)

        while (
            self._peek is not None
            and self._peek.chrom == q_chrom
            and self._peek.pos <= start + _STREAMING_LOOKAHEAD_BASES
        ):
            if self._last_vep_pos >= 0 and self._peek.pos < self._last_vep_pos - _STREAMING_LOOKBACK_BASES:
                return self._switch_to_fallback().get(variant_id, chrom, start, ref, alt)
            self._last_vep_pos = max(self._last_vep_pos, self._peek.pos)
            self._insert_row_into_window(self._peek)
            self._peek = self._next_parsed_row()

        self._evict_before(start - _STREAMING_LOOKBACK_BASES)

        if "," in alt:
            matched = self._window_index.get(("record_name", _vep_record_name(q_chrom, start, ref, alt.split(","))))
            return _attach_multi_allelic_alts(matched, ref, alt.split(",")) if matched else None
        matched = self._window_index.get(("variant_id", variant_id))
        if matched:
            return [dict(item) for item in matched]
        locus_key = _vep_location_allele_key(q_chrom, start, ref, alt)
        if locus_key is None:
            return None
        matched = self._window_index.get(("locus_allele", locus_key))
        return [dict(item) for item in matched] if matched else None

    def reset(self) -> None:
        if self._fallback is not None:
            return
        self._open_and_read_header()

    def finish(self) -> None:
        """Consume any remaining trailing lines so corruption/row_count are still observed."""
        if self._fallback is not None:
            return
        while self._peek is not None:
            self.row_count += 1
            self._peek = self._next_parsed_row()
        self._close_iter()

    def close(self) -> None:
        self._close_iter()
        self._clear_window()
        if self._fallback is not None:
            self._fallback.close()
            self._fallback = None
        super().close()


def open_streaming_vep_tsv_lookup(open_lines: Callable[[], Iterator[str]]) -> StreamingVepAnnotationLookup:
    """Open a streaming coordinate-sorted VEP TSV lookup with automatic SQLite fallback."""
    return StreamingVepAnnotationLookup(open_lines)


# mutserve's mtDNA annotation columns, mapped onto the annotation keys the mtDNA
# workspace reads. Everything not listed here is still carried through verbatim (the
# annotation is stored as JSON), so haplogroup/selection/NuMT context is not lost.
# Keys are matched after _normalize_header_key, which drops separators and case.
_MUTSERVE_ANNOTATION_FIELDS = {
    _normalize_header_key(column): key
    for column, key in {
        "VariantLevel": "variant_level",
        "Coverage": "coverage",
        "MeanBaseQuality": "mean_base_quality",
        "Mutation": "mutation",
        "Substitution": "substitution",
        "Maplocus": "gene",
        "Category": "category",
        "Phylotree17_haplogroups": "haplogroup",
        "Phylotree17_clades": "haplogroup_clades",
        "HaploGrep2_weight": "haplogroup_weight",
        "AminoAcid": "amino_acid",
        "NewAminoAcid": "new_amino_acid",
        "AminoAcid_pos_protein": "amino_acid_position",
        "MutPred_Score": "mutpred_score",
        "mtDNA_Selection_Score": "mtdna_selection_score",
        "OXPHOS_complex": "oxphos_complex",
        "Helix_vaf_hom": "helix_af",
        "Helix_vaf_het": "helix_af_het",
        "Helix_count_hom": "helix_count_hom",
        "Helix_count_het": "helix_count_het",
        "NuMTs_dayama": "numts",
        "LowComplexityRegion": "low_complexity_region",
    }.items()
}


# The mutserve TSV's ID column holds the caller's internal sample label (literally
# "sample"), never a variant identifier. It must never be read as an rsid.
_MUTSERVE_IGNORED_COLUMNS = frozenset({"id", "filter"})


# mtDNA-Server's annotation (the PGT pipeline's mito/variants.annotated.txt) writes in its
# Phylotree17_haplogroups and Phylotree17_clades columns how many PhyloTree 17 haplogroups and
# clades carry the variant (4247 at 73G, in some tables 4247.0), not their names. A number there
# (``field_int``) is kept as that count, written whole, never read as a haplogroup: it would
# become the sample's "haplogroup".
_MUTSERVE_COUNT_FIELDS = {"haplogroup": "haplogroup_count", "haplogroup_clades": "haplogroup_clade_count"}


def _mutserve_annotation_row(row: dict[str, str]) -> dict[str, Any]:
    annotation: dict[str, Any] = {}
    for column, raw_value in row.items():
        key = _normalize_header_key(column)
        if key in _MUTSERVE_IGNORED_COLUMNS:
            continue
        value = (raw_value or "").strip()
        if value in {"", "."}:
            continue
        field = _MUTSERVE_ANNOTATION_FIELDS.get(key, key)
        count = field_int(value) if field in _MUTSERVE_COUNT_FIELDS else None
        if count is not None:
            field, value = _MUTSERVE_COUNT_FIELDS[field], str(count)
        annotation[field] = value
    return annotation


def parse_mutserve_annotation_lines(lines: Any) -> VepAnnotationLookup:
    """Index a mutserve mtDNA annotation TSV by ``chrM`` variant id.

    This is a sibling of the VEP-TSV parser rather than a reuse of it: mutserve writes
    a bare (un-``#``-prefixed) header, has no ``Uploaded_variation``/``Location``
    columns to key on, and its ``ID`` column holds the caller's sample label, which the
    VEP parser's ``rsid`` alias list would otherwise store as every variant's rsid. The
    join key here is built from ``Pos``/``Ref``/``Variant`` against the chrM contig.
    """
    return _indexed_lookup(_index_mutserve_lines, lines)


def _index_mutserve_lines(lookup: VepAnnotationLookup, lines: Any) -> None:
    header: list[str] | None = None
    row_count = 0
    for raw_line in lines:
        line = raw_line.rstrip("\n\r")
        if not line or line.startswith("##"):
            continue
        values = line.split("\t")
        if header is None:
            header = [value.lstrip("#").strip() for value in values]
            continue
        row = {key: value for key, value in zip(header, values)}
        normalized = {_normalize_header_key(key): value for key, value in row.items()}
        position = field_int(normalized.get("pos"))
        ref = (normalized.get("ref") or "").strip()
        alt = (normalized.get("variant") or normalized.get("alt") or "").strip()
        if position is None or not ref or not alt:
            continue
        annotation = _mutserve_annotation_row(row)
        if not annotation:
            continue
        row_count += 1
        _store_vep_annotation(
            lookup,
            keys=[("variant_id", build_small_variant_id("M", position, ref, alt))],
            annotation=annotation,
        )
    lookup.row_count = row_count
    _finish_vep_load(lookup)


def parse_mutserve_annotation_path(path) -> VepAnnotationLookup | None:
    """Parse a mutserve annotation TSV from disk, or None when it holds no rows.

    A header-only file is the normal outcome for a run with nothing to annotate (the
    mitochondrial SV annotation in this pipeline is routinely empty), so it returns
    None rather than an empty lookup that would suppress the VCF's own annotations.
    """
    if path is None or not path.is_file():
        return None
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        lookup = parse_mutserve_annotation_lines(handle)
    if lookup.row_count == 0:
        lookup.close()
        return None
    return lookup
