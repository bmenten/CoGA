"""Gene-term and panel resolution for the family variant reads."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, NamedTuple, Sequence
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import require_uuid
from ..schemas import GeneNameNoteOut
from .access_control import unique_strings
from .ensembl_gene_ids import ensembl_gene_id
from .family_metadata_context import FamilyMetadataContext
from .family_variant_filters import StructuralVariantQueryFilters
from .gene_names import SearchGenes, matching_names, read_search_genes
from .variant_ranking_cache import panel_members_digest
from .clickhouse_variant_records import PanelFilterConstraints, Region
from .variant_query_common import _split_gene_terms
from .variant_record_builders import _dedupe_regions


class GeneLocus(NamedTuple):
    """A locus of a gene in an assembly's gene reference, with the names the reference has it under."""

    region: Region
    symbol: str
    # A transcript's accession, where the reference has a row per transcript.
    gene_id: str
    ensembl_gene_id: str | None


async def _fetch_gene_regions(
    session: AsyncSession,
    *,
    gene_query: str,
    assembly_id: str | None,
) -> list[Region]:
    loci = await _fetch_gene_loci_for_terms(session, terms=_split_gene_terms(gene_query), assembly_id=assembly_id)
    return [locus.region for locus in loci]


class StructuralGeneFilter(NamedTuple):
    """The gene filter of an SV search as a panel of the genes it names, and what to say of the
    names above the search's results."""

    constraints: PanelFilterConstraints
    notes: list[GeneNameNoteOut]


async def read_structural_gene_filter(
    session: AsyncSession,
    *,
    gene_query: str,
    assembly_id: str | None,
) -> StructuralGeneFilter:
    """The SV gene filter as a panel of the genes its names mean (``gene_names``): their symbols
    and their loci in the assembly's gene reference (``_fetch_gene_loci_for_terms``). The SV search
    applies it by the panel rule (``_StructuralPanelMatch``): an SV that overlaps one of the loci or
    whose annotation names one of the genes, by any name the gene is searched by. An Ensembl gene ID
    or a transcript accession finds the SVs its gene's symbol finds; a name no gene has only an SV
    annotated with it, as in the small-variant search."""
    names = await read_search_genes(session, gene=gene_query, accessions=True)
    terms = [term for read in names.included for term in read.search_terms]
    loci = await _fetch_gene_loci_for_terms(session, terms=terms, assembly_id=assembly_id)
    return StructuralGeneFilter(
        constraints=PanelFilterConstraints(
            genes=tuple(unique_strings([*(locus.symbol for locus in loci), *terms], strip=True)),
            regions=_dedupe_regions([locus.region for locus in loci]),
        ),
        notes=[
            *names.notes,
            *not_located_note(names, loci, "only an SV whose annotation names the gene is found."),
        ],
    )


def not_located_note(names: SearchGenes, loci: Sequence[GeneLocus], consequence: str) -> list[GeneNameNoteOut]:
    """The line on the genes of ``names`` that the assembly's gene reference holds no locus of, with
    what follows for the reader; none when each has one."""
    located = {
        name.upper() for locus in loci for name in (locus.symbol, locus.gene_id, locus.ensembl_gene_id) if name
    }
    missing = [
        name
        for read in names.included
        if read.is_gene
        for name, held_under in read.names_by_gene
        if located.isdisjoint(ensembl_gene_id(held) or held.upper() for held in held_under)
    ]
    if not missing:
        return []
    return [
        GeneNameNoteOut(text=f"No position in this assembly for {', '.join(missing)}: {consequence}", warning=True)
    ]


async def _fetch_gene_loci_for_terms(
    session: AsyncSession,
    *,
    terms: Sequence[str],
    assembly_id: str | None,
    stand_in_symbols: Sequence[str] = (),
) -> list[GeneLocus]:
    """The loci of the genes the terms name: by symbol, by
    transcript accession, or, for a term that is an Ensembl gene ID (``ensembl_gene_id``), by
    that ID.

    ``stand_in_symbols`` are the symbols of a panel's Ensembl gene IDs. They are looked up only
    among the genes the reference gives no Ensembl ID, those of a RefSeq-derived reference
    (T2T's), where they stand in for the IDs: in a reference that gives its genes IDs, a gene of
    the same symbol under another ID is not the panel's gene.
    """
    terms = [str(term).strip() for term in terms if str(term).strip()]
    stand_ins = [str(symbol).strip().upper() for symbol in stand_in_symbols if str(symbol).strip()]
    if not terms and not stand_ins:
        return []
    # The terms go as one text[] parameter, however many there are. An expanding
    # IN binds one parameter per term, which asyncpg caps at 32,767, and Postgres plans
    # each such lookup anew: for the Mendeliome's 5,300 genes in a GENCODE-size reference,
    # a sequential scan of the assembly's transcripts, 0.2 s and more. One array lets it
    # keep a plan that reads the upper(hgnc_symbol) and upper(gene_id) indexes (0.05 s), and
    # the Ensembl gene ID index only when a term is one.
    matches = [
        "upper(hgnc_symbol) = ANY(CAST(:terms AS text[]))",
        "upper(gene_id) = ANY(CAST(:terms AS text[]))",
    ]
    params: dict[str, Any] = {"terms": [term.upper() for term in terms]}
    gene_ids = list(dict.fromkeys(gene_id for gene_id in map(ensembl_gene_id, terms) if gene_id))
    if gene_ids:
        matches.append("(extra ->> 'ensembl_gene_id') = ANY(CAST(:ensembl_gene_ids AS text[]))")
        params["ensembl_gene_ids"] = gene_ids
    if stand_ins:
        matches.append(
            "(upper(hgnc_symbol) = ANY(CAST(:stand_in_symbols AS text[])) "
            "AND (extra ->> 'ensembl_gene_id') IS NULL)"
        )
        params["stand_in_symbols"] = list(dict.fromkeys(stand_ins))
    clauses = [f"({' OR '.join(matches)})"]
    if assembly_id:
        clauses.append("assembly_id = CAST(:assembly_id AS uuid)")
        params["assembly_id"] = assembly_id
    result = await session.execute(
        text(
            f"""
            SELECT chr, start, "end", hgnc_symbol, gene_id, extra ->> 'ensembl_gene_id' AS ensembl_gene_id
            FROM genes
            WHERE {' AND '.join(clauses)}
            """
        ),
        params,
    )
    return [
        GeneLocus(
            Region(chr=row["chr"], start=int(row["start"]), end=int(row["end"])),
            row["hgnc_symbol"],
            row["gene_id"],
            row["ensembl_gene_id"],
        )
        for row in result.mappings().all()
    ]


# A panel's genes and regions as one assembly resolves them, kept per panel and assembly
# while nothing they are read from has changed. The Mendeliome resolves to its
# 5,300 genes and, in a gene reference of one row per transcript, some 40,000 loci: reading
# them, and the digest of them the ranking cache keys on, takes 0.3 to 1.7 s on every
# Mendeliome request and in the check that serves a sub-panel from the Mendeliome's ranking,
# more than computing a small sub-panel's ranking.
#
# A kept resolution is used only while its token, read on every use, is unchanged: the
# panel's version, a SHA-256 of its gene rows and of its region rows in the assembly, the
# gene-reference imports recorded for the assembly and the load of the gene names
# (_PANEL_RESOLUTION_TOKEN_SQL). Any change of the panel's rows, by an edit or otherwise, every
# gene-reference load (each import records itself in the transaction that writes its rows) and
# every sync that replaces the gene names reads the panel again. A
# resolution is kept only when the token read after its rows is the one read before them,
# so it holds no change committed while it was read. The cache is per process and bounded;
# each process reads the token from the database, so every process sees a change at once.
_PANEL_RESOLUTION_CACHE_SIZE = 8


_PANEL_RESOLUTION_TOKEN_SQL = """
    SELECT
        gp.version,
        (
            SELECT encode(sha256(convert_to(
                array_agg(ARRAY[g.gene, coalesce(g.symbol, '')] ORDER BY g.gene)::text,
                'UTF8')), 'hex')
            FROM gene_panel_genes g
            WHERE g.panel_id = gp.id
        ) AS genes_sha256,
        (
            SELECT encode(sha256(convert_to(
                array_agg(
                    ARRAY[r.gene, r.chr, r.start::text, r."end"::text]
                    ORDER BY r.gene, r.chr, r.start, r."end"
                )::text, 'UTF8')), 'hex')
            FROM gene_panel_regions r
            WHERE r.panel_id = gp.id
              AND r.assembly_id = CAST(:assembly_id AS uuid)
        ) AS regions_sha256,
        (
            SELECT count(*)
            FROM reference_dataset_imports i
            WHERE i.assembly_id = CAST(:assembly_id AS uuid)
              AND i.dataset_type = 'genes'
        ) AS gene_imports,
        (
            SELECT max(i.performed_at)
            FROM reference_dataset_imports i
            WHERE i.assembly_id = CAST(:assembly_id AS uuid)
              AND i.dataset_type = 'genes'
        ) AS last_gene_import,
        -- A sync replaces the names whole, so any row tells which load they are of.
        (SELECT n.loaded_at FROM gene_names n LIMIT 1) AS gene_names_loaded_at
    FROM gene_panels gp
    WHERE gp.id = CAST(:panel_id AS uuid)
"""


_PANEL_RESOLUTION_TOKEN_COLUMNS = (
    "version",
    "genes_sha256",
    "regions_sha256",
    "gene_imports",
    "last_gene_import",
    "gene_names_loaded_at",
)


@dataclass(frozen=True, slots=True)
class _PanelResolution:
    """A panel's genes and regions in one assembly, as read under ``token``, with their
    ``panel_members_digest``."""

    token: tuple[Any, ...]
    constraints: PanelFilterConstraints
    members_digest: str | None


_panel_resolutions: OrderedDict[tuple[str, str], _PanelResolution] = OrderedDict()


async def _panel_resolution_token(
    session: AsyncSession, panel_id: str, assembly_id: str
) -> tuple[Any, ...] | None:
    """What the panel's resolution in the assembly is read from, as it is now; None when
    the panel does not exist."""
    result = await session.execute(
        text(_PANEL_RESOLUTION_TOKEN_SQL),
        {"panel_id": panel_id, "assembly_id": assembly_id},
    )
    rows = result.mappings().all()
    if not rows or rows[0].get("version") is None:
        return None
    return tuple(rows[0].get(column) for column in _PANEL_RESOLUTION_TOKEN_COLUMNS)


def _panel_members(constraints: PanelFilterConstraints) -> str | None:
    """``panel_members_digest`` of a panel's resolution: the one kept with it when it is a
    kept resolution, which spares digesting the Mendeliome's loci on every request."""
    for resolution in _panel_resolutions.values():
        if resolution.constraints is constraints:
            return resolution.members_digest
    return panel_members_digest(constraints)


async def _fetch_panel_constraints(
    session: AsyncSession,
    panel_id: str,
    *,
    assembly_id: str | None = None,
) -> PanelFilterConstraints:
    """The genes and regions a panel filter applies to a family on ``assembly_id``: the
    panel's genes by every symbol they have or had (``gene_names``), its regions stored for that
    assembly, and each gene's loci in that assembly's gene reference. Without an assembly, its
    genes alone.

    Kept per panel and assembly while its token is unchanged (see
    ``_PANEL_RESOLUTION_CACHE_SIZE``): the same object then serves every request, so no
    reader may change it (it is frozen, as its regions are).
    """
    panel_id = require_uuid(panel_id, "Invalid panel id")
    if not assembly_id:
        return await _read_panel_constraints(session, panel_id, assembly_id=None)
    key = (panel_id, assembly_id)
    token = await _panel_resolution_token(session, panel_id, assembly_id)
    kept = _panel_resolutions.pop(key, None)
    if token is not None and kept is not None and kept.token == token:
        _panel_resolutions[key] = kept
        return kept.constraints
    constraints = await _read_panel_constraints(session, panel_id, assembly_id=assembly_id)
    if (
        token is not None
        and (constraints.genes or constraints.regions)
        and await _panel_resolution_token(session, panel_id, assembly_id) == token
    ):
        _panel_resolutions[key] = _PanelResolution(
            token=token,
            constraints=constraints,
            members_digest=panel_members_digest(constraints),
        )
        while len(_panel_resolutions) > _PANEL_RESOLUTION_CACHE_SIZE:
            _panel_resolutions.popitem(last=False)
    return constraints


async def _read_panel_constraints(
    session: AsyncSession,
    panel_id: str,
    *,
    assembly_id: str | None,
) -> PanelFilterConstraints:
    """``_fetch_panel_constraints`` read from the tables, for a valid ``panel_id``."""
    gene_result = await session.execute(
        text(
            """
            SELECT gene, symbol
            FROM gene_panel_genes
            WHERE panel_id = CAST(:panel_id AS uuid)
            ORDER BY gene
            """
        ),
        {"panel_id": panel_id},
    )
    gene_rows = gene_result.mappings().all()

    # Stored regions are per assembly: only the family's own assembly's coordinates may
    # constrain its variants. Without a resolved assembly none can be trusted, and the
    # panel narrows by gene symbol alone.
    region_rows: list[dict[str, Any]] = []
    if assembly_id:
        region_result = await session.execute(
            text(
                """
                SELECT gene, chr, start, "end"
                FROM gene_panel_regions
                WHERE panel_id = CAST(:panel_id AS uuid)
                  AND assembly_id = CAST(:assembly_id AS uuid)
                ORDER BY gene, chr, start, "end"
                """
            ),
            {"panel_id": panel_id, "assembly_id": assembly_id},
        )
        region_rows = [dict(row) for row in region_result.mappings().all()]
    regions = [
        Region(chr=row["chr"], start=int(row["start"]), end=int(row["end"]))
        for row in region_rows
    ]
    # A gene the panel names by its Ensembl gene ID is matched by the ID and by its symbol in
    # the variants' annotations (an SV's annotation names its genes by symbol only), and its
    # loci are read by the ID; the symbol finds loci only in a reference that gives its genes
    # no Ensembl ID (_fetch_gene_loci_for_terms).
    id_symbols = [str(row["symbol"]) for row in gene_rows if row.get("symbol")]
    # Each gene once, in the order first read: the panel's genes, its Ensembl gene IDs'
    # symbols, then its regions' genes. A dict keeps that order and finds a gene in constant
    # time; a list scan makes the Mendeliome's 5,300 genes cost about 0.2 s.
    named = unique_strings(
        [*(row.get("gene") for row in gene_rows), *(row.get("gene") for row in region_rows)],
        strip=True,
    )
    genes = unique_strings(
        [
            *(row.get("gene") for row in gene_rows),
            *id_symbols,
            *(row.get("gene") for row in region_rows),
        ],
        strip=True,
    )
    # A saved panel keeps each symbol as it was then, and an annotation names a gene by its present
    # symbol or an earlier one: a gene is matched by every symbol it alone has or had.
    names_of = await matching_names(session, [gene for gene in genes if not ensembl_gene_id(gene)])

    def every_symbol(names: list[str]) -> list[str]:
        return unique_strings([*names, *(symbol for name in names for symbol in names_of.get(name.upper(), ()))])

    genes = every_symbol(genes)
    if assembly_id and genes:
        loci = await _fetch_gene_loci_for_terms(
            session,
            terms=every_symbol(named),
            assembly_id=assembly_id,
            stand_in_symbols=every_symbol(id_symbols),
        )
        regions.extend(locus.region for locus in loci)
    if genes or regions:
        return PanelFilterConstraints(genes=tuple(genes), regions=_dedupe_regions(regions))

    exists = await session.execute(
        text("SELECT 1 FROM gene_panels WHERE id = CAST(:panel_id AS uuid)"),
        {"panel_id": panel_id},
    )
    if exists.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Panel not found")
    return PanelFilterConstraints()


async def _structural_search_panel(
    session: AsyncSession,
    filters: StructuralVariantQueryFilters,
    context: FamilyMetadataContext,
) -> PanelFilterConstraints | None:
    """The gene panel an SV search applies (``filters.panel_id``), its genes and regions as
    the family's assembly resolves them (``_fetch_panel_constraints``); None without one.
    It keeps an SV whose annotation names one of its genes or that overlaps one of its
    regions, whatever its size (``_StructuralPanelMatch``)."""
    if not filters.panel_id:
        return None
    return await _fetch_panel_constraints(session, filters.panel_id, assembly_id=context.assembly_id)
