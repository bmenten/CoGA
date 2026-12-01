"""The gene penetrance load's own rules (``gene_penetrance_jobs``), without a database: the check
that refuses a source naming fewer than half the genes it named in the current list, and the
daily check behind ``GENE_PENETRANCE_WEEKLY_LOAD``, on by default (the owner's decision), which
runs only with the setting on, survives a check that fails and stops with the server.

``integration/test_gene_penetrance_jobs_postgres.py`` runs the loads and the check against real
Postgres. Synthetic values only.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from backend.app.core.config import Settings
from backend.app.services import gene_penetrance_jobs as jobs

_CURRENT = {"hpo_genes": 150, "panelapp_genes": 100}


def test_the_weekly_load_is_on_by_default() -> None:
    assert Settings.model_fields["gene_penetrance_weekly_load"].default is True


@pytest.mark.parametrize(
    ("hpo_genes", "panelapp_genes", "refused"),
    [
        (150, 100, None),
        # Half of what the current list named is still kept; fewer is refused.
        (75, 50, None),
        (74, 100, "HPO names 74 genes with incomplete penetrance, fewer than half of the 150 it named in the current list."),
        (150, 49, "PanelApp names 49 genes with incomplete penetrance, fewer than half of the 100 it named in the current list."),
    ],
)
def test_a_source_that_names_fewer_than_half_its_genes_is_refused(
    hpo_genes: int, panelapp_genes: int, refused: str | None
) -> None:
    assert jobs.source_drop_refusal(_CURRENT, hpo_genes, panelapp_genes) == refused


def test_the_first_list_has_nothing_to_be_compared_with() -> None:
    assert jobs.source_drop_refusal(None, 1, 1) is None


def test_the_check_runs_only_with_the_setting_on_survives_a_failure_and_stops_with_the_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checks: list[int] = []

    async def check() -> None:
        checks.append(1)
        raise RuntimeError("the database is gone")

    monkeypatch.setattr(jobs, "check_gene_penetrance_list", check)
    monkeypatch.setattr(jobs, "FIRST_CHECK_DELAY", timedelta(seconds=0))
    monkeypatch.setattr(jobs, "CHECK_INTERVAL", timedelta(seconds=0.01))

    async def run(enabled: bool) -> None:
        monkeypatch.setattr(jobs.settings, "gene_penetrance_weekly_load", enabled)
        await jobs.start_gene_penetrance_weekly_load()
        await asyncio.sleep(0.05)
        await jobs.stop_gene_penetrance_weekly_load()

    asyncio.run(run(False))
    assert checks == []
    asyncio.run(run(True))
    # A check that fails is logged, and the next one runs all the same.
    assert len(checks) > 1
    asyncio.run(jobs.stop_gene_penetrance_weekly_load())  # stopping a stopped check is nothing
