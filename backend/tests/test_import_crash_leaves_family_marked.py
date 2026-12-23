"""A package import that stops part-way leaves its family marked (TF-06 H16).

An import writes a family over minutes, committing as it goes. Its fail-clean logic --
remove a new family nothing imported into, put back a failed overwrite, flag the rest
``import_incomplete`` -- runs in the import's own process, so when that process ends
part-way (a restart, a crash, running out of memory) none of it runs.

So an import records its entry in the family's ``import_unfinished`` before its first
write (a new family is created with it), records each dataset there once it has finished,
and removes the entry when it ends, whichever way. These tests model that map as each
statement documents it (the SQL runs against Postgres in
integration/test_import_crash_bookkeeping_integration.py, and the whole path in
e2e/test_e2e_import_crash_leaves_family_marked.py), stop an import inside a dataset the
way a dying process does (the task is cancelled: no ``except Exception`` runs), and run
what comes after: the worker, a re-import by update, a re-import by overwrite.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.tests._package_dataset_fakes import patch_import_modules

from backend.app.core.config import settings
from backend.app.schemas import FamilyImportDatasetSummary
from backend.app.services import family_package_import as package_import
from backend.app.services import family_package_flags, family_package_marks
from backend.app.services import sv_gene_index_service, variant_ranking_cache
from backend.app.services.access_control import CurrentUser
from backend.app.services.reviewed_variant_changes import ReviewedVariantCounts
from backend.tests._family_import_fakes import (
    admin_user,
    no_family_import_hold,
    no_interrupted_overwrites,
    no_records_to_clear,
    no_reviewed_variant_changes,
    no_variant_copy,
    two_sample_context,
)
from backend.tests._kept_manifest import kept_manifest

FAMILY = "FAM001"


class _Family:
    """The family row's import state, changed as each statement documents.

    ``unfinished`` is ``metadata.import_unfinished``, ``incomplete`` is
    ``metadata.import_incomplete`` and ``imported`` is ``metadata.imported_scopes``. A
    statement is told apart by what it binds: the mark binds an ``entry``; an import's
    failure and the success path's clear bind the ``flag``, ``unfinished`` and
    ``imported_scopes`` they computed under the row's lock; and the end of a put-back
    import only its ``import_key``.
    """

    def __init__(self) -> None:
        self.unfinished: dict[str, Any] = {}
        self.incomplete: dict[str, Any] | None = None
        self.imported: dict[str, Any] | None = None
        self.events: list[tuple[Any, ...]] = []

    def session(self) -> "_FamilySession":
        return _FamilySession(self)


class _FamilySession:
    def __init__(self, family: _Family) -> None:
        self.family = family

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> Any:
        sql = " ".join(str(statement).split())
        params = params or {}
        family = self.family
        if sql.startswith("SELECT"):
            # The row's import state, read under its lock.
            row = {
                "family_uuid": "family-uuid",
                "flag": json.loads(json.dumps(family.incomplete)),
                "unfinished": json.loads(json.dumps(family.unfinished)) or None,
                "imported_scopes": json.loads(json.dumps(family.imported)),
            }
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))
        assert sql.startswith("UPDATE families"), f"unmodelled statement: {sql}"
        if "previous_import" in sql:
            # A restore puts the family's package record back with its data.
            family.events.append(("record put back",))
        elif "entry" in params:
            family.unfinished[params["import_key"]] = json.loads(params["entry"])
            family.events.append(("marked", sorted(family.unfinished[params["import_key"]]["finished_datasets"])))
        elif "payload" in params:
            # An import's failure: the merged flag, and its own entry removed.
            family.unfinished.pop(params.get("import_key"), None)
            family.incomplete = json.loads(params["payload"])
            family.events.append(("flagged",))
        elif "flag" in params:
            # An import's failure or a completed import's clear: what is left of the flag
            # and of the entries, and what the family's imports imported (null: as is).
            family.incomplete = json.loads(params["flag"])
            family.unfinished = json.loads(params["unfinished"]) or {}
            recorded = json.loads(params.get("imported_scopes", "null"))
            if recorded is not None:
                family.imported = recorded
            family.events.append(("cleared",))
        else:
            family.unfinished.pop(params["import_key"], None)
            family.events.append(("ended",))
        return SimpleNamespace(rowcount=1)

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


@pytest.fixture
def family(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Family:
    """FAM001 and its package. Registration writes the import's mark as the real one does
    (the statement ``_mark_family_import_unfinished`` makes), the datasets and the
    snapshot are stubbed per test, and the family's import state is a ``_Family``."""
    root = tmp_path / FAMILY
    root.mkdir()
    (root / "family.ped").write_text(f"{FAMILY} S1 0 0 1 2\n{FAMILY} S2 0 0 2 1\n", encoding="utf-8")
    (root / "manifest.yaml").write_text(
        f"schema_version: 1\nfamily_id: {FAMILY}\nped: family.ped\n", encoding="utf-8"
    )
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    state = _Family()
    state.root = root  # type: ignore[attr-defined]
    state.created = False  # type: ignore[attr-defined]
    state.marks = []  # type: ignore[attr-defined]

    async def register(session: Any, *, import_mark: Any = None, **_kwargs: Any):
        state.marks.append(import_mark)  # type: ignore[attr-defined]
        await family_package_marks._mark_family_import_unfinished(
            session, family_uuid="family-uuid", mark=import_mark
        )
        state.events.append(("registered",))
        return two_sample_context(), state.created  # type: ignore[attr-defined]

    @asynccontextmanager
    async def hold(_family_uuid: str, **_kwargs: Any):
        yield

    async def no_warnings(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def nothing(*_args: Any, **_kwargs: Any) -> None:
        return None

    async def default_snapshot(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(specs=())

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register)
    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold)
    patch_import_modules(monkeypatch, "hold_family_import", no_family_import_hold)
    patch_import_modules(monkeypatch, "copy_variants_to_linked_projects", no_variant_copy)
    patch_import_modules(monkeypatch, "clear_analysis_import_records", no_records_to_clear)
    patch_import_modules(monkeypatch, "record_interrupted_overwrites", no_interrupted_overwrites)
    patch_import_modules(monkeypatch, "record_reviewed_variant_changes", no_reviewed_variant_changes)
    patch_import_modules(monkeypatch, "_existing_package_entity_warnings", no_warnings)
    patch_import_modules(monkeypatch, "snapshot_family_postgres_state", default_snapshot)
    patch_import_modules(monkeypatch, "snapshot_family_clickhouse_state", default_snapshot)
    patch_import_modules(monkeypatch, "discard_family_clickhouse_snapshot", nothing)
    monkeypatch.setattr(variant_ranking_cache, "clear_family_ranking_cache", nothing)
    monkeypatch.setattr(sv_gene_index_service, "clear_family_sv_gene_index", nothing)
    return state


def _datasets(monkeypatch: pytest.MonkeyPatch, outcomes: dict[str, Any]) -> list[str]:
    """Run the datasets in ``outcomes`` order: a status ends it so, an exception fails it,
    and an ``asyncio.Event`` holds it until the test stops the import there."""
    started: list[str] = []
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries",
        lambda _validation: [
            FamilyImportDatasetSummary(dataset_type=name, status="valid") for name in outcomes
        ],
    )

    async def import_dataset(_session: Any, *, summary: Any, **_kwargs: Any) -> Any:
        started.append(summary.dataset_type)
        outcome = outcomes[summary.dataset_type]
        if isinstance(outcome, asyncio.Event):
            outcome.set()
            await asyncio.Event().wait()  # never returns: the import stops in here
        if isinstance(outcome, Exception):
            raise outcome
        return summary.model_copy(update={"status": outcome, "message": outcome})

    patch_import_modules(monkeypatch, "_import_dataset", import_dataset)
    return started


async def _import(family: _Family, *, conflict_mode: str = "update", job_id: str | None = "job-1"):
    return await package_import.execute_family_package_import(
        family.session(),  # type: ignore[arg-type]
        folder_path=family.root,  # type: ignore[attr-defined]
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        conflict_mode=conflict_mode,
        job_id=job_id,
        manifest_text=kept_manifest(family.root),  # type: ignore[attr-defined]
    )


async def _stopped_in(family: _Family, held: asyncio.Event, **kwargs: Any) -> None:
    """Run an import until it is inside the held dataset, then stop it there as a dying
    process stops: the task is cancelled, so none of its fail-clean code runs."""
    run = asyncio.create_task(_import(family, **kwargs))
    await asyncio.wait_for(held.wait(), timeout=5)
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run


# --- the mark ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_import_marks_the_family_before_it_writes_anything_of_it(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported", "coverage": "imported"})

    await _import(family)

    (mark,) = family.marks
    assert (mark.key, mark.job_id, mark.datasets) == ("job-1", "job-1", ("coverage", "snv"))
    # The mark is the first thing written, and written again once the import holds the
    # family's variant writes; each dataset is recorded once it has finished.
    assert family.events[:3] == [("marked", []), ("registered",), ("marked", [])]
    assert family.events[3:5] == [("marked", ["snv"]), ("marked", ["coverage", "snv"])]


@pytest.mark.asyncio
async def test_an_import_stopped_inside_a_dataset_leaves_its_entry_naming_what_it_had_not_finished(
    family, monkeypatch
) -> None:
    held = asyncio.Event()
    started = _datasets(monkeypatch, {"snv": "imported", "coverage": held, "repeats_trgt": "imported"})

    await _stopped_in(family, held)

    assert started == ["snv", "coverage"]
    # The entry marks the family: every dataset, and the one that finished.
    entry = family.unfinished["job-1"]
    assert entry["datasets"] == ["coverage", "repeats_trgt", "snv"]
    assert entry["finished_datasets"] == ["snv"]
    assert family_package_flags.pending_datasets(entry) == {"coverage", "repeats_trgt"}
    assert family.incomplete is None
    assert not any(event[0] in {"flagged", "cleared", "ended"} for event in family.events)


@pytest.mark.asyncio
async def test_a_dataset_that_fails_stays_pending_until_the_import_ends(family, monkeypatch) -> None:
    held = asyncio.Event()
    _datasets(
        monkeypatch,
        {"snv": RuntimeError("ClickHouse insert failed"), "sv_needlr": "skipped", "coverage": held},
    )

    await _stopped_in(family, held)

    # A failed dataset's own clean-up is best-effort, so it is not recorded as finished;
    # a skipped one wrote nothing.
    assert family_package_flags.pending_datasets(family.unfinished["job-1"]) == {"coverage", "snv"}


@pytest.mark.asyncio
async def test_an_entry_another_import_removed_while_this_one_waited_is_written_again(
    family, monkeypatch
) -> None:
    # Two imports of the family: while this one waited for the variant-write locks, the
    # other completed, overwriting everything this one lists, and its clear removed this
    # one's entry. This one then holds the locks and starts its first dataset.
    held = asyncio.Event()
    _datasets(monkeypatch, {"snv": held})

    @asynccontextmanager
    async def hold_after_the_other_import(_family_uuid: str, **_kwargs: Any):
        family.unfinished.clear()  # the other import's clear
        yield

    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold_after_the_other_import)

    await _stopped_in(family, held)

    # Written again as the first dataset starts, so a stop in it leaves the family marked.
    assert family_package_flags.pending_datasets(family.unfinished["job-1"]) == {"snv"}


@pytest.mark.asyncio
async def test_a_stop_while_a_failed_overwrite_is_put_back_leaves_every_dataset_pending(
    family, monkeypatch
) -> None:
    # snv finished, coverage failed: the restore rewrites every table, snv's included, and
    # the SV calls an earlier import brought, which this one did not carry.
    family.imported = {"sv_needlr": [{"source": None, "samples": None}]}
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})
    in_restore = asyncio.Event()

    async def snapshot(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(specs=())

    async def restore_until_the_process_dies(*_args: Any, **_kwargs: Any) -> None:
        in_restore.set()
        await asyncio.Event().wait()

    for name, value in {
        "snapshot_family_postgres_state": snapshot,
        "snapshot_family_clickhouse_state": snapshot,
        "restore_family_clickhouse_state": restore_until_the_process_dies,
    }.items():
        patch_import_modules(monkeypatch, name, value)

    await _stopped_in(family, in_restore, conflict_mode="overwrite")

    # Nothing counts as finished, snv included, though it had finished before the restore;
    # and the entry names the SV calls too.
    entry = family.unfinished["job-1"]
    assert entry["finished_datasets"] == []
    assert family_package_flags.pending_datasets(entry) == {"coverage", "snv", "sv_needlr"}


@pytest.mark.asyncio
async def test_an_import_that_fails_before_its_first_dataset_leaves_the_failure_flag(
    family, monkeypatch
) -> None:
    from fastapi import HTTPException

    _datasets(monkeypatch, {"snv": "imported", "coverage": "imported"})

    @asynccontextmanager
    async def hold_a_sample_was_deleted(_family_uuid: str, **_kwargs: Any):
        raise HTTPException(status_code=404, detail="Sample not found")
        yield  # pragma: no cover

    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold_a_sample_was_deleted)
    put_back: list[tuple[str, str]] = []

    async def put_back_record(_session: Any, family_uuid: str, record_key: str) -> None:
        family.events.append(("put back",))
        put_back.append((family_uuid, record_key))

    patch_import_modules(monkeypatch, "put_back_family_package_record", put_back_record)

    with pytest.raises(HTTPException):
        await _import(family)

    # The existing family's package record of the analysis goes back as it was, before the flag:
    # it names no delivery whose data the import never wrote.
    assert put_back == [("family-uuid", "unspecified")]
    assert family.events.index(("put back",)) < len(family.events)
    # It wrote none of its datasets: it failed, it did not stop part-way.
    assert family.unfinished == {}
    assert family.incomplete is not None
    assert family.incomplete["failed_datasets"] == ["coverage", "snv"]
    assert (family.incomplete["imported_datasets"], family.incomplete["job_id"]) == ([], "job-1")


@pytest.mark.asyncio
async def test_an_import_that_fails_before_marking_the_family_leaves_nothing(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported"})

    async def register_refused(_session: Any, **_kwargs: Any):
        raise RuntimeError("Family 'FAM001' already exists; choose update or overwrite to import data.")

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register_refused)

    with pytest.raises(RuntimeError):
        await _import(family, conflict_mode="cancel")

    assert family.unfinished == {} and family.incomplete is None


# --- how an import that runs to its end leaves the family -------------------------------


@pytest.mark.asyncio
async def test_a_completed_import_removes_its_entry(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported"})

    result = await _import(family)

    assert result.completed is True
    assert family.unfinished == {} and family.incomplete is None


@pytest.mark.asyncio
async def test_a_failed_import_swaps_its_entry_for_the_import_incomplete_flag(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})

    result = await _import(family)

    assert result.completed is False
    assert family.unfinished == {}
    assert family.incomplete is not None
    assert (family.incomplete["failed_datasets"], family.incomplete["job_id"]) == (["coverage"], "job-1")


@pytest.mark.asyncio
async def test_a_failed_overwrite_put_back_removes_its_entry(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})
    restored: list[str] = []
    owners: list[Any] = []

    async def snapshot(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(specs=())

    async def clickhouse_snapshot(*_args: Any, owner: Any = None, **_kwargs: Any) -> Any:
        owners.append(owner)
        return SimpleNamespace(specs=())

    async def restore(*_args: Any, **_kwargs: Any) -> None:
        restored.append("restored")

    async def discard(*_args: Any, **_kwargs: Any) -> None:
        return None

    for name, value in {
        "snapshot_family_postgres_state": snapshot,
        "snapshot_family_clickhouse_state": clickhouse_snapshot,
        "restore_family_clickhouse_state": restore,
        "restore_family_postgres_state": restore,
        "discard_family_clickhouse_snapshot": discard,
    }.items():
        patch_import_modules(monkeypatch, name, value)

    result = await _import(family, conflict_mode="overwrite")

    assert result.completed is False and restored == ["restored", "restored"]
    # The ClickHouse backup is named after the import (test_import_backup_cleanup.py).
    assert owners == ["job-1"]
    # Put back as it was before the import: no entry of its own, and no flag.
    assert family.unfinished == {} and family.incomplete is None
    assert ("ended",) in family.events


@pytest.mark.parametrize("put_back_fails", [False, True], ids=["put-back", "put-back-failed"])
@pytest.mark.asyncio
async def test_an_overwrite_whose_backup_fails_ends_its_entry_or_flags_the_family(
    family, monkeypatch, put_back_fails: bool
) -> None:
    # The backup failed, so the overwrite stops before its first dataset and puts the package
    # record back. Put back, the family is as it was: no entry, no flag. Not put back, the record
    # still names the import's delivery: the entry becomes the import_incomplete flag, naming its
    # datasets as failed, so the family never names a delivery whose data it does not hold.
    _datasets(monkeypatch, {"snv": "imported", "coverage": "imported"})

    async def snapshot(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(specs=())

    async def failing_clickhouse_snapshot(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("ClickHouse snapshot timed out")

    async def put_back_record(_session: Any, _family_uuid: str, _record_key: str) -> None:
        if put_back_fails:
            raise RuntimeError("Postgres went away")

    patch_import_modules(monkeypatch, "snapshot_family_postgres_state", snapshot)
    patch_import_modules(monkeypatch, "snapshot_family_clickhouse_state", failing_clickhouse_snapshot)
    patch_import_modules(monkeypatch, "put_back_family_package_record", put_back_record)

    result = await _import(family, conflict_mode="overwrite")

    assert result.completed is False and result.error is not None
    assert family.unfinished == {}
    if put_back_fails:
        assert family.incomplete is not None
        assert (family.incomplete["failed_datasets"], family.incomplete["job_id"]) == (["coverage", "snv"], "job-1")
        assert family.incomplete["imported_datasets"] == []
    else:
        assert family.incomplete is None


@pytest.mark.asyncio
async def test_a_new_family_nothing_imported_into_goes_with_its_entry(family, monkeypatch) -> None:
    family.created = True  # type: ignore[attr-defined]
    _datasets(monkeypatch, {"snv": RuntimeError("ClickHouse insert failed")})
    deleted: list[str] = []

    async def delete_shell(_session: Any, context: Any, *_args: Any, **_kwargs: Any) -> None:
        deleted.append(context.family_uuid)
        family.unfinished = {}  # the row, and its metadata, are gone

    patch_import_modules(monkeypatch, "_delete_family_shell", delete_shell)

    await _import(family, conflict_mode="cancel")

    assert deleted == ["family-uuid"]
    assert not any(event[0] in {"flagged", "cleared", "ended"} for event in family.events)


# --- after a stop: the re-imports -------------------------------------------------------


@pytest.mark.asyncio
async def test_an_update_after_a_stop_completes_but_leaves_the_family_marked(family, monkeypatch) -> None:
    held = asyncio.Event()
    _datasets(monkeypatch, {"snv": "imported", "coverage": held})
    await _stopped_in(family, held)

    # The re-import by update: coverage, half written, now "already exists" and is skipped.
    _datasets(monkeypatch, {"snv": "skipped", "coverage": "skipped"})
    result = await _import(family, job_id="job-2")

    assert result.completed is True
    # The update completes, but the family stays marked for the half-written coverage, and
    # the log says so.
    assert set(family.unfinished) == {"job-1"}
    assert family_package_flags.pending_datasets(family.unfinished["job-1"]) == {"coverage"}
    note = next(line for line in result.logs if "stays marked import-incomplete" in line)
    assert "import job job-1" in note and "coverage" in note and "overwrite" in note


@pytest.mark.asyncio
async def test_an_overwrite_that_imports_what_the_stopped_import_had_not_finished_clears_it(
    family, monkeypatch
) -> None:
    held = asyncio.Event()
    _datasets(monkeypatch, {"snv": "imported", "coverage": held})
    await _stopped_in(family, held)

    # An overwrite without coverage leaves the half-written coverage as it is.
    _datasets(monkeypatch, {"snv": "imported"})
    await _import(family, conflict_mode="overwrite", job_id="job-2")
    assert set(family.unfinished) == {"job-1"}

    # One that imports coverage again, replacing it, completes the family.
    _datasets(monkeypatch, {"coverage": "imported"})
    result = await _import(family, conflict_mode="overwrite", job_id="job-3")
    assert result.completed is True
    assert family.unfinished == {} and family.incomplete is None
    assert not any("stays marked" in line for line in result.logs)


@pytest.mark.parametrize(
    ("conflict_mode", "coverage", "restore_fails", "steps"),
    [
        ("overwrite", "imported", False, ["compared", "dropped"]),
        ("overwrite", RuntimeError("bad BED"), False, ["dropped"]),
        ("overwrite", RuntimeError("bad BED"), True, ["compared", "dropped"]),
        ("update", "imported", False, ["dropped"]),
    ],
    ids=["overwrite", "failed-overwrite", "failed-overwrite-not-put-back", "update"],
)
@pytest.mark.asyncio
async def test_an_overwrite_compares_the_reviewed_variants_before_its_backup_goes(
    family, monkeypatch, conflict_mode: str, coverage: Any, restore_fails: bool, steps: list[str]
) -> None:
    # Only an overwrite replaces rows a review was made on; one that failed puts them back, unless
    # its restore fails too: the family then holds what is left.
    _datasets(monkeypatch, {"snv": "imported", "coverage": coverage})
    seen: list[str] = []
    compared: dict[str, Any] = {}

    async def compare(_session: Any, **kwargs: Any) -> ReviewedVariantCounts:
        seen.append("compared")
        compared.update(kwargs)
        # The family is still marked: one that stops in here stays so.
        assert "job-1" in family.unfinished or family.incomplete is not None
        return ReviewedVariantCounts(changed=2, not_compared=1)

    async def discard(*_args: Any, **_kwargs: Any) -> None:
        seen.append("dropped")

    async def restore(*_args: Any, **_kwargs: Any) -> None:
        if restore_fails:
            raise RuntimeError("ClickHouse went away")

    for name, value in {
        "record_reviewed_variant_changes": compare,
        "discard_family_clickhouse_snapshot": discard,
        "restore_family_clickhouse_state": restore,
        "restore_family_postgres_state": restore,
    }.items():
        patch_import_modules(monkeypatch, name, value)

    result = await _import(family, conflict_mode=conflict_mode)

    assert seen == steps
    told = [line for line in result.logs if "reviewed variant" in line]
    if "compared" in steps:
        # A restore rewrites the rows of every analysis.
        analysis = None if restore_fails else "unspecified"
        assert (compared["analysis"], compared["job_id"], compared["user"].id) == (analysis, "job-1", admin_user().id)
        # Its entry on the family, which then says that the comparison is recorded.
        assert compared["import_key"] == "job-1"
        assert told == [
            "The overwrite changed the data of reviewed variants (2). The family's page lists each whose data "
            "differs from the data before the first overwrite that changed it since its review was saved.",
            "The data of reviewed variants could not be compared with the data before the overwrite (1). The "
            "family's page lists each whose data differs now, or cannot be compared.",
        ]
    else:
        assert told == []


# --- the import_incomplete flag stays until what failed is imported again ----------------


@pytest.mark.asyncio
async def test_a_failed_dataset_stays_flagged_until_an_import_imports_it_again(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})
    await _import(family, job_id="job-1")
    assert family.incomplete["failed_datasets"] == ["coverage"]

    # An update of snv alone completes; coverage is still missing, so the flag stays.
    _datasets(monkeypatch, {"snv": "imported"})
    result = await _import(family, job_id="job-2")
    assert result.completed is True
    assert family.incomplete["failed_datasets"] == ["coverage"]
    assert family.incomplete["failed_jobs"] == {"coverage": "job-1"}
    note = next(line for line in result.logs if "stays flagged import-incomplete" in line)
    assert "coverage in import job job-1" in note

    # One that imports coverage again -- an update will do -- clears it.
    _datasets(monkeypatch, {"coverage": "imported"})
    await _import(family, job_id="job-3")
    assert family.incomplete is None


@pytest.mark.asyncio
async def test_a_later_failure_keeps_the_earlier_failed_dataset(family, monkeypatch) -> None:
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})
    await _import(family, job_id="job-1")

    _datasets(monkeypatch, {"sv_needlr": RuntimeError("bad VCF")})
    await _import(family, job_id="job-2")

    # The second failure's flag keeps the first: coverage beside sv_needlr.
    assert family.incomplete["failed_datasets"] == ["coverage", "sv_needlr"]
    assert family.incomplete["failed_jobs"] == {"coverage": "job-1", "sv_needlr": "job-2"}


@pytest.mark.asyncio
async def test_after_a_failed_restore_nothing_the_import_wrote_counts_as_imported_again(
    family, monkeypatch
) -> None:
    _datasets(monkeypatch, {"snv": RuntimeError("ClickHouse insert failed"), "coverage": "imported"})
    await _import(family, job_id="job-1")
    assert family.incomplete["failed_datasets"] == ["snv"]

    # An overwrite imports snv, fails coverage, and cannot put the family back: what it
    # wrote of snv is not known any more.
    _datasets(monkeypatch, {"snv": "imported", "coverage": RuntimeError("bad BED")})

    async def snapshot(*_args: Any, **_kwargs: Any) -> str:
        return "snapshot"

    async def restore_fails(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("restore failed")

    async def discard(*_args: Any, **_kwargs: Any) -> None:
        return None

    for name, value in {
        "snapshot_family_postgres_state": snapshot,
        "snapshot_family_clickhouse_state": snapshot,
        "restore_family_clickhouse_state": restore_fails,
        "discard_family_clickhouse_snapshot": discard,
    }.items():
        patch_import_modules(monkeypatch, name, value)
    await _import(family, conflict_mode="overwrite", job_id="job-2")

    assert family.incomplete["failed_datasets"] == ["coverage", "snv"]
    assert family.incomplete["imported_datasets"] == []
    # Its restore may have removed the rows of any of its datasets, so the overwrite names
    # each as failed itself: snv now with job-2, whose record says why.
    assert family.incomplete["failed_jobs"] == {"coverage": "job-2", "snv": "job-2"}


# --- the job: its heartbeat, its record, and a worker that finds it stopped -------------


class _JobSession:
    """The job's own row, read by ``run_family_import_job``."""

    def __init__(self, row: dict[str, Any]) -> None:
        self.row = row

    async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: self.row))

    async def rollback(self) -> None:
        return None

    async def __aenter__(self) -> "_JobSession":
        return self

    async def __aexit__(self, *_exc: Any) -> bool:
        return False


def _job_row(logs: list[str]) -> dict[str, Any]:
    return {
        "id": "job-1",
        "submitted_path": "/data/families/FAM001",
        "project_id": "project-uuid",
        "dry_run": False,
        "requested_by_id": admin_user().id,
        "metadata": {"conflict_mode": "update", "requested_family_id": FAMILY},
        "logs": logs,
    }


def _run_job_with(monkeypatch: pytest.MonkeyPatch, row: dict[str, Any], execute: Any) -> list[dict]:
    updates: list[dict] = []

    async def user(_session: Any, _user_id: str) -> CurrentUser:
        return admin_user()

    async def update_job_progress(_session: Any, **kwargs: Any) -> bool:
        updates.append(kwargs)
        return True  # recorded: the job is this worker's

    patch_import_modules(monkeypatch, "get_postgres_sessionmaker", lambda: lambda: _JobSession(row))
    patch_import_modules(monkeypatch, "get_current_user_by_id", user)
    patch_import_modules(monkeypatch, "execute_family_package_import", execute)
    patch_import_modules(monkeypatch, "_update_job_progress", update_job_progress)
    patch_import_modules(monkeypatch, "precompute_family_haplotype_lineage", lambda _session, _context: asyncio.sleep(0)
    )
    patch_import_modules(monkeypatch, "build_family_metadata_context", lambda *_args, **_kwargs: asyncio.sleep(0)
    )
    return updates


@pytest.mark.asyncio
async def test_a_job_run_again_keeps_what_its_earlier_attempt_logged(monkeypatch) -> None:
    # Claimed again after its worker stopped while it validated (nothing written): the
    # earlier attempt's lines and the claim's own line stay, and this run's follow them.
    earlier = ["Validated package path /data/families/FAM001.", "The worker running this job stopped ..."]

    async def execute(_session: Any, *, progress: Any, **_kwargs: Any) -> Any:
        await progress(None, [], ["Validated package path /data/families/FAM001."], FAMILY)
        return SimpleNamespace(
            error=None,
            family_id=FAMILY,
            validation=None,
            datasets=[],
            logs=["Validated package path /data/families/FAM001.", "Family package import completed."],
        )

    updates = _run_job_with(monkeypatch, _job_row(earlier), execute)

    await package_import.run_family_import_job(job_id="job-1", worker_id="worker-1")

    progress_update, final = updates
    # Each update keeps the earlier run's logs before this run's.
    assert progress_update["logs"] == [*earlier, "Validated package path /data/families/FAM001."]
    assert final["status"] == "completed"
    assert final["logs"][: len(earlier)] == earlier
    assert final["logs"][-1] == "Family package import completed."


@pytest.mark.asyncio
async def test_a_running_job_keeps_its_heartbeat_until_it_ends(monkeypatch) -> None:
    # Fresh while it runs, whatever the import does in between (here: waits), so a worker
    # never takes a live import for a stopped one; it stops with the job.
    beats: list[str] = []

    async def beat(_session: Any, *, job_id: str, worker_id: str) -> bool:
        beats.append(job_id)
        return True

    async def execute(_session: Any, **_kwargs: Any) -> Any:
        await asyncio.sleep(0.2)  # e.g. waiting for another writer's variant-write locks
        return SimpleNamespace(error=None, family_id=FAMILY, validation=None, datasets=[], logs=[])

    _run_job_with(monkeypatch, _job_row([]), execute)
    patch_import_modules(monkeypatch, "_beat_family_import_job", beat)
    patch_import_modules(monkeypatch, "FAMILY_IMPORT_HEARTBEAT_SECONDS", 0.02)

    await package_import.run_family_import_job(job_id="job-1", worker_id="worker-1")
    during = len(beats)
    await asyncio.sleep(0.1)

    assert during >= 3, beats
    assert len(beats) == during, "the heartbeat stops with the job"


@pytest.mark.asyncio
async def test_the_heartbeat_stops_with_the_import_once_the_job_is_no_longer_this_workers(monkeypatch) -> None:
    beats: list[str] = []
    ended: list[str] = []

    async def beat(_session: Any, *, job_id: str, worker_id: str) -> bool:
        beats.append(job_id)
        return False  # another worker has claimed it, or it has ended

    async def execute(_session: Any, **_kwargs: Any) -> Any:
        await asyncio.sleep(0.15)
        ended.append("the import ran to its end")
        return SimpleNamespace(error=None, family_id=FAMILY, validation=None, datasets=[], logs=[])

    updates = _run_job_with(monkeypatch, _job_row([]), execute)
    patch_import_modules(monkeypatch, "_beat_family_import_job", beat)
    patch_import_modules(monkeypatch, "FAMILY_IMPORT_HEARTBEAT_SECONDS", 0.02)

    await package_import.run_family_import_job(job_id="job-1", worker_id="worker-1")

    assert beats == ["job-1"]
    # The import stops with its heartbeat, before its end (test_import_stale_heartbeat.py
    # follows such an import through the family).
    assert ended == [] and updates == []


@pytest.mark.asyncio
async def test_the_worker_runs_no_job_the_claim_ended_as_interrupted(monkeypatch) -> None:
    # The claim ends a stale job whose import had begun writing its family (it was
    # `running`) instead of handing it over to be run again from the start.
    stop = asyncio.Event()
    claims = iter(
        [
            {"id": "job-stopped", "status": "failed", "claimed_from": "running"},
            {"id": "job-queued", "status": "validating", "claimed_from": "queued"},
        ]
    )
    ran: list[str] = []

    class _Session:
        async def __aenter__(self) -> "_Session":
            return self

        async def __aexit__(self, *_exc: Any) -> bool:
            return False

    async def claim(_session: Any, *, worker_id: str) -> Any:
        row = next(claims, None)
        if row is None:
            stop.set()
        return row

    async def run(*, job_id: str, worker_id: str) -> None:
        ran.append(job_id)

    patch_import_modules(monkeypatch, "get_postgres_sessionmaker", lambda: _Session)
    patch_import_modules(monkeypatch, "claim_next_family_import_job", claim)
    patch_import_modules(monkeypatch, "run_family_import_job", run)
    patch_import_modules(monkeypatch, "FAMILY_IMPORT_WORKER_POLL_SECONDS", 0)

    await asyncio.wait_for(package_import.family_package_import_worker(stop), timeout=5)

    assert ran == ["job-queued"]
