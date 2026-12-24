"""A worker keeps the sign-out check's record between views (``signout_check._KEPT_CHECKS``),
and never reports "unchanged" once an input of the record changed.

The record a sign-out would freeze now is built once and its sections' fingerprints kept under
the versions of every input it reads (``_input_versions``), read again at every check before
anything they version. These tests stand in for the readers of each version and for the build,
and check that:

- a check whose inputs are unchanged is answered from the kept record, without a build;
- each input changed after a kept answer (its version moves) makes the check build the record
  again and report what changed: the family's rows, the reference data, its small variants, SVs
  and interval rows, the Paraphase catalogue, the projects the caller sees and, for a monogenic
  NIPT record only, the other families' calls and members and the artifact list;
- the package folders are read at every check, never kept;
- a write that lands while the record is built, before or after the build read its rows, is
  never kept as "unchanged": the check that saw it, or the next one, builds again;
- a version that cannot be read keeps nothing;
- a build one of whose reads failed (a section frozen as unavailable, a Sample QC note of a
  failed read) keeps nothing;
- a carrier screen's record is never kept;
- a record that reports an SV beside another variant is never kept;
- a worker keeps at most ``MAX_KEPT_CHECKS`` records of a fingerprint per section;
- the sign-out and the signed record never read a kept record.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.schemas.signed_record import ReportSnapshotBody, SnapshotPackageSourceChange
from backend.app.services import signout_check as check
from backend.tests._signout_check_fakes import LatestSignout
from backend.tests._signed_record_fixture import (
    built,
    complete_body,
    couple_section,
    package_source_change,
    quiet_body,
    reported_variant,
)

_FAMILY_UUID = "00000000-0000-4000-8000-000000000001"
_NIPT_ONLY = ("cohort", "artifacts", "settled")


@dataclass
class _World:
    """What the check reads, as each test changes it: each input's version, the record a
    sign-out would freeze now (``body``), the package folders' changes, whether the family is a
    monogenic NIPT family and the projects the caller sees."""

    versions: dict[str, int] = field(
        default_factory=lambda: {
            name: 1
            for name in ("record", "reference", "small", "structural", "interval", "paraphase", *_NIPT_ONLY)
        }
    )
    body: dict[str, Any] = field(default_factory=quiet_body)
    folders: list[dict[str, Any]] = field(default_factory=list)
    nipt: bool = False
    projects: tuple[str, ...] = ("project-1",)
    builds: int = 0
    folder_reads: int = 0
    read: list[str] = field(default_factory=list)
    unreadable: str | None = None
    # A write that lands while the record is built: before or after the build reads its rows.
    lands_before_rows: Callable[[], None] | None = None
    lands_after_rows: Callable[[], None] | None = None

    def version(self, name: str) -> int:
        self.read.append(name)
        if name == self.unreadable:
            raise ConnectionError("ClickHouse is not reachable")
        return self.versions[name]


@contextlib.asynccontextmanager
async def _own_session():
    yield object()


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> _World:
    world = _World()

    def reads(name: str) -> Callable[..., Any]:
        async def read(*_args: Any) -> int:
            return world.version(name)

        return read

    for reader, name in (
        ("family_record_revision", "record"),
        ("reference_revision", "reference"),
        ("cohort_membership_revision", "cohort"),
        ("nipt_artifact_list_version", "artifacts"),
        ("get_family_small_variant_data_version", "small"),
        ("get_family_structural_variant_data_version", "structural"),
        ("get_family_interval_data_version", "interval"),
        ("get_assembly_small_variant_live_version", "settled"),
    ):
        monkeypatch.setattr(check, reader, reads(name))
    monkeypatch.setattr(
        check, "paraphase_catalogue_identity", lambda: SimpleNamespace(digest=str(world.version("paraphase")))
    )
    monkeypatch.setattr(check, "get_postgres_sessionmaker", lambda: _own_session)

    async def context(session: Any, *, family_identifier: str, user: Any, project_id: str | None = None) -> Any:
        return SimpleNamespace(
            family_uuid=_FAMILY_UUID, family_id=family_identifier, assembly_name="GRCh38", project_ids=list(world.projects)
        )

    async def no_analyses(session: Any, family_uuid: str) -> list[str]:
        return []

    async def is_nipt(session: Any, context: Any) -> bool:
        return world.nipt

    async def scope(session: Any, family_uuid: str, analysis: str | None) -> None:
        return None

    async def folders(session: Any, family_uuid: str, scope: Any) -> list[SnapshotPackageSourceChange]:
        world.folder_reads += 1
        return [SnapshotPackageSourceChange.model_validate(change) for change in world.folders]

    async def build(
        session: Any,
        *,
        family_id: str,
        user: Any,
        project_id: str | None,
        analysis_type: str | None,
        include_package_source_changes: bool = True,
    ) -> Any:
        assert include_package_source_changes is False
        world.builds += 1
        if world.lands_before_rows is not None:
            world.lands_before_rows()
            world.lands_before_rows = None
        record = built(ReportSnapshotBody, copy.deepcopy(world.body))
        await asyncio.sleep(0)
        if world.lands_after_rows is not None:
            world.lands_after_rows()
            world.lands_after_rows = None
        return record

    monkeypatch.setattr(check, "build_family_metadata_context", context)
    monkeypatch.setattr(check, "family_signout_analyses", no_analyses)
    monkeypatch.setattr(check, "is_nipt_family", is_nipt)
    monkeypatch.setattr(check, "family_signout_scope", scope)
    monkeypatch.setattr(check, "package_source_changes_of", folders)
    monkeypatch.setattr(check, "build_report_snapshot", build)
    return world


def _check(signed: dict[str, Any] | None, family_id: str = "FAM1", user: Any = None) -> dict[str, Any]:
    return asyncio.run(
        check.compare_report_with_latest_signout(LatestSignout(signed), family_id=family_id, user=user)
    )


def _reports_a_variant(world: _World) -> None:
    """A change of the record a sign-out would freeze: a variant now tagged for the report."""
    world.body["reported_variants"] = [reported_variant()]


def test_a_check_whose_inputs_are_unchanged_is_answered_from_the_kept_record(world: _World) -> None:
    signed = quiet_body()
    first, again = _check(signed), _check(signed)

    assert first["matches"] is True and again["matches"] is True
    assert world.builds == 1
    # Without a version that moved, a change is not seen: the versions are what the keeping rests on.
    _reports_a_variant(world)
    assert _check(signed)["matches"] is True and world.builds == 1


def test_a_degraded_build_with_unavailable_section_is_never_cached(world: _World) -> None:
    from backend.app.schemas.signed_record import Unavailable

    signed = quiet_body()
    world.body["variant_descriptions"] = Unavailable(
        unavailable="Variant descriptions could not be captured."
    ).model_dump()
    first = _check(signed)
    assert first["matches"] is False
    assert "variant_descriptions" in first["changed_sections"]
    assert world.builds == 1

    # Once the transient error clears, the next check rebuilds instead of serving the cached gap.
    world.body = quiet_body()
    recovered = _check(signed)
    assert recovered["matches"] is True
    assert world.builds == 2


def test_a_carrier_screens_record_is_built_at_every_check(world: _World) -> None:
    """The class another family's review gives an SV may count for the couple, and moves no version."""
    world.body["carrier_couple"] = couple_section()
    signed = copy.deepcopy(world.body)
    assert _check(signed)["matches"] is True

    world.body["carrier_couple"] = couple_section(at_risk=[])
    after = _check(signed)
    assert world.builds == 2 and after["changed_sections"] == ["carrier_couple"]


def test_how_many_other_families_have_a_couples_sv_is_no_change(world: _World) -> None:
    world.body["carrier_couple"] = couple_section()
    signed = copy.deepcopy(world.body)
    world.body["carrier_couple"]["at_risk"][0]["partners"][1]["findings"][1]["other_families"] = 4
    assert _check(signed)["matches"] is True

def test_a_record_with_a_reported_sv_beside_another_variant_is_built_at_every_check(world: _World) -> None:
    """Whether the two are each other's second hit also rests on how many other families have each, which moves no
    version: each check reads it again."""
    world.body["second_hits"] = complete_body()["second_hits"]
    signed = copy.deepcopy(world.body)
    assert _check(signed)["matches"] is True

    world.body["second_hits"]["pairs"] = []
    after = _check(signed)
    assert world.builds == 2 and after["changed_sections"] == ["second_hits"]


@pytest.mark.parametrize("note", sorted(check.READ_FAILURE_NOTES))
def test_a_build_whose_sample_qc_read_failed_is_never_kept(world: _World, note: str) -> None:
    """A Sample QC read that failed is frozen as a note of the report, which no version moves:
    the next check builds the record again, and reads what the failed read could not."""
    signed = quiet_body()
    world.body["sample_qc"] = {**world.body["sample_qc"], "notes": [note]}
    first = _check(signed)
    assert first["matches"] is False and "sample_qc" in first["changed_sections"]
    assert world.builds == 1

    world.body = quiet_body()
    assert _check(signed)["matches"] is True
    assert world.builds == 2


@pytest.mark.parametrize("name", ["record", "reference", "small", "structural", "interval", "paraphase"])
def test_a_change_of_any_input_after_a_kept_answer_is_built_again_and_reported(world: _World, name: str) -> None:
    signed = quiet_body()
    _check(signed), _check(signed)

    world.versions[name] += 1
    _reports_a_variant(world)
    after = _check(signed)

    assert world.builds == 2
    assert after["matches"] is False and after["changed_sections"] == ["reported_variants"]


@pytest.mark.parametrize("name", _NIPT_ONLY)
def test_a_monogenic_nipt_record_is_built_again_when_the_other_families_or_the_artifact_list_change(
    world: _World, name: str
) -> None:
    world.nipt = True
    signed = quiet_body()
    _check(signed), _check(signed)

    world.versions[name] += 1
    _reports_a_variant(world)
    after = _check(signed)

    assert world.builds == 2 and after["changed_sections"] == ["reported_variants"]


@pytest.mark.parametrize("name", _NIPT_ONLY)
def test_another_familys_calls_or_the_artifact_list_leave_a_record_of_no_nipt_kept(world: _World, name: str) -> None:
    signed = quiet_body()
    _check(signed)

    world.versions[name] += 1
    again = _check(signed)

    assert world.builds == 1 and again["matches"] is True
    assert not set(world.read) & set(_NIPT_ONLY)


def test_the_projects_the_caller_sees_name_a_record_of_their_own(world: _World) -> None:
    signed = quiet_body()
    _check(signed)

    world.projects = ("project-1", "project-2")
    _reports_a_variant(world)
    other = _check(signed)
    world.projects = ("project-1",)
    first_again = _check(signed)

    assert world.builds == 2
    assert other["changed_sections"] == ["reported_variants"]
    # The first caller's record, kept beside the other's: nothing it reads changed.
    assert first_again["matches"] is True


def test_the_package_folders_are_read_at_every_check_and_never_kept(world: _World) -> None:
    signed = quiet_body()
    _check(signed), _check(signed)

    world.folders = [package_source_change()]
    after = _check(signed)

    assert world.builds == 1 and world.folder_reads == 3
    assert after["changed_sections"] == ["package_source_changes"]


def test_a_write_landing_while_the_record_is_built_after_its_rows_were_read_is_not_kept(world: _World) -> None:
    """The build read the record before the write: what it answers is not kept, as its versions
    moved, and the next check builds again and reports the write."""
    signed = quiet_body()

    def write() -> None:
        world.versions["record"] += 1
        _reports_a_variant(world)

    world.lands_after_rows = write
    during = _check(signed)
    after = _check(signed)

    assert during["matches"] is True
    assert world.builds == 2 and after["changed_sections"] == ["reported_variants"]


def test_a_write_landing_after_the_versions_were_read_and_before_the_rows_is_not_kept(world: _World) -> None:
    """The build read the write, the versions read before it did not: the check reports it, and
    keeps nothing under the versions it read before."""
    signed = quiet_body()

    def write() -> None:
        world.versions["small"] += 1
        _reports_a_variant(world)

    world.lands_before_rows = write
    during = _check(signed)
    after = _check(signed)

    assert during["changed_sections"] == ["reported_variants"]
    assert world.builds == 2 and after["changed_sections"] == ["reported_variants"]
    third = _check(signed)
    assert world.builds == 2 and third["changed_sections"] == ["reported_variants"]


def test_a_version_that_cannot_be_read_keeps_nothing(world: _World) -> None:
    world.unreadable = "interval"
    signed = quiet_body()
    first, again = _check(signed), _check(signed)

    assert first["matches"] is True and again["matches"] is True
    assert world.builds == 2


def test_a_family_with_no_sign_out_is_not_built(world: _World) -> None:
    out = _check(None)

    assert out["version"] is None and out["matches"] is None
    assert world.builds == 0 and world.read == []


def test_a_worker_keeps_at_most_max_kept_checks_records_of_a_fingerprint_per_section(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def per_family(session: Any, *, family_identifier: str, user: Any, project_id: str | None = None) -> Any:
        return SimpleNamespace(
            family_uuid=family_identifier, family_id=family_identifier, assembly_name="GRCh38", project_ids=["project-1"]
        )

    monkeypatch.setattr(check, "build_family_metadata_context", per_family)
    signed = quiet_body()
    for number in range(check.MAX_KEPT_CHECKS + 1):
        _check(signed, family_id=f"FAM{number}")

    kept = check._KEPT_CHECKS._entries
    assert len(kept) == check.MAX_KEPT_CHECKS
    prints = next(iter(kept.values())).task.result()
    assert set(prints.sections) == set(check.REPORT_CONTENT_SECTIONS) - {check.PACKAGE_SOURCE_SECTION}
    assert all(value is None or len(value) == 64 for value in prints.sections.values())
    # A record without the PGT embryo calls keeps no indication's fingerprint.
    assert prints.indications == {}
    # The first family's record was let go: its next check builds it again.
    builds = world.builds
    _check(signed, family_id="FAM0")
    assert world.builds == builds + 1


def test_only_the_check_reads_a_kept_record() -> None:
    """The sign-out and the signed record it freezes are built whole each time: no module but the
    check's own router imports the module that keeps it."""
    app = Path(check.__file__).resolve().parents[1]
    imports_it = re.compile(r"^\s*from\s+\S*signout_check\s+import|^\s*import\s+\S*signout_check", re.MULTILINE)
    importers = sorted(
        str(path.relative_to(app)) for path in app.rglob("*.py") if imports_it.search(path.read_text(encoding="utf-8"))
    )
    assert importers == ["routers/families_reports.py"]
