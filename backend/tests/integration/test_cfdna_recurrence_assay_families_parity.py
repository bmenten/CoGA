"""The cfDNA recurrence count and the auto-seed read only the rows of the families that own the
assay's samples, and count exactly what a read of every family's rows counts — real Postgres
and ClickHouse.

``count_cfdna_recurrence`` (with ``_count_other_fathers``) and
``fetch_recurrent_artifact_candidates`` bind ``family_guid IN`` the families that own the
assay's cfDNA samples and fathers, resolved in Postgres (``sample_families``). The reference
here is each read without that bound: every family's rows on the assembly, filtered by sample
ID alone. Both read the same calls because a sample ID is unique across families (Postgres
refuses a second one) and a family's rows hold calls of its own samples only.

Synthetic families of one assay panel and around it, each case the bound could change:

- the index family, whose own calls never count in the recurrence count;
- a family stored under two projects (its rows written twice), counted once;
- a family with two plasmas (two pregnancies) and one father, the father counted once;
- a family without a father's sample, and one whose only father is no longer active (his call
  still explains the plasma's in its row, but he is not one of the assay's fathers);
- a family whose plasma is of another panel, a trio without the NIPT assay, and the father of
  the two-plasma family sampled again in a family of his own under another sample ID: none of
  them counts.

The counts are compared field by field, with the index family excluded and with a family
outside the assay excluded, and pinned to their values so that the comparison is not one of two
empty answers. Synthetic IDs only. Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py).
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests.integration._datastores import run_closing_stores

pytestmark = pytest.mark.integration

_TAG = uuid4().hex[:8].upper()
_ASSEMBLY = f"CFDNAPARITY{_TAG}"
_PANEL = f"PARITY_{_TAG}"
_SITE = "7-1000-A-G"
_FATHERS_ONLY = "7-3000-G-T"

# (sample, gt, ad, metrics)
Call = tuple[str, str, list[int], dict[str, float]]


def _id(name: str) -> str:
    return f"{name}-{_TAG}"


def _plasma(name: str, ad: list[int]) -> Call:
    return (_id(name), "0/1", ad, {})


def _het(name: str) -> Call:
    return (_id(name), "0/1", [50, 50], {"TLOD": 80.0})


def _ref(name: str) -> Call:
    return (_id(name), "0/0", [50, 0], {"TLOD": 0.0})


def _cfdna(panel: str) -> dict[str, Any]:
    return {"assays": ["nipt_cfdna"], "assay_panels": {"monogenic_nipt": panel}}


# family -> (projects, [(sample, sex, metadata, role, active)], {variant: [call, ...]})
_FAMILIES: dict[str, tuple[int, list[tuple[str, str, dict[str, Any], str, bool]], dict[str, list[Call]]]] = {
    "INDEX": (
        1,
        [("CFINDEX", "female", _cfdna(_PANEL), "mother", True), ("FAINDEX", "male", {}, "father", True)],
        {_SITE: [_plasma("CFINDEX", [980, 20])], _FATHERS_ONLY: [_het("FAINDEX")]},
    ),
    # 10% beside the father's het call: his allele, in the fetus. Two projects, counted once.
    "TWOPROJECTS": (
        2,
        [("CFA", "female", _cfdna(_PANEL), "mother", True), ("FAA", "male", {}, "father", True)],
        {_SITE: [_plasma("CFA", [900, 100]), _het("FAA")], _FATHERS_ONLY: [_het("FAA")]},
    ),
    # Two pregnancies: 3% unexplained (the father's call is reference) and 40% maternal.
    "TWOPLASMAS": (
        1,
        [
            ("CFB1", "female", _cfdna(_PANEL), "mother", True),
            ("CFB2", "female", _cfdna(_PANEL), "mother", True),
            ("FAB", "male", {}, "father", True),
        ],
        {
            _SITE: [_plasma("CFB1", [970, 30]), _plasma("CFB2", [600, 400]), _ref("FAB")],
            _FATHERS_ONLY: [_het("FAB")],
        },
    ),
    # 2%, no father's sample: unexplained.
    "NOFATHER": (
        1,
        [("CFC", "female", _cfdna(_PANEL), "mother", True)],
        {_SITE: [_plasma("CFC", [980, 20])]},
    ),
    # 12% beside a former father's het call: explained in its row; he is not an assay father.
    "FORMERFATHER": (
        1,
        [("CFD", "female", _cfdna(_PANEL), "mother", True), ("FAD", "male", {}, "father", False)],
        {_SITE: [_plasma("CFD", [880, 120]), _het("FAD")], _FATHERS_ONLY: [_het("FAD")]},
    ),
    # Not of the assay: a plasma of another panel, a trio, the two-plasma family's father again.
    "OTHERPANEL": (
        1,
        [("CFE", "female", _cfdna("OTHER-PANEL"), "mother", True), ("FAE", "male", {}, "father", True)],
        {_SITE: [_plasma("CFE", [980, 20]), _het("FAE")], _FATHERS_ONLY: [_het("FAE")]},
    ),
    "TRIO": (
        1,
        [
            ("PROBANDW", "female", {}, "proband", True),
            ("MOTHERW", "female", {}, "mother", True),
            ("FATHERW", "male", {}, "father", True),
        ],
        {
            _SITE: [_plasma("PROBANDW", [10, 10]), _plasma("MOTHERW", [980, 20]), _het("FATHERW")],
            _FATHERS_ONLY: [_het("FATHERW")],
        },
    ),
    "FATHERAGAIN": (
        1,
        [("FABOWN", "male", {}, "proband", True)],
        {_SITE: [_het("FABOWN")], _FATHERS_ONLY: [_het("FABOWN")]},
    ),
}


def _record(variant_id: str, calls: list[Call]):
    from backend.app.services.variant_query_common import NIPT_SMALL_VARIANT_SOURCE
    from backend.app.services.clickhouse_variant_records import SmallVariantCall, SmallVariantRecord

    chrom, pos, ref, alt = variant_id.split("-")
    return SmallVariantRecord(
        variant_key=None, variant_id=variant_id, chr=chrom, start=int(pos), end=int(pos), ref=ref, alt=alt,
        source=NIPT_SMALL_VARIANT_SOURCE, rsid=None, filters=["PASS"], gene_symbols=[], annotations=[],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=ad, ps=None, metrics=metrics)
            for sample, gt, ad, metrics in calls
        ],
    )


async def _seed_postgres() -> dict[str, str]:
    """Each family with its samples and members; its UUID by name. A second sample under an ID
    another family holds is refused."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    uuids: dict[str, str] = {}
    async with get_postgres_sessionmaker()() as session:
        for name, (_projects, members, _rows) in _FAMILIES.items():
            family = (
                await session.execute(
                    text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": _id(name)}
                )
            ).scalar_one()
            uuids[name] = family
            for sample, sex, metadata, role, active in members:
                sample_uuid = (
                    await session.execute(
                        text(
                            "INSERT INTO samples (sample_id, family_id, sex, metadata) "
                            "VALUES (:s, CAST(:f AS uuid), :sex, CAST(:m AS jsonb)) RETURNING id::text"
                        ),
                        {"s": _id(sample), "f": family, "sex": sex, "m": json.dumps(metadata)},
                    )
                ).scalar_one()
                await session.execute(
                    text(
                        "INSERT INTO family_members (family_id, sample_id, role, active) "
                        "VALUES (CAST(:f AS uuid), CAST(:s AS uuid), :role, :active)"
                    ),
                    {"f": family, "s": sample_uuid, "role": role, "active": active},
                )
        await session.commit()
    async with get_postgres_sessionmaker()() as session:
        with pytest.raises(IntegrityError):
            await session.execute(
                text("INSERT INTO samples (sample_id, family_id, sex) VALUES (:s, CAST(:f AS uuid), 'male')"),
                {"s": _id("FAA"), "f": uuids["TRIO"]},
            )
        await session.rollback()
    return uuids


# The reference: each read over every family's rows on the assembly, by sample ID alone.


async def _reference_count(
    variant_ids: list[str], *, carriers: list[str], fathers: list[str], exclude: str, rules: Any
) -> dict[str, Any]:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services.clickhouse_family_cfdna import (
        _FATHER_CALLS,
        _UNEXPLAINED_LOW_VAF,
        CfdnaRecurrence,
        _cfdna_sample_calls,
        _father_carries,
    )
    from backend.app.services.clickhouse_variant_ids import _small_table_name

    entries = _small_table_name(_ASSEMBLY, "entries")
    params: dict[str, Any] = {
        "variant_ids": tuple(variant_ids),
        "carrier_ids": tuple(sorted(carriers)),
        "family_guid": exclude,
    }
    sample_calls = _cfdna_sample_calls(
        entries, "family_guid != %(family_guid)s AND variantId IN %(variant_ids)s", rules, params
    )
    rows = await execute_clickhouse(
        f"""
        SELECT variantId, count(),
               countIf(isNotNull(sample_vaf) AND sample_vaf >= %(maternal_vaf)s),
               countIf(isNotNull(sample_vaf) AND sample_vaf < %(maternal_vaf)s AND explained),
               countIf({_UNEXPLAINED_LOW_VAF}),
               medianExactIf(sample_vaf, {_UNEXPLAINED_LOW_VAF})
        FROM ({sample_calls})
        GROUP BY variantId
        """,
        params,
    )
    father_params = {**params, "father_ids": tuple(sorted(fathers))}
    father_carries = _father_carries(rules, father_params)
    father_rows = await execute_clickhouse(
        f"""
        SELECT variantId, uniqExact(family_guid)
        FROM {entries}
        WHERE sign = 1 AND family_guid != %(family_guid)s AND variantId IN %(variant_ids)s
          AND arrayExists((s, g, a, m, q, d) -> s IN %(father_ids)s AND {father_carries}, {_FATHER_CALLS})
        GROUP BY variantId
        """,
        father_params,
    )
    other_fathers = {str(variant_id): int(count) for variant_id, count in father_rows}
    counts = {
        str(variant_id): CfdnaRecurrence(
            carriers=int(carriers_), maternal=int(maternal), paternal_low_vaf=int(paternal),
            unexplained_low_vaf=int(unexplained),
            unexplained_median_vaf=None if median is None or median != median else float(median),
            fathers=other_fathers.pop(str(variant_id), 0),
        )
        for variant_id, carriers_, maternal, paternal, unexplained, median in rows
    }
    counts.update({variant_id: CfdnaRecurrence(fathers=count) for variant_id, count in other_fathers.items()})
    return counts


async def _reference_candidates(*, carriers: list[str], rules: Any) -> list[tuple[str, int]]:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.services.clickhouse_family_cfdna import (
        _UNEXPLAINED_LOW_VAF,
        _cfdna_sample_calls,
    )
    from backend.app.services.clickhouse_variant_ids import _small_table_name

    params: dict[str, Any] = {"carrier_ids": tuple(sorted(carriers)), "min_samples": 1}
    sample_calls = _cfdna_sample_calls(
        _small_table_name(_ASSEMBLY, "entries"),
        "NOT is_gnomad_gt_5_percent AND arrayExists(s -> s IN %(carrier_ids)s, `calls.sampleId`)",
        rules,
        params,
    )
    rows = await execute_clickhouse(
        f"""
        SELECT variantId, countIf({_UNEXPLAINED_LOW_VAF}) AS unexplained
        FROM ({sample_calls})
        GROUP BY variantId
        HAVING unexplained >= %(min_samples)s
        ORDER BY unexplained DESC, variantId
        """,
        params,
    )
    return [(str(variant_id), int(count)) for variant_id, count in rows]


async def _exercise() -> dict[str, Any]:
    from backend.app.core.clickhouse import execute_clickhouse
    from backend.app.core.config import settings
    from backend.app.core.postgres import get_postgres_sessionmaker
    from backend.app.services import clickhouse_variant_storage as cvs
    from backend.app.services.clickhouse_family_cfdna import (
        count_cfdna_recurrence,
        fetch_recurrent_artifact_candidates,
    )
    from backend.app.services.clinvar_coga import NO_CLINVAR_COGA
    from backend.app.services.nipt_analysis import NiptQualityThresholds
    from backend.app.services.nipt_artifact_pg import (
        assay_cfdna_carrier_samples,
        assay_father_samples,
        recurrence_rules,
        sample_families,
    )

    uuids = await _seed_postgres()
    await cvs.ensure_clickhouse_variant_tables(_ASSEMBLY)
    rules = recurrence_rules(NiptQualityThresholds())
    variant_ids = [_SITE, _FATHERS_ONLY]
    try:
        # One write per family, as each family's import writes its callset.
        for name, (projects, _members, rows) in _FAMILIES.items():
            records = [_record(variant_id, calls) for variant_id, calls in rows.items()]
            project_ids = [_id(f"PROJECT{index}") for index in range(projects)]
            await cvs.insert_small_variant_records(_ASSEMBLY, uuids[name], project_ids, records)
        async with get_postgres_sessionmaker()() as session:
            carriers = await assay_cfdna_carrier_samples(session, assay_key=_PANEL)
            fathers = await assay_father_samples(session, cfdna_samples=carriers)
            families = await sample_families(session, sample_ids=[*carriers, *fathers])
            carrier_families = await sample_families(session, sample_ids=carriers)
        result: dict[str, Any] = {
            "uuids": uuids,
            "carriers": carriers,
            "fathers": fathers,
            "families": families,
            "carrier_families": carrier_families,
        }
        for label, exclude in (("index", uuids["INDEX"]), ("outside", uuids["TRIO"])):
            result[label] = {
                "new": await count_cfdna_recurrence(
                    _ASSEMBLY, variant_ids, carrier_samples=carriers, father_samples=fathers,
                    families=families, exclude_family_uuid=exclude, rules=rules,
                ),
                "old": await _reference_count(
                    variant_ids, carriers=carriers, fathers=fathers, exclude=exclude, rules=rules
                ),
            }
        result["candidates"] = {
            "new": await fetch_recurrent_artifact_candidates(
                _ASSEMBLY, clinvar_coga=NO_CLINVAR_COGA, carrier_samples=carriers, families=carrier_families,
                rules=rules, min_unexplained_samples=1,
            ),
            "old": await _reference_candidates(carriers=carriers, rules=rules),
        }
        return result
    finally:
        database = settings.clickhouse_database
        for (name,) in await execute_clickhouse(
            "SELECT name FROM system.tables WHERE database = %(db)s AND name LIKE %(prefix)s",
            {"db": database, "prefix": f"{_ASSEMBLY}/%"},
        ):
            await execute_clickhouse(f"DROP TABLE IF EXISTS {database}.`{name}` SYNC")
        from backend.app.services import clickhouse_variant_ddl

        clickhouse_variant_ddl._ensured_variant_table_assemblies.discard(_ASSEMBLY)


@pytest.fixture(scope="module")
def run() -> dict[str, Any]:
    return run_closing_stores(_exercise, init_schema=True)


def test_the_families_read_are_those_that_own_the_assays_samples(run) -> None:
    uuids = run["uuids"]
    assert run["carriers"] == sorted(_id(name) for name in ("CFINDEX", "CFA", "CFB1", "CFB2", "CFC", "CFD"))
    # Not the former father, the other panel's father, the trio's or the father's own sample.
    assert run["fathers"] == sorted(_id(name) for name in ("FAINDEX", "FAA", "FAB"))
    assay = ("INDEX", "TWOPROJECTS", "TWOPLASMAS", "NOFATHER", "FORMERFATHER")
    assert run["families"] == run["carrier_families"] == sorted(uuids[name] for name in assay)


@pytest.mark.parametrize("excluded", ["index", "outside"])
def test_the_recurrence_count_equals_the_count_over_every_familys_rows(run, excluded: str) -> None:
    assert run[excluded]["new"] == run[excluded]["old"]


def test_the_recurrence_count_has_its_values(run) -> None:
    site = run["index"]["new"][_SITE]
    # CFA (once, though stored under two projects), CFB1, CFB2, CFC, CFD; not the index plasma.
    assert site.carriers == 5
    # CFB2 at 40%; CFA and CFD beside a father's het call (CFD's former father's, in its row);
    # CFB1 (3%) and CFC (2%) unexplained; the exact median of two is the upper one.
    assert (site.maternal, site.paternal_low_vaf, site.unexplained_low_vaf) == (1, 2, 2)
    assert site.unexplained_median_vaf == pytest.approx(0.03)
    # FAA, once; FAB's call at the site is reference.
    assert site.fathers == 1
    # FAA and FAB; not the index family's father, the former father, the other panel's, the
    # trio's, or FAB's own sample in a family of his own.
    fathers_only = run["index"]["new"][_FATHERS_ONLY]
    assert (fathers_only.fathers, fathers_only.carriers) == (2, 0)
    # With a family outside the assay excluded, the index family's plasma and father count too.
    outside = run["outside"]["new"]
    assert (outside[_SITE].carriers, outside[_SITE].unexplained_low_vaf, outside[_FATHERS_ONLY].fathers) == (6, 3, 3)


def test_the_artifact_candidates_equal_those_over_every_familys_rows(run) -> None:
    # Every family's plasma counts, the index family's among them: CFINDEX, CFB1 and CFC.
    assert run["candidates"]["new"] == run["candidates"]["old"] == [(_SITE, 3)]
