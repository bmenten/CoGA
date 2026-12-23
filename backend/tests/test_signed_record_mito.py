"""The signed record's mitochondrial section (``signed_record_mito.mitochondrial_results``).

It freezes what the mtDNA page shows, from the same code: each sample the analysis read with its
tissue, haplogroup, depth and contamination, the verdict and the limits it was given by; the level
of each reported chrM variant in every sample, and no other variant's; and chrM's structural
variants. A family without mtDNA data holds the section without a sample. The section is bound
into the content hash and compared whole by the sign-out check. All samples are synthetic.
"""

from __future__ import annotations

import asyncio
import copy
from collections.abc import Sequence
from typing import Any

import pytest

from backend.app.services import mitochondrial_analysis, signed_record_mito
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests._mtdna_fakes import parent_link, stub_mtdna_calls
from backend.tests._signed_record_fixture import complete_body, json_of
from backend.tests._signout_check_fakes import check_against

_LIMITS = {
    "mtdna.contamination": {
        "warn_value": 0.01,
        "error_value": 0.03,
        "warn_profile_key": "long_read_wgs",
        "error_profile_key": "default",
    },
    "wgs.mean_depth": {"warn_value": 30.0, "error_value": None, "warn_profile_key": "default", "error_profile_key": None},
}


def _sample(sample_id: str, role: str, *, tissue: str | None = None, **mtdna: Any) -> dict[str, Any]:
    return {
        "sample_uuid": f"uuid-{sample_id}",
        "sample_id": sample_id,
        "role": role,
        "clinical_status": "affected" if role == "proband" else "unknown",
        "sex": "female",
        "tissue": tissue,
        "sample_metadata": {"package_sample_metadata": {"mtdna": mtdna}},
    }


def _context() -> FamilyMetadataContext:
    # The proband's muscle and the mother's blood; SISTER is another analysis's sample alone.
    rows = [
        _sample("PROBAND", "proband", tissue="muscle", haplogroup="H1a1", contamination=0.012),
        _sample("SISTER", "sibling"),
        _sample("MOTHER", "mother", tissue="blood", haplogroup="H1a1"),
    ]
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=["project-uuid"],
        sample_rows=rows,
        sample_uuid_to_name={row["sample_uuid"]: row["sample_id"] for row in rows},
        sample_name_to_uuid={row["sample_id"]: row["sample_uuid"] for row in rows},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[parent_link("MOTHER", "PROBAND", "mother")],
        scope=AnalysisScope(analysis="long_read_wgs", left_out_members=frozenset({"SISTER"})),
    )


def _record(variant_id: str, position: int, calls: dict[str, tuple[int, int]]) -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=position,
        variant_id=variant_id,
        chr="MT",
        start=position,
        end=position,
        ref="A",
        alt="G",
        source="mutserve",
        rsid=None,
        filters=[],
        gene_symbols=["MT-TL1"],
        annotations=[],
        calls=[
            SmallVariantCall(
                sample=sample, gt="0/1", gq=None, dp=ref + alt, af=[alt / (ref + alt)], ad=[ref, alt], ps=None
            )
            for sample, (ref, alt) in calls.items()
        ],
    )


_DELETION = StructuralVariantRecord(
    variant_key=1,
    variant_id="SV-M-8470-13447-DEL",
    chr="M",
    start=8470,
    end=13447,
    sv_type="DEL",
    source="mito_sv",
    remote_chr=None,
    remote_start=None,
    remote_end=None,
    sv_len=-4977,
    filters=["PASS"],
    gene_symbols=["MT-ATP8", "MT-ND5"],
    annotations=[{"source": "mito_sv", "sample": "PROBAND", "heteroplasmy": 0.35}],
    calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=60.0, read_support=140, filter=None)],
)


def _section(
    monkeypatch: pytest.MonkeyPatch,
    records: Sequence[SmallVariantRecord],
    structural_variants: Sequence[StructuralVariantRecord] = (),
    *,
    reported: Sequence[str] = (),
) -> dict[str, Any]:
    stub_mtdna_calls(monkeypatch, records, structural_variants)
    judged: list[str | None] = []

    async def limits(_session: Any, *, family_uuid: str, analysis: str | None) -> dict[str, Any]:
        judged.append(analysis)
        return {"profiles": [], "thresholds": _LIMITS}

    monkeypatch.setattr(mitochondrial_analysis, "resolve_analysis_qc_thresholds", limits)
    section = json_of(
        asyncio.run(signed_record_mito.mitochondrial_results(None, _context(), reported_ids=reported))  # type: ignore[arg-type]
    )
    # Judged by the limits of the analysis that is signed out.
    assert judged == ["long_read_wgs"]
    return section


def test_each_sample_read_is_frozen_with_its_verdict_and_the_limits_it_was_given_by(monkeypatch) -> None:
    section = _section(monkeypatch, [_record("MT-3243-A-G", 3243, {"PROBAND": (40, 60), "MOTHER": (95, 5)})])

    assert [sample["sample_id"] for sample in section["samples"]] == ["PROBAND", "MOTHER"]
    assert section["samples"][0] == {
        "sample_id": "PROBAND",
        "tissue": "muscle",
        "haplogroup": "H1a1",
        "mean_depth": 100.0,
        "min_depth": 100.0,
        "depth_source": "variant calls",
        "breadth": None,
        "contamination": 0.012,
        "qc_status": "warn",
        "qc_notes": ["Contamination estimate is at or above the configured limit of 0.01."],
    }
    # Of the limits the profiles hold, those an mtDNA verdict is given on; none for the depth.
    assert section["limits"] == {"mtdna.contamination": _LIMITS["mtdna.contamination"]}
    assert (section["heteroplasmy_threshold"], section["homoplasmy_threshold"]) == (0.02, 0.95)


def test_a_reported_variant_is_frozen_with_its_level_in_every_sample(monkeypatch) -> None:
    records = [
        _record("MT-3243-A-G", 3243, {"MOTHER": (95, 5), "PROBAND": (40, 60)}),
        _record("MT-8993-A-G", 8993, {"PROBAND": (2, 98)}),
    ]
    section = _section(monkeypatch, records, reported=["MT-3243-A-G", "1-1000-A-G"])

    # The other variant is counted, not described.
    assert section["small_variant_count"] == 2
    [variant] = section["reported_variants"]
    assert (variant["variant_id"], variant["label"]) == ("MT-3243-A-G", "m.3243A>G")
    # In the family's order of samples, whatever order the callset holds them in.
    assert [
        (level["sample_id"], level["heteroplasmy"], level["depth"], level["alt_depth"], level["zygosity"])
        for level in variant["levels"]
    ] == [("PROBAND", 0.6, 100, 60, "heteroplasmic"), ("MOTHER", 0.05, 100, 5, "heteroplasmic")]
    assert variant["levels"][0]["interval"] == {"low": pytest.approx(0.502, abs=1e-3), "high": pytest.approx(0.691, abs=1e-3)}
    assert variant["maternal_transmission"] == "maternal_shared"
    assert (variant["differs_between_tissues"], variant["rises_from_mother"]) == (False, True)


def test_the_structural_variants_of_chrm_are_frozen_by_position(monkeypatch) -> None:
    earlier = StructuralVariantRecord(**{**_fields(_DELETION), "variant_id": "SV-M-300-900-DUP", "start": 300, "end": 900, "sv_type": "DUP"})
    section = _section(monkeypatch, [], [_DELETION, earlier])

    assert [sv["variant_id"] for sv in section["structural_variants"]] == ["SV-M-300-900-DUP", "SV-M-8470-13447-DEL"]
    assert section["structural_variants"][1] == {
        "variant_id": "SV-M-8470-13447-DEL",
        "sv_type": "DEL",
        "start": 8470,
        "end": 13447,
        "length": 4977,
        "genes": ["MT-ATP8", "MT-ND5"],
        "source": "mito_sv",
        "filters": ["PASS"],
        "calls": [{"sample_id": "PROBAND", "genotype": "0/1", "heteroplasmy": 0.35, "read_support": 140}],
    }


def _fields(record: StructuralVariantRecord) -> dict[str, Any]:
    return {name: getattr(record, name) for name in StructuralVariantRecord.__slots__}


def test_a_family_without_mtdna_data_holds_the_section_without_a_sample(monkeypatch) -> None:
    section = _section(monkeypatch, [])
    assert (section["samples"], section["limits"], section["structural_variants"]) == ([], {}, [])
    assert section["small_variant_count"] == 0


def test_a_tissue_recorded_after_sign_out_is_a_change_of_the_record(monkeypatch) -> None:
    signed = complete_body()
    now = copy.deepcopy(signed)
    now["mitochondrial"]["samples"][1]["tissue"] = "blood"

    check = check_against(monkeypatch, family_id="FAM1", signed=signed, current=now)
    assert (check["matches"], check["changed_sections"]) == (False, ["mitochondrial"])
