"""What an overwrite changed in the variants a family has reviewed, on real Postgres and
ClickHouse (``reviewed_variant_changes``).

A family's rows are written, reviewed, copied as an import copies them and replaced, as an
overwrite does. The rows as they were and as they are are read by the module's own SQL:

- a tagged variant whose genotype, filter and impact changed, a classified one that is gone, an SV
  whose copy number and filter changed, an insertion of another length under its ID and an SV now called a
  little beside its place are each on the clinical audit trail and on the family's list; an
  unchanged one (phase and depth aside), one nobody reviewed and one whose review is empty are not;
- a variant leaves the list when its review is saved again, or an import or an upload brings its rows
  back;
- a NIPT plasma's call and an mtDNA call are compared by their share of alt reads;
- each member's own FILTER is compared, whatever another member's call failed, and the site's where
  a call keeps none;
- when the rows before the import cannot be read, every reviewed variant is listed as not compared;
- the change marks the family's submission for sign-out as changed;
- of a family with two analyses, each is told of its own callers' changes, and of theirs alone where
  an SV that is gone lies now;
- an import that stopped before it ended leaves each variant reviewed before it ended listed as not
  compared, of the kinds it was writing, once: one that was no overwrite does not, its restore does,
  and one that compared them itself does not;
- such a variant is told to be gone, or still there, by the rows the family has now;
- an upload that brings the last of a stopped restore's data again records its reviewed variants
  first, of two uploads at once one does, and an admin's replacement of the annotation manifest
  waits for it.

The import that calls it: e2e/test_e2e_failure_modes.py. Synthetic data only. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.tests.integration._datastores import (
    admin_account,
    backend_pid,
    drop_assembly_tables,
    fresh_assembly,
    fresh_species,
    run_closing_stores,
    small_variant,
    vep_annotations,
    wait_until_blocked,
    write_small_variants,
)

pytestmark = pytest.mark.integration

_CHANGED, _GONE, _SAME = "1-1000-A-G", "1-2000-C-T", "1-3000-G-A"
_UNREVIEWED, _EMPTY = "1-4000-T-C", "1-5000-T-G"
_OLD_DEL, _NEW_DEL, _CNV = "DEL-1-10000-20000", "DEL-1-10050-20010", "CNV-2-500-9000"
_INS = "INS-3-700-701"
_MOVED = {"variant_id": _NEW_DEL, "source": "sniffles"}
SR, LR = "short_read_wgs", "long_read_wgs"

Rows = tuple[list[Any], list[Any]]


def _snv(
    variant_id: str,
    genotype: str,
    *,
    impact: str = "MODERATE",
    filters: tuple[str, ...] = ("PASS",),
    dp: int = 30,
    **call: Any,
) -> Any:
    record = small_variant(variant_id, vep_annotations("Allele|SYMBOL|IMPACT", [f"{variant_id[-1]}|GENE1|{impact}"]))
    record.filters = list(filters)
    for name, value in {"gt": genotype, "dp": dp, **call}.items():
        setattr(record.calls[0], name, value)
    return record


def _sv(
    variant_id: str, sv_type: str, copy_number: int | None = None, *, source: str = "sniffles", length: int | None = None,
    call_filter: str | None = "PASS",
) -> Any:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    _, chrom, start, end = variant_id.split("-")
    return StructuralVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=int(start), end=int(end), sv_type=sv_type,
        source=source, remote_chr=None, remote_start=None, remote_end=None, sv_len=length, filters=["PASS"],
        gene_symbols=["GENE1"], annotations=[{}],
        calls=[
            StructuralVariantCall(
                sample="PROBAND", gt="0/1", qual=30.0, read_support=10, filter=call_filter, copy_number=copy_number
            )
        ],
    )


def _before() -> Rows:
    genotypes = {_CHANGED: "0/1", _GONE: "0/1", _SAME: "0|1", _UNREVIEWED: "0/1", _EMPTY: "0/1"}
    return [_snv(*row) for row in genotypes.items()], [
        _sv(_OLD_DEL, "DEL"), _sv(_CNV, "DUP", 3, call_filter=None), _sv(_INS, "INS", length=300),
    ]


def _after() -> Rows:
    return (
        [
            _snv(_CHANGED, "1/1", impact="HIGH", filters=("LowGQ",)),
            _snv(_SAME, "1|0", dp=12),
            _snv(_UNREVIEWED, "1/1"),
            _snv(_EMPTY, "1/1"),
        ],
        [_sv(_NEW_DEL, "DEL"), _sv(_CNV, "DUP", 4, call_filter="LowQual"), _sv(_INS, "INS", length=5000)],
    )


class _Family:
    """A family of a project of its own, and the steps the tests take on it."""

    def __init__(self, session: Any, tag: str, assembly: str) -> None:
        self.session, self.tag, self.assembly = session, tag, assembly
        self.identifier = f"FAM-{tag}"
        self.uuid, self.project, self.user = "", "", None

    async def one(self, sql: str, **params: Any) -> Any:
        return (await self.session.execute(text(sql), params)).scalar_one()

    async def create(self, metadata: Mapping[str, Any]) -> None:
        species = await fresh_species(self.session, f"species {self.tag}")
        assembly_id = await fresh_assembly(self.session, species, self.assembly)
        self.project = await self.one(
            "INSERT INTO projects (name, species_id, assembly_id) "
            "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text",
            n=f"project {self.tag}", s=species, a=assembly_id,
        )
        self.uuid = await self.one(
            "INSERT INTO families (family_id, metadata) VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text",
            f=self.identifier, m=json.dumps(metadata),
        )
        await self.one(
            "INSERT INTO family_projects (family_id, project_id) "
            "VALUES (CAST(:f AS uuid), CAST(:p AS uuid)) RETURNING family_id::text",
            f=self.uuid, p=self.project,
        )
        self.user = await admin_account(self.session, f"admin-{self.tag}")
        await self.session.commit()

    async def review_small_variant(self, variant_id: str, tags: Sequence[str], note: str | None = None) -> None:
        from backend.app.services.clickhouse_variant_ids import record_alleles

        await self.one(
            "INSERT INTO small_variant_reviews (family_id, analysis, variant_id, alleles, tags, note, "
            "note_updated_by, note_updated_at, updated_by) VALUES (CAST(:f AS uuid), '', :v, :alleles, "
            "CAST(:t AS jsonb), CAST(:n AS text), CASE WHEN CAST(:n AS text) IS NOT NULL THEN 'reviewer' END, "
            "CASE WHEN CAST(:n AS text) IS NOT NULL THEN now() END, 'reviewer') RETURNING id::text",
            f=self.uuid, v=variant_id, alleles=record_alleles(variant_id), t=json.dumps(list(tags)), n=note,
        )
        await self.session.commit()

    async def review_sv(self, variant_id: str, analysis: str = "") -> None:
        await self.one(
            "INSERT INTO structural_variant_reviews (family_id, analysis, variant_id, tags, updated_by) "
            "VALUES (CAST(:f AS uuid), :a, :v, '[\"report\"]', 'reviewer') RETURNING id::text",
            f=self.uuid, a=analysis, v=variant_id,
        )
        await self.session.commit()

    async def write(self, rows: Rows) -> None:
        from backend.app.services.clickhouse_variant_storage import (
            delete_family_small_variants,
            delete_family_structural_variants,
            insert_structural_variant_records,
        )

        small, structural = rows
        await delete_family_small_variants(self.assembly, self.uuid)
        await write_small_variants(self.assembly, self.uuid, [self.project], small)
        await delete_family_structural_variants(self.assembly, self.uuid)
        await insert_structural_variant_records(self.assembly, self.uuid, [self.project], structural)

    async def _context(self) -> Any:
        from backend.app.services.family_metadata_context import build_family_metadata_context

        context = await build_family_metadata_context(self.session, family_identifier=self.identifier, user=self.user)
        await self.session.commit()
        return context

    async def set_metadata(self, **values: Any) -> None:
        await self.one(
            "UPDATE families SET metadata = metadata || CAST(:m AS jsonb) WHERE id = CAST(:f AS uuid) RETURNING family_id",
            m=json.dumps(values), f=self.uuid,
        )
        await self.session.commit()

    async def overwrite(
        self, rows: Rows, *, analysis: str = "unspecified", key: str = "import-1", lose_the_copy: bool = False
    ) -> tuple[int, int]:
        """Overwrite the family's rows as the import ``key`` does; the reviewed variants it changed and
        those it could not compare."""
        from backend.app.core.clickhouse import execute_clickhouse
        from backend.app.services.clickhouse_family_snapshot import (
            discard_family_clickhouse_snapshot,
            snapshot_family_clickhouse_state,
        )
        from backend.app.services.reviewed_variant_changes import record_reviewed_variant_changes

        context = await self._context()
        snapshot = await snapshot_family_clickhouse_state(self.assembly, self.uuid)
        await self.write(rows)
        if lose_the_copy:
            for rel in ("SNV_INDEL/entries", "SV/entries"):
                await execute_clickhouse(f"DROP TABLE {snapshot.tables(rel)[1]}")
        try:
            counts = await record_reviewed_variant_changes(
                self.session, context=context, snapshot=snapshot, analysis=analysis, import_key=key, job_id="job-1",
                user=self.user,
            )
            return counts.changed, counts.not_compared
        finally:
            await discard_family_clickhouse_snapshot(snapshot)

    async def begin_import(self, key: str | None) -> int:
        """Record the imports that stopped, as the import ``key`` does before it writes, or an upload
        (None) before it ends a mark."""
        from backend.app.services.reviewed_variant_changes import record_interrupted_overwrites

        recorded = await record_interrupted_overwrites(
            self.session, context=await self._context(), user=self.user, import_key=key
        )
        await self.session.commit()
        return recorded

    async def listed(self, analysis: str | None = None) -> list[Any]:
        from backend.app.services.reviewed_variant_changes import list_reviewed_variant_changes

        return await list_reviewed_variant_changes(
            self.session, family_id=self.identifier, user=self.user, analysis=analysis
        )

    async def events(self) -> list[dict[str, Any]]:
        rows = await self.session.execute(
            text(
                "SELECT variant_id, actor, summary, before, after, metadata FROM clinical_audit_events "
                "WHERE family_id = CAST(:f AS uuid) ORDER BY created_at, variant_id"
            ),
            {"f": self.uuid},
        )
        return [dict(row) for row in rows.mappings()]


@asynccontextmanager
async def _family(metadata: Mapping[str, Any]) -> AsyncIterator[_Family]:
    from backend.app.core.clickhouse import init_clickhouse_schema
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables

    await init_clickhouse_schema()
    tag = uuid4().hex[:8]
    assembly = f"REVIEWCHANGES{tag}"
    async with get_postgres_sessionmaker()() as session:
        family = _Family(session, tag, assembly)
        await family.create(metadata)
        await ensure_clickhouse_variant_tables(assembly)
        try:
            yield family
        finally:
            await drop_assembly_tables(assembly)


def _run(scenario: Callable[[_Family], Awaitable[dict[str, Any]]], metadata: Mapping[str, Any]) -> dict[str, Any]:
    async def on_a_family() -> dict[str, Any]:
        async with _family(metadata) as family:
            return await scenario(family)

    return run_closing_stores(on_a_family, init_schema=True)


def test_the_reviewed_variants_an_overwrite_changed_are_recorded_and_listed() -> None:
    from backend.app.services.signout_submission_pg import family_submissions, write_submission

    async def scenario(family: _Family) -> dict[str, Any]:
        async def changed_since_submitted() -> bool:
            [submission] = await family_submissions(family.session, family.uuid)
            return submission.changed_at is not None

        async def submit() -> None:
            await write_submission(
                family.session, family.uuid, None, actor=family.user.username, actor_id=family.user.id,
                at=datetime.now(timezone.utc), concerns=[],
            )
            await family.session.commit()

        out: dict[str, Any] = {"admin": family.user.username}
        await family.write(_before())
        await family.review_small_variant(_CHANGED, ["report"])
        await family.review_small_variant(_GONE, ["acmg_class_4"])
        await family.review_small_variant(_SAME, [], "Seen in the reads.")
        await family.review_small_variant(_EMPTY, [])
        for variant_id in (_OLD_DEL, _CNV, _INS):
            await family.review_sv(variant_id)

        await submit()
        out["same data"] = (await family.overwrite(_before()), await family.listed(), await changed_since_submitted())
        out["recorded"] = (await family.overwrite(_after()), await changed_since_submitted())
        out["listed"], out["events"] = await family.listed(), await family.events()
        await family.session.execute(
            text(
                "UPDATE small_variant_reviews SET updated_at = clock_timestamp() "
                "WHERE variant_id = :v AND family_id = CAST(:f AS uuid)"
            ),
            {"v": _CHANGED, "f": family.uuid},
        )
        await family.session.commit()
        out["after a save"] = await family.listed()
        # The import that gives the family its first analysis: submitted as a whole, it changes too.
        await submit()
        await family.set_metadata(analyses=[LR])
        out["brought back"] = (
            await family.overwrite(_before(), analysis=LR), await family.listed(), await changed_since_submitted()
        )
        # An upload records nothing of what it brings: the rows the family has now tell.
        await family.write((_before()[0][:1], []))
        out["after an upload"] = await family.listed()
        await family.write(_before())
        out["not compared"] = (await family.overwrite(_after(), lose_the_copy=True), await family.listed())
        return out

    out = _run(scenario, {})

    assert out["same data"] == ((0, 0), [], False)
    assert out["recorded"] == ((5, 0), True)
    listed = {change.variant_id: change for change in out["listed"]}
    assert list(listed) == [_CHANGED, _GONE, _CNV, _OLD_DEL, _INS]
    assert {variant_id: (change.modality, change.status) for variant_id, change in listed.items()} == {
        _CHANGED: ("small_variant", "changed"),
        _GONE: ("small_variant", "gone"),
        _CNV: ("sv", "changed"),
        _OLD_DEL: ("sv", "gone"),
        _INS: ("sv", "changed"),
    }
    assert listed[_CHANGED].changes == ["clair3: PROBAND 0/1 → 1/1; PROBAND filter PASS → LowGQ; impact moderate → high"]
    assert listed[_CHANGED].tags == ["report"] and listed[_CHANGED].class_shown is None
    assert listed[_GONE].changes == ["clair3: no longer called (was PROBAND 0/1)"]
    assert listed[_GONE].class_shown == "Likely pathogenic - class 4" and listed[_GONE].now_as == []
    assert listed[_CNV].changes == ["sniffles: PROBAND copy number 3 → 4; PROBAND filter PASS → LowQual"]
    assert listed[_INS].changes == ["sniffles: length 300 → 5000"] and listed[_INS].now_as == []
    assert [call.model_dump() for call in listed[_OLD_DEL].now_as] == [_MOVED]

    events = {event["variant_id"]: event for event in out["events"]}
    assert set(events) == set(listed)
    assert events[_OLD_DEL]["actor"] == out["admin"]
    assert events[_OLD_DEL]["after"] == {}
    # An import that names no analysis concerns each: its event names none.
    assert events[_OLD_DEL]["metadata"] == {"modality": "sv", "job_id": "job-1", "now_as": [_MOVED]}
    assert events[_OLD_DEL]["summary"] == (
        "An overwrite import replaced the data of this reviewed variant: sniffles: no longer called "
        f"(was PROBAND 0/1). It is no longer in the data. The same SV is called as {_NEW_DEL} (sniffles)"
    )
    assert events[_CHANGED]["before"]["clair3"] == {
        "genotypes": {"PROBAND": "0/1"}, "copy_numbers": {}, "failed_filters": {"PROBAND": []}, "genes": ["GENE1"],
        "impact": "moderate", "length": None,
    }

    assert [change.variant_id for change in out["after a save"]] == [_GONE, _CNV, _OLD_DEL, _INS]
    # The rows are as each review was made on, but for the one saved on the replaced rows.
    recorded, back, changed = out["brought back"]
    assert (recorded, changed) == ((5, 0), True)
    assert [(change.variant_id, change.changes) for change in back] == [
        (_CHANGED, ["clair3: PROBAND 1/1 → 0/1; PROBAND filter LowGQ → PASS; impact high → moderate"])
    ]
    assert {change.variant_id: change.status for change in out["after an upload"]} == {
        _CHANGED: "changed", _GONE: "gone", _OLD_DEL: "gone", _CNV: "gone", _INS: "gone",
    }
    # The rows of five are known from the overwrite before it: what differs now is known too. The last
    # had changed in none.
    recorded, unread = out["not compared"]
    assert recorded == (0, 6)
    assert {change.variant_id: change.status for change in unread} == {
        _GONE: "gone", _SAME: "not_compared", _OLD_DEL: "gone", _CNV: "changed", _INS: "changed",
    }


@pytest.mark.parametrize(
    ("chrom", "source", "was", "reads"),
    [
        (
            "1", "nipt_p1a2b3c4d", "under 20 %",
            lambda alt: {"dp": 1000, "gq": None, "ad": [1000 - alt, alt], "metrics": {"TLOD": 60.0}},
        ),
        # A caller that states no allele fraction, of whose reads many say neither allele.
        ("MT", "haplotypecaller", "2 to 20 %", lambda alt: {"dp": 3000, "gq": 30.0, "ad": [1000 - alt, alt], "af": []}),
        # An mtDNA table's call: its level and its depth, no allele depths.
        ("MT", "mito", "2 to 20 %", lambda alt: {"dp": 1000, "gq": None, "ad": [], "af": [alt / 1000]}),
    ],
)
def test_a_call_whose_genotype_says_no_share_is_compared_by_its_reads(
    chrom: str, source: str, was: str, reads: Callable[[int], dict[str, Any]]
) -> None:
    variant_id = f"{chrom}-1000-A-G"

    def rows(alt_reads: int) -> Rows:
        record = _snv(variant_id, "0/1", **reads(alt_reads))
        record.source = source
        return [record], []

    async def scenario(family: _Family) -> dict[str, Any]:
        await family.write(rows(100))
        await family.review_small_variant(variant_id, ["report"])
        return {
            "another share": (await family.overwrite(rows(120)), await family.listed()),
            "another class": (await family.overwrite(rows(500)), await family.listed()),
        }

    out = _run(scenario, {})

    assert out["another share"] == ((0, 0), [])
    recorded, [change] = out["another class"]
    assert (recorded, change.status) == ((1, 0), "changed")
    assert change.changes == [f"{source}: PROBAND alt reads {was} → alt reads 20 to 80 %"]


_Filters = tuple[str, ...]


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        # One file per sample. The site joins both calls' values: the father's failed one is there
        # before and after.
        ({"PROBAND": ("LowQual",), "FATHER1": ("LowQual",)}, {"PROBAND": ("PASS",), "FATHER1": ("LowQual",)},
         "PROBAND filter LowQual → PASS"),
        ({"PROBAND": ("LowQual",), "FATHER1": ("PASS",)}, {"PROBAND": (".",), "FATHER1": ("LowQual",)},
         "FATHER1 filter PASS → LowQual; PROBAND filter LowQual → PASS"),
        ({"PROBAND": ("PASS",), "FATHER1": ("LowQual",)}, {"PROBAND": (".",), "FATHER1": ("LowQual",)}, None),
        # A family VCF: the site's FILTER is every member's.
        (("PASS",), ("LowQual",), "FATHER1, PROBAND filter PASS → LowQual"),
    ],
    ids=["one passes now", "they change places", "no filter is a pass", "a family VCF"],
)
def test_the_filter_is_compared_per_member(
    before: dict[str, _Filters] | _Filters, after: dict[str, _Filters] | _Filters, said: str | None
) -> None:
    def rows(filters: dict[str, _Filters] | _Filters) -> Rows:
        own = filters if isinstance(filters, dict) else {}
        site = filters if isinstance(filters, tuple) else tuple(dict.fromkeys(name for of in own.values() for name in of))
        record = _snv(_CHANGED, "0/1", filters=site)
        [call] = record.calls
        record.calls = [
            replace(call, sample=sample, filters=list(own.get(sample, ()))) for sample in ("PROBAND", "FATHER1")
        ]
        return [record], []

    async def scenario(family: _Family) -> dict[str, Any]:
        await family.write(rows(before))
        await family.review_small_variant(_CHANGED, ["report"])
        return {"recorded": await family.overwrite(rows(after)), "listed": await family.listed()}

    out = _run(scenario, {})

    assert out["recorded"] == ((1, 0) if said else (0, 0))
    assert [change.changes for change in out["listed"]] == ([[f"clair3: {said}"]] if said else [])


def _two_analyses() -> dict[str, Any]:
    from backend.app.services.family_package_records import SOURCE_KINDS

    return {
        "analyses": [LR, SR],
        "package_imports": {
            analysis: {"datasets": {}, "sources": {**{kind: [] for kind in SOURCE_KINDS}, "structural_variants": [caller]}}
            for analysis, caller in ((SR, "manta"), (LR, "sniffles"))
        },
    }


def test_each_analysis_is_told_of_its_own_callers() -> None:
    async def scenario(family: _Family) -> dict[str, Any]:
        await family.write(([], [_sv(_OLD_DEL, "DEL", source="manta"), _sv(_OLD_DEL, "DEL", source="sniffles")]))
        await family.review_sv(_OLD_DEL)
        # The long-read overwrite places the deletion elsewhere; the short-read call stays.
        await family.overwrite(
            ([], [_sv(_OLD_DEL, "DEL", source="manta"), _sv(_NEW_DEL, "DEL", source="sniffles")]), analysis=LR
        )
        return {
            "each": await family.listed(),
            LR: await family.listed(LR),
            SR: await family.listed(SR),
            "events": await family.events(),
            "another review": await another_review(family),
        }

    async def another_review(family: _Family) -> tuple[Any, ...]:
        # Reviewed in the short-read analysis alone: the long-read import has nothing to say of it.
        await family.review_sv(_CNV, SR)
        recorded = await family.overwrite(
            ([], [_sv(_OLD_DEL, "DEL", source="manta"), _sv(_NEW_DEL, "DEL"), _sv(_CNV, "DUP", 4)]), analysis=LR
        )
        return recorded, [change.variant_id for change in await family.listed()]

    out = _run(scenario, _two_analyses())

    [change] = out[LR]
    assert (change.variant_id, change.analysis, change.status) == (_OLD_DEL, LR, "gone")
    assert change.changes == ["sniffles: no longer called (was PROBAND 0/1)"]
    assert [call.model_dump() for call in change.now_as] == [_MOVED]
    assert (out[SR], out["each"]) == ([], out[LR])
    [event] = out["events"]
    assert (event["metadata"]["analysis"], event["metadata"]["now_as"]) == (LR, [_MOVED])
    # The family still holds it, as the short-read analysis' call.
    assert "It is no longer in the data" not in event["summary"]
    assert out["another review"] == ((0, 0), [_OLD_DEL])


def _entry(job_id: str | None, datasets: Sequence[str], **values: Any) -> dict[str, Any]:
    return {
        "job_id": job_id, "at": "2026-12-20T09:00:00+00:00", "analysis_type": LR, "datasets": list(datasets),
        "finished_datasets": [], "scopes": {}, **values,
    }


def _whole_family(*datasets: str) -> list[dict[str, Any]]:
    return [{"dataset": dataset, "scope": {"source": None, "samples": None}} for dataset in datasets]


async def _job(family: _Family, mode: str) -> str:
    """A package-import job of the family that ended failed, now."""
    job = await family.one(
        "INSERT INTO family_import_jobs (submitted_path, family_id, status, requested_by, metadata, completed_at) "
        "VALUES ('/imports/package', :f, 'failed', 'reviewer', CAST(:m AS jsonb), clock_timestamp()) RETURNING id::text",
        f=family.identifier, m=json.dumps({"conflict_mode": mode}),
    )
    await family.session.commit()
    return job


def test_an_import_that_stopped_leaves_the_reviewed_variants_it_was_writing_as_not_compared() -> None:
    async def scenario(family: _Family) -> dict[str, Any]:
        await family.write(_before())
        await family.review_small_variant(_CHANGED, ["report"])
        await family.review_sv(_OLD_DEL)
        overwrite, new_family, restored = [await _job(family, mode) for mode in ("overwrite", "cancel", "update")]
        # Saved after the job was ended: made on the rows the stopped import left.
        await family.review_small_variant(_SAME, ["report"])

        async def next_import(
            entries: dict[str, Any], key: str | None = "next-import"
        ) -> tuple[int, list[tuple[str, str]]]:
            await family.set_metadata(import_unfinished=entries)
            return await family.begin_import(key), [(change.variant_id, change.status) for change in await family.listed()]

        quiet = {
            new_family: _entry(new_family, ["snv", "sv_sniffles"]),
            "upload-1": _entry(None, ["snv"], whole_family=[]),
            "run-1": _entry(None, ["snv"], reviews_recorded=True),
        }
        stopped = {**quiet, overwrite: _entry(overwrite, ["snv", "coverage"])}
        out = {
            "overwrite": overwrite,
            "nothing replaced": await next_import(quiet),
            "its own": await next_import(stopped, overwrite),
            # An import that marked the family and waits for the upload's locks has stopped nowhere.
            "beside an upload": await next_import(stopped, None),
            "small variants": await next_import(stopped),
            # Once: the entry stays until its datasets are imported again.
            "again": await family.begin_import("import-after"),
        }
        out["restore"] = await next_import({restored: _entry(restored, ["sv_sniffles"], whole_family=[])})
        out["events"] = await family.events()
        return out

    out = _run(scenario, {"analyses": [LR]})

    assert out["nothing replaced"] == out["its own"] == out["beside an upload"] == (0, [])
    assert out["small variants"] == (1, [(_CHANGED, "not_compared")])
    assert out["again"] == 0
    assert out["restore"] == (1, [(_CHANGED, "not_compared"), (_OLD_DEL, "not_compared")])
    of_import, of_restore = out["events"]
    assert (of_import["variant_id"], of_import["before"], of_import["after"]) == (_CHANGED, None, None)
    assert of_import["metadata"] == {
        "modality": "small_variant", "analysis": LR, "job_id": None, "interrupted_import": out["overwrite"], "now_as": [],
    }
    # A restore rewrites the rows of every analysis.
    assert (of_restore["variant_id"], "analysis" in of_restore["metadata"]) == (_OLD_DEL, False)


def test_after_an_import_that_stopped_the_list_says_which_reviewed_variants_are_gone() -> None:
    async def scenario(family: _Family) -> dict[str, Any]:
        async def listed() -> list[tuple[str, str, list[str]]]:
            return [(change.variant_id, change.status, change.changes) for change in await family.listed()]

        await family.write(_before())
        for variant_id in (_CHANGED, _GONE, _SAME):
            await family.review_small_variant(variant_id, ["report"])
        # An import removes a variant, changes another and stops; the next one brings the same rows.
        await family.write(_after())
        await family.set_metadata(import_unfinished={"stopped": _entry(None, ["snv"])})
        out: dict[str, Any] = {"recorded": await family.begin_import("import-1"), "at once": await listed()}
        out["next"] = (await family.overwrite(_after()), len(await family.events()), await listed())
        # A restore that failed compared the rows it left: the next import has nothing to add.
        await family.set_metadata(import_unfinished={"import-2": _entry(None, ["snv"], whole_family=[])})
        await family.overwrite(_before(), key="import-2")
        out["compared"] = (await family.begin_import("import-3"), await listed())
        return out

    out = _run(scenario, {"analyses": [LR]})

    unknown = ["The rows as they were and as they are could not be compared."]
    assert out["recorded"] == 3
    assert out["at once"] == [
        (_CHANGED, "not_compared", unknown),
        (_GONE, "gone", ["Its rows as they were are not known."]),
        (_SAME, "not_compared", unknown),
    ]
    assert out["next"] == ((0, 0), 3, out["at once"])
    assert out["compared"] == (0, [(variant_id, "not_compared", unknown) for variant_id in (_CHANGED, _GONE, _SAME)])


async def _stopped_restore(family: _Family) -> Any:
    """The context of a family with a reviewed SV, whose last import stopped while putting it back."""
    await family.review_sv(_OLD_DEL)
    restored = await _job(family, "update")
    await family.set_metadata(import_unfinished={restored: _entry(restored, ["sv_sniffles"], whole_family=[])})
    return await family._context()


def test_two_uploads_at_once_record_a_stopped_restore_once() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.reviewed_variant_changes import record_interrupted_overwrites

    async def scenario(family: _Family) -> dict[str, Any]:
        context = await _stopped_restore(family)
        sessions = get_postgres_sessionmaker()
        async with sessions() as other:
            first = await record_interrupted_overwrites(family.session, context=context, user=family.user)
            pid = await backend_pid(other)
            second = asyncio.create_task(record_interrupted_overwrites(other, context=context, user=family.user))
            # It has read the mark as it was, and waits for the family's row.
            await wait_until_blocked(sessions, pid)
            await family.session.commit()
            recorded = first, await asyncio.wait_for(second, timeout=10)
            await other.commit()
        return {"recorded": recorded, "events": [event["variant_id"] for event in await family.events()]}

    out = _run(scenario, {"analyses": [LR]})

    assert out == {"recorded": (1, 0), "events": [_OLD_DEL]}


def test_an_upload_that_records_a_stopped_restore_and_a_manifest_replacement_take_turns() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import annotation_manifest_service as manifests
    from backend.app.services.reviewed_variant_changes import record_interrupted_overwrites

    async def scenario(family: _Family) -> dict[str, Any]:
        context = await _stopped_restore(family)
        sessions = get_postgres_sessionmaker()
        async with sessions() as admin:
            await record_interrupted_overwrites(family.session, context=context, user=family.user)
            pid = await backend_pid(admin)
            replacement = asyncio.create_task(
                manifests.set_family_annotation_manifest(
                    admin, family_id=family.identifier, user=family.user, modules={"vep": {"version": "112"}}
                )
            )
            await wait_until_blocked(sessions, pid)
            await manifests.merge_vcf_header_provenance(
                family.session, family_uuid=family.uuid, assembly_id=None,
                modules={"vep": {"version": "111"}}, analysis=LR, modality="snv",
            )
            await family.session.commit()
            await asyncio.wait_for(replacement, timeout=10)
        return {"events": await family.events()}

    recorded, replaced = _run(scenario, {"analyses": [LR]})["events"]

    assert recorded["variant_id"] == _OLD_DEL
    # The replacement read the manifest the upload committed as its prior.
    assert replaced["before"]["modules"]["vep"]["version"] == "111"


def test_an_upload_that_ends_a_stopped_restore_records_its_reviewed_variants_first() -> None:
    from io import BytesIO

    from fastapi import UploadFile

    from backend.app.services.family_metadata_context import family_sample_contexts
    from backend.app.services.variant_upload_service import upload_family_small_variant_file

    vcf = (
        "##fileformat=VCFv4.2\n##source=Clair3\n##FORMAT=<ID=GT,Number=1,Type=String,Description=GT>\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n1\t1000\t.\tA\tG\t30\tPASS\t.\tGT\t1/1\n"
    )

    async def scenario(family: _Family) -> dict[str, Any]:
        sample = await family.one(
            "INSERT INTO samples (sample_id, family_id, sex) VALUES (:s, CAST(:f AS uuid), 'female') RETURNING id::text",
            s=f"PROBAND-{family.tag}", f=family.uuid,
        )
        await family.one(
            "INSERT INTO family_members (family_id, sample_id, role) "
            "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'proband') RETURNING sample_id::text",
            f=family.uuid, s=sample,
        )
        await family.session.commit()
        await family.write(_before())
        await family.review_small_variant(_CHANGED, ["report"])
        entry = _entry(None, ["snv"], whole_family=_whole_family("snv"))
        entry["whole_family"][0]["scope"]["source"] = "clair3"
        await family.set_metadata(import_unfinished={"stopped": entry})
        context = await family._context()
        await upload_family_small_variant_file(
            family.session,
            context=context,
            sample_contexts=family_sample_contexts(context),
            file=UploadFile(BytesIO(vcf.replace("PROBAND", f"PROBAND-{family.tag}").encode()), filename="family.vcf"),
            overwrite=True,
            format_hint="clair3",
            uploaded_by=family.user,
        )
        return {
            "marks": await family.one(
                "SELECT metadata -> 'import_unfinished' FROM families WHERE id = CAST(:f AS uuid)", f=family.uuid
            ),
            "listed": [(change.variant_id, change.status) for change in await family.listed()],
        }

    out = _run(scenario, {})

    assert out == {"marks": None, "listed": [(_CHANGED, "not_compared")]}
