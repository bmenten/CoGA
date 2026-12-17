"""The family-scoped variant storage (``clickhouse_variant_storage``): the statements it sends
ClickHouse (unit, a fake of ClickHouse at the storage's ``_execute``).

- Setting an assembly's tables up only creates them, from their final definition;
  ``SNV_INDEL/entries`` holds each call's FILTER values and caller metrics, and a stored table
  without them is refused.
- The storage status (missing tables, running mutations), the assembly listing, ``OPTIMIZE``
  and the explicit, batched rebuild of the gene index.
- Counting: per family in one query, scoped to each family's projects; per sample, the
  non-reference calls; scoped to a callset source.
- Writing: an insert writes compact annotations, the gene index and the site QUAL, in chunks
  when large, and VEP's MANE Select and MANE Plus Clinical flags per transcript and per variant
  on every assembly; a variant whose shared rows are stored for its annotation set and rsID
  gets its ``entries`` rows alone, found in ``annotation_index`` by its sort key; each ``entries`` row holds its annotation rows' filtered values once each
  (``transcripts``, the annotations table's names and types); the family and sample summaries
  are rebuilt; a delete is scoped to its source, or clears every table without one, and is
  synchronous.
- Every small-variant mutation stamps a new family data version after it, so the
  prioritised-ranking cache never serves a ranking over changed variants; every SV insert and
  delete, a per-sample SV replace and a snapshot restore stamp a new SV data version (the SV to
  gene index of the "second hit" badge is keyed on it). A version is read as the token count
  and sum; every family's at once, none on an assembly whose tables were never made.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any, NamedTuple

import pytest

from backend.app.core import clickhouse as clickhouse_core
from backend.app.services import (
    clickhouse_variant_ddl,
    clickhouse_variant_maintenance,
    clickhouse_variant_project_copy,
    clickhouse_variant_storage as cvs,
)
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.clickhouse_variant_rows import ENTRY_TRANSCRIPT_FIELDS, SmallVariantRows, prepare_small_variants
from backend.app.services.genotypes import genotype_vocabulary
from backend.app.services.variant_annotation_parser import (
    AnnotationHeaderState,
    extract_small_variant_annotations,
    update_annotation_header_state,
)


class _Sent(NamedTuple):
    query: str
    params: dict[str, Any] | None
    data: Any


class _ClickHouse:
    """What the storage sends ClickHouse: every statement in ``sent``, as sent, and each
    assembly whose tables it set up first in ``ensured``. ``answer(query)`` gives the rows a
    statement reads (none by default)."""

    def __init__(self) -> None:
        self.sent: list[_Sent] = []
        self.ensured: list[str] = []
        self.answer: Callable[[str], Any] = lambda _query: []

    async def execute(
        self,
        query: str,
        params: dict[str, Any] | None = None,
        data: Any = None,
        *,
        retry: bool | None = None,
        query_settings: dict[str, Any] | None = None,
    ) -> Any:
        self.sent.append(_Sent(query, params, data))
        return self.answer(query)

    async def ensure(self, assembly_name: str) -> None:
        self.ensured.append(assembly_name)

    def statements(self) -> list[str]:
        """Each statement sent, its whitespace collapsed."""
        return [" ".join(sent.query.split()) for sent in self.sent]


@pytest.fixture
def clickhouse(monkeypatch: pytest.MonkeyPatch) -> _ClickHouse:
    """ClickHouse faked at the storage's edge, the assembly's tables taken as set up."""
    fake = _ClickHouse()
    for mod in (cvs, clickhouse_variant_ddl, clickhouse_variant_project_copy, clickhouse_variant_maintenance):
        monkeypatch.setattr(mod, "_execute", fake.execute)
    for mod in (cvs, clickhouse_variant_ddl, clickhouse_variant_project_copy, clickhouse_variant_maintenance):
        monkeypatch.setattr(mod, "ensure_clickhouse_variant_tables", fake.ensure)
    return fake


@pytest.fixture
def clickhouse_tables(monkeypatch: pytest.MonkeyPatch) -> _ClickHouse:
    """ClickHouse faked at the storage's edge, the tables set up as written: the process's
    "already set up" record emptied, so the setup runs."""
    fake = _ClickHouse()
    for mod in (cvs, clickhouse_variant_ddl, clickhouse_variant_project_copy, clickhouse_variant_maintenance):
        monkeypatch.setattr(mod, "_execute", fake.execute)
    monkeypatch.setattr(clickhouse_variant_ddl, "_ensured_variant_table_assemblies", set())
    return fake


def _only_grch38(clickhouse: _ClickHouse) -> None:
    assert clickhouse.ensured and set(clickhouse.ensured) == {"GRCh38"}


_SMALL_VERSION = "SNV_INDEL/family_data_version"
_SV_VERSION = "SV/family_data_version"


def _version_bumps(clickhouse: _ClickHouse, version_table: str, family_uuid: str = "fam-1") -> list[Any]:
    """The rows of each stamp of ``family_uuid``'s data version in ``version_table``."""
    return [
        sent.data
        for sent in clickhouse.sent
        if sent.query.startswith("INSERT INTO")
        and f"/{version_table}" in sent.query
        and sent.data
        and sent.data[0][0] == family_uuid
    ]


def _record(variant_id: str, *, source: str = "clair3", **fields: Any) -> SmallVariantRecord:
    chrom, pos, ref, alt = variant_id.split("-")
    values: dict[str, Any] = {
        "rsid": None,
        "filters": [],
        "gene_symbols": [],
        "annotations": [],
        "calls": [SmallVariantCall(sample="sample-1", gt="0/1", gq=None, dp=None, af=[], ad=[], ps=None)],
    }
    values.update(fields)
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=int(pos),
        end=int(pos),
        ref=ref,
        alt=alt,
        source=source,
        **values,
    )


# --- setting the tables up --------------------------------------------------------------


@pytest.mark.asyncio
async def test_ensure_variant_tables_only_creates_tables(clickhouse_tables: _ClickHouse) -> None:
    """Every database is created from zero, so ensuring an assembly's tables issues only
    CREATE TABLE statements: no read of the tables already there, no ALTER, DROP or
    materialized view."""
    clickhouse_tables.answer = lambda _query: None

    await cvs.ensure_clickhouse_variant_tables("GRCh38")

    ddl = clickhouse_tables.statements()
    assert ddl and all(q.startswith("CREATE TABLE IF NOT EXISTS") for q in ddl)
    created = {q.split("`")[1] for q in ddl}
    from backend.app.services import clickhouse_variant_ids

    expected = {name for _vt, _kind, name in clickhouse_variant_ids._expected_clickhouse_variant_tables("GRCh38")}
    assert expected <= created


@pytest.mark.asyncio
async def test_ensure_tables_creates_each_family_data_version_table(clickhouse_tables: _ClickHouse) -> None:
    await cvs.ensure_clickhouse_variant_tables("GRCh38")

    for version_table in ("SNV_INDEL/family_data_version", "SV/family_data_version"):
        ddl = [s for s in clickhouse_tables.statements() if f"GRCh38/{version_table}" in s]
        assert len(ddl) == 1, version_table
        # Plain MergeTree: rows must never collapse, or the (count, sum) fingerprint could
        # return to an earlier value.
        assert "CREATE TABLE IF NOT EXISTS" in ddl[0] and "ENGINE = MergeTree" in ddl[0]


@pytest.mark.asyncio
async def test_entries_hold_each_calls_filter_and_metrics(clickhouse_tables: _ClickHouse) -> None:
    # A one-sample VCF's FILTER and caller metrics (TLOD, ...) are its call's own and are
    # kept per call; a rewrite writes them back with every other column.
    await cvs.ensure_clickhouse_variant_tables("GRCh38")

    [create] = [s for s in clickhouse_tables.statements() if "CREATE TABLE" in s and "SNV_INDEL/entries`" in s]
    assert "`calls.filters` Array(Array(LowCardinality(String)))" in create
    assert "`calls.metrics` Array(Map(LowCardinality(String), Float32))" in create
    assert {"calls.filters", "calls.metrics"} <= set(cvs.SMALL_VARIANT_ENTRY_COLUMNS)


@pytest.mark.asyncio
async def test_two_setups_of_one_assembly_at_once_create_its_tables_once(
    clickhouse_tables: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Two requests of a fresh process: the second waits for the first's setup and then
    # finds the assembly ready, rather than creating every table again.
    async def slow(query: str, params: Any = None, data: Any = None) -> Any:
        await asyncio.sleep(0)
        return await clickhouse_tables.execute(query, params, data)

    monkeypatch.setattr(clickhouse_variant_ddl, "_execute", slow)

    await asyncio.gather(cvs.ensure_clickhouse_variant_tables("GRCh38"), cvs.ensure_clickhouse_variant_tables("GRCh38"))

    creates = [s for s in clickhouse_tables.statements() if s.startswith("CREATE TABLE")]
    assert creates and len(creates) == len(set(creates))
    assert "GRCh38" in clickhouse_variant_ddl._ensured_variant_table_assemblies
    # Ready: a later call sends nothing.
    sent = len(clickhouse_tables.sent)
    await cvs.ensure_clickhouse_variant_tables("GRCh38")
    assert len(clickhouse_tables.sent) == sent


# --- the storage's state and maintenance ------------------------------------------------


@pytest.mark.asyncio
async def test_list_clickhouse_variant_assemblies_dedupes_table_prefixes(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda _query: [
        ("GRCh38/SNV_INDEL/entries",),
        ("GRCh38/SV/entries",),
        ("GRCh37/SNV_INDEL/entries",),
    ]

    assemblies = await cvs.list_clickhouse_variant_assemblies()

    assert assemblies == ["GRCh37", "GRCh38"]
    assert all("FROM system.tables" in sent.query for sent in clickhouse.sent)


@pytest.mark.asyncio
async def test_get_clickhouse_variant_storage_status_reports_missing_tables_and_mutations(
    clickhouse: _ClickHouse,
) -> None:
    def answer(query: str) -> list[tuple[Any, ...]]:
        if "FROM system.tables" in query:
            return [
                ("GRCh38/SNV_INDEL/entries", "CollapsingMergeTree"),
                ("GRCh38/SNV_INDEL/variants/details", "ReplacingMergeTree"),
                ("GRCh38/SV/entries", "CollapsingMergeTree"),
            ]
        if "FROM system.parts" in query:
            return [
                ("GRCh38/SNV_INDEL/entries", 5000, 250_000),
                ("GRCh38/SNV_INDEL/variants/details", 5000, 175_000),
                ("GRCh38/SV/entries", 1200, 64_000),
            ]
        if "FROM system.mutations" in query:
            return [("GRCh38/SV/entries", 2)]
        raise AssertionError(f"Unexpected query: {query}")

    clickhouse.answer = answer

    status = await cvs.get_clickhouse_variant_storage_status("GRCh38")

    assert status["assembly_name"] == "GRCh38"
    assert status["health"] == "missing"
    # The small-variant tables (with the Variant Explorer's carrier summary and its
    # generations), the SV tables (with the cohort sites), each family-data-version table
    # (the interval tracks' included) and the interval-track table.
    assert status["expected_table_count"] == 17
    assert status["existing_table_count"] == 3
    assert status["small_variant_rows"] == 5000
    assert status["structural_variant_rows"] == 1200
    assert status["pending_mutations"] == 2
    assert "GRCh38/SNV_INDEL/variants/annotation_index" in status["missing_tables"]
    assert "GRCh38/SNV_INDEL/family_variant_summary" in status["missing_tables"]
    assert {
        "GRCh38/SNV_INDEL/family_data_version",
        "GRCh38/SV/family_data_version",
        "GRCh38/INTERVAL/entries",
        "GRCh38/INTERVAL/family_data_version",
    } <= set(status["missing_tables"])
    assert any(
        table["name"] == "GRCh38/SV/entries" and table["pending_mutations"] == 2 for table in status["tables"]
    )


@pytest.mark.asyncio
async def test_optimize_clickhouse_variant_tables_skips_materialized_views(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_status(assembly_name: str) -> dict[str, object]:
        return {"assembly_name": assembly_name, "health": "ready", "tables": []}

    monkeypatch.setattr(clickhouse_variant_maintenance, "get_clickhouse_variant_storage_status", fake_status)

    status = await cvs.optimize_clickhouse_variant_tables("GRCh38", final=True)

    assert status["assembly_name"] == "GRCh38"
    queries = [sent.query for sent in clickhouse.sent]
    assert len(queries) == 17
    assert all("OPTIMIZE TABLE" in query for query in queries)
    assert all("FINAL" in query for query in queries)
    assert not any("_mv" in query for query in queries)
    _only_grch38(clickhouse)

    # Without ``final`` the same tables, merged as ClickHouse sees fit.
    clickhouse.sent.clear()
    await cvs.optimize_clickhouse_variant_tables("GRCh38")
    assert [sent.query for sent in clickhouse.sent] == [query.removesuffix(" FINAL") for query in queries]


@pytest.mark.asyncio
async def test_rebuild_small_variant_gene_index_is_explicit_batched_maintenance(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The shadow table passes CHECK TABLE, as the client returns it.
    clickhouse.answer = lambda query: [[1]] if "check_query_single_value_result = 1" in query else []

    async def fake_status(assembly_name: str) -> dict[str, object]:
        return {"assembly_name": assembly_name, "health": "ready"}

    monkeypatch.setattr(clickhouse_variant_maintenance, "get_clickhouse_variant_storage_status", fake_status)

    status = await cvs.rebuild_small_variant_gene_index("GRCh38")

    assert status["assembly_name"] == "GRCh38"
    queries = [sent.query for sent in clickhouse.sent]
    joined = " ".join(queries)
    # The live gene_index is never TRUNCATEd (the old empty-window approach):
    # the index is rebuilt into a shadow table and atomically swapped in.
    assert not any(query.startswith("TRUNCATE") for query in queries)
    assert any("CREATE TABLE coga.`GRCh38/SNV_INDEL/variants/gene_index_rebuild`" in query for query in queries)
    assert any("INSERT INTO coga.`GRCh38/SNV_INDEL/variants/gene_index_rebuild`" in query for query in queries)
    assert "SELECT DISTINCT" in joined
    assert "arrayConcat(gene_symbols, gene_ids)" in joined
    # Validated (CHECK TABLE) before the atomic swap.
    assert any(query.strip().startswith("CHECK TABLE") for query in queries)
    assert any("EXCHANGE TABLES" in query for query in queries)
    _only_grch38(clickhouse)


# --- counting ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "count", [cvs.count_family_small_variants_by_sample, cvs.count_family_structural_variants_by_sample],
    ids=["small-variants", "structural-variants"],
)
async def test_a_count_by_sample_of_no_sample_sends_no_query(clickhouse: _ClickHouse, count: Any) -> None:
    assert await count("GRCh38", "family-1", sample_ids=["", "  "]) == {}
    assert clickhouse.sent == [] and clickhouse.ensured == []


@pytest.mark.asyncio
async def test_structural_variant_counts_are_scoped_to_their_source_and_projects(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda query: [("PROBAND", 3)] if "ARRAY JOIN" in query else [[5]]

    total = await cvs.count_family_structural_variants("GRCh38", "family-1", project_ids=["p1"], source="sniffles")
    by_sample = await cvs.count_family_structural_variants_by_sample(
        "GRCh38", "family-1", sample_ids=["PROBAND", "PROBAND"], project_ids=["p1"], source="sniffles"
    )

    assert (total, by_sample) == (5, {"PROBAND": 3})
    [(total_query, total_params, _), (sample_query, sample_params, _)] = clickhouse.sent
    for query in (total_query, sample_query):
        assert "sign = 1" in query
        assert "project_guid IN %(project_ids)s" in query and "source = %(source)s" in query
    assert total_params == {"family_guid": "family-1", "project_ids": ("p1",), "source": "sniffles"}
    assert sample_params == {
        "family_guid": "family-1",
        "sample_ids": ("PROBAND",),
        "project_ids": ("p1",),
        "source": "sniffles",
    }
    _only_grch38(clickhouse)


@pytest.mark.asyncio
async def test_the_samples_a_callset_holds_calls_of_are_read_from_its_stored_rows(clickhouse: _ClickHouse) -> None:
    # A per-sample upload without overwrite is refused for a sample whose calls its callset
    # already holds: it asks which samples those are, by sample id or by the uuid a call may
    # be stored under.
    clickhouse.answer = lambda _query: [("PROBAND",), ("uuid-mother",), ("",), (None,)]

    samples = await cvs.family_small_variant_call_samples("GRCh38", "family-1", source="mito")

    assert samples == {"PROBAND", "uuid-mother"}
    [(query, params, _data)] = clickhouse.sent
    query = " ".join(query.split())
    assert "SELECT DISTINCT sample_id FROM coga.`GRCh38/SNV_INDEL/entries`" in query
    assert "ARRAY JOIN `calls.sampleId` AS sample_id" in query
    assert "WHERE family_guid = %(family_guid)s AND sign = 1 AND source = %(source)s" in query
    assert params == {"family_guid": "family-1", "source": "mito"}
    _only_grch38(clickhouse)


@pytest.mark.asyncio
async def test_count_family_small_variants_by_sample_counts_non_reference_calls(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda _query: [("embryo-1", 7)]

    counts = await cvs.count_family_small_variants_by_sample(
        "GRCh38",
        "family-1",
        sample_ids=["embryo-1"],
        project_ids=["project-1"],
    )

    assert counts == {"embryo-1": 7}
    [(query, params, _data)] = clickhouse.sent
    assert "ARRAY JOIN `calls.sampleId` AS sample_id, `calls.gt` AS gt" in query
    assert params == {
        "family_guid": "family-1",
        "sample_ids": ("embryo-1",),
        "project_ids": ("project-1",),
        # Non-reference means "carries an ALT allele": a haploid "0" is not counted.
        "gt_alt": genotype_vocabulary("het", "hom_alt"),
    }
    _only_grch38(clickhouse)


@pytest.mark.asyncio
async def test_count_family_small_variants_scopes_to_source(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda _query: [[7]]

    count = await cvs.count_family_small_variants("GRCh38", "family-1", source="clair3")

    assert count == 7
    query, params, _data = clickhouse.sent[0]
    assert "source = %(source)s" in query
    assert params["source"] == "clair3"
    _only_grch38(clickhouse)


# --- writing small variants -------------------------------------------------------------


@pytest.mark.asyncio
async def test_insert_small_variant_records_uses_compact_annotations_and_gene_index(clickhouse: _ClickHouse) -> None:
    record = _record(
        "1-100-A-G",
        source="glimpse2",
        gene_symbols=["APC"],
        annotations=[{"gene": "APC", "gene_id": "ENSG00000134982", "impact": "HIGH"}],
    )

    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1", "project-2"], [record])

    annotation_query, annotation_data = next(
        (sent.query, sent.data)
        for sent in clickhouse.sent
        if "INSERT INTO coga.`GRCh38/SNV_INDEL/variants/annotations`" in sent.query
    )
    entry_data = next(sent.data for sent in clickhouse.sent if "INSERT INTO coga.`GRCh38/SNV_INDEL/entries`" in sent.query)
    gene_index_data = next(
        sent.data for sent in clickhouse.sent if "INSERT INTO coga.`GRCh38/SNV_INDEL/variants/gene_index`" in sent.query
    )

    assert "annotation_json" not in annotation_query
    assert annotation_data is not None
    assert len(annotation_data) == 1
    assert entry_data is not None
    assert len(entry_data) == 2
    assert gene_index_data is not None
    assert {row[4] for row in gene_index_data} == {"apc", "ensg00000134982"}
    _only_grch38(clickhouse)


@pytest.mark.asyncio
async def test_insert_small_variant_records_stores_site_qual(clickhouse: _ClickHouse) -> None:
    record = _record("1-100-A-G", gene_symbols=["APC"], qual=42.5)

    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1"], [record])

    entry_query, entry_data = next(
        (sent.query, sent.data) for sent in clickhouse.sent if "INSERT INTO coga.`GRCh38/SNV_INDEL/entries`" in sent.query
    )
    assert "`qual`" in entry_query
    assert entry_data is not None
    # qual is the variant-level column inserted immediately after `filters`.
    columns = cvs.SMALL_VARIANT_ENTRY_COLUMNS
    assert columns.index("qual") == columns.index("filters") + 1
    assert entry_data[0][columns.index("qual")] == pytest.approx(42.5)


@pytest.mark.asyncio
async def test_a_batch_writes_each_table_in_one_insert_and_bumps_nothing(clickhouse: _ClickHouse) -> None:
    records = [
        _record(f"1-{100 + index}-A-G", source="glimpse2", annotations=[{"gene": f"GENE{index}"}]) for index in range(3)
    ]

    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1"], records)

    inserts = [sent for sent in clickhouse.sent if sent.query.lstrip().startswith("INSERT INTO")]
    tables = [sent.query.split("`")[1].split("/", 1)[1] for sent in inserts]
    # The shared rows first, annotation_index last of them, then the family's rows; a batch is
    # part of a write its caller began and ends, so no data-version bump.
    assert tables == [
        "SNV_INDEL/variants/details",
        "SNV_INDEL/variants/annotations",
        "SNV_INDEL/variants/gene_index",
        "SNV_INDEL/variants/annotation_index",
        "SNV_INDEL/entries",
    ]
    assert all(len(sent.data) == 3 for sent in inserts)


def _variant_ids(rows: list[dict[str, object]]) -> list[object]:
    return sorted(row["variantId"] for row in rows)


@pytest.mark.asyncio
async def test_a_variant_whose_shared_rows_are_stored_gets_its_entries_rows_alone(clickhouse: _ClickHouse) -> None:
    # Stored: the first variant, with its annotation set and rsID. The second is not, and the
    # third is stored with another rsID: its rows hold this one, so they are written.
    records = [
        _record("1-100-A-G", annotations=_vep_annotations("G|missense_variant|MODERATE|GENE1|ENSG1|Transcript|ENST11|YES||")),
        _record("1-200-C-T", annotations=_vep_annotations("T|intron_variant|MODIFIER|GENE2|ENSG2|Transcript|ENST21|YES||")),
        _record("1-300-G-A", rsid="rs3"),
    ]
    stored, new, other_rsid = prepare_small_variants("GRCh38", records)
    clickhouse.answer = lambda query: (
        [stored.shared_rows, (other_rsid.key, other_rsid.annotation_set_hash, "rs-other")]
        if "variants/annotation_index" in query and query.lstrip().startswith("SELECT")
        else []
    )

    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1", "project-2"], records)

    for table in ("variants/details", "variants/annotations", "variants/annotation_index"):
        assert _variant_ids(_inserted_rows(clickhouse, table)) == ["1-200-C-T", "1-300-G-A"], table
    assert {row["variantId"] for row in _inserted_rows(clickhouse, "variants/gene_index")} == {"1-200-C-T"}
    # Every variant's family rows, in each project, on the annotation set the shared rows hold.
    entries = _inserted_rows(clickhouse, "SNV_INDEL/entries")
    assert _variant_ids(entries) == ["1-100-A-G", "1-100-A-G", "1-200-C-T", "1-200-C-T", "1-300-G-A", "1-300-G-A"]
    assert {(row["key"], row["annotationSetHash"]) for row in entries} == {
        (variant.key, variant.annotation_set_hash) for variant in (stored, new, other_rsid)
    }
    # A batch moves no data version: the write it belongs to does, when it begins and ends.
    assert _version_bumps(clickhouse, _SMALL_VERSION, "family-1") == []


@pytest.mark.asyncio
async def test_the_lookup_of_stored_shared_rows_reads_the_annotation_index_by_its_sort_key(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cvs, "_SHARED_ROWS_PER_LOOKUP", 2)
    records = [_record(variant_id) for variant_id in ("2-500-A-G", "1-300-C-T", "1-100-G-A")]

    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1"], records, annotation_version="vep-115")

    lookups = [sent for sent in clickhouse.sent if not sent.query.lstrip().startswith(("INSERT", "ALTER"))]
    lookups = [sent for sent in lookups if "variants/annotation_index" in sent.query]
    assert " ".join(lookups[0].query.split()) == (
        "SELECT key, annotationSetHash, rsid FROM coga.`GRCh38/SNV_INDEL/variants/annotation_index` "
        "WHERE annotation_version = %(annotation_version)s "
        "AND (chrom, pos, key, annotationSetHash) IN %(variants)s"
    )
    # The write's annotation version, and the variants in sort-key order, a few at a time.
    variants = {variant.variant_id: variant for variant in prepare_small_variants("GRCh38", records)}
    assert [sent.params for sent in lookups] == [
        {
            "annotation_version": "vep-115",
            "variants": tuple(
                (variants[variant_id].chrom, variants[variant_id].pos, variants[variant_id].key,
                 variants[variant_id].annotation_set_hash)
                for variant_id in ids
            ),
        }
        for ids in (("1-100-G-A", "1-300-C-T"), ("2-500-A-G",))
    ]


@pytest.mark.asyncio
async def test_an_insert_without_a_record_looks_nothing_up(clickhouse: _ClickHouse) -> None:
    await cvs.insert_small_variant_records("GRCh38", "family-1", ["project-1"], [])

    assert clickhouse.sent == []


@pytest.mark.asyncio
async def test_an_insert_of_no_rows_sends_no_statement(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[tuple[str, Any]] = []

    async def execute_clickhouse(query: str, payload: Any, **_kwargs: Any) -> list[Any]:
        sent.append((query, payload))
        return []

    monkeypatch.setattr(clickhouse_core, "execute_clickhouse", execute_clickhouse)

    assert await cvs._execute("INSERT INTO t (a) VALUES", data=[]) is None
    assert sent == []
    # Rows go as a list, a read with its parameters (none: an empty dict).
    await cvs._execute("INSERT INTO t (a) VALUES", data=((1,), (2,)))
    await cvs._execute("SELECT 1")
    assert sent == [("INSERT INTO t (a) VALUES", [(1,), (2,)]), ("SELECT 1", {})]


@pytest.mark.asyncio
async def test_a_replace_without_a_record_deletes_the_sources_calls_and_writes_none(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_rows_expected(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("no SV row is built without a record")

    monkeypatch.setattr(cvs, "_structural_variant_entry_rows", no_rows_expected)

    await cvs.replace_family_structural_variants("GRCh38", "fam-1", ["p1"], [], source="sniffles")

    assert not any(sent.query.startswith("INSERT INTO") and "/SV/entries" in sent.query for sent in clickhouse.sent)
    assert [sent.params for sent in clickhouse.sent if _synchronous_delete(sent.query)][0] == {
        "family_guid": "fam-1",
        "source": "sniffles",
    }
    assert len(_version_bumps(clickhouse, _SV_VERSION)) == 1


def _vep_annotations(*entries: str) -> list[dict[str, Any]]:
    """Annotations as the import parses them from a VEP ``CSQ`` with both MANE columns."""
    state = AnnotationHeaderState()
    update_annotation_header_state(
        state,
        '##INFO=<ID=CSQ,Number=.,Type=String,Description="Consequence annotations from Ensembl'
        " VEP. Format: Allele|Consequence|IMPACT|SYMBOL|Gene|Feature_type|Feature|CANONICAL"
        '|MANE_SELECT|MANE_PLUS_CLINICAL">',
    )
    return extract_small_variant_annotations({"CSQ": ",".join(entries)}, state)


def _inserted_rows(clickhouse: _ClickHouse, table: str) -> list[dict[str, object]]:
    """The rows written into ``table`` (``variants/annotations`` …), each as {column: value}."""
    query, data = next((sent.query, sent.data) for sent in clickhouse.sent if f"/{table}` (" in sent.query)
    columns = [column.strip().strip("`") for column in query.split("(", 1)[1].split(")", 1)[0].split(",")]
    return [dict(zip(columns, row, strict=True)) for row in data or []]


def _filtered_values(row: dict[str, object]) -> tuple[object, ...]:
    """A transcript's values the filters test, as a ``variants/annotations`` row holds them, in
    the order of ``ENTRY_TRANSCRIPT_FIELDS`` (lists as tuples, to compare)."""
    return tuple(
        tuple(value) if isinstance(value, list) else value
        for value in (row[name] for name, _type in ENTRY_TRANSCRIPT_FIELDS)
    )


@pytest.mark.asyncio
async def test_the_entries_transcripts_have_the_names_and_types_of_the_annotation_columns(
    clickhouse_tables: _ClickHouse,
) -> None:
    # The family search reads a per-transcript filter on a row's own transcripts with the
    # text it reads the shared table with (a.impact, a.gnomad_af, …): each field is the
    # annotations table's column of that name, of the same type, so a condition means the same
    # on both. They are compressed with ZSTD (36 B a row on a whole-genome trio, 49 B with LZ4).
    await cvs.ensure_clickhouse_variant_tables("GRCh38")

    statements = clickhouse_tables.statements()
    annotations = next(s for s in statements if "/SNV_INDEL/variants/annotations` (" in s)
    entries = next(s for s in statements if "/SNV_INDEL/entries` (" in s)
    for name, column_type in ENTRY_TRANSCRIPT_FIELDS:
        assert f"`{name}` {column_type}," in annotations
    fields = ", ".join(f"{name} {column_type}" for name, column_type in ENTRY_TRANSCRIPT_FIELDS)
    assert f"`transcripts` Array(Tuple({fields})) CODEC(ZSTD(1))," in entries
    assert "transcripts" in cvs.SMALL_VARIANT_ENTRY_COLUMNS


@pytest.mark.asyncio
async def test_an_entries_row_holds_its_annotation_rows_filtered_values_each_once(clickhouse: _ClickHouse) -> None:
    # A row's transcripts are its variant's annotations rows' filtered values: a filter holds on
    # one of them exactly when it holds on one of those rows. Two transcripts that differ in
    # their text alone (transcript, HGVS) are one tuple; a variant without an annotation holds
    # the empty annotation's, as the annotations table holds its row.
    await cvs.insert_small_variant_records(
        "GRCh38",
        "family-1",
        ["project-1", "project-2"],
        [
            _record(
                "1-100-A-G",
                annotations=_vep_annotations(
                    "G|missense_variant|MODERATE|GENE1|ENSG1|Transcript|ENST11|YES|NM_1.1|",
                    "G|intron_variant|MODIFIER|GENE1|ENSG1|Transcript|ENST12|||",
                    "G|intron_variant|MODIFIER|GENE1|ENSG1|Transcript|ENST13|||",
                ),
            ),
            _record("1-200-C-T"),
        ],
    )

    annotation_rows = _inserted_rows(clickhouse, "variants/annotations")
    entries = _inserted_rows(clickhouse, "SNV_INDEL/entries")
    assert len(entries) == 4  # one per variant and project
    for entry in entries:
        own = [row for row in annotation_rows if row["variantId"] == entry["variantId"]]
        assert own and all(row["annotationSetHash"] == entry["annotationSetHash"] for row in own)
        # Each transcript a mapping of its fields, the form the client reads them back in, so
        # that a rewrite writes stored and new rows alike.
        transcripts = entry["transcripts"]
        assert isinstance(transcripts, list)
        assert all(list(transcript) == [name for name, _type in ENTRY_TRANSCRIPT_FIELDS] for transcript in transcripts)
        assert [_filtered_values(transcript) for transcript in transcripts] == list(
            dict.fromkeys(_filtered_values(row) for row in own)
        )
    by_variant = {entry["variantId"]: entry["transcripts"] for entry in entries}
    assert len(by_variant["1-100-A-G"]) == 2  # type: ignore[arg-type]
    assert len(by_variant["1-200-C-T"]) == 1  # type: ignore[arg-type]
    assert by_variant["1-100-A-G"][0]["impact"] == "moderate"  # type: ignore[index]


@pytest.mark.asyncio
@pytest.mark.parametrize("assembly", ["GRCh38", "GRCh37", "T2T-CHM13v2.0"])
async def test_insert_small_variant_records_writes_both_mane_flags(clickhouse: _ClickHouse, assembly: str) -> None:
    # *MANE only* keeps a MANE Select or a MANE Plus Clinical transcript. The family
    # search reads each transcript's flags from the annotations, the Variant Explorer each
    # variant's from the annotation index; the import writes both, on every assembly, from
    # VEP's MANE_SELECT and MANE_PLUS_CLINICAL.
    await cvs.insert_small_variant_records(
        assembly,
        "family-1",
        ["project-1"],
        [
            # The variant's one MANE transcript is MANE Plus Clinical; the canonical one is not MANE.
            _record(
                "1-100-A-G",
                annotations=_vep_annotations(
                    "G|missense_variant|MODERATE|GENE1|ENSG1|Transcript|ENST11|||NM_PLUS1.1",
                    "G|intron_variant|MODIFIER|GENE1|ENSG1|Transcript|ENST12|YES||",
                ),
            ),
            _record(
                "1-200-C-T",
                annotations=_vep_annotations("T|missense_variant|MODERATE|GENE2|ENSG2|Transcript|ENST21|YES|NM_SELECT2.1|"),
            ),
            _record(
                "1-300-G-A",
                annotations=_vep_annotations("A|missense_variant|MODERATE|GENE3|ENSG3|Transcript|ENST31|YES||"),
            ),
        ],
    )

    assert clickhouse.ensured and set(clickhouse.ensured) == {assembly}
    transcripts = _inserted_rows(clickhouse, "variants/annotations")
    assert {row["transcript_id"]: (row["mane_select"], row["mane_plus_clinical"]) for row in transcripts} == {
        "ENST11": (False, True),
        "ENST12": (False, False),
        "ENST21": (True, False),
        "ENST31": (False, False),
    }
    index = _inserted_rows(clickhouse, "variants/annotation_index")
    assert {row["variantId"]: (row["has_mane_select"], row["has_mane_plus_clinical"]) for row in index} == {
        "1-100-A-G": (False, True),
        "1-200-C-T": (True, False),
        "1-300-G-A": (False, False),
    }


@pytest.mark.asyncio
async def test_refresh_family_small_variant_summaries_rebuilds_family_and_sample_counts(
    clickhouse: _ClickHouse,
) -> None:
    await cvs.refresh_family_small_variant_summaries("GRCh38", "family-1")

    # The last statement stamps the family's new data version, the refresh standing
    # for every re-insert and for the snapshot restore.
    *executed, bump = [(sent.query, sent.params) for sent in clickhouse.sent]
    assert "SNV_INDEL/family_data_version" in bump[0]
    assert len(executed) == 4
    assert "family_variant_summary" in executed[0][0]
    assert "DELETE WHERE family_guid = %(family_guid)s" in executed[0][0]
    assert "family_sample_variant_summary" in executed[1][0]
    assert "countDistinctIf(key, length(ref) = 1 AND length(alt) = 1)" in executed[2][0]
    # Per-project scoping: both summaries must group by project_guid so per-project
    # counts never aggregate across the projects a family belongs to.
    assert "GROUP BY family_guid, project_guid" in executed[2][0]
    assert "countDistinctIf(key, (gt IN %(gt_alt)s" in executed[3][0]
    assert "countDistinctIf(key, (gt IN %(gt_het)s" in executed[3][0]
    assert "countDistinctIf(key, (gt IN %(gt_hom)s" in executed[3][0]
    assert "GROUP BY family_guid, project_guid, sample_id" in executed[3][0]
    assert "project_guid" in executed[3][0]
    # The summary is a diagnostic count, so both rebuild queries exclude imputed
    # callsets (glimpse2/shapeit) — matching the live-fallback query and the default
    # per-family variant list. The delete queries stay unscoped by source.
    assert "lowerUTF8(source) NOT IN %(imputed_sources)s" in executed[2][0]
    assert "lowerUTF8(source) NOT IN %(imputed_sources)s" in executed[3][0]
    assert "lowerUTF8(source)" not in executed[0][0]
    assert all(params["family_guid"] == "family-1" for _query, params in executed)
    assert executed[2][1]["imputed_sources"] == ("glimpse2", "shapeit")
    _only_grch38(clickhouse)


def _synchronous_delete(query: str) -> bool:
    """An ``ALTER TABLE … DELETE`` that returns once the rows are gone (AGENTS.md, "Deletes
    are synchronous"): the ``entries`` readers filter ``sign = 1`` without ``FINAL``."""
    query = " ".join(query.split())
    return query.startswith("ALTER TABLE") and " DELETE WHERE " in query and query.endswith("SETTINGS mutations_sync = 1")


@pytest.mark.asyncio
async def test_delete_family_small_variants_scopes_entries_to_source(clickhouse: _ClickHouse) -> None:
    await cvs.delete_family_small_variants("GRCh38", "family-1", source="glimpse2")

    # Source-scoped: unsettled version mark first, then one DELETE of entries filtered by
    # source, then rebuilt summaries and settled version stamp.
    begin_bump, *executed, bump = clickhouse.sent
    assert begin_bump.query.startswith("INSERT INTO") and "SNV_INDEL/family_data_version" in begin_bump.query
    assert begin_bump.data[0][2] == 0
    assert bump.query.startswith("INSERT INTO") and "SNV_INDEL/family_data_version" in bump.query
    assert bump.data[0][0] == "family-1" and bump.data[0][2] == 1
    query, params, _data = executed[0]
    assert _synchronous_delete(query)
    assert "entries" in query
    assert "AND source = %(source)s" in query
    assert "family_variant_summary" not in query
    assert params == {"family_guid": "family-1", "source": "glimpse2"}
    refreshed = [sent.query for sent in executed[1:]]
    assert any("INSERT INTO" in sql and "family_variant_summary" in sql for sql in refreshed)
    assert any("INSERT INTO" in sql and "family_sample_variant_summary" in sql for sql in refreshed)
    _only_grch38(clickhouse)


@pytest.mark.asyncio
async def test_delete_family_small_variants_without_source_clears_all_tables(clickhouse: _ClickHouse) -> None:
    await cvs.delete_family_small_variants("GRCh38", "family-1")

    # Unscoped: marks unsettled first, clears entries and both summary tables, drops any
    # staged rows, then stamps the settled data version.
    begin_bump, *executed, staged, bump = clickhouse.sent
    assert begin_bump.query.startswith("INSERT INTO") and "SNV_INDEL/family_data_version" in begin_bump.query
    assert begin_bump.data[0][2] == 0
    assert bump.query.startswith("INSERT INTO") and "SNV_INDEL/family_data_version" in bump.query
    assert bump.data[0][0] == "family-1" and bump.data[0][2] == 1
    assert len(executed) == 3
    assert "entries" in executed[0].query
    assert "family_variant_summary" in executed[1].query
    assert "family_sample_variant_summary" in executed[2].query
    assert all(_synchronous_delete(sent.query) for sent in executed)
    assert all("source = %(source)s" not in sent.query for sent in executed)
    assert all(sent.params == {"family_guid": "family-1"} for sent in executed)
    assert staged.query.startswith("ALTER TABLE ")
    assert staged.query.endswith(".`GRCh38/SNV_INDEL/entries_staging` DROP PARTITION %(family_guid)s")
    assert staged.params == {"family_guid": "family-1"}


# --- the family data versions ----------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("source", [None, "needlr"])
async def test_structural_variant_delete_bumps_the_sv_data_version_last(clickhouse: _ClickHouse, source) -> None:
    # The SV→gene index (the small-variant "second hit" badge) is keyed on this version, so
    # an admin delete or the delete half of a per-sample upload must move it.
    await cvs.delete_family_structural_variants("GRCh38", "fam-1", source=source)

    assert len(_version_bumps(clickhouse, _SV_VERSION)) == 1
    assert _SV_VERSION in clickhouse.sent[-1].query
    assert any(_synchronous_delete(sent.query) for sent in clickhouse.sent[:-1])
    # The small-variant version is a different family of data and stays put.
    assert _version_bumps(clickhouse, _SMALL_VERSION) == []


@pytest.mark.asyncio
async def test_small_variant_summary_refresh_bumps_the_family_data_version(clickhouse: _ClickHouse) -> None:
    # The refresh follows every re-insert and the snapshot restore, so it stands for both.
    await cvs.refresh_family_small_variant_summaries("GRCh38", "fam-1")

    assert len(_version_bumps(clickhouse, _SMALL_VERSION)) == 1
    assert _SMALL_VERSION in clickhouse.sent[-1].query


@pytest.mark.asyncio
async def test_only_the_bump_that_ends_a_write_step_is_settled(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The start of a write in steps marks the family as being written; its insert batches
    # bump nothing; the refresh that ends it, and a whole-family delete, are settled: the
    # cohort's token reads only those.
    monkeypatch.setattr(cvs, "small_variant_rows", lambda *a, **k: SmallVariantRows([], [("row",)], [], [], []))
    await cvs.begin_family_small_variant_write("GRCh38", "fam-1")
    await cvs.insert_small_variant_records("GRCh38", "fam-1", ["p1"], [])
    await cvs.insert_small_variant_records("GRCh38", "fam-1", ["p1"], [])
    await cvs.refresh_family_small_variant_summaries("GRCh38", "fam-1")
    await cvs.delete_family_small_variants("GRCh38", "fam-1")

    # Each write/delete begins unsettled (0) and ends settled (1).
    assert [payload[0][2] for payload in _version_bumps(clickhouse, _SMALL_VERSION)] == [0, 1, 0, 1]


@pytest.mark.asyncio
async def test_a_write_takes_the_carrier_contribution_out_once_not_per_batch(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    detached: list[str] = []

    async def detach(_assembly: str, family: str) -> None:
        detached.append(family)

    monkeypatch.setattr(clickhouse_variant_ddl, "detach_family_variant_carriers", detach)
    monkeypatch.setattr(cvs, "small_variant_rows", lambda *a, **k: SmallVariantRows([], [("row",)], [], [], []))
    await cvs.begin_family_small_variant_write("GRCh38", "fam-1")
    for _batch in range(3):
        await cvs.insert_small_variant_records("GRCh38", "fam-1", ["p1"], [])

    assert detached == ["fam-1"]
    # Before the bump that marks the family as being written: the contribution is taken out
    # against the version it was computed from.
    assert _SMALL_VERSION in clickhouse.sent[0].query


@pytest.mark.asyncio
async def test_the_settled_version_reads_only_settled_bumps(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda _query: [(3, 42)]

    assert await cvs.get_assembly_small_variant_settled_version("GRCh38") == "3:42"
    (statement,) = clickhouse.statements()
    assert statement.endswith("SNV_INDEL/family_data_version` WHERE settled = 1")
    assert "family_guid" not in statement


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("insert", "row_builder", "no_entry", "an_entry", "version_table"),
    [
        (
            cvs.insert_structural_variant_records,
            "_structural_variant_entry_rows",
            ([], [], []),
            ([("detail",)], [("lookup",)], [("entry",)]),
            _SV_VERSION,
        ),
    ],
    ids=["structural-variants"],
)
async def test_an_insert_bumps_the_version_only_when_entries_were_written(
    clickhouse: _ClickHouse,
    monkeypatch: pytest.MonkeyPatch,
    insert: Any,
    row_builder: str,
    no_entry: tuple[Any, ...],
    an_entry: tuple[Any, ...],
    version_table: str,
) -> None:
    monkeypatch.setattr(cvs, row_builder, lambda *a, **k: no_entry)
    await insert("GRCh38", "fam-1", ["p1"], [])
    assert _version_bumps(clickhouse, version_table) == []

    monkeypatch.setattr(cvs, row_builder, lambda *a, **k: an_entry)
    await insert("GRCh38", "fam-1", ["p1"], [])
    assert len(_version_bumps(clickhouse, version_table)) == 1
    assert version_table in clickhouse.sent[-1].query


@pytest.mark.asyncio
@pytest.mark.parametrize("failing", ["SV/variants/details", "SV/key_lookup", "SV/entries", "SV/cohort_sites"])
async def test_an_sv_insert_that_fails_still_moves_the_sv_data_version(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    # A statement that fails may have stored its rows, and the ones before it did: a result
    # kept under the version before the insert is not served for the rows as they are now.
    monkeypatch.setattr(
        cvs, "_structural_variant_entry_rows", lambda *a, **k: ([("detail",)], [("lookup",)], [(7, "entry")])
    )

    def answer(query: str) -> Any:
        if query.lstrip().startswith("INSERT INTO") and f"{failing}`" in query:
            raise RuntimeError("the insert failed")
        return []

    clickhouse.answer = answer
    with pytest.raises(RuntimeError, match="the insert failed"):
        await cvs.insert_structural_variant_records("GRCh38", "fam-1", ["p1"], ["record"])

    assert len(_version_bumps(clickhouse, _SV_VERSION)) == 1
    assert _SV_VERSION in clickhouse.sent[-1].query


@pytest.mark.asyncio
async def test_each_bump_writes_a_fresh_random_token(clickhouse: _ClickHouse) -> None:
    await cvs.bump_family_small_variant_data_version("GRCh38", "fam-1")
    await cvs.bump_family_small_variant_data_version("GRCh38", "fam-1")

    tokens = [payload[0][1] for payload in _version_bumps(clickhouse, _SMALL_VERSION)]
    assert len(tokens) == 2 and tokens[0] != tokens[1]
    assert all(0 <= token < 2**63 for token in tokens)


@pytest.mark.asyncio
async def test_a_per_sample_sv_replace_moves_the_sv_data_version(
    clickhouse: _ClickHouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The per-sample SV upload (and the admin per-sample SV delete) rewrite the family's
    # SVs through replace_family_structural_variants.
    monkeypatch.setattr(
        cvs, "_structural_variant_entry_rows", lambda *a, **k: ([("detail",)], [("lookup",)], [("entry",)])
    )

    await cvs.replace_family_structural_variants("GRCh38", "fam-1", ["p1"], ["record"], source="sniffles")

    assert len(_version_bumps(clickhouse, _SV_VERSION)) == 2  # the delete, then the insert
    assert _SV_VERSION in clickhouse.sent[-1].query


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("read_version", "version_table"),
    [
        (cvs.get_family_small_variant_written_version, _SMALL_VERSION),
        (cvs.get_family_structural_variant_data_version, _SV_VERSION),
    ],
    ids=["small-variants-written", "structural-variants"],
)
@pytest.mark.parametrize(
    ("rows", "expected"),
    [([(3, 12345)], "3:12345"), ([(0, None)], "0:0"), ([], "0:0")],
    ids=["stamped", "no-token-sum", "no-row"],
)
async def test_a_family_data_version_is_the_token_count_and_sum(
    clickhouse: _ClickHouse, read_version: Any, version_table: str, rows: list[Any], expected: str
) -> None:
    clickhouse.answer = lambda _query: rows

    assert await read_version("GRCh38", "fam-1") == expected
    [(query, params, _data)] = clickhouse.sent
    query = " ".join(query.split())
    assert "SELECT count(), sum(token)" in query
    assert f"GRCh38/{version_table}" in query
    assert params == {"family_guid": "fam-1"}
    _only_grch38(clickhouse)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "expected"),
    [([(3, 12345, 1)], "3:12345"), ([(0, None, 0)], "0:0"), ([], "0:0")],
    ids=["settled", "never-written", "no-row"],
)
async def test_a_settled_family_reads_its_token_count_and_sum(
    clickhouse: _ClickHouse, rows: list[Any], expected: str
) -> None:
    clickhouse.answer = lambda _query: rows

    assert await cvs.get_family_small_variant_data_version("GRCh38", "fam-1") == expected
    assert await cvs.get_family_small_variant_data_version("GRCh38", "fam-1") == expected
    assert not cvs.small_variant_data_version_being_written(expected)
    query = clickhouse.statements()[0]
    # Whether the latest bump is the unsettled one that begins a write.
    assert "SELECT count(), sum(token), argMax(settled, (bumped_at, settled))" in query
    assert clickhouse.sent[0].params == {"family_guid": "fam-1"}


@pytest.mark.asyncio
async def test_a_family_being_written_reads_a_version_of_its_own_each_time(clickhouse: _ClickHouse) -> None:
    clickhouse.answer = lambda _query: [(3, 12345, 0)]

    first = await cvs.get_family_small_variant_data_version("GRCh38", "fam-1")
    second = await cvs.get_family_small_variant_data_version("GRCh38", "fam-1")

    assert first != second and first.startswith("3:12345") and second.startswith("3:12345")
    assert cvs.small_variant_data_version_being_written(first)
    assert cvs.small_variant_data_version_being_written(second)
    assert not cvs.small_variant_data_version_being_written(None)


@pytest.mark.asyncio
async def test_every_familys_version_is_read_at_once_and_none_before_the_tables_are_made(
    clickhouse: _ClickHouse,
) -> None:
    def answer(made: bool) -> Callable[[str], Any]:
        return lambda query: ([(1,)] if made else []) if "system.tables" in query else [("fam-1", 3, 12345), ("fam-2", 1, None)]

    clickhouse.answer = answer(made=False)
    assert await cvs.family_small_variant_written_versions("GRCh38") == {}
    [(_query, params, _data)] = clickhouse.sent
    assert params == {"database": clickhouse_variant_ddl.settings.clickhouse_database, "name": "GRCh38/SNV_INDEL/family_data_version"}

    clickhouse.sent.clear()
    clickhouse.answer = answer(made=True)
    assert await cvs.family_small_variant_written_versions("GRCh38") == {"fam-1": "3:12345", "fam-2": "1:0"}
    _tables, versions = clickhouse.statements()
    assert f"GRCh38/{_SMALL_VERSION}" in versions and versions.endswith("GROUP BY family_guid")
    assert clickhouse.ensured == []  # read, never made

    clickhouse.sent.clear()
    assert await cvs.family_small_variant_written_versions("GRCh38", ["fam-1"]) == {"fam-1": "3:12345", "fam-2": "1:0"}
    assert "WHERE family_guid IN %(families)s GROUP BY family_guid" in clickhouse.statements()[1]
    assert clickhouse.sent[1].params == {"families": ("fam-1",)}


@pytest.mark.asyncio
async def test_restoring_a_family_snapshot_moves_the_sv_and_interval_data_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    # A failed overwrite import rolls the family's SV and interval rows back by rewriting the
    # tables directly; an index built from the half-imported SVs in the meantime must not
    # survive, nor a result kept from its interval rows.
    from backend.app.services import clickhouse_family_snapshot as snapshot_module

    executed: list[str] = []
    sent_once: list[str] = []
    seen_settings: list[dict[str, object] | None] = []
    bumped: list[tuple[str, str]] = []

    async def fake_execute(query, params=None, *, retry=True, query_settings=None):
        executed.append(" ".join(query.split()))
        seen_settings.append(query_settings)
        if not retry:
            sent_once.append(executed[-1])
        if "FROM system.tables" in query:  # the restore's check: every backup table is there
            return [(name,) for name in params["names"]]
        return []

    async def fake_refresh(assembly_name, family_uuid):
        return None

    async def fake_bump(assembly_name, family_uuid):
        bumped.append((assembly_name, family_uuid))

    async def fake_interval_bump(assembly_name, family_uuids):
        bumped.extend((f"{assembly_name} intervals", family) for family in family_uuids)

    async def fake_begin(assembly_name, family_uuid):
        bumped.append((f"{assembly_name} begin", family_uuid))

    monkeypatch.setattr(snapshot_module, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(snapshot_module, "begin_family_small_variant_write", fake_begin)
    monkeypatch.setattr(snapshot_module, "refresh_family_small_variant_summaries", fake_refresh)
    monkeypatch.setattr(snapshot_module, "bump_family_structural_variant_data_version", fake_bump, raising=False)
    monkeypatch.setattr(snapshot_module, "bump_family_interval_data_version", fake_interval_bump)
    snapshot = snapshot_module.FamilyClickHouseSnapshot(
        assembly_name="GRCh38",
        family_uuid="fam-1",
        token="t",
        specs=snapshot_module._snapshot_specs("GRCh38", "t"),
    )
    await snapshot_module.restore_family_clickhouse_state(snapshot)
    assert bumped == [("GRCh38 begin", "fam-1"), ("GRCh38", "fam-1"), ("GRCh38 intervals", "fam-1")]
    # A re-insert whose answer was lost may have taken effect, and a second run would store
    # the family's rows twice: the re-inserts alone are sent without a retry.
    reinserts = [sql for sql in executed if sql.startswith("INSERT INTO")]
    assert len(reinserts) == len(snapshot_module._FAMILY_TABLE_RELS)
    assert sent_once == reinserts
    assert "SETTINGS optimize_on_insert = 0" in reinserts[0]
    for sql, q_settings in zip(executed, seen_settings, strict=True):
        if sql.startswith(("ALTER TABLE", "INSERT INTO")):
            assert q_settings == {"max_execution_time": snapshot_module.settings.clickhouse_snapshot_timeout_seconds}


@pytest.mark.asyncio
async def test_entries_table_partitions_by_project_and_family_bucket_and_stores_primary_gene(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statements: list[str] = []

    async def fake_execute(query: str, *_args, **_kwargs):
        statements.append(query)
        return []

    monkeypatch.setattr(clickhouse_variant_ddl, "_execute", fake_execute)
    clickhouse_variant_ddl._ensured_variant_table_assemblies.discard("GRCh38")
    try:
        await cvs.ensure_clickhouse_variant_tables("GRCh38")
    finally:
        clickhouse_variant_ddl._ensured_variant_table_assemblies.discard("GRCh38")

    entries_ddl = next(sql for sql in statements if "SNV_INDEL/entries`" in sql and "CREATE TABLE" in sql)
    assert "PARTITION BY (project_guid, modulo(cityHash64(family_guid), 32))" in entries_ddl
    assert "`primary_gene` LowCardinality(String)" in entries_ddl
    assert "`primary_gene_id` LowCardinality(String)" in entries_ddl
    assert "primary_gene" in cvs.SMALL_VARIANT_ENTRY_COLUMNS
    assert "primary_gene_id" in cvs.SMALL_VARIANT_ENTRY_COLUMNS
