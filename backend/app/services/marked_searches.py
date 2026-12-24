"""The searches an analyst marks for an analysis (``marked_searches``, REQ-TRACE-032).

An analyst marks a search of the small-variant or the structural-variant page as part of the
analysis; nothing is marked by itself. The server reads the filters as the list reads them, runs
the search itself and stores, by the names of the list's query parameters, each filter and the
order, what the search read that can change since (the panel's version, the ClinVar and clinical CNV
releases, the phenotype a ranking read), and how many variants it returned. A mark says which search
was run and what it returned, never which variants were looked at.

The counts stay those of the marking: nothing is searched again at a reading or a sign-out. A
reading says beside them whether the family's variants or its pedigree changed since, by the data
version and the pedigree's hash the mark holds. The data version is of the whole family, so an
import for another analysis moves it too.

A search is marked of variants nobody is writing: while an import, an upload or a deletion runs, or
after one that stopped before it had written the variants the search reads, it is refused, and so is
a search during which the family or anything the search read changed. Marking the same search again
replaces the analysis's earlier mark; both are on the clinical audit trail, and so is a removal. A mark
is read as a review is (``analysis_reviews``): by the analysis it was made in, or, made while the
family held none, by each.

Which genes an analysis's marked searches cover (``marked_search_genes``) is read from their filters:
``panel_id`` limits a search to the genes of ``inputs.panel`` at its version (``panel_use_audit.panel_version_genes``),
``gene`` to the genes each of its names was read as (``inputs.gene_names``), a location (``chr``,
``start``, ``end``) and ``intervals`` to regions, and ``exclude_gene`` and ``exclude_intervals`` leave
some out. Every other filter keeps some of the variants only, so no mark says that a gene was
searched whole.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import fields
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal, NamedTuple, get_args

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..schemas import VariantPage
from ..schemas.signed_record_base import SnapshotGenePanel
from ..schemas.signed_record_searches import (
    MarkedSearchContent,
    MarkedSearchKind,
    MarkedSearchOut,
    MarkedSearchParameterName,
    SnapshotMarkedSearch,
    SnapshotMarkedSearches,
    SnapshotSearchGene,
    SnapshotSearchGeneName,
    SnapshotSearchInputs,
    SnapshotSearchParameter,
    SnapshotSearchPhenotype,
    SnapshotSearchTerm,
)
from .access_control import CurrentUser
from .analysis_reviews import scope_review_clause
from .clickhouse_family_genotypes import family_members_without_calls
from .clickhouse_family_phenotype import _affected_present_hpo
from .clickhouse_family_variants import get_family_small_variants_page, get_family_structural_variants_page
from .clickhouse_variant_storage import (
    get_family_small_variant_data_version,
    get_family_structural_variant_data_version,
    small_variant_data_version_being_written,
)
from .clinical_audit_service import audit_actor, lock_clinical_audit_chain, record_clinical_event
from .clinvar_coga import clinvar_coga_read
from .family_metadata_context import FamilyMetadataContext, fetch_family_metadata
from .family_package_flags import (
    IMPORT_UNFINISHED_KEY,
    STRUCTURAL_VARIANT_DATA,
    dataset_clickhouse_stores,
    pending_datasets,
    read_unfinished_entries,
)
from .family_package_jobs import active_import_job
from .family_structure_audit import read_structure_snapshot, structure_hash
from .family_variant_filters import StructuralVariantQueryFilters, parse_small_variant_sample_filter
from .family_variant_write_lock import try_share_family_variant_writes
from .gene_names import ReadGeneName, read_search_genes
from .hpo_admin_service import get_loaded_hpo_release
from .panel_use_audit import record_family_panel_use, stored_panel
from .small_variant_review_tags import list_small_variant_tag_definitions
from .stored_values import text_or_none
from .sv_known_cnv_regions import clinical_cnv_release
from .variant_list_sort import ListSort, SmallVariantSortColumn, StructuralVariantSortColumn
from .variant_prioritization import RANK_BY_COMBINED_SCORE, RankBy
from .variant_query_common import _parse_interval_regions, _split_gene_terms
from .variant_ranking_cache import _monarch_release

MARKED_ACTION = "search_marked"
REMOVED_ACTION = "marked_search_removed"
# The searches one analysis holds at most: a list its reader still reads.
MAX_MARKED_SEARCHES = 20
# The page the variant pages ask for. A search that pairs without ranking reads more candidates for
# a larger page, so another size would count otherwise than the page the analyst looks at.
_LIST_PAGE_SIZE = 100

BEING_WRITTEN = (
    "The family's variants are being written, or an import of them stopped part-way. "
    "Mark the search once the import is complete."
)
CHANGED_MEANWHILE = "The family's data or what this search reads changed while it ran. Mark the search again."
TOO_MANY = f"This analysis already holds {MAX_MARKED_SEARCHES} marked searches. Remove one first."
UNKNOWN = "Marked search not found"

# The query parameters the filters are read from, where the search names them otherwise.
_PARAMETER_OF: dict[str, str] = {
    "sample_filters": "sample_filter",
    "review_classifications": "classification",
    "review_tags": "review_tag",
    "exclude_review_tags": "exclude_review_tag",
    "chromosome": "chr",
    "variant_type": "type",
    "selected_samples": "sample",
    "region_flags": "region_flag",
}
_PARAMETER_NAMES: frozenset[str] = frozenset(get_args(MarkedSearchParameterName))
# What the SV search's filters hold beside the filters: its page, the tracks' region rule and the
# sort, which is marked as the list's order.
_NOT_SV_FILTERS = frozenset({"page", "page_size", "overlap", "sort"})

_COLUMNS = "id::text AS id, analysis, kind, name, search, variants_version, structure_hash, marked_by, marked_at"
_INSERT = text(
    f"""
    INSERT INTO marked_searches
        (family_id, analysis, kind, name, search, variants_version, structure_hash, marked_by, marked_at)
    VALUES (CAST(:family AS uuid), :analysis, :kind, :name, CAST(:search AS jsonb), :variants_version,
            :structure_hash, :marked_by, :marked_at)
    RETURNING {_COLUMNS}
    """
)
_DELETE = text(
    f"DELETE FROM marked_searches WHERE family_id = CAST(:family AS uuid) AND id = CAST(:id AS uuid) RETURNING {_COLUMNS}"
)


class _Read(NamedTuple):
    """What a search reads, as it stands: equal before and after it, or it is not marked."""

    inputs: SnapshotSearchInputs
    variants_version: str
    structure_hash: str


# --- The filters, as the server read them ---------------------------------------------------


def _values(name: str, value: Any) -> list[str]:
    """A filter's values as text; none for one that is not set."""
    if value is None or value is False:
        return []
    if isinstance(value, list):
        return [entry for item in value if (entry := str(item).strip())]
    if name in ("gene", "exclude_gene"):
        return _split_gene_terms(value)
    if name in ("intervals", "exclude_intervals"):
        return [f"{region.chr}:{region.start}-{region.end}" for region in _parse_interval_regions(value)]
    if value is True:
        return ["true"]
    if isinstance(value, float):
        # As it is typed: 20, not 20.0, and 0.00001, not 1e-05.
        return [format(Decimal(repr(value)).normalize(), "f")]
    return [entry] if (entry := str(value).strip()) else []


def search_filters(read: Mapping[str, Any]) -> list[SnapshotSearchParameter]:
    """The filters and the order a search read (``read``: its arguments), by the names of the list's
    query parameters, in their order. Refused (422) with a filter no variant page searches by."""
    set_filters = [
        (name, values)
        for key, value in read.items()
        if (values := _values(name := _PARAMETER_OF.get(key, key), value))
    ]
    if unknown := sorted(name for name, _ in set_filters if name not in _PARAMETER_NAMES):
        raise HTTPException(status_code=422, detail=f"A search with {', '.join(unknown)} is not marked.")
    return [SnapshotSearchParameter.model_validate({"name": name, "values": values}) for name, values in set_filters]


def _order(
    prioritize: bool,
    rank_by: RankBy,
    sort: ListSort[SmallVariantSortColumn] | ListSort[StructuralVariantSortColumn] | None,
) -> dict[str, Any]:
    """The order of the list, as its query names it: a ranking, or a column's."""
    return {
        "prioritize": prioritize,
        "rank_by": rank_by if prioritize and rank_by != RANK_BY_COMBINED_SCORE else None,
        "sort": sort.column if sort is not None else None,
        "order": ("desc" if sort.descending else "asc") if sort is not None else None,
    }


def _same_search(left: MarkedSearchContent, right: MarkedSearchContent) -> bool:
    """Whether two marks are of one search: the same filters and order, whatever they read."""
    return {entry.name: sorted(entry.values) for entry in left.filters} == {
        entry.name: sorted(entry.values) for entry in right.filters
    }


# --- What the search reads ------------------------------------------------------------------


def _variants_read(kind: MarkedSearchKind, filters: Sequence[SnapshotSearchParameter]) -> list[str]:
    """The stores of the family's variants the search reads: that of its kind, and the SVs' too for a
    small-variant search that asks for a second hit by one."""
    second_hit = any(entry.name == "require_sv_second_hit" for entry in filters)
    return [kind, STRUCTURAL_VARIANT_DATA] if second_hit else [kind]


async def _variants_version(assembly: str, family_uuid: str, stores: Sequence[str]) -> str:
    """The data version of the family's variants in the stores the search reads."""
    versions = [
        await get_family_structural_variant_data_version(assembly, family_uuid)
        if store == STRUCTURAL_VARIANT_DATA
        else await get_family_small_variant_data_version(assembly, family_uuid)
        for store in stores
    ]
    return " ".join(versions)


async def _partly_written(session: AsyncSession, family_uuid: str, stores: Sequence[str]) -> bool:
    """Whether an import, an upload or a deletion that began and did not finish left variants the
    search reads partly written or missing, as its mark on the family says (``import_unfinished``)."""
    metadata = await fetch_family_metadata(session, family_uuid)
    return any(
        not dataset_clickhouse_stores(dataset).isdisjoint(stores)
        for entry in read_unfinished_entries(metadata.get(IMPORT_UNFINISHED_KEY)).values()
        for dataset in pending_datasets(entry)
    )


async def _pedigree_hash(session: AsyncSession, family_uuid: str) -> str:
    return structure_hash(await read_structure_snapshot(session, family_uuid))


async def _phenotype(session: AsyncSession, context: FamilyMetadataContext) -> SnapshotSearchPhenotype:
    terms, labels = await _affected_present_hpo(session, context)
    hpo = await get_loaded_hpo_release(session) or {}
    return SnapshotSearchPhenotype(
        terms=[SnapshotSearchTerm(hpo_id=term, label=labels.get(term)) for term in sorted(terms)],
        hpo_release=text_or_none(hpo.get("release_version")),
        monarch_release=await _monarch_release(session),
    )


async def _tag_labels(
    session: AsyncSession, context: FamilyMetadataContext, tags: Sequence[str]
) -> dict[str, str]:
    if not tags:
        return {}
    definitions = await list_small_variant_tag_definitions(
        session,
        family_uuid=context.family_uuid,
        project_ids=context.project_ids,
        include_inactive=True,
        include_held_by_family=True,
    )
    return {definition.key: definition.label for definition in definitions if definition.key in tags}


def _gene_names(
    parameter: Literal["gene", "exclude_gene"], names: Sequence[ReadGeneName]
) -> list[SnapshotSearchGeneName]:
    return [
        SnapshotSearchGeneName(
            filter=parameter,
            name=read.name,
            state=read.state,
            genes=[SnapshotSearchGene(symbol=gene.symbol, hgnc_id=gene.hgnc_id) for gene in read.genes],
        )
        for read in names
    ]


async def _read(
    session: AsyncSession,
    context: FamilyMetadataContext,
    kind: MarkedSearchKind,
    filters: Sequence[SnapshotSearchParameter],
) -> _Read:
    """What the search reads now. Refused (409) while the family's variants are being written, and
    from here on no writer of them starts until the transaction ends."""
    assembly = context.assembly_name
    if assembly is None:
        raise HTTPException(status_code=409, detail="This family has no reference assembly, so it has no search to mark.")
    if await active_import_job(session, context.family_id) is not None or not await try_share_family_variant_writes(
        session, context.family_uuid
    ):
        raise HTTPException(status_code=409, detail=BEING_WRITTEN)
    stores = _variants_read(kind, filters)
    version = await _variants_version(assembly, context.family_uuid, stores)
    if small_variant_data_version_being_written(version) or await _partly_written(
        session, context.family_uuid, stores
    ):
        raise HTTPException(status_code=409, detail=BEING_WRITTEN)

    values = {entry.name: entry.values for entry in filters}
    genes = await read_search_genes(
        session,
        gene=", ".join(values.get("gene", [])),
        exclude_gene=", ".join(values.get("exclude_gene", [])),
        accessions=kind == "structural_variants",
    )
    small = kind == "small_variants"
    panel = await stored_panel(session, values["panel_id"][0]) if "panel_id" in values else None
    clinvar = (await clinvar_coga_read(session, context.assembly_name)).release if small else None
    persons = [
        list(context.people.samples_of(sample_filter.sample_name))
        for entry in (values.get("sample_filter", []) if small else [])
        if (sample_filter := parse_small_variant_sample_filter(entry)) is not None and sample_filter.person
    ]
    without_calls = await family_members_without_calls(context, source=values.get("source", [None])[0]) if small else []
    return _Read(
        inputs=SnapshotSearchInputs(
            assembly=assembly,
            panel=SnapshotGenePanel.model_validate(panel) if panel is not None else None,
            gene_names=[*_gene_names("gene", genes.included), *_gene_names("exclude_gene", genes.excluded)],
            clinvar_release=clinvar.isoformat() if clinvar is not None else None,
            clinical_cnvs=(
                await clinical_cnv_release(session, context.assembly_id)
                if {"keep_known_cnvs", "require_sv_second_hit"} & values.keys()
                else None
            ),
            phenotype=await _phenotype(session, context) if "prioritize" in values else None,
            same_person=persons,
            without_calls=without_calls,
            tag_labels=await _tag_labels(
                session, context, [*values.get("review_tag", []), *values.get("exclude_review_tag", [])]
            ),
        ),
        variants_version=version,
        structure_hash=await _pedigree_hash(session, context.family_uuid),
    )


def _content(
    page: VariantPage, filters: list[SnapshotSearchParameter], inputs: SnapshotSearchInputs
) -> MarkedSearchContent:
    """The search with what it returned: the page's own total, as exact as the page says it is."""
    counted = page.total if page.variant_total is None else page.variant_total
    count: Literal["exact", "more_than", "at_least"] = "exact"
    if page.total_is_estimated:
        count = "at_least"
        # One past the limit is counted to tell more from exactly the limit.
        if page.count_limit is not None and counted > page.count_limit:
            counted, count = page.count_limit, "more_than"
    return MarkedSearchContent(
        filters=filters,
        inputs=inputs,
        variants=counted,
        count=count,
        candidate_limit=page.candidate_limit if count == "at_least" else None,
        genes=page.gene_total,
        known_cnvs_unavailable=page.known_cnvs_unavailable,
    )


# --- Marking and removing ------------------------------------------------------------------


async def mark_small_variant_search(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    user: CurrentUser,
    name: str,
    filters: Mapping[str, Any],
    prioritize: bool,
    rank_by: RankBy,
    sort: ListSort[SmallVariantSortColumn] | None,
) -> MarkedSearchOut:
    """Mark the small-variant search with ``filters``, as the list's route read them, and commit."""

    async def search() -> VariantPage:
        clinvar = await clinvar_coga_read(session, context.assembly_name)
        return await get_family_small_variants_page(
            session,
            context=context,
            page=1,
            page_size=_LIST_PAGE_SIZE,
            prioritize=prioritize,
            rank_by=rank_by,
            clinvar_coga_release=clinvar.release,
            sort=sort,
            **filters,
        )

    read = search_filters({**filters, **_order(prioritize, rank_by, sort)})
    return await _mark(session, context, user, "small_variants", name, read, search)


async def mark_structural_variant_search(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    user: CurrentUser,
    name: str,
    filters: StructuralVariantQueryFilters,
    prioritize: bool,
    rank_by: RankBy,
) -> MarkedSearchOut:
    """Mark the SV search with ``filters``, its sort among them, and commit."""

    async def search() -> VariantPage:
        return await get_family_structural_variants_page(
            session,
            context=context,
            page=1,
            page_size=_LIST_PAGE_SIZE,
            filters=filters,
            prioritize=prioritize,
            rank_by=rank_by,
        )

    read = {
        **{
            field.name: getattr(filters, field.name) for field in fields(filters) if field.name not in _NOT_SV_FILTERS
        },
        **_order(prioritize, rank_by, filters.sort),
    }
    return await _mark(session, context, user, "structural_variants", name, search_filters(read), search)


async def _mark(
    session: AsyncSession,
    context: FamilyMetadataContext,
    user: CurrentUser,
    kind: MarkedSearchKind,
    name: str,
    filters: list[SnapshotSearchParameter],
    search: Callable[[], Awaitable[VariantPage]],
) -> MarkedSearchOut:
    read = await _read(session, context, kind, filters)
    # The panel goes on the family's clinical audit trail before it is applied, as for the list.
    panel_id = read.inputs.panel.panel_id if read.inputs.panel is not None else None
    await record_family_panel_use(session, context=context, panel_id=panel_id, user=user, search=kind)
    content = _content(await search(), filters, read.inputs)

    # The chain's lock: of two analysts who mark at once, the second reads the first one's mark.
    await lock_clinical_audit_chain(session, context.family_id)
    # The search may have ended the transaction that kept the writers out, so all it read is read
    # again, and kept from here to the commit.
    if await _read(session, context, kind, filters) != read:
        raise HTTPException(status_code=409, detail=CHANGED_MEANWHILE)
    held = await _marks(session, context)
    analysis = context.scope.review_analysis
    earlier = next(
        (
            mark["id"]
            for mark in held
            if (mark["analysis"], mark["kind"]) == (analysis, kind) and _same_search(_content_of(mark), content)
        ),
        None,
    )
    if earlier is None and len(held) >= MAX_MARKED_SEARCHES:
        raise HTTPException(status_code=409, detail=TOO_MANY)
    replaced = await _delete(session, context, earlier) if earlier is not None else None
    marked = (
        (
            await session.execute(
                _INSERT,
                {
                    "family": context.family_uuid,
                    "analysis": analysis,
                    "kind": kind,
                    "name": name,
                    "search": content.model_dump_json(),
                    "variants_version": read.variants_version,
                    "structure_hash": read.structure_hash,
                    "marked_by": audit_actor(user),
                    "marked_at": datetime.now(timezone.utc),
                },
            )
        )
        .mappings()
        .one()
    )
    await _record(
        session,
        context,
        user,
        action=MARKED_ACTION,
        summary=f"Search marked for the analysis: {name}",
        analysis=analysis,
        before=_audited(replaced) if replaced is not None else None,
        after=_audited(marked),
    )
    await session.commit()
    return _mark_out(marked, variants_changed=False, pedigree_changed=False)


async def remove_marked_search(
    session: AsyncSession, *, context: FamilyMetadataContext, user: CurrentUser, marked_id: str
) -> None:
    """Remove one of the family's marks, by its canonical UUID, and commit; 404 for one it does not
    hold."""
    await lock_clinical_audit_chain(session, context.family_id)
    removed = await _delete(session, context, marked_id)
    if removed is None:
        raise HTTPException(status_code=404, detail=UNKNOWN)
    await _record(
        session,
        context,
        user,
        action=REMOVED_ACTION,
        summary=f"Marked search removed: {removed['name']}",
        analysis=removed["analysis"],
        before=_audited(removed),
        after=None,
    )
    await session.commit()


async def _delete(session: AsyncSession, context: FamilyMetadataContext, marked_id: str) -> RowMapping | None:
    return (await session.execute(_DELETE, {"family": context.family_uuid, "id": marked_id})).mappings().first()


def _audited(mark: RowMapping) -> dict[str, Any]:
    """A mark as its audit event holds it."""
    return {
        "kind": mark["kind"],
        "name": mark["name"],
        "marked_by": mark["marked_by"],
        "marked_at": mark["marked_at"].isoformat(),
        **mark["search"],
    }


async def _record(
    session: AsyncSession,
    context: FamilyMetadataContext,
    user: CurrentUser,
    *,
    action: str,
    summary: str,
    analysis: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=None,
        actor=audit_actor(user),
        actor_id=user.id,
        action=action,
        summary=summary,
        before=before,
        after=after,
        # None for a mark every analysis reads, made while the family held none.
        metadata={"analysis": analysis or None},
    )


# --- Reading ---------------------------------------------------------------------------------


async def _marks(
    session: AsyncSession, context: FamilyMetadataContext, kind: MarkedSearchKind | None = None
) -> Sequence[RowMapping]:
    """The rows of the marks the analysis reads, of one kind or of both, the first marked first."""
    params: dict[str, Any] = {"family": context.family_uuid, "kind": kind}
    statement = f"""
        SELECT {_COLUMNS} FROM marked_searches
        WHERE family_id = CAST(:family AS uuid)
          AND {scope_review_clause(context.scope, params)}
          AND (CAST(:kind AS text) IS NULL OR kind = :kind)
        ORDER BY marked_at, id
    """
    return (await session.execute(text(statement), params)).mappings().all()


def _content_of(mark: RowMapping) -> MarkedSearchContent:
    return MarkedSearchContent.model_validate(mark["search"])


def _mark_out(mark: RowMapping, *, variants_changed: bool, pedigree_changed: bool) -> MarkedSearchOut:
    return MarkedSearchOut(
        **mark["search"],
        id=mark["id"],
        kind=mark["kind"],
        name=mark["name"],
        marked_by=mark["marked_by"],
        marked_at=mark["marked_at"].isoformat(),
        variants_changed=variants_changed,
        pedigree_changed=pedigree_changed,
    )


async def read_marked_searches(
    session: AsyncSession, context: FamilyMetadataContext, *, kind: MarkedSearchKind | None = None
) -> list[MarkedSearchOut]:
    """The searches marked for the analysis the context reads, of one kind or of both, the first
    marked first, each with whether the family's variants or its pedigree changed since."""
    marks = await _marks(session, context, kind)
    if not marks:
        return []
    pedigree = await _pedigree_hash(session, context.family_uuid)
    listed = []
    for mark in marks:
        content = _content_of(mark)
        version = await _variants_version(
            content.inputs.assembly, context.family_uuid, _variants_read(mark["kind"], content.filters)
        )
        listed.append(
            _mark_out(
                mark,
                variants_changed=version != mark["variants_version"],
                pedigree_changed=pedigree != mark["structure_hash"],
            )
        )
    return listed


async def marked_searches_record(session: AsyncSession, context: FamilyMetadataContext) -> SnapshotMarkedSearches:
    """The signed record's section: the marks of the analysis signed out, as they read now."""
    return SnapshotMarkedSearches(
        searches=[
            SnapshotMarkedSearch.model_validate(mark.model_dump(exclude={"id"}))
            for mark in await read_marked_searches(session, context)
        ]
    )
