"""What an overwrite import changed in the variants the family has reviewed (REQ-TRACE-030).

A review stays on its variant's ID while an overwrite replaces the rows it was made on: the
genotypes, the filter and the genes under a tag, a note or a class can change, and the variant
can be gone. The evidence-drift check compares the annotation a classification froze; it holds
no genotypes, and nothing of a variant that is only tagged or noted. So once the datasets of an
overwrite are in, and before the copy the import made of the family's rows is dropped, every
reviewed small variant and SV is read in both (``record_reviewed_variant_changes``), and each one
that differs is an event of the family's clinical audit trail, with its rows as they were and as
they are.

Compared per callset or caller: each member's genotype (its alleles, not their phase or order,
which another run of the caller can turn round), copy number and FILTER, a small variant's
gene and most severe impact, and an SV's genes and length (an insertion's ID holds its place, not
its length). Mutect2 writes 0/1 whatever the share of alt reads (a monogenic NIPT's plasma), and the
genotype of a chrM call says nothing of its heteroplasmy level: such a call is compared by the
class of that share (``_called_genotype``). Not compared: depths, allele balances within a class and
qualities, which differ in every run, and the level of a chrM SV. An SV a caller no longer calls names the family's calls that are the same SV by
the rule of the "In CoGA" count (``sv_cohort_recurrence``), as a new run places its breakpoints a
little differently and so gives it another ID. A repeat locus's and a Paraphase region's review
compares the calls it froze itself (``finding_review_pg``).

An import that stopped before it ended compared nothing, and the copy it made is dropped with its
job. The family's next import finds its mark and records each reviewed variant of the kinds it was
writing as not compared (``record_interrupted_overwrites``): the next import's own copy already
holds what the stopped one wrote. So does an upload with overwrite when the import stopped while it
was putting the family back: that mark an upload can end. The mark holds whether this is done
(``mark_reviews_recorded``), so each import is recorded once.

The family shows a change until the variant's review is saved again
(``list_reviewed_variant_changes``). The list compares the variant's rows before the first overwrite
import that changed it since that save, which its event holds, with the rows the family has now: an upload or an
import that brings them back ends it, whatever recorded what it brought. An upload records nothing,
so the rows one brought between the save and that import are taken as those before it. A variant that
is gone cannot be saved, and stays listed. No gate of the sign-out reads the list.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import repeat
import logging
from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.clickhouse import execute_clickhouse
from ..schemas.reviews import ReviewedVariantChangeOut, SameSvCallOut
from .access_control import CurrentUser
from .analysis_reviews import read_scoped_reviews
from .analysis_scope import WHOLE_FAMILY_SCOPE, AnalysisScope, analysis_scope
from .annotation_manifest_service import lock_family_manifest
from .clickhouse_family_snapshot import FamilyClickHouseSnapshot, live_family_table
from .clickhouse_variant_records import SmallVariantCall
from .clinical_audit_service import REVIEW_ANALYSIS_KEY, audit_actor, record_clinical_event
from .data_scope import is_mitochondrial_chromosome
from .family_analysis_types import family_analyses
from .family_metadata_context import FamilyMetadataContext, build_family_metadata_context
from .family_package_flags import (
    IMPORT_UNFINISHED_KEY,
    MARK_ANALYSIS_KEY,
    dataset_clickhouse_stores,
    is_whole_family_entry,
    read_unfinished_entries,
)
from .family_package_marks import mark_reviews_recorded, unfinished_entry_writer
from .family_package_records import source_base
from .genotypes import genotype_alleles, genotype_has_alt
from .mito_heteroplasmy import HETEROPLASMY_THRESHOLD, heteroplasmy_fraction, read_depth
from .nipt_analysis import is_genotyped_call
from .review_pg_utils import review_class_label
from .small_variant_callsets import NIPT_CALLSET
from .small_variant_review_repository import _review_document_has_any_content
from .structural_variant_review_pg import _review_has_content
from .sv_cohort_recurrence import other_sv_length, same_structural_variants_now
from .variant_query_common import vaf_genotype
from .vcf_call_metrics import failed_call_filters

logger = logging.getLogger(__name__)

REVIEWED_VARIANT_ACTION = "reviewed_variant_data_replaced"

# A variant's rows as they are compared: by callset or caller, what each holds (``_row_state``).
VariantRows = dict[str, dict[str, Any]]

# A changed gene list names this many genes of each side.
_NAMED_GENES = 5


@dataclass(frozen=True, slots=True)
class _Kind:
    """A kind of variant with reviews: where its reviews and its rows are, and how a row reads.
    ``scope_kind`` names it among an analysis's sources and a dataset's stores."""

    modality: Literal["small_variant", "sv"]
    scope_kind: str
    review_table: str
    review_columns: str
    has_content: Callable[[dict[str, Any]], bool]
    # The tables its rows are in, and the FROM clause that reads them, in that order.
    tables: tuple[str, ...]
    rows_from: str
    # A row's calls' reads (``_CallReads``; none for an SV), copy numbers and filters, then its site's
    # filters (none for an SV, whose calls each keep theirs), genes, impact and length, in that order.
    row_columns: str


_SMALL_VARIANTS = _Kind(
    modality="small_variant",
    scope_kind="small_variants",
    review_table="small_variant_reviews",
    review_columns=(
        "acmg, compound_het_group_id, compound_het_partner_variant_ids, compound_het_tags, "
        "compound_het_note, compound_het_classification"
    ),
    has_content=_review_document_has_any_content,
    tables=("SNV_INDEL/entries",),
    rows_from="{0}",
    row_columns=(
        # Without allele fractions a call's allele balance is one, as the pages read it.
        "arrayZip(calls.gq, calls.dp, arrayMap((af, ab) -> if(empty(af) AND ab IS NOT NULL, [ab], af), "
        "calls.af, calls.ab), calls.ad, calls.metrics), [], calls.filters, filters, "
        "if(primary_gene = '', [], [toString(primary_gene)]), "
        "arrayFirst(level -> has(arrayMap(t -> toString(t.impact), transcripts), level), "
        "['high', 'moderate', 'low', 'modifier']), NULL"
    ),
)
_STRUCTURAL_VARIANTS = _Kind(
    modality="sv",
    scope_kind="structural_variants",
    review_table="structural_variant_reviews",
    review_columns="cnv_acmg",
    has_content=_review_has_content,
    tables=("SV/entries", "SV/variants/details"),
    rows_from=(
        "{0} LEFT JOIN (SELECT key, abs(svLen) AS length FROM {1} WHERE family_guid = %(family_guid)s) AS details "
        "USING (key)"
    ),
    row_columns="[], calls.cn, arrayMap(f -> [ifNull(f, '')], calls.filter), [], gene_symbols, '', length",
)
_KINDS = (_SMALL_VARIANTS, _STRUCTURAL_VARIANTS)


def _scopes(metadata: Mapping[str, Any], analysis: str | None) -> list[AnalysisScope]:
    """The scope of ``analysis``; without one, of each analysis the family holds in turn, or of the
    whole family when it holds none."""
    read = [analysis] if analysis is not None else sorted(family_analyses(metadata))
    return [analysis_scope(metadata, name) for name in read] or [WHOLE_FAMILY_SCOPE]


async def _reviews(
    session: AsyncSession, kind: _Kind, family_uuid: str, scope: AnalysisScope
) -> list[dict[str, Any]]:
    """The reviews of ``kind`` that ``scope`` reads and that hold anything, by variant ID."""
    reviews = await read_scoped_reviews(
        session,
        table=kind.review_table,
        columns=f"variant_id, classification, tags, note, {kind.review_columns}",
        family_uuid=family_uuid,
        scope=scope,
    )
    return [review for review in reviews if kind.has_content(review)]


_EVENTS = text(
    """
    SELECT variant_id, metadata->>'modality' AS modality, created_at, before, after,
           metadata->'now_as' AS now_as, metadata->>'analysis' AS analysis
    FROM clinical_audit_events
    WHERE family_id = CAST(:family_uuid AS uuid) AND action = :action
    ORDER BY created_at
    """
)
# The events of the family's reviewed variants, oldest first, by kind and variant ID.
_Events = Mapping[tuple[str, str], Sequence[Mapping[str, Any]]]


async def _recorded_events(session: AsyncSession, family_uuid: str) -> _Events:
    events: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    params = {"family_uuid": family_uuid, "action": REVIEWED_VARIANT_ACTION}
    for event in map(dict, (await session.execute(_EVENTS, params)).mappings()):
        events[event["modality"], event["variant_id"]].append(event)
    return events


def _since_last_save(
    review: Mapping[str, Any], events: _Events, kind: _Kind, scope: AnalysisScope
) -> list[Mapping[str, Any]]:
    """The events of the review's variant since the review that ``scope`` reads was last saved: of
    the imports of its analysis and of those that name none. An import of another analysis replaces
    none of its callsets."""
    return [
        event
        for event in events.get((kind.modality, str(review["variant_id"])), ())
        if event["created_at"] > review["updated_at"]
        and (scope.analysis is None or event["analysis"] in (None, scope.analysis))
    ]


# A small variant's call's genotype quality, depth, allele fractions, allele depths and metrics.
_CallReads = tuple[float | None, int | None, list[float], list[int], dict[str, float]]
# The callsets with calls by Mutect2: a family VCF's, and a monogenic NIPT's per-sample files.
_MUTECT2_CALLSETS = frozenset({"mutect2", NIPT_CALLSET})
# How the genotype ``vaf_genotype`` reads from allele depths is said: a share of the plasma's or the
# mitochondria's reads is no zygosity.
_ALT_SHARES = {
    "0/0": "alt reads under 20 %",
    "0/1": "alt reads 20 to 80 %",
    "1/1": "alt reads 80 % or more",
    "./.": "too few reads",
}


def _heteroplasmy_class(call: SmallVariantCall) -> str | None:
    """The class of a chrM call's level as the mtDNA page shows it (``mito_heteroplasmy``), whatever
    its genotype; None without one. Below the level a heteroplasmy is shown from, the sample does not
    carry the variant there: a class of its own."""
    level, depth = heteroplasmy_fraction(call), read_depth(call)
    if level is None or depth is None:
        return None
    alt = round(level * depth)
    genotype = vaf_genotype([depth - alt, alt], "")
    if genotype != "0/0":
        return _ALT_SHARES[genotype]
    shown_from = f"{100 * HETEROPLASMY_THRESHOLD:g}"
    return f"alt reads under {shown_from} %" if level < HETEROPLASMY_THRESHOLD else f"alt reads {shown_from} to 20 %"


def _alt_share(variant_id: str, source: str, call: SmallVariantCall) -> str | None:
    """The class of a call's share of alt reads, where its genotype does not say it: a chrM call, in
    any callset, and one by Mutect2 (in a monogenic NIPT's callset the father's can be a genotype,
    ``is_genotyped_call``). None for any other call, and for one without reads."""
    if is_mitochondrial_chromosome(variant_id.partition("-")[0]):
        return _heteroplasmy_class(call)
    if source_base(source) not in _MUTECT2_CALLSETS or is_genotyped_call(call.gq, call.metrics):
        return None
    return _ALT_SHARES.get(vaf_genotype(call.ad, "")) if genotype_has_alt(call.gt) else None


def _called_genotype(
    variant_id: str, source: str, sample: str, genotype: str, reads: _CallReads | None
) -> str:
    """A call's alleles, or the class of its share of alt reads where they do not say it."""
    share = None
    if reads is not None:
        quality, depth, fractions, depths, metrics = reads
        call = SmallVariantCall(sample, genotype, quality, depth, fractions, depths, None, metrics=metrics)
        share = _alt_share(variant_id, source, call)
    return share or "/".join(sorted(genotype_alleles(genotype)))


def _row_state(
    variant_id: str,
    source: str,
    samples: Sequence[str],
    genotypes: Sequence[str],
    reads: Sequence[_CallReads],
    copy_numbers: Sequence[int | None],
    filters: Sequence[Sequence[str]],
    site_filters: Sequence[str],
    genes: Iterable[str],
    impact: str,
    length: int | None,
) -> dict[str, Any]:
    return {
        "genotypes": {
            sample: _called_genotype(variant_id, source, sample, genotype, call_reads)
            for sample, genotype, call_reads in zip(samples, genotypes, reads or repeat(None))
        },
        "copy_numbers": {
            sample: number for sample, number in zip(samples, copy_numbers) if number is not None
        },
        "failed_filters": {
            sample: sorted(failed_call_filters(own, site_filters)) for sample, own in zip(samples, filters)
        },
        "genes": sorted(set(genes)),
        "impact": impact or None,
        "length": length,
    }


async def _stored_rows(
    kind: _Kind, tables: Iterable[str], family_uuid: str, variant_ids: Iterable[str]
) -> dict[str, VariantRows]:
    """The family's rows of the variants in ``tables`` (the kind's: the live ones or their backups),
    by variant ID: once per callset or caller, whichever projects the family is stored under."""
    rows = await execute_clickhouse(
        f"""
        SELECT variantId, toString(source), calls.sampleId, calls.gt, {kind.row_columns}
        FROM {kind.rows_from.format(*tables)}
        WHERE family_guid = %(family_guid)s AND sign = 1 AND variantId IN %(variant_ids)s
        """,
        {"family_guid": family_uuid, "variant_ids": tuple(sorted(variant_ids))},
    )
    stored: dict[str, VariantRows] = defaultdict(dict)
    for variant_id, source, *row in rows:
        stored[variant_id][source] = _row_state(variant_id, source, *row)
    return dict(stored)


async def _same_svs_now(
    snapshot: FamilyClickHouseSnapshot, before: Mapping[str, VariantRows], after: Mapping[str, VariantRows]
) -> dict[str, list[dict[str, str]]]:
    """By the ID of each SV that a caller called ``before`` and does not ``after``, the family's
    calls of another ID that are the same SV, each with its caller."""
    lost = tuple(sorted(sv for sv, rows in before.items() if rows.keys() - after.get(sv, {}).keys()))
    if not lost:
        return {}
    params: dict[str, Any] = {"family_guid": snapshot.family_uuid, "lost": lost}
    _, entries = snapshot.tables("SV/entries")
    _, details = snapshot.tables("SV/variants/details")
    query = same_structural_variants_now(
        snapshot.assembly_name,
        ["e.family_guid = %(family_guid)s", "e.variantId IN %(lost)s"],
        tables=(entries, details),
        params=params,
    )
    same: dict[str, list[dict[str, str]]] = defaultdict(list)
    for variant_id, now, source in sorted(await execute_clickhouse(query, params)):
        same[variant_id].append({"variant_id": now, "source": source})
    return dict(same)


def _genotype_words(state: Mapping[str, Any]) -> str:
    return ", ".join(f"{sample} {genotype}" for sample, genotype in sorted(state["genotypes"].items()))


def _filter_words(failed: Sequence[str] | None) -> str:
    """The filters a member's call failed; None for a member without a call."""
    return "no call" if failed is None else ", ".join(failed) or "PASS"


def _named(genes: Iterable[str]) -> str:
    named = sorted(genes)
    more = len(named) - _NAMED_GENES
    return ", ".join(named[:_NAMED_GENES]) + (f" and {more} more" if more > 0 else "")


def _row_changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    """What differs between a callset's row of a variant as it was and as it is, in words."""
    changes: list[str] = []
    for key, label in (("genotypes", ""), ("copy_numbers", "copy number ")):
        was, now = before[key], after[key]
        changes.extend(
            f"{sample} {label}{was.get(sample, 'no call')} → {now.get(sample, 'no call')}"
            for sample in sorted({*was, *now})
            if was.get(sample) != now.get(sample)
        )
    # The members whose calls' filters changed alike, as all of a family VCF's do, are named together.
    refiltered: dict[str, list[str]] = defaultdict(list)
    for sample, now in sorted(after["failed_filters"].items()):
        was = before["failed_filters"].get(sample)
        if now != (was or []):
            refiltered[f"{_filter_words(was)} → {_filter_words(now)}"].append(sample)
    changes.extend(f"{', '.join(samples)} filter {change}" for change, samples in refiltered.items())
    gained, lost = set(after["genes"]) - set(before["genes"]), set(before["genes"]) - set(after["genes"])
    if gained:
        changes.append(f"now in {_named(gained)}")
    if lost:
        changes.append(f"no longer in {_named(lost)}")
    if before["impact"] != after["impact"]:
        changes.append(f"impact {before['impact'] or 'none'} → {after['impact'] or 'none'}")
    if other_sv_length(before["length"], after["length"]):
        changes.append("length " + " → ".join(str(row["length"] or "unknown") for row in (before, after)))
    return changes


def describe_changes(before: VariantRows, after: VariantRows) -> list[str]:
    """What differs between a variant's rows as they were and as they are, a line per callset or
    caller; none when nothing compared does."""
    lines: list[str] = []
    for source in sorted({*before, *after}):
        if source not in after:
            lines.append(f"{source}: no longer called (was {_genotype_words(before[source])})")
        elif source not in before:
            lines.append(f"{source}: now called ({_genotype_words(after[source])})")
        elif changes := _row_changes(before[source], after[source]):
            lines.append(f"{source}: {'; '.join(changes)}")
    return lines


_NOT_COMPARED = "The rows as they were and as they are could not be compared."
_NOT_KNOWN_BEFORE = "Its rows as they were are not known."
_UNREADABLE = f"An overwrite import may have changed the data of this reviewed variant. {_NOT_COMPARED}"
_INTERRUPTED = (
    "An import that stopped before it ended may have replaced the data of this reviewed variant. "
    f"{_NOT_KNOWN_BEFORE}"
)


def _event_summary(lines: Sequence[str], *, gone: bool, now_as: Sequence[Mapping[str, str]]) -> str:
    summary = "An overwrite import replaced the data of this reviewed variant: " + "; ".join(lines)
    if gone:
        summary += ". It is no longer in the data"
    if now_as:
        summary += ". The same SV is called as " + ", ".join(
            f"{call['variant_id']} ({call['source']})" for call in now_as
        )
    return summary


async def _record_event(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    user: CurrentUser,
    kind: _Kind,
    variant_id: str,
    summary: str,
    analysis: str | None,
    before: VariantRows | None = None,
    after: VariantRows | None = None,
    now_as: Sequence[Mapping[str, str]] = (),
    **metadata: Any,
) -> None:
    """One reviewed variant's event, as made by ``user``, who runs the import or upload.
    ``analysis`` is the import's; an event that names none concerns every analysis."""
    if analysis is not None:
        metadata[REVIEW_ANALYSIS_KEY] = analysis
    await record_clinical_event(
        session,
        family_uuid=context.family_uuid,
        family_identifier=context.family_id,
        variant_id=variant_id,
        actor=audit_actor(user),
        actor_id=user.id,
        action=REVIEWED_VARIANT_ACTION,
        summary=summary,
        before=before,
        after=after,
        metadata={"modality": kind.modality, "now_as": list(now_as), **metadata},
    )


# Read by the import itself: the context it holds is older than the registration of its analysis.
_FAMILY_METADATA = text("SELECT metadata FROM families WHERE id = CAST(:family_uuid AS uuid)")
_STOPPED_JOB = text(
    "SELECT metadata->>'conflict_mode' AS conflict_mode, completed_at FROM family_import_jobs "
    "WHERE id = CAST(:job_id AS uuid)"
)


def _held_analysis(metadata: Mapping[str, Any], analysis: str | None) -> str | None:
    """``analysis`` when the family holds it: any other import (its package names none, or a restore
    rewrote every analysis's rows) concerns each of the family's analyses."""
    return analysis if analysis in family_analyses(metadata) else None


async def record_interrupted_overwrites(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    user: CurrentUser,
    import_key: str | None = None,
    job_id: str | None = None,
) -> int:
    """Before an import (``import_key``) writes: record as not compared, once per stopped import,
    each reviewed variant of the kinds an earlier import was writing when it stopped, as its mark on
    the family names them (``import_unfinished``). The number recorded; the caller commits, and
    holds the family's variant-write locks of what it writes. A small-variant and an SV upload can
    run at once, so the mark itself decides which of the two records them.

    An upload (no ``import_key``) records those of a stopped restore alone, before it ends its mark
    (``record_family_upload``). Another entry may be of an import that is running: it marks the
    family before it waits for the locks the upload holds.

    A review saved after the stopped import's job was ended was made on the rows it left: the next
    import compares those."""
    recorded = 0
    metadata = await session.scalar(_FAMILY_METADATA, {"family_uuid": context.family_uuid})
    for key, entry in read_unfinished_entries(metadata.get(IMPORT_UNFINISHED_KEY)).items():
        if key == import_key or unfinished_entry_writer(key) != "import":
            continue
        restoring = is_whole_family_entry(entry)
        if import_key is None and not restoring:
            continue
        job = (await session.execute(_STOPPED_JOB, {"job_id": entry["job_id"]})).mappings().first()
        # Only an overwrite replaces rows, and a restore, whichever import it puts back.
        if job is not None and job["conflict_mode"] != "overwrite" and not restoring:
            continue
        ended: datetime | None = job["completed_at"] if job is not None else None
        # A restore rewrites the rows of every analysis.
        analysis = None if restoring else _held_analysis(metadata, entry[MARK_ANALYSIS_KEY])
        if not await mark_reviews_recorded(session, family_uuid=context.family_uuid, key=key):
            continue
        # An upload writes the versions its file names into the manifest in this transaction.
        await lock_family_manifest(session, context.family_uuid)
        written = {store for dataset in entry["datasets"] for store in dataset_clickhouse_stores(dataset)}
        for kind in _KINDS:
            if kind.scope_kind not in written:
                continue
            variant_ids = {
                str(review["variant_id"])
                for scope in _scopes(metadata, analysis)
                for review in await _reviews(session, kind, context.family_uuid, scope)
                if ended is None or review["updated_at"] <= ended
            }
            for variant_id in sorted(variant_ids):
                await _record_event(
                    session,
                    context=context,
                    user=user,
                    kind=kind,
                    variant_id=variant_id,
                    summary=_INTERRUPTED,
                    analysis=analysis,
                    job_id=job_id,
                    interrupted_import=key,
                )
            recorded += len(variant_ids)
    return recorded


@dataclass(frozen=True, slots=True)
class _ComparedRows:
    """The rows of a kind's reviewed variants before and after an overwrite, by variant ID, and the
    calls that are now the same SV as one a caller lost."""

    before: Mapping[str, VariantRows]
    after: Mapping[str, VariantRows]
    same_now: Mapping[str, list[dict[str, str]]]


async def _compared_rows(
    snapshot: FamilyClickHouseSnapshot, kind: _Kind, variant_ids: Iterable[str]
) -> _ComparedRows | None:
    """None when the rows cannot be read."""
    live, backups = zip(*(snapshot.tables(rel) for rel in kind.tables))
    try:
        before = await _stored_rows(kind, backups, snapshot.family_uuid, variant_ids)
        after = await _stored_rows(kind, live, snapshot.family_uuid, variant_ids)
        same_now = await _same_svs_now(snapshot, before, after) if kind is _STRUCTURAL_VARIANTS else {}
    except Exception:  # recorded as not compared
        logger.warning(
            "Could not compare the reviewed %s rows of family %s with those before its overwrite",
            kind.modality,
            snapshot.family_uuid,
            exc_info=True,
        )
        return None
    return _ComparedRows(before, after, same_now)


@dataclass(frozen=True, slots=True)
class ReviewedVariantCounts:
    """The reviewed variants whose data an overwrite changed, and those it could not compare."""

    changed: int = 0
    not_compared: int = 0


async def record_reviewed_variant_changes(
    session: AsyncSession,
    *,
    context: FamilyMetadataContext,
    snapshot: FamilyClickHouseSnapshot,
    analysis: str | None,
    import_key: str | None,
    job_id: str | None,
    user: CurrentUser,
) -> ReviewedVariantCounts:
    """Compare each variant reviewed in ``analysis``, the import's (None when the rows of every
    analysis were rewritten: in any), in ``snapshot`` (the family's rows before the overwrite) and in
    the stored rows, and record each that differs on the family's clinical audit trail, as made by
    ``user``, who runs the import ``import_key``; committed. The caller holds the family's
    variant-write locks, and has not dropped the snapshot.

    A kind whose rows cannot be read records every reviewed variant of it, as not compared: the
    data is in, and what became of the reviews is said to be unknown, never left unsaid."""
    metadata = await session.scalar(_FAMILY_METADATA, {"family_uuid": context.family_uuid})
    analysis = _held_analysis(metadata, analysis)
    read: list[tuple[_Kind, set[str], _ComparedRows | None]] = []
    for kind in _KINDS:
        reviewed = {
            str(review["variant_id"])
            for scope in _scopes(metadata, analysis)
            for review in await _reviews(session, kind, context.family_uuid, scope)
        }
        if reviewed:
            read.append((kind, reviewed, await _compared_rows(snapshot, kind, reviewed)))
    # The family's row before its audit chain, as a status save and a pedigree edit lock the two.
    if import_key is not None:
        await mark_reviews_recorded(session, family_uuid=context.family_uuid, key=import_key)
    changed = not_compared = 0
    for kind, reviewed, rows in read:
        for variant_id in sorted(reviewed):
            event: dict[str, Any] = {"summary": _UNREADABLE}
            if rows is None:
                not_compared += 1
            else:
                before, after = rows.before.get(variant_id, {}), rows.after.get(variant_id, {})
                lines, now_as = describe_changes(before, after), rows.same_now.get(variant_id, [])
                if not lines:
                    continue
                changed += 1
                event = {
                    "summary": _event_summary(lines, gone=not after, now_as=now_as),
                    "before": before,
                    "after": after,
                    "now_as": now_as,
                }
            await _record_event(
                session,
                context=context,
                user=user,
                kind=kind,
                variant_id=variant_id,
                analysis=analysis,
                job_id=job_id,
                **event,
            )
    await session.commit()
    return ReviewedVariantCounts(changed, not_compared)


def _review_change(
    review: Mapping[str, Any],
    since: Sequence[Mapping[str, Any]],
    stored: VariantRows,
    kind: _Kind,
    scope: AnalysisScope,
) -> ReviewedVariantChangeOut | None:
    """What changed for the review that ``scope`` reads: its variant's rows before the first import
    that changed it ``since`` its last save, and the rows ``stored`` now, of the callsets ``scope`` reads. None when
    they come to the same. A variant those callsets do not hold now is gone, also when its rows as
    they were are not known."""
    left_out = scope.left_out_sources(kind.scope_kind)
    was: VariantRows | None = since[0]["before"]
    now = {source: row for source, row in stored.items() if source not in left_out}
    status: Literal["changed", "gone", "not_compared"] = "changed" if now else "gone"
    if was is not None:
        lines = describe_changes({source: row for source, row in was.items() if source not in left_out}, now)
    elif now:
        status, lines = "not_compared", [_NOT_COMPARED]
    else:
        lines = [_NOT_KNOWN_BEFORE]
    if not lines:
        return None
    # Of the last import that moved the variant: a later one that found it gone names none.
    now_as: list[dict[str, str]] = next(
        (event["now_as"] for event in reversed(since) if event["before"] != event["after"]), []
    )
    tags = list(review["tags"] or [])
    return ReviewedVariantChangeOut(
        variant_id=str(review["variant_id"]),
        modality=kind.modality,
        analysis=scope.analysis,
        status=status,
        changes=lines,
        now_as=[SameSvCallOut(**call) for call in now_as if call["source"] not in left_out],
        recorded_at=since[-1]["created_at"],
        class_shown=review_class_label(review["classification"], tags),
        tags=tags,
        note=review["note"],
        reviewed_at=review["updated_at"],
    )


async def list_reviewed_variant_changes(
    session: AsyncSession,
    *,
    family_id: str,
    user: CurrentUser,
    project_id: str | None = None,
    analysis: str | None = None,
) -> list[ReviewedVariantChangeOut]:
    """The reviews ``analysis`` reads whose variant an overwrite import changed since the review was
    last saved, as the family's data differs now, or those of each of the family's analyses in turn:
    the small variants, then the SVs, by variant ID. A review made while the family held no analysis
    is in the list of each that reads it, compared on that analysis's callsets."""
    context = await build_family_metadata_context(
        session, family_identifier=family_id, user=user, project_id=project_id
    )
    events = await _recorded_events(session, context.family_uuid)
    if not events:
        return []
    changes: list[ReviewedVariantChangeOut] = []
    for scope in _scopes(context.family_metadata, analysis):
        for kind in _KINDS:
            imported = {
                str(review["variant_id"]): (review, since)
                for review in await _reviews(session, kind, context.family_uuid, scope)
                if (since := _since_last_save(review, events, kind, scope))
            }
            # No import wrote a family without an assembly.
            if not imported or not context.assembly_name:
                continue
            tables = [live_family_table(context.assembly_name, rel) for rel in kind.tables]
            stored = await _stored_rows(kind, tables, context.family_uuid, imported)
            for variant_id, (review, since) in imported.items():
                change = _review_change(review, since, stored.get(variant_id, {}), kind, scope)
                if change is not None:
                    changes.append(change)
    return changes
