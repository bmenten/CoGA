"""The gene penetrance list's load against real Postgres (``gene_penetrance_jobs``).

With HPO and PanelApp served by stand-ins, this checks that

* a load is refused (409) while another is queued or running;
* a load run to its end stores the list and its genes, which the status serves as the current
  list, and ends ``completed`` with the list;
* a load that reads the same genes ends ``unchanged`` with the current list and stores nothing,
  and one that reads a panel's new version stores a new list, the current one from then on;
* a load whose PanelApp names fewer than half the genes of the current list ends ``refused``,
  saying why, and one whose source cannot be read ends ``failed``: neither stores a list and the
  current list stays;
* a load whose job was closed while it ran (its worker taken for gone) stores nothing;
* a variant's gene is read from the current list alone, in any case;
* the daily check loads the list only when no load has ended completed or unchanged in seven
  days, as ``gene-penetrance-weekly``, and waits while another load is active.

The lists are append-only and the integration database is shared, so each test reads genes of
its own and judges the current list by the newest. Skipped unless ``RUN_INTEGRATION=1`` (see
conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.app.services.gene_penetrance_sources import (
    HpoAnnotation,
    HpoDisease,
    PanelappPanel,
    PanelappRead,
)

pytestmark = pytest.mark.integration

RELEASE = date(2026, 9, 1)


@pytest.fixture()
def jobs():
    from backend.app.services import gene_penetrance_jobs

    return gene_penetrance_jobs


class Sources:
    """What the stand-ins for HPO and PanelApp serve: genes of this test's own."""

    def __init__(self) -> None:
        tag = uuid4().hex[:8].upper()
        self.hpo_genes = {f"HPO{tag}{n}": [HpoDisease(f"OMIM:{n}", f"Disorder {n}", "MENDELIAN")] for n in range(4)}
        self.panelapp_genes = {f"PA{tag}{n}": (f"HGNC:{n}", [PanelappPanel(n, f"Panel {n}", "1.0")]) for n in range(4)}
        self.failure: Exception | None = None

    def hpo(self) -> HpoAnnotation:
        return HpoAnnotation(RELEASE, "2026-09-02", "a" * 64, "b" * 64, dict(self.hpo_genes))

    def panelapp(self) -> PanelappRead:
        return PanelappRead(datetime.now(timezone.utc), 400, dict(self.panelapp_genes))


def _with_sources(jobs, monkeypatch: pytest.MonkeyPatch, test) -> None:
    """Run ``test(sm, sources)`` against the loaded schema, with no load active and HPO and
    PanelApp served by stand-ins."""
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema

    served = Sources()

    async def latest() -> SimpleNamespace:
        if served.failure is not None:
            raise served.failure
        return SimpleNamespace(release_date=RELEASE)

    async def read_hpo(_client: httpx.AsyncClient, release: date) -> HpoAnnotation:
        assert release == RELEASE
        return served.hpo()

    async def read_panelapp(_client: httpx.AsyncClient, progress: Callable[[int, int], Awaitable[None]]) -> PanelappRead:
        await progress(400, 400)
        return served.panelapp()

    monkeypatch.setattr(jobs, "fetch_latest_hpo_release", latest)
    monkeypatch.setattr(jobs, "read_hpo_annotation", read_hpo)
    monkeypatch.setattr(jobs, "read_panelapp", read_panelapp)
    monkeypatch.setattr(jobs, "_start", lambda job_id: None)  # each test runs the job itself

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                # The rule is global and the integration database is shared: no active load.
                await s.execute(text("DELETE FROM gene_penetrance_load_jobs WHERE status IN ('queued', 'running')"))
                await s.commit()
            await test(sm, served)
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


async def _load(jobs, sm) -> dict[str, Any]:
    """An administrator's load, queued and run to its end: its job as it ended."""
    async with sm() as s:
        job = await jobs.queue_gene_penetrance_load(s, requested_by=SimpleNamespace(email="admin@example.org"))
    await jobs._run_job(str(job.id))
    return await _job(sm, str(job.id))


async def _job(sm, job_id: str) -> dict[str, Any]:
    async with sm() as s:
        row = (
            await s.execute(
                text(
                    "SELECT status, requested_by, hpo_release, panelapp_entries_read, panelapp_entries_total, "
                    "list_id::text AS list_id, error FROM gene_penetrance_load_jobs WHERE id = CAST(:j AS uuid)"
                ),
                {"j": job_id},
            )
        ).mappings().one()
    return dict(row)


async def _status(jobs, sm):
    async with sm() as s:
        return await jobs.get_gene_penetrance_status(s)


async def _list_count(sm) -> int:
    async with sm() as s:
        return int((await s.execute(text("SELECT count(*) FROM gene_penetrance_lists"))).scalar_one())


def test_one_load_at_a_time(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, _served: Sources) -> None:
        async with sm() as s:
            first = await jobs.queue_gene_penetrance_load(s, requested_by=SimpleNamespace(email="admin@example.org"))
        async with sm() as s:
            with pytest.raises(HTTPException) as refused:
                await jobs.queue_gene_penetrance_load(s, requested_by=SimpleNamespace(email="admin@example.org"))
        assert refused.value.status_code == 409
        await jobs._run_job(str(first.id))
        assert (await _job(sm, str(first.id)))["status"] == "completed"

    _with_sources(jobs, monkeypatch, test)


def test_a_load_stores_the_list_the_status_serves_as_current(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, served: Sources) -> None:
        job = await _load(jobs, sm)

        assert job["status"] == "completed" and job["error"] is None
        assert job["hpo_release"] == RELEASE
        assert (job["panelapp_entries_read"], job["panelapp_entries_total"]) == (400, 400)
        current = (await _status(jobs, sm)).current
        assert current is not None and current.id == job["list_id"]
        assert current.loaded_by == "admin@example.org"
        assert (current.hpo_release, current.hpo_annotation_version) == (RELEASE, "2026-09-02")
        assert (current.hpo_genes, current.panelapp_genes, current.panelapp_entries) == (4, 4, 400)
        by_symbol = {gene.gene_symbol: gene for gene in current.genes}
        assert sorted(by_symbol) == sorted([*served.hpo_genes, *served.panelapp_genes])
        hpo_gene = next(iter(served.hpo_genes))
        assert [d.id for d in by_symbol[hpo_gene].hpo_diseases] == ["OMIM:0"]
        assert by_symbol[hpo_gene].panelapp_panels == []
        panelapp_gene = next(iter(served.panelapp_genes))
        assert by_symbol[panelapp_gene].hgnc_id == "HGNC:0"
        assert [(p.id, p.version) for p in by_symbol[panelapp_gene].panelapp_panels] == [(0, "1.0")]

    _with_sources(jobs, monkeypatch, test)


def test_the_same_genes_store_nothing_and_a_new_panel_version_a_new_list(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, served: Sources) -> None:
        first = await _load(jobs, sm)
        lists = await _list_count(sm)

        again = await _load(jobs, sm)
        assert again["status"] == "unchanged" and again["list_id"] == first["list_id"]
        assert await _list_count(sm) == lists

        symbol = next(iter(served.panelapp_genes))
        served.panelapp_genes[symbol] = ("HGNC:0", [PanelappPanel(0, "Panel 0", "1.1")])
        newer = await _load(jobs, sm)
        assert newer["status"] == "completed" and newer["list_id"] != first["list_id"]
        current = (await _status(jobs, sm)).current
        assert current is not None and current.id == newer["list_id"]

    _with_sources(jobs, monkeypatch, test)


def test_a_refused_or_failed_load_keeps_the_current_list(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, served: Sources) -> None:
        stored = await _load(jobs, sm)
        lists = await _list_count(sm)

        # PanelApp names one gene of the four it named: its format changed, say.
        served.panelapp_genes = dict(list(served.panelapp_genes.items())[:1])
        refused = await _load(jobs, sm)
        assert refused["status"] == "refused" and refused["list_id"] is None
        assert "PanelApp names 1 genes with incomplete penetrance, fewer than half of the 4" in refused["error"]
        assert refused["error"].endswith("Nothing was stored: the current list is unchanged.")

        served.failure = httpx.ConnectError("unreachable")
        failed = await _load(jobs, sm)
        assert failed["status"] == "failed" and failed["list_id"] is None
        assert failed["error"].startswith("HPO or PanelApp could not be read (ConnectError)")

        assert await _list_count(sm) == lists
        current = (await _status(jobs, sm)).current
        assert current is not None and current.id == stored["list_id"]

    _with_sources(jobs, monkeypatch, test)


def test_a_load_whose_job_was_closed_while_it_ran_stores_nothing(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, served: Sources) -> None:
        lists = await _list_count(sm)

        async def read_while_closed(_client: httpx.AsyncClient, _progress: Callable[[int, int], Awaitable[None]]) -> PanelappRead:
            # The job is taken for gone (its worker silent) while PanelApp is read.
            async with sm() as s:
                await s.execute(
                    text(
                        "UPDATE gene_penetrance_load_jobs SET status = 'failed', worker_id = NULL, "
                        "completed_at = now(), error = 'Interrupted' WHERE status = 'running'"
                    )
                )
                await s.commit()
            return served.panelapp()

        monkeypatch.setattr(jobs, "read_panelapp", read_while_closed)
        job = await _load(jobs, sm)

        assert (job["status"], job["list_id"], job["error"]) == ("failed", None, "Interrupted")
        assert await _list_count(sm) == lists

    _with_sources(jobs, monkeypatch, test)


def test_a_gene_is_read_from_the_current_list_alone(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.services.gene_penetrance import gene_penetrance_of

    async def test(sm, served: Sources) -> None:
        await _load(jobs, sm)
        symbol = next(iter(served.hpo_genes))
        async with sm() as s:
            # Asked in any case, beside a gene no list names and a variant without a gene.
            found = await gene_penetrance_of(s, [symbol.lower(), None, "NOTONTHELIST"])
        assert list(found) == [symbol]
        assert [(d.id, d.association) for d in found[symbol].hpo_diseases] == [("OMIM:0", "MENDELIAN")]

        # The next list no longer names it: the gene is read from that list, not the one before.
        del served.hpo_genes[symbol]
        assert (await _load(jobs, sm))["status"] == "completed"
        async with sm() as s:
            assert await gene_penetrance_of(s, [symbol]) == {}

    _with_sources(jobs, monkeypatch, test)


async def _week_without_a_load(sm) -> None:
    """No load has ended completed or unchanged in the past week."""
    async with sm() as s:
        await s.execute(
            text(
                "UPDATE gene_penetrance_load_jobs SET completed_at = now() - interval '8 days' "
                "WHERE status IN ('completed', 'unchanged')"
            )
        )
        await s.commit()


def test_the_daily_check_loads_the_list_once_a_week(jobs, monkeypatch: pytest.MonkeyPatch) -> None:
    async def test(sm, _served: Sources) -> None:
        await _week_without_a_load(sm)

        job = await jobs.check_gene_penetrance_list()
        assert job is not None and job.status == "completed"
        assert job.requested_by == "gene-penetrance-weekly"

        # The list was loaded today: the next check loads nothing.
        assert await jobs.check_gene_penetrance_list() is None

        # A week on, while another load is queued, the check waits for the next day.
        await _week_without_a_load(sm)
        async with sm() as s:
            await jobs.queue_gene_penetrance_load(s, requested_by=SimpleNamespace(email="admin@example.org"))
        assert await jobs.check_gene_penetrance_list() is None
        async with sm() as s:
            await s.execute(text("DELETE FROM gene_penetrance_load_jobs WHERE status = 'queued'"))
            await s.commit()

    _with_sources(jobs, monkeypatch, test)
