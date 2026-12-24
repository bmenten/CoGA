"""A per-sample small-variant upload replaces only the calls of the samples its file holds.

The mitochondrial calls come one file per sample and are stored as one row per variant
holding every sample's call: two live rows of one variant share a sort key, the family
view reads one of them and a part merge keeps only one. So a sample's upload is merged
into the callset's stored rows inside ClickHouse (``small_variant_entry_rewrite``): the
callset's rows are staged, the file's rows are staged beside them as they are read, and one
rewrite at the end writes the other samples' calls back as stored with the uploaded calls
joining their variant's row. The rows it stores are compared with a reference model in Python
in ``integration/test_small_variant_entry_rewrite_clickhouse.py``, and the end-to-end run is
``e2e/test_e2e_mito_import_keeps_every_sample.py``; these pin the upload's steps.

The mito import hands the upload the sample's mutserve annotation as an SQLite lookup in
the temporary directory, which on Cloud Run is memory. The upload leaves a caller's
lookup open, so the import reads the sample's haplogroup from it, and the import removes
it whatever happens.
"""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, UploadFile
import pytest

from backend.app.schemas import FamilyImportDatasetSummary
from backend.app.services import clickhouse_variant_storage, family_package_datasets_mito, variant_upload_service
from backend.app.services.annotation_table_parser import parse_mutserve_annotation_lines
from backend.app.services.clickhouse_variant_storage import (
    SMALL_VARIANT_ENTRY_COLUMNS,
    SmallVariantsNotRestored,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_package_common import (
    DatasetLeftMissing,
    ManifestDataset,
    VcfSampleColumnError,
    PackageManifest,
)
from backend.app.services.family_package_dataset_job import DatasetImportJob


class _FakeSession:
    """Answers the per-sample column check's lookup of the family's sample ids."""

    async def execute(self, statement, params=None):
        assert "OR sample_id IN" in str(statement), str(statement)
        rows = [{"sample_id": name} for name in ("MOTHER", "PROBAND")]
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))

    async def commit(self) -> None:
        return None


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM1",
        project_ids=["p1"],
        sample_rows=[],
        sample_uuid_to_name={"mother-uuid": "MOTHER", "proband-uuid": "PROBAND"},
        sample_name_to_uuid={"MOTHER": "mother-uuid", "PROBAND": "proband-uuid"},
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _sample_contexts() -> dict[str, SampleMetadataContext]:
    return {
        name: SampleMetadataContext(
            sample_uuid=f"{name.lower()}-uuid",
            sample_id=name,
            family_uuid="family-uuid",
            family_id="FAM1",
            sex="und",
            project_ids=["p1"],
            assembly_id="assembly-uuid",
            assembly_name="GRCh38",
        )
        for name in ("MOTHER", "PROBAND")
    }


_PROBAND_VCF = (
    "##fileformat=VCFv4.2\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n"
    "chrM\t73\t.\tA\tG\t50\tPASS\t.\tGT:DP:AD:VAF\t1/1:500:0,500:1\n"
    "chrM\t3243\t.\tA\tG\t30\tPASS\t.\tGT:DP:AD:VAF\t0/1:500:250,250:0.5\n"
)


@pytest.fixture()
def storage(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Fake storage around the real upload: the samples the stored rows hold calls of, and
    every write it asks for."""
    state: dict[str, Any] = {
        "stored_samples": {"MOTHER", "PROBAND"},
        "staged": [],
        "shared_writes": [],
        "records": [],
        "rewrites": [],
        "deletes": [],
        "drops": [],
        "fail_rewrite": None,
    }

    async def stage(_assembly, family, *, source=None):
        state["staged"].append((family, source))
        return set(state["stored_samples"])

    async def insert(_assembly, _family, _projects, records, *, annotation_version=None, staged_from=None):
        state["shared_writes"].append((len(records), staged_from))
        state["records"].extend(records)

    async def rewrite(_assembly, _family, *, source, replaced):
        state["rewrites"].append((source, set(replaced)))
        if state["fail_rewrite"] is not None:
            raise state["fail_rewrite"]

    async def delete(*_args, **kwargs):
        state["deletes"].append(kwargs.get("source"))

    async def drop(_assembly, family):
        state["drops"].append(family)

    async def must_not_run(*_args, **_kwargs):
        raise AssertionError("a per-sample upload does not count, begin or refresh the source itself")

    async def no_lock(*_args, **_kwargs):
        return None

    for name, fn in {
        "stage_family_small_variant_entries": stage,
        "insert_small_variant_records": insert,
        "rewrite_staged_family_small_variants": rewrite,
        "delete_family_small_variants": delete,
        "drop_staged_family_small_variant_entries": drop,
        "count_family_small_variants": must_not_run,
        "begin_family_small_variant_write": must_not_run,
        "refresh_family_small_variant_summaries": must_not_run,
        # The family's write lock is Postgres's; test_family_variant_writes_serialized has it.
        "lock_family_variant_writes": no_lock,
    }.items():
        monkeypatch.setattr(variant_upload_service, name, fn)
    return state


def _restore_failed() -> SmallVariantsNotRestored:
    lost = SmallVariantsNotRestored(source="mito")
    lost.__cause__ = RuntimeError("ClickHouse went away")
    return lost


async def _upload(text: str, *, overwrite: bool) -> dict[str, Any]:
    return await variant_upload_service.upload_family_small_variant_file(
        _FakeSession(),  # type: ignore[arg-type]
        context=_context(),
        sample_contexts=_sample_contexts(),
        file=UploadFile(file=BytesIO(text.encode()), filename="PROBAND.vcf"),
        overwrite=overwrite,
        format_hint="mito",
        overwrite_scope="samples",
    )


@pytest.mark.asyncio
async def test_samples_scope_stages_its_rows_and_rewrites_its_callset_with_them(storage) -> None:
    result = await _upload(_PROBAND_VCF, overwrite=True)

    assert result["inserted"] == 2
    # The callset's rows are staged before the file is read, and the file's rows beside them,
    # numbered in file order; the family's rows are written only by the rewrite.
    assert storage["staged"] == [("family-uuid", "mito")]
    assert storage["shared_writes"] == [(2, 0)]
    assert storage["deletes"] == []
    assert storage["rewrites"] == [("mito", {"PROBAND"})]
    # The rewrite drops what was staged itself.
    assert storage["drops"] == []


@pytest.mark.asyncio
async def test_samples_scope_refuses_without_overwrite_when_the_files_samples_have_calls(storage) -> None:
    with pytest.raises(HTTPException) as exc:
        await _upload(_PROBAND_VCF, overwrite=False)
    assert exc.value.status_code == 409
    assert storage["shared_writes"] == [] and storage["rewrites"] == [] and storage["deletes"] == []
    # What it staged goes.
    assert storage["drops"] == ["family-uuid"]


@pytest.mark.asyncio
async def test_samples_scope_accepts_without_overwrite_a_sample_with_no_calls(storage) -> None:
    storage["stored_samples"] = {"MOTHER"}
    result = await _upload(_PROBAND_VCF, overwrite=False)
    assert result["inserted"] == 2
    assert storage["rewrites"] == [("mito", {"PROBAND"})]


@pytest.mark.asyncio
async def test_a_failed_rewrite_raises_its_error_and_never_clears_the_source(storage) -> None:
    # The rewrite put the stored rows back itself (small_variant_entry_rewrite).
    storage["fail_rewrite"] = RuntimeError("ClickHouse went away")
    with pytest.raises(RuntimeError, match="ClickHouse went away"):
        await _upload(_PROBAND_VCF, overwrite=True)
    # The upload's own cleanup deletes its whole source; for one sample's file that
    # would be every other sample's calls.
    assert storage["deletes"] == []
    assert storage["drops"] == []


@pytest.mark.asyncio
async def test_a_rewrite_whose_rows_cannot_be_put_back_names_every_sample_they_held(storage) -> None:
    # The rewrite fails after its delete, and so does the write of the rows as they were:
    # the mother's calls may be gone too, not only the proband's the file brought.
    storage["fail_rewrite"] = _restore_failed()
    with pytest.raises(DatasetLeftMissing) as raised:
        await _upload(_PROBAND_VCF, overwrite=True)

    # the error names each sample whose calls the rows held, and the import flags
    # the dataset for them too (scope_with_samples), not only for the samples it names.
    assert raised.value.samples == ["MOTHER", "PROBAND"]
    assert str(raised.value.__cause__) == "ClickHouse went away"
    # The staged rows, the only copy of the callset's, stay.
    assert storage["deletes"] == [] and storage["drops"] == []


@pytest.mark.asyncio
async def test_samples_scope_refuses_a_file_that_names_no_sample(storage) -> None:
    headerless = "##fileformat=VCFv4.2\nchrM\t73\t.\tA\tG\t50\tPASS\t.\tGT\t1/1\n"
    with pytest.raises(HTTPException) as exc:
        await _upload(headerless, overwrite=True)
    assert exc.value.status_code == 400
    assert storage["rewrites"] == []
    assert storage["drops"] == ["family-uuid"]


def _mito_record() -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    return SmallVariantRecord(
        variant_key=None,
        variant_id="M-73-A-G",
        chr="M",
        start=73,
        end=73,
        ref="A",
        alt="G",
        source="mito",
        rsid=None,
        filters=["PASS"],
        gene_symbols=[],
        annotations=[],
        calls=[SmallVariantCall(sample="PROBAND", gt="1/1", gq=30.0, dp=500, af=[1.0], ad=[0, 500], ps=None)],
        qual=30.0,
    )


@pytest.mark.asyncio
async def test_entry_columns_are_the_columns_the_insert_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    # The rewrite stages and writes back the rows by SMALL_VARIANT_ENTRY_COLUMNS, so the insert
    # must write exactly those, in that order, to entries and to the staging table alike.
    inserts: list[tuple[str, Any]] = []

    async def fake_execute(query, params=None, data=None):
        if "SNV_INDEL/entries" in query and "INSERT" in query:
            inserts.append((" ".join(query.split()), data))
        return []

    async def fake_ensure(_assembly):
        return None

    monkeypatch.setattr(clickhouse_variant_storage, "_execute", fake_execute)
    monkeypatch.setattr(clickhouse_variant_storage, "ensure_clickhouse_variant_tables", fake_ensure)
    await clickhouse_variant_storage.insert_small_variant_records("GRCh38", "family-uuid", ["p1"], [_mito_record()])
    await clickhouse_variant_storage.insert_small_variant_records(
        "GRCh38", "family-uuid", ["p1"], [_mito_record()], staged_from=5
    )

    [(entries, [row]), (staging, [staged])] = inserts
    for insert in (entries, staging):
        written = [column.strip().strip("`") for column in insert.split("(", 1)[1].split(")", 1)[0].split(",")]
        assert tuple(written[: len(SMALL_VARIANT_ENTRY_COLUMNS)]) == SMALL_VARIANT_ENTRY_COLUMNS
    assert "SNV_INDEL/entries_staging`" in staging and staging.endswith("`sign`, staged, seq) VALUES")
    assert staged == (*row, "uploaded", 5)
    entry = dict(zip(SMALL_VARIANT_ENTRY_COLUMNS, row))
    assert (entry["source"], entry["pos"], entry["calls.sampleId"], entry["qual"]) == ("mito", 73, ["PROBAND"], 30.0)


@pytest.mark.asyncio
async def test_a_staged_row_is_numbered_by_its_record(monkeypatch: pytest.MonkeyPatch) -> None:
    # A variant has a row in each project: numbered by record, the later record of an identity
    # is numbered higher than the earlier one, in the same batch or the next.
    staged: list[tuple[Any, ...]] = []

    async def fake_execute(query, params=None, data=None):
        if "SNV_INDEL/entries_staging" in query:
            staged.extend(data)
        return []

    async def fake_ensure(_assembly):
        return None

    monkeypatch.setattr(clickhouse_variant_storage, "_execute", fake_execute)
    monkeypatch.setattr(clickhouse_variant_storage, "ensure_clickhouse_variant_tables", fake_ensure)
    later = replace(_mito_record(), variant_id="M-150-C-T", start=150, end=150, ref="C", alt="T")
    projects = ["p1", "p2"]
    await clickhouse_variant_storage.insert_small_variant_records(
        "GRCh38", "family-uuid", projects, [_mito_record(), later], staged_from=5
    )
    await clickhouse_variant_storage.insert_small_variant_records(
        "GRCh38", "family-uuid", projects, [_mito_record()], staged_from=7
    )

    project, pos = SMALL_VARIANT_ENTRY_COLUMNS.index("project_guid"), SMALL_VARIANT_ENTRY_COLUMNS.index("pos")
    assert [(row[project], row[pos], row[-1]) for row in staged] == [
        ("p1", 73, 5), ("p2", 73, 5), ("p1", 150, 6), ("p2", 150, 6), ("p1", 73, 7), ("p2", 73, 7),
    ]


# mutserve's annotation of the proband's two chrM variants. Each row lists the haplogroups
# its variant marks; the sample's haplogroup is the one most rows name (H1, twice).
_MUTSERVE_TSV = (
    "ID\tFilter\tPos\tRef\tVariant\tVariantLevel\tCoverage\tMaplocus\tPhylotree17_haplogroups\n"
    "sample\tGERMLINE\t73\tA\tG\t1.0\t500\tMT-DLOOP2\tH2a2a1,H1\n"
    "sample\tGERMLINE\t3243\tA\tG\t0.5\t500\tMT-TL1\tH1\n"
)

_VEP_TSV = (
    "#Uploaded_variation\tLocation\tAllele\tGene\tFeature\tFeature_type\tConsequence\tIMPACT\tSYMBOL\n"
    "chrM_3243_A/G\tchrM:3243\tG\tENSG1\tENST1\tTranscript\tnon_coding_transcript_exon_variant\tMODIFIER\tMT-TL1\n"
)


@pytest.fixture()
def scratch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The temporary directory the annotation lookups are created in, empty to begin with."""
    directory = tmp_path / "tmp"
    directory.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


@pytest.mark.asyncio
async def test_the_upload_leaves_a_callers_lookup_open_and_removes_its_own(storage, scratch: Path) -> None:
    lookup = parse_mutserve_annotation_lines(_MUTSERVE_TSV.splitlines(keepends=True))
    try:
        for fail_rewrites in (0, 1):
            storage["fail_rewrite"] = RuntimeError("ClickHouse went away") if fail_rewrites else None
            try:
                result = await variant_upload_service.upload_family_small_variant_file(
                    _FakeSession(),  # type: ignore[arg-type]
                    context=_context(),
                    sample_contexts=_sample_contexts(),
                    file=UploadFile(file=BytesIO(_PROBAND_VCF.encode()), filename="PROBAND.vcf"),
                    overwrite=True,
                    format_hint="mito",
                    vep_annotations=lookup,
                    overwrite_scope="samples",
                )
                assert result["annotation_rows"] == 2
            except RuntimeError:
                assert fail_rewrites
            # Succeeded or not, the caller's lookup is still there for it to read and close.
            assert lookup.conn is not None
            assert len(list(scratch.iterdir())) == 1
    finally:
        lookup.close()
    assert list(scratch.iterdir()) == []

    # A VEP table the upload parses itself is the upload's to remove.
    storage["fail_rewrite"] = None
    await variant_upload_service.upload_family_small_variant_file(
        _FakeSession(),  # type: ignore[arg-type]
        context=_context(),
        sample_contexts=_sample_contexts(),
        file=UploadFile(file=BytesIO(_PROBAND_VCF.encode()), filename="PROBAND.vcf"),
        overwrite=True,
        format_hint="mito",
        annotation_file=UploadFile(file=BytesIO(_VEP_TSV.encode()), filename="PROBAND.vep.tsv"),
        overwrite_scope="samples",
    )
    assert list(scratch.iterdir()) == []


@pytest.fixture()
def recorded_mtdna(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    """The mtDNA metadata the import records, by sample."""
    recorded: dict[str, dict[str, Any]] = {}

    async def record(_session, *, sample_context, mtdna):
        recorded[sample_context.sample_id] = mtdna

    monkeypatch.setattr(family_package_datasets_mito, "record_sample_mtdna_metadata", record)
    return recorded


def _mito_job(root: Path, vcf: str, annotation: str = _MUTSERVE_TSV) -> DatasetImportJob:
    """The proband's entry of a package's ``mito`` dataset: its chrM VCF and mutserve annotation."""
    root.mkdir(exist_ok=True)
    (root / "PROBAND.vcf").write_text(vcf, encoding="utf-8")
    (root / "PROBAND_snv_annot.txt").write_text(annotation, encoding="utf-8")
    return DatasetImportJob(
        session=_FakeSession(),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=root, manifest=PackageManifest()),  # type: ignore[arg-type]
        dataset=ManifestDataset(
            per_sample={"PROBAND": {"vcf": "PROBAND.vcf", "annotation_tsv": "PROBAND_snv_annot.txt"}}
        ),
        summary=FamilyImportDatasetSummary(dataset_type="mito", status="valid"),
        family_context=_context(),
        sample_contexts=_sample_contexts(),
    )


@pytest.mark.asyncio
async def test_the_mito_import_records_the_samples_haplogroup_and_removes_its_lookup(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path
) -> None:
    summary = await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", _PROBAND_VCF))

    assert summary.status == "imported"
    assert summary.summary["PROBAND"]["inserted"] == 2
    # Read from the annotation after the upload, which leaves it open for its caller.
    assert recorded_mtdna == {"PROBAND": {"haplogroup": "H1", "haplogroup_support": 2}}
    assert list(scratch.iterdir()) == []


_HEADER = "\n".join(_PROBAND_VCF.splitlines()[:2]) + "\n"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "vcf",
    [
        # A header alone ...
        _HEADER,
        # ... or records none of which the loader can store: a POS that is no position, a
        # line cut short, a line without the sample's column.
        _HEADER
        + "chrM\t-3\t.\tA\tG\t50\tPASS\t.\tGT\t1/1\n"
        + "chrM\t73\t.\tA\n"
        + "chrM\t150\t.\tC\tT\t50\tPASS\t.\tGT\n",
    ],
    ids=["header-alone", "no-readable-record"],
)
async def test_a_chrm_vcf_without_a_record_fails_the_dataset_with_the_calls_as_they_were(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path, vcf: str
) -> None:
    # The owner's decision: a mitochondrial SNV file without a variant record is a
    # failed analysis, not "no chrM variants called": the proband's stored call stays, and
    # the dataset fails.
    with pytest.raises(RuntimeError, match=r"the chrM VCF of PROBAND \(PROBAND\.vcf\) holds no variant record"):
        await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", vcf))

    assert storage["rewrites"] == [] and storage["deletes"] == []
    assert recorded_mtdna == {}
    assert list(scratch.iterdir()) == []


@pytest.mark.asyncio
async def test_a_chrm_vcf_without_a_record_fails_the_dataset_before_any_samples_calls_are_replaced(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path
) -> None:
    # The mother's file holds her calls, the proband's none: every file is read up to its
    # first record before any sample's calls are replaced, so the mother's stay as stored too.
    root = tmp_path / "package"
    root.mkdir()
    (root / "MOTHER.vcf").write_text(_PROBAND_VCF.replace("FORMAT\tPROBAND", "FORMAT\tMOTHER"), encoding="utf-8")
    (root / "PROBAND.vcf").write_text(_HEADER, encoding="utf-8")
    job = DatasetImportJob(
        session=_FakeSession(),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=root, manifest=PackageManifest()),  # type: ignore[arg-type]
        dataset=ManifestDataset(per_sample={"MOTHER": {"vcf": "MOTHER.vcf"}, "PROBAND": {"vcf": "PROBAND.vcf"}}),
        summary=FamilyImportDatasetSummary(dataset_type="mito", status="valid"),
        family_context=_context(),
        sample_contexts=_sample_contexts(),
    )

    with pytest.raises(RuntimeError, match="No mitochondrial call was replaced"):
        await family_package_datasets_mito._import_mito_dataset(job)

    # Neither the mother's calls nor the proband's are replaced.
    assert storage["rewrites"] == [] and storage["shared_writes"] == []
    assert recorded_mtdna == {}


@pytest.mark.asyncio
async def test_a_failed_mito_upload_leaves_no_lookup(storage, scratch: Path, recorded_mtdna, tmp_path: Path) -> None:
    storage["fail_rewrite"] = RuntimeError("ClickHouse went away")

    with pytest.raises(RuntimeError, match="ClickHouse went away"):
        await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", _PROBAND_VCF))

    assert recorded_mtdna == {}
    assert list(scratch.iterdir()) == []


@pytest.mark.asyncio
async def test_a_file_naming_another_sample_is_refused_before_its_annotation_is_read(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path
) -> None:
    # The mother's file under the proband's entry: a one-column file is not taken as its
    # entry's sample whatever it names, so it is not bound to the proband.
    mothers_file = _PROBAND_VCF.replace("FORMAT\tPROBAND", "FORMAT\tMOTHER")

    with pytest.raises(VcfSampleColumnError, match="'MOTHER' is MOTHER"):
        await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", mothers_file))

    assert storage["rewrites"] == [] and recorded_mtdna == {}
    assert list(scratch.iterdir()) == []


@pytest.mark.asyncio
async def test_a_per_sample_mito_file_gives_its_sample_its_own_column_only(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path
) -> None:
    # A file with a second column under the proband's entry: only the proband's calls are
    # read; the other column's (here a stranger's) are not stored under anyone.
    lines = _PROBAND_VCF.splitlines()
    two_samples = "\n".join(
        [lines[0], lines[1] + "\tSTRANGER"] + [line + "\t0/1:500:400,100:0.2" for line in lines[2:]]
    ) + "\n"

    summary = await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", two_samples))

    assert summary.status == "imported"
    assert summary.summary["PROBAND"]["inserted"] == 2
    assert storage["rewrites"] == [("mito", {"PROBAND"})]
    calls = {
        (record.start, call.sample): (call.gt, call.af) for record in storage["records"] for call in record.calls
    }
    # The proband's own column (1/1 at 73, 50% at 3243), not the stranger's (20% at both).
    proband = [key for key in calls if key[0] == 3243 and key[1] in {"PROBAND", "proband-uuid"}]
    assert len(proband) == 1 and calls[proband[0]] == ("0/1", [0.5])
    assert not any("STRANGER" in sample for _pos, sample in calls)


@pytest.mark.asyncio
async def test_a_column_of_a_family_mito_file_keeps_the_records_filter_and_qual_with_its_call(
    storage, scratch: Path, recorded_mtdna, tmp_path: Path
) -> None:
    # The rows then join the FILTER values of several files, which are no one call's. The
    # record's INFO describes both of the file's samples, so none of its metrics is the call's.
    header, columns, *_records = _PROBAND_VCF.splitlines()
    family_file = "\n".join([
        header,
        columns + "\tMOTHER",
        "chrM\t73\t.\tA\tG\t41\tstrand_bias;weak_evidence\tTLOD=9\tGT:DP:AD:AF\t1/1:500:0,500:1\t0/1:500:400,100:0.2",
        "chrM\t3243\t.\tA\tG\t.\t.\tTLOD=9\tGT:DP:AD:AF\t0/1:500:250,250:0.5\t0/1:500:400,100:0.2",
    ]) + "\n"

    await family_package_datasets_mito._import_mito_dataset(_mito_job(tmp_path / "package", family_file))

    assert [
        (record.start, call.filters, call.metrics) for record in storage["records"] for call in record.calls
    ] == [(73, ["strand_bias", "weak_evidence"], {"QUAL": 41.0}), (3243, ["."], {})]
