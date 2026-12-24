"""Two writers of one family never deadlock (real Postgres and ClickHouse).

Every writer that takes two or more of a family's locks takes them in one order
(``docs/database.md``, "The order of a family's locks"). Each case here runs two real writers of
one family that need the same two locks: the first is stopped where it holds one of them, the
second runs until it waits for a lock, then the first goes on. Taken in one order, the first ends,
then the second: neither is ended by Postgres as a deadlock's victim, both changes are stored and
the family's clinical audit chain verifies.

One test is about what an administrator's replacement of the annotation manifest records as
before while a failed import is put back: the manifest the restore put back, not the one the
import had written. The last ones are about a member renamed beside an upload that read its ID:
whichever holds the family's variant-write locks first, no call is stored under an ID no member has.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job
sets it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from importlib import import_module
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import text

from backend.tests.integration._datastores import (
    TRGT_VCF_HEADER,
    admin_account,
    proband_context,
    run_closing_stores,
    trgt_sample_context,
)

pytestmark = pytest.mark.integration

ANALYSIS = "conventional_nipt:ZW1"
SNIFFLES_VCF = (
    "##fileformat=VCFv4.2\n"
    "##source=Sniffles2_2.6.0\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
    "chr1\t1000\tS.DEL.1\tN\t<DEL>\t60\tPASS\tSVTYPE=DEL;SVLEN=-500;END=1500\tGT:GQ:DR:DV\t0/1:60:15:15\n"
)

CLAIR3_VCF = (
    "##fileformat=VCFv4.2\n"
    "##source=Clair3\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
    "chr1\t2000\t.\tA\tG\t60\tPASS\t.\tGT:GQ:DP:AD\t0/1:60:30:15,15\n"
)


@dataclass
class _Family:
    """A family of a proband and both parents, each with a phenotype, made with the Family
    Builder: its ID and UUID, its samples' UUIDs by name, and the administrator who writes it."""

    label: str
    uuid: str
    samples: dict[str, str]
    user: Any
    sm: Any

    def id_of(self, name: str) -> str:
        return f"{self.label}-{name}"

    async def scalar(self, sql: str, **params: Any) -> Any:
        async with self.sm() as session:
            return (await session.execute(text(sql), {"f": self.uuid, **params})).scalar()


def _manual_family(label: str) -> Any:
    """The mother is made first: a statement that writes the samples as they are stored writes them
    in another order than an edit of the members, which writes them by their IDs."""
    from backend.app.schemas import ManualPedFamilyCreate, ManualPedMemberCreate

    father, mother, child = (f"{label}-{name}" for name in ("FATHER", "MOTHER", "PROBAND"))
    return ManualPedFamilyCreate(
        family_id=label,
        members=[
            ManualPedMemberCreate(sample_id=mother, sex="female", clinical_status="unaffected"),
            ManualPedMemberCreate(sample_id=father, sex="male", clinical_status="unaffected"),
            ManualPedMemberCreate(
                sample_id=child, father_id=father, mother_id=mother, sex="female", is_proband=True
            ),
        ],
    )


async def _family(sm: Any) -> _Family:
    from backend.app.services.ped_service import create_manual_family_data

    label = f"LOCKS-{uuid4().hex[:10]}"
    async with sm() as session:
        user = await admin_account(session, label.lower())
        await session.execute(
            text("INSERT INTO hpo_term (hpo_id, label) VALUES ('HP:0001250', 'Seizure') ON CONFLICT (hpo_id) DO NOTHING")
        )
        await session.commit()
        await create_manual_family_data(session, _manual_family(label), False, user)
        rows = (
            await session.execute(
                text(
                    "SELECT f.id::text, s.sample_id, s.id::text FROM families f "
                    "JOIN samples s ON s.family_id = f.id WHERE f.family_id = :label"
                ),
                {"label": label},
            )
        ).all()
        await session.execute(
            text(
                "INSERT INTO individual_hpo (family_id, sample_id, hpo_id, status) "
                "SELECT family_id, id, 'HP:0001250', 'present' FROM samples WHERE family_id = CAST(:f AS uuid)"
            ),
            {"f": rows[0][0]},
        )
        await session.commit()
    samples = {sample_id.removeprefix(f"{label}-"): sample_uuid for _family, sample_id, sample_uuid in rows}
    return _Family(label=label, uuid=rows[0][0], samples=samples, user=user, sm=sm)


# --- the writers: each one whole save, upload or deletion, as its route or the import makes it ---


async def _save_case(family: _Family) -> None:
    from backend.app.schemas import FamilyMetadataUpdate
    from backend.app.services.family_status_service import update_family_metadata_for_user
    from backend.app.services.family_structure_service import get_family_record

    async with family.sm() as session:
        version = (await get_family_record(session, family.label, family.user)).case_version
        await update_family_metadata_for_user(
            session,
            family_id=family.label,
            update=FamilyMetadataUpdate(assigned_to=family.user.id, case_version=version),
            user=family.user,
        )


async def _save_case_of_a_deleted_family(family: _Family) -> None:
    with pytest.raises(HTTPException) as refused:
        await _save_case(family)
    assert refused.value.status_code == 404


async def _edit_member(family: _Family) -> None:
    from backend.app.schemas import FamilyStructureUpdate
    from backend.app.services.family_structure_service import update_family_structure_for_admin

    async with family.sm() as session:
        await update_family_structure_for_admin(
            session,
            family_id=family.label,
            update=FamilyStructureUpdate.model_validate(
                {"members": [{"sample_id": family.id_of("PROBAND"), "clinical_status": "affected"}]}
            ),
            user=family.user,
        )


async def _edit_both_parents(family: _Family) -> None:
    from backend.app.schemas import FamilyStructureUpdate
    from backend.app.services.family_structure_service import update_family_structure_for_admin

    async with family.sm() as session:
        await update_family_structure_for_admin(
            session,
            family_id=family.label,
            update=FamilyStructureUpdate.model_validate(
                {
                    "members": [
                        {"sample_id": family.id_of(name), "clinical_status": "affected"} for name in ("FATHER", "MOTHER")
                    ]
                }
            ),
            user=family.user,
        )


async def _rename(family: _Family, *, name: str = "MOTHER") -> None:
    from backend.app.schemas import FamilyMemberUpdate
    from backend.app.services.family_member_management_service import update_family_member_for_admin

    async with family.sm() as session:
        await update_family_member_for_admin(
            session,
            family_id=family.label,
            sample_id=family.id_of(name),
            update=FamilyMemberUpdate(sample_id=family.id_of(f"{name}2")),
            user=family.user,
        )


async def _rename_in_the_members_editor(family: _Family, *, name: str = "MOTHER", clear: bool = False) -> None:
    from backend.app.schemas import FamilyStructureUpdate
    from backend.app.services.family_member_management_service import update_family_structure_with_renames_for_admin

    async with family.sm() as session:
        await update_family_structure_with_renames_for_admin(
            session,
            family_id=family.label,
            update=FamilyStructureUpdate.model_validate(
                {
                    "clear_existing_genomic_data": clear,
                    "members": [{"sample_id": family.id_of(name), "new_sample_id": family.id_of(f"{name}2")}],
                }
            ),
            user=family.user,
        )


async def _rename_and_clear(family: _Family) -> None:
    await _rename_in_the_members_editor(family, clear=True)


async def _delete_father(family: _Family) -> None:
    from backend.app.services.admin_service import delete_sample_with_data

    async with family.sm() as session:
        await delete_sample_with_data(session, family.id_of("FATHER"), True, user=family.user)


async def _delete_family(family: _Family) -> None:
    from backend.app.services.admin_service import delete_family_with_data

    async with family.sm() as session:
        await delete_family_with_data(session, family.label, True, user=family.user, reason="Made twice")


async def _replace_family(family: _Family) -> None:
    from backend.app.services.ped_service import create_manual_family_data

    async with family.sm() as session:
        await create_manual_family_data(session, _manual_family(family.label), True, family.user)


async def _roll_back_created_family(family: _Family) -> None:
    from backend.app.services.family_package_registration import _delete_family_shell
    from backend.app.services.hpo_phenotype_audit import PACKAGE_IMPORT, PhenotypeImport

    async with family.sm() as session:
        await _delete_family_shell(
            session,
            proband_context(family.uuid, family.label, ""),
            user=family.user,
            phenotype_import=PhenotypeImport(user=family.user, via=PACKAGE_IMPORT, source="/packages/PKG1"),
        )
        await session.commit()


async def _upload_repeats(family: _Family) -> None:
    from backend.app.routers.repeat_expansions import upload_repeat_expansions

    sample = family.id_of("PROBAND")
    vcf = TRGT_VCF_HEADER.format(column=sample) + (
        "chr4\t3074876\t.\tN\t<TR>\t.\t.\tTRID=HD_HTT;END=3074966;MOTIFS=CAG;STRUC=<TR>\tGT:AL:MC\t0/1:69,48:23,16\n"
    )
    async with family.sm() as session:
        await upload_repeat_expansions(
            sample, UploadFile(BytesIO(vcf.encode()), filename="proband.trgt.vcf"), False, session, family.user
        )


async def _import_family_repeats(family: _Family) -> None:
    """A package's one TRGT VCF of the family, its columns in another order than the members'."""
    from backend.app.services.repeat_expansion_pg import ingest_family_trgt_text

    parents = [family.id_of(name) for name in ("MOTHER", "FATHER")]
    call = "chr4\t3074876\t.\tN\t<TR>\t.\t.\tTRID=HD_HTT;END=3074966;MOTIFS=CAG;STRUC=<TR>\tGT:AL:MC"
    async with family.sm() as session:
        await ingest_family_trgt_text(
            session,
            sample_contexts={
                sample: trgt_sample_context(
                    family.samples[sample.removeprefix(f"{family.label}-")], sample, family.uuid, family.label, "unknown"
                )
                for sample in parents
            },
            text_value=TRGT_VCF_HEADER.format(column="\t".join(parents)) + f"{call}\t0/1:69,48:23,16\t0/1:69,48:23,16\n",
            metadata={"filename": "family.trgt.vcf"},
        )


async def _record_package_svs(family: _Family) -> None:
    """What a package's SV dataset of both parents records on their samples, in its files' order."""
    from backend.app.services.family_package_variants import _update_sv_file_metadata

    files = {family.id_of(name): f"{name}.needlr.tsv" for name in ("MOTHER", "FATHER")}
    async with family.sm() as session:
        await _update_sv_file_metadata(
            session,
            family_uuid=family.uuid,
            sample_contexts={
                sample: trgt_sample_context(
                    family.samples[sample.removeprefix(f"{family.label}-")], sample, family.uuid, family.label, "unknown"
                )
                for sample in files
            },
            source="needlr",
            filename=files,
        )


async def _upload_structural_variants(family: _Family) -> None:
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.structural_variant_upload import upload_structural_variant_file

    await ensure_clickhouse_variant_tables("GRCh38")
    sample = family.id_of("PROBAND")
    async with family.sm() as session:
        await upload_structural_variant_file(
            session,
            family_context=proband_context(family.uuid, family.label, str(uuid4()), sample=sample),
            sample_context=trgt_sample_context(
                family.samples["PROBAND"], sample, family.uuid, family.label, "female"
            ),
            file=UploadFile(BytesIO(SNIFFLES_VCF.format(sample=sample).encode()), filename="proband.sniffles.vcf"),
            overwrite=False,
            format_hint="sniffles",
            uploaded_by=family.user,
        )


async def _upload_small_variants(family: _Family) -> None:
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.variant_upload_service import upload_family_small_variant_file

    await ensure_clickhouse_variant_tables("GRCh38")
    sample = family.id_of("PROBAND")
    async with family.sm() as session:
        await upload_family_small_variant_file(
            session,
            context=proband_context(family.uuid, family.label, str(uuid4()), sample=sample),
            sample_contexts={
                sample: trgt_sample_context(
                    family.samples["PROBAND"], sample, family.uuid, family.label, "female"
                )
            },
            file=UploadFile(BytesIO(CLAIR3_VCF.format(sample=sample).encode()), filename="proband.clair3.vcf"),
            overwrite=False,
            format_hint="clair3",
            uploaded_by=family.user,
        )


async def _register_package(family: _Family) -> None:
    """What an import of a conventional-NIPT package of the family writes first: its record."""
    from backend.app.services.family_package_common import PackageManifest
    from backend.app.services.family_package_manifest import _parse_ped_text_strict
    from backend.app.services.family_package_provenance import _register_package_provenance

    sample = family.id_of("PROBAND")
    ped_text = f"{family.label}\t{sample}\t0\t0\t2\t1\n"
    bundle: Any = SimpleNamespace(
        manifest=PackageManifest(
            family_id=family.label,
            analysis_type="conventional_nipt",
            samples={sample: {"assay": "cnipt_cfdna", "assay_panel": "LOWPASS"}},
        ),
        ped=_parse_ped_text_strict(ped_text)[0],
        root=Path("/packages/PKG1"),
        manifest_path=Path("/packages/PKG1/manifest.yaml"),
        ped_path=None,
        manifest_sha256=None,
        kept_manifest_text=None,
        package_fingerprint=None,
        delivery=None,
    )
    async with family.sm() as session:
        await _register_package_provenance(
            session,
            bundle=bundle,
            validation=SimpleNamespace(family_id=family.label, datasets=[]),  # type: ignore[arg-type]
            family_uuid=family.uuid,
            family_identifier=family.label,
            user=family.user,
            import_mode="update",
        )


async def _undo_registration(family: _Family) -> None:
    from backend.app.services.family_package_raw_files import put_back_family_package_record

    async with family.sm() as session:
        await put_back_family_package_record(session, family.uuid, "conventional_nipt")


async def _clear_analysis_records(family: _Family) -> None:
    from backend.app.services.family_package_qc import clear_analysis_import_records

    async with family.sm() as session:
        await clear_analysis_import_records(session, family_uuid=family.uuid, analysis="conventional_nipt")


async def _restore(family: _Family) -> None:
    """The family's Postgres rows put back as they are, as after a failed overwrite."""
    from backend.app.services.hpo_phenotype_audit import PACKAGE_IMPORT, PhenotypeImport
    from backend.app.services.postgres_family_snapshot import (
        restore_family_postgres_state,
        snapshot_family_postgres_state,
    )

    async with family.sm() as session:
        await restore_family_postgres_state(
            session,
            await snapshot_family_postgres_state(session, family.uuid),
            family_identifier=family.label,
            phenotype_import=PhenotypeImport(user=family.user, via=PACKAGE_IMPORT, source="/packages/PKG1"),
        )


async def _save_request(family: _Family) -> None:
    from backend.app.schemas.families import AnalysisRequestUpdate
    from backend.app.services.analysis_request import update_analysis_request_for_user

    async with family.sm() as session:
        await update_analysis_request_for_user(
            session,
            family_id=family.label,
            update=AnalysisRequestUpdate.model_validate({"analysis": None, "request_id": "REQ1", "replaces": None}),
            user=family.user,
        )


async def _save_assessment(family: _Family) -> None:
    from backend.app.schemas import CniptAssessmentUpdate, CniptTargetOut
    from backend.app.services.cnipt_assessment_pg import cnipt_assessment_rows, save_cnipt_assessment

    async with family.sm() as session:
        stored = (await cnipt_assessment_rows(session, family.uuid)).get((family.samples["FATHER"], "21"))
        await save_cnipt_assessment(
            session,
            context=SimpleNamespace(family_uuid=family.uuid, family_id=family.label),  # type: ignore[arg-type]
            analysis=ANALYSIS,
            sample_uuid=family.samples["FATHER"],
            target=CniptTargetOut.model_validate(
                {"target": "21", "verdict": "high_risk", "reasons": ["z 9.0"], "claimed": True, "assessment": None}
            ),
            payload=CniptAssessmentUpdate.model_validate(
                {
                    "sample_id": family.id_of("FATHER"),
                    "target": "21",
                    "assessment": "agreed",
                    "note": f"note {uuid4()}",
                    "expected_updated_at": stored["updated_at"] if stored else None,
                }
            ),
            user=family.user,
        )
        await session.commit()


async def _replace_manifest(family: _Family) -> None:
    from backend.app.services.annotation_manifest_service import set_family_annotation_manifest

    async with family.sm() as session:
        await set_family_annotation_manifest(
            session, family_id=family.label, user=family.user, modules={"vep": {"version": "112"}}
        )


async def _submit(family: _Family) -> None:
    from backend.app.services.signout_submissions import submit_for_signout

    async with family.sm() as session:
        await submit_for_signout(
            session, family_id=family.label, user=family.user, project_id=None, analysis_type=None, notify=lambda _: None
        )


async def _send_back(family: _Family) -> None:
    from backend.app.services.signout_submissions import return_submission

    async with family.sm() as session:
        await return_submission(
            session, family_id=family.label, user=family.user, project_id=None, analysis_type=None,
            reason="Read the coverage again", notify=lambda _: None,
        )


async def _nothing(family: _Family) -> None:
    return None


async def _refused(writer: Callable[[_Family], Awaitable[None]], status: int, family: _Family) -> None:
    with pytest.raises(HTTPException) as refused:
        await writer(family)
    assert refused.value.status_code == status


# --- the race ---


@dataclass(frozen=True)
class _Stop:
    """Where the first writer stops: at a function of a module of the services or routers, before
    it runs or once it has."""

    where: str
    after: bool = False


async def _waits_for_a_lock(sm: Any, writer: asyncio.Task[None]) -> None:
    """Return once a session of this database waits for a lock: ``writer``'s, the only one running."""
    async with sm() as session:
        while not writer.done():
            waiting = (
                await session.execute(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
            ).scalar_one()
            if waiting:
                return
            await session.rollback()
            await asyncio.sleep(0.02)
    await writer
    raise AssertionError("the second writer never waited for the first")


async def _race(
    monkeypatch: pytest.MonkeyPatch,
    family: _Family,
    first: Callable[[_Family], Awaitable[None]],
    stop: _Stop,
    second: Callable[[_Family], Awaitable[None]],
    *,
    second_waits: bool = True,
) -> None:
    """Run ``first`` to ``stop``, ``second`` until it waits for a lock (to its end, when it does
    not wait for one), then both to their ends, which must be the ends of two writers that ran one
    after the other."""
    module_name, name = stop.where.rsplit(".", 1)
    module = import_module(f"backend.app.{module_name}")
    real = getattr(module, name)
    stopped, go_on = asyncio.Event(), asyncio.Event()

    async def _hold() -> None:
        if asyncio.current_task() is first_writer and not stopped.is_set():
            stopped.set()
            await go_on.wait()

    async def _stopping(*args: Any, **kwargs: Any) -> Any:
        if not stop.after:
            await _hold()
        result = await real(*args, **kwargs)
        if stop.after:
            await _hold()
        return result

    monkeypatch.setattr(module, name, _stopping)
    first_writer: asyncio.Task[None] = asyncio.ensure_future(first(family))  # type: ignore[arg-type]
    writers = [first_writer]
    reached = asyncio.create_task(stopped.wait())
    try:
        async with asyncio.timeout(60):
            await asyncio.wait({first_writer, reached}, return_when=asyncio.FIRST_COMPLETED)
            if first_writer.done():
                await first_writer
                raise AssertionError(f"the first writer never came to {stop.where}")
            second_writer: asyncio.Task[None] = asyncio.ensure_future(second(family))  # type: ignore[arg-type]
            writers.append(second_writer)
            if second_waits:
                await _waits_for_a_lock(family.sm, second_writer)
            else:
                await second_writer
            go_on.set()
            ends = await asyncio.gather(*writers, return_exceptions=True)
    finally:
        for task in (reached, *writers):
            task.cancel()
        await asyncio.gather(reached, *writers, return_exceptions=True)
        monkeypatch.setattr(module, name, real)
    assert ends == [None, None]


_SAMPLES = "SELECT count(*) FROM samples WHERE family_id = CAST(:f AS uuid)"
_RENAMED = f"{_SAMPLES} AND sample_id LIKE '%-MOTHER2'"
_FAMILY_ROWS = "SELECT count(*) FROM families WHERE id = CAST(:f AS uuid)"

# (first writer, where it stops, second writer, what is stored before, what is stored after)
_CASES: dict[str, tuple[Any, _Stop, Any, Any, tuple[str, Any]]] = {
    # The family's row and the audit chain: the save of a case writes both, a deletion records its
    # events before it deletes the row.
    "sample_deleted_and_case_saved": (
        _delete_father,
        _Stop("services.admin_service.record_phenotypes_deleted_with_sample", after=True),
        _save_case,
        _nothing,
        (_SAMPLES, 2),
    ),
    "family_deleted_and_case_saved": (
        _delete_family,
        _Stop("services.admin_service.record_phenotypes_deleted_with_family", after=True),
        _save_case_of_a_deleted_family,
        _nothing,
        (_FAMILY_ROWS, 0),
    ),
    # The pedigree lock and the audit chain: an edit writes both, a deletion records the phenotypes
    # that go before the pedigree.
    **{
        f"member_edited_and_{name}": (
            _edit_member,
            _Stop("services.family_structure_service.lock_family_pedigree", after=True),
            deletion,
            _nothing,
            after,
        )
        for name, deletion, after in (
            ("sample_deleted", _delete_father, (_SAMPLES, 2)),
            ("family_deleted", _delete_family, (_FAMILY_ROWS, 0)),
            ("family_replaced", _replace_family, (_FAMILY_ROWS, 0)),
            ("created_family_rolled_back", _roll_back_created_family, (_FAMILY_ROWS, 0)),
        )
    },
    # The family's row and a sample's.
    "repeats_uploaded_and_member_edited": (
        _upload_repeats,
        _Stop("routers.repeat_expansions.record_family_upload", after=True),
        _edit_member,
        _nothing,
        ("SELECT count(*) FROM repeat_expansions WHERE family_id = CAST(:f AS uuid)", 1),
    ),
    "svs_uploaded_and_member_edited": (
        _upload_structural_variants,
        _Stop("services.structural_variant_upload.record_family_upload", after=True),
        _edit_member,
        _nothing,
        ("SELECT count(*) FROM samples WHERE family_id = CAST(:f AS uuid) AND metadata::text LIKE '%proband.sniffles%'", 1),
    ),
    "repeats_uploaded_and_package_registered": (
        _upload_repeats,
        _Stop("routers.repeat_expansions.record_family_upload", after=True),
        _register_package,
        _nothing,
        ("SELECT metadata -> 'analyses' ->> 0 FROM families WHERE id = CAST(:f AS uuid)", "conventional_nipt"),
    ),
    # Two samples' rows, in the file's order and in the members'.
    "family_repeats_imported_and_members_edited": (
        _import_family_repeats,
        _Stop("services.repeat_expansion_pg._update_sample_repeat_file", after=True),
        _edit_both_parents,
        _nothing,
        ("SELECT count(*) FROM repeat_expansions WHERE family_id = CAST(:f AS uuid)", 2),
    ),
    "package_svs_recorded_and_members_edited": (
        _record_package_svs,
        _Stop("services.family_package_variants.record_sample_sv_file", after=True),
        _edit_both_parents,
        _nothing,
        ("SELECT count(*) FROM samples WHERE family_id = CAST(:f AS uuid) AND metadata -> 'sv_files' ? 'needlr'", 2),
    ),
    "members_edited_and_family_restored": (
        _edit_both_parents,
        _Stop("services.family_structure_service._update_member_row", after=True),
        _restore,
        _nothing,
        ("SELECT count(*) FROM individual_hpo WHERE family_id = CAST(:f AS uuid)", 3),
    ),
    # The family holds no run record of the analysis: the clearing writes its samples alone.
    "members_edited_and_analysis_records_cleared": (
        _edit_both_parents,
        _Stop("services.family_structure_service._update_member_row", after=True),
        _clear_analysis_records,
        _nothing,
        (_SAMPLES, 3),
    ),
    **{
        f"package_record_put_back_and_member_{name}": (
            _undo_registration,
            _Stop("services.family_package_raw_files._put_back_sample_keys"),
            rename,
            _register_package,
            (_RENAMED, 1),
        )
        for name, rename in (
            ("renamed", _rename),
            ("renamed_in_the_members_editor", _rename_in_the_members_editor),
        )
    },
    # The variant-write locks and the pedigree lock.
    "sample_deleted_and_member_renamed_with_a_clear": (
        _delete_father,
        _Stop("services.admin_service.lock_family_variant_writes", after=True),
        _rename_and_clear,
        _nothing,
        (_RENAMED, 1),
    ),
    # The audit chain, then a row that references the family.
    "request_saved_and_family_deleted": (
        _save_request,
        _Stop("services.analysis_request.lock_clinical_audit_chain", after=True),
        _delete_family,
        _nothing,
        (_FAMILY_ROWS, 0),
    ),
    # A row of the family's and the audit chain: a save changes the row and records it, a deletion
    # records its events before its cascade reaches the row.
    "assessment_saved_and_family_deleted": (
        _save_assessment,
        _Stop("services.cnipt_assessment_pg.record_clinical_event"),
        _delete_family,
        _save_assessment,
        (_FAMILY_ROWS, 0),
    ),
    "assessment_saved_and_sample_deleted": (
        _save_assessment,
        _Stop("services.cnipt_assessment_pg.record_clinical_event"),
        _delete_father,
        _save_assessment,
        (_SAMPLES, 2),
    ),
    "manifest_replaced_and_family_deleted": (
        _replace_manifest,
        _Stop("services.annotation_manifest_service.record_clinical_event"),
        _delete_family,
        _replace_manifest,
        (_FAMILY_ROWS, 0),
    ),
    "submitted_again_and_family_deleted": (
        _submit,
        _Stop("services.signout_submissions.record_clinical_event"),
        _delete_family,
        _submit,
        (_FAMILY_ROWS, 0),
    ),
    "sent_back_and_family_deleted": (
        _send_back,
        _Stop("services.signout_submissions.record_clinical_event"),
        _delete_family,
        _submit,
        (_FAMILY_ROWS, 0),
    ),
}


@pytest.mark.parametrize("case", _CASES)
def test_two_writers_of_a_family_end_one_after_the_other(case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import SignoutPreviewOut
    from backend.app.services import signout_submissions
    from backend.app.services.clinical_audit_service import verify_clinical_audit_chain

    first, stop, second, prepare, (stored, expected) = _CASES[case]

    async def _no_concerns(*_args: Any, **_kwargs: Any) -> SignoutPreviewOut:
        return SignoutPreviewOut(analysis_type=None, concerns=[])

    # What a submission's sign-out would have to acknowledge: read from the whole report.
    monkeypatch.setattr(signout_submissions, "_preview", _no_concerns)

    async def _run() -> None:
        family = await _family(get_postgres_sessionmaker())
        await prepare(family)
        await _race(monkeypatch, family, first, stop, second)
        assert await family.scalar(stored) == expected
        async with family.sm() as session:
            chain = await verify_clinical_audit_chain(session, family.label)
        assert chain.verified, chain

    run_closing_stores(_run, init_schema=True)


def test_a_manifest_replaced_during_a_restore_records_what_the_restore_put_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.annotation_manifest_service import merge_vcf_header_provenance
    from backend.app.services.hpo_phenotype_audit import PACKAGE_IMPORT, PhenotypeImport
    from backend.app.services.postgres_family_snapshot import (
        restore_family_postgres_state,
        snapshot_family_postgres_state,
    )

    async def _import_vep(family: _Family, version: str) -> None:
        async with family.sm() as session:
            await merge_vcf_header_provenance(
                session, family_uuid=family.uuid, assembly_id=None, modules={"vep": {"version": version}},
                analysis="unspecified", modality="snv",
            )
            await session.commit()

    async def _run() -> None:
        family = await _family(get_postgres_sessionmaker())
        await _import_vep(family, "110")
        async with family.sm() as session:
            snapshot = await snapshot_family_postgres_state(session, family.uuid)
        await _import_vep(family, "111")

        async def _restore(_family: _Family) -> None:
            async with family.sm() as session:
                await restore_family_postgres_state(
                    session,
                    snapshot,
                    family_identifier=family.label,
                    phenotype_import=PhenotypeImport(user=family.user, via=PACKAGE_IMPORT, source="/packages/PKG1"),
                )

        # The restore has written every table, and has not committed.
        await _race(
            monkeypatch,
            family,
            _restore,
            _Stop("services.postgres_family_snapshot.family_phenotype_states"),
            _replace_manifest,
        )
        recorded = await family.scalar(
            "SELECT before -> 'modules' -> 'vep' ->> 'version' FROM clinical_audit_events "
            "WHERE family_id = CAST(:f AS uuid) AND action = 'annotation_manifest'"
        )
        assert recorded == "110"

    run_closing_stores(_run, init_schema=True)


_UPLOADS = {
    "svs": (_upload_structural_variants, "services.structural_variant_upload.lock_family_variant_writes"),
    "small_variants": (_upload_small_variants, "services.variant_upload_service.lock_family_variant_writes"),
}
_PROBAND_RENAMES = {
    "in_a_member_edit": partial(_rename, name="PROBAND"),
    "in_the_members_editor": partial(_rename_in_the_members_editor, name="PROBAND"),
}


async def _samples_with_calls(family: _Family) -> set[str]:
    """The sample IDs the family's stored calls name, small variants and SVs."""
    from backend.app.services.clickhouse_variant_storage import (
        family_small_variant_call_samples,
        fetch_family_structural_variant_rows,
    )

    small = await family_small_variant_call_samples("GRCh38", family.uuid, source="clair3")
    structural = await fetch_family_structural_variant_rows("GRCh38", family.uuid)
    return set(small) | {call.sample for row in structural for call in row.record.calls}


@pytest.mark.parametrize("rename", _PROBAND_RENAMES)
@pytest.mark.parametrize("upload", _UPLOADS)
@pytest.mark.parametrize("first", ["upload", "rename"])
def test_a_rename_beside_an_upload_leaves_no_call_under_an_id_no_member_has(
    first: str, upload: str, rename: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker

    write, its_lock = _UPLOADS[upload]
    rename_proband = _PROBAND_RENAMES[rename]

    async def _run() -> None:
        family = await _family(get_postgres_sessionmaker())
        if first == "upload":
            # The upload has read the member's ID and stored no call yet: the rename would find none.
            await _race(
                monkeypatch, family, write, _Stop(its_lock, after=True),
                partial(_refused, rename_proband, 409), second_waits=False,
            )
            member, with_calls = "PROBAND", {family.id_of("PROBAND")}
        else:
            # The upload reads the member's ID before the rename commits, then waits for its locks.
            await _race(
                monkeypatch, family, rename_proband,
                _Stop("services.family_member_management_service._rename_member", after=True),
                partial(_refused, write, 404),
            )
            member, with_calls = "PROBAND2", set()
        assert await family.scalar(
            "SELECT sample_id FROM samples WHERE id = CAST(:s AS uuid)", s=family.samples["PROBAND"]
        ) == family.id_of(member)
        assert await _samples_with_calls(family) == with_calls

    run_closing_stores(_run, init_schema=True)


def test_a_member_edit_that_keeps_the_id_is_made_while_the_family_is_written() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.schemas import FamilyMemberUpdate
    from backend.app.services.family_member_management_service import update_family_member_for_admin
    from backend.app.services.family_variant_write_lock import VARIANT_TYPES, lock_family_variant_writes

    async def _run() -> None:
        family = await _family(get_postgres_sessionmaker())
        proband = family.id_of("PROBAND")
        async with family.sm() as importing, family.sm() as session:
            await lock_family_variant_writes(importing, family.uuid, VARIANT_TYPES)
            async with asyncio.timeout(30):
                await update_family_member_for_admin(
                    session,
                    family_id=family.label,
                    sample_id=proband,
                    update=FamilyMemberUpdate(sample_id=proband.lower(), clinical_status="affected"),
                    user=family.user,
                )
        assert await family.scalar(
            "SELECT sample_id FROM samples WHERE id = CAST(:s AS uuid)", s=family.samples["PROBAND"]
        ) == proband

    run_closing_stores(_run, init_schema=True)
