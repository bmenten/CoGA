"""End-to-end tamper-evidence hash-chain integrity (real Postgres, smoke job).

Proves the per-family chains hold against real Postgres:
- the REAL writers (``record_clinical_event``; ``sign_out_report``; the structural-variant
  / CNV review save ``upsert_structural_variant_review``) produce a chain that
  ``verify_*_chain`` accepts (genuine positive control, not the helper verifying itself);
- a privileged mutation that BYPASSES the append-only trigger and does NOT recompute the
  hashes (``DISABLE TRIGGER`` — careless owner / any non-owner role) is DETECTED & localised,
  and so is an event inserted without the writer, with no hashes;
- the chain is partitioned on the immutable ``family_identifier``, so the legitimate
  ``ON DELETE SET NULL`` cascades on account deletion (actor_id→NULL) AND family deletion
  (family_id→NULL) leave the chain intact and verifiable;
- large integral floats survive the JSONB round-trip (the ``canonical_json`` normalisation),
  and ``get_report_signout`` re-verifies the stored content hash on read.

Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
The pure chain math is unit-tested in ``backend/tests/test_hash_chain.py``. (NOTE on scope:
the trigger-bypass tampering here models the careless owner / any non-owner role — NOT a
determined owner who re-chains an interior edit, which an in-DB chain cannot detect; see
the ``hash_chain`` module docstring.)
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.app.services import hash_chain
from backend.tests._signed_record_fixture import quiet_body
from backend.tests._signout_dialogs import amending, sign_out_report_with_an_outcome, stub_no_finding_reviews
from backend.tests.integration._datastores import fresh_family, tamper_behind_the_trigger
from backend.app.schemas.signed_record import ReportSnapshotBody

pytestmark = pytest.mark.integration


async def _fresh_user(session) -> str:
    return (
        await session.execute(
            text(
                "INSERT INTO users (username, hashed_password, role, email) "
                "VALUES (:u, 'x', 'viewer', :e) RETURNING id::text"
            ),
            {"u": f"p1-4-{uuid4()}", "e": f"p1-4-{uuid4()}@x.org"},
        )
    ).scalar_one()


async def _clinical_event_ids(session, family_identifier: str) -> list[str]:
    return [
        row[0]
        for row in (
            await session.execute(
                text(
                    "SELECT id::text FROM clinical_audit_events "
                    "WHERE family_identifier = :f ORDER BY created_at ASC, id ASC"
                ),
                {"f": family_identifier},
            )
        ).all()
    ]


def test_clinical_audit_hash_chain_holds_and_detects_tampering() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.clinical_audit_service import (
        record_clinical_event,
        verify_clinical_audit_chain,
    )

    async def _append(session, family_uuid, family_label, n, actor_id=None):
        for i in range(n):
            await record_clinical_event(
                session,
                family_uuid=family_uuid,
                family_identifier=family_label,
                variant_id=f"1-{i}-A-G",
                actor="alice",
                actor_id=actor_id,
                action="classification",
                summary=f"event {i}",
                before={"acmg_class": "acmg_class_3", "n": i},
                after={"acmg_class": "acmg_class_4", "n": i + 1},
                metadata={"source": "test"},
            )
        await session.commit()

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()

            # (a) A clean chain written by the real writer verifies.
            label_a = f"p1-4-cae-a-{uuid4()}"
            async with sm() as s:
                fam_a = await fresh_family(s, label_a)
                await _append(s, fam_a, label_a, 3)
                ok = await verify_clinical_audit_chain(s, label_a)
                assert ok.verified and ok.rows_checked == 3, ok

            # (b) Editing a row's content (trigger bypassed) is detected & localised.
            async with sm() as s:
                ids_a = await _clinical_event_ids(s, label_a)
            async with sm() as s:
                await tamper_behind_the_trigger(
                    s,
                    "clinical_audit_events",
                    "UPDATE clinical_audit_events SET summary = 'TAMPERED' "
                    "WHERE id = CAST(:id AS uuid)",
                    {"id": ids_a[1]},
                )
                bad = await verify_clinical_audit_chain(s, label_a)
                assert not bad.verified and bad.first_bad_row == ids_a[1], bad
                assert "row_hash mismatch" in (bad.reason or "")

            # (c) Deleting a middle row (trigger bypassed) is detected as a broken link.
            label_b = f"p1-4-cae-b-{uuid4()}"
            async with sm() as s:
                fam_b = await fresh_family(s, label_b)
                await _append(s, fam_b, label_b, 3)
            async with sm() as s:
                ids_b = await _clinical_event_ids(s, label_b)
                await tamper_behind_the_trigger(
                    s,
                    "clinical_audit_events",
                    "DELETE FROM clinical_audit_events WHERE id = CAST(:id AS uuid)",
                    {"id": ids_b[1]},
                )
                gap = await verify_clinical_audit_chain(s, label_b)
                assert not gap.verified and "prev_hash" in (gap.reason or ""), gap

            # (d) An event added without the writer (a hash of its own and no predecessor; the
            # trigger lets an INSERT through) is on the chain too, and breaks it where it stands.
            label_c = f"p1-4-cae-c-{uuid4()}"
            async with sm() as s:
                fam_c = await fresh_family(s, label_c)
                await _append(s, fam_c, label_c, 2)
                unhashed = (
                    await s.execute(
                        text(
                            "INSERT INTO clinical_audit_events (family_id, family_identifier, actor, action, "
                            "summary, created_at, row_hash) SELECT CAST(:f AS uuid), :fl, 'p1-4-test', "
                            "'classification', 'forged', max(created_at) + interval '1 second', 'forged' "
                            "FROM clinical_audit_events "
                            "WHERE family_identifier = :fl RETURNING id::text"
                        ),
                        {"f": fam_c, "fl": label_c},
                    )
                ).scalar_one()
                await s.commit()
            async with sm() as s:
                added = await verify_clinical_audit_chain(s, label_c)
                assert (added.verified, added.rows_checked, added.first_bad_row) == (False, 2, unhashed), added
                # It names no predecessor: the walk stops at its missing link.
                assert "prev_hash does not match" in (added.reason or ""), added
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_clinical_audit_chain_survives_account_and_family_deletion() -> None:
    """The chain is keyed on the immutable family_identifier, so the legitimate FK
    SET-NULL cascades (account deletion → actor_id NULL; family deletion → family_id
    NULL) leave a multi-row chain intact AND verifiable — the exact case the design
    claims to survive (and which a family_id-keyed partition would false-positive)."""
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services.clinical_audit_service import (
        record_clinical_event,
        verify_clinical_audit_chain,
    )

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label_a = f"p1-4-del-a-{uuid4()}"
            label_b = f"p1-4-del-b-{uuid4()}"
            async with sm() as s:
                fam_a = await fresh_family(s, label_a)
                fam_b = await fresh_family(s, label_b)
                uid = await _fresh_user(s)
                for i in range(3):  # family A: every event authored by the user we delete
                    await record_clinical_event(
                        s, family_uuid=fam_a, family_identifier=label_a,
                        variant_id=f"1-{i}-A-G", actor="alice", actor_id=uid,
                        action="classification", summary=f"a{i}", metadata={},
                    )
                for i in range(2):  # family B: a second, independent chain
                    await record_clinical_event(
                        s, family_uuid=fam_b, family_identifier=label_b,
                        variant_id=f"2-{i}-A-G", actor="bob", actor_id=None,
                        action="tags", summary=f"b{i}", metadata={},
                    )
                await s.commit()
                assert (await verify_clinical_audit_chain(s, label_a)).verified
                assert (await verify_clinical_audit_chain(s, label_b)).verified

            # Account deletion: nulls actor_id on every (mid-)chain row of family A
            # (permitted carve-out, no trigger bypass). actor_id is excluded from the
            # payload, so the chain stays intact.
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM users WHERE id = CAST(:u AS uuid)"), {"u": uid}
                )
                await s.commit()
                acct = await verify_clinical_audit_chain(s, label_a)
                assert acct.verified and acct.rows_checked == 3, acct

            # Family deletion: nulls family_id on every row of family A. Because the chain
            # is keyed on the retained family_identifier, A's chain is still found & intact,
            # and family B (a different identifier) is wholly unaffected.
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": fam_a}
                )
                await s.commit()
                famdel = await verify_clinical_audit_chain(s, label_a)
                assert famdel.verified and famdel.rows_checked == 3, famdel
                assert (await verify_clinical_audit_chain(s, label_b)).verified
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_structural_variant_review_saves_are_chained_and_verify() -> None:
    """SV / CNV review saves are on the family's clinical chain: the REAL
    ``upsert_structural_variant_review`` against real Postgres records a ClinGen
    classification, tag and note edits, a rescoring whose points sum to a hair below zero, a
    cleared CNV scoring and the deletion of the review — interleaved with a small-variant
    event on the same family — and the chain still verifies after the JSONB round-trip
    (Postgres reads a -0.0 back as 0, so a chained total of -0.0 would not)."""
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.schemas import (
        CnvAcmgClassificationPayload,
        CnvAcmgCriterion,
        StructuralVariantReviewUpdate,
    )
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clinical_audit_service import (
        record_review_changes,
        verify_clinical_audit_chain,
    )
    from backend.app.services.structural_variant_review_pg import (
        upsert_structural_variant_review,
    )

    def _loss(*criteria: tuple[str, float]) -> CnvAcmgClassificationPayload:
        return CnvAcmgClassificationPayload(
            kind="loss",
            criteria=[CnvAcmgCriterion(code=c, points=p, accepted=True) for c, p in criteria],
        )

    sv_id = "1-100000-250000-DEL---"
    reported = {"tags": ["report"], "note": "reported CNV"}
    saves = [
        StructuralVariantReviewUpdate(classification="Pathogenic - class 5", cnv_acmg=_loss(("2A", 1.0))),
        StructuralVariantReviewUpdate(
            classification="Pathogenic - class 5", cnv_acmg=_loss(("2A", 1.0)), **reported
        ),
        # 0.30 + 0.15 - 0.45 is a hair below zero: a total of 0 (VUS), recorded as 0.0.
        StructuralVariantReviewUpdate(
            classification="VUS - class 3",
            cnv_acmg=_loss(("4C", 0.30), ("2H", 0.15), ("5B", -0.45)),
            **reported,
        ),
        StructuralVariantReviewUpdate(classification="VUS - class 3", cnv_acmg=_loss(), **reported),
        StructuralVariantReviewUpdate(),  # everything cleared: the review is deleted
    ]

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"sv-audit-{uuid4()}"
            async with sm() as s:
                fam = await fresh_family(s, label)
                await s.commit()
            # A family that holds no analysis: its reviews are stored under none.
            context = SimpleNamespace(
                family_uuid=fam, family_id=label, project_ids=[], scope=AnalysisScope(), assembly_id=None, assembly_name=None
            )
            user = SimpleNamespace(id=None, username="sv-reviewer", email="svr@x.org", role="supervisor")

            for index, payload in enumerate(saves):
                async with sm() as s:
                    await upsert_structural_variant_review(
                        s, context=context, variant_id=sv_id, payload=payload, user=user
                    )
                if index == 1:  # a small-variant save on the same family, same chain
                    async with sm() as s:
                        await record_review_changes(
                            s,
                            family_uuid=fam,
                            family_identifier=label,
                            variant_id="1-2000-C-T",
                            user=user,
                            existing=None,
                            new_state={
                                "acmg_class": "acmg_class_4",
                                "acmg": {"criteria": [{"code": "PM2", "accepted": True}]},
                                "tags": [],
                                "note": None,
                            },
                            analysis="",
                        )
                        await s.commit()

            async with sm() as s:
                chain = await verify_clinical_audit_chain(s, label)
                rows = (
                    await s.execute(
                        text(
                            "SELECT variant_id, action, summary, after, metadata, row_hash "
                            "FROM clinical_audit_events WHERE family_identifier = :f "
                            "ORDER BY created_at ASC, id ASC"
                        ),
                        {"f": label},
                    )
                ).mappings().all()
                review_left = (
                    await s.execute(
                        text(
                            "SELECT count(*) FROM structural_variant_reviews "
                            "WHERE family_id = CAST(:f AS uuid)"
                        ),
                        {"f": fam},
                    )
                ).scalar_one()

            assert chain.verified and chain.rows_checked == len(rows) == 9, (chain, rows)
            assert all(row["row_hash"] for row in rows)
            sv_rows = [row for row in rows if row["variant_id"] == sv_id]
            assert [row["action"] for row in sv_rows] == [
                "classification",  # classified
                "tags", "note",  # reported
                "classification",  # rescored
                "classification",  # CNV scoring cleared
                "classification", "tags", "note",  # review deleted
            ]
            # Each names the analysis whose review it is: none, for a family that holds none.
            assert all(row["metadata"] == {"modality": "sv", "analysis": ""} for row in sv_rows)
            [small] = [row for row in rows if row["variant_id"] == "1-2000-C-T"]
            assert small["metadata"] == {"analysis": ""}
            rescored = sv_rows[3]["after"]
            assert rescored["cnv_class"] == "cnv_class_3" and rescored["cnv_point_total"] == 0.0
            assert rescored["cnv_criteria"] == [
                {"code": "2H", "points": 0.15},
                {"code": "4C", "points": 0.3},
                {"code": "5B", "points": -0.45},
            ]
            assert sv_rows[4]["summary"] == "CNV classification VUS - class 3 → unclassified"
            assert sv_rows[5]["summary"] == "Classification VUS - class 3 → unclassified"
            assert review_left == 0
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_criterion_level_changes_are_chained_and_verify() -> None:
    """A change to any criterion of a stored classification (a strength, points, evidence
    text, a suggestion) writes a chained event with the whole record before and after, for
    a small variant (the real ``record_review_changes`` on normalised ACMG records) and a
    CNV (the real ``upsert_structural_variant_review``). The chain verifies after the JSONB
    round-trip, evidence with non-ASCII text included, and an unchanged re-save writes
    nothing."""
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.schemas import (
        AcmgClassificationPayload,
        AcmgCriterionSelection,
        CnvAcmgClassificationPayload,
        CnvAcmgCriterion,
        StructuralVariantReviewUpdate,
    )
    from backend.app.services.analysis_scope import AnalysisScope
    from backend.app.services.clinical_audit_service import (
        record_review_changes,
        verify_clinical_audit_chain,
    )
    from backend.app.services.small_variant_review_acmg import _normalize_acmg_payload
    from backend.app.services.structural_variant_review_pg import (
        upsert_structural_variant_review,
    )

    replicated = "functional study — replicated, gène X"

    def _snv(pm2_strength: str, ps3_evidence: str, pm1_offered: bool) -> dict:
        criteria = [
            AcmgCriterionSelection(code="PS3", strength="strong", accepted=True, evidence=ps3_evidence),
            AcmgCriterionSelection(code="PM2", strength=pm2_strength, accepted=True),
            AcmgCriterionSelection(code="PP3", strength="supporting", accepted=True),
        ]
        if pm1_offered:
            criteria.append(
                AcmgCriterionSelection(code="PM1", strength="moderate", accepted=False, auto_suggested=True)
            )
        blob, _points, class_key = _normalize_acmg_payload(AcmgClassificationPayload(criteria=criteria))
        return {"acmg_class": class_key, "acmg": blob, "tags": [], "note": None}

    snv_states = [
        _snv("moderate", "functional study", False),
        _snv("supporting", "functional study", False),  # a strength
        _snv("supporting", replicated, False),  # evidence text
        _snv("supporting", replicated, True),  # a suggestion appears
        _snv("supporting", replicated, True),  # unchanged
    ]

    def _loss(evidence: str, points_4i: float, suggested_4i: bool) -> StructuralVariantReviewUpdate:
        return StructuralVariantReviewUpdate(
            classification="Pathogenic - class 5",
            cnv_acmg=CnvAcmgClassificationPayload(
                kind="loss",
                criteria=[
                    CnvAcmgCriterion(code="2A", points=1.0, accepted=True, evidence=evidence),
                    CnvAcmgCriterion(code="4I", points=points_4i, accepted=False, auto_suggested=suggested_4i),
                ],
            ),
        )

    sv_saves = [
        _loss("HI gene", 0.0, True),
        _loss("HI gene — whole, gène Y", 0.0, True),  # evidence text
        _loss("HI gene — whole, gène Y", -0.45, False),  # an unaccepted criterion
        _loss("HI gene — whole, gène Y", -0.45, False),  # unchanged
    ]

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"criterion-audit-{uuid4()}"
            async with sm() as s:
                fam = await fresh_family(s, label)
                await s.commit()
            user = SimpleNamespace(id=None, username="criterion-reviewer", email="cr@x.org", role="supervisor")

            previous = None
            for state in snv_states:
                async with sm() as s:
                    await record_review_changes(
                        s, family_uuid=fam, family_identifier=label, variant_id="1-2000-C-T",
                        user=user, existing=previous, new_state=state, analysis="",
                    )
                    await s.commit()
                previous = state
            # A family that holds no analysis: its reviews are stored under none.
            context = SimpleNamespace(
                family_uuid=fam, family_id=label, project_ids=[], scope=AnalysisScope(), assembly_id=None, assembly_name=None
            )
            for payload in sv_saves:
                async with sm() as s:
                    await upsert_structural_variant_review(
                        s, context=context, variant_id="1-100000-250000-DEL---", payload=payload, user=user
                    )

            async with sm() as s:
                chain = await verify_clinical_audit_chain(s, label)
                rows = (
                    await s.execute(
                        text(
                            "SELECT variant_id, summary, after FROM clinical_audit_events "
                            "WHERE family_identifier = :f ORDER BY created_at ASC, id ASC"
                        ),
                        {"f": label},
                    )
                ).mappings().all()

            assert chain.verified and chain.rows_checked == len(rows) == 7, (chain, rows)
            summaries = [row["summary"] for row in rows]
            assert summaries[1:4] == [
                "ACMG criteria updated (Likely pathogenic (class 4)): PM2 moderate → supporting; total 7 → 6",
                "ACMG criteria updated (Likely pathogenic (class 4)): PS3 evidence edited",
                "ACMG criteria updated (Likely pathogenic (class 4)): PM1 suggested",
            ]
            assert summaries[5:] == [
                "CNV criteria updated (Pathogenic - class 5): 2A evidence edited",
                "CNV criteria updated (Pathogenic - class 5): 4I 0 → -0.45 points, no longer suggested",
            ]
            [ps3] = [c for c in rows[2]["after"]["criteria_detail"] if c["code"] == "PS3"]
            assert ps3["evidence"] == replicated
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_report_signout_verifier_detects_tampering_and_survives_family_deletion() -> None:
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import report_signout_service as rss

    signed_at = datetime(2026, 1, 2, 3, 4, 5, 123456, tzinfo=timezone.utc)

    async def _insert_signout(session, fam_uuid, fam_label, version, snapshot, prev_hash):
        content_hash = rss.canonical_hash(snapshot)
        row_hash = hash_chain.chain_row_hash(
            prev_hash,
            rss._signout_chain_payload(
                {
                    "version": version,
                    "content_hash": content_hash,
                    "signed_out_at": signed_at,
                    "signed_out_by": "auditor",
                    "family_identifier": fam_label,
                }
            ),
        )
        await session.execute(
            text(
                "INSERT INTO report_signouts (family_id, family_identifier, version, "
                "signed_out_by, signed_out_at, content_hash, snapshot, row_hash, prev_hash) "
                "VALUES (CAST(:f AS uuid), :fl, :v, 'auditor', :ts, :ch, "
                "CAST(:snap AS jsonb), :rh, :ph)"
            ),
            {
                "f": fam_uuid, "fl": fam_label, "v": version, "ts": signed_at,
                "ch": content_hash, "snap": json.dumps(snapshot, default=str),
                "rh": row_hash, "ph": prev_hash,
            },
        )
        return row_hash

    # Realistic snapshot with nested structures + floats INCLUDING a large integral float
    # (>= 2**53), to prove the stored content_hash survives the JSONB round-trip.
    def _snap(v):
        return {
            "version": v,
            "reported": [{"variant": "1-1-A-G", "acmg": "acmg_class_4"}],
            "metrics": {"call_rate": 0.9876, "het_ratio": 1.5, "epoch_ns": 1.75e18},
            "note": "signed",
        }

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()

            # (a) Clean two-version chain verifies (chain + content_hash re-check, incl. big float).
            label = f"p1-4-rs-{uuid4()}"
            async with sm() as s:
                fam = await fresh_family(s, label)
                h1 = await _insert_signout(s, fam, label, 1, _snap(1), None)
                await _insert_signout(s, fam, label, 2, _snap(2), h1)
                await s.commit()
                ok = await rss.verify_report_signout_chain(s, label)
                assert ok.verified and ok.rows_checked == 2, ok

            # (b) Editing the snapshot (content_hash NOT updated) is caught by the content re-check.
            async with sm() as s:
                await tamper_behind_the_trigger(
                    s, "report_signouts",
                    "UPDATE report_signouts SET snapshot = "
                    "jsonb_set(snapshot, '{note}', '\"ALTERED\"') "
                    "WHERE family_identifier = :fl AND version = 2",
                    {"fl": label},
                )
                bad = await rss.verify_report_signout_chain(s, label)
                assert not bad.verified and "content_hash" in (bad.reason or ""), bad

            # (c) Family deletion (family_id→NULL) leaves the signed history verifiable by identifier.
            label2 = f"p1-4-rs2-{uuid4()}"
            async with sm() as s:
                fam2 = await fresh_family(s, label2)
                hh = await _insert_signout(s, fam2, label2, 1, _snap(1), None)
                await _insert_signout(s, fam2, label2, 2, _snap(2), hh)
                await s.commit()
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM families WHERE id = CAST(:f AS uuid)"), {"f": fam2}
                )
                await s.commit()
                survived = await rss.verify_report_signout_chain(s, label2)
                assert survived.verified and survived.rows_checked == 2, survived

            # (d) Editing a chained identity field is caught by the chain itself.
            label3 = f"p1-4-rs3-{uuid4()}"
            async with sm() as s:
                fam3 = await fresh_family(s, label3)
                await _insert_signout(s, fam3, label3, 1, _snap(1), None)
                await s.commit()
                await tamper_behind_the_trigger(
                    s, "report_signouts",
                    "UPDATE report_signouts SET signed_out_by = 'impostor' "
                    "WHERE family_identifier = :fl",
                    {"fl": label3},
                )
                tampered = await rss.verify_report_signout_chain(s, label3)
                assert not tampered.verified and "row_hash mismatch" in (tampered.reason or "")
        finally:
            await close_postgres_engine()

    asyncio.run(_run())


def test_report_signout_real_writer_chain_and_read_verification(monkeypatch) -> None:
    """Genuine positive control for the report-signout chain: drive the REAL
    sign_out_report (advisory-lock prev_hash read + the row_hash/prev_hash INSERT column
    mapping) against real Postgres, then verify the chain AND the on-read content
    re-verification (get_report_signout's ``verified`` flag) — the production paths the
    helper-built test cannot cover."""
    from backend.app.core.postgres import (
        close_postgres_engine,
        get_postgres_sessionmaker,
        init_postgres_schema,
    )
    from backend.app.services import report_signout_service as rss

    holder: dict = {}

    async def _stub_ctx(session, *, family_identifier, user, project_id=None):
        return SimpleNamespace(
            family_uuid=holder["uuid"], family_id=holder["label"], assembly_id=None, assembly_name="GRCh38"
        )

    async def _stub_snapshot(session, *, family_id, user, project_id=None, analysis_type=None):
        # The complete record of a family that holds no analysis and nothing gated, with a
        # large integral float among its values to exercise the JSONB normalisation through the
        # real writer.
        return ReportSnapshotBody.model_validate(quiet_body(
            family_id=holder["label"],
            software={"version": "0.0.0-test", "git_sha": "deadbeef"},
            epoch_ns=1.75e18,
        ))

    from backend.app.services import signout_queries

    monkeypatch.setattr(rss, "build_family_metadata_context", _stub_ctx)
    monkeypatch.setattr(signout_queries, "build_family_metadata_context", _stub_ctx)
    # No repeat or Paraphase call, and no review of one (finding_review_pg).
    stub_no_finding_reviews(monkeypatch)
    monkeypatch.setattr(rss, "build_report_snapshot", _stub_snapshot)

    async def _run() -> None:
        try:
            await init_postgres_schema()
            sm = get_postgres_sessionmaker()
            label = f"p1-4-rsw-{uuid4()}"
            async with sm() as s:
                holder["uuid"] = await fresh_family(s, label)
                holder["label"] = label
                await s.commit()

            user = SimpleNamespace(username="signer", email="s@x.org", id=None, role="supervisor")
            # Two real sign-outs → a two-version chain persisted by the production INSERT.
            async with sm() as s:
                first = await sign_out_report_with_an_outcome(rss.sign_out_report, s, family_id=label, user=user)
            async with sm() as s:
                second = await sign_out_report_with_an_outcome(
                    rss.sign_out_report, s, family_id=label, user=user, amendment=amending(1)
                )

            async with sm() as s:
                chain = await rss.verify_report_signout_chain(s, label)
                assert chain.verified and chain.rows_checked == 2, chain
                # On-read re-verification: a clean row reads back verified=True.
                detail = await rss.get_report_signout(s, family_id=label, version=1, user=user)
                assert detail["verified"] is True, detail
                # The first version's report code says that the second one supersedes it.
                found = [
                    await rss.find_report_signout_by_code(s, code=signed["report_code"], user=user)
                    for signed in (first, second)
                ]
                assert [(record["version"], record["superseded_by"]) for record in found] == [(1, 2), (2, None)]

            # Tamper a value of the snapshot (content_hash unchanged) → on-read verified=False,
            # but the record is still returned (must not raise) so an auditor can inspect it.
            async with sm() as s:
                await tamper_behind_the_trigger(
                    s, "report_signouts",
                    "UPDATE report_signouts SET snapshot = "
                    "jsonb_set(snapshot, '{record_statement}', '\"ALTERED\"') "
                    "WHERE family_identifier = :fl AND version = 1",
                    {"fl": label},
                )
                detail2 = await rss.get_report_signout(s, family_id=label, version=1, user=user)
                assert detail2["verified"] is False, detail2
                assert detail2["snapshot"].record_statement == "ALTERED"
            # Tamper past the record's shape (a key it does not hold): the read refuses it with
            # a fixed sentence, and the chain verification names the record.
            async with sm() as s:
                await tamper_behind_the_trigger(
                    s, "report_signouts",
                    "UPDATE report_signouts SET snapshot = "
                    "jsonb_set(snapshot, '{note}', '\"ALTERED\"') "
                    "WHERE family_identifier = :fl AND version = 1",
                    {"fl": label},
                )
                from backend.app.services import signout_queries

                with pytest.raises(HTTPException) as refused:
                    await rss.get_report_signout(s, family_id=label, version=1, user=user)
                assert refused.value.status_code == 500 and refused.value.detail == signout_queries._UNREADABLE_RECORD
                chain = await rss.verify_report_signout_chain(s, label)
                assert chain.verified is False, chain
        finally:
            await close_postgres_engine()

    asyncio.run(_run())
