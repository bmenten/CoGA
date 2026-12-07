"""Which samples hold a call in the callsets a family's small-variant list reads, kept per data
version.

The family list names its members without calls (``family_members_without_calls``) after every
page. The answer reads a fixed sample of the family's rows (the smallest storage keys), which
orders the family's every row by key twice: some 6 M rows for a whole-genome trio, on every
page, filter change and refresh. It changes only when the family's small-variant rows do, and
every write of them moves the family's data version (``bump_family_small_variant_data_version``,
after the write), so each process keeps the answer per query, its parameters and the version.

The query and its parameters name everything the answer reads besides the rows: the assembly's
table, the family, its projects, the analysis's callsets and the callset the list names
(``_small_query_filter_parts``), so a change of any of them reads it anew. The members named
without calls are taken from the answer on every request (``context.sample_rows``), so a member
shown or hidden is named or left out at once. An answer is
kept only when the version read after it equals the one read before, so it holds no write that
landed while it was read; a version no longer current is never read again, and its answers leave
as newer ones come in.
"""

from __future__ import annotations

from collections import OrderedDict
from typing import Any, Awaitable, Callable, Mapping, NamedTuple

# How many of the read callsets' sites ``family_members_without_calls`` reads. A member whose
# sample a callset holds has a called genotype at nearly every site of a joint callset, and at
# its own variant sites (a third of the family's sites or more) in a callset of one file per
# sample: at this many sites, not one of them is a call of its only when it holds none.
MEMBERS_WITHOUT_CALLS_SITES = 2_000

# How many answers a process keeps, the most recently used: a few per family open in the app.
_KEPT_ANSWERS = 256


class CalledSamples(NamedTuple):
    """How many sites were read, and the stored sample IDs with a called genotype at one."""

    sites: int
    samples: frozenset[str]


_kept: OrderedDict[tuple[str, str, str], CalledSamples] = OrderedDict()


def called_samples_query(entries_table: str, where: str, called: str) -> str:
    """The sites read (``MEMBERS_WITHOUT_CALLS_SITES`` rows with the smallest keys the
    ``where`` keeps) and the samples with a call (``called``, a condition on ``gt``) at one."""
    return f"""
        SELECT count() AS sites,
               groupUniqArrayArray(
                   arrayFilter((sample_id, gt) -> {called}, sampled.sample_ids, sampled.sample_gts)
               ) AS called_samples
        FROM (
            SELECT e.calls.sampleId AS sample_ids, e.calls.gt AS sample_gts
            FROM {entries_table} AS e
            WHERE {where}
              -- The sample's largest key, found from the keys alone: only the sample's rows are
              -- read with their calls, not every site of the family.
              AND e.key <= (
                  SELECT max(sample_key) FROM (
                      SELECT e.key AS sample_key
                      FROM {entries_table} AS e
                      WHERE {where}
                      ORDER BY e.key
                      LIMIT %(members_sample_limit)s
                  )
              )
            ORDER BY e.key, e.source, e.project_guid
            LIMIT %(members_sample_limit)s
        ) AS sampled
    """


def called_samples_of(rows: list[tuple[Any, ...]]) -> CalledSamples:
    """``called_samples_query``'s answer; no site when it returned no row."""
    sites, samples = rows[0] if rows else (0, [])
    return CalledSamples(int(sites or 0), frozenset(str(sample) for sample in samples or []))


async def kept_called_samples(
    query: str,
    params: Mapping[str, Any],
    *,
    data_version: Callable[[], Awaitable[str | None]],
    read: Callable[[], Awaitable[CalledSamples]],
) -> CalledSamples:
    """``read()``'s answer to ``query`` with ``params``, kept for the family's ``data_version``.
    Without a version (no assembly) it is read, not kept."""
    before = await data_version()
    if before is None:
        return await read()
    key = (query, repr(sorted(params.items())), before)
    if (kept := _kept.get(key)) is not None:
        _kept.move_to_end(key)
        return kept
    answer = await read()
    if await data_version() == before:
        _kept[key] = answer
        while len(_kept) > _KEPT_ANSWERS:
            _kept.popitem(last=False)
    return answer


def forget_called_samples() -> None:
    """Drop every kept answer (a test starts from none)."""
    _kept.clear()
