"""Discovery, parsing and validation for the long-read (nf-core/lrsvar) package layout.

The pipeline writes ``<dataset>/<sample_id>/[annotation/]<sample_id>_<suffix>``, embeds
tool versions in filenames, and names VCF sample columns after its own intermediate
files rather than the sample. These tests pin the behaviour that makes such a package
import: version-tolerant discovery, sample-name resolution, and the new dataset types.
"""

from pathlib import Path

import gzip
import tempfile

import pytest

from app.services.family_package_common import (
    CNV_SOURCE,
    SUPPORTED_DATASETS,
    read_vcf_sample_columns,
    resolve_vcf_sample_id,
    vcf_sample_alias_map,
)
from app.services.family_package_discovery import _build_manifest_payload
from app.services.family_package_patterns import (
    DATASET_PATTERNS,
    _choose_candidate_path,
    _glob_candidate_paths,
    _natural_sort_key,
)
from app.services.family_package_variants import _iter_cnv_structural_records
from app.services.family_package_validation import _validate_dataset
from app.services.family_package_qc import (
    extract_pipeline_versions,
    parse_mosdepth_summary_text,
    parse_nanostats_text,
    parse_pipeline_params,
)
from app.services.clickhouse_variant_ids import build_small_variant_id
from app.services.family_package_common import ManifestDataset, PackageManifest
from app.services.annotation_table_parser import parse_mutserve_annotation_lines, parse_mutserve_annotation_path
from backend.tests._package_dataset_fakes import patch_dataset_modules


PACBIO_SNV_PATTERNS = DATASET_PATTERNS["snv"]
PACBIO_SV_PATTERNS = DATASET_PATTERNS["sv_needlr"]


def _touch(path: Path, content: str = "x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Version-tolerant discovery
# ---------------------------------------------------------------------------


def test_natural_sort_orders_embedded_versions_numerically() -> None:
    # Lexicographic order would put needLR.10.0 before needLR.4.0 and pick the older
    # annotation release as "newest".
    values = ["a.needLR.4.0.vcf.gz", "a.needLR.10.0.vcf.gz", "a.needLR.3.1.vcf.gz"]
    assert sorted(values, key=_natural_sort_key) == [
        "a.needLR.3.1.vcf.gz",
        "a.needLR.4.0.vcf.gz",
        "a.needLR.10.0.vcf.gz",
    ]


def test_glob_pattern_resolves_versioned_needlr_filename(tmp_path: Path) -> None:
    _touch(tmp_path / "sv/S1/annotation/S1_sv_phased.needLR.3.1.vcf.gz")
    _touch(tmp_path / "sv/S1/annotation/S1_sv_phased.needLR.4.0.vcf.gz")

    value, exists = _choose_candidate_path(
        tmp_path, PACBIO_SV_PATTERNS["family_vcf"], family_id="F1", sample_id="S1"
    )

    assert exists is True
    # The concrete path, never the pattern: validation and import treat manifest values
    # as literal paths and would fail on a '*'.
    assert value == "sv/S1/annotation/S1_sv_phased.needLR.4.0.vcf.gz"
    assert "*" not in value


def test_unmatched_glob_falls_back_to_a_literal_expected_path(tmp_path: Path) -> None:
    value, exists = _choose_candidate_path(
        tmp_path, PACBIO_SV_PATTERNS["family_vcf"], family_id="F1", sample_id="S1"
    )

    assert exists is False
    assert "*" not in value


def test_glob_candidates_cannot_escape_the_package_root(tmp_path: Path) -> None:
    _touch(tmp_path / "outside/secret.vcf.gz")
    root = tmp_path / "package"
    root.mkdir()

    assert _glob_candidate_paths(root, "../outside/*.vcf.gz") == []
    assert _glob_candidate_paths(root, "**/../../outside/*.vcf.gz") == []


def test_paraphase_glob_tolerates_a_suffixed_sample_directory(tmp_path: Path) -> None:
    # A copied package can carry a suffixed per-sample directory ("S1 2").
    _touch(tmp_path / "paraphase/S1 2/S1.paraphase.json", "{}")

    value, exists = _choose_candidate_path(
        tmp_path,
        DATASET_PATTERNS["paraphase"]["json"],
        family_id="F1",
        sample_id="S1",
    )

    assert exists is True
    assert value == "paraphase/S1 2/S1.paraphase.json"


def test_single_sample_family_resolves_the_per_sample_annotated_snv_vcf(tmp_path: Path) -> None:
    _touch(tmp_path / "snv/S1/annotation/S1_annot.vcf.gz")
    _touch(tmp_path / "snv/S1/annotation/S1_annot.vcf.gz.tbi")

    value, exists = _choose_candidate_path(
        tmp_path, PACBIO_SNV_PATTERNS["family_vcf"], family_id="F1", sample_id="S1"
    )

    assert (value, exists) == ("snv/S1/annotation/S1_annot.vcf.gz", True)


def test_multi_sample_family_does_not_present_one_sample_as_the_family_callset(
    tmp_path: Path,
) -> None:
    # Two samples: the per-sample annotated VCFs must NOT be picked as the family
    # callset, which would silently present one member's genotypes as the family's. They
    # are proposed as one VCF per sample instead, and a sample without one is named.
    # The long-read pipeline's DeepVariant callset: its header names the caller.
    _gz_text(
        tmp_path / "snv/S1/annotation/S1_annot.vcf.gz",
        "##fileformat=VCFv4.2\n##DeepVariant_version=1.6.1\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\n",
    )
    _touch(tmp_path / "snv/S1/annotation/S1_annot.vcf.gz.tbi")

    payload, availability = _build_manifest_payload(
        root=tmp_path,
        family_id="F1",
        sample_ids=["S1", "S2"],
        errors=[],
    )

    snv = next(item for item in availability if item.dataset_type == "snv")
    block = payload["datasets"]["snv"]
    assert "family_vcf" not in block
    assert block["per_sample"] == {
        "S1": {
            "vcf": "snv/S1/annotation/S1_annot.vcf.gz",
            "index": "snv/S1/annotation/S1_annot.vcf.gz.tbi",
        }
    }
    # Declared by its caller, which the header names.
    assert block["source_format"] == "deepvariant"
    assert snv.samples == ["S1"]
    assert snv.message is not None and "none for S2, which would have no calls" in snv.message


# ---------------------------------------------------------------------------
# VCF sample-name resolution
# ---------------------------------------------------------------------------


def test_resolve_vcf_sample_id_strips_tool_suffixes() -> None:
    family = {"HG002"}
    assert resolve_vcf_sample_id("HG002", family) == "HG002"
    # TRGT names the column after its sorted input alignment.
    assert resolve_vcf_sample_id("HG002_sort", family) == "HG002"
    # longphase names it after its own output prefix.
    assert resolve_vcf_sample_id("HG002_sv_phased", family) == "HG002"
    # An unrelated name is not silently coerced onto a family sample.
    assert resolve_vcf_sample_id("Sample0", family) is None


def test_resolve_vcf_sample_id_prefers_the_longest_matching_sample_id() -> None:
    # A short id must not shadow a longer one that shares its prefix.
    assert resolve_vcf_sample_id("S10_sort", {"S1", "S10"}) == "S10"


def test_declared_alias_overrides_the_heuristics() -> None:
    assert resolve_vcf_sample_id("weird-name", {"S1"}, declared="S1") == "S1"


def test_single_column_per_sample_vcf_binds_to_the_declared_sample() -> None:
    # HiFiCNV writes its internal slot name; the manifest says which sample the file
    # is for, and a one-column VCF under that entry belongs to that sample.
    aliases, unresolved = vcf_sample_alias_map(["Sample0"], {"HG002"}, target_sample_id="HG002")
    assert aliases == {"Sample0": "HG002"}
    assert unresolved == []


def test_unresolvable_family_level_columns_are_reported() -> None:
    aliases, unresolved = vcf_sample_alias_map(["S1_sort", "Stranger"], {"S1", "S2"})
    assert aliases == {"S1_sort": "S1"}
    assert unresolved == ["Stranger"]


def test_a_declared_sample_on_a_multi_column_vcf_is_refused() -> None:
    from app.services.family_package_common import VcfSampleColumnError

    family = {"PROBAND", "MOTHER", "FATHER1"}
    columns = ["PROBAND", "MOTHER", "FATHER1"]
    with pytest.raises(VcfSampleColumnError, match="all resolve to the sample PROBAND"):
        vcf_sample_alias_map(columns, family, declared="PROBAND")
    # Without a declaration each column keeps its own sample; a one-column file honours it.
    assert vcf_sample_alias_map(columns, family) == ({}, [])
    assert vcf_sample_alias_map(["weird-name"], family, declared="PROBAND") == ({"weird-name": "PROBAND"}, [])
    # Two columns that the suffix rules bind to one sample are refused as well.
    with pytest.raises(VcfSampleColumnError):
        vcf_sample_alias_map(["PROBAND", "PROBAND_sort"], family)


def test_package_validation_refuses_a_trio_snv_vcf_with_a_declared_sample(tmp_path: Path) -> None:
    from app.services.family_package_common import ManifestDataset
    from app.services.family_package_variant_checks import _check_snv_columns_one_sample_each

    family = {"PROBAND", "MOTHER", "FATHER1"}
    columns = ["PROBAND", "MOTHER", "FATHER1"]

    def codes(**extra: str) -> list[str]:
        errors: list = []
        _check_snv_columns_one_sample_each(ManifestDataset.model_validate(extra), columns, family, errors)
        return [issue.code for issue in errors]

    assert codes(vcf_sample="PROBAND") == ["dataset_vcf_sample_shared"]
    assert codes() == []


def test_read_vcf_sample_columns_reads_only_the_header(tmp_path: Path) -> None:
    path = tmp_path / "calls.vcf.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("##fileformat=VCFv4.2\n")
        handle.write("#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSample0\n")
        handle.write("chr1\t1\t.\tN\t<DEL>\t.\tPASS\tSVTYPE=DEL\tGT:CN\t0/1:1\n")

    assert read_vcf_sample_columns(path) == ["Sample0"]


def test_read_vcf_sample_columns_handles_a_sample_less_vcf(tmp_path: Path) -> None:
    # The annotated NeedlR VCF has only the eight fixed columns.
    path = tmp_path / "sv.vcf"
    _touch(path, "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n")

    assert read_vcf_sample_columns(path) == []


# ---------------------------------------------------------------------------
# CNV records
# ---------------------------------------------------------------------------


CNV_VCF = """##fileformat=VCFv4.2
##INFO=<ID=SVTYPE,Number=1,Type=String,Description="Type of the SV.">
##INFO=<ID=SVLEN,Number=1,Type=Integer,Description="Length of the SV">
##INFO=<ID=END,Number=1,Type=Integer,Description="End position">
##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl VEP. Format: Allele|Consequence|IMPACT|SYMBOL|Gene">
##FORMAT=<ID=CN,Number=1,Type=Float,Description="Copy number">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSample0
chr1\t1000\t.\tN\t<DEL>\t57\tPASS\tSVTYPE=DEL;END=5000;SVLEN=4000;CSQ=deletion|transcript_ablation|HIGH|BRCA1|ENSG1,deletion|transcript_ablation|HIGH|NBR2|ENSG2\tGT:CN\t0/1:1
chr2\t2000\t.\tN\t<DUP>\t12\tTARGET_SIZE\tSVTYPE=DUP;END=9000;SVLEN=7000\tGT:CN\t1/1:4
"""


def test_cnv_records_bind_to_the_manifest_sample_not_the_vcf_column() -> None:
    records = _iter_cnv_structural_records(CNV_VCF, sample_id="HG002")

    assert [record.calls[0].sample for record in records] == ["HG002", "HG002"]


def test_cnv_records_capture_copy_number_type_and_filters() -> None:
    deletion, duplication = _iter_cnv_structural_records(CNV_VCF, sample_id="HG002")

    assert (deletion.sv_type, deletion.start, deletion.end, deletion.sv_len) == ("DEL", 1000, 5000, 4000)
    assert deletion.calls[0].copy_number == 1
    assert deletion.filters == ["PASS"]
    assert duplication.sv_type == "DUP"
    # Copy number, not just GT: 1/1 alone cannot distinguish CN=4 from CN=6.
    assert duplication.calls[0].copy_number == 4
    assert duplication.filters == ["TARGET_SIZE"]


def test_cnv_genes_come_from_the_vep_csq_field() -> None:
    # This caller records overlapping genes only in CSQ; without them the CNV dosage
    # scoring has nothing to work with.
    deletion, duplication = _iter_cnv_structural_records(CNV_VCF, sample_id="HG002")

    assert deletion.gene_symbols == ["BRCA1", "NBR2"]
    assert duplication.gene_symbols == []


def test_cnv_records_are_tagged_with_their_own_source() -> None:
    records = _iter_cnv_structural_records(CNV_VCF, sample_id="HG002")

    assert {record.source for record in records} == {CNV_SOURCE}
    # Source-scoped ids keep a depth-based CNV call from overwriting an alignment-based
    # SV call at the same coordinates.
    assert all(record.variant_id.endswith(CNV_SOURCE) for record in records)


# ---------------------------------------------------------------------------
# QC / pipeline-run parsers
# ---------------------------------------------------------------------------


NANOSTATS = """General summary:
Mean read length:                 11,981.4
Mean read quality:                    26.4
Median read length:               11,798.0
Median read quality:                  32.1
Number of reads:               5,038,912.0
Read length N50:                  14,283.0
Total bases:              60,373,225,167.0
Number, percentage and megabases of reads above quality cutoffs
>Q20:\t4736066 (94.0%) 55943.9Mb
Top 5 longest reads and their mean basecall quality score
1:\t47768 (20.6; m84299/171835517/ccs)
"""


def test_nanostats_parser_reads_the_summary_and_quality_cutoffs() -> None:
    metrics = parse_nanostats_text(NANOSTATS)

    assert metrics["mean_read_length"] == 11981.4
    assert metrics["read_length_n50"] == 14283.0
    assert metrics["read_count"] == 5038912.0
    assert metrics["total_bases"] == 60373225167.0
    assert metrics["quality_cutoffs"]["q20"] == {"reads": 4736066, "percent": 94.0}
    # The per-read "top 5" listing is detail, not a summary metric.
    assert "1" not in metrics


MOSDEPTH_SUMMARY = """chrom\tlength\tbases\tmean\tmin\tmax
chr1\t248956422\t4733592330\t19.01\t0\t10541
chr1_region\t248956422\t4733592330\t19.01\t0\t10541
chrM\t16569\t25801000\t1557.21\t0\t2000
total\t3099851116\t57549232303\t18.57\t0\t43890
"""


def test_mosdepth_summary_parser_lifts_genome_and_mito_depth() -> None:
    depth = parse_mosdepth_summary_text(MOSDEPTH_SUMMARY, over_targets=False)

    assert depth["mean_depth"] == 18.57
    assert depth["mito_mean_depth"] == 1557.21
    # The duplicated *_region rows must not double the per-chromosome map.
    assert set(depth["mean_depth_by_chromosome"]) == {"chr1", "chrM"}
    assert "target_mean_depth" not in depth


# A targeted run's mosdepth over its target BED (LR-AS, adaptive sampling): the plain rows
# spread its reads over whole contigs, the *_region rows hold the depth over the targets.
# Synthetic numbers; chrM is a target as a whole, read at 20,000x as in a tissue rich in
# mitochondria, so total_region (196x) says nothing of the nuclear targets (32x).
MOSDEPTH_ON_TARGET_SUMMARY = """chrom\tlength\tbases\tmean\tmin\tmax
chr1\t248956422\t32371000\t0.13\t0\t60
chr1_region\t1000000\t30000000\t30.00\t0\t60
chr2\t242193529\t31485000\t0.13\t0\t60
chr2_region\t1000000\t34000000\t34.00\t0\t60
chrM\t16569\t331380000\t20000.00\t900\t26000
chrM_region\t16569\t331380000\t20000.00\t900\t26000
total\t3099851116\t589000000\t0.19\t0\t26000
total_region\t2016569\t395380000\t196.07\t0\t26000
"""


def test_a_targeted_runs_depth_is_read_over_its_nuclear_targets_and_never_genome_wide() -> None:
    depth = parse_mosdepth_summary_text(MOSDEPTH_ON_TARGET_SUMMARY, over_targets=True)

    # The nuclear targets' bases over their length, chrM left out: 64 Mb over 2 Mb.
    assert depth["target_mean_depth"] == 32.0
    assert depth["mito_mean_depth"] == 20000.0
    # The genome-wide 0.19x is not the run's depth: a whole-genome cut-off on mean_depth must
    # never judge it.
    assert "mean_depth" not in depth
    assert depth["mean_depth_by_chromosome"] == {"chr1": 30.0, "chr2": 34.0, "chrM": 20000.0}


SOFTWARE_VERSIONS = """BAM_SORT:
samtools: 1.23.1
ENSEMBLVEP_VEP_CNV:
ensemblvep: 116.0
ENSEMBLVEP_VEP_SNV:
ensemblvep: 115.2
MUTSERVE_ANNOTATE:
mutserve: mtDNA Variant Detection Tools v2.0.3
https://github.com/seppinho/mutserve
(c) Sebastian Schoenherr
Workflow:
    nf-core/lrsvar: v1.0.0dev
    Nextflow: 26.04.3
"""


def test_pipeline_version_parser_survives_a_tool_that_prints_a_banner() -> None:
    # The banner lines make the file invalid YAML; losing every version because one
    # tool is chatty would silently break the traceability record.
    modules = extract_pipeline_versions(SOFTWARE_VERSIONS)

    assert modules["samtools"]["version"] == "1.23.1"
    assert modules["mutserve"]["version"].endswith("v2.0.3")
    assert modules["nf-core/lrsvar"]["version"] == "v1.0.0dev"
    # A URL inside the banner is not a tool.
    assert "https" not in modules


def test_pipeline_version_parser_keeps_both_versions_of_a_tool_run_twice() -> None:
    modules = extract_pipeline_versions(SOFTWARE_VERSIONS)

    assert "116.0" in modules["ensemblvep"]["version"]
    assert "115.2" in modules["ensemblvep"]["version"]
    assert "ENSEMBLVEP_VEP_SNV" in modules["ensemblvep"]["detail"]


def test_pipeline_params_parser_keeps_analysis_settings_and_drops_site_paths() -> None:
    parameters = parse_pipeline_params(
        '{"genome": "GRCh38", "snv_caller": "deepvariant",'
        ' "fasta": "/scratch/refs/GRCh38.fna", "max_cpus": 192}'
    )

    assert parameters["genome"] == "GRCh38"
    assert parameters["snv_caller"] == "deepvariant"
    # The reference is identified by name; the cluster path is site-specific noise.
    assert parameters["fasta"] == "GRCh38.fna"
    assert "max_cpus" not in parameters


def test_malformed_pipeline_params_do_not_raise() -> None:
    assert parse_pipeline_params("not json") == {}


# ---------------------------------------------------------------------------
# Validation of the new dataset types
# ---------------------------------------------------------------------------


def test_every_supported_dataset_reaches_a_validator(tmp_path: Path) -> None:
    # A dataset added to SUPPORTED_DATASETS without a validator branch would be
    # reported as status="error" with no error recorded, leaving the package "valid".
    for dataset_type in SUPPORTED_DATASETS:
        errors: list = []
        summary = _validate_dataset(
            root=tmp_path,
            dataset_type=dataset_type,
            dataset=ManifestDataset(enabled=True),
            ped_sample_ids={"S1"},
            errors=errors,
        )
        assert summary.status != "error" or errors, (
            f"{dataset_type} reports an error without recording one"
        )
        assert "dataset_validator_missing" not in {issue.code for issue in errors}, (
            f"{dataset_type} has no validator branch"
        )


def test_qc_dataset_validates_with_only_optional_artefacts(tmp_path: Path) -> None:
    _touch(tmp_path / "qc/nanoplot/S1/S1NanoStats.txt", "General summary:\n")
    errors: list = []

    summary = _validate_dataset(
        root=tmp_path,
        dataset_type="qc",
        dataset=ManifestDataset(
            enabled=True,
            per_sample={"S1": {"read_stats": "qc/nanoplot/S1/S1NanoStats.txt"}},
        ),
        ped_sample_ids={"S1"},
        errors=errors,
    )

    assert (summary.status, errors) == ("valid", [])


def test_qc_dataset_without_any_artefact_is_an_error(tmp_path: Path) -> None:
    errors: list = []

    _validate_dataset(
        root=tmp_path,
        dataset_type="qc",
        dataset=ManifestDataset(enabled=True, per_sample={"S1": {}}),
        ped_sample_ids={"S1"},
        errors=errors,
    )

    assert "dataset_missing_path" in {issue.code for issue in errors}


def test_repeats_can_be_declared_per_sample(tmp_path: Path) -> None:
    # The long-read pipeline writes no joint TRGT VCF, so requiring family_vcf would
    # abort the whole package.
    _touch(tmp_path / "repeats/S1/S1_tr.vcf.gz")
    errors: list = []

    summary = _validate_dataset(
        root=tmp_path,
        dataset_type="repeats_trgt",
        dataset=ManifestDataset(
            enabled=True, per_sample={"S1": {"file": "repeats/S1/S1_tr.vcf.gz"}}
        ),
        ped_sample_ids={"S1"},
        errors=errors,
    )

    assert (summary.status, summary.samples, errors) == ("valid", ["S1"], [])


def test_pipeline_info_requires_at_least_one_run_record(tmp_path: Path) -> None:
    errors: list = []

    _validate_dataset(
        root=tmp_path,
        dataset_type="pipeline_info",
        dataset=ManifestDataset(enabled=True),
        ped_sample_ids={"S1"},
        errors=errors,
    )

    assert "dataset_missing_path" in {issue.code for issue in errors}


# ---------------------------------------------------------------------------
# Mitochondrial annotation (mutserve TSV)
# ---------------------------------------------------------------------------


MUTSERVE_TSV = (
    "ID\tFilter\tPos\tRef\tVariant\tVariantLevel\tCoverage\tMaplocus\t"
    "Phylotree17_haplogroups\tHelix_vaf_hom\n"
    "sample\tGERMLINE\t263\tA\tG\t0.98\t332\tMT-DLOOP2\tH\t0.9891725\n"
    "sample\tGERMLINE\t750\tA\tG\t.\t394\tMT-RNR1\tH,U\t.\n"
)


def test_mutserve_annotations_key_on_chrm_position_and_alleles(tmp_path: Path) -> None:
    path = _touch(tmp_path / "S1_snv_annot.txt", MUTSERVE_TSV)

    lookup = parse_mutserve_annotation_path(path)

    assert lookup is not None
    try:
        annotations = lookup.get(build_small_variant_id("M", 263, "A", "G"), "M", 263, "A", "G")
        assert annotations is not None
        annotation = annotations[0]
        assert annotation["variant_level"] == "0.98"
        assert annotation["coverage"] == "332"
        assert annotation["gene"] == "MT-DLOOP2"
        assert annotation["haplogroup"] == "H"
        assert annotation["helix_af"] == "0.9891725"
    finally:
        lookup.close()


def test_mutserve_id_column_is_never_read_as_an_rsid(tmp_path: Path) -> None:
    # The column holds the caller's sample label ("sample"); the VEP parser's alias
    # list would otherwise store it as the rsid of every mitochondrial variant.
    path = _touch(tmp_path / "S1_snv_annot.txt", MUTSERVE_TSV)

    lookup = parse_mutserve_annotation_path(path)

    assert lookup is not None
    try:
        annotations = lookup.get(build_small_variant_id("M", 263, "A", "G"), "M", 263, "A", "G")
        assert annotations is not None
        assert "rsid" not in annotations[0]
        assert "sample" not in annotations[0].values()
    finally:
        lookup.close()


def test_empty_mutserve_annotation_file_yields_no_lookup(tmp_path: Path) -> None:
    # A header-only file is the normal outcome for a run with nothing to annotate;
    # returning an empty lookup would suppress the VCF's own annotations.
    path = _touch(tmp_path / "S1_sv_annot.txt", "ID\tFilter\tPos\tRef\tVariant\n")

    assert parse_mutserve_annotation_path(path) is None


def test_missing_mutserve_annotation_file_yields_no_lookup(tmp_path: Path) -> None:
    assert parse_mutserve_annotation_path(tmp_path / "absent.txt") is None


def test_a_mutserve_parse_that_fails_leaves_no_temporary_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The lookup is an SQLite file in the temporary directory, which on Cloud Run is memory.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    lookup = parse_mutserve_annotation_lines(MUTSERVE_TSV.splitlines(keepends=True))
    assert len(list(tmp_path.iterdir())) == 1
    lookup.close()
    assert list(tmp_path.iterdir()) == []

    def unreadable():
        yield from MUTSERVE_TSV.splitlines(keepends=True)
        raise OSError("read failed")

    with pytest.raises(OSError, match="read failed"):
        parse_mutserve_annotation_lines(unreadable())
    assert list(tmp_path.iterdir()) == []


# ---- chrM structural variants (Sniffles2 --mosaic -c chrM) ----------------------------

_MITO_SV_HEADER = (
    "##fileformat=VCFv4.2\n"
    "##source=Sniffles2_2.7.3\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSample0\n"
)


def _mito_sv_line(start: int, end: int, gt: str, vaf: float, dv: int, *, chrom: str = "chrM") -> str:
    return (
        f"{chrom}\t{start}\tSniffles2.DEL.1M0\tN\t<DEL>\t60\tPASS\t"
        f"PRECISE;SVTYPE=DEL;SVLEN=-{end - start};END={end};SUPPORT={dv};VAF={vaf}\t"
        f"GT:GQ:DR:DV\t{gt}:60:{400 - dv}:{dv}\n"
    )


def test_mito_sv_records_keep_the_deletion_its_heteroplasmy_and_genes() -> None:
    """The common 4977 bp deletion (m.8470-13447) at 35% heteroplasmy."""
    from app.services.family_package_variants import _iter_mito_sv_records

    text_value = _MITO_SV_HEADER + (
        _mito_sv_line(8470, 13447, "0/1", 0.35, 140)
        # Genotyped, no support: not a call.
        + _mito_sv_line(3000, 3400, "0/0", 0.0, 0)
        # Not chrM.
        + _mito_sv_line(1000, 5000, "0/1", 0.5, 20, chrom="chr1")
    )

    records = _iter_mito_sv_records(text_value, sample_id="PROBAND")

    assert len(records) == 1
    record = records[0]
    assert (record.chr, record.start, record.end, record.sv_type, record.source) == ("M", 8470, 13447, "DEL", "mito_sv")
    assert record.sv_len == -4977
    assert record.variant_id != "Sniffles2.DEL.1M0"
    assert ["MT-ATP8", "MT-ND5"] == [gene for gene in record.gene_symbols if gene in {"MT-ATP8", "MT-ND5"}]
    assert "MT-ND1" not in record.gene_symbols
    assert [(call.sample, call.gt, call.read_support) for call in record.calls] == [("PROBAND", "0/1", 140)]
    assert record.annotations[0]["sample"] == "PROBAND"
    assert record.annotations[0]["heteroplasmy"] == 0.35


def test_mito_sv_records_of_two_samples_merge_into_one_sv() -> None:
    from app.services.family_package_variants import _iter_mito_sv_records, _merge_sv_records_by_id

    mother = _iter_mito_sv_records(_MITO_SV_HEADER + _mito_sv_line(8470, 13447, "0/1", 0.05, 20), sample_id="MOTHER")
    child = _iter_mito_sv_records(_MITO_SV_HEADER + _mito_sv_line(8470, 13447, "0/1", 0.35, 140), sample_id="CHILD")

    merged = _merge_sv_records_by_id([*mother, *child])

    assert len(merged) == 1
    assert [call.sample for call in merged[0].calls] == ["MOTHER", "CHILD"]
    assert {a["sample"]: a["heteroplasmy"] for a in merged[0].annotations} == {"MOTHER": 0.05, "CHILD": 0.35}


def test_mito_sv_reimport_replaces_only_the_samples_it_brings() -> None:
    from app.services.clickhouse_variant_records import StoredStructuralVariantRow
    from app.services.family_package_variants import _iter_mito_sv_records, _mito_sv_rows_after_import

    deletion = _mito_sv_line(8470, 13447, "0/1", 0.05, 20)
    stored = _iter_mito_sv_records(_MITO_SV_HEADER + deletion, sample_id="MOTHER")[0]
    child_old = _iter_mito_sv_records(_MITO_SV_HEADER + deletion, sample_id="CHILD")[0]
    stored.calls.extend(child_old.calls)
    stored.annotations.extend(child_old.annotations)
    only_child = _iter_mito_sv_records(_MITO_SV_HEADER + _mito_sv_line(5000, 6000, "0/1", 0.2, 50), sample_id="CHILD")[0]
    stored_only_child = StoredStructuralVariantRow(project_id="p1", record=only_child)

    # The child's new file has a different deletion and lacks the shared one.
    new = _iter_mito_sv_records(_MITO_SV_HEADER + _mito_sv_line(10000, 12000, "0/1", 0.4, 160), sample_id="CHILD")

    rows = _mito_sv_rows_after_import(
        [StoredStructuralVariantRow(project_id="p1", record=stored), stored_only_child],
        new,
        replaced_samples={"CHILD", "child-uuid"},
        project_ids=["p1"],
    )

    by_start = {row.record.start: row.record for row in rows}
    # The mother's call and heteroplasmy stay; the child's old calls are gone.
    assert sorted(by_start) == [8470, 10000]
    assert [call.sample for call in by_start[8470].calls] == ["MOTHER"]
    assert [a["sample"] for a in by_start[8470].annotations] == ["MOTHER"]
    assert [call.sample for call in by_start[10000].calls] == ["CHILD"]
    assert all(row.project_id == "p1" for row in rows)



def test_mito_sv_records_read_the_column_the_importer_checked() -> None:
    from app.services.family_package_variants import _iter_mito_sv_records

    two_columns = (_MITO_SV_HEADER + _mito_sv_line(8470, 13447, "0/1", 0.35, 140)).replace(
        "FORMAT\tSample0", "FORMAT\tMOTHER\tCHILD"
    ).replace("GT:GQ:DR:DV\t0/1:60:260:140", "GT:GQ:DR:DV\t0/0:60:400:0\t0/1:60:260:140")

    # Column 0 (the mother's 0/0) would be no call at all.
    assert _iter_mito_sv_records(two_columns, sample_id="CHILD", sample_column=0) == []
    [record] = _iter_mito_sv_records(two_columns, sample_id="CHILD", sample_column=1)
    assert [(call.sample, call.gt, call.read_support) for call in record.calls] == [("CHILD", "0/1", 140)]


@pytest.mark.asyncio
async def test_the_mothers_chrm_sv_file_under_the_childs_entry_fails_before_any_write(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace

    from app.schemas import FamilyImportDatasetSummary
    from app.services import family_package_dataset_job, family_package_datasets_mito
    from app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
    from app.services.family_package_common import VcfSampleColumnError

    (tmp_path / "CHILD.vcf").write_text(
        "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tCHILD\n"
        "chrM\t3243\t.\tA\tG\t30\tPASS\t.\tGT:DP:AD:VAF\t0/1:500:400,100:0.2\n",
        encoding="utf-8",
    )
    (tmp_path / "MOTHER_sv.vcf").write_text(
        (_MITO_SV_HEADER + _mito_sv_line(8470, 13447, "0/1", 0.05, 20)).replace("Sample0", "MOTHER"),
        encoding="utf-8",
    )
    writes: list[str] = []

    async def known(_session, **_kwargs) -> set[str]:
        return {"MOTHER", "CHILD"}

    async def must_not_write(*_args, **_kwargs):
        writes.append("write")
        raise AssertionError("nothing may be written for a refused mito dataset")

    for name, fn in {
        "known_vcf_sample_ids": known,
        "upload_family_small_variant_file": must_not_write,
        "lock_family_variant_writes": must_not_write,
        "rewrite_family_structural_variants": must_not_write,
    }.items():
        patch_dataset_modules(monkeypatch, name, fn)
    contexts = {
        name: SampleMetadataContext(
            sample_uuid=f"{name.lower()}-uuid",
            sample_id=name,
            family_uuid="family-uuid",
            family_id="FAM",
            sex="female",
            project_ids=["p1"],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        )
        for name in ("MOTHER", "CHILD")
    }
    job = family_package_dataset_job.DatasetImportJob(
        session=SimpleNamespace(),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=tmp_path, manifest=PackageManifest()),  # type: ignore[arg-type]
        dataset=ManifestDataset(per_sample={"CHILD": {"vcf": "CHILD.vcf", "sv_vcf": "MOTHER_sv.vcf"}}),
        summary=FamilyImportDatasetSummary(dataset_type="mito", status="valid"),
        family_context=FamilyMetadataContext(
            family_uuid="family-uuid",
            family_id="FAM",
            project_ids=["p1"],
            sample_rows=[],
            sample_uuid_to_name={},
            sample_name_to_uuid={},
            affected_sample_names=[],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        ),
        sample_contexts=contexts,
    )

    with pytest.raises(VcfSampleColumnError, match="Mito SV VCF of CHILD has no sample column for CHILD: 'MOTHER' is MOTHER"):
        await family_package_datasets_mito._import_mito_dataset(job)

    # Refused before the child's own chrM calls were written.
    assert writes == []

# ---- per-sample files: which column holds the entry's sample ----------------------------
# A per-sample file bound to its entry's sample whatever its one column named would store
# another member's -- or another patient's -- file as this sample's.

_FAMILY = {"MOTHER", "CHILD", "FATHER"}


@pytest.mark.parametrize(
    ("columns", "declared", "expected"),
    [
        # HiFiCNV's own sample slot belongs to the entry's sample.
        (["Sample0"], None, 0),
        (["CHILD_sv_phased"], None, 0),
        # A joint file: the child's own column, wherever it is.
        (["MOTHER_sort", "CHILD_sort"], None, 1),
        # The operator's recorded word (the entry's vcf_sample): the column it names ...
        (["OTHER_TUBE"], "OTHER_TUBE", 0),
        # ... or, as the entry's own sample, the file's one column.
        (["MOTHER"], "CHILD", 0),
    ],
)
def test_per_sample_vcf_column_reads_the_entrys_sample(
    columns: list[str], declared: str | None, expected: int
) -> None:
    from app.services.family_package_common import per_sample_vcf_column

    assert (
        per_sample_vcf_column(
            columns, target_sample_id="CHILD", known_sample_ids=_FAMILY | {"OTHER_TUBE"}, declared=declared
        )
        == expected
    )


@pytest.mark.parametrize(
    ("columns", "declared", "message"),
    [
        (["MOTHER"], None, "'MOTHER' is MOTHER"),
        # Another family's sample (sample ids are unique across CoGA).
        (["OTHER_PATIENT_sort"], None, "'OTHER_PATIENT_sort' is OTHER_PATIENT"),
        (["CHILD", "CHILD_sort"], None, "more than one sample column for CHILD"),
        (["Sample0", "Sample1"], None, "name no known sample"),
        ([], None, "has no sample column"),
        (["Sample0"], "BOGUS", "vcf_sample 'BOGUS'"),
    ],
)
def test_per_sample_vcf_column_refuses_a_file_without_one_column_for_the_entrys_sample(
    columns: list[str], declared: str | None, message: str
) -> None:
    from app.services.family_package_common import VcfSampleColumnError, per_sample_vcf_column

    with pytest.raises(VcfSampleColumnError, match=message):
        per_sample_vcf_column(
            columns,
            target_sample_id="CHILD",
            known_sample_ids=_FAMILY | {"OTHER_PATIENT"},
            declared=declared,
            label="CNV VCF of CHILD",
        )


# A manifest's vcf_sample and a file's column names are the package's values, not IDs CoGA
# stored: one can hold an escape sequence or a text-direction override.
_UNSEEN = "TUBE\x1b[2J\u202e"


@pytest.mark.parametrize(
    ("columns", "declared", "message"),
    [
        (
            ["Sample0"],
            _UNSEEN,
            "CNV VCF of CHILD: vcf_sample 'TUBE\\x1b[2J\\u202e' is neither a column of the file "
            "['Sample0'] nor CHILD",
        ),
        (
            [_UNSEEN, "Sample1"],
            None,
            "CNV VCF of CHILD has no sample column for CHILD: its columns ['TUBE\\x1b[2J\\u202e', "
            "'Sample1'] name no known sample.",
        ),
    ],
    ids=["vcf_sample", "columns"],
)
def test_a_refusal_quotes_the_packages_column_names_with_their_unseen_characters_escaped(
    columns: list[str], declared: str | None, message: str
) -> None:
    # the refusal, which the import page shows and the job's record keeps, shows each
    # character a reader cannot see in the manifest's vcf_sample as its escape, as the ID
    # rule's own refusals do (family_identifiers.visible), and so does the list of the file's
    # columns.
    from app.services.family_package_common import VcfSampleColumnError, per_sample_vcf_column

    with pytest.raises(VcfSampleColumnError) as refused:
        per_sample_vcf_column(
            columns, target_sample_id="CHILD", known_sample_ids=_FAMILY, declared=declared, label="CNV VCF of CHILD"
        )
    assert str(refused.value) == message
    assert "\x1b" not in str(refused.value) and "\u202e" not in str(refused.value)


@pytest.mark.asyncio
async def test_known_vcf_sample_ids_never_look_a_caller_slot_up_as_a_sample() -> None:
    from types import SimpleNamespace

    from app.services.family_package_common import known_vcf_sample_ids

    seen: dict = {}

    class _Session:
        async def execute(self, statement, params=None):
            seen.update(params or {})
            rows = [{"sample_id": "CHILD"}, {"sample_id": "MOTHER"}]
            return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))

    known = await known_vcf_sample_ids(
        _Session(), family_uuid="family-uuid", header_samples=["Sample0", "CHILD_sort"]
    )

    assert known == {"CHILD", "MOTHER"}
    assert seen["family_uuid"] == "family-uuid"
    # A sample someone named "Sample0" must not turn every HiFiCNV file into theirs.
    assert "Sample0" not in seen["names"]
    assert {"CHILD_sort", "CHILD"} <= set(seen["names"])


def test_cnv_records_read_the_column_the_importer_checked() -> None:
    two_columns = CNV_VCF.replace("FORMAT\tSample0", "FORMAT\tMOTHER\tSample0").replace(
        "GT:CN\t0/1:1", "GT:CN\t0/0:2\t0/1:1"
    ).replace("GT:CN\t1/1:4", "GT:CN\t0/0:2\t1/1:4")

    deletion, duplication = _iter_cnv_structural_records(two_columns, sample_id="HG002", sample_column=1)

    assert [(call.sample, call.gt, call.copy_number) for call in deletion.calls] == [("HG002", "0/1", 1)]
    assert [(call.sample, call.gt, call.copy_number) for call in duplication.calls] == [("HG002", "1/1", 4)]


@pytest.mark.asyncio
async def test_the_cnv_import_refuses_another_members_file_before_any_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.schemas import FamilyImportDatasetSummary
    from app.services import family_package_dataset_job, family_package_datasets_structural_variants
    from app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
    from app.services.family_package_common import VcfSampleColumnError

    writes: list[str] = []

    async def known(_session, **_kwargs) -> set[str]:
        return set(_FAMILY)

    async def must_not_write(*_args, **_kwargs):
        writes.append("write")

    for name, fn in {
        "_resolve_package_path": lambda _root, value: Path(value) if value else None,
        # The mother's HiFiCNV file, renamed by hand after her, under the child's entry.
        "_read_package_text": lambda _path: CNV_VCF.replace("FORMAT\tSample0", "FORMAT\tMOTHER"),
        "known_vcf_sample_ids": known,
        "lock_family_variant_writes": must_not_write,
        "replace_family_structural_variants": must_not_write,
    }.items():
        patch_dataset_modules(monkeypatch, name, fn)
    contexts = {
        name: SampleMetadataContext(
            sample_uuid=f"{name.lower()}-uuid",
            sample_id=name,
            family_uuid="family-uuid",
            family_id="FAM",
            sex="female",
            project_ids=["p1"],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        )
        for name in _FAMILY
    }
    job = family_package_dataset_job.DatasetImportJob(
        session=SimpleNamespace(),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=Path("/package"), manifest=PackageManifest()),  # type: ignore[arg-type]
        dataset=ManifestDataset(per_sample={"CHILD": {"vcf": "cnv/CHILD.vcf"}}),
        summary=FamilyImportDatasetSummary(dataset_type="cnv", status="valid"),
        family_context=FamilyMetadataContext(
            family_uuid="family-uuid",
            family_id="FAM",
            project_ids=["p1"],
            sample_rows=[],
            sample_uuid_to_name={},
            sample_name_to_uuid={},
            affected_sample_names=[],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        ),
        sample_contexts=contexts,
    )

    with pytest.raises(VcfSampleColumnError, match="'MOTHER' is MOTHER"):
        await family_package_datasets_structural_variants._import_cnv_dataset(job)

    assert writes == []


@pytest.mark.asyncio
async def test_the_cnv_import_records_hificnvs_version_from_its_header(monkeypatch: pytest.MonkeyPatch) -> None:
    # TF-08 B.1 names HiFiCNV's ##source line as where its version comes from, but the
    # import never read the header of a HiFiCNV VCF.
    from types import SimpleNamespace

    from app.schemas import FamilyImportDatasetSummary
    from app.services import annotation_manifest_service, family_package_dataset_job, family_package_datasets_structural_variants
    from app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext

    merged: list[dict] = []

    async def known(_session, **_kwargs) -> set[str]:
        return set(_FAMILY)

    async def nothing(*_args, **_kwargs) -> None:
        return None

    async def merge(_session, **kwargs) -> None:
        merged.append(kwargs)

    hificnv_vcf = CNV_VCF.replace(
        "##fileformat=VCFv4.2\n", '##fileformat=VCFv4.2\n##source="HiFiCNV v1.0.1-4de7d40"\n'
    )
    for name, fn in {
        "_resolve_package_path": lambda _root, value: Path(value) if value else None,
        "_read_package_text": lambda _path: hificnv_vcf,
        "known_vcf_sample_ids": known,
        "lock_family_variant_writes": nothing,
        "replace_family_structural_variants": nothing,
        "_update_sv_file_metadata": nothing,
    }.items():
        patch_dataset_modules(monkeypatch, name, fn)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", merge)
    contexts = {
        name: SampleMetadataContext(
            sample_uuid=f"{name.lower()}-uuid",
            sample_id=name,
            family_uuid="family-uuid",
            family_id="FAM",
            sex="female",
            project_ids=["p1"],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        )
        for name in _FAMILY
    }
    job = family_package_dataset_job.DatasetImportJob(
        session=SimpleNamespace(),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=Path("/package"), manifest=PackageManifest(analysis_type="long_read_wgs")),  # type: ignore[arg-type]
        dataset=ManifestDataset(per_sample={"CHILD": {"vcf": "cnv/CHILD.vcf"}}),
        summary=FamilyImportDatasetSummary(dataset_type="cnv", status="valid"),
        family_context=FamilyMetadataContext(
            family_uuid="family-uuid",
            family_id="FAM",
            project_ids=["p1"],
            sample_rows=[],
            sample_uuid_to_name={},
            sample_name_to_uuid={},
            affected_sample_names=[],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        ),
        sample_contexts=contexts,
    )

    summary = await family_package_datasets_structural_variants._import_cnv_dataset(job)

    assert summary.status == "imported"
    [record] = merged
    assert record["family_uuid"] == "family-uuid" and record["modality"] == "cnv"
    assert record["modules"] == {"hificnv": {"version": "v1.0.1-4de7d40", "detail": "cnv caller"}}
    # Into the annotation manifest of the package's own analysis, beside another analysis's.
    assert record["analysis"] == "long_read_wgs"


@pytest.mark.parametrize(
    ("query_id", "expected"),
    [
        ("S1_A", "S1_A"),
        # longphase / NeedlR name the query after the input file.
        ("S1_A_sv_phased", "S1_A"),
        ("S1_A_sort", "S1_A"),
        ("S1_sv", "S1"),
        ("S1-sv", "S1"),
        ("S10.sv", "S10"),
        # A prefix match takes the longest sample id: S1 must not shadow S1_A or S10.
        ("S1_A_run3", "S1_A"),
        ("S10_run3", "S10"),
        ("S2_sv_phased", None),
    ],
)
def test_needlr_query_resolves_to_the_family_sample_by_the_shared_rule(query_id: str, expected: str | None) -> None:
    from app.services.family_package_variants import _needlr_query_sample_id

    samples = {"S1", "S1_A", "S10"}
    assert _needlr_query_sample_id({"Query_ID": query_id}, samples) == expected


# ---------------------------------------------------------------------------
# nf-LRSvar trios: per-sample alignment folders, the family's DeepVariant callset, and
# the records of the Nextflow run that completed
# ---------------------------------------------------------------------------

TRIO_FAMILY = "FAM001"
TRIO = ("PROBAND", "MOTHER", "FATHER1")


def _gz_text(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(text.encode("utf-8")))
    return path


def _trio_snv_vcf(*, extra_header: str = "") -> str:
    return (
        "##fileformat=VCFv4.2\n"
        '##FILTER=<ID=PASS,Description="All filters passed">\n'
        '##FILTER=<ID=RefCall,Description="Genotyping model thinks this site is reference.">\n'
        '##FILTER=<ID=NoCall,Description="Site has depth=0 resulting in no call.">\n'
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        '##FORMAT=<ID=PS,Number=1,Type=Integer,Description="Phase set">\n'
        "##DeepVariant_version=1.10.0\n"
        "##bcftools_mergeVersion=1.22+htslib-1.22.1\n"
        '##commandline="(whatshap 2.8) phase --ped pedigree.ped -o FAM001_phased.vcf.gz"\n'
        + extra_header
        + "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
        + "\t".join(TRIO)
        + "\n"
        # Phased genotypes from the first record on: the loader alone would read them as
        # imputed (a phased file says it was phased).
        "chr1\t100\t.\tA\tG\t30\tPASS\t.\tGT:PS\t0|1:100\t0|1:100\t0|0:.\n"
    )


def _trio_payload(root: Path) -> tuple[dict, list]:
    return _build_manifest_payload(
        root=root,
        family_id=TRIO_FAMILY,
        sample_ids=list(TRIO),
        errors=[],
    )


def test_alignments_are_found_in_a_folder_per_sample(tmp_path: Path) -> None:
    for sample in ("PROBAND", "MOTHER"):
        _touch(tmp_path / f"bams/{sample}/{sample}.cram")
        _touch(tmp_path / f"bams/{sample}/{sample}.cram.crai")
    # The proband's phased BAM beside its CRAM, and a father with only a phased BAM: a
    # sibling named after the sample is never taken for the sample's alignment.
    _touch(tmp_path / "bams/PROBAND/PROBAND_phased.bam")
    _touch(tmp_path / "bams/PROBAND/PROBAND_phased.bam.bai")
    _touch(tmp_path / "bams/FATHER1/FATHER1_phased.bam")

    payload, availability = _trio_payload(tmp_path)

    alignments = payload["datasets"]["alignments"]
    assert alignments["per_sample"] == {
        sample: {"file": f"bams/{sample}/{sample}.cram", "index": f"bams/{sample}/{sample}.cram.crai"}
        for sample in ("PROBAND", "MOTHER")
    }
    item = next(entry for entry in availability if entry.dataset_type == "alignments")
    assert "FATHER1" not in item.samples


def test_the_pipelines_own_qc_report_of_a_sample_is_linked_before_nanoplots(tmp_path: Path) -> None:
    for sample in TRIO:
        _touch(tmp_path / f"qc/nanoplot/{sample}/{sample}NanoPlot-report.html")
    # nf-cmgg/lrsvar's own report of each sample, named after the sample and the family;
    # the father's is missing.
    for sample in ("PROBAND", "MOTHER"):
        _touch(tmp_path / f"qc/report/{sample}/{sample}_{TRIO_FAMILY}_qc_report.html")

    payload, _availability = _trio_payload(tmp_path)

    reports = {sample: entry["report"] for sample, entry in payload["datasets"]["qc"]["per_sample"].items()}
    assert reports == {
        "PROBAND": f"qc/report/PROBAND/PROBAND_{TRIO_FAMILY}_qc_report.html",
        "MOTHER": f"qc/report/MOTHER/MOTHER_{TRIO_FAMILY}_qc_report.html",
        "FATHER1": "qc/nanoplot/FATHER1/FATHER1NanoPlot-report.html",
    }


def test_an_adaptive_sampling_runs_qc_over_its_targets_is_found_before_whole_genome_qc(tmp_path: Path) -> None:
    # nf-cmgg/lrsvar with adaptive sampling writes its NanoPlot and mosdepth over the targets
    # to qc/nanoplot_ontarget/ and qc/depth_ontarget/. Whole-genome QC beside them (the
    # proband's) is not its run's depth: the on-target files come first.
    for sample in TRIO:
        _touch(tmp_path / f"qc/nanoplot_ontarget/{sample}/{sample}NanoPlot-report.html")
        _touch(tmp_path / f"qc/nanoplot_ontarget/{sample}/{sample}NanoStats.txt")
        for suffix in (".mosdepth.summary.txt", ".regions.bed.gz", ".mosdepth.global.dist.txt"):
            _touch(tmp_path / f"qc/depth_ontarget/{sample}/{sample}{suffix}")
    _touch(tmp_path / "qc/depth/PROBAND/PROBAND.mosdepth.summary.txt")
    _touch(tmp_path / "qc/nanoplot/PROBAND/PROBANDNanoStats.txt")

    payload, _availability = _trio_payload(tmp_path)

    assert payload["datasets"]["qc"]["per_sample"] == {
        sample: {
            "report": f"qc/nanoplot_ontarget/{sample}/{sample}NanoPlot-report.html",
            "read_stats": f"qc/nanoplot_ontarget/{sample}/{sample}NanoStats.txt",
            "depth_summary": f"qc/depth_ontarget/{sample}/{sample}.mosdepth.summary.txt",
            "depth_regions": f"qc/depth_ontarget/{sample}/{sample}.regions.bed.gz",
            "depth_global_dist": f"qc/depth_ontarget/{sample}/{sample}.mosdepth.global.dist.txt",
        }
        for sample in TRIO
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("analysis_type", "depth"),
    [
        # Its depth over the nuclear targets, never the genome-wide 0.19x.
        (
            "long_read_adaptive_sampling",
            {"target_mean_depth": 32.0, "mito_mean_depth": 20000.0, "total_bases": 395380000},
        ),
        # A whole-genome analysis reads the genome-wide rows of the same file.
        ("long_read_wgs", {"mean_depth": 0.19, "mito_mean_depth": 20000.0, "total_bases": 589000000}),
    ],
)
async def test_the_qc_import_reads_a_targeted_analysiss_depth_over_its_targets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, analysis_type: str, depth: dict
) -> None:
    # The job runs in the backend.app module tree (_package_dataset_fakes), so that tree's
    # recorder is the one replaced.
    from backend.app.services import family_package_datasets_qc
    from backend.app.services.family_package_common import ManifestDataset as PackageDataset
    from backend.tests._package_dataset_fakes import dataset_job, package_file, run_dataset

    entry = {
        "read_stats": package_file(tmp_path, "qc/nanoplot_ontarget/S1/S1NanoStats.txt", NANOSTATS),
        "depth_summary": package_file(
            tmp_path, "qc/depth_ontarget/S1/S1.mosdepth.summary.txt", MOSDEPTH_ON_TARGET_SUMMARY
        ),
    }
    recorded: dict[str, tuple[str, dict]] = {}

    async def record_sample(_session, *, sample_context, analysis: str, metrics: dict) -> None:
        recorded[sample_context.sample_id] = (analysis, metrics)

    monkeypatch.setattr(family_package_datasets_qc, "_record_sample_qc_metadata", record_sample)
    job = dataset_job(
        None, tmp_path, TRIO_FAMILY, "qc", PackageDataset(per_sample={"S1": entry}), analysis_type=analysis_type
    )

    result = await run_dataset(job)

    assert result.status == "imported"
    analysis, metrics = recorded["S1"]
    assert analysis == analysis_type
    assert {key: value for key, value in metrics["depth"].items() if key != "mean_depth_by_chromosome"} == depth
    assert metrics["reads"]["read_length_n50"] == 14283.0


def test_the_chrm_calls_of_a_sample_and_their_annotation_are_found_under_mito_snv(tmp_path: Path) -> None:
    # nf-cmgg/lrsvar: mitorsaw's calls under mito/snv/<sample>/, the mutserve annotation
    # named <sample>_annot.txt.
    for sample in TRIO:
        _touch(tmp_path / f"mito/snv/{sample}/{sample}.vcf.gz")
        _touch(tmp_path / f"mito/snv/{sample}/{sample}.vcf.gz.tbi")
        _touch(tmp_path / f"mito/annotation/{sample}/{sample}_annot.txt")

    payload, _availability = _trio_payload(tmp_path)

    assert payload["datasets"]["mito"]["per_sample"] == {
        sample: {
            "vcf": f"mito/snv/{sample}/{sample}.vcf.gz",
            "index": f"mito/snv/{sample}/{sample}.vcf.gz.tbi",
            "annotation_tsv": f"mito/annotation/{sample}/{sample}_annot.txt",
        }
        for sample in TRIO
    }


def test_a_family_vcf_of_deepvariant_calls_is_named_by_its_caller_without_its_non_variant_records(
    tmp_path: Path,
) -> None:
    _gz_text(tmp_path / f"snv/{TRIO_FAMILY}_phased.vcf.gz", _trio_snv_vcf())
    _touch(tmp_path / f"snv/{TRIO_FAMILY}_phased.vcf.gz.tbi")

    payload, _availability = _trio_payload(tmp_path)

    snv = payload["datasets"]["snv"]
    assert snv["family_vcf"] == f"snv/{TRIO_FAMILY}_phased.vcf.gz"
    assert snv["source_format"] == "deepvariant"
    assert snv["exclude_filters"] == ["RefCall", "NoCall"]


@pytest.mark.parametrize(
    "extra_header",
    [
        # Genotype posteriors: the loader reads the file as imputed.
        '##FORMAT=<ID=GP,Number=G,Type=Float,Description="Genotype posteriors">\n',
        # Imputed or statistically phased after calling.
        "##source=GLIMPSE2 phase\n",
        '##commandline="beagle gt=FAM001.vcf.gz out=FAM001_phased"\n',
    ],
)
def test_an_imputed_family_vcf_is_left_to_the_loaders_own_reading(tmp_path: Path, extra_header: str) -> None:
    _gz_text(tmp_path / f"snv/{TRIO_FAMILY}_phased.vcf.gz", _trio_snv_vcf(extra_header=extra_header))

    payload, _availability = _trio_payload(tmp_path)

    snv = payload["datasets"]["snv"]
    assert "source_format" not in snv and "exclude_filters" not in snv


def test_a_family_vcf_another_caller_made_is_left_to_the_loaders_own_reading(tmp_path: Path) -> None:
    _gz_text(
        tmp_path / f"snv/{TRIO_FAMILY}_phased.vcf.gz",
        _trio_snv_vcf().replace("##DeepVariant_version=1.10.0\n", "##source=strelka\n"),
    )

    payload, _availability = _trio_payload(tmp_path)

    assert "source_format" not in payload["datasets"]["snv"]


def _nextflow_report(*, completed: bool) -> str:
    # The verdict comes after some hundred kB of inlined scripts, as in Nextflow's reports.
    verdict = "completed successfully!" if completed else "completed unsuccessfully!"
    return "<html><script>" + "x" * 200_000 + f"</script><h4>Workflow execution {verdict}</h4></html>"


def _write_nextflow_runs(root: Path, runs: dict[str, bool | None]) -> None:
    """One start of a resumed Nextflow session per stamp: its trace, its params some seconds
    later, and a report saying whether it completed (none for ``None``: a start that ended
    before writing one)."""
    for stamp, completed in runs.items():
        _touch(root / f"pipeline_info/execution_trace_{stamp}.txt", "task_id\thash\n")
        _touch(root / f"pipeline_info/params_{stamp[:-2]}{int(stamp[-2:]) + 11:02d}.json", '{"genome": "GRCh38"}')
        if completed is not None:
            _touch(root / f"pipeline_info/execution_report_{stamp}.html", _nextflow_report(completed=completed))
    _touch(root / "pipeline_info/software_versions.yaml", "Workflow:\n  nf-cmgg/LRSvar: v1.0.0\n")


def test_pipeline_info_names_the_records_of_the_run_that_completed(tmp_path: Path) -> None:
    _write_nextflow_runs(
        tmp_path,
        {
            "2026-01-01_10-00-00": False,
            "2026-01-02_10-00-00": True,
            "2026-01-03_09-00-00": None,
            "2026-01-04_10-00-00": False,
        },
    )

    payload, availability = _trio_payload(tmp_path)

    assert payload["datasets"]["pipeline_info"] == {
        "enabled": True,
        "params": "pipeline_info/params_2026-01-02_10-00-11.json",
        "versions": "pipeline_info/software_versions.yaml",
        "execution_trace": "pipeline_info/execution_trace_2026-01-02_10-00-00.txt",
        "execution_report": "pipeline_info/execution_report_2026-01-02_10-00-00.html",
    }
    item = next(entry for entry in availability if entry.dataset_type == "pipeline_info")
    assert item.message is not None and "2026-01-02_10-00-00, the last that completed" in item.message


def test_pipeline_info_without_a_completed_run_names_the_newest_records(tmp_path: Path) -> None:
    _write_nextflow_runs(tmp_path, {"2026-01-01_10-00-00": False, "2026-01-02_10-00-00": False})

    payload, _availability = _trio_payload(tmp_path)

    block = payload["datasets"]["pipeline_info"]
    assert block["execution_report"] == "pipeline_info/execution_report_2026-01-02_10-00-00.html"
    assert block["execution_trace"] == "pipeline_info/execution_trace_2026-01-02_10-00-00.txt"
    assert block["params"] == "pipeline_info/params_2026-01-02_10-00-11.json"
