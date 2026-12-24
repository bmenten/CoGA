"""SV/CNV classification evidence and its sign-out drift gate, on real Postgres + ClickHouse
(TF-09a REQ-TRACE-014).

- The evidence is read from ClickHouse exactly as the SV page reads the SV, and an SV the
  family's data does not hold (another family's, one only in samples the view does not
  show, one on an assembly without SV storage) reads as absent. An uploaded Sniffles call
  of the same deletion, under the same id, is a row of its own: each caller's row is read
  with its own evidence, the named caller's alone when one is named, none for a caller
  that does not call it.
- End to end, through the real writers and readers: an SV imported into ClickHouse is
  classified through the real review save, which freezes its evidence and the SV
  callset's versions (from the real manifest row) into the real
  ``cnv_evidence_snapshot`` column. With the evidence unchanged, sign-out needs no
  acknowledgement. When a re-import changes the genes the CNV overlaps, sign-out is
  refused (nothing written or audited) until the drift is acknowledged with a reason,
  which is frozen with the drift and recorded in the audit event. Saving the scoring
  again refreezes the evidence and clears the drift. A reported SV whose scoring froze no
  evidence gates too. The whole signed history is one verified chain.
- Two callers of one SV, in a family whose id gives the upload's row the lower
  storage key (the row a read by the lowest key would take): the real save
  freezes the row of the caller it names, refuses one that names no caller (422) or a
  caller that does not call the SV (404) and writes nothing then, and takes the one row of
  an SV one caller calls; the drift check compares evidence frozen from NeedlR's row with
  NeedlR's row, so it is current while that row is, drifted when its genes move, and no
  longer in the data when NeedlR's call is gone, whatever the upload's row holds.

The family context, the Sample QC and the QC cut-off lookup are stubbed; the review
table, the manifest, the drift query, the ClickHouse reads and the sign-out writer are
real. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from backend.tests._signed_record_fixture import no_snapshot_structural_drift, sequencing_qc
from backend.tests._signout_dialogs import amending, sign_out_report_with_an_outcome, stub_no_finding_reviews
from backend.tests.integration._datastores import stored_signout_snapshot
from backend.tests._signed_record_fixture import json_of

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_SV_ID = "needlr_DEL_18_55000000"
_NEEDLR_ONLY = "needlr_DEL_18_60000000"
_REASON = "TXNL1 left the gene list after the re-annotation; class 5 rests on TCF4 alone."


def _context(
    family_uuid: str,
    family_id: str,
    project: str,
    samples=("PROBAND", "MOTHER", "FATHER"),
    assembly=_ASSEMBLY,
    assembly_id=None,
):
    """The family as the services read it: PROBAND and her parents, the pedigree linking them,
    whose calls give an SV its inheritance."""
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=family_id,
        project_ids=[project],
        sample_rows=[{"sample_id": sample} for sample in samples],
        sample_uuid_to_name={sample: sample for sample in samples},
        sample_name_to_uuid={sample: sample for sample in samples},
        affected_sample_names=list(samples),
        assembly_id=assembly_id,
        assembly_name=assembly,
        relationship_rows=[
            {
                "relationship_type": "parent_child",
                "sample_id_a": parent,
                "sample_id_b": "PROBAND",
                "role_a": parent.lower(),
                "role_b": "child",
            }
            for parent in ("MOTHER", "FATHER")
            if parent in samples and "PROBAND" in samples
        ],
    )


def _sv(genes: list[str], *, variant_id: str = _SV_ID, sample: str = "PROBAND"):
    from backend.app.services.clickhouse_variant_records import (
        StructuralVariantCall,
        StructuralVariantRecord,
    )

    info = {"SVTYPE": "DEL", "Genes": ",".join(genes), "pLI": "0.99", "Inheritance": "de_novo"}
    # The proband carries it, NeedlR found it in neither parent: de novo by the calls.
    parents = [
        StructuralVariantCall(sample=parent, gt="./.", qual=60.0, read_support=0, filter="PASS")
        for parent in ("MOTHER", "FATHER")
    ]
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="18",
        start=55_000_000,
        end=55_400_000,
        sv_type="DEL",
        source="needlr",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-400_000,
        filters=["PASS"],
        gene_symbols=list(genes),
        annotations=[{"source": "needlr", "ref": "N", "alt": "<DEL>", "info": info}],
        calls=[StructuralVariantCall(sample=sample, gt="0/1", qual=60.0, read_support=12, filter="PASS"), *parents],
    )


def _sniffles_upload(*, variant_id: str = _SV_ID, sample: str = "PROBAND"):
    """An uploaded Sniffles call of the same deletion: its genes from the gene loci, and
    neither a pLI nor an inheritance."""
    from backend.app.services.clickhouse_variant_records import (
        StructuralVariantCall,
        StructuralVariantRecord,
    )

    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="18",
        start=55_000_000,
        end=55_400_000,
        sv_type="DEL",
        source="sniffles",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=-400_000,
        filters=["PASS"],
        gene_symbols=["TCF4"],
        annotations=[{"source": "sniffles", "ref": "N", "alt": "<DEL>", "info": {"SVTYPE": "DEL", "SUPPORT": "14"}}],
        calls=[StructuralVariantCall(sample=sample, gt="0/1", qual=55.0, read_support=14, filter="PASS")],
    )


# Postgres is asked only for a parent's depth over an SV, which neither caller here has bins of.
_NO_SESSION: Any = None


async def _page_records(context: Any) -> list[Any]:
    """The family's SVs as the SV page reads them: their rows, their annotation and what the parents
    show of them."""
    from backend.app.services.clickhouse_family_sv_annotations import _with_structural_annotations
    from backend.app.services.clickhouse_family_sv_search import _fetch_structural_variant_rows
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
    from backend.app.services.sv_parent_evidence import with_parent_calls, with_parent_depths

    pedigree = _family_pedigree(context)
    rows = await _fetch_structural_variant_rows(context, StructuralVariantQueryFilters(page=1, page_size=10))
    called = await with_parent_calls(context, rows, pedigree)
    return await _with_structural_annotations(
        context, await with_parent_depths(_NO_SESSION, context, called, pedigree)
    )


def test_the_evidence_is_read_as_the_sv_page_reads_the_sv() -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.app.services.structural_variant_evidence import (
        fetch_structural_variant_records,
        structural_evidence,
    )

    from backend.app.services.small_variant_inheritance_pairs import _family_pedigree

    family_uuid, project = str(uuid4()), str(uuid4())
    ctx = _context(family_uuid, "FAM-SV-EVIDENCE", project)
    pedigree = _family_pedigree(ctx)

    async def _run() -> None:
        try:
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            await insert_structural_variant_records(
                _ASSEMBLY,
                family_uuid,
                [project],
                [_sv(["TCF4", "TXNL1"]), _sv(["DCC"], variant_id=_NEEDLR_ONLY), _sniffles_upload()],
            )
            [fetched] = await fetch_structural_variant_records(_NO_SESSION, ctx, _SV_ID, source="needlr")
            page = {
                (record.variant_id, record.source): record
                for record in await _page_records(ctx)
            }
            # What is frozen is what the page gives the classification dialog, row by row,
            # with the calls the page lists and what the parents show.
            assert fetched.calls == page[(_SV_ID, "needlr")].calls
            # The gene count and the dosage come from the assembly's own references, not from the
            # row: they are read with it (``read_structural_evidence``) and checked where the save
            # freezes them.
            def of_the_row(record: Any) -> dict[str, Any]:
                return structural_evidence(record, pedigree, gene_count=1, dosage=None)

            evidence = of_the_row(fetched)
            assert evidence == of_the_row(page[(_SV_ID, "needlr")])
            assert evidence["gene_symbols"] == ["TCF4", "TXNL1"]
            assert (evidence["inheritance"], evidence["sv_type"]) == ("de_novo", "DEL")
            assert (evidence["chrom"], evidence["start"], evidence["end"]) == ("18", 55_000_000, 55_400_000)

            # The upload's call of the deletion, under the same id, is a row of its own,
            # with the upload's evidence.
            [upload] = await fetch_structural_variant_records(_NO_SESSION, ctx, _SV_ID, source="sniffles")
            upload_evidence = of_the_row(upload)
            assert upload_evidence == of_the_row(page[(_SV_ID, "sniffles")])
            assert (
                upload_evidence["source"],
                upload_evidence["gene_symbols"],
                upload_evidence["inheritance"],
            ) == ("sniffles", ["TCF4"], None)
            # Named by no caller: each caller's row, in storage-key order; a caller that does
            # not call it: none; an SV one caller calls: that caller's row.
            both = await fetch_structural_variant_records(_NO_SESSION, ctx, _SV_ID)
            assert sorted(record.source for record in both) == ["needlr", "sniffles"]
            assert [record.variant_key for record in both] == sorted(record.variant_key for record in both)
            assert await fetch_structural_variant_records(_NO_SESSION, ctx, _SV_ID, source="spectre") == []
            assert [record.source for record in await fetch_structural_variant_records(_NO_SESSION, ctx, _NEEDLR_ONLY)] == [
                "needlr"
            ]

            # Absent from the family's data.
            assert await fetch_structural_variant_records(_NO_SESSION, ctx, "no-such-sv") == []
            other_family = _context(str(uuid4()), "FAM-OTHER", project)
            assert await fetch_structural_variant_records(_NO_SESSION, other_family, _SV_ID) == []
            hidden = _context(family_uuid, "FAM-SV-EVIDENCE", project, samples=("SOMEONE_ELSE",))
            assert await fetch_structural_variant_records(_NO_SESSION, hidden, _SV_ID) == []
            no_storage = _context(family_uuid, "FAM-SV-EVIDENCE", project, assembly=f"nosv{uuid4().hex[:8]}")
            assert await fetch_structural_variant_records(_NO_SESSION, no_storage, _SV_ID) == []
        finally:
            await close_clickhouse_client()

    asyncio.run(_run())


def test_sign_out_gates_on_the_drift_of_a_reported_cnvs_evidence(monkeypatch) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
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
    from backend.app.services import annotation_manifest_service as ams
    from backend.app.services import classification_drift_service as cds
    from backend.app.services import report_signout_service as rss
    from backend.app.services import signout_check
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
        replace_family_structural_variants,
    )
    from backend.app.services.sample_integrity_qc import SampleIntegrityReport
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    label = f"sv-evidence-{uuid4()}"
    project = str(uuid4())
    holder: dict = {}

    def _ctx_now():
        return _context(holder["uuid"], label, project)

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return _ctx_now()

    async def _qc(
        session, *, family_id, user, project_id=None, shared_nipt=None, analysis_types=None, signout_scope=None,
        analysis=None,
    ):
        return SampleIntegrityReport(overall_status="pass")

    async def _sequencing_qc(session, context, scope=None):
        return sequencing_qc()

    # One authorised view of the family, wherever a service builds it.
    for module in (rss, cds, ams, signout_check):
        monkeypatch.setattr(module, "build_family_metadata_context", _ctx)
    monkeypatch.setattr(rss, "get_family_sample_integrity_qc", _qc)
    monkeypatch.setattr(rss, "_canonical_sequencing_qc", _sequencing_qc)
    # No repeat or Paraphase call, and no review of one (finding_review_pg).
    stub_no_finding_reviews(monkeypatch)

    user = SimpleNamespace(username="signer", email="signer@example.org", id=None, role="supervisor")
    scoring = CnvAcmgClassificationPayload(
        kind="loss", criteria=[CnvAcmgCriterion(code="2A", points=1.0, accepted=True)]
    )

    counts = {
        "report_signouts": text("SELECT count(*) FROM report_signouts WHERE family_identifier = :f"),
        "clinical_audit_events": text(
            "SELECT count(*) FROM clinical_audit_events WHERE family_identifier = :f"
        ),
    }

    async def _count(session, table: str) -> int:
        return (await session.execute(counts[table], {"f": label})).scalar_one()

    async def _run() -> None:
        try:
            await init_postgres_schema()
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            sm = get_postgres_sessionmaker()

            # A family whose SV callset declared its annotation versions.
            async with sm() as s:
                holder["uuid"] = (
                    await s.execute(
                        text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"),
                        {"f": label},
                    )
                ).scalar_one()
                await s.execute(
                    text(
                        "INSERT INTO family_annotation_manifest (family_id, analysis_type, modules, source, recorded_by) "
                        "VALUES (CAST(:f AS uuid), 'unspecified', CAST(:m AS jsonb), 'vcf_header', 'import (vcf_header)')"
                    ),
                    {
                        "f": holder["uuid"],
                        "m": json.dumps(
                            {
                                "gencode": {"version": "49", "by_modality": {"snv": "49", "sv": "45"}},
                                "needlr": {"version": "0.4.2", "by_modality": {"sv": "0.4.2"}},
                                "clinvar": {"version": "2026-05", "by_modality": {"snv": "2026-05"}},
                            }
                        ),
                    },
                )
                await s.commit()

            # The CNV is imported, then classified and reported through the real save.
            await insert_structural_variant_records(
                _ASSEMBLY, holder["uuid"], [project], [_sv(["TCF4", "TXNL1"])]
            )
            async with sm() as s:
                await upsert_structural_variant_review(
                    s,
                    context=_ctx_now(),
                    variant_id=_SV_ID,
                    payload=StructuralVariantReviewUpdate(tags=["report"], cnv_acmg=scoring, source="needlr"),
                    user=user,
                )
            async with sm() as s:
                frozen = (
                    await s.execute(
                        text(
                            "SELECT cnv_evidence_snapshot FROM structural_variant_reviews "
                            "WHERE family_id = CAST(:f AS uuid) AND variant_id = :v"
                        ),
                        {"f": holder["uuid"], "v": _SV_ID},
                    )
                ).scalar_one()
            assert frozen["evidence"]["gene_symbols"] == ["TCF4", "TXNL1"]
            assert frozen["evidence"]["inheritance"] == "de_novo"
            # The versions of the SV callset, not of its SNVs.
            assert frozen["versions"] == {"gencode": "45", "needlr": "0.4.2"}

            # (a) Evidence unchanged: sign-out needs no acknowledgement.
            async with sm() as s:
                v1 = await sign_out_report_with_an_outcome(rss.sign_out_report, s, family_id=label, user=user)
            assert v1["version"] == 1 and v1["drift_acknowledged"] is False
            async with sm() as s:
                stored = await stored_signout_snapshot(s, label, 1)
            assert stored["structural_drift"] == {"checked": 1, "drifted_count": 0, "drifted": []}
            [reported] = stored["reported_structural_variants"]
            assert reported["evidence_snapshot"]["evidence_hash"] == frozen["evidence_hash"]

            # (b) A re-import changes the genes the CNV overlaps: the drift is reported and
            # sign-out is refused, with nothing written or audited.
            await replace_family_structural_variants(_ASSEMBLY, holder["uuid"], [project], [_sv(["TCF4"])])
            async with sm() as s:
                drift = await cds.evaluate_classification_drift(s, family_id=label, user=user)
            [entry] = drift["structural"]["drifted"]
            assert (entry["variant_id"], entry["status"]) == (_SV_ID, "drifted")
            assert "gene_symbols" in entry["changed"]
            assert entry["evidence_to"]["gene_symbols"] == ["TCF4"]
            async with sm() as s:
                events_before = await _count(s, "clinical_audit_events")
                with pytest.raises(HTTPException) as refused:
                    await rss.sign_out_report(s, family_id=label, user=user)
                await s.rollback()
            assert refused.value.status_code == 409
            refusal: Any = refused.value.detail
            assert refusal["gate"] == "evidence_drift"
            assert "structural-variant or CNV" in refusal["message"]
            async with sm() as s:
                assert await _count(s, "report_signouts") == 1
                assert await _count(s, "clinical_audit_events") == events_before
                with pytest.raises(HTTPException) as no_reason:
                    await rss.sign_out_report(
                        s, family_id=label, user=user, acknowledge_drift=True, drift_acknowledgement_reason=" "
                    )
                await s.rollback()
            assert no_reason.value.status_code == 422

            # (c) Acknowledged with a reason and the fingerprint of the drift the refusal listed,
            # as its dialog sends it: frozen with the drift, and audited.
            async with sm() as s:
                v2 = await sign_out_report_with_an_outcome(
                    rss.sign_out_report,
                    s,
                    family_id=label,
                    user=user,
                    amendment=amending(1),
                    acknowledge_drift=True,
                    drift_acknowledgement_reason=_REASON,
                    drift_concerns_fingerprint=refusal["concerns_fingerprint"],
                )
            assert v2["version"] == 2 and v2["drift_acknowledged"] is True
            async with sm() as s:
                stored = await stored_signout_snapshot(s, label, 2)
                assert stored["structural_drift"]["drifted_count"] == 1
                assert stored["structural_drift"]["drifted"][0]["evidence_to"]["gene_symbols"] == ["TCF4"]
                assert stored["drift_acknowledgement_reason"] == _REASON
                after = (
                    await s.execute(
                        text(
                            "SELECT after FROM clinical_audit_events "
                            "WHERE family_identifier = :f AND action = 'sign_out' ORDER BY created_at DESC LIMIT 1"
                        ),
                        {"f": label},
                    )
                ).scalar_one()
                after = json.loads(after) if isinstance(after, str) else after
                assert (after["drifted_count"], after["structural_drifted_count"]) == (1, 1)
                assert after["drift_acknowledgement_reason"] == _REASON
                assert after["drift_concerns_fingerprint"] == refusal["concerns_fingerprint"]
                check = await signout_check.compare_report_with_latest_signout(s, family_id=label, user=user)
                assert check["version"] == 2 and check["matches"] is True, check

            # (d) Re-reviewed: saving the scoring again freezes the evidence as it is now,
            # and the drift clears.
            async with sm() as s:
                await upsert_structural_variant_review(
                    s,
                    context=_ctx_now(),
                    variant_id=_SV_ID,
                    payload=StructuralVariantReviewUpdate(tags=["report"], cnv_acmg=scoring, source="needlr"),
                    user=user,
                )
            async with sm() as s:
                drift = await cds.evaluate_classification_drift(s, family_id=label, user=user)
                assert drift["structural"] == {"checked": 1, "drifted_count": 0, "drifted": []}
                check = await signout_check.compare_report_with_latest_signout(s, family_id=label, user=user)
                assert set(check["changed_sections"]) == {"reported_structural_variants", "structural_drift"}
            async with sm() as s:
                v3 = await sign_out_report_with_an_outcome(
                    rss.sign_out_report, s, family_id=label, user=user, amendment=amending(2)
                )
            assert v3["version"] == 3 and v3["drift_acknowledged"] is False

            # (e) A reported SV whose scoring froze no evidence (saved where no SV storage
            # could be read) gates too.
            async with sm() as s:
                await upsert_structural_variant_review(
                    s,
                    context=_context(holder["uuid"], label, project, assembly=None),
                    variant_id="needlr_DUP_7_1000000",
                    payload=StructuralVariantReviewUpdate(tags=["report"], cnv_acmg=scoring),
                    user=user,
                )
            async with sm() as s:
                with pytest.raises(HTTPException) as unverified:
                    await rss.sign_out_report(s, family_id=label, user=user)
                await s.rollback()
            assert unverified.value.status_code == 409
            async with sm() as s:
                body = json_of(await rss.build_report_snapshot(s, family_id=label, user=user))
            [scored] = [sv for sv in body["reported_structural_variants"] if sv["variant_id"] == "needlr_DUP_7_1000000"]
            assert scored["classified_by"] == user.username
            assert (
                no_snapshot_structural_drift(
                    "needlr_DUP_7_1000000",
                    cnv_class="cnv_class_5",
                    classified_by=scored["classified_by"],
                    classified_at=scored["classified_at"],
                )
                in body["structural_drift"]["drifted"]
            )

            # The whole signed history is one verified chain.
            async with sm() as s:
                chain = await rss.verify_report_signout_chain(s, label)
                assert chain.verified and chain.rows_checked == 3, chain
        finally:
            await close_postgres_engine()
            await close_clickhouse_client()

    asyncio.run(_run())


# --- two callers of one SV ------------------------------------------------------------


# The transcripts the deletion (chr18:55,000,000-55,400,000) is read on: an exon of TCF4 inside
# it, and TXNL1 spanning it with its exons outside, so the deletion lies in that gene's intron.
# Its caller lists both genes; one is hit over an exon, its last.
_SV_TRANSCRIPTS = [
    ("TCF4", "TX-TCF4", [(54_900_000, 54_900_100), (55_100_000, 55_100_200)]),
    ("TXNL1", "TX-TXNL1", [(54_000_000, 54_000_100), (56_000_000, 56_000_100)]),
]


# ClinGen's own dosage file scores TCF4 3 for haploinsufficiency; TXNL1 was not looked up in it. The
# knowledgebase holds one region the deletion covers for 95 %, and one that holds the deletion.
_DOSAGE_CURATED = {"clingen_dosage_assertions": [{"hgnc_id": "HGNC:1", "haploinsufficiency": "3", "triplosensitivity": "0"}]}
_KNOWLEDGEBASE = "\n".join(
    [
        "cnv_id\tsyndrome_name\tchromosome\tstart\tend\tcytoband\tsource\tsource_id\thi_score\tts_score",
        "kb1\tREGION_A\tchr18\t55020001\t55420000\t18q21\tClinGen\tISCA-1\t3\t0",
        "kb2\tREGION_QUIET\tchr18\t54000001\t56000000\t18q21\tClinGen\tISCA-2\t40\t40",
    ]
)


async def _seeded_gene_assembly(session) -> tuple[str, str]:
    """A species and an assembly of their own holding ``_SV_TRANSCRIPTS`` and what ClinGen's curation
    says of them; their ids."""
    from backend.app.services.reference_parsers import REFERENCE_DATASET_LOADERS
    from backend.tests.integration._datastores import fresh_assembly, fresh_species

    species = await fresh_species(session, f"sv-evidence {uuid4()}")
    assembly = await fresh_assembly(session, species, f"sv-evidence-{uuid4()}")
    for gene, transcript, exons in _SV_TRANSCRIPTS:
        await _insert_gene(session, assembly, gene, transcript, exons)
    await session.execute(
        text(
            "INSERT INTO gene_info (assembly_id, hgnc_symbol, extra, source_status) "
            "VALUES (CAST(:a AS uuid), 'TCF4', CAST(:extra AS jsonb), CAST(:status AS jsonb))"
        ),
        {
            "a": assembly,
            "extra": json.dumps(_DOSAGE_CURATED),
            "status": json.dumps({"clingen_dosage": {"status": "success", "release": "2026-12-01"}}),
        },
    )
    await REFERENCE_DATASET_LOADERS["clinical_cnvs"].load(session, assembly, _KNOWLEDGEBASE)
    await session.commit()
    return species, assembly


async def _insert_gene(session, assembly: str, gene: str, transcript: str, exons: list[tuple[int, int]]) -> None:
    await session.execute(
        text(
            """
            INSERT INTO genes (assembly_id, gene_id, hgnc_symbol, chr, start, "end", exons, strand,
                               biotype, description, source, extra)
            VALUES (CAST(:assembly AS uuid), :transcript, :gene, '18', :start, :end, CAST(:exons AS jsonb),
                    1, 'protein_coding', '', 'test', CAST(:extra AS jsonb))
            """
        ),
        {
            "assembly": assembly,
            "transcript": transcript,
            "gene": gene,
            "start": exons[0][0],
            "end": exons[-1][1],
            "exons": json.dumps([{"name": f"exon{i}", "start": a, "end": b} for i, (a, b) in enumerate(exons, 1)]),
            "extra": json.dumps({"gene_type": "protein_coding", "tags": ["MANE_Select"]}),
        },
    )


async def _drop_gene_assembly(session, species: str, assembly: str) -> None:
    await session.execute(text("DELETE FROM assemblies WHERE id = CAST(:a AS uuid)"), {"a": assembly})
    await session.execute(text("DELETE FROM species WHERE id = CAST(:s AS uuid)"), {"s": species})
    await session.commit()


def _upload_keyed_lower() -> str:
    """A family id under which the upload's row of ``_SV_ID`` has the lower storage key: the
    row the save froze, and the drift check read, whatever row a classification was made on."""
    from backend.app.services.clickhouse_variant_ids import structural_variant_key

    while True:
        family_uuid = str(uuid4())
        keys = {
            caller: structural_variant_key(_ASSEMBLY, family_uuid, _SV_ID, source=caller)
            for caller in ("needlr", "sniffles")
        }
        if keys["sniffles"] < keys["needlr"]:
            return family_uuid


async def _two_caller_family(sessionmaker, family_uuid: str, label: str, project: str) -> dict:
    """The family, with the deletion NeedlR and the upload both call and one NeedlR alone
    calls; returns the shared deletion's rows as the SV page reads them, by caller."""
    from backend.app.services.clickhouse_variant_storage import insert_structural_variant_records

    async with sessionmaker() as s:
        await s.execute(
            text("INSERT INTO families (id, family_id) VALUES (CAST(:id AS uuid), :f)"),
            {"id": family_uuid, "f": label},
        )
        await s.execute(
            text(
                "INSERT INTO family_annotation_manifest (family_id, analysis_type, modules, source, recorded_by) "
                "VALUES (CAST(:f AS uuid), 'unspecified', CAST(:m AS jsonb), 'vcf_header', 'import (vcf_header)')"
            ),
            {"f": family_uuid, "m": json.dumps({"needlr": {"version": "0.4.2", "by_modality": {"sv": "0.4.2"}}})},
        )
        await s.commit()
    await insert_structural_variant_records(
        _ASSEMBLY,
        family_uuid,
        [project],
        [_sv(["TCF4", "TXNL1"]), _sniffles_upload(), _sv(["DCC"], variant_id=_NEEDLR_ONLY)],
    )
    context = _context(family_uuid, label, project)
    rows = {
        record.source: record
        for record in await _page_records(context)
        if record.variant_id == _SV_ID
    }
    assert rows["sniffles"].variant_key < rows["needlr"].variant_key
    return rows


def test_a_classification_freezes_the_row_of_the_caller_it_was_made_on(monkeypatch) -> None:
    """The real save, on an SV NeedlR and the upload both call, the upload's row keyed lower:
    named for NeedlR's row it freezes NeedlR's evidence, named for the upload's the upload's.
    Naming no caller it is refused (422), and naming a caller that does not call the SV (404),
    neither writing anything; naming none for an SV one caller calls, it takes that row."""
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema
    from backend.app.schemas import CnvAcmgClassificationPayload, CnvAcmgCriterion, StructuralVariantReviewUpdate
    from backend.app.services import annotation_manifest_service as ams
    from backend.app.services.clickhouse_variant_storage import ensure_clickhouse_variant_tables
    from backend.app.services.structural_variant_evidence import read_structural_evidence
    from backend.app.services.structural_variant_review_pg import upsert_structural_variant_review

    family_uuid, project = _upload_keyed_lower(), str(uuid4())
    label = f"sv-own-caller-save-{uuid4()}"
    ctx = _context(family_uuid, label, project)
    seeded: tuple[str, str] | None = None

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return ctx

    monkeypatch.setattr(ams, "build_family_metadata_context", _ctx)
    user = SimpleNamespace(username="reviewer", email="reviewer@example.org", id=None, role="supervisor")
    scoring = CnvAcmgClassificationPayload(kind="loss", criteria=[CnvAcmgCriterion(code="2A", points=1.0, accepted=True)])

    async def _run() -> None:
        nonlocal ctx, seeded
        try:
            await init_postgres_schema()
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            sm = get_postgres_sessionmaker()
            # The transcripts the gene count is read on; the family's SVs stay in the ClickHouse
            # tables of ``_ASSEMBLY``, which its name keys.
            async with sm() as s:
                seeded = await _seeded_gene_assembly(s)
            ctx = _context(family_uuid, label, project, assembly_id=seeded[1])
            rows = await _two_caller_family(sm, family_uuid, label, project)

            async def _save(variant_id: str, **named) -> None:
                async with sm() as s:
                    await upsert_structural_variant_review(
                        s,
                        context=ctx,
                        variant_id=variant_id,
                        payload=StructuralVariantReviewUpdate(cnv_acmg=scoring, **named),
                        user=user,
                    )

            async def _stored(variant_id: str) -> tuple:
                async with sm() as s:
                    snapshot = (
                        await s.execute(
                            text(
                                "SELECT cnv_evidence_snapshot FROM structural_variant_reviews "
                                "WHERE family_id = CAST(:f AS uuid) AND variant_id = :v"
                            ),
                            {"f": family_uuid, "v": variant_id},
                        )
                    ).scalar_one_or_none()
                    events = (
                        await s.execute(
                            text("SELECT count(*) FROM clinical_audit_events WHERE family_identifier = :f"),
                            {"f": label},
                        )
                    ).scalar_one()
                return snapshot, events

            await _save(_SV_ID, source="needlr")
            needlr_snapshot, _ = await _stored(_SV_ID)
            async with sm() as s:
                assert needlr_snapshot["evidence"] == await read_structural_evidence(s, ctx, rows["needlr"])
            # The frozen gene count is the genes the deletion hits an exon of on the assembly's
            # transcripts: TCF4 alone, where the caller's list names two genes.
            frozen_evidence = needlr_snapshot["evidence"]
            assert (frozen_evidence["gene_symbols"], frozen_evidence["gene_count"]) == (["TCF4", "TXNL1"], 1)
            assert frozen_evidence["inheritance"] == "de_novo"
            # What ClinGen's curation says of it, with the file and the knowledgebase it was read from.
            dosage = frozen_evidence["dosage"]
            assert [(region["label"], region["score"], region["covered"], region["complete"]) for region in dosage["regions"]] == [
                ("REGION_A", 3, 0.95, True)
            ]
            assert [(gene["gene"], gene["part"], gene["exons"]) for gene in dosage["genes"]] == [("TCF4", "last_exon", [2])]
            assert (dosage["genes_not_read"], dosage["constrained_genes"]) == (1, [])
            assert ([region["label"] for region in dosage["benign"]["regions"]], dosage["benign"]["withheld"]) == (
                ["REGION_QUIET"],
                ["established"],
            )
            assert [release["release"] for release in dosage["dosage_releases"]] == ["2026-12-01"]

            await _save(_SV_ID, source="sniffles")
            upload_snapshot, events = await _stored(_SV_ID)
            async with sm() as s:
                assert upload_snapshot["evidence"] == await read_structural_evidence(s, ctx, rows["sniffles"])

            for named, status in (({}, 422), ({"source": "spectre"}, 404)):
                with pytest.raises(HTTPException) as refused:
                    await _save(_SV_ID, **named)
                assert refused.value.status_code == status
            assert await _stored(_SV_ID) == (upload_snapshot, events)

            await _save(_NEEDLR_ONLY)
            one_caller_snapshot, _ = await _stored(_NEEDLR_ONLY)
            assert one_caller_snapshot["evidence"]["source"] == "needlr"
            assert one_caller_snapshot["evidence"]["gene_symbols"] == ["DCC"]
        finally:
            if seeded is not None:
                async with get_postgres_sessionmaker()() as s:
                    await _drop_gene_assembly(s, *seeded)
            await close_postgres_engine()
            await close_clickhouse_client()

    asyncio.run(_run())


def test_the_drift_check_compares_the_evidence_with_the_row_it_was_frozen_from(monkeypatch) -> None:
    """Evidence frozen from NeedlR's row of an SV the upload also calls, the upload's row keyed
    lower, is compared with NeedlR's row: current while it is unchanged, although the upload's
    row has other genes and no inheritance; drifted when a re-import moves NeedlR's
    genes; no longer in the data when NeedlR's call is gone, although the upload still calls
    the SV."""
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.core.postgres import close_postgres_engine, get_postgres_sessionmaker, init_postgres_schema
    from backend.app.services import classification_drift_service as cds
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        replace_family_structural_variants,
    )
    from backend.app.services.structural_variant_evidence import (
        build_structural_evidence_snapshot,
        read_structural_evidence,
    )

    family_uuid, project = _upload_keyed_lower(), str(uuid4())
    label = f"sv-own-caller-drift-{uuid4()}"
    ctx = _context(family_uuid, label, project)
    seeded: tuple[str, str] | None = None

    async def _ctx(session, *, family_identifier, user, project_id=None, analysis=None):
        return ctx

    monkeypatch.setattr(cds, "build_family_metadata_context", _ctx)
    user = SimpleNamespace(username="reviewer", email="reviewer@example.org", id=None, role="supervisor")

    async def _run() -> None:
        nonlocal ctx, seeded
        try:
            await init_postgres_schema()
            await ensure_clickhouse_variant_tables(_ASSEMBLY)
            sm = get_postgres_sessionmaker()
            async with sm() as s:
                seeded = await _seeded_gene_assembly(s)
            assembly = seeded[1]
            ctx = _context(family_uuid, label, project, assembly_id=assembly)
            rows = await _two_caller_family(sm, family_uuid, label, project)
            # The evidence a classification made on the NeedlR row freezes, its gene count read
            # on the assembly's transcripts.
            async with sm() as s:
                evidence = await read_structural_evidence(s, ctx, rows["needlr"])
            assert (evidence["gene_symbols"], evidence["gene_count"]) == (["TCF4", "TXNL1"], 1)
            frozen = build_structural_evidence_snapshot(
                evidence, {}, captured_at=datetime.now(timezone.utc)
            )
            async with sm() as s:
                await s.execute(
                    text(
                        "INSERT INTO structural_variant_reviews "
                        "(family_id, analysis, variant_id, cnv_class, cnv_evidence_snapshot, classified_by, "
                        "classified_at, updated_by) VALUES (CAST(:f AS uuid), '', :v, 'cnv_class_5', "
                        "CAST(:snapshot AS jsonb), 'reviewer', now(), 'reviewer')"
                    ),
                    {"f": family_uuid, "v": _SV_ID, "snapshot": json.dumps(frozen)},
                )
                await s.commit()

            async def _structural() -> dict:
                async with sm() as s:
                    return (await cds.evaluate_classification_drift(s, family_id=label, user=user))["structural"]

            assert await _structural() == {"checked": 1, "drifted_count": 0, "drifted": []}

            async def _reload(sql: str) -> None:
                async with sm() as s:
                    await s.execute(text(sql), {"a": assembly})
                    await s.commit()

            # A knowledgebase that moves the region's end by 10 kb: the deletion still covers it whole.
            # One that no longer scores it 3: the classification lost what 2A rested on.
            region = "UPDATE clinical_cnvs SET {} WHERE assembly_id = CAST(:a AS uuid) AND label = 'REGION_A'"
            await _reload(region.format('"end" = 55410000'))
            assert (await _structural())["drifted_count"] == 0
            await _reload(region.format("hi_score = 2"))
            [entry] = (await _structural())["drifted"]
            assert (entry["status"], entry["changed"]) == ("drifted", ["dosage_regions"])
            assert entry["evidence_to"]["dosage"]["regions"] == []
            await _reload(region.format("hi_score = 3"))

            # A gene reference that no longer places the deletion over an exon of TCF4: the gene ClinGen
            # scores 3 is gone. The gene count moved with it, inside the first tier of section 3.
            async with sm() as s:
                await s.execute(
                    text("DELETE FROM genes WHERE assembly_id = CAST(:a AS uuid) AND gene_id = 'TX-TCF4'"),
                    {"a": assembly},
                )
                await s.commit()
            [entry] = (await _structural())["drifted"]
            assert (entry["status"], entry["changed"]) == ("drifted", ["dosage_genes"])
            assert (entry["evidence_from"]["gene_count"], entry["evidence_to"]["gene_count"]) == (1, 0)
            async with sm() as s:
                await _insert_gene(s, assembly, *_SV_TRANSCRIPTS[0])
                await s.commit()
            assert await _structural() == {"checked": 1, "drifted_count": 0, "drifted": []}

            await replace_family_structural_variants(
                _ASSEMBLY, family_uuid, [project], [_sv(["TCF4"]), _sniffles_upload()]
            )
            # Its genes and the annotation that lists them moved; nothing the upload's row
            # holds is compared.
            [entry] = (await _structural())["drifted"]
            assert (entry["status"], entry["changed"]) == ("drifted", ["gene_symbols", "annotations"])
            assert (entry["evidence_to"]["source"], entry["evidence_to"]["gene_symbols"]) == ("needlr", ["TCF4"])

            await delete_family_structural_variants(_ASSEMBLY, family_uuid, source="needlr")
            [entry] = (await _structural())["drifted"]
            assert (entry["status"], entry["evidence_to"]) == ("variant_missing", None)
            assert entry["evidence_from"] == frozen["evidence"]
        finally:
            if seeded is not None:
                async with get_postgres_sessionmaker()() as s:
                    await _drop_gene_assembly(s, *seeded)
            await close_postgres_engine()
            await close_clickhouse_client()

    asyncio.run(_run())
