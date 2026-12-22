"""What the variant carrier summary is compared against, and when to compare it again.

The summary (``variant_carrier_summary``) holds each family's contribution as computed from the
family's *state*: its projects on the assembly, the samples it shows, the persons among them
another family shows too, the person each sample is, and its data version. The reconciler and
the Variant Explorer compare every family's state now (*desired*) with the generation of its
contribution the summary holds (*applied*, read from the marker rows and the generations'
records).

**The fingerprint.** Every worker round and every Explorer request needs that comparison. It is
kept per assembly with a *fingerprint* of everything it was read from, and read again only when
a fresh fingerprint differs. The fingerprint is two statements:

* Postgres: a digest of every row the desired states are computed from: the families' links to
  the projects of the assembly, the active members of those families (by sample ID) and their
  active same-individual links.
* ClickHouse: a digest of each family's data version (the count and sum of its tokens), a
  digest of the marker sums (the generations the summary holds), and whether the summary was
  asked to be emptied.

A digest hashes the input rows themselves, not a version marker the writers bump, so no writer
can forget to move it: a change of any of those rows, by whichever path, moves it. The whole
comparison reads each input with its digest in one statement, so the comparison kept is the one
its digests describe, whatever changed between the statements. A generation's record
(``carrier_generations``) is written before its marker and is not changed or deleted while the
marker is in, so the marker digest covers the records too.
"""

from __future__ import annotations

from collections.abc import Awaitable, Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from .clickhouse_variant_ids import _small_table_name, family_data_version
from .family_purpose import COUNTED_FAMILY
from .same_individual import SAME_INDIVIDUAL_LINK, person_of

CARRIERS_SUFFIX = "carriers"
GENERATIONS_SUFFIX = "carrier_generations"
DATA_VERSION_NEVER_WRITTEN = "0:0"
# The marker rows' place in the table: no variant has key 0 (keys are 64-bit hashes).
MARKER_ROWS = "c.xpos = 0 AND c.key = 0"


def carriers_table(assembly_name: str) -> str:
    return _small_table_name(assembly_name, CARRIERS_SUFFIX)


def generations_table(assembly_name: str) -> str:
    return _small_table_name(assembly_name, GENERATIONS_SUFFIX)


@dataclass(frozen=True, slots=True)
class FamilyCarrierState:
    """A family as its contribution reads it: the projects it is linked to on the assembly
    (sorted), the sample IDs of the members it shows (sorted), the persons among them another
    family of the assembly shows too (by person, sorted), its data version
    (``get_family_small_variant_written_version``), and the person each shown sample linked as the
    same individual as another is (``persons``, sorted ``(sample, person)`` pairs).

    A person is named by the first of their sample IDs (``same_individual.person_of``), over the
    same-individual links of every family of the assembly: a person sampled twice counts once."""

    projects: tuple[str, ...]
    shown_samples: tuple[str, ...]
    shared_samples: tuple[str, ...]
    data_version: str
    persons: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class Generation:
    """A generation of a family's contribution: its id, the state it was computed from, and
    the project whose copy of the rows it read ('' when the family had none)."""

    generation: int
    state: FamilyCarrierState
    source_project: str


class CarrierSummaryInconsistent(RuntimeError):
    """A family's contribution cannot be taken out exactly: the table holds more than one
    generation of it, or its rows changed while it was in."""


# The generations the summary holds by family, or why they cannot be read.
Applied = Mapping[str, Generation] | CarrierSummaryInconsistent


@dataclass(frozen=True, slots=True)
class CarrierComparison:
    """The two sides of the comparison: each family's state now (``desired``), and the
    generation of its contribution the summary holds (``applied``), or why that cannot be read
    (the summary's markers are inconsistent); and whether the summary was asked to be emptied."""

    desired: Mapping[str, FamilyCarrierState]
    applied: Applied
    rebuild_requested: bool


# --------------------------------------------------------------------------- #
# Desired: the families' state in Postgres and their data versions            #
# --------------------------------------------------------------------------- #

# The rows the desired states are computed from, as ``inputs (kind, first, second)``: each link
# of a patient family (``family_purpose``: no other counts) to a project of the assembly, each
# active member of those families (family, sample ID), and each active same-individual link of those
# families (two sample IDs).
_POSTGRES_INPUTS = f"""
    WITH linked AS (
        SELECT fp.family_id, fp.project_id
        FROM family_projects fp
        JOIN families f ON f.id = fp.family_id
        JOIN projects p ON p.id = fp.project_id
        WHERE p.assembly_id = CAST(:assembly_id AS uuid) AND {COUNTED_FAMILY}
    ),
    inputs (kind, first, second) AS (
        SELECT 'project', family_id::text, project_id::text FROM linked
        UNION ALL
        SELECT 'member', fm.family_id::text, s.sample_id
        FROM family_members fm
        JOIN samples s ON s.id = fm.sample_id
        WHERE fm.active AND fm.family_id IN (SELECT family_id FROM linked)
        UNION ALL
        SELECT 'same_individual', sa.sample_id, sb.sample_id
        FROM family_relationships fr
        JOIN samples sa ON sa.id = fr.sample_id_a
        JOIN samples sb ON sb.id = fr.sample_id_b
        WHERE fr.active
          AND fr.relationship_type = :same_individual
          AND fr.family_id IN (SELECT family_id FROM linked)
    )
"""
# The digest of ``inputs``: its rows, sorted, as JSON (which tells every row and value apart).
_POSTGRES_DIGEST = """
    md5(coalesce(json_agg(json_build_array(kind, first, second)
                          ORDER BY kind, first COLLATE "C", second COLLATE "C")::text, ''))
"""

_DesiredState = tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[tuple[str, str], ...]]


def _inputs_params(assembly_id: str) -> dict[str, Any]:
    return {"assembly_id": assembly_id, "same_individual": SAME_INDIVIDUAL_LINK}


async def _postgres_inputs(session: AsyncSession, assembly_id: str) -> tuple[str, list[tuple[str, str, str]]]:
    """The ``inputs`` rows and their digest, read together in one statement."""
    row = (
        await session.execute(
            text(
                f"""
                {_POSTGRES_INPUTS}
                SELECT {_POSTGRES_DIGEST}, array_agg(kind), array_agg(first), array_agg(second)
                FROM inputs
                """
            ),
            _inputs_params(assembly_id),
        )
    ).one()
    digest, kinds, firsts, seconds = row
    return str(digest), list(zip(kinds or (), firsts or (), seconds or ()))


def _sorted_unique(values: Iterable[Any]) -> tuple[str, ...]:
    return tuple(sorted({str(value) for value in values if str(value or "").strip()}))


def _desired_from(inputs: Iterable[tuple[str, str, str]]) -> dict[str, _DesiredState]:
    """Per family linked to a project of the assembly: its projects on the assembly, the
    sample IDs of its active members (the samples the family page shows,
    ``build_family_metadata_context``), the persons among them another family of the assembly
    shows too, and the person each of them linked as the same individual as another sample is
    (``FamilyCarrierState``), from the ``inputs`` rows."""
    linked: dict[str, set[str]] = {}
    shown: dict[str, set[str]] = {}
    links: list[tuple[str, str]] = []
    for kind, first, second in inputs:
        if kind == "project":
            linked.setdefault(first, set()).add(second)
        elif kind == "member":
            shown.setdefault(first, set()).add(second)
        else:
            links.append((first, second))
    person = person_of(links)
    showing: dict[str, set[str]] = {}
    for family, samples in shown.items():
        for sample in samples:
            showing.setdefault(person.get(sample, sample), set()).add(family)
    shared = {key for key, families in showing.items() if len(families) > 1}
    states: dict[str, _DesiredState] = {}
    for family, projects_of in linked.items():
        samples = shown.get(family, set())
        states[family] = (
            _sorted_unique(projects_of),
            _sorted_unique(samples),
            _sorted_unique(person.get(sample, sample) for sample in samples if person.get(sample, sample) in shared),
            tuple(sorted((sample, person[sample]) for sample in samples if person.get(sample, sample) != sample)),
        )
    return states


async def _desired_states(
    session: AsyncSession, assembly_id: str, family_uuids: Collection[str] | None = None
) -> dict[str, _DesiredState]:
    """:func:`_desired_from` of the assembly's ``inputs``; with ``family_uuids``, those
    families alone (their shared persons and persons still read over every family)."""
    _digest, inputs = await _postgres_inputs(session, assembly_id)
    states = _desired_from(inputs)
    if family_uuids is None:
        return states
    wanted = set(family_uuids)
    return {family: state for family, state in states.items() if family in wanted}


async def same_individual_links(session: AsyncSession, assembly_id: str) -> list[tuple[str, str]]:
    """The same-individual links of every family linked to a project of the assembly, as pairs
    of sample IDs: two samples one family links are one person in every family."""
    result = await session.execute(
        text(f"{_POSTGRES_INPUTS} SELECT first, second FROM inputs WHERE kind = 'same_individual'"),
        _inputs_params(assembly_id),
    )
    return [(str(first), str(second)) for first, second in result.all()]


def _version_rows(assembly_name: str, where: str = "") -> str:
    """Each written family's data version as ``get_family_small_variant_written_version`` reads it
    (``count:sum`` of its tokens), as ``(family_guid, n, total)`` rows."""
    table = _small_table_name(assembly_name, "family_data_version")
    return f"SELECT family_guid, count() AS n, sum(token) AS total FROM {table} {where} GROUP BY family_guid"


async def _data_versions(assembly_name: str, family_uuids: Collection[str]) -> dict[str, str]:
    """The data version of each of ``family_uuids`` written; a family never written is not
    listed."""
    if not family_uuids:
        return {}
    rows = await execute_clickhouse(
        _version_rows(assembly_name, "WHERE family_guid IN %(families)s"), {"families": tuple(family_uuids)}
    )
    return {str(family): family_data_version(count, total) for family, count, total in rows or []}


def _states(desired: Mapping[str, _DesiredState], versions: Mapping[str, str]) -> dict[str, FamilyCarrierState]:
    return {
        family: FamilyCarrierState(
            projects=projects,
            shown_samples=shown,
            shared_samples=shared,
            data_version=versions.get(family, DATA_VERSION_NEVER_WRITTEN),
            persons=persons,
        )
        for family, (projects, shown, shared, persons) in desired.items()
    }


async def family_states(
    session: AsyncSession, assembly_id: str, assembly_name: str, family_uuids: Collection[str]
) -> dict[str, FamilyCarrierState]:
    """The state of each of ``family_uuids`` linked to a project of the assembly."""
    desired = await _desired_states(session, assembly_id, family_uuids)
    return _states(desired, await _data_versions(assembly_name, list(desired)))


# --------------------------------------------------------------------------- #
# Applied: the generations the summary holds                                  #
# --------------------------------------------------------------------------- #


def _marker_rows(assembly_name: str, where: str = "") -> str:
    """The generations a family's marker rows sum to other than zero, with their sums, as
    ``(family_guid, generation, n)`` rows."""
    return f"""
        SELECT c.family_guid AS family_guid, c.generation AS generation, sum(c.applied) AS n
        FROM {carriers_table(assembly_name)} AS c
        WHERE {MARKER_ROWS} {where}
        GROUP BY c.family_guid, c.generation
        HAVING n != 0
    """


def _by_family(rows: Iterable[Any]) -> dict[str, dict[int, int]]:
    applied: dict[str, dict[int, int]] = {}
    for family, generation, net in rows:
        applied.setdefault(str(family), {})[int(generation)] = int(net)
    return applied


async def applied_generations(assembly_name: str, family_uuids: Collection[str]) -> dict[str, dict[int, int]]:
    """Per family of ``family_uuids``, the generations its marker rows sum to other than zero,
    with their sums: ``{generation: 1}`` for a family whose contribution the table holds."""
    if not family_uuids:
        return {}
    rows = await execute_clickhouse(
        _marker_rows(assembly_name, "AND c.family_guid IN %(families)s"), {"families": tuple(family_uuids)}
    )
    return _by_family(rows or [])


async def _generation_records(
    assembly_name: str, wanted: Collection[tuple[str, int]]
) -> dict[tuple[str, int], Generation]:
    if not wanted:
        return {}
    rows = await execute_clickhouse(
        f"""
        SELECT family_guid, generation, projects, shown_samples, shared_samples, person_samples, person_keys,
               source_project, data_version
        FROM {generations_table(assembly_name)} FINAL
        WHERE (family_guid, generation) IN %(wanted)s
        """,
        {"wanted": tuple(wanted)},
    )
    records: dict[tuple[str, int], Generation] = {}
    for family, generation, projects, shown, shared, person_samples, person_keys, source_project, data_version in rows or []:
        records[(str(family), int(generation))] = Generation(
            generation=int(generation),
            state=FamilyCarrierState(
                projects=tuple(str(value) for value in projects or ()),
                shown_samples=tuple(str(value) for value in shown or ()),
                shared_samples=tuple(str(value) for value in shared or ()),
                data_version=str(data_version),
                persons=tuple(zip((str(value) for value in person_samples), (str(value) for value in person_keys))),
            ),
            source_project=str(source_project),
        )
    return records


async def _contributions(assembly_name: str, applied: Mapping[str, Mapping[int, int]]) -> dict[str, Generation]:
    """The generation of each family's contribution ``applied`` (marker sums) says the table
    holds, with what it was computed from. Raises :class:`CarrierSummaryInconsistent` when the
    markers of a family sum to anything but one generation once, or a generation's record is
    missing."""
    for family, generations in applied.items():
        if len(generations) != 1 or next(iter(generations.values())) != 1:
            raise CarrierSummaryInconsistent(f"family {family}: markers {sorted(generations.items())}")
    wanted = [(family, next(iter(generations))) for family, generations in applied.items()]
    records = await _generation_records(assembly_name, wanted)
    missing = [pair for pair in wanted if pair not in records]
    if missing:
        raise CarrierSummaryInconsistent(f"generation records missing: {len(missing)}")
    return {family: records[(family, generation)] for family, generation in wanted}


async def applied_contributions(assembly_name: str, family_uuids: Collection[str]) -> dict[str, Generation]:
    """The generation of the contribution of each of ``family_uuids`` the table holds
    (:func:`_contributions`)."""
    return await _contributions(assembly_name, await applied_generations(assembly_name, family_uuids))


async def rebuild_requested(assembly_name: str) -> bool:
    """Whether the summary was asked to be emptied (``_request_rebuild``)."""
    rows = await execute_clickhouse(
        f"SELECT count() FROM {generations_table(assembly_name)} WHERE family_guid = ''", {}
    )
    return bool(rows and int(rows[0][0]))


# --------------------------------------------------------------------------- #
# The comparison                                                              #
# --------------------------------------------------------------------------- #


def _rows_of(columns: str, rows: str) -> str:
    """A subquery's rows as one array, ``rows``."""
    return f"(SELECT groupArray(tuple({columns})) AS rows FROM ({rows}))"


def _digest(alias: str) -> str:
    """The digest of an input's rows: their tuples, sorted, hashed."""
    return f"hex(sipHash128(arraySort({alias}.rows)))"


def _clickhouse_inputs(assembly_name: str) -> str:
    """Each family's data version (``v.rows``) and the marker sums (``m.rows``)."""
    versions = _rows_of("family_guid, n, total", _version_rows(assembly_name))
    markers = _rows_of("family_guid, generation, n", _marker_rows(assembly_name))
    return f"{versions} AS v, {markers} AS m"


async def _applied_or_why_not(read: Awaitable[dict[str, Generation]]) -> Applied:
    try:
        return await read
    except CarrierSummaryInconsistent as exc:
        return exc


@dataclass(frozen=True, slots=True)
class _Read:
    """A whole read of the comparison, with the fingerprint of the rows it was read from."""

    fingerprint: tuple[str, ...]
    desired: dict[str, FamilyCarrierState]
    applied: Applied


# The last whole read of each assembly's comparison.
_kept: dict[str, _Read] = {}


async def cohort_fingerprint(session: AsyncSession, assembly_id: str, assembly_name: str) -> tuple[tuple[str, ...], bool]:
    """The fingerprint of the comparison's inputs now (two statements), and whether the summary
    was asked to be emptied. The Variant Explorer's kept gene and transcript views are served
    only while it is the one they were summed under (``variant_explorer_views``)."""
    postgres = (
        await session.execute(
            text(f"{_POSTGRES_INPUTS} SELECT {_POSTGRES_DIGEST} FROM inputs"), _inputs_params(assembly_id)
        )
    ).scalar_one()
    rows = await execute_clickhouse(
        f"""
        SELECT {_digest('v')}, {_digest('m')},
               (SELECT count() FROM {generations_table(assembly_name)} WHERE family_guid = '')
        FROM {_clickhouse_inputs(assembly_name)}
        """,
        {},
    )
    versions, markers, rebuild = rows[0]
    return (assembly_id, str(postgres), str(versions), str(markers)), bool(int(rebuild))


async def _read_comparison(session: AsyncSession, assembly_id: str, assembly_name: str) -> _Read:
    """The whole comparison: each input's rows and their digest come from one statement, so the
    fingerprint is of the rows read, whatever changed between the statements."""
    postgres, inputs = await _postgres_inputs(session, assembly_id)
    rows = await execute_clickhouse(
        f"SELECT v.rows, {_digest('v')}, m.rows, {_digest('m')} FROM {_clickhouse_inputs(assembly_name)}", {}
    )
    version_rows, versions, marker_rows, markers = rows[0]
    desired = _states(
        _desired_from(inputs),
        {str(family): family_data_version(count, total) for family, count, total in version_rows or ()},
    )
    applied = await _applied_or_why_not(_contributions(assembly_name, _by_family(marker_rows or ())))
    return _Read((assembly_id, postgres, str(versions), str(markers)), desired, applied)


async def cohort_comparison(session: AsyncSession, assembly_id: str, assembly_name: str) -> CarrierComparison:
    """The comparison of every family of the assembly: the whole read kept when its fingerprint
    is the fingerprint now, else a whole read again (and kept). Two statements when nothing
    changed."""
    fingerprint, rebuild = await cohort_fingerprint(session, assembly_id, assembly_name)
    read = _kept.get(assembly_name)
    if read is None or read.fingerprint != fingerprint:
        read = await _read_comparison(session, assembly_id, assembly_name)
        _kept[assembly_name] = read
    return CarrierComparison(desired=read.desired, applied=read.applied, rebuild_requested=rebuild)


async def family_comparison(
    session: AsyncSession, assembly_id: str, assembly_name: str, family_uuids: Collection[str]
) -> CarrierComparison:
    """The comparison of ``family_uuids`` alone, read now."""
    return CarrierComparison(
        desired=await family_states(session, assembly_id, assembly_name, family_uuids),
        applied=await _applied_or_why_not(applied_contributions(assembly_name, family_uuids)),
        rebuild_requested=await rebuild_requested(assembly_name),
    )
