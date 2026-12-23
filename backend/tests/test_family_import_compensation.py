"""Compensation/atomicity helpers for failed family-package imports.

Covers the fail-clean plumbing without a live database:
  * `_delete_family_shell` also clears orphan ClickHouse interval-track rows.
  * `_flag_family_import_incomplete` stamps a failed update/overwrite as degraded, merged
    with the flag already there (a later failure keeps an earlier one), and removes the
    import's own `import_unfinished` entry in the same transaction.
  * `_clear_family_import_incomplete`, after a completed import, removes what of the flag
    it imported again (the flag stays until each failed dataset is), with the import's own
    entry and each earlier import's entry it completed; an entry it did not complete (an
    update, or an overwrite without that dataset) stays.
  * After a failed overwrite whose restore failed part-way, `_flag_family_restore_failed`
    keeps the import's entry naming every dataset of the family, which each
    completed overwrite shrinks and the last removes; what imports imported is recorded
    in `imported_scopes`.
  * Each single-file upload records what it brought in `imported_scopes`, in its own
    transaction, so such an entry names it, and an upload with overwrite strikes it off; each upload holds the family's write locks from its first read.
  * An SNV dataset is recorded as the callset it is stored as, `auto` as its family VCF
    resolves it, so two imports, or an import and an upload, complete each other only for
    the same callset, and a scope still reading `auto` is completed by none; the SNV
    importer stores the file as that callset.
  * The flag keeps every scope a dataset failed for, each with its job, so a later failure
    under another callset or other samples never replaces an earlier one.
  * An `auto` SNV import's update check and clean-up read the callset its import recorded,
    never an assumed clair3.
  * A dataset imported with warnings, or registered when its package carries nothing CoGA
    imports for it, counts as brought again; nothing else that ends registered does.
The SQL itself runs against Postgres in
integration/test_import_crash_bookkeeping_integration.py.
"""

import copy
import json
from types import SimpleNamespace

import pytest

from app.services import family_package_import as fpi
from app.services import family_package_import_messages as fpi_messages
from app.services.hpo_service import PhenotypeImport
from app.services import family_package_registration as registration
from app.services import family_package_flags, family_package_marks
from app.services.family_package_common import PackageManifest
from backend.tests._family_import_fakes import no_family_import_hold, no_interrupted_overwrites
from backend.tests._package_dataset_fakes import patch_dataset_modules, patch_import_modules


# The members of the two-sample packages below, as the manifest CoGA keeps for an import names
# them: the import reads no PED.
_TWO_MEMBERS = (
    "family:\n"
    "  add_members:\n"
    "    - {sample_id: S1, sex: male, clinical_status: affected}\n"
    "    - {sample_id: S2, sex: female, clinical_status: unaffected}\n"
)


async def no_variant_copy(*_args, **_kwargs) -> bool:
    """Nothing copied: every project of the family holds each of its callsets
    (``copy_variants_to_linked_projects``, which reads Postgres and ClickHouse)."""
    return False


class _FakeSession:
    def __init__(self) -> None:
        self.executed: list[tuple[str, dict | None]] = []

    async def execute(self, statement, params=None):
        self.executed.append((str(statement), params))

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None


def _ctx() -> SimpleNamespace:
    return SimpleNamespace(assembly_name="GRCh38", family_uuid="uuid-1", family_id="F1")


@pytest.mark.asyncio
async def test_delete_family_shell_also_clears_interval_tracks(monkeypatch) -> None:
    calls = {"small": 0, "structural": 0, "interval": 0}

    async def fake_small(assembly, family):
        calls["small"] += 1

    async def fake_structural(assembly, family):
        calls["structural"] += 1

    async def fake_interval(assembly, *, family_uuid):
        calls["interval"] += 1
        assert family_uuid == "uuid-1"

    # _delete_family_shell lives in family_package_registration; patch the
    # deletion helpers where that function resolves them.
    monkeypatch.setattr(
        "app.services.family_package_registration.delete_family_small_variants", fake_small
    )
    monkeypatch.setattr(
        "app.services.family_package_registration.delete_family_structural_variants", fake_structural
    )
    monkeypatch.setattr(
        "app.services.family_package_registration.delete_interval_tracks", fake_interval
    )
    recorded: list[dict] = []

    async def record_phenotypes(_session, **kwargs):
        recorded.append(kwargs)
        return 0

    monkeypatch.setattr(
        "app.services.family_package_registration.record_phenotypes_deleted_with_family", record_phenotypes
    )
    origin = PhenotypeImport(user=SimpleNamespace(id="u1", username="admin"), via="package_import")

    async def no_event(*_args, **_kwargs):
        # The family's last clinical audit event is not what this test reads.
        return None

    monkeypatch.setattr("app.services.family_package_registration.record_family_deleted", no_event)
    kept_copy = ("/data/raw_imports/F1/manifest.yaml", "raw-file-1")

    async def managed_files(_session, family_uuid):
        assert family_uuid == "uuid-1"
        return [kept_copy]

    monkeypatch.setattr("app.services.family_package_registration.family_managed_files", managed_files)

    session = _FakeSession()
    removed = await registration._delete_family_shell(session, _ctx(), phenotype_import=origin)

    # The kept copies of its files, read before its rows go, for the caller to unlink once
    # the deletion has committed.
    assert removed == [kept_copy]

    # Coverage/segment/haplotype interval tracks are cleared alongside the variants.
    assert calls == {"small": 1, "structural": 1, "interval": 1}
    assert any("DELETE FROM families" in sql for sql, _ in session.executed)
    # The phenotypes the family goes with are recorded as removed by the failed import.
    assert recorded == [
        {"family_uuid": "uuid-1", "family_identifier": "F1", "origin": origin, "change": "rolled_back"}
    ]


class _FamilyRow(_FakeSession):
    """The family row's import state (``flag``: metadata.import_incomplete,
    ``unfinished``: metadata.import_unfinished, ``imported``: metadata.imported_scopes,
    None when absent). Answers the locked reads and applies each UPDATE as its statement
    documents, told apart by what it binds: the mark binds an ``entry`` for its
    ``import_key``; an import's failure and a completed import's clear bind the new
    ``flag`` and ``unfinished`` (JSON null: none) and ``imported_scopes`` (JSON null: left
    as it is); a single-file upload's record binds its ``imported_scopes``, ``unfinished``
    only when it struck something off a whole-family entry, and ``flag`` only when it
    brought again a dataset the flag names."""

    def __init__(self, flag=None, unfinished=None, imported=None, family_samples=("S1", "S2")) -> None:
        super().__init__()
        self.flag = flag
        self.unfinished = unfinished
        self.imported = imported
        # The sample IDs of the family's active members, read with its import state.
        self.family_samples = list(family_samples)

    async def execute(self, statement, params=None):
        await super().execute(statement, params)
        sql = " ".join(str(statement).split())
        params = params or {}
        if sql.startswith("SELECT"):
            row = {
                "family_uuid": "uuid-1",
                "flag": copy.deepcopy(self.flag),
                "unfinished": copy.deepcopy(self.unfinished),
                "imported_scopes": copy.deepcopy(self.imported),
                "family_samples": list(self.family_samples),
            }
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: row))
        assert sql.startswith("UPDATE families"), sql
        if "entry" in params:
            self.unfinished = {**(self.unfinished or {}), params["import_key"]: json.loads(params["entry"])}
        elif set(params) == {"family_uuid", "import_key"}:
            # An entry removed alone: an import's that was put back, or a write's mark
            #.
            if isinstance(self.unfinished, dict):
                self.unfinished.pop(params["import_key"], None)
                self.unfinished = self.unfinished or None
        elif "payload" in params:
            self.flag = json.loads(params["payload"])
            if isinstance(self.unfinished, dict):
                self.unfinished.pop(params.get("import_key"), None)
                self.unfinished = self.unfinished or None
        elif "flag" not in params:
            self.imported = json.loads(params["imported_scopes"])
            if "unfinished" in params:
                self.unfinished = json.loads(params["unfinished"])
        else:
            self.flag = json.loads(params["flag"])
            if "unfinished" in params:
                self.unfinished = json.loads(params["unfinished"])
            recorded = json.loads(params.get("imported_scopes", "null"))
            if recorded is not None:
                self.imported = recorded
        return SimpleNamespace(rowcount=1)


# What an overwrite of each dataset replaces (family_package_flags.dataset_scopes): the callset the
# SNV dataset is stored as (`auto` as it resolved), and a per-sample dataset's samples.
_SCOPES = {
    "snv": {"source": "clair3", "samples": None},
    "sv_needlr": {"source": None, "samples": None},
    "coverage": {"source": None, "samples": ["S1", "S2"]},
    "haplotypes": {"source": None, "samples": None},
}


def _entry(job_id, datasets, finished=(), scopes=None, analysis_type="unspecified"):
    return {
        "job_id": job_id,
        "at": "2026-10-02T10:00:00+00:00",
        "analysis_type": analysis_type,
        "datasets": list(datasets),
        "finished_datasets": list(finished),
        "scopes": {name: (scopes or _SCOPES)[name] for name in datasets if name in (scopes or _SCOPES)},
    }


def _flag(job_id, failed, imported=(), *, jobs=None, scopes=None, analysis_type="unspecified"):
    """A flag as an import writes it (family_package_flags._flag_payload): each failed dataset with
    its job, and its one failure with its scope (``scopes``, else ``_SCOPES``), job and
    analysis (``analysis_type``: the package named none)."""
    dataset_jobs = {name: (jobs or {}).get(name, job_id) for name in sorted(failed)}
    at = "2026-10-01T09:00:00+00:00"
    return {
        "at": at,
        "failed_datasets": sorted(failed),
        "imported_datasets": sorted(imported),
        "job_id": job_id,
        "failed_jobs": dataset_jobs,
        "failed_analysis_types": {name: [analysis_type] for name in dataset_jobs},
        "failed_scopes": {
            name: [
                {
                    "scope": (scopes or _SCOPES)[name],
                    "job_id": job,
                    "analysis_type": analysis_type,
                    "at": at,
                    "imported_datasets": sorted(imported),
                }
            ]
            for name, job in dataset_jobs.items()
        },
    }


def _scope_jobs(flag):
    """Each failure of ``flag`` by its dataset, as its scope and job."""
    return {
        name: [{"scope": item["scope"], "job_id": item["job_id"]} for item in items]
        for name, items in flag["failed_scopes"].items()
    }


# --- an import's failure ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_flag_family_import_incomplete_records_datasets() -> None:
    row = _FamilyRow()
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["snv"],
        imported_datasets=["sv_needlr"],
        scopes=_SCOPES,
    )
    assert row.flag["failed_datasets"] == ["snv"]
    assert row.flag["imported_datasets"] == ["sv_needlr"]
    assert "at" in row.flag
    # What would import it again: the scope it failed for (with its job: none here).
    assert _scope_jobs(row.flag) == {"snv": [{"scope": _SCOPES["snv"], "job_id": None}]}
    select_sql, _ = row.executed[0]
    assert "FOR UPDATE" in select_sql  # merged under the row's lock


@pytest.mark.asyncio
async def test_flag_family_import_incomplete_records_the_import_job() -> None:
    # The flag names the job that holds each dataset's error; it never copies the error
    # texts, which can carry file paths.
    row = _FamilyRow()
    await registration._flag_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", failed_datasets=["snv"], imported_datasets=[], job_id="job-uuid", scopes=_SCOPES
    )
    assert row.flag["job_id"] == "job-uuid"
    assert row.flag["failed_jobs"] == {"snv": "job-uuid"}
    assert set(row.flag) == {
        "at", "failed_datasets", "imported_datasets", "job_id", "failed_jobs", "failed_analysis_types", "failed_scopes"
    }
    # Its failure records the analysis of the import it failed in.
    assert row.flag["failed_analysis_types"] == {"snv": ["unspecified"]}
    assert row.flag["failed_scopes"]["snv"][0]["analysis_type"] == "unspecified"

    # An import run outside a job records none.
    row = _FamilyRow()
    await registration._flag_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", failed_datasets=["snv"], imported_datasets=[], scopes=_SCOPES
    )
    assert row.flag["job_id"] is None


@pytest.mark.asyncio
async def test_a_failed_import_removes_its_own_unfinished_entry_with_the_flag() -> None:
    # One transaction: the family is never left with neither the flag nor the entry.
    row = _FamilyRow(unfinished={"job-1": _entry("job-1", ["snv"]), "job-0": _entry("job-0", ["coverage"])})
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["snv"],
        imported_datasets=[],
        job_id="job-1",
        import_key="job-1",
        scopes=_SCOPES,
    )
    assert row.flag["failed_datasets"] == ["snv"]
    assert set(row.unfinished) == {"job-0"}
    update_sql = row.executed[-1][0]
    assert "import_incomplete" in update_sql and "import_unfinished" in update_sql


@pytest.mark.asyncio
async def test_a_later_failure_keeps_an_earlier_one_with_its_job() -> None:
    row = _FamilyRow(flag=_flag("job-1", ["sv_needlr"], ["snv"]))
    await registration._flag_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", failed_datasets=["coverage"], imported_datasets=[], job_id="job-2", scopes=_SCOPES
    )
    assert row.flag["failed_datasets"] == ["coverage", "sv_needlr"]
    assert row.flag["failed_jobs"] == {"coverage": "job-2", "sv_needlr": "job-1"}
    assert row.flag["job_id"] == "job-2"
    assert _scope_jobs(row.flag) == {
        "coverage": [{"scope": _SCOPES["coverage"], "job_id": "job-2"}],
        "sv_needlr": [{"scope": _SCOPES["sv_needlr"], "job_id": "job-1"}],
    }


@pytest.mark.asyncio
async def test_a_failure_drops_an_earlier_failure_it_imported_again() -> None:
    row = _FamilyRow(flag=_flag("job-1", ["sv_needlr"]))
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["coverage"],
        imported_datasets=["sv_needlr"],
        job_id="job-2",
        scopes=_SCOPES,
        imported_scopes={"sv_needlr": _SCOPES["sv_needlr"]},
    )
    assert row.flag["failed_datasets"] == ["coverage"]
    assert row.flag["failed_jobs"] == {"coverage": "job-2"}


# --- a completed import's clear -----------------------------------------------------------


@pytest.mark.asyncio
async def test_clear_family_import_incomplete_drops_the_flag() -> None:
    row = _FamilyRow()
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified")
    assert left is not None and left.unfinished == {} and left.failures.failed == {}
    select_sql, _ = row.executed[0]
    assert "FOR UPDATE" in select_sql  # read under the row's lock
    assert row.flag is None and row.unfinished is None


@pytest.mark.asyncio
async def test_a_completed_import_that_did_not_import_the_failed_dataset_leaves_it_flagged() -> None:
    row = _FamilyRow(flag=_flag("job-1", ["sv_needlr"], ["snv"]))
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"snv": _SCOPES["snv"]})
    assert row.flag == _flag("job-1", ["sv_needlr"], ["snv"])
    assert left.failures.failed == {"sv_needlr": "job-1"}


@pytest.mark.asyncio
async def test_an_import_that_imports_the_failed_dataset_again_in_any_mode_clears_it() -> None:
    # An update counts: the failing loader's rows were rolled back or cleaned up, so the
    # update found none and imported the dataset whole (one whose rows stayed is skipped,
    # and a skipped dataset is not imported).
    row = _FamilyRow(flag=_flag("job-1", ["sv_needlr"]))
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", imported={"sv_needlr": _SCOPES["sv_needlr"]}
    )
    assert row.flag is None and left.failures.failed == {}


@pytest.mark.asyncio
async def test_a_partial_reimport_shrinks_the_flag_to_what_is_still_missing() -> None:
    row = _FamilyRow(flag=_flag("job-2", ["coverage", "sv_needlr"], jobs={"sv_needlr": "job-1"}))
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", imported={"sv_needlr": _SCOPES["sv_needlr"]}
    )
    assert row.flag["failed_datasets"] == ["coverage"]
    assert row.flag["failed_jobs"] == {"coverage": "job-2"}
    assert _scope_jobs(row.flag) == {"coverage": [{"scope": _SCOPES["coverage"], "job_id": "job-2"}]}
    # When and by which job the import failed stay as they were.
    assert (row.flag["at"], row.flag["job_id"]) == ("2026-10-01T09:00:00+00:00", "job-2")
    assert left.failures.failed == {"coverage": "job-2"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "imported"),
    [
        ("another SNV source", {"snv": {"source": "deepvariant", "samples": None}}),
        ("fewer samples", {"coverage": {"source": None, "samples": ["S1"]}}),
    ],
)
async def test_an_import_of_less_than_failed_leaves_it_flagged(case, imported) -> None:
    name = next(iter(imported))
    row = _FamilyRow(flag=_flag("job-1", [name]))
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported=imported)
    assert left.failures.failed == {name: "job-1"}, case


# Flags no writer writes (family_package_flags._flag_payload writes the one shape): `true` and
# `false`, text, a list, an empty map, a map whose lists or jobs are not as written.
_FLAGS_NOT_WRITTEN = [
    pytest.param(True, id="true"),
    pytest.param(False, id="false"),
    pytest.param("garbage", id="text"),
    pytest.param(["snv"], id="a-list"),
    pytest.param({}, id="an-empty-map"),
    pytest.param({**_flag("job-1", ["snv"]), "failed_datasets": "snv"}, id="failed-datasets-text"),
    pytest.param({key: value for key, value in _flag("job-1", ["snv"]).items() if key != "at"}, id="no-at"),
    pytest.param({**_flag("job-1", ["snv"]), "job_id": 7}, id="job-not-text"),
    pytest.param({**_flag("job-1", ["snv"]), "failed_jobs": {"snv": 7}}, id="failed-job-not-text"),
    pytest.param({**_flag("job-1", ["snv"]), "failed_jobs": {}}, id="failed-job-missing"),
]


@pytest.mark.parametrize("flag", _FLAGS_NOT_WRITTEN)
def test_a_flag_not_in_the_shape_an_import_writes_raises(flag) -> None:
    # Never read as "incomplete, nothing named", nor `false` as no flag.
    with pytest.raises(family_package_flags.ImportMarkShapeError, match="import_incomplete flag"):
        family_package_flags.read_import_flag(flag)
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.failures_left_after(flag, {"snv": _SCOPES["snv"]}, analysis_type="unspecified")
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.merged_import_failure(
            flag, at=_AT, job_id="job-2", analysis_type="unspecified", failed=["coverage"], imported=[], scopes=_SCOPES, imported_scopes={}
        )
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.flag_without_sample(flag, "S1")


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", _FLAGS_NOT_WRITTEN)
async def test_a_flag_not_in_the_shape_an_import_writes_is_never_replaced_or_cleared(flag) -> None:
    # A later failure, an upload's failure and a completed import each fail to write the
    # flag, so it stays as stored and the family stays marked; a sign-out reading it fails
    # (test_report_signout). An upload that meets it fails.
    row = _FamilyRow(flag=copy.deepcopy(flag))
    await registration._flag_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", failed_datasets=["coverage"], imported_datasets=["snv"], job_id="job-2", scopes=_SCOPES
    )
    assert row.flag == flag
    await family_package_marks.record_family_upload_failure(
        row, family_uuid="uuid-1", dataset="snv", scope=_SCOPES["snv"]
    )
    assert row.flag == flag
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"coverage": _SCOPES["coverage"]})
    assert left is None and row.flag == flag
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        await family_package_marks.record_family_upload(
            row, family_uuid="uuid-1", dataset="snv", scope=_SCOPES["snv"], overwrite=True
        )
    assert row.flag == flag


@pytest.mark.asyncio
async def test_a_completed_import_removes_its_own_entry_and_those_it_completed() -> None:
    stored = {
        "job-own": _entry("job-own", ["snv", "coverage"]),
        # Stopped in coverage; this overwrite imported coverage again.
        "job-covered": _entry("job-covered", ["snv", "coverage"], finished=["snv"]),
        # Had finished everything it set out to do (stopped after its datasets).
        "job-done": _entry("job-done", ["snv"], finished=["snv"]),
        # Stopped in haplotypes, which this import did not import.
        "job-other": _entry("job-other", ["haplotypes"]),
    }
    row = _FamilyRow(unfinished=copy.deepcopy(stored))
    left = await registration._clear_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        import_key="job-own",
        rewritten={"snv": _SCOPES["snv"], "coverage": _SCOPES["coverage"]},
    )
    assert set(left.unfinished) == {"job-other"}
    assert row.unfinished == {"job-other": stored["job-other"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("case", "replaced"),
    [
        # The SNV loader replaces only its own source's rows: the stopped import's
        # partial callset of another source stays.
        ("another SNV source", {"snv": {"source": "deepvariant", "samples": None}}),
        # A per-sample loader replaces only the samples it names.
        ("fewer samples", {"coverage": {"source": None, "samples": ["S1"]}}),
        # A family-level file is not the per-sample files it would have to cover.
        ("a family-level file", {"coverage": {"source": None, "samples": None}}),
    ],
)
async def test_an_overwrite_of_less_than_the_stopped_import_wrote_leaves_its_entry(case, replaced) -> None:
    pending = next(iter(replaced))
    row = _FamilyRow(unfinished={"job-stopped": _entry("job-stopped", [pending])})

    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced)

    assert set(left.unfinished) == {"job-stopped"}, case


@pytest.mark.asyncio
async def test_an_overwrite_of_the_same_samples_or_more_completes_the_stopped_import() -> None:
    row = _FamilyRow(unfinished={"job-stopped": _entry("job-stopped", ["coverage"])})

    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", rewritten={"coverage": {"source": None, "samples": ["S1", "S2", "S3"]}}
    )

    assert left.unfinished == {} and row.unfinished is None


@pytest.mark.asyncio
async def test_an_entry_without_the_scope_of_what_it_was_writing_is_never_completed() -> None:
    row = _FamilyRow(unfinished={"job-stopped": {**_entry("job-stopped", ["snv"]), "scopes": {}}})

    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten={"snv": _SCOPES["snv"]})

    assert set(left.unfinished) == {"job-stopped"}


@pytest.mark.asyncio
async def test_an_update_completes_no_earlier_imports_partial_data() -> None:
    # An update skips a dataset that already holds data -- partly written data too -- so
    # it replaces nothing: an entry with anything pending stays.
    row = _FamilyRow(
        unfinished={
            "job-own": _entry("job-own", ["snv"]),
            "job-stopped": _entry("job-stopped", ["snv", "coverage"], finished=["coverage"]),
        }
    )
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", import_key="job-own", rewritten={}, imported={"snv": _SCOPES["snv"]}
    )
    assert set(left.unfinished) == {"job-stopped"}


@pytest.mark.asyncio
async def test_a_clear_that_fails_leaves_the_marks_and_says_so(caplog) -> None:
    class _Failing(_FakeSession):
        committed = rolled_back = False

        async def execute(self, statement, params=None):
            raise RuntimeError("database unavailable")

        async def commit(self) -> None:
            self.committed = True

        async def rollback(self) -> None:
            self.rolled_back = True

    session = _Failing()
    caplog.set_level("WARNING", logger=registration.logger.name)

    assert await registration._clear_family_import_incomplete(session, _ctx(), analysis_type="unspecified", import_key="job-1") is None
    # Nothing is written: the flag and the entry stay, the safe side; the log names the
    # family by its UUID, never its ID.
    assert (session.committed, session.rolled_back) == (False, True)
    assert [record.getMessage() for record in caplog.records] == [
        "Failed to clear import-incomplete flag for family uuid-1"
    ]


# --- a restore that did not finish: the whole family ----------------------------


def _one(sample=None, source=None):
    """One scope as imported_scopes and a whole-family entry list it: one sample at a time."""
    return {"source": source, "samples": [sample] if sample else None}


def _mark(job_id="job-2", datasets=("snv", "coverage")):
    return family_package_flags.ImportMark.begin(
        analysis_type="unspecified",
        job_id=job_id, datasets=datasets, scopes={name: _SCOPES[name] for name in datasets}
    )


@pytest.mark.asyncio
async def test_a_restore_that_failed_part_way_keeps_its_entry_naming_every_dataset_of_the_family() -> None:
    # The family holds SV calls and S3's coverage from earlier imports, and another import
    # stopped in haplotypes. This overwrite (snv, and coverage of S1 and S2) failed, and so
    # did its restore, which deletes every table's rows of the family, whichever import
    # wrote them, before it puts the backup's back.
    mark = _mark()
    stopped = _entry("job-stopped", ["haplotypes"])
    row = _FamilyRow(
        unfinished={mark.key: mark.entry(), "job-stopped": copy.deepcopy(stopped)},
        imported={"sv_needlr": [_one()], "coverage": [_one("S1"), _one("S3")]},
    )

    listed = await registration._flag_family_restore_failed(
        row,
        _ctx(),
        failed_datasets=["coverage", "snv"],
        job_id="job-2",
        mark=mark,
        scopes=mark.scopes,
    )

    # The flag: every dataset of the import failed, none imported.
    assert (row.flag["failed_datasets"], row.flag["imported_datasets"]) == (["coverage", "snv"], [])
    assert row.flag["failed_jobs"] == {"coverage": "job-2", "snv": "job-2"}
    # The entry stays beside the flag, naming every dataset the family holds as pending, each
    # with what an overwrite of it must replace, so an import of snv and coverage again does
    # not open the gate with the SV calls gone; S3 is no longer the family's, so no import
    # could name it.
    entry = row.unfinished[mark.key]
    assert listed == entry["datasets"] == ["coverage", "haplotypes", "snv", "sv_needlr"]
    assert (entry["job_id"], entry["at"], entry["finished_datasets"]) == ("job-2", mark.at, [])
    assert entry["whole_family"] == [
        {"dataset": "coverage", "scope": _one("S1")},
        {"dataset": "coverage", "scope": _one("S2")},
        {"dataset": "haplotypes", "scope": _SCOPES["haplotypes"]},
        {"dataset": "snv", "scope": _SCOPES["snv"]},
        {"dataset": "sv_needlr", "scope": _one()},
    ]
    assert row.unfinished["job-stopped"] == stopped
    assert "FOR UPDATE" in row.executed[0][0]  # composed under the row's lock


@pytest.mark.asyncio
async def test_a_restore_that_failed_part_way_keeps_the_other_analysiss_samples_in_its_entry() -> None:
    # The family holds a monogenic NIPT (FATHER1, CFDNA1, its coverage of each) and a conventional
    # NIPT of a plasma of its own, CNIPT1, whose overwrite failed, and so did its restore, which
    # rewrites every table of the family. Its package lists CNIPT1 alone; the entry lists every
    # active member's data, the monogenic NIPT's too.
    mark = family_package_flags.ImportMark.begin(
        analysis_type="conventional_nipt",
        job_id="job-2",
        datasets=["ccnv"],
        scopes={"ccnv": {"source": "ccnv", "samples": ["CNIPT1"]}},
    )
    row = _FamilyRow(
        unfinished={mark.key: mark.entry()},
        imported={"coverage": [_one("FATHER1"), _one("CFDNA1")], "snv": [_one(None, "nipt")]},
        family_samples=["CFDNA1", "CNIPT1", "FATHER1", "FETUS1"],
    )

    listed = await registration._flag_family_restore_failed(
        row, _ctx(), failed_datasets=["ccnv"], job_id="job-2", mark=mark, scopes=mark.scopes
    )

    assert listed == ["ccnv", "coverage", "snv"]
    assert row.unfinished[mark.key]["whole_family"] == [
        {"dataset": "ccnv", "scope": {"source": "ccnv", "samples": ["CNIPT1"]}},
        {"dataset": "coverage", "scope": _one("CFDNA1")},
        {"dataset": "coverage", "scope": _one("FATHER1")},
        {"dataset": "snv", "scope": _one(None, "nipt")},
    ]
    # The members are read with the import state, under the row's lock.
    assert "fm.active" in row.executed[0][0] and "FOR UPDATE" in row.executed[0][0]


@pytest.mark.asyncio
async def test_before_its_restore_an_import_marks_every_dataset_of_the_family_pending() -> None:
    # So a process that stops in the restore leaves the family marked as a whole too.
    mark = _mark()
    row = _FamilyRow(unfinished={mark.key: mark.entry(["snv"])}, imported={"sv_needlr": [_one()]})

    await registration._mark_family_import_restoring(row, _ctx(), mark)

    entry = row.unfinished[mark.key]
    assert entry["datasets"] == ["coverage", "snv", "sv_needlr"]
    assert entry["finished_datasets"] == []
    assert "FOR UPDATE" in row.executed[0][0]

    # If that cannot be written, every dataset of the import is pending instead.
    class _ReadFails(_FamilyRow):
        async def execute(self, statement, params=None):
            if " ".join(str(statement).split()).startswith("SELECT"):
                raise RuntimeError("database unavailable")
            return await super().execute(statement, params)

    row = _ReadFails(unfinished={mark.key: mark.entry(["snv"])})
    await registration._mark_family_import_restoring(row, _ctx(), mark)
    assert row.unfinished[mark.key] == mark.entry()


@pytest.mark.asyncio
async def test_the_whole_family_entry_goes_once_each_dataset_is_imported_again_with_overwrite() -> None:
    mark = _mark()
    entry = family_package_flags.whole_family_entry(
        mark, imported={"sv_needlr": [_one()]}, unfinished={}, family_samples=["S1", "S2"]
    )
    row = _FamilyRow(unfinished={mark.key: copy.deepcopy(entry)})

    # An update replaces nothing: it skips a dataset whose rows are there.
    await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", rewritten={}, imported={"snv": _SCOPES["snv"], "sv_needlr": _one()}
    )
    assert row.unfinished == {mark.key: entry}

    # An overwrite of S1's coverage alone: S2's is still to import.
    await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten={"coverage": _one("S1")})
    assert [item["scope"] for item in row.unfinished[mark.key]["whole_family"] if item["dataset"] == "coverage"] == [
        _one("S2")
    ]

    # The datasets that failed, imported again in one overwrite: the gate holds, for the
    # SV calls the import did not carry.
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", rewritten={"snv": _SCOPES["snv"], "coverage": _SCOPES["coverage"]}
    )
    assert set(left.unfinished) == {mark.key}
    assert row.unfinished[mark.key]["datasets"] == ["sv_needlr"]
    assert row.unfinished[mark.key]["finished_datasets"] == []
    assert row.unfinished[mark.key]["whole_family"] == [{"dataset": "sv_needlr", "scope": _one()}]

    # The last of them, imported again with overwrite: the family is complete.
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten={"sv_needlr": _one()})
    assert left.unfinished == {} and row.unfinished is None


@pytest.mark.asyncio
async def test_one_overwrite_of_the_whole_family_removes_the_entry() -> None:
    mark = _mark()
    entry = family_package_flags.whole_family_entry(mark, imported={"sv_needlr": [_one()]}, unfinished={})
    row = _FamilyRow(unfinished={mark.key: entry, "job-own": _entry("job-own", ["snv"])})

    left = await registration._clear_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        import_key="job-own",
        rewritten={"snv": _SCOPES["snv"], "coverage": _SCOPES["coverage"], "sv_needlr": _one()},
    )

    assert left.unfinished == {} and row.unfinished is None


def _without(entry, key):
    return {name: value for name, value in entry.items() if name != key}


# `import_unfinished` values no writer writes (ImportMark.entry, whole_family_entry and
# FamilyWriteMark.entry write the one shape).
_UNFINISHED_NOT_WRITTEN = [
    pytest.param("garbage", id="text"),
    pytest.param(["job-1"], id="a-list"),
    pytest.param({"job-1": "garbage"}, id="an-entry-of-text"),
    pytest.param({"job-1": {}}, id="an-empty-entry"),
    pytest.param({"job-1": {**_entry("job-1", ["snv"]), "datasets": "snv"}}, id="datasets-text"),
    pytest.param({"job-1": _without(_entry("job-1", ["snv"]), "finished_datasets")}, id="no-finished-datasets"),
    pytest.param({"job-1": _without(_entry("job-1", ["snv"]), "at")}, id="no-at"),
    pytest.param({"job-1": {**_entry("job-1", ["snv"]), "job_id": 7}}, id="job-not-text"),
    pytest.param({"job-1": _without(_entry("job-1", ["snv"]), "scopes")}, id="neither-scopes-nor-items"),
    pytest.param({"job-1": {**_entry("job-1", ["snv"]), "scopes": {"snv": "clair3"}}}, id="a-scope-of-text"),
    pytest.param({"job-1": {**_entry("job-1", ["snv"]), "scopes": {"snv": {"source": "clair3"}}}}, id="a-scope-without-samples"),
    pytest.param(
        {"job-1": {**_entry("job-1", ["coverage"]), "scopes": {"coverage": {"source": None, "samples": "S1"}}}},
        id="samples-text",
    ),
    pytest.param({"job-2": {**_entry("job-2", ["snv"]), "whole_family": "garbage"}}, id="items-text"),
    pytest.param({"job-2": {**_entry("job-2", ["snv"]), "whole_family": [{"dataset": "snv"}]}}, id="an-item-without-scope"),
    pytest.param(
        {"job-2": {**_entry("job-2", ["snv"]), "whole_family": [{"dataset": "snv", "scope": "clair3"}]}},
        id="an-item-scope-of-text",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("unfinished", _UNFINISHED_NOT_WRITTEN)
async def test_an_unfinished_entry_not_in_the_shape_written_raises_and_stays(unfinished) -> None:
    # Never read as an entry that names nothing, and never kept under a key of its own.
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.read_unfinished_entries(unfinished)
    # A completed import cannot clear the family's marks, so they stay as stored.
    row = _FamilyRow(unfinished=copy.deepcopy(unfinished))
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten={"snv": _SCOPES["snv"]})
    assert left is None and row.unfinished == unfinished


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param("garbage", id="text"),
        pytest.param(["snv"], id="a-list"),
        pytest.param({"snv": "garbage"}, id="scopes-text"),
        pytest.param({"snv": [None]}, id="no-scope"),
        pytest.param({"snv": [{"source": "clair3"}]}, id="a-scope-without-samples"),
    ],
)
def test_imported_scopes_not_in_the_shape_written_raise(stored) -> None:
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.merged_imported_scopes(stored, [("coverage", _SCOPES["coverage"])])


def test_a_scope_not_in_the_shape_written_raises() -> None:
    for scope in ("clair3", ["S1"], {"source": "clair3"}, {"source": 3, "samples": None}, {"source": None, "samples": [""]}):
        with pytest.raises(family_package_flags.ImportMarkShapeError, match="dataset scope"):
            family_package_flags._scope_covers(_SCOPES["snv"], scope)
        with pytest.raises(family_package_flags.ImportMarkShapeError):
            family_package_flags.scope_with_samples(scope, ["S1"])
    # None: no scope recorded (an import run without its bookkeeping), which nothing covers.
    assert family_package_flags._scope_covers(_SCOPES["snv"], None) is False
    assert family_package_flags.scope_with_samples(None, ["S1"]) is None


@pytest.mark.asyncio
async def test_what_the_family_s_imports_imported_is_recorded_for_it() -> None:
    # A failure records what did import, one sample at a time.
    row = _FamilyRow()
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["snv"],
        imported_datasets=["coverage"],
        job_id="job-1",
        scopes=_SCOPES,
        imported_scopes={"coverage": _SCOPES["coverage"]},
    )
    assert row.imported == {"coverage": [_one("S1"), _one("S2")]}

    # A completed import records what it imported, and what a stopped import whose entry
    # it removed had finished; each scope once.
    row.unfinished = {"job-stopped": _entry("job-stopped", ["snv", "haplotypes"], finished=["haplotypes"])}
    await registration._clear_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        rewritten={"snv": _SCOPES["snv"]},
        imported={"snv": _SCOPES["snv"], "coverage": _one("S1")},
    )
    assert row.unfinished is None
    assert row.imported == {
        "coverage": [_one("S1"), _one("S2")],
        "haplotypes": [_SCOPES["haplotypes"]],
        "snv": [_SCOPES["snv"]],
    }
    update_sql = row.executed[-1][0]
    assert "imported_scopes" in update_sql

    # An import that imported nothing records nothing.
    row = _FamilyRow()
    await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified")
    assert row.imported is None


def test_the_whole_family_entry_leaves_out_what_postgres_alone_holds_of_other_imports() -> None:
    # The restore puts Postgres back in one transaction, which a failure rolls back
    # whole: a dataset held in Postgres alone that this import did not carry cannot be left
    # partly written, so it is not listed.
    mark = family_package_flags.ImportMark.begin(
        analysis_type="unspecified",
        job_id="job-2", datasets=("snv", "repeats_trgt"), scopes={"snv": _SCOPES["snv"], "repeats_trgt": _one("S1")}
    )
    stopped = _entry("job-stopped", ["paraphase", "coverage"])
    entry = family_package_flags.whole_family_entry(
        mark,
        imported={
            "sv_needlr": [_one()],
            "repeats_trgt": [_one("S1")],
            "paraphase": [_one("S1")],
            "qc": [_one()],
            "phenotypes": [_one()],
            # A dataset of no known kind counts as held in ClickHouse: listed, the safe side.
            "unknown_caller": [_one()],
        },
        unfinished={"job-stopped": stopped},
        family_samples=["S1", "S2"],
    )

    # This import's own repeats stay listed: its flag names them as failed. The stopped
    # import's paraphase is left out here; its own entry still names it.
    assert entry["datasets"] == ["coverage", "repeats_trgt", "snv", "sv_needlr", "unknown_caller"]
    assert {item["dataset"] for item in entry["whole_family"]} == set(entry["datasets"])


def test_a_second_restore_that_fails_keeps_what_the_first_left_to_import() -> None:
    first = family_package_flags.whole_family_entry(
        _mark("job-1", ("snv",)), imported={"sv_needlr": [_one()]}, unfinished={}
    )
    later = _mark("job-3", ("coverage",))

    entry = family_package_flags.whole_family_entry(later, imported=None, unfinished={"job-1": first})

    assert entry["datasets"] == ["coverage", "snv", "sv_needlr"]
    assert family_package_flags.is_whole_family_entry(entry) and not family_package_flags.is_whole_family_entry(
        _entry("job-0", ["snv"])
    )


def test_pending_datasets_are_those_an_import_had_not_finished() -> None:
    assert family_package_flags.pending_datasets(_entry("j", ["snv", "sv"], ["snv"])) == {"sv"}
    assert family_package_flags.pending_datasets(_entry("j", ["snv"], ["snv"])) == set()


def test_an_import_mark_is_keyed_by_its_job_or_its_own_run() -> None:
    scopes = {"snv": _SCOPES["snv"], "sv": {"source": None, "samples": None}}
    mark = family_package_flags.ImportMark.begin(
        analysis_type="long_read_wgs", job_id="job-1", datasets=["sv", "snv", "sv"], scopes=scopes
    )
    assert mark.key == "job-1"
    assert mark.entry() == {
        "job_id": "job-1",
        "at": mark.at,
        # The analysis of its package, whose sign-out the entry gates.
        "analysis_type": "long_read_wgs",
        "datasets": ["snv", "sv"],
        "finished_datasets": [],
        "scopes": scopes,
    }
    assert mark.entry(["sv"])["finished_datasets"] == ["sv"]
    outside = family_package_flags.ImportMark.begin(analysis_type="unspecified", job_id=None, datasets=[])
    assert outside.key.startswith("run-") and outside.job_id is None


def test_a_dataset_scope_is_what_its_loader_replaces(tmp_path) -> None:
    from types import SimpleNamespace

    def dataset(**fields):
        extra = fields.pop("extra", {})
        return SimpleNamespace(
            family_vcf=fields.get("family_vcf"),
            per_sample=fields.get("per_sample") or {},
            model_extra=extra,
        )

    bundle = SimpleNamespace(
        root=tmp_path,
        manifest=SimpleNamespace(
            pregnancy=None,
            datasets={
                "snv": dataset(family_vcf="snv/family.vcf", extra={"source_format": "deepvariant"}),
                "haplotypes": dataset(family_vcf="GLIMPSE2/FAM.vcf.gz"),
                # S2's BED declares what it holds; S1's declares nothing, so it is stored as
                # unknown. The scope says so, sample by sample.
                "coverage": dataset(
                    per_sample={"S2": {"bed": "b", "content": "read_depth"}, "S1": {"bed": "a"}, "bad": "x"}
                ),
                # A family VCF wins over per-sample files, as the TRGT loader reads it.
                "repeats_trgt": dataset(family_vcf="repeats/fam.vcf", per_sample={"S1": {"file": "r"}}),
            }
        )
    )

    scopes = family_package_flags.dataset_scopes(
        bundle, ["snv", "haplotypes", "coverage", "repeats_trgt", "phenotypes"]
    )

    assert scopes == {
        "snv": {"source": "deepvariant", "samples": None},
        "haplotypes": {"source": None, "samples": None},
        "coverage": {
            "source": None,
            "samples": ["S1", "S2"],
            "content": {"S1": "unknown", "S2": "read_depth"},
        },
        "repeats_trgt": {"source": None, "samples": None},
        "phenotypes": {"source": None, "samples": None},
    }
    # An SNV callset without a declared source is the one its family VCF holds (below); one
    # whose file cannot be read names none: "auto".
    bundle.manifest.datasets["snv"] = dataset(family_vcf="snv/family.vcf")
    assert family_package_flags.dataset_scopes(bundle, ["snv"])["snv"]["source"] == "auto"


# --- single-file uploads: recorded in what the family holds ----------------------
#
# Each upload's route is driven against the family row (``_UploadFamily``), its stores
# patched out: what it writes of the family's metadata, and when, is what is tested.

_FAMILY_SAMPLES = [
    {"sample_uuid": "uuid-S1", "sample_id": "S1", "sex": "female", "role": "proband"},
    {"sample_uuid": "uuid-S2", "sample_id": "S2", "sex": "male", "role": "sibling"},
]

# What each upload of S1's data records (dataset, scope).
_UPLOADS = {
    "small_variants": ("snv", {"source": "clair3", "samples": None}),
    "structural_variants": ("sv_manual", _one("S1")),
    "repeats": ("repeats_trgt", _one("S1")),
    # A coverage BED's scope says what it declared it holds.
    "track": ("bed_coverage", {**_one("S1"), "content": "read_depth"}),
}


class _UploadFamily(_FamilyRow):
    """``_FamilyRow`` as an upload's route meets it: the upload's other statements are
    answered too (the sample's metadata the structural-variant upload reads and writes
    back; ``repeats``, the count of the sample's TRGT calls the TRGT upload reads), and
    each commit is recorded among the statements, so a test sees what came before it."""

    def __init__(self, *, repeats: int = 0, **row) -> None:
        super().__init__(**row)
        self.repeats = repeats
        # The marks the upload wrote on a connection of its own (_MarkConnection).
        self.marks: dict[str, dict] = {}

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if sql.startswith("UPDATE families") or " FROM families " in sql:
            return await super().execute(statement, params)
        self.executed.append((sql, params))
        if "COUNT(*)" in sql:
            return SimpleNamespace(scalar_one=lambda: self.repeats)
        return SimpleNamespace(scalar_one_or_none=lambda: None)

    async def commit(self) -> None:
        self.executed.append(("COMMIT", None))

    def index(self, prefix: str) -> int:
        return next(i for i, (sql, _) in enumerate(self.executed) if sql.lstrip().startswith(prefix))


class _MarkConnection:
    """The connection a single-file upload writes its mark on
    (``family_package_marks.mark_family_upload``): its write applies to the family row at
    once, committed whatever becomes of the upload's own transaction, and its statements are
    kept apart from the upload's (``row.marks``: each mark's entry, by its key)."""

    def __init__(self, row: "_UploadFamily") -> None:
        self.row = row

    async def __aenter__(self) -> "_MarkConnection":
        return self

    async def __aexit__(self, *_exc) -> bool:
        return False

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        assert sql.startswith("UPDATE families"), sql
        entry = json.loads(params["entry"])
        self.row.marks[params["import_key"]] = entry
        self.row.unfinished = {**(self.row.unfinished or {}), params["import_key"]: entry}
        return SimpleNamespace(rowcount=1)

    async def commit(self) -> None:
        return None


def _upload_file(text: str, name: str):
    from io import BytesIO

    from fastapi import UploadFile

    return UploadFile(file=BytesIO(text.encode()), filename=name)


@pytest.fixture
def uploads(monkeypatch):
    """``await uploads(kind, row, ...)`` runs that upload's route (``_UPLOADS``) for S1 (or
    ``sample_id``) of family F1 against ``row``; ``rows`` is how many rows it finds of what
    it would replace. Returns the events of its stores and locks, in order."""
    from app.routers import bed as bed_router
    from app.routers import families_small_variants as snv_router
    from app.routers import repeat_expansions as trgt_router
    from app.routers import structural_variants as sv_router
    from app.services import annotation_manifest_service, bed_service, structural_variant_upload, variant_upload_service
    from app.services.family_metadata_context import SampleMetadataContext

    family = SimpleNamespace(
        family_uuid="uuid-1",
        family_id="F1",
        project_ids=["project-1"],
        assembly_id="assembly-1",
        assembly_name="GRCh38",
        sample_rows=_FAMILY_SAMPLES,
        sample_uuid_to_name={row["sample_uuid"]: row["sample_id"] for row in _FAMILY_SAMPLES},
        relationship_rows=[],
        affected_sample_names=[],
    )
    events: list[tuple] = []
    existing = {"rows": 0}

    def recorder(name: str, result=None):
        async def record(*args, **kwargs):
            events.append((name, args, kwargs))
            return result() if callable(result) else result

        return record

    async def lock(session, family_uuid, variant_types, *, samples=None):
        events.append(("lock", tuple(variant_types), sorted(samples or []), len(session.executed)))

    async def nothing(*_args, **_kwargs):
        return None

    async def family_context(*_args, **_kwargs):
        return family

    async def read_trgt_sample_calls(session, *, sample_context, text_value, metadata, declared=None):
        return SimpleNamespace(records=[{"sample": sample_context.sample_id}], processed=1)

    async def store_trgt_sample_calls(session, *, sample_context, calls, metadata):
        session.executed.append(("INSERT INTO repeat_expansions", {"sample": sample_context.sample_id}))
        await session.commit()
        return {"processed": 1, "inserted": 1, "source_format": "trgt"}

    for module in (snv_router, sv_router, trgt_router, bed_router):
        monkeypatch.setattr(module, "record_upload_file_obj", nothing)
    monkeypatch.setattr(snv_router, "build_family_metadata_context", family_context)
    monkeypatch.setattr(sv_router, "build_family_metadata_context", family_context)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", nothing)
    # The small-variant and structural-variant stores.
    for module in (variant_upload_service, structural_variant_upload):
        monkeypatch.setattr(module, "lock_family_variant_writes", lock)
        monkeypatch.setattr(module, "record_interrupted_overwrites", no_interrupted_overwrites)
    monkeypatch.setattr(
        variant_upload_service, "count_family_small_variants", recorder("count", lambda: existing["rows"])
    )
    monkeypatch.setattr(variant_upload_service, "delete_family_small_variants", recorder("delete"))
    monkeypatch.setattr(variant_upload_service, "insert_small_variant_records", recorder("insert"))
    monkeypatch.setattr(variant_upload_service, "begin_family_small_variant_write", nothing)
    monkeypatch.setattr(variant_upload_service, "refresh_family_small_variant_summaries", nothing)
    monkeypatch.setattr(
        variant_upload_service, "get_track_presence_by_sample", recorder("haplotypes", lambda: {})
    )
    monkeypatch.setattr(
        variant_upload_service, "_fetch_chromosome_sizes", recorder("sizes", lambda: {"1": 10_000})
    )
    monkeypatch.setattr(
        variant_upload_service, "_delete_family_haplotype_blocks", recorder("delete haplotypes")
    )
    monkeypatch.setattr(variant_upload_service, "_insert_haplotype_rows", nothing)
    monkeypatch.setattr(variant_upload_service, "record_haplotype_phase_corrections", nothing)
    monkeypatch.setattr(
        structural_variant_upload, "fetch_family_structural_variant_rows", recorder("fetch", lambda: [])
    )
    monkeypatch.setattr(structural_variant_upload, "_fetch_genes_for_chroms", recorder("genes", lambda: {}))
    monkeypatch.setattr(structural_variant_upload, "rewrite_family_structural_variants", recorder("rewrite"))
    # The TRGT upload's route reads and clears the sample's calls itself.
    monkeypatch.setattr(trgt_router, "lock_family_variant_writes", lock, raising=False)
    monkeypatch.setattr(trgt_router, "clear_sample_repeat_expansions", recorder("clear"))
    monkeypatch.setattr(trgt_router, "read_trgt_sample_calls", read_trgt_sample_calls)
    monkeypatch.setattr(trgt_router, "store_trgt_sample_calls", store_trgt_sample_calls)
    # The interval-track store; the BED upload's route takes the family's write locks. The
    # upload counts its source's stored rows.
    monkeypatch.setattr(bed_router, "lock_family_variant_writes", lock, raising=False)
    monkeypatch.setattr(
        bed_service, "count_interval_track_rows", recorder("count", lambda: existing["rows"])
    )
    monkeypatch.setattr(bed_service, "delete_interval_tracks", recorder("delete"))
    monkeypatch.setattr(bed_service, "delete_interval_track_sources", recorder("delete sources"))
    monkeypatch.setattr(bed_service, "insert_interval_track_rows", recorder("insert"))
    monkeypatch.setattr(bed_service, "upsert_interval_track_source", recorder("upsert"))

    async def run(kind, row, *, sample_id="S1", overwrite=False, callset="clair3", rows=0):
        events.clear()
        existing["rows"] = rows
        row.repeats = rows
        user = SimpleNamespace(id="admin", username="admin")
        target = SampleMetadataContext(
            sample_uuid=f"uuid-{sample_id}",
            sample_id=sample_id,
            family_uuid="uuid-1",
            family_id="F1",
            sex="female",
            project_ids=["project-1"],
            assembly_id="assembly-1",
            assembly_name="GRCh38",
        )

        async def sample_context(*_args, **_kwargs):
            return target

        for module in (sv_router, trgt_router, bed_router):
            monkeypatch.setattr(module, "build_sample_metadata_context", sample_context)
        # The upload's mark, written on a connection of its own before its first ClickHouse
        # write, applies to the family row at once.
        monkeypatch.setattr(family_package_marks, "get_postgres_sessionmaker", lambda: lambda: _MarkConnection(row))
        if kind == "small_variants":
            glimpse2 = callset == "glimpse2"
            await snv_router.upload_family_small_variants(
                family_id="F1",
                file=_upload_file(
                    "##fileformat=VCFv4.2\n"
                    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n"
                    + (
                        "1\t100\t.\tA\tG\t60\tPASS\t.\tGT:GP\t0|1:0.1,0.8,0.1\t0|0:0.9,0.05,0.05\n"
                        if glimpse2
                        else "1\t100\t.\tA\tG\t60\tPASS\t.\tGT\t0/1\t0/0\n"
                    ),
                    "family.vcf",
                ),
                overwrite=overwrite,
                source_format=callset,
                session=row,
                user=user,
            )
        elif kind == "structural_variants":
            await sv_router.upload_structural_variants(
                sample_id=sample_id,
                file=_upload_file("SV1\t1\t10000\t20000\tN\t<DEL>\tDEL\t0/1\n", "calls.tsv"),
                overwrite=overwrite,
                source_format="manual",
                session=row,
                user=user,
            )
        elif kind == "repeats":
            await trgt_router.upload_repeat_expansions(
                sample_id=sample_id,
                file=_upload_file("##fileformat=VCFv4.2\n", "repeats.vcf"),
                overwrite=overwrite,
                session=row,
                user=user,
            )
        else:
            await bed_router.upload_bed(
                sample_id=sample_id,
                bed_type="coverage",
                file=_upload_file("1\t0\t1000\tbin1\t31.0\n", "coverage.bed"),
                overwrite=overwrite,
                content="read_depth",
                session=row,
                user=user,
            )
        return list(events)

    run.events = events  # what the last upload did, also when it raised
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(_UPLOADS))
async def test_a_single_file_upload_records_what_it_brought_with_its_commit(uploads, kind) -> None:
    # The family holds a package import's SNV callset (imputed genotypes, an snv dataset
    # stored as glimpse2). The upload adds its own scope to imported_scopes, so
    # the family records that it holds the upload's data.
    held = {"source": "glimpse2", "samples": None}
    row = _UploadFamily(imported={"snv": [held]})

    await uploads(kind, row)

    dataset, scope = _UPLOADS[kind]
    expected = {"snv": [held], dataset: [scope]}
    if dataset == "snv":  # the upload's callset beside the package's, each scope once
        expected = {"snv": [scope, held]}
    assert row.imported == expected
    # Read under the family row's lock, and written in the transaction that commits what
    # the upload wrote: the record stands or falls with the upload.
    locked = row.index("SELECT metadata -> 'import_unfinished'")
    assert row.executed[locked][0].rstrip().endswith("FOR NO KEY UPDATE")
    assert locked < row.index("UPDATE families") < row.index("COMMIT")
    assert [sql for sql, _ in row.executed].count("COMMIT") == 1
    # An upload's record leaves the flag and the entries as they are.
    assert row.flag is None and row.unfinished is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(_UPLOADS))
async def test_a_restore_that_fails_part_way_names_what_an_upload_brought(uploads, kind) -> None:
    # The family's data came from an upload; an overwrite of another dataset (coverage)
    # failed, and its restore, which rewrites every table's rows of the family whichever
    # import or upload wrote them, failed part-way.
    row = _UploadFamily()
    await uploads(kind, row)
    mark = _mark(datasets=("coverage",))
    row.unfinished = {mark.key: mark.entry()}

    listed = await registration._flag_family_restore_failed(
        row,
        _ctx(),
        failed_datasets=["coverage"],
        job_id="job-2",
        mark=mark,
        scopes=mark.scopes,
    )

    # The entry names the uploaded data beside the import's coverage, so an import of that
    # again does not open the gate with the uploaded data gone.
    dataset, scope = _UPLOADS[kind]
    if not family_package_flags.dataset_clickhouse_stores(dataset):
        # The TRGT calls are Postgres's alone, which the restore puts back in one transaction:
        # it cannot leave them partly written, so the entry does not name them.
        assert listed == ["coverage"]
        return
    assert listed == sorted({"coverage", dataset})
    assert {"dataset": dataset, "scope": scope} in row.unfinished[mark.key]["whole_family"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(_UPLOADS))
async def test_an_overwrite_upload_strikes_what_it_brought_again_off_the_whole_family_entry(
    uploads, kind
) -> None:
    dataset, scope = _UPLOADS[kind]
    mark = _mark(datasets=("coverage",))
    entry = family_package_flags.whole_family_entry(
        mark, imported={dataset: [scope]}, unfinished={}, family_samples=["S1", "S2"]
    )
    row = _UploadFamily(unfinished={mark.key: copy.deepcopy(entry)}, imported={dataset: [scope]})

    # Without overwrite (nothing was left to replace) it stays listed, as after an update.
    await uploads(kind, row)
    assert row.unfinished == {mark.key: entry}

    # With overwrite it is struck off. The import's own coverage is still to import.
    await uploads(kind, row, overwrite=True, rows=3)
    left = row.unfinished[mark.key]
    assert (left["datasets"], left["finished_datasets"]) == (["coverage"], [])
    assert [item["dataset"] for item in left["whole_family"]] == ["coverage", "coverage"]

    # The coverage imported again with overwrite: the family has been imported again in
    # full, and the entry goes.
    cleared = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", rewritten={"coverage": _SCOPES["coverage"]}
    )
    assert cleared is not None and cleared.unfinished == {} and row.unfinished is None


@pytest.mark.asyncio
async def test_an_upload_strikes_off_only_the_samples_and_the_callset_it_brought(uploads) -> None:
    imputed = {"source": "glimpse2", "samples": None}
    mark = _mark(datasets=("coverage",))
    entry = family_package_flags.whole_family_entry(
        mark,
        imported={
            "snv": [imputed, {"source": "clair3", "samples": None}],
            "sv_manual": [_one("S1"), _one("S2")],
            "repeats_trgt": [_one("S1")],
        },
        unfinished={},
        family_samples=["S1", "S2"],
    )
    row = _UploadFamily(unfinished={mark.key: entry})

    await uploads("structural_variants", row, sample_id="S2", overwrite=True)
    await uploads("repeats", row, sample_id="S2", overwrite=True)
    await uploads("small_variants", row, overwrite=True)

    # S2's manual SV calls and the clair3 callset are struck off. S1's calls and the
    # package's imputed callset (an snv dataset stored as glimpse2) are still to bring again.
    # The TRGT calls are not listed: Postgres's alone, which the restore cannot leave partly
    # written.
    assert [item for item in row.unfinished[mark.key]["whole_family"] if item["dataset"] != "coverage"] == [
        {"dataset": "snv", "scope": imputed},
        {"dataset": "sv_manual", "scope": _one("S1")},
    ]
    # Each recorded what it brought.
    assert row.imported["repeats_trgt"] == [_one("S2")]
    assert row.imported["sv_manual"] == [_one("S2")]


@pytest.mark.asyncio
async def test_imputed_genotypes_are_recorded_as_the_haplotypes_a_package_brings(uploads) -> None:
    # A package's haplotypes dataset loads the imputed family VCF through the same loader:
    # an overwrite upload of one brings again what the other brought.
    haplotypes = _SCOPES["haplotypes"]
    mark = _mark(datasets=("coverage",))
    entry = family_package_flags.whole_family_entry(
        mark, imported={"haplotypes": [haplotypes]}, unfinished={}, family_samples=["S1", "S2"]
    )
    row = _UploadFamily(unfinished={mark.key: entry})

    events = await uploads("small_variants", row, callset="glimpse2", overwrite=True, rows=3)

    assert "delete haplotypes" in [event[0] for event in events]
    assert row.imported == {"haplotypes": [haplotypes]}
    assert row.unfinished[mark.key]["datasets"] == ["coverage"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(_UPLOADS))
async def test_each_upload_holds_the_family_write_locks_from_its_first_read(uploads, kind) -> None:
    # A package import holds both of the family's variant-write locks from its snapshot to
    # its restore. An upload that held neither could fall in between: its rows undone by the
    # restore, or struck off a whole-family entry and then removed by it. Every upload, the
    # TRGT and BED ones included, takes its locks first.
    row = _UploadFamily()

    events = await uploads(kind, row, overwrite=True, rows=3)

    locks = [event for event in events if event[0] == "lock"]
    assert len(locks) == 1, events
    _, types, samples, statements_before = locks[0]
    assert events.index(locks[0]) == 0 and statements_before == 0, "taken before the first read"
    expected = {
        "small_variants": ("small_variants",),
        "structural_variants": ("structural_variants",),
        "repeats": ("small_variants", "structural_variants"),
        "track": ("small_variants", "structural_variants"),
    }
    assert types == expected[kind]
    assert samples == (["uuid-S1", "uuid-S2"] if kind == "small_variants" else ["uuid-S1"])


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(_UPLOADS))
async def test_an_upload_whose_record_cannot_be_written_fails_and_keeps_none_of_its_rows(
    uploads, kind
) -> None:
    class _RecordFails(_UploadFamily):
        async def execute(self, statement, params=None):
            if "FOR NO KEY UPDATE" in str(statement):
                raise RuntimeError("database unavailable")
            return await super().execute(statement, params)

    row = _RecordFails()

    with pytest.raises(RuntimeError, match="database unavailable"):
        await uploads(kind, row, overwrite=True, rows=3)

    # Nothing of the upload committed, and no rows the family does not record: the
    # small-variant upload records once its rows are written and its clean-up removes them
    # again; the others record before their first write.
    assert row.imported is None
    writes = [
        (event[0], event[2])
        for event in uploads.events
        if event[0] in {"delete", "insert", "rewrite", "delete sources", "upsert"}
    ]
    if kind == "small_variants":
        assert [name for name, _ in writes] == ["delete", "insert", "delete"]
        assert writes[-1][1] == {"source": "clair3"}
        # It had deleted the callset it replaces: the one commit is the flag that names
        # it, so that the family does not read as complete, and the upload's
        # mark goes with it.
        assert [sql for sql, _ in row.executed].count("COMMIT") == 1
        assert row.flag["failed_datasets"] == ["snv"]
        assert _scope_jobs(row.flag) == {"snv": [{"scope": {"source": "clair3", "samples": None}, "job_id": None}]}
        assert row.flag["failed_jobs"] == {"snv": None} and row.flag["job_id"] is None
        assert len(row.marks) == 1 and row.unfinished is None
    elif kind == "repeats":
        # Postgres alone, in one transaction: no mark.
        assert ("COMMIT", None) not in row.executed
        assert row.flag is None and row.marks == {}
        assert writes == []
    else:
        # The mark written before the record goes again, in a transaction of its
        # own: nothing was written.
        assert [sql for sql, _ in row.executed].count("COMMIT") == 1
        assert len(row.marks) == 1 and row.unfinished is None
        assert row.flag is None
        assert writes == []
    assert ("INSERT INTO repeat_expansions", {"sample": "S1"}) not in row.executed


def test_each_upload_has_the_dataset_of_the_package_import_that_brings_the_same() -> None:
    assert family_package_marks.small_variant_upload_scope("clair3") == ("snv", {"source": "clair3", "samples": None})
    assert family_package_marks.small_variant_upload_scope("mito") == ("snv", {"source": "mito", "samples": None})
    assert family_package_marks.small_variant_upload_scope("glimpse2") == ("haplotypes", _SCOPES["haplotypes"])
    assert family_package_marks.repeat_upload_scope("S1") == ("repeats_trgt", _one("S1"))
    # No package dataset brings these.
    assert family_package_marks.structural_variant_upload_scope("sniffles", "S1") == ("sv_sniffles", _one("S1"))
    assert family_package_marks.interval_track_upload_scope("apcad_pcf", "S1") == ("bed_apcad_pcf", _one("S1"))


# --- an SNV import names the callset it stores, `auto` as it resolves -------------
#
# A package snv dataset that leaves source_format at auto (the default) is stored as the
# callset the small-variant loader works out from its family VCF: the caller its header names
# (small_variant_callsets.py), or imputed genotypes (genotype posteriors) as glimpse2. Its scope
# names that callset, read from the file before the import's first write, and the importer
# stores the file as that callset and nothing else, so two such imports cover each other only
# for the same callset.

_VCF_HEADER = "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n"
# Direct calls whose header names Clair3 (clair3), and imputed genotypes with their posteriors
# (glimpse2).
_DIRECT_VCF = (
    "##fileformat=VCFv4.2\n##source=Clair3\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n"
    "1\t100\t.\tA\tG\t60\tPASS\t.\tGT\t0/1\t0/0\n"
)
_IMPUTED_VCF = _VCF_HEADER + "1\t100\t.\tA\tG\t.\tPASS\t.\tGT:GP\t0|1:0.1,0.8,0.1\t0|0:0.9,0.05,0.05\n"
_CLAIR3 = {"source": "clair3", "samples": None}
_GLIMPSE2 = {"source": "glimpse2", "samples": None}
# A scope that names no callset: `auto`, as an import that could not read its family VCF when
# it began records it.
_UNRESOLVED = {"source": "auto", "samples": None}


def _package(tmp_path, name, vcf=None, *, analysis_type=None, **snv):
    """A package whose snv dataset is ``snv``: a family VCF holding ``vcf`` by default."""
    from app.services.family_package_common import ManifestDataset, PackageManifest

    root = tmp_path / name
    root.mkdir()
    if vcf is not None:
        path = root / snv.setdefault("family_vcf", "family.vcf")
        path.write_bytes(vcf if isinstance(vcf, bytes) else vcf.encode())
    manifest = PackageManifest(analysis_type=analysis_type, datasets={"snv": ManifestDataset(**snv)})
    return SimpleNamespace(root=root, manifest=manifest)


def _snv_scope(bundle):
    """What an import of ``bundle`` records its snv dataset as replacing."""
    return family_package_flags.dataset_scopes(bundle, ["snv"])["snv"]


def test_an_snv_dataset_is_recorded_as_the_callset_it_is_stored_as(tmp_path) -> None:
    import gzip

    # Each reads as the callset the file holds.
    assert _snv_scope(_package(tmp_path, "direct", _DIRECT_VCF)) == _CLAIR3
    assert _snv_scope(_package(tmp_path, "imputed", _IMPUTED_VCF)) == _GLIMPSE2
    # As the loader reads it: gzipped, and phased genotypes in a file that says it was
    # phased are imputed genotypes too.
    zipped = _package(tmp_path, "zipped", gzip.compress(_IMPUTED_VCF.encode()), family_vcf="family.vcf.gz")
    assert _snv_scope(zipped) == _GLIMPSE2
    phased = _VCF_HEADER.replace("#CHROM", "##source=GLIMPSE2\n#CHROM") + "1\t100\t.\tA\tG\t.\tPASS\t.\tGT\t0|1\t0|0\n"
    assert _snv_scope(_package(tmp_path, "phased", phased)) == _GLIMPSE2
    # A declared callset is the callset, whatever the file holds.
    assert _snv_scope(_package(tmp_path, "declared", _IMPUTED_VCF, source_format="clair3")) == _CLAIR3
    # One file per sample: a monogenic NIPT's are the nipt callset, a long-read couple's the
    # family's primary callset.
    files = {"S1": {"vcf": "S1.vcf"}, "S2": {"vcf": "S2.vcf"}}
    nipt = _package(tmp_path, "nipt", analysis_type="monogenic_nipt", per_sample=files)
    assert _snv_scope(nipt) == {"source": "nipt", "samples": ["S1", "S2"]}
    couple = _package(tmp_path, "couple", source_format="clair3", per_sample=files)
    assert _snv_scope(couple) == {"source": "clair3", "samples": ["S1", "S2"]}
    # A family VCF that cannot be read names no callset: the import fails on it before it
    # writes any of it.
    assert _snv_scope(_package(tmp_path, "header_only", _VCF_HEADER)) == _UNRESOLVED
    assert _snv_scope(_package(tmp_path, "missing", family_vcf="family.vcf")) == _UNRESOLVED
    assert family_package_flags.UNRESOLVED_SNV_SOURCE == "auto"


@pytest.mark.asyncio
@pytest.mark.parametrize(("held", "again"), [(_DIRECT_VCF, _IMPUTED_VCF), (_IMPUTED_VCF, _DIRECT_VCF)])
async def test_two_auto_imports_strike_each_other_off_the_whole_family_entry_only_for_the_same_callset(
    tmp_path, held, again
) -> None:
    held_package = _package(tmp_path, "held", held)
    again_package = _package(tmp_path, "again", again)
    # The family holds the callset an import (source_format auto) stored. An overwrite of the
    # other package (auto too) failed, and its restore failed part-way: the held callset
    # may be gone.
    mark = family_package_flags.ImportMark.begin(
        analysis_type="unspecified",
        job_id="job-2", datasets=["snv"], scopes=family_package_flags.dataset_scopes(again_package, ["snv"])
    )
    entry = family_package_flags.whole_family_entry(
        mark,
        imported=family_package_flags.merged_imported_scopes(None, [("snv", _snv_scope(held_package))]),
        unfinished={},
        family_samples=["S1", "S2"],
    )
    row = _FamilyRow(unfinished={mark.key: copy.deepcopy(entry)})

    # The other package imported again with overwrite: it replaced its own callset alone.
    replaced = family_package_flags.dataset_scopes(again_package, ["snv"])
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)

    # It leaves the held callset listed: the gate stays shut while that callset is gone.
    assert left is not None and set(left.unfinished) == {mark.key}
    assert row.unfinished[mark.key]["whole_family"] == [{"dataset": "snv", "scope": _snv_scope(held_package)}]

    # The held package imported again with overwrite: the family has been imported again in
    # full, and the entry goes.
    replaced = family_package_flags.dataset_scopes(held_package, ["snv"])
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)
    assert left is not None and left.unfinished == {} and row.unfinished is None


@pytest.mark.asyncio
async def test_an_auto_import_completes_a_stopped_auto_import_only_for_the_same_callset(tmp_path) -> None:
    direct = _package(tmp_path, "direct", _DIRECT_VCF)
    imputed = _package(tmp_path, "imputed", _IMPUTED_VCF)
    # An import of the imputed genotypes stopped inside them: they may be partly written.
    stopped = family_package_flags.ImportMark.begin(
        analysis_type="unspecified",
        job_id="job-stopped", datasets=["snv"], scopes=family_package_flags.dataset_scopes(imputed, ["snv"])
    )
    row = _FamilyRow(unfinished={stopped.key: stopped.entry()})

    # An overwrite of the direct calls leaves it: the imputed genotypes may be partly written.
    replaced = family_package_flags.dataset_scopes(direct, ["snv"])
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)
    assert left is not None and set(left.unfinished) == {stopped.key}

    replaced = family_package_flags.dataset_scopes(imputed, ["snv"])
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)
    assert left is not None and left.unfinished == {} and row.unfinished is None


@pytest.mark.asyncio
async def test_an_auto_import_clears_an_auto_failure_only_for_the_same_callset(tmp_path) -> None:
    direct = _package(tmp_path, "direct", _DIRECT_VCF)
    imputed = _package(tmp_path, "imputed", _IMPUTED_VCF)
    # An import of the imputed genotypes failed in them.
    row = _FamilyRow()
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["snv"],
        imported_datasets=[],
        job_id="job-1",
        scopes=family_package_flags.dataset_scopes(imputed, ["snv"]),
    )
    assert _scope_jobs(row.flag) == {"snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}]}

    # An import that imported the direct calls and failed in coverage keeps that failure.
    direct_scope = family_package_flags.dataset_scopes(direct, ["snv"])["snv"]
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="unspecified",
        failed_datasets=["coverage"],
        imported_datasets=["snv"],
        job_id="job-2",
        scopes=_SCOPES,
        imported_scopes={"snv": direct_scope},
    )
    assert row.flag["failed_datasets"] == ["coverage", "snv"]
    assert row.flag["failed_jobs"] == {"coverage": "job-2", "snv": "job-1"}

    # One that completes with the direct calls and coverage leaves it flagged ...
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", imported={"snv": direct_scope, "coverage": _SCOPES["coverage"]}
    )
    assert left is not None and left.failures.failed == {"snv": "job-1"}
    assert _scope_jobs(row.flag) == {"snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}]}

    # ... and one that imports the imputed genotypes again clears it.
    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", imported=family_package_flags.dataset_scopes(imputed, ["snv"])
    )
    assert left is not None and left.failures.failed == {} and row.flag is None


@pytest.mark.asyncio
async def test_an_auto_import_and_an_upload_bring_each_other_s_callset_again_when_they_stored_the_same(
    uploads, tmp_path
) -> None:
    direct = _package(tmp_path, "direct", _DIRECT_VCF)
    imputed = _package(tmp_path, "imputed", _IMPUTED_VCF)
    mark = _mark(datasets=("coverage",))

    # The family holds the direct calls and the imputed genotypes two imports stored (auto
    # both); a restore failed part-way. An upload of direct calls with overwrite replaces the
    # family's clair3 callset: it strikes off the one the import stored, and not the imputed
    # genotypes.
    imported = family_package_flags.merged_imported_scopes(
        None, [("snv", _snv_scope(direct)), ("snv", _snv_scope(imputed))]
    )
    row = _UploadFamily(
        unfinished={
            mark.key: family_package_flags.whole_family_entry(
                mark, imported=imported, unfinished={}, family_samples=["S1", "S2"]
            )
        }
    )
    await uploads("small_variants", row, overwrite=True, rows=3)
    assert [item for item in row.unfinished[mark.key]["whole_family"] if item["dataset"] == "snv"] == [
        {"dataset": "snv", "scope": _GLIMPSE2}
    ]

    # The other way round: the family's direct calls came from an upload. An import of the
    # imputed genotypes does not bring them again; one of the direct calls (auto) does.
    dataset, scope = _UPLOADS["small_variants"]
    entry = family_package_flags.whole_family_entry(
        mark, imported={dataset: [scope]}, unfinished={}, family_samples=["S1", "S2"]
    )
    row = _FamilyRow(unfinished={mark.key: copy.deepcopy(entry)})
    for package, still_listed in ((imputed, True), (direct, False)):
        replaced = family_package_flags.dataset_scopes(package, ["snv"])
        await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)
        listed = [item for item in row.unfinished[mark.key]["whole_family"] if item["dataset"] == "snv"]
        assert listed == ([{"dataset": "snv", "scope": scope}] if still_listed else [])


@pytest.mark.asyncio
async def test_a_scope_that_still_reads_auto_names_no_callset(uploads) -> None:
    # Recorded by an import that could not read its family VCF when it began: the callset
    # may be any.
    mark = _mark(datasets=("coverage",))
    entry = family_package_flags.whole_family_entry(
        mark, imported={"snv": [_UNRESOLVED]}, unfinished={}, family_samples=["S1", "S2"]
    )
    stopped = {**_entry("job-stopped", ["snv"]), "scopes": {"snv": _UNRESOLVED}}
    flag = _flag("job-1", ["snv"], scopes={"snv": _UNRESOLVED})
    row = _UploadFamily(flag=copy.deepcopy(flag), unfinished={mark.key: entry, "job-stopped": stopped})

    # No import completes it, whatever callset it stored; nor one whose own scope reads
    # auto.
    for replaced in (_CLAIR3, _GLIMPSE2, _UNRESOLVED):
        left = await registration._clear_family_import_incomplete(
            row, _ctx(), analysis_type="unspecified", rewritten={"snv": replaced}, imported={"snv": replaced}
        )
        assert left is not None and left.failures.failed == {"snv": "job-1"}, replaced
        assert set(left.unfinished) == {mark.key, "job-stopped"}, replaced
        assert {"dataset": "snv", "scope": _UNRESOLVED} in row.unfinished[mark.key]["whole_family"]
    # Nor an upload.
    for callset in ("clair3", "glimpse2"):
        await uploads("small_variants", row, overwrite=True, callset=callset, rows=3)
        assert {"dataset": "snv", "scope": _UNRESOLVED} in row.unfinished[mark.key]["whole_family"]
    # An import that failed in another dataset after one whose scope reads auto keeps it.
    merged = family_package_flags.merged_import_failure(
        flag,
        at="2026-10-13T10:00:00+00:00",
        job_id="job-2",
        analysis_type="unspecified",
        failed=["coverage"],
        imported=["snv"],
        scopes=_SCOPES,
        imported_scopes={"snv": _UNRESOLVED},
    )
    assert merged["failed_datasets"] == ["coverage", "snv"]


def _snv_job(tmp_path, vcf, *, scope=None, **snv):
    """The SNV importer's job for a family VCF holding ``vcf``, ``scope`` being what the
    import recorded the dataset as replacing (none: an import without its bookkeeping)."""
    from app.schemas import FamilyImportDatasetSummary
    from app.services import family_package_dataset_job
    from app.services.family_package_common import ManifestDataset

    (tmp_path / "family.vcf").write_text(vcf, encoding="utf-8")
    contexts = {
        sample: SimpleNamespace(sample_uuid=f"uuid-{sample}", sample_id=sample) for sample in ("S1", "S2")
    }
    fields = {"scope": scope} if scope is not None else {}
    return family_package_dataset_job.DatasetImportJob(
        session=SimpleNamespace(),
        bundle=SimpleNamespace(root=tmp_path, manifest=PackageManifest()),
        dataset=ManifestDataset(family_vcf="family.vcf", **snv),
        summary=FamilyImportDatasetSummary(dataset_type="snv", status="valid"),
        family_context=SimpleNamespace(
            family_uuid="uuid-1", family_id="F1", project_ids=["project-1"], assembly_name="GRCh38"
        ),
        sample_contexts=contexts,
        **fields,
    )


@pytest.mark.asyncio
async def test_the_snv_importer_stores_its_file_as_the_callset_its_import_recorded(monkeypatch, tmp_path) -> None:
    from app.services import (
        family_package_dataset_job,
        family_package_datasets_small_variants,
    )

    stored: list[str] = []
    deleted: list[str] = []

    async def load(_session, *, file, format_hint, **_kwargs):
        stored.append(format_hint)
        return {"inserted": 1, "source_format": format_hint}

    async def delete(_assembly, _family, *, source):
        deleted.append(source)

    patch_dataset_modules(monkeypatch, "upload_family_small_variant_file", load)
    monkeypatch.setattr(family_package_datasets_small_variants, "delete_family_small_variants", delete)
    importer = family_package_dataset_job.DATASET_IMPORTERS["snv"]

    # The loader is told to store the file as the callset it holds, which is the one the
    # import recorded before its first write.
    summary = await importer(_snv_job(tmp_path, _IMPUTED_VCF))
    assert (summary.status, stored) == ("imported", ["glimpse2"])
    stored.clear()
    summary = await importer(_snv_job(tmp_path, _IMPUTED_VCF, scope=_GLIMPSE2))
    assert (summary.status, stored) == ("imported", ["glimpse2"])
    stored.clear()

    # A file that no longer reads as the recorded callset changed while the import ran: it
    # is refused before anything is written, and nothing of another callset is deleted.
    with pytest.raises(family_package_datasets_small_variants.SnvCallsetChanged, match="glimpse2 callset this import recorded"):
        await importer(_snv_job(tmp_path, _DIRECT_VCF, scope=_GLIMPSE2))
    assert stored == [] and deleted == []

    # A callset the import could not tell when it began is the file's own; a declared one
    # is stored as declared.
    await importer(_snv_job(tmp_path, _DIRECT_VCF, scope=_UNRESOLVED))
    await importer(_snv_job(tmp_path, _IMPUTED_VCF, scope=_CLAIR3, source_format="clair3"))
    assert stored == ["clair3", "clair3"]


@pytest.mark.asyncio
async def test_an_import_records_the_callset_its_auto_snv_dataset_stores(monkeypatch, tmp_path) -> None:
    from contextlib import asynccontextmanager

    from app.core.config import settings
    from app.services import sv_gene_index_service, variant_ranking_cache
    from app.services.family_metadata_context import FamilyMetadataContext

    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    row = _FamilyRow()
    context = FamilyMetadataContext(
        family_uuid="uuid-1",
        family_id="F1",
        project_ids=["project-1"],
        sample_rows=[
            {"sample_uuid": "uuid-S1", "sample_id": "S1", "sex": "male", "role": "proband", "clinical_status": "affected"},
            {"sample_uuid": "uuid-S2", "sample_id": "S2", "sex": "female", "role": "mother", "clinical_status": "unknown"},
        ],
        sample_uuid_to_name={"uuid-S1": "S1", "uuid-S2": "S2"},
        sample_name_to_uuid={"S1": "uuid-S1", "S2": "uuid-S2"},
        affected_sample_names=["S1"],
        assembly_id="assembly-1",
        assembly_name="GRCh38",
    )
    seen: list[tuple] = []

    async def register(session, *, import_mark=None, **_kwargs):
        await family_package_marks._mark_family_import_unfinished(session, family_uuid="uuid-1", mark=import_mark)
        return context, True

    @asynccontextmanager
    async def hold(_family_uuid, **_kwargs):
        yield

    async def import_dataset(_session, *, summary, scope=None, **_kwargs):
        # What the importer is handed, and what the family's entry records meanwhile.
        seen.append((scope, copy.deepcopy(next(iter(row.unfinished.values()))["scopes"])))
        return summary.model_copy(update={"status": "imported", "message": "imported"})

    async def nothing(*_args, **_kwargs):
        return None

    async def no_warnings(*_args, **_kwargs):
        return []

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register)
    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold)
    patch_import_modules(monkeypatch, "hold_family_import", no_family_import_hold)
    patch_import_modules(monkeypatch, "copy_variants_to_linked_projects", no_variant_copy)
    patch_import_modules(monkeypatch, "_existing_package_entity_warnings", no_warnings)
    patch_import_modules(monkeypatch, "_import_dataset", import_dataset)
    monkeypatch.setattr(variant_ranking_cache, "clear_family_ranking_cache", nothing)
    monkeypatch.setattr(sv_gene_index_service, "clear_family_sv_gene_index", nothing)

    for name, vcf in (("direct", _DIRECT_VCF), ("imputed", _IMPUTED_VCF)):
        root = tmp_path / name
        (root / "snv").mkdir(parents=True)
        (root / "snv" / "family.vcf").write_text(vcf, encoding="utf-8")
        result = await fpi.execute_family_package_import(
            row,
            folder_path=root,
            manifest_text=(
                "schema_version: 1\nfamily_id: F1\n" + _TWO_MEMBERS + "datasets:\n  snv:\n    family_vcf: snv/family.vcf\n"
            ),
            project_id=None,
            dry_run=False,
            user=SimpleNamespace(id="admin"),
            job_id=f"job-{name}",
        )
        assert result.completed, result.error

    # Each import's entry, and the scope its SNV importer is handed, name the callset its
    # file holds; the family records both.
    assert seen == [(_CLAIR3, {"snv": _CLAIR3}), (_GLIMPSE2, {"snv": _GLIMPSE2})]
    assert row.imported == {"snv": [_CLAIR3, _GLIMPSE2]}
    assert row.unfinished is None and row.flag is None


# --- a failed dataset stays flagged for each scope it failed for -----------------
#
# The flag keeps each scope a dataset failed for, with the job that holds its error
# (`failed_scopes`): a later failure of the same dataset under another scope -- another
# callset of the small variants (two `auto` SNV imports of different callsets), other
# samples of a per-sample dataset -- never replaces an earlier one, and a dataset leaves the
# flag only once each scope has been brought again, by an import or an upload.

_AT = "2026-10-14T09:00:00+00:00"


@pytest.mark.asyncio
async def test_two_auto_snv_imports_that_failed_for_different_callsets_both_stay_flagged(tmp_path) -> None:
    imputed = family_package_flags.dataset_scopes(_package(tmp_path, "imputed", _IMPUTED_VCF), ["snv"])
    direct = family_package_flags.dataset_scopes(_package(tmp_path, "direct", _DIRECT_VCF), ["snv"])
    row = _FamilyRow()
    # An import of the imputed genotypes failed in them, then one of the direct calls in those.
    for job_id, scopes in (("job-1", imputed), ("job-2", direct)):
        await registration._flag_family_import_incomplete(
            row, _ctx(), analysis_type="unspecified", failed_datasets=["snv"], imported_datasets=[], job_id=job_id, scopes=scopes
        )
    # Both scopes are kept.
    assert row.flag["failed_datasets"] == ["snv"]
    assert _scope_jobs(row.flag) == {
        "snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}, {"scope": _CLAIR3, "job_id": "job-2"}]
    }
    # The family pages and a sign-out name one job per dataset: its latest failure's.
    assert (row.flag["failed_jobs"], row.flag["job_id"]) == ({"snv": "job-2"}, "job-2")
    at = row.flag["at"]

    # The direct calls imported again leave the imputed genotypes flagged, and the flag names
    # the job that holds their error, job-2's failure having been brought again; when it was
    # set stays.
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported=direct)
    assert left is not None and left.failures.failed == {"snv": "job-1"}
    assert _scope_jobs(row.flag) == {"snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}]}
    assert (row.flag["failed_jobs"], row.flag["job_id"], row.flag["at"]) == ({"snv": "job-1"}, "job-1", at)
    note = fpi_messages._still_failed_message("F1", left.failures)
    assert "(snv in import job job-1)" in note and "for the callset and samples that failed" in note

    # The imputed genotypes imported again clear it.
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported=imputed)
    assert left is not None and left.failures.failed == {} and row.flag is None


@pytest.mark.asyncio
async def test_a_dataset_that_failed_for_other_samples_stays_flagged_for_each() -> None:
    row = _FamilyRow()
    # Coverage failed for S1, then, in a later import, for S2.
    for job_id, sample in (("job-1", "S1"), ("job-2", "S2")):
        await registration._flag_family_import_incomplete(
            row,
            _ctx(),
            analysis_type="unspecified",
            failed_datasets=["coverage"],
            imported_datasets=[],
            job_id=job_id,
            scopes={"coverage": _one(sample)},
        )
    assert _scope_jobs(row.flag) == {
        "coverage": [{"scope": _one("S1"), "job_id": "job-1"}, {"scope": _one("S2"), "job_id": "job-2"}]
    }

    # S2's coverage imported again: S1's may still be missing, so the flag stays.
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"coverage": _one("S2")})
    assert left is not None and left.failures.failed == {"coverage": "job-1"}
    assert _scope_jobs(row.flag) == {"coverage": [{"scope": _one("S1"), "job_id": "job-1"}]}

    # Both samples' coverage imported again clears it.
    await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"coverage": _SCOPES["coverage"]})
    assert row.flag is None


def test_the_same_scope_failing_again_is_one_failure_with_its_latest_job() -> None:
    flag = None
    for job_id in ("job-1", "job-2"):
        flag = family_package_flags.merged_import_failure(
            flag,
            at=_AT,
            job_id=job_id,
            analysis_type="unspecified",
            failed=["snv"],
            imported=[],
            scopes={"snv": _CLAIR3},
            imported_scopes={},
        )
    assert _scope_jobs(flag) == {"snv": [{"scope": _CLAIR3, "job_id": "job-2"}]}
    assert flag["failed_jobs"] == {"snv": "job-2"}


def test_a_later_failure_strikes_off_only_the_scope_it_imported_again() -> None:
    # snv failed for the imputed genotypes (job-1) and the direct calls (job-2); a third
    # import imported the direct calls again and failed in coverage.
    flag = None
    for job_id, scope in (("job-1", _GLIMPSE2), ("job-2", _CLAIR3)):
        flag = family_package_flags.merged_import_failure(
            flag, at=_AT, job_id=job_id, analysis_type="unspecified", failed=["snv"], imported=[], scopes={"snv": scope}, imported_scopes={}
        )
    flag = family_package_flags.merged_import_failure(
        flag,
        at=_AT,
        job_id="job-3",
        analysis_type="unspecified",
        failed=["coverage"],
        imported=["snv"],
        scopes=_SCOPES,
        imported_scopes={"snv": _CLAIR3},
    )
    # The imputed genotypes' scope stays flagged beside the coverage.
    assert flag["failed_datasets"] == ["coverage", "snv"]
    assert _scope_jobs(flag) == {
        "coverage": [{"scope": _SCOPES["coverage"], "job_id": "job-3"}],
        "snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}],
    }
    assert flag["failed_jobs"] == {"coverage": "job-3", "snv": "job-1"}


@pytest.mark.asyncio
async def test_an_upload_brings_again_only_the_scope_it_brought_of_a_dataset_that_failed_for_several(
    uploads, tmp_path
) -> None:
    imputed = family_package_flags.dataset_scopes(_package(tmp_path, "imputed", _IMPUTED_VCF), ["snv"])
    row = _UploadFamily()
    # An import of the imputed genotypes (auto) failed in them; then an upload of direct calls
    # failed after it had deleted the stored ones, under no job.
    await registration._flag_family_import_incomplete(
        row, _ctx(), analysis_type="unspecified", failed_datasets=["snv"], imported_datasets=[], job_id="job-1", scopes=imputed
    )
    await family_package_marks.record_family_upload_failure(
        row, family_uuid="uuid-1", dataset="snv", scope=_CLAIR3
    )
    assert _scope_jobs(row.flag) == {
        "snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}, {"scope": _CLAIR3, "job_id": None}]
    }

    # The direct calls uploaded again strike their own failure off, not the imputed
    # genotypes'.
    await uploads("small_variants", row, overwrite=True, rows=3)
    assert _scope_jobs(row.flag) == {"snv": [{"scope": _GLIMPSE2, "job_id": "job-1"}]}
    assert (row.flag["failed_jobs"], row.flag["job_id"]) == ({"snv": "job-1"}, "job-1")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failed_scopes",
    [
        "garbage",
        {"snv": []},
        {"snv": "garbage"},
        {"snv": [{"job_id": "job-1"}]},
        {"snv": [{"scope": "clair3", "job_id": "job-1"}]},
        {"snv": [{"scope": {"source": "clair3"}, "job_id": "job-1"}]},
        {"snv": [{"scope": _SCOPES["snv"], "job_id": 7}]},
        {"coverage": [{"scope": None, "job_id": "job-1"}]},
    ],
)
async def test_a_flag_whose_failed_scopes_are_not_as_written_raises_and_stays(failed_scopes) -> None:
    flag = {**_flag("job-1", ["snv"]), "failed_scopes": failed_scopes}
    with pytest.raises(family_package_flags.ImportMarkShapeError):
        family_package_flags.read_import_flag(flag)
    row = _FamilyRow(flag=copy.deepcopy(flag))
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"snv": _SCOPES["snv"]})
    assert left is None and row.flag == flag


def test_the_job_log_names_each_job_that_holds_an_error_left() -> None:
    flag = family_package_flags.merged_import_failure(
        None, at=_AT, job_id="job-1", analysis_type="unspecified", failed=["snv"], imported=[], scopes={"snv": _GLIMPSE2}, imported_scopes={}
    )
    flag = family_package_flags.merged_import_failure(
        flag,
        at=_AT,
        job_id="job-2",
        analysis_type="unspecified",
        failed=["coverage", "snv"],
        imported=[],
        scopes={**_SCOPES, "snv": _CLAIR3},
        imported_scopes={},
    )
    left = family_package_flags.failures_left_after(flag, {"sv_needlr": _SCOPES["sv_needlr"]}, analysis_type="unspecified")
    assert not left.changed and left.flag == flag
    assert left.jobs == {"coverage": ["job-2"], "snv": ["job-1", "job-2"]}
    # snv is named with both jobs.
    assert "(snv in import job job-1; coverage, snv in import job job-2)" in fpi_messages._still_failed_message(
        "F1", left
    )


def test_the_job_log_says_a_failure_no_job_records_failed_outside_one() -> None:
    # an upload's failure runs in no job.
    flag = family_package_flags.merged_import_failure(
        None, at=_AT, job_id="job-1", analysis_type="unspecified", failed=["snv"], imported=[], scopes={"snv": _CLAIR3}, imported_scopes={}
    )
    flag = family_package_flags.merged_import_failure(
        flag, at=_AT, job_id=None, analysis_type=None, failed=["coverage"], imported=[], scopes=_SCOPES, imported_scopes={}
    )
    message = fpi_messages._still_failed_message("F1", family_package_flags.failures_left_after(flag, {}, analysis_type="unspecified"))
    assert "an earlier import or single-file upload failed" in message
    assert "(snv in import job job-1; coverage outside an import job)" in message
    assert "in an import" not in message


# --- an auto SNV import's update check and clean-up read the callset it stores ----
#
# With source_format auto the SNV importer's update check counts, and its clean-up after a
# failure deletes, the callset the import recorded, or, where it recorded none, the
# one its file reads as: never the family's direct calls (clair3) whatever its family VCF holds.


def _snv_store(monkeypatch, *, held=None, fail=False, refuse=False):
    """The family's small variants at the SNV importer's edge: ``held`` rows of each callset,
    counted by source; the loader stores the file as it is told, or with ``fail`` fails after
    it began writing, or with ``refuse`` refuses the file before it began (as it refuses an
    annotation table it cannot read). Records what is counted, stored and deleted,
    each by callset."""
    from fastapi import HTTPException

    from app.services import (
        family_package_datasets_small_variants,
    )

    store = SimpleNamespace(counted=[], stored=[], deleted=[])

    async def count(_assembly, _family, *, project_ids=None, source=None):
        store.counted.append(source)
        return (held or {}).get(source, 0)

    async def load(_session, *, format_hint, write_state=None, **_kwargs):
        store.stored.append(format_hint)
        if refuse:
            raise HTTPException(status_code=400, detail="VEP TSV annotation file is missing a header row")
        if write_state is not None:
            write_state.began = True
        if fail:
            raise RuntimeError("insert failed")
        return {"inserted": 1, "source_format": format_hint}

    async def delete(_assembly, _family, *, source):
        store.deleted.append(source)

    async def no_blocks(*_args, **_kwargs):
        # The haplotype blocks an update of imputed genotypes reads beside them: none here.
        return 0

    patch_dataset_modules(monkeypatch, "count_interval_track_rows", no_blocks)
    patch_dataset_modules(monkeypatch, "count_family_small_variants", count)
    patch_dataset_modules(monkeypatch, "upload_family_small_variant_file", load)
    monkeypatch.setattr(family_package_datasets_small_variants, "delete_family_small_variants", delete)
    return store


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("vcf", "scope", "held", "status", "callset"),
    [
        # Imputed genotypes, the family holding direct calls only: imported.
        (_IMPUTED_VCF, _GLIMPSE2, {"clair3": 6}, "imported", "glimpse2"),
        # ... holding imputed genotypes: skipped.
        (_IMPUTED_VCF, _GLIMPSE2, {"glimpse2": 4}, "skipped", "glimpse2"),
        # Direct calls.
        (_DIRECT_VCF, _CLAIR3, {"glimpse2": 4}, "imported", "clair3"),
        (_DIRECT_VCF, _CLAIR3, {"clair3": 6}, "skipped", "clair3"),
        # A callset the import could not tell when it began, or an import without its
        # bookkeeping: the one the file reads as.
        (_IMPUTED_VCF, _UNRESOLVED, {"clair3": 6}, "imported", "glimpse2"),
        (_IMPUTED_VCF, None, {"glimpse2": 4}, "skipped", "glimpse2"),
    ],
)
async def test_an_update_of_an_auto_snv_dataset_counts_the_callset_it_stores(
    monkeypatch, tmp_path, vcf, scope, held, status, callset
) -> None:
    import dataclasses

    from app.services import family_package_dataset_job

    store = _snv_store(monkeypatch, held=held)
    job = dataclasses.replace(_snv_job(tmp_path, vcf, scope=scope), conflict_mode="update")
    summary = await family_package_dataset_job.DATASET_IMPORTERS["snv"](job)

    assert store.counted == [callset]
    assert summary.status == status
    assert store.stored == ([callset] if status == "imported" else [])
    assert store.deleted == []
    if status == "skipped":
        assert f"small variants of the {callset} callset already exist" in summary.message


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("vcf", "scope", "declared", "callset"),
    [
        (_IMPUTED_VCF, _GLIMPSE2, {}, "glimpse2"),
        (_DIRECT_VCF, _CLAIR3, {}, "clair3"),
        (_IMPUTED_VCF, _UNRESOLVED, {}, "glimpse2"),
        (_IMPUTED_VCF, None, {}, "glimpse2"),
        # A declared callset is stored, and cleaned up, as declared.
        (_IMPUTED_VCF, _CLAIR3, {"source_format": "clair3"}, "clair3"),
    ],
)
async def test_a_failed_auto_snv_import_removes_only_the_callset_it_stores(
    monkeypatch, tmp_path, vcf, scope, declared, callset
) -> None:
    from app.services import family_package_dataset_job

    store = _snv_store(monkeypatch, fail=True)
    with pytest.raises(RuntimeError, match="insert failed"):
        await family_package_dataset_job.DATASET_IMPORTERS["snv"](_snv_job(tmp_path, vcf, scope=scope, **declared))
    # The callset the file holds, never the direct calls after a failed import of imputed
    # genotypes, which its flag does not name.
    assert store.stored == [callset] and store.deleted == [callset]


@pytest.mark.asyncio
async def test_an_snv_file_whose_callset_cannot_be_told_is_refused_before_anything_is_removed(
    monkeypatch, tmp_path
) -> None:
    import dataclasses

    from fastapi import HTTPException

    from app.services import family_package_dataset_job, family_package_datasets_small_variants

    importer = family_package_dataset_job.DATASET_IMPORTERS["snv"]
    store = _snv_store(monkeypatch, held={"clair3": 6, "glimpse2": 4})
    # A family VCF the import could not read when it began, nor now: refused as the loader
    # refuses it, before anything is counted, written or removed.
    for mode in ("overwrite", "update"):
        job = dataclasses.replace(_snv_job(tmp_path, _VCF_HEADER, scope=_UNRESOLVED), conflict_mode=mode)
        with pytest.raises(HTTPException, match="No valid VCF records"):
            await importer(job)
        assert store.counted == store.stored == store.deleted == [], mode

    # A file that read as imputed genotypes when its dataset began and as direct calls when
    # the loader reads it changed meanwhile: refused before anything is written or removed.
    reads = iter(["glimpse2", "clair3"])
    monkeypatch.setattr(family_package_datasets_small_variants, "_small_variant_callset", lambda _upload: next(reads))
    with pytest.raises(family_package_datasets_small_variants.SnvCallsetChanged, match="it read as when its dataset began"):
        await importer(_snv_job(tmp_path, _IMPUTED_VCF, scope=_UNRESOLVED))
    assert store.stored == store.deleted == []


# --- a file the loader refused costs no callset -------------------------------------
#
# With overwrite the loader deletes the callset it replaces before it reads the file once
# (check_before_replacing=False), and the import's snapshot puts the family back when the
# dataset fails. When the snapshot could not be taken there is nothing to put it back from, so
# the loader says when it begins writing (SmallVariantWriteState), and the importer's clean-up
# deletes nothing before that: a file the loader refuses before it replaces anything (an
# annotation table it cannot read) costs the family no callset.


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["overwrite", "update"])
async def test_an_snv_file_the_loader_refuses_before_it_writes_costs_no_callset(monkeypatch, tmp_path, mode) -> None:
    import dataclasses

    from fastapi import HTTPException

    from app.services import family_package_dataset_job

    store = _snv_store(monkeypatch, refuse=True)
    job = dataclasses.replace(_snv_job(tmp_path, _DIRECT_VCF, scope=_CLAIR3), conflict_mode=mode)

    with pytest.raises(HTTPException, match="missing a header row"):
        await family_package_dataset_job.DATASET_IMPORTERS["snv"](job)
    # The clean-up leaves the direct calls the family holds.
    assert store.stored == ["clair3"] and store.deleted == []


def _haplotypes_store(monkeypatch, *, refuse=False, fail=False):
    """The imputed genotypes and their haplotype blocks at the haplotypes importer's edge: the
    loader refuses the file before it began writing (``refuse``), or fails after it began
    (``fail``). Records what is deleted: the glimpse2 rows, the blocks, their records."""
    from fastapi import HTTPException

    from app.services import family_package_datasets_small_variants

    deleted: list[str] = []

    async def load(_session, *, write_state=None, **_kwargs):
        if refuse:
            raise HTTPException(status_code=400, detail="Sample 'S9' not found in family")
        if write_state is not None:
            write_state.began = True
        if fail:
            raise RuntimeError("insert failed")
        return {"inserted": 1}

    def recorder(name: str):
        async def record(*_args, **_kwargs) -> None:
            deleted.append(name)

        return record

    patch_dataset_modules(monkeypatch, "upload_family_small_variant_file", load)
    monkeypatch.setattr(family_package_datasets_small_variants, "delete_family_small_variants", recorder("glimpse2 rows"))
    monkeypatch.setattr(family_package_datasets_small_variants, "delete_interval_tracks", recorder("haplotype blocks"))
    monkeypatch.setattr(family_package_datasets_small_variants, "delete_interval_track_sources", recorder("block records"))
    return deleted


def _haplotypes_job(tmp_path):
    """The haplotypes importer's job, with overwrite, for a phased family VCF."""
    from app.schemas import FamilyImportDatasetSummary
    from app.services import family_package_dataset_job

    job = _snv_job(tmp_path, _IMPUTED_VCF)
    return family_package_dataset_job.DatasetImportJob(
        session=job.session,
        bundle=job.bundle,
        dataset=job.dataset,
        summary=FamilyImportDatasetSummary(dataset_type="haplotypes", status="valid"),
        family_context=job.family_context,
        sample_contexts=job.sample_contexts,
    )


@pytest.mark.asyncio
async def test_a_phased_vcf_the_loader_refuses_before_it_writes_costs_no_imputed_genotypes(
    monkeypatch, tmp_path
) -> None:
    from fastapi import HTTPException

    from app.services import family_package_dataset_job

    deleted = _haplotypes_store(monkeypatch, refuse=True)

    with pytest.raises(HTTPException, match="not found in family"):
        await family_package_dataset_job.DATASET_IMPORTERS["haplotypes"](_haplotypes_job(tmp_path))
    # The imputed genotypes, the blocks and their records stay.
    assert deleted == []


@pytest.mark.asyncio
async def test_a_phased_vcf_whose_load_fails_after_it_began_is_cleaned_up(monkeypatch, tmp_path) -> None:
    from app.services import family_package_dataset_job

    deleted = _haplotypes_store(monkeypatch, fail=True)

    with pytest.raises(RuntimeError, match="insert failed"):
        await family_package_dataset_job.DATASET_IMPORTERS["haplotypes"](_haplotypes_job(tmp_path))
    # What the load may have replaced or partly written goes.
    assert deleted == ["glimpse2 rows", "haplotype blocks", "block records"]


# --- a dataset registered with nothing to bring, or imported with warnings, counts -
#
# A failed dataset leaves the flag on an import that ends it `imported`, and on one that ends
# it imported with warnings, or registered when its package carries nothing for it (its scope
# `empty`) (owner decision 2026-10-14). A restore that fails part-way flags every dataset of its
# import, so a dataset a later import can only register -- a package's dataset that carries
# nothing CoGA imports: the phenotypes without an HPO row, a per-sample GLIMPSE2 BCF, a
# family-level APCAD BED -- or that imports with warnings would otherwise need an
# acknowledgement at every sign-out. Never one registered for want of an assembly or of a file
# it could read, nor an update's skip; and a dataset that carries nothing brings
# nothing again of data another import brought (the brief's one rule).

_EMPTY_PER_SAMPLE = {"source": None, "samples": ["S1", "S2"], "empty": True}
_EMPTY = {"source": None, "samples": None, "empty": True}


def _bundle(tmp_path, **datasets):
    """A package of ``datasets`` (dataset type: its manifest entry), and ``individuals``."""
    from app.services.family_package_common import ManifestDataset, PackageManifest

    individuals = datasets.pop("individuals", None)
    extra = {"individuals": individuals} if individuals is not None else {}
    manifest = PackageManifest(
        family_id="F1",
        datasets={name: ManifestDataset(**entry) for name, entry in datasets.items()},
        **extra,
    )
    return SimpleNamespace(root=tmp_path, manifest=manifest)


def test_a_dataset_that_carries_nothing_coga_imports_is_marked_empty(tmp_path) -> None:
    files = {"S1": {"file": "S1.bcf"}, "S2": {"file": "S2.bcf"}}
    scopes = family_package_flags.dataset_scopes(
        _bundle(
            tmp_path,
            haplotypes={"per_sample": files},
            apcad={"bed": "family.bed"},
            pipeline_info={"execution_trace": "trace.txt"},
            individuals={"S1": {"hpo": {"present": [], "absent": []}}},
        ),
        ["haplotypes", "apcad", "pipeline_info", "phenotypes"],
    )
    # CoGA imports none of these: per-sample GLIMPSE2 BCFs, a family-level APCAD BED, a run
    # record without its versions or parameters, phenotypes without an HPO row.
    assert scopes == {
        "haplotypes": _EMPTY_PER_SAMPLE,
        "apcad": _EMPTY,
        "pipeline_info": _EMPTY,
        "phenotypes": _EMPTY,
    }
    # Each, declaring what CoGA imports, is not empty: a family VCF, the versions, an HPO
    # term; nor are the datasets whose importer registers no empty package (Paraphase).
    scopes = family_package_flags.dataset_scopes(
        _bundle(
            tmp_path,
            haplotypes={"family_vcf": "phased.vcf"},
            apcad={"family_vcf": "apcad.vcf"},
            pipeline_info={"versions": "versions.yml"},
            qc={"kinship": "family.kin0"},
            paraphase={},
            individuals={"S1": {"hpo": {"present": ["HP:0001250"], "absent": []}}},
        ),
        ["haplotypes", "apcad", "pipeline_info", "qc", "paraphase", "phenotypes"],
    )
    assert not any(scope.get("empty") for scope in scopes.values()), scopes


def test_an_import_brings_again_what_it_imported_with_warnings_or_registered_carrying_nothing() -> None:
    scopes = {
        "snv": _CLAIR3,
        "haplotypes": _EMPTY_PER_SAMPLE,
        "coverage": _SCOPES["coverage"],
        "cnv": _one("S1"),
        "phenotypes": _EMPTY,
    }
    endings = [
        ("snv", "warning"),  # imported with warnings
        ("haplotypes", "registered"),  # carries nothing CoGA imports
        ("coverage", "skipped"),  # an update's skip: its rows were there
        ("cnv", "registered"),  # registered for want of what it needs: may lack data
        ("phenotypes", "failed"),
    ]
    # Imported with warnings, or registered carrying nothing, counts; nothing else does.
    assert family_package_flags.datasets_brought_again(endings, scopes) == ["haplotypes", "snv"]


@pytest.mark.asyncio
async def test_a_failure_of_a_dataset_that_carried_nothing_is_cleared_by_its_registration() -> None:
    # A restore that failed part-way flagged every dataset of its import, the per-sample
    # BCFs it only registered too; an import that registers them again clears them.
    row = _FamilyRow(
        flag=family_package_flags.merged_import_failure(
            None,
            at=_AT,
            job_id="job-1",
            analysis_type="unspecified",
            failed=["haplotypes", "snv"],
            imported=[],
            scopes={"haplotypes": _EMPTY_PER_SAMPLE, "snv": _CLAIR3},
            imported_scopes={},
        )
    )
    brought = family_package_flags.datasets_brought_again(
        [("haplotypes", "registered"), ("snv", "warning")], {"haplotypes": _EMPTY_PER_SAMPLE, "snv": _CLAIR3}
    )
    imported = family_package_flags.imported_dataset_scopes(
        brought, {"haplotypes": _EMPTY_PER_SAMPLE, "snv": _CLAIR3}, {}
    )
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported=imported)
    assert left is not None and left.failures.failed == {} and row.flag is None
    # The family holds nothing of the dataset that carried nothing.
    assert row.imported == {"snv": [_CLAIR3]}


@pytest.mark.asyncio
async def test_a_dataset_that_carries_nothing_brings_nothing_again_of_data_another_import_brought() -> None:
    # The APCAD tracks once came from a family VCF, and failed; a later package carries a
    # family-level APCAD BED, which CoGA does not import. Both are family-level: without the
    # mark, its registration would clear the failure, the family's APCAD tracks still missing
    # (the one rule). It leaves it.
    flag = family_package_flags.merged_import_failure(
        None,
        at=_AT,
        job_id="job-1",
        analysis_type="unspecified",
        failed=["apcad"],
        imported=[],
        scopes={"apcad": {"source": None, "samples": None}},
        imported_scopes={},
    )
    row = _FamilyRow(flag=copy.deepcopy(flag))
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", imported={"apcad": _EMPTY})
    assert left is not None and left.failures.failed == {"apcad": "job-1"}
    assert row.flag == flag


@pytest.mark.asyncio
async def test_the_whole_family_entry_drops_a_dataset_that_carried_nothing_once_an_overwrite_registers_it() -> None:
    # The restore of an overwrite that carried per-sample BCFs did not finish: its entry names
    # them, one sample at a time and still marked empty, beside the family VCF's haplotypes an
    # earlier import brought.
    mark = family_package_flags.ImportMark.begin(
        analysis_type="unspecified",
        job_id="job-2", datasets=["haplotypes", "snv"], scopes={"haplotypes": _EMPTY_PER_SAMPLE, "snv": _CLAIR3}
    )
    entry = family_package_flags.whole_family_entry(
        mark,
        imported=family_package_flags.merged_imported_scopes(None, [("haplotypes", _SCOPES["haplotypes"])]),
        unfinished={},
        family_samples=["S1", "S2"],
    )
    assert entry["whole_family"] == [
        {"dataset": "haplotypes", "scope": {"source": None, "samples": ["S1"], "empty": True}},
        {"dataset": "haplotypes", "scope": {"source": None, "samples": ["S2"], "empty": True}},
        {"dataset": "haplotypes", "scope": {"source": None, "samples": None}},
        {"dataset": "snv", "scope": _CLAIR3},
    ]
    row = _FamilyRow(unfinished={mark.key: copy.deepcopy(entry)})
    again = {"haplotypes": _EMPTY_PER_SAMPLE, "snv": _CLAIR3}

    # An update registers them too, and replaces nothing: the entry stays whole.
    await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten={}, imported=again)
    assert row.unfinished[mark.key]["whole_family"] == entry["whole_family"]

    # An overwrite that registers them again strikes them off, and the direct calls it
    # imported; not the haplotypes the family VCF brought.
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=again, imported=again)
    assert left is not None
    assert row.unfinished[mark.key]["whole_family"] == [
        {"dataset": "haplotypes", "scope": {"source": None, "samples": None}}
    ]
    # The family VCF imported again with overwrite completes the family.
    replaced = {"haplotypes": _SCOPES["haplotypes"]}
    await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="unspecified", rewritten=replaced, imported=replaced)
    assert row.unfinished is None


def test_what_carried_nothing_is_not_recorded_as_held() -> None:
    assert family_package_flags.merged_imported_scopes(
        None, [("haplotypes", _EMPTY_PER_SAMPLE), ("pipeline_info", _EMPTY), ("snv", _CLAIR3)]
    ) == {"snv": [_CLAIR3]}


@pytest.mark.asyncio
async def test_phenotypes_without_an_hpo_row_are_registered(monkeypatch) -> None:
    from app.schemas import FamilyImportDatasetSummary
    from app.services import family_package_datasets

    read = {"rows": []}
    patch_dataset_modules(monkeypatch, "_manifest_hpo_rows", lambda *_args: read["rows"])

    async def import_rows(_session, *, rows, **_kwargs):
        # Each row stored but the last, which is refused.
        return {"imported": len(rows) - 1, "skipped": 1, "samples": {}, "errors": ["an issue"]}

    monkeypatch.setattr(family_package_datasets, "import_family_hpo_annotations", import_rows)

    async def run():
        return await family_package_datasets._import_dataset(
            SimpleNamespace(),
            bundle=SimpleNamespace(manifest=None, manifest_sha256="0" * 64),
            summary=FamilyImportDatasetSummary(dataset_type="phenotypes", status="valid"),
            family_context=SimpleNamespace(family_uuid="uuid-1", family_id="F1"),
            sample_contexts={},
            phenotype_import=PhenotypeImport(user=SimpleNamespace(id="u1"), via="package_import"),
        )

    # Nothing to import: registered.
    assert (await run()).status == "registered"
    # Rows, one of them refused: imported with warnings, which brings the phenotypes again.
    read["rows"] = ["a row", "a refused row"]
    assert (await run()).status == "warning"


def _carrying_package(root):
    """A two-sample package and the manifest CoGA keeps for its import: direct calls in a
    family VCF (source_format auto), imputed haplotypes as per-sample GLIMPSE2 BCFs, which CoGA
    does not import, and a pipeline run record of its execution trace alone, which CoGA does not
    read."""
    for folder in ("snv", "haplotypes", "pipeline_info"):
        (root / folder).mkdir(parents=True)
    (root / "snv" / "family.vcf").write_text(_DIRECT_VCF, encoding="utf-8")
    for sample in ("S1", "S2"):
        (root / "haplotypes" / f"{sample}.bcf").write_bytes(b"BCF")
        (root / "haplotypes" / f"{sample}.bcf.csi").write_bytes(b"CSI")
    (root / "pipeline_info" / "execution_trace.txt").write_text("task_id\n", encoding="utf-8")
    manifest_text = (
        "schema_version: 1\nfamily_id: F1\n" + _TWO_MEMBERS + "datasets:\n"
        "  snv:\n    family_vcf: snv/family.vcf\n"
        "  haplotypes:\n    per_sample:\n"
        "      S1:\n        file: haplotypes/S1.bcf\n        index: haplotypes/S1.bcf.csi\n"
        "      S2:\n        file: haplotypes/S2.bcf\n        index: haplotypes/S2.bcf.csi\n"
        "  pipeline_info:\n    execution_trace: pipeline_info/execution_trace.txt\n"
    )
    return root, manifest_text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("snv_ending", "snv_still_flagged"),
    [
        ("warning", False),  # imported with warnings: brought again
        ("imported", False),
        ("registered", True),  # registered for want of an assembly: may lack data
    ],
)
async def test_an_import_clears_what_it_registered_carrying_nothing_or_imported_with_warnings(
    monkeypatch, tmp_path, snv_ending, snv_still_flagged
) -> None:
    from contextlib import asynccontextmanager

    from app.core.config import settings
    from app.services import sv_gene_index_service, variant_ranking_cache
    from app.services.family_metadata_context import FamilyMetadataContext

    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    root, manifest_text = _carrying_package(tmp_path / "package")
    # A restore that failed part-way flagged every dataset of an earlier import of this
    # package, and coverage, which this one does not carry.
    flagged = {"snv": _CLAIR3, "haplotypes": _EMPTY_PER_SAMPLE, "pipeline_info": _EMPTY, "coverage": _one("S1")}
    row = _FamilyRow(
        flag=family_package_flags.merged_import_failure(
            None, at=_AT, job_id="job-0", analysis_type="unspecified", failed=sorted(flagged), imported=[], scopes=flagged, imported_scopes={}
        )
    )
    context = FamilyMetadataContext(
        family_uuid="uuid-1",
        family_id="F1",
        project_ids=["project-1"],
        sample_rows=[
            {"sample_uuid": "uuid-S1", "sample_id": "S1", "sex": "male", "role": "proband", "clinical_status": "affected"},
            {"sample_uuid": "uuid-S2", "sample_id": "S2", "sex": "female", "role": "mother", "clinical_status": "unknown"},
        ],
        sample_uuid_to_name={"uuid-S1": "S1", "uuid-S2": "S2"},
        sample_name_to_uuid={"S1": "uuid-S1", "S2": "uuid-S2"},
        affected_sample_names=["S1"],
        assembly_id="assembly-1",
        assembly_name="GRCh38",
    )
    endings = {"snv": snv_ending, "haplotypes": "registered", "pipeline_info": "registered"}
    seen: dict[str, tuple] = {}

    async def register(session, *, import_mark=None, **_kwargs):
        await family_package_marks._mark_family_import_unfinished(session, family_uuid="uuid-1", mark=import_mark)
        return context, False

    @asynccontextmanager
    async def hold(_family_uuid, **_kwargs):
        yield

    async def import_dataset(_session, *, summary, scope=None, **_kwargs):
        entry = next(iter(row.unfinished.values()))
        seen[summary.dataset_type] = (scope, set(entry["finished_datasets"]))
        return summary.model_copy(update={"status": endings[summary.dataset_type], "message": "e"})

    async def nothing(*_args, **_kwargs):
        return None

    async def no_warnings(*_args, **_kwargs):
        return []

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register)
    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold)
    patch_import_modules(monkeypatch, "hold_family_import", no_family_import_hold)
    patch_import_modules(monkeypatch, "copy_variants_to_linked_projects", no_variant_copy)
    patch_import_modules(monkeypatch, "_existing_package_entity_warnings", no_warnings)
    patch_import_modules(monkeypatch, "_import_dataset", import_dataset)
    # The analysis's earlier records are cleared through SQL this row does not model
    # (integration/test_analysis_import_records_cleared.py).
    patch_import_modules(monkeypatch, "clear_analysis_import_records", nothing)
    patch_import_modules(monkeypatch, "record_interrupted_overwrites", nothing)
    monkeypatch.setattr(variant_ranking_cache, "clear_family_ranking_cache", nothing)
    monkeypatch.setattr(sv_gene_index_service, "clear_family_sv_gene_index", nothing)

    result = await fpi.execute_family_package_import(
        row,
        folder_path=root,
        manifest_text=manifest_text,
        project_id=None,
        dry_run=False,
        user=SimpleNamespace(id="admin"),
        conflict_mode="update",
        job_id="job-1",
    )
    assert result.completed, result.error
    # What it registered carrying nothing, and the direct calls it imported, with warnings
    # or not, leave the flag; coverage stays, as do direct calls it could only register, which
    # may lack data.
    assert row.flag["failed_datasets"] == (["coverage", "snv"] if snv_still_flagged else ["coverage"])

    # The import records the datasets that carry nothing as such, and hands each importer
    # its scope; one that ended with warnings counts as finished in its entry.
    assert {name: scope for name, (scope, _finished) in seen.items()} == {
        "snv": _CLAIR3,
        "haplotypes": _EMPTY_PER_SAMPLE,
        "pipeline_info": _EMPTY,
    }
    order = list(seen)
    assert seen[order[-1]][1] == set(order[:-1])
    left = {"coverage": [{"scope": _one("S1"), "job_id": "job-0"}]}
    if snv_still_flagged:
        left["snv"] = [{"scope": _CLAIR3, "job_id": "job-0"}]
    assert _scope_jobs(row.flag) == left
    # The family holds the direct calls it brought, and nothing of what carried nothing.
    assert row.imported == (None if snv_still_flagged else {"snv": [_CLAIR3]})


# --- each mark records the analysis it is of ------------------------------------------------
# A family may hold several analyses (short-read and then long-read WGS of the same DNA), which
# share dataset types: both packages carry `snv`, `qc`, `alignments`. Each import mark records
# the analysis of the import that left it (`analysis_type`: its package's record), an upload's
# none, so that each analysis's sign-out is gated by its own marks; and only an import of the
# same analysis, or an upload, completes a mark of an analysis.

_QC = {"source": None, "samples": ["S1"]}


def _failed(flag, *, at, job_id, analysis_type, failed, imported=()):
    return family_package_flags.merged_import_failure(
        flag,
        at=at,
        job_id=job_id,
        analysis_type=analysis_type,
        failed=list(failed),
        imported=list(imported),
        scopes=failed,
        imported_scopes={},
    )


def test_each_failure_records_its_analysis_and_two_analyses_of_one_scope_stay_two() -> None:
    flag = _failed(
        None,
        at="2026-11-20T08:00:00+00:00",
        job_id="job-sr",
        analysis_type="short_read_wgs",
        failed={"qc": _QC},
        imported=["snv"],
    )
    flag = _failed(
        flag, at="2026-11-20T09:00:00+00:00", job_id="job-lr", analysis_type="long_read_wgs", failed={"qc": _QC}
    )
    # The same dataset and scope, failed in each analysis's import: two failures, each with
    # its analysis, its time and what its import did import.
    assert flag["failed_scopes"]["qc"] == [
        {
            "scope": _QC,
            "job_id": "job-sr",
            "analysis_type": "short_read_wgs",
            "at": "2026-11-20T08:00:00+00:00",
            "imported_datasets": ["snv"],
        },
        {
            "scope": _QC,
            "job_id": "job-lr",
            "analysis_type": "long_read_wgs",
            "at": "2026-11-20T09:00:00+00:00",
            "imported_datasets": [],
        },
    ]
    assert flag["failed_analysis_types"] == {"qc": ["long_read_wgs", "short_read_wgs"]}
    # The same analysis failing it again is one failure, with its latest job.
    again = _failed(
        flag, at="2026-11-20T10:00:00+00:00", job_id="job-lr2", analysis_type="long_read_wgs", failed={"qc": _QC}
    )
    assert [(item["job_id"], item["analysis_type"]) for item in again["failed_scopes"]["qc"]] == [
        ("job-sr", "short_read_wgs"),
        ("job-lr2", "long_read_wgs"),
    ]
    # An upload's failure records none, listed first.
    upload = _failed(again, at="2026-11-20T11:00:00+00:00", job_id=None, analysis_type=None, failed={"qc": _QC})
    assert upload["failed_analysis_types"] == {"qc": [None, "long_read_wgs", "short_read_wgs"]}
    assert family_package_flags.read_import_flag(upload) == upload


def test_only_an_import_of_the_same_analysis_or_an_upload_completes_a_failure_of_an_analysis() -> None:
    clair3 = {"source": "clair3", "samples": None}
    flag = _failed(
        None,
        at="2026-11-20T08:00:00+00:00",
        job_id="job-sr",
        analysis_type="short_read_wgs",
        failed={"qc": _QC, "snv": clair3},
    )
    # The long-read import of qc for the same sample brings its own QC, not the short-read's.
    other = family_package_flags.failures_left_after(flag, {"qc": _QC, "snv": clair3}, analysis_type="long_read_wgs")
    assert not other.changed and other.failed == {"qc": "job-sr", "snv": "job-sr"}
    # The short-read import brings them again.
    own = family_package_flags.failures_left_after(flag, {"qc": _QC}, analysis_type="short_read_wgs")
    assert own.changed and own.failed == {"snv": "job-sr"}
    # An upload brings data stored by source alone, whichever analysis's.
    upload = family_package_flags.failures_left_after(flag, {"snv": clair3}, analysis_type=None)
    assert upload.changed and upload.failed == {"qc": "job-sr"}
    # A failure of no analysis (an upload's) is completed by any import that brings its scope.
    by_upload = _failed(None, at="2026-11-20T08:00:00+00:00", job_id=None, analysis_type=None, failed={"snv": clair3})
    assert family_package_flags.failures_left_after(by_upload, {"snv": clair3}, analysis_type="long_read_wgs").flag is None
    # An import's later failure strikes only what it can complete.
    merged = _failed(
        flag,
        at="2026-11-20T09:00:00+00:00",
        job_id="job-lr",
        analysis_type="long_read_wgs",
        failed={"pipeline_info": {"source": None, "samples": None}},
    )
    assert merged["failed_jobs"] == {"pipeline_info": "job-lr", "qc": "job-sr", "snv": "job-sr"}


@pytest.mark.asyncio
async def test_another_analysis_s_overwrite_leaves_an_analysis_s_stopped_import_and_its_failure() -> None:
    stopped = _entry("job-sr", ["qc"], scopes={"qc": _QC}, analysis_type="short_read_wgs")
    flag = _failed(
        None, at="2026-11-20T08:00:00+00:00", job_id="job-sr0", analysis_type="short_read_wgs", failed={"qc": _QC}
    )
    row = _FamilyRow(flag=flag, unfinished={"job-sr": stopped})

    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="long_read_wgs", rewritten={"qc": _QC}, imported={"qc": _QC}
    )
    assert set(left.unfinished) == {"job-sr"} and left.failures.failed == {"qc": "job-sr0"}
    assert row.flag == flag

    left = await registration._clear_family_import_incomplete(
        row, _ctx(), analysis_type="short_read_wgs", rewritten={"qc": _QC}, imported={"qc": _QC}
    )
    assert left.unfinished == {} and left.failures.failed == {}
    assert row.flag is None and row.unfinished is None


@pytest.mark.asyncio
async def test_a_stopped_import_that_had_finished_everything_goes_with_any_completed_import() -> None:
    done = _entry("job-sr", ["qc"], finished=["qc"], scopes={"qc": _QC}, analysis_type="short_read_wgs")
    row = _FamilyRow(unfinished={"job-sr": done})
    left = await registration._clear_family_import_incomplete(row, _ctx(), analysis_type="long_read_wgs")
    assert left.unfinished == {}


@pytest.mark.asyncio
async def test_each_writer_records_the_analysis_of_its_mark() -> None:
    # An import's failure records its package's analysis, and its entry goes with it.
    row = _FamilyRow(
        unfinished={"job-lr": _entry("job-lr", ["qc"], scopes={"qc": _QC}, analysis_type="long_read_wgs")}
    )
    await registration._flag_family_import_incomplete(
        row,
        _ctx(),
        analysis_type="long_read_wgs",
        failed_datasets=["qc"],
        imported_datasets=[],
        job_id="job-lr",
        import_key="job-lr",
        scopes={"qc": _QC},
    )
    assert row.flag["failed_analysis_types"] == {"qc": ["long_read_wgs"]}
    assert row.unfinished is None
    # A restore's whole-family entry is the import's, its analysis kept; the gate holds every
    # analysis's sign-out with it all the same.
    mark = family_package_flags.ImportMark.begin(job_id="job-lr", datasets=["qc"], analysis_type="long_read_wgs")
    entry = family_package_flags.whole_family_entry(mark, imported=None, unfinished={})
    assert entry["analysis_type"] == "long_read_wgs" and family_package_flags.is_whole_family_entry(entry)
    # An upload's and a deletion's mark record none.
    for prefix in (family_package_marks.UPLOAD_MARK_PREFIX, family_package_marks.DELETION_MARK_PREFIX):
        written = family_package_marks.FamilyWriteMark.begin(prefix, [("snv", {"source": "clair3", "samples": None})]).entry()
        assert written["analysis_type"] is None
        assert family_package_flags.read_unfinished_entries({"k": written}) == {"k": written}
    # An upload's failure records none.
    row = _FamilyRow()
    await family_package_marks.record_family_upload_failure(
        row, family_uuid="uuid-1", dataset="snv", scope={"source": "clair3", "samples": None}
    )
    assert row.flag["failed_analysis_types"] == {"snv": [None]}
    assert row.flag["failed_scopes"]["snv"][0]["analysis_type"] is None
