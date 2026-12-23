"""Scope resolution, visible members, review bridging, annotation display, and carrier drill-down."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..core.sql import uuid_list_bindparam, uuid_values
from ..schemas import (
    VariantCarrierFamilyGroupOut,
    VariantCarrierSampleOut,
    VariantCarriersOut,
    VariantExplorerAssemblyOut,
)
from .access_control import CurrentUser, has_superuser_rights, user_metadata_project_ids
from .analysis_reviews import review_in_effect_sql
from .clickhouse_variant_ids import _small_table_name, _xpos
from .clinvar_coga import clinvar_coga_read
from .family_purpose import COUNTED_FAMILY
from .genotypes import HOM_ALT, classify_genotype
from .review_pg_utils import _as_utc, review_class_filter, review_class_label, review_class_label_sql
from .same_individual import person_of
from .variant_carrier_state import same_individual_links
from .variant_explorer_filters import (
    ExplorerScope,
    GlobalVariantFilters,
    _COLUMN_KEYS_AT_ONCE,
    _IMPACT_RANK,
    _MAX_TAG_FILTER_VARIANT_IDS,
    _ShownMember,
    _carriers_table,
    _gt_is_carrier,
    _gt_is_het,
    _gt_is_hom,
    _phenotype_summary,
    _shown_call,
    _shown_calls,
)
from .variant_query_common import IMPUTED_SMALL_VARIANT_SOURCES, _chromosome_options


# Scope resolution                                                            #
# --------------------------------------------------------------------------- #


async def _accessible_project_rows(session: AsyncSession, user: CurrentUser) -> list[dict[str, Any]]:
    """Return one row per project the user can access, with assembly metadata."""

    base_query = """
        SELECT
            p.id::text AS project_id,
            a.id::text AS assembly_id,
            a.assembly_name,
            a.version,
            sp.name AS species_name
        FROM projects p
        JOIN assemblies a ON a.id = p.assembly_id
        LEFT JOIN species sp ON sp.id = p.species_id
    """
    if has_superuser_rights(user):
        result = await session.execute(text(base_query))
    else:
        project_ids = user_metadata_project_ids(user)
        if not project_ids:
            return []
        result = await session.execute(
            text(base_query + " WHERE p.id IN :project_ids").bindparams(
                uuid_list_bindparam("project_ids")
            ),
            {"project_ids": uuid_values(project_ids)},
        )
    return [dict(row) for row in result.mappings().all()]


async def list_explorer_assemblies(
    session: AsyncSession, user: CurrentUser
) -> list[VariantExplorerAssemblyOut]:
    rows = await _accessible_project_rows(session, user)
    by_assembly: dict[str, VariantExplorerAssemblyOut] = {}
    for row in rows:
        assembly_id = row["assembly_id"]
        entry = by_assembly.get(assembly_id)
        if entry is None:
            by_assembly[assembly_id] = VariantExplorerAssemblyOut(
                assembly_id=assembly_id,
                assembly_name=row["assembly_name"],
                version=row.get("version"),
                species_name=row.get("species_name"),
                project_count=1,
            )
        else:
            entry.project_count += 1
    # Most projects first, then name.
    return sorted(
        by_assembly.values(),
        key=lambda item: (-item.project_count, item.assembly_name),
    )


def _escape_like_prefix(value: str) -> str:
    """Escape LIKE metacharacters so user input matches literally as a prefix."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"{escaped.lower()}%"


async def list_explorer_samples(
    session: AsyncSession,
    user: CurrentUser,
    assembly_id: str | None = None,
    *,
    q: str | None = None,
    limit: int = 50,
) -> list[str]:
    """The IDs of the samples the user's families show (optionally of one assembly's
    projects and matching a case-insensitive prefix ``q``), bounded by ``limit``.

    Powers the per-sample genotype filter picker. A member taken out of its family is not
    listed: the filter keeps nothing for it.
    """

    rows = await _accessible_project_rows(session, user)
    if assembly_id:
        project_ids = sorted({row["project_id"] for row in rows if row["assembly_id"] == assembly_id})
    else:
        project_ids = sorted({row["project_id"] for row in rows})
    if not project_ids:
        return []
    query_text = (q or "").strip()
    bounded_limit = max(1, min(int(limit), 500))
    prefix_clause = "AND LOWER(s.sample_id) LIKE :prefix ESCAPE '\\'" if query_text else ""
    params: dict[str, Any] = {
        "project_ids": uuid_values(project_ids),
        "limit": bounded_limit,
    }
    if query_text:
        params["prefix"] = _escape_like_prefix(query_text)
    result = await session.execute(
        text(
            f"""
            SELECT DISTINCT s.sample_id, LOWER(s.sample_id) AS sort_key
            FROM family_members fm
            JOIN samples s ON s.id = fm.sample_id
            JOIN families f ON f.id = fm.family_id
            WHERE fm.active
              AND {COUNTED_FAMILY}
              AND EXISTS (
                  SELECT 1 FROM family_projects fp
                  WHERE fp.family_id = fm.family_id AND fp.project_id IN :project_ids
              )
              {prefix_clause}
            ORDER BY sort_key, s.sample_id
            LIMIT :limit
            """
        ).bindparams(uuid_list_bindparam("project_ids")),
        params,
    )
    return [str(row["sample_id"]) for row in result.mappings().all()]


async def resolve_scope(
    session: AsyncSession, user: CurrentUser, assembly_id: str | None
) -> ExplorerScope | None:
    """Resolve the assembly + accessible project GUIDs for a request.

    Returns ``None`` when the user has no accessible projects (or none for the
    requested assembly), which the caller renders as an empty result set.
    """

    rows = await _accessible_project_rows(session, user)
    if not rows:
        return None

    if assembly_id is None:
        # Default to the assembly carrying the most accessible projects, breaking ties
        # deterministically by assembly_name then assembly_id.
        counts: dict[str, int] = {}
        name_by_id: dict[str, str] = {}
        for row in rows:
            aid = row["assembly_id"]
            counts[aid] = counts.get(aid, 0) + 1
            name_by_id.setdefault(aid, str(row.get("assembly_name") or ""))
        assembly_id = min(counts, key=lambda key: (-counts[key], name_by_id[key], key))

    scoped = [row for row in rows if row["assembly_id"] == assembly_id]
    if not scoped:
        return None
    return ExplorerScope(
        assembly_id=assembly_id,
        assembly_name=scoped[0]["assembly_name"],
        project_ids=sorted({row["project_id"] for row in scoped}),
        clinvar_coga=await clinvar_coga_read(session, scoped[0]["assembly_name"]),
    )




async def _shown_members(session: AsyncSession, project_ids: Sequence[str]) -> list[_ShownMember]:
    """The active members of every patient family of ``project_ids`` (``family_purpose``: the
    Explorer counts the lab's patients, as every recurrence does): the samples the family page
    shows (``build_family_metadata_context`` reads a family's ``family_members`` that are
    active). A member taken out of the family (a structure edit's ``remove_members``) keeps
    its calls in the family's rows until its data is cleared; it is no longer one."""
    if not project_ids:
        return []
    result = await session.execute(
        text(
            f"""
            SELECT
                fm.family_id::text AS family_uuid,
                s.sample_id,
                s.id::text AS sample_uuid,
                fm.role,
                fm.clinical_status
            FROM family_members fm
            JOIN samples s ON s.id = fm.sample_id
            JOIN families f ON f.id = fm.family_id
            WHERE fm.active
              AND {COUNTED_FAMILY}
              AND EXISTS (
                  SELECT 1 FROM family_projects fp
                  WHERE fp.family_id = fm.family_id AND fp.project_id IN :project_ids
              )
            ORDER BY fm.family_id, s.sample_id
            """
        ).bindparams(uuid_list_bindparam("project_ids")),
        {"project_ids": uuid_values(list(project_ids))},
    )
    return [
        _ShownMember(
            family_uuid=str(row["family_uuid"]),
            sample_id=str(row["sample_id"]),
            sample_uuid=str(row["sample_uuid"]),
            role=row.get("role"),
            phenotype_summary=_phenotype_summary(row["clinical_status"]),
        )
        for row in result.mappings().all()
    ]



# --------------------------------------------------------------------------- #
# Postgres review (tag / classification) bridge                               #
# --------------------------------------------------------------------------- #

# The sort key of a review without a save time (none in Postgres: the column is NOT NULL).
_NO_TIME = datetime.min.replace(tzinfo=timezone.utc)


async def _variant_ids_matching_reviews(
    session: AsyncSession,
    *,
    project_ids: Sequence[str],
    classifications: Sequence[str],
    tags: Sequence[str],
    limit: int,
) -> tuple[list[str], bool]:
    """variant_id strings tagged/classified in any accessible patient family, in a review of any of
    its analyses (``analysis_reviews.review_in_effect_sql``), and whether more matched than
    ``limit``.

    At most ``limit`` ids, the first in variant_id order, so a capped list is the same
    list on every request; the query reads one row more to know whether more matched.

    A classification keeps a review, or its compound-het pair review, by the class it shows,
    as the family search's filter does (``list_matching_small_variant_review_ids``):
    the rule ``review_shows_class``, here in SQL (``review_class_label_sql``), so the Explorer
    keeps exactly the variants a family search keeps in some family. Whatever the case:
    Postgres's lower() and Python's agree on the class labels and words.
    """

    classifications = review_class_filter(classifications)
    tags = [value.strip() for value in tags if str(value).strip()]
    if not classifications and not tags:
        return [], False

    clauses = [
        COUNTED_FAMILY,
        "r.variant_id IS NOT NULL",
        "r.variant_id <> ''",
        "fp.project_id IN :project_ids",
        # Each analysis's review of the variant, and the shared one an analysis reads.
        review_in_effect_sql("r", "small_variant_reviews"),
    ]
    params: dict[str, Any] = {
        "project_ids": uuid_values(list(project_ids)),
        "limit": int(limit) + 1,
    }
    bind_params = [uuid_list_bindparam("project_ids")]

    if classifications:
        shown, label_params = review_class_label_sql("r.classification", "r.tags")
        pair_shown, _same_params = review_class_label_sql(
            "r.compound_het_classification", "r.compound_het_tags"
        )
        clauses.append(
            f"(lower({shown}) IN :classifications OR lower({pair_shown}) IN :classifications)"
        )
        params.update(label_params)
        params["classifications"] = classifications
        bind_params.append(bindparam("classifications", expanding=True))
    if tags:
        clauses.append(
            "(EXISTS (SELECT 1 FROM jsonb_array_elements_text(r.tags) AS t WHERE t IN :tags)"
            " OR EXISTS ("
            "SELECT 1 FROM jsonb_array_elements_text(r.compound_het_tags) AS t WHERE t IN :tags))"
        )
        params["tags"] = tags
        bind_params.append(bindparam("tags", expanding=True))

    query = text(
        f"""
        SELECT DISTINCT r.variant_id
        FROM small_variant_reviews r
        JOIN families f ON f.id = r.family_id
        JOIN family_projects fp ON fp.family_id = r.family_id
        WHERE {' AND '.join(clauses)}
        ORDER BY r.variant_id
        LIMIT :limit
        """
    ).bindparams(*bind_params)
    result = await session.execute(query, params)
    rows = result.all()
    variant_ids = dict.fromkeys(
        str(row[0]).strip() for row in rows[:limit] if str(row[0] or "").strip()
    )
    return list(variant_ids), len(rows) > limit


async def _review_filter_variant_ids(
    session: AsyncSession, scope: ExplorerScope, filters: GlobalVariantFilters
) -> tuple[list[str] | None, bool]:
    """The review (tag/classification) filter as a variant_id allow-list, and whether more
    variants matched it than the list holds.

    The list is None without a review filter and [] when the filter matches nothing. It
    holds at most ``_MAX_TAG_FILTER_VARIANT_IDS`` ids (an extreme tag set would blow up
    the IN clause); past that a search through it can miss matches, which the export
    reports.
    """
    if not filters.has_review_filter():
        return None, False
    return await _variant_ids_matching_reviews(
        session,
        project_ids=scope.project_ids,
        classifications=filters.classifications,
        tags=filters.review_tags,
        limit=_MAX_TAG_FILTER_VARIANT_IDS,
    )


async def _review_display_map(
    session: AsyncSession,
    *,
    project_ids: Sequence[str],
    variant_ids: Sequence[str],
) -> dict[str, dict[str, Any]]:
    """Per variant_id: the union of its reviews' tags, the class each review shows with that
    review's classification text as stored (``classification_texts``, in the same order), and
    the latest review time, across the families of ``project_ids`` and each family's analyses
    (``analysis_reviews.review_in_effect_sql``: every analysis's own review, and a shared review
    an analysis reads).

    Each review shows its class as the family page reads it (``review_class_label``): a
    review classified by its class tag alone shows that class. Its own class comes
    before its compound-het pair's, and the reviews are taken saved last first, then by
    family id, whatever order the rows come in: of two reviews of the same class
    ``_most_severe`` keeps the first, so the class shown does not depend on row order.
    """

    variant_ids = [str(value).strip() for value in variant_ids if str(value).strip()]
    if not variant_ids or not project_ids:
        return {}

    # The ids go as one array parameter, not an expanding IN (one parameter per id): an
    # export hydrates up to 50,001 rows, and asyncpg refuses a statement with more than
    # 32,767 parameters, which failed every export of a larger result.
    query = text(
        """
        SELECT
            r.variant_id,
            r.family_id::text AS family_id,
            r.analysis,
            r.classification,
            r.tags,
            r.compound_het_classification,
            r.compound_het_tags,
            r.updated_at
        FROM small_variant_reviews r
        JOIN families f ON f.id = r.family_id
        JOIN family_projects fp ON fp.family_id = r.family_id
        WHERE {counted}
          AND fp.project_id IN :project_ids
          AND r.variant_id = ANY(CAST(:variant_ids AS text[]))
          AND {in_effect}
        ORDER BY r.variant_id, r.updated_at DESC, r.family_id, r.analysis
        """.format(counted=COUNTED_FAMILY, in_effect=review_in_effect_sql("r", "small_variant_reviews"))
    ).bindparams(uuid_list_bindparam("project_ids"))
    result = await session.execute(
        query,
        {"project_ids": uuid_values(list(project_ids)), "variant_ids": variant_ids},
    )

    aggregated: dict[str, dict[str, Any]] = {}
    for row in _in_review_order(result.mappings().all()):
        variant_id = str(row["variant_id"] or "").strip()
        if not variant_id:
            continue
        entry = aggregated.setdefault(
            variant_id,
            {"tags": set(), "classifications": [], "classification_texts": [], "updated_at": None},
        )
        for tag in (row.get("tags") or []):
            text_tag = str(tag or "").strip()
            if text_tag:
                entry["tags"].add(text_tag)
        for tag in (row.get("compound_het_tags") or []):
            text_tag = str(tag or "").strip()
            if text_tag:
                entry["tags"].add(text_tag)
        for stored, tags in (
            (row.get("classification"), row.get("tags")),
            (row.get("compound_het_classification"), row.get("compound_het_tags")),
        ):
            shown = review_class_label(stored, tags)
            if shown:
                entry["classifications"].append(shown)
                entry["classification_texts"].append(stored)
        updated_at = row.get("updated_at")
        if updated_at is not None and (
            entry["updated_at"] is None or updated_at > entry["updated_at"]
        ):
            entry["updated_at"] = updated_at
    return aggregated


def _in_review_order(rows: Sequence[Any]) -> list[Any]:
    """``rows`` saved last first (a review without a time last), then by family id and analysis:
    the order the review lookup reads them in, applied here too so the result holds whatever
    order a driver hands them over in."""
    by_family = sorted(rows, key=lambda row: (str(row.get("family_id") or ""), str(row.get("analysis") or "")))
    # A stable sort: reviews saved at the same time keep their family order.
    return sorted(
        by_family,
        key=lambda row: (row.get("updated_at") is not None, _as_utc(row.get("updated_at")) or _NO_TIME),
        reverse=True,
    )



async def _fetch_annotation_display(
    assembly_name: str, loci: Mapping[int, tuple[str, int]]
) -> dict[int, dict[str, list[str]]]:
    """The annotation each variant of ``loci`` (key to chromosome and position) shows, read
    :data:`_COLUMN_KEYS_AT_ONCE` variants a query. The annotation tables are sorted by
    version, chromosome and position, so a read by key alone goes through the whole table
    (the key has a bloom filter only); the position takes it to the granules of the rows."""
    keys = list(loci)
    result: dict[int, dict[str, list[str]]] = {}
    for first in range(0, len(keys), _COLUMN_KEYS_AT_ONCE):
        chunk = keys[first : first + _COLUMN_KEYS_AT_ONCE]
        expanded_loci = sorted(
            {
                (chrom_alias, pos)
                for key in chunk
                for chrom, pos in (loci[key],)
                for chrom_alias in (_chromosome_options(chrom) or (chrom,))
            }
        )
        result.update(await _annotation_display_of(assembly_name, chunk, expanded_loci))
    return result


async def _annotation_display_of(
    assembly_name: str, keys: Sequence[int], loci: Sequence[tuple[str, int]]
) -> dict[int, dict[str, list[str]]]:
    annotation_index = _small_table_name(assembly_name, "variants/annotation_index")
    rows = await execute_clickhouse(
        f"""
        SELECT
            key,
            arrayDistinct(arrayFlatten(groupArray(gene_ids))) AS gene_ids,
            arrayDistinct(arrayFlatten(groupArray(impacts))) AS impacts,
            arrayDistinct(arrayFlatten(groupArray(effects))) AS effects,
            arrayDistinct(arrayFlatten(groupArray(hgvsc_values))) AS hgvsc_values,
            arrayDistinct(arrayFlatten(groupArray(hgvsp_values))) AS hgvsp_values
        FROM {annotation_index}
        WHERE (chrom, pos) IN %(loci)s AND key IN %(keys)s
        GROUP BY key
        """,
        {"keys": tuple(keys), "loci": tuple(loci)},
    )
    # gene_symbols are taken from the entries side (original case); the annotation
    # index casefolds them and the row loop never reads them here, so they are not
    # aggregated.
    result: dict[int, dict[str, list[str]]] = {}
    for row in rows:
        result[int(row[0])] = {
            "gene_ids": [str(value) for value in (row[1] or [])],
            "impacts": [str(value) for value in (row[2] or [])],
            "effects": [str(value) for value in (row[3] or [])],
            "hgvsc_values": [str(value) for value in (row[4] or [])],
            "hgvsp_values": [str(value) for value in (row[5] or [])],
        }
    # The row shows the most severe impact over the transcripts; its consequence and HGVS
    # come from a transcript of that impact (MANE Select, then canonical, first), never
    # the first distinct value of each, which would pair one transcript's consequence with
    # another's HGVS.
    annotations = _small_table_name(assembly_name, "variants/annotations")
    transcripts = await execute_clickhouse(
        f"""
        SELECT key, impact, effects, hgvsc, hgvsp, mane_select, canonical
        FROM {annotations}
        WHERE (chrom, pos) IN %(loci)s AND key IN %(keys)s
        """,
        {"keys": tuple(keys), "loci": tuple(loci)},
    )
    shown: dict[int, tuple[tuple[int, bool, bool], list[str]]] = {}
    for key, impact, effects, hgvsc, hgvsp, mane_select, canonical in transcripts:
        rank = (_IMPACT_RANK.get(str(impact or "").lower(), 0), bool(mane_select), bool(canonical))
        if int(key) not in shown or rank > shown[int(key)][0]:
            first_effect = next((str(value) for value in (effects or []) if value), "")
            shown[int(key)] = (rank, [first_effect, str(hgvsc or ""), str(hgvsp or "")])
    for key, (_rank, (effect, hgvsc, hgvsp)) in shown.items():
        if key in result:
            result[key]["shown"] = [effect, hgvsc, hgvsp]
    return result


# --------------------------------------------------------------------------- #
# Carrier drill-down                                                          #
# --------------------------------------------------------------------------- #


# Cap on raw carrier rows pulled for the carrier drill-down. Far above any
# realistic carrier count for one variant; above it the response is flagged
# truncated so the UI can say "showing the first N carriers".
_VARIANT_CARRIER_ROW_LIMIT = 2000


async def get_variant_carriers(
    session: AsyncSession,
    *,
    user: CurrentUser,
    variant_key: int,
    assembly_id: str | None = None,
    genotype: str | None = None,
    include_imputed: bool = False,
) -> VariantCarriersOut:
    """The carriers of the variant in the scope's families: the members each family shows,
    with their role and phenotype in that family (:func:`_shown_members`). A sample its
    family does not show, such as a member taken out of it, is not listed (the owner's
    decision of 2026-11-06).

    The totals count persons, as the Explorer row does: a person two families show, or two
    samples linked as the same individual, counts once, homozygous when any of their records
    is. The list keeps each family's own record."""
    scope = await resolve_scope(session, user, assembly_id)
    if scope is None:
        return VariantCarriersOut(key=str(variant_key))
    shown_members = await _shown_members(session, scope.project_ids)
    if not shown_members:
        return VariantCarriersOut(key=str(variant_key))
    member_of_call = {(member.family_uuid, member.sample_id): member for member in shown_members}

    # The variant's position, from the annotation index (its key has a bloom filter there):
    # ``entries`` is sorted by project, family and position, so the carriers' rows are found
    # by position in each family's rows rather than read through.
    positions = await execute_clickhouse(
        f"""
        SELECT DISTINCT chrom, pos
        FROM {_small_table_name(scope.assembly_name, "variants/annotation_index")}
        WHERE key = %(key)s
        """,
        {"key": variant_key},
    )
    xpos_values = tuple(sorted({_xpos(str(chrom), int(pos)) for chrom, pos in positions or []}))
    if not xpos_values:
        # Unannotated variants have no annotation_index row; fall back to the carrier summary
        # to locate their xpos within the user's projects.
        carrier_positions = await execute_clickhouse(
            f"""
            SELECT DISTINCT xpos
            FROM {_carriers_table(scope)}
            WHERE key = %(key)s AND hasAny(projects, %(project_guids)s)
            """,
            # A list: ``hasAny`` takes an array, and a tuple binds as a tuple, or as one string.
            {"key": variant_key, "project_guids": list(scope.project_ids)},
        )
        xpos_values = tuple(sorted({int(row[0]) for row in carrier_positions or []}))
    if not xpos_values:
        return VariantCarriersOut(key=str(variant_key))
    entries_table = _small_table_name(scope.assembly_name, "entries")
    params: dict[str, Any] = {
        "project_guids": tuple(scope.project_ids),
        "key": variant_key,
        "xpos_values": xpos_values,
        "shown_calls": _shown_calls(shown_members),
    }
    is_carrier = _gt_is_carrier("gt", params)
    is_hom_sql = _gt_is_hom("gt", params)
    genotype_clause = ""
    normalized_genotype = (genotype or "").strip().lower()
    if normalized_genotype in {"hom", "homozygous"}:
        genotype_clause = f" AND {is_hom_sql}"
    elif normalized_genotype in {"het", "heterozygous"}:
        genotype_clause = f" AND {_gt_is_het('gt', params)}"
    source_clause = ""
    if not include_imputed:
        params["imputed_sources"] = IMPUTED_SMALL_VARIANT_SOURCES
        source_clause = " AND lowerUTF8(source) NOT IN %(imputed_sources)s"

    params["carrier_limit"] = _VARIANT_CARRIER_ROW_LIMIT + 1
    rows = await execute_clickhouse(
        f"""
        SELECT
            family_guid,
            sample_id,
            argMax(gt, {is_hom_sql}) AS best_gt,
            any(variantId) AS variantId
        FROM {entries_table}
        ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt
        WHERE sign = 1
          AND project_guid IN %(project_guids)s
          AND xpos IN %(xpos_values)s
          AND key = %(key)s
          AND {is_carrier}{genotype_clause}{source_clause}
          AND {_shown_call('sample_id', family_column='family_guid')}
        GROUP BY family_guid, sample_id
        ORDER BY family_guid, sample_id
        LIMIT %(carrier_limit)s
        """,
        params,
    )
    truncated = len(rows) > _VARIANT_CARRIER_ROW_LIMIT
    if truncated:
        rows = rows[:_VARIANT_CARRIER_ROW_LIMIT]

    # Dedupe to one carrier record per (family, sample); prefer hom over het.
    carriers: dict[tuple[str, str], dict[str, Any]] = {}
    variant_id: str | None = None
    for family_guid, sample_id, gt, row_variant_id in rows:
        family_guid = str(family_guid)
        sample_id = str(sample_id)
        gt = str(gt)
        variant_id = variant_id or (str(row_variant_id) if row_variant_id else None)
        is_hom = classify_genotype(gt) == HOM_ALT
        existing = carriers.get((family_guid, sample_id))
        if existing is None or (is_hom and not existing["is_hom"]):
            carriers[(family_guid, sample_id)] = {
                "family_guid": family_guid,
                "sample_id": sample_id,
                "genotype": gt,
                "is_hom": is_hom,
            }

    if not carriers:
        return VariantCarriersOut(key=str(variant_key), variant_id=variant_id)

    family_uuids = sorted({record["family_guid"] for record in carriers.values()})
    family_meta = await _fetch_family_meta(session, scope.project_ids, family_uuids)

    groups: dict[str, VariantCarrierFamilyGroupOut] = {}
    person = person_of(await same_individual_links(session, scope.assembly_id))
    person_is_hom: dict[str, bool] = {}
    for record in carriers.values():
        family_guid = record["family_guid"]
        meta = family_meta.get(family_guid)
        if meta is None:
            # Family not visible under the user's accessible projects: skip.
            continue
        group = groups.get(family_guid)
        if group is None:
            group = VariantCarrierFamilyGroupOut(
                family_id=meta["family_name"],
                family_uuid=family_guid,
                project_id=meta.get("project_id"),
                project_name=meta.get("project_name"),
            )
            groups[family_guid] = group

        member = member_of_call.get((family_guid, record["sample_id"]))
        is_hom = record["is_hom"]
        who = person.get(record["sample_id"], record["sample_id"])
        person_is_hom[who] = person_is_hom.get(who, False) or is_hom
        group.samples.append(
            VariantCarrierSampleOut(
                sample_id=record["sample_id"],
                individual_name=member.sample_id if member else None,
                role=member.role if member else None,
                genotype=record["genotype"],
                zygosity="homozygous" if is_hom else "heterozygous",
                family_id=meta["family_name"],
                family_uuid=family_guid,
                project_id=meta.get("project_id"),
                project_name=meta.get("project_name"),
                phenotype_summary=member.phenotype_summary if member else None,
            )
        )

    ordered_groups: list[VariantCarrierFamilyGroupOut] = []
    for group in sorted(groups.values(), key=lambda item: item.family_id.lower()):
        group.samples.sort(key=lambda sample: sample.sample_id.lower())
        group.carrier_count = len(group.samples)
        ordered_groups.append(group)

    hom_total = sum(person_is_hom.values())
    het_total = len(person_is_hom) - hom_total
    return VariantCarriersOut(
        key=str(variant_key),
        variant_id=variant_id,
        total_families=len(ordered_groups),
        total_samples=het_total + hom_total,
        het_samples=het_total,
        hom_samples=hom_total,
        truncated=truncated,
        families=ordered_groups,
    )


async def _fetch_family_meta(
    session: AsyncSession, project_ids: Sequence[str], family_uuids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    if not family_uuids or not project_ids:
        return {}
    query = text(
        """
        SELECT
            f.id::text AS family_uuid,
            f.family_id AS family_name,
            p.id::text AS project_id,
            p.name AS project_name
        FROM families f
        JOIN family_projects fp ON fp.family_id = f.id
        JOIN projects p ON p.id = fp.project_id
        WHERE f.id IN :family_uuids
          AND fp.project_id IN :project_ids
        ORDER BY f.family_id, p.name
        """
    ).bindparams(
        uuid_list_bindparam("family_uuids"),
        uuid_list_bindparam("project_ids"),
    )
    result = await session.execute(
        query,
        {
            "family_uuids": uuid_values(list(family_uuids)),
            "project_ids": uuid_values(list(project_ids)),
        },
    )
    meta: dict[str, dict[str, Any]] = {}
    for row in result.mappings().all():
        family_uuid = str(row["family_uuid"])
        # First accessible project wins (rows are ordered deterministically).
        meta.setdefault(
            family_uuid,
            {
                "family_name": row["family_name"],
                "project_id": row["project_id"],
                "project_name": row["project_name"],
            },
        )
    return meta
