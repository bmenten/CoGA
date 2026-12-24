from __future__ import annotations

import asyncio
import types
from datetime import date, datetime, timezone
from typing import Any

import pytest

from backend.tests._query_results import MappingRows
from backend.app.services import classification_drift_service as cds
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services import small_variant_review_acmg as acmg
from backend.app.schemas import ClinvarCogaOut
from backend.app.services.clinvar_coga import NO_CLINVAR_COGA, ClinvarCogaRead
from backend.app.services.family_people import FamilyPeople
from backend.app.services.small_variant_review_acmg import build_evidence_snapshot
from backend.app.services import clickhouse_family_annotations

_WHEN = datetime(2026, 6, 25, tzinfo=timezone.utc)
_RELEASE = date(2026, 11, 22)
# The family's assembly, whose gene profiles the constraint lookup reads.
_ASSEMBLY_ID = "assembly-uuid"


def _freeze(record, gene_missense_z: float | None = None, clinvar_coga: list | None = None) -> dict:
    """The snapshot a save freezes, its gene's missense Z as the gene profile gives it."""
    return build_evidence_snapshot(record, _WHEN, gene_missense_z=gene_missense_z, clinvar_coga=clinvar_coga or [])


def _now(record, gene_missense_z: float | None = None, clinvar_coga: list | None = None) -> dict:
    """The evidence as the drift check reads it now."""
    return cds._current_evidence(record, gene_missense_z=gene_missense_z, clinvar_coga=clinvar_coga or [])


@pytest.fixture(autouse=True)
def no_clinvar_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """No ClinVar release of CoGA's own: each record holds no ALT value (the stand-in records
    name no alleles). The tests of ``clinvar_coga`` drift pass values of their own."""

    async def read(_session: Any, assembly_name: Any) -> ClinvarCogaRead:
        return NO_CLINVAR_COGA

    async def by_id(_read: Any, records: Any) -> dict:
        return {key: [] for key in records}

    for module in (cds, acmg):
        monkeypatch.setattr(module, "clinvar_coga_read", read)
        monkeypatch.setattr(module, "clinvar_coga_by_id", by_id)


def _record(hash_: str | None, clinvar: str | None = None, version: str = "v1"):
    return types.SimpleNamespace(
        annotation_version=version,
        annotation_set_hash=hash_,
        annotations=[{"clinvar": clinvar}] if clinvar is not None else [],
    )


def test_build_evidence_snapshot_freezes_the_identity_and_cogas_clinvar_alone() -> None:
    # The variant's ClinVar is each ALT's value in CoGA's release; the annotation's ClinVar
    # ("Pathogenic" here) is neither frozen nor compared.
    coga = [ClinvarCogaOut(alt="G", status="in_release", release=_RELEASE, classification="Likely_pathogenic", stars=1)]
    snap = _freeze(_record("123", "Pathogenic"), clinvar_coga=coga)
    assert snap["annotation_set_hash"] == "123"
    assert snap["annotation_version"] == "v1"
    assert snap["clinvar_coga"] == [value.model_dump(mode="json") for value in coga]
    assert snap["captured_at"].startswith("2026-06-25")
    assert not {"clinvar", "clinvar_from_vep_cache", "clinvar_review_status"} & set(snap)


def _full_snapshot(hash_: str, version: str = "v1") -> dict:
    """A stored snapshot of the shape the writer produces: every group present."""
    return _stored(_freeze(_record(hash_, version=version)))


def test_diff_unchanged_is_current() -> None:
    assert cds._diff(_full_snapshot("h1"), _now(_record("h1")))["status"] == "current"


def test_diff_changed_hash_is_drifted_with_from_to() -> None:
    snap = {"annotation_set_hash": "h1", "annotation_version": "v1", "clinvar_coga": []}
    cur = {"annotation_set_hash": "h2", "annotation_version": "v2", "clinvar_coga": []}
    diff = cds._diff(snap, cur)
    assert (diff["status"], diff["changed"]) == ("drifted", ["annotations"])
    assert diff["annotation_version_from"] == "v1" and diff["annotation_version_to"] == "v2"
    assert (diff["clinvar_coga_from"], diff["clinvar_coga_to"]) == ([], [])
    assert "clinvar_from" not in diff and "clinvar_to" not in diff


def test_the_annotations_clinvar_is_not_compared() -> None:
    # Under the same annotation set, a ClinVar the annotation names differently is no drift:
    # the variant's ClinVar is CoGA's release's (``clinvar_coga``), which did not move.
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE, clinvar="Uncertain_significance")))
    diff = cds._diff(frozen, _now(_annotated("h1", _OTHER, _MANE, clinvar="Pathogenic")))
    assert (diff["status"], diff["changed"]) == ("current", [])


def test_diff_missing_variant() -> None:
    snap = {"annotation_set_hash": "h1", "annotation_version": "v1", "clinvar_coga": []}
    diff = cds._diff(snap, None)
    assert diff["status"] == "variant_missing"
    assert (diff["clinvar_coga_from"], diff["clinvar_coga_to"]) == ([], None)


def test_diff_missing_hash_is_unknown_not_false_current() -> None:
    # A missing hash on either side means drift cannot be VERIFIED. It must not read as
    # a false "drifted" — but it must also not read as a false "current" (which would
    # silently clear the sign-out drift gate). Fail safe to "unknown", which the gate
    # counts like a drift (requiring acknowledgement).
    snap = {"annotation_set_hash": None, "annotation_version": "v1", "clinvar_coga": []}
    cur = {"annotation_set_hash": "h2", "annotation_version": "v1", "clinvar_coga": []}
    assert cds._diff(snap, cur)["status"] == "unknown"

    # The finding's case: a present current record whose hash field is empty/renamed.
    snap2 = {"annotation_set_hash": "h1", "annotation_version": "v1", "clinvar_coga": []}
    cur2 = {"annotation_set_hash": None, "annotation_version": "v1", "clinvar_coga": []}
    assert cds._diff(snap2, cur2)["status"] == "unknown"


def test_evaluate_classification_drift_reports_only_changed(monkeypatch) -> None:
    async def _context(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id=_ASSEMBLY_ID,
            scope=AnalysisScope(), sample_rows=[], relationship_rows=[], people=FamilyPeople(),
        )

    drifted_rows = [
        {
            "variant_id": "1-100-A-G",
            "acmg_class": "acmg_class_4",
            "acmg_evidence_snapshot": _full_snapshot("OLD"),
            "classified_by": "alice",
            "classified_at": _WHEN,
        },
        {
            "variant_id": "2-200-C-T",  # unchanged -> excluded from the drifted list
            "acmg_class": "acmg_class_3",
            "acmg_evidence_snapshot": _full_snapshot("SAME"),
            "classified_by": "bob",
            "classified_at": _WHEN,
        },
    ]

    class _Session:
        async def execute(self, *args, **kwargs):
            return MappingRows(drifted_rows)

    current_by_variant = {
        "1-100-A-G": _record("NEW", "Pathogenic", version="v2"),
        "2-200-C-T": _record("SAME", None, version="v1"),
    }

    async def _current(*, assembly_name, family_guid, variant_id, left_out_sources=()):
        return current_by_variant[variant_id]

    monkeypatch.setattr(cds, "build_family_metadata_context", _context)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _current)

    out = asyncio.run(
        cds.evaluate_classification_drift(_Session(), family_id="FAM1", user=None)
    )
    assert out["family_id"] == "FAM1"
    assert out["checked"] == 2
    assert out["drifted_count"] == 1
    item = out["drifted"][0]
    assert item["variant_id"] == "1-100-A-G" and item["status"] == "drifted"
    # Its annotation set moved; the annotation's ClinVar beside it is not compared.
    assert item["changed"] == ["annotations"] and "clinvar_from" not in item
    assert item["classified_by"] == "alice"

    # A family without a resolved assembly has no variant to compare a classification with:
    # each reads as missing, never as current (it gates the sign-out, which refuses such a
    # family anyway), and no variant is looked up.
    async def _no_assembly(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name=None, assembly_id=None, scope=AnalysisScope(),
            sample_rows=[], relationship_rows=[], people=FamilyPeople(),
        )

    async def _never(**_kwargs):
        raise AssertionError("no variant can be read without an assembly")

    monkeypatch.setattr(cds, "build_family_metadata_context", _no_assembly)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _never)
    out = asyncio.run(cds.evaluate_classification_drift(_Session(), family_id="FAM1", user=None))
    assert (out["checked"], out["drifted_count"]) == (2, 2)
    assert {entry["status"] for entry in out["drifted"]} == {"variant_missing"}



def test_the_drift_of_an_analysis_checks_the_classifications_it_reads(monkeypatch) -> None:
    """A review is one analysis's (analysis_reviews): the drift of the long-read analysis checks
    its own classification of a variant, and the shared one of a variant it has none of, never the
    short-read analysis's classification; the structural drift reads the same scope."""
    scope = AnalysisScope(
        analysis="long_read_wgs",
        held=frozenset({"long_read_wgs", "short_read_wgs"}),
        left_out={"small_variants": frozenset({"haplotypecaller"})},
    )
    seen: dict = {}

    async def _context(session, *, family_identifier, user, project_id=None, analysis=None):
        seen["analysis"] = analysis
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id=_ASSEMBLY_ID, scope=scope
        )

    def _review(variant_id: str, analysis: str, by: str) -> dict:
        return {
            "variant_id": variant_id,
            "analysis": analysis,
            "acmg_class": "acmg_class_4",
            "acmg_evidence_snapshot": {"annotation_set_hash": f"{analysis}-hash", "annotation_version": "v1", "clinvar_coga": []},
            "classified_by": by,
            "classified_at": _WHEN,
        }

    rows = [
        # Both analyses classified 1-100-A-G; the long-read classification is the one checked.
        _review("1-100-A-G", "short_read_wgs", "short"),
        _review("1-100-A-G", "long_read_wgs", "long"),
        # Only the short-read analysis classified 2-200-C-T: not the long-read analysis's.
        _review("2-200-C-T", "short_read_wgs", "short"),
        # A shared classification (made while the family held no analysis) of 3-300-G-A.
        _review("3-300-G-A", "", "shared"),
    ]

    class _Session:
        def __init__(self) -> None:
            self.params: list = []

        async def execute(self, statement, params=None):
            self.params.append(params)
            return MappingRows(rows)

    async def _current(*, assembly_name, family_guid, variant_id, left_out_sources=()):
        # The evidence now is read from the analysis's own callsets: the other analysis's left out.
        seen.setdefault("left_out_sources", set()).add(frozenset(left_out_sources))
        return _record("NOW")

    async def _structural(session, context, reviews):
        seen["structural_scope"] = context.scope
        return {"checked": 0, "drifted_count": 0, "drifted": []}

    monkeypatch.setattr(cds, "build_family_metadata_context", _context)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _current)
    monkeypatch.setattr(cds, "structural_classification_drift", _structural)
    session = _Session()
    out = asyncio.run(
        cds.evaluate_classification_drift(session, family_id="FAM1", user=None, analysis="long_read_wgs")
    )
    assert seen["analysis"] == "long_read_wgs" and seen["structural_scope"] is scope
    assert seen["left_out_sources"] == {frozenset({"haplotypecaller"})}
    assert out["checked"] == 2
    assert sorted((entry["variant_id"], entry["classified_by"]) for entry in out["drifted"]) == [
        ("1-100-A-G", "long"),
        ("3-300-G-A", "shared"),
    ]
    # The read asks for the analysis's own reviews and the shared ones only.
    assert session.params[0]["review_scope_analysis"] == "long_read_wgs"
    assert session.params[0]["review_scope_held"] == ["long_read_wgs", "short_read_wgs"]


# --- The frequencies and in-silico scores a classification rests on -------------

_CSQ_HEADER = (
    '##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl VEP.'
    " Format: Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL|MANE_SELECT"
    "|SIFT|PolyPhen|REVEL|CADD_PHRED|am_class|am_pathogenicity|SpliceAI_pred_DS_AG"
    "|SpliceAI_pred_DS_AL|SpliceAI_pred_DS_DG|SpliceAI_pred_DS_DL|gnomADe_AF|gnomADg_AF|gnomADg_AF_grpmax"
    '|gnomAD_AC|gnomAD_nhomalt|gnomAD_Hemi|TOPMed_AF|LoF">'
)


def _csq(
    *,
    transcript: str,
    consequence: str = "missense_variant",
    impact: str = "MODERATE",
    mane: bool = False,
    revel: str = "0.412",
    cadd: str = "24.3",
    gnomad_exomes: str = "1.2e-05",
    gnomad_genomes: str = "3.1e-05",
    popmax: str = "0.0002",
    lof: str = "",
    gene: str = "GENE1",
    gene_id: str = "ENSG00000000001",
) -> str:
    # One transcript's CSQ entry, as VEP writes it (an empty field is a missing value).
    return "|".join(
        [
            "G", consequence, impact, gene, gene_id, "Transcript", transcript,
            "YES" if mane else "", "NM_000001.1" if mane else "",
            "deleterious(0.01)", "probably_damaging(0.981)", revel, cadd,
            "likely_pathogenic", "0.871", "0.01", "0.02", "0.00", "0.00",
            gnomad_exomes, gnomad_genomes, popmax, "4", "0", "", "2e-05", lof,
        ]
    )


def _annotations(*entries: str) -> list[dict]:
    # Through the import's own parser, so the keys are the ones a stored annotation has.
    from backend.app.services.variant_annotation_parser import (
        AnnotationHeaderState,
        extract_small_variant_annotations,
        update_annotation_header_state,
    )

    state = AnnotationHeaderState()
    update_annotation_header_state(state, _CSQ_HEADER)
    return extract_small_variant_annotations({"CSQ": ",".join(entries)}, state)


def _annotated(hash_: str | None, *entries: str, clinvar: str | None = None):
    annotations = _annotations(*entries)
    if clinvar is not None:
        annotations = [{**annotation, "clinvar": clinvar} for annotation in annotations]
    return types.SimpleNamespace(annotation_version="v1", annotation_set_hash=hash_, annotations=annotations)


# A MANE Select missense transcript and a more severe transcript that is not: the primary
# transcript is the MANE Select one, whose values the ACMG dialog reads.
_MANE = _csq(transcript="ENST00000000001", mane=True)
_OTHER = _csq(
    transcript="ENST00000000002", consequence="stop_gained", impact="HIGH", revel="0.990", cadd="38.0"
)


def _stored(snapshot: dict) -> dict:
    """The snapshot as the JSONB column hands it back."""
    import json

    return json.loads(json.dumps(snapshot, allow_nan=False))


def test_the_snapshot_freezes_the_primary_transcripts_frequencies_and_in_silico_scores() -> None:
    from backend.app.services.small_variant_review_acmg import (
        EVIDENCE_FREQUENCY_FIELDS,
        EVIDENCE_IN_SILICO_FIELDS,
    )

    snap = _freeze(_annotated("123", _OTHER, _MANE))
    assert snap["transcript_id"] == "ENST00000000001"
    assert snap["frequencies"] == {
        # No gnomAD_AF in the file: the higher of the exome and genome frequencies.
        "gnomad_af": 3.1e-05,
        # The gnomAD datasets the header declares (gnomADe_AF, gnomADg_AF), which PM2 reads.
        "gnomad_annotated": ["exomes", "genomes"],
        "gnomad_exomes_af": 1.2e-05,
        "gnomad_genomes_af": 3.1e-05,
        "gnomad_popmax_af": 0.0002,
        "max_af": None,
        "gnomad_faf95_af": None,
        "topmed_af": 2e-05,
        "gnomad_ac": 4,
        "gnomad_hom_count": 0,
        "gnomad_hemi_count": None,
    }
    assert snap["in_silico"] == {
        "cadd_phred": 24.3,
        "revel": 0.412,
        "spliceai_max": 0.02,
        "sift": "deleterious(0.01)",
        "polyphen": "probably_damaging(0.981)",
        "alpha_missense_class": "likely_pathogenic",
        "alpha_missense_pathogenicity": 0.871,
    }
    # Every field is frozen, in the order the drift check names them, also without a value.
    assert tuple(snap["frequencies"]) == EVIDENCE_FREQUENCY_FIELDS
    assert tuple(snap["in_silico"]) == EVIDENCE_IN_SILICO_FIELDS
    # The identity and the ClinVar of CoGA's release are frozen too (none: the release holds
    # no ALT of it here).
    assert (snap["annotation_set_hash"], snap["annotation_version"], snap["clinvar_coga"]) == ("123", "v1", [])


def test_the_frozen_values_are_the_ones_the_acmg_dialog_is_given() -> None:
    # The dialog reads the variant as the API serves it: its primary transcript's fields
    # (_small_variant_out). The snapshot freezes exactly those.
    from backend.app.services.variant_record_builders import _small_variant_out
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    annotations = _annotations(_OTHER, _MANE)
    served = _small_variant_out(
        SmallVariantRecord(
            variant_key=1, variant_id="1-1000-A-G", chr="1", start=1000, end=1000, ref="A", alt="G",
            source="clair3", rsid=None, filters=["PASS"], gene_symbols=["GENE1"], annotations=annotations,
            calls=[SmallVariantCall(sample="S1", gt="0/1", gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None)],
        ),
        assembly_name=None,
        filter_annotation_hashes=None,
    )
    snap = _freeze(
        types.SimpleNamespace(annotation_version="v1", annotation_set_hash="1", annotations=annotations)
    )
    frequencies, in_silico = snap["frequencies"], snap["in_silico"]
    assert snap["transcript_id"] == served.transcript_id
    assert frequencies["gnomad_af"] == served.gnomad_af
    assert frequencies["gnomad_annotated"] == served.gnomad_annotated
    assert served.gnomad_af_unread == []
    assert frequencies["gnomad_hom_count"] == served.gnomad_hom_count
    for field in ("gnomad_exomes_af", "gnomad_genomes_af", "gnomad_popmax_af", "topmed_af"):
        assert frequencies[field] == served.population_frequencies.get(field), field
    assert frequencies["gnomad_ac"] == served.annotation_extra.get("gnomad_ac")
    assert frequencies["gnomad_hemi_count"] == served.annotation_extra.get("gnomad_hemi_count")
    assert in_silico == {
        "cadd_phred": served.cadd_phred,
        "revel": served.revel,
        "spliceai_max": served.spliceai_max,
        "sift": served.sift,
        "polyphen": served.polyphen,
        "alpha_missense_class": served.alpha_missense_class,
        "alpha_missense_pathogenicity": served.alpha_missense_pathogenicity,
    }


def test_a_variant_without_annotation_freezes_every_value_as_none() -> None:
    snap = _freeze(_record("123"))
    assert snap["transcript_id"] is None
    assert set(snap["consequence"].values()) == {None}
    assert set(snap["frequencies"].values()) == {None}
    assert set(snap["in_silico"].values()) == {None}
    # Without a consequence it is no missense variant: PP2 reads no missense Z for it.
    assert snap["gene_constraint"] is None


def test_a_callset_annotated_with_other_gnomad_datasets_reads_as_drift_naming_them() -> None:
    # A re-import from a callset annotated with gnomAD exomes alone: a variant without a gnomAD
    # frequency is no longer read as absent from gnomAD, so PM2 reads otherwise.
    from backend.app.services.variant_annotation_parser import (
        AnnotationHeaderState,
        extract_small_variant_annotations,
        update_annotation_header_state,
    )

    entry = _csq(transcript="ENST00000000001", mane=True, gnomad_exomes="", gnomad_genomes="", popmax="")
    frozen = _stored(_freeze(_annotated("h1", entry)))
    state = AnnotationHeaderState()
    update_annotation_header_state(state, _CSQ_HEADER.replace("|gnomADg_AF|", "|GENOMES_NOT_ANNOTATED|"))
    exomes_only = types.SimpleNamespace(
        annotation_version="v1",
        annotation_set_hash="h2",
        annotations=extract_small_variant_annotations({"CSQ": entry}, state),
    )
    diff = cds._diff(frozen, _now(exomes_only))
    assert diff["status"] == "drifted"
    assert diff["changed"] == ["gnomad_annotated", "annotations"]
    assert (diff["evidence_from"]["gnomad_annotated"], diff["evidence_to"]["gnomad_annotated"]) == (
        ["exomes", "genomes"],
        ["exomes"],
    )


def test_a_gnomad_field_with_several_values_is_frozen_with_them_and_reads_as_drift_once_it_has_one() -> None:
    # PM2 reads those fields: it is offered for review, not applied as absent from gnomAD. A
    # snapshot freezes them only where there are any.
    from backend.app.services.small_variant_review_acmg import EVIDENCE_GNOMAD_UNREAD_FIELD

    def annotated(hash_: str, gnomad_genomes: str):
        return _annotated(
            hash_, _csq(transcript="ENST00000000001", mane=True, gnomad_exomes="", gnomad_genomes=gnomad_genomes)
        )

    frozen = _stored(_freeze(annotated("h1", "0.2&0.00001")))
    assert frozen["frequencies"]["gnomad_af"] is None
    assert frozen["frequencies"][EVIDENCE_GNOMAD_UNREAD_FIELD] == ["gnomAD genomes 0.2&0.00001"]
    assert cds._diff(frozen, _now(annotated("h1", "0.2&0.00001")))["status"] == "current"

    now = _now(annotated("h2", "0.00001"))
    assert EVIDENCE_GNOMAD_UNREAD_FIELD not in now["frequencies"]
    assert cds._diff(frozen, now)["changed"] == [
        "gnomad_af",
        "gnomad_genomes_af",
        EVIDENCE_GNOMAD_UNREAD_FIELD,
        "annotations",
    ]


def test_a_value_jsonb_cannot_hold_is_frozen_as_none() -> None:
    # JSONB holds no NaN or infinity: such a value would make the save fail.
    record = types.SimpleNamespace(
        annotation_version="v1",
        annotation_set_hash="1",
        annotations=[{"revel": "nan", "cadd_phred": "inf", "gnomad_af": -0.0, "gnomad_hom_count": "inf"}],
    )
    snap = _freeze(record)
    assert (snap["in_silico"]["revel"], snap["in_silico"]["cadd_phred"]) == (None, None)
    assert snap["frequencies"]["gnomad_hom_count"] is None
    assert str(snap["frequencies"]["gnomad_af"]) == "0.0"
    _stored(snap)  # serialises without NaN or infinity


def test_a_changed_revel_reads_as_drift_naming_it() -> None:
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE)))
    rescored = _annotated("h2", _OTHER, _csq(transcript="ENST00000000001", mane=True, revel="0.951"))
    diff = cds._diff(frozen, _now(rescored))
    assert diff["status"] == "drifted"
    assert diff["changed"] == ["revel", "annotations"]
    assert (diff["evidence_from"]["revel"], diff["evidence_to"]["revel"]) == (0.412, 0.951)
    # The ClinVar of CoGA's release did not move, and is reported unchanged.
    assert diff["clinvar_coga_from"] == diff["clinvar_coga_to"] == []


def test_a_value_changed_under_the_same_annotation_set_hash_is_still_drift() -> None:
    # The hash is the cheap key, not the only one: a frozen value that moved is a drift
    # even where the hash did not (an annotation rewritten in place).
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE)))
    rewritten = _annotated("h1", _OTHER, _csq(transcript="ENST00000000001", mane=True, revel="0.951"))
    diff = cds._diff(frozen, _now(rewritten))
    assert diff["status"] == "drifted"
    assert diff["changed"] == ["revel"]


def test_a_changed_gnomad_frequency_reads_as_drift_naming_it() -> None:
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE)))
    common = _csq(transcript="ENST00000000001", mane=True, gnomad_genomes="0.012", popmax="0.031")
    diff = cds._diff(frozen, _now(_annotated("h2", _OTHER, common)))
    assert diff["status"] == "drifted"
    assert diff["changed"] == ["gnomad_af", "gnomad_genomes_af", "gnomad_popmax_af", "annotations"]
    assert (diff["evidence_from"]["gnomad_af"], diff["evidence_to"]["gnomad_af"]) == (3.1e-05, 0.012)


def test_a_score_that_appears_later_reads_as_drift() -> None:
    # Classified without REVEL (PP3 and BP4 not applicable), REVEL is there now.
    frozen = _stored(
        _freeze(_annotated("h1", _csq(transcript="ENST00000000001", mane=True, revel="")))
    )
    assert frozen["in_silico"]["revel"] is None
    diff = cds._diff(frozen, _now(_annotated("h2", _MANE)))
    assert diff["changed"] == ["revel", "annotations"]
    assert (diff["evidence_from"]["revel"], diff["evidence_to"]["revel"]) == (None, 0.412)


def test_unchanged_evidence_read_back_from_jsonb_is_current() -> None:
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE, clinvar="Pathogenic")))
    diff = cds._diff(frozen, _now(_annotated("h1", _OTHER, _MANE, clinvar="Pathogenic")))
    assert diff["status"] == "current" and diff["changed"] == []


def test_a_number_compares_by_value_whatever_its_encoding() -> None:
    # Postgres JSONB keeps a number's digits, not its Python type: 25.0 may come back as 25.
    assert cds._same(25, 25.0) and cds._same(0.0, -0.0) and cds._same(1e-05, 0.00001)
    assert not cds._same(0.412, 0.4120001)
    assert not cds._same(None, 0.0) and not cds._same(0, False)
    assert cds._same("deleterious(0.01)", "deleterious(0.01)") and cds._same(None, None)


def test_a_frozen_group_that_cannot_be_read_is_unknown_not_current() -> None:
    unreadable = {"annotation_version": "v1", "annotation_set_hash": "h1", "frequencies": "?", "clinvar_coga": []}
    now = _now(_annotated("h1", _OTHER, _MANE))
    assert cds._diff(unreadable, now)["status"] == "unknown"
    # What can be read still names what moved.
    unreadable["in_silico"] = {"revel": 0.2}
    diff = cds._diff(unreadable, now)
    assert (diff["status"], diff["changed"]) == ("drifted", ["revel"])


def test_a_missing_variant_keeps_its_frozen_values() -> None:
    frozen = _stored(_freeze(_annotated("h1", _MANE)))
    diff = cds._diff(frozen, None)
    assert diff["status"] == "variant_missing"
    assert diff["evidence_from"]["revel"] == 0.412 and diff["evidence_to"] is None


def test_evaluate_classification_drift_names_the_moved_value(monkeypatch) -> None:
    async def _context(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id=_ASSEMBLY_ID,
            scope=AnalysisScope(),
        )

    rows = [
        {
            "variant_id": "1-100-A-G",
            "acmg_class": "acmg_class_4",
            "acmg_evidence_snapshot": _stored(_freeze(_annotated("h1", _MANE))),
            "classified_by": "alice",
            "classified_at": _WHEN,
        },
        {
            # Its variant unchanged: not listed.
            "variant_id": "2-200-C-T",
            "acmg_class": "acmg_class_3",
            "acmg_evidence_snapshot": _stored(_freeze(_annotated("h9", _MANE))),
            "classified_by": "bob",
            "classified_at": _WHEN,
        },
    ]

    class _Session:
        async def execute(self, *args, **kwargs):
            return MappingRows(rows)

    current_by_variant = {
        "1-100-A-G": _annotated("h2", _csq(transcript="ENST00000000001", mane=True, revel="0.951")),
        "2-200-C-T": _annotated("h9", _MANE),
    }

    async def _current(*, assembly_name, family_guid, variant_id, left_out_sources=()):
        return current_by_variant[variant_id]

    async def _structural(session, context, reviews):
        return {"checked": 0, "drifted_count": 0, "drifted": []}

    monkeypatch.setattr(cds, "build_family_metadata_context", _context)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _current)
    monkeypatch.setattr(cds, "structural_classification_drift", _structural)

    out = asyncio.run(cds.evaluate_classification_drift(_Session(), family_id="FAM1", user=None))
    assert (out["checked"], out["drifted_count"]) == (2, 1)
    [item] = out["drifted"]
    assert (item["variant_id"], item["status"], item["changed"]) == ("1-100-A-G", "drifted", ["revel", "annotations"])
    assert (item["evidence_from"]["revel"], item["evidence_to"]["revel"]) == (0.412, 0.951)
    # The API serves the item as it is, what moved included.
    from backend.app.schemas.traceability import ClassificationDriftItem

    served = ClassificationDriftItem.model_validate(item)
    assert served.changed == ["revel", "annotations"] and served.evidence_to["revel"] == 0.951


# --- The consequence, impact and LoF call, and the gene's missense Z -------------------
# PVS1 reads the consequence and LOFTEE's call (HC: very strong), PP2 the consequence and the
# gene's gnomAD missense Z, and the consequence rules criteria out. They are frozen too, as
# the dialog reads them, and a change of any of them is drift that names it.

# A MANE Select stop-gained transcript LOFTEE calls high-confidence.
_LOF = _csq(transcript="ENST00000000001", mane=True, consequence="stop_gained", impact="HIGH", lof="HC")
_EARLIER = datetime(2026, 1, 5, tzinfo=timezone.utc)


def _served(annotations: list[dict], gene_symbols: list[str] | None = None):
    """The variant as the API serves it to the ACMG dialog (_small_variant_out)."""
    from backend.app.services.variant_record_builders import _small_variant_out
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    return _small_variant_out(
        SmallVariantRecord(
            variant_key=1, variant_id="1-1000-A-G", chr="1", start=1000, end=1000, ref="A", alt="G",
            source="clair3", rsid=None, filters=["PASS"],
            gene_symbols=["GENE1"] if gene_symbols is None else gene_symbols, annotations=annotations,
            calls=[SmallVariantCall(sample="S1", gt="0/1", gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None)],
        ),
        assembly_name=None,
        filter_annotation_hashes=None,
    )


def _profile(symbol: str, gene_id: str, missense_z: float, *, when: datetime) -> dict:
    """A gene profile row (gene_info) holding a gnomAD missense Z, as dbNSFP's gene file names it."""
    return {"hgnc_symbol": symbol, "gene_id": gene_id, "extra": {"mis_z": missense_z}, "source_status": {}, "updated_at": when}


class _GeneProfiles:
    """A session holding the gene profiles given (newest first, as the query reads them),
    recording each gene profile query; any other query reads ``other``."""

    def __init__(self, profiles: list[dict], other: list[dict] | None = None) -> None:
        self.profiles = profiles
        self.other = other or []
        self.gene_queries: list[dict] = []

    async def execute(self, statement, params=None):
        if "FROM gene_info" in str(statement):
            self.gene_queries.append(dict(params or {}))
            return MappingRows(self.profiles)
        return MappingRows(self.other)


def test_the_snapshot_freezes_the_primary_transcripts_consequence_and_the_genes_missense_z() -> None:
    from backend.app.services.small_variant_review_acmg import (
        EVIDENCE_CONSEQUENCE_FIELDS,
        EVIDENCE_GENE_CONSTRAINT_FIELDS,
    )

    # The MANE Select transcript's consequence, not the more severe other transcript's.
    snap = _freeze(_annotated("123", _OTHER, _MANE), gene_missense_z=3.52)
    assert snap["consequence"] == {
        "effect": "missense_variant",
        "hgvsc": None,
        "impact": "MODERATE",
        "lof": None,
        "lof_flags": None,
        "nmd": None,
    }
    assert snap["gene_constraint"] == {"gene_missense_z": 3.52, "gene_missense_z_source": "gene_profile"}
    # A stop gained is no missense variant: PP2 does not read its gene's missense Z, so none
    # is frozen, whatever the gene's profile holds.
    lof = _freeze(_annotated("123", _csq(transcript="ENST00000000002"), _LOF), gene_missense_z=3.52)
    assert lof["consequence"] == {
        "effect": "stop_gained",
        "hgvsc": None,
        "impact": "HIGH",
        "lof": "HC",
        "lof_flags": None,
        "nmd": None,
    }
    assert lof["gene_constraint"] is None
    # A missense variant's missense Z is frozen also without a value, and then without a source.
    assert _freeze(_annotated("123", _MANE))["gene_constraint"] == {
        "gene_missense_z": None,
        "gene_missense_z_source": None,
    }
    # Every field is frozen, in the order the drift check names them, also without a value.
    assert tuple(snap["consequence"]) == EVIDENCE_CONSEQUENCE_FIELDS
    assert tuple(snap["gene_constraint"]) == EVIDENCE_GENE_CONSTRAINT_FIELDS


def test_the_frozen_consequence_is_the_one_the_acmg_dialog_is_given() -> None:
    for parsed in (_annotations(_OTHER, _MANE), _annotations(_csq(transcript="ENST00000000002"), _LOF)):
        # Each transcript with an HGVS c. description of its own.
        transcripts = [{**annotation, "hgvsc": f"{annotation['transcript_id']}.1:c.76A>T"} for annotation in parsed]
        served = _served(transcripts)
        snap = _freeze(types.SimpleNamespace(annotation_version="v1", annotation_set_hash="1", annotations=transcripts))
        assert snap["consequence"] == {
            "effect": served.effect,
            "hgvsc": served.hgvsc,
            "impact": served.impact,
            "lof": served.lof,
            "lof_flags": served.lof_flags,
            "nmd": served.nmd,
        }
    assert (served.lof, served.hgvsc) == ("HC", "ENST00000000001.1:c.76A>T")


def test_the_missense_z_is_read_for_the_gene_the_variant_is_served_with() -> None:
    # The variant list looks a variant's constraint up by the gene it serves the variant
    # with: its primary transcript's gene id and symbol, else the variant's first gene.
    from backend.app.services.small_variant_review_acmg import evidence_gene

    cases = (
        (_annotations(_OTHER, _MANE), ["GENE1"]),
        ([{"gene": "GENE2", "impact": "MODERATE"}], ["GENE9"]),
        ([{"impact": "MODERATE"}], ["GENE3", "GENE4"]),
        ([{"impact": "MODERATE"}], []),
    )
    for transcripts, symbols in cases:
        served = _served(transcripts, gene_symbols=symbols)
        record = types.SimpleNamespace(gene_symbols=symbols, annotations=transcripts)
        assert evidence_gene(record) == (served.gene, served.gene_id), symbols


def test_the_frozen_missense_z_is_the_one_the_variant_list_serves() -> None:
    # The PP2 suggestion reads the missense Z the variant list hydrates the variant with
    # (_fetch_gene_constraint_metric_map): the newest profile of its gene. The snapshot reads
    # it through the same lookup, asking for the same gene.
    from backend.app.services.small_variant_review_acmg import evidence_gene_missense_z

    annotations = _annotations(_OTHER, _MANE)
    session = _GeneProfiles(
        [
            _profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN),
            _profile("GENE1", "ENSG00000000001", 1.07, when=_EARLIER),
            _profile("GENE2", "ENSG00000000002", 0.4, when=_WHEN),
        ]
    )
    served = _served(annotations)
    served_z = asyncio.run(clickhouse_family_annotations._fetch_gene_constraint_metric_map(session, [served], assembly_id=_ASSEMBLY_ID))[
        served.id
    ]["gene_missense_z"]
    record = types.SimpleNamespace(gene_symbols=["GENE1"], annotations=annotations)
    assert asyncio.run(evidence_gene_missense_z(session, {"v": record}, assembly_id=_ASSEMBLY_ID)) == {"v": served_z}
    assert served_z == 3.52
    assert session.gene_queries[0] == session.gene_queries[1]
    # A gene without a profile has none.
    assert asyncio.run(evidence_gene_missense_z(_GeneProfiles([]), {"v": record}, assembly_id=_ASSEMBLY_ID)) == {
        "v": None
    }


def test_the_missense_z_is_read_in_the_familys_assembly_with_its_symbol_in_any_case() -> None:
    # The lookup reads the gene profiles of the family's assembly, and matches a symbol in any
    # case, as its read does: a gene written otherwise than its profile still has its
    # constraint.
    from backend.app.services.gene_constraint_metrics import fetch_gene_constraint_metrics

    session = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN)])
    found = asyncio.run(fetch_gene_constraint_metrics(session, [("v", "Gene1", None)], assembly_id=_ASSEMBLY_ID))
    assert found == {"v": {"gene_pli": None, "gene_missense_z": 3.52}}
    assert session.gene_queries == [{"assembly_id": _ASSEMBLY_ID, "gene_symbols": ["GENE1"]}]
    # Without the family's assembly no profile is read: none can be told to be its own.
    unread = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN)])
    assert asyncio.run(fetch_gene_constraint_metrics(unread, [("v", "GENE1", None)], assembly_id=None)) == {}
    assert unread.gene_queries == []


def test_a_save_freezes_the_missense_z_its_genes_profile_holds() -> None:
    from backend.app.services.small_variant_review_acmg import freeze_evidence_snapshot

    def _frozen(session, record) -> dict:
        return asyncio.run(freeze_evidence_snapshot(session, record, _WHEN, assembly_id=_ASSEMBLY_ID, assembly_name=None))

    session = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN)])
    snap = _frozen(session, _annotated("h1", _MANE))
    assert snap["gene_constraint"] == {"gene_missense_z": 3.52, "gene_missense_z_source": "gene_profile"}
    assert snap["consequence"]["effect"] == "missense_variant" and snap["captured_at"].startswith("2026-06-25")
    # Read in the family's assembly.
    assert session.gene_queries[0]["assembly_id"] == _ASSEMBLY_ID
    # A missense variant whose gene has no profile, and whose VCF holds no MISSENSE_Z, freezes none.
    assert _frozen(_GeneProfiles([]), _annotated("h1", _MANE))["gene_constraint"] == {
        "gene_missense_z": None,
        "gene_missense_z_source": None,
    }
    # A stop gained, and a variant without annotation, are no missense variants: their gene's
    # profile is not asked for, and no missense Z is frozen.
    nothing = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN)])
    for record in (_annotated("h1", _LOF), _record("h1")):
        assert _frozen(nothing, record)["gene_constraint"] is None
    assert nothing.gene_queries == []


def test_a_missense_z_jsonb_cannot_hold_is_frozen_as_none() -> None:
    for value in (float("nan"), float("inf")):
        snap = _freeze(_annotated("h1", _MANE), gene_missense_z=value)
        assert snap["gene_constraint"] == {"gene_missense_z": None, "gene_missense_z_source": None}
        _stored(snap)


def test_a_changed_consequence_and_impact_read_as_drift_naming_them() -> None:
    # A new VEP release calls the MANE transcript's change a stop gained.
    frozen = _stored(_freeze(_annotated("h1", _OTHER, _MANE)))
    recalled = _csq(transcript="ENST00000000001", mane=True, consequence="stop_gained", impact="HIGH")
    diff = cds._diff(frozen, _now(_annotated("h2", _OTHER, recalled)))
    assert (diff["status"], diff["changed"]) == ("drifted", ["effect", "impact", "annotations"])
    assert (diff["evidence_from"]["effect"], diff["evidence_to"]["effect"]) == ("missense_variant", "stop_gained")
    assert (diff["evidence_from"]["impact"], diff["evidence_to"]["impact"]) == ("MODERATE", "HIGH")
    # A consequence term added beside the frozen one is a change as well.
    spliced = _csq(transcript="ENST00000000001", mane=True, consequence="missense_variant&splice_region_variant")
    assert cds._diff(frozen, _now(_annotated("h2", _OTHER, spliced)))["changed"] == ["effect", "annotations"]


def test_a_changed_hgvs_c_description_reads_as_drift_naming_it() -> None:
    # BP7 reads an intronic variant's distance to the splice site from its HGVS c. description:
    # a re-annotation that places the variant elsewhere changes what the classification read.
    def intronic(hash_: str, hgvsc: str | None):
        entry = _csq(transcript="ENST00000000001", mane=True, consequence="intron_variant", impact="MODIFIER")
        record = _annotated(hash_, entry)
        record.annotations = [{**annotation, "hgvsc": hgvsc} for annotation in record.annotations]
        return record

    deep, near = "ENST00000000001.1:c.100+30A>G", "ENST00000000001.1:c.100+5A>G"
    frozen = _stored(_freeze(intronic("h1", deep)))
    assert frozen["consequence"]["hgvsc"] == deep
    diff = cds._diff(frozen, _now(intronic("h2", near)))
    assert diff["changed"] == ["hgvsc", "annotations"]
    assert (diff["evidence_from"]["hgvsc"], diff["evidence_to"]["hgvsc"]) == (deep, near)
    # A description that appears later is a change as well; the same one is none.
    undescribed = _stored(_freeze(intronic("h1", None)))
    assert cds._diff(undescribed, _now(intronic("h2", deep)))["changed"] == ["hgvsc", "annotations"]
    assert cds._diff(frozen, _now(intronic("h1", deep)))["status"] == "current"


def test_a_lof_call_that_appears_later_reads_as_drift() -> None:
    # Classified while LOFTEE made no call (PVS1 strong at most); it calls it HC now.
    no_call = _csq(transcript="ENST00000000001", mane=True, consequence="stop_gained", impact="HIGH")
    frozen = _stored(_freeze(_annotated("h1", no_call)))
    assert frozen["consequence"]["lof"] is None
    diff = cds._diff(frozen, _now(_annotated("h2", _LOF)))
    assert diff["changed"] == ["lof", "annotations"]
    assert (diff["evidence_from"]["lof"], diff["evidence_to"]["lof"]) == (None, "HC")


def test_a_changed_gene_missense_z_reads_as_drift_under_the_same_annotation_set() -> None:
    # The gene profiles are refreshed and the variant's annotation is not: the annotation-set
    # hash stays, while the value the PP2 suggestion reads moved.
    frozen = _stored(_freeze(_annotated("h1", _MANE), gene_missense_z=2.95))
    diff = cds._diff(frozen, _now(_annotated("h1", _MANE), gene_missense_z=3.52))
    assert (diff["status"], diff["changed"]) == ("drifted", ["gene_missense_z"])
    assert (diff["evidence_from"]["gene_missense_z"], diff["evidence_to"]["gene_missense_z"]) == (2.95, 3.52)
    # One that appears later, or is gone, is a change too, and so is its source; the
    # same value is not.
    appeared = cds._diff(_stored(_freeze(_annotated("h1", _MANE))), _now(_annotated("h1", _MANE), gene_missense_z=3.52))
    assert appeared["changed"] == ["gene_missense_z", "gene_missense_z_source"]
    assert cds._diff(frozen, _now(_annotated("h1", _MANE)))["changed"] == ["gene_missense_z", "gene_missense_z_source"]
    assert cds._diff(frozen, _now(_annotated("h1", _MANE), gene_missense_z=2.95))["status"] == "current"


def test_a_gene_profile_refresh_is_drift_for_a_missense_variant_and_not_for_a_stop_gained_one() -> None:
    # The owner's rule (2026-10-20): the gene's missense Z is frozen and compared only for a
    # missense variant, the variant PP2 reads it for. Both genes' profiles move from 2.95 to
    # 3.52 and neither variant's annotation changes.
    missense = _stored(_freeze(_annotated("h1", _MANE), gene_missense_z=2.95))
    moved = cds._diff(missense, _now(_annotated("h1", _MANE), gene_missense_z=3.52))
    assert (moved["status"], moved["changed"]) == ("drifted", ["gene_missense_z"])
    stop_gained = _stored(_freeze(_annotated("h1", _LOF), gene_missense_z=2.95))
    assert stop_gained["gene_constraint"] is None
    unmoved = cds._diff(stop_gained, _now(_annotated("h1", _LOF), gene_missense_z=3.52))
    assert (unmoved["status"], unmoved["changed"]) == ("current", [])
    assert "gene_missense_z" not in unmoved["evidence_from"] and "gene_missense_z" not in unmoved["evidence_to"]


def test_a_variant_no_longer_missense_names_its_consequence_and_its_missense_z_as_gone() -> None:
    # Classified as a missense variant; a new release calls its change a stop gained. The
    # current values are read as a classification saved now would freeze them: no missense Z.
    frozen = _stored(_freeze(_annotated("h1", _MANE), gene_missense_z=2.95))
    recalled = _csq(transcript="ENST00000000001", mane=True, consequence="stop_gained", impact="HIGH")
    diff = cds._diff(frozen, _now(_annotated("h2", recalled), gene_missense_z=2.95))
    assert diff["changed"] == ["effect", "impact", "gene_missense_z", "gene_missense_z_source", "annotations"]
    assert (diff["evidence_from"]["gene_missense_z"], diff["evidence_to"].get("gene_missense_z")) == (2.95, None)
    assert diff["evidence_from"]["gene_missense_z_source"] == "gene_profile"
    assert "gene_missense_z_source" not in diff["evidence_to"]
    # The other way round, the missense Z it did not freeze is not compared.
    earlier = _stored(_freeze(_annotated("h1", recalled)))
    became = cds._diff(earlier, _now(_annotated("h2", _MANE), gene_missense_z=3.52))
    assert became["changed"] == ["effect", "impact", "annotations"]


def test_only_a_missense_consequence_reads_the_gene_missense_z() -> None:
    # As the ACMG dialog tells a missense variant for PP2: its consequence includes
    # missense_variant, in any case and beside other terms.
    from backend.app.services.small_variant_review_acmg import reads_gene_missense_z

    def _with(effect: str | None):
        return types.SimpleNamespace(annotations=[{"effect": effect}] if effect is not None else [])

    for effect in ("missense_variant", "missense_variant&splice_region_variant", "MISSENSE_VARIANT"):
        assert reads_gene_missense_z(_with(effect)), effect
    for effect in ("stop_gained", "synonymous_variant", "inframe_deletion", "splice_region_variant", None):
        assert not reads_gene_missense_z(_with(effect)), effect


def test_the_drift_names_what_moved_in_the_order_a_reviewer_reads_it() -> None:
    frozen = _stored(_freeze(_annotated("h1", _MANE), gene_missense_z=2.95))
    # Values chosen to move every frozen field at once (LOFTEE calls no missense variant),
    # the variant still a missense one so that its missense Z is read.
    everything = _csq(
        transcript="ENST00000000002", mane=True, consequence="missense_variant&splice_region_variant",
        impact="HIGH", lof="HC", revel="0.951", gnomad_genomes="0.012",
    )
    diff = cds._diff(frozen, _now(_annotated("h2", everything), gene_missense_z=3.52))
    assert diff["changed"] == [
        "transcript_id", "effect", "impact", "lof", "gnomad_af", "gnomad_genomes_af", "revel",
        "gene_missense_z", "annotations",
    ]
    assert diff["evidence_to"]["gene_missense_z"] == 3.52


def test_a_consequence_or_constraint_group_that_cannot_be_read_is_unknown() -> None:
    now = _now(_annotated("h1", _MANE))
    for group in ("consequence", "gene_constraint"):
        unreadable = {**_stored(_freeze(_annotated("h1", _MANE))), group: "?"}
        assert cds._diff(unreadable, now)["status"] == "unknown", group


def test_evaluate_classification_drift_reads_the_genes_missense_z_in_one_query(monkeypatch) -> None:
    async def _context(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id=_ASSEMBLY_ID,
            scope=AnalysisScope(),
        )

    other_gene = _csq(transcript="ENST00000000009", mane=True, gene="GENE2", gene_id="ENSG00000000002")
    stop_gained = _csq(
        transcript="ENST00000000010", mane=True, consequence="stop_gained", impact="HIGH", lof="HC",
        gene="GENE3", gene_id="ENSG00000000003",
    )
    reviews = [
        {
            "variant_id": "1-100-A-G",
            "acmg_class": "acmg_class_4",
            "acmg_evidence_snapshot": _stored(_freeze(_annotated("h1", _MANE), gene_missense_z=2.95)),
            "classified_by": "alice",
            "classified_at": _WHEN,
        },
        {
            # Its gene has no profile, then and now: not listed.
            "variant_id": "2-200-C-T",
            "acmg_class": "acmg_class_3",
            "acmg_evidence_snapshot": _stored(_freeze(_annotated("h2", other_gene))),
            "classified_by": "bob",
            "classified_at": _WHEN,
        },
        {
            # A stop gained, whose gene's profile moved too: no missense Z was frozen and its
            # gene is not looked up, so it is not listed.
            "variant_id": "3-300-G-A",
            "acmg_class": "acmg_class_5",
            "acmg_evidence_snapshot": _stored(_freeze(_annotated("h3", stop_gained), gene_missense_z=2.95)),
            "classified_by": "carol",
            "classified_at": _WHEN,
        },
    ]
    current_by_variant = {
        "1-100-A-G": _annotated("h1", _MANE),
        "2-200-C-T": _annotated("h2", other_gene),
        "3-300-G-A": _annotated("h3", stop_gained),
    }

    async def _current(*, assembly_name, family_guid, variant_id, left_out_sources=()):
        return current_by_variant[variant_id]

    async def _structural(session, context, reviews):
        return {"checked": 0, "drifted_count": 0, "drifted": []}

    monkeypatch.setattr(cds, "build_family_metadata_context", _context)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _current)
    monkeypatch.setattr(cds, "structural_classification_drift", _structural)

    # The gene profiles were refreshed since: GENE1's and GENE3's missense Z are 3.52 now.
    session = _GeneProfiles(
        [
            _profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN),
            _profile("GENE3", "ENSG00000000003", 3.52, when=_WHEN),
        ],
        other=reviews,
    )
    out = asyncio.run(cds.evaluate_classification_drift(session, family_id="FAM1", user=None))
    assert (out["checked"], out["drifted_count"]) == (3, 1)
    [item] = out["drifted"]
    assert (item["variant_id"], item["status"], item["changed"]) == ("1-100-A-G", "drifted", ["gene_missense_z"])
    assert (item["evidence_from"]["gene_missense_z"], item["evidence_to"]["gene_missense_z"]) == (2.95, 3.52)
    # One query, for the missense variants' genes only, in the family's assembly.
    assert session.gene_queries == [
        {
            "assembly_id": _ASSEMBLY_ID,
            "gene_symbols": ["GENE1", "GENE2"],
            "gene_ids": ["ENSG00000000001", "ENSG00000000002"],
        }
    ]
    from backend.app.schemas.traceability import ClassificationDriftItem

    assert ClassificationDriftItem.model_validate(item).evidence_to["gene_missense_z"] == 3.52


def test_a_snapshot_that_is_not_a_json_object_reads_as_unknown_not_skipped(monkeypatch) -> None:
    # The writer always stores an object. One that is not froze nothing that can be read: it is
    # compared as a snapshot that froze nothing, so it reads as unknown, or as variant_missing
    # once its variant is gone, as an unreadable SV/CNV snapshot does, and the sign-out gate
    # asks for it to be acknowledged. Skipped, it would clear the drift gate unexamined
    #.
    async def _context(session, *, family_identifier, user, project_id=None, analysis=None):
        return types.SimpleNamespace(
            family_uuid="u1", family_id="FAM1", assembly_name="GRCh38", assembly_id=_ASSEMBLY_ID,
            scope=AnalysisScope(),
        )

    def _review(variant_id: str, snapshot) -> dict:
        return {
            "variant_id": variant_id,
            "acmg_class": "acmg_class_4",
            "acmg_evidence_snapshot": snapshot,
            "classified_by": "alice",
            "classified_at": _WHEN,
        }

    reviews = [_review("1-100-A-G", ["h1"]), _review("2-200-C-T", "h2"), _review("3-300-G-A", 7)]
    current_by_variant = {"1-100-A-G": _annotated("h1", _MANE), "2-200-C-T": None, "3-300-G-A": _record("h3")}

    async def _current(*, assembly_name, family_guid, variant_id, left_out_sources=()):
        return current_by_variant[variant_id]

    async def _structural(session, context, reviews):
        return {"checked": 0, "drifted_count": 0, "drifted": []}

    monkeypatch.setattr(cds, "build_family_metadata_context", _context)
    monkeypatch.setattr(cds, "get_small_variant_family_record", _current)
    monkeypatch.setattr(cds, "structural_classification_drift", _structural)

    session = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 3.52, when=_WHEN)], other=reviews)
    out = asyncio.run(cds.evaluate_classification_drift(session, family_id="FAM1", user=None))
    assert (out["checked"], out["drifted_count"]) == (3, 3)
    assert [(item["variant_id"], item["status"]) for item in out["drifted"]] == [
        ("1-100-A-G", "unknown"),
        ("2-200-C-T", "variant_missing"),
        ("3-300-G-A", "unknown"),
    ]
    # Nothing frozen is named, and the variant as it is now is.
    first = out["drifted"][0]
    assert (first["evidence_from"], first["annotation_version_from"], first["changed"]) == (None, None, [])
    assert first["evidence_to"]["gene_missense_z"] == 3.52
    from backend.app.schemas.traceability import ClassificationDriftItem

    assert [ClassificationDriftItem.model_validate(item).status for item in out["drifted"]] == [
        "unknown",
        "variant_missing",
        "unknown",
    ]


# --- The missense Z PP2 reads, and where it comes from ---------------------------------
# The owner's decision of 2026-10-28: PP2 reads the gnomAD missense Z of the gene's profile, else
# the VCF's own MISSENSE_Z (which the import stores in the annotation under gene_missense_z, and
# the variant list serves in annotation_extra), and the snapshot freezes the value it read with
# where it came from.

# The CSQ of the entries above with a gene-level MISSENSE_Z, as a VEP plugin can add it.
_CSQ_HEADER_WITH_MISSENSE_Z = _CSQ_HEADER.replace('|LoF">', '|LoF|MISSENSE_Z">')


def _vcf_z(hash_: str, *entries: tuple[str, str]):
    """A variant whose CSQ entries, each given with its MISSENSE_Z, go through the import's parser."""
    from backend.app.services.variant_annotation_parser import (
        AnnotationHeaderState,
        extract_small_variant_annotations,
        update_annotation_header_state,
    )

    state = AnnotationHeaderState()
    update_annotation_header_state(state, _CSQ_HEADER_WITH_MISSENSE_Z)
    csq = ",".join(f"{entry}|{missense_z}" for entry, missense_z in entries)
    annotations = extract_small_variant_annotations({"CSQ": csq}, state)
    return types.SimpleNamespace(annotation_version="v1", annotation_set_hash=hash_, annotations=annotations)


def test_the_snapshot_freezes_the_missense_z_pp2_reads_with_where_it_came_from() -> None:
    # The gene profile's value first, whatever the VCF holds.
    both = _freeze(_vcf_z("h1", (_MANE, "1.5")), gene_missense_z=3.52)
    assert both["gene_constraint"] == {"gene_missense_z": 3.52, "gene_missense_z_source": "gene_profile"}
    # The VCF's own MISSENSE_Z when the gene profile holds none, or none JSONB can hold.
    for profile in (None, float("nan"), float("inf")):
        vcf = _freeze(_vcf_z("h1", (_MANE, "4.2")), gene_missense_z=profile)
        assert vcf["gene_constraint"] == {"gene_missense_z": 4.2, "gene_missense_z_source": "vcf"}, profile
        _stored(vcf)
    # Neither holds one: no value, and no source.
    assert _freeze(_vcf_z("h1", (_MANE, "")))["gene_constraint"] == {
        "gene_missense_z": None,
        "gene_missense_z_source": None,
    }
    # A stop gained freezes neither: PP2 reads no missense Z for it, from either.
    assert _freeze(_vcf_z("h1", (_LOF, "4.2")), gene_missense_z=3.52)["gene_constraint"] is None


def test_the_frozen_vcf_missense_z_is_the_one_the_acmg_dialog_reads() -> None:
    # The dialog reads the VCF's MISSENSE_Z where the variant list serves it: annotation_extra's
    # gene_missense_z, of the primary transcript (pp2MissenseZ in lib/acmg/evaluate.ts). The
    # variant list serves gene_missense_z itself from the gene profile alone.
    record = _vcf_z("1", (_OTHER, "9.9"), (_MANE, "4.2"))
    served = _served(record.annotations)
    assert served.gene_missense_z is None
    frozen = _freeze(record)["gene_constraint"]
    assert frozen == {"gene_missense_z": served.annotation_extra["gene_missense_z"], "gene_missense_z_source": "vcf"}
    assert frozen["gene_missense_z"] == 4.2
    # As the variant list serves it: the annotation's extra first, and a number only, as the
    # dialog reads one; anything else is no missense Z.
    cases = (
        ({"gene_missense_z": 1.0, "extra": {"gene_missense_z": 4.2}}, 4.2),
        ({"gene_missense_z": 4}, 4),
        ({"gene_missense_z": "4.2"}, None),
        ({"gene_missense_z": True}, None),
        ({"extra": {"gene_missense_z": None}, "gene_missense_z": 4.2}, None),
    )
    for fields, expected in cases:
        annotations = [{"effect": "missense_variant", "impact": "MODERATE", **fields}]
        extra = _served([{**annotations[0], "extra": dict(fields.get("extra") or {})}]).annotation_extra
        snap = _freeze(types.SimpleNamespace(annotation_version="v1", annotation_set_hash="1", annotations=annotations))
        assert snap["gene_constraint"]["gene_missense_z"] == expected, fields
        assert snap["gene_constraint"]["gene_missense_z_source"] == ("vcf" if expected is not None else None), fields
        served_value = extra.get("gene_missense_z")
        dialog_reads = served_value if type(served_value) in (int, float) else None
        assert dialog_reads == expected, fields


def test_a_save_freezes_the_vcf_missense_z_when_the_genes_profile_holds_none() -> None:
    from backend.app.services.small_variant_review_acmg import freeze_evidence_snapshot

    def _frozen(session, record) -> dict:
        return asyncio.run(freeze_evidence_snapshot(session, record, _WHEN, assembly_id=_ASSEMBLY_ID, assembly_name=None))

    record = _vcf_z("h1", (_MANE, "4.2"))
    assert _frozen(_GeneProfiles([]), record)["gene_constraint"] == {
        "gene_missense_z": 4.2,
        "gene_missense_z_source": "vcf",
    }
    # A profile with a missense Z is read first.
    profiles = _GeneProfiles([_profile("GENE1", "ENSG00000000001", 2.95, when=_WHEN)])
    assert _frozen(profiles, record)["gene_constraint"] == {
        "gene_missense_z": 2.95,
        "gene_missense_z_source": "gene_profile",
    }


def test_a_missense_z_read_from_another_source_reads_as_drift_naming_it() -> None:
    # Frozen from the gene profile; the profile holds none now and the VCF holds the same value:
    # PP2 reads the same number from elsewhere.
    frozen = _stored(_freeze(_vcf_z("h1", (_MANE, "3.52")), gene_missense_z=3.52))
    diff = cds._diff(frozen, _now(_vcf_z("h1", (_MANE, "3.52"))))
    assert (diff["status"], diff["changed"]) == ("drifted", ["gene_missense_z_source"])
    assert (diff["evidence_from"]["gene_missense_z_source"], diff["evidence_to"]["gene_missense_z_source"]) == (
        "gene_profile",
        "vcf",
    )
    # Frozen from the VCF; the gene profile holds one now: the value and its source moved.
    from_vcf = _stored(_freeze(_vcf_z("h1", (_MANE, "4.2"))))
    moved = cds._diff(from_vcf, _now(_vcf_z("h1", (_MANE, "4.2")), gene_missense_z=2.95))
    assert moved["changed"] == ["gene_missense_z", "gene_missense_z_source"]
    assert (moved["evidence_from"]["gene_missense_z"], moved["evidence_to"]["gene_missense_z"]) == (4.2, 2.95)
    # A re-annotation that moves the VCF's value: the value, and the annotation set.
    reannotated = cds._diff(from_vcf, _now(_vcf_z("h2", (_MANE, "2.1"))))
    assert reannotated["changed"] == ["gene_missense_z", "annotations"]
    # Unchanged, read back from JSONB: current.
    assert cds._diff(from_vcf, _now(_vcf_z("h1", (_MANE, "4.2"))))["status"] == "current"


def test_a_multi_allelic_records_snapshot_names_the_alt_its_values_are_of() -> None:
    # The transcript alone does not say which allele's annotation a classification of a
    # record with two ALTs read: the ALT is frozen with the consequence, for such a record only.
    from backend.app.services.small_variant_review_acmg import EVIDENCE_CONSEQUENCE_FIELDS

    multi = _annotated("h1", _OTHER, _MANE)
    multi.annotations = [{**annotation, "alt_allele": "G"} for annotation in multi.annotations]
    multi.alt = "G,T"
    snap = _freeze(multi)
    assert snap["consequence"]["alt_allele"] == "G"
    assert tuple(_freeze(_annotated("h1", _OTHER, _MANE))["consequence"]) == EVIDENCE_CONSEQUENCE_FIELDS
    # Another allele's annotation reads as drift naming it, before the consequence.
    moved = _annotated("h2", _OTHER, _MANE)
    moved.annotations = [{**annotation, "alt_allele": "T"} for annotation in moved.annotations]
    moved.alt = "G,T"
    diff = cds._diff(_stored(snap), _now(moved))
    assert diff["changed"][0] == "alt_allele"


def test_the_snapshot_freezes_what_the_new_criteria_read() -> None:
    # PVS1 reads LOFTEE's flags and the NMD prediction, BA1 / BS1 gnomAD's FAF95, PP5 / BP6 name
    # ClinVar's review status (CoGA's release's: the annotation's is not frozen); a chrM
    # variant's mtDNA criteria its homoplasmic and heteroplasmic frequencies, frozen for a chrM
    # variant only.
    annotation = {
        "gene": "GENE1",
        "transcript_id": "ENST1",
        "effect": "stop_gained",
        "lof": "HC",
        "lof_flags": "SINGLE_EXON",
        "nmd": "NMD_escaping_variant",
        "clinvar": "Pathogenic",
        "clinvar_review_status": "reviewed by expert panel",
        "population_frequencies": {"gnomad_faf95_af": 0.0004, "gnomad_mt_af_hom": 0.001, "gnomad_mt_af_het": 0.0002},
        "helix_af": "0.0005",
    }
    nuclear = types.SimpleNamespace(
        annotation_version="v1", annotation_set_hash="1", annotations=[annotation], chr="1", alt="T"
    )
    coga = ClinvarCogaOut(
        alt="T", status="in_release", release=_RELEASE, classification="Pathogenic",
        review_status="criteria provided, single submitter", stars=1,
    )
    snap = _freeze(nuclear, clinvar_coga=[coga])
    assert (snap["consequence"]["lof_flags"], snap["consequence"]["nmd"]) == ("SINGLE_EXON", "NMD_escaping_variant")
    assert snap["frequencies"]["gnomad_faf95_af"] == 0.0004
    assert [(value["review_status"], value["stars"]) for value in snap["clinvar_coga"]] == [
        ("criteria provided, single submitter", 1)
    ]
    assert "clinvar_review_status" not in snap
    assert "gnomad_mt_af_hom" not in snap["frequencies"]
    mito = types.SimpleNamespace(
        annotation_version="v1", annotation_set_hash="1", annotations=[annotation], chr="MT", alt="G"
    )
    frozen = _freeze(mito)["frequencies"]
    assert (frozen["gnomad_mt_af_hom"], frozen["gnomad_mt_af_het"], frozen["helix_af_hom"], frozen["helix_af_het"]) == (
        0.001,
        0.0002,
        0.0005,
        None,
    )


def test_a_snapshot_lacking_a_group_or_the_transcript_is_unknown_not_current() -> None:
    now = _now(_annotated("h1", _MANE))
    full = _stored(_freeze(_annotated("h1", _MANE)))
    assert cds._diff(full, now)["status"] == "current"
    for key in ("transcript_id", "consequence", "frequencies", "in_silico", "gene_constraint"):
        lacking = {name: value for name, value in full.items() if name != key}
        assert cds._diff(lacking, now)["status"] == "unknown", key


def test_a_group_the_writer_wrote_as_null_still_compares_as_current() -> None:
    now = _now(_annotated("h1", _MANE))
    full = _stored(_freeze(_annotated("h1", _MANE)))
    assert cds._diff({**full, "gene_constraint": None}, now)["status"] == "current"
