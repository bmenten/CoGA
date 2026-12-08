"""The gene total of a family small-variant search, read from the columns that decide it.

A native page says in how many genes its matches are (``VariantPage.gene_total``): the genes of
the rows the list keeps, as far as the bounded count counts (``_SMALL_COUNT_LIMIT``), in the
list's order. A variant's gene is its card's (``_gene_match_keys_of``): its primary annotation's,
the entry's first gene symbol else. The primary annotation is the first best-ranked one in its
stored set's order, which only the set's annotation JSON holds, so the gene is read from that JSON
as the list reads it; of the entry, only what picks the row and decides the gene is read: the
annotation set, the gene symbols and the calls' samples (a row without a call of a shown member is
no variant of the list), not the list's 23 columns.
"""

from __future__ import annotations

from typing import Any, Collection, Iterable, Mapping, NamedTuple, Sequence

from .small_variant_gene_keys import _gene_count, _gene_match_keys_of
from .variant_query_common import _listify, _stored_sample_id, _stored_set_annotations, _string_list
from .clickhouse_variant_records import AnnotationSetIdentity, annotation_set_identity
from .vcf_fields import field_int


class GeneKeyRow(NamedTuple):
    """What decides a listed variant's gene: its stored annotation set (None for a row stored
    without one) and its entry's gene symbols."""

    annotation_set: AnnotationSetIdentity | None
    gene_symbols: list[str]


def gene_key_rows_query(entries_table: str, where_clauses: Sequence[str]) -> str:
    """The rows the list reads (``_fetch_small_variant_rows``), one per key in its order and from
    the same stored row of a key two callsets hold (the callset whose name sorts first), each with
    the columns a ``GeneKeyRow`` is read from. The caller appends the limit."""
    return f"""
        SELECT key, untuple(picked)
        FROM (
            SELECT
                argMin(
                    tuple(e.annotation_version, e.annotationSetHash, e.gene_symbols, e.calls.sampleId),
                    e.source
                ) AS picked,
                any(e.xpos) AS xpos,
                e.key AS key
            FROM {entries_table} AS e
            WHERE {' AND '.join(where_clauses)}
            GROUP BY e.key
        )
        ORDER BY xpos, key
    """


def gene_key_rows(rows: Iterable[Sequence[Any]], shown_samples: Collection[str]) -> list[GeneKeyRow]:
    """``gene_key_rows_query``'s rows as the list's records: a row none of whose calls is of a
    shown member is left out, as the list leaves it out."""
    read: list[GeneKeyRow] = []
    for key, annotation_version, annotation_set_hash, gene_symbols, sample_ids in rows:
        if not any(
            (sample := _stored_sample_id(sample_id)) and sample in shown_samples for sample_id in _listify(sample_ids)
        ):
            continue
        annotation_set = annotation_set_identity(field_int(key), annotation_version, field_int(annotation_set_hash))
        read.append(GeneKeyRow(annotation_set, _string_list(gene_symbols)))
    return read


def gene_total(rows: Sequence[GeneKeyRow], details: Mapping[AnnotationSetIdentity, Mapping[str, Any]]) -> int:
    """In how many genes ``rows`` are (``_gene_count``), each annotated from ``details`` (the
    stored details of their sets, ``_fetch_small_variant_detail_map``) as the list annotates it
    (``annotate_small_variant_records``)."""
    return _gene_count(
        _gene_match_keys_of(
            _stored_set_annotations(details.get(row.annotation_set, {}) if row.annotation_set is not None else {}),
            row.gene_symbols,
        )
        for row in rows
    )
