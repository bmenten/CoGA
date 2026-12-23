"""What a package import that stops part-way leaves behind, in real Postgres.

An import records its entry in ``families.metadata.import_unfinished`` before its first
write of the family, records there each dataset it finishes, and removes the entry when it
ends: with the ``import_incomplete`` flag (failed), alone (put back), or with the flag's
clear (completed), which also removes an earlier import's entry it completed. A job whose
worker stopped is claimed again only if its import had written nothing (``validating``);
one that was ``running`` is ended ``failed``, interrupted, and keeps its record. This
drives the real statements against the real schema:

- the entry is written and rewritten without touching the family's other metadata or
  another import's entry; a value in a shape no writer writes is never read: the sign-out
  reader raises on it and a clear leaves it as stored;
- the flag, the end of a put-back import and the clear remove what they should and keep
  the rest; the map goes once it is empty; the sign-out reader reads what they leave;
- after a failed overwrite whose restore failed part-way, the import's entry stays, naming
  every dataset the family's imports recorded (``imported_scopes``) besides its own, and
  goes only once each has been imported again with overwrite; a refused restore swaps the
  entry for the flag; the entry lists the data of every active member of the family, those of
  its other analyses too, and none of an inactive member;
- a single-file upload's record is written in the upload's transaction and takes turns
  with an import's bookkeeping on the family row, so neither loses the other's; the entry
  of a restore that failed part-way names what uploads brought, and only an upload with
  overwrite strikes it off;
- the pipeline parameters an import records are set without writing back a stale copy of
  the metadata;
- of three stale jobs, the one that was running is ended (its log kept, a line added), the
  validating one is claimed again (its log kept, a line added), the queued one is claimed;
  a running job whose heartbeat is fresh is left alone, and only the job's
  worker can beat its heartbeat;
- the heartbeat is stamped, and its age judged, by the database's clock: with this host's
  clock an hour ahead, a job whose heartbeat is nine minutes old is left alone and one
  eleven minutes old is ended, at the database's time; a beat and a progress update stamp
  the database's time, and an update the job's worker no longer holds changes nothing and
  says so.

The e2e tests (test_e2e_import_crash_leaves_family_marked.py,
test_e2e_import_stale_heartbeat.py) run the whole path. Skipped unless
``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import text

from backend.app.services.signout_scope import WHOLE_FAMILY
from backend.tests.integration._datastores import run_closing_stores
from backend.tests._signed_record_fixture import json_of

pytestmark = pytest.mark.integration


async def _metadata(session, family_uuid: str) -> dict:
    return (
        await session.execute(
            text("SELECT metadata FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid}
        )
    ).scalar_one()


def test_the_unfinished_import_entries_are_written_and_removed_as_documented() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import signout_import_state
    from backend.app.services.family_package_qc import record_family_pipeline_metadata
    from backend.app.services.family_package_registration import (
        _clear_family_import_incomplete,
        _flag_family_import_incomplete,
    )
    from backend.app.services.family_package_flags import ImportMark, ImportMarkShapeError
    from backend.app.services.family_package_marks import (
        _end_family_import_unfinished,
        _end_import_failed_before_datasets,
        _mark_family_import_unfinished,
    )

    label = f"import-crash-{uuid4()}"
    # What an overwrite of each dataset replaces (dataset_scopes): the SNV dataset's callset,
    # `auto` as it resolved.
    scopes = {
        "snv": {"source": "clair3", "samples": None},
        "coverage": {"source": None, "samples": ["S1"]},
        "haplotypes": {"source": None, "samples": None},
    }

    def mark(*datasets: str) -> ImportMark:
        return ImportMark.begin(
            analysis_type="unspecified",
            job_id=str(uuid4()), datasets=datasets, scopes={name: scopes[name] for name in datasets}
        )

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            family_uuid = (
                await s.execute(
                    text(
                        "INSERT INTO families (family_id, metadata) "
                        "VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text"
                    ),
                    {"f": label, "m": json.dumps({"qc_profile": "short_read_wgs"})},
                )
            ).scalar_one()
            await s.commit()
        context = SimpleNamespace(family_uuid=family_uuid, family_id=label)
        first = mark("snv", "coverage")
        second = mark("haplotypes")

        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=first)
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=second)
            await _mark_family_import_unfinished(
                s, family_uuid=family_uuid, mark=first, finished=["snv"]
            )
            metadata = await _metadata(s, family_uuid)
        assert metadata["qc_profile"] == "short_read_wgs", "the other keys stay"
        assert metadata["import_unfinished"] == {
            first.key: first.entry(["snv"]),
            second.key: second.entry(),
        }

        # The pipeline parameters an import records leave the import state as it is.
        async with sm() as s:
            await record_family_pipeline_metadata(
                s, family_uuid=family_uuid, analysis="long_read_wgs", parameters={"genome": "GRCh38"}
            )
            metadata = await _metadata(s, family_uuid)
        assert metadata["pipeline"] == {"long_read_wgs": {"genome": "GRCh38"}}
        assert set(metadata["import_unfinished"]) == {first.key, second.key}

        # The sign-out reads them, sorted and normalized.
        async with sm() as s:
            state = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert state[first.key] == {
            "job_id": first.job_id,
            "at": first.at,
            "analysis_type": "unspecified",
            "datasets": ["coverage", "snv"],
            "finished_datasets": ["snv"],
            "whole_family": False,
        }

        # A failed import: the flag set and its own entry gone, in one statement.
        async with sm() as s:
            await _flag_family_import_incomplete(
                s,
                context,
                analysis_type="unspecified",
                failed_datasets=["coverage"],
                imported_datasets=["snv"],
                job_id=first.job_id,
                import_key=first.key,
                scopes=first.scopes,
            )
            metadata = await _metadata(s, family_uuid)
        assert metadata["import_incomplete"]["failed_datasets"] == ["coverage"]
        assert set(metadata["import_unfinished"]) == {second.key}

        # Without a key the flag leaves the entries alone; the end of an import with no
        # entry changes nothing.
        async with sm() as s:
            await _flag_family_import_incomplete(
                s, context, analysis_type="unspecified", failed_datasets=["coverage"], imported_datasets=[], scopes=first.scopes
            )
            await _end_family_import_unfinished(s, context, import_key="no-such-import")
            metadata = await _metadata(s, family_uuid)
        assert set(metadata["import_unfinished"]) == {second.key}

        # The last entry gone, the map goes with it.
        async with sm() as s:
            await _end_family_import_unfinished(s, context, import_key=second.key)
            metadata = await _metadata(s, family_uuid)
        assert "import_unfinished" not in metadata
        assert metadata["import_incomplete"], "the end of a put-back import keeps the flag"

        # A value in a shape no writer writes is never read: the sign-out reader raises on it,
        # so the sign-out fails, and a completed import cannot clear it: it stays as stored.
        async with sm() as s:
            await s.execute(
                text(
                    "UPDATE families SET metadata = jsonb_set(metadata, '{import_unfinished}', "
                    "'\"garbage\"') WHERE id = CAST(:f AS uuid)"
                ),
                {"f": family_uuid},
            )
            await s.commit()
            with pytest.raises(ImportMarkShapeError):
                json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
            assert await _clear_family_import_incomplete(s, context, analysis_type="unspecified") is None
            metadata = await _metadata(s, family_uuid)
            assert metadata["import_unfinished"] == "garbage" and metadata["import_incomplete"]
            # Removed by hand, the next import's entry is written as usual.
            await s.execute(
                text("UPDATE families SET metadata = metadata - 'import_unfinished' WHERE id = CAST(:f AS uuid)"),
                {"f": family_uuid},
            )
            await s.commit()
            own = mark("snv")
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=own)
            metadata = await _metadata(s, family_uuid)
        assert metadata["import_unfinished"] == {own.key: own.entry()}

        # A completed overwrite of snv and coverage: its own entry goes, and so does the
        # stopped import it completed; one it did not (haplotypes) stays, and the flag is
        # cleared.
        covered = mark("snv", "coverage")
        other = mark("haplotypes", "snv")
        async with sm() as s:
            await _mark_family_import_unfinished(
                s, family_uuid=family_uuid, mark=covered, finished=["snv"]
            )
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=other)
            overwritten = {"snv": scopes["snv"], "coverage": scopes["coverage"]}
            left = await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", import_key=own.key, rewritten=overwritten, imported=overwritten
            )
            metadata = await _metadata(s, family_uuid)
        assert left is not None
        assert set(left.unfinished) == {other.key}
        assert metadata["import_unfinished"] == {other.key: other.entry()}
        # It imported coverage again, the dataset the flag names as failed.
        assert "import_incomplete" not in metadata and left.failures.failed == {}

        # One that imports haplotypes and snv completes the other stopped import, the last
        # entry: the map goes with it.
        async with sm() as s:
            left = await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", rewritten={"snv": scopes["snv"], "haplotypes": scopes["haplotypes"]}
            )
            metadata = await _metadata(s, family_uuid)
            state = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert left is not None and left.unfinished == {}
        assert "import_unfinished" not in metadata and state == {}
        assert metadata["qc_profile"] == "short_read_wgs"

        # An import that failed after marking the family and before its first dataset:
        # its entry becomes the flag, naming its datasets as failed; one that never marked
        # the family changes nothing.
        failed_early = mark("snv", "coverage")
        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=failed_early)
            assert await _end_import_failed_before_datasets(s, family_id=label, mark=failed_early)
            assert not await _end_import_failed_before_datasets(s, family_id=label, mark=mark("snv"))
            metadata = await _metadata(s, family_uuid)
        assert "import_unfinished" not in metadata
        assert metadata["import_incomplete"]["failed_datasets"] == ["coverage", "snv"]
        assert metadata["import_incomplete"]["imported_datasets"] == []
        assert metadata["import_incomplete"]["job_id"] == failed_early.job_id

        # A later failure keeps these, each with its job; a completed import that imports
        # some of them again leaves the others flagged, and the last one's import clears it.
        later = mark("haplotypes")
        async with sm() as s:
            await _flag_family_import_incomplete(
                s,
                context,
                analysis_type="unspecified",
                failed_datasets=["haplotypes"],
                imported_datasets=[],
                job_id=later.job_id,
                scopes=later.scopes,
            )
            flag = (await _metadata(s, family_uuid))["import_incomplete"]
        assert flag["failed_datasets"] == ["coverage", "haplotypes", "snv"]
        assert flag["failed_jobs"] == {
            "coverage": failed_early.job_id,
            "haplotypes": later.job_id,
            "snv": failed_early.job_id,
        }
        async with sm() as s:
            left = await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", imported={"snv": scopes["snv"], "coverage": {"source": None, "samples": []}}
            )
            flag = (await _metadata(s, family_uuid))["import_incomplete"]
        # coverage came back for fewer samples than failed: still flagged.
        assert left is not None and set(left.failures.failed) == {"coverage", "haplotypes"}
        assert flag["failed_datasets"] == ["coverage", "haplotypes"]
        async with sm() as s:
            await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", imported={"coverage": scopes["coverage"], "haplotypes": scopes["haplotypes"]}
            )
            assert "import_incomplete" not in await _metadata(s, family_uuid)

        async with sm() as s:
            await s.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
            await s.commit()

    run_closing_stores(scenario, init_schema=True)


def test_a_restore_that_did_not_finish_marks_the_family_until_it_is_imported_again_in_full() -> None:
    # A failed overwrite's restore rewrites every table's rows of the family,
    # whichever import wrote them: one that fails part-way keeps the import's entry, naming
    # every dataset of the family, until each has been imported again with overwrite.
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import signout_import_state
    from backend.app.services.family_package_registration import (
        _clear_family_import_incomplete,
        _flag_family_import_incomplete,
        _flag_family_restore_failed,
        _mark_family_import_restoring,
    )
    from backend.app.services.family_package_flags import ImportMark
    from backend.app.services.family_package_marks import _mark_family_import_unfinished

    label = f"import-restore-{uuid4()}"
    scopes = {
        "snv": {"source": "clair3", "samples": None},
        "coverage": {"source": None, "samples": ["S1"]},
        "sv_needlr": {"source": None, "samples": None},
    }

    def mark(*datasets: str) -> ImportMark:
        return ImportMark.begin(
            analysis_type="unspecified",
            job_id=str(uuid4()), datasets=datasets, scopes={name: scopes[name] for name in datasets}
        )

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            family_uuid = (
                await s.execute(
                    text(
                        "INSERT INTO families (family_id, metadata) "
                        "VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text"
                    ),
                    {"f": label, "m": json.dumps({"qc_profile": "short_read_wgs"})},
                )
            ).scalar_one()
            await s.commit()
        context = SimpleNamespace(family_uuid=family_uuid, family_id=label)

        # An import of the SV calls (another package) completed: the family records them.
        async with sm() as s:
            await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", imported={"sv_needlr": scopes["sv_needlr"]}
            )
            metadata = await _metadata(s, family_uuid)
        assert metadata["imported_scopes"] == {"sv_needlr": [scopes["sv_needlr"]]}
        assert metadata["qc_profile"] == "short_read_wgs", "the other keys stay"

        # An overwrite of snv and coverage failed; before its restore, its entry names every
        # dataset of the family, none finished.
        own = mark("snv", "coverage")
        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=own, finished=["snv"])
            await _mark_family_import_restoring(s, context, own)
            entry = (await _metadata(s, family_uuid))["import_unfinished"][own.key]
        assert (entry["datasets"], entry["finished_datasets"]) == (["coverage", "snv", "sv_needlr"], [])
        assert entry["whole_family"] == [
            {"dataset": "coverage", "scope": scopes["coverage"]},
            {"dataset": "snv", "scope": scopes["snv"]},
            {"dataset": "sv_needlr", "scope": scopes["sv_needlr"]},
        ]

        # The restore failed part-way: the flag names the import's datasets, and the entry
        # stays, in one statement.
        async with sm() as s:
            listed = await _flag_family_restore_failed(
                s,
                context,
                failed_datasets=["coverage", "snv"],
                job_id=own.job_id,
                mark=own,
                scopes=own.scopes,
            )
            metadata = await _metadata(s, family_uuid)
            flag = json_of(await signout_import_state.import_incomplete_state(s, family_uuid, WHOLE_FAMILY))
            unfinished = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert listed == ["coverage", "snv", "sv_needlr"]
        assert metadata["import_incomplete"]["failed_datasets"] == ["coverage", "snv"]
        assert metadata["import_incomplete"]["imported_datasets"] == []
        assert flag is not None and flag["failed_datasets"] == ["coverage", "snv"]
        assert unfinished == {
            own.key: {
                "job_id": own.job_id,
                "at": own.at,
                "analysis_type": "unspecified",
                "datasets": ["coverage", "snv", "sv_needlr"],
                "finished_datasets": [],
                "whole_family": True,
            }
        }

        # The datasets that failed, imported again with overwrite: the flag goes, and the
        # entry keeps the SV calls.
        async with sm() as s:
            again = {"snv": scopes["snv"], "coverage": scopes["coverage"]}
            left = await _clear_family_import_incomplete(s, context, analysis_type="unspecified", rewritten=again, imported=again)
            metadata = await _metadata(s, family_uuid)
            unfinished = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert left is not None and set(left.unfinished) == {own.key}
        assert "import_incomplete" not in metadata
        assert unfinished[own.key]["datasets"] == ["sv_needlr"]
        assert metadata["import_unfinished"][own.key]["whole_family"] == [
            {"dataset": "sv_needlr", "scope": scopes["sv_needlr"]}
        ]

        # An update of the SV calls replaces nothing: the entry stays.
        async with sm() as s:
            await _clear_family_import_incomplete(
                s, context, analysis_type="unspecified", rewritten={}, imported={"sv_needlr": scopes["sv_needlr"]}
            )
            assert own.key in (await _metadata(s, family_uuid))["import_unfinished"]

        # The SV calls imported again with overwrite: the family is complete.
        async with sm() as s:
            sv = {"sv_needlr": scopes["sv_needlr"]}
            left = await _clear_family_import_incomplete(s, context, analysis_type="unspecified", rewritten=sv, imported=sv)
            metadata = await _metadata(s, family_uuid)
            unfinished = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert left is not None and left.unfinished == {}
        assert "import_unfinished" not in metadata and unfinished == {}
        assert metadata["imported_scopes"] == {
            "coverage": [scopes["coverage"]],
            "snv": [scopes["snv"]],
            "sv_needlr": [scopes["sv_needlr"]],
        }

        # A restore refused before its first delete removes the entry with its flag: it
        # deleted nothing.
        refused = mark("snv")
        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=refused)
            await _mark_family_import_restoring(s, context, refused)
            await _flag_family_import_incomplete(
                s,
                context,
                analysis_type="unspecified",
                failed_datasets=["snv"],
                imported_datasets=[],
                job_id=refused.job_id,
                import_key=refused.key,
                scopes=refused.scopes,
            )
            metadata = await _metadata(s, family_uuid)
        assert "import_unfinished" not in metadata
        assert metadata["import_incomplete"]["failed_datasets"] == ["snv"]

        async with sm() as s:
            await s.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
            await s.commit()

    run_closing_stores(scenario, init_schema=True)


def test_a_restore_that_did_not_finish_lists_the_data_of_every_active_member() -> None:
    # The family holds two analyses: the other's members (FATHER1, PLASMA1) and this package's
    # (CNIPT1), and a member made inactive (OLD1). The entry a restore that failed part-way leaves
    # lists every active member's data, read from the family's members, not the package's alone.
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.family_package_registration import (
        _clear_family_import_incomplete,
        _flag_family_restore_failed,
    )
    from backend.app.services.family_package_flags import ImportMark
    from backend.app.services.family_package_marks import _mark_family_import_unfinished

    label = f"import-restore-members-{uuid4()}"
    suffix = uuid4().hex[:8].upper()
    members = {f"FATHER1-{suffix}": True, f"PLASMA1-{suffix}": True, f"CNIPT1-{suffix}": True, f"OLD1-{suffix}": False}
    father, plasma, cnipt, old = members

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            family_uuid = (
                await s.execute(
                    text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": label}
                )
            ).scalar_one()
            for sample_id, active in members.items():
                sample_uuid = (
                    await s.execute(
                        text(
                            "INSERT INTO samples (sample_id, family_id, sex) "
                            "VALUES (:s, CAST(:f AS uuid), 'und') RETURNING id::text"
                        ),
                        {"s": sample_id, "f": family_uuid},
                    )
                ).scalar_one()
                await s.execute(
                    text(
                        "INSERT INTO family_members (family_id, sample_id, role, active) "
                        "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), 'relative', :active)"
                    ),
                    {"f": family_uuid, "s": sample_uuid, "active": active},
                )
            await s.commit()
        context = SimpleNamespace(family_uuid=family_uuid, family_id=label)
        coverage = [{"source": None, "samples": [sample]} for sample in (father, plasma, old)]
        async with sm() as s:
            await _clear_family_import_incomplete(
                s,
                context,
                analysis_type="monogenic_nipt",
                imported={"coverage": {"source": None, "samples": [father, plasma, old]}},
            )
        own = ImportMark.begin(
            analysis_type="conventional_nipt",
            job_id=str(uuid4()),
            datasets=["ccnv"],
            scopes={"ccnv": {"source": "ccnv", "samples": [cnipt]}},
        )
        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=own)
            listed = await _flag_family_restore_failed(
                s, context, failed_datasets=["ccnv"], job_id=own.job_id, mark=own, scopes=own.scopes
            )
            metadata = await _metadata(s, family_uuid)
        assert listed == ["ccnv", "coverage"]
        assert metadata["import_unfinished"][own.key]["whole_family"] == [
            {"dataset": "ccnv", "scope": {"source": "ccnv", "samples": [cnipt]}},
            *({"dataset": "coverage", "scope": scope} for scope in sorted(coverage[:2], key=json.dumps)),
        ]

        async with sm() as s:
            await s.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
            await s.commit()

    run_closing_stores(scenario, init_schema=True)


def test_an_upload_records_what_it_brought_and_brings_it_again_with_overwrite() -> None:
    # A single-file upload's record, in the upload's transaction: what it brought
    # is added to imported_scopes, so a restore that fails part-way names it, and an upload
    # with overwrite strikes it off that entry; the record and a package import's
    # bookkeeping take turns on the family row, so neither loses the other's. An upload of
    # data Postgres alone holds (the repeat calls) is not named: the restore puts Postgres
    # back whole or not at all.
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import signout_import_state
    from backend.app.services.family_package_registration import (
        _clear_family_import_incomplete,
        _flag_family_restore_failed,
        _mark_family_import_restoring,
    )
    from backend.app.services.family_package_flags import ImportMark
    from backend.app.services.family_package_marks import (
        _mark_family_import_unfinished,
        interval_track_upload_scope,
        record_family_upload,
        repeat_upload_scope,
        structural_variant_upload_scope,
    )

    label = f"import-upload-{uuid4()}"
    snv = {"source": "clair3", "samples": None}
    sv_dataset, sv_scope = structural_variant_upload_scope("sniffles", "S1")
    bed_dataset, bed_scope = interval_track_upload_scope("wisecondorx", "S1")
    repeat_dataset, repeat_scope = repeat_upload_scope("S1")

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            family_uuid = (
                await s.execute(
                    text(
                        "INSERT INTO families (family_id, metadata) "
                        "VALUES (:f, CAST(:m AS jsonb)) RETURNING id::text"
                    ),
                    {"f": label, "m": json.dumps({"qc_profile": "short_read_wgs"})},
                )
            ).scalar_one()
            await s.commit()
        context = SimpleNamespace(family_uuid=family_uuid, family_id=label)

        # The upload's record joins its transaction: another session sees it only once the
        # upload commits.
        async with sm() as upload:
            await record_family_upload(
                upload, family_uuid=family_uuid, dataset=sv_dataset, scope=sv_scope, overwrite=False
            )
            async with sm() as other:
                assert "imported_scopes" not in await _metadata(other, family_uuid)
            await upload.commit()
            metadata = await _metadata(upload, family_uuid)
        assert metadata["imported_scopes"] == {"sv_sniffles": [sv_scope]}
        assert metadata["qc_profile"] == "short_read_wgs", "the other keys stay"

        # A package import of the small variants takes its turn on the row while an upload's
        # record has not committed, and adds to what it wrote: nothing is lost.
        async with sm() as upload:
            await record_family_upload(
                upload, family_uuid=family_uuid, dataset=sv_dataset, scope=sv_scope, overwrite=False
            )
            async with sm() as package:
                clear = asyncio.create_task(
                    _clear_family_import_incomplete(package, context, analysis_type="unspecified", imported={"snv": snv})
                )
                done, _pending = await asyncio.wait({clear}, timeout=0.5)
                assert not done, "the import's bookkeeping waits for the upload's record"
                await upload.commit()
                assert await clear is not None
        # ... and the other way round: the record waits for the import's locked read.
        async with sm() as package:
            await package.execute(
                text("SELECT 1 FROM families WHERE id = CAST(:f AS uuid) FOR UPDATE"), {"f": family_uuid}
            )
            async with sm() as upload:
                record = asyncio.create_task(
                    record_family_upload(
                        upload,
                        family_uuid=family_uuid,
                        dataset=bed_dataset,
                        scope=bed_scope,
                        overwrite=False,
                    )
                )
                done, _pending = await asyncio.wait({record}, timeout=0.5)
                assert not done, "the upload's record waits for the import's locked read"
                await package.execute(
                    text(
                        "UPDATE families SET metadata = jsonb_set(metadata, '{imported_scopes,coverage}', "
                        "CAST(:c AS jsonb)) WHERE id = CAST(:f AS uuid)"
                    ),
                    {"f": family_uuid, "c": json.dumps([{"source": None, "samples": ["S1"]}])},
                )
                await package.commit()
                await record
                await upload.commit()
            metadata = await _metadata(package, family_uuid)
        assert sorted(metadata["imported_scopes"]) == ["bed_wisecondorx", "coverage", "snv", "sv_sniffles"]

        # An upload of the repeat calls, which Postgres alone holds, is recorded as well.
        async with sm() as s:
            await record_family_upload(
                s, family_uuid=family_uuid, dataset=repeat_dataset, scope=repeat_scope, overwrite=False
            )
            await s.commit()
            assert repeat_dataset in (await _metadata(s, family_uuid))["imported_scopes"]

        # An overwrite of the small variants fails, and its restore fails part-way: its entry
        # names the uploaded SV calls and track besides what the imports recorded, and not the
        # uploaded repeat calls.
        own = ImportMark.begin(analysis_type="unspecified", job_id=str(uuid4()), datasets=["snv"], scopes={"snv": snv})
        async with sm() as s:
            await _mark_family_import_unfinished(s, family_uuid=family_uuid, mark=own)
            await _mark_family_import_restoring(s, context, own)
            listed = await _flag_family_restore_failed(
                s,
                context,
                failed_datasets=["snv"],
                job_id=own.job_id,
                mark=own,
                scopes=own.scopes,
            )
        assert listed == ["bed_wisecondorx", "coverage", "snv", "sv_sniffles"]

        # The package's datasets imported again with overwrite: the uploads' data is still
        # to bring again.
        async with sm() as s:
            again = {"snv": snv, "coverage": {"source": None, "samples": ["S1"]}}
            await _clear_family_import_incomplete(s, context, analysis_type="unspecified", rewritten=again, imported=again)
            unfinished = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert unfinished[own.key]["datasets"] == ["bed_wisecondorx", "sv_sniffles"]

        # An upload without overwrite strikes nothing off; one with overwrite strikes off what
        # it brought, and the last one the entry.
        async with sm() as s:
            await record_family_upload(
                s, family_uuid=family_uuid, dataset=sv_dataset, scope=sv_scope, overwrite=False
            )
            await s.commit()
            assert (json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY)))[own.key]["datasets"] == [
                "bed_wisecondorx",
                "sv_sniffles",
            ]
            await record_family_upload(
                s, family_uuid=family_uuid, dataset=sv_dataset, scope=sv_scope, overwrite=True
            )
            await s.commit()
            assert (json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY)))[own.key]["datasets"] == [
                "bed_wisecondorx"
            ]
            await record_family_upload(
                s, family_uuid=family_uuid, dataset=bed_dataset, scope=bed_scope, overwrite=True
            )
            await s.commit()
            metadata = await _metadata(s, family_uuid)
            unfinished = json_of(await signout_import_state.import_unfinished_state(s, family_uuid, WHOLE_FAMILY))
        assert "import_unfinished" not in metadata and unfinished == {}
        assert "import_incomplete" not in metadata
        assert metadata["qc_profile"] == "short_read_wgs"

        async with sm() as s:
            await s.execute(text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": family_uuid})
            await s.commit()

    run_closing_stores(scenario, init_schema=True)


def test_a_stale_job_is_run_again_only_if_its_import_had_written_nothing() -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services.family_package_jobs import (
        FAMILY_IMPORT_INTERRUPTED_ERROR,
        _beat_family_import_job,
        claim_next_family_import_job,
    )

    now = datetime.now(timezone.utc)
    stale = now - timedelta(hours=1)
    # Older than any job a real run queues, so the claim reaches these first.
    long_ago = datetime(1990, 1, 1, tzinfo=timezone.utc)
    jobs = {
        "running": {"status": "running", "heartbeat_at": stale, "logs": ["Registering family metadata."]},
        "validating": {"status": "validating", "heartbeat_at": stale, "logs": ["Validated package path."]},
        "queued": {"status": "queued", "heartbeat_at": None, "logs": []},
        "live": {"status": "running", "heartbeat_at": now, "logs": ["Dataset snv: imported."]},
    }
    worker = f"w-{uuid4().hex[:8]}"

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        async with sm() as s:
            for offset, (name, job) in enumerate(jobs.items()):
                job["id"] = (
                    await s.execute(
                        text(
                            """
                            INSERT INTO family_import_jobs (
                                submitted_path, family_id, status, worker_id, requested_by,
                                requested_at, started_at, heartbeat_at, logs, dataset_summaries
                            )
                            VALUES (
                                :path, :family, :status, :worker, 'admin@example.com',
                                :requested_at, :requested_at, :heartbeat_at,
                                CAST(:logs AS jsonb), CAST(:summaries AS jsonb)
                            )
                            RETURNING id::text
                            """
                        ),
                        {
                            "path": f"/data/families/IMPORT_CRASH_{name}",
                            "family": "IMPORT_CRASH" if job["status"] == "running" else None,
                            "status": job["status"],
                            "worker": None if job["status"] == "queued" else "w-gone",
                            "requested_at": long_ago + timedelta(seconds=offset),
                            "heartbeat_at": job["heartbeat_at"],
                            "logs": json.dumps(job["logs"]),
                            "summaries": json.dumps([{"dataset_type": "snv", "status": "running"}]),
                        },
                    )
                ).scalar_one()
            await s.commit()

        mine = {job["id"]: name for name, job in jobs.items()}
        claimed: dict[str, dict] = {}
        for _ in range(20):
            async with sm() as s:
                row = await claim_next_family_import_job(s, worker_id=worker)
            if row is None:
                break
            if row["id"] in mine:
                claimed[mine[row["id"]]] = row
            if len(claimed) == 3:
                break

        assert set(claimed) == {"running", "validating", "queued"}

        ended = claimed["running"]
        assert ended["claimed_from"] == "running"
        assert (ended["status"], ended["worker_id"], ended["error"]) == (
            "failed",
            None,
            FAMILY_IMPORT_INTERRUPTED_ERROR,
        )
        assert ended["completed_at"] is not None
        # Its record stays: the earlier lines, then why it ended.
        assert ended["logs"][0] == "Registering family metadata."
        assert ended["logs"][1].startswith("The import stopped part-way")
        assert ended["dataset_summaries"] == [{"dataset_type": "snv", "status": "running"}]

        again = claimed["validating"]
        assert (again["claimed_from"], again["status"], again["worker_id"]) == (
            "validating",
            "validating",
            worker,
        )
        assert again["error"] is None and again["completed_at"] is None
        assert again["logs"][0] == "Validated package path."
        assert again["logs"][1].startswith("The worker running this job stopped")

        fresh = claimed["queued"]
        assert (fresh["claimed_from"], fresh["status"], fresh["worker_id"]) == ("queued", "validating", worker)
        assert fresh["logs"] == []

        async with sm() as s:
            live = (
                await s.execute(
                    text("SELECT status, worker_id FROM family_import_jobs WHERE id = CAST(:j AS uuid)"),
                    {"j": jobs["live"]["id"]},
                )
            ).one()
            assert tuple(live) == ("running", "w-gone"), "a live import is left alone"
            # The heartbeat is the job's worker's to beat, while the job has not ended.
            assert await _beat_family_import_job(s, job_id=again["id"], worker_id=worker) is True
            assert await _beat_family_import_job(s, job_id=again["id"], worker_id="w-other") is False
            assert await _beat_family_import_job(s, job_id=ended["id"], worker_id=worker) is False
            await s.execute(
                text("DELETE FROM family_import_jobs WHERE id::text = ANY(:ids)"),
                {"ids": list(mine)},
            )
            await s.commit()

    run_closing_stores(scenario, init_schema=True)


def test_the_heartbeat_is_stamped_and_judged_by_the_databases_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import family_package_jobs
    from backend.app.services.family_package_jobs import (
        FAMILY_IMPORT_INTERRUPTED_ERROR,
        _beat_family_import_job,
        _update_job_progress,
        claim_next_family_import_job,
    )

    host_clock = family_package_jobs.datetime

    class _HostClockAhead(host_clock):  # type: ignore[misc, valid-type]
        """This host's clock, an hour ahead of the database's."""

        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return host_clock.now(tz) + timedelta(hours=1)

    # The claim judges the heartbeat by the database's clock: by this host's, it would take a
    # live import whose heartbeat is nine minutes old for stopped, and stamp the host's times.
    monkeypatch.setattr(family_package_jobs, "datetime", _HostClockAhead)
    long_ago = datetime(1990, 1, 1, tzinfo=timezone.utc)
    worker = f"w-{uuid4().hex[:8]}"
    ages = {"live": timedelta(minutes=9), "stale": timedelta(minutes=11)}

    async def scenario() -> None:
        sm = get_postgres_sessionmaker()
        ids: dict[str, str] = {}
        async with sm() as s:
            for offset, (name, age) in enumerate(ages.items()):
                ids[name] = (
                    await s.execute(
                        text(
                            """
                            INSERT INTO family_import_jobs (
                                submitted_path, family_id, status, worker_id, requested_by,
                                requested_at, started_at, heartbeat_at, logs
                            )
                            VALUES (
                                :path, 'IMPORT_CLOCK', 'running', 'w-gone', 'admin@example.com',
                                :requested_at, :requested_at,
                                now() - CAST(:age AS interval), '[]'::jsonb
                            )
                            RETURNING id::text
                            """
                        ),
                        {
                            "path": f"/data/families/IMPORT_CLOCK_{name}",
                            "requested_at": long_ago + timedelta(seconds=offset),
                            "age": age,
                        },
                    )
                ).scalar_one()
            await s.commit()
        mine = set(ids.values())
        try:
            claimed: dict[str, dict] = {}
            for _ in range(20):
                async with sm() as s:
                    row = await claim_next_family_import_job(s, worker_id=worker)
                if row is None:
                    break
                if row["id"] in mine:
                    claimed[row["id"]] = row
                if ids["stale"] in claimed:
                    break

            # Nine minutes old by the database's clock: the live import is left alone.
            assert ids["live"] not in claimed
            ended = claimed[ids["stale"]]
            assert (ended["claimed_from"], ended["status"], ended["error"]) == (
                "running",
                "failed",
                FAMILY_IMPORT_INTERRUPTED_ERROR,
            )
            async with sm() as s:
                database_now = (await s.execute(text("SELECT now()"))).scalar_one()
            # Ended at the database's time, in its columns and in the line added to its log.
            assert abs(ended["completed_at"] - database_now) < timedelta(minutes=5)
            assert abs(ended["heartbeat_at"] - database_now) < timedelta(minutes=5)
            logged = re.search(
                r"Ended (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) UTC instead of run again", ended["logs"][-1]
            )
            assert logged, ended["logs"]
            at = datetime.strptime(logged[1], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
            assert abs(at - ended["completed_at"]) < timedelta(minutes=2)

            # A beat and a progress update of the live job, once this worker's, stamp the
            # database's time; an update from a worker that no longer holds it changes
            # nothing, and says so.
            async with sm() as s:
                await s.execute(
                    text("UPDATE family_import_jobs SET worker_id = :w WHERE id = CAST(:j AS uuid)"),
                    {"w": worker, "j": ids["live"]},
                )
                await s.commit()
                assert await _beat_family_import_job(s, job_id=ids["live"], worker_id=worker) is True
                assert (
                    await _update_job_progress(s, job_id=ids["live"], worker_id=worker, logs=["progress"])
                    is True
                )
                assert (
                    await _update_job_progress(s, job_id=ids["live"], worker_id="w-other", logs=["lost"])
                    is False
                )
                beat_at, logs, database_now = (
                    await s.execute(
                        text(
                            "SELECT heartbeat_at, logs, now() FROM family_import_jobs "
                            "WHERE id = CAST(:j AS uuid)"
                        ),
                        {"j": ids["live"]},
                    )
                ).one()
            assert abs(beat_at - database_now) < timedelta(minutes=5)
            assert logs == ["progress"]
        finally:
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM family_import_jobs WHERE id::text = ANY(:ids)"),
                    {"ids": list(mine)},
                )
                await s.commit()

    run_closing_stores(scenario, init_schema=True)
