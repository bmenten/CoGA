"""What a VCF says of itself, and what CoGA does with it: the chromosome lengths and annotation
fields its header declares, and the chromosomes its records lie on (``vcf_content``).

- A VCF whose header gives another assembly's chromosome lengths is refused, naming the build it was
  called on: every VCF of a package read whole and ccnv's calls VCF (``dataset_vcf_other_assembly``),
  and a single-file upload of small variants, structural variants and repeats (400, nothing stored).
  A header without lengths, one of scaffolds alone and an assembly whose lengths CoGA does not hold
  are not checked.
- An SNV callset not annotated with a field CoGA's filters, criteria or ranking read is a warning that
  names it and what it switches off (``dataset_annotation_missing``); a VEP table beside it counts.
- A whole genome's SNV or NeedlR callset without a variant on chromosome 1 to 22 or X is a warning
  (``dataset_chromosome_absent``); a panel's, an imputed PGT callset's and an empty file's is not.

Synthetic files only.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
import pytest

from backend.app.core.config import settings
from backend.app.schemas import FamilyImportValidationIssue
from backend.app.services import assembly_lengths, repeat_expansion_pg
from backend.app.services.annotation_table_parser import vep_table_fields
from backend.app.services.family_package_common import ManifestDataset
from backend.app.services.family_package_content_checks import EXPECTED_ANNOTATIONS
from backend.app.services.family_package_validation import _validate_dataset, load_validated_family_package
from backend.app.services.vcf_content import VcfContent, VcfContentReader, contig_length
from backend.tests._ccnv_output import write_ccnv_output
from backend.tests._kept_manifest import kept_manifest

TRIO = ("PROBAND", "MOTHER", "FATHER1")
AUTOSOMES_AND_X = (*(str(number) for number in range(1, 23)), "X")
# A CSQ header with a field of every annotation CoGA expects.
ANNOTATED = (
    "Allele|Consequence|SYMBOL|MANE_SELECT|gnomADg_AF|LoF|REVEL|am_pathogenicity|CADD_PHRED|SpliceAI_pred_DS_AG"
)
GRCH37_CHR1 = "##contig=<ID=chr1,length=249250621>\n"
GRCH38_CHR1 = "##contig=<ID=chr1,length=248956422>\n"
CALLED_ON_GRCH37 = "was called on GRCh37, not on GRCh38: its header gives GRCh37's chromosome lengths"


def _vcf(
    *samples: str,
    contigs: str = GRCH38_CHR1,
    csq: str | None = ANNOTATED,
    chromosomes: tuple[str, ...] = AUTOSOMES_AND_X,
) -> str:
    return (
        "##fileformat=VCFv4.2\n"
        "##source=DeepVariant\n"
        + contigs
        + (f'##INFO=<ID=CSQ,Number=.,Type=String,Description="VEP. Format: {csq}">\n' if csq else "")
        + "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t"
        + "\t".join(samples)
        + "\n"
        + "".join(
            f"chr{name}\t{position}\t.\tA\tG\t50\tPASS\t.\tGT" + "\t0/1" * len(samples) + "\n"
            for name in chromosomes
            for position in (100, 200)
        )
    )


def _checked(
    root: Path,
    dataset_type: str,
    dataset: dict[str, Any],
    *,
    analysis_type: str = "short_read_wgs",
    assembly: str | None = "GRCh38",
) -> tuple[list[FamilyImportValidationIssue], list[FamilyImportValidationIssue]]:
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    _validate_dataset(
        root=root,
        dataset_type=dataset_type,
        dataset=ManifestDataset.model_validate(dataset),
        ped_sample_ids={*TRIO, "EMB1", "CFDNA1"},
        errors=errors,
        warnings=warnings,
        analysis_type=analysis_type,
        assembly=assembly,
    )
    return errors, warnings


def _snv(root: Path, text: str, **dataset: Any) -> dict[str, Any]:
    (root / "family.vcf").write_text(text)
    return {"family_vcf": "family.vcf", "source_format": "deepvariant", **dataset}


def _coded(issues: list[FamilyImportValidationIssue], code: str) -> list[FamilyImportValidationIssue]:
    return [issue for issue in issues if issue.code == code]


# --- the chromosomes' lengths -----------------------------------------------------------------


def test_no_chromosome_has_one_length_in_two_assemblies() -> None:
    # What makes a single ##contig line enough to tell the builds apart.
    builds = [assembly_lengths.chromosome_lengths(name) for name in ("GRCh38", "GRCh37", "T2T-CHM13v2.0")]
    for chromosome in assembly_lengths.NUCLEAR_CHROMOSOMES:
        assert len({build[chromosome] for build in builds if build is not None}) == 3
    # The assembly's other names read the same, and another assembly has none.
    assert assembly_lengths.chromosome_lengths("hg38") == builds[0]
    assert assembly_lengths.chromosome_lengths("GRCh38.p14") == builds[0]
    assert assembly_lengths.chromosome_lengths("hs1") == builds[2]
    assert assembly_lengths.chromosome_lengths("GRCm39") is None
    assert assembly_lengths.chromosome_lengths(None) is None


@pytest.mark.parametrize(
    ("declared", "assembly", "contradiction"),
    [
        ({"1": 248956422, "X": 156040895}, "GRCh38", None),
        ({"1": 248956422}, "hg38", None),
        ({"1": 249250621, "X": 155270560}, "GRCh38", CALLED_ON_GRCH37),
        ({"22": 51324926}, "GRCh37", "was called on T2T-CHM13v2.0, not on GRCh37: its header gives T2T-CHM13v2.0's chromosome lengths"),
        # Of no build CoGA knows: the first that differs is named.
        (
            {"1": 248956422, "2": 1000},
            "GRCh38",
            "was not called on GRCh38: its header gives chromosome 2 a length of 1,000 bases, and GRCh38's has 242,193,529",
        ),
        # Nothing to compare: no length declared, or an assembly without lengths here.
        ({}, "GRCh38", None),
        ({"1": 249250621}, "GRCm39", None),
        ({"1": 249250621}, None, None),
    ],
)
def test_a_contradiction_names_the_build_the_lengths_are_of(
    declared: dict[str, int], assembly: str | None, contradiction: str | None
) -> None:
    assert assembly_lengths.assembly_contradiction(declared, assembly) == contradiction


@pytest.mark.parametrize(
    ("line", "read"),
    [
        ("##contig=<ID=chr1,length=248956422>", ("1", 248956422)),
        ("##contig=<ID=X,length=156040895,assembly=GRCh38,md5=0>", ("X", 156040895)),
        ('##contig=<length=57227415,ID=chrY,species="Homo sapiens">', ("Y", 57227415)),
        # No primary chromosome of the nucleus, no length, another line.
        ("##contig=<ID=chrM,length=16571>", None),
        ("##contig=<ID=chr1_KI270706v1_random,length=175055>", None),
        ("##contig=<ID=chr1>", None),
        ("##contig=<ID=chr1,length=unknown>", None),
        ("##reference=file:///GRCh38.fa", None),
    ],
)
def test_a_contig_line_gives_a_primary_chromosome_and_its_length(line: str, read: tuple[str, int] | None) -> None:
    assert contig_length(line) == read


# --- what a VCF says of itself ----------------------------------------------------------------


def test_the_content_of_a_vcf_is_read_from_its_lines_and_kept_as_json() -> None:
    reader = VcfContentReader()
    for line in (
        "##contig=<ID=chr1,length=248956422>\n",
        '##INFO=<ID=REVEL,Number=1,Type=Float,Description="REVEL">\n',
        '##INFO=<ID=CSQ,Number=.,Type=String,Description="VEP. Format: Allele|Consequence|LoF">\n',
    ):
        reader.header_line(line)
    for line in ("chr2\t1\n", "chr1\t1\n", "chr1_KI270706v1_random\t1\n", "chrX\t1\n"):
        reader.record_line(line)
    content = reader.content()
    assert content.contig_lengths == {"1": 248956422}
    assert content.annotation_fields == {"REVEL", "CSQ", "Allele", "Consequence", "LoF"}
    # The primary chromosomes alone.
    assert content.chromosomes == {"1", "2", "X"}
    assert VcfContent.from_json(content.as_json()) == content


def test_the_whole_read_of_an_unsorted_file_names_every_chromosome(tmp_path: Path) -> None:
    text = _vcf(*TRIO, chromosomes=("2", "1", "2", *AUTOSOMES_AND_X))
    assert _checked(tmp_path, "snv", _snv(tmp_path, text)) == ([], [])


# --- the build of a package's VCFs ------------------------------------------------------------


@pytest.mark.parametrize(
    ("dataset_type", "dataset", "label", "sample"),
    [
        ("snv", {"family_vcf": "f.vcf", "source_format": "deepvariant"}, "The SNV family VCF", None),
        ("sv_needlr", {"per_sample": {"PROBAND": {"vcf": "f.vcf"}}}, "The NeedlR file of PROBAND", "PROBAND"),
        ("repeats_trgt", {"per_sample": {"PROBAND": {"file": "f.vcf"}}}, "The TRGT VCF of PROBAND", "PROBAND"),
        ("haplotypes", {"family_vcf": "f.vcf"}, "The phased family VCF", None),
        ("apcad", {"per_sample": {"PROBAND": {"vcf": "f.vcf"}}}, "The APCAD VCF of PROBAND", "PROBAND"),
        ("mito", {"per_sample": {"PROBAND": {"vcf": "f.vcf"}}}, "The chrM VCF of PROBAND", "PROBAND"),
    ],
)
def test_a_package_vcf_called_on_another_build_is_refused(
    tmp_path: Path, dataset_type: str, dataset: dict[str, Any], label: str, sample: str | None
) -> None:
    columns = (sample,) if sample else TRIO
    (tmp_path / "f.vcf").write_text(_vcf(*columns, contigs=GRCH37_CHR1))
    errors, _warnings = _checked(tmp_path, dataset_type, dataset)
    [issue] = _coded(errors, "dataset_vcf_other_assembly")
    assert issue.message == (
        f"{label} (f.vcf) {CALLED_ON_GRCH37}. Every variant would be stored at another place of the "
        "genome: deliver it for a project of its own assembly, or the VCF called on this one."
    )
    assert (issue.dataset, issue.sample_id) == (dataset_type, sample)
    # The same file is a GRCh37 project's, and Discover's draft, of no assembly yet, compares nothing.
    for assembly in ("GRCh37", "hg19", None):
        errors, _warnings = _checked(tmp_path, dataset_type, dataset, assembly=assembly)
        assert _coded(errors, "dataset_vcf_other_assembly") == []


def test_a_ccnv_calls_vcf_of_another_build_is_refused(tmp_path: Path) -> None:
    entry = write_ccnv_output(tmp_path, "CFDNA1")
    dataset = {"per_sample": {"CFDNA1": entry}}
    checked = {"analysis_type": "conventional_nipt"}
    errors, _warnings = _checked(tmp_path, "ccnv", dataset, **checked)
    assert _coded(errors, "dataset_vcf_other_assembly") == []
    errors, _warnings = _checked(tmp_path, "ccnv", dataset, assembly="GRCh37", **checked)
    [issue] = _coded(errors, "dataset_vcf_other_assembly")
    assert issue.message.startswith("The ccnv calls VCF of CFDNA1 (")
    assert "was called on GRCh38, not on GRCh37" in issue.message


def test_a_package_is_checked_against_the_assembly_it_is_stored_under(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    folder = tmp_path / "FAM"
    folder.mkdir()
    (folder / "family.vcf").write_text(_vcf(*TRIO))
    (folder / "FAM.ped").write_text(
        "FAM\tPROBAND\tFATHER1\tMOTHER\t1\t2\nFAM\tMOTHER\t0\t0\t2\t1\nFAM\tFATHER1\t0\t0\t1\t1\n"
    )
    text = kept_manifest(
        folder,
        {
            "schema_version": 1,
            "family": {"id": "FAM"},
            "ped": "FAM.ped",
            "analysis_type": "short_read_wgs",
            "datasets": {"snv": {"family_vcf": "family.vcf", "source_format": "deepvariant"}},
        },
    )
    validation, bundle = load_validated_family_package(folder, manifest_text=text, assembly="GRCh38")
    assert (validation.valid, validation.errors) == (True, [])
    assert bundle is not None
    validation, bundle = load_validated_family_package(folder, manifest_text=text, assembly="T2T-CHM13v2.0")
    assert not validation.valid
    assert [issue.code for issue in validation.errors] == ["dataset_vcf_other_assembly"]
    assert bundle is None


# --- the annotation of an SNV callset ---------------------------------------------------------


def test_a_callset_with_every_annotation_has_no_warning(tmp_path: Path) -> None:
    assert _checked(tmp_path, "snv", _snv(tmp_path, _vcf(*TRIO))) == ([], [])


def test_a_missing_annotation_is_named_with_what_it_switches_off(tmp_path: Path) -> None:
    csq = ANNOTATED.replace("|LoF|REVEL", "")
    errors, [warning] = _checked(tmp_path, "snv", _snv(tmp_path, _vcf(*TRIO, csq=csq)))
    assert errors == []
    assert warning.code == "dataset_annotation_missing"
    assert warning.message == (
        "The SNV callset is not annotated with LOFTEE (LoF only finds no variant); "
        "REVEL (a REVEL cut-off finds no variant)."
    )


def test_a_callset_without_annotation_lacks_every_one(tmp_path: Path) -> None:
    _errors, [warning] = _checked(tmp_path, "snv", _snv(tmp_path, _vcf(*TRIO, csq=None)))
    assert all(f"{expected.name} (" in warning.message for expected in EXPECTED_ANNOTATIONS)


@pytest.mark.parametrize(
    "header",
    [
        # VEP --tab: a column per field. VEP's default output: the fields of its Extra column,
        # which its ## lines describe.
        "#" + "\t".join(["Uploaded_variation", "Location", *ANNOTATED.split("|")]) + "\n",
        "## Extra column keys:\n"
        + "".join(f"## {name} : a field\n" for name in ANNOTATED.split("|"))
        + "#Uploaded_variation\tLocation\tExtra\n",
    ],
)
def test_the_vep_table_beside_a_callset_counts_as_its_annotation(tmp_path: Path, header: str) -> None:
    assert set(ANNOTATED.split("|")) <= vep_table_fields([header_line + "\n" for header_line in header.splitlines()])
    (tmp_path / "vep.tsv").write_text(header + "row\n")
    dataset = _snv(tmp_path, _vcf(*TRIO, csq=None), annotation_tsv="vep.tsv")
    errors, warnings = _checked(tmp_path, "snv", dataset)
    assert (errors, _coded(warnings, "dataset_annotation_missing")) == ([], [])


def test_a_vep_table_that_cannot_be_read_annotates_nothing(tmp_path: Path) -> None:
    (tmp_path / "vep.tsv.gz").write_bytes(b"not gzip")
    dataset = _snv(tmp_path, _vcf(*TRIO, csq=None), annotation_tsv="vep.tsv.gz")
    _errors, warnings = _checked(tmp_path, "snv", dataset)
    assert len(_coded(warnings, "dataset_annotation_missing")) == 1


def test_samples_that_lack_the_same_share_one_warning(tmp_path: Path) -> None:
    without_cadd = ANNOTATED.replace("|CADD_PHRED", "")
    for sample, csq in (("PROBAND", ANNOTATED), ("MOTHER", without_cadd), ("FATHER1", without_cadd)):
        (tmp_path / f"{sample}.vcf").write_text(_vcf(sample, csq=csq))
    dataset = {"source_format": "deepvariant", "per_sample": {name: {"vcf": f"{name}.vcf"} for name in TRIO}}
    errors, warnings = _checked(tmp_path, "snv", dataset, analysis_type="long_read_wgs")
    assert errors == []
    assert [issue.message for issue in warnings] == [
        "The SNV callset of MOTHER, FATHER1 is not annotated with CADD (a CADD cut-off finds no variant)."
    ]


@pytest.mark.parametrize("analysis_type", ["pgt", "conventional_nipt"])
def test_an_analysis_that_reads_no_annotation_has_no_annotation_warning(tmp_path: Path, analysis_type: str) -> None:
    dataset = _snv(tmp_path, _vcf(*TRIO, csq=None, chromosomes=("1",)))
    _errors, warnings = _checked(tmp_path, "snv", dataset, analysis_type=analysis_type)
    assert warnings == []


# --- the chromosomes of a whole genome --------------------------------------------------------


@pytest.mark.parametrize("analysis_type", ["short_read_wgs", "long_read_wgs"])
def test_a_whole_genome_without_a_chromosome_is_a_warning(tmp_path: Path, analysis_type: str) -> None:
    present = tuple(name for name in AUTOSOMES_AND_X if name not in {"7", "X"})
    dataset = _snv(tmp_path, _vcf(*TRIO, chromosomes=present))
    errors, [warning] = _checked(tmp_path, "snv", dataset, analysis_type=analysis_type)
    assert errors == []
    assert (warning.code, warning.dataset) == ("dataset_chromosome_absent", "snv")
    assert warning.message == (
        "The SNV callset holds no variant on chromosome 7, X. A whole genome has variants on each: "
        "the file may be incomplete."
    )


def test_a_samples_needlr_file_is_checked_for_its_chromosomes_too(tmp_path: Path) -> None:
    (tmp_path / "sv.vcf").write_text(_vcf("PROBAND", csq=None, chromosomes=AUTOSOMES_AND_X[1:]))
    dataset = {"per_sample": {"PROBAND": {"vcf": "sv.vcf"}}}
    _errors, warnings = _checked(tmp_path, "sv_needlr", dataset, analysis_type="long_read_wgs")
    # No annotation is asked of a structural-variant callset.
    assert [issue.message.split(". ")[0] for issue in warnings] == [
        "The NeedlR callset of PROBAND holds no variant on chromosome 1"
    ]


@pytest.mark.parametrize(
    "analysis_type", ["expanded_carrier_screening", "monogenic_nipt", "long_read_adaptive_sampling", "pgt"]
)
def test_a_panels_callset_need_not_reach_every_chromosome(tmp_path: Path, analysis_type: str) -> None:
    dataset = _snv(tmp_path, _vcf(*TRIO, chromosomes=("1",)))
    _errors, warnings = _checked(tmp_path, "snv", dataset, analysis_type=analysis_type)
    assert _coded(warnings, "dataset_chromosome_absent") == []


def test_a_callset_without_a_record_has_its_own_warning_alone(tmp_path: Path) -> None:
    dataset = _snv(tmp_path, _vcf(*TRIO, chromosomes=()))
    _errors, warnings = _checked(tmp_path, "snv", dataset)
    assert [issue.code for issue in warnings] == ["dataset_file_without_record"]


# --- a single-file upload ---------------------------------------------------------------------


def test_a_trgt_upload_called_on_another_build_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_loci(_session: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(repeat_expansion_pg, "_build_repeat_locus_lookup", no_loci)
    with pytest.raises(HTTPException) as refused:
        asyncio.run(
            repeat_expansion_pg.read_trgt_sample_calls(
                object(),  # type: ignore[arg-type]  # refused before anything is read of the family
                sample_context=SimpleNamespace(sample_id="PROBAND", assembly_name="GRCh38"),  # type: ignore[arg-type]
                text_value=_vcf("PROBAND", contigs=GRCH37_CHR1, csq=None),
                metadata={},
            )
        )
    assert (refused.value.status_code, refused.value.detail) == (
        400,
        f"The TRGT VCF {CALLED_ON_GRCH37}. Nothing was stored.",
    )
