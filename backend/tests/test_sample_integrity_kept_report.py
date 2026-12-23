"""A worker process keeps a family's Sample QC report between requests (``_KEPT_REPORTS``).

The report reads about 110,000 genotype sites of the family's callset. A kept report is served
only to a request whose every input equals those it was computed from: this changes each input
in turn, after a report was kept, and shows that the next request reads the genotypes again and
answers exactly what a worker that kept nothing answers. A report one of whose reads failed
holds a fixed sentence and is never kept; nor is one computed while the family's data version
moved.
"""

from __future__ import annotations

import asyncio
import copy
import types
from collections.abc import Callable
from typing import Any

import pytest

from backend.app.services import sample_integrity_service
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.nipt_analysis import PaternalTransmissionEvidence
from backend.app.services.signout_scope import WHOLE_FAMILY, SignoutScope
from backend.tests.test_sample_integrity_service import (
    _Session,
    _autosomal_rows,
    _context,
    _frozen,
    _no_common_sites,
    _x_rows,
)


def _nipt_result(*, het_not_transmitted: int = 55) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        category_counts={1: 0, 2: 30, 3: 16, 4: 14, 7: 40, 8: 2},
        paternal_transmission=PaternalTransmissionEvidence(
            hom_alt_transmitted=40,
            hom_alt_not_transmitted=1,
            het_transmitted=60,
            het_not_transmitted=het_not_transmitted,
        ),
        fetal_sex=types.SimpleNamespace(inferred="female", x_transmitted=12, x_not_transmitted=0, informative_sites=12),
    )


class _World:
    """The family's state in Postgres and ClickHouse as the stubbed reads give it, and the
    genotype reads made."""

    def __init__(self, *, nipt: bool = False) -> None:
        self.context = _context()
        self.metadata: dict[str, Any] = {"analyses": ["monogenic_nipt"]} if nipt else {}
        self.version = "v1"
        self.nipt_result: types.SimpleNamespace | None = _nipt_result() if nipt else None
        self.failing = False
        self.reads = 0
        # Run on a genotype read (a write of the family's variants landing meanwhile).
        self.on_read: Callable[[], None] = lambda: None


@pytest.fixture
def world(monkeypatch) -> _World:
    state = _World()
    _stub(monkeypatch, state)
    return state


@pytest.fixture
def nipt_world(monkeypatch) -> _World:
    state = _World(nipt=True)
    _stub(monkeypatch, state)
    return state


def _stub(monkeypatch, state: _World) -> None:
    import backend.app.services.nipt_service as nipt_service

    async def _context_read(session, *, family_identifier, user, project_id=None, analysis=None):
        # Read again for each request, as from Postgres: never the object of an earlier one.
        return copy.deepcopy(state.context)

    async def _family_read(session, family_id, user):
        return types.SimpleNamespace(metadata=copy.deepcopy(state.metadata))

    async def _version(assembly_name, family_uuid):
        return state.version

    async def _sources(context):
        state.reads += 1
        if state.failing:
            raise RuntimeError("SELECT ... [parameters: ('SYNTHETIC',)]")
        return ["clair3", "gatk"]

    async def _sample(context, *, scope, limit, source):
        state.reads += 1
        state.on_read()
        return _x_rows(600) if scope == "chrX" else _autosomal_rows(2_400, seed=11, swap_child=False)

    async def _nipt(session, *, family_id, user, project_id=None, **kwargs):
        if state.nipt_result is None:
            raise RuntimeError("the NIPT analysis failed")
        return state.nipt_result

    monkeypatch.setattr(sample_integrity_service, "build_family_metadata_context", _context_read)
    monkeypatch.setattr(sample_integrity_service, "get_family_record", _family_read)
    monkeypatch.setattr(sample_integrity_service, "get_family_small_variant_data_version", _version)
    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", _sources)
    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _sample)
    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _no_common_sites)
    monkeypatch.setattr(
        sample_integrity_service,
        "resolve_nipt_trio",
        lambda family, analysis: types.SimpleNamespace(father_sample_id="FATHER", cfdna_sample_id="MOTHER"),
    )
    monkeypatch.setattr(nipt_service, "run_family_nipt_analysis", _nipt)
    sample_integrity_service._KEPT_REPORTS.clear()


def _qc(**kwargs):
    return asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None, **kwargs  # type: ignore[arg-type]
        )
    )


def _fresh(**kwargs) -> str:
    """The report a worker that kept nothing answers, as sign-out freezes it."""
    sample_integrity_service._KEPT_REPORTS.clear()
    return _frozen(_qc(**kwargs))


def test_a_report_read_again_is_the_kept_one_and_equal_to_a_fresh_one(world) -> None:
    first = _qc()
    assert world.reads > 0 and first.overall_status == "pass"
    reads = world.reads
    again = _qc()
    assert world.reads == reads
    assert _frozen(again) == _frozen(first) == _fresh()
    # The copy served is the caller's own: changing it changes no later answer.
    again.notes.append("changed by the caller")
    again.sex_checks[0].status = "fail"
    assert _frozen(_qc()) == _frozen(first)


def _set_sex(state: _World) -> None:
    state.context.sample_rows[2]["sex"] = "female"


def _set_role(state: _World) -> None:
    state.context.sample_rows[2]["role"] = "sibling"


def _drop_father(state: _World) -> None:
    # A new pedigree structure version: the child's father edge removed.
    state.context.relationship_rows = state.context.relationship_rows[1:]


def _link_same_individual(state: _World) -> None:
    state.context.relationship_rows.append(
        {"relationship_type": "same_individual", "sample_id_a": "MOTHER", "sample_id_b": "CHILD"}
    )


def _record_read_sex(state: _World) -> None:
    state.context.sample_rows[2]["sample_metadata"] = {
        "sequencing_qc": {
            "unspecified": {
                "sex_check": {"method": "ngs-bits SampleGender", "inferred_sex": "female", "ratio_chry_chrx": 0.0}
            }
        }
    }


def _mark_plasma(state: _World) -> None:
    state.context.sample_rows[1]["sample_metadata"] = {"assays": ["nipt_cfdna"]}


def _leave_out_child(state: _World) -> None:
    state.context.scope = AnalysisScope(analysis="short_read_wgs", left_out_members=frozenset({"CHILD"}))


def _move_projects(state: _World) -> None:
    state.context.project_ids = ["project-2"]


def _change_analyses(state: _World) -> None:
    state.metadata = {"analyses": ["pgt"]}


def _write_variants(state: _World) -> None:
    state.version = "v2"


_CHANGES = [
    _write_variants,
    _set_sex,
    _set_role,
    _drop_father,
    _link_same_individual,
    _record_read_sex,
    _mark_plasma,
    _leave_out_child,
    _move_projects,
    _change_analyses,
]


@pytest.mark.parametrize("change", _CHANGES)
def test_a_report_kept_before_a_change_is_never_served_after_it(world, change) -> None:
    _qc()
    _qc()
    before = world.reads
    change(world)
    report = _qc()
    assert world.reads > before
    assert _frozen(report) == _fresh()


def test_a_sign_out_of_another_scope_reads_its_own_callset(world) -> None:
    whole = _qc()
    assert whole.genotype_source == "clair3"
    before = world.reads
    scope = SignoutScope(
        analysis="short_read_wgs",
        own={"small_variants": frozenset({"gatk"})},
        others={"small_variants": frozenset({"clair3"})},
        held=frozenset({"long_read_wgs", "short_read_wgs"}),
    )
    signed = _qc(signout_scope=scope)
    assert world.reads > before and signed.genotype_source == "gatk"
    assert _frozen(signed) == _fresh(signout_scope=scope)
    assert _frozen(_qc(signout_scope=WHOLE_FAMILY)) == _fresh()


def test_changed_nipt_checks_are_answered_with_a_fresh_report(nipt_world) -> None:
    first = _qc()
    assert first.paternity_check is not None and first.paternity_check.status == "pass"
    before = nipt_world.reads
    _qc()
    assert nipt_world.reads == before
    # The NIPT analysis, kept by nipt_service on its own inputs (its thresholds among them), now
    # counts otherwise: the cfDNA checks differ, and the parents' sex is read again.
    nipt_world.nipt_result = _nipt_result(het_not_transmitted=5)
    changed = _qc()
    assert nipt_world.reads > before
    assert _frozen(changed) != _frozen(first) and _frozen(changed) == _fresh()
    # The NIPT analysis could not run: its fixed note, as fresh.
    nipt_world.nipt_result = None
    failed = _qc()
    assert failed.notes[0] == "NIPT cfDNA analysis could not run."
    assert _frozen(failed) == _fresh()


def test_a_report_whose_genotypes_could_not_be_loaded_is_never_kept(world) -> None:
    world.failing = True
    failed = _qc()
    assert failed.notes[0] == "Genotypes could not be loaded." and failed.overall_status != "pass"
    assert _frozen(failed) == _fresh()
    before = world.reads
    assert _frozen(_qc()) == _frozen(failed)
    assert world.reads > before  # read again: not kept
    world.failing = False
    recovered = _qc()
    assert recovered.notes == [] and recovered.overall_status == "pass"
    assert _frozen(recovered) == _fresh()


def test_a_report_whose_nipt_parents_could_not_be_sexed_is_never_kept(nipt_world) -> None:
    nipt_world.failing = True
    failed = _qc()
    assert failed.notes[0] == "The NIPT parents' sex could not be checked."
    assert _frozen(failed) == _fresh()
    before = nipt_world.reads
    _qc()
    assert nipt_world.reads > before
    nipt_world.failing = False
    recovered = _qc()
    assert "The NIPT parents' sex could not be checked." not in recovered.notes
    assert _frozen(recovered) == _fresh()


def test_a_report_computed_while_the_data_version_moved_is_not_kept(world) -> None:
    def _write_lands() -> None:
        world.version = "v2"
        world.on_read = lambda: None

    world.on_read = _write_lands
    _qc()
    before = world.reads
    _qc()
    assert world.reads > before  # the first was answered, not kept
    after = world.reads
    _qc()
    assert world.reads == after  # computed at v2 throughout: kept


def test_a_data_version_that_cannot_be_read_keeps_nothing(world, monkeypatch) -> None:
    async def _unreadable(assembly_name, family_uuid):
        raise RuntimeError("ClickHouse is not reachable")

    monkeypatch.setattr(sample_integrity_service, "get_family_small_variant_data_version", _unreadable)
    first = _qc()
    before = world.reads
    second = _qc()
    assert world.reads > before
    assert _frozen(first) == _frozen(second) == _fresh()
