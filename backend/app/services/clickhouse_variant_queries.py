from __future__ import annotations

from typing import Any, Sequence, cast
from ..schemas import VariantPage
from .clickhouse_variant_ids import _small_table_name
from .family_metadata_context import FamilyMetadataContext
from .family_people import FamilyPeople
from .family_package_records import PREGNANCY_SOURCE_PATTERN
from .compound_het_phase import FamilyPedigree
from .genotypes import ALT_CLASSES, clickhouse_genotype_condition
from .family_variant_filters import SmallVariantQueryFilters, StructuralVariantQueryFilters
from .variant_prioritization import (
    MODE_COMPOUND_HET,
    MODE_DE_NOVO,
    MODE_DOMINANT,
    MODE_DOMINANT_INCOMPLETE_PENETRANCE,
    MODE_HOM_RECESSIVE,
    MODE_X_LINKED,
)
from .clinvar_release_store import clinvar_allele_condition
from .clickhouse_variant_records import (
    CLINVAR_OVERRIDE_TERMS,
    Region,
    PanelFilterConstraints,
    SmallSegregationFlags,
    SmallVariantRecord,
    SmallVariantCompoundHetGene,
    SmallVariantCompoundHetPair,
    SmallVariantSvPair,
    _status_filter_terms,
)
from .variant_query_common import (
    _ALL_COMPOUND_HET_GROUPED_INHERITANCE,
    _COMPOUND_HET_INHERITANCE,
    _DE_NOVO_DOMINANT_INHERITANCE,
    _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE,
    _PAIR_BASED_SMALL_INHERITANCE,
    _RECESSIVE_HOMOZYGOUS_INHERITANCE,
    _RECESSIVE_INHERITANCE,
    _SMALL_COUNT_LIMIT,
    _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS,
    _SMALL_INHERITANCE_MIN_CANDIDATE_ROWS,
    _SMALL_INHERITANCE_PAGE_CANDIDATE_MULTIPLIER,
    _SearchAssembly,
    _X_LINKED_INHERITANCE,
    _split_gene_terms,
)
from .small_variant_gene_keys import _small_record_sort_key
from .small_variant_inheritance_pairs import (
    _compound_het_genes,
    _compound_het_pairs,
    _parents_by_child,
    _family_pedigree,
    _record_matches_de_novo,
    _sample_sex_map,
)
from .small_variant_inheritance_conditions import _small_native_inheritance_supported
from .small_variant_sv_pairs import small_variant_sv_pairs
from .sv_second_hit_partners import SecondHitReading
from .small_variant_locus_filters import (
    _small_family_region_condition,
    _small_gene_filter_condition,
    _small_panel_filter_condition,
    _small_region_filter_condition,
    _small_region_xpos_bounds,
    _small_variant_where_clauses,
)
from .small_variant_annotation_filters import (
    _small_annotation_filter_condition,
    _small_annotation_gene_membership_condition,
    _small_annotation_row_membership_condition,
    _small_salient_condition,
)


def _page_offset(page: int, page_size: int) -> int:
    return max(page - 1, 0) * page_size


def _clamp_small_variant_page(page: int, page_size: int) -> int:
    """Bound ``page`` so a huge value can't force a deep-OFFSET scan+skip.

    The small-variant total is capped at ``_SMALL_COUNT_LIMIT``, so any page past the one
    that could hold real data returns empty regardless. Without this, ``page=10_000_000``
    would turn into a ~10^10-row DB OFFSET on the native/track_mode list path — a cheap
    amplification vector.
    """
    page = max(page, 1)
    if page_size <= 0:
        return page
    # One page beyond the last that could contain data (total <= _SMALL_COUNT_LIMIT).
    max_page = (_SMALL_COUNT_LIMIT + page_size - 1) // page_size + 1
    return min(page, max_page)


def _append_limit_offset(
    query: str,
    params: dict[str, Any],
    *,
    limit: int | None,
    offset: int,
) -> str:
    if limit is None:
        return query
    params["limit"] = max(int(limit), 0)
    params["offset"] = max(int(offset), 0)
    return f"{query}\n        LIMIT %(limit)s OFFSET %(offset)s"


def _small_query_filter_parts(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    *,
    panel_constraints: PanelFilterConstraints | None = None,
    include_variant_ids: Sequence[str] | None = None,
    exclude_variant_ids: Sequence[str] = (),
    include_regions: Sequence[Region] = (),
    exclude_regions: Sequence[Region] = (),
    exclude_gene_regions: Sequence[Region] = (),
    exclude_gene_terms: Sequence[str] = (),
    exclude_imputed: bool = False,
) -> tuple[list[str], dict[str, Any]]:
    where_clauses, params = _small_variant_where_clauses(
        context,
        filters,
        include_variant_ids=include_variant_ids,
        exclude_variant_ids=exclude_variant_ids,
        exclude_imputed=exclude_imputed,
    )
    where_clauses.extend(_small_annotation_filter_clauses(context, filters, params=params))

    panel_constraints = panel_constraints or PanelFilterConstraints()
    panel_condition = _small_panel_filter_condition(
        context,
        filters,
        panel_constraints,
        params=params,
        region_condition=_small_family_region_condition(context, filters),
    )
    if panel_condition:
        where_clauses.append(panel_condition)

    # "Second hit": restrict to genes also hit by a structural variant (intersected with any
    # panel/gene constraint above). sv_hit_genes is resolved from the family's SV→gene index.
    if filters.require_sv_second_hit:
        sv_hit_condition = (
            _small_gene_filter_condition(filters.sv_hit_genes, prefix="sv_hit_gene", params=params)
            if filters.sv_hit_genes
            else None
        )
        # No SV-hit genes (or none resolved) ⇒ nothing can qualify.
        where_clauses.append(sv_hit_condition or "0")

    include_region_condition = _small_region_filter_condition(
        include_regions,
        prefix="include_region",
        params=params,
    )
    if include_region_condition:
        where_clauses.append(_small_region_xpos_bounds(include_regions, prefix="include_region", params=params))
        where_clauses.append(include_region_condition)

    excluded_regions = [*exclude_regions, *exclude_gene_regions]
    exclude_region_condition = _small_region_filter_condition(
        excluded_regions,
        prefix="exclude_region",
        params=params,
    )
    if exclude_region_condition:
        where_clauses.append(f"NOT {exclude_region_condition}")

    exclude_gene_condition = _small_gene_condition(
        context,
        filters,
        exclude_gene_terms,
        entry_prefix="entry_exclude_gene",
        annotation_prefix="annotation_exclude_gene",
        params=params,
    )
    if exclude_gene_condition:
        where_clauses.append(f"NOT {exclude_gene_condition}")

    # Last: the other families' rows are read where every other condition keeps a row.
    recurrence_clause = _small_callset_recurrence_clause(context, filters, where_clauses, params=params)
    if recurrence_clause:
        where_clauses.append(recurrence_clause)

    return where_clauses, params


def _small_gene_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    gene_terms: Sequence[str],
    *,
    entry_prefix: str,
    annotation_prefix: str,
    params: dict[str, Any],
) -> str | None:
    """The entry row (alias ``e``) is of one of ``gene_terms``, in any capitals: in the row's
    own gene symbols, or in the gene index of its own annotation (its symbols and Ensembl
    gene IDs, ``_small_annotation_gene_membership_condition``). None without a term."""
    conditions = [
        condition
        for condition in (
            _small_gene_filter_condition(gene_terms, prefix=entry_prefix, params=params),
            _small_annotation_gene_membership_condition(
                context, filters, gene_terms, prefix=annotation_prefix, params=params, narrow=True
            ),
        )
        if condition
    ]
    if not conditions:
        return None
    return conditions[0] if len(conditions) == 1 else f"({' OR '.join(conditions)})"


def _clinvar_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    terms: Sequence[str],
    *,
    params: dict[str, Any],
    prefix: str,
    every: bool = False,
) -> str:
    """"An allele of the row (alias ``e``) is one CoGA's ClinVar release of the request
    (``clinvar_coga_release``) classifies with one of ``terms``" (``every``: every allele of the
    row is): the variant's ClinVar, the only one the search reads. Without a release no allele
    has a ClinVar classification: no row's is."""
    if filters.clinvar_coga_release is None or not context.assembly_name:
        return "0"
    return clinvar_allele_condition(
        context.assembly_name, filters.clinvar_coga_release, terms, params=params, prefix=prefix, every=every
    )


def _clinvar_pathogenic_override(
    context: _SearchAssembly, filters: SmallVariantQueryFilters, *, params: dict[str, Any], prefix: str
) -> str | None:
    """"An allele of the row is (likely) pathogenic in CoGA's ClinVar release": the condition by
    which the ClinVar P/LP override keeps a row the filters it lifts would leave out. None
    without the override, or without a release, in which no allele has ClinVar."""
    if not filters.clinvar_pathogenic_override or filters.clinvar_coga_release is None:
        return None
    return _clinvar_condition(
        context, filters, _status_filter_terms(CLINVAR_OVERRIDE_TERMS), params=params, prefix=prefix
    )


def _clinvar_override(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    condition: str,
    membership: str,
    *,
    params: dict[str, Any],
    reads_text: bool,
) -> str:
    """The transcript filters' ``membership`` (of their ``condition``), or, with the ClinVar P/LP
    override, an allele of the row (likely) pathogenic in CoGA's ClinVar release and the filters
    the override does not lift held on one of its transcripts: the override lifts the
    consequence, in-silico and frequency filters (``lifted``). The classification is the
    allele's, not a transcript's, so it lifts them on every transcript of the row. A synonymous
    or splice-region variant ClinVar holds pathogenic so stays in a search for HIGH and MODERATE
    impact or for damaging scores, and a recurrent pathogenic allele above the frequency cut-off
    in a search for rare variants."""
    rest = _small_annotation_filter_condition(filters, params=params, lifted=True)
    if rest == condition:
        return membership  # the search asks none of the filters the override lifts
    pathogenic = _clinvar_pathogenic_override(context, filters, params=params, prefix="clinvar_override")
    if pathogenic is None:
        return membership
    if rest is None:
        return f"({membership} OR {pathogenic})"
    rest_membership = _small_annotation_row_membership_condition(
        context, filters, params=params, condition=rest, reads_text=reads_text
    )
    return f"({membership} OR ({pathogenic} AND {rest_membership}))"


def _transcript_filters_clause(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    reads_text: bool,
) -> str | None:
    """"One transcript of the row meets every per-transcript filter together", with the ClinVar
    P/LP override (``_clinvar_override``); None when the search asks nothing of a transcript."""
    condition = _small_annotation_filter_condition(filters, params=params)
    if condition is None:
        return None
    membership = _small_annotation_row_membership_condition(
        context, filters, params=params, condition=condition, reads_text=reads_text
    )
    return _clinvar_override(context, filters, condition, membership, params=params, reads_text=reads_text)


def _small_callset_recurrence_clause(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
    family_rows: Sequence[str],
    *,
    params: dict[str, Any],
) -> str | None:
    """The callset recurrence filter (``max_callset_families``): at most that many other
    families carry the row's allele in the row's own callset, or, with the ClinVar P/LP
    override, an allele of the row is (likely) pathogenic in CoGA's ClinVar release: the
    override lifts it as it lifts the frequency filter. None without the filter.

    A recurrent artefact belongs to a caller and its chemistry (an ONT homopolymer indel, a
    paralogue's mismatch in short reads), so each callset counts apart: the short-read and the
    long-read calls of one DNA are two callsets. A pregnancy's callset is the one it is kept
    for (``_row_callset``): the plasma and father calls of every monogenic NIPT pregnancy are
    one callset, ``nipt``. A family carries the allele when a row of the callset holds an alt
    call of any of its samples. Every patient family on the assembly counts, in every project, the
    user's or not, and a family stored under two projects once; the family searched counts
    nothing, its other pregnancies included, nor does a control, an EQA or a training family
    (``filters.uncounted_families``, which the request reads: ``family_purpose``).

    The other families' rows are read only at the positions and alleles of the family's rows
    that ``family_rows`` (the search's other conditions, alias ``e``) keeps, from the entries
    projection sorted by position and allele (``_SMALL_VARIANT_RECURRENCE_PROJECTION``): every
    family's rows of an allele lie together there, so ClickHouse reads the granules of each part
    that hold the searched alleles, not a granule of every family for each."""
    if filters.max_callset_families is None or not context.assembly_name:
        return None
    if filters.uncounted_families is None:
        raise ValueError("The callset recurrence filter needs the families that do not count (uncounted_families)")
    entries_table = _small_table_name(context.assembly_name, "entries")
    params["max_callset_families"] = int(filters.max_callset_families)
    params["uncounted_families"] = (context.family_uuid, *filters.uncounted_families)
    carries = clickhouse_genotype_condition("gt", ALT_CLASSES, param="recurrence_alt_genotypes", params=params)
    other_callset = _row_callset("o", params=params)
    own_callset = _row_callset("e", params=params)
    recurrent = f"""
        SELECT {other_callset}, o.key
        FROM {entries_table} AS o
        WHERE o.sign = 1
          AND o.family_guid NOT IN %(uncounted_families)s
          AND (o.xpos, o.key, {other_callset}) IN (
            SELECT e.xpos, e.key, {own_callset} FROM {entries_table} AS e WHERE {' AND '.join(family_rows)}
          )
          AND arrayExists(gt -> {carries}, o.calls.gt)
        GROUP BY {other_callset}, o.key
        HAVING uniqExact(o.family_guid) > %(max_callset_families)s
    """
    kept = f"({own_callset}, e.key) NOT IN ({recurrent})"
    pathogenic = _clinvar_pathogenic_override(context, filters, params=params, prefix="recurrence_override")
    return kept if pathogenic is None else f"({kept} OR {pathogenic})"


def _row_callset(alias: str, *, params: dict[str, Any]) -> str:
    """The callset of the entries row ``alias``: its source, or for a pregnancy's own source
    (``nipt_p1a2b3c4d``, ``family_package_records.suffixed_source``) the source it is kept for
    (``nipt``), as ``source_base`` reads it."""
    params["pregnancy_source"] = PREGNANCY_SOURCE_PATTERN
    params["pregnancy_source_base"] = r"\1"
    return f"replaceRegexpOne({alias}.source, %(pregnancy_source)s, %(pregnancy_source_base)s)"


def _small_annotation_filter_clauses(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
) -> list[str]:
    """The annotation filters on an entries row (alias ``e``), each read on the row's own
    annotation (its key and annotation set, ``_OWN_ANNOTATION``): the gene
    (``_small_gene_condition``); one transcript meeting every per-transcript filter together
    (``_small_annotation_filter_condition``: impact, consequence, HGVS, frequency, in-silico
    scores, Canonical, MANE and LoF only, with the ClinVar P/LP override,
    ``_transcript_filters_clause``); the ClinVar statuses, in CoGA's release of the request (an
    allele of the row with one asked for, ``_clinvar_condition``); the excluded ClinVar statuses
    (left out where every allele of the row has one, so an allele is never hidden for another
    allele's status); and, for the small-variant track's wide window, the salient variants alone
    (``_small_salient_condition``). The annotation's ClinVar is not read. The family
    search (``_small_query_filter_parts``) and the Variant Explorer
    (``variant_explorer_service._carriers_where``) read them here, after the row filters
    (``_small_row_filter_clauses``), whose locus the annotation subqueries repeat. The
    family search reads the transcript conditions on the row's own transcripts, but with a
    transcript or HGVS text (``_small_annotation_row_membership_condition``).

    A variant that two families carry under two annotations (two VEP runs) is so kept for
    the family whose own annotation meets the filters: the Explorer counts that family's
    carriers alone (the owner's decision of 2026-11-06)."""
    clauses: list[str] = []
    # The transcript and HGVS filters test text a row's own transcripts do not hold
    # (``ENTRY_TRANSCRIPT_FIELDS``), as _text_contains_any reads them: their condition reads
    # the shared table.
    reads_text = any(
        str(value or "").strip() for value in (filters.transcript, filters.hgvsc, filters.hgvsp)
    )
    gene_condition = _small_gene_condition(
        context,
        filters,
        _split_gene_terms(filters.gene),
        entry_prefix="entry_gene",
        annotation_prefix="annotation_gene",
        params=params,
    )
    if gene_condition:
        clauses.append(gene_condition)

    transcript_clause = _transcript_filters_clause(context, filters, params=params, reads_text=reads_text)
    if transcript_clause:
        clauses.append(transcript_clause)

    if status_terms := _status_filter_terms(filters.clinvar):
        clauses.append(_clinvar_condition(context, filters, status_terms, params=params, prefix="clinvar_status"))

    if excluded_terms := _status_filter_terms(filters.exclude_clinvar):
        excluded = _clinvar_condition(
            context, filters, excluded_terms, params=params, prefix="clinvar_excluded", every=True
        )
        clauses.append(f"NOT {excluded}")

    salient_condition = _small_salient_condition(context, filters, params=params)
    if salient_condition:
        clauses.append(salient_condition)
    return clauses


def _selected_structural_samples(
    context: FamilyMetadataContext,
    sample_names: Sequence[str],
) -> list[str] | None:
    if not sample_names:
        return [row["sample_id"] for row in context.sample_rows]
    selected = [
        sample_name
        for sample_name in sample_names
        if sample_name in context.sample_name_to_uuid
    ]
    return selected or None


def _has_filter_values(values: Sequence[Any] | None) -> bool:
    return any(str(value).strip() for value in values or [])


def _can_use_small_native_page(
    filters: SmallVariantQueryFilters,
    *,
    track_mode: bool,
) -> bool:
    return not any(
        (
            track_mode,
            filters.page_size <= 0,
            not _small_native_inheritance_supported(filters.inheritance),
            filters.expanded_carrier_screening,
        )
    )


def _small_track_limit_response(*, track_result_limit: int) -> VariantPage:
    return VariantPage(
        total=track_result_limit,
        total_is_estimated=True,
        count_limit=track_result_limit,
        variants=[],
    )


def _can_use_structural_native_page(
    filters: StructuralVariantQueryFilters,
    *,
    track_mode: bool,
) -> bool:
    return not any(
        (
            track_mode,
            filters.page_size <= 0,
            # No SQL applies a length filter: structural_variant_length_filters_match, in
            # _structural_record_matches, is its only rule.
            filters.length is not None,
            filters.min_length is not None,
            filters.variant_type,
            filters.source,
            _has_filter_values(filters.sample_filters),
            _has_filter_values(filters.selected_samples),
            filters.remote_chr,
            filters.remote_start is not None,
            filters.gene,
            filters.panel_id,
            # The gene location is read from Postgres's transcripts, after the SQL.
            filters.exonic_only,
            filters.inheritance,
            _has_filter_values(filters.review_classifications),
            _has_filter_values(filters.review_tags),
            _has_filter_values(filters.exclude_review_tags),
            filters.has_notes,
        )
    )


def _small_search_keeps_by_pairing(filters: SmallVariantQueryFilters) -> bool:
    """Whether the search keeps or lists a variant for what else it finds, not for the variant
    alone: compound-het and recessive pairing, the grouped view's compound-het genes, and the
    couple's gene rule of expanded carrier screening. No SQL decides these: such a search reads
    a window of candidates and applies them in Python, ranked or not."""
    return filters.inheritance in _PAIR_BASED_SMALL_INHERITANCE or filters.expanded_carrier_screening


def _small_pair_inheritance_candidate_limit(filters: SmallVariantQueryFilters) -> int | None:
    if not _small_search_keeps_by_pairing(filters):
        return None
    requested_rows = max(filters.page, 1) * max(filters.page_size, 1) * _SMALL_INHERITANCE_PAGE_CANDIDATE_MULTIPLIER
    candidate_rows = min(
        max(requested_rows, _SMALL_INHERITANCE_MIN_CANDIDATE_ROWS),
        _SMALL_INHERITANCE_MAX_CANDIDATE_ROWS,
    )
    return candidate_rows + 1


def _inheritance_item_sort_key(
    item: tuple[str, SmallVariantCompoundHetGene | SmallVariantRecord],
) -> tuple[int, int, int, str, int, int, str, str]:
    item_type, item_value = item
    if item_type == "group":
        return (0, *_small_record_sort_key(cast(SmallVariantCompoundHetGene, item_value).records[0]))
    return (1, *_small_record_sort_key(cast(SmallVariantRecord, item_value)))


def _segregation_flags(record: SmallVariantRecord) -> SmallSegregationFlags:
    """The single-variant inheritance modes the SQL found ``record`` to fit. A record read
    without them is a caller's mistake, never a variant that fits no mode."""
    if record.segregation is None:
        raise RuntimeError(
            "a small-variant record was read without its segregation flags "
            "(_fetch_small_variant_rows(segregation_flags=True))"
        )
    return record.segregation


def _inheritance_result_items(
    *,
    inheritance: str,
    records: Sequence[SmallVariantRecord],
    people: FamilyPeople,
    sv_pairs: Sequence[SmallVariantSvPair],
    pedigree: FamilyPedigree | None = None,
) -> list[tuple[str, SmallVariantCompoundHetGene | SmallVariantRecord]]:
    """What an inheritance mode keeps of ``records``: the compound-het pairs it finds among
    them and those with an SV (``sv_pairs``), by gene (``_compound_het_genes``), and the variants
    a single-variant mode keeps, by the modes the SQL found each to fit
    (``SmallVariantRecord.segregation``). Recessive keeps both kinds: the genes with pairs, and
    the homozygous recessive and X-linked variants, but for a homozygous call on the only copy a
    deletion leaves, which its gene lists. The grouped view keeps every record: the genes with
    pairs, and each record in no pair as a single variant."""
    genes = _compound_het_genes(
        [*_compound_het_pairs(records, people=people, pedigree=pedigree), *sv_pairs],
        affected_samples=people.affected_samples,
        pedigree=pedigree,
    )
    pair_items: list[tuple[str, SmallVariantCompoundHetGene | SmallVariantRecord]] = [
        ("group", gene) for gene in genes
    ]
    if inheritance == _COMPOUND_HET_INHERITANCE:
        return pair_items

    paired = {record.variant_id for gene in genes for record in gene.records}
    if inheritance == _ALL_COMPOUND_HET_GROUPED_INHERITANCE:
        unpaired_items: list[tuple[str, SmallVariantCompoundHetGene | SmallVariantRecord]] = [
            ("variant", record) for record in records if record.variant_id not in paired
        ]
        return sorted([*pair_items, *unpaired_items], key=_inheritance_item_sort_key)

    if inheritance == _DE_NOVO_DOMINANT_INHERITANCE:
        return [("variant", record) for record in records if _segregation_flags(record).de_novo_dominant]

    if inheritance == _DOMINANT_INCOMPLETE_PENETRANCE_INHERITANCE:
        return [
            ("variant", record)
            for record in records
            if _segregation_flags(record).dominant_incomplete_penetrance
        ]

    if inheritance == _RECESSIVE_HOMOZYGOUS_INHERITANCE:
        return [("variant", record) for record in records if _segregation_flags(record).recessive_homozygous]

    if inheritance == _X_LINKED_INHERITANCE:
        return [("variant", record) for record in records if _segregation_flags(record).x_linked]

    if inheritance == _RECESSIVE_INHERITANCE:
        single_items = [
            ("variant", record)
            for record in records
            if (_segregation_flags(record).recessive_homozygous and record.variant_id not in paired)
            or _segregation_flags(record).x_linked
        ]
        return sorted([*pair_items, *single_items], key=_inheritance_item_sort_key)

    return []


def _segregation_modes_by_variant(
    records: Sequence[SmallVariantRecord],
    *,
    context: FamilyMetadataContext,
    second_hits: SecondHitReading,
) -> dict[str, list[str]]:
    """The segregation modes each of ``records`` fits, by variant id: compound het by its pairs
    among them and by those with an SV of ``second_hits`` (``small_variant_sv_pairs``)."""
    people = context.people
    sample_sex = _sample_sex_map(context.sample_rows)
    de_novo_parents = _parents_by_child(context)
    modes: dict[str, list[str]] = {record.variant_id: [] for record in records}
    if not people.affected:
        return modes
    pedigree = _family_pedigree(context)
    pairs: list[SmallVariantCompoundHetPair | SmallVariantSvPair] = [
        *_compound_het_pairs(records, people=people, pedigree=pedigree),
        *small_variant_sv_pairs(records, second_hits=second_hits, pedigree=pedigree),
    ]
    for pair in pairs:
        for paired in pair.records:
            if MODE_COMPOUND_HET not in modes[paired.variant_id]:
                modes[paired.variant_id].append(MODE_COMPOUND_HET)
    for record in records:
        bucket = modes.setdefault(record.variant_id, [])
        flags = _segregation_flags(record)
        if flags.recessive_homozygous:
            bucket.append(MODE_HOM_RECESSIVE)
        if flags.x_linked:
            bucket.append(MODE_X_LINKED)
        # Prefer the stronger, trio-confirmed de novo call; fall back to the dominant
        # pattern (which also covers inherited-dominant or no-trio cases). The trio de novo
        # is ranking evidence, read here alone: no search keeps or drops a variant by it.
        if _record_matches_de_novo(
            record,
            people=people,
            parent_links=de_novo_parents,
            sample_sex=sample_sex,
            assembly_name=context.assembly_name,
        ):
            bucket.append(MODE_DE_NOVO)
        elif flags.de_novo_dominant:
            bucket.append(MODE_DOMINANT)
        # Every affected member carries it and so does an unaffected one: dominant with
        # incomplete penetrance, the weakest mode, given only to a variant that fits no other
        # (a compound-het partner or a son's X-linked variant from his mother keeps its own).
        if not bucket and flags.dominant_incomplete_penetrance:
            bucket.append(MODE_DOMINANT_INCOMPLETE_PENETRANCE)
    return modes
