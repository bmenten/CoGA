"""CSV cell hardening shared by every CSV export path.

Spreadsheet applications (Excel, Google Sheets, LibreOffice) interpret a cell whose
text begins with ``=``, ``+``, ``-``, ``@`` or a leading tab / carriage-return / newline
as a *formula*. Because our exports carry imported annotations and user-controlled tags,
such a value can smuggle an executable formula into a downloaded CSV — the classic
"CSV / formula injection" sink (e.g. ``=HYPERLINK(...)`` or ``@SUM(...)`` exfiltrating
data on open).

``csv_safe_cell`` neutralises this by prefixing an at-risk value with a single quote,
which every mainstream spreadsheet treats as "keep the rest as literal text". It is the
one formatter that every export path must funnel its data cells through, and
``csv_document`` is the writer that does so for every CSV export.
"""

from __future__ import annotations

import csv
import io
from collections.abc import AsyncIterable, AsyncIterator, Callable, Iterable, Iterator, Sequence
from typing import TypeVar

from .content_disposition import content_disposition

_Row = TypeVar("_Row")

# The leading characters a spreadsheet may treat as the start of a formula. Tab / CR / LF
# are included because a value can be pushed past a naive "first visible char" check.
_FORMULA_TRIGGERS = frozenset("=+-@\t\r\n")


def csv_safe_cell(value: str) -> str:
    """Return ``value`` neutralised against spreadsheet formula injection.

    A value whose first character is a formula trigger is prefixed with a single quote so
    the spreadsheet renders it as text; everything else is returned unchanged. Headers are
    developer-controlled and need not be routed through this — only data cells do.
    """

    if value and value[0] in _FORMULA_TRIGGERS:
        return "'" + value
    return value


def csv_document(
    columns: Sequence[tuple[str, str]],
    rows: Iterable[_Row],
    cell: Callable[[_Row, str], str],
) -> str:
    """The CSV text of an export: a header row of the ``(field, label)`` columns' labels,
    then one row per item of ``rows`` with ``cell(row, field)`` for each column, every data
    cell passed through ``csv_safe_cell``."""

    return "".join(csv_stream(columns, rows, cell))


def _format_csv_chunk(
    columns: Sequence[tuple[str, str]],
    rows: Iterable[_Row],
    cell: Callable[[_Row, str], str],
    *,
    include_header: bool = False,
) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    if include_header:
        writer.writerow([label for _, label in columns])
    for row in rows:
        writer.writerow([csv_safe_cell(cell(row, field)) for field, _ in columns])
    return buffer.getvalue()


def csv_stream(
    columns: Sequence[tuple[str, str]],
    rows: Iterable[_Row],
    cell: Callable[[_Row, str], str],
    *,
    chunk_rows: int = 500,
) -> Iterator[str]:
    """Stream CSV output in bounded row chunks so 50,000-row exports never materialize a single
    multi-megabyte string in memory before sending bytes."""
    batch: list[_Row] = []
    emitted_header = False
    for row in rows:
        batch.append(row)
        if len(batch) >= chunk_rows:
            yield _format_csv_chunk(columns, batch, cell, include_header=not emitted_header)
            emitted_header = True
            batch.clear()
    if batch or not emitted_header:
        yield _format_csv_chunk(columns, batch, cell, include_header=not emitted_header)


def with_fixed_column(
    columns: Sequence[tuple[str, str]],
    cell: Callable[[_Row, str], str],
    column: tuple[str, str],
    value: str,
) -> tuple[list[tuple[str, str]], Callable[[_Row, str], str]]:
    """An export's columns and cells with ``column`` after them, which holds ``value`` on every row:
    what is true of the whole file, so it is still said once the file is saved or forwarded."""
    fixed, _label = column
    return [*columns, column], lambda row, field: value if field == fixed else cell(row, field)


async def csv_async_stream(
    columns: Sequence[tuple[str, str]],
    pages: AsyncIterable[Sequence[_Row]],
    cell: Callable[[_Row, str], str],
) -> AsyncIterator[str]:
    """Stream CSV output page-by-page from an async iterable of row batches."""
    emitted_header = False
    async for page in pages:
        if not page:
            continue
        yield _format_csv_chunk(columns, page, cell, include_header=not emitted_header)
        emitted_header = True
    if not emitted_header:
        yield _format_csv_chunk(columns, (), cell, include_header=True)


# Response headers an export sets so the UI can say when a file was cut at the export cap.
# Exposed through CORS in main.py for split-origin deployments.
EXPORT_ROWS_HEADER = "X-CoGA-Export-Rows"
EXPORT_TRUNCATED_HEADER = "X-CoGA-Export-Truncated"
EXPORT_LIMIT_HEADER = "X-CoGA-Export-Limit"
# Why a truncated export is incomplete: it hit its own row cap ("row-limit": the file is
# the first ``limit`` rows), the search behind it read a capped candidate window
# ("candidate-limit": a match beyond the window is missing, however few rows the file has),
# its tag / classification filter matched more variants than the search takes
# ("review-filter-limit": the Variant Explorer searched only part of them, so a match can
# be missing however few rows the file has), or a search that lists pairs could not read the
# family's structural variants ("svs-not-read": a small variant whose only partner is an SV is
# missing).
EXPORT_TRUNCATED_REASON_HEADER = "X-CoGA-Export-Truncated-Reason"
# The Variant Explorer's export: how many families of its scope the carrier summary did not
# hold as they were (being written, or changed moments before), whose variants the file may
# lack or count as before the change.
EXPORT_PENDING_FAMILIES_HEADER = "X-CoGA-Export-Pending-Families"
EXPORT_HEADERS = (
    "Content-Disposition",
    EXPORT_ROWS_HEADER,
    EXPORT_TRUNCATED_HEADER,
    EXPORT_LIMIT_HEADER,
    EXPORT_TRUNCATED_REASON_HEADER,
    EXPORT_PENDING_FAMILIES_HEADER,
)

TRUNCATED_BY_ROW_LIMIT = "row-limit"
TRUNCATED_BY_CANDIDATE_LIMIT = "candidate-limit"
TRUNCATED_BY_REVIEW_FILTER_LIMIT = "review-filter-limit"
TRUNCATED_BY_UNREAD_SVS = "svs-not-read"


def export_response_headers(
    filename_stem: str,
    *,
    rows: int,
    truncated: bool,
    limit: int,
    reason: str | None = None,
) -> dict[str, str]:
    """Headers for a CSV export response.

    A truncated export says so in the file name as well as in the headers, so the file
    itself — once saved, forwarded or attached — cannot pass for the complete result.
    A truncation without a stated reason is taken as the row cap. Only the row cap makes
    the file "the first ``limit`` rows"; any other reason means the search itself was
    partial, so a match can be missing anywhere in the file.
    """

    if truncated:
        reason = reason or TRUNCATED_BY_ROW_LIMIT
        suffix = f"first-{limit}" if reason == TRUNCATED_BY_ROW_LIMIT else "partial-search"
        filename = f"{filename_stem}-TRUNCATED-{suffix}.csv"
    else:
        reason = None
        filename = f"{filename_stem}.csv"
    return {
        "Content-Disposition": content_disposition("attachment", filename),
        EXPORT_ROWS_HEADER: str(rows),
        EXPORT_TRUNCATED_HEADER: "true" if truncated else "false",
        EXPORT_LIMIT_HEADER: str(limit),
        EXPORT_TRUNCATED_REASON_HEADER: reason or "",
    }
