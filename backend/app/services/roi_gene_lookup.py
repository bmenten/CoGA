"""An indication's region of interest, read one way wherever it is set.

The indication editor on the family page and the Family Builder and PED upload
(``family_indication_editor.resolve_indication_roi``) and a package import's manifest
(``family_package_roi``) each resolve a region of interest with :func:`resolve_roi`: a
``chrom:start-end`` region as written, else a gene of the family's assembly. So they resolve it
to the same region: the PGT calls and the NIPT coverage check read the region of the family's
indication, whichever of them set it.

A region of interest is named (its ``label``) by its gene, and a region written as one by the
genes it lies in (:func:`region_name`), so the family page shows the gene beside the
coordinates; a region in no gene keeps its name as written.

A gene is named by its present symbol or an identifier. A former or other name sets no region, not
even one that a single gene has: the calls of an embryo rest on the region, so the name is refused
and the present symbol named (:func:`why_no_region`), for a person to enter.
"""

from __future__ import annotations

import re
from typing import Any, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .data_scope import normalize_chromosome
from .gene_lookup_sql import gene_name_match_sql
from .gene_names import NAMES_NOT_LOADED, read_gene_names, refused_name
from .sv_gene_location import Locus, fetch_locus_genes

# A region is named by at most this many of the genes it lies in, then by how many more.
ROI_NAMED_GENES = 3

_ROI_NAME_MATCH = gene_name_match_sql(alias="genes", names="CAST(:names AS text[])")

_ROI_GENE_SQL = text(
    f"""
    SELECT hgnc_symbol, gene_id, chr, start, "end"
    FROM genes
    WHERE assembly_id = CAST(:assembly_id AS uuid)
      AND {_ROI_NAME_MATCH}
      -- An older reference can hold the symbol for the gene that had it then: HGNC gives that row's
      -- Ensembl gene ID to another gene, and its region would be the wrong one.
      AND NOT EXISTS (
          SELECT 1 FROM gene_names other
          WHERE other.ensembl_gene_id = genes.extra ->> 'ensembl_gene_id'
            AND other.ensembl_gene_id IS DISTINCT FROM :ensembl_gene_id
            AND other.hgnc_id <> :hgnc_id
      )
    -- Resolve to the effective chromosome (1-22, X, Y, M/MT) before any
    -- ALT/scaffold contig (e.g. "1_KI270766v1_alt", "Un_GL000195v1"), then to the gene with
    -- HGNC's Ensembl gene ID before one that has the symbol alone.
    ORDER BY
      (CASE WHEN chr ~* '^(chr)?([0-9]{{1,2}}|X|Y|M|MT)$' THEN 0 ELSE 1 END),
      (CASE WHEN (extra ->> 'ensembl_gene_id') = :ensembl_gene_id THEN 0 ELSE 1 END),
      ("end" - start) DESC,
      hgnc_symbol
    LIMIT 1
    """
)


async def roi_gene_region(session: AsyncSession, *, assembly_id: str, query: str) -> dict[str, Any] | None:
    """The region of interest ``query`` names as a gene of the assembly ``assembly_id``, as the
    family's ROI record holds it (``source`` ``gene``); None when no gene matches, and for a name
    that is not a gene's present symbol (``refused_name``).

    The gene is matched, in any capitals, by its HGNC symbol, its gene ID, its Ensembl
    transcript or gene ID, or one of its RefSeq accessions with or without the version. A present
    symbol matches the Ensembl gene ID HGNC gives it too, so a gene reference older than the symbol
    has the gene, and never a row HGNC knows as another gene, which had the symbol then. A gene on its chromosome (1-22, X, Y, M/MT) is taken before a copy on an ALT or
    scaffold contig, then the longest. ``query`` is matched and recorded as given: the caller
    strips it."""
    [name] = await read_gene_names(session, [query])
    if refused_name(name):
        return None
    gene = name.only_gene
    names = [query, *([gene.ensembl_gene_id] if gene and gene.ensembl_gene_id else [])]
    gene_row = (
        await session.execute(
            _ROI_GENE_SQL,
            {
                "assembly_id": assembly_id,
                "names": [value.lower() for value in names],
                "ensembl_gene_id": gene.ensembl_gene_id if gene else None,
                "hgnc_id": gene.hgnc_id if gene else None,
            },
        )
    ).mappings().first()
    if gene_row is None:
        return None
    return {
        "query": query,
        "label": gene.symbol if gene else gene_row.get("hgnc_symbol") or gene_row.get("gene_id") or query,
        "source": "gene",
        "assembly_id": assembly_id,
        "chr": normalize_chromosome(str(gene_row["chr"])),
        "start": int(gene_row["start"]),
        "end": int(gene_row["end"]),
    }


# ``chrom:start-end`` or ``chrom:position``, a ``chr`` prefix and thousands separators allowed.
_REGION = re.compile(
    r"^(?P<chrom>(?:chr)?[A-Za-z0-9_]+):(?P<start>[0-9,]+)(?:-(?P<end>[0-9,]+))?$",
    re.IGNORECASE,
)


def roi_region(query: str) -> tuple[str, int, int] | None:
    """The region ``query`` writes, as (chromosome, start, end): bounds in either order, one
    position a region of one base. None when ``query`` is no region (a gene name, say)."""
    match = _REGION.match(query.strip())
    if not match:
        return None
    start = int(match.group("start").replace(",", ""))
    end_raw = match.group("end")
    end = int(end_raw.replace(",", "")) if end_raw else start
    return normalize_chromosome(match.group("chrom")), min(start, end), max(start, end)


async def resolve_roi(session: AsyncSession, *, assembly_id: str | None, query: str) -> dict[str, Any] | None:
    """The family's region-of-interest record for ``query`` (stripped) on the assembly
    ``assembly_id``: the region it writes (``source`` ``region``, :func:`roi_region`), else the
    gene of the assembly it names (:func:`roi_gene_region`). None when it is neither, and
    without an assembly to read it on (a family in no project with one)."""
    if not assembly_id:
        return None
    cleaned = query.strip()
    region = roi_region(cleaned)
    if region is None:
        return await roi_gene_region(session, assembly_id=assembly_id, query=cleaned)
    chrom, start, end = region
    genes = await fetch_locus_genes(session, assembly_id=assembly_id, locus=Locus(chrom, start, end))
    return {
        "query": cleaned,
        "label": region_name(cleaned, genes),
        "source": "region",
        "assembly_id": assembly_id,
        "chr": chrom,
        "start": start,
        "end": end,
    }


async def why_no_region(session: AsyncSession, query: str) -> str:
    """Why ``query`` set no region (:func:`resolve_roi`), for the message that says so: the present
    symbol to enter for a former or other name of a gene, else that nothing has the name."""
    [name] = await read_gene_names(session, [query])
    if refusal := refused_name(name):
        return refusal
    unchecked = f" {NAMES_NOT_LOADED}" if name.state == "not_loaded" else ""
    return (
        "no gene of the assembly has that name, and it is not a region such as "
        f"chr7:117480025-117668665.{unchecked}"
    )


def region_name(query: str, genes: Sequence[str]) -> str:
    """The name of the region written as ``query``: the ``genes`` it lies in, in order, at most
    ``ROI_NAMED_GENES`` of them and then how many more; ``query`` itself where it lies in none."""
    if not genes:
        return query
    named = ", ".join(genes[:ROI_NAMED_GENES])
    more = len(genes) - ROI_NAMED_GENES
    return f"{named} +{more}" if more > 0 else named
