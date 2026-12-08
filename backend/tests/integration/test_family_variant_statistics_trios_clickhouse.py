"""The variant summary's Mendelian tables of every trio, read at once, and the statistics kept,
against real ClickHouse.

The statistics count every trio of a family in one read of its rows. Each trio's table is held
to the reference below, one read per trio, on random genotypes (biallelic, multiallelic, phased
and missing calls) in two callsets, on autosomes and chrX, each row written for two projects:

* a trio (PROBAND, MOTHER, FATHER);
* a quad: two children of the same parents, two trios that share the parents;
* the quad with a member without calls (EMB1, a child of the same parents that no callset
  holds): its trio is named by the pedigree and has no table.

The statistics a worker process keeps are served again from equal inputs only: a re-import of
the family's variants (deleted, then written anew) and a pedigree edit each give the
statistics read afresh.

Synthetic data only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI
``smoke`` job sets it.
"""

from __future__ import annotations

import random
from collections import defaultdict
from typing import Any
from uuid import uuid4

import pytest

from backend.app.schemas import MendelianChromosomeOut, MendelianTrioOut
from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_ASSEMBLY = "GRCh38"
_GENOTYPES = ("0/0", "0/1", "1/0", "1/1", "0|1", "1|1", "./.", "1/2", "0")
_CHROMOSOMES = ("chr5", "chr6", "chr21", "chrX")
_ROLES = {"PROBAND": "proband", "SIB": "sibling", "EMB1": "sibling", "MOTHER": "mother", "FATHER": "father"}


def _records(rng: random.Random, samples: list[str], *, first_pos: int, sites: int) -> list[SmallVariantRecord]:
    records = []
    for index in range(sites):
        chrom = _CHROMOSOMES[index % len(_CHROMOSOMES)]
        pos = first_pos + 10 * index
        for source in ("deepvariant", "clair3"):
            if source == "clair3" and rng.random() < 0.4:
                continue
            calls = [
                SmallVariantCall(sample=sample, gt=rng.choice(_GENOTYPES), gq=99.0, dp=30, af=[0.5], ad=[15, 15], ps=None, filters=[])
                for sample in samples
            ]
            records.append(
                SmallVariantRecord(
                    variant_key=None, variant_id=f"{chrom}-{pos}-A-G", chr=chrom, start=pos, end=pos, ref="A", alt="G",
                    source=source, rsid=None, filters=["PASS"], gene_symbols=[], annotations=[], calls=calls, qual=50.0,
                )
            )
    return records


def _context(family_uuid: str, samples: list[str], *, children: list[str], father: str | None = "FATHER") -> FamilyMetadataContext:
    parents = [("MOTHER", "mother"), *([(father, "father")] if father else [])]
    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id=f"FAM-{family_uuid[:8]}",
        project_ids=[],
        sample_rows=[{"sample_id": sample, "role": _ROLES[sample], "sex": ""} for sample in samples],
        sample_uuid_to_name={sample: sample for sample in samples},
        sample_name_to_uuid={sample: sample for sample in samples},
        affected_sample_names=[],
        assembly_id=str(uuid4()),
        assembly_name=_ASSEMBLY,
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": child, "role_a": role}
            for child in children
            for parent, role in parents
        ],
    )


async def _reference_tables(context: FamilyMetadataContext, entries: str, child: str, father: str, mother: str) -> list[MendelianTrioOut]:
    """One trio's Mendelian table, read for that trio alone: each row's three dosages, the
    rule of ``mendelian_class``."""
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services import family_variant_statistics as statistics
    from backend.app.services.data_scope import chromosome_aliases, normalize_chromosome

    params: dict[str, Any] = {
        "child_ids": (child,),
        "father_ids": (father,),
        "mother_ids": (mother,),
        "dosage_0": statistics._DOSAGE_GENOTYPES[0],
        "dosage_1": statistics._DOSAGE_GENOTYPES[1],
        "dosage_2": statistics._DOSAGE_GENOTYPES[2],
        "autosomes": tuple(alias for chrom in statistics._AUTOSOMES for alias in chromosome_aliases(chrom)),
    }
    where = statistics._family_where(context, params, alias="e")
    where.append("e.chrom IN %(autosomes)s")

    def dosage(ids: str) -> str:
        genotype = f"arrayElement(e.calls.gt, arrayFirstIndex(stored -> stored IN %({ids})s, e.calls.sampleId))"
        return f"multiIf({genotype} IN %(dosage_0)s, 0, {genotype} IN %(dosage_1)s, 1, {genotype} IN %(dosage_2)s, 2, -1)"

    opposite_father = "((f = 0 AND c = 2) OR (f = 2 AND c = 0))"
    opposite_mother = "((m = 0 AND c = 2) OR (m = 2 AND c = 0))"
    neither_het = "(c = 1 AND ((f = 0 AND m = 0) OR (f = 2 AND m = 2)))"
    rows = await execute_clickhouse(
        f"""
        SELECT source, chrom, uniqExact(key),
            uniqExactIf(key, {opposite_father} AND NOT {opposite_mother}),
            uniqExactIf(key, {opposite_mother} AND NOT {opposite_father}),
            uniqExactIf(key, ({opposite_father} AND {opposite_mother}) OR {neither_het})
        FROM (
            SELECT e.key AS key, e.source AS source, e.chrom AS chrom,
                {dosage('child_ids')} AS c, {dosage('father_ids')} AS f, {dosage('mother_ids')} AS m
            FROM {entries} AS e
            WHERE {' AND '.join(where)}
        )
        WHERE c >= 0 AND f >= 0 AND m >= 0 AND (c + f + m) > 0
        GROUP BY source, chrom
        """,
        params,
    )
    by_source: dict[str, list[MendelianChromosomeOut]] = defaultdict(list)
    for source, chrom, sites, not_father, not_mother, neither in rows:
        by_source[str(source)].append(
            MendelianChromosomeOut(
                chrom=normalize_chromosome(str(chrom)), sites=int(sites), not_from_father=int(not_father),
                not_from_mother=int(not_mother), from_neither=int(neither),
            )
        )
    return [
        MendelianTrioOut(
            child=child, father=father, mother=mother, source=source,
            chromosomes=sorted(chromosomes, key=lambda row: statistics._chromosome_sort_key(row.chrom)),
        )
        for source, chromosomes in sorted(by_source.items())
    ]


@pytest.mark.parametrize(
    ("called", "members", "children"),
    [
        (["PROBAND", "MOTHER", "FATHER"], ["PROBAND", "MOTHER", "FATHER"], ["PROBAND"]),
        (["PROBAND", "SIB", "MOTHER", "FATHER"], ["PROBAND", "SIB", "MOTHER", "FATHER"], ["PROBAND", "SIB"]),
        (["PROBAND", "SIB", "MOTHER", "FATHER"], ["PROBAND", "SIB", "EMB1", "MOTHER", "FATHER"], ["PROBAND", "SIB", "EMB1"]),
    ],
    ids=["trio", "quad", "member-without-calls"],
)
def test_every_trio_counted_at_once_matches_each_trio_read_alone(called: list[str], members: list[str], children: list[str]) -> None:
    from backend.app.services import family_variant_statistics as statistics
    from backend.app.services.clickhouse_variant_ids import _small_table_name
    from backend.app.services.clickhouse_variant_storage import (
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )

    rng = random.Random(f"{20261208}-{len(members)}")
    records = _records(rng, called, first_pos=40_000_001, sites=400)

    async def _run() -> Any:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        family = str(uuid4())
        # Each row written for two projects: the family read in both holds every row twice.
        await insert_small_variant_records(_ASSEMBLY, family, [str(uuid4()), str(uuid4())], records)
        context = _context(family, members, children=children)
        entries = _small_table_name(_ASSEMBLY, "entries")
        trios = statistics.family_trios(context)
        at_once = await statistics._mendelian_trios(context, entries, trios)
        alone = [table for trio in trios for table in await _reference_tables(context, entries, *trio)]
        statistics._KEPT_STATISTICS.clear()
        served = await statistics.get_family_small_variant_statistics(context)
        return trios, at_once, alone, served

    trios, at_once, alone, served = run_closing_stores(_run, init_schema=True)

    assert [trio[0] for trio in trios] == children
    assert at_once == alone
    assert {(table.child, table.source) for table in at_once} == {(child, source) for child in children if child in called for source in ("clair3", "deepvariant")}
    # Every table counts sites, some inconsistent, on autosomes only.
    assert all(row.sites and row.chrom != "X" for table in at_once for row in table.chromosomes)
    assert sum(row.from_neither for table in at_once for row in table.chromosomes) > 0
    # The statistics serve the tables of the called children: EMB1 has none.
    assert served.trios == [table for table in alone if table.child in called]


def test_kept_statistics_are_read_afresh_after_a_reimport_and_a_pedigree_edit() -> None:
    from backend.app.services import family_variant_statistics as statistics
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_small_variants,
        ensure_clickhouse_variant_tables,
        insert_small_variant_records,
    )

    samples = ["PROBAND", "SIB", "MOTHER", "FATHER"]
    rng = random.Random(20261209)
    first = _records(rng, samples, first_pos=41_000_001, sites=120)
    second = _records(rng, samples, first_pos=41_000_001, sites=200)

    async def _fresh(context: FamilyMetadataContext) -> Any:
        statistics._KEPT_STATISTICS.clear()
        return await statistics.get_family_small_variant_statistics(context)

    async def _run() -> dict[str, Any]:
        await ensure_clickhouse_variant_tables(_ASSEMBLY)
        family, project = str(uuid4()), str(uuid4())
        quad = _context(family, samples, children=["PROBAND", "SIB"])
        await insert_small_variant_records(_ASSEMBLY, family, [project], first)
        statistics._KEPT_STATISTICS.clear()
        seen: dict[str, Any] = {"first": await statistics.get_family_small_variant_statistics(quad)}
        seen["kept"] = await statistics.get_family_small_variant_statistics(quad)
        # A re-import: the family's variants deleted, then written anew.
        await delete_family_small_variants(_ASSEMBLY, family)
        await insert_small_variant_records(_ASSEMBLY, family, [project], second)
        seen["reimported"] = await statistics.get_family_small_variant_statistics(quad)
        seen["reimported_fresh"] = await _fresh(quad)
        # A pedigree edit: FATHER is no longer SIB's father.
        edited = _context(family, samples, children=["PROBAND", "SIB"])
        edited.relationship_rows = [
            row for row in edited.relationship_rows if not (row["sample_id_b"] == "SIB" and row["sample_id_a"] == "FATHER")
        ]
        seen["edited"] = await statistics.get_family_small_variant_statistics(edited)
        seen["edited_fresh"] = await _fresh(edited)
        return seen

    seen = run_closing_stores(_run, init_schema=True)

    assert seen["kept"] == seen["first"]
    assert seen["reimported"] == seen["reimported_fresh"]
    assert seen["reimported"].total_variants > seen["first"].total_variants
    assert {trio.child for trio in seen["reimported"].trios} == {"PROBAND", "SIB"}
    assert seen["edited"] == seen["edited_fresh"]
    assert {trio.child for trio in seen["edited"].trios} == {"PROBAND"}
