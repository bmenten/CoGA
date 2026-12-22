"""The callset recurrence filter on real ClickHouse: the family search leaves out a variant that
more than ``max_callset_families`` other families carry in the same callset, unless the ClinVar
P/LP override keeps it (the owner's decisions of 2026-11-28).

The families are stored on an assembly of the test's own, so no other module's families count;
its tables are dropped afterwards. The searched family's calls are all Clair3's; the other
families' calls are Clair3's or GATK HaplotypeCaller's:

- ``RECURRENT``: two other families carry it in Clair3;
- ``OTHER_CALLSET``: two other families carry it, in HaplotypeCaller only;
- ``REFERENCE_ONLY``: two other families have a Clair3 row of it, a reference call (a RefCall);
- ``TWO_PROJECTS``: one other family carries it, stored under two projects;
- ``PATHOGENIC``: two other families carry it in Clair3; CoGA's ClinVar release holds it
  pathogenic;
- ``PRIVATE``: no other family has it.

The other families sit in projects the searched family is not in: every project counts.

A pregnancy's callset is the one it is kept for: the monogenic NIPT calls of every pregnancy
(``nipt_p…``) are one callset, ``nipt``, and the searched family's other pregnancy counts nothing.

The filter reads the other families' rows from the ``entries`` projection sorted by position and
allele (``callset_recurrence``): with families of more than a granule of rows around the searched
positions, the search's queries name the projection in ``system.query_log`` and read fewer rows
than the same search with projections turned off, which reads a granule of every such family.

Synthetic values only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke``
job sets it.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import uuid4

import pytest

from backend.tests.integration._datastores import drop_assembly_tables, run_closing_stores
from backend.tests.integration._query_log import measured, projections_read, read_rows
from backend.app.services import clickhouse_family_ranking
from backend.app.services import clickhouse_family_small_reads

pytestmark = pytest.mark.integration

_RELEASE = date(2026, 11, 22)
# ClickHouse's index_granularity, with which the tables are created: rows per granule.
_GRANULE = 8192
# Families written in SQL, each with two granules of Clair3 rows on chromosome 1 from position 7
# on, every 100 bases: the searched positions (1,000 to 6,000) lie in each one's first granule.
_FILL_FAMILIES = 4
_FILL_ROWS = 2 * _GRANULE
_PROBAND = "PROBAND"

RECURRENT = "1-1000-A-G"
OTHER_CALLSET = "1-2000-C-T"
REFERENCE_ONLY = "1-3000-G-A"
TWO_PROJECTS = "1-4000-T-C"
PATHOGENIC = "1-5000-A-T"
PRIVATE = "1-6000-G-C"
ALL = frozenset({RECURRENT, OTHER_CALLSET, REFERENCE_ONLY, TWO_PROJECTS, PATHOGENIC, PRIVATE})

# Each other family: its sample, the projects it is stored under, and its (variant, callset,
# genotype) rows.
_OTHER_FAMILIES: list[tuple[str, int, list[tuple[str, str, str]]]] = [
    (
        "OTHER1",
        2,
        [
            (RECURRENT, "clair3", "0/1"),
            (OTHER_CALLSET, "haplotypecaller", "0/1"),
            (REFERENCE_ONLY, "clair3", "0/0"),
            (TWO_PROJECTS, "clair3", "0/1"),
            (PATHOGENIC, "clair3", "1/1"),
        ],
    ),
    (
        "OTHER2",
        1,
        [
            (RECURRENT, "clair3", "1/1"),
            (OTHER_CALLSET, "haplotypecaller", "1/1"),
            (REFERENCE_ONLY, "clair3", "0/0"),
            (PATHOGENIC, "clair3", "0/1"),
        ],
    ),
]


def _record(variant_id: str, source: str, sample: str, gt: str) -> Any:
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    chrom, pos, ref, alt = variant_id.split("-")
    ad = [30, 0] if gt == "0/0" else [15, 15] if gt == "0/1" else [0, 30]
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=int(pos),
        end=int(pos),
        ref=ref,
        alt=alt,
        source=source,
        rsid=None,
        filters=[],
        gene_symbols=[],
        annotations=[],
        calls=[SmallVariantCall(sample=sample, gt=gt, gq=50, dp=30, af=[ad[1] / 30], ad=ad, ps=None)],
        qual=50.0,
    )


def _context(assembly: str, family_uuid: str, project: str) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id="RECURRENCE",
        project_ids=[project],
        sample_rows=[{"sample_id": _PROBAND, "role": "proband", "sex": "female", "clinical_status": "affected"}],
        sample_uuid_to_name={"uuid-proband": _PROBAND},
        sample_name_to_uuid={_PROBAND: "uuid-proband"},
        affected_sample_names=[_PROBAND],
        assembly_id=None,
        assembly_name=assembly,
    )


async def _fill_other_families(assembly: str) -> None:
    """``_FILL_FAMILIES`` families of a project of their own sharing one hash bucket,
    ``_FILL_ROWS`` rows each, written in SQL; then every partition of ``entries`` merged to
    one part, its projection rebuilt."""
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services.clickhouse_variant_ddl import FAMILY_BUCKET_PARTITION
    from backend.app.services.clickhouse_variant_ids import _small_table_name

    entries = _small_table_name(assembly, "entries")
    bucket_rows = await execute_clickhouse(
        f"SELECT family_guid FROM (SELECT concat('FILL', toString(number)) AS family_guid "
        f"FROM numbers(1000)) WHERE {FAMILY_BUCKET_PARTITION} = 0 LIMIT {_FILL_FAMILIES}"
    )
    fill_families = [str(row[0]) for row in bucket_rows]
    assert len(fill_families) == _FILL_FAMILIES
    await execute_clickhouse(
        f"INSERT INTO {entries} (key, variantId, project_guid, family_guid, xpos, chrom, pos, ref, alt, "
        "source, `calls.sampleId`, `calls.gt`, sign) "
        "SELECT cityHash64(p), concat('1-', toString(p), '-A-G'), %(project)s, f, 1000000000 + p, '1', p, "
        "'A', 'G', 'clair3', ['FILLSAMPLE'], ['0/1'], 1 "
        f"FROM (SELECT arrayElement(%(families)s, intDiv(number, {_FILL_ROWS}) + 1) AS f, "
        f"toUInt32(7 + 100 * modulo(number, {_FILL_ROWS})) AS p FROM numbers({_FILL_FAMILIES * _FILL_ROWS}))",
        {"project": str(uuid4()), "families": fill_families},
    )
    await execute_clickhouse(f"OPTIMIZE TABLE {entries} FINAL")


def test_the_search_leaves_out_what_other_families_carry_in_the_callset() -> None:
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.clinvar_release_store import ensure_clinvar_table, insert_clinvar_rows
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters
    from backend.tests.integration._clinvar_source import release_rows

    assembly = f"recurrence-{uuid4().hex[:8]}"
    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(assembly, family_uuid, project)

    async def kept(**values: Any) -> tuple[frozenset[str], int]:
        filters = SmallVariantQueryFilters(page=1, page_size=100, **{"uncounted_families": [], **values})
        rows = await clickhouse_family_small_reads._fetch_small_variant_rows(context, filters)
        count, _capped = await clickhouse_family_small_reads._count_small_variant_rows_bounded(context, filters)
        return frozenset(record.variant_id for record in rows), count

    async def _run() -> dict[str, Any]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(
                assembly, family_uuid, [project], [_record(variant, "clair3", _PROBAND, "0/1") for variant in ALL]
            )
            others = {sample: str(uuid4()) for sample, _projects, _rows in _OTHER_FAMILIES}
            for sample, projects, rows in _OTHER_FAMILIES:
                await insert_small_variant_records(
                    assembly,
                    others[sample],
                    [str(uuid4()) for _ in range(projects)],
                    [_record(variant, source, sample, gt) for variant, source, gt in rows],
                )
            await ensure_clinvar_table(assembly)
            await insert_clinvar_rows(assembly, _RELEASE, release_rows(assembly, {PATHOGENIC: "Pathogenic"}))
            answers = {
                "none": await kept(),
                "at most 2": await kept(max_callset_families=2),
                "at most 1": await kept(max_callset_families=1, clinvar_coga_release=_RELEASE),
                "at most 0": await kept(max_callset_families=0),
                "override": await kept(
                    max_callset_families=1, clinvar_pathogenic_override=True, clinvar_coga_release=_RELEASE
                ),
                "override without a release": await kept(max_callset_families=1, clinvar_pathogenic_override=True),
                "with a rare filter": await kept(max_callset_families=1, max_gnomad_af=0.01),
                "one is a control": await kept(max_callset_families=1, uncounted_families=[others["OTHER1"]]),
                "both are controls": await kept(max_callset_families=0, uncounted_families=list(others.values())),
            }
            await insert_small_variant_records(assembly, str(uuid4()), [str(uuid4())], [_record(PRIVATE, "clair3", "OTHER3", "0/1")])
            answers["private once carried"] = await kept(max_callset_families=0)
            return answers
        finally:
            await drop_assembly_tables(assembly)

    answers = run_closing_stores(_run)
    expected = {
        "none": ALL,
        "at most 2": ALL,
        # A reference call, or a call in another callset, carries nothing.
        "at most 1": ALL - {RECURRENT, PATHOGENIC},
        # A family under two projects counts once.
        "at most 0": ALL - {RECURRENT, PATHOGENIC, TWO_PROJECTS},
        "override": ALL - {RECURRENT},
        "override without a release": ALL - {RECURRENT, PATHOGENIC},
        "with a rare filter": ALL - {RECURRENT, PATHOGENIC},
        # Only a patient family counts (family_purpose).
        "one is a control": ALL,
        "both are controls": ALL,
        "private once carried": ALL - {RECURRENT, PATHOGENIC, TWO_PROJECTS, PRIVATE},
    }
    assert {name: answers[name][0] for name in expected} == expected
    # The count reads the same rows.
    assert {name: answers[name][1] for name in expected} == {name: len(ids) for name, ids in expected.items()}


def test_the_ranking_key_follows_the_family_and_the_other_families_finished_writes() -> None:
    """The prioritised ranking's cache key with the filter (``_ranked_small_variant_data_version``):
    another family's running import (begun, an insert batch written) leaves it, so the family's
    cached ranking stays served; that import's end (its summary refresh) moves it; a write of the
    family's own rows moves it as it begins, and until it ends each read is a key of its own.
    Without the filter the key is the family's own version alone."""
    from backend.app.services.clickhouse_variant_storage import (
        begin_family_small_variant_write,
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
        refresh_family_small_variant_summaries,
    )
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    assembly = f"rankkey-{uuid4().hex[:8]}"
    family_uuid, project = str(uuid4()), str(uuid4())
    other_family, other_project = str(uuid4()), str(uuid4())
    context = _context(assembly, family_uuid, project)
    recurrence = SmallVariantQueryFilters(page=1, page_size=100, max_callset_families=1)
    plain = SmallVariantQueryFilters(page=1, page_size=100)

    async def keys() -> tuple[str | None, str | None]:
        return (
            await clickhouse_family_ranking._ranked_small_variant_data_version(context, recurrence),
            await clickhouse_family_ranking._ranked_small_variant_data_version(context, plain),
        )

    async def _run() -> dict[str, tuple[str | None, str | None]]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(assembly, family_uuid, [project], [_record(PRIVATE, "clair3", _PROBAND, "0/1")])
            await refresh_family_small_variant_summaries(assembly, family_uuid)
            seen = {"start": await keys()}
            # Another family's import, part-way: begun, one insert batch written.
            await begin_family_small_variant_write(assembly, other_family)
            await insert_small_variant_records(assembly, other_family, [other_project], [_record(PRIVATE, "clair3", "OTHER1", "0/1")])
            seen["other family's batch"] = await keys()
            # It ends with the summary refresh.
            await refresh_family_small_variant_summaries(assembly, other_family)
            seen["other family's import ended"] = await keys()
            # A delete of the other family moves it too.
            await delete_family_small_variants(assembly, other_family)
            seen["other family deleted"] = await keys()
            # A write of the family's own rows moves its key before it ends, to a key of each read.
            await begin_family_small_variant_write(assembly, family_uuid)
            await insert_small_variant_records(assembly, family_uuid, [project], [_record(RECURRENT, "clair3", _PROBAND, "0/1")])
            seen["own batch"] = await keys()
            seen["own batch, read again"] = await keys()
            return seen
        finally:
            await drop_assembly_tables(assembly)

    seen = run_closing_stores(_run)
    assert seen["other family's batch"] == seen["start"]
    ended = seen["other family's import ended"]
    assert ended[0] != seen["start"][0]
    # Without the filter only the family's own rows count.
    assert ended[1] == seen["start"][1]
    assert seen["other family deleted"][0] != ended[0]
    assert seen["own batch"][0] != seen["other family deleted"][0]
    assert seen["own batch"][1] != seen["other family deleted"][1]
    assert all(again != read for again, read in zip(seen["own batch, read again"], seen["own batch"]))


def test_every_pregnancy_of_a_callset_is_read_as_one_callset() -> None:
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_package_records import suffixed_source
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    # Two other families carry IN_TWO in their own pregnancies; IN_ONE one other family and the
    # searched family's other pregnancy, which counts nothing.
    in_two, in_one = "1-1000-A-G", "1-2000-C-T"
    assembly = f"recurrence-{uuid4().hex[:8]}"
    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(assembly, family_uuid, project)
    own_pregnancy, other_pregnancy = suffixed_source("nipt", "PREGNANCY1"), suffixed_source("nipt", "PREGNANCY2")

    async def kept(maximum: int) -> frozenset[str]:
        filters = SmallVariantQueryFilters(
            page=1, page_size=100, max_callset_families=maximum, uncounted_families=[]
        )
        return frozenset(record.variant_id for record in await clickhouse_family_small_reads._fetch_small_variant_rows(context, filters))

    async def _run() -> dict[int, frozenset[str]]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(
                assembly,
                family_uuid,
                [project],
                [
                    _record(in_two, own_pregnancy, _PROBAND, "0/1"),
                    _record(in_one, own_pregnancy, _PROBAND, "0/1"),
                    _record(in_one, other_pregnancy, _PROBAND, "0/1"),
                ],
            )
            for index, variants in enumerate(([in_two, in_one], [in_two])):
                pregnancy = suffixed_source("nipt", f"OTHER-PREGNANCY{index}")
                await insert_small_variant_records(
                    assembly,
                    str(uuid4()),
                    [str(uuid4())],
                    [_record(variant, pregnancy, f"OTHER{index}", "0/1") for variant in variants],
                )
            return {maximum: await kept(maximum) for maximum in (2, 1, 0)}
        finally:
            await drop_assembly_tables(assembly)

    assert run_closing_stores(_run) == {
        2: frozenset({in_two, in_one}),
        1: frozenset({in_one}),
        0: frozenset(),
    }


def test_the_filter_reads_the_other_families_by_position_and_allele() -> None:
    from backend.app.services.clickhouse_variant_ddl import _SMALL_VARIANT_RECURRENCE_PROJECTION
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )
    from backend.app.services.family_variant_filters import SmallVariantQueryFilters

    assembly = f"recurrence-{uuid4().hex[:8]}"
    family_uuid, project = str(uuid4()), str(uuid4())
    context = _context(assembly, family_uuid, project)
    filters = SmallVariantQueryFilters(
        page=1, page_size=100, max_callset_families=1, uncounted_families=[]
    )
    run = uuid4().hex[:8]

    async def search() -> tuple[frozenset[str], int]:
        rows = await clickhouse_family_small_reads._fetch_small_variant_rows(context, filters)
        count, _capped = await clickhouse_family_small_reads._count_small_variant_rows_bounded(context, filters)
        return frozenset(record.variant_id for record in rows), count

    async def _run() -> tuple[dict[str, Any], dict[str, tuple[int, frozenset[str]]], str]:
        try:
            await ensure_clickhouse_variant_tables(assembly)
            await insert_small_variant_records(
                assembly,
                family_uuid,
                [project],
                [_record(variant, "clair3", _PROBAND, "0/1") for variant in (RECURRENT, PRIVATE)],
            )
            for sample in ("OTHER1", "OTHER2"):
                await insert_small_variant_records(
                    assembly, str(uuid4()), [str(uuid4())], [_record(RECURRENT, "clair3", sample, "0/1")]
                )
            await _fill_other_families(assembly)
            kept = {
                name: await measured(f"recurrence-{name}-{run}", search(), projections=name == "projection")
                for name in ("projection", "table")
            }
            reads = {
                name: (await read_rows(f"recurrence-{name}-{run}"), await projections_read(f"recurrence-{name}-{run}"))
                for name in kept
            }
            return kept, reads, f"{_small_table_name(assembly, 'entries')}.{_SMALL_VARIANT_RECURRENCE_PROJECTION}"
        finally:
            await drop_assembly_tables(assembly)

    kept, reads, projection = run_closing_stores(_run)
    # The same answer both ways: the two other families carry RECURRENT.
    assert kept == {"projection": (frozenset({PRIVATE}), 1), "table": (frozenset({PRIVATE}), 1)}
    (projection_rows, projections), (table_rows, table_projections) = reads["projection"], reads["table"]
    assert projection in projections
    assert not table_projections
    # From the table, each of the search's queries reads a granule of every filling family, each
    # of which holds the searched positions; from the projection, the one granule that holds them.
    assert projection_rows * _FILL_FAMILIES <= table_rows
