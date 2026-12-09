"""The package checks pinned whole: what Discover drafts and what the validation says.

The validation's messages are read by the laboratory and by external pipelines
(``skills/``, the ``coga-package-1.schema.json`` docs), and Discover's draft is what a
delivery's package file is completed from. This test runs both over synthetic packages of
every dataset family, valid and invalid, and compares everything they return (each issue's
code, message, dataset, sample and path, in order; each dataset's summary or availability;
the drafted blocks) with the recorded output (``fixtures/family_package_checks_golden.json``).
A refactor of the checks must reproduce it byte for byte. After a deliberate change of
behaviour, regenerate the fixture and review its diff:

    COGA_REGENERATE_GOLDEN=1 python -m pytest backend/tests/test_family_package_checks_golden.py

All samples and files are synthetic.
"""

from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import random
from typing import Any

import pytest
from pydantic import BaseModel

from backend.app.core.config import settings
from backend.app.schemas import FamilyImportValidationIssue, FamilyPackageManifestBuildRequest
from backend.app.services import family_package_discovery as discovery
from backend.app.services import family_package_validation as validation
from backend.app.services.family_package_common import ManifestDataset, ParsedPed
from backend.app.services.family_package_manifest import _parse_ped_text_strict
from backend.app.services.family_package_patterns import DATASET_PATTERNS
from backend.tests._bgzf import bgzip
from backend.tests._ccnv_output import write_ccnv_output

GOLDEN = Path(__file__).parent / "fixtures" / "family_package_checks_golden.json"
FAMILY = "FAM1"

# The member sets the generated folders are drafted for: one sample, a trio, a PGT family.
MEMBER_SETS: tuple[tuple[str, ...], ...] = (
    ("PROBAND",),
    ("PROBAND", "MOTHER", "FATHER1"),
    ("EMB1", "MOTHER", "FATHER1"),
)
SEEDS = range(12)


def _ped(sample_ids: tuple[str, ...]) -> ParsedPed:
    """A PED of ``sample_ids``: the first member a child of MOTHER and FATHER1 when both are members."""
    parents = {"MOTHER", "FATHER1"} <= set(sample_ids)
    rows = []
    for sample_id in sample_ids:
        is_child = parents and sample_id not in {"MOTHER", "FATHER1"}
        father, mother = ("FATHER1", "MOTHER") if is_child else ("0", "0")
        sex = {"MOTHER": "2", "FATHER1": "1"}.get(sample_id, "0")
        rows.append(f"{FAMILY}\t{sample_id}\t{father}\t{mother}\t{sex}\t{'2' if is_child else '1'}")
    ped, errors = _parse_ped_text_strict("\n".join(rows))
    assert ped is not None and not errors, errors
    return ped


def _vcf_text(columns: list[str], *, record: bool, source: str = "##source=DeepVariant") -> str:
    head = (
        "##fileformat=VCFv4.2\n"
        f"{source}\n"
        '##FILTER=<ID=RefCall,Description="Reference call">\n'
        '##FILTER=<ID=PASS,Description="All filters passed">\n'
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO"
        + ("\tFORMAT\t" + "\t".join(columns) if columns else "")
        + "\n"
    )
    if not record:
        return head
    genotypes = "\tGT\t" + "\t".join("0/1" for _ in columns) if columns else ""
    return head + f"chr1\t1000\t.\tA\tG\t50\tPASS\t.{genotypes}\n"


def _write(root: Path, relative: str, text: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if relative.endswith(".gz"):
        path.write_bytes(bgzip(text.encode()))
    else:
        path.write_text(text, encoding="utf-8")
    return path


def _write_vcf(root: Path, relative: str, columns: list[str], *, record: bool = True, source: str = "##source=DeepVariant") -> str:
    _write(root, relative, _vcf_text(columns, record=record, source=source))
    return relative


def _plain(value: Any, root: Path) -> Any:
    """``value`` as JSON, the package folder written as ``<ROOT>``."""
    text = json.dumps(value, default=_model_json)
    for spelling in {str(root.resolve()), str(root)}:
        text = text.replace(spelling, "<ROOT>")
    return json.loads(text)


def _model_json(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise TypeError(type(value))


# ---- Discover over generated folders ------------------------------------------------------


def _file_content(relative: str, rng: random.Random, sample_ids: tuple[str, ...], sample_id: str | None) -> str:
    if ".vcf" in relative and not relative.endswith((".tbi", ".csi", ".html")):
        columns = [sample_id] if sample_id else list(sample_ids)
        if rng.random() < 0.15:
            columns = [*columns, "OTHER"]
        source = rng.choice(["##source=DeepVariant", "##source=GLIMPSE2", "##source=whatever"])
        return _vcf_text(columns, record=rng.random() < 0.8, source=source)
    if relative.endswith(".json"):
        return rng.choice(['{"genes": {}}', "{not json"])
    if relative.endswith(".csv"):
        return "Indiv,chr,pos\n" + f"{rng.choice([sample_id or 'EMB1', 'EMB9'])},1,100\n"
    return "chr1\t0\t100\t1\n"


def _generate_folder(root: Path, seed: int, sample_ids: tuple[str, ...]) -> None:
    """A folder of the files Discover looks for, a seeded half of its roles' files present."""
    rng = random.Random(seed)
    for dataset_type, roles in DATASET_PATTERNS.items():
        for role, patterns in roles.items():
            if rng.random() < 0.45:
                continue
            chosen = rng.choice(list(patterns))
            # Of patterns that differ only in case (APCAD/ and apcad/), the one Discover tries
            # first: a case-insensitive file system (macOS) would find that one for the other.
            pattern = next(p for p in patterns if p.casefold() == chosen.casefold()).replace("*", "v1.0")
            per_sample = "{sample_id}" in pattern
            for sample_id in sample_ids if per_sample else (None,):
                if per_sample and rng.random() < 0.25:
                    continue
                relative = pattern.format(family_id=FAMILY, sample_id=sample_id or "")
                _write(root, relative, _file_content(relative, rng, sample_ids, sample_id))
    if rng.random() < 0.3:
        rows = "\n".join(f"{sample_id}\tchrM\t100\tA\tG\t0.9\tPASS" for sample_id in sample_ids)
        _write(root, "mito/variants.annotated.txt", "ID\tChromosome\tPosition\tRef\tVariant\tVariantLevel\tFilter\n" + rows + "\n")
    if rng.random() < 0.3:
        stamp = "2026-01-01_10-00-00"
        _write(root, f"pipeline_info/execution_report_{stamp}.html", "Workflow execution completed successfully")
        _write(root, f"pipeline_info/execution_trace_{stamp}.txt", "trace\n")
        _write(root, f"pipeline_info/params_{stamp}.json", "{}")


def _discover_and_validate(root: Path, sample_ids: tuple[str, ...]) -> dict[str, Any]:
    errors: list[FamilyImportValidationIssue] = []
    payload, availability = discovery._build_manifest_payload(
        root=root, family_id=FAMILY, sample_ids=list(sample_ids), errors=errors
    )
    ped = _ped(sample_ids)
    checks: dict[str, Any] = {}
    for dataset_type, block in payload["datasets"].items():
        check_errors: list[FamilyImportValidationIssue] = []
        check_warnings: list[FamilyImportValidationIssue] = []
        summary = validation._validate_dataset(
            root=root,
            dataset_type=dataset_type,
            dataset=ManifestDataset.model_validate({**block, "enabled": True}),
            ped_sample_ids=set(sample_ids),
            errors=check_errors,
            warnings=check_warnings,
            ped=ped,
        )
        checks[dataset_type] = {"summary": summary, "errors": check_errors, "warnings": check_warnings}
    return {
        "payload": payload,
        "availability": availability,
        "errors": errors,
        "validation": checks,
    }


# ---- The validation of hand-made datasets -------------------------------------------------


def _dataset_cases(root: Path) -> dict[str, dict[str, Any]]:
    """Each case: the dataset type, its block, the PED's members, and the analysis type."""
    trio = ["PROBAND", "MOTHER", "FATHER1"]
    pgt = ["EMB1", "MOTHER", "FATHER1"]

    def w(relative: str, text: str) -> str:
        _write(root, relative, text)
        return relative

    def vcf(relative: str, columns: list[str], **kw: Any) -> str:
        return _write_vcf(root, relative, columns, **kw)

    cases: dict[str, dict[str, Any]] = {}

    def case(name: str, dataset_type: str, block: Any, members: list[str] = trio, **extra: Any) -> None:
        cases[name] = {"dataset_type": dataset_type, "block": block, "members": members, **extra}

    # snv: a family VCF and per-sample callsets.
    case("snv_family_valid", "snv", {"family_vcf": vcf("s/fam.vcf", trio), "source_format": "haplotypecaller"})
    case("snv_family_gz_without_index", "snv", {"family_vcf": vcf("s/fam.vcf.gz", trio), "source_format": "deepvariant"})
    case("snv_family_missing", "snv", {"family_vcf": "s/none.vcf.gz", "index": "s/none.tbi", "annotation_tsv": "s/none.tsv"})
    case("snv_family_no_path", "snv", {})
    case("snv_family_bad_source", "snv", {"family_vcf": "s/fam.vcf", "source_format": "Bad Name"})
    case("snv_family_not_family_callset", "snv", {"family_vcf": "s/fam.vcf", "source_format": "mutect2"})
    case("snv_family_unnamed_caller", "snv", {"family_vcf": vcf("s/anon.vcf", trio, source="##source=whatever")})
    case("snv_family_shared_columns", "snv", {"family_vcf": vcf("s/two.vcf", ["PROBAND", "MOTHER"]), "vcf_sample": "PROBAND", "source_format": "deepvariant"})
    case("snv_family_unreadable", "snv", {"family_vcf": w("s/bad.vcf.gz", "") and _corrupt(root, "s/bad.vcf.gz"), "source_format": "deepvariant"})
    case("snv_family_empty", "snv", {"family_vcf": vcf("s/empty.vcf", trio, record=False), "source_format": "deepvariant"})
    case(
        "snv_per_sample_germline",
        "snv",
        {
            "source_format": "deepvariant",
            "per_sample": {
                "PROBAND": {"vcf": vcf("s/p.vcf", ["PROBAND"])},
                "MOTHER": {"file": vcf("s/m.vcf", ["MOTHER", "X"])},
                "GHOST": {"vcf": "s/ghost.vcf"},
                "FATHER1": {"vcf": vcf("s/f.vcf", ["FATHER1"], record=False)},
            },
        },
    )
    case("snv_per_sample_unsupported", "snv", {"per_sample": {"PROBAND": {"vcf": "s/p.vcf"}}})
    case(
        "snv_per_sample_nipt",
        "snv",
        {"per_sample": {"MOTHER": {"vcf": vcf("s/cf.vcf", ["TUMOR"])}, "FATHER1": {"vcf": vcf("s/fa.vcf", ["FATHER1"])}}},
        analysis_type="monogenic_nipt",
    )
    case(
        "snv_per_sample_not_mapping",
        "snv",
        ManifestDataset.model_construct(enabled=True, family_vcf=None, per_sample={"PROBAND": "s/p.vcf"}, source_format="deepvariant"),
    )

    # sv_needlr and repeats_trgt: family VCF or per sample.
    case("sv_family_valid", "sv_needlr", {"family_vcf": vcf("sv/fam.vcf", trio)})
    case("sv_family_empty_gz_index", "sv_needlr", {"family_vcf": vcf("sv/fam.vcf.gz", trio, record=False), "index": "sv/fam.vcf.gz.tbi"})
    case(
        "sv_per_sample",
        "sv_needlr",
        {"per_sample": {"PROBAND": {"vcf": vcf("sv/p.vcf.gz", ["PROBAND"], record=False), "index": "sv/p.tbi"}, "MOTHER": {}}},
    )
    case("trgt_family_plain", "repeats_trgt", {"family_vcf": vcf("tr/fam.vcf", trio)})
    case(
        "trgt_per_sample",
        "repeats_trgt",
        {"per_sample": {"PROBAND": {"file": vcf("tr/p.vcf", ["PROBAND"])}, "NOBODY": {"file": "tr/n.vcf"}}},
    )

    # wisecondorx, qdnaseq, paraphase, coverage.
    case("wisecondorx_none", "wisecondorx", {})
    case(
        "wisecondorx_entries",
        "wisecondorx",
        {"per_sample": {"PROBAND": {"bins": w("wx/b.bed", "x"), "segments": w("wx/s.bed", "x")}, "MOTHER": {"bins": "wx/none.bed"}, "GHOST": {}}},
    )
    case("qdnaseq_none", "qdnaseq", {})
    case(
        "qdnaseq_entries",
        "qdnaseq",
        {"per_sample": {"PROBAND": {"file": w("q/p.csv", "x"), "segments": "q/none.csv"}, "MOTHER": {}, "FATHER1": {"bins": w("q/f.csv", "x")}}},
    )
    case("paraphase_none", "paraphase", {})
    case(
        "paraphase_entries",
        "paraphase",
        {
            "per_sample": {
                "PROBAND": {"json": w("pp/p.json", "{}")},
                "MOTHER": {"json": w("pp/m.json", "{broken")},
                "FATHER1": {"json": _binary(root, "pp/f.json")},
                "GHOST": {},
            }
        },
    )
    case("coverage_none", "coverage", {})
    case(
        "coverage_entries",
        "coverage",
        {
            "per_sample": {
                "PROBAND": {"bed": w("cov/p.bed", "chr1\t0\t1\t2\n"), "content": "read_depth"},
                "MOTHER": {"file": w("cov/m.bed", "#header only\n")},
                "FATHER1": {"bed": w("cov/f.bed", "chr1\t0\t1\t2\n"), "content": "depth"},
                "GHOST": {"target_table": w("cov/t.tsv", "a\tb\n1\t2\n")},
            }
        },
    )
    case("coverage_valid", "coverage", {"per_sample": {"PROBAND": {"bed": w("cov/v.bed", "chr1\t0\t1\t2\n"), "content": "log2_ratio"}}})
    case(
        "coverage_target_tables",
        "coverage",
        {"per_sample": {"PROBAND": {"target_table": _corrupt(root, "cov/bad.tsv.gz")}, "MOTHER": {"target_table": "cov/none.tsv"}}},
    )

    # ccnv: a conventional NIPT's output.
    ccnv_entry = {key: f"ccnv/{value}" for key, value in write_ccnv_output(root / "ccnv", "CFDNA1").items()}
    case("ccnv_valid", "ccnv", {"per_sample": {"CFDNA1": ccnv_entry}}, members=["CFDNA1"], analysis_type="conventional_nipt")
    case("ccnv_wrong_analysis_none", "ccnv", {}, members=["CFDNA1"])
    case(
        "ccnv_broken_files",
        "ccnv",
        {
            "per_sample": {
                "CFDNA1": {"bins": w("ccnv2/b.bed.gz", "") and _corrupt(root, "ccnv2/b.bed.gz"), "segments": w("ccnv2/s.bed", "x"), "calls": "ccnv2/none.vcf.gz", "qc": w("ccnv2/qc.json", "{")},
                "OTHER": {},
            }
        },
        members=["CFDNA1"],
        analysis_type="conventional_nipt",
    )

    # apcad: a family VCF, per-sample files or one BED.
    case("apcad_family", "apcad", {"family_vcf": vcf("ap/fam.vcf", pgt), "index": "ap/fam.vcf.tbi"}, members=pgt)
    case("apcad_family_empty", "apcad", {"family_vcf": vcf("ap/empty.vcf.gz", pgt, record=False)}, members=pgt)
    case(
        "apcad_per_sample",
        "apcad",
        {
            "per_sample": {
                "EMB1": {"vcf": vcf("ap/e1.vcf", ["EMB1", "MOTHER"]), "index": "ap/e1.tbi", "segregation": w("ap/e1_seg.csv", "Indiv,x\nEMB9,1\n")},
                "MOTHER": {"vcf": vcf("ap/m.vcf", ["SOMEONE"])},
                "FATHER1": {"file": w("ap/f.csv", "Indiv,x\nFATHER1,1\n")},
                "GHOST": {"bed": _corrupt(root, "ap/g.csv.gz")},
            }
        },
        members=pgt,
    )
    case("apcad_bed", "apcad", {"bed": "ap/none.bed"}, members=pgt)
    case("apcad_nothing", "apcad", {}, members=pgt)

    # pcf.
    case(
        "pcf_entries",
        "pcf",
        {"per_sample": {"EMB1": {"mat": w("pcf/e1_mat.csv", "x"), "paternal_file": "pcf/none.csv"}, "GHOST": {"maternal": "pcf/g.csv"}, "MOTHER": {}}},
        members=pgt,
    )
    case("pcf_no_files", "pcf", {"per_sample": {"EMB1": {}}}, members=pgt)
    case(
        "pcf_not_mapping",
        "pcf",
        ManifestDataset.model_construct(enabled=True, per_sample={"GHOST": "x"}),
        members=pgt,
    )

    # haplotypes: a phased family VCF or per-sample BCFs.
    case(
        "haplotypes_family",
        "haplotypes",
        {"family_vcf": vcf("hp/fam.vcf", [*pgt, "STRANGER"]), "haplotype_origin": "hp/origin.csv", "haplotype_conclusion": w("hp/c.txt", "x")},
        members=pgt,
    )
    case("haplotypes_family_no_columns", "haplotypes", {"family_vcf": vcf("hp/none.vcf", [])}, members=pgt)
    case("haplotypes_none", "haplotypes", {}, members=pgt)
    case(
        "haplotypes_per_sample",
        "haplotypes",
        {"per_sample": {"EMB1": {"file": w("hp/e1.bcf", "x"), "bcf_index": w("hp/e1.bcf.csi", "x")}, "MOTHER": {"file": "hp/m.bcf"}, "GHOST": {}}},
        members=pgt,
    )

    # The long-read datasets.
    case("cnv_none", "cnv", {})
    case(
        "cnv_entries",
        "cnv",
        {"per_sample": {"PROBAND": {"vcf": vcf("cnv/p.vcf", ["PROBAND"], record=False), "depth_bigwig": "cnv/p.bw"}, "MOTHER": {"vcf": _corrupt(root, "cnv/m.vcf.gz")}}},
    )
    case(
        "mito_entries",
        "mito",
        {
            "per_sample": {
                "PROBAND": {"vcf": vcf("mito/p.vcf", ["PROBAND"], record=False), "sv_vcf": vcf("mito/p_sv.vcf", ["PROBAND"], record=False)},
                "MOTHER": {"table": w("mito/variants.annotated.txt", "ID\tChromosome\tPosition\tRef\tVariant\tVariantLevel\tFilter\nM1\tchrM\t100\tA\tG\t0.9\tPASS\n"), "table_id": "M1"},
                "FATHER1": {"table": "mito/variants.annotated.txt", "table_id": "NOPE"},
                "GHOST": {"table": "mito/variants.annotated.txt"},
            }
        },
    )
    case("alignments_entries", "alignments", {"per_sample": {"PROBAND": {"file": w("bam/p.cram", "x"), "index": "bam/p.crai"}, "MOTHER": {}}})
    case("qc_none", "qc", {})
    case("qc_family_only", "qc", {"ado_adi": w("qc/ado.csv", "x"), "kinship": "qc/none.kin"})
    case("qc_entries", "qc", {"per_sample": {"PROBAND": {"report": w("qc/p.html", "x")}, "MOTHER": {}}})

    # pipeline_info, a disabled dataset, and one without a validator.
    case("pipeline_info_none", "pipeline_info", {})
    case("pipeline_info_files", "pipeline_info", {"params": w("pi/params.json", "{}"), "versions": "pi/none.yml"})
    case("disabled", "snv", {"enabled": False})
    case("no_validator", "not_a_dataset", {})
    return cases


def _corrupt(root: Path, relative: str) -> str:
    """A file named ``.gz`` that is gzip cut short: no reader can read it whole."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(random.Random(relative).randbytes(8192))[:200])
    return relative


def _binary(root: Path, relative: str) -> str:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\xff\xfe\x00bad")
    return relative


def _validate_case(root: Path, spec: dict[str, Any]) -> dict[str, Any]:
    block = spec["block"]
    dataset = block if isinstance(block, ManifestDataset) else ManifestDataset.model_validate(block)
    members = spec["members"]
    errors: list[FamilyImportValidationIssue] = []
    warnings: list[FamilyImportValidationIssue] = []
    summary = validation._validate_dataset(
        root=root,
        dataset_type=spec["dataset_type"],
        dataset=dataset,
        ped_sample_ids=set(members),
        errors=errors,
        warnings=warnings,
        ped=_ped(tuple(members)),
        analysis_type=spec.get("analysis_type"),
    )
    return {"summary": summary, "errors": errors, "warnings": warnings}


# ---- Whole packages -------------------------------------------------------------------------


def _manifest(datasets: dict[str, Any], *, members: list[str], **top: Any) -> str:
    return json.dumps(
        {
            "schema_version": 1,
            "family_id": FAMILY,
            **top,
            "family": {"add_members": [{"sample_id": sample_id, "sex": "unknown"} for sample_id in members]},
            "datasets": datasets,
        }
    )


def _package_cases(root: Path) -> dict[str, str]:
    trio = ["PROBAND", "MOTHER", "FATHER1"]
    _write_vcf(root, "snv/fam.vcf", trio)
    _write(root, "wx/PROBAND_bins.bed", "x")
    return {
        "trio_valid": _manifest(
            {"snv": {"family_vcf": "snv/fam.vcf", "source_format": "haplotypecaller"}, "wisecondorx": {"per_sample": {"PROBAND": {"bins": "wx/PROBAND_bins.bed", "segments": "wx/none.bed"}}}},
            members=trio,
        ),
        "unsupported_and_unknown": _manifest(
            {"snv": {"family_vcf": "snv/fam.vcf"}, "magic": {}, "paraphase": {"per_sample": {"GHOST": {"json": "x.json"}}}},
            members=trio,
            samples={"STRANGER": {}},
        ),
        "nipt_without_pregnancy": _manifest({"coverage": {}}, members=trio, analysis_type="monogenic_nipt"),
        "no_members": json.dumps({"schema_version": 1, "family_id": FAMILY, "datasets": {}}),
    }


def _discover_cases(root: Path) -> dict[str, tuple[Path, tuple[str, ...]]]:
    folders = {}
    for index, sample_ids in enumerate(MEMBER_SETS):
        folder = root / f"discover{index}" / FAMILY
        _generate_folder(folder, 1000 + index, sample_ids)
        rows = "\n".join(
            f"{FAMILY}\t{sample_id}\t0\t0\t0\t1" for sample_id in sample_ids
        )
        _write(folder, f"{FAMILY}.ped", rows + "\n")
        folders[f"discover_{index}"] = (folder, sample_ids)
    return folders


def _observed(tmp_path: Path) -> dict[str, Any]:
    observed: dict[str, Any] = {}
    for seed in SEEDS:
        sample_ids = MEMBER_SETS[seed % len(MEMBER_SETS)]
        root = tmp_path / f"generated{seed}"
        root.mkdir()
        _generate_folder(root, seed, sample_ids)
        observed[f"generated_{seed}"] = _plain(_discover_and_validate(root, sample_ids), root)
    root = tmp_path / "empty"
    root.mkdir()
    observed["generated_empty"] = _plain(_discover_and_validate(root, MEMBER_SETS[1]), root)
    root = tmp_path / "datasets"
    root.mkdir()
    for name, spec in _dataset_cases(root).items():
        observed[f"dataset_{name}"] = _plain(_validate_case(root, spec), root)
    root = tmp_path / "packages" / FAMILY
    root.mkdir(parents=True)
    for name, text in _package_cases(root).items():
        result, _bundle = validation.load_validated_family_package(root, manifest_text=text)
        observed[f"package_{name}"] = _plain(result.model_dump(mode="json", exclude={"package_fingerprint"}), root)
    for name, (folder, _sample_ids) in _discover_cases(tmp_path).items():
        draft = discovery.discover_family_package_manifest(FamilyPackageManifestBuildRequest(folder_path=str(folder)))
        observed[name] = _plain(draft, folder)
    return observed


def test_package_checks_match_the_recorded_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    observed = json.loads(json.dumps(_observed(tmp_path), sort_keys=True))
    if os.environ.get("COGA_REGENERATE_GOLDEN") == "1":
        GOLDEN.write_text(json.dumps(observed, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        pytest.skip("golden fixture regenerated")
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert sorted(observed) == sorted(expected), "case set changed"
    for name in expected:
        assert observed[name] == expected[name], f"{name}: the checks' output differs"


def test_the_cases_reach_every_dataset_and_outcome() -> None:
    """The fixture keeps exercising every dataset, each outcome and every issue code it records."""
    expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
    statuses: dict[str, set[str]] = {}
    codes: set[str] = set()
    checks = [check for name, result in expected.items() if name.startswith("generated_") for check in result["validation"].values()]
    checks += [result for name, result in expected.items() if name.startswith("dataset_")]
    for check in checks:
        statuses.setdefault(check["summary"]["dataset_type"], set()).add(check["summary"]["status"])
        codes.update(issue["code"] for issue in check["errors"] + check["warnings"])
    found: dict[str, set[bool]] = {}
    for name, result in expected.items():
        if name.startswith("generated_"):
            for item in result["availability"]:
                found.setdefault(item["dataset_type"], set()).add(item["complete"])
    for dataset_type in DATASET_PATTERNS:
        assert {"valid", "error"} <= statuses[dataset_type], (dataset_type, statuses[dataset_type])
        assert found[dataset_type] == {True, False}, (dataset_type, found[dataset_type])
    assert {
        "dataset_per_sample_missing",
        "dataset_unknown_sample",
        "dataset_sample_entry_invalid",
        "dataset_missing_path",
        "dataset_file_missing",
        "dataset_file_without_record",
        "dataset_vcf_unreadable",
        "dataset_json_invalid",
        "dataset_table_unreadable",
        "coverage_content_undeclared",
        "coverage_content_invalid",
        "ccnv_analysis_type",
        "mito_table_id_missing",
        "mito_table_rows_missing",
        "apcad_table_sample_mismatch",
        "dataset_vcf_sample_missing",
        "dataset_vcf_sample_unknown",
        "dataset_validator_missing",
    } <= codes, codes
