"""The one predicate that finds a gene by a name, wherever a gene is looked up by name.

The gene page (``gene_metadata_service``) and a family's region of interest
(``roi_gene_lookup``) both match a name, in any capitals, against a gene's HGNC symbol, its
gene ID (under GENCODE an Ensembl transcript accession), its Ensembl transcript and gene IDs and
each of its RefSeq accessions with or without the version. ``gene_lookup_keys`` (02_reference.sql)
holds those names of a row in lower case and ``idx_genes_lookup_keys`` serves the overlap test,
so the lookup reads the rows that match and not the table.
"""

from __future__ import annotations


def gene_name_match_sql(*, alias: str, names: str) -> str:
    """SQL true for a row of ``genes`` (``alias``) named by one of ``names``: the bind
    parameter of the lower-cased names, a text array, such as ``CAST(:names AS text[])``."""
    return f"gene_lookup_keys({alias}.hgnc_symbol, {alias}.gene_id, {alias}.extra) && {names}"
