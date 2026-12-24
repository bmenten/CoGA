"""Constants and small helpers the variant search shares: the inheritance-mode names and limits,
chromosome and gene-term normalisation, JSON payload readers and the annotation pickers."""

from __future__ import annotations

import json
import re
from typing import Any, Final, Iterable, Mapping, Protocol, Sequence
from fastapi import HTTPException
from ..schemas import SmallVariantTranscriptOut
from .clickhouse_variant_ids import _small_table_name
from .data_scope import chromosome_aliases, normalize_chromosome
from .variant_annotation_parser import MANE_REFSEQ_KEY
from .access_control import unique_strings
from .stored_values import unique_strings as _stored_unique_strings
from .family_metadata_context import FamilyMetadataContext
from .compound_het_phase import CONFIDENT_REFERENCE_MIN_DP, PHASE_CIS, PHASE_TRANS, PHASE_UNKNOWN
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .clickhouse_variant_records import (
    Region,
    _casefold,
    _coerce_float,
    _annotation_text,
    _annotation_bool,
    _annotation_rank,
    _annotation_gene,
    _annotation_gene_id,
    _annotation_effect,
)
from .vcf_fields import field_int


class _SearchAssembly(Protocol):
    """What a condition over the shared annotation tables reads of its search: the
    assembly whose tables it queries. A family's context, or the Variant Explorer's scope."""

    @property
    def assembly_name(self) -> str | None: ...


# Callset ``source`` values that hold imputed (not directly-called) genotypes.
# These are excluded by default from the diagnostic per-family small-variant list,
# counts, and summary (matching the global Variant Explorer's default), but remain
# available to callers that request a source explicitly — the phased-marker /
# relative-haplotype colouring and sample-integrity QC readers. The Variant Explorer
# hides the same sources unless asked to include them.
IMPUTED_SMALL_VARIANT_SOURCES: tuple[str, ...] = ("glimpse2", "shapeit")


# A monogenic NIPT's callset stored one variant-only VCF per sample (the plasma and the
# father; family_package_nipt): a sample without a call at a variant had no alt read
# there, and a Mutect2 tumour-only GT says 0/1 whatever the allele fraction, so a reader
# that needs genotypes takes them from the allele depths (vaf_genotype).
NIPT_SMALL_VARIANT_SOURCE: Final = "nipt"


PER_SAMPLE_SMALL_VARIANT_SOURCES: tuple[str, ...] = (NIPT_SMALL_VARIANT_SOURCE,)


def vaf_genotype(ad: Sequence[Any] | None, gt: str, *, min_depth: int = 10) -> str:
    """A per-sample call's genotype from its allele depths: hom-alt from an alt fraction
    of 0.80, het from 0.20 (the R NIPT-M classes), else reference; no call below
    ``min_depth`` reads. The GT itself when there are no allele depths."""
    depths = [int(value) for value in (ad or []) if value is not None]
    if len(depths) < 2:
        return gt
    total = sum(depths)
    if total < min_depth:
        return "./."
    fraction = depths[1] / total
    if fraction >= 0.80:
        return "1/1"
    if fraction >= 0.20:
        return "0/1"
    return "0/0"


# One entry of an interval list: chr:start-end, with a hyphen or an en dash, or chr:position
# for one base; thousands separators are allowed. A BED line ("chr start end") is not read:
# BED is 0-based, and taken as 1-based its interval would shift by a base.
_INTERVAL_PATTERN = re.compile(
    r"^\s*(?P<chr>[^:\s]+)\s*:\s*(?P<start>\d[\d,]*)\s*(?:[-\u2013]\s*(?P<end>\d[\d,]*)\s*)?$"
)


_GENE_QUERY_SPLIT = re.compile(r"[\s,;]+")


# Phase of a compound-het pair as derived from the caller's own phasing or the family's
# genotypes (compound_het_phase), distinct from the curator's `phase_status` on a saved
# group review. `cis` never reaches a response: a cis pair is not a compound-het
# candidate, so it is dropped rather than reported.
COMPOUND_HET_PHASE_TRANS = PHASE_TRANS


COMPOUND_HET_PHASE_CIS = PHASE_CIS


COMPOUND_HET_PHASE_UNKNOWN = PHASE_UNKNOWN


# Minimum parental depth to trust a homozygous-reference call when calling de novo;
# a low-coverage ref parent could be a missed heterozygote (false de novo). Tracing a
# compound-het pair through the parents asks the same of a reference call.
_DE_NOVO_MIN_PARENT_DP = CONFIDENT_REFERENCE_MIN_DP


# Chromosome X as the entries table may name it, which the X-linked and homozygous recessive
# modes read (``_small_inheritance_mode_clauses``).
_X_CHROMOSOME_NAMES: Final[tuple[str, ...]] = ("X", "chrX", "23", "chr23")


# The last position of a chromosome in xpos (its rank × 10⁹ + the position).
_XPOS_LAST_POSITION: Final = 999_999_999


def xpos_positions(xpos_values: Iterable[int]) -> tuple[int, ...]:
    """The distinct positions, sorted, of variants given by ``xpos`` (rank × 10⁹ + position)."""
    return tuple(sorted({int(xpos) % (_XPOS_LAST_POSITION + 1) for xpos in xpos_values}))


_COMPOUND_HET_INHERITANCE = "compound_het"


_RECESSIVE_INHERITANCE = "recessive"


_RECESSIVE_HOMOZYGOUS_INHERITANCE = "recessive_homozygous"


_DE_NOVO_DOMINANT_INHERITANCE = "de_novo_dominant"


# Dominant with incomplete penetrance: one copy in every affected member, as de novo / dominant
# asks, whatever an unaffected member carries, so a variant a parent who does not show the
# disorder passed on is kept (the owner's decision of 2026-12-01: every gene).
_DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE = "dominant_incomplete_penetrance"


_X_LINKED_INHERITANCE = "x_linked"


# Every variant the other filters keep, as with no mode, with the compound-het pairs among them
# listed by gene, as the compound-het mode lists them (``_inheritance_result_items``).
_ALL_COMPOUND_HET_GROUPED_INHERITANCE = "all_compound_het_grouped"


_PAIR_BASED_SMALL_INHERITANCE = {
    _COMPOUND_HET_INHERITANCE,
    _RECESSIVE_INHERITANCE,
    _ALL_COMPOUND_HET_GROUPED_INHERITANCE,
}


_SMALL_INHERITANCE_MIN_CANDIDATE_ROWS = 1000


_SMALL_INHERITANCE_MAX_CANDIDATE_ROWS = 5000


_SMALL_INHERITANCE_PAGE_CANDIDATE_MULTIPLIER = 25


_SMALL_COUNT_LIMIT = 10001


# Other spellings of a mode, read as that mode. "de_novo" is none: it is the NIPT list's fetal de
# novo view (nipt_service.DE_NOVO), another filter than the family's de novo / dominant mode, so a
# search saved on the NIPT page that reaches this list is refused, as the NIPT list's other views
# are. The family small-variant page sends a mode only by these names
# (SMALL_VARIANT_INHERITANCE_MODES and SMALL_VARIANT_INHERITANCE_ALIASES in smallVariantInheritance.ts);
# test_small_variant_page_sends_what_the_list_reads.py keeps the lists equal.
_SMALL_INHERITANCE_ALIASES = {
    "compound_heterozygous": _COMPOUND_HET_INHERITANCE,
    "recessive_hom": _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    "homozygous_recessive": _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    "dominant": _DE_NOVO_DOMINANT_INHERITANCE,
    "xlinked": _X_LINKED_INHERITANCE,
    "x_linked_recessive": _X_LINKED_INHERITANCE,
}


_SUPPORTED_SMALL_INHERITANCE = {
    _COMPOUND_HET_INHERITANCE,
    _RECESSIVE_INHERITANCE,
    _ALL_COMPOUND_HET_GROUPED_INHERITANCE,
    _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    _DE_NOVO_DOMINANT_INHERITANCE,
    _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE,
    _X_LINKED_INHERITANCE,
}


def _small_annotation_table_name(assembly_name: str) -> str:
    return _small_table_name(assembly_name, "variants/annotations")


def _small_annotation_index_table_name(assembly_name: str) -> str:
    return _small_table_name(assembly_name, "variants/annotation_index")


def _small_annotation_gene_index_table_name(assembly_name: str) -> str:
    return _small_table_name(assembly_name, "variants/gene_index")


def _clickhouse_sample_ids(sample_names: Iterable[str]) -> list[str]:
    """The IDs the calls of these samples are stored under in ClickHouse: each sample's
    ID, once."""
    return unique_strings(sample_names, strip=True)


def _visible_clickhouse_sample_ids(context: FamilyMetadataContext) -> list[str]:
    """The IDs of the calls the family shows: those of its active members
    (``build_family_metadata_context``). The Variant Explorer reads each family's calls by
    the same rule (``variant_explorer_service._shown_calls``)."""
    return _clickhouse_sample_ids(context.sample_name_to_uuid)


def _shown_member_clauses(context: FamilyMetadataContext, params: dict[str, Any]) -> list[str]:
    """The rows (alias ``e``, of the small variants or the SVs) the family lists for the members
    it shows: a row holds a call of one of them, and one of them carries the ALT allele wherever a
    sample the family does not show does (the owner's decision of 2026-12-24). A member taken
    out of the family keeps its calls in the family's rows, so a variant such a member alone
    carries is left out; one nobody carries is kept. Binds ``visible_sample_ids``. Without a
    member the family lists nothing."""
    visible_sample_ids = _visible_clickhouse_sample_ids(context)
    if not visible_sample_ids:
        return ["0"]
    params["visible_sample_ids"] = visible_sample_ids
    carries_alt = clickhouse_genotype_condition("gt", ALT_CLASSES, param="carried_gts", params=params)
    # Whether another sample carries it is asked first: that tests no genotype of a row that
    # holds the members' calls alone, as every row of most families does.
    another_carries, member_carries = (
        f"arrayExists((sample_id, gt) -> sample_id {samples} %(visible_sample_ids)s AND {carries_alt}, "
        "e.calls.sampleId, e.calls.gt)"
        for samples in ("NOT IN", "IN")
    )
    return [
        "hasAny(e.calls.sampleId, %(visible_sample_ids)s)",
        f"(NOT {another_carries} OR {member_carries})",
    ]


def _stored_sample_id(stored_sample_id: Any) -> str:
    """The sample ID a stored call names its sample by."""
    return str(stored_sample_id or "").strip()


def _chromosome_options(chromosome: str) -> tuple[str, ...]:
    return tuple(chromosome_aliases(chromosome))


def _chromosome_match_key(chromosome: str) -> str:
    normalized = normalize_chromosome(chromosome).upper()
    return "MT" if normalized in {"M", "MT"} else normalized


def _clickhouse_chromosome_match_expr(expr: str) -> str:
    stripped = f"upper(if(startsWith(lower({expr}), 'chr'), substring({expr}, 4), {expr}))"
    return f"if({stripped} IN ('M', 'MT'), 'MT', {stripped})"


_string_list = _stored_unique_strings


def _listify(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _indexed(values: Any, index: int) -> Any:
    sequence = _listify(values)
    if index < len(sequence):
        return sequence[index]
    return None


def _int_list(value: Any) -> list[int]:
    result: list[int] = []
    for item in _listify(value):
        parsed = field_int(item)
        if parsed is not None:
            result.append(parsed)
    return result


def _float_list(value: Any) -> list[float]:
    result: list[float] = []
    for item in _listify(value):
        parsed = _coerce_float(item)
        if parsed is not None:
            result.append(parsed)
    return result


def _decode_json_payload(raw_value: Any) -> Any:
    if raw_value in (None, "", b""):
        return None
    if isinstance(raw_value, (dict, list)):
        return raw_value
    if isinstance(raw_value, bytes):
        raw_value = raw_value.decode()
    try:
        return json.loads(str(raw_value))
    except json.JSONDecodeError:
        return None


def _collect_annotations(payload: Any) -> list[dict[str, Any]]:
    """The annotations of a stored ``annotationsJson``, as the writer stores them
    (``clickhouse_variant_rows._json_payload``: ``{"annotations": [...]}``); none for a row
    read without one."""
    if not isinstance(payload, dict):
        return []
    return [item for item in payload["annotations"] if isinstance(item, dict)]


def _stored_set_annotations(detail: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The annotations of a stored set's details (``annotations_json``); none for no details."""
    return _collect_annotations(_decode_json_payload(detail.get("annotations_json")))


def _select_primary_annotation(annotations: Sequence[dict[str, Any]]) -> dict[str, Any]:
    return max(annotations, key=_annotation_rank, default={})


def _transcript_source(transcript_id: str | None) -> str | None:
    value = str(transcript_id or "").strip().upper()
    if not value:
        return None
    if value.startswith("ENST"):
        return "Ensembl"
    if value.startswith(("NM_", "NR_", "XM_", "XR_", "NG_")):
        return "RefSeq"
    return "Other"


def _small_transcript_annotations(
    annotations: Sequence[dict[str, Any]],
    primary_annotation: dict[str, Any],
) -> list[SmallVariantTranscriptOut]:
    transcripts: list[SmallVariantTranscriptOut] = []
    seen: set[tuple[str, str, str, str, str, str]] = set()
    for annotation in sorted(annotations, key=_annotation_rank, reverse=True):
        transcript_id = _annotation_text(annotation, "transcript_id")
        hgvsc = _annotation_text(annotation, "hgvsc")
        hgvsp = _annotation_text(annotation, "hgvsp")
        effect = _annotation_effect(annotation)
        impact = _annotation_text(annotation, "impact")
        alt_allele = _annotation_text(annotation, "alt_allele")
        if not any((transcript_id, hgvsc, hgvsp, effect, impact)):
            continue
        key = (
            transcript_id or "",
            hgvsc or "",
            hgvsp or "",
            effect or "",
            impact or "",
            alt_allele or "",
        )
        if key in seen:
            continue
        seen.add(key)
        # The primary annotation's fields are already carried by the flat VariantOut
        # fields (transcript_id / hgvsc / hgvsp / effect / ...), so omit it here
        # instead of serializing it twice per variant. The frontend reconstructs the
        # primary entry from those flat fields.
        if annotation is primary_annotation:
            continue
        transcripts.append(
            SmallVariantTranscriptOut(
                alt_allele=alt_allele,
                gene=_annotation_gene(annotation),
                gene_id=_annotation_gene_id(annotation),
                transcript_id=transcript_id,
                transcript_source=_transcript_source(transcript_id),
                feature_type=_annotation_text(annotation, "feature_type"),
                transcript_biotype=_annotation_text(annotation, "transcript_biotype"),
                impact=impact,
                effect=effect,
                hgvsc=hgvsc,
                hgvsp=hgvsp,
                exon=_annotation_text(annotation, "exon"),
                intron=_annotation_text(annotation, "intron"),
                canonical=_annotation_bool(annotation, "canonical"),
                mane_select=_annotation_bool(annotation, "mane_select"),
                mane_plus_clinical=_annotation_bool(annotation, "mane_plus_clinical"),
                mane_refseq_id=_annotation_text(annotation, MANE_REFSEQ_KEY),
                primary=False,
            )
        )
    return transcripts


def _normalize_gt(value: Any) -> str:
    """A stored genotype as the variant list shows it: as stored, ``./.`` for none. Only VCF's
    allele notation is stored (the import refuses a word such as ``HET``), and none
    is turned into another: a word read as a genotype here would be a no-call to every filter."""
    return str(value or "").strip() or "./."


def _small_type(ref: str, alt: str) -> str:
    if len(ref) == 1 and len(alt) == 1:
        return "SNV"
    return "INDEL"


def _split_gene_terms(raw_value: str | None) -> list[str]:
    return [term for term in _GENE_QUERY_SPLIT.split(str(raw_value or "").strip()) if term]


def _parse_interval_regions(raw_value: str | None, *, label: str = "Interval") -> list[Region]:
    """The regions of an interval list, one per line or ``;``-separated entry.

    An entry that cannot be read as written is refused (422) and named: skipped, it would
    leave the search covering less than the list asks. Blank entries are ignored.
    """
    regions: list[Region] = []
    for raw_entry in re.split(r"[\n;]+", str(raw_value or "")):
        entry = raw_entry.strip()
        if not entry:
            continue
        match = _INTERVAL_PATTERN.match(entry)
        if not match:
            raise HTTPException(
                status_code=422,
                detail=f"{label} {entry!r} is not chr:start-end.",
            )
        start = int(match.group("start").replace(",", ""))
        end = int((match.group("end") or match.group("start")).replace(",", ""))
        if end < start:
            raise HTTPException(
                status_code=422,
                detail=f"{label} {entry!r} ends before it starts.",
            )
        regions.append(Region(chr=normalize_chromosome(match.group("chr")), start=start, end=end))
    return regions


def _chromosome_filter_matches(chromosome: str, filter_chromosome: str) -> bool:
    """Whether a variant's chromosome is the one a chromosome filter names, as the SQL reads
    it (``e.chrom IN`` the filter's ``_chromosome_options``): the name with or without
    ``chr``, and chrM by any of its names (M, MT)."""
    options = {normalize_chromosome(option) for option in _chromosome_options(filter_chromosome)}
    return normalize_chromosome(chromosome) in options


def _variant_overlaps_regions(chr_value: str, start: int, end: int, regions: Sequence[Region]) -> bool:
    """Whether a variant overlaps one of the regions. The chromosomes are compared by
    ``_chromosome_match_key``, as the SQL region conditions compare them: in any capitals,
    with or without ``chr``, and chrM by any of its names, so an interval typed as ``x:…`` or
    a region on chrMT keeps what the SQL keeps. A region reaches from the lower of its two
    coordinates to the higher, as the SQL reads it."""
    chromosome = _chromosome_match_key(chr_value)
    return any(
        chromosome == _chromosome_match_key(region.chr)
        and start <= max(region.start, region.end)
        and end >= min(region.start, region.end)
        for region in regions
    )


def _gene_term_set(terms: Iterable[Any]) -> frozenset[str]:
    """Gene names as the SV record filter compares them: casefolded, the blank ones left out."""
    return frozenset(_casefold(term) for term in terms if str(term).strip())


def _text_contains_any(expr: str, *, prefix: str, values: Sequence[str], params: dict[str, Any]) -> str | None:
    clauses: list[str] = []
    for index, value in enumerate(values):
        text_value = str(value or "").strip()
        if not text_value:
            continue
        param = f"{prefix}_{index}"
        params[param] = text_value
        clauses.append(f"positionCaseInsensitive({expr}, %({param})s) > 0")
    return f"({' OR '.join(clauses)})" if clauses else None
