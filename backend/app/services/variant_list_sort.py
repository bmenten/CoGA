"""The order a family's small-variant or SV list is read in: its own order, or a column the user
sorts it by.

A column is sortable when its value is stored on the rows the list reads, so ClickHouse orders
every match before it takes a page: pages 1 to n, read one after the other, hold each match once,
in the column's order. A value the list computes per row after the read (the small variant's gene
and impact, of the transcript it shows; an SV's gene location, cytoband, inheritance, "In CoGA"
count, phenotype, region flags, and the call values of the first sample shown) has no stored
equivalent, so its column is not sortable. Nor is the prioritised ranking: it is the order of a
ranked list, which no column sort replaces (``list_sort_of_request``).

Each sort ends on the variant's key, in the sort's direction, so the order is total: rows that
tie on the column keep one order on every read. An empty value (no gene, no control frequency, a
translocation's length) sorts last in either direction. The ORDER BY text comes from the
allowlists below alone; the request names a column of them, never SQL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Generic, Literal, Sequence, TypeVar, get_args

from fastapi import HTTPException

from .family_variant_filters import TRANSLOCATION_SV_TYPES

SortOrder = Literal["asc", "desc"]
# The small-variant list's sortable column: its position, the list's own order.
SmallVariantSortColumn = Literal["position"]
StructuralVariantSortColumn = Literal["position", "end", "length", "type", "source", "gene", "control_af"]

SMALL_VARIANT_SORT_COLUMNS: tuple[SmallVariantSortColumn, ...] = get_args(SmallVariantSortColumn)
STRUCTURAL_VARIANT_SORT_COLUMNS: tuple[StructuralVariantSortColumn, ...] = get_args(StructuralVariantSortColumn)

ColumnT = TypeVar("ColumnT", SmallVariantSortColumn, StructuralVariantSortColumn)
RowT = TypeVar("RowT")


@dataclass(frozen=True, slots=True)
class ListSort(Generic[ColumnT]):
    """A column the list is sorted by, ascending unless ``descending``."""

    column: ColumnT
    descending: bool = False

    @property
    def direction(self) -> str:
        return "DESC" if self.descending else "ASC"


def list_sort_of_request(
    column: ColumnT | None, order: SortOrder | None, *, prioritize: bool
) -> ListSort[ColumnT] | None:
    """The sort a list request asks for, None for the list's own order. Refused (422): an order
    without a column, which says nothing of what to order by, and a column sort of the
    prioritised list, whose order is its ranking."""
    if column is None:
        if order is not None:
            raise HTTPException(status_code=422, detail="A sort order needs a sort column.")
        return None
    if prioritize:
        raise HTTPException(
            status_code=422, detail="A prioritised list is in its ranking's order and is not sorted by a column."
        )
    return ListSort(column=column, descending=order == "desc")


def small_variant_order_by(sort: ListSort[SmallVariantSortColumn] | None) -> str:
    """The ORDER BY of the small-variant list's page read, over its ``xpos`` and ``key``: the
    position, the only sortable column, in the sort's direction."""
    direction = sort.direction if sort is not None else "ASC"
    return f"xpos {direction}, key {direction}"


def in_list_order(rows: Sequence[RowT], sort: ListSort[SmallVariantSortColumn] | None) -> list[RowT]:
    """``rows``, read in position order, in the order the small-variant list shows them: reversed
    for a descending sort. What a search that keeps its candidates in Python lists (a pairing
    or carrier-screening search's groups among them) is ordered by."""
    return list(reversed(rows)) if sort is not None and sort.descending else list(rows)


# An SV's chromosome as the list orders it: 1 to 22 by number, then X, Y and M (MT), as the small
# variants' xpos ranks them (``clickhouse_variant_ids._xpos``); any other contig after them.
_SV_CONTIG = "upper(replaceRegexpOne(chrom, '^(?i)chr', ''))"
_SV_CHROMOSOME_RANK = (
    f"multiIf({_SV_CONTIG} = 'X', 23, {_SV_CONTIG} = 'Y', 24, {_SV_CONTIG} IN ('M', 'MT'), 25,"
    f" ifNull(toUInt8OrNull({_SV_CONTIG}), 99))"
)
# The value each column sorts by, over the SV list read's columns (``_structural_record_columns``,
# grouped per SV); the position sorts by the tie-break alone.
_SV_SORT_VALUES: dict[StructuralVariantSortColumn, str | None] = {
    "position": None,
    "end": '"end"',
    # The length the list shows (``structural_variant_length``): SVLEN as stored, END − POS without
    # it, none for a translocation.
    "length": (
        "if(upper(trimBoth(sv_type)) IN %(sv_sort_translocation_types)s, NULL,"
        ' ifNull(toInt64(sv_len), toInt64("end") - toInt64(start)))'
    ),
    "type": "sv_type",
    "source": "source",
    # The gene the list shows: the first of the SV's gene symbols (none for an empty array).
    "gene": "nullIf(gene_symbols[1], '')",
    "control_af": "any(e.controlAf)",
}


def structural_variant_order_by(sort: ListSort[StructuralVariantSortColumn] | None, params: dict[str, Any]) -> str:
    """The ORDER BY of the SV list read: ``sort``'s value (empty ones last), then the position and
    the key, all in the sort's direction; the position ascending without a sort. Binds what it
    needs in ``params``."""
    direction = sort.direction if sort is not None else "ASC"
    value = _SV_SORT_VALUES[sort.column] if sort is not None else None
    keys = [f"{value} {direction} NULLS LAST"] if value is not None else []
    if sort is not None and sort.column == "length":
        params["sv_sort_translocation_types"] = tuple(sorted(TRANSLOCATION_SV_TYPES))
    keys.extend(f"{column} {direction}" for column in (_SV_CHROMOSOME_RANK, "chrom", "start", "key"))
    return ", ".join(keys)
