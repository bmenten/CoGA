from __future__ import annotations

from hashlib import blake2b
from typing import Any, Iterable, Mapping

from ..core.clickhouse import clickhouse_dataset_key
from ..core.config import settings
from .data_scope import normalize_chromosome


def _require_clickhouse_identifier(value: str) -> str:
    # Normalize any assembly name to a ClickHouse-safe dataset key (shared with
    # the read paths) so e.g. "T2T CHM13v2.0" ingests and queries automatically.
    return clickhouse_dataset_key(value)


def _small_table_name(assembly_name: str, suffix: str) -> str:
    dataset = _require_clickhouse_identifier(assembly_name)
    return f"{settings.clickhouse_database}.`{dataset}/SNV_INDEL/{suffix}`"


# The partition key of the family-scoped SV tables (details, key lookup, entries) and of
# ``INTERVAL/entries``: a bucket of families. Every reader and every delete names the family, so a
# delete (``ALTER TABLE … DELETE``) rewrites the parts of its family's bucket alone, a 32nd of the
# table, where merges would otherwise put the family's rows in parts shared with the whole cohort.
# One partition per family would keep a part or more per family: at 1,000 families, reads and
# mutations that pass over every part became slower than the rewrites they spare. The sort keys
# hold ``family_guid``, so no merge has rows of two families to join.
FAMILY_BUCKET_PARTITION = "modulo(cityHash64(family_guid), 32)"


def family_data_version(count: int | None, total: int | None) -> str:
    """A family's data version from the token count and sum over its rows in a
    ``family_data_version`` table: each write appends a random token, so both move on every
    write. A family never written reads ``0:0``."""
    return f"{int(count or 0)}:{int(total or 0)}"


def _structural_table_name(assembly_name: str, suffix: str) -> str:
    dataset = _require_clickhouse_identifier(assembly_name)
    return f"{settings.clickhouse_database}.`{dataset}/SV/{suffix}`"


def _expected_clickhouse_variant_tables(assembly_name: str) -> list[tuple[str, str, str]]:
    dataset = _require_clickhouse_identifier(assembly_name)
    return [
        ("small_variants", "table", f"{dataset}/SNV_INDEL/variants/details"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/variants/annotations"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/variants/annotation_index"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/variants/gene_index"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/entries"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/family_variant_summary"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/family_sample_variant_summary"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/carriers"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/carrier_generations"),
        ("structural_variants", "table", f"{dataset}/SV/variants/details"),
        ("structural_variants", "table", f"{dataset}/SV/key_lookup"),
        ("structural_variants", "table", f"{dataset}/SV/entries"),
        ("structural_variants", "table", f"{dataset}/SV/cohort_sites"),
        ("small_variants", "table", f"{dataset}/SNV_INDEL/family_data_version"),
        ("structural_variants", "table", f"{dataset}/SV/family_data_version"),
        ("interval_tracks", "table", f"{dataset}/INTERVAL/entries"),
        ("interval_tracks", "table", f"{dataset}/INTERVAL/family_data_version"),
    ]


def _stable_uint64(*parts: Any) -> int:
    payload = "||".join(str(part) for part in parts).encode()
    return int.from_bytes(blake2b(payload, digest_size=8).digest(), byteorder="big", signed=False)


def build_small_variant_id(chrom: str, start: int, ref: str, alt: str) -> str:
    return f"{normalize_chromosome(chrom)}-{int(start)}-{ref}-{alt}"


def small_variant_loci(variant_id: str) -> set[tuple[str, int]]:
    """The chromosomes and positions at which a small variant stored as ``variant_id`` can
    sit, for a read that finds its rows in a shared table by the sort key (``chrom, pos``).

    Every stored id is :func:`build_small_variant_id`'s ``chrom-pos-ref-alt``, built from
    the row's own chromosome and position. A contig name or an ALT allele can itself hold a
    ``-``, so every split into a contig, a whole-number position, a REF and an ALT is
    listed, with the contig both as written and normalized; the split that built the id is
    one of them. An id with no such split names no stored variant.
    """
    parts = str(variant_id).split("-")
    loci: set[tuple[str, int]] = set()
    for index in range(1, len(parts) - 2):
        if not parts[index].isdigit():
            continue
        chrom, position = "-".join(parts[:index]), int(parts[index])
        loci.update({(chrom, position), (normalize_chromosome(chrom), position)})
    return loci


def small_variant_xpos_keys(assembly_name: str, variant_ids: Iterable[str]) -> tuple[tuple[int, int], ...]:
    """Candidate ``(xpos, key)`` sort-key pairs for ``variant_ids``.

    When every id parses into at least one ``(chrom, pos)`` locus, the returned pairs enable
    primary-key pruning on ClickHouse tables sorted by ``(xpos, key, ...)``. Returns an empty
    tuple if any id has no coordinate locus so callers fall back to filtering on ``variantId``.
    """
    pairs: list[tuple[int, int]] = []
    seen: set[tuple[int, int]] = set()
    for raw_id in variant_ids:
        variant_id = str(raw_id).strip()
        if not variant_id:
            continue
        loci = small_variant_loci(variant_id)
        if not loci:
            return ()
        key = small_variant_key(assembly_name, variant_id)
        for chrom, pos in loci:
            pair = (_xpos(chrom, pos), key)
            if pair not in seen:
                seen.add(pair)
                pairs.append(pair)
    return tuple(pairs)


def build_structural_variant_id(
    chrom: str,
    start: int,
    end: int,
    sv_type: str,
    *,
    remote_chr: str | None = None,
    remote_start: int | None = None,
    remote_end: int | None = None,
    source: str | None = None,
    discriminator: str | None = None,
) -> str:
    """Stable id for a structural variant within a family.

    Without the suffixes it names an uploaded SV and a package's NeedlR call alike:
    one event called by either has one id, so the reviews and the SV gene index,
    which attach by the id, cover every caller's call of it. The storage key names the
    source whatever the id holds (:func:`structural_variant_key`), so two callers' rows
    never collide in storage.

    ``source`` and ``discriminator`` are optional suffixes that keep distinct calls
    apart when coordinates and type alone are not unique:

    * ``source`` separates callers that legitimately call the same event: a depth-based
      CNV DEL and an alignment-based SV DEL at the same coordinates are two independent
      pieces of evidence, not one row to overwrite.
    * ``discriminator`` separates same-coordinate, same-type calls from one caller --
      insertions in particular share a breakpoint and differ only in inserted sequence.
    """
    parts = [
        normalize_chromosome(chrom),
        str(int(start)),
        str(int(end)),
        str(sv_type or ""),
        normalize_chromosome(remote_chr) if remote_chr else "",
        "" if remote_start is None else str(int(remote_start)),
        "" if remote_end is None else str(int(remote_end)),
    ]
    variant_id = "-".join(parts)
    if source:
        variant_id = f"{variant_id}-{source}"
    if discriminator:
        variant_id = f"{variant_id}-{discriminator}"
    return variant_id


# A call's event within its SV id: its REF, its ALT and the length the SV list measures it by,
# without its sign (``structural_variant_ingest.sv_event``). Two calls of one position, type
# and mate are two events when these differ, insertions in particular.
SvEvent = tuple[str, str, int]


def event_discriminators(
    events: Iterable[tuple[str, SvEvent]],
    *,
    plain_lengths: Mapping[str, int] | None = None,
) -> dict[tuple[str, SvEvent], str | None]:
    """The discriminator of each event, by ``(id, event)``, among the events that share an
    id (``build_structural_variant_id`` without one): None for the event that keeps the id,
    else a suffix that keeps it apart, its length (an ALT's own length for an event of none,
    such as a breakend), then ``.2``, ``.3`` where that is taken.

    The event that keeps the id is the one whose length ``plain_lengths`` names for the id
    (the length of the SV already stored under it, so a later file's call of that SV keeps
    its id; an id it does not name has no SV stored), else the first in a fixed order: by
    length, then REF and ALT. The order
    is the events', never their lines': a file read in another order, or the samples' files
    in another order, give each event the id it had. Following the lines would let a
    changed input move a review to the other event.
    """
    by_id: dict[str, set[SvEvent]] = {}
    for variant_id, event in events:
        by_id.setdefault(variant_id, set()).add(event)
    discriminators: dict[tuple[str, SvEvent], str | None] = {}
    for variant_id, distinct in by_id.items():
        ordered = sorted(distinct, key=_event_order)
        if plain_lengths is not None and variant_id in plain_lengths:
            plain = next((event for event in ordered if event[2] == plain_lengths[variant_id]), None)
        else:
            plain = ordered[0]
        used: set[str] = set()
        for event in ordered:
            if event == plain:
                discriminators[(variant_id, event)] = None
                continue
            suffix = str(event[2] or len(event[1]))
            candidate, attempt = suffix, 1
            while candidate in used:
                attempt += 1
                candidate = f"{suffix}.{attempt}"
            used.add(candidate)
            discriminators[(variant_id, event)] = candidate
    return discriminators


def _event_order(event: SvEvent) -> tuple[int, str, str]:
    """An event's place among the events of one id: by length, then REF and ALT."""
    ref, alt, length = event
    return (length, ref, alt)


def small_variant_key(assembly_name: str, variant_id: str) -> int:
    """The storage key of a small variant: the same for every family and callset.

    The shared tables (``variants/details``, the annotations and their indexes) are keyed
    by it, so every family and callset finds the one annotation of a variant. A family's
    ``entries`` rows add the callset to the row identity (their sort key ends with
    ``key, source``), so a clair3 call and a GLIMPSE2 imputation of one variant are two rows.
    """
    return _stable_uint64("small", assembly_name, variant_id)


# The bases an allele CoGA keys is written in: a symbolic ALT (``<DEL>``), a spanning
# deletion (``*``) or a missing one (``.``) names no allele to match.
_ALLELE_BASES = frozenset("ACGTN")


def minimal_allele_id(chrom: str, pos: int, ref: str, alt: str) -> str | None:
    """One ALT of a record in its minimal form, without a reference genome, as
    ``chrom-pos-ref-alt``: the chromosome canonical (``chr`` taken off, ``MT`` as ``M``), the
    bases upper case, then the suffix REF and ALT share taken off, then the prefix they share
    taken off down to one anchor base, the position moving with it. The second ALT of
    ``1 100 AT A,ATT`` is ``1-100-A-AT``, as ClinVar writes that allele.

    None for an ALT that is no sequence of bases (symbolic, ``*``, ``.``), or a REF that is
    none. The form is not left-aligned: that needs the reference genome."""
    ref, alt = ref.strip().upper(), alt.strip().upper()
    if not ref or not alt or not set(ref) <= _ALLELE_BASES or not set(alt) <= _ALLELE_BASES:
        return None
    while len(ref) > 1 and len(alt) > 1 and ref[-1] == alt[-1]:
        ref, alt = ref[:-1], alt[:-1]
    start = int(pos)
    while len(ref) > 1 and len(alt) > 1 and ref[0] == alt[0]:
        ref, alt, start = ref[1:], alt[1:], start + 1
    canonical = normalize_chromosome(chrom)
    if canonical.upper() in {"M", "MT"}:
        canonical = "M"
    return build_small_variant_id(canonical, start, ref, alt)


def small_allele_key(assembly_name: str, allele_id: str) -> int:
    """The key of one allele in its minimal form (:func:`minimal_allele_id`): the same for a
    family's row and a ClinVar record of that allele, however each writes it. Unlike
    :func:`small_variant_key`, which hashes the record as the VCF writes it, it joins a record
    to a ClinVar release."""
    return _stable_uint64("allele", assembly_name, allele_id)


def record_allele_keys(assembly_name: str, chrom: str, pos: int, ref: str, alt: str) -> list[int]:
    """The allele key of each ALT of a record as CoGA stores it (``G,T`` for a multi-allelic
    one), in the order of its ALTs; an ALT that names no allele has none. What
    ``entries.allele_keys`` holds, and what a reader of a ClinVar release looks a record up by."""
    return [
        small_allele_key(assembly_name, allele)
        for each in alt.split(",")
        if (allele := minimal_allele_id(chrom, pos, ref, each)) is not None
    ]


def record_alleles(variant_id: str) -> str:
    """The alleles of a small variant, from its ID (:func:`build_small_variant_id`), as one text:
    each ALT in its minimal form (:func:`minimal_allele_id`), sorted. Two spellings of one
    variant (``1-100-AT-ATT`` and ``1-100-A-AT``) share it, and a record of several ALTs
    shares it with a record of the same ALTs alone. The ID itself for a variant whose ID names no
    locus or whose ALTs are not all sequences of bases."""
    parts = variant_id.split("-")
    if len(parts) != 4 or not parts[1].isdigit():
        return variant_id
    chrom, pos, ref, alts = parts
    alleles = [minimal_allele_id(chrom, int(pos), ref, alt) for alt in alts.split(",")]
    named = sorted(allele for allele in alleles if allele is not None)
    return ",".join(named) if len(named) == len(alleles) else variant_id


def structural_variant_key(
    assembly_name: str, family_uuid: str, variant_id: str, *, source: str
) -> int:
    """The storage key of one caller's call of an SV in one family.

    It hashes the source because the variant id need not name the caller: a per-sample
    upload's id is ``chrom-start-end-type---``, so a Sniffles and a Spectre call at the same
    coordinates share it, as a package's NeedlR call of the same event does. Keyed on the
    id alone, the two calls would share one ``entries`` row identity, one
    ``variants/details`` row and one ``key_lookup`` row, and a part merge would keep only one
    of them. The id stays as it is: reviews and the SV gene index attach by it.
    """
    return _stable_uint64("structural", assembly_name, family_uuid, variant_id, source)


# The highest chromosome rank whose xpos a UInt64 column holds for every UInt32 position.
_MAX_XPOS_RANK = (2**64 - 1 - (2**32 - 1)) // 1_000_000_000


def _xpos(chrom: str, pos: int) -> int:
    """The variant's place in the genome as ``entries`` sorts it: its chromosome's rank times
    10^9 plus its position (a negative position as 0). What a reader's bounds are computed
    with, as the rows were written with it (the Explorer's windows rely on both agreeing)."""
    normalized = normalize_chromosome(chrom).upper()
    rank_map = {
        "X": 23,
        "Y": 24,
        "M": 25,
        "MT": 25,
    }
    try:
        rank = int(normalized)
    except ValueError:
        rank = rank_map.get(normalized, 99)
    if not 0 <= rank <= _MAX_XPOS_RANK:
        # A contig named by a negative or an enormous number ranks with the other
        # contigs: its xpos would not fit the UInt64 column, and the insert of
        # every record of the batch would fail.
        rank = 99
    return (rank * 1_000_000_000) + max(int(pos), 0)
