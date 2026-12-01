"""Loads of the list of genes known for incomplete penetrance, and the daily check that loads it
once a week (the owner's decisions of 2026-12-01).

A load reads HPO's newest release and every PanelApp gene entry (``gene_penetrance_sources``) and
stores the genes they name as a new list (``gene_penetrance_lists``, ``gene_penetrance_genes``),
which is the current list from then on, when its genes, diseases and panel versions differ from
the current list's; otherwise it ends ``unchanged`` and stores nothing. Its checks refuse what a
source served when the source's own checks refuse it, and when a source names fewer than half the
genes it named in the current list (``MAX_SOURCE_DROP``): the load ends ``refused`` and the
current list stays. A list is kept as it was stored (append-only). The list, its job's end and the
current list's check are one transaction: a load that is stopped, or whose job was taken for
gone, stores nothing.

An administrator asks for a load on the Reference page. With ``GENE_PENETRANCE_WEEKLY_LOAD`` on
(the default), a check once a day, the first ten minutes after a start, loads the list as
``gene-penetrance-weekly`` when no load has ended completed or unchanged in the past seven days:
a new instance has its first list minutes after its start, and a load refused or not completed
is tried again the next day. As for the other reference loads (``reference_load_jobs``), the job
is a row of ``gene_penetrance_load_jobs`` run as a background task of the process that queued it,
one queued or running at a time, with a worker and a heartbeat. The load reads public sources
only and takes nothing from the account that asked: who asked decides when it runs, not what it
stores, so an administrator's load runs as the check's does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Mapping
from datetime import timedelta
from typing import Any
from uuid import uuid4

import httpx
from fastapi import HTTPException
from sqlalchemy import RowMapping, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.coga_logging import describe_error, error_text
from ..core.config import settings
from ..core.postgres import get_postgres_sessionmaker
from ..schemas import GenePenetranceListOut, GenePenetranceLoadJobOut, GenePenetranceStatusOut
from .access_control import CurrentUser
from .gene_penetrance_sources import (
    HpoAnnotation,
    PanelappRead,
    PenetranceGene,
    PenetranceSourceRefused,
    content_sha256,
    gene_record,
    merge_penetrance_genes,
    penetrance_http_client,
    read_hpo_annotation,
    read_panelapp,
)
from .hpo_release_download import HpoReleaseUnavailable, fetch_latest_hpo_release
from .reference_load_jobs import JobClosed, JobTable

logger = logging.getLogger(__name__)

# Who asked for the load the daily check queues.
WEEKLY_REQUESTER = "gene-penetrance-weekly"
# The check loads the list when no load has ended completed or unchanged for this long.
LOAD_INTERVAL = timedelta(days=7)
FIRST_CHECK_DELAY = timedelta(minutes=10)
CHECK_INTERVAL = timedelta(days=1)
# A source that names fewer than this share of the genes it named in the current list is refused.
MAX_SOURCE_DROP = 0.5
# A load reads about 330 pages of PanelApp in about ten minutes; one that runs this long is stopped.
LOAD_TIMEOUT = timedelta(hours=1)
HEARTBEAT_SECONDS = 30.0
STALE_HEARTBEAT = timedelta(minutes=10)
_UNCHANGED = "Nothing was stored: the current list is unchanged."
_STALE_ERROR = (
    "Interrupted: no sign of its load for "
    f"{int(STALE_HEARTBEAT.total_seconds() // 60)} minutes; the server running it was probably "
    f"restarted or redeployed. {_UNCHANGED} Load it again."
)

# Each queued load's task, kept until it ends: the event loop holds only a weak reference to a
# task, and one nothing else refers to may be collected before it is done.
_RUNNING: set[asyncio.Task[None]] = set()
_worker_task: asyncio.Task[None] | None = None

_JOBS = JobTable(
    table="gene_penetrance_load_jobs",
    what="gene penetrance load",
    claimed="requested_by",
    stale_window=STALE_HEARTBEAT,
    stale_error=_STALE_ERROR,
    heartbeat_seconds=HEARTBEAT_SECONDS,
    log=logger,
)

_JOB_COLUMNS = (
    "id::text AS id, status, requested_by, requested_at, started_at, completed_at, hpo_release, "
    "panelapp_entries_read, panelapp_entries_total, list_id::text AS list_id, error"
)
_LIST_COLUMNS = (
    "id::text AS id, loaded_at, loaded_by, hpo_release, hpo_annotation_version, hpo_phenotype_sha256, "
    "hpo_genes_to_disease_sha256, panelapp_read_at, panelapp_entries, content_sha256, hpo_genes, "
    "panelapp_genes"
)
# Ends the job, in the transaction that stores (or finds) its list, while it is this worker's,
# with the PanelApp entries it read.
_END_WITH_LIST = text(
    """
    UPDATE gene_penetrance_load_jobs
    SET status = :status, worker_id = NULL, completed_at = now(), list_id = CAST(:list_id AS uuid),
        panelapp_entries_read = :entries, panelapp_entries_total = :entries
    WHERE id = CAST(:job_id AS uuid) AND worker_id = :worker_id
    RETURNING id
    """
)


def _job_out(row: RowMapping) -> GenePenetranceLoadJobOut:
    return GenePenetranceLoadJobOut(**dict(row))


async def current_gene_penetrance_list(session: AsyncSession) -> RowMapping | None:
    """The current list, the newest stored, without its genes; None before the first load."""
    return (
        await session.execute(
            text(f"SELECT {_LIST_COLUMNS} FROM gene_penetrance_lists ORDER BY loaded_at DESC LIMIT 1")
        )
    ).mappings().first()


async def _list_out(session: AsyncSession, row: RowMapping) -> GenePenetranceListOut:
    genes = (
        await session.execute(
            text(
                "SELECT gene_symbol, hgnc_id, hpo_diseases, panelapp_panels FROM gene_penetrance_genes "
                "WHERE list_id = CAST(:list_id AS uuid) ORDER BY gene_symbol"
            ),
            {"list_id": row["id"]},
        )
    ).mappings().all()
    return GenePenetranceListOut.model_validate({**row, "genes": [dict(gene) for gene in genes]})


async def get_gene_penetrance_status(session: AsyncSession) -> GenePenetranceStatusOut:
    """Whether the daily check loads the list, the active load, the ten latest, and the current
    list with its genes, as the Reference page polls them. A job whose worker is gone is closed
    here first."""
    await _JOBS.close_stale(session)
    await session.commit()
    rows = (
        await session.execute(
            text(f"SELECT {_JOB_COLUMNS} FROM gene_penetrance_load_jobs ORDER BY requested_at DESC LIMIT 10")
        )
    ).mappings().all()
    jobs = [_job_out(row) for row in rows]
    current = await current_gene_penetrance_list(session)
    return GenePenetranceStatusOut(
        weekly_load=settings.gene_penetrance_weekly_load,
        active_job=next((job for job in jobs if job.status in ("queued", "running")), None),
        recent_jobs=jobs,
        current=await _list_out(session, current) if current is not None else None,
    )


async def _queue(session: AsyncSession, requested_by: str) -> GenePenetranceLoadJobOut:
    """Queue a load as ``requested_by``. 409 while another load is queued or running."""
    try:
        await _JOBS.close_stale(session)
        row = (
            await session.execute(
                text(
                    "INSERT INTO gene_penetrance_load_jobs (status, requested_by) "
                    f"VALUES ('queued', :requested_by) RETURNING {_JOB_COLUMNS}"
                ),
                {"requested_by": requested_by},
            )
        ).mappings().one()
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(
            status_code=409, detail="A gene penetrance load is already queued or running."
        ) from exc
    return _job_out(row)


def _start(job_id: str) -> None:
    task = asyncio.create_task(_run_job(job_id))
    _RUNNING.add(task)
    task.add_done_callback(_RUNNING.discard)


async def queue_gene_penetrance_load(
    session: AsyncSession, *, requested_by: CurrentUser
) -> GenePenetranceLoadJobOut:
    """Queue the administrator's load of the list and start it in the background."""
    job = await _queue(session, str(requested_by.email))
    _start(str(job.id))
    return job


def source_drop_refusal(current: Mapping[Any, Any] | None, hpo_genes: int, panelapp_genes: int) -> str | None:
    """Why the list read is refused against the current one: a source names fewer than half the
    genes it named there (``MAX_SOURCE_DROP``), as when its format changed. None to store it."""
    if current is None:
        return None
    for source, read, before in (
        ("HPO", hpo_genes, int(current["hpo_genes"])),
        ("PanelApp", panelapp_genes, int(current["panelapp_genes"])),
    ):
        if read < before * (1 - MAX_SOURCE_DROP):
            return (
                f"{source} names {read} genes with incomplete penetrance, fewer than half of the "
                f"{before} it named in the current list."
            )
    return None


async def _store_list(
    session: AsyncSession,
    *,
    loaded_by: str,
    hpo: HpoAnnotation,
    panelapp: PanelappRead,
    genes: list[PenetranceGene],
    digest: str,
) -> str:
    """Insert the list and its genes in the caller's transaction; its id."""
    list_id = (
        await session.execute(
            text(
                """
                INSERT INTO gene_penetrance_lists (
                    loaded_by, hpo_release, hpo_annotation_version, hpo_phenotype_sha256,
                    hpo_genes_to_disease_sha256, panelapp_read_at, panelapp_entries, content_sha256,
                    hpo_genes, panelapp_genes, genes
                )
                VALUES (
                    :loaded_by, :hpo_release, :hpo_annotation_version, :hpo_phenotype_sha256,
                    :hpo_genes_to_disease_sha256, :panelapp_read_at, :panelapp_entries, :content_sha256,
                    :hpo_genes, :panelapp_genes, :genes
                )
                RETURNING id::text
                """
            ),
            {
                "loaded_by": loaded_by,
                "hpo_release": hpo.release,
                "hpo_annotation_version": hpo.version,
                "hpo_phenotype_sha256": hpo.phenotype_sha256,
                "hpo_genes_to_disease_sha256": hpo.genes_to_disease_sha256,
                "panelapp_read_at": panelapp.read_at,
                "panelapp_entries": panelapp.entries,
                "content_sha256": digest,
                "hpo_genes": len(hpo.genes),
                "panelapp_genes": len(panelapp.genes),
                "genes": len(genes),
            },
        )
    ).scalar_one()
    await session.execute(
        text(
            "INSERT INTO gene_penetrance_genes (list_id, gene_symbol, hgnc_id, hpo_diseases, panelapp_panels) "
            "VALUES (CAST(:list_id AS uuid), :gene_symbol, :hgnc_id, CAST(:hpo_diseases AS jsonb), "
            "CAST(:panelapp_panels AS jsonb))"
        ),
        [
            {
                **record,
                "list_id": list_id,
                "hpo_diseases": json.dumps(record["hpo_diseases"]),
                "panelapp_panels": json.dumps(record["panelapp_panels"]),
            }
            for record in map(gene_record, genes)
        ],
    )
    return str(list_id)


async def _read_sources(job_id: str, owner: str) -> tuple[HpoAnnotation, PanelappRead]:
    """HPO's newest release and PanelApp, read, with the job's progress written as it goes."""
    release = (await fetch_latest_hpo_release()).release_date
    if not await _JOBS.update(job_id, owner, "hpo_release = :release", {"release": release}):
        raise JobClosed()
    progress = _JOBS.progress(job_id, owner)

    async def write(read: int, total: int) -> None:
        await progress.write(
            "panelapp_entries_read = :read, panelapp_entries_total = :total", {"read": read, "total": total}
        )

    async with penetrance_http_client() as http:
        hpo = await read_hpo_annotation(http, release)
        panelapp = await read_panelapp(http, write)
    return hpo, panelapp


async def _load(job_id: str, owner: str, requested_by: str) -> None:
    hpo, panelapp = await asyncio.wait_for(_read_sources(job_id, owner), timeout=LOAD_TIMEOUT.total_seconds())
    genes = merge_penetrance_genes(hpo, panelapp)
    digest = content_sha256(genes)
    async with get_postgres_sessionmaker()() as session:
        current = await current_gene_penetrance_list(session)
        if current is not None and current["content_sha256"] == digest:
            status, list_id = "unchanged", str(current["id"])
        else:
            refusal = source_drop_refusal(current, len(hpo.genes), len(panelapp.genes))
            if refusal is not None:
                raise PenetranceSourceRefused(refusal)
            status = "completed"
            list_id = await _store_list(
                session, loaded_by=requested_by, hpo=hpo, panelapp=panelapp, genes=genes, digest=digest
            )
        ended = (
            await session.execute(
                _END_WITH_LIST,
                {
                    "status": status,
                    "list_id": list_id,
                    "entries": panelapp.entries,
                    "job_id": job_id,
                    "worker_id": owner,
                },
            )
        ).first()
        if ended is None:
            await session.rollback()
            raise JobClosed()
        await session.commit()
    logger.info("Gene penetrance load %s ended %s: %d genes", job_id, status, len(genes))


async def _run_job(job_id: str) -> None:
    # Every step, the claim included, is inside the error handling: a job left queued or running
    # once this ends would refuse every later load until it is closed as stale.
    worker_id = f"{os.getpid()}-{uuid4().hex}"
    owner: str | None = None  # this worker, once it has taken the job
    try:
        job = await _JOBS.claim(job_id, worker_id)
        if job is None:
            logger.info("Gene penetrance load %s is no longer queued; not started", job_id)
            return
        owner = worker_id
        await _load(job_id, owner, str(job["requested_by"]))
    except JobClosed:
        logger.warning("Gene penetrance load %s was closed while it ran; stopped without storing a list", job_id)
    except PenetranceSourceRefused as exc:
        logger.error("Gene penetrance load %s refused what a source served", job_id)
        await _JOBS.record_end(job_id, owner, "refused", f"{error_text(exc)[:2000]} {_UNCHANGED}")
    except (httpx.HTTPError, HpoReleaseUnavailable, asyncio.TimeoutError) as exc:
        logger.error("Gene penetrance load %s could not read its sources (%s)", job_id, describe_error(exc))
        await _JOBS.record_end(
            job_id, owner, "failed", f"HPO or PanelApp could not be read ({describe_error(exc)}). {_UNCHANGED}"
        )
    except Exception as exc:  # noqa: BLE001 - the job's error names it by type; nothing is stored
        logger.error("Gene penetrance load %s failed (%s)", job_id, describe_error(exc))
        await _JOBS.record_end(
            job_id, owner, "failed", f"The gene penetrance load failed ({describe_error(exc)}). {_UNCHANGED}"
        )


async def check_gene_penetrance_list() -> GenePenetranceLoadJobOut | None:
    """One check: the list loaded, run to its end, when no load has ended completed or unchanged
    within ``LOAD_INTERVAL``. The load as it ended; None when none is due or another is active."""
    async with get_postgres_sessionmaker()() as session:
        due = (
            await session.execute(
                text(
                    "SELECT NOT EXISTS (SELECT 1 FROM gene_penetrance_load_jobs "
                    "WHERE status IN ('completed', 'unchanged') "
                    "AND completed_at > now() - CAST(:interval AS interval))"
                ),
                {"interval": LOAD_INTERVAL},
            )
        ).scalar_one()
        if not due:
            return None
        try:
            job = await _queue(session, WEEKLY_REQUESTER)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
            logger.info("The weekly gene penetrance load waits: another load is active")
            return None
    await _run_job(str(job.id))
    async with get_postgres_sessionmaker()() as session:
        row = (
            await session.execute(
                text(f"SELECT {_JOB_COLUMNS} FROM gene_penetrance_load_jobs WHERE id = CAST(:job AS uuid)"),
                {"job": str(job.id)},
            )
        ).mappings().one()
    return _job_out(row)


async def _worker() -> None:
    await asyncio.sleep(FIRST_CHECK_DELAY.total_seconds())
    while True:
        try:
            await check_gene_penetrance_list()
        except Exception as exc:  # noqa: BLE001 - logged; the next day's check runs all the same
            logger.error("The weekly gene penetrance check failed (%s)", describe_error(exc))
        await asyncio.sleep(CHECK_INTERVAL.total_seconds())


async def start_gene_penetrance_weekly_load() -> None:
    """Start the daily check, when ``GENE_PENETRANCE_WEEKLY_LOAD`` is on."""
    global _worker_task
    if settings.gene_penetrance_weekly_load and _worker_task is None:
        _worker_task = asyncio.create_task(_worker())


async def stop_gene_penetrance_weekly_load() -> None:
    """Stop the daily check. A load it runs stops with it, storing nothing: its job is closed as
    stale by a later status read, and the next check loads the list again."""
    global _worker_task
    task, _worker_task = _worker_task, None
    if task is None:
        return
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task

