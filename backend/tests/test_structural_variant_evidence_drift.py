"""The evidence of an SV classification over its life (TF-09a REQ-TRACE-014): the save freezes it, for the
row of the caller the classification was made on, and the drift check of a family reports each
classification whose evidence moved since. What the evidence holds and how it is compared are in
``test_structural_variant_evidence.py``."""

from __future__ import annotations

import asyncio
import json
import types
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException

from backend.app.schemas import CnvAcmgClassificationPayload, CnvAcmgCriterion, StructuralVariantReviewUpdate
from backend.app.services import classification_drift_service as cds
from backend.app.services import structural_variant_review_pg as svr
from backend.app.services.access_control import CurrentUser
from backend.app.services.analysis_reviews import read_scoped_reviews
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_variant_records import StructuralVariantRecord
from backend.app.services.family_people import FamilyPeople
from backend.app.services.hash_chain import canonical_hash
from backend.tests._query_results import MappingRows, SingleRow
from backend.tests._sv_evidence_fakes import (
    FAMILY_CONTEXT,
    TRIO_LINKS,
    VERSIONS,
    WHEN,
    frozen_snapshot,
    needlr_row,
    place_every_sv_in_its_genes,
    sv_evidence,
    sv_record,
    upload_row,
)


@pytest.fixture(autouse=True)
def _every_sv_in_its_genes(monkeypatch: pytest.MonkeyPatch) -> None:
    place_every_sv_in_its_genes(monkeypatch)


# --- the drift check over a family -----------------------------------------------------------------


class _Session:
    """Answers the structural_variant_reviews read; the small-variant read finds nothing."""

    def __init__(self, sv_rows):
        self.sv_rows = sv_rows

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        return MappingRows(self.sv_rows if "FROM structural_variant_reviews" in sql else [])


async def _structural_drift(session, context) -> dict:
    """The SV/CNV drift of the reviews ``session`` holds, read in ``context``'s scope as the
    drift readers read them (``read_scoped_reviews``)."""
    reviews = await read_scoped_reviews(
        session,
        table="structural_variant_reviews",
        columns=cds.STRUCTURAL_DRIFT_COLUMNS,
        family_uuid=context.family_uuid,
        scope=context.scope,
    )
    return await cds.structural_classification_drift(session, context, reviews)


def _review(variant_id: str, snapshot) -> dict:
    return {
        "variant_id": variant_id,
        "classification": "Pathogenic - class 5",
        "cnv_class": "cnv_class_5",
        "cnv_evidence_snapshot": snapshot,
        "classified_by": "alice",
        "classified_at": WHEN,
    }


def _patch_current(monkeypatch, current: dict) -> list:
    """The family's SVs as their callers' rows: ``current`` maps an SV id to its row, or to
    its callers' rows in storage-key order. Returns what each read asked for."""
    looked_up: list = []

    async def _fetch(session, context, variant_id, *, source=None):
        looked_up.append((context.family_uuid, variant_id, source))
        rows = current.get(variant_id) or []
        rows = rows if isinstance(rows, list) else [rows]
        return [row for row in rows if source is None or row.source == source]

    monkeypatch.setattr(cds, "fetch_structural_variant_records", _fetch)
    return looked_up


def test_the_drift_check_reports_each_sv_classification_whose_evidence_moved(monkeypatch) -> None:
    rows = [
        _review("sv-unchanged", frozen_snapshot()),
        _review("sv-genes", frozen_snapshot()),
        _review("sv-gone", frozen_snapshot()),
        _review("sv-unreadable", "{not json"),
    ]
    looked_up = _patch_current(
        monkeypatch,
        {"sv-unchanged": sv_record(), "sv-genes": sv_record(gene_symbols=["TCF4"]), "sv-unreadable": sv_record()},
    )
    out = asyncio.run(_structural_drift(_Session(rows), FAMILY_CONTEXT))

    assert out["checked"] == 4
    assert out["drifted_count"] == 3
    by_id = {item["variant_id"]: item for item in out["drifted"]}
    assert [item["variant_id"] for item in out["drifted"]] == sorted(by_id)
    assert by_id["sv-genes"]["status"] == "drifted" and by_id["sv-genes"]["changed"] == ["gene_symbols"]
    assert by_id["sv-gone"]["status"] == "variant_missing"
    assert by_id["sv-unreadable"]["status"] == "unknown"
    item = by_id["sv-genes"]
    assert (item["classification"], item["cnv_class"]) == ("Pathogenic - class 5", "cnv_class_5")
    # The time the classification was made, as the record stores every time: ISO 8601 text.
    assert (item["classified_by"], item["classified_at"]) == ("alice", WHEN.isoformat())
    # Each SV is read as the family's data holds it now, in the row of the caller its
    # evidence was frozen from; the unreadable snapshot names none.
    assert sorted(looked_up) == [
        ("u1", "sv-genes", "needlr"),
        ("u1", "sv-gone", "needlr"),
        ("u1", "sv-unchanged", "needlr"),
        ("u1", "sv-unreadable", None),
    ]


def test_the_family_drift_carries_the_sv_classifications_beside_the_small_variants(monkeypatch) -> None:
    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return FAMILY_CONTEXT

    monkeypatch.setattr(cds, "build_family_metadata_context", _ctx)
    _patch_current(monkeypatch, {"sv-genes": sv_record(gene_symbols=["TCF4"])})
    out = asyncio.run(
        cds.evaluate_classification_drift(_Session([_review("sv-genes", frozen_snapshot())]), family_id="FAM1", user=None)
    )
    assert (out["checked"], out["drifted_count"], out["drifted"]) == (0, 0, [])
    assert out["structural"]["drifted_count"] == 1
    assert out["structural"]["drifted"][0]["variant_id"] == "sv-genes"

    from backend.app.schemas import ClassificationDriftOut

    served = ClassificationDriftOut.model_validate(out)
    assert served.structural.drifted[0].changed == ["gene_symbols"]


# --- the save freezes it -------------------------------------------------------------------------

_FAMILY = "00000000-0000-0000-0000-00000000f001"
_SAVE_CONTEXT = types.SimpleNamespace(
    family_uuid=_FAMILY,
    family_id="FAM1",
    project_ids=["p1"],
    assembly_name="GRCh38",
    assembly_id="assembly-uuid",
    scope=AnalysisScope(),
    sample_rows=[],
    relationship_rows=TRIO_LINKS,
    people=FamilyPeople(),
)
_USER = CurrentUser(
    id="u1",
    username="reviewer",
    email="reviewer@example.org",
    role="viewer",
    created_at=datetime(2026, 9, 29, tzinfo=timezone.utc),
)


class _ReviewTable:
    """An in-memory structural_variant_reviews table behind the queries the save runs.

    Anything else the save writes (a clinical audit event) is accepted and ignored.
    """

    def __init__(self) -> None:
        self.rows: dict[str, dict] = {}
        self.steps: list[str] = []

    async def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        params = params or {}
        if "pg_advisory_xact_lock" in sql and "strv:" in str(params.get("k", "strv:")):
            self.steps.append("LOCK")
        if sql.startswith("SELECT id::text AS id"):
            self.steps.append("READ")
            return SingleRow(self.rows.get(params["variant_id"]))
        if sql.startswith("INSERT INTO structural_variant_reviews"):
            self.steps.append("INSERT")
            self.rows[params["variant_id"]] = self._row(params, review_id=f"r-{len(self.rows) + 1}")
        elif sql.startswith("UPDATE structural_variant_reviews"):
            self.steps.append("UPDATE")
            existing = next(r for r in self.rows.values() if r["id"] == params["review_id"])
            self.rows[existing["variant_id"]] = self._row(params, review_id=existing["id"])
        elif sql.startswith("DELETE FROM structural_variant_reviews"):
            self.steps.append("DELETE")
            self.rows = {k: r for k, r in self.rows.items() if r["id"] != params["review_id"]}
        return SingleRow()

    @staticmethod
    def _row(params: dict, *, review_id: str) -> dict:
        return {
            "id": review_id,
            # The family holds no analysis: every review is stored under none.
            "analysis": "",
            "variant_key": None,
            "variant_id": params["variant_id"],
            "classification": params["classification"],
            "tags": json.loads(params["tags_json"]),
            "tag_metadata": json.loads(params["tag_metadata_json"]),
            "note": params["note"],
            "note_updated_by": params["note_updated_by"],
            "note_updated_at": params["note_updated_at"],
            "cnv_acmg": json.loads(params["cnv_acmg_json"]) if params["cnv_acmg_json"] else None,
            "cnv_point_total": params["cnv_point_total"],
            "cnv_class": params["cnv_class"],
            "cnv_evidence_snapshot": (
                json.loads(params["cnv_evidence_snapshot_json"])
                if params["cnv_evidence_snapshot_json"]
                else None
            ),
            "classified_for": json.loads(params["classified_for_json"]) if params["classified_for_json"] else None,
            "classified_by": params["classified_by"],
            "classified_at": params["classified_at"],
            "updated_by": params["updated_by"],
            "updated_at": params["updated_at"],
        }

    async def commit(self) -> None:
        return None


def _scoring(*criteria: tuple[str, float, bool]) -> CnvAcmgClassificationPayload:
    return CnvAcmgClassificationPayload(
        kind="loss",
        criteria=[CnvAcmgCriterion(code=code, points=points, accepted=accepted) for code, points, accepted in criteria],
    )


def _patch_evidence(monkeypatch, table: _ReviewTable, *rows: StructuralVariantRecord) -> list:
    """The SV as its callers' ``rows`` (in storage-key order; none: not in the data).
    Returns what each read asked for: the SV id and the caller."""
    reads: list = []

    async def _fetch(session, context, variant_id, *, source=None):
        table.steps.append("EVIDENCE")
        reads.append((variant_id, source))
        return [row for row in rows if source is None or row.source == source]

    async def _versions(session, *, context, record):
        return dict(VERSIONS)

    monkeypatch.setattr(svr, "fetch_structural_variant_records", _fetch)
    monkeypatch.setattr(svr, "read_structural_evidence_versions", _versions)
    return reads


def _save(table: _ReviewTable, payload: StructuralVariantReviewUpdate, *, context=_SAVE_CONTEXT, variant_id="sv1"):
    return asyncio.run(
        svr.upsert_structural_variant_review(
            table, context=context, variant_id=variant_id, payload=payload, user=_USER
        )
    )


def test_saving_a_cnv_scoring_freezes_the_evidence_it_rests_on(monkeypatch) -> None:
    table = _ReviewTable()
    reads = _patch_evidence(monkeypatch, table, sv_record())
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))))

    snapshot = table.rows["sv1"]["cnv_evidence_snapshot"]
    assert reads == [("sv1", None)]
    assert snapshot["evidence"] == sv_evidence()
    assert snapshot["evidence_hash"] == canonical_hash(sv_evidence())
    assert snapshot["versions"] == VERSIONS
    assert datetime.fromisoformat(snapshot["captured_at"]) == table.rows["sv1"]["updated_at"]
    # Read before the per-variant lock, as the small-variant save reads its variant.
    assert table.steps[:3] == ["EVIDENCE", "LOCK", "READ"]


def test_a_save_that_leaves_the_scoring_out_keeps_its_evidence(monkeypatch) -> None:
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, sv_record())
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))))
    frozen = table.rows["sv1"]["cnv_evidence_snapshot"]

    # The tag toggle and the review dialog send no cnv_acmg.
    _patch_evidence(monkeypatch, table, sv_record(gene_symbols=["TCF4"]))
    _save(table, StructuralVariantReviewUpdate(note="checked the breakpoints"))

    assert table.rows["sv1"]["cnv_evidence_snapshot"] == frozen


def test_saving_the_scoring_again_freezes_the_evidence_as_it_is_now(monkeypatch) -> None:
    # Re-reviewing a drifted classification: saving its scoring again takes a new snapshot.
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, sv_record())
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))))
    _patch_evidence(monkeypatch, table, sv_record(gene_symbols=["TCF4"]))
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))))

    assert table.rows["sv1"]["cnv_evidence_snapshot"]["evidence"]["gene_symbols"] == ["TCF4"]


def test_clearing_the_scoring_clears_its_evidence(monkeypatch) -> None:
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, sv_record())
    _save(table, StructuralVariantReviewUpdate(note="kept", cnv_acmg=_scoring(("2A", 1.0, True))))
    _save(table, StructuralVariantReviewUpdate(note="kept", cnv_acmg=None))

    assert table.rows["sv1"]["cnv_acmg"] is None
    assert table.rows["sv1"]["cnv_evidence_snapshot"] is None


@pytest.mark.parametrize(
    "payload",
    [
        StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))),
        # A save without a scoring too: a page opened before an overwrite still shows an SV that
        # is gone, and its save would take the change off the family's list.
        StructuralVariantReviewUpdate(note="checked the breakpoints"),
    ],
    ids=["scoring", "note"],
)
def test_a_save_of_an_sv_not_in_the_data_is_refused_and_writes_nothing(monkeypatch, payload) -> None:
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table)
    with pytest.raises(HTTPException) as refused:
        _save(table, payload)

    assert refused.value.status_code == 404
    assert table.rows == {}
    assert table.steps == ["EVIDENCE"]


def test_without_sv_storage_the_scoring_is_saved_without_evidence(monkeypatch) -> None:
    # A family with no assembly has no SV storage to read. The scoring is kept, with no
    # snapshot, so a sign-out counts it as unverified evidence.
    table = _ReviewTable()
    reads = _patch_evidence(monkeypatch, table, sv_record())
    no_assembly = types.SimpleNamespace(
        family_uuid=_FAMILY, family_id="FAM1", project_ids=["p1"], assembly_name=None, scope=AnalysisScope()
    )
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))), context=no_assembly)

    assert table.rows["sv1"]["cnv_class"] == "cnv_class_5"
    assert table.rows["sv1"]["cnv_evidence_snapshot"] is None
    assert reads == []


# --- two callers of one SV: the row the classification was made on ---------------------------------

# One deletion called twice under one id, as a package's NeedlR call and an uploaded Sniffles
# call of it are: NeedlR annotates its genes, their pLI and the inheritance; the
# upload's genes come from the gene loci, and it carries neither. Each caller's call is a row
# of its own, and the upload's has the lower storage key: the row the save froze, and the drift
# check read, whatever row the classification was made on.


def _both_callers(**needlr_overrides) -> list[StructuralVariantRecord]:
    return [upload_row(), needlr_row(**needlr_overrides)]


def test_the_two_callers_rows_give_a_classification_other_evidence() -> None:
    upload, needlr = (sv_evidence(row) for row in _both_callers())
    assert (needlr["source"], needlr["pli"], needlr["inheritance"], needlr["gene_symbols"]) == (
        "needlr",
        0.99,
        "de_novo",
        ["TCF4", "TXNL1"],
    )
    assert (upload["source"], upload["pli"], upload["inheritance"], upload["gene_symbols"]) == (
        "sniffles",
        None,
        None,
        ["TCF4"],
    )


def test_a_scoring_freezes_the_row_of_the_caller_it_was_made_on(monkeypatch) -> None:
    table = _ReviewTable()
    reads = _patch_evidence(monkeypatch, table, *_both_callers())

    # Made on the NeedlR row: its pLI, inheritance and genes, not the upload's.
    _save(table, StructuralVariantReviewUpdate(source="needlr", cnv_acmg=_scoring(("2A", 1.0, True))))
    snapshot = table.rows["sv1"]["cnv_evidence_snapshot"]
    assert snapshot["evidence"] == sv_evidence(needlr_row())
    assert snapshot["evidence_hash"] == canonical_hash(sv_evidence(needlr_row()))

    # Made on the upload's row: its evidence, without NeedlR's pLI and inheritance.
    _save(table, StructuralVariantReviewUpdate(source="sniffles", cnv_acmg=_scoring(("2A", 1.0, True))))
    assert table.rows["sv1"]["cnv_evidence_snapshot"]["evidence"] == sv_evidence(upload_row())

    assert reads == [("sv1", "needlr"), ("sv1", "sniffles")]


def test_a_scoring_naming_no_caller_takes_the_svs_one_row(monkeypatch) -> None:
    # A scoring that names no caller: with one caller there is no doubt which row it was.
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, needlr_row())
    _save(table, StructuralVariantReviewUpdate(cnv_acmg=_scoring(("2A", 1.0, True))))
    assert table.rows["sv1"]["cnv_evidence_snapshot"]["evidence"] == sv_evidence(needlr_row())


def test_a_scoring_naming_no_caller_of_an_sv_two_callers_share_is_refused_and_writes_nothing(
    monkeypatch,
) -> None:
    # Which row it was made on cannot be told: refused, not frozen from the lowest key.
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, *_both_callers())
    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(tags=["report"], cnv_acmg=_scoring(("2A", 1.0, True))))

    assert refused.value.status_code == 422
    assert "(needlr, sniffles)" in refused.value.detail
    assert "(source)" in refused.value.detail
    assert table.rows == {}
    assert table.steps == ["EVIDENCE"]


def test_a_scoring_named_for_a_caller_without_a_row_is_refused(monkeypatch) -> None:
    table = _ReviewTable()
    _patch_evidence(monkeypatch, table, *_both_callers())
    with pytest.raises(HTTPException) as refused:
        _save(table, StructuralVariantReviewUpdate(source="spectre", cnv_acmg=_scoring(("2A", 1.0, True))))

    assert refused.value.status_code == 404
    assert table.rows == {}


def test_a_save_without_a_scoring_needs_no_caller(monkeypatch) -> None:
    # The caller matters only to the evidence a scoring freezes: a note save of an SV two
    # callers share is kept, whatever caller it names or leaves out.
    table = _ReviewTable()
    reads = _patch_evidence(monkeypatch, table, *_both_callers())
    _save(table, StructuralVariantReviewUpdate(note="seen"))
    _save(table, StructuralVariantReviewUpdate(note="seen twice", source="needlr"))
    assert (table.rows["sv1"]["note"], table.rows["sv1"]["cnv_evidence_snapshot"], reads) == (
        "seen twice",
        None,
        [("sv1", None), ("sv1", "needlr")],
    )


def test_the_drift_check_compares_each_classification_with_its_own_callers_row(monkeypatch) -> None:
    reviews = [_review("sv-needlr", frozen_snapshot(needlr_row())), _review("sv-upload", frozen_snapshot(upload_row()))]
    looked_up = _patch_current(monkeypatch, {"sv-needlr": _both_callers(), "sv-upload": _both_callers()})
    out = asyncio.run(_structural_drift(_Session(reviews), FAMILY_CONTEXT))

    # Neither caller's row changed: neither classification drifted, although the other
    # caller's row of its SV has other genes, no pLI or no inheritance.
    assert (out["checked"], out["drifted_count"], out["drifted"]) == (2, 0, [])
    assert sorted(looked_up) == [("u1", "sv-needlr", "needlr"), ("u1", "sv-upload", "sniffles")]

    # The drift of one of the family's analyses checks its own classifications and the shared
    # ones, never another analysis's: neither read nor counted (analysis_reviews).
    looked_up.clear()
    reviews = [
        {**_review("sv-needlr", frozen_snapshot(needlr_row())), "analysis": "long_read_wgs"},
        {**_review("sv-upload", frozen_snapshot(upload_row())), "analysis": "short_read_wgs"},
    ]
    long_read = types.SimpleNamespace(
        **{**vars(FAMILY_CONTEXT), "scope": AnalysisScope(analysis="long_read_wgs", held=frozenset({"long_read_wgs", "short_read_wgs"}))}
    )
    out = asyncio.run(_structural_drift(_Session(reviews), long_read))
    assert (out["checked"], out["drifted_count"]) == (1, 0)
    assert looked_up == [("u1", "sv-needlr", "needlr")]


def test_a_change_to_the_classified_callers_row_is_drift_and_one_to_another_callers_is_not(
    monkeypatch,
) -> None:
    reviews = [_review("sv-needlr", frozen_snapshot(needlr_row())), _review("sv-upload", frozen_snapshot(upload_row()))]
    # A re-import moves the NeedlR call's genes; the upload's row stays as it was.
    moved = _both_callers(gene_symbols=["TCF4"])
    _patch_current(monkeypatch, {"sv-needlr": moved, "sv-upload": moved})
    out = asyncio.run(_structural_drift(_Session(reviews), FAMILY_CONTEXT))

    [entry] = out["drifted"]
    assert (entry["variant_id"], entry["status"], entry["changed"]) == ("sv-needlr", "drifted", ["gene_symbols"])
    assert (entry["evidence_from"]["source"], entry["evidence_to"]["source"]) == ("needlr", "needlr")
    assert entry["evidence_to"]["gene_symbols"] == ["TCF4"]


def test_a_classification_whose_callers_row_is_gone_is_missing_while_another_caller_calls_the_sv(
    monkeypatch,
) -> None:
    # Its evidence was NeedlR's: the upload's call of the SV is other evidence, not that
    # evidence changed.
    _patch_current(monkeypatch, {"sv-needlr": [upload_row()]})
    out = asyncio.run(
        _structural_drift(
            _Session([_review("sv-needlr", frozen_snapshot(needlr_row()))]), FAMILY_CONTEXT
        )
    )

    [entry] = out["drifted"]
    assert (entry["status"], entry["changed"], entry["evidence_to"]) == ("variant_missing", [], None)
    assert entry["evidence_from"] == sv_evidence(needlr_row())


def test_the_drift_check_of_evidence_that_names_no_caller_reads_every_callers_row(monkeypatch) -> None:
    # Only to tell an SV still in the data (unknown) from one no longer there.
    nameless = frozen_snapshot()
    nameless["evidence"].pop("source")
    nameless["evidence_hash"] = canonical_hash(nameless["evidence"])
    looked_up = _patch_current(monkeypatch, {"sv1": _both_callers()})
    out = asyncio.run(_structural_drift(_Session([_review("sv1", nameless)]), FAMILY_CONTEXT))
    assert [item["status"] for item in out["drifted"]] == ["unknown"]
    assert looked_up == [("u1", "sv1", None)]

    _patch_current(monkeypatch, {})
    out = asyncio.run(_structural_drift(_Session([_review("sv1", nameless)]), FAMILY_CONTEXT))
    assert [item["status"] for item in out["drifted"]] == ["variant_missing"]


def test_the_sv_review_request_names_the_caller_and_the_small_variant_one_does_not() -> None:
    from backend.app.main import app

    spec = app.openapi()
    schemas = spec["components"]["schemas"]

    def _body(path: str) -> dict:
        ref = spec["paths"][path]["put"]["requestBody"]["content"]["application/json"]["schema"]["$ref"]
        return schemas[ref.rsplit("/", 1)[-1]]

    sv_body = _body("/api/families/{family_id}/structural-variants/{variant_id}/review")
    small_body = _body("/api/families/{family_id}/small-variants/{variant_id}/review")
    assert "source" in sv_body["properties"] and "source" not in sv_body.get("required", [])
    assert "source" not in small_body["properties"]
    assert StructuralVariantReviewUpdate.model_validate({"source": "needlr"}).source == "needlr"
    assert StructuralVariantReviewUpdate.model_validate({}).source is None
