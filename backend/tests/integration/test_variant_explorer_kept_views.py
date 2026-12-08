"""The Variant Explorer's gene and transcript views kept between requests
(``variant_explorer_views``, on ``kept_computations``), on real ClickHouse and Postgres.

On the cohort of ``test_variant_carrier_summary_clickhouse`` (written again here, apart, in two
fresh projects P1 and P2), every page and sort a kept view serves is the page its own sum gives,
under a matrix of filters, sorts and pages, and reads no variant; a user whose projects differ is
never served another's sums; and a write of a family in scope, a member taken out of a family and
a new same-individual link each have the next request sum the view again, which then counts what
a sum of its own counts.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from backend.tests.integration._datastores import run_closing_stores
from backend.tests.integration.test_variant_carrier_summary_clickhouse import (
    _ASSEMBLY,
    _record,
    _scope,
    _up_to_date,
    cohort,
)

pytestmark = pytest.mark.integration

__all__ = ["cohort"]

_FILTERS = [
    pytest.param({}, id="unfiltered"),
    pytest.param({"include_imputed": True}, id="imputed-included"),
    pytest.param({"impacts": ["MODERATE"]}, id="annotation"),
    pytest.param({"gene": "SYNGENE1"}, id="gene"),
    pytest.param({"variant_type": "SNV", "chromosome": "chr13", "start": 62_300_150}, id="locus"),
]
_GENE_PAGES = [(sort, order, offset) for sort in ("variants", "carriers", "gene") for order in ("asc", "desc") for offset in (0, 1)]
_TRANSCRIPT_PAGES = [
    (sort, order, offset, selection)
    for sort in ("variants", "carriers", "transcript", "gene")
    for order in ("asc", "desc")
    for offset in (0, 1)
    for selection in ("all", "mane", "canonical")
]


class _Reads:
    """The views as one user reads them (``scope``), counting the sums: each reads the
    summary's windows once."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, scope: Any) -> None:
        from backend.app.services import variant_explorer_views as views

        self.views = views
        self.scope = scope
        self.sums = 0
        original = views.explorer_windows

        async def counted(*args: Any) -> Any:
            self.sums += 1
            return await original(*args)

        async def resolve(*_args: Any) -> Any:
            return self.scope

        monkeypatch.setattr(views, "explorer_windows", counted)
        monkeypatch.setattr(views, "resolve_scope", resolve)

    async def genes(self, session: Any, filters: Any, sort: str = "variants", order: str = "desc", offset: int = 0) -> Any:
        return await self.views.explorer_gene_view(
            session, user=None, filters=filters, sort=sort, order=order, offset=offset, page_size=1
        )

    async def transcripts(
        self, session: Any, filters: Any, sort: str = "variants", order: str = "desc", offset: int = 0, selection: str = "all"
    ) -> Any:
        return await self.views.explorer_transcript_view(
            session, user=None, filters=filters, transcripts=selection, sort=sort, order=order, offset=offset, page_size=1
        )

    async def own(self, read: Callable[[], Awaitable[Any]]) -> Any:
        """``read``'s page summed on its own, nothing kept."""
        self.views.forget_kept_explorer_views()
        return await read()


@pytest.mark.parametrize("filters", _FILTERS)
def test_a_kept_view_serves_every_page_and_sort_as_its_own_sum(
    cohort: dict[str, Any], filters: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.variant_explorer_service import GlobalVariantFilters

    reads = _Reads(monkeypatch, _scope(cohort, "P1", "P2"))
    search = GlobalVariantFilters(**filters)

    async def _run() -> list[tuple[Any, ...]]:
        await _up_to_date(cohort)
        outcomes: list[tuple[Any, ...]] = []
        async with get_postgres_sessionmaker()() as session:
            for sort, order, offset in _GENE_PAGES:
                reads.views.forget_kept_explorer_views()
                own = await reads.genes(session, search, sort, order, offset)
                # Kept from another page and sort of the same view.
                reads.views.forget_kept_explorer_views()
                await reads.genes(session, search, "gene", "asc", 1)
                before = reads.sums
                served = await reads.genes(session, search, sort, order, offset)
                outcomes.append(("genes", sort, order, offset, own, served, reads.sums - before))
            for sort, order, offset, selection in _TRANSCRIPT_PAGES:
                reads.views.forget_kept_explorer_views()
                own = await reads.transcripts(session, search, sort, order, offset, selection)
                reads.views.forget_kept_explorer_views()
                await reads.transcripts(session, search, "transcript", "asc", 1, selection)
                before = reads.sums
                served = await reads.transcripts(session, search, sort, order, offset, selection)
                outcomes.append(("transcripts", sort, order, offset, own, served, reads.sums - before))
        return outcomes

    outcomes = run_closing_stores(_run)
    assert any(outcome[4].total for outcome in outcomes)
    for *label, own, served, sums in outcomes:
        assert served == own, label
        assert sums == 0, label


def test_users_with_other_projects_never_share_a_kept_view(
    cohort: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each user's view is summed over their own projects, and is what a sum of its own gives,
    # whichever user read the view first.
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.variant_explorer_service import GlobalVariantFilters

    reads = _Reads(monkeypatch, _scope(cohort, "P1", "P2"))
    scopes = [("P1", "P2"), ("P1",), ("P2",)]

    async def _run() -> list[tuple[Any, ...]]:
        await _up_to_date(cohort)
        outcomes: list[tuple[Any, ...]] = []
        async with get_postgres_sessionmaker()() as session:
            own: dict[tuple[str, ...], Any] = {}
            for projects in scopes:
                reads.scope = _scope(cohort, *projects)
                reads.views.forget_kept_explorer_views()
                own[projects] = await reads.genes(session, GlobalVariantFilters(), "gene", "asc")
            reads.views.forget_kept_explorer_views()
            for projects in (*scopes, *scopes):
                reads.scope = _scope(cohort, *projects)
                before = reads.sums
                served = await reads.genes(session, GlobalVariantFilters(), "gene", "asc")
                outcomes.append((projects, own[projects], served, reads.sums - before))
        return outcomes

    outcomes = run_closing_stores(_run)
    # The scopes count SYNGENE1's carriers apart.
    assert len({outcome[1].genes[0].carriers for outcome in outcomes}) == 3
    for index, (projects, own, served, sums) in enumerate(outcomes):
        assert served == own, projects
        # Summed the first time each user asks, kept the second.
        assert sums == (1 if index < len(scopes) else 0), projects


def test_a_write_a_member_taken_out_or_a_link_sums_the_view_again(
    cohort: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy import text

    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_variant_storage import insert_small_variant_records
    from backend.app.services.family_variant_write_lock import SMALL_VARIANTS, lock_family_variant_writes
    from backend.app.services.variant_explorer_service import GlobalVariantFilters

    reads = _Reads(monkeypatch, _scope(cohort, "P1", "P2"))
    families, samples, names = cohort["families"], cohort["samples"], cohort["names"]

    async def write() -> None:
        # A writer of D's variants takes its contribution out before its first write.
        async with get_postgres_sessionmaker()() as session:
            async with session.begin():
                await lock_family_variant_writes(session, families["D"], [SMALL_VARIANTS])
                await insert_small_variant_records(
                    _ASSEMBLY,
                    families["D"],
                    [cohort["projects"]["P1"]],
                    [_record("13-62300651-A-G", {names["PROBAND-D"]: "0/1"})],
                )

    async def take_out() -> None:
        async with get_postgres_sessionmaker()() as session:
            await session.execute(
                text(
                    "UPDATE family_members SET active = false "
                    "WHERE family_id = CAST(:f AS uuid) AND sample_id = CAST(:s AS uuid)"
                ),
                {"f": families["C"], "s": samples["MOTHER-C"]},
            )
            await session.commit()

    async def link() -> None:
        async with get_postgres_sessionmaker()() as session:
            await session.execute(
                text(
                    "INSERT INTO family_relationships (family_id, relationship_type, sample_id_a, sample_id_b) "
                    "VALUES (CAST(:f AS uuid), 'same_individual', CAST(:a AS uuid), CAST(:b AS uuid))"
                ),
                {"f": families["A"], "a": samples["MOTHER-A"], "b": samples["PROBAND-C"]},
            )
            await session.commit()

    async def _run() -> list[tuple[Any, ...]]:
        outcomes: list[tuple[Any, ...]] = []
        await _up_to_date(cohort)
        every = GlobalVariantFilters()
        async with get_postgres_sessionmaker()() as session:
            reads.views.forget_kept_explorer_views()
            await reads.genes(session, every)
            await reads.transcripts(session, every)
        changes: tuple[tuple[str, Callable[[], Awaitable[Any]]], ...] = (
            ("write", write),
            ("taken out", take_out),
            ("link", link),
            ("up to date", lambda: _up_to_date(cohort)),
        )
        for label, change in changes:
            await change()
            async with get_postgres_sessionmaker()() as session:
                before = reads.sums
                genes = await reads.genes(session, every)
                transcripts = await reads.transcripts(session, every)
                sums = reads.sums - before
                kept_again = reads.sums
                await reads.genes(session, every)
                await reads.transcripts(session, every)
                kept_again = reads.sums - kept_again
                own_genes = await reads.own(lambda: reads.genes(session, every))
                own_transcripts = await reads.own(lambda: reads.transcripts(session, every))
                # Both kept for the next change (the transcripts are, from their own sum).
                await reads.genes(session, every)
                outcomes.append((label, sums, kept_again, genes == own_genes, transcripts == own_transcripts))
        return outcomes

    outcomes = run_closing_stores(_run)
    # Each change has both views summed again, then kept, counting what their own sums count.
    assert outcomes == [
        ("write", 2, 0, True, True),
        ("taken out", 2, 0, True, True),
        ("link", 2, 0, True, True),
        ("up to date", 2, 0, True, True),
    ]
