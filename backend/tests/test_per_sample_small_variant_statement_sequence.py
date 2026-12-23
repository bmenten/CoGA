"""The statements a package import's per-sample small-variant load issues, path by path,
pinned in order.

``upload_family_per_sample_small_variant_files`` is the package path's own writer of a
family's small variants: the long-read pipeline's one VCF per sample, read side by side as
one callset. ClickHouse has no transactions, so what it undoes when it fails depends on how
far it got. Every call it makes into ClickHouse or Postgres is faked here at the module's
edge and recorded, with the arguments that steer it, and with the records each insert
carries and the versions the manifest is given: the success with and without a stored
callset, the refusals before and after the lock, and a failure at each statement with the
clean-up that follows it, a failing clean-up included. The upload path's writer is pinned
the same way in ``test_small_variant_upload_statement_sequence``. All samples and values
here are synthetic.
"""

from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile
import pytest

from backend.app.services import annotation_manifest_service, per_sample_small_variants, variant_upload_service
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.per_sample_small_variants import PerSampleVcf

pytestmark = pytest.mark.asyncio

_FAMILY = FamilyMetadataContext(
    family_uuid="family-uuid",
    family_id="F1",
    project_ids=["project-1"],
    sample_rows=[
        {"sample_uuid": "uuid-MOTHER", "sample_id": "MOTHER", "sex": "female", "role": "mother"},
        {"sample_uuid": "uuid-FATHER1", "sample_id": "FATHER1", "sex": "male", "role": "father"},
    ],
    sample_uuid_to_name={"uuid-MOTHER": "MOTHER", "uuid-FATHER1": "FATHER1"},
    sample_name_to_uuid={"MOTHER": "uuid-MOTHER", "FATHER1": "uuid-FATHER1"},
    affected_sample_names=[],
    assembly_id="assembly-1",
    assembly_name="GRCh38",
)


def _sample(sample_id: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=f"uuid-{sample_id}",
        sample_id=sample_id,
        family_uuid="family-uuid",
        family_id="F1",
        sex="und",
        project_ids=["project-1"],
        assembly_id="assembly-1",
        assembly_name="GRCh38",
    )


_SAMPLES = {"MOTHER": _sample("MOTHER"), "FATHER1": _sample("FATHER1")}

# A header with what the manifest reads (the caller, the VEP run and its databases, a ClinVar
# annotation) and what it skips (the FILTER, FORMAT and contig lines).
_HEADER = (
    "##fileformat=VCFv4.2\n"
    "##source=DeepVariant 1.6.1\n"
    "##VEP=\"v110\" cache=\"homo_sapiens/110_GRCh38\" gnomADg=\"v4.1\"\n"
    '##FILTER=<ID=RefCall,Description="Reference call">\n'
    '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
    "##contig=<ID=chr1,length=248956422>\n##contig=<ID=chr2,length=242193529>\n"
    '##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl VEP. '
    'Format: Allele|Consequence|IMPACT|SYMBOL|Gene|MAX_AF">\n'
    '##INFO=<ID=CLNSIG,Number=.,Type=String,Description="CLNSIG field from '
    '/data/clinvar_20251201.vcf.gz">\n'
)


def _record(pos: int, ref: str, alt: str, filt: str, sample: str, *, info: str = "", chrom: str = "chr1") -> str:
    annotation = f"CSQ={alt}|missense_variant|MODERATE|GENE1|ENSG1|0.0001;CLNSIG=Benign"
    return (
        f"{chrom}\t{pos}\t.\t{ref}\t{alt}\t30\t{filt}\t{annotation}{info}\t"
        f"GT:GQ:DP:AD:VAF:PS\t{sample}"
    )


def _vcf(column: str, records: list[str]) -> str:
    return (
        _HEADER
        + f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{column}\n"
        + "".join(f"{record}\n" for record in records)
    )


# The mother's variant at 100 the father has too; her RefCall at 120 the father has no record
# of (left out); her variant at 130 the father's RefCall stands beside (kept as his call); the
# father's own variant on chr2.
_MOTHER = _vcf(
    "MOTHER_run",
    [
        _record(100, "A", "G", "PASS", "0/1:30:20:10,10:0.5:100", info=";STR;RU=CA"),
        _record(120, "T", "C", "RefCall", "0/0:20:18:18,0:0:."),
        _record(130, "G", "T", "PASS", "1/1:40:22:0,22:1:."),
    ],
)
_FATHER = _vcf(
    "FATHER1",
    [
        _record(100, "A", "G", "PASS", "0/1:35:25:12,13:0.52:100"),
        _record(130, "G", "T", "RefCall", "0/0:15:19:19,0:0:."),
        _record(5000, "C", "A", "PASS", "0/1:33:24:12,12:0.5:.", chrom="chr2"),
    ],
)


class _Injected(RuntimeError):
    """The failure injected at one statement."""


def _calls(record: Any) -> str:
    return ",".join(
        f"{call.sample}:{call.gt}:{call.gq}:{call.dp}:{call.af}:{call.ad}:{call.ps}:"
        f"{call.filters}:{json.dumps(call.metrics, sort_keys=True)}"
        for call in record.calls
    )


class _Stores:
    """Every statement the load issues, recorded in order. ``fail`` names the statements
    (each with ``#n`` its n-th call) that raise after they are recorded."""

    def __init__(self, *, stored: int, stored_samples: set[str], fail: tuple[str, ...]) -> None:
        self.log: list[str] = []
        self.stored = stored
        self.stored_samples = stored_samples
        self.fail = fail
        self.calls: dict[str, int] = {}
        # The records inserted, as they were built.
        self.records: list[Any] = []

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

        async def count(assembly, family_uuid, *, project_ids, source):
            record(f"count {assembly} {family_uuid} {project_ids} {source}")
            return record.stored

        async def call_samples(assembly, family_uuid, *, source):
            record(f"call_samples {assembly} {family_uuid} {source}")
            return set(record.stored_samples)

        async def delete(assembly, family_uuid, *, source):
            record(f"delete {assembly} {family_uuid} {source}")

        async def begin_write(assembly, family_uuid):
            record(f"begin_write {assembly} {family_uuid}")

        async def insert(assembly, family_uuid, project_ids, records, *, annotation_version):
            record(f"insert {assembly} {family_uuid} {project_ids} {len(records)} {annotation_version}")
            record.records.extend(records)
            for variant in records:
                record.log.append(
                    f"  row {variant.variant_id} {variant.source} filters={variant.filters} "
                    f"qual={variant.qual} rsid={variant.rsid} calls={_calls(variant)}"
                )

        async def refresh(assembly, family_uuid):
            record(f"refresh {assembly} {family_uuid}")

        async def provenance(_session, *, family_uuid, assembly_id, modules, analysis, modality):
            record(f"provenance {family_uuid} {assembly_id} {analysis} {modality}")
            record.log.append(f"  modules {json.dumps(modules, sort_keys=True)}")

        class Concordance:
            def __init__(self, assembly: str) -> None:
                record.log.append(f"  concordance_for {assembly}")

            def observe(self, records) -> None:
                record.log.append(f"  observe {len(records)}")

            async def report(self, _session, *, modules, family_uuid, source, samples):
                record(f"concordance {family_uuid} {source} {samples}")
                return {}

        for name, value in {
            "lock_family_variant_writes": lock,
            "count_family_small_variants": count,
            "family_small_variant_call_samples": call_samples,
            "delete_family_small_variants": delete,
            "begin_family_small_variant_write": begin_write,
            "insert_small_variant_records": insert,
            "refresh_family_small_variant_summaries": refresh,
            "ClinvarConcordance": Concordance,
            "SMALL_VARIANT_UPLOAD_BATCH_SIZE": 2,
        }.items():
            monkeypatch.setattr(per_sample_small_variants, name, value)
        monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", provenance)


class _Session:
    def __init__(self, stores: _Stores) -> None:
        self.stores = stores

    async def commit(self) -> None:
        self.stores("commit")


def _files(tmp_path: Path, mother: str = _MOTHER, father: str = _FATHER) -> list[PerSampleVcf]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    files = []
    for sample_id, text_value in (("MOTHER", mother), ("FATHER1", father)):
        path = tmp_path / f"{sample_id}.vcf"
        path.write_text(text_value, encoding="utf-8")
        files.append(PerSampleVcf(sample_id=sample_id, path=path))
    return files


# Each load's stores, for a test that reads what it built.
_LOADS: list[_Stores] = []


async def _load(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    files: list[PerSampleVcf] | None = None,
    stored: int = 0,
    stored_samples: frozenset[str] = frozenset(),
    fail: str | tuple[str, ...] | None = None,
    **options: Any,
) -> list[str]:
    failing = (fail,) if isinstance(fail, str) else fail or ()
    stores = _Stores(stored=stored, stored_samples=set(stored_samples), fail=failing)
    stores.install(monkeypatch)
    _LOADS.append(stores)
    options.setdefault("overwrite", True)
    options.setdefault("exclude_filters", [" RefCall ", "NoCall", ""])
    try:
        result = await per_sample_small_variants.upload_family_per_sample_small_variant_files(
            _Session(stores),  # type: ignore[arg-type]
            context=_FAMILY,
            sample_contexts=_SAMPLES,
            files=files if files is not None else _files(tmp_path),
            source="deepvariant",
            analysis="long_read_wgs",
            **options,
        )
        stores.log.append(f"result {json.dumps(result, sort_keys=True)}")
    except HTTPException as error:
        stores.log.append(f"raised HTTPException {error.status_code} {error.detail}")
    except Exception as error:  # noqa: BLE001 - the path's outcome is part of its record
        stores.log.append(f"raised {type(error).__name__}")
    return stores.log


_LOCK = "lock family-uuid ['small_variants'] ['uuid-FATHER1', 'uuid-MOTHER']"
_COUNT = "count GRCh38 family-uuid ['project-1'] deepvariant"
_CALL_SAMPLES = "call_samples GRCh38 family-uuid deepvariant"
_DELETE = "delete GRCh38 family-uuid deepvariant"
_BEGIN = "begin_write GRCh38 family-uuid"
_CONCORDANCE_FOR = "  concordance_for GRCh38"
_INSERT_2 = "insert GRCh38 family-uuid ['project-1'] 2 vcf_info"
_INSERT_1 = "insert GRCh38 family-uuid ['project-1'] 1 vcf_info"
_ROW_100 = (
    "  row 1-100-A-G deepvariant filters=['PASS'] qual=30.0 rsid=None calls="
    "FATHER1:0/1:35.0:25:[0.52]:[12, 13]:100:['PASS']:{\"QUAL\": 30.0},"
    "MOTHER:0/1:30.0:20:[0.5]:[10, 10]:100:['PASS']:{\"QUAL\": 30.0, \"RU_LEN\": 2.0, \"STR\": 1.0}"
)
_ROW_130 = (
    "  row 1-130-G-T deepvariant filters=['PASS', 'RefCall'] qual=30.0 rsid=None calls="
    "FATHER1:0/0:15.0:19:[0.0]:[19, 0]:None:['RefCall']:{\"QUAL\": 30.0},"
    "MOTHER:1/1:40.0:22:[1.0]:[0, 22]:None:['PASS']:{\"QUAL\": 30.0}"
)
_ROW_5000 = (
    "  row 2-5000-C-A deepvariant filters=['PASS'] qual=30.0 rsid=None calls="
    "FATHER1:0/1:33.0:24:[0.5]:[12, 12]:None:['PASS']:{\"QUAL\": 30.0}"
)
_REFRESH = "refresh GRCh38 family-uuid"
_PROVENANCE = "provenance family-uuid assembly-1 long_read_wgs snv"
_CONCORDANCE = "concordance family-uuid deepvariant ['MOTHER', 'FATHER1']"
_WRITE = [
    _BEGIN,
    _CONCORDANCE_FOR,
    "  observe 2",
    _INSERT_2,
    _ROW_100,
    _ROW_130,
    "  observe 1",
    _INSERT_1,
    _ROW_5000,
    _REFRESH,
    _PROVENANCE,
]
_AFTER_COMMIT = ["commit", _CONCORDANCE]


def _modules(log: list[str]) -> dict[str, Any]:
    [line] = [entry for entry in log if entry.startswith("  modules ")]
    return json.loads(line.removeprefix("  modules "))


def _result(log: list[str]) -> dict[str, Any]:
    assert log[-1].startswith("result "), log[-1]
    return json.loads(log[-1].removeprefix("result "))


async def test_a_load_with_nothing_stored(monkeypatch, tmp_path) -> None:
    log = await _load(monkeypatch, tmp_path)
    assert [entry for entry in log if not entry.startswith(("  modules", "result"))] == [
        _LOCK, _COUNT, *_WRITE, *_AFTER_COMMIT,
    ]
    result = _result(log)
    assert result == {
        "annotation_provenance": _modules(log),
        "annotation_version": "vcf_info",
        "calls_per_sample": {"FATHER1": 3, "MOTHER": 2},
        "clinvar_concordance": {},
        "excluded_calls_kept": 1,
        "excluded_filters": ["NoCall", "RefCall"],
        "insert_batch_size": 2,
        "inserted": 3,
        "processed": 6,
        "skipped_filtered": 1,
        "skipped_malformed": 0,
        "source_format": "deepvariant",
    }


async def test_the_manifest_is_given_the_versions_every_header_names(monkeypatch, tmp_path) -> None:
    log = await _load(monkeypatch, tmp_path)
    assert _modules(log) == {
        "clinvar": {"detail": "ClinVar file clinvar_20251201.vcf.gz", "version": "20251201"},
        "deepvariant": {"detail": "snv caller", "version": "1.6.1"},
        "gnomad": {"version": "v4.1"},
        "vep": {"detail": "homo_sapiens/110_GRCh38", "version": "110"},
    }


async def test_a_load_over_a_stored_callset_of_the_same_samples(monkeypatch, tmp_path) -> None:
    log = await _load(monkeypatch, tmp_path, stored=5, stored_samples=frozenset({"MOTHER", "FATHER1"}))
    assert [entry for entry in log if not entry.startswith(("  modules", "result"))] == [
        _LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE, *_AFTER_COMMIT,
    ]


async def test_a_load_refused_by_the_conflict(monkeypatch, tmp_path) -> None:
    assert await _load(monkeypatch, tmp_path, stored=5, overwrite=False) == [
        _LOCK, _COUNT, "raised HTTPException 409 Small variants already exist for this family",
    ]


async def test_a_load_that_would_leave_a_stored_sample_without_its_calls(monkeypatch, tmp_path) -> None:
    log = await _load(monkeypatch, tmp_path, stored=5, stored_samples=frozenset({"MOTHER", "FATHER1", "EMB1"}))
    assert log == [
        _LOCK,
        _COUNT,
        _CALL_SAMPLES,
        "raised HTTPException 409 The family's callset also holds the calls of EMB1: import every "
        "sample's SNV file together to replace it",
    ]


async def test_refusals_before_the_lock(monkeypatch, tmp_path) -> None:
    # A file whose sample is not the family's, two files of one sample, a file with no record:
    # refused with nothing read from or written to the stores.
    stranger = [PerSampleVcf(sample_id="EMB1", path=tmp_path / "EMB1.vcf")]
    assert await _load(monkeypatch, tmp_path, files=stranger) == [
        "raised HTTPException 400 Sample 'EMB1' not found in family",
    ]
    twice = _files(tmp_path)
    assert await _load(monkeypatch, tmp_path, files=[twice[0], twice[0]]) == [
        "raised HTTPException 400 Two per-sample SNV files name one sample",
    ]
    empty = _files(tmp_path / "empty", father=_vcf("FATHER1", []))
    assert await _load(monkeypatch, tmp_path, files=empty) == [
        "raised HTTPException 400 The SNV file of FATHER1 (FATHER1.vcf) holds no record",
    ]


async def test_a_load_whose_records_are_all_excluded(monkeypatch, tmp_path) -> None:
    # Read through, nothing to store: refused once written, its callset deleted again.
    files = _files(
        tmp_path,
        mother=_vcf("MOTHER", [_record(120, "T", "C", "RefCall", "0/0:20:18:18,0:0:.")]),
        father=_vcf("FATHER1", [_record(130, "G", "T", "NoCall", "./.:0:0:0,0:0:.")]),
    )
    assert await _load(monkeypatch, tmp_path, files=files) == [
        _LOCK,
        _COUNT,
        _BEGIN,
        _CONCORDANCE_FOR,
        _DELETE,
        "raised HTTPException 400 No small-variant records remained after excluding FILTER "
        "['NoCall', 'RefCall'] (2 record(s) dropped)",
    ]
    assert await _load(monkeypatch, tmp_path, files=files, exclude_filters=None, fail="insert") == [
        _LOCK, _COUNT, _BEGIN, _CONCORDANCE_FOR, "  observe 2",
        "insert GRCh38 family-uuid ['project-1'] 2 vcf_info", _DELETE, "raised _Injected",
    ]


async def test_a_genotype_word_in_a_later_record_is_refused_once_written(monkeypatch, tmp_path) -> None:
    files = _files(
        tmp_path,
        father=_vcf("FATHER1", [
            _record(100, "A", "G", "PASS", "0/1:35:25:12,13:0.52:100"),
            _record(140, "A", "C", "PASS", "HET:35:25:12,13:0.52:."),
        ]),
    )
    assert await _load(monkeypatch, tmp_path, files=files) == [
        _LOCK, _COUNT, _BEGIN, _CONCORDANCE_FOR, _DELETE,
        "raised HTTPException 400 The SNV file of FATHER1 (FATHER1.vcf), line 12: the genotype (GT) is "
        "'HET', which is not VCF's allele notation (such as 0/1, 1|0 or ./.)",
    ]


# What a failure at each statement of a load over a stored callset leaves: before the delete,
# nothing to undo; from the delete through commit, the callset is deleted again; after commit,
# the committed callset is kept.
@pytest.mark.parametrize(
    ("fail", "expected"),
    [
        ("lock", [_LOCK]),
        ("count", [_LOCK, _COUNT]),
        ("call_samples", [_LOCK, _COUNT, _CALL_SAMPLES]),
        ("delete", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE]),
        ("begin_write", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, _BEGIN, _DELETE]),
        ("insert", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE[:4], _DELETE]),
        ("insert#2", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE[:8], _DELETE]),
        ("refresh", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE[:10], _DELETE]),
        ("provenance", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE, _DELETE]),
        ("commit", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE, "commit", _DELETE]),
        ("concordance", [_LOCK, _COUNT, _CALL_SAMPLES, _DELETE, *_WRITE, *_AFTER_COMMIT]),
    ],
)
async def test_a_load_over_a_stored_callset_failing_at(monkeypatch, tmp_path, fail, expected) -> None:
    log = await _load(monkeypatch, tmp_path, stored=5, stored_samples=frozenset({"MOTHER"}), fail=fail)
    assert [entry for entry in log if not entry.startswith("  modules")] == [*expected, "raised _Injected"]


async def test_a_load_whose_clean_up_fails(monkeypatch, tmp_path) -> None:
    # The clean-up's own failure is logged: the load's error is raised.
    log = await _load(monkeypatch, tmp_path, fail=("insert#2", "delete"))
    assert log == [_LOCK, _COUNT, *_WRITE[:8], _DELETE, "raised _Injected"]


# --------------------------------------------------------------------------- #
# The upload's writer, from the same file
# --------------------------------------------------------------------------- #


async def _upload_rows(monkeypatch: pytest.MonkeyPatch, text_value: str, **options: Any) -> tuple[list[Any], Any]:
    """The records ``upload_family_small_variant_file`` inserts from ``text_value`` (one sample,
    the mother) and the versions it gives the manifest, or the refusal it raises."""
    records: list[Any] = []
    modules: dict[str, Any] = {}

    async def nothing(*_args, **_kwargs):
        return None

    async def none_stored(*_args, **_kwargs):
        return 0

    async def insert(_assembly, _family_uuid, _project_ids, batch, *, annotation_version, staged_from):
        records.extend(batch)

    async def provenance(_session, *, modules: dict[str, Any], **_kwargs):
        given.update(modules)

    given = modules

    class Concordance:
        def __init__(self, _assembly: str) -> None:
            pass

        def observe(self, _records) -> None:
            pass

        async def report(self, *_args, **_kwargs):
            return {}

    class Session:
        async def commit(self) -> None:
            return None

    for name, value in {
        "lock_family_variant_writes": nothing,
        "count_family_small_variants": none_stored,
        "begin_family_small_variant_write": nothing,
        "insert_small_variant_records": insert,
        "refresh_family_small_variant_summaries": nothing,
        "_insert_haplotype_rows": nothing,
        "ClinvarConcordance": Concordance,
    }.items():
        monkeypatch.setattr(variant_upload_service, name, value)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", provenance)
    try:
        await variant_upload_service.upload_family_small_variant_file(
            Session(),  # type: ignore[arg-type]
            context=_FAMILY,
            sample_contexts=_SAMPLES,
            file=UploadFile(filename="MOTHER.vcf", file=BytesIO(text_value.encode())),
            overwrite=True,
            format_hint="deepvariant",
            sample_aliases={"MOTHER_run": "MOTHER"},
            **options,
        )
    except HTTPException as error:
        return records, f"{error.status_code} {error.detail}"
    return records, modules


async def test_the_upload_builds_the_calls_and_versions_the_package_load_builds(monkeypatch, tmp_path) -> None:
    # The mother's file uploaded alone: each of her calls is the one the package's load stores
    # for her, and the manifest is given the same versions.
    uploaded, modules = await _upload_rows(monkeypatch, _MOTHER, exclude_filters=["RefCall"])
    log = await _load(monkeypatch, tmp_path)
    loaded = _LOADS[-1].records
    assert [(record.variant_id, record.calls) for record in uploaded] == [
        (record.variant_id, [call for call in record.calls if call.sample == "MOTHER"])
        for record in loaded
        if any(call.sample == "MOTHER" for call in record.calls)
    ]
    assert len(uploaded) == 2
    assert modules == _modules(log)


@pytest.mark.parametrize(
    ("options", "detail"),
    [
        ({}, "No valid small-variant records found"),
        (
            {"record_filter": lambda *_args: False},
            "No small-variant records remained after the import's record filter (3 record(s) left out)",
        ),
        (
            {"exclude_filters": ["PASS", "RefCall"]},
            "No small-variant records remained after excluding FILTER ['PASS', 'RefCall'] (3 record(s) dropped)",
        ),
        (
            # Records left out both ways: the FILTER values are named.
            {"exclude_filters": ["RefCall"], "record_filter": lambda *_args: False},
            "No small-variant records remained after excluding FILTER ['RefCall'] (1 record(s) dropped)",
        ),
    ],
)
async def test_the_upload_refuses_a_file_without_a_record_it_stores(monkeypatch, options, detail) -> None:
    text_value = _MOTHER if options else _vcf("MOTHER_run", [])
    assert await _upload_rows(monkeypatch, text_value, **options) == ([], f"400 {detail}")


async def test_the_upload_refuses_a_file_called_on_another_build(monkeypatch) -> None:
    text_value = _MOTHER.replace("length=248956422", "length=249250621").replace("length=242193529", "length=243199373")
    assert await _upload_rows(monkeypatch, text_value) == (
        [],
        "400 The VCF was called on GRCh37, not on GRCh38: its header gives GRCh37's chromosome lengths. "
        "Nothing was stored.",
    )
