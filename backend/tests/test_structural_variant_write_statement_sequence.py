"""The statements the structural-variant writers issue, path by path, pinned in order.

Two paths write a family's SVs: the single-file upload of one sample's Sniffles or Spectre
VCF (``structural_variant_upload.upload_structural_variant_file``) and a package import's
NeedlR and HiFiCNV datasets (``family_package_datasets_structural_variants``). Both record the
file on each sample (``samples.metadata.sv_files``) and the versions its header names in the
annotation manifest, around their write of ClickHouse. Every call they make into ClickHouse or
Postgres is faked here at the module's edge and recorded, Postgres's statements with the
values they bind: the upload's success, its refusals and a failure at each statement with the
clean-up that follows it, and each package dataset's success and failures. All samples and
values here are synthetic.
"""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException, UploadFile
import pytest

from backend.app.services import (
    annotation_manifest_service,
    family_package_dataset_job,
    family_package_datasets_structural_variants,  # noqa: F401 - registers the NeedlR and CNV importers
    structural_variant_upload,
)
from backend.app.services.clickhouse_variant_records import (
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.clickhouse_variant_storage import StructuralVariantsNotRestored
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_package_common import ManifestDataset, PedMember
from backend.tests._family_import_fakes import admin_user
from backend.tests._package_dataset_fakes import dataset_job, package_file, patch_dataset_modules

pytestmark = pytest.mark.asyncio


class _Injected(RuntimeError):
    """The failure injected at one statement."""


class _Log:
    """Every statement issued, recorded in order. ``fail`` names the statements (each with
    ``#n`` its n-th call) that raise after they are recorded; ``fail_with`` what they raise."""

    def __init__(self, *, fail: tuple[str, ...] = (), fail_with: Callable[[str], Exception] = _Injected) -> None:
        self.entries: list[str] = []
        self.fail = fail
        self.fail_with = fail_with
        self.calls: dict[str, int] = {}

    def __call__(self, statement: str) -> None:
        self.entries.append(statement)
        name = statement.split(" ", 1)[0]
        self.calls[name] = self.calls.get(name, 0) + 1
        if {name, f"{name}#{self.calls[name]}"} & set(self.fail):
            raise self.fail_with(statement)


class _Result:
    def __init__(self, value: Any) -> None:
        self.value = value

    def scalar_one_or_none(self) -> Any:
        return self.value


class _Session:
    """Postgres as the writers use it: each statement recorded with what it binds. A
    sample's stored metadata is read as ``metadata``."""

    def __init__(self, log: _Log, metadata: dict[str, Any] | None) -> None:
        self.log = log
        self.metadata = metadata

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = " ".join(str(statement).split())
        if sql.startswith("SELECT 1 FROM families") and sql.endswith("FOR NO KEY UPDATE"):
            self.log(f"lock_family_row {params['family_uuid']}")
            return _Result(None)
        if sql.startswith("SELECT metadata FROM samples"):
            self.log(f"select_metadata {params['sample_id']}")
            return _Result(json.loads(json.dumps(self.metadata)) if self.metadata is not None else None)
        if sql.startswith("UPDATE samples SET metadata"):
            self.log(f"update_metadata {params['sample_id']} {params['metadata_json']}")
            return _Result(None)
        raise AssertionError(f"unexpected statement: {sql}")

    async def commit(self) -> None:
        self.log("commit")


def _install_provenance(monkeypatch: pytest.MonkeyPatch, log: _Log) -> None:
    async def provenance(_session, *, family_uuid, assembly_id, modules, analysis, modality):
        log(f"provenance {family_uuid} {assembly_id} {analysis} {modality} {json.dumps(modules, sort_keys=True)}")

    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", provenance)


# --------------------------------------------------------------------------- #
# The single-file upload of one sample's SV VCF
# --------------------------------------------------------------------------- #

_FAMILY = FamilyMetadataContext(
    family_uuid="family-uuid",
    family_id="F1",
    project_ids=["project-1"],
    sample_rows=[
        {"sample_uuid": "uuid-PROBAND", "sample_id": "PROBAND", "sex": "female", "role": "proband"},
        {"sample_uuid": "uuid-MOTHER", "sample_id": "MOTHER", "sex": "female", "role": "mother"},
    ],
    sample_uuid_to_name={"uuid-PROBAND": "PROBAND", "uuid-MOTHER": "MOTHER"},
    sample_name_to_uuid={"PROBAND": "uuid-PROBAND", "MOTHER": "uuid-MOTHER"},
    affected_sample_names=["PROBAND"],
    assembly_id="assembly-1",
    assembly_name="GRCh38",
)
_PROBAND = SampleMetadataContext(
    sample_uuid="uuid-PROBAND",
    sample_id="PROBAND",
    family_uuid="family-uuid",
    family_id="F1",
    sex="female",
    project_ids=["project-1"],
    assembly_id="assembly-1",
    assembly_name="GRCh38",
)
_SNIFFLES = (
    "##fileformat=VCFv4.2\n"
    "##source=Sniffles2_2.2\n"
    "##reference=GRCh38.fa\n"
    '##INFO=<ID=SVTYPE,Number=1,Type=String,Description="Type of structural variant">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n"
    "chr1\t10000\tsv1\tN\t<DEL>\t60\tPASS\tSVTYPE=DEL;SVLEN=-5000;END=15000;SUPPORT=12\tGT\t0/1\n"
    "chr2\t20000\tsv2\tN\t<DUP>\t40\tPASS\tSVTYPE=DUP;SVLEN=3000;END=23000;SUPPORT=9\tGT\t1/1\n"
)
# The mother's deletion this source stores: written back beside the proband's.
_STORED = [
    StoredStructuralVariantRow(
        project_id="project-1",
        record=StructuralVariantRecord(
            variant_key=7,
            variant_id="1-10000-15000-DEL---",
            chr="1",
            start=10000,
            end=15000,
            sv_type="DEL",
            source="sniffles",
            remote_chr=None,
            remote_start=None,
            remote_end=None,
            sv_len=-5000,
            filters=[],
            gene_symbols=[],
            annotations=[],
            calls=[StructuralVariantCall(sample="MOTHER", gt="0/1", qual=None, read_support=None, filter=None)],
        ),
    )
]


# The proband's stored metadata: another source's SV file, and a value of its own.
_STORED_METADATA: dict[str, Any] = {"sv_files": {"needlr": "family.vcf"}, "qc": 1}


def _not_restored(_statement: str) -> Exception:
    return StructuralVariantsNotRestored(source="sniffles")


def _rows(rows: list[StoredStructuralVariantRow]) -> str:
    return "; ".join(
        f"{row.project_id}:{row.record.variant_id}:{row.record.variant_key}:{row.record.gene_symbols}:"
        + ",".join(f"{call.sample}={call.gt}" for call in row.record.calls)
        for row in rows
    )


def _install_sv_upload(monkeypatch: pytest.MonkeyPatch, log: _Log, *, stored: list[StoredStructuralVariantRow]) -> None:
    async def known(_session, *, family_uuid, header_samples):
        log(f"known_samples {family_uuid} {header_samples}")
        return {"PROBAND", "MOTHER"}

    async def lock(_session, family_uuid, kinds, *, samples):
        log(f"lock {family_uuid} {list(kinds)} {sorted(samples)}")

    async def fetch(assembly, family_uuid, *, source):
        log(f"fetch {assembly} {family_uuid} {source}")
        return list(stored)

    async def genes(_session, *, assembly_id, chroms):
        log(f"genes {assembly_id} {chroms}")
        return {"1": [(9000, 12000, "GENE1")]}

    async def mark(*, family_uuid, items):
        log(f"mark {family_uuid} {items}")
        return "upload-mark"

    async def stopped_restores(_session, *, context, user):
        log(f"stopped_restores {context.family_uuid} {user.username}")
        return 0

    async def record_upload(_session, *, family_uuid, dataset, scope, overwrite, mark):
        log(f"record_upload {family_uuid} {dataset} {scope} overwrite={overwrite} {mark}")

    async def rewrite(assembly, family_uuid, rows, *, source, stored):
        log(f"rewrite {assembly} {family_uuid} {source} stored={len(stored)} rows=[{_rows(rows)}]")

    async def end_mark(_session, *, family_uuid, mark):
        log(f"end_mark {family_uuid} {mark}")

    for name, value in {
        "known_vcf_sample_ids": known,
        "lock_family_variant_writes": lock,
        "fetch_family_structural_variant_rows": fetch,
        "_fetch_genes_for_chroms": genes,
        "mark_family_upload": mark,
        "record_interrupted_overwrites": stopped_restores,
        "record_family_upload": record_upload,
        "rewrite_family_structural_variants": rewrite,
        "end_family_write_mark": end_mark,
    }.items():
        monkeypatch.setattr(structural_variant_upload, name, value)
    _install_provenance(monkeypatch, log)


async def _sv_upload(
    monkeypatch: pytest.MonkeyPatch,
    *,
    body: str = _SNIFFLES,
    stored: list[StoredStructuralVariantRow] = _STORED,
    metadata: dict[str, Any] | None | str = "stored",
    fail: str | tuple[str, ...] = (),
    fail_with: Callable[[str], Exception] = _Injected,
    **options: Any,
) -> list[str]:
    log = _Log(fail=(fail,) if isinstance(fail, str) else fail, fail_with=fail_with)
    _install_sv_upload(monkeypatch, log, stored=stored)
    options.setdefault("overwrite", True)
    options.setdefault("uploaded_by", admin_user())
    try:
        result = await structural_variant_upload.upload_structural_variant_file(
            _Session(log, _STORED_METADATA if metadata == "stored" else metadata),  # type: ignore[arg-type]
            family_context=_FAMILY,
            sample_context=_PROBAND,
            file=UploadFile(filename="PROBAND.sniffles.vcf", file=BytesIO(body.encode())),
            format_hint="sniffles",
            **options,
        )
        log.entries.append(f"result {json.dumps(result, sort_keys=True)}")
    except HTTPException as error:
        log.entries.append(f"raised HTTPException {error.status_code} {error.detail}")
    except Exception as error:  # noqa: BLE001 - the path's outcome is part of its record
        log.entries.append(f"raised {type(error).__name__}")
    return log.entries


_KNOWN = "known_samples family-uuid ['PROBAND']"
_LOCK = "lock family-uuid ['structural_variants'] ['uuid-PROBAND']"
_FETCH = "fetch GRCh38 family-uuid sniffles"
_GENES = "genes assembly-1 ['1', '2']"
_MARK = (
    "mark family-uuid [('sv_sniffles', {'source': None, 'samples': ['MOTHER']}), "
    "('sv_sniffles', {'source': None, 'samples': ['PROBAND']})]"
)
# Before the upload can end a stopped restore's mark.
_STOPPED = "stopped_restores family-uuid admin@example.com"
_RECORD = "record_upload family-uuid sv_sniffles {'source': None, 'samples': ['PROBAND']} overwrite=True upload-mark"
_REWRITE = (
    "rewrite GRCh38 family-uuid sniffles stored=1 rows=["
    "project-1:1-10000-15000-DEL---:7:['GENE1']:MOTHER=0/1,PROBAND=0/1; "
    "project-1:2-20000-23000-DUP---:None:[]:PROBAND=1/1]"
)
_SELECT = "select_metadata uuid-PROBAND"
_UPDATE = (
    'update_metadata uuid-PROBAND {"sv_files": {"needlr": "family.vcf", "sniffles": "PROBAND.sniffles.vcf"}, '
    '"qc": 1}'
)
_MODULES = (
    '{"assembly": {"detail": "from VCF ##reference", "version": "GRCh38.fa"}, '
    '"sniffles": {"detail": "sv caller", "version": "2.2"}}'
)
_PROVENANCE = f"provenance family-uuid assembly-1 unspecified sv {_MODULES}"
_RESULT = (
    f'result {{"annotation_provenance": {_MODULES}, "created": 1, "merged": 1, "processed": 2, '
    '"skipped_without_extent": 0, "source_format": "sniffles"}'
)
_UPLOAD = [
    _KNOWN, _LOCK, _FETCH, _GENES, _MARK, _STOPPED, _RECORD, _REWRITE, _SELECT, _UPDATE, _PROVENANCE, "commit",
]


async def test_an_sv_upload(monkeypatch) -> None:
    assert await _sv_upload(monkeypatch) == [*_UPLOAD, _RESULT]


async def test_an_sv_upload_called_on_another_build_reads_and_writes_nothing(monkeypatch) -> None:
    body = _SNIFFLES.replace("##INFO", "##contig=<ID=chr1,length=248387328>\n##INFO", 1)
    assert await _sv_upload(monkeypatch, body=body) == [
        "raised HTTPException 400 The structural variant VCF was called on T2T-CHM13v2.0, not on GRCh38: its "
        "header gives T2T-CHM13v2.0's chromosome lengths. Nothing was stored."
    ]


async def test_an_sv_upload_onto_a_sample_without_stored_metadata(monkeypatch) -> None:
    log = await _sv_upload(monkeypatch, metadata={})
    assert log[9] == 'update_metadata uuid-PROBAND {"sv_files": {"sniffles": "PROBAND.sniffles.vcf"}}'
    # A sample the read does not find: its metadata is written as if it held none.
    log = await _sv_upload(monkeypatch, metadata=None)
    assert log[8:10] == [_SELECT, 'update_metadata uuid-PROBAND {"sv_files": {"sniffles": "PROBAND.sniffles.vcf"}}']


async def test_an_sv_upload_without_its_record(monkeypatch) -> None:
    log = await _sv_upload(monkeypatch, uploaded_by=None)
    assert log == [_KNOWN, _LOCK, _FETCH, _GENES, _REWRITE, _SELECT, _UPDATE, _PROVENANCE, "commit", _RESULT]


async def test_an_sv_upload_refused(monkeypatch) -> None:
    # The sample's calls are stored, and no overwrite.
    stored = [
        StoredStructuralVariantRow(
            project_id="project-1",
            record=StructuralVariantRecord(
                variant_key=8, variant_id="1-1-2-DEL", chr="1", start=1, end=2, sv_type="DEL", source="sniffles",
                remote_chr=None, remote_start=None, remote_end=None, sv_len=None, filters=[], gene_symbols=[], annotations=[],
                calls=[StructuralVariantCall(sample="PROBAND", gt="0/1", qual=None, read_support=None, filter=None)],
            ),
        )
    ]
    assert await _sv_upload(monkeypatch, stored=stored, overwrite=False) == [
        _KNOWN, _LOCK, _FETCH,
        "raised HTTPException 409 Structural variants already exist for this sample and source",
    ]
    # A file without a record.
    header = _SNIFFLES.split("chr1\t", 1)[0]
    assert await _sv_upload(monkeypatch, body=header) == [
        _KNOWN, _LOCK, _FETCH, "genes assembly-1 []",
        "raised HTTPException 400 No valid structural-variant records found",
    ]


# What a failure at each statement leaves: before the mark, nothing; from the mark to the
# rewrite, the mark ends; after the rewrite (or a rewrite that could not put the rows back),
# the mark stays.
@pytest.mark.parametrize(
    ("fail", "fail_with", "expected"),
    [
        ("lock", _Injected, [_KNOWN, _LOCK]),
        ("fetch", _Injected, [_KNOWN, _LOCK, _FETCH]),
        ("genes", _Injected, [_KNOWN, _LOCK, _FETCH, _GENES]),
        ("mark", _Injected, [_KNOWN, _LOCK, _FETCH, _GENES, _MARK]),
        ("stopped_restores", _Injected, [*_UPLOAD[:6], "end_mark family-uuid upload-mark"]),
        ("record_upload", _Injected, [*_UPLOAD[:7], "end_mark family-uuid upload-mark"]),
        ("rewrite", _Injected, [*_UPLOAD[:8], "end_mark family-uuid upload-mark"]),
        ("rewrite", _not_restored, _UPLOAD[:8]),
        ("select_metadata", _Injected, _UPLOAD[:9]),
        ("update_metadata", _Injected, _UPLOAD[:10]),
        ("provenance", _Injected, _UPLOAD[:11]),
        ("commit", _Injected, _UPLOAD),
    ],
)
async def test_an_sv_upload_failing_at(monkeypatch, fail, fail_with, expected) -> None:
    log = await _sv_upload(monkeypatch, fail=fail, fail_with=fail_with)
    assert log == [*expected, f"raised {type(fail_with('')).__name__}"]


# --------------------------------------------------------------------------- #
# A package's NeedlR and HiFiCNV datasets
# --------------------------------------------------------------------------- #

_NEEDLR = (
    "##fileformat=VCFv4.2\n"
    '##INFO=<ID=GENCODE,Number=.,Type=String,Description="Overlapping genes (GENCODE v45)">\n'
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
    "chr1\t20000\t.\tA\tAGGGGG\t.\t.\tSVTYPE=INS;SVLEN=5;Query_ID=S1_sv_phased;Genotype=0/1;Alt_Reads=8\n"
    "chr1\t30000\t.\tN\t<DEL>\t.\t.\tSVTYPE=DEL;SVLEN=-800;END=30800;Query_ID=S2_sv_phased;Genotype=1/1;Alt_Reads=9\n"
)
_HIFICNV = (
    "##fileformat=VCFv4.2\n##source=HiFiCNV v1.0.1-1ad3ef5\n"
    "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSample0\n"
    "chr1\t1000\tHiFiCNV.DUP.1\tN\t<DUP>\t20\tPASS\tSVTYPE=DUP;END=9000\tGT:CN\t0/1:{cn}\n"
)


def _ped() -> list[PedMember]:
    return [
        PedMember(family_id="FAM", iid=name, pid="0", mid="0", sex="2", phen="0", line_no=index, clinical_status="unknown")
        for index, name in enumerate(("S1", "S2"), 1)
    ]


def _install_package_stores(monkeypatch: pytest.MonkeyPatch, log: _Log) -> None:
    async def known(_session, *, family_uuid, header_samples):
        log(f"known_samples {family_uuid} {header_samples}")
        return {"S1", "S2"}

    async def lock(_session, family_uuid, kinds, *, samples):
        log(f"lock {family_uuid} {list(kinds)} {sorted(samples)}")

    async def replace(assembly, family_uuid, project_ids, records, *, source):
        log(
            f"replace {assembly} {family_uuid} {project_ids} {source} "
            + "; ".join(
                f"{record.variant_id}:" + ",".join(f"{call.sample}={call.gt}" for call in record.calls)
                for record in records
            )
        )

    patch_dataset_modules(monkeypatch, "known_vcf_sample_ids", known)
    patch_dataset_modules(monkeypatch, "lock_family_variant_writes", lock)
    patch_dataset_modules(monkeypatch, "replace_family_structural_variants", replace)
    _install_provenance(monkeypatch, log)


async def _run(
    monkeypatch: pytest.MonkeyPatch, job_for: Any, *, fail: str | tuple[str, ...] = ()
) -> list[str]:
    log = _Log(fail=(fail,) if isinstance(fail, str) else fail)
    _install_package_stores(monkeypatch, log)
    job = job_for(_Session(log, {"sv_files": {"sniffles": "S1.vcf"}}))
    try:
        summary = await family_package_dataset_job.DATASET_IMPORTERS[job.summary.dataset_type](job)
        log.entries.append(f"{summary.status}: {summary.message} {json.dumps(summary.summary, sort_keys=True)}")
    except Exception as error:  # noqa: BLE001 - the path's outcome is part of its record
        log.entries.append(f"raised {type(error).__name__}")
    return log.entries


def _needlr_job(root: Path) -> Any:
    def job_for(session: _Session) -> Any:
        dataset = ManifestDataset(family_vcf=package_file(root, "family.needlr.vcf", _NEEDLR))
        job = dataset_job(session, root, "FAM", "sv_needlr", dataset)
        job.bundle.ped.members = _ped()
        return job

    return job_for


def _cnv_job(root: Path) -> Any:
    def job_for(session: _Session) -> Any:
        dataset = ManifestDataset(
            per_sample={
                "S1": {"vcf": package_file(root, "S1.hificnv.vcf", _HIFICNV.format(cn=3))},
                "S2": {"vcf": package_file(root, "S2.hificnv.vcf", _HIFICNV.format(cn=4))},
            }
        )
        return dataset_job(session, root, "FAM", "cnv", dataset)

    return job_for


_P_LOCK = "lock family-uuid ['structural_variants'] ['uuid-S1', 'uuid-S2']"


def _files(source: str, name_of: dict[str, str]) -> list[str]:
    return [
        statement
        for sample, name in name_of.items()
        for statement in (
            f"select_metadata uuid-{sample}",
            f'update_metadata uuid-{sample} {{"sv_files": {{"sniffles": "S1.vcf", "{source}": "{name}"}}}}',
        )
    ]


_N_REPLACE = "replace GRCh38 family-uuid ['project-uuid'] needlr 1-20000-20000-INS---:S1=0/1; 1-30000-30800-DEL---:S2=1/1"
_N_FILES = _files("needlr", {"S1": "family.needlr.vcf", "S2": "family.needlr.vcf"})
_ROW = "lock_family_row family-uuid"  # before the samples' rows (family_lock_order)
_N_PROVENANCE = 'provenance family-uuid assembly-uuid unspecified sv {"gencode": {"version": "v45"}}'
_NEEDLR_RUN = [_P_LOCK, _N_REPLACE, _ROW, *_N_FILES, "commit", _N_PROVENANCE]


async def test_a_needlr_family_vcf(monkeypatch, tmp_path) -> None:
    log = await _run(monkeypatch, _needlr_job(tmp_path))
    assert log == [
        *_NEEDLR_RUN,
        'imported: Imported Needlr family SV VCF into structural variant storage {"processed": 2, "source": "needlr"}',
    ]


@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        ("lock", _NEEDLR_RUN[:1]),
        ("replace", _NEEDLR_RUN[:2]),
        ("select_metadata#2", _NEEDLR_RUN[:6]),
        ("update_metadata", _NEEDLR_RUN[:5]),
        ("commit", _NEEDLR_RUN[:8]),
        ("provenance", _NEEDLR_RUN),
    ],
)
async def test_a_needlr_family_vcf_failing_at(monkeypatch, tmp_path, fail, expected) -> None:
    # The import's own clean-up (its snapshot, its flags) runs above the dataset.
    assert await _run(monkeypatch, _needlr_job(tmp_path), fail=fail) == [*expected, "raised _Injected"]


_C_KNOWN = [
    "known_samples family-uuid ['Sample0']",
    "known_samples family-uuid ['Sample0']",
]
_C_REPLACE = "replace GRCh38 family-uuid ['project-uuid'] hificnv 1-1000-9000-DUP----hificnv:S1=0/1,S2=0/1"
_C_FILES = [
    "select_metadata uuid-S1",
    'update_metadata uuid-S1 {"sv_files": {"sniffles": "S1.vcf", "hificnv": "S1.hificnv.vcf, S2.hificnv.vcf"}}',
    "select_metadata uuid-S2",
    'update_metadata uuid-S2 {"sv_files": {"sniffles": "S1.vcf", "hificnv": "S1.hificnv.vcf, S2.hificnv.vcf"}}',
]
_C_PROVENANCE = (
    'provenance family-uuid assembly-uuid unspecified cnv {"hificnv": {"detail": "cnv caller", '
    '"version": "v1.0.1-1ad3ef5"}}'
)
_CNV_RUN = [*_C_KNOWN, _P_LOCK, _C_REPLACE, _ROW, *_C_FILES, "commit", _C_PROVENANCE]


async def test_a_hificnv_dataset(monkeypatch, tmp_path) -> None:
    log = await _run(monkeypatch, _cnv_job(tmp_path))
    assert log == [
        *_CNV_RUN,
        'imported: Imported CNV calls into structural variant storage {"processed": 2, "samples": '
        '{"S1": {"calls": 1, "filename": "S1.hificnv.vcf"}, "S2": {"calls": 1, "filename": "S2.hificnv.vcf"}}, '
        '"source": "hificnv"}',
    ]


@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        ("known_samples#2", _CNV_RUN[:2]),
        ("replace", _CNV_RUN[:4]),
        ("update_metadata#2", _CNV_RUN[:9]),
        ("commit", _CNV_RUN[:10]),
        ("provenance", _CNV_RUN),
    ],
)
async def test_a_hificnv_dataset_failing_at(monkeypatch, tmp_path, fail, expected) -> None:
    assert await _run(monkeypatch, _cnv_job(tmp_path), fail=fail) == [*expected, "raised _Injected"]
