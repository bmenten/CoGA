"""A family's variant writes run one at a time (unit, fakes).

Every write to a family's variants reads its stored rows, deletes them and writes them back
changed, in ClickHouse, which has no transactions. The per-sample SV upload reads its
source's rows and merges the file's calls into them; the admin per-sample SV delete rewrites
the family's rows without the sample; the per-sample small-variant upload (the mitochondrial
calls) merges its file's calls into the callset's rows. Two such writes of one family run at
once, each from the rows it had read before the other wrote, would lose one writer's calls
although both answered 200, or store one variant twice with different calls, of which a part
merge keeps only one.

The storage is faked as ClickHouse behaves: a read returns the rows as stored, and a rewrite
deletes them and then inserts the new rows, with other work able to run in between. Postgres
is faked as far as the writers use it, with its transaction-scoped advisory locks: a session
holds a key until its transaction ends, and may take it again meanwhile. Each read waits,
for a moment at most, until the other writer has read too: the interleaving two uploads
started together can take. ``e2e/test_e2e_family_variant_writes_serialized.py`` runs the same
writes against Postgres and ClickHouse.

Then each writer's lock is pinned: which of the family's locks it takes, that it takes them
before its first read and holds them until its commit, that a writer which waited for a
delete of its family or sample writes nothing, and that the package import holds both from
its snapshot until its restore while its own dataset loaders take none of their own. Last,
the report sign-out's share of the locks: a write started while a sign-out reads the family
waits for it, and a sign-out is refused at once, without waiting, while a writer holds them.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import copy
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException, UploadFile
import pytest

from backend.tests._package_dataset_fakes import patch_import_modules

from backend.app.core.config import settings
from backend.app.schemas import FamilyImportDatasetSummary
from backend.app.services import (
    admin_service,
    annotation_manifest_service,
    clickhouse_family_cleanup,
    family_package_datasets_structural_variants,
    family_package_import,
    family_package_registration,
    family_structure_service,
    family_variant_write_lock,
    ped_service,
    structural_variant_upload,
    variant_upload_service,
)
from backend.app.services.clickhouse_variant_ids import small_variant_key
from backend.app.services.clickhouse_variant_records import (
    StoredStructuralVariantRow,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.clickhouse_variant_storage import SMALL_VARIANT_ENTRY_COLUMNS
from backend.app.services.family_metadata_context import FamilyMetadataContext, SampleMetadataContext
from backend.app.services.family_package_common import ManifestDataset, PackageManifest
from backend.app.services.family_package_dataset_job import DatasetImportJob
from backend.app.services.hpo_service import PhenotypeImport
from backend.app.services.family_variant_write_lock import (
    SMALL_VARIANTS,
    STRUCTURAL_VARIANTS,
    VARIANT_TYPES,
    VariantWriteHoldLost,
    family_import_lock_key,
    family_variant_lock_key,
    hold_family_import,
    hold_family_variant_writes,
    lock_family_variant_writes,
    try_lock_family_variant_writes,
    watch_family_variant_holds,
)
from backend.tests._deletion_mark_fakes import UnmarkedDeletion
from backend.tests._family_import_fakes import no_interrupted_overwrites
from backend.tests._family_structure_fakes import admin_user
from backend.tests._kept_manifest import kept_manifest
from backend.tests._package_dataset_fakes import patch_dataset_modules

_FAMILY = "family-uuid"
_SAMPLES = {"PROBAND": "uuid-proband", "MOTHER": "uuid-mother", "FATHER": "uuid-father"}
# As a writer names its samples to the lock: each one's ID, by its uuid.
_SAMPLE_IDS = {uuid: name for name, uuid in _SAMPLES.items()}
_DEL = "1-30000-31000-DEL---"
# The golden trio's NeedlR deletion, by the id its coordinates give it.
_NEEDLR = "1-7000-12000-DEL---"


def _key(variant_type: str, family_uuid: str = _FAMILY) -> str:
    return family_variant_lock_key(family_uuid, variant_type)


# --- Postgres, as far as the writers use it ------------------------------------------


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None) -> None:
        self._rows = rows or []

    def scalar_one_or_none(self) -> Any:
        return self._rows[0][0] if self._rows else None

    def scalars(self) -> "_Result":
        return _Result([(row[0],) for row in self._rows])

    def all(self) -> list[Any]:
        return [row[0] if len(row) == 1 else row for row in self._rows]

    def first(self) -> tuple[Any, ...] | None:
        return self._rows[0] if self._rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return list(self._rows)

    def scalar_one(self) -> Any:
        assert len(self._rows) == 1
        return self._rows[0][0]


class _Postgres:
    """The stored families and samples, and the transaction-scoped advisory locks as the
    server keeps them: one exclusive holder per key, or any number of shared holders, until
    their transaction ends. An exclusive request waits for the shared holders; a shared
    try-lock is refused while the key is held or waited for exclusively, as Postgres queues
    it behind the waiting request. ``log`` records, in order, each lock granted or refused,
    each transaction's end and each storage call made."""

    def __init__(self) -> None:
        self.samples: dict[str, dict[str, str]] = {_FAMILY: dict(_SAMPLE_IDS)}
        self._locks: dict[str, asyncio.Lock] = {}
        self.shared: dict[str, int] = {}
        self.log: list[tuple[str, ...]] = []
        self.lock_statements: list[tuple[str, dict[str, Any]]] = []

    def lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def session(self, name: str) -> "_Session":
        return _Session(self, name)

    def trace(self, *names: str) -> list[str]:
        """The log of the named sessions and of the storage, as short lines."""
        lines = []
        for entry in self.log:
            if entry[0] == "storage":
                lines.append(entry[1])
            elif entry[0] in names:
                lines.append(" ".join(entry[1:]))
        return lines


class _Session:
    def __init__(self, postgres: _Postgres, name: str) -> None:
        self.postgres = postgres
        self.name = name
        self.held: list[str] = []
        self.shared: list[str] = []

    async def __aenter__(self) -> "_Session":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def execute(self, statement: Any, params: Any = None) -> _Result:
        sql = " ".join(str(statement).split())
        params = params if isinstance(params, dict) else {}
        if "pg_try_advisory_xact_lock_shared" in sql:
            self.postgres.lock_statements.append((sql, dict(params)))
            key = str(params["k"])
            if self.postgres.lock(key).locked():
                self.postgres.log.append((self.name, "share refused", key))
                return _Result([(False,)])
            self.postgres.shared[key] = self.postgres.shared.get(key, 0) + 1
            self.shared.append(key)
            self.postgres.log.append((self.name, "share", key))
            return _Result([(True,)])
        if "pg_try_advisory_xact_lock(" in sql:
            # Exclusive, without waiting: refused while another session holds the key.
            self.postgres.lock_statements.append((sql, dict(params)))
            key = str(params["k"])
            if key not in self.held:
                if self.postgres.lock(key).locked() or self.postgres.shared.get(key):
                    self.postgres.log.append((self.name, "lock refused", key))
                    return _Result([(False,)])
                await self.postgres.lock(key).acquire()
                self.held.append(key)
            self.postgres.log.append((self.name, "lock", key))
            return _Result([(True,)])
        if "pg_advisory_xact_lock" in sql:
            self.postgres.lock_statements.append((sql, dict(params)))
            key = str(params["k"])
            if key not in self.held:  # a key the session holds is granted again at once
                await self.postgres.lock(key).acquire()
                self.held.append(key)
                while self.postgres.shared.get(key):  # wait for the shared holders
                    await asyncio.sleep(0.001)
            self.postgres.log.append((self.name, "lock", key))
            return _Result()
        if "FROM families f" in sql and "family_uuid" in params:
            # Which of the named samples the family still has, each with its ID; no row without
            # the family.
            stored = self.postgres.samples.get(str(params["family_uuid"]))
            if stored is None:
                return _Result()
            named = [str(value) for value in params.get("sample_uuids") or []]
            return _Result([(value, stored[value]) for value in named if value in stored] or [(None, None)])
        if "FROM families WHERE family_id" in sql:
            return _Result([(_FAMILY,)])
        if sql.startswith("DELETE FROM repeat_expansions") and "sample_uuid" in params:
            # The admin delete of one sample's repeat calls.
            self.postgres.log.append(("storage", "delete repeat calls"))
        return _Result()

    async def commit(self) -> None:
        self._end("commit")

    async def rollback(self) -> None:
        self._end("rollback")

    async def close(self) -> None:
        self._end("close")

    def _end(self, how: str) -> None:
        for key in self.held:
            self.postgres.lock(key).release()
        self.held.clear()
        for key in self.shared:
            self.postgres.shared[key] -= 1
        self.shared.clear()
        self.postgres.log.append((self.name, how))


def _recorder(postgres: _Postgres, name: str, result: Any = None):
    async def record(*_args, **_kwargs) -> Any:
        postgres.log.append(("storage", name))
        return copy.deepcopy(result)

    return record


# --- ClickHouse storage, as it behaves ----------------------------------------------


class _Interleaving:
    """Holds each writer after its read until every writer has read, or a moment has
    passed. Without a lock, the writers then all write from what they read. With one, the
    others cannot read before the first has committed, and its wait ends by the timeout."""

    def __init__(self, writers: int = 2, timeout: float = 0.2) -> None:
        self.writers = writers
        self.timeout = timeout
        self.reads = 0
        self._all_read = asyncio.Event()

    async def after_read(self) -> None:
        self.reads += 1
        if self.reads >= self.writers:
            self._all_read.set()
        with suppress(TimeoutError):
            await asyncio.wait_for(self._all_read.wait(), timeout=self.timeout)


def _record(variant_id: str, source: str, calls: dict[str, str]) -> StructuralVariantRecord:
    start, end = (30000, 31000) if variant_id == _DEL else (7000, 12000)
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr="1",
        start=start,
        end=end,
        sv_type="DEL",
        source=source,
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=None,
        filters=[],
        gene_symbols=[],
        annotations=[],
        calls=[
            StructuralVariantCall(sample=sample, gt=gt, qual=None, read_support=None, filter=None)
            for sample, gt in sorted(calls.items())
        ],
    )


class _SvStore:
    """The family's stored SV rows (one project), read and rewritten like ClickHouse."""

    def __init__(
        self, records: list[StructuralVariantRecord], interleaving: _Interleaving, postgres: _Postgres | None
    ) -> None:
        self.rows = [StoredStructuralVariantRow(project_id="project-uuid", record=r) for r in records]
        self.interleaving = interleaving
        self.postgres = postgres

    def _log(self, what: str) -> None:
        if self.postgres is not None:
            self.postgres.log.append(("storage", what))

    async def fetch(self, _assembly, _family, *, source=None) -> list[StoredStructuralVariantRow]:
        self._log("read SVs")
        rows = [copy.deepcopy(row) for row in self.rows if source is None or row.record.source == source]
        await self.interleaving.after_read()
        return rows

    async def rewrite(self, _assembly, _family, rows, *, source=None, stored=()) -> None:
        self._log("rewrite SVs")
        # The delete and the inserts are separate statements; nothing holds them together.
        self.rows = [row for row in self.rows if source is not None and row.record.source != source]
        await asyncio.sleep(0)
        self.rows.extend(copy.deepcopy(list(rows)))

    def calls(self) -> dict[tuple[str, str], list[dict[str, str]]]:
        """Each stored row's calls, by source and SV: one dict per row stored."""
        out: dict[tuple[str, str], list[dict[str, str]]] = {}
        for row in self.rows:
            out.setdefault((row.record.source, row.record.variant_id), []).append(
                {call.sample: call.gt for call in row.record.calls}
            )
        return out


def _entry(pos: int, calls: dict[str, str]) -> dict[str, Any]:
    """One stored ``SNV_INDEL/entries`` row of the chrM ``pos`` A>G call, every column."""
    row: dict[str, Any] = {column: None for column in SMALL_VARIANT_ENTRY_COLUMNS}
    row.update(
        key=small_variant_key("GRCh38", f"M-{pos}-A-G"),
        variantId=f"M-{pos}-A-G",
        annotation_version="vcf_info",
        annotationSetHash=11,
        project_guid="project-uuid",
        family_guid=_FAMILY,
        xpos=25_000_000_000 + pos,
        chrom="M",
        pos=pos,
        ref="A",
        alt="G",
        source="mito",
        is_gnomad_gt_5_percent=False,
        is_annotated_in_any_gene=False,
        gene_symbols=[],
        filters=["PASS"],
        qual=30.0,
        sign=1,
    )
    row["calls.sampleId"] = list(calls)
    row["calls.gt"] = list(calls.values())
    for column in ("calls.gq", "calls.dp", "calls.ab", "calls.ps"):
        row[column] = [None for _ in calls]
    row["calls.af"] = [[1.0] for _ in calls]
    row["calls.ad"] = [[0, 500] for _ in calls]
    return row


class _SmallStore:
    """The family's stored small-variant entry rows, staged and rewritten like ClickHouse
    (``small_variant_entry_rewrite``): the stage copies the callset's rows, the upload stages its
    file's records beside them, and the rewrite replaces the callset's rows with those it
    staged, the replaced samples' calls swapped for the file's."""

    def __init__(self, entries: list[dict[str, Any]], interleaving: _Interleaving, postgres: _Postgres | None) -> None:
        self.entries = entries
        self.interleaving = interleaving
        self.postgres = postgres
        self.staged: list[dict[str, Any]] = []
        self.uploaded: list[Any] = []

    async def stage(self, _assembly, _family, *, source=None) -> set[str]:
        if self.postgres is not None:
            self.postgres.log.append(("storage", "read small variants"))
        self.staged = [copy.deepcopy(row) for row in self.entries if source is None or row["source"] == source]
        self.uploaded = []
        await self.interleaving.after_read()
        return {sample for row in self.staged for sample in row["calls.sampleId"]}

    async def insert(self, _assembly, _family, _projects, records, *, annotation_version=None, staged_from=None) -> None:
        self.uploaded.extend(records)

    async def rewrite(self, _assembly, _family, *, source, replaced) -> None:
        calls = {
            row["pos"]: {sample: gt for sample, gt in zip(row["calls.sampleId"], row["calls.gt"]) if sample not in replaced}
            for row in self.staged
        }
        for record in self.uploaded:
            calls.setdefault(record.start, {}).update({call.sample: call.gt for call in record.calls})
        # The delete and the insert are separate statements; nothing holds them together.
        self.entries = [row for row in self.entries if row["source"] != source]
        await asyncio.sleep(0)
        self.entries.extend(_entry(pos, dict(sorted(held.items()))) for pos, held in calls.items() if held)

    def calls(self) -> dict[int, list[dict[str, str]]]:
        out: dict[int, list[dict[str, str]]] = {}
        for row in self.entries:
            out.setdefault(row["pos"], []).append(dict(zip(row["calls.sampleId"], row["calls.gt"])))
        return out


class _CallsetStore:
    """A callset's rows as a whole-family upload writes them: counted first, then deleted
    and inserted batch by batch, like ClickHouse."""

    def __init__(self, interleaving: _Interleaving) -> None:
        self.rows: list[tuple[str, str, str]] = []
        self.interleaving = interleaving

    async def count(self, _assembly, _family, *, project_ids=None, source=None) -> int:
        stored = sum(1 for row in self.rows if row[0] == source)
        await self.interleaving.after_read()
        return stored

    async def delete(self, _assembly, _family, *, source=None) -> None:
        self.rows = [row for row in self.rows if source is not None and row[0] != source]
        await asyncio.sleep(0)

    async def insert(self, _assembly, _family, _projects, records, **_kwargs) -> None:
        for record in records:
            self.rows.append((record.source, record.variant_id, record.calls[0].gt))
        await asyncio.sleep(0)


# --- The family ----------------------------------------------------------------------


def _family_context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid=_FAMILY,
        family_id="FAM",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_uuid": uuid, "sample_id": name, "sex": "und", "role": "member", "clinical_status": "unknown"}
            for name, uuid in _SAMPLES.items()
        ],
        sample_uuid_to_name={uuid: name for name, uuid in _SAMPLES.items()},
        sample_name_to_uuid=dict(_SAMPLES),
        affected_sample_names=[],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _sample_context(sample: str) -> SampleMetadataContext:
    return SampleMetadataContext(
        sample_uuid=_SAMPLES[sample],
        sample_id=sample,
        family_uuid=_FAMILY,
        family_id="FAM",
        sex="und",
        project_ids=["project-uuid"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _sniffles(*records: str) -> UploadFile:
    body = (
        "##fileformat=VCFv4.2\n"
        "##source=Sniffles2_2.2\n"
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSAMPLE\n"
        + "".join(f"{record}\n" for record in records)
    )
    return UploadFile(file=BytesIO(body.encode()), filename="calls.sniffles.vcf")


def _sniffles_del(gt: str) -> str:
    return f"1\t30000\tS.1\tN\t<DEL>\t40\tPASS\tSVTYPE=DEL;SVLEN=-1000;END=31000;SUPPORT=9\tGT\t{gt}"


def _mito(sample: str, *positions: int) -> UploadFile:
    body = (
        "##fileformat=VCFv4.2\n"
        f"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t{sample}\n"
        + "".join(f"chrM\t{pos}\t.\tA\tG\t50\tPASS\t.\tGT:DP:AD:VAF\t1/1:500:0,500:1\n" for pos in positions)
    )
    return UploadFile(file=BytesIO(body.encode()), filename=f"{sample}.mito.vcf")


def _family_vcf(*records: tuple[int, str, str, str]) -> UploadFile:
    body = (
        "##fileformat=VCFv4.2\n"
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">\n'
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tPROBAND\n"
        + "".join(f"1\t{pos}\t.\t{ref}\t{alt}\t.\tPASS\t.\tGT\t{gt}\n" for pos, ref, alt, gt in records)
    )
    return UploadFile(file=BytesIO(body.encode()), filename="family.vcf")


async def _nothing(*_args, **_kwargs) -> None:
    return None


async def _no_genes(*_args, **_kwargs) -> dict:
    return {}


async def _family_sample_ids(*_args, **_kwargs) -> set[str]:
    """The sample ids an SV upload checks its file's columns against: the family's."""
    return set(_SAMPLES)


@pytest.fixture
def sv_store(monkeypatch: pytest.MonkeyPatch):
    def install(
        records: list[StructuralVariantRecord], *, writers: int = 2, postgres: _Postgres | None = None
    ) -> _SvStore:
        store = _SvStore(records, _Interleaving(writers), postgres)
        for module in (structural_variant_upload, admin_service):
            monkeypatch.setattr(module, "fetch_family_structural_variant_rows", store.fetch)
            monkeypatch.setattr(module, "rewrite_family_structural_variants", store.rewrite)
        monkeypatch.setattr(structural_variant_upload, "known_vcf_sample_ids", _family_sample_ids)
        monkeypatch.setattr(structural_variant_upload, "_fetch_genes_for_chroms", _no_genes)
        monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", _nothing)
        return store

    return install


@pytest.fixture
def small_store(monkeypatch: pytest.MonkeyPatch):
    def install(entries: list[dict[str, Any]], *, postgres: _Postgres | None = None) -> _SmallStore:
        store = _SmallStore(entries, _Interleaving(), postgres)
        monkeypatch.setattr(variant_upload_service, "stage_family_small_variant_entries", store.stage)
        monkeypatch.setattr(variant_upload_service, "rewrite_staged_family_small_variants", store.rewrite)
        # The shared details and annotations are written for every family alike; the file's
        # rows are staged.
        monkeypatch.setattr(variant_upload_service, "insert_small_variant_records", store.insert)
        monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", _nothing)
        return store

    return install


async def _sv_upload(postgres: _Postgres, sample: str, *records: str) -> dict[str, Any]:
    session = postgres.session(f"upload {sample}")
    try:
        return await structural_variant_upload.upload_structural_variant_file(
            session,  # type: ignore[arg-type]
            family_context=_family_context(),
            sample_context=_sample_context(sample),
            file=_sniffles(*records),
            overwrite=True,
            format_hint="sniffles",
        )
    finally:
        await session.close()  # the request's session: rolled back, if not committed


async def _mito_upload(postgres: _Postgres, sample: str, *positions: int) -> dict[str, Any]:
    session = postgres.session(f"upload {sample}")
    try:
        return await variant_upload_service.upload_family_small_variant_file(
            session,  # type: ignore[arg-type]
            context=_family_context(),
            sample_contexts={name: _sample_context(name) for name in _SAMPLES},
            file=_mito(sample, *positions),
            overwrite=True,
            format_hint="mito",
            overwrite_scope="samples",
        )
    finally:
        await session.close()


def _admin_family(monkeypatch: pytest.MonkeyPatch, store: _SvStore | None = None) -> None:
    """The admin delete's own lookups of the sample and the family, answered directly."""

    async def sample_row(_session, sample_id):
        return {
            "sample_uuid": _SAMPLES[sample_id],
            "sample_id": sample_id,
            "family_uuid": _FAMILY,
            "family_id": "FAM",
        }

    async def rows_by_family(_session, family_uuids):
        return {family_uuid: [] for family_uuid in family_uuids}

    async def contexts(_session, **_kwargs):
        return [_family_context()]

    async def count(*_args, **_kwargs):
        return len(store.rows) if store is not None else 0

    monkeypatch.setattr(admin_service, "_sample_row_or_404", sample_row)
    monkeypatch.setattr(admin_service, "_sample_rows_by_family", rows_by_family)
    monkeypatch.setattr(admin_service, "_family_assembly_contexts", contexts)
    monkeypatch.setattr(admin_service, "count_family_structural_variants", count)
    # The deletions' marks are test_deletions_mark_the_family.py's.
    monkeypatch.setattr(admin_service, "FamilyDeletion", UnmarkedDeletion)


async def _admin_sv_delete(postgres: _Postgres, sample: str) -> dict[str, Any]:
    session = postgres.session(f"admin delete {sample}")
    try:
        return await admin_service.delete_sample_data_by_type(
            session,  # type: ignore[arg-type]
            sample,
            "structural_variants",
            True,
        )
    finally:
        await session.close()


# --- Two writers of one family --------------------------------------------------------


@pytest.mark.asyncio
async def test_two_sv_uploads_of_one_family_keep_both_samples_calls(sv_store) -> None:
    store = sv_store(
        [
            _record(_DEL, "sniffles", {"FATHER": "0/1"}),
            _record(_NEEDLR, "needlr", {"FATHER": "0/1", "MOTHER": "0/0", "PROBAND": "0/1"}),
        ]
    )
    postgres = _Postgres()

    results = await asyncio.gather(
        _sv_upload(postgres, "PROBAND", _sniffles_del("0/1")),
        _sv_upload(postgres, "MOTHER", _sniffles_del("1/1")),
    )

    assert [result["merged"] for result in results] == [1, 1]
    # The deletion is stored once, with both uploads' calls beside the father's.
    assert store.calls() == {
        ("needlr", _NEEDLR): [{"FATHER": "0/1", "MOTHER": "0/0", "PROBAND": "0/1"}],
        ("sniffles", _DEL): [{"FATHER": "0/1", "MOTHER": "1/1", "PROBAND": "0/1"}],
    }


@pytest.mark.asyncio
async def test_an_admin_sv_delete_and_an_upload_of_one_family_keep_each_others_change(
    sv_store, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = sv_store(
        [
            _record(_DEL, "sniffles", {"FATHER": "0/1", "PROBAND": "0/1"}),
            _record(_NEEDLR, "needlr", {"FATHER": "0/1", "MOTHER": "0/0", "PROBAND": "0/1"}),
        ]
    )
    _admin_family(monkeypatch, store)
    postgres = _Postgres()

    await asyncio.gather(
        _admin_sv_delete(postgres, "FATHER"),
        _sv_upload(postgres, "MOTHER", _sniffles_del("1/1")),
    )

    # The father's calls stay deleted, and the mother's new call stays.
    assert store.calls() == {
        ("needlr", _NEEDLR): [{"MOTHER": "0/0", "PROBAND": "0/1"}],
        ("sniffles", _DEL): [{"MOTHER": "1/1", "PROBAND": "0/1"}],
    }


@pytest.mark.asyncio
async def test_two_per_sample_small_variant_uploads_of_one_family_keep_both_samples_calls(
    small_store,
) -> None:
    store = small_store([_entry(73, {"FATHER": "1/1"})])
    postgres = _Postgres()

    results = await asyncio.gather(
        _mito_upload(postgres, "PROBAND", 73, 3243),
        _mito_upload(postgres, "MOTHER", 73, 16519),
    )

    assert [result["inserted"] for result in results] == [2, 2]
    # Neither rewrite removes the other upload's calls, and their shared variant is stored once.
    assert store.calls() == {
        73: [{"FATHER": "1/1", "MOTHER": "1/1", "PROBAND": "1/1"}],
        3243: [{"PROBAND": "1/1"}],
        16519: [{"MOTHER": "1/1"}],
    }


@pytest.mark.asyncio
async def test_two_whole_family_uploads_of_one_callset_leave_one_of_the_two_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _CallsetStore(_Interleaving())
    for name, fn in {
        "count_family_small_variants": store.count,
        "delete_family_small_variants": store.delete,
        "insert_small_variant_records": store.insert,
        "begin_family_small_variant_write": _nothing,
        "refresh_family_small_variant_summaries": _nothing,
    }.items():
        monkeypatch.setattr(variant_upload_service, name, fn)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", _nothing)
    postgres = _Postgres()

    async def upload(name: str, file: UploadFile) -> dict[str, Any]:
        session = postgres.session(name)
        try:
            return await variant_upload_service.upload_family_small_variant_file(
                session,  # type: ignore[arg-type]
                context=_family_context(),
                sample_contexts={sample: _sample_context(sample) for sample in _SAMPLES},
                file=file,
                overwrite=True,
                format_hint="clair3",
            )
        finally:
            await session.close()

    first = [("clair3", "1-100-A-G", "0/1"), ("clair3", "1-200-C-T", "0/1")]
    second = [("clair3", "1-100-A-G", "1/1"), ("clair3", "1-300-G-A", "0/1")]
    await asyncio.gather(
        upload("first", _family_vcf((100, "A", "G", "0/1"), (200, "C", "T", "0/1"))),
        upload("second", _family_vcf((100, "A", "G", "1/1"), (300, "G", "A", "0/1"))),
    )

    # The store holds one file's rows, not both: 1:100 is not stored twice with different
    # genotypes.
    assert sorted(store.rows) in (sorted(first), sorted(second))


# --- Every writer holds its family's lock ---------------------------------------------


@pytest.mark.asyncio
async def test_the_sv_upload_holds_the_lock_from_its_read_until_its_commit(sv_store) -> None:
    postgres = _Postgres()
    sv_store([_record(_DEL, "sniffles", {"FATHER": "0/1"})], writers=1, postgres=postgres)

    await _sv_upload(postgres, "MOTHER", _sniffles_del("1/1"))

    assert postgres.trace("upload MOTHER") == [
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        "read SVs",
        "rewrite SVs",
        "commit",
        "close",
    ]
    assert not postgres.lock(_key(STRUCTURAL_VARIANTS)).locked()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("delete", "variant_types"),
    [
        (
            lambda session: admin_service.delete_sample_data_by_type(session, "FATHER", "structural_variants", True),
            [STRUCTURAL_VARIANTS],
        ),
        (
            lambda session: admin_service.delete_family_data_by_type(session, "FAM", "small_variants", True),
            [SMALL_VARIANTS],
        ),
        (lambda session: admin_service.delete_sample_with_data(session, "FATHER", True), list(VARIANT_TYPES)),
        (lambda session: admin_service.delete_family_with_data(session, "FAM", True, reason="duplicate"), list(VARIANT_TYPES)),
        # A sample's track and its repeat calls, which a package import's restore rewrites too:
        # both locks, as their single-file uploads hold.
        (
            lambda session: admin_service.delete_sample_data_by_type(session, "FATHER", "coverage", True),
            list(VARIANT_TYPES),
        ),
        (
            lambda session: admin_service.delete_sample_data_by_type(session, "FATHER", "repeat_expansions", True),
            list(VARIANT_TYPES),
        ),
    ],
    ids=["sample-svs", "family-small-variants", "sample", "family", "sample-track", "sample-repeats"],
)
async def test_each_admin_delete_holds_its_familys_locks_from_its_first_read_until_its_commit(
    monkeypatch: pytest.MonkeyPatch, delete, variant_types: list[str]
) -> None:
    postgres = _Postgres()
    _admin_family(monkeypatch)
    for name, result in {
        "count_family_small_variants": 0,
        "count_family_structural_variants": 0,
        "stage_family_small_variant_entries": set(),
        "fetch_family_structural_variant_rows": [],
        "rewrite_staged_family_small_variants": None,
        "rewrite_family_structural_variants": None,
        "delete_family_small_variants": None,
        "delete_interval_tracks": None,
        "delete_interval_track_sources": 0,
        # The kept copies of uploads, none here: read before the commit, unlinked after it.
        "sample_managed_files": [],
        "family_managed_files": [],
    }.items():
        monkeypatch.setattr(admin_service, name, _recorder(postgres, name, result))
    for name in (
        "delete_family_small_variants",
        "delete_family_structural_variants",
        "delete_interval_tracks",
    ):
        monkeypatch.setattr(clickhouse_family_cleanup, name, _recorder(postgres, name, None))

    # A sample's delete reads the family's pedigree before it and records the change after
    # it, in the same transaction: not what this test reads.
    async def no_pedigree(*_args, **_kwargs):
        return {"members": [], "relationships": []}

    async def no_change(*_args, **_kwargs):
        return None

    monkeypatch.setattr(admin_service, "lock_family_for_deletion", no_change)
    monkeypatch.setattr(admin_service, "read_structure_snapshot", no_pedigree)
    monkeypatch.setattr(admin_service, "record_structure_change", no_change)
    # A family's deletion records its last clinical audit event first.
    monkeypatch.setattr(admin_service, "record_family_deleted", no_change)
    monkeypatch.setattr(admin_service, "record_phenotypes_deleted_with_family", no_change)
    monkeypatch.setattr(admin_service, "record_phenotypes_deleted_with_sample", no_change)

    await delete(postgres.session("admin"))

    trace = postgres.trace("admin")
    locks = [f"lock {_key(variant_type)}" for variant_type in variant_types]
    assert trace[: len(locks)] == locks
    assert trace[-1] == "commit"
    storage = trace[len(locks) : -1]
    assert storage and not any(line.startswith("lock") or line == "commit" for line in storage)
    for variant_type in variant_types:
        assert not postgres.lock(_key(variant_type)).locked()


async def _no_known_samples(_session, **_kwargs) -> set[str]:
    return set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("importer", "dataset"),
    [
        (family_package_datasets_structural_variants._import_sv_needlr_dataset, ManifestDataset(family_vcf="sv/family.needlr.vcf")),
        (family_package_datasets_structural_variants._import_cnv_dataset, ManifestDataset(per_sample={"PROBAND": {"vcf": "cnv/PROBAND.vcf"}})),
    ],
    ids=["sv_needlr", "cnv"],
)
async def test_the_package_sv_datasets_hold_the_lock_until_their_sv_files_are_recorded(
    monkeypatch: pytest.MonkeyPatch, importer, dataset: ManifestDataset
) -> None:
    postgres = _Postgres()
    records = [_record(_DEL, "needlr", {"PROBAND": "0/1"})]

    async def record_files(session, **_kwargs) -> None:
        postgres.log.append(("storage", "record SV files"))
        await session.commit()

    for name, fn in {
        "_resolve_package_path": lambda _root, value: Path(value) if value else None,
        # A HiFiCNV file's one column is its sample slot, which binds to the entry's sample.
        "_read_package_text": lambda _path: "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tSample0\n",
        "known_vcf_sample_ids": _no_known_samples,
        "_iter_needlr_structural_records": lambda *_args, **_kwargs: records,
        "_iter_cnv_structural_records": lambda *_args, **_kwargs: records,
        "replace_family_structural_variants": _recorder(postgres, "replace SVs"),
        "_update_sv_file_metadata": record_files,
    }.items():
        patch_dataset_modules(monkeypatch, name, fn)
    monkeypatch.setattr(annotation_manifest_service, "merge_vcf_header_provenance", _nothing)
    job = DatasetImportJob(
        session=postgres.session("import"),  # type: ignore[arg-type]
        bundle=SimpleNamespace(root=Path("/package"), ped=None, manifest=PackageManifest()),  # type: ignore[arg-type]
        dataset=dataset,
        summary=FamilyImportDatasetSummary(dataset_type="sv", status="valid"),
        family_context=_family_context(),
        sample_contexts={name: _sample_context(name) for name in _SAMPLES},
    )

    summary = await importer(job)

    assert summary.status == "imported"
    assert postgres.trace("import")[:4] == [
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        "replace SVs",
        "record SV files",
        "commit",
    ]


@pytest.mark.asyncio
async def test_a_ped_overwrite_locks_each_replaced_family_in_one_order_before_deleting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()

    async def existing_rows(_session, _family_ids):
        return [
            {"family_uuid": "uuid-b", "family_id": "FAM_B"},
            {"family_uuid": "uuid-a", "family_id": "FAM_A"},
        ]

    async def assemblies(_session, _family_uuid):
        return {"GRCh38": ["p"]}

    async def no_event(*_args, **_kwargs):
        # Each replaced family's last clinical audit event is not what this test reads.
        return None

    monkeypatch.setattr(ped_service, "_existing_family_rows", existing_rows)
    monkeypatch.setattr(ped_service, "family_clickhouse_assemblies", assemblies)
    # The shared ClickHouse cleanup deletes, which the replacement runs.
    for name, step in {
        "delete_family_small_variants": "delete small variants",
        "delete_family_structural_variants": "delete SVs",
        "delete_interval_tracks": "delete tracks",
    }.items():
        monkeypatch.setattr(clickhouse_family_cleanup, name, _recorder(postgres, step))
    monkeypatch.setattr(ped_service, "record_family_deleted", no_event)
    monkeypatch.setattr(
        ped_service, "record_phenotypes_deleted_with_family", _recorder(postgres, "record the phenotypes")
    )
    session = postgres.session("ped")

    replaced = await ped_service._replace_existing_families(
        session,  # type: ignore[arg-type]
        ["FAM_B", "FAM_A"],
        True,
        admin_user(),
        via="ped_upload",
    )

    # The variants are not deleted yet: the upload deletes them last, before its commit, so
    # a check that refuses it leaves them. Each family's phenotypes are recorded
    # as removed under its locks, before it is deleted.
    assert postgres.trace("ped") == [
        f"lock {_key(SMALL_VARIANTS, 'uuid-a')}",
        f"lock {_key(STRUCTURAL_VARIANTS, 'uuid-a')}",
        f"lock {_key(SMALL_VARIANTS, 'uuid-b')}",
        f"lock {_key(STRUCTURAL_VARIANTS, 'uuid-b')}",
        "lock hpo:uuid-b",
        "lock fsv:FAM_B",
        "record the phenotypes",
        "lock hpo:uuid-a",
        "lock fsv:FAM_A",
        "record the phenotypes",
    ]
    assert replaced == [("GRCh38", "uuid-b"), ("GRCh38", "uuid-a")]

    await ped_service._delete_replaced_family_data(replaced)

    # Under the locks the replacement took, which its transaction still holds.
    assert postgres.trace("ped")[10:] == ["delete small variants", "delete SVs", "delete tracks"] * 2
    assert len(session.held) == 8


@pytest.mark.asyncio
async def test_clearing_a_familys_data_takes_both_locks_before_deleting(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()

    async def counts(*_args, **_kwargs):
        return {}

    async def groups(*_args, **_kwargs):
        return {"GRCh38": ["project-uuid"]}

    monkeypatch.setattr(family_structure_service, "_family_genomic_data_counts", counts)
    monkeypatch.setattr(family_structure_service, "family_clickhouse_assemblies", groups)
    for name in (
        "delete_family_small_variants",
        "delete_family_structural_variants",
        "delete_interval_tracks",
    ):
        monkeypatch.setattr(clickhouse_family_cleanup, name, _recorder(postgres, name))
    monkeypatch.setattr(
        family_structure_service,
        "delete_interval_track_sources",
        _recorder(postgres, "delete_interval_track_sources"),
    )

    session = postgres.session("structure")
    _counts, assemblies = await family_structure_service._clear_family_genomic_data(
        session,  # type: ignore[arg-type]
        family_uuid=_FAMILY,
    )
    # The ClickHouse data goes last, before the structure change commits, under
    # the locks the clear took, which its transaction still holds.
    await family_structure_service._delete_family_clickhouse_data(_FAMILY, assemblies)

    assert assemblies == ["GRCh38"]
    assert postgres.trace("structure") == [
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        "delete_interval_track_sources",
        "delete_family_small_variants",
        "delete_family_structural_variants",
        "delete_interval_tracks",
    ]


@pytest.mark.asyncio
async def test_an_import_shell_delete_takes_both_locks_before_deleting(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    for name in (
        "delete_family_small_variants",
        "delete_family_structural_variants",
        "delete_interval_tracks",
        "record_phenotypes_deleted_with_family",
    ):
        monkeypatch.setattr(family_package_registration, name, _recorder(postgres, name))

    async def no_event(*_args, **_kwargs):
        # The family's last clinical audit event is not what this test reads.
        return None

    monkeypatch.setattr(family_package_registration, "record_family_deleted", no_event)

    await family_package_registration._delete_family_shell(
        postgres.session("import"),  # type: ignore[arg-type]
        _family_context(),
        phenotype_import=PhenotypeImport(user=admin_user(), via="package_import"),
    )

    # The phenotypes the family goes with are recorded under its locks, before anything goes.
    assert postgres.trace("import") == [
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        f"lock hpo:{_FAMILY}",
        f"lock fsv:{_family_context().family_id}",
        "record_phenotypes_deleted_with_family",
        "delete_family_small_variants",
        "delete_family_structural_variants",
        "delete_interval_tracks",
    ]


# --- The lock --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_write_that_needs_both_locks_takes_the_small_variant_lock_first() -> None:
    postgres = _Postgres()

    await lock_family_variant_writes(
        postgres.session("writer"),  # type: ignore[arg-type]
        _FAMILY,
        [STRUCTURAL_VARIANTS, SMALL_VARIANTS],
    )

    # One order for every writer: two that each need both never hold one and wait for the
    # other. The key is bound, not written into the statement.
    assert postgres.lock_statements == [
        ("SELECT pg_advisory_xact_lock(hashtext(:k))", {"k": _key(SMALL_VARIANTS)}),
        ("SELECT pg_advisory_xact_lock(hashtext(:k))", {"k": _key(STRUCTURAL_VARIANTS)}),
    ]
    assert _key(SMALL_VARIANTS) == "family-variant-writes:small_variants:family-uuid"
    with pytest.raises(ValueError):
        await lock_family_variant_writes(postgres.session("writer"), _FAMILY, ["snv"])  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_a_try_for_the_locks_is_refused_at_once_while_a_writer_holds_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The lineage precompute tries for the family's locks instead of waiting for a writer:
    refused at once while one holds a key, granted in the writers' order once its transaction
    has ended, and inside the import's hold nothing is taken."""
    postgres = _Postgres()
    writer = postgres.session("writer")
    await lock_family_variant_writes(writer, _FAMILY, [STRUCTURAL_VARIANTS])  # type: ignore[arg-type]

    precompute = postgres.session("precompute")
    assert await try_lock_family_variant_writes(precompute, _FAMILY, VARIANT_TYPES) is False  # type: ignore[arg-type]
    await precompute.rollback()
    await writer.commit()
    assert await try_lock_family_variant_writes(precompute, _FAMILY, VARIANT_TYPES) is True  # type: ignore[arg-type]
    assert postgres.trace("precompute") == [
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock refused {_key(STRUCTURAL_VARIANTS)}",
        "rollback",
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
    ]
    assert postgres.lock_statements[-1] == (
        "SELECT pg_try_advisory_xact_lock(hashtext(:k))",
        {"k": _key(STRUCTURAL_VARIANTS)},
    )
    await precompute.commit()

    monkeypatch.setattr(
        family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session("import lock")
    )
    inside = postgres.session("inside")
    async with hold_family_variant_writes(_FAMILY, samples=_SAMPLE_IDS):
        assert await try_lock_family_variant_writes(inside, _FAMILY, VARIANT_TYPES) is True  # type: ignore[arg-type]
    assert inside.held == [] and postgres.trace("inside") == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("change", "detail"),
    [
        ("sample deleted", "Sample not found"),
        ("sample renamed", "Sample not found"),
        ("family deleted", "Family not found"),
    ],
)
async def test_an_upload_that_waited_for_its_sample_or_family_to_go_writes_nothing(
    sv_store, change: str, detail: str
) -> None:
    postgres = _Postgres()
    store = sv_store([_record(_DEL, "sniffles", {"FATHER": "0/1", "MOTHER": "0/1"})], writers=1)
    stored = store.calls()
    # An admin's delete of the mother or the family, or the mother's rename, holds the family's locks.
    admin = postgres.session("admin")
    await lock_family_variant_writes(admin, _FAMILY, VARIANT_TYPES)  # type: ignore[arg-type]

    upload = asyncio.create_task(_sv_upload(postgres, "MOTHER", _sniffles_del("1/1")))
    await asyncio.sleep(0.05)
    assert not upload.done() and store.interleaving.reads == 0

    if change == "sample deleted":
        del postgres.samples[_FAMILY][_SAMPLES["MOTHER"]]
    elif change == "sample renamed":
        postgres.samples[_FAMILY][_SAMPLES["MOTHER"]] = "MOTHER2"
    else:
        del postgres.samples[_FAMILY]
    await admin.commit()

    with pytest.raises(HTTPException) as exc:
        await upload
    assert (exc.value.status_code, exc.value.detail) == (404, detail)
    # The upload reads nothing and writes nothing back for a family that no longer exists, or a
    # sample that no longer does under the ID its calls would be stored under.
    assert store.interleaving.reads == 0
    assert store.calls() == stored


def _write_package(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "family.ped").write_text(
        "FAM FATHER 0 0 1 1\nFAM MOTHER 0 0 2 1\nFAM PROBAND FATHER MOTHER 1 2\n", encoding="utf-8"
    )
    (root / "manifest.yaml").write_text(
        "schema_version: 1\nfamily_id: FAM\nped: family.ped\n", encoding="utf-8"
    )


@pytest.mark.asyncio
async def test_the_package_import_holds_the_familys_locks_from_its_snapshot_until_its_restore(
    sv_store, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    postgres = _Postgres()
    monkeypatch.setattr(
        family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session("import lock")
    )
    stored = [_record(_DEL, "sniffles", {"FATHER": "0/1"})]
    store = sv_store(stored, writers=1, postgres=postgres)
    import_running = asyncio.Event()

    async def upload_during_the_import() -> dict[str, Any]:
        # A request of its own, as the server runs it: not a task of the import.
        await import_running.wait()
        return await _sv_upload(postgres, "MOTHER", _sniffles_del("1/1"))

    upload = asyncio.create_task(upload_during_the_import())

    async def ensure_family(_session, **_kwargs):
        return _family_context(), False

    async def no_warnings(*_args, **_kwargs):
        return []

    def step(name: str, result: Any = None):
        async def record(*_args, **_kwargs):
            postgres.log.append(("storage", name))
            return result

        return record

    async def failing_dataset(_session, *, summary, **_kwargs):
        postgres.log.append(("storage", "dataset"))
        import_running.set()
        await asyncio.sleep(0.05)
        assert not upload.done() and store.interleaving.reads == 0
        raise RuntimeError("ClickHouse insert failed")

    async def restore(_snapshot):
        postgres.log.append(("storage", "restore"))
        store.rows = [StoredStructuralVariantRow(project_id="project-uuid", record=r) for r in copy.deepcopy(stored)]

    monkeypatch.setattr(settings, "family_import_roots", [str(tmp_path)])
    for name, fn in {
        "_ensure_family_from_ped": ensure_family,
        "_existing_package_entity_warnings": no_warnings,
        "_enabled_dataset_summaries": lambda _validation: [
            FamilyImportDatasetSummary(dataset_type="snv", status="valid")
        ],
        "_import_dataset": failing_dataset,
        "copy_variants_to_linked_projects": step("copy to linked projects", False),
        "record_interrupted_overwrites": no_interrupted_overwrites,
        "snapshot_family_postgres_state": step("snapshot", {"rows": []}),
        "snapshot_family_clickhouse_state": step("snapshot ClickHouse", object()),
        "restore_family_clickhouse_state": restore,
        "restore_family_postgres_state": step("restore Postgres"),
        "put_back_family_package_record": _nothing,
        "discard_family_clickhouse_snapshot": step("discard snapshot"),
    }.items():
        patch_import_modules(monkeypatch, name, fn)
    _write_package(tmp_path / "FAM")

    result = await family_package_import.execute_family_package_import(
        postgres.session("import"),  # type: ignore[arg-type]
        folder_path=tmp_path / "FAM",
        manifest_text=kept_manifest(tmp_path / "FAM"),
        project_id="project-uuid",
        dry_run=False,
        user=admin_user(),
        conflict_mode="overwrite",
    )
    await asyncio.wait_for(upload, timeout=1)

    assert result.error is not None and "snv" in result.error
    trace = postgres.trace("import lock", "upload MOTHER")
    assert trace[: trace.index("rewrite SVs") + 1] == [
        # The family's import lock first, from before the registration to the import's end.
        f"lock {family_variant_write_lock.family_import_lock_key('FAM')}",
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        # Each project of the family gets the callsets it lacks under the locks, before the
        # snapshot, so the restore keeps them.
        "copy to linked projects",
        "snapshot",
        "snapshot ClickHouse",
        "dataset",
        "restore",
        "restore Postgres",
        "discard snapshot",
        "rollback",
        "close",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
        "read SVs",
        "rewrite SVs",
    ]
    # The upload waits until the import's hold ends, so the restore does not undo the mother's
    # call.
    assert store.calls() == {("sniffles", _DEL): [{"FATHER": "0/1", "MOTHER": "1/1"}]}


@pytest.mark.asyncio
async def test_writers_inside_the_imports_hold_take_no_lock_of_their_own(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    monkeypatch.setattr(
        family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session("import lock")
    )
    loader = postgres.session("loader")
    hold_started = asyncio.Event()

    async def other_writer() -> None:
        # A request of its own, as the server runs it: not a task of the import.
        await hold_started.wait()
        await lock_family_variant_writes(postgres.session("other"), _FAMILY, [STRUCTURAL_VARIANTS])  # type: ignore[arg-type]

    other = asyncio.create_task(other_writer())

    async with hold_family_variant_writes(_FAMILY, samples=_SAMPLE_IDS):
        hold_started.set()
        # The import's own dataset loaders, on the import's session: nothing to wait for.
        await asyncio.wait_for(
            lock_family_variant_writes(loader, _FAMILY, VARIANT_TYPES, samples={_SAMPLES["MOTHER"]: "MOTHER"}),  # type: ignore[arg-type]
            timeout=1,
        )
        assert loader.held == []
        # Another family's writes are not the import's.
        await lock_family_variant_writes(loader, "other-family", [SMALL_VARIANTS])  # type: ignore[arg-type]
        assert loader.held == [_key(SMALL_VARIANTS, "other-family")]
        # Every other writer of the family waits for the import.
        await asyncio.sleep(0.05)
        assert not other.done()
        # A task the import starts inherits the hold only while the block lasts.
        block_ended = asyncio.Event()

        async def later_writer() -> None:
            await block_ended.wait()
            await lock_family_variant_writes(postgres.session("later"), _FAMILY, [SMALL_VARIANTS])  # type: ignore[arg-type]

        later = asyncio.create_task(later_writer())

    block_ended.set()
    await asyncio.wait_for(other, timeout=1)
    await asyncio.wait_for(later, timeout=1)
    trace = postgres.trace("import lock", "other", "later")
    released = trace.index("rollback")
    assert sorted(line for line in trace[released:] if line.startswith("lock")) == [
        f"lock {_key(SMALL_VARIANTS)}",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
    ]


@pytest.mark.asyncio
async def test_the_imports_hold_refuses_a_family_whose_sample_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    monkeypatch.setattr(
        family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session("import lock")
    )
    del postgres.samples[_FAMILY][_SAMPLES["MOTHER"]]

    with pytest.raises(HTTPException) as exc:
        async with hold_family_variant_writes(_FAMILY, samples=_SAMPLE_IDS):
            raise AssertionError("the import must not run")

    assert (exc.value.status_code, exc.value.detail) == (404, "Sample not found")
    for variant_type in VARIANT_TYPES:
        assert not postgres.lock(_key(variant_type)).locked()


@pytest.mark.asyncio
async def test_a_hold_inside_a_hold_of_the_same_family_takes_no_second_connection(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()
    connections: list[str] = []

    def sessionmaker():
        def open_session() -> _Session:
            connections.append("import lock")
            return postgres.session("import lock")

        return open_session

    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", sessionmaker)

    async with hold_family_variant_writes(_FAMILY):
        # A second connection would wait for the first one's locks, for ever.
        async with asyncio.timeout(1):
            async with hold_family_variant_writes(_FAMILY):
                pass

    assert connections == ["import lock"]


# --- One import of a family at a time ----------------------------------------
# Two analyses of one family (a monogenic and a conventional NIPT, each from a package of its own)
# imported by two workers: the second waits for the first from before its registration.


@pytest.mark.asyncio
async def test_a_second_import_of_a_family_waits_for_the_first_to_end(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    names = iter(["first import", "second import", "other family"])
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session(next(names)))
    first_holds, first_may_end = asyncio.Event(), asyncio.Event()
    told: list[str] = []
    events: list[str] = []

    async def first() -> None:
        async with hold_family_import("FAM1"):
            events.append("first registers")
            first_holds.set()
            await first_may_end.wait()
            events.append("first ends")

    async def second() -> None:
        await first_holds.wait()

        async def waiting() -> None:
            told.append("waiting")

        async with hold_family_import("FAM1", waiting=waiting):
            events.append("second registers")

    running = [asyncio.create_task(first()), asyncio.create_task(second())]
    await first_holds.wait()
    await asyncio.sleep(0.05)
    # The second import was told it waits, and has not begun.
    assert told == ["waiting"] and events == ["first registers"]
    # Another family's import does not wait.
    async with asyncio.timeout(1):
        async with hold_family_import("FAM2"):
            events.append("other family registers")
    first_may_end.set()
    await asyncio.wait_for(asyncio.gather(*running), timeout=1)
    assert events == ["first registers", "other family registers", "first ends", "second registers"]
    key = family_import_lock_key("FAM1")
    # The second import's try is refused, and it is granted the lock once the first's ends.
    assert [entry for entry in postgres.log if entry[0] in ("first import", "second import")] == [
        ("first import", "lock", key),
        ("second import", "lock refused", key),
        ("first import", "rollback"),
        ("first import", "close"),
        ("second import", "lock", key),
        ("second import", "rollback"),
        ("second import", "close"),
    ]
    assert not postgres.lock(key).locked()


@pytest.mark.asyncio
async def test_an_imports_hold_of_its_family_is_checked_as_its_variant_writes_are(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()
    held = postgres.session("import lock")

    async def connection_lost(_statement: Any, _params: Any = None) -> Any:
        raise ConnectionError("server closed the connection")

    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: held)
    with watch_family_variant_holds() as check:
        async with hold_family_import("FAM1"):
            await check()
            held.execute = connection_lost  # type: ignore[method-assign]
            with pytest.raises(VariantWriteHoldLost, match="import lock"):
                await check()


@pytest.mark.asyncio
async def test_an_imports_holds_are_checked_without_waiting_while_it_waits_for_another_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()
    held = postgres.session("import")
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: held)
    # Another writer of the family (an upload, a project copy) holds its variant-write locks.
    other = postgres.session("other writer")
    await lock_family_variant_writes(other, _FAMILY, VARIANT_TYPES)  # type: ignore[arg-type]
    holds_variant_writes, may_end = asyncio.Event(), asyncio.Event()

    async def connection_lost(_statement: Any, _params: Any = None) -> Any:
        raise ConnectionError("server closed the connection")

    with watch_family_variant_holds() as check:

        async def the_import() -> None:
            async with hold_family_import("FAM1"):
                async with hold_family_variant_writes(_FAMILY):
                    holds_variant_writes.set()
                    await may_end.wait()

        run = asyncio.create_task(the_import())
        await asyncio.sleep(0.05)
        assert not holds_variant_writes.is_set()
        # The import waits on its import lock's connection: the check answers, and takes the
        # wait for no lost connection.
        await asyncio.wait_for(check(), timeout=1)
        await other.rollback()
        await asyncio.wait_for(holds_variant_writes.wait(), timeout=1)
        # Once it holds the locks, the connection is checked again.
        held.execute = connection_lost  # type: ignore[method-assign]
        with pytest.raises(VariantWriteHoldLost, match="import lock"):
            await check()
        may_end.set()
        await asyncio.wait_for(run, timeout=1)


@pytest.mark.asyncio
async def test_a_hold_whose_connection_is_lost_keeps_the_blocks_outcome(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    postgres = _Postgres()
    lost = postgres.session("import lock")

    async def connection_lost() -> None:
        raise ConnectionError("server closed the connection")

    lost.rollback = connection_lost  # type: ignore[method-assign]
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: lost)

    with caplog.at_level("WARNING", logger=family_variant_write_lock.__name__):
        async with hold_family_variant_writes(_FAMILY):
            pass

    # The import that ran in the block is not failed after the fact; the lost connection
    # took its locks with it (here: the session's close).
    assert "Could not end the variant-write lock transaction" in caplog.text
    assert lost.held == []


# --- A hold whose connection is checked --------------------------------------
# A package import's hold lives on a connection of its own, and Postgres releases its locks
# with the connection, and an import that went on would write beside the next writer. The worker's
# heartbeat checks the hold from another task: SELECT 1 in the hold's transaction.


def _checked_session(postgres: _Postgres, statements: list[str], *, fail: Exception | None = None,
                     answer: asyncio.Event | None = None) -> _Session:
    """The hold's session, recording each SELECT 1 it runs; it raises ``fail`` for one,
    and answers one only once ``answer`` is set."""
    session = postgres.session("import lock")
    execute = session.execute

    async def checked(statement: Any, params: Any = None) -> _Result:
        if " ".join(str(statement).split()) == "SELECT 1":
            statements.append("check")
            if answer is not None:
                await answer.wait()
            if fail is not None:
                raise fail
            return _Result([(1,)])
        return await execute(statement, params)

    session.execute = checked  # type: ignore[method-assign]
    rollback = session.rollback

    async def recorded_rollback() -> None:
        statements.append("rollback")
        await rollback()

    session.rollback = recorded_rollback  # type: ignore[method-assign]
    return session


@pytest.mark.asyncio
async def test_a_watched_hold_answers_its_check_while_it_lasts(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    statements: list[str] = []
    session = _checked_session(postgres, statements)
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: session)
    inside, done = asyncio.Event(), asyncio.Event()

    async def import_run() -> None:
        async with hold_family_variant_writes(_FAMILY):
            inside.set()
            await done.wait()

    with watch_family_variant_holds() as check:
        run = asyncio.create_task(import_run())
    await check()  # no hold yet: nothing to check
    await asyncio.wait_for(inside.wait(), 1)
    await check()
    assert statements == ["check"]

    done.set()
    await asyncio.wait_for(run, 1)
    await check()  # the hold has ended: nothing more is checked
    assert statements == ["check", "rollback"]


@pytest.mark.asyncio
async def test_a_watched_hold_whose_connection_is_lost_fails_its_check(monkeypatch: pytest.MonkeyPatch) -> None:
    postgres = _Postgres()
    statements: list[str] = []
    session = _checked_session(postgres, statements, fail=ConnectionError("server closed the connection"))
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: session)
    inside, done = asyncio.Event(), asyncio.Event()

    async def import_run() -> None:
        async with hold_family_variant_writes(_FAMILY):
            inside.set()
            await done.wait()

    with watch_family_variant_holds() as check:
        run = asyncio.create_task(import_run())
    await asyncio.wait_for(inside.wait(), 1)
    with pytest.raises(VariantWriteHoldLost, match="variant-write locks was lost"):
        await check()
    done.set()
    await asyncio.wait_for(run, 1)


@pytest.mark.asyncio
async def test_a_hold_ends_after_a_check_in_flight(monkeypatch: pytest.MonkeyPatch) -> None:
    # One use of the hold's session at a time: the block's rollback waits for the check.
    postgres = _Postgres()
    statements: list[str] = []
    answer = asyncio.Event()
    session = _checked_session(postgres, statements, answer=answer)
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: session)
    inside, done = asyncio.Event(), asyncio.Event()

    async def import_run() -> None:
        async with hold_family_variant_writes(_FAMILY):
            inside.set()
            await done.wait()

    with watch_family_variant_holds() as check:
        run = asyncio.create_task(import_run())
    await asyncio.wait_for(inside.wait(), 1)
    checking = asyncio.create_task(check())
    await asyncio.sleep(0.01)
    done.set()
    await asyncio.sleep(0.01)
    assert statements == ["check"], "the rollback must wait for the check in flight"
    answer.set()
    await asyncio.wait_for(asyncio.gather(checking, run), 1)
    assert statements == ["check", "rollback"]


@pytest.mark.asyncio
async def test_a_check_waiting_behind_another_runs_nothing_on_a_hold_that_ended_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Two heartbeats' checks of one hold: the second waits for the first, and the block ends
    # while it waits. It finds the hold over and sends nothing on a connection being ended.
    postgres = _Postgres()
    statements: list[str] = []
    answer = asyncio.Event()
    session = _checked_session(postgres, statements, answer=answer)
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: session)
    inside, done = asyncio.Event(), asyncio.Event()

    async def import_run() -> None:
        async with hold_family_variant_writes(_FAMILY):
            inside.set()
            await done.wait()

    with watch_family_variant_holds() as check:
        run = asyncio.create_task(import_run())
    await asyncio.wait_for(inside.wait(), 1)
    first = asyncio.create_task(check())
    await asyncio.sleep(0.01)
    second = asyncio.create_task(check())
    await asyncio.sleep(0.01)
    done.set()
    await asyncio.sleep(0.01)
    assert statements == ["check"]
    answer.set()
    await asyncio.wait_for(asyncio.gather(first, second, run), 1)
    # One check, then the block's rollback: the second check ran no SELECT 1.
    assert statements == ["check", "rollback"]


@pytest.mark.asyncio
async def test_a_check_passes_over_a_hold_that_ended_while_it_checked_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A worker importing two families checks both holds in turn; the second import ends
    # while the first hold's check runs.
    postgres = _Postgres()
    statements: list[str] = []
    answer = asyncio.Event()
    sessions = iter(
        [_checked_session(postgres, statements, answer=answer), _checked_session(postgres, statements)]
    )
    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: next(sessions))
    first_inside, second_inside, second_done, first_done = (asyncio.Event() for _ in range(4))

    async def import_run(family_uuid: str, inside: asyncio.Event, done: asyncio.Event) -> None:
        async with hold_family_variant_writes(family_uuid):
            inside.set()
            await done.wait()

    with watch_family_variant_holds() as check:
        first = asyncio.create_task(import_run(_FAMILY, first_inside, first_done))
        await asyncio.wait_for(first_inside.wait(), 1)
        second = asyncio.create_task(import_run("other-family", second_inside, second_done))
    await asyncio.wait_for(second_inside.wait(), 1)
    checking = asyncio.create_task(check())
    await asyncio.sleep(0.01)
    second_done.set()
    await asyncio.wait_for(second, 1)
    answer.set()
    await asyncio.wait_for(checking, 1)
    # The first hold checked once; the second, ended, not at all (only its rollback).
    assert statements == ["check", "rollback"]
    first_done.set()
    await asyncio.wait_for(first, 1)
    assert statements == ["check", "rollback", "rollback"]


# --- The sign-out, the one reader that shares the locks -------------------------------

_SHARE_SQL = "SELECT pg_try_advisory_xact_lock_shared(hashtext(:k))"


@pytest.mark.asyncio
async def test_a_write_started_during_a_sign_out_waits_for_the_sign_out_to_end() -> None:
    postgres = _Postgres()
    share = family_variant_write_lock.try_share_family_variant_writes
    signout = postgres.session("sign-out")

    assert await share(signout, _FAMILY) is True  # type: ignore[arg-type]
    # Sign-outs do not keep each other out.
    other_signout = postgres.session("other sign-out")
    assert await share(other_signout, _FAMILY) is True  # type: ignore[arg-type]
    await other_signout.rollback()
    upload = asyncio.create_task(
        lock_family_variant_writes(postgres.session("upload"), _FAMILY, [STRUCTURAL_VARIANTS])  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.05)
    assert not upload.done(), "a write must not start while a sign-out reads the family"
    # Another family's writes are not held up.
    await asyncio.wait_for(
        lock_family_variant_writes(postgres.session("elsewhere"), "other-family", VARIANT_TYPES),  # type: ignore[arg-type]
        timeout=1,
    )

    await signout.commit()
    await asyncio.wait_for(upload, timeout=1)
    assert postgres.trace("sign-out", "upload") == [
        f"share {_key(SMALL_VARIANTS)}",
        f"share {_key(STRUCTURAL_VARIANTS)}",
        "commit",
        f"lock {_key(STRUCTURAL_VARIANTS)}",
    ]
    # Shared and without waiting, one statement per key, small variants first.
    assert [(sql, params["k"]) for sql, params in postgres.lock_statements if "shared" in sql] == [
        (_SHARE_SQL, _key(SMALL_VARIANTS)),
        (_SHARE_SQL, _key(STRUCTURAL_VARIANTS)),
    ] * 2


@pytest.mark.asyncio
async def test_a_sign_out_is_refused_while_the_import_holds_the_familys_locks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()
    monkeypatch.setattr(
        family_variant_write_lock, "get_postgres_sessionmaker", lambda: lambda: postgres.session("import lock")
    )
    share = family_variant_write_lock.try_share_family_variant_writes

    async with hold_family_variant_writes(_FAMILY):
        refused = postgres.session("sign-out")
        async with asyncio.timeout(1):  # refused at once, never waiting for the import
            assert await share(refused, _FAMILY) is False  # type: ignore[arg-type]
        await refused.rollback()

    after = postgres.session("sign-out after")
    assert await share(after, _FAMILY) is True  # type: ignore[arg-type]
    assert postgres.trace("sign-out", "sign-out after") == [
        f"share refused {_key(SMALL_VARIANTS)}",
        "rollback",
        f"share {_key(SMALL_VARIANTS)}",
        f"share {_key(STRUCTURAL_VARIANTS)}",
    ]


@pytest.mark.asyncio
async def test_a_sign_out_refused_on_one_lock_keeps_the_other_until_its_transaction_ends() -> None:
    postgres = _Postgres()
    share = family_variant_write_lock.try_share_family_variant_writes
    upload = postgres.session("SV upload")
    await lock_family_variant_writes(upload, _FAMILY, [STRUCTURAL_VARIANTS])  # type: ignore[arg-type]

    signout = postgres.session("sign-out")
    assert await share(signout, _FAMILY) is False  # type: ignore[arg-type]
    small = asyncio.create_task(
        lock_family_variant_writes(postgres.session("small upload"), _FAMILY, [SMALL_VARIANTS])  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.05)
    assert not small.done()
    await signout.rollback()  # the caller ends its transaction with the refusal
    await asyncio.wait_for(small, timeout=1)
    await upload.commit()
    assert postgres.trace("sign-out", "small upload") == [
        f"share {_key(SMALL_VARIANTS)}",
        f"share refused {_key(STRUCTURAL_VARIANTS)}",
        "rollback",
        f"lock {_key(SMALL_VARIANTS)}",
    ]


@pytest.mark.asyncio
async def test_nested_import_and_variant_holds_share_one_session_and_nowait_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    postgres = _Postgres()
    opened: list[str] = []

    def make_session():
        name = f"hold-{len(opened) + 1}"
        opened.append(name)
        return postgres.session(name)

    monkeypatch.setattr(family_variant_write_lock, "get_postgres_sessionmaker", lambda: make_session)

    import contextvars

    async with hold_family_import("FAM1"):
        async with hold_family_variant_writes(_FAMILY):
            # Both holds consolidated onto a single Postgres session.
            assert opened == ["hold-1"]
            # An independent interactive writer with nowait=True gets 409 immediately instead of blocking.
            interactive = postgres.session("interactive")
            other_ctx = contextvars.Context()

            async def _interactive_write() -> None:
                await lock_family_variant_writes(
                    interactive,  # type: ignore[arg-type]
                    _FAMILY,
                    [SMALL_VARIANTS],
                    nowait=True,
                )

            with pytest.raises(HTTPException) as refused:
                await asyncio.create_task(_interactive_write(), context=other_ctx)
            assert refused.value.status_code == 409
