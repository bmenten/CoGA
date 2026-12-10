"""Every file a family package's datasets name gets its raw-file provenance row.

The import records each file a dataset of the manifest names in ``raw_import_files`` (the
file, its dataset, scope and sample, its SHA-256 and size) and lists it in its sample's
package record (``samples.metadata.package_import``): the traceability record of the files a
released interpretation rests on, which *Verify* checks the files against later. It records
the files named under the keys it knows (``_PROVENANCE_PATH_KEYS``); a file named under any
other key would be validated and imported without a row. A monogenic NIPT pair's per-target
coverage tables (``target_table``), which give the NIPT analysis its depths, and a PCF entry's
segment tables under each of their names (``maternal``, ``mat``, ``maternal_file``,
``mat_file`` and the paternal ones) have their rows. The guard explores every key validation
reads as a file, so a new kind of file cannot be left out. A file the check of the delivery the
import came from read is recorded with the SHA-256 that check computed, when the folder is as it
read it (the same package fingerprint), not read again; otherwise it is hashed where it lies.

All samples and values here are synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
import gzip
import hashlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from backend.app.core.config import settings
from backend.app.services import family_package_provenance, family_package_validation, raw_import_files_pg
from backend.app.services import family_package_dataset_check, family_package_raw_files, family_package_track_checks
from backend.app.services.family_package_common import (
    SUPPORTED_DATASETS,
    FamilyPackageBundle,
    ManifestDataset,
)
from backend.app.services.family_package_fingerprint import package_fingerprint
from backend.app.services.family_package_validation import load_validated_family_package
from backend.tests._kept_manifest import kept_manifest


@pytest.fixture(autouse=True)
def _managed_files_in_tmp(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # The import stores the manifest CoGA kept for it as a managed copy: under the test's
    # folder, never the repository's data/.
    monkeypatch.setattr(raw_import_files_pg, "DATA_DIR", tmp_path / "data")


class _RawFileSession:
    """Answers the family's sample lookup and keeps each raw_import_files row written,
    by the path it names."""

    def __init__(self, sample_ids: list[str], checked: dict[str, str] | None = None) -> None:
        self.samples = [{"sample_uuid": f"uuid-{sample_id}", "sample_id": sample_id} for sample_id in sample_ids]
        self.rows: dict[str, dict[str, Any]] = {}
        # The SHA-256 by path the delivery's check computed (import_deliveries.package_check).
        self.checked = checked
        self.checked_asked: list[dict[str, Any]] = []

    async def execute(self, statement: Any, params: Any = None) -> Any:
        if "INSERT INTO raw_import_files" in str(statement):
            self.rows[params["storage_path"]] = params
        if "package_check -> 'sha256'" in str(statement):
            self.checked_asked.append(params)
            return SimpleNamespace(scalar_one_or_none=lambda: self.checked)
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: self.samples))


async def _raw_file_rows(bundle: FamilyPackageBundle) -> dict[str, dict[str, Any]]:
    session = _RawFileSession(bundle.ped.sample_ids)
    await family_package_raw_files._record_package_raw_files(
        session, bundle=bundle, family_uuid="family-uuid", family_identifier="FAM1"  # type: ignore[arg-type]
    )
    return session.rows


def _assert_recorded(
    rows: dict[str, dict[str, Any]], bundle: FamilyPackageBundle, name: str, *, dataset: str, sample_id: str
) -> None:
    """The file has its row: its dataset, its sample, and the SHA-256 and size of its bytes."""
    path = bundle.root / name
    assert str(path) in rows, f"{name} has no raw-file row"
    row = rows[str(path)]
    content = path.read_bytes()
    assert (row["dataset"], row["scope"], row["sample_id"], row["file_name"]) == (
        dataset,
        "individual",
        f"uuid-{sample_id}",
        path.name,
    )
    assert (row["sha256"], row["file_size"]) == (hashlib.sha256(content).hexdigest(), len(content))


# --------------------------------------------------------------------------- #
# A monogenic NIPT pair: one VCF and one per-target coverage table per parent
# --------------------------------------------------------------------------- #

_PAIR_PED = (
    "NIPTPAIR\tFATHER1\t0\t0\t1\t1\n"
    "NIPTPAIR\tCFDNA1\t0\t0\t2\t1\n"
    "NIPTPAIR\tFETUS1\tFATHER1\tCFDNA1\t0\t2\n"
)
_PAIR_MANIFEST = (
    "schema_version: 1\n"
    "family_id: NIPTPAIR\n"
    "ped: nipt_trio.ped\n"
    "analysis_type: monogenic_nipt\n"
    "pregnancy_id: ZW1\n"
    "samples:\n"
    "  CFDNA1: {assay: nipt_cfdna}\n"
    "datasets:\n"
    "  snv:\n"
    "    per_sample:\n"
    "      CFDNA1: {vcf: CFDNA1.mutect2.vcf.gz}\n"
    "      FATHER1: {vcf: FATHER1.mutect2.vcf.gz}\n"
    "  coverage:\n"
    "    per_sample:\n"
    "      CFDNA1: {target_table: coverage_CFDNA1.txt}\n"
    "      FATHER1: {target_table: coverage_FATHER1.txt}\n"
)
_COVERAGE_HEADER = (
    "#build\tchromosome\tstart\tend\tattribute\tlength\tmin\tmax\tmean\tmedian\tstdev\t"
    "zero_coverage_bases\tproportion_covered\n"
)


def _write_nipt_pair(folder: Path) -> Path:
    folder.mkdir()
    (folder / "nipt_trio.ped").write_text(_PAIR_PED)
    (folder / "manifest.yaml").write_text(_PAIR_MANIFEST)
    for sample, mean in (("CFDNA1", "1100,5"), ("FATHER1", "640,2")):
        with gzip.open(folder / f"{sample}.mutect2.vcf.gz", "wt") as handle:
            handle.write(
                "##fileformat=VCFv4.2\n"
                f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
                "chr7\t1000\t.\tA\tG\t.\tPASS\tTLOD=300\tGT:AD:DP\t0/1:900,100:1000\n"
            )
        (folder / f"coverage_{sample}.txt").write_text(
            _COVERAGE_HEADER
            + f'hg38\tchr7\t900\t1100\t"GENEA;NM_1.1;ENST1;ENSE1;1"\t200\t500\t1500\t{mean}\t1102\t20,1\t0\t100\n'
        )
    return folder


@pytest.mark.asyncio
async def test_a_nipt_pairs_coverage_tables_are_recorded_with_their_checksums(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The NIPT analysis reads each parent's depths from its coverage table: the table must
    # be in the record, with a checksum, as the VCFs are.
    monkeypatch.setattr(settings, "family_import_roots", [])
    package = _write_nipt_pair(tmp_path / "NIPTPAIR")
    validation, bundle = load_validated_family_package(package, manifest_text=kept_manifest(package))
    assert validation.valid, validation.errors
    assert bundle is not None

    rows = await _raw_file_rows(bundle)

    for sample_id in ("CFDNA1", "FATHER1"):
        _assert_recorded(rows, bundle, f"coverage_{sample_id}.txt", dataset="coverage", sample_id=sample_id)
        _assert_recorded(rows, bundle, f"{sample_id}.mutect2.vcf.gz", dataset="snv", sample_id=sample_id)
    # The four files, and the manifest CoGA kept for the import, recorded as the family's.
    assert len(rows) == 5
    [kept] = [row for row in rows.values() if row["dataset"] == "manifest"]
    assert (kept["scope"], kept["managed"], kept["sample_id"]) == ("family", True, None)
    assert Path(kept["storage_path"]).is_relative_to(tmp_path / "data")
    # The sample's own package record names its table too.
    package_record = family_package_provenance._sample_provenance(bundle)
    assert package_record["CFDNA1"]["coverage"] == {"target_table": "coverage_CFDNA1.txt"}


# --------------------------------------------------------------------------- #
# A delivery's checked SHA-256, recorded without reading the files again
# --------------------------------------------------------------------------- #

_DELIVERY_ID = "2b6f0d38-6c2e-4b8e-9a3f-5d1c7e9a0b42"


@pytest.mark.asyncio
@pytest.mark.parametrize("folder_as_checked", [True, False])
async def test_the_import_records_the_sha256_its_deliverys_check_computed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, folder_as_checked: bool
) -> None:
    # The delivery's check read every file once (verifying the pipeline's checksum, or computing
    # the SHA-256 of one listed without). The import, of the folder as that check read it, records
    # those SHA-256 and reads no file again; of a folder that differs, it hashes each file itself.
    monkeypatch.setattr(settings, "family_import_roots", [])
    package = _write_nipt_pair(tmp_path / "NIPTPAIR")
    validation, bundle = load_validated_family_package(package, manifest_text=kept_manifest(package))
    assert validation.valid, validation.errors
    assert bundle is not None and bundle.package_fingerprint
    # The delivery's fingerprint is the watcher's, of the folder alone: never the import's own,
    # which also covers the manifest CoGA keeps.
    as_checked = package_fingerprint(package, kept_manifest_sha256=None).sha256
    assert as_checked != bundle.package_fingerprint
    bundle.delivery = {
        "id": _DELIVERY_ID,
        "package_fingerprint": as_checked if folder_as_checked else "0" * 64,
    }
    checked = {
        name: hashlib.sha256((package / name).read_bytes()).hexdigest()
        for name in ("CFDNA1.mutect2.vcf.gz", "FATHER1.mutect2.vcf.gz", "coverage_CFDNA1.txt", "coverage_FATHER1.txt")
    }
    hashed: list[Path] = []
    real_hash = raw_import_files_pg._hash_and_size

    def counting(path: Path) -> tuple[str, int]:
        hashed.append(path)
        return real_hash(path)

    monkeypatch.setattr(raw_import_files_pg, "_hash_and_size", counting)
    session = _RawFileSession(bundle.ped.sample_ids, checked=checked)

    await family_package_raw_files._record_package_raw_files(
        session, bundle=bundle, family_uuid="family-uuid", family_identifier="NIPTPAIR"  # type: ignore[arg-type]
    )

    for sample_id in ("CFDNA1", "FATHER1"):
        _assert_recorded(session.rows, bundle, f"coverage_{sample_id}.txt", dataset="coverage", sample_id=sample_id)
        _assert_recorded(session.rows, bundle, f"{sample_id}.mutect2.vcf.gz", dataset="snv", sample_id=sample_id)
    if folder_as_checked:
        assert session.checked_asked == [{"delivery_id": _DELIVERY_ID, "fingerprint": as_checked}]
        assert hashed == []
    else:
        # A folder that is not as the check read it: the check is not asked, every file is hashed.
        assert session.checked_asked == []
        assert sorted(path.name for path in hashed) == sorted(checked)


# --------------------------------------------------------------------------- #
# A PCF entry: the maternal and paternal segment tables, under any of their names
# --------------------------------------------------------------------------- #

_PCF_PED = "PGTFAM\tFATHER\t0\t0\t1\t1\nPGTFAM\tMOTHER\t0\t0\t2\t1\nPGTFAM\tEMB1\tFATHER\tMOTHER\t0\t0\n"


def _write_pcf_package(folder: Path, *, maternal_key: str, paternal_key: str) -> Path:
    (folder / "PCF").mkdir(parents=True)
    (folder / "family.ped").write_text(_PCF_PED)
    for origin, mean in (("mat", "0.51"), ("pat", "0.49")):
        (folder / "PCF" / f"EMB1_pcf_{origin}_data.csv").write_text(
            '"sampleID","CHROM","arm","start.pos","end.pos","n.probes","mean"\n'
            f'"EMB1","chr1","p",1703565,119614882,232,{mean}\n'
        )
    (folder / "manifest.yaml").write_text(
        "schema_version: 1\n"
        "family_id: PGTFAM\n"
        "ped: family.ped\n"
        "datasets:\n"
        "  pcf:\n"
        "    per_sample:\n"
        f"      EMB1: {{{maternal_key}: PCF/EMB1_pcf_mat_data.csv, {paternal_key}: PCF/EMB1_pcf_pat_data.csv}}\n"
    )
    return folder


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("maternal_key", "paternal_key"),
    [("maternal", "paternal"), ("mat", "pat"), ("maternal_file", "paternal_file"), ("mat_file", "pat_file")],
)
async def test_a_pcf_entry_records_its_tables_under_each_of_their_names(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, maternal_key: str, paternal_key: str
) -> None:
    monkeypatch.setattr(settings, "family_import_roots", [])
    package = _write_pcf_package(tmp_path / "PGTFAM", maternal_key=maternal_key, paternal_key=paternal_key)
    validation, bundle = load_validated_family_package(package, manifest_text=kept_manifest(package))
    assert validation.valid, validation.errors
    assert {summary.dataset_type: summary.status for summary in validation.datasets}["pcf"] == "valid"
    assert bundle is not None

    rows = await _raw_file_rows(bundle)

    _assert_recorded(rows, bundle, "PCF/EMB1_pcf_mat_data.csv", dataset="pcf", sample_id="EMB1")
    _assert_recorded(rows, bundle, "PCF/EMB1_pcf_pat_data.csv", dataset="pcf", sample_id="EMB1")
    assert family_package_provenance._sample_provenance(bundle)["EMB1"]["pcf"] == {
        maternal_key: "PCF/EMB1_pcf_mat_data.csv",
        paternal_key: "PCF/EMB1_pcf_pat_data.csv",
    }


# --------------------------------------------------------------------------- #
# The guard: every key validation reads as a file is one the import records
# --------------------------------------------------------------------------- #

_NAMED = "named-under/"

# ManifestDataset's own file fields (``json`` is the alias of its ``json_path``).
_TOP_LEVEL_FILE_FIELDS = ("family_vcf", "annotation_tsv", "index", "bed", "vcf", "file", "json")


class _NamesAFileUnderEveryKey(dict[str, Any]):
    """A dataset entry that names a file under whatever key it is asked for (the path
    ``named-under/<key>``), except the keys switched off: the keys whose path reaches path
    resolution are the keys validation reads as files."""

    def __init__(self, off: frozenset[str]) -> None:
        # Never empty, so `dataset.model_extra or {}` keeps it.
        super().__init__(placeholder=None)
        self._off = off

    def get(self, key: Any, default: Any = None) -> Any:
        return None if key in self._off else f"{_NAMED}{key}"

    def __getitem__(self, key: Any) -> Any:
        value = self.get(key)
        if value is None:
            raise KeyError(key)
        return value

    def __contains__(self, key: object) -> bool:
        return key not in self._off


def _dataset_naming_files(off: frozenset[str], *, with_samples: bool) -> ManifestDataset:
    """A dataset naming a file under each of its own fields, under every other key of its
    top level and (``with_samples``) under every key of one sample's entry, except the
    keys switched off."""
    dataset = ManifestDataset(**{key: f"{_NAMED}{key}" for key in _TOP_LEVEL_FILE_FIELDS if key not in off})
    if with_samples:
        dataset.per_sample = {"S1": _NamesAFileUnderEveryKey(off)}
    object.__setattr__(dataset, "__pydantic_extra__", _NamesAFileUnderEveryKey(off))
    return dataset


def _explore(keys_read: Callable[[frozenset[str]], set[str]]) -> set[str]:
    """Every key read as a file, switching off in turn each key a run read: a key read only
    in another's absence (``bed`` without ``target_table``, ``mat`` without ``maternal``)
    is read once that one is off. A switch that reveals no new key is not followed."""
    found: set[str] = set()
    pending: list[frozenset[str]] = [frozenset()]
    seen: set[frozenset[str]] = set()
    while pending:
        off = pending.pop()
        if off in seen:
            continue
        seen.add(off)
        read = keys_read(off)
        if off and read <= found:
            continue
        found |= read
        pending.extend(off | {key} for key in read)
    return found


def test_every_file_validation_checks_is_one_the_import_records(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Validation checks every file the importers read, under the keys they read it by,
    # before anything is written; the import records the files named under
    # _PROVENANCE_PATH_KEYS. A key validation reads as a file that the set lacks is a file
    # imported without a raw-file row.
    read: set[str] = set()

    def recording(resolve: Callable[[Path, str | None], Path | None]) -> Callable[[Path, str | None], Path | None]:
        def resolve_and_record(root: Path, value: str | None) -> Path | None:
            if isinstance(value, str) and value.startswith(_NAMED):
                read.add(value.removeprefix(_NAMED))
            return resolve(root, value)

        return resolve_and_record

    # Each patched on the module of the checks that resolve paths with it.
    for module, name in (
        (family_package_dataset_check, "_resolve_package_path"),
        (family_package_track_checks, "_package_path_or_none"),
    ):
        monkeypatch.setattr(module, name, recording(getattr(module, name)))

    def keys_read(dataset_type: str, with_samples: bool, off: frozenset[str]) -> set[str]:
        read.clear()
        family_package_validation._validate_dataset(
            root=tmp_path,
            dataset_type=dataset_type,
            dataset=_dataset_naming_files(off, with_samples=with_samples),
            ped_sample_ids={"S1"},
            errors=[],
            warnings=[],
        )
        return set(read)

    read_as_files: set[str] = set()
    for dataset_type in SUPPORTED_DATASETS:
        for with_samples in (True, False):
            read_as_files |= _explore(partial(keys_read, dataset_type, with_samples))

    # The exploration reaches every name a file goes by, the fallbacks included, and leaves
    # out a key validation reads as a setting.
    assert {"family_vcf", "index", "target_table", "bed", "file", "bcf_index", "mat_file", "pat_file"} <= (
        read_as_files
    )
    assert "source_format" not in read_as_files
    assert read_as_files - family_package_raw_files._PROVENANCE_PATH_KEYS == set()


@pytest.mark.asyncio
async def test_record_package_raw_files_logs_sanitized_warning_on_failure(caplog) -> None:
    import logging

    class _FailingSession:
        async def execute(self, *_args, **_kwargs):
            raise RuntimeError("sensitive-token-should-not-appear")

    bundle = SimpleNamespace(delivery=None, root=Path("/nonexistent"), manifest=SimpleNamespace(datasets={}))
    caplog.set_level(logging.WARNING, logger=family_package_raw_files.logger.name)

    await family_package_raw_files._record_package_raw_files(
        _FailingSession(),  # type: ignore[arg-type]
        bundle=bundle,  # type: ignore[arg-type]
        family_uuid="11111111-1111-1111-1111-111111111111",
        family_identifier="FAM1",
    )

    assert "RuntimeError" in caplog.text
    assert "sensitive-token-should-not-appear" not in caplog.text
