"""Discovery, validation and import of the PGT pipeline's (nf-cmgg/copgtm) package layout.

The pipeline writes one folder per tool: its PED under ``ped/``, the QDNAseq bins under
``qdnaseq/``, a trio VCF per embryo under ``split_trio/filter_trio/`` (the APCAD input),
the SHAPEIT5-phased family VCF under ``phasing/shapeit_filter/``, and its QC per tool
(Picard ADO/ADI, RTG Tools concordance, mean coverage, KING, ngs-bits, Qualimap). Its PED
gives the embryos a sex and lacks the index, so CoGA reads the family's own PED at the top of
the folder instead: the couple, the embryos (``role=embryo``) and the index, a relative linked
through a parent by a ``related_to=`` column. These tests pin what makes such a package import:
the roles and the index, the file patterns, the QC parsers and the importers that read them.

Every identifier and number here is synthetic.
"""

from __future__ import annotations

import gzip
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pysam
import pytest

from backend.tests._event_loop_probe import LoopProbe
import yaml

from backend.app.core.config import settings
from backend.app.schemas import (
    FamilyImportDatasetSummary,
    FamilyMemberOut,
    FamilyOut,
    FamilyPackageManifestBuildRequest,
)
from backend.app.services import (
    family_package_dataset_job,
    family_package_datasets_mito,
    family_package_datasets_pgt_nipt,
    family_package_datasets_qc,
    family_package_datasets_small_variants,
    family_package_discovery,
    family_package_patterns,
)
from backend.app.services import family_package_raw_files
from backend.app.services import family_package_pgt, family_package_source
from backend.app.services import (
    family_package_apcad,
    family_package_track_readers,
    family_package_tracks,
    family_package_validation,
)
from backend.app.services import metadata_service, qc_threshold_service
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_package_common import (
    FamilyPackageBundle,
    ManifestDataset,
    ManifestIndication,
    ManifestIndicationStatuses,
    PackageManifest,
    ParsedPed,
)
from backend.app.services.family_package_dataset_job import DatasetImportJob
from backend.app.services.family_indications import IndicationMember
from backend.app.services.family_package_provenance import _package_relationships
from backend.app.services.haplotype_pedigree import build_pedigree, member_places
from backend.app.services.family_package_manifest import (
    _manifest_added_ped_rows,
    _manifest_member_overrides,
    _manifest_relationship_issues,
    _manifest_relationships,
    _parse_ped_text_strict,
    _ped_members_for_import,
    ped_member_entries,
    ped_relatives,
)
from backend.app.services.family_package_pgt_metadata import _manifest_indication_statuses
from backend.app.services.family_package_roi import _indication_members
from backend.app.services.family_package_qc import (
    parse_ado_adi_text,
    parse_haplotype_origin_text,
    parse_king_kin0_text,
    parse_ngsbits_sample_gender_text,
    parse_pipeline_params,
    parse_qualimap_genome_results_text,
    parse_sample_value_csv,
)
from backend.app.services.qc_threshold_service import evaluate_sequencing_qc
from backend.tests._package_dataset_fakes import patch_dataset_modules


FAMILY = "PGT01"
FATHER, MOTHER, INDEX = "FATHER1", "MOTHER1", "INDEX1"
EMBRYOS = ("EMB1", "EMB2")
SAMPLES = (FATHER, MOTHER, *EMBRYOS, INDEX)
# The couple and the embryos of the family's PED (``<family>.ped``) as Discover names them under
# ``family.add_members``, before the index: the import reads no PED.
PED_MEMBERS = [
    {"sample_id": FATHER, "sex": "male"},
    {"sample_id": MOTHER, "sex": "female"},
    {"sample_id": "EMB1", "sex": "male", "father": FATHER, "mother": MOTHER, "role": "embryo"},
    {"sample_id": "EMB2", "sex": "female", "father": FATHER, "mother": MOTHER, "role": "embryo"},
]
GRANDPARENTS = ("GRANDPA1", "GRANDMA1")


@pytest.fixture(autouse=True)
def _authorize_tmp_import_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])


def _write(path: Path, content: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.name.endswith(".gz"):
        path.write_bytes(gzip.compress(content.encode("utf-8")))
    else:
        path.write_text(content, encoding="utf-8")
    return path


TRIO_VCF = (
    "##fileformat=VCFv4.2\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tFATHER1\tMOTHER1\t{embryo}\n"
    # Opposite homozygous parents, the alternate allele from the mother.
    "chr1\t100\t.\tA\tG\t50\tPASS\t.\tGT:AD\t0|0:.\t1|1:.\t0/1:6,4\n"
    # Opposite homozygous parents, the alternate allele from the father.
    "chr1\t200\t.\tC\tT\t50\tPASS\t.\tGT:AD\t1|1:.\t0|0:.\t0/1:3,7\n"
    # Both parents carry it: no parental origin.
    "chr1\t300\t.\tG\tA\t50\tPASS\t.\tGT:AD\t0|1:.\t1|1:.\t1/1:0,9\n"
    # The parents were not imputed here, and the embryo has no depth: skipped.
    "chr2\t400\t.\tT\tC\t50\tPASS\t.\tGT:AD\t./.:.\t./.:.\t0/0:0,0\n"
)

QUALIMAP = """BamQC report
-----------------------------------
>>>>>>> Globals
     number of reads = 1,000,000
     number of mapped reads = 990,000 (99.00%)
     number of duplicated reads (flagged) = 50,000
>>>>>>> Insert size
     median insert size = 350
>>>>>>> Mapping quality
     mean mapping quality = 40.5
>>>>>>> ACTG content
     GC percentage = 41.2%
>>>>>>> Mismatches and indels
    general error rate = 0.0071
>>>>>>> Coverage
     mean coverageData = 9.5X
     std coverageData = 20.1X
"""


def _family_ped_rows(index: str) -> list[str]:
    """The family's PED: the couple, their embryos (``role=embryo``, with the sex ngs-bits read)
    and the index as ``index`` says: ``relative`` (no parents, ``related_to=`` the mother),
    ``child`` (the couple's child), ``aunt`` (the mother's sister, under the mother's parents,
    who are in the PED to link her), ``unlinked`` (no parents, no ``related_to``) or ``absent``."""
    grandparents = GRANDPARENTS if index == "aunt" else ("0", "0")
    rows = [
        f"{FAMILY}\t{FATHER}\t0\t0\t1\t-9",
        f"{FAMILY}\t{MOTHER}\t{grandparents[0]}\t{grandparents[1]}\t2\t-9",
        f"{FAMILY}\tEMB1\t{FATHER}\t{MOTHER}\t1\t-9\trole=embryo",
        f"{FAMILY}\tEMB2\t{FATHER}\t{MOTHER}\t2\t-9\trole=embryo",
    ]
    if index == "aunt":
        rows += [f"{FAMILY}\t{GRANDPARENTS[0]}\t0\t0\t1\t-9", f"{FAMILY}\t{GRANDPARENTS[1]}\t0\t0\t2\t-9"]
    index_rows = {
        "relative": f"{FAMILY}\t{INDEX}\t0\t0\t2\t-9\trelated_to={MOTHER}",
        "child": f"{FAMILY}\t{INDEX}\t{FATHER}\t{MOTHER}\t2\t-9",
        "aunt": f"{FAMILY}\t{INDEX}\t{GRANDPARENTS[0]}\t{GRANDPARENTS[1]}\t2\t-9",
        "unlinked": f"{FAMILY}\t{INDEX}\t0\t0\t2\t-9",
    }
    if index in index_rows:
        rows.append(index_rows[index])
    return rows


def _write_copgtm_package(root: Path, *, index: str = "relative", family_ped: bool = True) -> Path:
    """A minimal nf-cmgg/copgtm output folder: a couple, two embryos and an index, and, with
    ``family_ped``, the family's PED at its top (:func:`_family_ped_rows`, ``index`` as it says).
    The pipeline's own PED (``ped/combined.ped``: the couple and the embryos, with their sex),
    its samplesheet and its pedigree table are there as the pipeline writes them; Discover reads
    none of them."""
    _write(
        root / "ped/combined.ped",
        f"{FAMILY}\t{FATHER}\t0\t0\t1\t-9\n"
        f"{FAMILY}\t{MOTHER}\t0\t0\t2\t-9\n"
        f"{FAMILY}\tEMB1\t{FATHER}\t{MOTHER}\t1\t-9\n"
        f"{FAMILY}\tEMB2\t{FATHER}\t{MOTHER}\t2\t-9\n",
    )
    if family_ped:
        _write(root / f"{FAMILY}.ped", "\n".join(_family_ped_rows(index)) + "\n")
    _write(
        root / "dashboard/samplesheet.csv",
        "id,fam,role,alignment,alignment_index,vcf,tbi\n"
        + "".join(
            f"{sample},{FAMILY},{role},/hpc/{sample}.bam,/hpc/{sample}.bam.bai,/hpc/{sample}.vcf.gz,/hpc/{sample}.vcf.gz.tbi\n"
            for sample, role in (
                ("EMB1", "embryo"),
                ("EMB2", "embryo"),
                (MOTHER, "mother"),
                (FATHER, "father"),
                (INDEX, "index"),
            )
        ),
    )
    _write(
        root / "dashboard/pedigree.csv",
        "fam,father_id,mother_id,index_id,embryo_id\n"
        + "".join(f"{FAMILY},{FATHER},{MOTHER},{INDEX},{embryo}\n" for embryo in EMBRYOS),
    )
    for sample in SAMPLES:
        _write(
            root / f"qdnaseq/{sample}_cnv.csv",
            '"","chr","start","end","position","copynumber","segmented"\n'
            '"1:1-500000","1",1,500000,250000.5,0.05,0.01\n'
            '"1:500001-1000000","1",500001,1000000,750000.5,NA,NA\n',
        )
        _write(root / f"mean/{sample}_coverage.csv", f"{sample},{1.0 if sample in (FATHER, MOTHER, INDEX) else 9.5}\n")
        sex = "male" if sample in (FATHER, "EMB1") else "female"
        _write(
            root / f"ngsbits/{sample}.tsv",
            "#file\tgender\treads_chry\treads_chrx\tratio_chry_chrx\n"
            f"{sample}.bam\t{sex}\t{100 if sex == 'male' else 1}\t1000\t{0.1 if sex == 'male' else 0.001}\n",
        )
        _write(root / f"qualimap/{sample}/genome_results.txt", QUALIMAP)
        _write(root / f"qualimap/{sample}/qualimapReport.html", "<html></html>")
        _write(root / f"cram/{sample}.cram")
        _write(root / f"cram/{sample}.cram.crai")
    for embryo in EMBRYOS:
        _write(root / f"split_trio/filter_trio/{embryo}.trio_filtered.vcf.gz", TRIO_VCF.format(embryo=embryo))
        _write(root / f"split_trio/filter_trio/{embryo}.trio_filtered.vcf.gz.tbi")
        # The embryo-only extract is an intermediate the import does not read.
        _write(root / f"split_trio/extract_embryo/{embryo}.embryo_extracted.vcf.gz")
        # The pipeline draws its PCF segmentation in a plot; CoGA reads only a PCF table.
        _write(root / f"apcad/{embryo}_pcf_apcad_plot.html", "<html></html>")
    _write(
        root / f"phasing/shapeit_filter/{FAMILY}_shapeit_rephased_final.vcf.gz",
        "##fileformat=VCFv4.2\n##source=SHAPEIT5 phase_common\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
        + "\t".join((INDEX, FATHER, MOTHER, *EMBRYOS))
        + "\nchr1\t100\t.\tA\tG\t.\t.\t.\tGT\t0|1\t0|0\t0|1\t0|1\t0|0\n",
    )
    _write(root / f"phasing/shapeit_filter/{FAMILY}_shapeit_rephased_final.vcf.gz.tbi")
    _write(
        root / f"phasing/haplotype_origin/{MOTHER}_affected_normal_haplotype.csv",
        '"haplotype","affected","normal"\n"H1",0,500\n"H2",400,0\n',
    )
    _write(
        root / f"phasing/haplotype_origin/{MOTHER}_haplotype_conclusion.txt",
        f"{MOTHER}: H1 is normal haplotype and H2 is affected haplotype.\n",
    )
    _write(
        root / f"picard/{FAMILY}_ADO_ADI.csv",
        "FAMILY_ID,OFFSPRING,ADO,ADI\n" f"{FAMILY},EMB1,15.5,3.25\n" f"{FAMILY},EMB2,18.0,2.75\n",
    )
    _write(root / f"rtgtools/{FAMILY}_cohort_concordance.csv", "EMB1,33.5\nEMB2,30.25\n")
    _write(root / f"rtgtools/{FAMILY}_imputed_concordance.csv", "EMB1,98.5\nEMB2,97.75\n")
    _write(
        root / f"king/{FAMILY}.kin0",
        "FID1\tID1\tFID2\tID2\tN_SNP\tHetHet\tIBS0\tKinship\n"
        f"{INDEX}\t{INDEX}\t{FATHER}\t{FATHER}\t5000\t0.0120\t0.0060\t-0.0100\n"
        f"{INDEX}\t{INDEX}\t{MOTHER}\t{MOTHER}\t5000\t0.0170\t0.0002\t0.2400\n"
        f"{FATHER}\t{FATHER}\tEMB1\tEMB1\t5000\t0.0170\t0.0001\t0.2370\n",
    )
    _write(
        root / "pipeline_info/params_2026-01-01_10-00-00.json",
        '{"affected_parent": "OLD", "roi": "chr1:1-2"}',
    )
    _write(
        root / "pipeline_info/params_2026-01-02_10-00-00.json",
        '{"affected_parent": "MOTHER1", "roi": "chr7:1000-2000", "bin_size": 500, '
        '"apcad_imputation": true, "cohort_vcf": "/hpc/user/joint_germline.vcf.gz", '
        '"outdir": "/hpc/user/out"}',
    )
    _write(
        root / "pipeline_info/copgtm_software_mqc_versions.yml",
        "QDNASEQ:\n  QDNAseq: 1.46.0\nSHAPEIT5_PHASECOMMON:\n  shapeit5: 5.1.1\nWorkflow:\n  nf-cmgg/copgtm: v1.0.0dev\n",
    )
    # The dashboard keeps copies of the results; discovery must not pick them up.
    _write(root / "dashboard/results/qdnaseq/EMB1_cnv.csv")
    return root


def _discover(root: Path) -> Any:
    return family_package_discovery.discover_family_package_manifest(
        FamilyPackageManifestBuildRequest(folder_path=str(root))
    )


def _validated(root: Path, manifest: str | dict[str, Any] | None = None) -> tuple[Any, FamilyPackageBundle | None]:
    """The validation of the package at ``root`` and its bundle, read with ``manifest`` as the
    manifest CoGA keeps for its import: Discover's draft when None."""
    if manifest is None:
        manifest = _discover(root).manifest_yaml
    text = manifest if isinstance(manifest, str) else yaml.safe_dump(manifest)
    return family_package_validation.load_validated_family_package(root, manifest_text=text)


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------


def test_discovery_reads_the_copgtm_layout(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)

    result = _discover(root)

    assert result.valid is True, result.errors
    # The family's PED at the top of the folder, not the pipeline's in ped/.
    assert result.ped_path == f"{FAMILY}.ped"
    assert result.sample_ids == [FATHER, MOTHER, *EMBRYOS, INDEX]
    manifest = yaml.safe_load(result.manifest_yaml)
    # Indication 1: the run's region, the parent it traced and its index; the run does not say
    # under which inheritance model, which decides their statuses.
    assert manifest["indications"] == [{"roi": "chr7:1000-2000", "affected_parents": [MOTHER], "indexes": [INDEX]}]
    assert "metadata" not in manifest
    assert manifest["family"] == {
        "add_members": [*PED_MEMBERS, {"sample_id": INDEX, "sex": "female", "role": "relative"}],
        # The PED's related_to column: a relative of unknown degree on the mother's side.
        "relationships": {"relatives": [{"member": INDEX, "related_to": [MOTHER]}]},
    }
    datasets = manifest["datasets"]
    assert datasets["qdnaseq"]["per_sample"]["EMB1"] == {
        "bins": "qdnaseq/EMB1_cnv.csv",
        "segments": "qdnaseq/EMB1_cnv.csv",
    }
    assert set(datasets["qdnaseq"]["per_sample"]) == set(SAMPLES)
    # Only the embryos have a trio VCF; the extracted embryo VCF is not the APCAD input.
    assert datasets["apcad"]["per_sample"] == {
        embryo: {
            "vcf": f"split_trio/filter_trio/{embryo}.trio_filtered.vcf.gz",
            "index": f"split_trio/filter_trio/{embryo}.trio_filtered.vcf.gz.tbi",
        }
        for embryo in EMBRYOS
    }
    assert datasets["haplotypes"] == {
        "enabled": True,
        "family_vcf": f"phasing/shapeit_filter/{FAMILY}_shapeit_rephased_final.vcf.gz",
        "source_format": "glimpse2",
        "index": f"phasing/shapeit_filter/{FAMILY}_shapeit_rephased_final.vcf.gz.tbi",
        "haplotype_origin": f"phasing/haplotype_origin/{MOTHER}_affected_normal_haplotype.csv",
        "haplotype_conclusion": f"phasing/haplotype_origin/{MOTHER}_haplotype_conclusion.txt",
    }
    qc = datasets["qc"]
    assert qc["per_sample"][INDEX] == {
        "report": f"qualimap/{INDEX}/qualimapReport.html",
        "qualimap_summary": f"qualimap/{INDEX}/genome_results.txt",
        "mean_coverage": f"mean/{INDEX}_coverage.csv",
        "sex_check": f"ngsbits/{INDEX}.tsv",
    }
    assert {key: qc[key] for key in ("ado_adi", "concordance", "imputed_concordance", "kinship")} == {
        "ado_adi": f"picard/{FAMILY}_ADO_ADI.csv",
        "concordance": f"rtgtools/{FAMILY}_cohort_concordance.csv",
        "imputed_concordance": f"rtgtools/{FAMILY}_imputed_concordance.csv",
        "kinship": f"king/{FAMILY}.kin0",
    }
    assert datasets["alignments"]["per_sample"]["EMB2"] == {
        "file": "cram/EMB2.cram",
        "index": "cram/EMB2.cram.crai",
    }
    # The newest run's parameters; the versions file named after the pipeline.
    assert datasets["pipeline_info"]["params"] == "pipeline_info/params_2026-01-02_10-00-00.json"
    assert datasets["pipeline_info"]["versions"] == "pipeline_info/copgtm_software_mqc_versions.yml"
    assert "dashboard/results" not in result.manifest_yaml


def test_a_pgt_package_names_its_newest_run_records_as_its_region_comes_from_them(tmp_path: Path) -> None:
    # The region and the traced parent are read from the newest params: the run records the
    # draft names are the newest too, even when only an earlier run's report says it completed.
    root = _write_copgtm_package(tmp_path / FAMILY)
    for stamp, verdict in (("2026-01-01_10-00-00", "successfully"), ("2026-01-02_10-00-00", "unsuccessfully")):
        _write(
            root / f"pipeline_info/execution_report_{stamp}.html",
            f"<html><h4>Workflow execution completed {verdict}!</h4></html>",
        )

    manifest = yaml.safe_load(_discover(root).manifest_yaml)

    assert manifest["indications"][0]["roi"] == "chr7:1000-2000"
    assert manifest["datasets"]["pipeline_info"]["params"] == "pipeline_info/params_2026-01-02_10-00-00.json"
    assert (
        manifest["datasets"]["pipeline_info"]["execution_report"]
        == "pipeline_info/execution_report_2026-01-02_10-00-00.html"
    )


def test_pcf_segments_are_read_from_the_pcf_table_and_not_from_the_plot(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)

    plot_only = yaml.safe_load(_discover(root).manifest_yaml)["datasets"]
    assert not plot_only.get("pcf", {}).get("enabled")

    pcf_table = '"","sampleID","chrom","arm","start.pos","end.pos","n.probes","mean"\n"1","EMB1","7","p",1000,2000,12,0.5\n'
    _write(root / "apcad/EMB1_pcf_mat_data.csv", pcf_table)
    _write(root / "apcad/EMB1_pcf_pat_data.csv", pcf_table)

    datasets = yaml.safe_load(_discover(root).manifest_yaml)["datasets"]
    assert datasets["pcf"]["enabled"] is True
    assert datasets["pcf"]["per_sample"] == {
        "EMB1": {"maternal": "apcad/EMB1_pcf_mat_data.csv", "paternal": "apcad/EMB1_pcf_pat_data.csv"}
    }


def test_discovery_says_how_it_reads_the_index(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)

    warnings = {warning.code: warning for warning in _discover(root).warnings}

    index_warning = warnings["pgt_index"]
    assert index_warning.sample_id == INDEX
    assert f"Index {INDEX} is a relative linked through {MOTHER} by an unknown degree (related_to)" in index_warning.message
    assert "recorded as an index of indication 1" in index_warning.message
    affected = warnings["pgt_affected_parent"]
    assert affected.sample_id == MOTHER
    assert "pipeline_info/params_2026-01-02_10-00-00.json" in affected.message


def test_discovery_reads_the_couples_child_as_the_proband_and_the_index(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY, index="child")

    result = _discover(root)

    manifest = yaml.safe_load(result.manifest_yaml)
    assert manifest["family"] == {
        "add_members": [
            *PED_MEMBERS,
            {"sample_id": INDEX, "sex": "female", "father": FATHER, "mother": MOTHER, "role": "proband"},
        ],
    }
    assert manifest["indications"][0]["indexes"] == [INDEX]
    index_warning = next(warning for warning in result.warnings if warning.code == "pgt_index")
    assert f"Index {INDEX} is the couple's child, as proband" in index_warning.message

    # The pedigree the import reads holds it as their child.
    validation, bundle = _validated(root, result.manifest_yaml)
    assert validation.valid is True, validation.errors
    assert bundle is not None
    assert f"{FAMILY} {INDEX} {FATHER} {MOTHER} 2 0 role=proband" in bundle.ped.text
    members = {
        member["sample_id"]: member
        for member in _ped_members_for_import(
            bundle.ped, member_overrides=_manifest_member_overrides(bundle.manifest)
        )
    }
    assert (members[INDEX]["role"], members[INDEX]["father_id"], members[INDEX]["mother_id"]) == (
        "proband",
        FATHER,
        MOTHER,
    )


def test_the_roles_and_statuses_the_ped_gives_are_the_drafts(tmp_path: Path) -> None:
    # The laboratory's PED before the analysis: the roles, the affected proband, the carrier
    # parents, and the embryos of unknown sex.
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(
        root / f"{FAMILY}.ped",
        f"{FAMILY}\t{FATHER}\t0\t0\t1\t-9\trole=father\tcarrier=1\n"
        f"{FAMILY}\t{MOTHER}\t0\t0\t2\t-9\trole=mother\tcarrier=1\n"
        f"{FAMILY}\t{INDEX}\t{FATHER}\t{MOTHER}\t1\t2\trole=proband\n"
        + "".join(f"{FAMILY}\t{embryo}\t{FATHER}\t{MOTHER}\t0\t-9\trole=embryo\n" for embryo in EMBRYOS),
    )

    result = _discover(root)

    manifest = yaml.safe_load(result.manifest_yaml)
    assert manifest["family"] == {
        "add_members": [
            {"sample_id": FATHER, "sex": "male", "role": "father"},
            {"sample_id": MOTHER, "sex": "female", "role": "mother"},
            {"sample_id": INDEX, "sex": "male", "father": FATHER, "mother": MOTHER, "clinical_status": "affected", "role": "proband"},
            *(
                {"sample_id": embryo, "sex": "unknown", "father": FATHER, "mother": MOTHER, "role": "embryo"}
                for embryo in EMBRYOS
            ),
        ],
        "members": {FATHER: {"carrier_status": "carrier"}, MOTHER: {"carrier_status": "carrier"}},
    }
    assert manifest["indications"] == [{"roi": "chr7:1000-2000", "affected_parents": [MOTHER], "indexes": [INDEX]}]
    # Under AR the recorded statuses are what the model asks: nothing is derived, nothing conflicts.
    manifest["indications"][0]["inheritance_model"] = "AR"
    validation, _bundle = _validated(root, manifest)
    assert validation.valid is True, validation.errors
    assert [warning.code for warning in validation.warnings if warning.code.startswith("pgt_")] == []


def test_the_couples_child_of_unknown_sex_named_proband_is_the_index_not_an_embryo(tmp_path: Path) -> None:
    # ngs-bits could not read the index's sex (sex 0) and its status is not known (-9): without a
    # role it would read as an embryo, but the role the PED gives wins.
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(
        root / f"{FAMILY}.ped",
        f"{FAMILY}\t{FATHER}\t0\t0\t1\t-9\trole=father\n"
        f"{FAMILY}\t{MOTHER}\t0\t0\t2\t-9\trole=mother\tcarrier=1\n"
        f"{FAMILY}\t{INDEX}\t{FATHER}\t{MOTHER}\t0\t-9\trole=proband\n"
        + "".join(f"{FAMILY}\t{embryo}\t{FATHER}\t{MOTHER}\t0\t-9\trole=embryo\n" for embryo in EMBRYOS),
    )

    result = _discover(root)

    manifest = yaml.safe_load(result.manifest_yaml)
    index = next(entry for entry in manifest["family"]["add_members"] if entry["sample_id"] == INDEX)
    assert index["role"] == "proband"
    assert manifest["indications"][0]["indexes"] == [INDEX]
    assert any(warning.code == "pgt_index" and warning.sample_id == INDEX for warning in result.warnings)
    ped, errors = _parse_ped_text_strict((root / f"{FAMILY}.ped").read_text(encoding="utf-8"))
    assert ped is not None and errors == []
    assert family_package_pgt._ped_embryo_sample_ids(ped) == set(EMBRYOS)


def test_an_index_under_other_parents_in_the_ped_is_a_relative_linked_through_them(tmp_path: Path) -> None:
    # The affected mother's sister, under the grandparents: linked by the PED, not the couple's
    # child. The grandparents are in the PED to link her, and are no index.
    root = _write_copgtm_package(tmp_path / FAMILY, index="aunt")

    result = _discover(root)

    manifest = yaml.safe_load(result.manifest_yaml)
    index = next(entry for entry in manifest["family"]["add_members"] if entry["sample_id"] == INDEX)
    assert (index["role"], index["father"], index["mother"]) == ("relative", *GRANDPARENTS)
    assert "relationships" not in manifest["family"]
    assert manifest["indications"][0]["indexes"] == [INDEX]
    assert "pgt_index_unlinked" not in {warning.code for warning in result.warnings}


def test_an_index_the_ped_links_to_no_one_is_warned_about(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY, index="unlinked")

    result = _discover(root)

    family = yaml.safe_load(result.manifest_yaml)["family"]
    assert family["add_members"][-1] == {"sample_id": INDEX, "sex": "female", "role": "relative"}
    assert "relationships" not in family
    unlinked = next(warning for warning in result.warnings if warning.code == "pgt_index_unlinked")
    assert unlinked.sample_id == INDEX
    assert "related_to=<the parent's ID>" in unlinked.message


def test_discovery_reads_no_samplesheet_and_no_kinship_for_the_pedigree(tmp_path: Path) -> None:
    # The samplesheet names another embryo, and KING finds the index first-degree to both
    # parents: the family's PED alone says who is who.
    root = _write_copgtm_package(tmp_path / FAMILY)
    sheet = root / "dashboard/samplesheet.csv"
    sheet.write_text(sheet.read_text(encoding="utf-8") + f"EMB9,{FAMILY},embryo,,,,\n", encoding="utf-8")
    _write(
        root / f"king/{FAMILY}.kin0",
        "FID1\tID1\tFID2\tID2\tN_SNP\tHetHet\tIBS0\tKinship\n"
        f"{INDEX}\t{INDEX}\t{FATHER}\t{FATHER}\t5000\t0.0170\t0.0002\t0.24\n"
        f"{INDEX}\t{INDEX}\t{MOTHER}\t{MOTHER}\t5000\t0.0170\t0.0002\t0.25\n",
    )

    result = _discover(root)

    assert result.sample_ids == [FATHER, MOTHER, *EMBRYOS, INDEX]
    family = yaml.safe_load(result.manifest_yaml)["family"]
    assert family["add_members"][-1] == {"sample_id": INDEX, "sex": "female", "role": "relative"}
    assert family["relationships"] == {"relatives": [{"member": INDEX, "related_to": [MOTHER]}]}


def test_the_pipelines_own_ped_is_not_read(tmp_path: Path) -> None:
    # Only ped/combined.ped: it lacks the index and gives the embryos a sex.
    root = _write_copgtm_package(tmp_path / FAMILY, family_ped=False)

    result = _discover(root)

    assert result.valid is False
    missing = next(error for error in result.errors if error.code == "ped_file_missing")
    assert "the PED in ped/ is the pipeline's working copy and is not read" in missing.message
    assert f"at the top of the folder as {FAMILY}.ped" in missing.message


def test_a_related_to_column_links_a_member_by_an_unknown_degree() -> None:
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9\n"
        f"{FAMILY} {MOTHER} 0 0 2 -9\n"
        f"{FAMILY} {INDEX} 0 0 2 2 related_to={MOTHER},{FATHER}\n"
        f"{FAMILY} INDEX2 0 0 1 2 role=proband Related-To={MOTHER}\n"
    )
    assert ped is not None and errors == []

    entries, _carriers = ped_member_entries(ped)

    roles = {entry["sample_id"]: entry.get("role") for entry in entries}
    # Without a role in the PED it is a relative; a role it gives wins.
    assert (roles[INDEX], roles["INDEX2"]) == ("relative", "proband")
    assert ped_relatives(ped) == [
        {"member": INDEX, "related_to": [MOTHER, FATHER]},
        {"member": "INDEX2", "related_to": [MOTHER]},
    ]


def test_a_line_break_in_a_name_cannot_forge_a_log_line(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    # The PGT reader logs a package file it cannot read, such as the run's newest parameters,
    # found by listing the folder. A line break in that file's name must not start a new log
    # line: the line names the file by its kind, never by its path.
    root = _write_copgtm_package(tmp_path / FAMILY)
    (root / "pipeline_info/params_2026-12-31\nERROR forged entry.json").write_bytes(b"\xff not UTF-8")
    forged = f"{FAMILY}\nERROR forged entry"

    with caplog.at_level(logging.WARNING, logger=family_package_pgt.__name__):
        assert family_package_pgt.pgt_run_context(root, sample_ids=[], parent_ids=set()) == (None, None, [])
        # Discover refuses a family ID with a line break before it reads any file named after
        # it (test_family_package_identifiers.py), so it logs nothing here.
        out = family_package_discovery.discover_family_package_manifest(
            FamilyPackageManifestBuildRequest(folder_path=str(root), family_id=forged)
        )

    assert [issue.code for issue in out.errors] == ["family_id_invalid"]
    messages = [record.getMessage() for record in caplog.records if record.name == family_package_pgt.__name__]
    # One line, naming the file by its kind and not its name.
    assert messages == ["Could not read the package's Pipeline params file"]


@pytest.mark.parametrize(
    ("relatives", "expected"),
    [
        ([{"member": INDEX, "related_to": [INDEX]}], ("manifest_relative_link_invalid", INDEX)),
        # A member and its parent in the PED.
        ([{"member": "EMB1", "related_to": MOTHER}], ("manifest_relative_link_invalid", "EMB1")),
        ([{"member": INDEX, "related_to": ["NOBODY"]}], ("manifest_relationship_unknown_member", "NOBODY")),
        # The couple: the import records the parents of a child as one.
        ([{"member": FATHER, "related_to": MOTHER}], ("manifest_relative_link_invalid", FATHER)),
        # The same pair twice, either way round.
        (
            [{"member": INDEX, "related_to": MOTHER}, {"member": MOTHER, "related_to": INDEX}],
            ("manifest_relative_link_invalid", MOTHER),
        ),
    ],
)
def test_a_relative_link_must_add_to_what_the_family_records(
    relatives: list[dict[str, Any]], expected: tuple[str, str]
) -> None:
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9\n"
        f"{FAMILY} {MOTHER} 0 0 2 -9\n"
        f"{FAMILY} EMB1 {FATHER} {MOTHER} 1 -9\n"
        f"{FAMILY} {INDEX} 0 0 2 -9\n"
    )
    assert ped is not None and errors == []
    manifest = _manifest_with_family({"relationships": {"relatives": relatives}})

    issues = _manifest_relationship_issues(manifest, set(ped.sample_ids), ped)

    assert [(issue.code, issue.sample_id) for issue in issues] == [expected]


def test_package_list_finds_a_folder_whose_ped_is_in_its_ped_folder(tmp_path: Path) -> None:
    # Listed, so that adding it by hand says the family's PED is missing at the top.
    _write_copgtm_package(tmp_path / FAMILY, family_ped=False)

    packages = family_package_source.scan_family_import_packages()

    assert [(package["name"], package["has_ped"]) for package in packages] == [(FAMILY, True)]


def test_every_file_role_discovery_writes_leaves_a_provenance_record() -> None:
    # A role missing from the provenance allowlist imports its file without a
    # raw_import_files row, so the traceability record would not name it.
    roles = {
        role
        for dataset in family_package_patterns.DATASET_PATTERNS.values()
        for role in dataset
        # Pattern lists, not manifest keys: discovery writes what they find as `vcf` and
        # `index`, the pipeline's APCAD table as `file` and its segregation table as
        # `segregation`.
        if role not in {"sample_vcf", "sample_index", "parental_table", "segregation_table"}
    }

    assert roles - family_package_raw_files._PROVENANCE_PATH_KEYS == set()
    # A mito entry read from the mtDNA-Server table names it as `table`, and an embryo's
    # APCAD entry its segregation table as `segregation`.
    assert {"table", "segregation"} <= family_package_raw_files._PROVENANCE_PATH_KEYS


# ---------------------------------------------------------------------------
# Validation and the added index
# ---------------------------------------------------------------------------


def test_the_discovered_manifest_validates_with_the_index_as_a_member(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)

    validation, bundle = _validated(root)

    assert validation.valid is True, validation.errors
    assert validation.sample_ids == [FATHER, MOTHER, *EMBRYOS, INDEX]
    assert bundle is not None and bundle.manifest.indications[0].roi == "chr7:1000-2000"
    statuses = {summary.dataset_type: summary.status for summary in validation.datasets}
    for dataset_type in ("qdnaseq", "apcad", "haplotypes", "qc", "alignments", "pipeline_info"):
        assert statuses[dataset_type] == "valid", dataset_type
    assert bundle is not None
    members = {
        member["sample_id"]: member
        for member in _ped_members_for_import(
            bundle.ped, member_overrides=_manifest_member_overrides(bundle.manifest)
        )
    }
    assert {sample_id: member["role"] for sample_id, member in members.items()} == {
        FATHER: "father",
        MOTHER: "mother",
        "EMB1": "embryo",
        "EMB2": "embryo",
        INDEX: "relative",
    }
    assert (members[INDEX]["sex"], members[INDEX]["father_id"], members[INDEX]["mother_id"]) == (
        "female",
        None,
        None,
    )
    # The family's stored pedigree holds the added member like any other.
    assert f"{FAMILY} {INDEX} 0 0 2 0 role=relative" in bundle.ped.text
    # ... and the family gets the proposed link to the mother.
    assert [
        (relationship["relationship_type"], relationship["sample_id_a"], relationship["sample_id_b"])
        for relationship in _manifest_relationships(bundle.manifest)
    ] == [("relative", MOTHER, INDEX)]


def test_a_package_that_names_the_embryos_parents_as_consanguineous_relates_them() -> None:
    members = [
        {"sample_id": FATHER}, {"sample_id": MOTHER}, {"sample_id": "EMB1", "father_id": FATHER, "mother_id": MOTHER},
    ]
    couple = {"partners": [MOTHER, FATHER], "context": "consanguineous"}
    bundle = SimpleNamespace(manifest=_manifest_with_family({"relationships": {"couples": [couple]}}))
    links = _package_relationships(bundle, members)  # type: ignore[arg-type]
    assert [link["metadata"] for link in links if link["relationship_type"] == "couple"] == [
        {"has_children": True, "context": "consanguineous"}
    ]
    rows = [{"sample_id": FATHER, "role": "father"}, {"sample_id": MOTHER, "role": "mother"}, {"sample_id": "EMB1", "role": "embryo"}]
    places = member_places(build_pedigree(rows, links))
    assert (places[FATHER]["parents_related"], places[MOTHER]["parents_related"]) == ("any", "any")


def test_a_phased_vcf_sample_the_family_lacks_fails_validation_before_anything_is_written(
    tmp_path: Path,
) -> None:
    # Without the added index the loader would stop at its column, after the other
    # datasets were imported.
    root = _write_copgtm_package(tmp_path / FAMILY)
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["family"]["add_members"] = [
        member for member in manifest["family"]["add_members"] if member["sample_id"] != INDEX
    ]
    del manifest["family"]["relationships"]
    del manifest["indications"][0]["indexes"]
    del manifest["samples"][INDEX]
    for dataset in manifest["datasets"].values():
        dataset.get("per_sample", {}).pop(INDEX, None)

    validation, _bundle = _validated(root, manifest)

    assert validation.valid is False
    # One issue per column the members lack, naming it: Deliveries offers it as a member to add.
    assert [(error.code, error.dataset, error.sample_id) for error in validation.errors] == [
        ("dataset_vcf_sample_unknown", "haplotypes", INDEX)
    ]
    assert validation.errors[0].message.startswith(f"The phased family VCF has a sample column {INDEX} that is no member")


def _write_indexed_phased_vcf(root: Path, *, chromosomes: tuple[str, ...]) -> None:
    """The phased family VCF, bgzipped and tabix-indexed, with one record on each of ``chromosomes``."""
    plain = root / f"phasing/shapeit_filter/{FAMILY}_shapeit_rephased_final.vcf"
    plain.parent.mkdir(parents=True, exist_ok=True)
    samples = (INDEX, FATHER, MOTHER, *EMBRYOS)
    plain.write_text(
        "##fileformat=VCFv4.2\n"
        + "".join(f"##contig=<ID={chromosome}>\n" for chromosome in chromosomes)
        + '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        + "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
        + "\t".join(samples)
        + "\n"
        + "".join(
            f"{chromosome}\t1500\t.\tA\tG\t.\t.\t.\tGT\t" + "\t".join("0|1" for _ in samples) + "\n"
            for chromosome in chromosomes
        ),
        encoding="utf-8",
    )
    pysam.tabix_index(str(plain), preset="vcf", force=True)


def test_a_phased_vcf_without_the_rois_chromosome_is_reported(tmp_path: Path) -> None:
    # The pipeline goes on when it fails to phase a chromosome, and leaves it out.
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write_indexed_phased_vcf(root, chromosomes=("chr1", "chr2"))

    draft = _discover(root)
    discovered = [warning for warning in draft.warnings if warning.dataset == "haplotypes"]
    validation, _bundle = _validated(root, draft.manifest_yaml)

    for warnings in (discovered, validation.warnings):
        missing = [warning for warning in warnings if warning.code == "haplotypes_roi_chromosome_missing"]
        assert len(missing) == 1
        assert "holds no record on chr7, where the ROI (chr7:1000-2000) lies" in missing[0].message
        assert "it holds chr1, chr2" in missing[0].message
    assert validation.valid is True, validation.errors

    _write_indexed_phased_vcf(root, chromosomes=("chr1", "chr7"))
    assert "haplotypes_roi_chromosome_missing" not in {
        warning.code for warning in _validated(root, draft.manifest_yaml)[0].warnings
    }


def test_a_trio_vcf_without_the_embryos_column_fails_and_without_a_parents_warns(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(
        root / "split_trio/filter_trio/EMB1.trio_filtered.vcf.gz",
        TRIO_VCF.format(embryo="EMB1").replace("FATHER1\t", "OTHER1\t"),
    )
    _write(root / "split_trio/filter_trio/EMB2.trio_filtered.vcf.gz", TRIO_VCF.format(embryo="EMB9"))

    validation, _bundle = _validated(root)

    assert [(error.code, error.sample_id) for error in validation.errors] == [
        ("dataset_vcf_sample_missing", "EMB2")
    ]
    apcad_warnings = [warning for warning in validation.warnings if warning.code.startswith("apcad_")]
    assert [(warning.code, warning.sample_id) for warning in apcad_warnings] == [
        ("apcad_parent_column_missing", "EMB1")
    ]
    assert FATHER in apcad_warnings[0].message


def _manifest_with_family(family: dict[str, Any]) -> PackageManifest:
    return PackageManifest.model_validate({"family": family})


@pytest.mark.parametrize(
    "entry",
    [
        {"sample_id": INDEX, "role": "grandmother"},
        {"sample_id": INDEX, "sex": "x"},
        {"sample_id": INDEX, "clinical_status": "maybe"},
        {"sex": "female"},
    ],
)
def test_an_added_member_with_an_unsupported_field_is_an_error(entry: dict[str, Any]) -> None:
    rows, errors = _manifest_added_ped_rows(
        _manifest_with_family({"add_members": [entry]}),
        family_id=FAMILY,
    )

    assert rows == []
    assert [error.code for error in errors] == ["manifest_added_member_invalid"]


def test_an_added_member_listed_twice_is_an_error() -> None:
    rows, errors = _manifest_added_ped_rows(
        _manifest_with_family({"add_members": [{"sample_id": INDEX}, {"sample_id": INDEX}]}),
        family_id=FAMILY,
    )

    assert rows == [f"{FAMILY} {INDEX} 0 0 0 0"]
    assert [error.code for error in errors] == ["manifest_added_member_duplicate"]


def test_a_relationship_naming_someone_outside_the_family_fails_validation(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["family"]["relationships"] = {"parent_child": [{"child": MOTHER, "parents": ["0", "NOBODY"]}]}

    validation, _bundle = _validated(root, manifest)

    assert validation.valid is False
    assert [(error.code, error.sample_id) for error in validation.errors] == [
        ("manifest_relationship_unknown_member", "NOBODY")
    ]


def test_linking_the_added_index_to_the_affected_parent_validates(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["family"]["relationships"] = {"parent_child": [{"child": MOTHER, "parents": ["0", INDEX]}]}

    assert _validated(root, manifest)[0].valid is True


# ---------------------------------------------------------------------------
# The affected parent's status
# ---------------------------------------------------------------------------


def _couple_ped(mother_phenotype: str = "-9", mother_columns: str = "") -> ParsedPed:
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9\n"
        f"{FAMILY} {MOTHER} 0 0 2 {mother_phenotype}{' ' + mother_columns if mother_columns else ''}\n"
        f"{FAMILY} EMB1 {FATHER} {MOTHER} 1 -9\n"
    )
    assert ped is not None and errors == []
    return ped


def _pgt_manifest(indication: dict[str, Any], family: dict[str, Any] | None = None) -> PackageManifest:
    """A manifest naming ``indication`` as its one indication."""
    payload: dict[str, Any] = {"indications": [indication]}
    if family is not None:
        payload["family"] = family
    return PackageManifest.model_validate(payload)


def _first_indication_statuses(
    manifest: PackageManifest, ped: ParsedPed
) -> tuple[dict[str, dict[str, Any]], list[Any], list[Any]]:
    """The statuses indication 1 derives, with the errors and warnings of the manifest's
    indications."""
    derived, errors, warnings = _manifest_indication_statuses(manifest, ped)
    return derived[0], errors, warnings


def _listed_in_indication(manifest: PackageManifest, ped: ParsedPed) -> dict[str, IndicationMember]:
    """The members as the import lists them in indication 1, over members with no statuses of
    their own."""
    derived, _errors, _warnings = _manifest_indication_statuses(manifest, ped)
    listed = _indication_members(
        manifest.indications[0], base={sample_id: {} for sample_id in ped.sample_ids}, derived=derived[0]
    )
    return {member.sample_id: member for member in listed}


@pytest.mark.parametrize(
    ("inheritance_model", "parent", "status"),
    [
        ("AD", MOTHER, {"clinical_status": "affected"}),
        ("XLD", FATHER, {"clinical_status": "affected"}),
        ("AR", FATHER, {"carrier_status": "carrier", "carrier_type": "proven"}),
        ("XLR", MOTHER, {"carrier_status": "carrier", "carrier_type": "proven"}),
        ("XLR", FATHER, {"clinical_status": "affected"}),
    ],
)
def test_the_affected_parent_gets_the_status_the_inheritance_model_asks(
    inheritance_model: str, parent: str, status: dict[str, str]
) -> None:
    manifest = _pgt_manifest({"inheritance_model": inheritance_model, "affected_parents": [parent]})

    derived, errors, warnings = _first_indication_statuses(manifest, _couple_ped())

    assert errors == []
    assert [(warning.code, warning.sample_id) for warning in warnings] == [("pgt_affected_parent_status", parent)]
    expected = dict(status)
    if "carrier_status" in status:
        expected["carrier_evidence"] = {
            "derived_from": "indications[0].affected_parents",
            "inheritance_model": inheritance_model,
        }
    assert derived == {parent: expected}
    # The import writes it into the indication, with the parent's role, and leaves the other parent
    # as the PED has it; the members' own statuses stay as the PED has them.
    listed = _listed_in_indication(manifest, _couple_ped())
    assert {key: getattr(listed[parent], key) for key in expected} == expected
    assert listed[parent].pgt_role == "affected_parent"
    other = FATHER if parent == MOTHER else MOTHER
    assert (listed[other].clinical_status, listed[other].carrier_status, listed[other].pgt_role) == (
        "unknown",
        "unknown",
        None,
    )
    members = {
        member["sample_id"]: member
        for member in _ped_members_for_import(_couple_ped(), member_overrides=_manifest_member_overrides(manifest))
    }
    assert (members[parent]["clinical_status"], members[parent]["carrier_status"]) == ("unknown", "unknown")


def test_without_an_inheritance_model_the_affected_parent_keeps_its_status() -> None:
    derived, errors, warnings = _first_indication_statuses(
        _pgt_manifest({"affected_parents": [MOTHER]}), _couple_ped()
    )

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == ["pgt_affected_parent_needs_model"]
    assert "indications[0].inheritance_model" in warnings[0].message


def test_mitochondrial_inheritance_gives_the_affected_parent_no_status() -> None:
    derived, errors, warnings = _first_indication_statuses(
        _pgt_manifest({"inheritance_model": "mitochondrial", "affected_parents": [MOTHER]}), _couple_ped()
    )

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == ["pgt_affected_parent_no_status"]


@pytest.mark.parametrize(
    ("inheritance_model", "pgt_extra", "family", "mother_phenotype", "conflict"),
    [
        ("AD", {}, {"members": {MOTHER: {"clinical_status": "unaffected"}}}, "-9", True),
        ("AD", {}, None, "1", True),
        ("AD", {}, {"members": {MOTHER: {"clinical_status": "affected"}}}, "-9", False),
        ("AR", {}, {"members": {MOTHER: {"carrier_status": "not_carrier"}}}, "-9", True),
        ("AR", {"members": {MOTHER: {"carrier_status": "carrier", "carrier_type": "obligate"}}}, None, "-9", False),
        ("AD", {"members": {MOTHER: {"clinical_status": "unaffected"}}}, None, "-9", True),
    ],
)
def test_a_recorded_status_wins_over_the_derived_one(
    inheritance_model: str,
    pgt_extra: dict[str, Any],
    family: dict[str, Any] | None,
    mother_phenotype: str,
    conflict: bool,
) -> None:
    manifest = _pgt_manifest(
        {"inheritance_model": inheritance_model, "affected_parents": [MOTHER], **pgt_extra}, family
    )

    derived, errors, warnings = _first_indication_statuses(manifest, _couple_ped(mother_phenotype))

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == (["pgt_affected_parent_status_conflict"] if conflict else [])


def test_beside_another_indication_the_ped_status_is_not_recorded_for_it_and_the_model_derives() -> None:
    # The PED's "not a carrier" is the mother's own status: with more than one indication none
    # takes it (the owner's decision of 2026-12-18), so the AR model makes her a carrier for
    # indication 1 and no conflict is warned.
    manifest = PackageManifest.model_validate(
        {"indications": [
            {"inheritance_model": "AR", "affected_parents": [MOTHER]},
            {"inheritance_model": "AD", "roi": "chr1:1000-2000"},
        ]}
    )

    derived, errors, warnings = _first_indication_statuses(manifest, _couple_ped(mother_columns="carrier=0"))

    assert errors == []
    assert derived[MOTHER]["carrier_status"] == "carrier"
    assert "pgt_affected_parent_status_conflict" not in [warning.code for warning in warnings]


def test_a_ped_that_says_not_a_carrier_wins_over_the_derived_carrier_status() -> None:
    manifest = _pgt_manifest({"inheritance_model": "AR", "affected_parents": [MOTHER]})

    derived, errors, warnings = _first_indication_statuses(manifest, _couple_ped(mother_columns="carrier=0"))

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == ["pgt_affected_parent_status_conflict"]
    assert "is recorded as not a carrier" in warnings[0].message


@pytest.mark.parametrize(
    ("parent", "code"),
    [("NOBODY", "manifest_affected_parent_unknown"), ("EMB1", "manifest_affected_parent_not_parent")],
)
def test_the_affected_parent_must_be_a_parent_in_the_family(parent: str, code: str) -> None:
    derived, errors, warnings = _first_indication_statuses(
        _pgt_manifest({"inheritance_model": "AD", "affected_parents": [parent]}), _couple_ped()
    )

    assert (derived, warnings) == ({}, [])
    assert [(error.code, error.sample_id) for error in errors] == [(code, parent)]


@pytest.mark.parametrize(
    "indication",
    [{"affected_parent": MOTHER}, {"inheritance_model": "ar"}, {"clear_donor": "embryo"}, {"members": {MOTHER: {"phenotype": "2"}}}],
)
def test_an_indication_holds_only_the_fields_and_values_of_the_format(indication: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _pgt_manifest(indication)


@pytest.mark.parametrize("model", ["AD", "AR", "XLD", "mitochondrial", None])
def test_only_an_x_linked_recessive_indication_states_a_donor_without_the_disorder(model: str | None) -> None:
    _derived, errors, _warnings = _manifest_indication_statuses(
        _pgt_manifest({"inheritance_model": model, "clear_donor": "egg"}), _couple_ped()
    )
    [refused] = errors
    assert refused.code == "manifest_clear_donor_model"
    assert refused.message.startswith("indications[0].clear_donor states that the egg donor is without the disorder")

    _derived, errors, _warnings = _manifest_indication_statuses(
        _pgt_manifest({"inheritance_model": "XLR", "clear_donor": "egg"}), _couple_ped()
    )
    assert errors == []


def test_an_indication_member_takes_what_it_states_then_what_is_derived() -> None:
    # Over the member's own statuses (indication 1's base), the indication's stated statuses win,
    # the carrier group whole; the statuses its model derives fill only what is still unknown.
    indication = ManifestIndication(
        inheritance_model="AR",
        affected_parents=[FATHER],
        indexes=[INDEX],
        members={
            MOTHER: ManifestIndicationStatuses(carrier_type="obligate"),
            INDEX: ManifestIndicationStatuses(clinical_status="unaffected"),
        },
    )
    evidence = {"derived_from": "indications[0].affected_parents", "inheritance_model": "AR"}
    base = {
        FATHER: {"clinical_status": "unaffected"},
        MOTHER: {"carrier_status": "carrier", "carrier_type": "reported", "carrier_evidence": {"source": "manifest"}},
        INDEX: {},
        "EMB1": {},
    }
    derived = {
        FATHER: {"carrier_status": "carrier", "carrier_type": "proven", "carrier_evidence": evidence},
        MOTHER: {"carrier_status": "carrier", "carrier_type": "proven", "carrier_evidence": evidence},
        INDEX: {"clinical_status": "affected"},
    }

    listed = {member.sample_id: member for member in _indication_members(indication, base=base, derived=derived)}

    assert listed[FATHER] == IndicationMember(FATHER, "unaffected", "carrier", "proven", evidence, "affected_parent")
    assert listed[MOTHER] == IndicationMember(MOTHER, "unknown", "carrier", "obligate", {}, None)
    assert listed[INDEX] == IndicationMember(INDEX, "unaffected", "unknown", None, {}, "index")
    assert listed["EMB1"] == IndicationMember("EMB1")


def test_a_manifest_naming_more_indications_than_a_family_has_is_refused(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["indications"].extend({"roi": f"chr1:{n}000-{n}999"} for n in range(1, 6))

    validation, _bundle = _validated(root, manifest)

    assert validation.valid is False
    [refused] = [error for error in validation.errors if error.code == "manifest_indications_too_many"]
    assert refused.message == "The manifest names 6 indications; a family has at most 5."


def test_a_discovered_manifest_with_the_model_set_shows_the_derived_status_before_the_import(
    tmp_path: Path,
) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["indications"][0]["inheritance_model"] = "AD"

    validation, bundle = _validated(root, manifest)

    assert validation.valid is True, validation.errors
    status = [warning for warning in validation.warnings if warning.code.startswith("pgt_affected_parent")]
    assert [(warning.code, warning.sample_id) for warning in status] == [("pgt_affected_parent_status", MOTHER)]
    assert f"{MOTHER} is recorded as affected" in status[0].message
    # The index is derived as well, and the import records both.
    index_status = [warning for warning in validation.warnings if warning.code.startswith("pgt_index_")]
    assert [(warning.code, warning.sample_id) for warning in index_status] == [("pgt_index_status", INDEX)]
    assert f"{INDEX} is recorded as affected for indication 1: the index under AD inheritance" in index_status[0].message
    assert "If the index is an unaffected relative, record its status" in index_status[0].message
    assert bundle is not None
    listed = _listed_in_indication(bundle.manifest, bundle.ped)
    assert (listed[MOTHER].clinical_status, listed[INDEX].clinical_status) == ("affected", "affected")
    members = {
        member["sample_id"]: member
        for member in _ped_members_for_import(
            bundle.ped, member_overrides=_manifest_member_overrides(bundle.manifest)
        )
    }
    assert (members[MOTHER]["clinical_status"], members[INDEX]["clinical_status"]) == ("unknown", "unknown")


def _index_ped(index_sex: str = "2", index_phenotype: str = "-9") -> ParsedPed:
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9\n"
        f"{FAMILY} {MOTHER} 0 0 2 -9\n"
        f"{FAMILY} EMB1 {FATHER} {MOTHER} 1 -9\n"
        f"{FAMILY} {INDEX} 0 0 {index_sex} {index_phenotype}\n"
    )
    assert ped is not None and errors == []
    return ped


@pytest.mark.parametrize(
    ("inheritance_model", "index_sex", "status"),
    [
        ("AD", "2", {"clinical_status": "affected"}),
        ("XLD", "2", {"clinical_status": "affected"}),
        # Under a recessive model the index is the affected child or relative.
        ("AR", "1", {"clinical_status": "affected"}),
        ("XLR", "1", {"clinical_status": "affected"}),
        ("XLR", "2", {"carrier_status": "carrier", "carrier_type": "proven"}),
    ],
)
def test_the_index_gets_the_status_the_inheritance_model_asks(
    inheritance_model: str, index_sex: str, status: dict[str, str]
) -> None:
    manifest = _pgt_manifest({"inheritance_model": inheritance_model, "indexes": [INDEX]})
    ped = _index_ped(index_sex)

    derived, errors, warnings = _first_indication_statuses(manifest, ped)

    assert errors == []
    assert [(warning.code, warning.sample_id) for warning in warnings] == [("pgt_index_status", INDEX)]
    expected = dict(status)
    if "carrier_status" in status:
        expected["carrier_evidence"] = {"derived_from": "indications[0].indexes", "inheritance_model": inheritance_model}
    assert derived == {INDEX: expected}
    listed = _listed_in_indication(manifest, ped)
    assert {key: getattr(listed[INDEX], key) for key in expected} == expected
    assert listed[INDEX].pgt_role == "index"


def _sibling_index_ped(*, index_phenotype: str = "-9", father_columns: str = "") -> ParsedPed:
    """The couple, an embryo and the index as the couple's child: an affected sibling."""
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9{' ' + father_columns if father_columns else ''}\n"
        f"{FAMILY} {MOTHER} 0 0 2 -9\n"
        f"{FAMILY} EMB1 {FATHER} {MOTHER} 1 -9\n"
        f"{FAMILY} {INDEX} {FATHER} {MOTHER} 2 {index_phenotype}\n"
    )
    assert ped is not None and errors == []
    return ped


EMBRYO_ROLES = {"members": {"EMB1": {"role": "embryo"}}}
CARRIER_OF_AN_AFFECTED_INDEX = {
    "carrier_status": "carrier",
    "carrier_type": "proven",
    "carrier_evidence": {"derived_from": "indications[0].indexes", "inheritance_model": "AR"},
}


def test_under_ar_both_parents_of_the_affected_index_are_carriers() -> None:
    # The owner's decision of 2026-10-30: the run traces one parent; the other parent of an
    # affected child is an obligate carrier too.
    manifest = _pgt_manifest(
        {"inheritance_model": "AR", "affected_parents": [MOTHER], "indexes": [INDEX]}, EMBRYO_ROLES
    )
    ped = _sibling_index_ped()

    derived, errors, warnings = _first_indication_statuses(manifest, ped)

    assert errors == []
    assert derived[FATHER] == CARRIER_OF_AN_AFFECTED_INDEX
    assert derived[MOTHER]["carrier_evidence"]["derived_from"] == "indications[0].affected_parents"
    assert [(warning.code, warning.sample_id) for warning in warnings] == [
        ("pgt_affected_parent_status", MOTHER),
        ("pgt_index_status", INDEX),
        ("pgt_index_parent_status", FATHER),
    ]
    assert warnings[-1].message == (
        f"{FATHER} is recorded as a proven carrier for indication 1: the parent of the affected index "
        f"{INDEX}, an obligate carrier, under AR inheritance."
    )
    listed = _listed_in_indication(manifest, ped)
    assert (listed[FATHER].carrier_status, listed[FATHER].carrier_type, listed[FATHER].pgt_role) == (
        "carrier",
        "proven",
        None,
    )
    # Without a traced parent, both.
    derived, _errors, _warnings = _first_indication_statuses(
        _pgt_manifest({"inheritance_model": "AR", "indexes": [INDEX]}, EMBRYO_ROLES), ped
    )
    assert (derived[FATHER], derived[MOTHER]) == (CARRIER_OF_AN_AFFECTED_INDEX, CARRIER_OF_AN_AFFECTED_INDEX)


@pytest.mark.parametrize(
    ("pgt", "ped", "family"),
    [
        # Another model: no obligate carriers derived.
        ({"inheritance_model": "AD", "affected_parents": [MOTHER], "indexes": [INDEX]}, "sibling", EMBRYO_ROLES),
        # The index is recorded as unaffected (an unaffected sibling read as a reference).
        ({"inheritance_model": "AR", "affected_parents": [MOTHER], "indexes": [INDEX]}, "unaffected", EMBRYO_ROLES),
        # The index is not the couple's child: it says nothing of the other parent.
        ({"inheritance_model": "AR", "affected_parents": [MOTHER], "indexes": [INDEX]}, "relative", EMBRYO_ROLES),
    ],
)
def test_the_other_parent_gets_no_status_where_the_index_does_not_make_it_a_carrier(
    pgt: dict[str, Any], ped: str, family: dict[str, Any]
) -> None:
    parsed = {
        "sibling": lambda: _sibling_index_ped(),
        "unaffected": lambda: _sibling_index_ped(index_phenotype="1"),
        "relative": lambda: _index_ped(),
    }[ped]()

    derived, errors, warnings = _first_indication_statuses(_pgt_manifest(pgt, family), parsed)

    assert errors == []
    assert FATHER not in derived
    assert "pgt_index_parent_status" not in {warning.code for warning in warnings}


def test_a_status_recorded_for_the_other_parent_wins_over_the_obligate_carrier() -> None:
    manifest = _pgt_manifest(
        {"inheritance_model": "AR", "affected_parents": [MOTHER], "indexes": [INDEX]}, EMBRYO_ROLES
    )

    derived, errors, warnings = _first_indication_statuses(manifest, _sibling_index_ped(father_columns="carrier=0"))

    assert errors == [] and FATHER not in derived
    conflict = next(warning for warning in warnings if warning.code == "pgt_index_parent_status_conflict")
    assert conflict.sample_id == FATHER and "is recorded as not a carrier" in conflict.message


@pytest.mark.parametrize(
    ("pgt", "index_sex", "code", "phrase"),
    [
        ({"inheritance_model": "XLR"}, "0", "pgt_index_no_status", "its sex is not recorded"),
        ({"inheritance_model": "mitochondrial"}, "2", "pgt_index_no_status", "mitochondrial inheritance gives none"),
        ({}, "2", "pgt_index_needs_model", "indications[0].inheritance_model is not set"),
    ],
)
def test_the_index_gets_no_status_where_the_model_does_not_give_one(
    pgt: dict[str, Any], index_sex: str, code: str, phrase: str
) -> None:
    derived, errors, warnings = _first_indication_statuses(
        _pgt_manifest({**pgt, "indexes": [INDEX]}), _index_ped(index_sex)
    )

    assert (derived, errors) == ({}, [])
    assert [(warning.code, warning.sample_id) for warning in warnings] == [(code, INDEX)]
    assert phrase in warnings[0].message


@pytest.mark.parametrize(
    ("inheritance_model", "family", "index_phenotype", "conflict"),
    [
        ("AD", {"members": {INDEX: {"clinical_status": "unaffected"}}}, "-9", True),
        ("AD", None, "1", True),
        ("AD", {"members": {INDEX: {"clinical_status": "affected"}}}, "-9", False),
        ("AD", None, "2", False),
        ("XLR", {"members": {INDEX: {"carrier_status": "not_carrier"}}}, "-9", True),
    ],
)
def test_a_status_recorded_for_the_index_wins_over_the_derived_one(
    inheritance_model: str, family: dict[str, Any] | None, index_phenotype: str, conflict: bool
) -> None:
    manifest = _pgt_manifest({"inheritance_model": inheritance_model, "indexes": [INDEX]}, family)

    derived, errors, warnings = _first_indication_statuses(manifest, _index_ped("2", index_phenotype))

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == (["pgt_index_status_conflict"] if conflict else [])


@pytest.mark.parametrize(
    ("recorded", "said"),
    [
        ({"carrier_status": "not_carrier"}, "not a carrier"),
        ({"carrier_status": "carrier", "carrier_type": "proven"}, "a carrier"),
        ({"carrier_status": "not_carrier", "clinical_status": "unaffected"}, "not a carrier"),
    ],
)
def test_under_ar_an_index_recorded_with_a_carrier_status_is_a_tested_relative_and_not_affected(
    recorded: dict[str, str], said: str
) -> None:
    # The couple's healthy child: affected, it would name the haplotypes it has as the disease haplotypes, and
    # both its parents as carriers.
    manifest = _pgt_manifest(
        {"inheritance_model": "AR", "indexes": [INDEX], "members": {INDEX: recorded}}, EMBRYO_ROLES
    )

    derived, errors, warnings = _first_indication_statuses(manifest, _sibling_index_ped())

    assert (derived, errors) == ({}, [])
    assert [(warning.code, warning.sample_id) for warning in warnings] == [("pgt_index_tested_relative", INDEX)]
    assert warnings[0].message == (
        f"{INDEX}, the index of indication 1, is recorded as {said}, so it is not recorded as affected. If it has the "
        "disorder, record it as affected under indications[0].members."
    )
    assert _listed_in_indication(manifest, _sibling_index_ped())[INDEX].clinical_status != "affected"


@pytest.mark.parametrize(
    ("inheritance_model", "index_sex", "carrier_status"),
    [
        ("AD", "2", "not_carrier"),
        # A proven carrier does not count in dominant disease (the owner's decision of 2026-12-23): made affected, it
        # would.
        ("AD", "1", "carrier"),
        ("XLD", "2", "not_carrier"),
        ("XLR", "1", "not_carrier"),
    ],
)
def test_under_no_model_is_an_index_recorded_with_a_carrier_status_made_affected(
    inheritance_model: str, index_sex: str, carrier_status: str
) -> None:
    # The healthy, tested grandparent a dominant haplotype is read from: affected, every call would be exchanged.
    recorded = {"carrier_status": carrier_status, **({"carrier_type": "proven"} if carrier_status == "carrier" else {})}
    manifest = _pgt_manifest(
        {"inheritance_model": inheritance_model, "indexes": [INDEX], "members": {INDEX: recorded}}
    )
    ped = _index_ped(index_sex)

    derived, errors, warnings = _first_indication_statuses(manifest, ped)

    assert (derived, errors) == ({}, [])
    assert [(warning.code, warning.sample_id) for warning in warnings] == [("pgt_index_tested_relative", INDEX)]
    listed = _listed_in_indication(manifest, ped)[INDEX]
    assert (listed.clinical_status, listed.carrier_status, listed.pgt_role) == ("unknown", carrier_status, "index")


@pytest.mark.parametrize("inheritance_model", ["AD", "XLD", "XLR"])
def test_an_affected_parent_recorded_as_not_a_carrier_is_not_made_affected(inheritance_model: str) -> None:
    manifest = _pgt_manifest(
        {"inheritance_model": inheritance_model, "affected_parents": [FATHER],
         "members": {FATHER: {"carrier_status": "not_carrier"}}}
    )

    derived, errors, [warning] = _first_indication_statuses(manifest, _couple_ped())

    assert (derived, errors) == ({}, [])
    assert (warning.code, warning.message) == (
        "pgt_affected_parent_status_conflict",
        f"{FATHER} is recorded as not a carrier for indication 1, though the affected parent is affected under "
        f"{inheritance_model} inheritance; the recorded status is kept.",
    )
    assert _listed_in_indication(manifest, _couple_ped())[FATHER].clinical_status == "unknown"


def test_under_ar_an_affected_index_stays_affected_whatever_its_carrier_status() -> None:
    manifest = _pgt_manifest(
        {"inheritance_model": "AR", "indexes": [INDEX],
         "members": {INDEX: {"clinical_status": "affected", "carrier_status": "carrier"}}},
        EMBRYO_ROLES,
    )

    derived, _errors, warnings = _first_indication_statuses(manifest, _sibling_index_ped())

    assert (derived[FATHER], derived[MOTHER]) == (CARRIER_OF_AN_AFFECTED_INDEX, CARRIER_OF_AN_AFFECTED_INDEX)
    assert "pgt_index_tested_relative" not in {warning.code for warning in warnings}


def test_a_status_given_where_the_index_is_added_wins_over_the_derived_one() -> None:
    manifest = _pgt_manifest(
        {"inheritance_model": "AD", "indexes": [INDEX]},
        {"add_members": [{"sample_id": INDEX, "sex": "female", "role": "relative", "clinical_status": "unaffected"}]},
    )
    ped, errors = _parse_ped_text_strict(
        f"{FAMILY} {FATHER} 0 0 1 -9\n{FAMILY} {MOTHER} 0 0 2 -9\n{FAMILY} EMB1 {FATHER} {MOTHER} 1 -9\n"
    )
    assert ped is not None and errors == []
    rows, row_errors = _manifest_added_ped_rows(manifest, family_id=FAMILY)
    assert row_errors == []
    with_index, errors = _parse_ped_text_strict("\n".join([ped.text, *rows]))
    assert with_index is not None and errors == []

    derived, errors, warnings = _first_indication_statuses(manifest, with_index)

    assert (derived, errors) == ({}, [])
    assert [warning.code for warning in warnings] == ["pgt_index_status_conflict"]
    assert f"{INDEX} is recorded as unaffected for indication 1, though the index is affected under AD" in warnings[0].message


@pytest.mark.parametrize(
    ("indexes", "affected_parents", "code", "sample_id"),
    [
        (["NOBODY"], [], "manifest_index_unknown", "NOBODY"),
        ([MOTHER], [MOTHER], "manifest_index_is_affected_parent", MOTHER),
    ],
)
def test_the_index_must_be_a_member_other_than_the_affected_parent(
    indexes: list[str], affected_parents: list[str], code: str, sample_id: str
) -> None:
    _derived, errors, _warnings = _first_indication_statuses(
        _pgt_manifest({"inheritance_model": "AD", "indexes": indexes, "affected_parents": affected_parents}),
        _index_ped(),
    )

    assert [(error.code, error.sample_id) for error in errors] == [(code, sample_id)]


def test_sample_value_csv_reads_headerless_rows_and_skips_a_header() -> None:
    assert parse_sample_value_csv("sample,coverage\nEMB1,9.5\nEMB2,NA\n\nEMB3,10\n") == {
        "EMB1": 9.5,
        "EMB3": 10.0,
    }


def test_ado_adi_summary_is_read_by_its_header() -> None:
    assert parse_ado_adi_text("FAMILY_ID,OFFSPRING,ADO,ADI\nF,EMB1,15.5,3.25\nF,EMB2,,1\n") == {
        "EMB1": {"allele_dropout_rate": 15.5, "allele_dropin_rate": 3.25},
        "EMB2": {"allele_dropin_rate": 1.0},
    }
    assert parse_ado_adi_text("a,b\n1,2\n") == {}


def test_king_kin0_pairs_are_read_by_column_name() -> None:
    pairs = parse_king_kin0_text(
        "FID1\tID1\tFID2\tID2\tN_SNP\tHetHet\tIBS0\tKinship\n"
        "A\tA\tB\tB\t5000\t0.0170\t0.0002\t0.2400\n"
        "A\tA\tC\tC\t5000\t0.0120\t0.0060\tnan\n"
    )

    assert pairs == [
        {"sample_a": "A", "sample_b": "B", "kinship": 0.24, "n_snp": 5000, "het_het": 0.017, "ibs0": 0.0002}
    ]


def test_ngsbits_sex_check_reports_the_inferred_sex() -> None:
    assert parse_ngsbits_sample_gender_text(
        "#file\tgender\treads_chry\treads_chrx\tratio_chry_chrx\nS.bam\tmale\t100\t1000\t0.1\n"
    ) == {
        "method": "ngs-bits SampleGender",
        "inferred_sex": "male",
        "reads_chry": 100,
        "reads_chrx": 1000,
        "ratio_chry_chrx": 0.1,
    }
    assert parse_ngsbits_sample_gender_text(
        "#file\tgender\nS.bam\tunknown (too few reads)\n"
    )["inferred_sex"] == "indeterminate"


def test_qualimap_summary_lifts_the_headline_alignment_metrics() -> None:
    assert parse_qualimap_genome_results_text(QUALIMAP) == {
        "read_count": 1_000_000,
        "mapped_reads": 990_000,
        "mapped_reads_percent": 99.0,
        "duplicated_reads": 50_000,
        "duplicated_reads_percent": 5.0,
        "median_insert_size": 350.0,
        "mean_mapping_quality": 40.5,
        "gc_percent": 41.2,
        "general_error_rate": 0.0071,
        "mean_coverage": 9.5,
        "std_coverage": 20.1,
    }


def test_haplotype_origin_table_keeps_the_counts_per_haplotype() -> None:
    assert parse_haplotype_origin_text('"haplotype","affected","normal"\n"H1",0,500\n"H2",400,0\n') == [
        {"haplotype": "H1", "affected": 0, "normal": 500},
        {"haplotype": "H2", "affected": 400, "normal": 0},
    ]


def test_pgt_run_parameters_are_kept_and_site_paths_reduced() -> None:
    assert parse_pipeline_params(
        '{"affected_parent": "MOTHER1", "roi": "chr7:1000-2000", "bin_size": 500, '
        '"apcad_imputation": true, "cohort_vcf": "/hpc/user/joint.vcf.gz", '
        '"shapeit_reference_panel": "/hpc/user/panel.csv", "outdir": "/hpc/user/out"}'
    ) == {
        "affected_parent": "MOTHER1",
        "roi": "chr7:1000-2000",
        "bin_size": 500,
        "apcad_imputation": True,
        "cohort_vcf": "joint.vcf.gz",
        "shapeit_reference_panel": "panel.csv",
    }


def test_embryo_qc_metrics_are_gated_by_the_configured_cut_offs() -> None:
    qc = {"depth": {"mean_depth": 9.5}, "pgt": {"allele_dropout_rate": 18.0, "mendelian_concordance_imputed": 97.75}}

    result = evaluate_sequencing_qc(
        qc,
        {
            "pgt.allele_dropout_rate": {"warn_value": 15.0, "error_value": 25.0},
            "pgt.mendelian_concordance_imputed": {"warn_value": 95.0, "error_value": 90.0},
        },
    )

    assert result is not None
    verdicts = {entry["metric_key"]: entry["verdict"] for entry in result["metrics"]}
    assert verdicts["pgt.allele_dropout_rate"] == "warn"
    assert verdicts["pgt.mendelian_concordance_imputed"] == "pass"


# ---------------------------------------------------------------------------
# Importers
# ---------------------------------------------------------------------------


def _sample_context(sample_id: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=f"uuid-{sample_id}",
        sample_id=sample_id,
        family_uuid="family-uuid",
        family_id=FAMILY,
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _family_context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id=FAMILY,
        project_ids=["project-uuid"],
        sample_rows=[],
        sample_uuid_to_name={},
        sample_name_to_uuid={},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _job(root: Path, dataset_type: str, progress: Any = None) -> DatasetImportJob:
    validation, bundle = _validated(root)
    assert bundle is not None, validation.errors
    return DatasetImportJob(
        session=object(),  # type: ignore[arg-type]
        bundle=bundle,
        dataset=bundle.manifest.datasets[dataset_type],
        summary=FamilyImportDatasetSummary(dataset_type=dataset_type, enabled=True, status="valid"),
        family_context=_family_context(),
        sample_contexts={sample: _sample_context(sample) for sample in SAMPLES},
        progress=progress,
    )


@pytest.mark.asyncio
async def test_qc_import_records_each_samples_qc_and_the_familys_kinship(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded: dict[str, dict[str, Any]] = {}
    family_qc: list[dict[str, Any]] = []

    async def record_sample(
        _session: Any, *, sample_context: SampleMetadataContext, analysis: str, metrics: dict[str, Any]
    ) -> None:
        # Under the analysis whose import recorded it: the test package names none.
        assert analysis == "unspecified"
        recorded[sample_context.sample_id] = metrics

    async def record_family(_session: Any, *, family_uuid: str, pipeline_qc: dict[str, Any]) -> None:
        family_qc.append(pipeline_qc)

    monkeypatch.setattr(family_package_datasets_qc, "_record_sample_qc_metadata", record_sample)
    monkeypatch.setattr(family_package_datasets_qc, "_record_family_pipeline_qc", record_family)
    root = _write_copgtm_package(tmp_path / FAMILY)

    result = await family_package_datasets_qc._import_qc_dataset(_job(root, "qc"))

    assert result.status == "imported"
    assert set(recorded) == set(SAMPLES)
    embryo = recorded["EMB2"]
    assert embryo["depth"] == {"mean_depth": 9.5}
    assert embryo["pgt"] == {
        "allele_dropout_rate": 18.0,
        "allele_dropin_rate": 2.75,
        "mendelian_concordance": 30.25,
        "mendelian_concordance_imputed": 97.75,
    }
    assert embryo["sex_check"]["inferred_sex"] == "female"
    assert embryo["alignment"]["mapped_reads_percent"] == 99.0
    assert embryo["report"] == "qualimap/EMB2/qualimapReport.html"
    # A parent has no embryo metrics; the index's QC is recorded like any member's.
    assert "pgt" not in recorded[MOTHER]
    assert recorded[INDEX]["depth"] == {"mean_depth": 1.0}
    assert len(family_qc) == 1
    assert family_qc[0]["files"]["kinship"] == f"king/{FAMILY}.kin0"
    # Under the analysis of its package, as the samples' QC.
    assert family_qc[0]["analysis"] == "unspecified"
    assert [(pair["sample_a"], pair["sample_b"]) for pair in family_qc[0]["kinship"]] == [
        (INDEX, FATHER),
        (INDEX, MOTHER),
        (FATHER, "EMB1"),
    ]


@pytest.mark.asyncio
async def test_an_embryo_only_in_the_family_tables_gets_a_verdict_on_its_pgt_metrics(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # an embryo the pipeline wrote no per-sample QC for appears only in the family
    # tables, so its recorded QC is its `pgt` entry alone: no depth, N50 or report. The family
    # read still serves its verdict, judged on those four metrics, in the catalogue's order
    # and in %, so the members table's chip can show the metric that decided it.
    recorded: dict[str, dict[str, Any]] = {}

    async def record_sample(
        _session: Any, *, sample_context: SampleMetadataContext, analysis: str, metrics: dict[str, Any]
    ) -> None:
        # Under the analysis whose import recorded it: the test package names none.
        assert analysis == "unspecified"
        recorded[sample_context.sample_id] = metrics

    async def record_family(_session: Any, *, family_uuid: str, pipeline_qc: dict[str, Any]) -> None:
        return None

    monkeypatch.setattr(family_package_datasets_qc, "_record_sample_qc_metadata", record_sample)
    monkeypatch.setattr(family_package_datasets_qc, "_record_family_pipeline_qc", record_family)
    root = _write_copgtm_package(tmp_path / FAMILY)
    for per_sample in ("mean/EMB1_coverage.csv", "ngsbits/EMB1.tsv", "qualimap/EMB1/genome_results.txt"):
        (root / per_sample).unlink()
    (root / "qualimap/EMB1/qualimapReport.html").unlink()

    result = await family_package_datasets_qc._import_qc_dataset(_job(root, "qc"))

    assert result.status == "imported"
    assert recorded["EMB1"] == {
        "pgt": {
            "allele_dropout_rate": 15.5,
            "allele_dropin_rate": 3.25,
            "mendelian_concordance": 33.5,
            "mendelian_concordance_imputed": 98.5,
        }
    }

    async def resolve(_session: Any, *, family_uuid: str, analysis: str) -> dict[str, Any]:
        assert analysis == "pgt"
        return {
            "profiles": [{"key": "pgt", "label": "PGT"}, {"key": "default", "label": "Default"}],
            "thresholds": {
                "pgt.allele_dropout_rate": {"warn_value": 10.0, "error_value": 15.0, "warn_profile_key": "pgt", "error_profile_key": "pgt"},
                "pgt.mendelian_concordance_imputed": {"warn_value": 95.0, "error_value": 90.0, "warn_profile_key": "pgt", "error_profile_key": "pgt"},
            },
        }

    monkeypatch.setattr(qc_threshold_service, "resolve_analysis_qc_thresholds", resolve)
    family = FamilyOut(
        purpose="patient",
        requests=[],
        id="family-uuid",
        family_id=FAMILY,
        created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        members=[
            FamilyMemberOut(
                sample_id="EMB1",
                role="embryo",
                affected=False,
                sample_metadata={"sequencing_qc": {"pgt": recorded["EMB1"]}},
            )
        ],
    )

    class _SavepointSession:
        def begin_nested(self):
            class _Savepoint:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *_exc):
                    return False

            return _Savepoint()

    await metadata_service._attach_sequencing_qc_verdicts(
        _SavepointSession(),  # type: ignore[arg-type]
        family_uuid="family-uuid",
        family=family,
    )

    served = family.members[0].sequencing_qc["pgt"]
    assert served.verdict == "fail"
    assert [(metric.metric_key, metric.unit, metric.value, metric.verdict) for metric in served.metrics] == [
        ("pgt.allele_dropout_rate", "%", 15.5, "fail"),
        ("pgt.allele_dropin_rate", "%", 3.25, "skip"),
        ("pgt.mendelian_concordance", "%", 33.5, "skip"),
        ("pgt.mendelian_concordance_imputed", "%", 98.5, "pass"),
    ]
    assert served.breached == ["pgt.allele_dropout_rate"]
    assert [profile.label for profile in served.profiles] == ["PGT", "Default"]
    assert (served.metrics[0].warn_profile_key, served.metrics[0].error_profile_key) == ("pgt", "pgt")


@pytest.mark.asyncio
async def test_a_trio_vcf_gives_the_embryos_allele_fraction_and_its_parental_origin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inserted: list[dict[str, Any]] = []

    async def capture(_session: Any, rows: list[dict[str, Any]]) -> None:
        inserted.extend(rows)

    monkeypatch.setattr(family_package_apcad, "_insert_interval_track_rows", capture)
    root = _write_copgtm_package(tmp_path / FAMILY)
    job = _job(root, "apcad")

    results = await family_package_apcad._import_apcad_vcf_file(
        object(),  # type: ignore[arg-type]
        path=root / "split_trio/filter_trio/EMB1.trio_filtered.vcf.gz",
        sample_contexts=job.sample_contexts,
        ped=job.bundle.ped,
        selected_sample_id="EMB1",
    )

    assert results == {"EMB1": {"processed": 4, "inserted": 3, "skipped": 1}}
    assert [(row["chr"], row["end"], row["value"], row["origin"]) for row in inserted] == [
        ("1", 100, 0.4, "maternal"),
        ("1", 200, 0.7, "paternal"),
        ("1", 300, 1.0, "und"),
    ]
    assert {row["sample_id"] for row in inserted} == {"uuid-EMB1"}


@pytest.mark.asyncio
async def test_a_vcfs_rows_are_built_in_a_worker_thread(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # The first row's build waits for another coroutine to run on the loop meanwhile: it can
    # only when the rows are built in a worker thread (OPS-9).
    async def capture(_session: Any, _rows: list[dict[str, Any]]) -> None:
        return None

    probe = LoopProbe()
    monkeypatch.setattr(family_package_apcad, "_insert_interval_track_rows", capture)
    monkeypatch.setattr(family_package_apcad, "_apcad_row", probe.wrap(family_package_apcad._apcad_row))
    root = _write_copgtm_package(tmp_path / FAMILY)
    job = _job(root, "apcad")

    await probe.run(
        family_package_apcad._import_apcad_vcf_file(
            object(),  # type: ignore[arg-type]
            path=root / "split_trio/filter_trio/EMB1.trio_filtered.vcf.gz",
            sample_contexts=job.sample_contexts,
            ped=job.bundle.ped,
            selected_sample_id="EMB1",
        )
    )

    assert not probe.held, "the VCF's rows were built on the event loop"


@pytest.mark.asyncio
async def test_track_batches_are_built_in_a_worker_thread_and_stored_as_read_inline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Rows, batch boundaries, left-out counts, the value transform and the progress reports
    # are those of building the batches inline: lines left out after the last full batch
    # still count.
    monkeypatch.setattr(family_package_tracks, "INTERVAL_INSERT_BATCH_ROWS", 3)
    probe = LoopProbe()
    stored: list[list[int]] = []
    reports: list[dict[str, int]] = []

    async def capture(_session: Any, rows: list[dict[str, Any]]) -> None:
        stored.append([row["end"] for row in rows])

    async def report(stats: dict[str, int]) -> None:
        reports.append(stats)

    def lines() -> Any:
        probe.wrap(lambda: None)()
        for number in range(1, 11):
            yield None if number in {2, 10} else {"end": number, "value": float(number)}

    monkeypatch.setattr(family_package_tracks, "_insert_interval_track_rows", capture)
    monkeypatch.setattr(family_package_tracks, "TRACK_PROGRESS_LINES", 1)
    result = await probe.run(
        family_package_tracks._store_track_rows(
            object(),  # type: ignore[arg-type]
            lines(),
            left_out=1,
            value_transform=lambda value: value * 2,
            progress=report,
        )
    )

    assert not probe.held
    assert stored == [[1, 3, 4], [5, 6, 7], [8, 9]]
    assert result == {"processed": 11, "inserted": 8, "skipped": 3}
    assert reports[-1] == result


# Newer runs write, per embryo, the sites their APCAD read (the parents homozygous for opposite
# alleles, the embryo read deep enough). The cohort's AF sits beside the embryo's own raw_AF.
APCAD_TABLE_HEADER = (
    '"CHROM","POS","ID","REF","ALT","QUAL","FILTER","VariantKey","RAF","AF","Indiv","gt_GT",'
    '"gt_DP","gt_GT_alleles","raw_AF","source"\n'
)


def _apcad_table(embryo: str) -> str:
    return APCAD_TABLE_HEADER + (
        f'"chr1",100,"1:100:A:G","A","G",50,"PASS",1,"0.4","0.5","{embryo}","0/1",14,"A/G",0.42,"mat"\n'
        f'"chr1",200,"1:200:C:T","C","T",60,"PASS",2,"0.3","0.25","{embryo}","0/1",13,"C/T",0.61,"pat"\n'
    )


def test_discovery_reads_the_pipelines_apcad_table_in_place_of_the_trio_vcf(tmp_path: Path) -> None:
    # The owner's decision of 2026-10-30: the points the laboratory's plots and the PCF rest on.
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "apcad/EMB1_APCAD_parental_data.csv", _apcad_table("EMB1"))

    result = _discover(root)

    apcad = yaml.safe_load(result.manifest_yaml)["datasets"]["apcad"]
    # Per embryo: EMB1's table, EMB2's trio VCF (its run wrote no table).
    assert apcad["per_sample"] == {
        "EMB1": {"file": "apcad/EMB1_APCAD_parental_data.csv"},
        "EMB2": {
            "vcf": "split_trio/filter_trio/EMB2.trio_filtered.vcf.gz",
            "index": "split_trio/filter_trio/EMB2.trio_filtered.vcf.gz.tbi",
        },
    }
    availability = next(item for item in result.datasets if item.dataset_type == "apcad")
    assert availability.message == "Available as the pipeline's APCAD table for 1 embryo(s) and a trio VCF for 1 embryo(s)"
    assert {(file.role, file.sample_id) for file in availability.files} == {
        ("file", "EMB1"),
        ("vcf", "EMB2"),
        ("index", "EMB2"),
    }


@pytest.mark.asyncio
async def test_the_pipelines_apcad_table_gives_the_embryos_allele_fraction_and_its_parent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    inserted: list[dict[str, Any]] = []

    async def capture(_session: Any, rows: list[dict[str, Any]]) -> None:
        inserted.extend(rows)

    monkeypatch.setattr(family_package_tracks, "_insert_interval_track_rows", capture)
    path = _write(tmp_path / "EMB1_APCAD_parental_data.csv", _apcad_table("EMB1"))

    await family_package_apcad._import_apcad_interval_file(object(), sample_context=_sample_context("EMB1"), path=path)  # type: ignore[arg-type]

    # The embryo's raw_AF, never the cohort's AF; `source` gives the parent.
    assert [(row["chr"], row["end"], row["value"], row["origin"]) for row in inserted] == [
        ("1", 100, 0.42, "maternal"),
        ("1", 200, 0.61, "paternal"),
    ]
    metadata = json.loads(inserted[0]["metadata_json"])
    assert (metadata["ref"], metadata["alt"], metadata["filter"], metadata["qual"]) == ("A", "G", "PASS", "50")
    # Another table keeps its AF and its origin column, and has no `source` read.
    other = _write(tmp_path / "other.tsv", "chrom\tpos\tAF\torigin\tsource\nchr1\t300\t0.33\tpat\tmat\n")
    inserted.clear()
    await family_package_apcad._import_apcad_interval_file(object(), sample_context=_sample_context("EMB1"), path=other)  # type: ignore[arg-type]
    assert [(row["value"], row["origin"]) for row in inserted] == [(0.33, "paternal")]


def test_an_apcad_table_naming_another_embryo_fails_validation(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "apcad/EMB1_APCAD_parental_data.csv", _apcad_table("EMB2"))
    _write(root / "apcad/EMB2_APCAD_parental_data.csv", _apcad_table("EMB2"))

    validation, _bundle = _validated(root)

    assert validation.valid is False
    assert [(error.code, error.sample_id) for error in validation.errors] == [("apcad_table_sample_mismatch", "EMB1")]
    assert "is EMB2's (its Indiv column), not EMB1's" in validation.errors[0].message



# The segregation table of an embryo (nf-cmgg/copgtm): the sites where one parent is
# heterozygous and the other homozygous (group 2, the mother heterozygous; 3, the father; A, the
# homozygous parent carries the alternate allele; B, the reference), with the embryo's raw_AF.
SEGREGATION_TABLE_HEADER = (
    '"CHROM","POS","ID","REF","ALT","QUAL","FILTER","Indiv","gt_GT","gt_DP","source","raw_AF"\n'
)


def _segregation_table(embryo: str, rows: str | None = None) -> str:
    return SEGREGATION_TABLE_HEADER + (
        rows
        if rows is not None
        else (
            f'"chr9",1000,"9:1000:A:G","A","G",80,"PASS","{embryo}","0/1",24,"2B",0.34\n'
            f'"chr9",2000,"9:2000:C:T","C","T",90,"PASS","{embryo}","0/1",22,"2A",0.7\n'
            f'"chr9",3000,"9:3000:G:A","G","A",70,"PASS","{embryo}","0/0",25,"3B",0.0\n'
            f'"chr9",4000,"9:4000:T:C","T","C",60,"PASS","{embryo}","1/1",21,"3A",0.68\n'
            f'"chr9",5000,"9:5000:T:C","T","C",60,"PASS","{embryo}","0/1",21,"1A",0.5\n'
            f'"chr9",6000,"9:6000:T:C","T","C",60,"PASS","{embryo}","0/1",21,"2B",NA\n'
        )
    )


def test_discovery_names_an_embryos_segregation_table_beside_its_apcad_table(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "apcad/EMB1_APCAD_parental_data.csv", _apcad_table("EMB1"))
    _write(root / "apcad/EMB1_APCAD_segregation_data.csv", _segregation_table("EMB1"))

    result = _discover(root)

    apcad = yaml.safe_load(result.manifest_yaml)["datasets"]["apcad"]
    assert apcad["per_sample"]["EMB1"] == {
        "file": "apcad/EMB1_APCAD_parental_data.csv",
        "segregation": "apcad/EMB1_APCAD_segregation_data.csv",
    }
    availability = next(item for item in result.datasets if item.dataset_type == "apcad")
    assert availability.message == (
        "Available as the pipeline's APCAD table for 1 embryo(s), with its segregation table for 1"
        " and a trio VCF for 1 embryo(s)"
    )
    assert ("segregation", "EMB1") in {(file.role, file.sample_id) for file in availability.files}


def test_a_segregation_site_reads_as_the_fraction_of_the_allele_the_homozygous_parent_lacks(tmp_path: Path) -> None:
    path = _write(tmp_path / "EMB1_APCAD_segregation_data.csv", _segregation_table("EMB1"))
    with path.open() as handle:
        rows = [
            row
            for row in family_package_track_readers._segregation_rows(handle, sample_context=_sample_context("EMB1"), path=path)
            if row is not None
        ]

    # 2B and 3B: the embryo's alternate-allele fraction; 2A and 3A: one minus it. The origin is
    # the heterozygous parent. A group other than 2 or 3, or a site without raw_AF, is left out.
    assert [(row["chr"], row["start"], row["end"], round(row["value"], 2), row["origin"]) for row in rows] == [
        ("9", 999, 1000, 0.34, "maternal"),
        ("9", 1999, 2000, 0.3, "maternal"),
        ("9", 2999, 3000, 0.0, "paternal"),
        ("9", 3999, 4000, 0.32, "paternal"),
    ]
    assert {row["track_type"] for row in rows} == {"apcad_segregation"}
    metadata = json.loads(rows[1]["metadata_json"])
    assert (metadata["group"], metadata["raw_af"], metadata["dp"], metadata["sample_id"]) == ("2A", 0.7, 22, "EMB1")


@pytest.mark.asyncio
async def test_a_segregation_table_replaces_its_track_and_one_without_a_site_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    events: list[Any] = []

    async def capture(_session: Any, rows: list[dict[str, Any]]) -> None:
        events.append(("insert", len(rows)))

    async def delete(_session: Any, **kwargs: Any) -> None:
        events.append(("delete", kwargs["track_type"], kwargs["source"]))

    async def record(_session: Any, **kwargs: Any) -> None:
        events.append(("record", kwargs["track_type"], kwargs["row_count"]))

    class Session:
        async def commit(self) -> None:
            events.append("commit")

    monkeypatch.setattr(family_package_tracks, "_insert_interval_track_rows", capture)
    monkeypatch.setattr(family_package_tracks, "_delete_sample_interval_source", delete)
    monkeypatch.setattr(family_package_tracks, "upsert_interval_track_source", record)
    path = _write(tmp_path / "EMB1_APCAD_segregation_data.csv", _segregation_table("EMB1"))

    # Checked first: read up to its first site, nothing deleted or stored.
    assert await family_package_tracks._import_segregation_table(
        Session(), sample_context=_sample_context("EMB1"), path=path, check_only=True  # type: ignore[arg-type]
    ) == {}
    assert events == []
    result = await family_package_tracks._import_segregation_table(
        Session(), sample_context=_sample_context("EMB1"), path=path  # type: ignore[arg-type]
    )
    assert result["inserted"] == 4
    assert events == [
        ("delete", "apcad_segregation", "apcad"),
        ("insert", 4),
        ("record", "apcad_segregation", 4),
        "commit",
    ]
    empty = _write(tmp_path / "empty.csv", _segregation_table("EMB1", rows='"chr9",5000,".","T","C",60,"PASS","EMB1","0/1",21,"1A",0.5\n'))
    with pytest.raises(family_package_tracks.EmptyTrackFileError):
        await family_package_tracks._import_segregation_table(
            Session(), sample_context=_sample_context("EMB1"), path=empty, check_only=True  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_the_apcad_dataset_checks_every_segregation_table_before_it_replaces_a_track(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, str, bool]] = []

    async def fake_track_file(_session: Any, *, path: Path, selected_sample_id: str | None = None, check_only: bool = False, **_kwargs: Any) -> dict[str, Any]:
        calls.append(("apcad", path.name, check_only))
        return {selected_sample_id: {} if check_only else {"inserted": 2}}

    async def fake_segregation(_session: Any, *, sample_context: Any, path: Path, check_only: bool = False) -> dict[str, int]:
        calls.append(("segregation", path.name, check_only))
        return {} if check_only else {"inserted": 4}

    async def no_tracks(*_args: Any, **_kwargs: Any) -> int:
        return 0

    monkeypatch.setattr(family_package_datasets_pgt_nipt, "_import_apcad_track_file", fake_track_file)
    monkeypatch.setattr(family_package_datasets_pgt_nipt, "_import_segregation_table", fake_segregation)
    monkeypatch.setattr(family_package_dataset_job, "_interval_track_count", no_tracks)
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "apcad/EMB1_APCAD_parental_data.csv", _apcad_table("EMB1"))
    _write(root / "apcad/EMB1_APCAD_segregation_data.csv", _segregation_table("EMB1"))

    result = await family_package_datasets_pgt_nipt._import_apcad_dataset(_job(root, "apcad"))

    assert calls == [
        ("apcad", "EMB1_APCAD_parental_data.csv", True),
        ("segregation", "EMB1_APCAD_segregation_data.csv", True),
        ("apcad", "EMB2.trio_filtered.vcf.gz", True),
        ("apcad", "EMB1_APCAD_parental_data.csv", False),
        ("segregation", "EMB1_APCAD_segregation_data.csv", False),
        ("apcad", "EMB2.trio_filtered.vcf.gz", False),
    ]
    assert result.summary["EMB1"] == {"inserted": 2, "segregation": {"inserted": 4}}
    assert result.summary["EMB2"] == {"inserted": 2}


def test_a_segregation_table_naming_another_embryo_or_missing_fails_validation(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "apcad/EMB1_APCAD_parental_data.csv", _apcad_table("EMB1"))
    _write(root / "apcad/EMB1_APCAD_segregation_data.csv", _segregation_table("EMB2"))
    draft = _discover(root).manifest_yaml

    validation, _bundle = _validated(root, draft)

    assert [(error.code, error.sample_id) for error in validation.errors] == [("apcad_table_sample_mismatch", "EMB1")]
    assert validation.errors[0].message.startswith(
        "Segregation table apcad/EMB1_APCAD_segregation_data.csv is EMB2's (its Indiv column), not EMB1's"
    )
    (root / "apcad/EMB1_APCAD_segregation_data.csv").unlink()

    validation, _bundle = _validated(root, draft)

    assert validation.valid is False
    assert any("segregation" in error.message for error in validation.errors)

@pytest.mark.asyncio
async def test_a_large_trio_vcf_goes_in_as_few_large_inserts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # A per-embryo trio VCF holds about six million sites. In 5,000-row inserts that was
    # over a thousand ClickHouse parts per file in one partition: ClickHouse delayed the
    # inserts while it merged them until the client's socket read timed out.
    batches: list[int] = []

    async def capture(_session: Any, rows: list[dict[str, Any]]) -> None:
        batches.append(len(rows))

    monkeypatch.setattr(family_package_apcad, "_insert_interval_track_rows", capture)
    root = _write_copgtm_package(tmp_path / FAMILY)
    job = _job(root, "apcad")
    sites = 2 * family_package_tracks.INTERVAL_INSERT_BATCH_ROWS + 7
    body = "".join(
        f"chr1\t{100 + index}\t.\tA\tG\t50\tPASS\t.\tGT:AD\t0|0:.\t1|1:.\t0/1:6,4\n" for index in range(sites)
    )
    vcf = _write(
        root / "split_trio/filter_trio/EMB1.trio_filtered.vcf.gz",
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tFATHER1\tMOTHER1\tEMB1\n" + body,
    )

    results = await family_package_apcad._import_apcad_vcf_file(
        object(),  # type: ignore[arg-type]
        path=vcf,
        sample_contexts=job.sample_contexts,
        ped=job.bundle.ped,
        selected_sample_id="EMB1",
    )

    assert family_package_tracks.INTERVAL_INSERT_BATCH_ROWS >= 50_000
    assert results["EMB1"]["inserted"] == sites
    assert batches == [family_package_tracks.INTERVAL_INSERT_BATCH_ROWS] * 2 + [7]


@pytest.mark.asyncio
async def test_an_apcad_vcf_reports_the_bytes_of_it_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Millions of sites per embryo: the import reports how far into the file it is, from
    # which the job estimates the time left (import_progress).
    async def discard(_session: Any, _rows: list[dict[str, Any]]) -> None:
        return None

    monkeypatch.setattr(family_package_apcad, "_insert_interval_track_rows", discard)
    monkeypatch.setattr(family_package_apcad, "APCAD_PROGRESS_RECORDS", 1_000)
    root = _write_copgtm_package(tmp_path / FAMILY)
    job = _job(root, "apcad")
    body = "".join(
        f"chr1\t{100 + index}\t.\tA\tG\t50\tPASS\t.\tGT:AD\t0|0:.\t1|1:.\t0/1:6,4\n" for index in range(5_000)
    )
    vcf = _write(
        tmp_path / "EMB1.trio_filtered.vcf",
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tFATHER1\tMOTHER1\tEMB1\n" + body,
    )
    reports: list[dict[str, Any]] = []

    async def progress(stats: dict[str, Any]) -> None:
        reports.append(stats)

    await family_package_apcad._import_apcad_vcf_file(
        object(),  # type: ignore[arg-type]
        path=vcf,
        sample_contexts=job.sample_contexts,
        ped=job.bundle.ped,
        selected_sample_id="EMB1",
        progress=progress,
    )

    size = vcf.stat().st_size
    read = [report["bytes_read"] for report in reports]
    assert len(reports) == 5
    assert {report["bytes_total"] for report in reports} == {size}
    assert read == sorted(read) and read[0] < size / 2 and read[-1] <= size


@pytest.mark.asyncio
async def test_the_apcad_import_reads_each_embryos_trio_vcf_and_reports_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str | None, str, bool]] = []
    reports: list[FamilyImportDatasetSummary] = []

    async def fake_track_file(
        _session: Any,
        *,
        path: Path,
        selected_sample_id: str | None = None,
        progress: Any = None,
        check_only: bool = False,
        **_kwargs: Any,
    ) -> dict[str, Any]:
        calls.append((selected_sample_id, path.name, check_only))
        if check_only:
            # Read up to the embryo's first value, reporting nothing.
            return {selected_sample_id: {}}
        # Halfway through the embryo's file.
        await progress({"bytes_read": path.stat().st_size // 2})
        return {selected_sample_id: {"processed": 4, "inserted": 3, "skipped": 1}}

    async def no_tracks(*_args: Any, **_kwargs: Any) -> int:
        return 0

    async def progress(summary: FamilyImportDatasetSummary) -> None:
        reports.append(summary)

    monkeypatch.setattr(family_package_datasets_pgt_nipt, "_import_apcad_track_file", fake_track_file)
    monkeypatch.setattr(family_package_dataset_job, "_interval_track_count", no_tracks)
    root = _write_copgtm_package(tmp_path / FAMILY)

    result = await family_package_datasets_pgt_nipt._import_apcad_dataset(_job(root, "apcad", progress=progress))

    assert result.status == "imported"
    # Every embryo's file is checked before any embryo's track is cleared.
    assert calls == [
        ("EMB1", "EMB1.trio_filtered.vcf.gz", True),
        ("EMB2", "EMB2.trio_filtered.vcf.gz", True),
        ("EMB1", "EMB1.trio_filtered.vcf.gz", False),
        ("EMB2", "EMB2.trio_filtered.vcf.gz", False),
    ]
    assert result.summary == {
        "EMB1": {"processed": 4, "inserted": 3, "skipped": 1},
        "EMB2": {"processed": 4, "inserted": 3, "skipped": 1},
    }
    # Halfway through each embryo's file, then one report after each embryo, so a long
    # APCAD import keeps the job's heartbeat.
    assert [sorted(report.summary) for report in reports] == [
        ["bytes_read", "bytes_total"],
        ["EMB1"],
        ["EMB1", "bytes_read", "bytes_total"],
        ["EMB1", "EMB2"],
    ]
    assert {report.status for report in reports} == {"running"}
    # The bytes read are of both embryos' files: the second's count from the end of the first.
    first, second = (root / "split_trio/filter_trio" / f"{embryo}.trio_filtered.vcf.gz" for embryo in ("EMB1", "EMB2"))
    total = first.stat().st_size + second.stat().st_size
    assert [
        (report.summary["bytes_read"], report.summary["bytes_total"])
        for report in reports
        if "bytes_read" in report.summary
    ] == [
        (first.stat().st_size // 2, total),
        (first.stat().st_size + second.stat().st_size // 2, total),
    ]


# ---------------------------------------------------------------------------
# The mtDNA-Server table (one for all samples, no chrM VCF)
# ---------------------------------------------------------------------------

MITO_TABLE_HEADER = "ID\tFilter\tPos\tRef\tVariant\tVariantLevel\tCoverage\tGT\tType\tPhylotree17_haplogroups\n"


def _mito_table(*rows: str) -> str:
    return MITO_TABLE_HEADER + "".join(f"{row}\n" for row in rows)


MITO_ROWS = (
    "MOTHER1.depth_1x_chrM.bam\tPASS\t73\tA\tG\t1.00\t77\t1\t1\tH2",
    "MOTHER1.depth_1x_chrM.bam\tPASS\t3243\tA\tG\t0.21\t500\t0/1\t2\tH2",
    "EMB1.depth_10x_chrM.bam\tPASS\t73\tA\tG\t0.99\t900\t1\t1\tH2",
    "EMB1.depth_10x_chrM.bam\tPASS\t3243\tA\tG\t0.08\t880\t1/0\t2\tH2",
    # mutserve writes a deletion as D: not a base, so not a call the loader reads.
    "EMB1.depth_10x_chrM.bam\tPASS\t8270\tC\tD\t0.30\t850\t0/1\t2\tH2",
    "OTHER9.depth_1x_chrM.bam\tPASS\t73\tA\tG\t1.00\t60\t1\t1\tH2",
)


@pytest.mark.parametrize(
    ("haplogroups", "clades", "counts"),
    [("4247", "13", ("4247", "13")), ("471.0", "6.0", ("471", "6")), ("4247", "6.0", ("4247", "6"))],
    ids=["whole", "decimal", "one-of-each"],
)
def test_the_mito_tables_phylotree_counts_are_not_read_as_haplogroups(
    haplogroups: str, clades: str, counts: tuple[str, str]
) -> None:
    # mtDNA-Server writes how many PhyloTree 17 haplogroups and clades carry the variant, with
    # or without a decimal: the count is kept in one form, and names neither.
    from backend.app.services.annotation_table_parser import parse_mutserve_annotation_lines
    from backend.app.services.clickhouse_variant_ids import build_small_variant_id

    lookup = parse_mutserve_annotation_lines(
        [
            "ID\tFilter\tPos\tRef\tVariant\tVariantLevel\tPhylotree17_haplogroups\tPhylotree17_clades",
            f"MOTHER1.bam\tPASS\t73\tA\tG\t1.0\t{haplogroups}\t{clades}",
            "MOTHER1.bam\tPASS\t263\tA\tG\t1.0\tH2a2a1\tH2",
        ]
    )
    try:
        [counted] = lookup.get(build_small_variant_id("M", 73, "A", "G"), "M", 73, "A", "G") or [None]
        [named] = lookup.get(build_small_variant_id("M", 263, "A", "G"), "M", 263, "A", "G") or [None]
    finally:
        lookup.close()

    assert counted is not None and named is not None
    assert not {"haplogroup", "haplogroup_clades"} & counted.keys()
    assert (counted["haplogroup_count"], counted["haplogroup_clade_count"]) == counts
    assert (named["haplogroup"], named["haplogroup_clades"]) == ("H2a2a1", "H2")
    assert not {"haplogroup_count", "haplogroup_clade_count"} & named.keys()


@pytest.mark.parametrize(
    ("table_id", "member"),
    [
        ("EMB1.depth_10x_chrM.bam", "EMB1"),
        ("/hpc/run/EMB1_chrM.bam", "EMB1"),
        ("EMB1", "EMB1"),
        ("EMB10.depth_10x_chrM.bam", None),
        ("XEMB1.bam", None),
    ],
)
def test_a_mito_table_id_names_the_member_whose_bam_it_is(table_id: str, member: str | None) -> None:
    from backend.app.services.family_package_mito_table import table_id_member

    assert table_id_member(table_id, ["EMB1", "MOTHER1"]) == member


def test_a_members_rows_of_the_mito_table_become_its_chrm_vcf_and_annotation(tmp_path: Path) -> None:
    from backend.app.services.family_package_mito_table import mito_sample_calls, read_mito_table

    table = read_mito_table(_write(tmp_path / "variants.annotated.txt", _mito_table(*MITO_ROWS)))

    calls = mito_sample_calls(table, table_id="EMB1.depth_10x_chrM.bam", sample_id="EMB1", source="mito/x.txt")

    records = [line.split("\t") for line in calls.vcf_text.splitlines() if not line.startswith("#")]
    # A homoplasmic call is one allele, a heteroplasmic one two; the level is its AF.
    assert [(r[0], r[1], r[3], r[4], r[6], r[9]) for r in records] == [
        ("chrM", "73", "A", "G", "PASS", "1:900:0.99"),
        ("chrM", "3243", "A", "G", "PASS", "0/1:880:0.08"),
    ]
    assert (calls.records, calls.skipped) == (2, 1)
    assert calls.vcf_text.splitlines()[-3].endswith("\tFORMAT\tEMB1")
    # The annotation of its own rows only: the mother's level at 3243 is not EMB1's.
    assert len(calls.annotation_lines) == 4 and all(
        line.startswith("EMB1.") for line in calls.annotation_lines[1:]
    )


def test_discovery_reads_the_mito_table_per_member(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "mito/variants.annotated.txt", _mito_table(*MITO_ROWS))

    result = _discover(root)

    mito = yaml.safe_load(result.manifest_yaml)["datasets"]["mito"]
    assert mito["enabled"] is True
    assert mito["per_sample"] == {
        MOTHER: {"table": "mito/variants.annotated.txt", "table_id": "MOTHER1.depth_1x_chrM.bam"},
        "EMB1": {"table": "mito/variants.annotated.txt", "table_id": "EMB1.depth_10x_chrM.bam"},
    }
    availability = next(item for item in result.datasets if item.dataset_type == "mito")
    assert availability.message == (
        "Available as the mtDNA-Server table mito/variants.annotated.txt for 2 sample(s); its rows of "
        "OTHER9.depth_1x_chrM.bam name no member and are not imported"
    )
    # The discovered manifest validates.
    validation, _bundle = _validated(root, result.manifest_yaml)
    assert validation.valid is True, validation.errors


@pytest.mark.parametrize(
    ("entry", "code"),
    [
        ({"table": "mito/variants.annotated.txt", "table_id": "EMB2.depth_10x_chrM.bam"}, "mito_table_rows_missing"),
        ({"table": "mito/variants.annotated.txt"}, "mito_table_id_missing"),
        ({"table": "mito/absent.txt", "table_id": "EMB1.depth_10x_chrM.bam"}, "dataset_file_missing"),
    ],
)
def test_a_mito_table_entry_without_its_members_rows_fails_validation(
    tmp_path: Path, entry: dict[str, str], code: str
) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "mito/variants.annotated.txt", _mito_table(*MITO_ROWS))
    manifest = yaml.safe_load(_discover(root).manifest_yaml)
    manifest["datasets"]["mito"]["per_sample"] = {"EMB2": entry}

    validation, _bundle = _validated(root, manifest)

    assert validation.valid is False
    assert [(error.code, error.sample_id) for error in validation.errors] == [(code, "EMB2")]


@pytest.mark.asyncio
async def test_the_mito_import_reads_each_members_rows_of_the_table_as_its_chrm_vcf(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / "mito/variants.annotated.txt", _mito_table(*MITO_ROWS))
    job = _job(root, "mito")
    uploads: list[dict[str, Any]] = []
    scratch: list[Path] = []

    async def known(_session: Any, **_kwargs: Any) -> set[str]:
        return set(SAMPLES)

    async def upload(_session: Any, **kwargs: Any) -> dict[str, Any]:
        path = Path(kwargs["file"].file.name)
        scratch.append(path)
        annotations = kwargs["vep_annotations"]
        uploads.append(
            {
                "sample_column": kwargs["sample_column"],
                "aliases": kwargs["sample_aliases"],
                "format": kwargs["format_hint"],
                "scope": kwargs["overwrite_scope"],
                "records": [line for line in path.read_text(encoding="utf-8").splitlines() if line.startswith("chrM")],
                "annotated": annotations.row_count if annotations is not None else 0,
            }
        )
        return {"inserted": 1}

    async def record_mtdna(_session: Any, **_kwargs: Any) -> None:
        return None

    patch_dataset_modules(monkeypatch, "known_vcf_sample_ids", known)
    patch_dataset_modules(monkeypatch, "upload_family_small_variant_file", upload)
    monkeypatch.setattr(family_package_datasets_mito, "record_sample_mtdna_metadata", record_mtdna)

    summary = await family_package_datasets_mito._import_mito_dataset(job)

    assert summary.status == "imported"
    assert [(item["sample_column"], item["aliases"], item["format"], item["scope"]) for item in uploads] == [
        (MOTHER, {MOTHER: MOTHER}, "mito", "samples"),
        ("EMB1", {"EMB1": "EMB1"}, "mito", "samples"),
    ]
    assert [len(item["records"]) for item in uploads] == [2, 2]
    # Each member's own annotation rows (EMB1's deletion row included, as mutserve wrote it).
    assert [item["annotated"] for item in uploads] == [2, 3]
    # The chrM VCFs written for the loader are gone once the dataset is done.
    assert scratch and not any(path.exists() for path in scratch)


@pytest.mark.asyncio
async def test_a_member_whose_mito_table_holds_only_counts_gets_no_haplogroup(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(
        root / "mito/variants.annotated.txt",
        _mito_table(
            "MOTHER1.depth_1x_chrM.bam\tPASS\t73\tA\tG\t1.00\t77\t1\t1\t471.0",
            "MOTHER1.depth_1x_chrM.bam\tPASS\t263\tA\tG\t1.00\t80\t1\t1\t471.0",
            "EMB1.depth_10x_chrM.bam\tPASS\t73\tA\tG\t0.99\t900\t1\t1\t4247",
        ),
    )
    recorded: dict[str, dict[str, Any]] = {}

    async def known(_session: Any, **_kwargs: Any) -> set[str]:
        return set(SAMPLES)

    async def upload(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {"inserted": 1}

    async def record(_session: Any, *, sample_context: SampleMetadataContext, mtdna: dict[str, Any]) -> None:
        recorded[sample_context.sample_id] = mtdna

    patch_dataset_modules(monkeypatch, "known_vcf_sample_ids", known)
    patch_dataset_modules(monkeypatch, "upload_family_small_variant_file", upload)
    monkeypatch.setattr(family_package_datasets_mito, "record_sample_mtdna_metadata", record)

    summary = await family_package_datasets_mito._import_mito_dataset(_job(root, "mito"))

    assert summary.status == "imported"
    # Recorded as none, so a haplogroup of the calls this import replaced does not stay.
    assert recorded == {MOTHER: {}, "EMB1": {}}


@pytest.mark.asyncio
async def test_the_pipelines_haplotype_origin_is_recorded_on_the_family(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    recorded: list[dict[str, Any]] = []

    async def record(_session: Any, *, family_uuid: str, haplotype_origin: dict[str, Any]) -> None:
        recorded.append(haplotype_origin)

    monkeypatch.setattr(family_package_datasets_small_variants, "_record_family_haplotype_origin", record)
    root = _write_copgtm_package(tmp_path / FAMILY)

    origin = await family_package_datasets_small_variants._record_pipeline_haplotype_origin(_job(root, "haplotypes"))

    assert origin == {
        "parent": MOTHER,
        "haplotypes": [
            {"haplotype": "H1", "affected": 0, "normal": 500},
            {"haplotype": "H2", "affected": 400, "normal": 0},
        ],
        "conclusion": f"{MOTHER}: H1 is normal haplotype and H2 is affected haplotype.",
        "files": {
            "haplotype_origin": f"phasing/haplotype_origin/{MOTHER}_affected_normal_haplotype.csv",
            "haplotype_conclusion": f"phasing/haplotype_origin/{MOTHER}_haplotype_conclusion.txt",
        },
    }
    assert recorded == [origin]


def test_a_haplotype_origin_table_is_read_by_its_columns_or_not_at_all() -> None:
    parse = family_package_datasets_small_variants.parse_haplotype_origin_text
    assert parse("sites,haplotype,normal,affected\n900,H1,500,0\n400,H2,,400\n") == [
        {"haplotype": "H1", "affected": 0, "normal": 500},
        {"haplotype": "H2", "affected": 400, "normal": None},
    ]
    assert parse("haplotype,affected\nH1,0\n") == []
    assert parse("") == []


@pytest.mark.asyncio
async def test_a_package_whose_haplotype_origin_files_say_nothing_records_none(tmp_path: Path) -> None:
    root = _write_copgtm_package(tmp_path / FAMILY)
    _write(root / f"phasing/haplotype_origin/{MOTHER}_affected_normal_haplotype.csv", "")
    _write(root / f"phasing/haplotype_origin/{MOTHER}_haplotype_conclusion.txt", "\n")

    assert await family_package_datasets_small_variants._record_pipeline_haplotype_origin(_job(root, "haplotypes")) is None


@pytest.mark.asyncio
async def test_a_qc_dataset_without_files_records_nothing(tmp_path: Path) -> None:
    root = tmp_path / FAMILY
    root.mkdir()
    job = DatasetImportJob(
        session=object(),  # type: ignore[arg-type]
        bundle=FamilyPackageBundle(
            root=root,
            manifest=PackageManifest(),
            ped=ParsedPed(family_ids=[], members=[], sample_ids=[], text=""),
            kept_manifest_text="{}",
        ),
        dataset=ManifestDataset(),
        summary=FamilyImportDatasetSummary(dataset_type="qc", enabled=True, status="valid"),
        family_context=_family_context(),
        sample_contexts={},
    )

    result = await family_package_datasets_qc._import_qc_dataset(job)

    assert result.status == "registered"
