from __future__ import annotations

import asyncio
from datetime import date
import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import error_text
from . import hpo_release_download
from .hpo_ontology_parser import (
    _configured_hpo_ontology_path,
    _hpo_source_format,
    _relation_list,
    _text_list,
    checked_hpo_file_release,
    compute_hpo_closure,
    parse_hpo_ontology_path,
    parse_hpo_ontology_release_metadata_path,
    parse_hpo_ontology_release_metadata_text,
    parse_hpo_ontology_text,
)

logger = logging.getLogger(__name__)


async def import_hpo_ontology(
    session: AsyncSession,
    *,
    path: str | Path | None = None,
    ontology_text: str | None = None,
    source_format: str | None = None,
    release_version: str | None = None,
    release_date: date | None = None,
    release_sha256: str,
) -> dict[str, int]:
    """Import the ontology at ``path``, or ``ontology_text`` when given: the file's text as the
    caller read (and checked) it, so the file is not read again. ``release_sha256``,
    the SHA-256 of those bytes, is kept on each term with its release (``metadata``,
    ``release_sha256``), so the loaded release names the exact file. ``source_format``
    is the text's format when there is no ``path`` to tell it (a downloaded release: OBO)."""
    if path is None and ontology_text is None:
        raise hpo_release_download.HpoFileRefused("No HPO ontology to import")
    source_format = source_format or _hpo_source_format(path or "hp.obo")
    if ontology_text is None:
        assert path is not None
        ontology = await asyncio.to_thread(parse_hpo_ontology_path, path)
        release_metadata = await asyncio.to_thread(parse_hpo_ontology_release_metadata_path, path)
    else:
        ontology = await asyncio.to_thread(parse_hpo_ontology_text, ontology_text, source_format=source_format)
        release_metadata = parse_hpo_ontology_release_metadata_text(ontology_text, source_format=source_format)
    if not ontology.terms:
        raise hpo_release_download.HpoFileRefused("HPO ontology import found no terms")
    effective_release_version = (release_version or release_metadata.release_version or "").strip()
    if not effective_release_version:
        # Each term records its release, which every signed record names.
        raise hpo_release_download.HpoFileRefused(
            "The HPO ontology states no release (no data-version header): nothing was imported"
        )
    effective_release_date = release_date or release_metadata.release_date

    term_rows = [
        {
            "hpo_id": term.hpo_id,
            "label": term.label,
            "definition": term.definition,
            "is_obsolete": term.is_obsolete,
            "replaced_by": term.replaced_by,
            "release_version": effective_release_version,
            "release_date": effective_release_date,
            "metadata": json.dumps({**term.metadata, "release_sha256": release_sha256}),
        }
        for term in ontology.terms.values()
    ]
    await session.execute(
        text(
            """
            INSERT INTO hpo_term (
                hpo_id, label, definition, is_obsolete, replaced_by,
                release_version, release_date, metadata, updated_at
            )
            VALUES (
                :hpo_id, :label, :definition, :is_obsolete, :replaced_by,
                :release_version, :release_date, CAST(:metadata AS jsonb), timezone('utc', now())
            )
            ON CONFLICT (hpo_id) DO UPDATE SET
                label = EXCLUDED.label,
                definition = EXCLUDED.definition,
                is_obsolete = EXCLUDED.is_obsolete,
                replaced_by = EXCLUDED.replaced_by,
                release_version = EXCLUDED.release_version,
                release_date = EXCLUDED.release_date,
                metadata = EXCLUDED.metadata,
                updated_at = timezone('utc', now())
            """
        ),
        term_rows,
    )

    await session.execute(text("DELETE FROM hpo_synonym"))
    synonym_rows = [
        {"hpo_id": term.hpo_id, "synonym": synonym}
        for term in ontology.terms.values()
        for synonym in term.synonyms
    ]
    if synonym_rows:
        await session.execute(
            text(
                """
                INSERT INTO hpo_synonym (hpo_id, synonym)
                VALUES (:hpo_id, :synonym)
                ON CONFLICT DO NOTHING
                """
            ),
            synonym_rows,
        )

    await session.execute(text("DELETE FROM hpo_edge"))
    ontology_term_ids = set(ontology.terms)
    edge_rows = [
        {
            "child_id": edge.child_id,
            "parent_id": edge.parent_id,
            "relation": edge.relation or "is_a",
        }
        for edge in ontology.edges
        if edge.child_id in ontology_term_ids and edge.parent_id in ontology_term_ids
    ]
    if edge_rows:
        await session.execute(
            text(
                """
                INSERT INTO hpo_edge (child_id, parent_id, relation)
                VALUES (:child_id, :parent_id, :relation)
                ON CONFLICT DO NOTHING
                """
            ),
            edge_rows,
        )

    await session.execute(text("DELETE FROM hpo_closure"))
    closure_rows = [
        {"hpo_id": hpo_id, "ancestor_id": ancestor_id, "distance": distance}
        for hpo_id, ancestor_id, distance in compute_hpo_closure(ontology.terms, ontology.edges)
        if hpo_id in ontology_term_ids and ancestor_id in ontology_term_ids
    ]
    if closure_rows:
        await session.execute(
            text(
                """
                INSERT INTO hpo_closure (hpo_id, ancestor_id, distance)
                VALUES (:hpo_id, :ancestor_id, :distance)
                ON CONFLICT (hpo_id, ancestor_id) DO UPDATE SET distance = EXCLUDED.distance
                """
            ),
            closure_rows,
        )

    await session.commit()
    return {
        "terms": len(term_rows),
        "synonyms": len(synonym_rows),
        "edges": len(edge_rows),
        "closure_rows": len(closure_rows),
    }


async def search_hpo_terms(
    session: AsyncSession,
    *,
    query: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    cleaned = query.strip()
    bounded_limit = max(1, min(limit, 50))
    if not cleaned:
        result = await session.execute(
            text(
                """
                SELECT
                    t.hpo_id AS hpo_id,
                    t.label AS label,
                    t.definition AS definition,
                    t.is_obsolete AS is_obsolete
                FROM hpo_term t
                ORDER BY t.is_obsolete, t.label
                LIMIT :limit
                """
            ),
            {"limit": bounded_limit},
        )
        return [dict(row) for row in result.mappings().all()]

    like_query = f"%{cleaned.lower()}%"
    prefix_query = f"{cleaned.lower()}%"
    result = await session.execute(
        text(
            """
            SELECT
                t.hpo_id AS hpo_id,
                t.label AS label,
                t.definition AS definition,
                t.is_obsolete AS is_obsolete,
                CASE
                    WHEN lower(t.hpo_id) = lower(:query) THEN 0
                    WHEN lower(t.hpo_id) LIKE :prefix_query THEN 1
                    WHEN lower(t.label) LIKE :prefix_query THEN 2
                    WHEN EXISTS (
                        SELECT 1 FROM hpo_synonym s
                        WHERE s.hpo_id = t.hpo_id
                          AND lower(s.synonym) LIKE :prefix_query
                    ) THEN 3
                    ELSE 4
                END AS match_rank
            FROM hpo_term t
            WHERE t.is_obsolete = FALSE
              AND (
                lower(t.hpo_id) LIKE :like_query
                OR lower(t.label) LIKE :like_query
                OR EXISTS (
                    SELECT 1 FROM hpo_synonym s
                    WHERE s.hpo_id = t.hpo_id
                      AND lower(s.synonym) LIKE :like_query
                )
              )
            ORDER BY match_rank, t.label
            LIMIT :limit
            """
        ),
        {
            "query": cleaned,
            "like_query": like_query,
            "prefix_query": prefix_query,
            "limit": bounded_limit,
        },
    )
    return [dict(row) for row in result.mappings().all()]


async def get_loaded_hpo_release(session: AsyncSession) -> dict[str, Any] | None:
    """The HPO ontology that is loaded: its release, release date, the SHA-256 of the file its
    terms were imported from (``release_sha256``) and its import time.

    No table holds the release: an import writes it onto every term in the file, and a
    term the new release no longer lists keeps the release it came with. So the loaded
    release is the one on the most recently written term. It is not the highest release
    string: an older release re-imported is what is loaded. The signed record (annotation manifest), the admin summary and the ranking-cache key all
    read it here, so they cannot name different releases.

    ``None`` when no ontology is loaded. A failed query raises: each caller decides what
    a failure means for it.
    """
    row = (
        await session.execute(
            text(
                "SELECT release_version, release_date, metadata ->> 'release_sha256' AS release_sha256, "
                "updated_at AS imported_at FROM hpo_term ORDER BY updated_at DESC LIMIT 1"
            )
        )
    ).mappings().first()
    return dict(row) if row else None


async def hpo_release_check(session: AsyncSession) -> dict[str, Any]:
    """The newest HPO release beside the loaded one and the vendored one (the startup's backup),
    for the admin page: whether a newer release than the loaded one has been published. When HPO cannot be
    reached, ``error`` says so and the rest names what is known here."""
    loaded = await get_loaded_hpo_release(session) or {}
    pinned = hpo_release_download.pinned_release_date()
    result: dict[str, Any] = {
        "loaded_release": loaded.get("release_version"),
        "loaded_release_date": loaded.get("release_date"),
        "pinned_release": hpo_release_download.hpo_release_version(pinned),
        "pinned_release_date": pinned,
        "latest_release": None,
        "latest_release_date": None,
        "published_at": None,
        "download_url": None,
        "newer_available": False,
        "error": None,
    }
    try:
        latest = await hpo_release_download.fetch_latest_hpo_release()
    except hpo_release_download.HpoReleaseUnavailable as exc:
        result["error"] = error_text(exc)
        return result
    loaded_date = loaded.get("release_date")
    result.update(
        latest_release=latest.release_version,
        latest_release_date=latest.release_date,
        published_at=latest.published_at,
        download_url=latest.download_url,
        newer_available=loaded_date is None or latest.release_date > loaded_date,
    )
    return result


async def get_hpo_admin_summary(session: AsyncSession) -> dict[str, Any]:
    result = await session.execute(
        text(
            """
            SELECT
                COUNT(*)::int AS total_terms,
                COUNT(*) FILTER (WHERE is_obsolete = FALSE)::int AS active_terms,
                COUNT(*) FILTER (WHERE is_obsolete = TRUE)::int AS obsolete_terms
            FROM hpo_term
            """
        )
    )
    summary = dict(result.mappings().one())
    loaded = await get_loaded_hpo_release(session) or {}
    # All three describe the latest import, as the signed record reads it.
    summary["release_version"] = loaded.get("release_version")
    summary["release_date"] = loaded.get("release_date")
    summary["release_sha256"] = loaded.get("release_sha256")
    summary["last_sync_date"] = loaded.get("imported_at")
    summary["ontology_loaded"] = int(summary.get("total_terms") or 0) > 0
    summary["ontology_path"] = _configured_hpo_ontology_path()
    return summary


async def list_hpo_admin_terms(
    session: AsyncSession,
    *,
    query: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    cleaned = (query or "").strip()
    bounded_limit = max(1, min(limit, 200))
    if cleaned:
        like_query = f"%{cleaned.lower()}%"
        prefix_query = f"{cleaned.lower()}%"
        result = await session.execute(
            text(
                """
                SELECT
                    t.hpo_id AS hpo_id,
                    t.label AS label,
                    t.definition AS definition,
                    t.is_obsolete AS is_obsolete,
                    t.replaced_by AS replaced_by,
                    t.release_version AS release_version,
                    t.release_date AS release_date,
                    COALESCE(s.synonyms, '[]'::jsonb) AS synonyms,
                    COALESCE(p.parents, '[]'::jsonb) AS parents,
                    COALESCE(c.children, '[]'::jsonb) AS children,
                    COALESCE(p.parent_count, 0)::int AS parent_count,
                    COALESCE(c.child_count, 0)::int AS child_count,
                    CASE
                        WHEN lower(t.hpo_id) = lower(:query) THEN 0
                        WHEN lower(t.hpo_id) LIKE :prefix_query THEN 1
                        WHEN lower(t.label) LIKE :prefix_query THEN 2
                        ELSE 3
                    END AS match_rank
                FROM hpo_term t
                LEFT JOIN LATERAL (
                    SELECT jsonb_agg(to_jsonb(synonym) ORDER BY synonym) AS synonyms
                    FROM hpo_synonym
                    WHERE hpo_id = t.hpo_id
                ) s ON TRUE
                LEFT JOIN LATERAL (
                    SELECT
                        COUNT(*) AS parent_count,
                        jsonb_agg(
                            jsonb_build_object(
                                'hpo_id', e.parent_id,
                                'label', parent.label,
                                'relation', e.relation
                            )
                            ORDER BY parent.label
                        ) AS parents
                    FROM hpo_edge e
                    JOIN hpo_term parent ON parent.hpo_id = e.parent_id
                    WHERE e.child_id = t.hpo_id
                ) p ON TRUE
                LEFT JOIN LATERAL (
                    SELECT
                        COUNT(*) AS child_count,
                        jsonb_agg(
                            jsonb_build_object(
                                'hpo_id', e.child_id,
                                'label', child.label,
                                'relation', e.relation
                            )
                            ORDER BY child.label
                        ) AS children
                    FROM hpo_edge e
                    JOIN hpo_term child ON child.hpo_id = e.child_id
                    WHERE e.parent_id = t.hpo_id
                ) c ON TRUE
                WHERE lower(t.hpo_id) LIKE :like_query
                   OR lower(t.label) LIKE :like_query
                   OR EXISTS (
                       SELECT 1 FROM hpo_synonym s
                       WHERE s.hpo_id = t.hpo_id
                         AND lower(s.synonym) LIKE :like_query
                   )
                ORDER BY match_rank, t.is_obsolete, t.label
                LIMIT :limit
                """
            ),
            {
                "query": cleaned,
                "prefix_query": prefix_query,
                "like_query": like_query,
                "limit": bounded_limit,
            },
        )
    else:
        result = await session.execute(
            text(
                """
                SELECT
                    t.hpo_id AS hpo_id,
                    t.label AS label,
                    t.definition AS definition,
                    t.is_obsolete AS is_obsolete,
                    t.replaced_by AS replaced_by,
                    t.release_version AS release_version,
                    t.release_date AS release_date,
                    COALESCE(s.synonyms, '[]'::jsonb) AS synonyms,
                    COALESCE(p.parents, '[]'::jsonb) AS parents,
                    COALESCE(c.children, '[]'::jsonb) AS children,
                    COALESCE(p.parent_count, 0)::int AS parent_count,
                    COALESCE(c.child_count, 0)::int AS child_count
                FROM hpo_term t
                LEFT JOIN LATERAL (
                    SELECT jsonb_agg(to_jsonb(synonym) ORDER BY synonym) AS synonyms
                    FROM hpo_synonym
                    WHERE hpo_id = t.hpo_id
                ) s ON TRUE
                LEFT JOIN LATERAL (
                    SELECT
                        COUNT(*) AS parent_count,
                        jsonb_agg(
                            jsonb_build_object(
                                'hpo_id', e.parent_id,
                                'label', parent.label,
                                'relation', e.relation
                            )
                            ORDER BY parent.label
                        ) AS parents
                    FROM hpo_edge e
                    JOIN hpo_term parent ON parent.hpo_id = e.parent_id
                    WHERE e.child_id = t.hpo_id
                ) p ON TRUE
                LEFT JOIN LATERAL (
                    SELECT
                        COUNT(*) AS child_count,
                        jsonb_agg(
                            jsonb_build_object(
                                'hpo_id', e.child_id,
                                'label', child.label,
                                'relation', e.relation
                            )
                            ORDER BY child.label
                        ) AS children
                    FROM hpo_edge e
                    JOIN hpo_term child ON child.hpo_id = e.child_id
                    WHERE e.parent_id = t.hpo_id
                ) c ON TRUE
                ORDER BY t.is_obsolete, t.label
                LIMIT :limit
                """
            ),
            {"limit": bounded_limit},
        )
    terms: list[dict[str, Any]] = []
    for row in result.mappings().all():
        item = dict(row)
        item["synonyms"] = _text_list(item.get("synonyms"))
        item["parents"] = _relation_list(item.get("parents"))
        item["children"] = _relation_list(item.get("children"))
        item.pop("match_rank", None)
        terms.append(item)
    return terms


async def preview_hpo_ontology_sync(
    session: AsyncSession,
    *,
    path: str | Path | None = None,
    ontology_text: str | None = None,
    source_format: str = "obo",
) -> dict[str, int]:
    """What importing the ontology would change: the file at ``path``, or ``ontology_text``, the
    text the caller read and checked, when given."""
    if ontology_text is not None:
        ontology = await asyncio.to_thread(parse_hpo_ontology_text, ontology_text, source_format=source_format)
    elif path is not None:
        ontology = await asyncio.to_thread(parse_hpo_ontology_path, path)
    else:
        raise hpo_release_download.HpoFileRefused("No HPO ontology to preview")
    if not ontology.terms:
        raise hpo_release_download.HpoFileRefused("HPO ontology import found no terms")
    existing_result = await session.execute(
        text(
            """
            SELECT hpo_id, label, definition, is_obsolete, replaced_by
            FROM hpo_term
            """
        )
    )
    existing = {str(row["hpo_id"]): dict(row) for row in existing_result.mappings().all()}
    new_terms = 0
    changed_terms = 0
    unchanged_terms = 0
    for term in ontology.terms.values():
        current = existing.get(term.hpo_id)
        if current is None:
            new_terms += 1
            continue
        if (
            current.get("label") != term.label
            or current.get("definition") != term.definition
            or bool(current.get("is_obsolete")) != term.is_obsolete
            or current.get("replaced_by") != term.replaced_by
        ):
            changed_terms += 1
        else:
            unchanged_terms += 1
    removed_terms = len(set(existing) - set(ontology.terms))
    synonym_count = sum(len(term.synonyms) for term in ontology.terms.values())
    edge_count = len(
        [
            edge
            for edge in ontology.edges
            if edge.child_id in ontology.terms and edge.parent_id in ontology.terms
        ]
    )
    return {
        "terms": len(ontology.terms),
        "active_terms": sum(1 for term in ontology.terms.values() if not term.is_obsolete),
        "obsolete_terms": sum(1 for term in ontology.terms.values() if term.is_obsolete),
        "replaced_terms": sum(1 for term in ontology.terms.values() if term.replaced_by),
        "synonyms": synonym_count,
        "edges": edge_count,
        "closure_rows": len(compute_hpo_closure(ontology.terms, ontology.edges)),
        "new_terms": new_terms,
        "changed_terms": changed_terms,
        "unchanged_terms": unchanged_terms,
        "removed_from_release": removed_terms,
    }


async def sync_hpo_ontology(
    session: AsyncSession,
    *,
    path: str | Path | None = None,
    ontology_bytes: bytes | None = None,
    release_version: str | None = None,
    release_date: date | None = None,
    expected_sha256: str | None = None,
    preview_only: bool = True,
) -> dict[str, Any]:
    """Preview, or apply, the ontology file at ``path``, or ``ontology_bytes``: an OBO file as
    HPO served it for a release (``hpo_release_download``). Its release is the one the file
    states (``checked_hpo_file_release``): ``release_version`` and ``release_date`` are what the
    admin expects, and the sync is refused when the file is another release. ``expected_sha256``
    is the SHA-256 the preview showed: an apply with it imports only those bytes, and refuses a
    file that changed (or a release HPO served anew) since. The terms keep the SHA-256 of the
    bytes imported."""
    if ontology_bytes is not None:
        payload, source_format = ontology_bytes, "obo"
    elif path is not None:
        payload = await asyncio.to_thread(Path(path).read_bytes)
        source_format = _hpo_source_format(path)
    else:
        raise hpo_release_download.HpoFileRefused("Name an ontology file, or an HPO release to download.")
    checked = checked_hpo_file_release(
        payload,
        source_format=source_format,
        expected_version=release_version,
        expected_date=release_date,
    )
    expected = (expected_sha256 or "").strip().lower()
    if expected and checked.sha256 != expected:
        raise hpo_release_download.HpoFileRefused(
            f"The ontology file is not the one previewed: its SHA-256 is {checked.sha256}, the "
            f"preview's {expected}. Nothing was imported; preview it again."
        )
    preview = await preview_hpo_ontology_sync(
        session, ontology_text=checked.text, source_format=source_format
    )
    if preview_only:
        current = await get_hpo_admin_summary(session)
        return {
            "preview_only": True,
            "release_version": checked.release_version,
            "release_date": checked.release_date,
            "release_sha256": checked.sha256,
            "current": current,
            "preview": preview,
            "imported": None,
        }
    imported = await import_hpo_ontology(
        session,
        path=path,
        source_format=source_format,
        ontology_text=checked.text,
        release_version=checked.release_version,
        release_date=checked.release_date,
        release_sha256=checked.sha256,
    )
    current = await get_hpo_admin_summary(session)
    return {
        "preview_only": False,
        "release_version": checked.release_version,
        "release_date": checked.release_date,
        "release_sha256": checked.sha256,
        "current": current,
        "preview": preview,
        "imported": imported,
    }
