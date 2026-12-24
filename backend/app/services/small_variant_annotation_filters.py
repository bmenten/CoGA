"""The SQL conditions of a small-variant search over the shared annotation tables: annotation filters, the
salient set, the family's key sets and the per-sample call conditions."""

from __future__ import annotations

from typing import Any, Final, Sequence
from .clickhouse_variant_ids import _small_table_name
from .family_metadata_context import FamilyMetadataContext
from .genotypes import clickhouse_genotype_condition
from .family_variant_filters import (
    SmallVariantQueryFilters,
    SmallVariantSampleFilter,
    in_silico_prediction_pattern,
    parse_small_variant_sample_filter,
)
from .clinvar_release_store import clinvar_allele_where_condition
from .clickhouse_variant_records import _casefold, _annotation_terms, mane_only_condition
from .variant_query_common import (
    _SearchAssembly,
    _small_annotation_gene_index_table_name,
    _small_annotation_index_table_name,
    _small_annotation_table_name,
    _text_contains_any,
    xpos_positions,
)


def _small_annotation_filter_condition(
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    lifted: bool = False,
) -> str | None:
    """The search's per-transcript filters as one condition on a transcript row (alias ``a``),
    or None when the search asks nothing of a transcript: a variant is kept when they all hold
    on one of its transcripts. ClinVar is no transcript's: it is the allele's, in CoGA's release
    (``_small_annotation_filter_clauses``).

    ``lifted=True`` is what the ClinVar P/LP override leaves of the filters for a variant CoGA's
    ClinVar release holds (likely) pathogenic (``_clinvar_override``): the consequence filter
    (the impacts, the consequences and the SpliceAI minimum), the in-silico filter (CADD, REVEL,
    SIFT, PolyPhen and SpliceAI) and the frequency filter (the population frequencies and the
    gnomAD counts) are lifted, the others alone stay (the transcript, HGVS, *Canonical only*,
    *MANE only* and *LoF only*), or None when the search asks no other.

    The splice rescue (``keep_spliceai``) is one more way to pass the consequence block and the
    in-silico block, where the search sets them; it is no filter of its own."""
    conditions: list[str] = []

    if filters.transcript:
        condition = _text_contains_any(
            "a.transcript_id",
            prefix="detail_transcript",
            values=[filters.transcript],
            params=params,
        )
        if condition:
            conditions.append(condition)
    if filters.hgvsc:
        condition = _text_contains_any(
            "a.hgvsc",
            prefix="detail_hgvsc",
            values=[filters.hgvsc],
            params=params,
        )
        if condition:
            conditions.append(condition)
    if filters.hgvsp:
        condition = _text_contains_any(
            "a.hgvsp",
            prefix="detail_hgvsp",
            values=[filters.hgvsp],
            params=params,
        )
        if condition:
            conditions.append(condition)

    splice_rescue: list[str] = []
    if filters.keep_spliceai is not None:
        params["detail_keep_spliceai"] = filters.keep_spliceai
        splice_rescue.append("ifNull(a.spliceai_max, -1) >= toFloat32(%(detail_keep_spliceai)s)")

    # The consequence block: a transcript of one of the impacts, with one of the
    # consequences, or with a SpliceAI score at the minimum.
    impact_effect_conditions: list[str] = []
    impact_terms = tuple(_casefold(value) for value in filters.impact if str(value).strip())
    if impact_terms:
        params["detail_impact_terms"] = impact_terms
        impact_effect_conditions.append("a.impact IN %(detail_impact_terms)s")
    effect_terms = tuple(
        dict.fromkeys(
            term
            for value in filters.effect
            for term in _annotation_terms(value)
            if term
        )
    )
    if effect_terms:
        params["detail_effect_terms"] = list(effect_terms)
        impact_effect_conditions.append("hasAny(a.effects, %(detail_effect_terms)s)")
    # A frequency or a score is stored as Float32, and compared with the threshold at that
    # precision (toFloat32): at 64 bits a value stored exactly at the threshold could round
    # past it, so that a CADD score of 25.3 would fail a minimum of 25.3, a gnomAD frequency
    # of 0.001 a maximum of 0.001.
    if filters.min_spliceai is not None:
        params["detail_min_spliceai"] = filters.min_spliceai
        impact_effect_conditions.append("ifNull(a.spliceai_max, -1) >= toFloat32(%(detail_min_spliceai)s)")
    if impact_effect_conditions and not lifted:
        conditions.append(f"({' OR '.join([*impact_effect_conditions, *splice_rescue])})")

    if filters.canonical_only:
        conditions.append("a.canonical")
    if filters.mane_only:
        conditions.append(mane_only_condition("a."))
    if filters.lof_only:
        conditions.append("a.lof NOT IN ('', '.', 'na', 'n/a')")

    # The frequency block: one unit, which the ClinVar P/LP override lifts whole (``lifted``).
    frequency_conditions: list[str] = []
    max_float_filters = [
        ("detail_max_gnomad_af", filters.max_gnomad_af, "gnomad_af"),
        ("detail_max_gnomad_exomes_af", filters.max_gnomad_exomes_af, "gnomad_exomes_af"),
        ("detail_max_gnomad_genomes_af", filters.max_gnomad_genomes_af, "gnomad_genomes_af"),
        ("detail_max_gnomad_popmax_af", filters.max_gnomad_popmax_af, "gnomad_popmax_af"),
        ("detail_max_topmed_af", filters.max_topmed_af, "topmed_af"),
    ]
    for param, maximum, column in max_float_filters:
        if maximum is None:
            continue
        params[param] = maximum
        frequency_conditions.append(f"ifNull(a.{column}, 0) <= toFloat32(%({param})s)")

    max_int_filters = [
        ("detail_max_gnomad_ac", filters.max_gnomad_ac, "gnomad_ac"),
        ("detail_max_gnomad_hom_count", filters.max_gnomad_hom_count, "gnomad_hom_count"),
        ("detail_max_gnomad_hemi_count", filters.max_gnomad_hemi_count, "gnomad_hemi_count"),
    ]
    for param, maximum, column in max_int_filters:
        if maximum is None:
            continue
        params[param] = maximum
        frequency_conditions.append(f"ifNull(a.{column}, 0) <= %({param})s")

    if frequency_conditions and not lifted:
        conditions.extend(frequency_conditions)

    # The in-silico block: a transcript with one of the predictions asked for.
    in_silico_conditions: list[str] = []
    if filters.min_cadd is not None:
        params["detail_min_cadd"] = filters.min_cadd
        in_silico_conditions.append("ifNull(a.cadd_phred, -1) >= toFloat32(%(detail_min_cadd)s)")
    if filters.min_revel is not None:
        params["detail_min_revel"] = filters.min_revel
        in_silico_conditions.append("ifNull(a.revel, -1) >= toFloat32(%(detail_min_revel)s)")
    # The stored SIFT or PolyPhen value names the prediction asked for, whatever its score:
    # the filter's one test (in_silico_prediction_pattern), so "deleterious" does not keep
    # "deleterious_low_confidence(0.03)".
    for column, prediction in (("sift", filters.sift), ("polyphen", filters.polyphen)):
        pattern = in_silico_prediction_pattern(prediction)
        if pattern is not None:
            params[f"detail_{column}_pattern"] = pattern
            in_silico_conditions.append(f"match(a.{column}, %(detail_{column}_pattern)s)")
    if filters.min_spliceai is not None:
        in_silico_conditions.append("ifNull(a.spliceai_max, -1) >= toFloat32(%(detail_min_spliceai)s)")
    if in_silico_conditions and not lifted:
        conditions.append(f"({' OR '.join([*in_silico_conditions, *splice_rescue])})")

    return f"({' AND '.join(conditions)})" if conditions else None


# The impacts the small-variant track marks as salient (``smallVariantMarkKind`` in
# ``frontend/src/lib/smallVariantMarks.ts``), as the import stores them (in lower case).
_SALIENT_IMPACTS: Final = ("high", "moderate", "medium")


_SALIENT_IMPACT: Final = "a.impact IN %(salient_impacts)s"


def _clinvar_diamond(terms: str) -> str:
    """"``terms`` (ClinVar terms as ``_status_terms`` stores them) list a (likely) pathogenic
    classification": a ClinVar diamond on the small-variant track. ClinVar's aggregate conflict
    is none."""
    return f"arrayExists(term -> position(term, 'pathogenic') > 0 AND position(term, 'conflict') = 0, {terms})"


def _clinvar_benign(terms: str) -> str:
    """"``terms`` list a (likely) benign classification and no other": without a pathogenic term
    (the diamond's), benign beside an uncertain classification or a conflict is a conflict."""
    return (
        f"(arrayExists(term -> position(term, 'benign') > 0, {terms})"
        f" AND NOT arrayExists(term -> term = 'uncertain significance' OR position(term, 'conflict') > 0, {terms}))"
    )


def _small_salient_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
) -> str | None:
    """With ``salient_only``, the variants the small-variant track marks as salient: an allele
    CoGA's ClinVar release of the request holds (likely) pathogenic (a ClinVar diamond), or a
    transcript of HIGH or MODERATE impact unless the release holds every allele (likely) benign.
    ClinVar is read as the browser reads it (``clinvarClass``, ``frontend/src/lib/clinvar.ts``):
    a diamond lists a (likely) pathogenic classification; (likely) benign lists no other
    classification; ClinVar's aggregate conflict is neither. The impact is any transcript's and
    a multi-allelic row's ALTs are read together, so the set holds every variant the track would
    mark by its shown transcript and ALT. Without a release, no variant has ClinVar: the impact
    alone."""
    if not filters.salient_only:
        return None
    params["salient_impacts"] = _SALIENT_IMPACTS
    impact = _small_annotation_row_membership_condition(context, filters, params=params, condition=_SALIENT_IMPACT)
    if filters.clinvar_coga_release is None or not context.assembly_name:
        return impact
    release = filters.clinvar_coga_release
    diamond = clinvar_allele_where_condition(
        context.assembly_name, release, _clinvar_diamond("classification_terms"), params=params, prefix="clinvar_diamond"
    )
    benign = clinvar_allele_where_condition(
        context.assembly_name,
        release,
        _clinvar_benign("classification_terms"),
        params=params,
        prefix="clinvar_benign",
        every=True,
    )
    return f"({diamond} OR ({impact} AND NOT {benign}))"


def _small_annotation_scope_clauses(
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    alias: str = "ai",
) -> list[str]:
    clauses: list[str] = []
    if filters.chromosome and "chromosomes" in params:
        clauses.append(f"{alias}.chrom IN %(chromosomes)s")
    # The location as _small_variant_where_clauses reads it.
    if filters.start is not None:
        clauses.append(
            f"({alias}.pos + length({alias}.ref) - 1) >= %(start)s"
            if filters.overlap
            else f"{alias}.pos >= %(start)s"
        )
    if filters.end is not None:
        clauses.append(f"{alias}.pos <= %(end)s")
    return clauses


def _small_family_key_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    alias: str,
    narrow: bool = False,
) -> str | None:
    """On the family page, "the annotation row ``alias`` is of a variant the family carries":
    its key is the key of one of the rows the search reads. None for a search that is not a
    family's (the Variant Explorer's reads every family's variants at once), and for a
    ``narrow`` subquery, one that reads few rows by itself: the rows of the genes a user typed,
    which the gene index's sort key finds (``_small_annotation_gene_membership_condition``).

    The annotation tables are shared by every family on the assembly. The family search tests
    its per-transcript filters on its rows' own transcripts (``_small_own_transcripts_condition``),
    and reads the shared tables for the rest: the gene (``gene_index``), the rsID
    (``annotation_index``) and the per-transcript filters with a transcript or HGVS text
    (``annotations``). Such a subquery without this clause gathers every matching variant of
    the whole cohort into the set its ``IN`` tests, whatever the family's size: a frequency
    filter alone gathered almost every variant stored, 1.6 GiB for 8 M variants, and at a few
    hundred genomes would pass the 4 GB a query may hold
    (``clickhouse/users.d/memory-guards.xml``). With it the set holds at most the family's own
    variants, and no more as other families are added. The clause costs a set of the family's
    keys, about 240 MiB for a whole-genome trio, and one more read of its rows: for a gene,
    whose own rows the gene index reads in a few granules, six times what the search holds
    without it (38 MiB), so a narrow subquery goes without it. A 5,300-gene panel's genes are
    not narrow: without the clause the set of the cohort's variants in them grew with the
    cohort, the panel search holding 513, 536 and 745 MiB at 50, 100 and 250 genomes, against
    481, 430 and 428 MiB with it (docs/clickhouse-scale-benchmark.md).

    The key is tested through ``identity``, which ClickHouse does not match to an index:
    ``key`` is in the primary key of the annotation tables and has a bloom filter, so a plain
    ``IN`` keeps a second copy of the set to test the index with (480 instead of 170 MiB for
    that family), and the keys of a whole genome fall in nearly every granule, so the index
    would skip none.

    It keeps the same rows, provided it reads every row the search reads: the family's rows
    (``sign = 1``) in the family's projects and within the search's locus, each a clause the
    search's own WHERE holds (``_small_variant_where_clauses``), as the panel's region join
    reads them (``_small_family_region_condition``). A row the search reads then has its key
    here, so it is in the narrowed set exactly when it was in the whole one, also for a
    ``NOT IN``. A clause left out would make the set larger, never change a row. Every
    subquery of one search writes the same text here, and ClickHouse builds its set once.

    A search that reads only some variants' rows, whatever their family, names their keys in
    ``annotation_keys`` (the Variant Explorer reading the columns of one page's variants):
    the annotation row's key is then one of those, by the same argument."""
    page_keys = tuple(getattr(context, "annotation_keys", None) or ())
    if page_keys:
        params["annotation_keys"] = page_keys
        # The annotation tables are sorted by version, chromosome and position: the page's
        # positions take the read to the granules of its rows, which the key alone (a bloom
        # filter, passing every granule at a few hundred keys) does not.
        page_positions = xpos_positions(getattr(context, "annotation_xpos", None) or ())
        if page_positions:
            params["annotation_positions"] = page_positions
            return f"{alias}.pos IN %(annotation_positions)s AND {alias}.key IN %(annotation_keys)s"
        return f"{alias}.key IN %(annotation_keys)s"
    if narrow or not isinstance(context, FamilyMetadataContext) or not context.assembly_name:
        return None
    params["annotation_family_guid"] = context.family_uuid
    rows_where = ["fk.family_guid = %(annotation_family_guid)s", "fk.sign = 1"]
    if context.project_ids:
        params["annotation_project_ids"] = tuple(context.project_ids)
        rows_where.append("fk.project_guid IN %(annotation_project_ids)s")
    rows_where.extend(_small_annotation_scope_clauses(filters, params=params, alias="fk"))
    if filters.chromosome and "xpos_start" in params and "xpos_end" in params:
        rows_where.append("fk.xpos BETWEEN %(xpos_start)s AND %(xpos_end)s")
    entries_table = _small_table_name(context.assembly_name, "entries")
    return f"identity({alias}.key) IN (SELECT fk.key FROM {entries_table} AS fk WHERE {' AND '.join(rows_where)})"


# An entries row (alias ``e``) is read with its own annotation: the rows of the annotation
# tables with its key and its annotation set (``annotationSetHash``, the hash of the variant's
# annotations as the import read them). The annotation version, which names where the
# annotations came from (``vcf_info``, ``vep_tsv``), is not matched: the rows of one key and
# one set hold the same annotations under any version, so their transcripts, genes and ClinVar
# terms meet the same filters. Matched too, the version (a LowCardinality string) makes the set
# an annotation subquery builds two to three times slower: on 4 M entries rows of 2 M variants
# a Variant Explorer search under a frequency, impact or CADD filter took 0.6-1.0 s with it
# and 0.23-0.47 s without, the family list 5-30 % longer (ClickHouse 26.8, 2026-11-06).
# One value of ``annotation_index`` is not the annotation's: the rsID of the record (its VCF
# ID). A row's own is in ``e.rsid``, which the rsID filter reads first; through the index a
# row also finds the rsID another import of the variant wrote with the same annotations, under
# any version.
_OWN_ANNOTATION: Final = "(e.key, e.annotationSetHash)"


def _small_annotation_gene_membership_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    gene_values: Sequence[str],
    *,
    prefix: str,
    params: dict[str, Any],
    narrow: bool = False,
) -> str | None:
    """The entry row (alias ``e``) is, through the gene index of its own annotation, of one of
    ``gene_values`` (a symbol or an Ensembl gene ID). The gene index is read by its sort key,
    the genes' rows alone. With ``narrow`` (the genes a user typed: the gene filter, the
    excluded genes) the subquery goes without the family's keys, which would cost more than
    the genes' rows; a panel's genes, thousands of them, are narrowed to the family's keys
    (``_small_family_key_condition``)."""
    normalized_gene_values = tuple(
        _casefold(value)
        for value in gene_values
        if str(value or "").strip()
    )
    if not normalized_gene_values:
        return None
    if not context.assembly_name:
        return "0"
    terms_param = f"{prefix}_terms"
    params[terms_param] = normalized_gene_values
    gene_index_table = _small_annotation_gene_index_table_name(context.assembly_name)
    scope_clauses = _small_annotation_scope_clauses(filters, params=params, alias="gi")
    index_where = [*scope_clauses, f"gi.gene_term IN %({terms_param})s"]
    family_keys = _small_family_key_condition(context, filters, params=params, alias="gi", narrow=narrow)
    if family_keys:
        index_where.append(family_keys)
    return (
        f"{_OWN_ANNOTATION} IN ("
        f"SELECT gi.key, gi.annotationSetHash FROM {gene_index_table} AS gi "
        f"WHERE {' AND '.join(index_where)}"
        ")"
    )


def _small_annotation_key_membership_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    condition: str,
    negate: bool = False,
) -> str:
    if not context.assembly_name:
        return "0" if not negate else "1"
    annotation_index_table = _small_annotation_index_table_name(context.assembly_name)
    scope_clauses = _small_annotation_scope_clauses(filters, params=params)
    operator = "NOT IN" if negate else "IN"
    index_where = [*scope_clauses, f"({condition})"]
    family_keys = _small_family_key_condition(context, filters, params=params, alias="ai")
    if family_keys:
        index_where.append(family_keys)
    return (
        f"{_OWN_ANNOTATION} {operator} ("
        f"SELECT ai.key, ai.annotationSetHash FROM {annotation_index_table} AS ai "
        f"WHERE {' AND '.join(index_where)}"
        ")"
    )


def _small_own_transcripts_condition(condition: str, *, negate: bool = False) -> str:
    """On the family page, "a transcript of the entry row's (alias ``e``) own annotation meets
    ``condition``", a condition on a transcript row ``a`` of ``variants/annotations``, read
    from the row's ``transcripts``: the values of its annotation's ``annotations`` rows that
    the filters test, under the same names and types
    (``clickhouse_variant_rows.ENTRY_TRANSCRIPT_FIELDS``), written with the row. With
    ``negate``, none does.

    It keeps the rows the subquery over the shared table keeps
    (``_small_annotation_row_membership_condition``), for ``IN`` and ``NOT IN`` alike: that
    subquery keeps a row when an ``annotations`` row of its key and annotation set, under any
    version, meets the condition, and the row's transcripts are made from the same annotations
    (the annotation set is their hash), each annotation's values as its ``annotations`` row
    stores them; a variant without an annotation holds the one transcript of the empty
    annotation, as the table holds its row. The subquery's locus clauses
    (``_small_annotation_scope_clauses``) leave out no row the search reads: a variant's
    annotation rows lie at its own position, which the search's WHERE holds to the locus.

    The shared table holds the whole cohort's variants, and the subquery read all of it for
    every search, list and count, however few rows the family has: 360 M rows for a rare
    search at 250 genomes, about 750 M at 1,000. The row's own transcripts are read with the
    row, so the search reads the family's rows alone, and builds no set."""
    test = f"arrayExists(a -> ({condition}), e.transcripts)"
    return f"NOT {test}" if negate else test


def _small_annotation_row_membership_condition(
    context: _SearchAssembly,
    filters: SmallVariantQueryFilters,
    *,
    params: dict[str, Any],
    condition: str,
    negate: bool = False,
    reads_text: bool = False,
) -> str:
    """"A transcript of the entry row's (alias ``e``) own annotation meets ``condition``" (a
    condition on a transcript row ``a`` of ``variants/annotations``); with ``negate``, none
    does. A family search reads it from the row's own transcripts
    (``_small_own_transcripts_condition``), unless the condition ``reads_text`` (a transcript
    or HGVS text, which the row's transcripts do not hold); that search, and the Variant
    Explorer's, read the shared table, narrowed to the family's keys on the family page
    (``_small_family_key_condition``)."""
    if not context.assembly_name:
        return "0" if not negate else "1"
    if isinstance(context, FamilyMetadataContext) and not reads_text:
        return _small_own_transcripts_condition(condition, negate=negate)
    annotations_table = _small_annotation_table_name(context.assembly_name)
    scope_clauses = _small_annotation_scope_clauses(filters, params=params, alias="a")
    operator = "NOT IN" if negate else "IN"
    annotation_where = [*scope_clauses, f"({condition})"]
    family_keys = _small_family_key_condition(context, filters, params=params, alias="a")
    if family_keys:
        annotation_where.append(family_keys)
    return (
        f"{_OWN_ANNOTATION} {operator} ("
        f"SELECT a.key, a.annotationSetHash FROM {annotations_table} AS a "
        f"WHERE {' AND '.join(annotation_where)}"
        ")"
    )


def _small_native_sample_filter_clauses(
    context: FamilyMetadataContext,
    filters: SmallVariantQueryFilters,
) -> tuple[list[str], dict[str, Any]]:
    """The search's sample filters, each on its sample's calls or, a filter of the person
    (``SmallVariantSampleFilter.person``), on the calls of any sample of the sample's person
    (``FamilyPeople.samples_of``). A sample the family does not show, such as a member taken out
    of it, is read as one without a call: its calls keep no variant."""
    clauses: list[str] = []
    params: dict[str, Any] = {}
    for index, entry in enumerate(filters.sample_filters):
        parsed = parse_small_variant_sample_filter(entry)
        if parsed is None:
            continue
        if parsed.sample_name not in context.sample_name_to_uuid:
            if not parsed.include_absent:
                clauses.append("0")
            continue
        samples = context.people.samples_of(parsed.sample_name) if parsed.person else (parsed.sample_name,)
        clauses.append(
            _small_sample_call_condition(samples, parsed, prefix=f"sample_filter_{index}", params=params)
        )
    return clauses, params


def _small_sample_call_condition(
    sample_ids: Sequence[str],
    sample_filter: SmallVariantSampleFilter,
    *,
    prefix: str,
    params: dict[str, Any],
    alias: str = "e",
) -> str:
    """One sample filter on the calls of the rows ``alias``: one of ``sample_ids`` (a sample's
    stored IDs, or the samples of its person) has a call of one of the filter's genotype
    classes (any, without one) that meets its GQ, DP, allele-fraction and ALT-depth minimums;
    with ``include_absent``, a row without a call of any of them passes too. The family search
    reads each sample filter here (``_small_native_sample_filter_clauses``), and the Variant
    Explorer its genotype filter (``variant_explorer_service._carriers_where``)."""
    sample_param = f"{prefix}_samples"
    params[sample_param] = tuple(sample_ids)
    conditions = [f"sample_id IN %({sample_param})s"]
    # The lambda's arguments, each with the calls column it reads: only those a condition
    # tests, as ClickHouse reads every column the lambda is given.
    arguments = {"sample_id": "sampleId"}
    if sample_filter.genotype_classes:
        arguments["gt"] = "gt"
        conditions.append(
            clickhouse_genotype_condition(
                "gt", sample_filter.genotype_classes, param=f"{prefix}_gts", params=params
            )
        )
    if sample_filter.minimum_genotype_quality is not None:
        arguments["gq"] = "gq"
        gq_param = f"{prefix}_min_gq"
        conditions.append(f"gq >= %({gq_param})s")
        params[gq_param] = sample_filter.minimum_genotype_quality
    if sample_filter.minimum_depth is not None:
        arguments["dp"] = "dp"
        dp_param = f"{prefix}_min_dp"
        conditions.append(f"dp >= %({dp_param})s")
        params[dp_param] = sample_filter.minimum_depth
    if sample_filter.minimum_allele_frequency is not None:
        arguments["ab"] = "ab"
        arguments["af"] = "af"
        # At the precision the fraction is stored at (Float32), as in Python: 0.45 is
        # stored a little below 0.45, and at 64 bits would fail a minimum of 0.45.
        af_param = f"{prefix}_min_af"
        conditions.append(
            "("
            f"(length(af) > 0 AND arrayMax(af) >= toFloat32(%({af_param})s)) "
            f"OR (length(af) = 0 AND ab >= toFloat32(%({af_param})s))"
            ")"
        )
        params[af_param] = sample_filter.minimum_allele_frequency
    if sample_filter.minimum_alt_depth is not None:
        arguments["ad"] = "ad"
        ad_param = f"{prefix}_min_ad_alt"
        conditions.append(f"(length(ad) > 1 AND ad[2] >= %({ad_param})s)")
        params[ad_param] = sample_filter.minimum_alt_depth
    present_clause = (
        f"arrayExists(({', '.join(arguments)}) -> {' AND '.join(conditions)}, "
        f"{', '.join(f'{alias}.calls.{column}' for column in arguments.values())})"
    )
    if not sample_filter.include_absent:
        return present_clause
    return (
        "("
        f"NOT arrayExists(sample_id -> sample_id IN %({sample_param})s, {alias}.calls.sampleId) "
        f"OR {present_clause}"
        ")"
    )
