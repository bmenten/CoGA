"""The checks of what a package's variant callsets hold, made of the validation's one read of each
VCF (``vcf_content``): an annotation CoGA's filters, ranking or criteria read that a callset was
not annotated with, and a whole-genome callset without a variant on a chromosome.

Both are warnings, which the approver of a delivery acknowledges: a pipeline may leave an
annotation out on purpose. Neither says that a callset is right: a field a header declares can be
empty in every record, and a chromosome can lose most of its variants and keep one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from ..schemas import FamilyImportValidationIssue
from .annotation_table_parser import vep_table_fields
from .family_package_common import UNREADABLE_FILE_ERRORS, _issue, _package_path_or_none, package_text_handle
from .family_package_dataset_check import DatasetCheck
from .variant_annotation_parser import SPLICEAI_COMBINED_FIELD, annotation_field_names
from .vcf_content import VcfContent

# The analyses whose small variants are read by their annotation. A PGT's callset is imputed
# genotypes, read for their phase, and a conventional NIPT has none.
_ANNOTATED_ANALYSES = frozenset(
    {
        "long_read_wgs",
        "long_read_adaptive_sampling",
        "short_read_wgs",
        "expanded_carrier_screening",
        "monogenic_nipt",
    }
)
# The analyses of a whole genome, whose callsets hold a variant on every chromosome; a panel's or
# an enriched region's need not.
_WHOLE_GENOME_ANALYSES = frozenset({"long_read_wgs", "short_read_wgs"})
_CALLSET_NAMES = {"snv": "SNV", "sv_needlr": "NeedlR"}
# Y is left out: a woman's callset has no variant there.
_CHROMOSOMES_EXPECTED = (*(str(number) for number in range(1, 23)), "X")


@dataclass(frozen=True)
class ExpectedAnnotation:
    """An annotation of small variants CoGA reads: its ``name``, the ``fields`` it is read from
    (a callset that declares any of them has it), and what a callset without it does
    (``without``)."""

    name: str
    fields: frozenset[str]
    without: str


EXPECTED_ANNOTATIONS: tuple[ExpectedAnnotation, ...] = (
    ExpectedAnnotation(
        "gene and consequence",
        annotation_field_names("effect"),
        "a gene, panel or consequence filter finds no variant",
    ),
    ExpectedAnnotation(
        "gnomAD allele frequency",
        annotation_field_names("gnomad_af", "gnomad_exomes_af", "gnomad_genomes_af"),
        "a frequency filter keeps every variant, and PM2 is left to the analyst",
    ),
    ExpectedAnnotation(
        "MANE", annotation_field_names("mane_select", "mane_plus_clinical"), "MANE only finds no variant"
    ),
    ExpectedAnnotation("LOFTEE", annotation_field_names("lof"), "LoF only finds no variant"),
    ExpectedAnnotation(
        "SpliceAI",
        annotation_field_names("spliceai_ds_ag", "spliceai_ds_al", "spliceai_ds_dg", "spliceai_ds_dl")
        | {SPLICEAI_COMBINED_FIELD},
        "a SpliceAI cut-off finds no variant, and a search keeps no variant for its predicted splice effect",
    ),
    ExpectedAnnotation("REVEL", annotation_field_names("revel"), "a REVEL cut-off finds no variant"),
    ExpectedAnnotation(
        "AlphaMissense",
        annotation_field_names("alpha_missense_class", "alpha_missense_pathogenicity"),
        "PP3 and BP4 cannot read it where REVEL is absent",
    ),
    ExpectedAnnotation("CADD", annotation_field_names("cadd_phred"), "a CADD cut-off finds no variant"),
)


def _of_samples(samples: Iterable[str | None]) -> str:
    named = [sample for sample in samples if sample is not None]
    return f" of {', '.join(named)}" if named else ""


def _grouped(
    check: DatasetCheck, missing_in: Callable[[VcfContent], tuple[str, ...]]
) -> list[tuple[tuple[str, ...], list[str | None]]]:
    """What the dataset's callsets miss (``missing_in`` of each), with the samples whose files miss
    just that: one warning for a trio's three files annotated alike, not three."""
    groups: dict[tuple[str, ...], list[str | None]] = {}
    for sample_id, content in check.contents:
        missing = missing_in(content)
        if missing:
            groups.setdefault(missing, []).append(sample_id)
    return list(groups.items())


def _annotation_table_fields(check: DatasetCheck) -> frozenset[str]:
    """The fields of the VEP table delivered beside the SNV family VCF, from which its variants
    take their annotation; none without one, or when its header cannot be read, which the import
    refuses it for."""
    path: Path | None = _package_path_or_none(check.root, check.dataset.annotation_tsv)
    if path is None or not path.is_file():
        return frozenset()
    try:
        with package_text_handle(path) as lines:
            return vep_table_fields(lines)
    except UNREADABLE_FILE_ERRORS:
        return frozenset()


def _missing_annotation_warnings(check: DatasetCheck) -> list[FamilyImportValidationIssue]:
    beside = _annotation_table_fields(check)

    def missing_in(content: VcfContent) -> tuple[str, ...]:
        fields = content.annotation_fields | beside
        return tuple(
            expected.name
            for expected in EXPECTED_ANNOTATIONS
            if fields.isdisjoint(expected.fields)
        )

    without = {expected.name: expected.without for expected in EXPECTED_ANNOTATIONS}
    return [
        _issue(
            "dataset_annotation_missing",
            f"The SNV callset{_of_samples(samples)} is not annotated with "
            + "; ".join(f"{name} ({without[name]})" for name in missing)
            + ".",
            dataset=check.dataset_type,
        )
        for missing, samples in _grouped(check, missing_in)
    ]


def _absent_chromosome_warnings(check: DatasetCheck) -> list[FamilyImportValidationIssue]:
    def absent_from(content: VcfContent) -> tuple[str, ...]:
        # A callset without a record at all has a warning of its own (dataset_file_without_record).
        if not content.chromosomes:
            return ()
        return tuple(name for name in _CHROMOSOMES_EXPECTED if name not in content.chromosomes)

    return [
        _issue(
            "dataset_chromosome_absent",
            f"The {_CALLSET_NAMES[check.dataset_type]} callset{_of_samples(samples)} holds no variant on "
            f"chromosome {', '.join(absent)}. A whole genome has variants on each: the file may be "
            "incomplete.",
            dataset=check.dataset_type,
        )
        for absent, samples in _grouped(check, absent_from)
    ]


def content_warnings(check: DatasetCheck) -> list[FamilyImportValidationIssue]:
    """The warnings about what a dataset's variant callsets hold, once its files are read."""
    warnings: list[FamilyImportValidationIssue] = []
    if check.dataset_type == "snv" and check.analysis_type in _ANNOTATED_ANALYSES:
        warnings.extend(_missing_annotation_warnings(check))
    if check.dataset_type in _CALLSET_NAMES and check.analysis_type in _WHOLE_GENOME_ANALYSES:
        warnings.extend(_absent_chromosome_warnings(check))
    return warnings
