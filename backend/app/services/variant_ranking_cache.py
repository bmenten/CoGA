"""Per-family cache of the phenotype-prioritised small-variant ranking.

The prioritised default view (Phenotype-priority preset + Mendeliome panel) costs ~10s
to compute, dominated by per-gene phenotype scoring against Monarch. This caches the
ranked order keyed by an ``inputs_hash`` — a digest of the query filters plus the mutable
inputs that change the ranking:

- the family's small-variant data, as the storage-level data version the caller reads
  from ClickHouse (``get_family_small_variant_data_version``) — every insert, delete or
  re-import of the family's variants changes it, whatever code path made the change. While a
  write of the family's rows runs, no ranking is stored (``store_ranking``): the version then
  marks the family as being written, and a ranking of part of its rows is not kept. A
  search with the callset recurrence filter reads every family's rows, and so also the
  assembly's settled version (``get_assembly_small_variant_settled_version``), which
  another family's write moves when a step of it ends, not per insert batch;
- affected HPO terms, pedigree/affected status and the gene panel's version: its own
  version, which every change of the genes or regions it holds raises (an edit, a
  Mendeliome rebuild, a PanelApp import), and its source's release (``external_version``);
- the genes and regions the query applied: the panel's (``panel_members_digest``), the
  intervals it keeps to, and the intervals and gene loci it leaves out. A gene's loci are
  read from the gene reference when the query runs, so a reload that moves a gene changes
  them while every version and filter stays as it was;
- the reference data the scores read: Monarch release, the HPO ontology loaded (its
  release and import time, as the signed record reads it), the gene-constraint table
  (gene_info) for the family's assembly and the current list of genes known for incomplete
  penetrance;
- the family's SVs that count as a second hit, by gene (``counted_second_hits``), which decide
  the pairs with an SV and their weight. Not what they were read from: a new SV data version, gene
  reference, review of an SV or family with the same SV changes the key where it changes them, and
  leaves a ranking it cannot touch in use;
- the scoring-algorithm version.

Any change flips ``inputs_hash``, so an exact hit is never a ranking computed on other
inputs. ``base_hash`` leaves the panel out, so that a narrower panel can be served from a
broader cached ranking (see ``compute_ranking_hashes``); the row records what its panel
held (``provenance.panel_members``), and is used for another panel only while its own
panel holds exactly that, and only when it holds every variant the other panel
reaches and ranks them as that panel's own computation would (the
caller checks both).

A background warm recomputes a family's ranking after an edit; one runs per family at a time,
with one more waiting (``one_ranking_warm_at_a_time``).

This module owns only the hash + Postgres cache rows and the warm's turn; the (de)serialisation of variant
records is done by the caller (clickhouse_family_ranking) which holds those helpers.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import asdict, dataclass, field, is_dataclass
from datetime import date
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.sql import canonical_uuid
from .clickhouse_variant_storage import small_variant_data_version_being_written
from .family_metadata_context import FamilyMetadataContext
from .gene_penetrance import current_gene_penetrance_list
from .hash_chain import canonical_hash
from .hpo_service import get_loaded_hpo_release
from .sv_second_hit_partners import SecondHitReading

# Bump when the scoring or ranking logic changes, which variants a filter keeps, or what a
# cached ranking's entry holds, so the rankings cached under the old logic are ignored. A change
# to what the hash covers needs no bump: the hashed payload itself changes, so no row cached
# under the old payload can match.
_ALGORITHM_VERSION = "19"
# Keep only the few most-recent distinct query signatures per family.
_MAX_CACHE_ROWS_PER_FAMILY = 6
_MAX_CONCURRENT_RANKING_WARMS = 4


@dataclass(slots=True)
class _FamilyWarmSlot:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiting: int = 0
    active: int = 0


_warm_slots_by_loop: dict[int, dict[str, _FamilyWarmSlot]] = {}
_warm_semaphores_by_loop: dict[int, asyncio.Semaphore] = {}


def _loop_warm_state() -> tuple[dict[str, _FamilyWarmSlot], asyncio.Semaphore]:
    loop_id = id(asyncio.get_running_loop())
    slots = _warm_slots_by_loop.get(loop_id)
    if slots is None:
        slots = {}
        _warm_slots_by_loop[loop_id] = slots
    sem = _warm_semaphores_by_loop.get(loop_id)
    if sem is None:
        sem = asyncio.Semaphore(_MAX_CONCURRENT_RANKING_WARMS)
        _warm_semaphores_by_loop[loop_id] = sem
    return slots, sem


def canonical_filters(filters: Any) -> dict[str, Any]:
    """The ranking-relevant filter fields (pagination removed) — used for the hash and
    to replay the query during background warming — as JSON holds them: a ranking stores them
    in its provenance (``store_ranking``). A date (CoGA's ClinVar release) is its ISO text,
    which is also how the hash writes it."""
    data = asdict(filters) if is_dataclass(filters) and not isinstance(filters, type) else dict(filters)
    # Pagination doesn't change the ranking — the whole order is cached.
    data.pop("page", None)
    data.pop("page_size", None)
    return {key: value.isoformat() if isinstance(value, date) else value for key, value in data.items()}


async def _pedigree_signature(session: AsyncSession, context: FamilyMetadataContext) -> Any:
    """The pedigree the ranking is computed on, as the loaded context holds it: each
    member's role, sex (the X-linked rules read it, in the segregation and in what a carrier
    screen keeps), affected and clinical status, and the relationships.

    Not the family's latest ``structure_hash``: read after the context, a pedigree edit
    committed between the two reads would store a ranking computed on the old pedigree under
    the new pedigree's key, served to every later request on the new pedigree.
    """
    del session  # what the ranking reads is the context's, not the database's latest
    samples = sorted(
        (
            {
                "id": row.get("sample_id"),
                "role": row.get("role"),
                "sex": row.get("sex"),
                "clinical_status": row.get("clinical_status"),
            }
            for row in (getattr(context, "sample_rows", None) or [])
        ),
        key=lambda entry: str(entry["id"]),
    )
    return {
        "affected": sorted(getattr(context, "affected_sample_names", None) or []),
        "samples": samples,
        "relationships": sorted(
            (json.dumps(row, sort_keys=True, default=str) for row in (context.relationship_rows or [])),
        ),
    }


async def _panel_version(session: AsyncSession, panel_id: str | None) -> str | None:
    panel_uuid = canonical_uuid(panel_id)
    if panel_uuid is None:
        return None
    row = (
        await session.execute(
            text("SELECT version, external_version FROM gene_panels WHERE id = CAST(:id AS uuid)"),
            {"id": panel_uuid},
        )
    ).mappings().first()
    if not row:
        return None
    return f"{row['version']}:{row['external_version'] or ''}"


async def _monarch_release(session: AsyncSession) -> str | None:
    release = (
        await session.execute(text("SELECT max(release_version) FROM monarch_gene_disease"))
    ).scalar()
    return str(release) if release else None


async def _reference_versions(session: AsyncSession, context: FamilyMetadataContext) -> dict[str, Any]:
    """The reference data the scores read, beyond Monarch.

    Phenotype similarity uses the HPO ontology (information content, ancestors), the variant
    score uses gene constraint (pLI / missense-Z) from ``gene_info``, and its segregation weight
    the current list of genes known for incomplete penetrance. A refresh of any of them can
    reorder the ranking without any family input changing.

    The ontology is the one loaded, read as the signed record reads it
    (``get_loaded_hpo_release``): its release, and when it was imported, which tells two
    imports apart when neither recorded a release. ``max(release_version)`` would name a
    later release after an older one is re-imported, or after an import without one, so
    rankings computed on another ontology would stay hits.
    """
    loaded = await get_loaded_hpo_release(session) or {}
    gene_info_updated_at = (
        await session.execute(
            text(
                "SELECT max(updated_at) FROM gene_info WHERE assembly_id = CAST(:assembly_id AS uuid)"
            ),
            {"assembly_id": context.assembly_id},
        )
    ).scalar()
    penetrance_list = await current_gene_penetrance_list(session)
    return {
        "hpo_release": loaded.get("release_version"),
        "hpo_imported_at": loaded.get("imported_at"),
        "gene_info_updated_at": gene_info_updated_at,
        "gene_penetrance_list": penetrance_list["id"] if penetrance_list is not None else None,
    }


def _region_keys(regions: Iterable[Any] | None) -> list[list[Any]]:
    """Regions as sorted ``[chr, start, end]`` triples, each once: the same regions read
    in another order are the same input."""
    keys = {(str(region.chr), int(region.start), int(region.end)) for region in regions or ()}
    return [list(key) for key in sorted(keys)]


def panel_members_digest(constraints: Any) -> str | None:
    """A digest of the genes and regions a panel filter applied; None without a panel.

    A cached ranking records this of its panel, rather than the panel's version alone. The
    regions hold each gene's loci, which the query reads from the gene reference when it
    runs: a reload that moves a gene changes them, and no version with them. And the
    version is read apart from the genes, so an edit committed between the two reads would
    pair one version with another version's genes.
    """
    genes = sorted({str(gene) for gene in getattr(constraints, "genes", None) or () if str(gene).strip()})
    regions = _region_keys(getattr(constraints, "regions", None))
    if not genes and not regions:
        return None
    return canonical_hash({"genes": genes, "regions": regions})


def counted_second_hits(second_hits: SecondHitReading) -> str | None:
    """A digest of all a pair with an SV is read from beside the small variant: the SVs that count as a
    second hit in each gene, each with its place, its copy change and every member's call. None when
    the SVs could not be read: a ranking made without them serves only a request that cannot read
    them either."""
    if second_hits.unavailable:
        return None
    return canonical_hash(
        [
            {
                "gene": gene,
                "copy_change": sv.copy_change,
                "id": sv.record.variant_id,
                "type": sv.record.sv_type,
                "source": sv.record.source,
                "place": [sv.record.chr, sv.record.start, sv.record.end],
                "calls": [asdict(call) for call in sv.record.calls],
                "relative_calls": [asdict(call) for call in sv.record.relative_calls],
            }
            for gene, svs in second_hits.svs.items()
            for sv in svs
            if sv.not_counted is None
        ]
    )


async def compute_ranking_hashes(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    filters: Any,
    patient_terms: Any,
    variant_data_version: str | None = None,
    review_variant_ids: Any = None,
    excluded_review_variant_ids: Any = None,
    include_review_filter_active: bool = False,
    panel_members: str | None = None,
    include_regions: Iterable[Any] = (),
    exclude_regions: Iterable[Any] = (),
    exclude_gene_regions: Iterable[Any] = (),
    exclude_gene_terms: Iterable[str] = (),
    second_hits: SecondHitReading,
) -> tuple[str, str]:
    """Return ``(inputs_hash, base_hash)``.

    ``inputs_hash`` is the exact cache key. ``base_hash`` digests every input EXCEPT the
    gene panel, so all panels over the same family/phenotype/filters share it — that lets
    a narrower panel be served from a broader cached (superset) ranking.

    ``variant_data_version`` is the small-variant data version from storage of what the
    search reads: the family's (``get_family_small_variant_data_version``), or the assembly's
    with the callset recurrence filter; both hashes cover it, so a ranking over different
    variant data is never a hit, exact or superset.

    The rest is what the query applied, as the ranking hands it to the variant fetch:
    ``panel_members`` (``panel_members_digest`` of the panel's genes and regions) in the
    exact key, and in both keys the regions it keeps to (the intervals), and the regions
    and genes it leaves out (``exclude_gene`` resolved to loci and names). A gene's loci
    come from the gene reference, not from the filters, so a reload that moves the gene
    would otherwise leave both keys as they were. A gene filter applies no loci: it keeps
    the variants annotated with the gene.
    """
    # Review-tag filters are resolved to variant-id sets outside the filter object, so
    # they must be folded into the hash or two otherwise-identical queries would collide.
    review_signature = {
        "active": bool(include_review_filter_active),
        "include": sorted({str(v) for v in (review_variant_ids or [])}),
        "exclude": sorted({str(v) for v in (excluded_review_variant_ids or [])}),
    }
    canonical = canonical_filters(filters)
    panel_agnostic_filters = {key: value for key, value in canonical.items() if key != "panel_id"}
    # The analysis the family is read for, of a family with several (analysis_scope.py): its
    # callsets and members are what the ranking read, so a ranking of one analysis is never
    # served for another.
    scope = context.scope
    common = {
        "algorithm": _ALGORITHM_VERSION,
        "analysis": {
            "analysis": scope.analysis,
            "left_out_sources": sorted(scope.left_out_sources("small_variants")),
            "left_out_members": sorted(scope.left_out_members),
        },
        "assembly": context.assembly_name,
        "variant_data": variant_data_version,
        "review": review_signature,
        "hpo": sorted({str(term) for term in (patient_terms or [])}),
        "pedigree": await _pedigree_signature(session, context),
        "monarch_release": await _monarch_release(session),
        "reference": await _reference_versions(session, context),
        "scope": {
            "include_regions": _region_keys(include_regions),
            "exclude_regions": _region_keys(exclude_regions),
            "exclude_gene_regions": _region_keys(exclude_gene_regions),
            "exclude_gene_terms": sorted({str(term) for term in exclude_gene_terms or ()}),
        },
        "second_hits": counted_second_hits(second_hits),
    }
    panel_version = await _panel_version(session, getattr(filters, "panel_id", None))
    inputs_hash = canonical_hash(
        {
            **common,
            "filters": canonical,
            "panel_version": panel_version,
            "panel_members": panel_members,
        }
    )
    base_hash = canonical_hash({**common, "filters": panel_agnostic_filters})
    return inputs_hash, base_hash


async def get_cached_ranking(
    session: AsyncSession, *, family_uuid: str, inputs_hash: str
) -> dict[str, Any] | None:
    row = (
        await session.execute(
            text(
                """
                SELECT total, total_is_estimated, ranking_truncated, ranking,
                       provenance, computed_at
                FROM family_variant_ranking_cache
                WHERE family_id = CAST(:family_uuid AS uuid) AND inputs_hash = :inputs_hash
                """
            ),
            {"family_uuid": family_uuid, "inputs_hash": inputs_hash},
        )
    ).mappings().first()
    return dict(row) if row else None


async def store_ranking(
    session: AsyncSession,
    *,
    family_uuid: str,
    inputs_hash: str,
    variant_data_version: str | None,
    total: int,
    total_is_estimated: bool,
    ranking_truncated: bool,
    ranking: list[dict[str, Any]],
    provenance: dict[str, Any] | None = None,
    base_hash: str | None = None,
    panel_id: str | None = None,
) -> None:
    """Cache a ranking under ``inputs_hash``; not one computed while the family's rows were
    being written (``variant_data_version``, as :func:`compute_ranking_hashes` took it), whose
    key no later read gives anyway."""
    if small_variant_data_version_being_written(variant_data_version):
        return
    await session.execute(
        text(
            """
            INSERT INTO family_variant_ranking_cache
                (family_id, inputs_hash, base_hash, panel_id, total, total_is_estimated,
                 ranking_truncated, ranking, provenance, computed_at)
            VALUES
                (CAST(:family_uuid AS uuid), :inputs_hash, :base_hash, :panel_id, :total,
                 :estimated, :truncated, CAST(:ranking AS jsonb), CAST(:provenance AS jsonb),
                 now())
            ON CONFLICT (family_id, inputs_hash) DO UPDATE SET
                base_hash = EXCLUDED.base_hash,
                panel_id = EXCLUDED.panel_id,
                total = EXCLUDED.total,
                total_is_estimated = EXCLUDED.total_is_estimated,
                ranking_truncated = EXCLUDED.ranking_truncated,
                ranking = EXCLUDED.ranking,
                provenance = EXCLUDED.provenance,
                computed_at = now()
            """
        ),
        {
            "family_uuid": family_uuid,
            "inputs_hash": inputs_hash,
            "base_hash": base_hash,
            "panel_id": panel_id,
            "total": total,
            "estimated": total_is_estimated,
            "truncated": ranking_truncated,
            "ranking": json.dumps(ranking),
            "provenance": json.dumps(provenance or {}),
        },
    )
    # Keep the cache bounded — drop all but the most recent signatures per family.
    await session.execute(
        text(
            """
            DELETE FROM family_variant_ranking_cache
            WHERE family_id = CAST(:family_uuid AS uuid)
              AND id NOT IN (
                  SELECT id FROM family_variant_ranking_cache
                  WHERE family_id = CAST(:family_uuid AS uuid)
                  ORDER BY computed_at DESC
                  LIMIT :keep
              )
            """
        ),
        {"family_uuid": family_uuid, "keep": _MAX_CACHE_ROWS_PER_FAMILY},
    )
    await session.commit()


async def find_superset_candidates(
    session: AsyncSession, *, family_uuid: str, base_hash: str
) -> list[dict[str, Any]]:
    """Complete (non-truncated) cached rankings over the same panel-agnostic inputs.

    Any of these can serve a narrower panel whose genes it covers, while its own panel
    holds what its ``provenance`` records it held, and when it holds every variant of the
    narrower panel with the segregation the narrower panel gives them (the caller,
    ``_serve_subpanel_from_superset``, checks). Largest first, so the broadest superset
    (e.g. a no-panel all-genes ranking) is preferred.

    Without their rankings: the caller reads a candidate's (``get_cached_ranking``, by its
    ``inputs_hash``) once its panel passes, so a candidate on another panel costs no read of
    a ranking that can hold thousands of variants.
    """
    rows = (
        await session.execute(
            text(
                """
                SELECT inputs_hash, panel_id, total, total_is_estimated, ranking_truncated,
                       provenance, computed_at
                FROM family_variant_ranking_cache
                WHERE family_id = CAST(:family_uuid AS uuid)
                  AND base_hash = :base_hash
                  AND ranking_truncated = FALSE
                ORDER BY total DESC
                """
            ),
            {"family_uuid": family_uuid, "base_hash": base_hash},
        )
    ).mappings().all()
    return [dict(row) for row in rows]


async def clear_family_ranking_cache(session: AsyncSession, family_uuid: str) -> None:
    await session.execute(
        text(
            "DELETE FROM family_variant_ranking_cache WHERE family_id = CAST(:family_uuid AS uuid)"
        ),
        {"family_uuid": family_uuid},
    )
    await session.commit()


async def one_ranking_warm_at_a_time(family_uuid: str, warm: Callable[[], Awaitable[None]]) -> bool:
    """Run ``warm``, a background warm of the family's ranking, unless another warm already
    waits to run; return whether it ran.

    Each HPO term, member or pedigree edit asks for a warm. One runs per family at a time and
    at most one more waits for it, bounded globally by ``_MAX_CONCURRENT_RANKING_WARMS``,
    without holding Postgres pool connections open across the Monarch/ClickHouse computation.
    """
    slots, sem = _loop_warm_state()
    slot = slots.get(family_uuid)
    if slot is None:
        slot = _FamilyWarmSlot()
        slots[family_uuid] = slot
    if slot.waiting >= 1:
        return False
    slot.waiting += 1
    slot.active += 1
    try:
        async with slot.lock:
            slot.waiting -= 1
            async with sem:
                await warm()
    finally:
        slot.active -= 1
        if slot.active == 0 and slots.get(family_uuid) is slot:
            slots.pop(family_uuid, None)
    return True
