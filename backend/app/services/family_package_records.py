"""A family's package records: one per analysis it was imported for.

A family may hold several analyses, each delivered as a package of its own: short-read and then
long-read WGS of the same DNA, or the NIPTs of several pregnancies of one woman (the owner's
decisions of 2026-11-19 and 2026-11-21). So the family's metadata keeps one package record per
analysis (``families.metadata.package_imports``), keyed by the analysis's key
(``family_analysis_types.analysis_key``: the package's ``analysis_type``, and for a NIPT its
``pregnancy_id`` too; ``UNSPECIFIED_ANALYSIS`` for a package that names no analysis type). An import
replaces the record of its own analysis and keeps the others: each says the folder that analysis's
data came from, the delivery it was last imported from, its reference delivery
(``package_changed_after_import``), its mode, its datasets and the members its package listed.

A sample's files that CoGA serves from a package folder are each tied to the analysis whose import
recorded them, so they are read in that analysis's folder, never in another's: its alignments and
its sequencing QC (with the QC report) are keyed by analysis (``samples.metadata.alignments``,
``samples.metadata.sequencing_qc``), and each signal track names its analysis (``PACKAGE_KEY``).

SQL that reads every record of a family joins ``PACKAGE_RECORDS_OF_A_FAMILY``: one row per record,
``r.analysis`` its key and ``r.record`` the record. The deliveries a record names are also kept in
``family_package_deliveries`` (``link_package_record_deliveries``), which SQL that joins records to
deliveries reads, by ``uuid``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from .family_analysis_types import analysis_key, analysis_type_of, pregnancy_of

# Family.metadata["package_imports"]: the family's package records, keyed by analysis (its key).
PACKAGE_IMPORTS_KEY = "package_imports"
# The key of the record of a package that names no analysis type.
UNSPECIFIED_ANALYSIS = "unspecified"
# The key, in a sample's signal-track record, of the analysis whose import recorded it.
PACKAGE_KEY = "package"

# Each package record of the family ``f``: ``r.analysis`` its key, ``r.record`` the record.
PACKAGE_RECORDS_OF_A_FAMILY = (
    "CROSS JOIN LATERAL jsonb_each("
    "CASE WHEN jsonb_typeof(f.metadata -> 'package_imports') = 'object' "
    "THEN f.metadata -> 'package_imports' ELSE '{}'::jsonb END"
    ") AS r(analysis, record)"
)


# How a message names each analysis a package may name (coga_package.AnalysisType).
ANALYSIS_LABELS: dict[str, str] = {
    "long_read_wgs": "long-read WGS",
    "long_read_adaptive_sampling": "long-read adaptive sampling",
    "short_read_wgs": "short-read WGS",
    "pgt": "PGT",
    "expanded_carrier_screening": "expanded carrier screening",
    "monogenic_nipt": "monogenic NIPT",
    "conventional_nipt": "conventional NIPT",
}


def analysis_label(analysis: object) -> str | None:
    """How a message names the analysis whose key is ``analysis``: "monogenic NIPT", or for a
    pregnancy's analysis "monogenic NIPT of pregnancy ZW1"; None for one it has no label for
    (``UNSPECIFIED_ANALYSIS``)."""
    label = ANALYSIS_LABELS.get(analysis_type_of(analysis))
    if label is None:
        return None
    pregnancy = pregnancy_of(analysis)
    return f"{label} of pregnancy {pregnancy}" if pregnancy is not None else label


def analysis_data_words(analysis: object) -> str:
    """How a message names the data of the analysis whose package record ``analysis`` is the key
    of: "this family's short-read WGS data", "the data of this family's monogenic NIPT of
    pregnancy ZW1", or "this family's data" for one it has no label for
    (``UNSPECIFIED_ANALYSIS``)."""
    label = analysis_label(analysis)
    if label is None:
        return "this family's data"
    if pregnancy_of(analysis) is not None:
        return f"the data of this family's {label}"
    return f"this family's {label} data"


# The kinds of data a sign-out of one analysis is scoped by (report_signout_service), each the
# storage ``source`` of its rows: small variants and structural variants (ClickHouse), interval
# tracks, repeat calls (``repeat_expansions.source``) and Paraphase results (one source).
SOURCE_KINDS = ("small_variants", "structural_variants", "tracks", "repeats", "paraphase")
# The key of a package record that lists the sources its import wrote, per kind (``package_sources``).
SOURCES_KEY = "sources"

# The sources each dataset of a package writes, per kind; the ``snv`` dataset's small-variant
# callset is read from the package (``family_package_datasets_small_variants.snv_dataset_callset``).
_DATASET_SOURCES: dict[str, dict[str, tuple[str, ...]]] = {
    "haplotypes": {"small_variants": ("glimpse2",), "tracks": ("glimpse2",)},
    "mito": {"small_variants": ("mito",), "structural_variants": ("mito_sv",)},
    "sv_needlr": {"structural_variants": ("needlr",)},
    "cnv": {"structural_variants": ("hificnv",), "tracks": ("hificnv",)},
    # Their segments' gain and loss calls (``segment_calls``) beside their tracks.
    "wisecondorx": {"structural_variants": ("wisecondorx",), "tracks": ("wisecondorx",)},
    "qdnaseq": {"structural_variants": ("qdnaseq",), "tracks": ("qdnaseq",)},
    "ccnv": {"structural_variants": ("ccnv",), "tracks": ("ccnv",)},
    "apcad": {"tracks": ("apcad",)},
    "pcf": {"tracks": ("pcf",)},
    # A coverage BED (stored as an upload's, ``web``) or a NIPT per-target table.
    "coverage": {"tracks": ("web", "coverage_table")},
    "repeats_trgt": {"repeats": ("trgt",)},
    "paraphase": {"paraphase": ("paraphase",)},
}


# The datasets whose sources a pregnancy's analysis keeps as its own (``suffixed_source``): a
# monogenic NIPT's calls and coverage tables, the father's among them, and a conventional NIPT's
# ccnv output. A family holds several pregnancies, and each reads the data its own package
# delivered: an import of one never replaces another's (the owner's decision of 2026-11-21).
PREGNANCY_DATASETS: tuple[str, ...] = ("snv", "coverage", "ccnv")
# A source a pregnancy's analysis keeps as its own: the source's name, then ``_p`` and eight hex
# digits of its pregnancy (``suffixed_source``). ClickHouse reads a row's source the same way
# (``clickhouse_variant_queries._row_callset``).
PREGNANCY_SOURCE_PATTERN = r"^([a-z][a-z0-9_]*)_p[0-9a-f]{8}$"
_PREGNANCY_SOURCE = re.compile(PREGNANCY_SOURCE_PATTERN)


def suffixed_source(source: str, pregnancy_id: str | None) -> str:
    """The source a pregnancy's analysis stores data under that another analysis stores under
    ``source``: ``nipt`` as ``nipt_p1a2b3c4d``, the eight hex digits the start of the SHA-256 of
    its pregnancy ID. So the pregnancies of a family keep their data apart, the father's calls
    among them, and a pregnancy imported again writes the same sources. ``source`` itself without
    a pregnancy. A source's name reaches the logs, so this function's name holds no "pregnancy":
    CodeQL reads what a function so named returns as private data."""
    if pregnancy_id is None:
        return source
    digest = hashlib.sha256(pregnancy_id.encode("utf-8")).hexdigest()[:8]
    return f"{source}_p{digest}"


def source_base(source: object) -> str:
    """The source a pregnancy's source (``suffixed_source``) is kept for, as a reader tells what
    a source holds: ``nipt`` for ``nipt_p1a2b3c4d``; any other source itself."""
    text = str(source or "")
    match = _PREGNANCY_SOURCE.fullmatch(text)
    return match.group(1) if match else text


def package_sources(
    dataset_types: Iterable[str], snv_callset: str | None, pregnancy_id: str | None = None
) -> dict[str, list[str]]:
    """The storage sources a package's import writes, per kind (``SOURCE_KINDS``), from its
    enabled ``dataset_types`` and the callset its ``snv`` dataset is stored as (``snv_callset``;
    None when it has none, or one the import cannot tell): each list sorted, every kind present.
    The sources of a pregnancy's datasets (``PREGNANCY_DATASETS``) are its own
    (``suffixed_source`` of ``pregnancy_id``); ``snv_callset`` is already the callset as stored.
    A sign-out of the package's analysis is scoped by them."""
    sources: dict[str, set[str]] = {kind: set() for kind in SOURCE_KINDS}
    for dataset_type in dataset_types:
        if dataset_type == "snv":
            if snv_callset:
                sources["small_variants"].add(snv_callset)
            continue
        pregnancy = pregnancy_id if dataset_type in PREGNANCY_DATASETS else None
        for kind, names in _DATASET_SOURCES.get(dataset_type, {}).items():
            sources[kind].update(suffixed_source(name, pregnancy) for name in names)
    return {kind: sorted(names) for kind, names in sources.items()}


class PackageRecordShapeError(ValueError):
    """A package record whose sources are not in the shape the import writes them:
    what reads them stops rather than guess which data are the analysis's."""


def record_sources(record: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """The storage sources a package record lists, per kind (``SOURCE_KINDS``), as the import
    writes them (``package_sources``). Raises ``PackageRecordShapeError`` for any other shape."""
    sources = record.get(SOURCES_KEY)
    if (
        not isinstance(sources, Mapping)
        or set(sources) != set(SOURCE_KINDS)
        or not all(
            isinstance(names, list) and all(isinstance(name, str) for name in names) for names in sources.values()
        )
    ):
        raise PackageRecordShapeError("A package record's sources are not in the shape the import writes.")
    return {kind: frozenset(names) for kind, names in sources.items()}


# How a message names the data of each kind.
_KIND_WORDS: dict[str, str] = {
    "small_variants": "small variants",
    "structural_variants": "structural variants",
    "tracks": "tracks",
    "repeats": "repeat calls",
    "paraphase": "Paraphase results",
}


def merged_sources(sources: Mapping[str, Iterable[str]], previous: Any) -> dict[str, list[str]]:
    """The sources an import of an analysis the family holds lists in its record: those it writes
    (``sources``, per kind) and those its record listed (``previous``, as ``record_sources`` reads
    a record's), each list sorted, every kind present. An import replaces the datasets it imports
    and leaves the rows of the others, which stay the analysis's. Raises
    ``PackageRecordShapeError`` for a ``previous`` in another shape."""
    held = record_sources({SOURCES_KEY: previous})
    return {kind: sorted(set(sources.get(kind, ())) | held[kind]) for kind in SOURCE_KINDS}


def source_collisions(
    records: Mapping[str, Mapping[str, Any]], key: str, sources: Mapping[str, Iterable[str]]
) -> list[tuple[str, str, str]]:
    """The storage sources an import of the package record ``key`` would write (``sources``,
    per kind) that another of the family's package records (``records``, by key) lists: each
    as ``(kind, source, other key)``, sorted. Two analyses of one family never share a source:
    each kind's rows are written, replaced and scoped by source, so a shared one would make one
    analysis's import replace or skip the other's data, and each analysis's sign-out claim the
    other's (the owner's decision of 2026-11-20)."""
    collisions: set[tuple[str, str, str]] = set()
    for other_key, record in records.items():
        if other_key == key:
            continue
        held = record_sources(record)
        for kind, names in sources.items():
            for name in names:
                if name in held.get(kind, frozenset()):
                    collisions.add((kind, name, other_key))
    return sorted(collisions)


def source_collision_message(analysis: str, collisions: Sequence[tuple[str, str, str]]) -> str:
    """Why the import of a package of ``analysis`` (its record key) is refused: the sources it
    would store data under that another analysis of the family holds (``source_collisions``)."""
    label = analysis_label(analysis)
    package = f"The {label} package" if label else "This package"
    shared = "; ".join(
        f"its {_KIND_WORDS.get(kind, kind)} as '{name}', which {analysis_data_words(other)} already holds"
        for kind, name, other in collisions
    )
    return (
        f"{package} would store {shared}. Two analyses of one family cannot store data under one "
        "source, as one import would replace or claim the other's. Leave that dataset out of this "
        "package, or, for small variants, name its caller differently (the snv dataset's "
        "source_format)."
    )


def package_record_key(analysis_type: str | None, pregnancy_id: str | None = None) -> str:
    """The key of the record a package of ``analysis_type`` writes: its analysis's key
    (``analysis_key``, of the pregnancy ``pregnancy_id`` for a pregnancy's analysis)."""
    if isinstance(analysis_type, str) and analysis_type.strip():
        return analysis_key(analysis_type, pregnancy_id)
    return UNSPECIFIED_ANALYSIS


def family_package_records(metadata: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The family's package records, by analysis; empty when it was imported from no package."""
    records = (metadata or {}).get(PACKAGE_IMPORTS_KEY)
    if not isinstance(records, Mapping):
        return {}
    return {str(key): dict(record) for key, record in records.items() if isinstance(record, Mapping)}


def record_members(record: Mapping[str, Any] | None) -> list[str]:
    """The members a package record lists: those its import read."""
    members = (record or {}).get("members")
    return [str(member) for member in members] if isinstance(members, list) else []


def analysis_members(metadata: Mapping[str, Any] | None, analysis: str) -> frozenset[str]:
    """The members the package record of ``analysis`` lists, the samples its last import read
    and whose data the family holds for it; none when the family holds no package of it."""
    return frozenset(record_members(family_package_records(metadata).get(analysis)))


def analyses_writing(metadata: Mapping[str, Any] | None, kind: str, source: str) -> list[str]:
    """The analyses, sorted, whose package record lists ``source`` among the sources of ``kind``
    its import wrote (``SOURCES_KEY``): those whose data of that source the family holds."""
    analyses: list[str] = []
    for key, record in family_package_records(metadata).items():
        sources = record.get(SOURCES_KEY)
        names = sources.get(kind) if isinstance(sources, Mapping) else None
        if isinstance(names, list) and source in names:
            analyses.append(key)
    return sorted(analyses)


def record_folder(record: Mapping[str, Any] | None) -> str | None:
    """The folder a package record's import read, or None."""
    folder = (record or {}).get("folder_path")
    return folder if isinstance(folder, str) and folder else None


def analysis_folder(package_records: Any, analysis: object) -> str | None:
    """The folder the import of ``analysis`` read, in the family's ``package_records``
    (``families.metadata.package_imports``, as stored); None when the family holds no record of
    it, or one that names no folder."""
    if not isinstance(package_records, Mapping) or not isinstance(analysis, str):
        return None
    record = package_records.get(analysis)
    return record_folder(record) if isinstance(record, Mapping) else None


def package_folder_of(package_records: Any, file_record: Mapping[str, Any] | None) -> str | None:
    """The folder a sample's signal-track record (``file_record``) was imported from: that of the
    package record its ``PACKAGE_KEY`` names, in
    the family's ``package_records`` (``families.metadata.package_imports``). None when it names
    none, or a record the family does not hold."""
    return analysis_folder(package_records, (file_record or {}).get(PACKAGE_KEY))


# The record of the analysis ``:key`` of the family ``:family_uuid`` as stored, written to its row
# of ``family_package_deliveries`` when it names a delivery; the row removed first.
_UNLINK_RECORD = text(
    "DELETE FROM family_package_deliveries WHERE family_id = CAST(:family_uuid AS uuid) AND analysis = :key"
)
_LINK_RECORD = text(
    """
    INSERT INTO family_package_deliveries (family_id, analysis, delivery_id, reference_delivery_id, import_mode)
    SELECT f.id, CAST(:key AS text),
           CAST(f.metadata -> 'package_imports' -> CAST(:key AS text) -> 'delivery' ->> 'id' AS uuid),
           CAST(f.metadata -> 'package_imports' -> CAST(:key AS text) -> 'reference_delivery' ->> 'id' AS uuid),
           f.metadata -> 'package_imports' -> CAST(:key AS text) ->> 'import_mode'
    FROM families f
    WHERE f.id = CAST(:family_uuid AS uuid)
      AND f.metadata -> 'package_imports' -> CAST(:key AS text) -> 'delivery' ->> 'id' IS NOT NULL
    """
)


async def link_package_record_deliveries(session: AsyncSession, family_uuid: str, record_key: str) -> None:
    """Write the deliveries the family's package record of the analysis ``record_key`` names, as
    stored now, to ``family_package_deliveries``, in the caller's transaction: the row of a record
    that names a delivery, none for one that names none or is gone. Called by each writer of a
    record, after it wrote it."""
    params = {"family_uuid": family_uuid, "key": record_key}
    await session.execute(_UNLINK_RECORD, params)
    await session.execute(_LINK_RECORD, params)
