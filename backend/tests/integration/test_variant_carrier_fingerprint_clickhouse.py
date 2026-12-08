"""The carrier summary's comparison is read again exactly when one of its inputs changed
(``variant_carrier_state``), on real ClickHouse and Postgres.

With nothing changed, a reconciler round issues the two fingerprint statements alone (one
Postgres, one ClickHouse) and the comparison it serves is the one a whole read gives. Each input
of the comparison is then changed in turn, as its writers change it: a family linked to another
project, a sample linked as the same individual as a shown sample, a shown sample renamed, a
member taken out, a write of a family's rows (its data version and its markers), a contribution
taken out by the writers' hook (the markers alone), a request to empty the summary, and a family
unlinked from the assembly. Each moves the fingerprint, has the explorer name the family
pending, and has the next round read the whole comparison again and bring the family up to date.
That refresh moves the markers, so the round after it reads the whole comparison once more and
finds nothing to do; from then on a round reads the fingerprint alone.

Synthetic data only, on an assembly of the test's own. Skipped unless ``RUN_INTEGRATION=1``
(see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

pytestmark = pytest.mark.integration

_VARIANT = "13-62400101-C-T"


def _record(calls: dict[str, str]) -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    chrom, pos, ref, alt = _VARIANT.split("-")
    return SmallVariantRecord(
        variant_key=None, variant_id=_VARIANT, chr=chrom, start=int(pos), end=int(pos),
        ref=ref, alt=alt, source="clair3", rsid=None, filters=["PASS"], gene_symbols=[],
        annotations=[],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None)
            for sample, gt in calls.items()
        ],
        qual=100.0,
    )


class _Statements:
    """Counts the statements sent to each store."""

    def __init__(self) -> None:
        self.postgres = 0
        self.clickhouse = 0

    def reset(self) -> None:
        self.postgres = self.clickhouse = 0


def test_the_comparison_is_read_again_exactly_when_an_input_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import event, text

    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.core.postgres import get_postgres_engine, get_postgres_sessionmaker
    from backend.app.services import variant_carrier_state as state
    from backend.app.services import variant_carrier_summary as summary
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )

    tag = uuid4().hex[:8]
    assembly_name = f"FPRT{tag}"
    counted = _Statements()

    async def counting_clickhouse(*args: Any, **kwargs: Any) -> Any:
        counted.clickhouse += 1
        return await execute_clickhouse(*args, **kwargs)

    monkeypatch.setattr(state, "execute_clickhouse", counting_clickhouse)
    monkeypatch.setattr(summary, "execute_clickhouse", counting_clickhouse)

    async def _run() -> dict[str, Any]:
        def count_postgres(*_args: Any) -> None:
            counted.postgres += 1

        event.listen(get_postgres_engine().sync_engine, "before_cursor_execute", count_postgres)
        async with get_postgres_sessionmaker()() as session:
            species = await fresh_species(session, f"carrier-fingerprint {tag}")
            assembly_id = await fresh_assembly(session, species, assembly_name)
            projects = [
                (
                    await session.execute(
                        text(
                            "INSERT INTO projects (name, species_id, assembly_id) "
                            "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                        ),
                        {"n": f"carrier-fingerprint P{index} {tag}", "s": species, "a": assembly_id},
                    )
                ).scalar_one()
                for index in (1, 2)
            ]
            families: dict[str, str] = {}
            samples: dict[str, str] = {}
            for label, members in {"A": ("PROBAND-A", "MOTHER-A"), "B": ("PROBAND-B",)}.items():
                families[label] = (
                    await session.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                        {"f": f"FPRT-{label}-{tag}"},
                    )
                ).scalar_one()
                await session.execute(
                    text("INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"),
                    {"f": families[label], "p": projects[0]},
                )
                for name in members:
                    samples[name] = (
                        await session.execute(
                            text(
                                "INSERT INTO samples (sample_id, family_id, sex) "
                                "VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id::text"
                            ),
                            {"s": f"{name}-{tag}", "f": families[label]},
                        )
                    ).scalar_one()
                    await session.execute(
                        text(
                            "INSERT INTO family_members (family_id, sample_id, role, active) "
                            "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'proband', true)"
                        ),
                        {"f": families[label], "s": samples[name]},
                    )
            # A second sample of the mother, not a member: sorted before her first, so a link
            # makes it the person she is.
            samples["MOTHER-0"] = (
                await session.execute(
                    text(
                        "INSERT INTO samples (sample_id, family_id, sex) "
                        "VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id::text"
                    ),
                    {"s": f"MOTHER-0-{tag}", "f": families["A"]},
                )
            ).scalar_one()
            await session.commit()

        await ensure_clickhouse_variant_tables(assembly_name)

        async def write(label: str, calls: dict[str, str]) -> None:
            await insert_small_variant_records(
                assembly_name,
                families[label],
                [projects[0]],
                [_record({f"{name}-{tag}": gt for name, gt in calls.items()})],
            )

        await write("A", {"PROBAND-A": "0/1", "MOTHER-A": "0/1"})
        await write("B", {"PROBAND-B": "1/1"})

        async def fingerprint() -> tuple[tuple[str, ...], bool]:
            async with get_postgres_sessionmaker()() as session:
                return await state.cohort_fingerprint(session, assembly_id, assembly_name)

        async def pending() -> tuple[list[str], int]:
            """The families the explorer names pending, and how many Postgres statements it read
            them with (two: the fingerprint, and the whole read when it moved)."""
            counted.reset()
            async with get_postgres_sessionmaker()() as session:
                families_pending = await summary.pending_variant_carrier_families(
                    session, assembly_id, assembly_name, projects
                )
            return families_pending, counted.postgres

        async def a_round() -> tuple[summary.CarrierSummaryStatus, tuple[int, int]]:
            counted.reset()
            status = await summary.reconcile_variant_carriers(assembly_id, assembly_name)
            return status, (counted.postgres, counted.clickhouse)

        async def as_read_now() -> bool:
            """Whether the comparison served is the one a whole read gives now."""
            async with get_postgres_sessionmaker()() as session:
                served = await state.cohort_comparison(session, assembly_id, assembly_name)
                read = await state._read_comparison(session, assembly_id, assembly_name)
            return (served.desired, served.applied) == (read.desired, read.applied)

        async def sql(statement: str, params: dict[str, Any]) -> None:
            async with get_postgres_sessionmaker()() as session:
                await session.execute(text(statement), params)
                await session.commit()

        by_family = {uuid: label for label, uuid in families.items()}
        outcome: dict[str, Any] = {}
        first, _ = await a_round()
        outcome["first"] = sorted(by_family[family] for family in first.refreshed)
        settled, _ = await a_round()
        outcome["settled"] = (settled.refreshed, settled.pending)
        idle, statements = await a_round()
        outcome["idle"] = (idle.refreshed, idle.pending, statements, await as_read_now())

        changes: list[tuple[str, str, Callable[[], Awaitable[Any]]]] = [
            (
                "project link",
                "A",
                lambda: sql(
                    "INSERT INTO family_projects (family_id, project_id) VALUES (CAST(:f AS uuid), CAST(:p AS uuid))",
                    {"f": families["A"], "p": projects[1]},
                ),
            ),
            (
                "same-individual link",
                "A",
                lambda: sql(
                    "INSERT INTO family_relationships (family_id, relationship_type, sample_id_a, sample_id_b) "
                    "VALUES (CAST(:f AS uuid), 'same_individual', CAST(:a AS uuid), CAST(:b AS uuid))",
                    {"f": families["A"], "a": samples["MOTHER-A"], "b": samples["MOTHER-0"]},
                ),
            ),
            (
                "sample renamed",
                "B",
                lambda: sql(
                    "UPDATE samples SET sample_id = :s WHERE id = CAST(:i AS uuid)",
                    {"s": f"PROBAND-B-renamed-{tag}", "i": samples["PROBAND-B"]},
                ),
            ),
            (
                "member taken out",
                "A",
                lambda: sql(
                    "UPDATE family_members SET active = false "
                    "WHERE family_id = CAST(:f AS uuid) AND sample_id = CAST(:s AS uuid)",
                    {"f": families["A"], "s": samples["MOTHER-A"]},
                ),
            ),
            ("rows written", "A", lambda: write("A", {"PROBAND-A": "1/1", "MOTHER-A": "0/1"})),
            (
                "contribution taken out",
                "B",
                lambda: summary.detach_family_variant_carriers(assembly_name, families["B"]),
            ),
            ("summary emptied", "", lambda: summary._request_rebuild(assembly_name, "test")),
            (
                "family unlinked",
                "B",
                lambda: sql("DELETE FROM family_projects WHERE family_id = CAST(:f AS uuid)", {"f": families["B"]}),
            ),
        ]
        for name, label, change in changes:
            before = await fingerprint()
            await change()
            moved = await fingerprint() != before
            waiting, read_with = await pending()
            status, _statements = await a_round()
            settled, _ = await a_round()
            idle, idle_statements = await a_round()
            outcome[name] = {
                "moved": moved,
                "pending": sorted(by_family[family] for family in waiting),
                "refreshed": sorted(by_family[family] for family in status.refreshed),
                "emptied": status.emptied,
                "whole read": read_with == 2,
                "settled": (settled.refreshed, settled.pending),
                "then idle": (idle.refreshed, idle.pending, idle_statements, await as_read_now()),
            }
            outcome[name]["family"] = label
        event.remove(get_postgres_engine().sync_engine, "before_cursor_execute", count_postgres)
        return outcome

    outcome = run_closing_stores(_run, init_schema=True)
    assert outcome["first"] == ["A", "B"] and outcome["settled"] == ([], [])
    # Nothing changed: one Postgres and one ClickHouse statement, and the comparison served is
    # the one a whole read gives.
    assert outcome["idle"] == ([], [], (1, 1), True)
    for name in (
        "project link",
        "same-individual link",
        "sample renamed",
        "member taken out",
        "rows written",
        "contribution taken out",
        "family unlinked",
    ):
        seen = outcome[name]
        family = [seen["family"]]
        assert seen["moved"], name
        assert seen["pending"] == family, name
        assert seen["whole read"] and seen["refreshed"] == family, name
        assert seen["settled"] == ([], []), name
        assert seen["then idle"] == ([], [], (1, 1), True), name
    emptied = outcome["summary emptied"]
    assert emptied["moved"] and emptied["emptied"]
    assert emptied["pending"] == ["A", "B"] and emptied["refreshed"] == ["A", "B"]
    assert emptied["settled"] == ([], []) and emptied["then idle"] == ([], [], (1, 1), True)
