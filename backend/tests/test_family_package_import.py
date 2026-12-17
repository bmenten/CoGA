from __future__ import annotations

from contextlib import asynccontextmanager
import gzip
import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from backend.tests._package_dataset_fakes import patch_import_modules
from fastapi import HTTPException
import yaml

from backend.app.services import family_package_import as package_import
from backend.app.core.config import settings
from backend.app.services import family_package_validation
from backend.app.services import family_package_manifest
from backend.app.services import family_package_pgt_metadata
from backend.app.services import family_package_discovery
from backend.app.services import family_package_apcad
from backend.app.services import family_package_track_readers
from backend.app.services import family_package_common
from backend.app.services import family_package_variants
from backend.app.services import family_package_datasets_copy_number
from backend.app.services.compound_het_phase import FamilyPedigree
from backend.app.services.family_package_dataset_job import DatasetImportJob
from backend.app.schemas import FamilyImportDatasetSummary, FamilyPackageManifestBuildRequest
from backend.app.services.sv_annotation_info import SV_ANNOTATION_FILTER_COLUMNS, sv_annotation_filter_values
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.import_progress import DatasetTimer
from backend.app.services.family_package_source import package_folder_path
from backend.app.services.hpo_service import PhenotypeImport
from backend.tests._family_import_fakes import admin_user, no_family_import_hold, no_variant_copy
from backend.tests._kept_manifest import kept_manifest, validated
from backend.app.services import variant_record_builders


@pytest.fixture(autouse=True)
def _authorize_tmp_import_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Authorize the per-test temp dir as a family-import root.

    Package validation/import rejects paths outside ``FAMILY_IMPORT_ROOTS``
    (default ``/data/families``); these tests build packages under pytest's
    ``tmp_path``, so point the configured root at it (mirrors
    ``test_nipt_package_import``).
    """
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])


@pytest.fixture(autouse=True)
def _no_family_write_hold(monkeypatch: pytest.MonkeyPatch) -> None:
    """The import holds the family's write locks on a Postgres connection of its own;
    test_family_variant_writes_serialized has them."""

    @asynccontextmanager
    async def hold(_family_uuid, **_kwargs):
        yield

    patch_import_modules(monkeypatch, "hold_family_variant_writes", hold)
    patch_import_modules(monkeypatch, "hold_family_import", no_family_import_hold)
    patch_import_modules(monkeypatch, "copy_variants_to_linked_projects", no_variant_copy)


def _write_minimal_package(root: Path, *, family_id: str | None = None) -> None:
    resolved_family_id = family_id or root.name
    root.mkdir(parents=True, exist_ok=True)
    (root / "family.ped").write_text(
        f"{resolved_family_id} S1 0 0 1 2\n{resolved_family_id} S2 0 0 2 1\n",
        encoding="utf-8",
    )
    (root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        f"family_id: {resolved_family_id}\n"
        "ped: family.ped\n"
        "metadata:\n"
        "  hpo:\n"
        "    - HP:0001250\n",
        encoding="utf-8",
    )


def _sample_context(sample_id: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=f"uuid-{sample_id}",
        sample_id=sample_id,
        family_uuid="family-uuid",
        family_id="FAM001",
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def test_manifest_parsing_supports_yaml_and_optional_dataset_warnings(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)

    result = validated(package_root)

    assert result.valid is True
    assert result.family_id == "FAM001"
    assert result.sample_ids == ["S1", "S2"]
    assert result.metadata["schema_version"] == 1
    assert {warning.code for warning in result.warnings} == {"optional_dataset_missing"}
    assert {summary.dataset_type for summary in result.datasets} == set(family_package_common.SUPPORTED_DATASETS)


def test_family_id_defaults_to_folder_name(tmp_path: Path) -> None:
    # A manifest without family_id names the family after its folder; its members are that
    # family's.
    package_root = tmp_path / "FOLDER_FAM"
    package_root.mkdir()
    manifest = {
        "schema_version": 1,
        "family": {"add_members": [{"sample_id": "S1", "sex": "male", "clinical_status": "affected"}]},
    }

    result, bundle = family_package_validation.load_validated_family_package(
        package_root, manifest_text=json.dumps(manifest)
    )

    assert result.valid is True
    assert result.family_id == "FOLDER_FAM"
    assert bundle is not None
    assert bundle.ped.family_ids == ["FOLDER_FAM"]
    assert bundle.ped.sample_ids == ["S1"]


def test_a_manifest_that_names_a_ped_is_refused_and_no_ped_is_read(tmp_path: Path) -> None:
    # The members are the manifest's family.add_members: a PED it names, even one in the folder
    # beside members of its own, is refused rather than read.
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    manifest = {**json.loads(kept_manifest(package_root)), "ped": "family.ped"}

    result, bundle = family_package_validation.load_validated_family_package(
        package_root, manifest_text=json.dumps(manifest)
    )

    assert bundle is None
    assert result.valid is False
    assert [issue.code for issue in result.errors] == ["manifest_names_a_ped"]
    assert result.sample_ids == []


@pytest.mark.parametrize("add_members", [None, []], ids=["no add_members", "empty add_members"])
def test_a_manifest_that_names_no_members_is_refused(tmp_path: Path, add_members: list | None) -> None:
    # The folder's PED is not read in their place.
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    manifest: dict[str, Any] = {"schema_version": 1, "family_id": "FAM001"}
    if add_members is not None:
        manifest["family"] = {"add_members": add_members}

    result, bundle = family_package_validation.load_validated_family_package(
        package_root, manifest_text=json.dumps(manifest)
    )

    assert bundle is None
    assert [issue.code for issue in result.errors] == ["members_missing"]
    assert result.sample_ids == []


def test_missing_referenced_files_are_validation_errors(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  snv:\n"
        "    enabled: true\n"
        "    family_vcf: snv/family.annotated.vcf.gz\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is False
    codes = {error.code for error in result.errors}
    assert "dataset_file_missing" in codes
    assert "dataset_vcf_index_missing" in codes


def test_dataset_sample_id_mismatches_are_validation_errors(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    wise_root = package_root / "wisecondorx" / "S3"
    wise_root.mkdir(parents=True)
    (wise_root / "bins.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")
    (wise_root / "segments.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  wisecondorx:\n"
        "    enabled: true\n"
        "    per_sample:\n"
        "      S3:\n"
        "        bins: wisecondorx/S3/bins.bed\n"
        "        segments: wisecondorx/S3/segments.bed\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is False
    assert "dataset_unknown_sample" in {error.code for error in result.errors}


def test_vcf_index_checks_accept_manifest_index(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    snv_root = package_root / "snv"
    snv_root.mkdir()
    (snv_root / "family.annotated.vcf.gz").write_bytes(gzip.compress(b"##fileformat=VCFv4.2\n"))
    (snv_root / "family.annotated.vcf.gz.tbi").write_text("index\n", encoding="utf-8")
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  snv:\n"
        "    enabled: true\n"
        "    family_vcf: snv/family.annotated.vcf.gz\n"
        "    index: snv/family.annotated.vcf.gz.tbi\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is True
    snv_summary = next(summary for summary in result.datasets if summary.dataset_type == "snv")
    assert snv_summary.status == "valid"
    assert snv_summary.files == ["snv/family.annotated.vcf.gz", "snv/family.annotated.vcf.gz.tbi"]


def test_snv_dataset_accepts_optional_vep_annotation_tsv(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    snv_root = package_root / "snv"
    annotation_root = snv_root / "annotation"
    annotation_root.mkdir(parents=True)
    (snv_root / "family.vcf.gz").write_bytes(gzip.compress(b"##fileformat=VCFv4.2\n"))
    (snv_root / "family.vcf.gz.tbi").write_text("index\n", encoding="utf-8")
    (annotation_root / "FAM001_annot.tsv.gz").write_text(
        "#Uploaded_variation\tLocation\tAllele\tGene\tFeature\tFeature_type\tConsequence\tIMPACT\tSYMBOL\n",
        encoding="utf-8",
    )
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  snv:\n"
        "    enabled: true\n"
        "    family_vcf: snv/family.vcf.gz\n"
        "    index: snv/family.vcf.gz.tbi\n"
        "    annotation_tsv: snv/annotation/FAM001_annot.tsv.gz\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is True
    snv_summary = next(summary for summary in result.datasets if summary.dataset_type == "snv")
    assert snv_summary.status == "valid"
    assert snv_summary.files == [
        "snv/family.vcf.gz",
        "snv/family.vcf.gz.tbi",
        "snv/annotation/FAM001_annot.tsv.gz",
    ]


def test_uncompressed_trgt_family_vcf_does_not_require_index(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    repeat_root = package_root / "repeats"
    repeat_root.mkdir()
    (repeat_root / "FAM001_tr.vcf").write_text(
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n",
        encoding="utf-8",
    )
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  repeats_trgt:\n"
        "    enabled: true\n"
        "    family_vcf: repeats/FAM001_tr.vcf\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is True
    summary = next(summary for summary in result.datasets if summary.dataset_type == "repeats_trgt")
    assert summary.status == "valid"
    assert summary.files == ["repeats/FAM001_tr.vcf"]


def test_unsupported_dataset_types_are_clear_errors(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  made_up_dataset:\n"
        "    enabled: true\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is False
    assert result.errors[0].code == "dataset_unsupported"
    assert result.errors[0].dataset == "made_up_dataset"


def test_wisecondorx_per_sample_validation_requires_bins_and_segments(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    wise_root = package_root / "wisecondorx" / "S1"
    wise_root.mkdir(parents=True)
    (wise_root / "bins.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")
    (wise_root / "segments.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  wisecondorx:\n"
        "    enabled: true\n"
        "    per_sample:\n"
        "      S1:\n"
        "        bins: wisecondorx/S1/bins.bed\n"
        "        segments: wisecondorx/S1/segments.bed\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is True
    summary = next(summary for summary in result.datasets if summary.dataset_type == "wisecondorx")
    assert summary.samples == ["S1"]
    assert summary.files == ["wisecondorx/S1/bins.bed", "wisecondorx/S1/segments.bed"]


def test_pgt_ped_accepts_carrier_status_and_embryo_roles() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 FATHER 0 0 male 1 role=father carrier=true carrier_type=proven\n"
        "FAM001 MOTHER 0 0 female 1 role=mother\n"
        "FAM001 AFFECTED FATHER MOTHER 1 2 role=relative\n"
        "FAM001 EMBRYO1 FATHER MOTHER 0 0 role=embryo\n"
    )

    assert errors == []
    assert ped is not None
    by_sample = {member.iid: member for member in ped.members}
    assert by_sample["FATHER"].clinical_status == "unaffected"
    assert by_sample["FATHER"].sex == "1"
    assert by_sample["EMBRYO1"].role_hint == "embryo"

    members = family_package_manifest._ped_members_for_import(ped)
    assert [(member["sample_id"], member["role"], member["clinical_status"] == "affected") for member in members] == [
        ("FATHER", "father", False),
        ("MOTHER", "mother", False),
        ("AFFECTED", "relative", True),
        ("EMBRYO1", "embryo", False),
    ]
    assert members[0]["metadata"]["carrier_status"] is True
    assert members[0]["metadata"]["carrier_type"] == "proven"


def test_ped_numeric_status_uses_gatk_mapping_with_separate_carrier_flags() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 INDEX1 FATHER1 MOTHER1 1 2\n"
        "FAM001 MOTHER1 0 0 2 1 carrier=true carrier_type=proven\n"
        "FAM001 FATHER1 0 0 1 1 carrier=true carrier_type=obligate\n"
        "FAM001 EMB1 FATHER1 MOTHER1 0 0\n"
    )

    assert errors == []
    assert ped is not None
    by_sample = {member.iid: member for member in ped.members}
    assert by_sample["INDEX1"].clinical_status == "affected"
    assert by_sample["MOTHER1"].clinical_status == "unaffected"
    members = family_package_manifest._ped_members_for_import(ped)
    assert [(member["sample_id"], member["role"], member["clinical_status"] == "affected") for member in members] == [
        ("INDEX1", "proband", True),
        ("MOTHER1", "mother", False),
        ("FATHER1", "father", False),
        ("EMB1", "embryo", False),
    ]
    assert members[1]["metadata"]["carrier_type"] == "proven"
    assert members[2]["metadata"]["carrier_type"] == "obligate"


def test_manifest_pgt_metadata_marks_carriers_without_changing_ped_phenotype() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 FATHER 0 0 1 1\n"
        "FAM001 MOTHER 0 0 2 1\n"
        "FAM001 CHILD FATHER MOTHER 1 2\n"
    )
    manifest = family_package_common.PackageManifest.model_validate(
        {
            "schema_version": 1,
            "family_id": "FAM001",
            "ped": "family.ped",
            "metadata": {
                "pgt": {
                    "inheritance_model": "ar",
                    "obligate_carriers": "FATHER",
                    "proven_carriers": ["MOTHER"],
                }
            },
        }
    )

    assert errors == []
    assert ped is not None
    assert family_package_pgt_metadata._manifest_pgt_metadata(manifest) == {
        "inheritance_model": "AR",
        "obligate_carriers": ["FATHER"],
        "proven_carriers": ["MOTHER"],
    }
    members = family_package_manifest._ped_members_for_import(
        ped,
        carrier_types=family_package_pgt_metadata._manifest_carrier_types(manifest),
    )

    by_sample = {member["sample_id"]: member for member in members}
    assert by_sample["FATHER"]["clinical_status"] == "unaffected"
    assert by_sample["FATHER"]["metadata"]["carrier_status"] is True
    assert by_sample["FATHER"]["metadata"]["carrier_type"] == "obligate"
    assert by_sample["MOTHER"]["metadata"]["carrier_type"] == "proven"
    assert by_sample["CHILD"]["clinical_status"] == "affected"


def test_pgt_manifest_validates_glimpse2_apcad_and_qdnaseq_files(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    package_root.mkdir()
    (package_root / "family.ped").write_text(
        "FAM001 FATHER 0 0 1 1 role=father carrier=true carrier_type=proven\n"
        "FAM001 MOTHER 0 0 2 1 role=mother\n"
        "FAM001 EMBRYO1 FATHER MOTHER 0 0 role=embryo\n",
        encoding="utf-8",
    )
    (package_root / "GLIMPSE2").mkdir()
    # A gzip VCF whose #CHROM line names the members: one that cannot be read, or names
    # none, is refused.
    (package_root / "GLIMPSE2" / "FAM001.vcf.gz").write_bytes(
        gzip.compress(
            b"##fileformat=VCFv4.2\n"
            b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tFATHER\tMOTHER\tEMBRYO1\n"
        )
    )
    (package_root / "APCAD").mkdir()
    (package_root / "APCAD" / "EMBRYO1.apcad.vcf").write_text("##fileformat=VCFv4.2\n", encoding="utf-8")
    qdna_root = package_root / "QDNAseq" / "EMBRYO1"
    qdna_root.mkdir(parents=True)
    (qdna_root / "bins.csv").write_text("chromosome,start,end,log2\n1,0,1000,0.1\n", encoding="utf-8")
    (package_root / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: FAM001\n"
        "ped: family.ped\n"
        "roi: CFTR\n"
        "metadata:\n"
        "  pgt:\n"
        "    inheritance_model: AR\n"
        "    obligate_carriers: [FATHER]\n"
        "    proven_carriers: MOTHER\n"
        "datasets:\n"
        "  haplotypes:\n"
        "    enabled: true\n"
        "    family_vcf: GLIMPSE2/FAM001.vcf.gz\n"
        "  apcad:\n"
        "    enabled: true\n"
        "    per_sample:\n"
        "      EMBRYO1:\n"
        "        bed: APCAD/EMBRYO1.apcad.vcf\n"
        "  qdnaseq:\n"
        "    enabled: true\n"
        "    per_sample:\n"
        "      EMBRYO1:\n"
        "        bins: QDNAseq/EMBRYO1/bins.csv\n",
        encoding="utf-8",
    )

    result = validated(package_root)

    assert result.valid is True
    assert result.metadata["roi"] == "CFTR"
    assert result.metadata["pgt"] == {
        "inheritance_model": "AR",
        "obligate_carriers": ["FATHER"],
        "proven_carriers": ["MOTHER"],
    }
    haplotypes = next(summary for summary in result.datasets if summary.dataset_type == "haplotypes")
    assert haplotypes.status == "valid"
    assert haplotypes.files == ["GLIMPSE2/FAM001.vcf.gz"]
    qdnaseq = next(summary for summary in result.datasets if summary.dataset_type == "qdnaseq")
    assert qdnaseq.samples == ["EMBRYO1"]


def test_pgt_manifest_discovery_detects_older_pgt_layout_files(tmp_path: Path) -> None:
    """GLIMPSE2/{family}_phased_final.vcf.gz, APCAD/{family}_embryo_filtered_imp_parent.vcf.gz
    and QDNAseq/{sample}_cnv_results.csv, as the older PGT pipeline writes them."""
    package_root = tmp_path / "FAM001"
    package_root.mkdir()
    (package_root / "family.ped").write_text(
        "FAM001 INDEX1 FATHER1 MOTHER1 1 2\n"
        "FAM001 MOTHER1 0 0 2 1 carrier=true carrier_type=proven\n"
        "FAM001 FATHER1 0 0 1 1 carrier=true carrier_type=proven\n"
        "FAM001 EMB1 FATHER1 MOTHER1 0 0\n",
        encoding="utf-8",
    )
    glimpse_root = package_root / "GLIMPSE2"
    glimpse_root.mkdir()
    (glimpse_root / "FAM001_phased_final.vcf.gz").write_text("##fileformat=VCFv4.2\n", encoding="utf-8")
    (glimpse_root / "FAM001_phased_final.vcf.gz.tbi").write_text("", encoding="utf-8")
    apcad_root = package_root / "APCAD"
    apcad_root.mkdir()
    (apcad_root / "FAM001_embryo_filtered_imp_parent.vcf.gz").write_text("##fileformat=VCFv4.2\n", encoding="utf-8")
    qdna_root = package_root / "QDNAseq"
    qdna_root.mkdir()
    (qdna_root / "EMB1_cnv_results.csv").write_text(
        '"","chr","start","end","position","copynumber","segmented"\n'
        '"1:1-500000","1",1,500000,250000.5,0.12,0.08\n',
        encoding="utf-8",
    )

    result = family_package_discovery.discover_family_package_manifest(
        FamilyPackageManifestBuildRequest(folder_path=str(package_root), family_id="FAM001")
    )

    assert result.valid is True
    assert result.errors == []
    datasets = {item.dataset_type: item for item in result.datasets}
    assert datasets["qdnaseq"].samples == ["EMB1"]
    assert datasets["apcad"].complete is True
    assert datasets["haplotypes"].complete is True
    assert "QDNAseq/EMB1_cnv_results.csv" in result.manifest_yaml
    assert "APCAD/FAM001_embryo_filtered_imp_parent.vcf.gz" in result.manifest_yaml
    assert "GLIMPSE2/FAM001_phased_final.vcf.gz" in result.manifest_yaml


def test_qdnaseq_parser_handles_csv_headers() -> None:
    parsed = family_package_track_readers._parse_copy_number_interval_row(
        ["1", "1000", "2000", "-0.42", "loss"],
        header={
            "chromosome": 0,
            "start": 1,
            "end": 2,
            "log2": 3,
            "call": 4,
        },
        sample_context=_sample_context("EMBRYO1"),
        track_type="coverage",
        source="qdnaseq",
        path=Path("EMBRYO1/bins.csv"),
        line_no=2,
    )

    assert parsed is not None
    assert parsed["source"] == "qdnaseq"
    assert parsed["track_type"] == "coverage"
    assert parsed["value"] == -0.42
    assert json.loads(parsed["metadata_json"])["call"] == "loss"


def test_qdnaseq_parser_prefers_segmented_column_for_segments() -> None:
    parsed = family_package_track_readers._parse_copy_number_interval_row(
        ["1:1-500000", "1", "1", "500000", "250000.5", "0.12", "0.08"],
        header={
            "": 0,
            "chr": 1,
            "start": 2,
            "end": 3,
            "position": 4,
            "copynumber": 5,
            "segmented": 6,
        },
        sample_context=_sample_context("EMB1"),
        track_type="segments",
        source="qdnaseq",
        path=Path("EMB1_cnv_results.csv"),
        line_no=2,
    )

    assert parsed is not None
    assert parsed["track_type"] == "segments"
    assert parsed["value"] == 0.08


@pytest.mark.asyncio
async def test_qdnaseq_overwrite_import_does_not_report_update_skipped_tracks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    root = tmp_path
    bins_path = root / "EMB1_bins.csv"
    bins_path.write_text(
        "chr,start,end,position,copynumber,segmented\n1,1,500000,250000.5,0.12,0.08\n",
        encoding="utf-8",
    )
    segments_path = root / "EMB1_segments.csv"
    segments_path.write_text(
        "chr,start,end,position,copynumber,segmented\n1,1,500000,250000.5,0.08,0.08\n",
        encoding="utf-8",
    )

    bundle = family_package_common.FamilyPackageBundle(
        root=root,
        manifest=family_package_common.PackageManifest(schema_version=1),
        ped=family_package_common.ParsedPed(family_ids=[], members=[], sample_ids=[], text=""),
        kept_manifest_text="{}",
    )
    dataset = family_package_common.ManifestDataset(
        per_sample={
            "EMB1": {
                "bins": bins_path.name,
                "segments": segments_path.name,
            }
        }
    )
    summary = package_import.FamilyImportDatasetSummary(
        dataset_type="qdnaseq",
        enabled=True,
        status="valid",
    )
    sample_contexts = {"EMB1": _sample_context("EMB1")}

    async def fake_interval_track_count(*args, **kwargs) -> int:
        return 0

    async def fake_import_copy_number_track(*args, **kwargs) -> dict[str, int]:
        return {"processed": 1, "inserted": 1, "skipped": 1}

    # _import_qdnaseq_dataset lives in family_package_datasets_copy_number; patch the helpers
    # it calls where that module resolves them.
    monkeypatch.setattr(
        "backend.app.services.family_package_dataset_job._interval_track_count", fake_interval_track_count
    )
    # Nor are rows of the track stored without a record.
    monkeypatch.setattr(
        "backend.app.services.family_package_dataset_job._stored_track_rows", fake_interval_track_count
    )
    monkeypatch.setattr(
        "backend.app.services.family_package_datasets_copy_number._import_copy_number_track", fake_import_copy_number_track
    )

    async def fake_replace_segment_calls(job: DatasetImportJob, *, source: str) -> int:
        assert source == "qdnaseq"
        return 1

    # The calls made from the stored segments (test_segment_calls) are not what this checks.
    monkeypatch.setattr(
        "backend.app.services.family_package_datasets_copy_number._replace_segment_calls",
        fake_replace_segment_calls,
    )

    result = await family_package_datasets_copy_number._import_qdnaseq_dataset(
        DatasetImportJob(
            session=object(),  # type: ignore[arg-type]
            bundle=bundle,
            dataset=dataset,
            summary=summary,
            family_context=None,  # type: ignore[arg-type] - only the faked calls read it
            sample_contexts=sample_contexts,
            conflict_mode="overwrite",
        )
    )

    assert result.message == (
        "Imported QDNAseq bins as coverage and segments as segment interval tracks, "
        "and 1 gain or loss call(s) from the segments"
    )
    assert result.summary["EMB1"]["bins"]["skipped"] == 1
    assert result.summary["EMB1"]["segments"]["skipped"] == 1


def test_apcad_parser_supports_import_tsv_and_vcf_fields() -> None:
    sample_context = _sample_context("EMBRYO1")
    tsv_row = family_package_apcad._parse_apcad_interval_row(
        ["1", "28994", "C", "T", "apcad_1", "maternal", "0.0696"],
        header=None,
        sample_context=sample_context,
        path=Path("EMBRYO1.apcad.tsv"),
        line_no=1,
    )

    assert tsv_row is not None
    assert tsv_row["start"] == 28993
    assert tsv_row["end"] == 28994
    assert tsv_row["origin"] == "maternal"
    assert tsv_row["value"] == 0.0696
    assert family_package_apcad._apcad_value({"BAF": "0.73"}, {}) == 0.73
    assert family_package_apcad._apcad_origin({"PARENTAL_ORIGIN": "father"}, {}) == "paternal"
    assert family_package_apcad._apcad_value({"AF": "0.25"}, {}, allow_info_fallback=False) is None
    assert (
        family_package_apcad._infer_apcad_origin_from_parent_genotypes(
            father_fmt={"GT": "0|0"},
            mother_fmt={"GT": "0|1"},
        )
        == "maternal"
    )


def test_discover_manifest_generates_yaml_from_ped_and_available_files(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    (package_root / "snv").mkdir()
    (package_root / "snv" / "annotation").mkdir()
    (package_root / "snv" / "FAM001.annotated.vcf.gz").write_bytes(gzip.compress(b"##fileformat=VCFv4.2\n"))
    (package_root / "snv" / "FAM001.annotated.vcf.gz.tbi").write_text("index\n", encoding="utf-8")
    (package_root / "snv" / "annotation" / "FAM001_annot.tsv.gz").write_text("tsv\n", encoding="utf-8")
    wise_root = package_root / "wisecondorx" / "S1"
    wise_root.mkdir(parents=True)
    (wise_root / "bins.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")
    (wise_root / "segments.bed").write_text("1\t0\t10\t0.1\n", encoding="utf-8")

    result = family_package_discovery.discover_family_package_manifest(
        FamilyPackageManifestBuildRequest(folder_path=str(package_root))
    )

    assert result.valid is True
    assert result.family_id == "FAM001"
    assert result.sample_ids == ["S1", "S2"]
    assert "snv:" in result.manifest_yaml
    assert "enabled: true" in result.manifest_yaml
    assert "annotation_tsv: snv/annotation/FAM001_annot.tsv.gz" in result.manifest_yaml
    snv = next(dataset for dataset in result.datasets if dataset.dataset_type == "snv")
    assert snv.complete is True
    wise = next(dataset for dataset in result.datasets if dataset.dataset_type == "wisecondorx")
    assert wise.samples == ["S1"]


def test_discover_manifest_detects_uncompressed_trgt_family_vcf(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    repeat_root = package_root / "repeats"
    repeat_root.mkdir()
    (repeat_root / "FAM001_tr.vcf").write_text(
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n",
        encoding="utf-8",
    )

    result = family_package_discovery.discover_family_package_manifest(
        FamilyPackageManifestBuildRequest(folder_path=str(package_root))
    )

    manifest = yaml.safe_load(result.manifest_yaml)
    repeat_block = manifest["datasets"]["repeats_trgt"]
    assert repeat_block == {
        "enabled": True,
        "family_vcf": "repeats/FAM001_tr.vcf",
    }
    repeats = next(dataset for dataset in result.datasets if dataset.dataset_type == "repeats_trgt")
    assert repeats.complete is True


def test_wisecondorx_parser_handles_headers_and_skips_nan_values(tmp_path: Path) -> None:
    path = tmp_path / "S1_bins.bed"
    path.write_text(
        "chr\tstart\tend\tid\tratio\tzscore\n"
        "1\t1\t10000\t1:1-10000\tnan\tnan\n"
        "1\t10001\t20000\t1:10001-20000\t-0.25\t-1.5\n",
        encoding="utf-8",
    )
    header = {"chr": 0, "start": 1, "end": 2, "id": 3, "ratio": 4, "zscore": 5}

    skipped = family_package_track_readers._parse_wisecondorx_interval_row(
        ["1", "1", "10000", "1:1-10000", "nan", "nan"],
        header=header,
        sample_context=_sample_context("S1"),
        track_type="coverage",
        path=path,
        line_no=2,
    )
    parsed = family_package_track_readers._parse_wisecondorx_interval_row(
        ["1", "10001", "20000", "1:10001-20000", "-0.25", "-1.5"],
        header=header,
        sample_context=_sample_context("S1"),
        track_type="coverage",
        path=path,
        line_no=3,
    )

    assert skipped is None
    assert parsed is not None
    assert parsed["track_type"] == "coverage"
    assert parsed["source"] == "wisecondorx"
    assert parsed["chr"] == "1"
    assert parsed["record_id"] == "1:10001-20000"
    assert parsed["value"] == -0.25
    assert json.loads(parsed["metadata_json"])["zscore"] == -1.5


def test_needlr_family_vcf_parser_builds_proband_and_parent_calls() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 PROBAND FATHER MOTHER 1 2\n"
        "FAM001 MOTHER 0 0 2 1\n"
        "FAM001 FATHER 0 0 1 1\n"
    )
    assert errors == []
    text_value = (
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
        "chr1\t100\t.\tN\t<DEL>\t50\tPASS\t"
        "SVTYPE=DEL;SVLEN=-25;End_Pos=125;Query_ID=PROBAND_sv;"
        "Genotype=0/1;Alt_Reads=8;Maternal_GT=0/0;Maternal_Alt_Reads=0;"
        "Paternal_GT=0/1;Paternal_Alt_Reads=6;Genes=GENE1,GENE2\n"
    )
    sample_contexts = {
        sample_id: _sample_context(sample_id)
        for sample_id in ["PROBAND", "MOTHER", "FATHER"]
    }

    records = family_package_variants._iter_needlr_structural_records(
        text_value,
        ped=ped,
        sample_contexts=sample_contexts,
    )

    assert len(records) == 1
    record = records[0]
    assert record.chr == "1"
    assert record.start == 100
    assert record.end == 125
    assert record.sv_type == "DEL"
    assert record.sv_len == -25
    assert record.gene_symbols == ["GENE1", "GENE2"]
    assert [(call.sample, call.gt, call.read_support) for call in record.calls] == [
        ("FATHER", "0/1", 6),
        ("MOTHER", "0/0", 0),
        ("PROBAND", "0/1", 8),
    ]


def test_needlr_annotations_are_exposed_for_structural_variants() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict(
        "FAM001 PROBAND FATHER MOTHER 1 2\n"
        "FAM001 MOTHER 0 0 2 1\n"
        "FAM001 FATHER 0 0 1 1\n"
    )
    assert errors == []
    text_value = (
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
        "chr1\t100\t.\tN\t<DEL>\t50\tPASS\t"
        "SVTYPE=DEL;SVLEN=-25;End_Pos=125;Query_ID=PROBAND_sv;"
        "Inheritance=de_novo;Genotype=0/1;Alt_Reads=8;"
        "Genes=SMN1;OMIM_phenotype=Spinal_muscular_atrophy;"
        "GENCC_phenotype=Spinal_muscular_atrophy;GENCC_support=Definitive;"
        "GENCC_MOI=Autosomal_recessive;HPO_terms=HP:0001250,HP:0002650;"
        "pLI=0.98;CDS=TRUE;Segdup=TRUE;Allele_Freq_ALL_Control=0.0005;"
        "Allele_Freq_ALL=0.001;GT_het=2;HWE=TRUE\n"
    )
    sample_contexts = {"PROBAND": _sample_context("PROBAND")}
    record = family_package_variants._iter_needlr_structural_records(
        text_value,
        ped=ped,
        sample_contexts=sample_contexts,
    )[0]

    variant = variant_record_builders._structural_variant_out(record, selected_samples=[], pedigree=FamilyPedigree())

    assert variant.gene == "SMN1"
    assert variant.gene_pli == 0.98
    # NeedlR's own Inheritance label is never served: the SV's inheritance is read from the
    # parents' calls (test_structural_variant_inheritance.py).
    assert "inheritance" not in variant.annotation_extra
    assert variant.annotation_extra["gencc_support"] == "Definitive"
    assert variant.annotation_extra["control_af"] == 0.0005
    assert variant.annotation_extra["population_af"] == 0.001
    assert variant.annotation_extra["region_flags"] == ["CDS", "Segdup"]


def test_the_sv_annotation_filter_columns_read_needlr_fields() -> None:
    ped, errors = family_package_manifest._parse_ped_text_strict("FAM001 PROBAND 0 0 1 2\n")
    assert errors == []
    text_value = (
        "##fileformat=VCFv4.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
        "chr1\t100\t.\tN\t<DEL>\t50\tPASS\t"
        "SVTYPE=DEL;SVLEN=-25;End_Pos=125;Query_ID=PROBAND;"
        "Inheritance=de_novo;Genotype=0/1;Alt_Reads=8;Genes=SMN1;"
        "OMIM_phenotype=Spinal_muscular_atrophy;HPO_terms=HP:0001250;"
        "GENCC_support=Definitive;pLI=0.98;CDS=TRUE;Allele_Freq_ALL_Control=0.0005\n"
    )
    record = family_package_variants._iter_needlr_structural_records(
        text_value,
        ped=ped,
        sample_contexts={"PROBAND": _sample_context("PROBAND")},
    )[0]
    # What the SV search's annotation filters read in SQL, from the NeedLR INFO fields: the
    # terms case-folded, the flags present, the frequencies and the pLI.
    values = dict(zip(SV_ANNOTATION_FILTER_COLUMNS, sv_annotation_filter_values(record), strict=True))
    assert values == {
        "phenotypeText": "spinal_muscular_atrophy",
        "hpoText": "hp:0001250",
        "moiText": "",
        "genccSupportText": "definitive",
        "regionFlags": ["cds"],
        "controlAf": 0.0005,
        "populationAf": None,
        "maxPopulationAf": 0.0005,
        "pli": 0.98,
    }


def test_paraphase_rows_store_gene_level_json_payload(tmp_path: Path) -> None:
    path = tmp_path / "S1.paraphase.json"
    rows = family_package_variants._paraphase_rows_for_sample(
        sample_context=_sample_context("S1"),
        path=path,
        payload={
            "GBA": {
                "total_cn": 2,
                "gene_cn": None,
                "highest_total_cn": 2,
                "sample_sex": "male",
                "phase_region": "38:chr1:10-20",
                "region_depth": {"median": 42},
                "genome_depth": 33.5,
                "final_haplotypes": {"h1": "GBA_hap1"},
            }
        },
    )

    assert len(rows) == 1
    row = rows[0]
    assert row["gene_symbol"] == "GBA"
    assert row["total_cn"] == 2
    assert row["phase_region"] == "38:chr1:10-20"
    assert json.loads(row["region_depth_json"]) == {"median": 42}
    assert json.loads(row["payload_json"])["final_haplotypes"] == {"h1": "GBA_hap1"}


def test_a_paraphase_4_result_stores_its_gene_copy_number_and_keeps_the_result_as_written(tmp_path: Path) -> None:
    # Paraphase 4 writes gene_cn under region_specific_info; Paraphase 3 at the top level.
    result = {"total_cn": 4, "highest_total_cn": 4, "sample_sex": "female", "region_specific_info": {"gene_cn": 1}}
    rows = family_package_variants._paraphase_rows_for_sample(
        sample_context=_sample_context("S1"),
        path=tmp_path / "S1.paraphase.json",
        payload={"TNXB": result},
    )

    [row] = rows
    assert (row["total_cn"], row["gene_cn"], row["highest_total_cn"], row["sample_sex"]) == (4, 1, 4, "female")
    assert json.loads(row["payload_json"]) == result



@pytest.fixture(autouse=True)
def _no_family_import_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests fake the session; the family's import state (its import_unfinished
    entry) is covered in test_import_crash_leaves_family_marked.py."""

    async def nothing(*_args, **_kwargs) -> None:
        return None

    for name in (
        "_mark_family_import_unfinished",
        "_end_import_failed_before_datasets",
        "_record_family_import_finished",
        "_end_family_import_unfinished",
    ):
        patch_import_modules(monkeypatch, name, nothing)

@pytest.mark.asyncio
async def test_dry_run_validates_without_database_session(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)

    result = await package_import.execute_family_package_import(
        None,
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id=None,
        dry_run=True,
        user=None,
    )

    assert result.completed is True
    assert result.error is None
    assert "Dry run completed successfully" in result.logs[-1]


class _Registered(Exception):
    """Raised where the import registers the family: its first write."""


def _registration_stops_the_import(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The family's registration recorded, and the import stopped there, should it happen."""
    registered: list[str] = []

    async def register(*_args: Any, validation: Any, **_kwargs: Any) -> Any:
        registered.append(validation.family_id)
        raise _Registered

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", register)
    return registered


@pytest.mark.asyncio
async def test_a_package_of_another_family_than_the_one_selected_is_refused_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The import of an existing family's data: a package of FAM002 is never imported into FAM001.
    package_root = tmp_path / "FAM002"
    _write_minimal_package(package_root)
    registered = _registration_stops_the_import(monkeypatch)

    result = await package_import.execute_family_package_import(
        None,
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id=None,
        dry_run=False,
        user=admin_user(),
        requested_family_id="FAM001",
        conflict_mode="update",
    )

    assert (result.completed, result.error) == (False, "Package validation failed")
    assert [(issue.code, issue.message) for issue in result.validation.errors] == [
        (
            "selected_family_mismatch",
            "Selected existing family 'FAM001' does not match package family_id 'FAM002'.",
        )
    ]
    assert result.logs[-1] == "Package validation failed; no data were imported."
    assert registered == []


class _ExistingFamilySession:
    """A session the import reads the existing family and samples through
    (``_existing_package_entity_warnings``, faked); nothing else may read it."""

    async def execute(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("an unexpected statement")


def _the_family_and_a_sample_exist(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str | None, list[str]]]:
    looked_up: list[tuple[str | None, list[str]]] = []

    async def existing_warnings(_session: Any, *, family_id: str | None, sample_ids: list[str]) -> list[Any]:
        looked_up.append((family_id, list(sample_ids)))
        return [
            family_package_common._issue("existing_family", "Family 'FAM001' already exists."),
            family_package_common._issue("existing_samples", "Sample ID(s) already exist in the system: S1."),
        ]

    patch_import_modules(monkeypatch, "_existing_package_entity_warnings", existing_warnings)
    return looked_up


@pytest.mark.asyncio
@pytest.mark.parametrize(("dry_run", "refused"), [(False, True), (True, False)], ids=["import", "dry-run"])
async def test_an_import_that_cancels_on_an_existing_family_is_refused_before_anything_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, dry_run: bool, refused: bool
) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    registered = _registration_stops_the_import(monkeypatch)
    looked_up = _the_family_and_a_sample_exist(monkeypatch)

    result = await package_import.execute_family_package_import(
        _ExistingFamilySession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id=None,
        dry_run=dry_run,
        user=admin_user(),
        conflict_mode="cancel",
    )

    assert looked_up == [("FAM001", ["S1", "S2"])]
    # The existing family and samples are said either way; a dry run writes nothing anyway.
    assert {"existing_family", "existing_samples"} <= {issue.code for issue in result.validation.warnings}
    assert ("existing_family_or_samples" in {issue.code for issue in result.validation.errors}) is refused
    assert result.completed is not refused
    assert registered == []


@pytest.mark.asyncio
async def test_an_update_of_an_existing_family_goes_on_to_register_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    registered = _registration_stops_the_import(monkeypatch)
    _the_family_and_a_sample_exist(monkeypatch)

    with pytest.raises(_Registered):
        await package_import.execute_family_package_import(
            _ExistingFamilySession(),  # type: ignore[arg-type]
            folder_path=package_root,
            manifest_text=kept_manifest(package_root),
            project_id=None,
            dry_run=False,
            user=admin_user(),
            conflict_mode="update",
        )

    assert registered == ["FAM001"]


@pytest.mark.asyncio
async def test_an_import_that_writes_needs_a_session_and_a_user(tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)

    with pytest.raises(RuntimeError, match="A database session and user are required for non-dry-run imports"):
        await package_import.execute_family_package_import(
            None,
            folder_path=package_root,
            manifest_text=kept_manifest(package_root),
            project_id=None,
            dry_run=False,
            user=None,
        )


@pytest.mark.asyncio
async def test_successful_minimal_import_registers_family(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    calls: list[tuple[str, str | None]] = []

    async def fake_ensure_family_from_ped(
        session, *, bundle, project_id, user, validation, conflict_mode="cancel", **_kwargs
    ):
        calls.append((validation.family_id or "", project_id))
        return (
            FamilyMetadataContext(
                family_uuid="family-uuid",
                family_id=validation.family_id or "",
                project_ids=[project_id or "project-uuid"],
                sample_rows=[
                    {
                        "sample_uuid": "sample-1",
                        "sample_id": "S1",
                        "sex": "male",
                        "role": "proband",
                        "clinical_status": "affected",
                    },
                    {
                        "sample_uuid": "sample-2",
                        "sample_id": "S2",
                        "sex": "female",
                        "role": "sibling",
                        "clinical_status": "unknown",
                    },
                ],
                sample_uuid_to_name={"sample-1": "S1", "sample-2": "S2"},
                sample_name_to_uuid={"S1": "sample-1", "S2": "sample-2"},
                affected_sample_names=["S1"],
                assembly_id="assembly-uuid",
                assembly_name="GRCh38",
            ),
            True,
        )

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)

    result = await package_import.execute_family_package_import(
        object(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert result.completed is True
    assert result.family_id == "FAM001"
    assert calls == [("FAM001", "project-uuid")]


@pytest.mark.asyncio
async def test_package_import_continues_after_dataset_failure(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)

    async def fake_ensure_family_from_ped(
        session, *, bundle, project_id, user, validation, conflict_mode="cancel", **_kwargs
    ):
        return (
            FamilyMetadataContext(
                family_uuid="family-uuid",
                family_id=validation.family_id or "",
                project_ids=[project_id or "project-uuid"],
                sample_rows=[
                    {
                        "sample_uuid": "sample-1",
                        "sample_id": "S1",
                        "sex": "male",
                        "role": "proband",
                        "clinical_status": "affected",
                    }
                ],
                sample_uuid_to_name={"sample-1": "S1"},
                sample_name_to_uuid={"S1": "sample-1"},
                affected_sample_names=["S1"],
                assembly_id="assembly-uuid",
                assembly_name="GRCh38",
            ),
            True,
        )

    snv_summary = FamilyImportDatasetSummary(dataset_type="snv", status="valid")
    repeats_summary = FamilyImportDatasetSummary(dataset_type="repeats_trgt", status="valid")
    imported: list[str] = []

    def fake_enabled_dataset_summaries(_validation):
        return [snv_summary, repeats_summary]

    async def fake_import_dataset(session, *, summary, **_kwargs):
        imported.append(summary.dataset_type)
        if summary.dataset_type == "snv":
            raise RuntimeError("ClickHouse insert failed")
        return summary.model_copy(update={"status": "imported", "message": "ok"})

    class FakeSession:
        rollbacks = 0

        async def rollback(self) -> None:
            self.rollbacks += 1

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)

    result = await package_import.execute_family_package_import(
        FakeSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    statuses = {dataset.dataset_type: dataset.status for dataset in result.datasets}
    # Fail-clean: any failed enabled dataset marks the whole import as
    # failed (error set -> job status 'failed'), but a partial success keeps the
    # datasets that did import (no family-shell rollback when something succeeded).
    assert result.completed is False
    assert result.error is not None and "snv" in result.error
    assert imported == ["snv", "repeats_trgt"]
    assert statuses["snv"] == "failed"
    assert statuses["repeats_trgt"] == "imported"
    assert any("failed for dataset(s): snv" in line for line in result.logs)


@pytest.mark.asyncio
async def test_a_dataset_failure_shows_cogas_own_refusal_and_names_any_other_error_by_its_kind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    # The dataset's message and the job's log line, which the import page shows, name
    # any other error by its kind, never by its text (for a failed statement, its SQL and the
    # values it was given). CoGA's own refusal (a loader's HTTPException, an ImportRefused) is
    # shown as it is written.
    from sqlalchemy.exc import OperationalError

    from backend.app.services.family_package_common import ImportRefused

    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    failures: dict[str, Exception] = {
        "snv": OperationalError(
            "INSERT INTO samples (sample_id) VALUES (%(sample_id)s)",
            {"sample_id": "PROBAND-VALUE"},
            ConnectionResetError(),
        ),
        "coverage": KeyError("PROBAND-VALUE"),
        "repeats_trgt": ImportRefused("The TRGT VCF of S1 (trgt/S1.vcf.gz) holds no record"),
        "sv_needlr": HTTPException(status_code=400, detail="No valid NeedlR records found"),
    }

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return _single_sample_context(), True

    async def fake_import_dataset(session, *, summary, **_kwargs):
        if summary.dataset_type == "paraphase":  # one imports: the family stays
            return summary.model_copy(update={"status": "imported", "message": "ok"})
        raise failures[summary.dataset_type]

    class FakeSession:
        async def rollback(self) -> None:
            return None

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries",
        lambda _validation: [
            FamilyImportDatasetSummary(dataset_type=name, status="valid") for name in [*failures, "paraphase"]
        ],
    )
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)
    from backend.app.services import family_package_import_datasets

    caplog.set_level(logging.ERROR, logger=family_package_import_datasets.logger.name)

    result = await package_import.execute_family_package_import(
        FakeSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        job_id="job-1",
    )

    ran = {"snv", "coverage", "repeats_trgt", "sv_needlr", "paraphase"}
    messages = {dataset.dataset_type: dataset.message for dataset in result.datasets if dataset.dataset_type in ran}
    assert messages == {
        "snv": (
            "The dataset failed on an unexpected error (OperationalError (ConnectionResetError)); "
            "the server log shows where it failed."
        ),
        "coverage": "The dataset failed on an unexpected error (KeyError); the server log shows where it failed.",
        "repeats_trgt": "The TRGT VCF of S1 (trgt/S1.vcf.gz) holds no record",
        "sv_needlr": "400: No valid NeedlR records found",
        "paraphase": "ok",
    }
    assert f"Dataset snv failed: {messages['snv']}" in result.logs
    assert not [line for line in result.logs if "PROBAND-VALUE" in line or "INSERT" in line]
    # The server log names the dataset, the job and the error's kind, its frames with them:
    # only the errors that are not CoGA's own.
    lines = [record for record in caplog.records if record.name == family_package_import_datasets.logger.name]
    assert [record.getMessage() for record in lines] == [
        "Dataset snv of import job job-1 failed on an unexpected error (OperationalError (ConnectionResetError))",
        "Dataset coverage of import job job-1 failed on an unexpected error (KeyError)",
    ]
    assert all(record.exc_info is not None for record in lines)


def _single_sample_context(*, family_id: str = "FAM001") -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id=family_id,
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_uuid": "sample-1", "sample_id": "S1", "sex": "male", "role": "proband", "clinical_status": "affected"}
        ],
        sample_uuid_to_name={"sample-1": "S1"},
        sample_name_to_uuid={"S1": "sample-1"},
        affected_sample_names=["S1"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcomes", "recorded_after"),
    [
        # The first dataset fails, the next two import: recorded once, with the first that imports.
        ({"snv": "failed", "repeats_trgt": "imported", "paraphase": "warning"}, "repeats_trgt"),
        # Nothing of the package becomes the family's: nothing recorded.
        ({"snv": "registered", "repeats_trgt": "skipped"}, None),
    ],
)
async def test_the_packages_reference_is_recorded_with_the_first_dataset_it_imports(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, outcomes: dict[str, str], recorded_after: str | None
) -> None:
    # The FASTA the package names goes into the family's annotation manifest inside the dataset
    # loop, so a failed import that removes the family or puts it back takes it away with its data.
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    manifest = yaml.safe_load((package_root / "manifest.yaml").read_text(encoding="utf-8"))
    manifest["reference"] = "GRCh38_no_alt_analysis_set.fasta"
    ran: list[str] = []
    recorded: list[tuple[list[str], str | None]] = []

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return _single_sample_context(), True

    async def fake_import_dataset(session, *, summary, **_kwargs):
        ran.append(summary.dataset_type)
        if outcomes[summary.dataset_type] == "failed":
            raise RuntimeError("The dataset failed")
        return summary.model_copy(update={"status": outcomes[summary.dataset_type], "message": "ok"})

    async def record_package_reference(session, *, bundle, context):
        recorded.append((list(ran), bundle.manifest.reference))

    class FakeSession:
        async def rollback(self) -> None:
            return None

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries",
        lambda _validation: [FamilyImportDatasetSummary(dataset_type=name, status="valid") for name in outcomes],
    )
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)
    patch_import_modules(monkeypatch, "_record_package_reference", record_package_reference)

    await package_import.execute_family_package_import(
        FakeSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root, manifest),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert ran == list(outcomes)
    if recorded_after is None:
        assert recorded == []
    else:
        assert recorded == [(ran[: ran.index(recorded_after) + 1], "GRCh38_no_alt_analysis_set.fasta")]


@pytest.mark.asyncio
async def test_each_dataset_is_timed_and_a_running_one_tells_its_time_left(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    start = datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc)
    clock = {"seconds": 0.0}

    def timer() -> DatasetTimer:
        return DatasetTimer(
            now=lambda: start + timedelta(seconds=clock["seconds"]),
            monotonic=lambda: clock["seconds"],
        )

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return _single_sample_context(), True

    def fake_enabled_dataset_summaries(_validation):
        return [
            FamilyImportDatasetSummary(dataset_type="snv", status="valid"),
            FamilyImportDatasetSummary(dataset_type="repeats_trgt", status="valid"),
        ]

    async def fake_import_dataset(session, *, summary, progress, **_kwargs):
        if summary.dataset_type == "snv":
            # The importer's reports: a tenth of the file read at 10 s, 40 % at 70 s.
            for seconds, bytes_read in ((10, 100), (70, 400)):
                clock["seconds"] = seconds
                await progress(
                    summary.model_copy(
                        update={
                            "status": "running",
                            "summary": {"bytes_read": bytes_read, "bytes_total": 1_000},
                        }
                    )
                )
        clock["seconds"] += 30
        return summary.model_copy(update={"status": "imported"})

    snapshots: list[dict[str, FamilyImportDatasetSummary]] = []

    async def job_progress(_validation, datasets, _logs, _family_id) -> None:
        snapshots.append({dataset.dataset_type: dataset for dataset in datasets})

    patch_import_modules(monkeypatch, "DatasetTimer", timer)
    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        progress=job_progress,
    )

    snv_reports = [
        snapshot["snv"].progress
        for snapshot in snapshots
        if snapshot["snv"].status == "running" and snapshot["snv"].progress is not None
    ]
    assert snv_reports[0].started_at == start
    assert snv_reports[0].seconds_left is None
    # 30 % of the file in the 60 s since the first report, 60 % to go: 120 s.
    assert snv_reports[-1].fraction_read == pytest.approx(0.4)
    assert snv_reports[-1].seconds_left == pytest.approx(120.0)
    assert snv_reports[-1].measured_at == start + timedelta(seconds=70)

    datasets = {dataset.dataset_type: dataset for dataset in result.datasets}
    snv, repeats = datasets["snv"].progress, datasets["repeats_trgt"].progress
    assert snv is not None and repeats is not None
    assert (snv.started_at, snv.finished_at) == (start, start + timedelta(seconds=100))
    assert snv.seconds_left is None
    # A dataset whose importer counts no bytes still has when it ran.
    assert (repeats.started_at, repeats.finished_at) == (
        start + timedelta(seconds=100),
        start + timedelta(seconds=130),
    )
    assert repeats.fraction_read is None


async def _no_clearing(*_args, **_kwargs) -> None:
    return None


class _CommitRollbackSession:
    async def rollback(self) -> None:  # pragma: no cover - trivial
        ...

    async def commit(self) -> None:  # pragma: no cover - trivial
        ...


def _wire_total_failure(monkeypatch: pytest.MonkeyPatch, *, created: bool, deleted: list[str]):
    context = _single_sample_context()

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return context, created

    def fake_enabled_dataset_summaries(_validation):
        return [FamilyImportDatasetSummary(dataset_type="snv", status="valid")]

    async def fake_import_dataset(session, *, summary, **_kwargs):
        raise RuntimeError("ClickHouse insert failed")

    async def fake_delete_family_shell(session, family_context, *_args, **_kwargs):
        deleted.append(family_context.family_uuid)

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)
    patch_import_modules(monkeypatch, "_delete_family_shell", fake_delete_family_shell)
    # The analysis's earlier records are cleared through SQL this session does not model
    # (integration/test_analysis_import_records_cleared.py).
    patch_import_modules(monkeypatch, "clear_analysis_import_records", _no_clearing)


@pytest.mark.asyncio
async def test_total_failure_on_new_family_rolls_back_shell(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A newly-created family whose only dataset fails is reported failed AND its
    partial shell is compensated away (fail-clean)."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    deleted: list[str] = []
    _wire_total_failure(monkeypatch, created=True, deleted=deleted)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert result.completed is False
    assert result.error is not None and "snv" in result.error
    assert deleted == ["family-uuid"], "the new family shell should be compensated away"
    assert any("rolled back the newly-created family shell" in line for line in result.logs)


@pytest.mark.asyncio
async def test_a_new_family_keeps_a_dataset_imported_with_warnings_when_the_rest_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A dataset that ended `warning` imported its data (the rows its input got wrong left
    out, each named in the job's record), so a new family holding it is no empty shell: it is
    kept and flagged with that dataset as imported, not deleted with it."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    deleted: list[str] = []
    flagged: list[dict] = []
    _wire_total_failure(monkeypatch, created=True, deleted=deleted)

    def two_datasets(_validation):
        return [
            FamilyImportDatasetSummary(dataset_type="repeats_trgt", status="valid"),
            FamilyImportDatasetSummary(dataset_type="snv", status="valid"),
        ]

    async def import_dataset(session, *, summary, **_kwargs):
        if summary.dataset_type == "snv":
            raise RuntimeError("ClickHouse insert failed")
        return summary.model_copy(update={"status": "warning"})

    async def fake_flag(session, family_context, **kwargs):
        flagged.append(kwargs)

    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", two_datasets)
    patch_import_modules(monkeypatch, "_import_dataset", import_dataset)
    patch_import_modules(monkeypatch, "_flag_family_import_incomplete", fake_flag)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert result.completed is False
    # A count of `imported` alone would delete the family with the repeats it imported.
    assert deleted == []
    assert [(flag["failed_datasets"], flag["imported_datasets"]) for flag in flagged] == [(["snv"], ["repeats_trgt"])]


@pytest.mark.asyncio
async def test_total_failure_on_existing_family_is_not_rolled_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A total failure on a PRE-EXISTING family is reported failed but the family is
    NOT deleted (compensation only removes shells this import created)."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    deleted: list[str] = []
    _wire_total_failure(monkeypatch, created=False, deleted=deleted)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert result.completed is False
    assert result.error is not None and "snv" in result.error
    assert deleted == [], "a pre-existing family must never be deleted by compensation"


@pytest.mark.asyncio
async def test_a_failed_import_flags_the_family_with_its_import_job(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The import_incomplete flag names the job that holds each dataset's error, so the
    family pages and the signed report can point to it."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    _wire_total_failure(monkeypatch, created=False, deleted=[])
    flagged: list[dict] = []

    async def fake_flag(session, family_context, **kwargs):
        flagged.append(kwargs)

    patch_import_modules(monkeypatch, "_flag_family_import_incomplete", fake_flag)

    await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        job_id="job-uuid",
    )
    # Run outside a job (a script or test): nothing to name.
    await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
    )

    assert [flag["job_id"] for flag in flagged] == ["job-uuid", None]
    assert flagged[0]["failed_datasets"] == ["snv"]


@pytest.mark.asyncio
@pytest.mark.parametrize("created", [False, True])
async def test_the_import_names_who_runs_it_its_package_and_its_job_to_the_phenotypes_it_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, created: bool
) -> None:
    """The phenotypes an import changes are on the family's clinical audit trail as made by the
    user who runs it, naming its package and its job (test_imported_phenotype_audit.py): the
    phenotype dataset, the restore of a failed overwrite and the removal of a family the
    import created are each handed the same import."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    admin = admin_user()
    seen: dict[str, Any] = {}

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return _single_sample_context(), created

    def fake_enabled_dataset_summaries(_validation):
        return [FamilyImportDatasetSummary(dataset_type="snv", status="valid")]

    async def fake_import_dataset(session, *, summary, phenotype_import, **_kwargs):
        # Every dataset is handed the import; the phenotypes' importer is the one that uses it.
        seen["dataset"] = phenotype_import
        raise RuntimeError("injected failure after the dataset was written")

    async def snapshot(*_args, **_kwargs) -> str:
        return "snapshot"

    async def restore_postgres(_session, _snapshot, **kwargs) -> None:
        seen["restore"] = kwargs

    async def delete_shell(_session, _context, user=None, **kwargs) -> None:
        seen["delete_shell"] = {"user": user, **kwargs}

    async def nothing(*_args, **_kwargs) -> None:
        return None

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)
    patch_import_modules(monkeypatch, "snapshot_family_postgres_state", snapshot)
    patch_import_modules(monkeypatch, "snapshot_family_clickhouse_state", snapshot)
    patch_import_modules(monkeypatch, "restore_family_clickhouse_state", nothing)
    patch_import_modules(monkeypatch, "restore_family_postgres_state", restore_postgres)
    patch_import_modules(monkeypatch, "discard_family_clickhouse_snapshot", nothing)
    patch_import_modules(monkeypatch, "_mark_family_import_restoring", nothing)
    patch_import_modules(monkeypatch, "_delete_family_shell", delete_shell)
    patch_import_modules(monkeypatch, "clear_analysis_import_records", _no_clearing)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin,
        conflict_mode="overwrite",
        job_id="job-7",
    )

    assert result.completed is False
    origin = seen["dataset"]
    assert origin == PhenotypeImport(
        user=admin,
        via="package_import",
        source=package_folder_path(package_root),
        job_id="job-7",
    )
    if created:
        # Nothing imported into a family the import created: it goes, with its phenotypes.
        assert seen["delete_shell"] == {"user": admin, "phenotype_import": origin}
        assert "restore" not in seen
    else:
        # A failed overwrite of an existing family: the restore puts its phenotypes back.
        assert seen["restore"] == {"family_identifier": "FAM001", "phenotype_import": origin}
        assert "delete_shell" not in seen


@pytest.mark.asyncio
@pytest.mark.parametrize("created", [False, True])
async def test_an_import_clears_its_analysis_records_after_the_snapshot_before_its_first_dataset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, created: bool
) -> None:
    """What an earlier import of the analysis recorded under its key (its run parameters, each
    sample's sequencing QC and alignment) goes before the first dataset, so a re-import leaves
    none of it shown as current: after the snapshot, so an import that is undone puts it back
    (the SQL: integration/test_analysis_import_records_cleared.py). A family the import created
    has none."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    steps: list[tuple[str, ...]] = []

    async def fake_ensure_family_from_ped(session, **_kwargs):
        return _single_sample_context(), created

    def fake_enabled_dataset_summaries(_validation):
        return [FamilyImportDatasetSummary(dataset_type="snv", status="valid")]

    async def fake_import_dataset(session, *, summary, **_kwargs):
        steps.append(("dataset", summary.dataset_type))
        raise RuntimeError("injected failure after the dataset was written")

    async def snapshot(*_args, **_kwargs) -> str:
        steps.append(("snapshot",))
        return "snapshot"

    async def clear(_session, *, family_uuid: str, analysis: str) -> None:
        steps.append(("clear", family_uuid, analysis))

    async def restore(*_args, **_kwargs) -> None:
        steps.append(("restore",))

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "_import_dataset", fake_import_dataset)
    patch_import_modules(monkeypatch, "snapshot_family_postgres_state", snapshot)
    patch_import_modules(monkeypatch, "snapshot_family_clickhouse_state", snapshot)
    patch_import_modules(monkeypatch, "restore_family_clickhouse_state", restore)
    patch_import_modules(monkeypatch, "restore_family_postgres_state", restore)
    patch_import_modules(monkeypatch, "discard_family_clickhouse_snapshot", _no_clearing)
    patch_import_modules(monkeypatch, "_mark_family_import_restoring", _no_clearing)
    patch_import_modules(monkeypatch, "_delete_family_shell", _no_clearing)
    patch_import_modules(monkeypatch, "clear_analysis_import_records", clear)

    await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        conflict_mode="overwrite",
        job_id="job-7",
    )

    if created:
        assert steps == [("dataset", "snv")]
    else:
        # The package names no analysis: its record's key, `unspecified`.
        assert steps == [
            ("snapshot",),
            ("snapshot",),
            ("clear", "family-uuid", "unspecified"),
            ("dataset", "snv"),
            ("restore",),
            ("restore",),
        ]


@pytest.mark.asyncio
async def test_the_import_job_runs_the_import_under_its_own_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    job_row = {
        "id": "job-uuid",
        "submitted_path": "/data/families/FAM001",
        "project_id": "project-uuid",
        "dry_run": False,
        "requested_by_id": admin_user().id,
        "metadata": {"conflict_mode": "update", "requested_family_id": "FAM001"},
    }

    class _Session:
        async def execute(self, *args, **kwargs):
            return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: job_row))

        async def rollback(self) -> None:  # pragma: no cover - trivial
            ...

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc) -> bool:
            return False

    captured: dict = {}

    async def fake_user(session, user_id):
        # The requester is found by the account's id, never by an e-mail address.
        captured["requester_id"] = user_id
        return admin_user()

    async def fake_execute(session, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            error="Family package import failed for dataset(s): snv",
            family_id="FAM001",
            validation=None,
            datasets=[],
            logs=[],
        )

    async def fake_update_job_progress(session, **kwargs):
        captured.setdefault("final_status", kwargs.get("status"))

    patch_import_modules(monkeypatch, "get_postgres_sessionmaker", lambda: _Session)
    patch_import_modules(monkeypatch, "get_current_user_by_id", fake_user)
    patch_import_modules(monkeypatch, "execute_family_package_import", fake_execute)
    patch_import_modules(monkeypatch, "_update_job_progress", fake_update_job_progress)

    await package_import.run_family_import_job(job_id="job-uuid", worker_id="worker-1")

    assert captured["requester_id"] == admin_user().id
    assert captured["user"].id == admin_user().id
    assert captured["job_id"] == "job-uuid"
    assert captured["conflict_mode"] == "update"
    assert captured["final_status"] == "failed"


def test_resolve_package_path_blocks_escape_outside_root(tmp_path: Path) -> None:
    from fastapi import HTTPException

    root = tmp_path / "PKG"
    (root / "data").mkdir(parents=True)
    (root / "data" / "fam.ped").write_text("ped\n")

    # Legitimate relative paths resolve inside the package root.
    assert (
        family_package_common._resolve_package_path(root, "data/fam.ped")
        == (root / "data" / "fam.ped").resolve()
    )
    assert family_package_common._resolve_package_path(root, None) is None
    assert family_package_common._resolve_package_path(root, "   ") is None

    # A manifest pointing at an absolute host path is rejected (no arbitrary read).
    with pytest.raises(HTTPException) as exc:
        family_package_common._resolve_package_path(root, "/etc/passwd")
    assert exc.value.status_code == 400

    # '..' traversal escaping the root is rejected.
    with pytest.raises(HTTPException) as exc:
        family_package_common._resolve_package_path(root, "../../../../etc/passwd")
    assert exc.value.status_code == 400


def test_resolve_package_path_allows_absolute_inside_root(tmp_path: Path) -> None:
    root = tmp_path / "PKG"
    (root / "sub").mkdir(parents=True)
    target = root / "sub" / "x.vcf"
    target.write_text("##\n")

    # An absolute path that still points inside the package root stays allowed.
    assert family_package_common._resolve_package_path(root, str(target)) == target.resolve()


@pytest.mark.asyncio
async def test_overwrite_import_fails_closed_when_pre_overwrite_snapshot_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When a pre-overwrite snapshot fails, overwrite aborts BEFORE clearing analysis records
    or deleting/writing any dataset so prior clinical data is never destroyed, and puts back the
    package record its registration wrote: the record does not name a delivery whose data was
    never imported."""
    package_root = tmp_path / "FAM001"
    _write_minimal_package(package_root)
    steps: list[str] = []

    async def fake_ensure_family_from_ped(_session, **_kwargs):
        return _single_sample_context(), False

    def fake_enabled_dataset_summaries(_validation):
        return [FamilyImportDatasetSummary(dataset_type="snv", status="valid")]

    async def failing_clickhouse_snapshot(*_args, **_kwargs):
        steps.append("ch_snapshot_fail")
        raise RuntimeError("ClickHouse snapshot timed out")

    async def fake_postgres_snapshot(*_args, **_kwargs):
        steps.append("pg_snapshot")
        return object()

    async def forbidden_clear(*_args, **_kwargs):
        steps.append("clear")
        raise AssertionError("clear_analysis_import_records must not run after snapshot failure")

    async def forbidden_dataset(*_args, **_kwargs):
        steps.append("dataset")
        raise AssertionError("_import_dataset must not run after snapshot failure")

    async def put_back_record(_session, family_uuid: str, record_key: str) -> None:
        steps.append(f"put back {record_key} of {family_uuid}")

    patch_import_modules(monkeypatch, "_ensure_family_from_ped", fake_ensure_family_from_ped)
    patch_import_modules(monkeypatch, "put_back_family_package_record", put_back_record)
    patch_import_modules(monkeypatch, "_enabled_dataset_summaries", fake_enabled_dataset_summaries)
    patch_import_modules(monkeypatch, "snapshot_family_postgres_state", fake_postgres_snapshot)
    patch_import_modules(monkeypatch, "snapshot_family_clickhouse_state", failing_clickhouse_snapshot)
    patch_import_modules(monkeypatch, "clear_analysis_import_records", forbidden_clear)
    patch_import_modules(monkeypatch, "_import_dataset", forbidden_dataset)

    result = await package_import.execute_family_package_import(
        _CommitRollbackSession(),  # type: ignore[arg-type]
        folder_path=package_root,
        manifest_text=kept_manifest(package_root),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        conflict_mode="overwrite",
        job_id="job-99",
    )

    assert result.completed is False
    assert result.error is not None and "snapshot" in result.error.lower()
    assert steps == ["pg_snapshot", "ch_snapshot_fail", "put back unspecified of family-uuid"]
