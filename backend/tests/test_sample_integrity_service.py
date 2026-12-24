from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import functools
import itertools
import logging
import random
import types
from dataclasses import replace

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from sqlalchemy.exc import DBAPIError, ProgrammingError

from backend.app.schemas.pgt import PgtCopyNumberOut
from backend.app.schemas.signed_record_base import Unavailable
from backend.app.services import pgt_copy_number, sample_integrity_service
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.contamination_estimate import SampleSiteDepths
from backend.app.services.nipt_analysis import PaternalTransmissionEvidence
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.report_signout_service import _canonical_sample_qc
from backend.app.services.signout_scope import SignoutScope
from backend.tests._signed_record_fixture import json_of
from backend.tests._event_loop_probe import LoopProbe, longest_stall
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_genotypes

SAMPLES = ["FATHER", "MOTHER", "CHILD"]


@pytest.fixture(autouse=True)
def _nothing_kept(monkeypatch):
    """Each QC computed from its own reads: the data version reads as while a write runs (a
    value no other read gives), so no report is kept between them
    (``test_sample_integrity_kept_report.py`` tests the keeping)."""
    counter = itertools.count()

    async def _moving_version(assembly_name, family_uuid):
        return f"moving-{next(counter)}"

    monkeypatch.setattr(sample_integrity_service, "get_family_small_variant_data_version", _moving_version)
    sample_integrity_service._KEPT_REPORTS.clear()


def _context() -> FamilyMetadataContext:
    sample_rows = [
        {"sample_id": "FATHER", "role": "father", "sex": "male"},
        {"sample_id": "MOTHER", "role": "mother", "sex": "female"},
        {"sample_id": "CHILD", "role": "proband", "sex": "male"},
    ]
    relationship_rows = [
        {"relationship_type": "parent_child", "sample_id_a": "FATHER", "sample_id_b": "CHILD", "role_a": "father"},
        {"relationship_type": "parent_child", "sample_id_a": "MOTHER", "sample_id_b": "CHILD", "role_a": "mother"},
    ]
    return FamilyMetadataContext(
        family_uuid="fam-uuid",
        family_id="FAM1",
        project_ids=[],
        sample_rows=sample_rows,
        sample_uuid_to_name={f"uuid-{s}": s for s in SAMPLES},
        sample_name_to_uuid={s: f"uuid-{s}" for s in SAMPLES},
        affected_sample_names=["CHILD"],
        assembly_id="asm",
        assembly_name="GRCh38",
        relationship_rows=relationship_rows,
    )


def _phased(gt: tuple[int, int]) -> str:
    return f"{gt[0]}|{gt[1]}"


def _autosomal_rows(n: int, seed: int, swap_child: bool):
    rng = random.Random(seed)
    rows = []
    stranger = random.Random(seed + 777)
    for i in range(n):
        f = (int(rng.random() < 0.5), int(rng.random() < 0.5))
        m = (int(rng.random() < 0.5), int(rng.random() < 0.5))
        if swap_child:
            c = (int(stranger.random() < 0.5), int(stranger.random() < 0.5))
        else:
            c = (rng.choice(f), rng.choice(m))
        chrom = str(i % 22 + 1)
        rows.append((chrom, i, "A", "G", SAMPLES, [_phased(f), _phased(m), _phased(c)]))
    return rows


def _x_rows(n: int):
    rng = random.Random(3)
    rows = []
    for i in range(n):
        father = (1, 1) if i % 2 else (0, 0)  # male: hemizygous -> hom
        child = (0, 0) if i % 2 else (1, 1)  # male
        mother = (int(rng.random() < 0.5), int(rng.random() < 0.5))  # female: het
        rows.append(("X", i, "A", "G", SAMPLES, [_phased(father), _phased(mother), _phased(child)]))
    return rows


async def _no_common_sites(context, *, limit, source):
    return []


# The large gains and losses of the embryos of a family in which none was called.
NONE_CALLED = PgtCopyNumberOut(longer_than=pgt_copy_number.LONGER_THAN, embryos=[])


def _stub_reads(
    monkeypatch,
    *,
    context: FamilyMetadataContext,
    sources: list[str],
    sample,
    metadata: dict | None = None,
    copy_number: PgtCopyNumberOut | Unavailable = NONE_CALLED,
):
    """The QC's reads: the family's metadata context and record, its callsets, the genotype sample
    ``sample(scope, limit, source)`` of a callset, which holds no read depths, and its embryos'
    large gains and losses."""

    async def _fake_context(session, *, family_identifier, user, project_id=None, analysis=None):
        return context

    async def _fake_get_family(session, family_id, user):
        return types.SimpleNamespace(metadata=metadata or {})

    async def _fake_sources(context):
        return list(sources)

    async def _fake_sample(context, *, scope, limit, source):
        return sample(scope, limit, source)

    async def _fake_copy_number(session, context, embryos):
        return copy_number

    monkeypatch.setattr(pgt_copy_number, "embryo_copy_number", _fake_copy_number)
    monkeypatch.setattr(sample_integrity_service, "build_family_metadata_context", _fake_context)
    monkeypatch.setattr(sample_integrity_service, "get_family_record", _fake_get_family)
    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", _fake_sources)
    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _fake_sample)
    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _no_common_sites)


def _patch(monkeypatch, *, swap_child: bool, metadata: dict | None = None):
    def _sample(scope, limit, source):
        if scope == "chrX":
            return _x_rows(600)
        # A fixed seed: one taken from builtin hash() (randomized per process) made the
        # relatedness occasionally dip to "warn" in CI.
        return _autosomal_rows(2_400, seed=11, swap_child=swap_child)

    _stub_reads(monkeypatch, context=_context(), sources=["clair3"], sample=_sample, metadata=metadata)


def _patch_nipt_family(monkeypatch) -> None:
    """The trio as a monogenic NIPT family: FATHER, and MOTHER's plasma as the cfDNA sample
    (the mother member's maternal-plasma sample; there is no separate maternal germline
    sample). The NIPT analysis itself is left to each test."""
    _patch(monkeypatch, swap_child=False, metadata={"analyses": ["monogenic_nipt"]})
    monkeypatch.setattr(
        sample_integrity_service, "resolve_nipt_trio",
        lambda family, analysis: types.SimpleNamespace(father_sample_id="FATHER", cfdna_sample_id="MOTHER"),
    )


def _run_nipt_analysis_as(monkeypatch, analysis) -> None:
    """The family's NIPT analysis: ``analysis`` (its result), or a coroutine function that
    stands in for ``run_family_nipt_analysis``."""
    import backend.app.services.nipt_service as nipt_service

    if callable(analysis):
        monkeypatch.setattr(nipt_service, "run_family_nipt_analysis", analysis)
        return

    async def _analysis(session, *, family_id, user, project_id=None, **kwargs):
        return analysis

    monkeypatch.setattr(nipt_service, "run_family_nipt_analysis", _analysis)


# A value a failed query was given, which the error's text quotes.
_QUOTED_VALUE = "SYNTHETIC-VALUE-17"

# The sentence that closes the note naming the samples whose sex was not checked.
_NOT_A_PASS = "A check that could not run counts as a warning, not a pass."


def _frozen(report) -> str:
    """The Sample QC as sign-out freezes it into the signed report snapshot."""
    return str(json_of(_canonical_sample_qc(report)))


class _Session:
    """The request's Postgres session, as far as the QC uses it beside the stubbed reads: a
    savepoint for the NIPT step."""

    @contextlib.asynccontextmanager
    async def _savepoint(self):
        yield

    def begin_nested(self):
        return self._savepoint()


class _PostgresSession:
    """A session whose transaction a failed statement aborts, as Postgres's is: every later
    statement fails until the transaction is rolled back, whole or to a savepoint. A read of
    the NIPT artifact list fails (its table cannot be read)."""

    def __init__(self) -> None:
        self.aborted = False
        self.savepoints = 0
        self.rolled_back_to_savepoint = 0
        self.executed: list[str] = []

    async def execute(self, statement, params=None):
        sql = str(statement)
        if self.aborted:
            raise DBAPIError(sql, params, Exception("current transaction is aborted"))
        self.executed.append(sql)
        if "nipt_artifact_variants" in sql:
            self.aborted = True
            raise ProgrammingError(sql, params, Exception("permission denied for table"))
        return types.SimpleNamespace(all=lambda: [])

    @contextlib.asynccontextmanager
    async def _savepoint(self):
        self.savepoints += 1
        aborted = self.aborted
        try:
            yield
        except BaseException:
            # ROLLBACK TO SAVEPOINT: the transaction is as it was when the savepoint began.
            self.aborted = aborted
            self.rolled_back_to_savepoint += 1
            raise
        if self.aborted:  # RELEASE SAVEPOINT fails in an aborted transaction
            raise DBAPIError("RELEASE SAVEPOINT", None, Exception("current transaction is aborted"))

    def begin_nested(self):
        return self._savepoint()


def test_service_clean_trio_passes(monkeypatch) -> None:
    _patch(monkeypatch, swap_child=False)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert report.overall_status == "pass"
    assert {c.sample_id for c in report.sex_checks} == set(SAMPLES)
    assert all(c.status == "pass" for c in report.sex_checks)
    pc = [c for c in report.relatedness_checks if c.expected_relationship == "parent-child"]
    assert len(pc) == 2 and all(c.status == "pass" for c in pc)
    assert all(c.status == "pass" for c in report.mendelian_checks)
    # A trio with parent-child edges resolves to the WGS application on clair3.
    assert report.application == "wgs"
    assert report.genotype_source == "clair3"
    # Every site of the autosomal sample is loaded.
    assert report.autosomal_sites == 2_400


def test_a_sign_out_of_one_analysis_runs_its_qc_on_its_own_callset(monkeypatch) -> None:
    # Short-read then long-read WGS of the same trio: the short-read sign-out reads the
    # short-read callset, although the long-read one is preferred for the family's own QC.
    read: list[str] = []

    def _sample(scope, limit, source):
        read.append(source)
        return _x_rows(600) if scope == "chrX" else _autosomal_rows(2_400, seed=11, swap_child=False)

    _stub_reads(monkeypatch, context=_context(), sources=["clair3", "gatk"], sample=_sample)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(),
            family_id="FAM1",
            user=None,
            analysis="short_read_wgs",
            signout_scope=SignoutScope(
                analysis="short_read_wgs",
                own={"small_variants": frozenset({"gatk"})},
                others={"small_variants": frozenset({"clair3"})},
                held=frozenset({"long_read_wgs", "short_read_wgs"}),
            ),
        )
    )
    assert report.genotype_source == "gatk" and set(read) == {"gatk"}
    # The conventional NIPT of a family holding both NIPTs: its profile, which runs no check.
    _patch(monkeypatch, swap_child=False, metadata={"analyses": ["conventional_nipt", "monogenic_nipt"]})
    cnipt = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None, analysis="conventional_nipt"
        )
    )
    assert cnipt.application == "cnipt"
    assert (cnipt.sex_checks, cnipt.relatedness_checks, cnipt.mendelian_checks) == ([], [], [])


def test_service_swapped_child_fails(monkeypatch) -> None:
    _patch(monkeypatch, swap_child=True)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert report.overall_status == "fail"
    pc = [c for c in report.relatedness_checks if c.expected_relationship == "parent-child"]
    assert any(c.status == "fail" for c in pc)
    assert any(c.status == "fail" for c in report.mendelian_checks)


def _report():
    return asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )


def test_service_shows_the_contamination_estimate_beside_the_verdict_and_never_in_it(monkeypatch) -> None:
    # REQ-QC-011. A tenth of the mother's DNA someone else's: named, and the checks still pass.
    _patch(monkeypatch, swap_child=False)
    read = []

    async def _depths(context, *, limit, source):
        read.append((limit, source))
        return [SampleSiteDepths("MOTHER", "1/1", 5, 95, 0.5)] * 600

    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _depths)
    report = _report()

    assert read == [(sample_integrity_service.QC_CONTAMINATION_SITES, "clair3")]
    # The others have calls, but no site to estimate from: said, not left out.
    assert [(row.sample_id, row.estimate, row.sites) for row in report.contamination] == [
        ("CHILD", None, 0), ("FATHER", None, 0), ("MOTHER", pytest.approx(0.1), 600),
    ]
    assert (report.overall_status, report.notes) == ("pass", [])
    frozen = _canonical_sample_qc(report).contamination
    assert [(row.sample_id, row.estimate, row.message) for row in frozen] == [
        (row.sample_id, row.estimate, row.message) for row in report.contamination
    ]


def test_a_contamination_estimate_that_could_not_be_read_leaves_the_checks_standing(monkeypatch, caplog) -> None:
    caplog.set_level(logging.WARNING, logger=sample_integrity_service.logger.name)
    _patch(monkeypatch, swap_child=False)
    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _unreadable_value)
    report = _report()

    assert (report.contamination, report.notes) == ([], ["Contamination could not be estimated."])
    # No check reads the estimate: they all passed, and so does the report, whose note says what is missing.
    assert {c.status for c in [*report.sex_checks, *report.relatedness_checks, *report.mendelian_checks]} == {"pass"}
    assert report.overall_status == "pass"
    assert _warnings(caplog) == ["Contamination could not be estimated for family fam-uuid: DatabaseError"]
    assert _QUOTED_VALUE not in _frozen(report)
    # Read again at the next request, and by the sign-out check.
    assert report.notes[0] in sample_integrity_service.READ_FAILURE_NOTES


def test_contamination_is_estimated_from_direct_calls_alone_and_never_of_a_plasma_or_an_unsequenced_member(
    monkeypatch,
) -> None:
    async def _depths(context, *, limit, source):
        return [SampleSiteDepths(sample, "1/1", 3, 27, 0.5) for sample in SAMPLES] * 600

    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _depths)
    estimated = functools.partial(sample_integrity_service._contamination, _context(), SAMPLES)
    assert [row.sample_id for row in asyncio.run(estimated("clair3"))] == SAMPLES

    # Neither a NIPT's per-sample calls nor imputed genotypes are read for it.
    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _unreadable_value)
    assert [asyncio.run(estimated(source)) for source in ("nipt", "nipt_p1a2b3c4d", "glimpse2")] == [[], [], []]

    # The plasma is left out of the samples asked for: a mixture by its nature.
    _patch(monkeypatch, swap_child=False)
    monkeypatch.setattr(sample_integrity_service, "fetch_common_site_depths", _depths)
    build = sample_integrity_service.pedigree_spec
    monkeypatch.setattr(
        sample_integrity_service,
        "pedigree_spec",
        lambda context: replace(build(context), mixtures=frozenset({"MOTHER"})),
    )
    assert [row.sample_id for row in _report().contamination] == ["CHILD", "FATHER"]

    # Nor a member without a call in the callset.
    fetch = sample_integrity_service.fetch_genotype_site_sample

    async def _father_not_sequenced(*args, **kwargs):
        return [
            (*site, [s for s in ids if s != "FATHER"], [gt for s, gt in zip(ids, gts) if s != "FATHER"])
            for *site, ids, gts in await fetch(*args, **kwargs)
        ]

    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _father_not_sequenced)
    assert [row.sample_id for row in _report().contamination] == ["CHILD"]


def test_service_notes_a_failed_genotype_load_without_the_error_text(monkeypatch) -> None:
    # ClickHouse's text for a failed query can quote a value it was given. The note is
    # frozen into the signed report snapshot, so it says what did not load, not why.
    _patch(monkeypatch, swap_child=False)

    async def _unreadable_value(context, *, scope, limit, source):
        raise DatabaseError(
            f"Code: 6. DB::Exception: Cannot parse string '{_QUOTED_VALUE}' as UInt32. "
            "(CANNOT_PARSE_TEXT)"
        )

    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _unreadable_value)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert report.overall_status == "warn"
    assert report.notes[0] == "Genotypes could not be loaded."
    assert _QUOTED_VALUE not in _frozen(report)
    assert "DB::Exception" not in _frozen(report)


def test_service_nipt_runs_paternity_parent_sex_and_category_qc(monkeypatch) -> None:
    # A monogenic-NIPT family runs paternity (cat 7/8) + fetal sex + the category
    # distribution QC + germline parent sex (X zygosity, cfDNA excluded), but no
    # genotype relatedness/Mendelian checks. The cfDNA sample is the mother member's
    # maternal-plasma sample, so it sexes the mother.
    _patch_passing_nipt(monkeypatch, de_novo=1)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert report.application == "nipt"
    assert report.relatedness_checks == [] and report.mendelian_checks == []
    # The two germline parents are sexed from X zygosity; the cfDNA mixture is not.
    assert {c.sample_id for c in report.sex_checks} == {"FATHER", "MOTHER"}
    assert all(c.status == "pass" for c in report.sex_checks)
    assert report.paternity_check is not None
    assert report.paternity_check.father == "FATHER"
    assert report.paternity_check.status == "pass"
    # Fetal sex from paternal-X transmission rides along with the NIPT path.
    assert report.fetal_sex_check is not None and report.fetal_sex_check.inferred_sex == "female"
    # Category QC: ~50% maternal transmission (30/60), de-novo low.
    assert report.category_qc_check is not None
    assert report.category_qc_check.maternal_inherited == 30
    assert report.category_qc_check.maternal_informative == 60
    assert report.category_qc_check.status == "pass"
    assert report.overall_status == "pass"


def test_service_nipt_degrades_to_warning_when_analysis_fails(monkeypatch) -> None:
    # The cfDNA analysis raises -> the page degrades to a warning with a note instead
    # of 500-ing. The note is frozen into the signed report snapshot, so it is a fixed
    # sentence: the error's text quotes the failed statement and its parameters.
    _patch_nipt_family(monkeypatch)

    async def _boom(session, *, family_id, user, project_id=None, **kwargs):
        raise DBAPIError(
            "SELECT artifact_id FROM nipt_artifacts WHERE assay_key = $1",
            (_QUOTED_VALUE,),
            Exception("invalid input syntax"),
        )

    _run_nipt_analysis_as(monkeypatch, _boom)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert report.overall_status == "warn"
    assert report.notes == ["NIPT cfDNA analysis could not run."]
    assert _QUOTED_VALUE not in _frozen(report)
    assert "SELECT" not in _frozen(report)
    assert report.paternity_check is None


def test_service_nipt_database_error_is_rolled_back_to_its_savepoint(monkeypatch) -> None:
    # The NIPT analysis reads the assay's artifact list from Postgres. A database error
    # there aborted the request's transaction: the QC noted that the analysis could not
    # run, but every later statement failed, so a sign-out, which reads on in that
    # transaction, failed with it. The step runs in a savepoint: the error is
    # rolled back to it and reads like the step's other failures.
    from sqlalchemy import text

    from backend.app.services import nipt_artifact_pg
    from backend.app.services.signout_gate_messages import _unverifiable_swap_checks

    _patch_nipt_family(monkeypatch)

    async def _reads_the_artifact_list(session, *, family_id, user, project_id=None, **kwargs):
        await nipt_artifact_pg.load_nipt_artifacts(session, assembly_id="asm", assay_key="default")
        raise AssertionError("the artifact list was read")

    _run_nipt_analysis_as(monkeypatch, _reads_the_artifact_list)
    session = _PostgresSession()

    async def _qc_then_the_next_statement():
        report = await sample_integrity_service.get_family_sample_integrity_qc(
            session=session, family_id="FAM1", user=None  # type: ignore[arg-type]
        )
        # What a sign-out reads next, in the same transaction.
        await session.execute(text("SELECT variant_id FROM small_variant_reviews"))
        return report

    report = asyncio.run(_qc_then_the_next_statement())

    assert (session.savepoints, session.rolled_back_to_savepoint, session.aborted) == (1, 1, False)
    assert session.executed[-1] == "SELECT variant_id FROM small_variant_reviews"
    # The fixed note, never the error's text, and no cfDNA check: the sign-out gate lists the
    # NIPT checks among those that could not run.
    assert report.notes == ["NIPT cfDNA analysis could not run."]
    assert (report.paternity_check, report.fetal_sex_check, report.category_qc_check) == (None, None, None)
    assert "permission denied" not in _frozen(report) and "nipt_artifact_variants" not in _frozen(report)
    assert any(
        reason.startswith("NIPT sample integrity could not be assessed")
        for reason in _unverifiable_swap_checks(_canonical_sample_qc(report))
    )


async def _failed_query(*args, **kwargs):
    raise RuntimeError("SELECT ... [parameters: ('Jane Doe',)]")


def _warnings(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == sample_integrity_service.logger.name
    ]


def test_service_logs_a_failed_check_by_its_kind_not_its_text(monkeypatch, caplog) -> None:
    # A failed query's text holds its parameters: the warnings name the error instead.
    caplog.set_level(logging.WARNING, logger=sample_integrity_service.logger.name)
    _patch_nipt_family(monkeypatch)
    _run_nipt_analysis_as(monkeypatch, _failed_query)
    asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    # The family by its UUID, never its ID.
    assert _warnings(caplog) == ["NIPT cfDNA QC could not run for family fam-uuid: RuntimeError"]

    caplog.clear()
    _patch(monkeypatch, swap_child=False)
    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", _failed_query)
    asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )
    assert _warnings(caplog) == ["Genotypes could not be loaded for family fam-uuid: RuntimeError"]


def _patch_passing_nipt(monkeypatch, *, de_novo: int = 0) -> None:
    """A monogenic NIPT family, FATHER and MOTHER's plasma, whose cfDNA checks all pass
    (``de_novo`` category-1 sites among them)."""
    _patch_nipt_family(monkeypatch)
    _run_nipt_analysis_as(
        monkeypatch,
        types.SimpleNamespace(
            category_counts={1: de_novo, 2: 30, 3: 16, 4: 14, 7: 40, 8: 2},
            paternal_transmission=PaternalTransmissionEvidence(
                hom_alt_transmitted=40, hom_alt_not_transmitted=1, het_transmitted=60, het_not_transmitted=55
            ),
            fetal_sex=types.SimpleNamespace(
                inferred="female", x_transmitted=12, x_not_transmitted=0, informative_sites=12
            ),
        ),
    )


async def _unreadable_value(*args, **kwargs):
    raise DatabaseError(
        f"Code: 6. DB::Exception: Cannot parse string '{_QUOTED_VALUE}' as UInt32. (CANNOT_PARSE_TEXT)"
    )


@pytest.mark.parametrize("failing", ["fetch_family_variant_sources", "fetch_genotype_site_sample"])
def test_service_nipt_parent_sex_that_could_not_be_read_warns_and_gates_sign_out(
    monkeypatch, caplog, failing
) -> None:
    # The callset lookup or the chrX load fails. Each parent's sex reads indeterminate, with a
    # log line and a note, as for a parent without chrX calls, which the sign-out gate holds.
    from backend.app.services.signout_gate_messages import _unverifiable_swap_checks

    caplog.set_level(logging.WARNING, logger=sample_integrity_service.logger.name)
    _patch_passing_nipt(monkeypatch)
    monkeypatch.setattr(sample_integrity_service, failing, _unreadable_value)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert report.paternity_check is not None and report.paternity_check.status == "pass"
    assert report.overall_status == "warn"
    assert report.notes == [
        "The NIPT parents' sex could not be checked.",
        f"Sex could not be checked for samples FATHER and MOTHER. {_NOT_A_PASS}",
    ]
    not_checked = "The genotypes could not be loaded, so the sex could not be checked."
    assert [
        (c.sample_id, c.recorded_sex, c.inferred_sex, c.x_sites, c.status, c.message)
        for c in report.sex_checks
    ] == [
        ("FATHER", "male", "indeterminate", 0, "skip", not_checked),
        ("MOTHER", "female", "indeterminate", 0, "skip", not_checked),
    ]
    assert _warnings(caplog) == ["NIPT parents' sex could not be checked for family fam-uuid: DatabaseError"]
    assert _QUOTED_VALUE not in _frozen(report)
    assert "DB::Exception" not in _frozen(report)
    # The gate holds each parent by name: the same sentence twice named neither,
    # with one colon (it read "Sample FATHER: sex could not be checked: the …").
    assert _unverifiable_swap_checks(_canonical_sample_qc(report)) == [
        "Sample FATHER: the genotypes could not be loaded, so the sex could not be checked.",
        "Sample MOTHER: the genotypes could not be loaded, so the sex could not be checked.",
    ]


def test_the_pedigree_read_for_the_qc_holds_each_link_of_unknown_degree_once() -> None:
    # A member related by an unknown degree (the PED's ``related_to=``): Sample QC expects a
    # relative there, where a pair the pedigree does not relate is expected unrelated.
    context = _context()
    context.sample_rows.append({"sample_id": "INDEX", "role": "relative", "sex": "female"})
    context.relationship_rows.append({"relationship_type": "relative", "sample_id_a": "MOTHER", "sample_id_b": "INDEX"})

    spec = sample_integrity_service.pedigree_spec(context)

    assert spec.relatives == [("INDEX", "MOTHER")]
    assert spec.parents_of == {"CHILD": {"father": "FATHER", "mother": "MOTHER"}}


def test_two_members_joined_by_a_link_of_unknown_degree_get_the_family_profile() -> None:
    # Two people the pedigree does not relate are a couple, expected unrelated; two it links are not.
    context = _context()
    del context.sample_rows[2:]
    context.relationship_rows[:] = [{"relationship_type": "relative", "sample_id_a": "MOTHER", "sample_id_b": "FATHER"}]
    del context.sample_uuid_to_name[context.sample_name_to_uuid.pop("CHILD")]

    assert sample_integrity_service._qc_plan(context, []).profile.application == "unknown"
    context.relationship_rows.clear()
    assert sample_integrity_service._qc_plan(context, []).profile.application == "couple"


def test_a_couple_with_a_linked_relative_the_analysis_leaves_out_stays_a_couple() -> None:
    # CHILD here is the mother's relative of unknown degree, a member of another analysis alone:
    # the link says nothing of the two people checked, who stay a couple.
    context = _context()
    context.relationship_rows[:] = [{"relationship_type": "relative", "sample_id_a": "MOTHER", "sample_id_b": "CHILD"}]
    left_out = dataclasses.replace(context, scope=AnalysisScope(left_out_members=frozenset({"CHILD"})))

    plan = sample_integrity_service._qc_plan(left_out, [])

    assert (plan.samples, plan.profile.application) == (["FATHER", "MOTHER"], "couple")
    # With the relative among the people checked the three are a family.
    assert sample_integrity_service._qc_plan(context, []).profile.application == "unknown"

    # Both partners linked to that relative may be related through them: the relatedness check
    # expects nothing of the pair, so they are no couple, whose summary says "expected unrelated".
    context.relationship_rows.append({"relationship_type": "relative", "sample_id_a": "FATHER", "sample_id_b": "CHILD"})
    plan = sample_integrity_service._qc_plan(left_out, [])

    assert (plan.samples, plan.profile.application) == (["FATHER", "MOTHER"], "unknown")


def test_a_couple_with_a_partner_sampled_twice_stays_a_couple() -> None:
    # Two samples of one person are one of the two people, and no pair the pedigree relates.
    context = _context()
    context.sample_rows[2] = {"sample_id": "MOTHER2", "role": "relative", "sex": "female"}
    del context.sample_uuid_to_name[context.sample_name_to_uuid.pop("CHILD")]
    context.sample_name_to_uuid["MOTHER2"] = "uuid-MOTHER2"
    context.sample_uuid_to_name["uuid-MOTHER2"] = "MOTHER2"
    context.relationship_rows[:] = [
        {"relationship_type": "same_individual", "sample_id_a": "MOTHER2", "sample_id_b": "MOTHER"}
    ]

    plan = sample_integrity_service._qc_plan(context, [])

    assert (plan.samples, plan.profile.application) == (["FATHER", "MOTHER", "MOTHER2"], "couple")


def test_service_a_nipt_father_sampled_twice_has_his_two_samples_compared(monkeypatch) -> None:
    # The monogenic NIPT profile reads no genotype relatedness, but two samples of one person are
    # compared whatever the application: the genotypes are loaded for them, and only that pair is
    # assessed.
    _patch_passing_nipt(monkeypatch)
    context = _context()
    context.sample_rows.append({"sample_id": "FATHER2", "role": "relative", "sex": "male"})
    context.sample_name_to_uuid["FATHER2"] = "uuid-FATHER2"
    context.sample_uuid_to_name["uuid-FATHER2"] = "FATHER2"
    context.relationship_rows.append(
        {"relationship_type": "same_individual", "sample_id_a": "FATHER2", "sample_id_b": "FATHER"}
    )

    def _sample(scope, limit, source):
        rows = _x_rows(600) if scope == "chrX" else _autosomal_rows(2_400, seed=11, swap_child=False)
        # FATHER2 is called as FATHER is: the same person.
        return [(chrom, pos, ref, alt, [*samples, "FATHER2"], [*gts, gts[0]]) for chrom, pos, ref, alt, samples, gts in rows]

    _stub_reads(monkeypatch, context=context, sources=["clair3"], sample=_sample, metadata={"analyses": ["monogenic_nipt"]})

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert report.application == "nipt"
    assert [
        (c.sample_a, c.sample_b, c.expected_relationship, c.informative_sites, c.status) for c in report.relatedness_checks
    ] == [("FATHER", "FATHER2", "same-individual", 2_400, "pass")]
    assert report.mendelian_checks == [] and report.overall_status == "pass"


def test_service_nipt_parent_sex_without_a_callset_adds_nothing(monkeypatch) -> None:
    # Without a genotype callset there is no chrX to read: no check and no note. The cfDNA
    # checks lack data then too, and gate sign-out themselves.
    _patch_passing_nipt(monkeypatch)

    async def _no_callset(context):
        return []

    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", _no_callset)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )
    assert report.sex_checks == []
    assert report.notes == []


def test_service_a_nipt_family_whose_trio_is_not_resolved_runs_no_cfdna_check(monkeypatch) -> None:
    # Without a father and a plasma sample to read, there is no NIPT analysis to run: no
    # cfDNA check, no parent sex check and no note. Nothing ran ("skip"), which the sign-out
    # gate holds as a NIPT family none of whose checks could be assessed.
    from backend.app.services.signout_gate_messages import _unverifiable_swap_checks

    _patch(monkeypatch, swap_child=False, metadata={"analyses": ["monogenic_nipt"]})
    monkeypatch.setattr(sample_integrity_service, "resolve_nipt_trio", lambda family, analysis: None)

    async def _not_run(*args, **kwargs):
        raise AssertionError("no NIPT analysis runs without a trio")

    _run_nipt_analysis_as(monkeypatch, _not_run)
    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert report.application == "nipt"
    assert (report.paternity_check, report.fetal_sex_check, report.category_qc_check) == (None, None, None)
    assert (report.sex_checks, report.notes, report.overall_status) == ([], [], "skip")
    assert any(
        reason.startswith("NIPT sample integrity could not be assessed")
        for reason in _unverifiable_swap_checks(_canonical_sample_qc(report))
    )


def _without_chrx_calls(monkeypatch) -> None:
    """The family's callset holds no chrX site: every sex check has nothing to read."""

    async def _autosomes_only(context, *, scope, limit, source):
        if scope == "chrX":
            return []
        return _autosomal_rows(2_400, seed=11, swap_child=False)

    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _autosomes_only)


def test_service_nipt_parents_without_chrx_calls_warn_and_are_named(monkeypatch) -> None:
    # Paternity, fetal sex and the category check pass, but the callset has no chrX site
    # for the parents: both sex checks could not run. The family reads warn, not "All
    # sample-integrity checks passed", and a note names the parents. The sign-out gate holds
    # both (no relatedness check anchors a NIPT parent).
    from backend.app.services.signout_gate_messages import _unverifiable_swap_checks

    _patch_passing_nipt(monkeypatch)
    _without_chrx_calls(monkeypatch)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert [c.status for c in (report.paternity_check, report.fetal_sex_check, report.category_qc_check)] == [
        "pass",
        "pass",
        "pass",
    ]
    no_chrx = "No chrX genotypes available for sex inference."
    assert [(c.sample_id, c.status, c.message) for c in report.sex_checks] == [
        ("FATHER", "skip", no_chrx),
        ("MOTHER", "skip", no_chrx),
    ]
    assert report.overall_status == "warn"
    assert report.notes == [f"Sex could not be checked for samples FATHER and MOTHER. {_NOT_A_PASS}"]
    qc = _canonical_sample_qc(report)
    frozen = json_of(qc)
    assert frozen["overall_status"] == "warn"
    assert frozen["notes"] == report.notes
    # Each parent named in the gate's reason, while the check keeps its own message.
    assert _unverifiable_swap_checks(qc) == [
        "Sample FATHER: no chrX genotypes available for sex inference.",
        "Sample MOTHER: no chrX genotypes available for sex inference.",
    ]
    assert [check["message"] for check in frozen["sex_checks"]] == [no_chrx, no_chrx]


def test_service_trio_without_chrx_calls_warns_and_the_signed_snapshot_records_it(monkeypatch) -> None:
    # Relatedness and the Mendelian check confirm the trio, but no sample could be sexed.
    # The overall is a warning, in the report and in the Sample QC that
    # sign-out freezes, with a note naming the samples. Every sample is anchored by a
    # parent-child check, so the sign-out gate stays open: a warning does not block.
    from backend.app.services.signout_gate_messages import _unverifiable_swap_checks

    _patch(monkeypatch, swap_child=False)
    _without_chrx_calls(monkeypatch)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert {c.sample_id: c.status for c in report.sex_checks} == dict.fromkeys(SAMPLES, "skip")
    assert all(c.status == "pass" for c in report.relatedness_checks + report.mendelian_checks)
    assert report.overall_status == "warn"
    note = f"Sex could not be checked for samples CHILD, FATHER and MOTHER. {_NOT_A_PASS}"
    assert report.notes == [note]
    qc = _canonical_sample_qc(report)
    frozen = json_of(qc)
    assert (frozen["overall_status"], frozen["notes"]) == ("warn", [note])
    assert _unverifiable_swap_checks(qc) == []


def _trio_sample(*, autosome=None, drop=None):
    """The trio's genotype sample, each autosomal row's chromosome given by ``autosome(index)``
    and ``drop(index)`` naming a sample whose file has no record at that row."""

    def _sample(scope, limit, source):
        if scope == "chrX":
            return _x_rows(600)
        rows = []
        for index, (chrom, pos, ref, alt, sample_ids, gts) in enumerate(
            _autosomal_rows(2_400, seed=11, swap_child=False)
        ):
            if autosome is not None:
                chrom = autosome(index)
            dropped = drop(index) if drop is not None else None
            kept = [(sample, gt) for sample, gt in zip(sample_ids, gts) if sample != dropped]
            rows.append((chrom, pos, ref, alt, [sample for sample, _ in kept], [gt for _, gt in kept]))
        return rows

    return _sample


def test_service_warns_that_a_callset_on_part_of_the_genome_is_read_on_that_part(monkeypatch) -> None:
    # The owner's decision of 2026-10-27: a callset whose sampled sites lie on fewer
    # than QC_MIN_AUTOSOMES autosomes (one chromosome, a region) is still checked, and the
    # report warns that the checks read only that part, in a fixed sentence the signed
    # record freezes.
    _stub_reads(
        monkeypatch, context=_context(), sources=["clair3"], sample=_trio_sample(autosome=lambda index: str(index % 3 + 1))
    )

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    note = (
        "The callset covers part of the genome: its sites lie on 3 of the 22 autosomes, so the checks read "
        "only that part."
    )
    assert report.notes == [note]
    assert all(c.status == "pass" for c in report.sex_checks + report.relatedness_checks + report.mendelian_checks)
    assert report.overall_status == "warn"
    assert json_of(_canonical_sample_qc(report))["notes"] == [note]
    # Sites on every autosome: no such warning (the clean trio passes).
    assert sample_integrity_service.QC_MIN_AUTOSOMES == 20


def test_service_notes_a_callset_made_one_sample_at_a_time(monkeypatch) -> None:
    # One file per sample: where a sample's own file has no record, the checks read it as
    # reference, as a joint VCF calls a covered site, and the note says so with each such
    # sample's share of the sites read.
    _stub_reads(
        monkeypatch,
        context=_context(),
        sources=["clair3"],
        sample=_trio_sample(drop=lambda index: "CHILD" if index % 10 == 0 else None),
    )

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    assert report.notes == [
        "The call set was made one sample at a time (no joint VCF). Where a sample's own file has no record "
        "(CHILD at 10% of the sites read), the checks read it as reference, as a joint VCF calls a covered "
        "site. A site without reads is read that way too, which lowers the kinship: on low-coverage data, "
        "unrelated does not exclude a relationship."
    ]
    # Read as reference at a tenth of its sites, the child's kinship to each parent drops
    # and opposite homozygotes appear: the checks say so rather than pass.
    mendel = next(c for c in report.mendelian_checks if c.child == "CHILD")
    assert (mendel.informative_sites, mendel.status) == (2_400, "warn")
    assert report.overall_status == "fail"


# --- PGT without chrX genotypes: the pipeline's ngs-bits sex --------------------

_COPGTM_SAMPLES = ["FATHER1", "MOTHER1", "EMB1", "INDEX1"]
_COPGTM_ROLES = {"FATHER1": "father", "MOTHER1": "mother", "EMB1": "embryo", "INDEX1": "index"}
_COPGTM_SEXES = {"FATHER1": "male", "MOTHER1": "female", "EMB1": "female", "INDEX1": "male"}


def _ngsbits_metadata(sex: str, reads_chry: int, reads_chrx: int, ratio: str) -> dict:
    """A sample's metadata as a PGT package's qc dataset stores its ngs-bits SampleGender
    file, under the analysis whose import recorded it (pgt): read through the import's own
    parser, so the two stay in step."""
    from backend.app.services.family_package_qc import parse_ngsbits_sample_gender_text

    text = (
        "#file\tgender\treads_chry\treads_chrx\tratio_chry_chrx\n"
        f"sample.bam\t{sex}\t{reads_chry}\t{reads_chrx}\t{ratio}\n"
    )
    return {"sequencing_qc": {"pgt": {"sex_check": parse_ngsbits_sample_gender_text(text)}}}


_NGSBITS = {
    "FATHER1": _ngsbits_metadata("male", 10500, 100000, "0.1050"),
    "MOTHER1": _ngsbits_metadata("female", 150, 125000, "0.0012"),
    "EMB1": _ngsbits_metadata("female", 90, 80000, "0.0011"),
    "INDEX1": _ngsbits_metadata("male", 9800, 95000, "0.1032"),
}


def _copgtm_context(metadata: dict[str, dict], sexes: dict[str, str] | None = None) -> FamilyMetadataContext:
    """A PGT family from the copgtm pipeline: the parents, an embryo and the index, a child
    of both, each sample carrying what its qc dataset stored."""
    recorded = {**_COPGTM_SEXES, **(sexes or {})}
    return FamilyMetadataContext(
        family_uuid="fam-copgtm",
        family_id="PGT2",
        project_ids=[],
        sample_rows=[
            {
                "sample_id": sample,
                "role": _COPGTM_ROLES[sample],
                "sex": recorded[sample],
                "sample_metadata": metadata.get(sample, {}),
            }
            for sample in _COPGTM_SAMPLES
        ],
        sample_uuid_to_name={f"uuid-{s}": s for s in _COPGTM_SAMPLES},
        sample_name_to_uuid={s: f"uuid-{s}" for s in _COPGTM_SAMPLES},
        affected_sample_names=["INDEX1"],
        assembly_id="asm",
        assembly_name="GRCh38",
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
            for child in ("EMB1", "INDEX1")
            for parent, role in (("FATHER1", "father"), ("MOTHER1", "mother"))
        ],
    )


def _imputed_autosome_rows(n: int):
    """A GLIMPSE2 callset: autosomes only (no chrX), the embryo and the index each inheriting
    one allele of each parent."""
    rng = random.Random(41)
    rows = []
    for i in range(n):
        f = (rng.getrandbits(1), rng.getrandbits(1))
        m = (rng.getrandbits(1), rng.getrandbits(1))
        children = [(rng.choice(f), rng.choice(m)) for _ in range(2)]
        rows.append((str(i % 22 + 1), i, "A", "G", _COPGTM_SAMPLES, [_phased(gt) for gt in (f, m, *children)]))
    return rows


def _copgtm_qc(
    monkeypatch, context: FamilyMetadataContext, copy_number: PgtCopyNumberOut | Unavailable = NONE_CALLED
):
    _stub_reads(
        monkeypatch,
        context=context,
        sources=["glimpse2"],
        sample=lambda scope, limit, source: [] if scope == "chrX" else _imputed_autosome_rows(2_400),
        metadata={"analyses": ["pgt"]},
        copy_number=copy_number,
    )
    return asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="PGT2", user=None)
    )


def test_service_sexes_a_pgt_family_without_chrx_genotypes_from_the_ngsbits_call(monkeypatch) -> None:
    # The imputed callset holds no chrX site, so every sex check could not run and every
    # PGT family warned. The sex the pipeline's ngs-bits read off each sample's reads, which
    # the qc dataset stored on the sample, is compared with the record instead. Every sample
    # passes, the note naming unchecked samples is gone, and the family passes.
    from backend.app.services.signout_gate_messages import _failed_qc_checks, _unverifiable_swap_checks

    report = _copgtm_qc(monkeypatch, _copgtm_context(_NGSBITS))

    assert report.application == "pgt"
    messages = {c.sample_id: (c.status, c.message) for c in report.sex_checks}
    assert messages == {
        "EMB1": (
            "pass",
            "Read-inferred sex matches the record (ngs-bits chrY/chrX read ratio 0.0011, 90 chrY and "
            "80,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
        "FATHER1": (
            "pass",
            "Read-inferred sex matches the record (ngs-bits chrY/chrX read ratio 0.1050, 10,500 chrY "
            "and 100,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
        "INDEX1": (
            "pass",
            "Read-inferred sex matches the record (ngs-bits chrY/chrX read ratio 0.1032, 9,800 chrY "
            "and 95,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
        "MOTHER1": (
            "pass",
            "Read-inferred sex matches the record (ngs-bits chrY/chrX read ratio 0.0012, 150 chrY "
            "and 125,000 chrX reads, from the pipeline; no chrX genotypes).",
        ),
    }
    assert all(c.status == "pass" for c in report.relatedness_checks + report.mendelian_checks)
    assert report.notes == []
    assert report.overall_status == "pass"
    # The signed record freezes the checks with their messages, which say what was read.
    qc = _canonical_sample_qc(report)
    frozen = json_of(qc)
    assert [(c["sample_id"], c["status"], c["message"]) for c in frozen["sex_checks"]] == [
        (c.sample_id, c.status, c.message) for c in report.sex_checks
    ]
    assert (frozen["overall_status"], frozen["notes"]) == ("pass", [])
    assert _failed_qc_checks(qc) == [] and _unverifiable_swap_checks(qc) == []


def test_service_fails_a_recorded_sex_the_ngsbits_call_contradicts(monkeypatch) -> None:
    # The mother's tube reads male: the sex check fails, as a genotype mismatch does, and
    # the sign-out gate lists it.
    from backend.app.services.signout_gate_messages import _failed_qc_checks

    metadata = {**_NGSBITS, "MOTHER1": _ngsbits_metadata("male", 10500, 100000, "0.1050")}
    report = _copgtm_qc(monkeypatch, _copgtm_context(metadata))

    mother = next(c for c in report.sex_checks if c.sample_id == "MOTHER1")
    assert (mother.recorded_sex, mother.inferred_sex, mother.status) == ("female", "male", "fail")
    assert report.overall_status == "fail"
    assert _failed_qc_checks(_canonical_sample_qc(report)) == [
        "Sample MOTHER1: recorded female but the reads indicate male (ngs-bits chrY/chrX read ratio "
        "0.1050, 10,500 chrY and 100,000 chrX reads, from the pipeline; no chrX genotypes) — possible "
        "sample swap or mislabel."
    ]


def test_service_reads_only_an_ngsbits_sex_call(monkeypatch) -> None:
    # The index has no stored sex call, and the embryo's does not say it came from ngs-bits:
    # neither is read (the message would name ngs-bits). Their checks could not run, and the
    # note names them.
    metadata = {
        **_NGSBITS,
        "EMB1": {"sequencing_qc": {"sex_check": {"inferred_sex": "female"}}},
        "INDEX1": {"sequencing_qc": {"depth": {"mean_depth": 4.2}}},
    }
    report = _copgtm_qc(monkeypatch, _copgtm_context(metadata))

    assert {c.sample_id: c.status for c in report.sex_checks} == {
        "EMB1": "skip",
        "FATHER1": "pass",
        "INDEX1": "skip",
        "MOTHER1": "pass",
    }
    assert report.overall_status == "warn"
    assert report.notes == [f"Sex could not be checked for samples EMB1 and INDEX1. {_NOT_A_PASS}"]


def test_only_a_stored_ngsbits_call_of_a_known_sex_is_read() -> None:
    from backend.app.services.sample_integrity_qc import ReadSexCall

    def stored(**fields) -> dict:
        return {"sequencing_qc": {"pgt": {"sex_check": {"method": "ngs-bits SampleGender", **fields}}}}

    def read(metadata, analyses=("pgt", "unspecified")):
        return sample_integrity_service._read_sex_call(metadata, list(analyses))

    assert read(
        stored(inferred_sex=" Male ", reads_chry=10_500, reads_chrx=100_000, ratio_chry_chrx=0.105)
    ) == ReadSexCall("male", reads_chry=10_500, reads_chrx=100_000, ratio_chry_chrx=0.105)
    # A sex ngs-bits does not write, or none, is no call.
    assert read(stored(inferred_sex="other")) is None
    assert read(stored(inferred_sex=None)) is None
    assert read(None) is None
    # Read from the QC of the analyses checked only: another analysis's is not this QC's.
    assert read(stored(inferred_sex="male"), analyses=("long_read_wgs", "unspecified")) is None
    # A count or a ratio that is no number, negative, a boolean or not finite is left out;
    # the call stands.
    assert read(
        stored(inferred_sex="female", reads_chry=True, reads_chrx=-1, ratio_chry_chrx="0.1")
    ) == ReadSexCall("female")
    assert read(stored(inferred_sex="female", ratio_chry_chrx=float("nan"))) == (
        ReadSexCall("female")
    )


def test_the_sex_call_of_a_family_of_several_analyses_is_read_in_a_fixed_order() -> None:
    from backend.app.services.sample_integrity_qc import ReadSexCall

    # A family's analyses are a set: its order varies from one process to the next. They are
    # read sorted by key, then a package's that named none, each once.
    assert sample_integrity_service.sex_call_analyses(frozenset({"short_read_wgs", "pgt", "long_read_wgs"})) == [
        "long_read_wgs",
        "pgt",
        "short_read_wgs",
        "unspecified",
    ]
    assert sample_integrity_service.sex_call_analyses({"unspecified", "pgt"}) == ["pgt", "unspecified"]
    assert sample_integrity_service.sex_call_analyses([]) == ["unspecified"]

    def call(sex: str, method: str = "ngs-bits SampleGender") -> dict:
        return {"sex_check": {"method": method, "inferred_sex": sex}}

    # Both analyses stored a call: the first in that order answers, whichever order the set gave.
    both = {"sequencing_qc": {"short_read_wgs": call("female"), "long_read_wgs": call("male")}}
    for held in (["short_read_wgs", "long_read_wgs"], ["long_read_wgs", "short_read_wgs"]):
        analyses = sample_integrity_service.sex_call_analyses(held)
        assert sample_integrity_service._read_sex_call(both, analyses) == ReadSexCall("male")
    # A sex check that is not ngs-bits' is passed over for the next analysis's ngs-bits call.
    other = {"sequencing_qc": {"long_read_wgs": call("female", method="peddy"), "short_read_wgs": call("male")}}
    assert sample_integrity_service._read_sex_call(
        other, sample_integrity_service.sex_call_analyses({"long_read_wgs", "short_read_wgs"})
    ) == ReadSexCall("male")


def _nipt_site(variant_id: str, *, father_state: str, father_dp: int | None, present: bool):
    from backend.app.services.nipt_analysis import NiptSiteObservation

    # An absent allele at 400x and FF 10% would have shown 20 reads: it cannot be missed.
    return NiptSiteObservation(
        variant_id=variant_id, chrom="1", pos=100, is_autosomal=True,
        cf_present=present, cf_dp=400, cf_alt_reads=20 if present else 0,
        cf_vaf=0.05 if present else 0.0, cf_qual=40.0, cf_coverage_dp=400,
        father_state=father_state, father_dp=father_dp, father_qual=None,
    )


def test_service_nipt_paternity_ignores_sites_without_a_confident_father_call(monkeypatch) -> None:
    # The recorded father has no call at any FF/2 site, and his confident hom-alt alleles are
    # absent from the cfDNA. The no-call sites land in category 7 on the de novo prior alone;
    # counted as paternal transmission, they read "paternity supported".
    from backend.app.services.nipt_analysis import NiptQualityThresholds, run_nipt_analysis

    _patch_nipt_family(monkeypatch)

    sites = [
        _nipt_site(f"nocall-{i}", father_state="missing", father_dp=None, present=True)
        for i in range(40)
    ] + [
        _nipt_site(f"absent-{i}", father_state="hom_alt", father_dp=50, present=False)
        for i in range(24)
    ]
    # These sites alone give no fetal fraction; impose the 0.10 that informative sites
    # elsewhere in the callset would give, so the no-call sites are classified.
    import dataclasses

    from backend.app.services import nipt_analysis

    estimate = nipt_analysis.estimate_fetal_fraction
    monkeypatch.setattr(
        nipt_analysis,
        "estimate_fetal_fraction",
        lambda sites, qc, **kwargs: dataclasses.replace(
            estimate(sites, qc, **kwargs), ff=0.10, ff_computed=0.10
        ),
    )
    analysis = run_nipt_analysis(sites, NiptQualityThresholds())
    assert analysis.category_counts[7] == 40 and analysis.category_counts[8] == 24
    _run_nipt_analysis_as(monkeypatch, analysis)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )

    assert report.paternity_check is not None
    assert (report.paternity_check.transmitted_sites, report.paternity_check.hom_alt_not_transmitted) == (0, 24)
    assert report.paternity_check.status == "fail"
    assert report.overall_status == "fail"


@pytest.mark.parametrize(
    ("gt", "expected"),
    [
        ("0|1", (0, 1)),
        ("1/1", (1, 1)),
        ("0/0", (0, 0)),
        # Haploid (a male's non-PAR chrX from ploidy-1 callers) reads as the homozygote.
        ("1", (1, 1)),
        ("0", (0, 0)),
        # Missing data stays missing: a no-call, a half call, a non-genotype, a polyploid call.
        ("./.", None),
        (".", None),
        ("", None),
        (None, None),
        ("./1", None),
        ("1/.", None),
        ("HET", None),
        ("0/0/1", None),
    ],
)
def test_parse_genotype(gt, expected) -> None:
    assert sample_integrity_service._parse_genotype(gt) == expected


def test_service_sexes_a_haploid_called_nipt_father(monkeypatch) -> None:
    # A caller that emits ploidy-1 calls writes the father's non-PAR chrX as "0" / "1". Read
    # as missing, his sex check stayed indeterminate, which the sign-out gate treats as an
    # unverified identity for a NIPT father.
    _patch_passing_nipt(monkeypatch)
    rng = random.Random(5)

    async def _haploid_x_sample(context, *, scope, limit, source):
        assert scope == "chrX"
        rows = []
        for i in range(600):
            father = "1" if i % 2 else "0"
            mother = _phased((int(rng.random() < 0.5), int(rng.random() < 0.5)))
            rows.append(("X", i, "A", "G", SAMPLES, [father, mother, "."]))
        return rows

    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", _haploid_x_sample)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="FAM1", user=None
        )
    )

    father = next(c for c in report.sex_checks if c.sample_id == "FATHER")
    assert (father.inferred_sex, father.x_sites, father.status) == ("male", 600, "pass")


# --- The genotype sample spans the genome --------------------------------------

_PGT_SAMPLES = ["FATHER", "MOTHER", "E1", "E2"]
_PHASED = {(a, b): f"{a}|{b}" for a in (0, 1) for b in (0, 1)}


class _SiblingCallset:
    """A dense synthetic PGT family: the parents and two sibling embryos, E1 and E2.

    Each autosome is laid out as the embryos' haplotype sharing: identical (IBD2) over its
    first quarter, one haplotype shared (IBD1) over the next half and none (IBD0) over the
    last quarter, the genome-wide shares of full siblings. chr1-3 hold 120,000 sites each,
    so their first 30,000 sites (a dense callset's first ~30 Mb) lie in the identical part.
    The parents' alleles are drawn with frequency 0.5, and every genotype is a consistent
    transmission.
    """

    def __init__(self) -> None:
        from backend.app.services.clickhouse_variant_ids import small_variant_key

        rng = random.Random(2026)
        self.sites: list[tuple[int, str, int, list[str]]] = []
        for number in range(1, 23):
            chrom = str(number)
            n = 120_000 if number <= 3 else 4_000
            for i in range(n):
                pos = 1_000 * (i + 1)
                bits = rng.getrandbits(4)
                f = (bits & 1, bits >> 1 & 1)
                m = (bits >> 2 & 1, bits >> 3 & 1)
                e1 = (f[0], m[0])
                if i < n // 4:
                    e2 = e1
                elif i < 3 * n // 4:
                    e2 = (f[0], m[1])
                else:
                    e2 = (f[1], m[1])
                key = small_variant_key("GRCh38", f"{chrom}-{pos}-A-G")
                self.sites.append((key, chrom, pos, [_PHASED[f], _PHASED[m], _PHASED[e1], _PHASED[e2]]))

    @staticmethod
    def _row(site):
        _key, chrom, pos, gts = site
        return (chrom, pos, "A", "G", _PGT_SAMPLES, gts)

    def smallest_keys(self, limit: int):
        """What fetch_genotype_site_sample returns: the sites with the smallest keys."""
        return [self._row(site) for site in sorted(self.sites)[:limit]]

    def first_sites(self, chrom: str, n: int):
        return [self._row(site) for site in self.sites if site[1] == chrom][:n]

    @staticmethod
    def x_rows():
        # FATHER and E2 are male (one X); MOTHER and E1, who has her father's X, are female.
        rng = random.Random(7)
        rows = []
        for i in range(600):
            fx = rng.getrandbits(1)
            m = (rng.getrandbits(1), rng.getrandbits(1))
            gts = [_PHASED[(fx, fx)], _PHASED[m], _PHASED[(fx, m[0])], _PHASED[(m[1], m[1])]]
            rows.append(("X", 3_000_000 + 1_000 * i, "A", "G", _PGT_SAMPLES, gts))
        return rows


def _pgt_context() -> FamilyMetadataContext:
    sample_rows = [
        {"sample_id": "FATHER", "role": "father", "sex": "male"},
        {"sample_id": "MOTHER", "role": "mother", "sex": "female"},
        {"sample_id": "E1", "role": "embryo", "sex": "female"},
        {"sample_id": "E2", "role": "embryo", "sex": "male"},
    ]
    relationship_rows = [
        {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": embryo, "role_a": role}
        for embryo in ("E1", "E2")
        for parent, role in (("FATHER", "father"), ("MOTHER", "mother"))
    ]
    return FamilyMetadataContext(
        family_uuid="fam-pgt",
        family_id="PGT1",
        project_ids=[],
        sample_rows=sample_rows,
        sample_uuid_to_name={f"uuid-{s}": s for s in _PGT_SAMPLES},
        sample_name_to_uuid={s: f"uuid-{s}" for s in _PGT_SAMPLES},
        affected_sample_names=[],
        assembly_id="asm",
        assembly_name="GRCh38",
        relationship_rows=relationship_rows,
    )


def test_service_reads_sibling_embryos_as_siblings_from_sites_across_the_genome(monkeypatch) -> None:
    # Siblings share 0, 1 or 2 haplotypes in blocks tens of Mb long. The QC read the first
    # 30,000 sites of chr1-3, a contiguous ~30 Mb of a dense callset each, and so measured
    # the sharing of three blocks: here, where the siblings are identical, it called them
    # duplicates and failed the family. A sample over every autosome reads them as siblings.
    from backend.app.services.sample_integrity_qc import (
        IBS0_PARENT_CHILD_MAX,
        classify_relatedness,
        king_relatedness,
    )

    callset = _SiblingCallset()
    windows = [row for chrom in ("1", "2", "3") for row in callset.first_sites(chrom, 30_000)]
    e1 = [sample_integrity_service._parse_genotype(row[5][2]) for row in windows]
    e2 = [sample_integrity_service._parse_genotype(row[5][3]) for row in windows]
    assert classify_relatedness(*king_relatedness(e1, e2)) == "duplicate"

    sampled: dict[str, list] = {}

    def _sample(scope, limit, source):
        assert source == "glimpse2"
        sampled[scope] = callset.x_rows() if scope == "chrX" else callset.smallest_keys(limit)
        return sampled[scope]

    _stub_reads(monkeypatch, context=_pgt_context(), sources=["glimpse2"], sample=_sample)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(
            session=_Session(), family_id="PGT1", user=None
        )
    )

    assert report.application == "pgt"
    assert report.autosomal_sites == sample_integrity_service.QC_AUTOSOMAL_SITES
    assert {row[0] for row in sampled["autosomes"]} == {str(n) for n in range(1, 23)}
    siblings = next(c for c in report.relatedness_checks if {c.sample_a, c.sample_b} == {"E1", "E2"})
    assert siblings.inferred_relationship == "sibling", siblings.message
    assert siblings.status == "pass"
    assert 0.2 < siblings.kinship < 0.3
    assert siblings.ibs0_rate > IBS0_PARENT_CHILD_MAX
    parent_child = [c for c in report.relatedness_checks if c.expected_relationship == "parent-child"]
    assert len(parent_child) == 4 and all(c.status == "pass" for c in parent_child)
    assert all(c.status == "pass" for c in report.mendelian_checks)
    assert all(c.status == "pass" for c in report.sex_checks)
    assert report.overall_status == "pass"


def test_the_pipelines_kinship_stands_beside_the_reports_own_and_is_judged_by_no_check(monkeypatch) -> None:
    def served(metadata: dict | None):
        _patch(monkeypatch, swap_child=False, metadata=metadata)
        return asyncio.run(
            sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
        )

    pair = {"sample_a": "CHILD", "sample_b": "FATHER", "kinship": 0.01, "n_snp": 5000, "het_het": 0.02, "ibs0": 0.02}
    plain = served(None)
    beside = served({"pipeline_qc": {"analysis": "unspecified", "kinship": [pair]}})
    [check] = [check for check in beside.relatedness_checks if check.pipeline_kinship is not None]
    assert {check.sample_a, check.sample_b} == {"CHILD", "FATHER"}
    assert check.pipeline_kinship.degree == "unrelated" and check.pipeline_kinship.note is not None
    # The rest of the report is what it is without the table, and the kept report took no value.
    assert (beside.overall_status, beside.notes) == (plain.overall_status, plain.notes)
    assert [replace(check, pipeline_kinship=None) for check in beside.relatedness_checks] == plain.relatedness_checks
    assert all(check.pipeline_kinship is None for check in served(None).relatedness_checks)


def test_service_sexes_a_per_sample_nipt_callset_from_its_allele_depths(monkeypatch) -> None:
    # A per-sample NIPT callset (Mutect2 tumour-only) writes GT 0/1 whatever the allele
    # fraction, so a hemizygous father read by his GT is "het" on every chrX site: female.
    # His genotypes come from his allele depths instead, and a site where his file has no
    # call is reference.

    _patch_passing_nipt(monkeypatch)

    async def _nipt_source(context):
        return ["nipt"]

    rng = random.Random(11)

    async def _fake_execute(query, params):
        assert "e.calls.ad AS sample_ads" in query
        rows = []
        for i in range(600):
            mother_alt = rng.choice((0, 500, 1000))  # hom-ref, het or hom-alt mother
            if i % 3 == 0:
                # The father's hemizygous allele (GT 0/1 from Mutect2), the mother's call too.
                rows.append((i, "X", 3_000_000 + i, "A", "G", ["FATHER", "MOTHER"], ["0/1", "0/1"],
                             [None, None], [[1, 299], [1000 - mother_alt, max(mother_alt, 5)]]))
            else:
                # Only the mother has a call: the father's file has none (reference).
                rows.append((i, "X", 3_000_000 + i, "A", "G", ["MOTHER"], ["0/1"],
                             [None], [[1000 - mother_alt, max(mother_alt, 5)]]))
        return rows

    monkeypatch.setattr(sample_integrity_service, "fetch_family_variant_sources", _nipt_source)
    monkeypatch.setattr(sample_integrity_service, "fetch_genotype_site_sample", clickhouse_family_genotypes.fetch_genotype_site_sample)
    patch_family_variant_name(monkeypatch, "_execute_clickhouse", _fake_execute)

    report = asyncio.run(
        sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="FAM1", user=None)
    )

    sexes = {check.sample_id: (check.inferred_sex, check.status) for check in report.sex_checks}
    assert sexes["FATHER"] == ("male", "pass")
    assert sexes["MOTHER"] == ("female", "pass")


def test_vaf_genotype() -> None:
    from backend.app.services.variant_query_common import vaf_genotype

    assert vaf_genotype([1, 299], "0/1") == "1/1"
    assert vaf_genotype([150, 150], "0/1") == "0/1"
    assert vaf_genotype([280, 20], "0/1") == "0/0"  # 7%: noise, not a genotype
    assert vaf_genotype([3, 2], "0/1") == "./."  # too few reads
    assert vaf_genotype([], "1|1") == "1|1"  # no allele depths: the GT


# --- Off the event loop (OPS-9) ---------------------------------------------------------
#
# The Sample QC of ten samples parses over a million genotypes, works out relatedness over
# every pair of samples and runs the Mendelian checks: on the event loop, that would hold
# every other request. They run in worker threads, the queries on the loop.

_TEN = ["FATHER", "MOTHER", *(f"E{index}" for index in range(1, 9))]


def _ten_sample_context() -> FamilyMetadataContext:
    """Two parents and eight embryos: ten samples, 45 pairs."""
    sample_rows = [
        {"sample_id": "FATHER", "role": "father", "sex": "male"},
        {"sample_id": "MOTHER", "role": "mother", "sex": "female"},
        *(
            {"sample_id": embryo, "role": "embryo", "sex": "female" if index % 2 else "male"}
            for index, embryo in enumerate(_TEN[2:])
        ),
    ]
    relationship_rows = [
        {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": embryo, "role_a": role}
        for embryo in _TEN[2:]
        for parent, role in (("FATHER", "father"), ("MOTHER", "mother"))
    ]
    return FamilyMetadataContext(
        family_uuid="fam-ten",
        family_id="TEN1",
        project_ids=[],
        sample_rows=sample_rows,
        sample_uuid_to_name={f"uuid-{s}": s for s in _TEN},
        sample_name_to_uuid={s: f"uuid-{s}" for s in _TEN},
        affected_sample_names=[],
        assembly_id="asm",
        assembly_name="GRCh38",
        relationship_rows=relationship_rows,
    )


@functools.lru_cache(maxsize=None)
def _ten_sample_rows(sites: int, *, swapped: bool) -> tuple[list, list]:
    """Each embryo inherits an allele of each parent at every site. With ``swapped``, E3's
    sample is a stranger's, and E5 misses a call now and then."""
    rng = random.Random(41)
    phased = {(a, b): f"{a}|{b}" for a in (0, 1) for b in (0, 1)}
    autosomal = []
    for i in range(sites):
        f = (rng.getrandbits(1), rng.getrandbits(1))
        m = (rng.getrandbits(1), rng.getrandbits(1))
        gts = [phased[f], phased[m]]
        for embryo in _TEN[2:]:
            child = (f[rng.getrandbits(1)], m[rng.getrandbits(1)])
            if swapped and embryo == "E3":
                child = (rng.getrandbits(1), rng.getrandbits(1))
            gts.append("./." if swapped and embryo == "E5" and i % 97 == 0 else phased[child])
        autosomal.append((str(i % 22 + 1), 1_000 + i, "A", "G", list(_TEN), gts))
    x_rows = []
    for i in range(sites // 5):
        fx = rng.getrandbits(1)
        m = (rng.getrandbits(1), rng.getrandbits(1))
        gts = [phased[(fx, fx)], phased[m]]
        for index, _embryo in enumerate(_TEN[2:]):
            maternal = m[rng.getrandbits(1)]
            gts.append(phased[(fx, maternal)] if index % 2 else phased[(maternal, maternal)])
        x_rows.append(("X", 3_000_000 + i, "A", "G", list(_TEN), gts))
    return autosomal, x_rows


def _patch_ten(monkeypatch, *, sites: int = 3_000, swapped: bool = False) -> None:
    autosomal, x_rows = _ten_sample_rows(sites, swapped=swapped)
    _stub_reads(
        monkeypatch,
        context=_ten_sample_context(),
        sources=["clair3"],
        sample=lambda scope, limit, source: list(x_rows if scope == "chrX" else autosomal),
    )


def _ten_sample_qc():
    return sample_integrity_service.get_family_sample_integrity_qc(session=_Session(), family_id="TEN1", user=None)


@pytest.mark.parametrize(
    "stage",
    [
        "_parse_genotype",  # a genotype per sample and site
        "evaluate_sample_integrity",  # relatedness over every pair, the Mendelian checks
    ],
)
def test_service_parses_and_evaluates_the_genotypes_off_the_event_loop(monkeypatch, stage) -> None:
    # The stage's first call waits for another coroutine to run on the loop meanwhile: it
    # can only when the stage runs in a worker thread.
    _patch_ten(monkeypatch)
    probe = LoopProbe()
    monkeypatch.setattr(sample_integrity_service, stage, probe.wrap(getattr(sample_integrity_service, stage)))

    report = asyncio.run(probe.run(_ten_sample_qc()))

    assert not probe.held, f"{stage} held the event loop"
    assert report.overall_status == "pass"
    assert len(report.relatedness_checks) == 45


def test_service_keeps_the_event_loop_serving_while_it_reads_ten_samples(monkeypatch) -> None:
    # Another coroutine is served while the Sample QC of ten samples runs: it waits at most
    # a fraction of the QC's time (on the event loop, it waited all of it).
    _patch_ten(monkeypatch, sites=30_000)

    report, stall, duration = asyncio.run(longest_stall(_ten_sample_qc()))

    assert report.autosomal_sites == 30_000
    assert stall < max(0.25, duration / 4), f"the loop was held {stall:.3f} s of {duration:.3f} s"


@pytest.mark.parametrize("swapped", [False, True])
def test_service_reads_the_same_qc_off_the_event_loop_as_on_it(monkeypatch, swapped) -> None:
    # The Sample QC frozen into a signed record is the one the checks made on the loop, each
    # genotype parsed anew: every check, verdict and note.
    _patch_ten(monkeypatch, swapped=swapped)
    threaded = asyncio.run(_ten_sample_qc())

    async def _on_the_loop(function, /, *args, **kwargs):
        return function(*args, **kwargs)

    parse = sample_integrity_service._parse_genotype
    monkeypatch.setattr(asyncio, "to_thread", _on_the_loop)
    monkeypatch.setattr(sample_integrity_service, "_parse_genotype", getattr(parse, "__wrapped__", parse))
    inline = asyncio.run(_ten_sample_qc())

    assert _frozen(threaded) == _frozen(inline)
    assert threaded.overall_status == ("fail" if swapped else "pass")
