"""The "In CoGA" SV count read from ``SV/cohort_sites`` equals the count read from every family's
``SV/entries``, through every write of a family's SVs.

``sv_cohort_recurrence`` reads the other families' SVs from ``SV/cohort_sites``, which the SV
writers keep. ``_sv_recurrence_oracle`` reads the same rule straight from the other families'
``entries`` rows and their details' mates. In ClickHouse, over a cohort of seeded random SVs
(``test_sv_cohort_recurrence_integration._random_cohort``) and SVs at the rule's edges (spans
overlapped by exactly 80 % and by a base less, a span 1.25 times as long and a base longer,
insertions and breakends 1 kb away and a base further, a mate 1 kb away, a base further and on
another chromosome, a TRA against a BND, a DEL:ME and a LOSS against a DEL, non-carriers), every
family's counts, families and samples, and the SVs ``max_other_families`` leaves out (0 to 3),
are the oracle's after each write:

* every family's insert, one family under two projects;
* a family's delete, and one caller's delete;
* a change of a family's projects (copy, then prune) that also takes rows left under projects
  the family is not linked to;
* a rewrite of a caller's rows (the per-sample upload's and the sample delete's write);
* an import's overwrite, then its restore from the snapshot.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration.test_sv_cohort_recurrence_integration import _random_cohort, _sv

pytestmark = pytest.mark.integration

# An assembly of its own, so no other test's SVs count.
_ASSEMBLY = "SVCOHORTSITES"
_CARRIER = {"PROBAND": "0/1"}


def _edges() -> tuple[list[Any], dict[str, list[Any]]]:
    """The family's SVs at the rule's edges and the other families' calls around them."""
    family = [
        _sv("t-del", "DEL", "11", 1_000_000, 1_009_999, _CARRIER),
        _sv("t-dup", "DUP", "11", 3_000_000, 3_009_999, _CARRIER),
        _sv("t-inv", "INV", "11", 5_000_000, 5_009_999, _CARRIER),
        _sv("t-ins", "INS", "12", 2_000_000, 2_000_000, _CARRIER),
        _sv("t-bnd", "BND", "12", 4_000_000, 4_000_000, _CARRIER, mate=("13", 7_000_000)),
    ]
    others = {
        "EDGE1": [
            # Exactly 80 %; a base less; 1.25 times as long; 1 kb; a breakend and mate 1 kb away.
            _sv("e1-del", "DEL", "11", 1_002_000, 1_011_999, _CARRIER),
            _sv("e1-dup", "DUP", "11", 3_002_001, 3_012_000, _CARRIER),
            _sv("e1-inv", "INV", "11", 5_000_000, 5_012_499, _CARRIER),
            _sv("e1-ins", "INS", "12", 2_001_000, 2_001_000, _CARRIER),
            _sv("e1-bnd", "BND", "12", 4_001_000, 4_001_000, _CARRIER, mate=("13", 7_001_000)),
        ],
        "EDGE2": [
            # A base past each edge, but a TRA 1 kb away with its mate 1 kb away.
            _sv("e2-del", "DEL", "11", 1_002_001, 1_012_000, _CARRIER),
            _sv("e2-dup", "DUP", "11", 3_000_000, 3_012_500, _CARRIER),
            _sv("e2-inv", "INV", "11", 5_002_000, 5_011_999, _CARRIER),
            _sv("e2-ins", "INS", "12", 2_001_001, 2_001_001, _CARRIER),
            _sv("e2-bnd", "BND", "12", 4_000_000, 4_000_000, _CARRIER, mate=("13", 7_001_001)),
            _sv("e2-tra", "TRA", "12", 3_999_000, 3_999_000, _CARRIER, mate=("13", 6_999_000)),
        ],
        "EDGE3": [
            # A LOSS no sample carries, a carried DEL:ME, a mate on another chromosome.
            _sv("e3-loss", "LOSS", "11", 1_000_000, 1_009_999, {"PROBAND": "0/0", "MOTHER": "./."}),
            _sv("e3-del-me", "DEL:ME", "11", 1_001_000, 1_010_999, {"MOTHER": "0/1", "FATHER": "1/1"}),
            _sv("e3-bnd", "BND", "12", 4_000_500, 4_000_500, _CARRIER, mate=("14", 7_000_000)),
            _sv("e3-ins", "INS", "12", 1_999_000, 1_999_000, _CARRIER),
        ],
    }
    return family, others


def _with_source(records: list[Any], source: str) -> list[Any]:
    from dataclasses import replace

    return [replace(record, source=source, variant_id=f"{record.variant_id}-{source}") for record in records]


def test_the_cohort_sites_count_as_the_entries_do_through_every_write() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client, execute_clickhouse
    from backend.app.services import clickhouse_variant_storage as storage
    from backend.app.services.clickhouse_family_snapshot import (
        discard_family_clickhouse_snapshot,
        restore_family_clickhouse_state,
        snapshot_family_clickhouse_state,
    )
    from backend.app.services.clickhouse_variant_ids import _structural_table_name
    from backend.app.services.sv_cohort_recurrence import (
        recurrent_structural_variant_keys,
        structural_recurrence_counts,
    )
    from backend.tests.integration import _sv_recurrence_oracle as oracle

    random_family, random_others = _random_cohort(seed=20261207)
    edge_family, edge_others = _edges()
    cohort = {"TARGET": random_family + edge_family, **random_others, **edge_others}
    uuids = {name: str(uuid4()) for name in cohort}
    project, second, third = (str(uuid4()) for _ in range(3))
    # EDGE3 is stored under two projects; O3 has a second caller's calls of its SVs.
    projects = {name: [project, second] if name == "EDGE3" else [project] for name in cohort}
    family_rows = ["e.family_guid = %(family_guid)s", "e.sign = 1"]

    async def counts(read: Any, family: str) -> dict[int, tuple[int, int]]:
        # The table holds what the entries hold, whoever's calls the count leaves out: none here.
        params: dict[str, Any] = {"family_guid": family}
        rows = await execute_clickhouse(
            f"SELECT key, other_families, other_samples FROM ({read(_ASSEMBLY, family_rows, params=params)})", params
        )
        return {int(key): (int(families), int(samples)) for key, families, samples in rows}

    async def left_out(family: str, max_other_families: int) -> set[int]:
        params: dict[str, Any] = {"family_guid": family}
        keys = recurrent_structural_variant_keys(_ASSEMBLY, family_rows, max_other_families, uncounted=(), params=params)
        return {int(key) for (key,) in await execute_clickhouse(keys, params)}

    async def left_out_by_oracle(family: str, max_other_families: int) -> set[int]:
        params: dict[str, Any] = {"family_guid": family}
        clause = oracle.recurrent_structural_variant_clause(_ASSEMBLY, family_rows, max_other_families, params=params)
        rows = await execute_clickhouse(
            f"SELECT DISTINCT e.key FROM {_structural_table_name(_ASSEMBLY, 'entries')} AS e"
            f" WHERE {' AND '.join(family_rows)} AND NOT ({clause})",
            params,
        )
        return {int(key) for (key,) in rows}

    async def compare(step: str) -> int:
        """Every family's counts and left-out SVs, as the oracle reads them; how many SVs
        another family carries."""
        matched = 0
        for name, family in uuids.items():
            read = await counts(partial(structural_recurrence_counts, uncounted=()), family)
            expected = await counts(oracle.structural_recurrence_counts, family)
            assert read == expected, (step, name)
            for most in range(4):
                assert await left_out(family, most) == await left_out_by_oracle(family, most), (step, name, most)
            matched += len(read)
        return matched

    async def sites_of(name: str) -> int:
        rows = await execute_clickhouse(
            f"SELECT count() FROM {_structural_table_name(_ASSEMBLY, 'cohort_sites')} WHERE family_guid = %(family)s",
            {"family": uuids[name]},
        )
        return int(rows[0][0])

    async def _run() -> None:
        try:
            for name, records in cohort.items():
                await storage.insert_structural_variant_records(_ASSEMBLY, uuids[name], projects[name], records)
            await storage.insert_structural_variant_records(
                _ASSEMBLY, uuids["O3"], [project], _with_source(cohort["O3"], "spectre")
            )
            assert await compare("insert") > 30

            await storage.delete_family_structural_variants(_ASSEMBLY, uuids["O2"])
            assert await sites_of("O2") == 0
            await compare("family delete")

            await storage.delete_family_structural_variants(_ASSEMBLY, uuids["O3"], source="spectre")
            await compare("source delete")

            # Rows left under projects EDGE1 is not linked to, by a change that did not finish:
            # the copy replaces those under ``third``, the prune deletes those under ``stale``.
            stale = str(uuid4())
            for left_under, leftover in (
                (third, _sv("e1-left-dup", "DUP", "11", 3_000_000, 3_009_999, {"FATHER": "0/1"})),
                (stale, _sv("e1-left-inv", "INV", "11", 5_000_000, 5_009_999, {"MOTHER": "0/1"})),
            ):
                await storage.insert_structural_variant_records(_ASSEMBLY, uuids["EDGE1"], [left_under], [leftover])
            await compare("leftover rows")
            await storage.copy_family_variants_to_projects(
                _ASSEMBLY, uuids["EDGE1"], project_ids=[project, third], linked_project_ids=[project]
            )
            await compare("project copy")
            await storage.prune_family_variant_projects(_ASSEMBLY, uuids["EDGE1"], project_ids=[third])
            await compare("project prune")

            stored = await storage.fetch_family_structural_variant_rows(_ASSEMBLY, uuids["O4"], source="sniffles")
            await storage.rewrite_family_structural_variants(
                _ASSEMBLY, uuids["O4"], stored[: len(stored) // 2], source="sniffles", stored=stored
            )
            await compare("rewrite")

            snapshot = await snapshot_family_clickhouse_state(_ASSEMBLY, uuids["EDGE2"])
            try:
                await storage.replace_family_structural_variants(
                    _ASSEMBLY, uuids["EDGE2"], [project], edge_family[:2]
                )
                await compare("overwrite")
                await restore_family_clickhouse_state(snapshot)
            finally:
                await discard_family_clickhouse_snapshot(snapshot)
            await compare("restore")
        finally:
            for family in uuids.values():
                await storage.delete_family_structural_variants(_ASSEMBLY, family)
            await close_clickhouse_client()

    asyncio.run(_run())
