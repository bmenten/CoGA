"""The statements a small-variant upload issues, path by path, pinned in order.

``upload_family_small_variant_file`` is the writer of a family's small variants: ClickHouse
has no transactions, so what it undoes when it fails depends on how far it got (what it
marked, staged, replaced and wrote). Every call it makes into ClickHouse or Postgres is faked
here at the module's edge and recorded, with the arguments that steer it, and each path's
whole sequence is pinned: the success of a whole-family upload with and without stored rows,
of imputed genotypes with their haplotype blocks, of a package import's load and of a
per-sample upload; the refusals; and a failure at each statement, with the clean-up that
follows it, a failing clean-up included.
"""

from __future__ import annotations

from io import BytesIO
from types import SimpleNamespace
from typing import Any

from fastapi import UploadFile
import pytest

from backend.app.services import annotation_manifest_service, variant_upload_service
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.tests._family_import_fakes import admin_user, no_interrupted_overwrites

pytestmark = pytest.mark.asyncio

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


def _sample(sample_id: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=f"uuid-{sample_id}",
        sample_id=sample_id,
        family_uuid="family-uuid",
        family_id="F1",
        sex="female",
        project_ids=["project-1"],
        assembly_id="assembly-1",
        assembly_name="GRCh38",
    )


_SAMPLES = {"PROBAND": _sample("PROBAND"), "MOTHER": _sample("MOTHER")}
_VCF = (
    "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\tMOTHER\n"
    "1\t1000\t.\tA\tG\t50\tPASS\t.\tGT:DP\t0/1:30\t0/0:31\n"
    "1\t1010\t.\tC\tT\t50\tPASS\t.\tGT:DP\t0/1:30\t0/1:31\n"
    "1\t1020\t.\tG\tA\t50\tPASS\t.\tGT:DP\t1/1:30\t0/1:31\n"
)
_PHASED_VCF = (
    "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\tMOTHER\n"
    "1\t1000\t.\tA\tG\t50\tPASS\t.\tGT\t0|1\t1|0\n"
    "1\t1010\t.\tC\tT\t50\tPASS\t.\tGT\t0|1\t1|0\n"
)
_ONE_SAMPLE_VCF = (
    "##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n"
    "1\t1000\t.\tA\tG\t50\tPASS\t.\tGT:DP\t0/1:30\n"
    "1\t1010\t.\tC\tT\t50\tPASS\t.\tGT:DP\t0/1:30\n"
    "1\t1020\t.\tG\tA\t50\tPASS\t.\tGT:DP\t1/1:30\n"
)


class _Injected(RuntimeError):
    """The failure injected at one statement."""


class _Stores:
    """Every statement the upload issues, recorded in order. ``fail`` names the statements
    (each with ``#n`` its n-th call) that raise after they are recorded."""

    def __init__(self, *, stored: int, stored_samples: set[str], fail: tuple[str, ...]) -> None:
        self.log: list[str] = []
        self.stored = stored
        self.stored_samples = stored_samples
        self.fail = fail
        self.calls: dict[str, int] = {}

    def __call__(self, statement: str) -> None:
        self.log.append(statement)
        name = statement.split(" ", 1)[0]
        self.calls[name] = self.calls.get(name, 0) + 1
        if {name, f"{name}#{self.calls[name]}"} & set(self.fail):
            raise _Injected(statement)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        record = self

        async def lock(_session, family_uuid, kinds, *, samples):
            record(f"lock {family_uuid} {list(kinds)} {sorted(samples)}")

        async def stage(assembly, family_uuid, *, source):
            record(f"stage {assembly} {family_uuid} {source}")
            return set(record.stored_samples)

        async def count(assembly, family_uuid, *, project_ids, source):
            record(f"count {assembly} {family_uuid} {project_ids} {source}")
            return record.stored

        async def track_presence(_session, *, context, track_type, chromosomes):
            record(f"track_presence {context.family_uuid} {track_type} {len(chromosomes)}")
            return ["PROBAND"] if record.stored else []

        async def chromosome_sizes(_session, assembly_id):
            record(f"chromosome_sizes {assembly_id}")
            return {"1": 248_956_422}

        async def mark(*, family_uuid, items):
            record(f"mark {family_uuid} {items}")
            return SimpleNamespace(key="upload-mark")

        async def delete(assembly, family_uuid, *, source):
            record(f"delete {assembly} {family_uuid} {source}")

        async def delete_haplotypes(_session, *, assembly_name, family_uuid):
            record(f"delete_haplotypes {assembly_name} {family_uuid}")

        async def begin_write(assembly, family_uuid):
            record(f"begin_write {assembly} {family_uuid}")

        async def insert(assembly, family_uuid, project_ids, records, *, annotation_version, staged_from):
            record(
                f"insert {assembly} {family_uuid} {project_ids} {len(records)} "
                f"{annotation_version} staged_from={staged_from}"
            )

        async def rewrite(assembly, family_uuid, *, source, replaced):
            record(f"rewrite {assembly} {family_uuid} {source} {sorted(replaced)}")

        async def refresh(assembly, family_uuid):
            record(f"refresh {assembly} {family_uuid}")

        async def insert_haplotypes(_session, *, assembly_name, rows, sample_contexts, filename, metadata_json, basis):
            record(f"insert_haplotypes {assembly_name} rows={len(rows)} {filename}")

        async def phase_corrections(_session, *, family_uuid, corrections):
            record(f"phase_corrections {family_uuid} {len(corrections)}")

        async def record_upload(_session, *, family_uuid, dataset, scope, overwrite, mark):
            record(f"record_upload {family_uuid} {dataset} {scope} overwrite={overwrite} {mark.key}")

        async def provenance(_session, *, family_uuid, assembly_id, modules, analysis, modality):
            record(f"provenance {family_uuid} {assembly_id} {analysis} {modality}")

        async def drop_staged(assembly, family_uuid):
            record(f"drop_staged {assembly} {family_uuid}")

        async def upload_failure(_session, *, family_uuid, dataset, scope, mark):
            record(f"upload_failure {family_uuid} {dataset} {scope} {mark.key}")

        async def end_mark(_session, *, family_uuid, mark):
            record(f"end_mark {family_uuid} {mark.key}")

        class Concordance:
            def __init__(self, assembly: str) -> None:
                self.assembly = assembly

            def observe(self, _records) -> None:
                pass

            async def report(self, _session, *, modules, family_uuid, source, samples):
                record(f"concordance {family_uuid} {source} {samples}")
                return {}

        for name, value in {
            "lock_family_variant_writes": lock,
            "stage_family_small_variant_entries": stage,
            "count_family_small_variants": count,
            "get_track_presence_by_sample": track_presence,
            "_fetch_chromosome_sizes": chromosome_sizes,
            "mark_family_upload": mark,
            "delete_family_small_variants": delete,
            "_delete_family_haplotype_blocks": delete_haplotypes,
            "begin_family_small_variant_write": begin_write,
            "insert_small_variant_records": insert,
            "rewrite_staged_family_small_variants": rewrite,
            "refresh_family_small_variant_summaries": refresh,
            "_insert_haplotype_rows": insert_haplotypes,
            "record_haplotype_phase_corrections": phase_corrections,
            "record_interrupted_overwrites": no_interrupted_overwrites,
            "record_family_upload": record_upload,
            "drop_staged_family_small_variant_entries": drop_staged,
            "record_family_upload_failure": upload_failure,
            "end_family_write_mark": end_mark,
            "ClinvarConcordance": Concordance,
            "SMALL_VARIANT_UPLOAD_BATCH_SIZE": 2,
        }.items():
            monkeypatch.setattr(variant_upload_service, name, value)
        monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", provenance)


class _Session:
    def __init__(self, stores: _Stores) -> None:
        self.stores = stores

    async def commit(self) -> None:
        self.stores("commit")


async def _upload(
    monkeypatch: pytest.MonkeyPatch,
    *,
    body: str = _VCF,
    format_hint: str = "clair3",
    stored: int = 0,
    stored_samples: frozenset[str] = frozenset(),
    fail: str | tuple[str, ...] | None = None,
    **options: Any,
) -> list[str]:
    failing = (fail,) if isinstance(fail, str) else fail or ()
    stores = _Stores(stored=stored, stored_samples=set(stored_samples), fail=failing)
    stores.install(monkeypatch)
    upload = UploadFile(filename="calls.vcf", file=BytesIO(body.encode()))
    options.setdefault("overwrite", True)
    options.setdefault("uploaded_by", admin_user())
    try:
        await variant_upload_service.upload_family_small_variant_file(
            _Session(stores),  # type: ignore[arg-type]
            context=_FAMILY,
            sample_contexts=_SAMPLES,
            file=upload,
            format_hint=format_hint,
            **options,
        )
    except Exception as error:  # noqa: BLE001 - the path's outcome is part of its record
        stores.log.append(f"raised {type(error).__name__}")
    return stores.log


_LOCK = "lock family-uuid ['small_variants'] ['uuid-MOTHER', 'uuid-PROBAND']"
_COUNT = "count GRCh38 family-uuid ['project-1'] clair3"
_MARK = "mark family-uuid [('snv', {'source': 'clair3', 'samples': None})]"
_DELETE = "delete GRCh38 family-uuid clair3"
_BEGIN = "begin_write GRCh38 family-uuid"
_INSERT_2 = "insert GRCh38 family-uuid ['project-1'] 2 vcf_info staged_from=None"
_INSERT_1 = "insert GRCh38 family-uuid ['project-1'] 1 vcf_info staged_from=None"
_REFRESH = "refresh GRCh38 family-uuid"
_HAPLOTYPES_NONE = "insert_haplotypes GRCh38 rows=0 calls.vcf"
_RECORD = (
    "record_upload family-uuid snv {'source': 'clair3', 'samples': None} overwrite=True upload-mark"
)
_PROVENANCE = "provenance family-uuid assembly-1 unspecified snv"
_CONCORDANCE = "concordance family-uuid clair3 ['PROBAND', 'MOTHER']"
_FAILURE = "upload_failure family-uuid snv {'source': 'clair3', 'samples': None} upload-mark"
_END = "end_mark family-uuid upload-mark"
_WRITE = [_BEGIN, _INSERT_2, _INSERT_1, _REFRESH, _HAPLOTYPES_NONE, _RECORD, _PROVENANCE, "commit", _CONCORDANCE]


# A whole-family upload over the family's stored rows: checked, marked, replaced, written.
_REPLACING = [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE]
# With nothing stored: marked, written.
_FRESH = [_LOCK, _COUNT, _MARK, *_WRITE]


async def test_a_whole_family_upload_over_stored_rows(monkeypatch) -> None:
    assert await _upload(monkeypatch, stored=4) == _REPLACING


async def test_a_whole_family_upload_with_nothing_stored(monkeypatch) -> None:
    assert await _upload(monkeypatch) == _FRESH


async def test_a_whole_family_upload_refused_by_the_conflict(monkeypatch) -> None:
    assert await _upload(monkeypatch, stored=4, overwrite=False) == [_LOCK, _COUNT, "raised HTTPException"]


async def test_a_whole_family_upload_whose_file_the_check_refuses(monkeypatch) -> None:
    body = _VCF + "1\t1030\t.\tA\tG\t50\tPASS\t.\tGT:DP\tHET:30\t0/0:31\n"
    assert await _upload(monkeypatch, body=body, stored=4) == [_LOCK, _COUNT, "raised HTTPException"]


# What a failure at each statement of an upload over stored rows leaves: before the delete,
# the mark ends; in the delete, the family is flagged; once writing, its source is deleted,
# then flagged.
_CLEAN = [_DELETE, _FAILURE]


@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        ("lock", [_LOCK]),
        ("count", [_LOCK, _COUNT]),
        ("mark", [_LOCK, _COUNT, _MARK]),
        ("delete", [_LOCK, _COUNT, _MARK, _DELETE, _FAILURE]),
        ("begin_write", [_LOCK, _COUNT, _MARK, _DELETE, _BEGIN, *_CLEAN]),
        ("insert", [_LOCK, _COUNT, _MARK, _DELETE, _BEGIN, _INSERT_2, *_CLEAN]),
        ("insert#2", [_LOCK, _COUNT, _MARK, _DELETE, _BEGIN, _INSERT_2, _INSERT_1, *_CLEAN]),
        ("refresh", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:4], *_CLEAN]),
        ("insert_haplotypes", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:5], *_CLEAN]),
        ("record_upload", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:6], *_CLEAN]),
        ("provenance", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:7], *_CLEAN]),
        ("commit", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:8], *_CLEAN]),
        # Post-commit failure (concordance) must never delete already-committed rows.
        ("concordance", [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE]),
    ],
)
async def test_a_whole_family_upload_over_stored_rows_failing_at(monkeypatch, fail, expected) -> None:
    assert await _upload(monkeypatch, stored=4, fail=fail) == [*expected, "raised _Injected"]


@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        ("mark", [_LOCK, _COUNT, _MARK]),
        # Nothing was replaced: once what it wrote is deleted the mark ends.
        ("begin_write", [_LOCK, _COUNT, _MARK, _BEGIN, _DELETE, _END]),
        ("insert#2", [_LOCK, _COUNT, _MARK, _BEGIN, _INSERT_2, _INSERT_1, _DELETE, _END]),
        ("commit", [_LOCK, _COUNT, _MARK, *_WRITE[:8], _DELETE, _END]),
    ],
)
async def test_a_whole_family_upload_with_nothing_stored_failing_at(monkeypatch, fail, expected) -> None:
    assert await _upload(monkeypatch, fail=fail) == [*expected, "raised _Injected"]


# A clean-up that fails itself: the upload's own error is raised.
@pytest.mark.parametrize(
    ("fail", "options", "expected"),
    [
        # Nothing was replaced, and what it wrote may stay: the mark stays.
        (("insert#2", "delete#1"), {}, [_LOCK, _COUNT, _MARK, _BEGIN, _INSERT_2, _INSERT_1, _DELETE]),
        # Its stored rows were replaced: the family is flagged all the same.
        (("refresh", "delete#2"), {"stored": 4}, [_LOCK, _COUNT, _MARK, _DELETE, *_WRITE[:4], _DELETE, _FAILURE]),
        # A per-sample upload's staged rows cannot be dropped: the mark stays, as after any
        # failure while it writes.
        (
            ("insert", "drop_staged"),
            {"body": _ONE_SAMPLE_VCF, "format_hint": "nipt", "overwrite_scope": "samples"},
            [
                _LOCK,
                "stage GRCh38 family-uuid nipt",
                "mark family-uuid [('snv', {'source': 'nipt', 'samples': None})]",
                "insert GRCh38 family-uuid ['project-1'] 2 vcf_info staged_from=0",
                "drop_staged GRCh38 family-uuid",
            ],
        ),
    ],
)
async def test_an_upload_whose_clean_up_fails(monkeypatch, fail, options, expected) -> None:
    assert await _upload(monkeypatch, fail=fail, **options) == [*expected, "raised _Injected"]


# A package import's load: no mark, no check before it replaces, its own clean-up.
@pytest.mark.parametrize(
    ("stored", "fail", "expected"),
    [
        (4, None, [_LOCK, _COUNT, _DELETE, *_WRITE[:5], _PROVENANCE, "commit", _CONCORDANCE]),
        (0, None, [_LOCK, _COUNT, *_WRITE[:5], _PROVENANCE, "commit", _CONCORDANCE]),
        (4, "delete", [_LOCK, _COUNT, _DELETE]),
        (4, "insert", [_LOCK, _COUNT, _DELETE, _BEGIN, _INSERT_2, _DELETE]),
        (0, "insert", [_LOCK, _COUNT, _BEGIN, _INSERT_2, _DELETE]),
    ],
)
async def test_a_package_import_load(monkeypatch, stored, fail, expected) -> None:
    log = await _upload(monkeypatch, stored=stored, fail=fail, uploaded_by=None, check_before_replacing=False)
    assert log == [*expected, *(["raised _Injected"] if fail else [])]


async def test_a_package_import_load_tells_its_write_state_when_it_begins(monkeypatch) -> None:
    # The delete fails: the load had begun writing.
    state = variant_upload_service.SmallVariantWriteState()
    await _upload(monkeypatch, stored=4, fail="delete", uploaded_by=None, write_state=state)
    assert state.began
    # The lock fails: it had not.
    state = variant_upload_service.SmallVariantWriteState()
    await _upload(monkeypatch, stored=4, fail="lock", uploaded_by=None, write_state=state)
    assert not state.began
    # With nothing stored it begins at its first insert.
    state = variant_upload_service.SmallVariantWriteState()
    await _upload(monkeypatch, fail="begin_write", uploaded_by=None, write_state=state)
    assert state.began


# Imputed genotypes: the family's haplotype blocks are replaced with them.
_G_COUNT = "count GRCh38 family-uuid ['project-1'] glimpse2"
_G_TRACKS = "track_presence family-uuid haplotype 25"
_G_MARK = "mark family-uuid [('haplotypes', {'source': None, 'samples': None})]"
_G_SIZES = "chromosome_sizes assembly-1"
_G_DELETE = "delete GRCh38 family-uuid glimpse2"
_G_DELETE_BLOCKS = "delete_haplotypes GRCh38 family-uuid"
_G_INSERT = "insert GRCh38 family-uuid ['project-1'] 2 vcf_info staged_from=None"
_G_FAILURE = "upload_failure family-uuid haplotypes {'source': None, 'samples': None} upload-mark"


async def test_imputed_genotypes_over_stored_ones(monkeypatch) -> None:
    log = await _upload(monkeypatch, body=_PHASED_VCF, format_hint="glimpse2", stored=4)
    assert log[:9] == [
        _LOCK, _G_COUNT, _G_TRACKS, _G_SIZES, _G_MARK, _G_DELETE, _G_DELETE_BLOCKS, _BEGIN, _G_INSERT,
    ]
    assert log[9] == _REFRESH
    assert log[10].startswith("insert_haplotypes GRCh38 rows=")
    assert log[11:] == [
        "phase_corrections family-uuid 0",
        "record_upload family-uuid haplotypes {'source': None, 'samples': None} overwrite=True upload-mark",
        _PROVENANCE,
        "commit",
        "concordance family-uuid glimpse2 ['PROBAND', 'MOTHER']",
    ]


async def test_imputed_genotypes_failing_once_written(monkeypatch) -> None:
    log = await _upload(monkeypatch, body=_PHASED_VCF, format_hint="glimpse2", stored=4, fail="refresh")
    assert log == [
        _LOCK, _G_COUNT, _G_TRACKS, _G_SIZES, _G_MARK, _G_DELETE, _G_DELETE_BLOCKS, _BEGIN, _G_INSERT, _REFRESH,
        _G_DELETE, _G_DELETE_BLOCKS, _G_FAILURE, "raised _Injected",
    ]


async def test_imputed_genotypes_failing_in_the_delete_of_the_blocks(monkeypatch) -> None:
    log = await _upload(monkeypatch, body=_PHASED_VCF, format_hint="glimpse2", stored=4, fail="delete_haplotypes")
    assert log == [
        _LOCK, _G_COUNT, _G_TRACKS, _G_SIZES, _G_MARK, _G_DELETE, _G_DELETE_BLOCKS, _G_FAILURE, "raised _Injected",
    ]


# A per-sample upload: the callset's rows staged, the file's staged beside them, one rewrite.
_S_STAGE = "stage GRCh38 family-uuid nipt"
_S_MARK = "mark family-uuid [('snv', {'source': 'nipt', 'samples': None})]"
_S_INSERT_2 = "insert GRCh38 family-uuid ['project-1'] 2 vcf_info staged_from=0"
_S_INSERT_1 = "insert GRCh38 family-uuid ['project-1'] 1 vcf_info staged_from=2"
_S_REWRITE = "rewrite GRCh38 family-uuid nipt ['PROBAND']"
_S_RECORD = (
    "record_upload family-uuid snv {'source': 'nipt', 'samples': ['PROBAND']} overwrite=True upload-mark"
)
_S_DROP = "drop_staged GRCh38 family-uuid"
_S_END_MARK = "end_mark family-uuid upload-mark"
_S_WRITE = [
    _S_INSERT_2, _S_INSERT_1, _S_REWRITE, _HAPLOTYPES_NONE, _S_RECORD, _PROVENANCE, "commit",
    "concordance family-uuid nipt ['PROBAND']",
]


def _per_sample(**options: Any) -> dict[str, Any]:
    return {"body": _ONE_SAMPLE_VCF, "format_hint": "nipt", "overwrite_scope": "samples", **options}


@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        (None, [_LOCK, _S_STAGE, _S_MARK, *_S_WRITE]),
        ("lock", [_LOCK]),
        # Staging is undone from its first statement on.
        ("stage", [_LOCK, _S_STAGE, _S_DROP]),
        ("mark", [_LOCK, _S_STAGE, _S_MARK, _S_DROP]),
        # Writing its staged rows: live rows were untouched, so staged rows and the mark go.
        ("insert", [_LOCK, _S_STAGE, _S_MARK, _S_INSERT_2, _S_DROP, _S_END_MARK]),
        ("insert#2", [_LOCK, _S_STAGE, _S_MARK, _S_INSERT_2, _S_INSERT_1, _S_DROP, _S_END_MARK]),
        # The rewrite owns the staged rows: nothing more is undone, and the mark stays.
        ("rewrite", [_LOCK, _S_STAGE, _S_MARK, _S_INSERT_2, _S_INSERT_1, _S_REWRITE]),
        ("record_upload", [_LOCK, _S_STAGE, _S_MARK, *_S_WRITE[:5]]),
        ("commit", [_LOCK, _S_STAGE, _S_MARK, *_S_WRITE[:7]]),
        # Post-commit failure (concordance) must never undo committed rows.
        ("concordance", [_LOCK, _S_STAGE, _S_MARK, *_S_WRITE]),
    ],
)
async def test_a_per_sample_upload(monkeypatch, fail, expected) -> None:
    log = await _upload(monkeypatch, **_per_sample(fail=fail))
    assert log == [*expected, *(["raised _Injected"] if fail else [])]


async def test_a_per_sample_upload_refused_by_the_conflict(monkeypatch) -> None:
    # The conflict is read from the #CHROM line, as its write reads the file: what it staged
    # goes. (Only a package import, which writes no mark, uploads per sample.)
    stored = frozenset({"PROBAND"})
    log = await _upload(monkeypatch, **_per_sample(stored_samples=stored, overwrite=False, uploaded_by=None))
    assert log == [_LOCK, _S_STAGE, _S_DROP, "raised HTTPException"]
    log = await _upload(monkeypatch, **_per_sample(stored_samples=stored, overwrite=False))
    assert log == [_LOCK, _S_STAGE, _S_MARK, _S_DROP, _S_END_MARK, "raised HTTPException"]


async def test_a_per_sample_upload_without_a_mark(monkeypatch) -> None:
    log = await _upload(monkeypatch, **_per_sample(fail="insert", uploaded_by=None))
    assert log == [_LOCK, _S_STAGE, _S_INSERT_2, _S_DROP, "raised _Injected"]


async def test_an_upload_step_out_of_its_order_is_refused() -> None:
    upload = variant_upload_service._UploadWrite(
        assembly_name="GRCh38", family_uuid="family-uuid", source="clair3", write_state=None
    )
    upload.step("replace")
    with pytest.raises(RuntimeError, match="cannot stage in its replacing phase"):
        upload.step("stage")
    upload.step("write")
    assert upload.phase is variant_upload_service._UploadPhase.WRITING_OVER_REPLACED
    with pytest.raises(RuntimeError):
        upload.step("rewrite")
