"""The structural-variant record: its calls and its in-memory match against a search's sample, gene, panel and
region filters."""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from typing import Any, Iterable, Sequence
from .data_scope import normalize_chromosome
from .family_metadata_context import FamilyMetadataContext
from .compound_het_phase import FamilyPedigree
from .genotypes import classify_genotype
from .family_variant_filters import (
    StructuralVariantQueryFilters,
    parse_structural_sample_filter,
    structural_variant_length_filters_match,
)
from .structural_variant_inheritance import structural_inheritance_by_child
from .clickhouse_variant_records import (
    Region,
    PanelFilterConstraints,
    StructuralVariantCall,
    StructuralVariantRecord,
    _casefold,
    _contains_casefold,
    _coerce_float,
)
from .vcf_fields import field_int
from .variant_query_common import (
    _chromosome_filter_matches,
    _chromosome_match_key,
    _collect_annotations,
    _decode_json_payload,
    _gene_term_set,
    _indexed,
    _listify,
    _normalize_gt,
    _stored_sample_id,
    _string_list,
)


@dataclass(frozen=True, slots=True)
class _RegionLookup:
    """Regions prepared to answer ``_variant_overlaps_regions`` by bisection: per chromosome
    (by ``_chromosome_match_key``, as that function compares them), the regions' starts in
    ascending order and, at each, the furthest end of the regions up to it.

    The regions that start at or before a variant's end are the first ones in that order,
    and one of them ends at or after the variant's start exactly when the furthest end among
    them does: the answer of testing every region, without testing every region."""

    starts: dict[str, list[int]]
    furthest_ends: dict[str, list[int]]

    @classmethod
    def of(cls, regions: Iterable[Region]) -> _RegionLookup:
        bounds: dict[str, list[tuple[int, int]]] = {}
        for region in regions:
            bounds.setdefault(_chromosome_match_key(region.chr), []).append((region.start, region.end))
        return cls._of_keyed(bounds)

    @classmethod
    def of_bounds(cls, chromosomes: Sequence[str], starts: Sequence[int], ends: Sequence[int]) -> _RegionLookup:
        """The lookup of regions read as a region condition binds them: parallel lists of
        chromosomes, already by their match key, and of starts and ends."""
        bounds: dict[str, list[tuple[int, int]]] = {}
        for chromosome, start, end in zip(chromosomes, starts, ends):
            bounds.setdefault(chromosome, []).append((start, end))
        return cls._of_keyed(bounds)

    @classmethod
    def _of_keyed(cls, bounds: dict[str, list[tuple[int, int]]]) -> _RegionLookup:
        starts: dict[str, list[int]] = {}
        furthest_ends: dict[str, list[int]] = {}
        for chromosome, unordered in bounds.items():
            # Each region from the lower of its coordinates to the higher, as
            # _variant_overlaps_regions and the SQL read it.
            chromosome_bounds = sorted((min(start, end), max(start, end)) for start, end in unordered)
            starts[chromosome] = [start for start, _end in chromosome_bounds]
            furthest: list[int] = []
            for _start, end in chromosome_bounds:
                furthest.append(end if not furthest or end > furthest[-1] else furthest[-1])
            furthest_ends[chromosome] = furthest
        return cls(starts=starts, furthest_ends=furthest_ends)

    def overlaps(self, chr_value: str, start: int, end: int) -> bool:
        """``_variant_overlaps_regions(chr_value, start, end, regions)``."""
        chromosome = _chromosome_match_key(chr_value)
        starts = self.starts.get(chromosome)
        if not starts:
            return False
        reached = bisect_right(starts, end)
        return reached > 0 and self.furthest_ends[chromosome][reached - 1] >= start


class _StructuralPanelMatch:
    """A gene panel, or the gene filter's genes (``_fetch_structural_gene_filter``), as the
    structural-variant record filter applies it (``_structural_record_matches``), prepared
    once per search: an SV whose annotation names
    one of the panel's genes (its entry's gene symbols, in any capitals), or that overlaps
    one of its regions by the SV region rule (``_structural_region_filter_condition``), is
    kept; a panel with neither keeps no SV. The SQL applies the same rule to the same
    regions (``_structural_panel_filter_condition``), whatever the panel's size. Matched on
    its genes alone, a panel would miss an SV in one of its genes whose annotation names that
    gene otherwise; matched on its regions alone, an SV whose annotation names one of its
    genes beside it (VEP's upstream and downstream genes).

    The regions are read only for an SV none of the panel's genes names, through a lookup
    built on first use from the regions the SQL binds (``_structural_region_bounds``), which
    answers by bisection what testing each region answers."""

    __slots__ = ("gene_terms", "_bounds", "_regions")

    def __init__(self, constraints: PanelFilterConstraints) -> None:
        self.gene_terms = _gene_term_set(constraints.genes)
        self._bounds = constraints.regions
        self._regions: _RegionLookup | None = None

    def keeps(self, record: StructuralVariantRecord) -> bool:
        if self.gene_terms and not self.gene_terms.isdisjoint(
            _casefold(symbol) for symbol in record.gene_symbols
        ):
            return True
        if not self._bounds:
            return False
        if self._regions is None:
            self._regions = _RegionLookup.of_bounds(*_structural_region_bounds(self._bounds))
        return self._regions.overlaps(record.chr, record.start, record.end)


# The SELECT columns of an SV row's calls (``e`` the entries table), in the order
# ``_structural_calls`` reads them back.
_STRUCTURAL_CALL_COLUMNS = """any(e.calls.sampleId) AS sample_ids,
            any(e.calls.gt) AS sample_gts,
            any(e.calls.qual) AS sample_quals,
            any(e.calls.readSupport) AS sample_read_supports,
            any(e.calls.filter) AS sample_filters,
            any(e.calls.cn) AS sample_copy_numbers"""


def _structural_calls(
    context: FamilyMetadataContext, columns: Sequence[Any]
) -> list[StructuralVariantCall]:
    """An SV row's calls of the family's shown samples, from its ``_STRUCTURAL_CALL_COLUMNS``:
    the calls the SV page lists, and the evidence of a CNV classification reads."""
    sample_ids, gts, quals, read_supports, filters, copy_numbers = columns
    calls: list[StructuralVariantCall] = []
    for index, sample_id in enumerate(_listify(sample_ids)):
        sample_name = _stored_sample_id(sample_id)
        if not sample_name or sample_name not in context.sample_name_to_uuid:
            continue
        calls.append(
            StructuralVariantCall(
                sample=sample_name,
                gt=_normalize_gt(_indexed(gts, index)),
                qual=_coerce_float(_indexed(quals, index)),
                read_support=field_int(_indexed(read_supports, index)),
                filter=str(_indexed(filters, index) or "").strip() or None,
                copy_number=field_int(_indexed(copy_numbers, index)),
            )
        )
    return calls


def _structural_record_columns(annotations: str = "any(d.annotationsJson)") -> str:
    """The SELECT columns of an SV row (``e`` the entries table, ``d`` its details), in the
    order ``_structural_record`` reads them back. ``annotations`` is the expression of the
    annotation JSON: a reader that does not look at it selects ``''``, so the column is not
    read off disk."""
    return f"""any(e.key) AS key,
            any(e.variantId) AS variant_id,
            any(e.chrom) AS chrom,
            any(e.start) AS start,
            any(e.end) AS "end",
            any(e.svType) AS sv_type,
            any(e.source) AS source,
            any(d.remoteChrom) AS remote_chr,
            any(d.remoteStart) AS remote_start,
            any(d.svLen) AS sv_len,
            any(d.filters) AS filters,
            {annotations} AS annotations_json,
            any(e.gene_symbols) AS gene_symbols,
            {_STRUCTURAL_CALL_COLUMNS}"""


def _structural_record(
    context: FamilyMetadataContext, row: Sequence[Any]
) -> StructuralVariantRecord:
    """The SV record of a row of ``_structural_record_columns``, with the calls of the family's
    shown samples; with no annotation where the row selects none (``''``)."""
    (
        variant_key,
        variant_id,
        chrom,
        start,
        end,
        sv_type,
        source,
        remote_chr,
        remote_start,
        sv_len,
        filters_raw,
        annotations_json,
        gene_symbols,
        *call_columns,
    ) = row
    return StructuralVariantRecord(
        variant_key=field_int(variant_key),
        variant_id=str(variant_id),
        chr=normalize_chromosome(str(chrom)),
        start=int(start),
        end=int(end),
        sv_type=str(sv_type or ""),
        source=str(source) if source is not None else None,
        remote_chr=normalize_chromosome(str(remote_chr)) if remote_chr not in (None, "") else None,
        remote_start=field_int(remote_start),
        remote_end=None,
        sv_len=field_int(sv_len),
        filters=_string_list(filters_raw),
        gene_symbols=_string_list(gene_symbols),
        annotations=_collect_annotations(_decode_json_payload(annotations_json)),
        calls=_structural_calls(context, call_columns),
    )


def _structural_record_matches_sample_filters(
    record: StructuralVariantRecord,
    filters: StructuralVariantQueryFilters,
) -> bool:
    call_map = {call.sample: call for call in record.calls}
    for entry in filters.sample_filters:
        sample_filter = parse_structural_sample_filter(entry)
        if sample_filter is None:
            continue
        call = call_map.get(sample_filter.sample_name)
        if call is None:
            if sample_filter.include_absent:
                continue
            return False
        if (
            sample_filter.genotype_classes
            and classify_genotype(call.gt) not in sample_filter.genotype_classes
        ):
            return False
        if sample_filter.minimum_quality is not None:
            if call.qual is None or call.qual < sample_filter.minimum_quality:
                return False
        if sample_filter.read_support is not None:
            try:
                read_support_threshold: float | None = float(sample_filter.read_support)
            except (TypeError, ValueError):
                read_support_threshold = None
            if read_support_threshold is not None and (
                call.read_support is None or call.read_support < read_support_threshold
            ):
                return False
        if sample_filter.filter_text and not _contains_casefold(call.filter, sample_filter.filter_text):
            return False
    return True


def _structural_record_matches(
    record: StructuralVariantRecord,
    filters: StructuralVariantQueryFilters,
    selected_samples: Sequence[str],
    *,
    pedigree: FamilyPedigree,
    gene: _StructuralPanelMatch | None = None,
    panel: _StructuralPanelMatch | None = None,
) -> bool:
    """Whether the search's ``filters``, its gene filter (``gene``) and its gene panel
    (``panel``), each prepared once per search and each kept by the panel rule, keep
    ``record``. The inheritance filter
    reads the SV's inheritance through the family's ``pedigree``
    (``structural_inheritance_by_child``)."""
    # As the SQL reads the filter (its aliases), so chrM is chrM by any of its names: MT and M
    # keep the same SVs.
    if filters.chromosome and not _chromosome_filter_matches(record.chr, filters.chromosome):
        return False
    if filters.overlap:
        if filters.start is not None and record.end < filters.start:
            return False
        if filters.end is not None and record.start > filters.end:
            return False
    else:
        if filters.start is not None and record.start < filters.start:
            return False
        if filters.end is not None and record.end > filters.end:
            return False
    if filters.variant_type:
        wanted_types = [value.strip() for value in filters.variant_type.split(",") if value.strip()]
        if wanted_types and not any(
            _contains_casefold(record.sv_type, value) for value in wanted_types
        ):
            return False
    if filters.source and not _contains_casefold(record.source, filters.source):
        return False
    if not structural_variant_length_filters_match(
        sv_type=record.sv_type,
        sv_len=record.sv_len,
        start=record.start,
        end=record.end,
        length=filters.length,
        min_length=filters.min_length,
    ):
        return False
    if filters.remote_chr and normalize_chromosome(record.remote_chr or "") != normalize_chromosome(filters.remote_chr):
        return False
    if filters.remote_start is not None and (record.remote_start is None or record.remote_start < filters.remote_start):
        return False
    if gene is not None and not gene.keeps(record):
        return False
    if panel is not None and not panel.keeps(record):
        return False
    if selected_samples:
        selected = set(selected_samples)
        if not any(call.sample in selected for call in record.calls):
            return False
    if filters.inheritance and filters.inheritance not in structural_inheritance_by_child(
        record, pedigree
    ).values():
        return False
    return _structural_record_matches_sample_filters(record, filters)


def _structural_region_bounds(regions: Sequence[Region]) -> tuple[list[str], list[int], list[int]]:
    """The regions as the structural-variant region condition reads them, as three parallel
    lists: each chromosome by its match key (``_chromosome_match_key``), each start and end
    in order, and of a chromosome's regions only those that lie inside no other, each once,
    in order of chromosome and start. A region without a chromosome is left out.

    An SV that overlaps a region by the rule of ``_structural_region_filter_condition`` (its
    start at or before the region's end, its end at or after the region's start) overlaps
    every region that holds that one, so the regions left keep every answer. They are the
    regions whose ends rise with their starts: the furthest end of the regions up to each
    start, as ``_RegionLookup`` reads them. A gene reference of one row per transcript
    resolves the Mendeliome to some 42,000 loci; in the synthetic cohort of
    docs/variant-ranking-cache.md ("Structural variants") about a third of them lie inside no
    other.

    Merging the regions that share a base, as the small-variant condition does
    (``_small_region_bounds``), would leave fewer but change an answer: an SV stored with its
    END two or more bases before its POS (an END a caller wrote so is stored as written)
    overlaps by the rule a region that holds both, and a chain of merged regions can hold
    both where none of its regions does."""
    by_chromosome: dict[str, list[tuple[int, int]]] = {}
    for region in regions:
        chrom = _chromosome_match_key(region.chr)
        if not chrom:
            continue
        start, end = sorted((int(region.start), int(region.end)))
        by_chromosome.setdefault(chrom, []).append((start, end))
    region_chromosomes: list[str] = []
    region_starts: list[int] = []
    region_ends: list[int] = []
    for chrom in sorted(by_chromosome):
        furthest: int | None = None
        # By start, and at one start the furthest end first: a region is inside one before
        # it exactly when its end reaches no further than the furthest end before it.
        for start, end in sorted(by_chromosome[chrom], key=lambda bound: (bound[0], -bound[1])):
            if furthest is not None and end <= furthest:
                continue
            furthest = end
            region_chromosomes.append(chrom)
            region_starts.append(start)
            region_ends.append(end)
    return region_chromosomes, region_starts, region_ends
