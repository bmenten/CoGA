"""Gene keys of a small variant: how a record's genes are matched, joined across records and counted."""

from __future__ import annotations

from typing import Any, Iterable, Sequence
from .data_scope import chromosome_sort_key
from .genotypes import HET, HOM_REF, classify_genotype, genotype_has_alt
from .clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    _casefold,
    _annotation_gene,
    _annotation_gene_id,
)
from .variant_query_common import _DE_NOVO_MIN_PARENT_DP, _select_primary_annotation


def _primary_gene_keys(record: SmallVariantRecord) -> tuple[str | None, str | None]:
    return _primary_gene_keys_of(record.annotations, record.gene_symbols)


def _primary_gene_keys_of(
    annotations: Sequence[dict[str, Any]], gene_symbols: Sequence[str]
) -> tuple[str | None, str | None]:
    """The symbol and the gene id of the gene a variant's card names: its primary
    annotation's, the symbol else the entry's first gene symbol."""
    annotation = _select_primary_annotation(annotations)
    gene = _annotation_gene(annotation) or (gene_symbols[0] if gene_symbols else None)
    gene_id = _annotation_gene_id(annotation)
    return gene, gene_id


# What a variant's gene is matched by: its gene id and its symbol, each on its own.
GeneMatchKeys = tuple[tuple[str, str], ...]


def _gene_match_keys(record: SmallVariantRecord) -> GeneMatchKeys:
    return _gene_match_keys_of(record.annotations, record.gene_symbols)


def _gene_match_keys_from_primary(gene: str | None, gene_id: str | None) -> GeneMatchKeys:
    """Match keys built directly from stored ``(primary_gene, primary_gene_id)`` values."""
    clean_gene = str(gene).strip() if gene is not None else ""
    clean_gene_id = str(gene_id).strip() if gene_id is not None else ""
    return tuple(
        (kind, value)
        for kind, value in (("gene_id", clean_gene_id or None), ("gene", clean_gene or None))
        if value
    )


def _gene_match_keys_of(annotations: Sequence[dict[str, Any]], gene_symbols: Sequence[str]) -> GeneMatchKeys:
    """The gene id and the symbol of a variant's card's gene (``_primary_gene_keys_of``), each a
    key its gene is matched by; none for a variant without a gene."""
    gene, gene_id = _primary_gene_keys_of(annotations, gene_symbols)
    return _gene_match_keys_from_primary(gene, gene_id)


def _gene_root(joined: dict[tuple[str, str], tuple[str, str]], key: tuple[str, str]) -> tuple[str, str]:
    """The key that names the gene ``key`` belongs to in ``joined``, which maps a key to
    another key of its gene (itself for the one that names the gene)."""
    while joined.setdefault(key, key) != key:
        key = joined[key]
    return key


def _join_gene_keys(joined: dict[tuple[str, str], tuple[str, str]], keys: Sequence[tuple[str, str]]) -> None:
    """Make ``keys`` (not empty) one gene in ``joined``, with every gene they already belong to."""
    first = _gene_root(joined, keys[0])
    for key in keys[1:]:
        other = _gene_root(joined, key)
        if other != first:
            joined[other] = first


def _joined_genes(key_sets: Sequence[GeneMatchKeys]) -> list[tuple[str, str]]:
    """The gene of each of ``key_sets`` (none empty), named by one of its keys: the sets that
    share a gene id or a symbol, directly or through another set, are one gene. A renamed
    gene whose annotations carry the old and the new symbol under one id is one gene."""
    joined: dict[tuple[str, str], tuple[str, str]] = {}
    for keys in key_sets:
        _join_gene_keys(joined, keys)
    return [_gene_root(joined, keys[0]) for keys in key_sets]


def _gene_count(key_sets: Iterable[GeneMatchKeys]) -> int:
    """How many genes variants are in, given each one's ``_gene_match_keys``: each variant
    counts toward its card's gene, variants matched to one gene as ``_joined_genes`` joins
    them (as the carrier screen lists its genes), and a variant without a gene toward none."""
    return len(set(_joined_genes([keys for keys in key_sets if keys])))


def _small_record_sort_key(record: SmallVariantRecord) -> tuple[int, int, str, int, int, str, str]:
    gene, gene_id = _primary_gene_keys(record)
    return (
        *chromosome_sort_key(record.chr),
        record.start,
        record.end,
        _casefold(gene_id or gene),
        record.variant_id,
    )


def _sample_small_track_records(
    records: Sequence[SmallVariantRecord],
    limit: int,
) -> list[SmallVariantRecord]:
    if limit <= 0 or len(records) <= limit:
        return list(records)
    if limit == 1:
        return [records[0]]
    last_index = len(records) - 1
    return [
        records[(index * last_index) // (limit - 1)]
        for index in range(limit)
    ]


def _resolve_compound_het_pair_gene_labels(
    left: SmallVariantRecord,
    right: SmallVariantRecord,
) -> tuple[str | None, str | None]:
    left_gene, left_gene_id = _primary_gene_keys(left)
    right_gene, right_gene_id = _primary_gene_keys(right)
    gene_id = (
        left_gene_id
        if left_gene_id and right_gene_id and left_gene_id == right_gene_id
        else left_gene_id or right_gene_id
    )
    gene = (
        left_gene
        if left_gene and right_gene and _casefold(left_gene) == _casefold(right_gene)
        else left_gene or right_gene
    )
    return gene, gene_id


def _compound_het_gene_keys(record: SmallVariantRecord) -> list[tuple[str, str]]:
    gene, gene_id = _primary_gene_keys(record)
    keys: list[tuple[str, str]] = []
    if gene_id:
        keys.append(("gene_id", gene_id))
    if gene:
        keys.append(("gene", _casefold(gene)))
    return keys


def _small_call_map(record: SmallVariantRecord) -> dict[str, SmallVariantCall]:
    return {call.sample: call for call in record.calls}


# Genotype classes come from services/genotypes.py, so a haploid call (chrM, male
# chrX/chrY) and a multi-allelic one are judged like any other.
def _call_is_het(call: SmallVariantCall | None) -> bool:
    return call is not None and classify_genotype(call.gt) == HET


def _call_has_alt(call: SmallVariantCall | None) -> bool:
    return call is not None and genotype_has_alt(call.gt)


def _call_is_confident_hom_ref(call: SmallVariantCall | None) -> bool:
    """A genotyped homozygous-reference call with enough depth to trust it.

    A missing call (``./.``) is not confident reference, so it does not qualify — we
    cannot rule out an uncalled inherited allele.
    """
    if call is None or classify_genotype(call.gt) != HOM_REF:
        return False
    return call.dp is None or call.dp >= _DE_NOVO_MIN_PARENT_DP
