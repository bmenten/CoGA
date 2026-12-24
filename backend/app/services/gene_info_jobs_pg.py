from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Awaitable, TypeVar

from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, scrub_log
from ..core.config import settings
from ..core.postgres import get_postgres_sessionmaker
from ..core.sql import rows_matched, uuid_list_bindparam, uuid_values
from ..schemas import (
    ApiId,
    GeneBulkRefreshOut,
    GeneInfoRefreshJobOut,
    GeneNamesReleaseOut,
    GeneReferenceAdminStatusOut,
)
from .access_control import CurrentUser
from .gene_info_bulk_sources import (
    HumanGeneBulkContext,
    find_local_dbnsfp_gene_path,
    load_human_gene_bulk_context,
)
from .gene_info_external import NCBI_SUMMARY_BATCH_SIZE, fetch_external_gene_bundle, prefetch_ncbi_summaries
from .gene_info_refresh import (
    HumanGeneContext as HumanGeneContext,
    aggregate_gene_info_source_summaries as _aggregate_gene_info_source_summaries,
    assembly_priority,
    count_distinct_human_gene_symbols as _count_distinct_human_gene_symbols,
    expand_groups_with_hgnc,
    gene_info_has_dbnsfp_release as _gene_info_has_dbnsfp_release,
    gene_locus,
    get_human_context as _get_human_context,
    load_human_gene_groups_for_context,
    upsert_gene_info_row as _upsert_gene_info_row,
)
from .gene_names import loaded_gene_names, replace_gene_names
from .reference_load_jobs import STARTUP_REQUESTER, JobTable, RequesterRefusals, requester_refusal
from .worker_tasks import stop_worker

logger = logging.getLogger(__name__)
_assembly_priority = assembly_priority
_expand_groups_with_hgnc = expand_groups_with_hgnc
_gene_locus = gene_locus

ACTIVE_GENE_REFERENCE_SLOT = "gene_reference"
GENE_REFERENCE_WORKER_POLL_SECONDS = 2.0
GENE_REFERENCE_STALE_HEARTBEAT = timedelta(minutes=5)
# Persist job progress + refresh the heartbeat at most this often, instead of
# twice per symbol. Both bounds stay well inside GENE_REFERENCE_STALE_HEARTBEAT,
# so a long sync is never reclaimed as stale while ~2*N bookkeeping commits
# collapse to ~N/100 (or one per 30s of work).
GENE_REFERENCE_PROGRESS_COMMIT_SYMBOLS = 100
GENE_REFERENCE_PROGRESS_COMMIT_SECONDS = 30.0
# While the bulk sources load (whole-file downloads and the dbNSFP gene file, which can take
# longer than GENE_REFERENCE_STALE_HEARTBEAT on a slow link), the worker writes the job's
# heartbeat this often, from a session of its own, as the import and knowledgebase workers do:
# another worker takes a running job up only once its heartbeat is stale.
GENE_REFERENCE_HEARTBEAT_SECONDS = 60.0
# Who asked for the refresh a start queues: no account, so the worker runs it as it is.


def _requester_lost(lapse: str) -> str:
    return (
        f"Not run: the account that requested this refresh {lapse}, and a refresh runs only "
        "for an active administrator. The gene records stay as they were; an active "
        "administrator requests the refresh again."
    )


# Why a refresh is not run, as the job's error says: the account that asked for it no
# longer exists, has been deactivated, or is no longer an administrator, as the routes
# required. None names the account: the job does.
_REQUESTER_REFUSALS = RequesterRefusals.from_template(_requester_lost)
REQUESTER_GONE_ERROR = _REQUESTER_REFUSALS.gone
REQUESTER_INACTIVE_ERROR = _REQUESTER_REFUSALS.inactive
REQUESTER_NOT_ADMIN_ERROR = _REQUESTER_REFUSALS.not_admin


def _failed_refresh(exc: BaseException) -> str:
    """The error a failed refresh ends its job with: a fixed sentence naming the error by its
    kind (``describe_error``), never its text, which can quote a statement's values or the
    address a source was read from."""
    return (
        f"The gene reference refresh failed ({describe_error(exc)}). The genes it had saved "
        "keep their new records, the others the ones from before; the server log shows where it "
        "failed."
    )


_T = TypeVar("_T")


class _JobTakenOver(Exception):
    """The job is no longer this worker's: another worker took it up once its heartbeat was
    stale, or it has ended. This worker stops and writes nothing more to it."""


def _serialize_job(mapping: dict[str, Any]) -> GeneInfoRefreshJobOut:
    return GeneInfoRefreshJobOut(
        id=ApiId(str(mapping["id"])),
        scope=mapping["scope"],
        symbol=mapping.get("symbol"),
        status=mapping["status"],
        active_slot=mapping.get("active_slot"),
        worker_id=mapping.get("worker_id"),
        requested_by=mapping["requested_by"],
        requested_at=mapping["requested_at"],
        started_at=mapping.get("started_at"),
        heartbeat_at=mapping.get("heartbeat_at"),
        completed_at=mapping.get("completed_at"),
        total_symbols=int(mapping.get("total_symbols") or 0),
        completed_symbols=int(mapping.get("completed_symbols") or 0),
        updated_records=int(mapping.get("updated_records") or 0),
        human_assemblies=int(mapping.get("human_assemblies") or 0),
        current_symbol=mapping.get("current_symbol"),
        error=mapping.get("error"),
        metadata=mapping.get("metadata") or {},
    )


async def _load_human_gene_groups(
    session: AsyncSession,
    *,
    symbol: str | None = None,
    bulk_context: HumanGeneBulkContext | None = None,
) -> tuple[HumanGeneContext, dict[str, list[dict[str, Any]]]]:
    human_context = await _get_human_context(session)
    grouped_by_symbol = await load_human_gene_groups_for_context(
        session,
        human_context=human_context,
        symbol=symbol,
        bulk_context=bulk_context,
    )
    return human_context, grouped_by_symbol


async def list_gene_reference_admin_status(
    session: AsyncSession,
) -> GeneReferenceAdminStatusOut:
    human_context = await _get_human_context(session)
    assembly_ids = [assembly["id"] for assembly in human_context.assemblies]
    human_gene_symbols = await _count_distinct_human_gene_symbols(
        session,
        assembly_ids=assembly_ids,
    )
    total_result = await session.execute(
        text("SELECT COUNT(*) FROM gene_info WHERE assembly_id IN :assembly_ids").bindparams(
            uuid_list_bindparam("assembly_ids")
        ),
        {"assembly_ids": uuid_values(assembly_ids)},
    )
    total_cached_records = int(total_result.scalar_one() or 0)
    source_summaries = await _aggregate_gene_info_source_summaries(
        session,
        assembly_ids=assembly_ids,
    )

    recent_result = await session.execute(
        text(
            """
            SELECT
                id::text AS id,
                scope,
                symbol,
                status,
                active_slot,
                worker_id,
                requested_by,
                requested_at,
                started_at,
                heartbeat_at,
                completed_at,
                total_symbols,
                completed_symbols,
                updated_records,
                human_assemblies,
                current_symbol,
                error,
                metadata
            FROM gene_info_refresh_jobs
            ORDER BY requested_at DESC
            LIMIT 12
            """
        )
    )
    recent_jobs = [_serialize_job(dict(row)) for row in recent_result.mappings().all()]
    active_job = next((job for job in recent_jobs if job.status in {"queued", "running"}), None)
    if active_job is None:
        active_result = await session.execute(
            text(
                """
                SELECT
                    id::text AS id,
                    scope,
                    symbol,
                    status,
                    active_slot,
                    worker_id,
                    requested_by,
                    requested_at,
                    started_at,
                    heartbeat_at,
                    completed_at,
                    total_symbols,
                    completed_symbols,
                    updated_records,
                    human_assemblies,
                    current_symbol,
                    error,
                    metadata
                FROM gene_info_refresh_jobs
                WHERE status IN ('queued', 'running')
                ORDER BY requested_at DESC
                LIMIT 1
                """
            )
        )
        active_row = active_result.mappings().first()
        active_job = _serialize_job(dict(active_row)) if active_row is not None else None

    last_completed_result = await session.execute(
        text(
            """
            SELECT completed_at
            FROM gene_info_refresh_jobs
            WHERE status = 'completed'
            ORDER BY completed_at DESC NULLS LAST
            LIMIT 1
            """
        )
    )
    last_completed_at = last_completed_result.scalar_one_or_none()
    names = await loaded_gene_names(session)
    return GeneReferenceAdminStatusOut(
        active_job=active_job,
        recent_jobs=recent_jobs,
        source_summaries=source_summaries,
        total_cached_records=total_cached_records,
        human_gene_symbols=human_gene_symbols,
        human_assemblies=len(human_context.assemblies),
        last_completed_at=last_completed_at,
        gene_names=GeneNamesReleaseOut.model_validate(dict(names)) if names is not None else None,
    )


async def queue_gene_reference_refresh_job(
    session: AsyncSession,
    *,
    scope: str,
    requested_by: CurrentUser | None,
    symbol: str | None = None,
) -> GeneInfoRefreshJobOut:
    """Queue a refresh. One an administrator asked for keeps them by the account's id, which
    the worker checks before it runs the job, and the e-mail address it was asked
    under, which it shows; the refresh a start queues (``requested_by`` None) is no account's,
    ``STARTUP_REQUESTER``."""
    if scope == "symbol" and not str(symbol or "").strip():
        raise HTTPException(status_code=400, detail="Gene symbol is required")
    now = datetime.now(timezone.utc)
    try:
        result = await session.execute(
            text(
                """
                INSERT INTO gene_info_refresh_jobs (
                    scope,
                    symbol,
                    status,
                    active_slot,
                    requested_by,
                    requested_by_id,
                    requested_at,
                    metadata
                )
                VALUES (
                    :scope,
                    :symbol,
                    'queued',
                    :active_slot,
                    :requested_by,
                    CAST(:requested_by_id AS uuid),
                    :requested_at,
                    '{}'::jsonb
                )
                RETURNING
                    id::text AS id,
                    scope,
                    symbol,
                    status,
                    active_slot,
                    worker_id,
                    requested_by,
                    requested_at,
                    started_at,
                    heartbeat_at,
                    completed_at,
                    total_symbols,
                    completed_symbols,
                    updated_records,
                    human_assemblies,
                    current_symbol,
                    error,
                    metadata
                """
            ),
            {
                "scope": scope,
                "symbol": symbol.strip() if symbol else None,
                "active_slot": ACTIVE_GENE_REFERENCE_SLOT,
                "requested_by": requested_by.email if requested_by is not None else STARTUP_REQUESTER,
                "requested_by_id": requested_by.id if requested_by is not None else None,
                "requested_at": now,
            },
        )
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="A gene reference refresh job is already active",
        ) from exc
    row = result.mappings().one()
    return _serialize_job(dict(row))


async def queue_startup_gene_reference_refresh_if_needed(
    session: AsyncSession,
) -> GeneInfoRefreshJobOut | None:
    """At a start, queue the whole-cohort gene reference sync, as no account, when the cached
    gene information needs it (``GENE_REFERENCE_BOOTSTRAP_ON_STARTUP``):

    - **no gene is cached yet**, with or without the local dbNSFP gene file. The sync does not
      wait for the file, which is not shipped, so a new instance gets gene information on its
      own. Its bulk sources (HGNC, ClinGen, GenCC, ClinVar) are each source's current export.
      Without the file, every gene costs one NCBI request (for its summary), so the sync takes
      hours, and dbNSFP's constraint metrics and orthologues stay empty until the file is added;
    - **the dbNSFP gene file is there now, and no cached gene was synced with it**, so the file
      added after the first sync is taken in. Once one sync has used it, a start queues nothing
      more: a later sync is the administrator's (Administration, Gene reference).

    The genes must be loaded first (the assembly bootstrap), and no sync may be queued or running.
    """
    if not settings.gene_reference_bootstrap_on_startup:
        return None

    try:
        human_context = await _get_human_context(session)
    except HTTPException:
        logger.info("Skipping startup gene reference sync: Homo sapiens reference assembly is not available")
        return None

    assembly_ids = [assembly["id"] for assembly in human_context.assemblies]
    human_gene_symbols = await _count_distinct_human_gene_symbols(
        session,
        assembly_ids=assembly_ids,
    )
    if human_gene_symbols == 0:
        logger.info("Skipping startup gene reference sync: no human reference genes are loaded")
        return None

    dbnsfp_gene_path = find_local_dbnsfp_gene_path()
    cached_result = await session.execute(
        text("SELECT COUNT(*) FROM gene_info WHERE assembly_id IN :assembly_ids").bindparams(
            uuid_list_bindparam("assembly_ids")
        ),
        {"assembly_ids": uuid_values(assembly_ids)},
    )
    if int(cached_result.scalar_one() or 0) > 0:
        if dbnsfp_gene_path is None or await _gene_info_has_dbnsfp_release(session, assembly_ids=assembly_ids):
            return None
        reason = (
            f"to add the dbNSFP gene file {scrub_log(dbnsfp_gene_path)}: the cached gene "
            "information was synced without it"
        )
    elif dbnsfp_gene_path is None:
        reason = (
            "without a dbNSFP gene file: every gene costs one NCBI request, so it takes hours, and "
            "constraint metrics and orthologues stay empty until the file is added (a later start "
            "then syncs again)"
        )
    else:
        reason = f"with the dbNSFP gene file {scrub_log(dbnsfp_gene_path)}"

    active_result = await session.execute(
        text(
            """
            SELECT id
            FROM gene_info_refresh_jobs
            WHERE active_slot = :active_slot
              AND status IN ('queued', 'running')
            LIMIT 1
            """
        ),
        {"active_slot": ACTIVE_GENE_REFERENCE_SLOT},
    )
    if active_result.scalar_one_or_none() is not None:
        return None

    try:
        job = await queue_gene_reference_refresh_job(
            session,
            scope="all_human",
            requested_by=None,
        )
        logger.info("Queued the startup human gene reference sync %s", reason)
        return job
    except HTTPException as exc:
        if exc.status_code == 409:
            return None
        raise


async def claim_next_gene_reference_refresh_job(
    session: AsyncSession,
    *,
    worker_id: str,
) -> dict[str, Any] | None:
    now = datetime.now(timezone.utc)
    stale_before = now - GENE_REFERENCE_STALE_HEARTBEAT
    result = await session.execute(
        text(
            """
            WITH candidate AS (
                SELECT id
                FROM gene_info_refresh_jobs
                WHERE active_slot = :active_slot
                  AND (
                        status = 'queued'
                     OR (status = 'running' AND heartbeat_at IS NULL)
                     OR (status = 'running' AND heartbeat_at < :stale_before)
                  )
                ORDER BY requested_at ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            UPDATE gene_info_refresh_jobs AS job
            SET
                status = 'running',
                worker_id = :worker_id,
                started_at = COALESCE(job.started_at, :now),
                heartbeat_at = :now,
                completed_at = NULL,
                error = NULL
            FROM candidate
            WHERE job.id = candidate.id
            RETURNING
                job.id::text AS id,
                job.scope,
                job.symbol,
                job.status,
                job.active_slot,
                job.worker_id,
                job.requested_by,
                job.requested_at,
                job.started_at,
                job.heartbeat_at,
                job.completed_at,
                job.total_symbols,
                job.completed_symbols,
                job.updated_records,
                job.human_assemblies,
                job.current_symbol,
                job.error,
                job.metadata
            """
        ),
        {
            "active_slot": ACTIVE_GENE_REFERENCE_SLOT,
            "stale_before": stale_before,
            "worker_id": worker_id,
            "now": now,
        },
    )
    row = result.mappings().first()
    if row is None:
        await session.rollback()
        return None
    await session.commit()
    return dict(row)


async def _refresh_grouped_human_gene_info(
    session: AsyncSession,
    *,
    job_id: str,
    worker_id: str,
    human_context: HumanGeneContext,
    grouped_by_symbol: dict[str, list[dict[str, Any]]],
    bulk_context: HumanGeneBulkContext,
) -> GeneBulkRefreshOut:
    """Write each gene's record, committing them with the job's progress (and heartbeat) on a
    throttle. Each progress write is the job's only while it is this worker's: once it is not
    (another worker has taken it up), _JobTakenOver is raised before the commit, and what was
    written since the last commit is left to the caller's rollback."""
    updated_records = 0
    sorted_symbols = sorted(grouped_by_symbol)
    total_symbols = len(sorted_symbols)
    started = await session.execute(
        text(
            """
            UPDATE gene_info_refresh_jobs
            SET
                total_symbols = :total_symbols,
                human_assemblies = :human_assemblies,
                heartbeat_at = :heartbeat_at
            WHERE id = CAST(:job_id AS uuid)
              AND worker_id = :worker_id
            """
        ),
        {
            "job_id": job_id,
            "worker_id": worker_id,
            "total_symbols": total_symbols,
            "human_assemblies": len(human_context.assemblies),
            "heartbeat_at": datetime.now(timezone.utc),
        },
    )
    if rows_matched(started) != 1:
        raise _JobTakenOver()
    await session.commit()

    async def _commit_progress(current_symbol: str, completed: int) -> None:
        progress = await session.execute(
            text(
                """
                UPDATE gene_info_refresh_jobs
                SET
                    current_symbol = :current_symbol,
                    completed_symbols = :completed_symbols,
                    total_symbols = :total_symbols,
                    updated_records = :updated_records,
                    heartbeat_at = :heartbeat_at
                WHERE id = CAST(:job_id AS uuid)
                  AND worker_id = :worker_id
                """
            ),
            {
                "job_id": job_id,
                "worker_id": worker_id,
                "current_symbol": current_symbol,
                "completed_symbols": completed,
                "total_symbols": total_symbols,
                "updated_records": updated_records,
                "heartbeat_at": datetime.now(timezone.utc),
            },
        )
        if rows_matched(progress) != 1:
            raise _JobTakenOver()
        await session.commit()

    last_commit_at = datetime.now(timezone.utc)
    symbols_since_commit = 0
    ncbi_summaries: dict[str, dict[str, Any]] = {}
    for index, symbol in enumerate(sorted_symbols, start=1):
        if (index - 1) % NCBI_SUMMARY_BATCH_SIZE == 0:
            # One esummary request for the next batch of genes, not one per gene; only that
            # batch's summaries are held.
            ncbi_summaries = await prefetch_ncbi_summaries(
                sorted_symbols[index - 1 : index - 1 + NCBI_SUMMARY_BATCH_SIZE],
                human_context.species,
                bulk_context,
            )
        external_bundle = await fetch_external_gene_bundle(
            symbol=symbol,
            species_document=human_context.species,
            bulk_context=bulk_context,
            ncbi_summaries=ncbi_summaries,
        )
        now = datetime.now(timezone.utc)
        for doc in grouped_by_symbol[symbol]:
            await _upsert_gene_info_row(
                session,
                assembly_id=doc["assembly_id"],
                symbol=symbol,
                gene_doc=doc,
                external_bundle=external_bundle,
                now=now,
            )
            updated_records += 1

        # The gene_info upserts above stay uncommitted in this transaction and are
        # flushed together with the progress row on a throttle (every N symbols or
        # T seconds), instead of one progress commit before and after every symbol.
        symbols_since_commit += 1
        elapsed = (datetime.now(timezone.utc) - last_commit_at).total_seconds()
        if (
            index == total_symbols
            or symbols_since_commit >= GENE_REFERENCE_PROGRESS_COMMIT_SYMBOLS
            or elapsed >= GENE_REFERENCE_PROGRESS_COMMIT_SECONDS
        ):
            await _commit_progress(symbol, index)
            last_commit_at = datetime.now(timezone.utc)
            symbols_since_commit = 0

    return GeneBulkRefreshOut(
        human_assemblies=len(human_context.assemblies),
        gene_symbols=total_symbols,
        updated_records=updated_records,
        completed_at=datetime.now(timezone.utc),
    )


async def _requester_refusal(session: AsyncSession, job_row: RowMapping) -> str | None:
    """Why the refresh is not run for the account that asked for it (``requester_refusal``);
    None for the refresh a start queues, which is no account's."""
    return await requester_refusal(
        job_row.get("requested_by_id"), job_row.get("requested_by"), _REQUESTER_REFUSALS, session=session
    )


async def _beat_gene_reference_job(*, job_id: str, worker_id: str) -> bool:
    """Write the job's heartbeat, in a session of its own, while the job is this worker's and
    running. Committed. False when no row changed: another worker has taken the job up, or it
    has ended."""
    session_factory = get_postgres_sessionmaker()
    async with session_factory() as session:
        result = await session.execute(
            text(
                """
                UPDATE gene_info_refresh_jobs
                SET heartbeat_at = :heartbeat_at
                WHERE id = CAST(:job_id AS uuid)
                  AND worker_id = :worker_id
                  AND status = 'running'
                """
            ),
            {"job_id": job_id, "worker_id": worker_id, "heartbeat_at": datetime.now(timezone.utc)},
        )
        await session.commit()
    return rows_matched(result) == 1


async def _with_heartbeat(work: Awaitable[_T], *, job_id: str, worker_id: str) -> _T:
    """Await ``work`` while writing the job's heartbeat every GENE_REFERENCE_HEARTBEAT_SECONDS.

    Raises _JobTakenOver, with ``work`` cancelled, once a heartbeat finds the job no longer this
    worker's. As in the import and knowledgebase workers, a heartbeat that fails is logged and
    the work goes on: the next one may reach the database again."""
    task = asyncio.ensure_future(work)
    try:
        while True:
            done, _pending = await asyncio.wait({task}, timeout=GENE_REFERENCE_HEARTBEAT_SECONDS)
            if task in done:
                return task.result()
            try:
                still_ours = await _beat_gene_reference_job(job_id=job_id, worker_id=worker_id)
            except Exception as exc:  # noqa: BLE001 - logged by type only; the work goes on
                logger.warning(
                    "Gene reference refresh job %s: heartbeat not written (%s)", job_id, describe_error(exc)
                )
                continue
            if not still_ours:
                raise _JobTakenOver()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
        elif not task.cancelled():
            # Work that ended as a heartbeat found the job another worker's: its result, or its
            # error, is no longer the run's.
            task.exception()


async def _end_failed_job(session: AsyncSession, *, job_id: str, worker_id: str, error: str) -> None:
    """End the job failed with ``error`` while it is this worker's, and free its slot for the
    next refresh. A job another worker has taken up is left to that worker."""
    now = datetime.now(timezone.utc)
    await session.execute(
        text(
            """
            UPDATE gene_info_refresh_jobs
            SET
                status = 'failed',
                active_slot = NULL,
                worker_id = NULL,
                current_symbol = NULL,
                error = :error,
                heartbeat_at = :now,
                completed_at = :now
            WHERE id = CAST(:job_id AS uuid)
              AND worker_id = :worker_id
            """
        ),
        {"job_id": job_id, "worker_id": worker_id, "error": error, "now": now},
    )
    await session.commit()


async def run_gene_reference_refresh_job(
    *,
    job_id: str,
    worker_id: str,
) -> None:
    """Run a job this worker has taken up: queued, or taken again after its worker stopped.

    The refresh runs only for an active administrator, as the routes that queue it require: a
    job whose account no longer exists, has been deactivated or is no longer an administrator
    when a worker takes it up ends failed, saying why
    (``REQUESTER_GONE_ERROR``, ``REQUESTER_INACTIVE_ERROR``, ``REQUESTER_NOT_ADMIN_ERROR``),
    before any gene record is written. The account is checked as the job starts, also when it
    is taken again: one deactivated or demoted while the refresh runs has it run to its end.

    One worker runs a job at a time. Another worker takes a running job up once its
    heartbeat is older than GENE_REFERENCE_STALE_HEARTBEAT, so the heartbeat is written while
    the bulk sources load as well as with the refresh's progress. Once the job is found to be
    another worker's, this run stops and writes nothing more to it; a run that fails ends the
    job failed only while it is still this worker's, as a run that completes does.
    """
    session_factory = get_postgres_sessionmaker()
    async with session_factory() as session:
        job_result = await session.execute(
            text(
                """
                SELECT id::text AS id, symbol, requested_by, requested_by_id::text AS requested_by_id
                FROM gene_info_refresh_jobs
                WHERE id = CAST(:job_id AS uuid)
                  AND worker_id = :worker_id
                  AND status = 'running'
                """
            ),
            {"job_id": job_id, "worker_id": worker_id},
        )
        job_row = job_result.mappings().first()
        if job_row is None:
            return
        try:
            refusal = await _requester_refusal(session, job_row)
            if refusal is not None:
                # The log names the job, not the account: the job's record names its requester.
                logger.warning(
                    "Gene reference refresh job %s not run: the account that requested it is no "
                    "longer an active administrator",
                    job_id,
                )
                await _end_failed_job(session, job_id=job_id, worker_id=worker_id, error=refusal)
                return
            job_symbol = str(job_row.get("symbol") or "").strip() or None
            # Load the bulk sources before choosing which genes to refresh: HGNC is
            # what says which human genes exist, so the gene set is derived from it
            # rather than from whichever symbols the assembly's annotation happens to
            # carry. A whole-cohort refresh consults every source for every gene, so it
            # loads them unrestricted. The load can outlast the stale window, so the
            # job's heartbeat is written while it runs.
            bulk_context = await _with_heartbeat(
                load_human_gene_bulk_context(symbols=[job_symbol] if job_symbol else None),
                job_id=job_id,
                worker_id=worker_id,
            )
            if job_symbol is None:
                # The names every search and panel reads a gene by, from the file read whole and
                # committed before the slow refresh of each gene, so a new instance has them early.
                await replace_gene_names(session, bulk_context.datasets["hgnc_complete_set"])
                await session.commit()
            human_context, grouped_by_symbol = await _load_human_gene_groups(
                session,
                symbol=job_symbol,
                bulk_context=bulk_context,
            )
            result = await _refresh_grouped_human_gene_info(
                session,
                job_id=job_id,
                worker_id=worker_id,
                human_context=human_context,
                grouped_by_symbol=grouped_by_symbol,
                bulk_context=bulk_context,
            )
            await session.execute(
                text(
                    """
                    UPDATE gene_info_refresh_jobs
                    SET
                        status = 'completed',
                        active_slot = NULL,
                        worker_id = NULL,
                        current_symbol = NULL,
                        completed_symbols = :completed_symbols,
                        total_symbols = :total_symbols,
                        updated_records = :updated_records,
                        human_assemblies = :human_assemblies,
                        heartbeat_at = :heartbeat_at,
                        completed_at = :completed_at
                    WHERE id = CAST(:job_id AS uuid)
                      AND worker_id = :worker_id
                    """
                ),
                {
                    "job_id": job_id,
                    "worker_id": worker_id,
                    "completed_symbols": result.gene_symbols,
                    "total_symbols": result.gene_symbols,
                    "updated_records": result.updated_records,
                    "human_assemblies": result.human_assemblies,
                    "heartbeat_at": datetime.now(timezone.utc),
                    "completed_at": result.completed_at,
                },
            )
            await session.commit()
        except _JobTakenOver:
            # Another worker has taken the job up (this one had been silent past the stale
            # window) or it has ended: the run stops, and what it wrote since its last commit is
            # dropped. The other worker's run writes every gene record again.
            await session.rollback()
            logger.warning(
                "Gene reference refresh job %s stopped: it is no longer this worker's", job_id
            )
        except Exception as exc:
            # A failed statement leaves the transaction taking nothing more until it is rolled
            # back, and what the run wrote since its last commit is dropped with it. The job ends
            # failed only while it is still this worker's: a job another worker has taken up
            # meanwhile is that worker's to end. The job's error, which the admin page shows, and
            # the log name the error by its kind, never by its text: a failed statement's text
            # quotes the values it was given, a source's error the address it read.
            logger.error("Gene reference refresh job %s failed (%s)", job_id, describe_error(exc))
            try:
                await session.rollback()
                await _end_failed_job(session, job_id=job_id, worker_id=worker_id, error=_failed_refresh(exc))
            except Exception as end_error:  # noqa: BLE001 - logged by type; the run's own error is raised
                logger.error(
                    "Gene reference refresh job %s could not be marked failed (%s); another worker "
                    "takes it up once its heartbeat is stale",
                    job_id,
                    describe_error(end_error),
                )
            raise


async def gene_reference_refresh_worker(stop_event: asyncio.Event | None = None) -> None:
    session_factory = get_postgres_sessionmaker()
    worker_id = JobTable.new_worker_id()
    while True:
        if stop_event is not None and stop_event.is_set():
            return
        try:
            async with session_factory() as session:
                job_row = await claim_next_gene_reference_refresh_job(
                    session,
                    worker_id=worker_id,
                )
            if job_row is None:
                await asyncio.sleep(GENE_REFERENCE_WORKER_POLL_SECONDS)
                continue
            await run_gene_reference_refresh_job(
                job_id=job_row["id"],
                worker_id=worker_id,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover
            logger.exception("Gene reference refresh worker encountered an unexpected error")
            await asyncio.sleep(GENE_REFERENCE_WORKER_POLL_SECONDS)


stop_gene_reference_worker = stop_worker
