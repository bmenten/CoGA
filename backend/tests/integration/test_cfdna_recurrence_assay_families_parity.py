"""The cfDNA recurrence count and the auto-seed read only the rows of the families that own the
assay's samples, and count exactly what a read of every family's rows counts — real Postgres
and ClickHouse.

``count_cfdna_recurrence`` (with ``_count_other_fathers``) and
``fetch_recurrent_artifact_candidates`` bind ``family_guid IN`` the families that own the
assay's cfDNA samples and fathers, resolved in Postgres (``sample_families``), and prune on the
``project_guid`` partitions those families' rows are stored under (``sample_family_projects``).
Each is read here as its service reads it: the count with the scope ``_recurrence_scope``
resolves, the auto-seed through its preview. The reference is each read without either bound:
every family's rows on the assembly, filtered by sample ID alone. Both read the same calls
because a sample ID is unique across families (Postgres refuses a second one) and a family's
rows hold calls of its own samples only.

Synthetic families of one assay panel and around it, each case the bounds could change:

- the index family, whose own calls never count in the recurrence count;
- a family stored under two projects (its rows written twice), counted once;
- a family linked to no project, whose rows are stored under ``unassigned``: counted, as the
  count of the assay's other cfDNA samples (``count_other_cfdna_samples``) counts its plasma;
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
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from backend.tests.integration._datastores import fresh_assembly, fresh_species, run_closing_stores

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


# family -> (projects it is linked to, [(sample, sex, metadata, role, active)], {variant: [call, ...]})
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
    # 2.5% beside the father's reference call: unexplained. Linked to no project.
    "NOPROJECT": (
        0,
        [("CFF", "female", _cfdna(_PANEL), "mother", True), ("FAF", "male", {}, "father", True)],
        {_SITE: [_plasma("CFF", [975, 25]), _ref("FAF")], _FATHERS_ONLY: [_het("FAF")]},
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


async def _seed_postgres() -> tuple[str, list[str], dict[str, str]]:
    """The assembly, two projects on it, and each family with its samples and members, linked
    to its first projects: the assembly's UUID, the projects' UUIDs and each family's UUID by
    name. A second sample under an ID another family holds is refused."""
    from backend.app.core.postgres import get_postgres_sessionmaker

    uuids: dict[str, str] = {}
    async with get_postgres_sessionmaker()() as session:
        species = await fresh_species(session, f"cfdna-parity-{_TAG}")
        assembly = await fresh_assembly(session, species, _ASSEMBLY)
        projects = [
            (
                await session.execute(
                    text(
                        "INSERT INTO projects (name, species_id, assembly_id) "
                        "VALUES (:n, CAST(:s AS uuid), CAST(:a AS uuid)) RETURNING id::text"
                    ),
                    {"n": f"cfdna-parity-{_TAG}-{index}", "s": species, "a": assembly},
                )
            ).scalar_one()
            for index in range(2)
        ]
        for name, (linked, members, _rows) in _FAMILIES.items():
            family = (
                await session.execute(
                    text("INSERT INTO families (family_id) VALUES (:f) RETURNING id::text"), {"f": _id(name)}
                )
            ).scalar_one()
            uuids[name] = family
            for project in projects[:linked]:
                await session.execute(
                    text(
                        "INSERT INTO family_projects (family_id, project_id) "
                        "VALUES (CAST(:f AS uuid), CAST(:p AS uuid))"
                    ),
                    {"f": family, "p": project},
                )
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
    return assembly, projects, uuids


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
    from backend.app.services.clickhouse_family_cfdna import count_cfdna_recurrence, count_other_cfdna_samples
    from backend.app.services.nipt_analysis import NiptQualityThresholds
    from backend.app.services.nipt_artifact_pg import (
        preview_auto_seed_nipt_artifacts,
        sample_families,
        sample_family_projects,
    )
    from backend.app.services.nipt_loading import _recurrence_scope

    assembly, projects, uuids = await _seed_postgres()
    await cvs.ensure_clickhouse_variant_tables(_ASSEMBLY)
    qc = NiptQualityThresholds()
    variant_ids = [_SITE, _FATHERS_ONLY]
    try:
        # One write per family, under the projects it is linked to, and its summaries, as each
        # family's import writes its callset.
        for name, (linked, _members, rows) in _FAMILIES.items():
            records = [_record(variant_id, calls) for variant_id, calls in rows.items()]
            await cvs.insert_small_variant_records(_ASSEMBLY, uuids[name], projects[:linked], records)
            await cvs.refresh_family_small_variant_summaries(_ASSEMBLY, uuids[name])
        excluded = {"index": uuids["INDEX"], "outside": uuids["TRIO"]}
        async with get_postgres_sessionmaker()() as session:
            # The scope the NIPT list's recurrence reads, with each family excluded.
            scopes = {
                label: await _recurrence_scope(
                    session, SimpleNamespace(assembly_name=_ASSEMBLY, family_uuid=exclude), _PANEL, qc
                )
                for label, exclude in excluded.items()
            }
            carriers = list(scopes["index"].carrier_samples)
            carrier_families = await sample_families(session, sample_ids=carriers)
            carrier_projects = await sample_family_projects(session, family_ids=carrier_families)
            preview = await preview_auto_seed_nipt_artifacts(
                session, assembly_id=assembly, assay_key=_PANEL, min_unexplained_samples=1
            )
        result: dict[str, Any] = {
            "uuids": uuids,
            "projects": projects,
            "carriers": carriers,
            "fathers": list(scopes["index"].father_samples),
            "families": list(scopes["index"].families),
            "project_ids": list(scopes["index"].project_ids),
            "carrier_families": carrier_families,
            "carrier_projects": carrier_projects,
        }
        for label, scope in scopes.items():
            # The count as the list makes it (nipt_loading._attach_recurrence).
            result[label] = {
                "new": await count_cfdna_recurrence(
                    _ASSEMBLY, variant_ids, carrier_samples=scope.carrier_samples, father_samples=scope.father_samples,
                    families=scope.families, exclude_family_uuid=scope.family_uuid, rules=scope.rules,
                    project_ids=scope.project_ids,
                ),
                "old": await _reference_count(
                    variant_ids, carriers=carriers, fathers=result["fathers"], exclude=excluded[label], rules=scope.rules
                ),
                "other_samples": await count_other_cfdna_samples(
                    _ASSEMBLY, carrier_samples=scope.carrier_samples, exclude_family_uuid=excluded[label]
                ),
            }
        result["candidates"] = {
            "new": [(item["variant_id"], item["recurrence_count"]) for item in preview["variants"]],
            "old": await _reference_candidates(carriers=carriers, rules=scopes["index"].rules),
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
    carriers = ("CFINDEX", "CFA", "CFB1", "CFB2", "CFC", "CFF", "CFD")
    assert run["carriers"] == sorted(_id(name) for name in carriers)
    # Not the former father, the other panel's father, the trio's or the father's own sample.
    assert run["fathers"] == sorted(_id(name) for name in ("FAINDEX", "FAA", "FAB", "FAF"))
    assay = ("INDEX", "TWOPROJECTS", "TWOPLASMAS", "NOFATHER", "NOPROJECT", "FORMERFATHER")
    assert run["families"] == run["carrier_families"] == sorted(uuids[name] for name in assay)
    # The partitions their rows are in: both projects, and unassigned for the family in none.
    assert run["project_ids"] == run["carrier_projects"] == sorted([*run["projects"], "unassigned"])


@pytest.mark.parametrize("excluded", ["index", "outside"])
def test_the_recurrence_count_equals_the_count_over_every_familys_rows(run, excluded: str) -> None:
    assert run[excluded]["new"] == run[excluded]["old"]


def test_the_recurrence_count_has_its_values(run) -> None:
    site = run["index"]["new"][_SITE]
    # CFA (once, though stored under two projects), CFB1, CFB2, CFC, CFF (in no project), CFD;
    # not the index plasma. Every other plasma of the assay carries the site: the carriers are
    # the other cfDNA samples the count is read against.
    assert site.carriers == run["index"]["other_samples"] == 6
    # CFB2 at 40%; CFA and CFD beside a father's het call (CFD's former father's, in its row);
    # CFB1 (3%), CFF (2.5%) and CFC (2%) unexplained, with the median of the three.
    assert (site.maternal, site.paternal_low_vaf, site.unexplained_low_vaf) == (1, 2, 3)
    assert site.unexplained_median_vaf == pytest.approx(0.025)
    # FAA, once; FAB's and FAF's calls at the site are reference.
    assert site.fathers == 1
    # FAA, FAB and FAF; not the index family's father, the former father, the other panel's,
    # the trio's, or FAB's own sample in a family of his own.
    fathers_only = run["index"]["new"][_FATHERS_ONLY]
    assert (fathers_only.fathers, fathers_only.carriers) == (3, 0)
    # With a family outside the assay excluded, the index family's plasma and father count too.
    outside = run["outside"]["new"]
    assert (outside[_SITE].carriers, outside[_SITE].unexplained_low_vaf, outside[_FATHERS_ONLY].fathers) == (7, 4, 4)
    assert run["outside"]["other_samples"] == 7


def test_the_artifact_candidates_equal_those_over_every_familys_rows(run) -> None:
    # Every family's plasma counts, the index family's among them: CFINDEX, CFB1, CFC and CFF.
    assert run["candidates"]["new"] == run["candidates"]["old"] == [(_SITE, 4)]
