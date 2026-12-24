"""The family search's small-variant filters as its SQL reads them.

The family search's SQL (``_small_query_filter_parts``) is the one definition of every
small-variant filter: the plain page reads it, and so does every view that pairs, ranks or
samples the rows it returns; no second, Python reading of the same filters applies them again.
These tests pin, without a database, the SQL for each rule such a reading could read apart;
``integration/test_small_variant_filter_parity_clickhouse.py`` holds the SQL to
the documented rule on real ClickHouse, in every view of the family page.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from backend.app.services.clickhouse_variant_queries import _small_query_filter_parts
from backend.app.services.clickhouse_variant_ids import _xpos
from backend.app.services.small_variant_annotation_filters import (
    _small_annotation_filter_condition,
    _small_annotation_scope_clauses,
)
from backend.app.services.small_variant_locus_filters import _small_variant_where_clauses
from backend.app.services.variant_query_common import _variant_overlaps_regions
from backend.app.services.clickhouse_variant_records import Region
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters


def _context() -> FamilyMetadataContext:
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM_ENG1",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": "PROBAND", "sex": "female", "clinical_status": "affected"}],
        sample_uuid_to_name={"sample-proband": "PROBAND"},
        sample_name_to_uuid={"PROBAND": "sample-proband"},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def _filters(**values: Any) -> SmallVariantQueryFilters:
    return SmallVariantQueryFilters(page=1, page_size=100, **values)


def _where(**filters: Any) -> tuple[list[str], dict[str, Any]]:
    """The family search's base WHERE clauses and their parameters for ``filters``."""
    return _small_variant_where_clauses(_context(), _filters(**filters))


def _parts(**filters: Any) -> tuple[list[str], dict[str, Any]]:
    """The family search's whole WHERE (``_small_query_filter_parts``) for ``filters``."""
    scope = {key: filters.pop(key) for key in ("exclude_gene_terms",) if key in filters}
    # As a request reads them (families_small_variant_queries): the families that do not count.
    clauses, params = _small_query_filter_parts(_context(), _filters(**{"uncounted_families": (), **filters}), **scope)
    return clauses, params


# --- chromosome names and regions -------------------------------------------------------


def test_a_chromosome_filter_names_chrm_by_either_name() -> None:
    # The SQL keeps a row whose chromosome is one of the filter's aliases, chrM's all of
    # M, MT, chrM and chrMT. A GRCh38 VCF writes chrM (stored M), a GRCh37 one MT.
    for named in ("M", "MT", "chrM", "chrMT"):
        clauses, params = _where(chromosome=named)
        assert "e.chrom IN %(chromosomes)s" in clauses
        assert {"M", "MT", "chrM", "chrMT"} <= set(params["chromosomes"]), named
    assert set(_where(chromosome="chr11")[1]["chromosomes"]) == {"11", "chr11"}


def test_regions_compare_chromosomes_as_the_sql_does() -> None:
    # The region test the structural-variant filter reads: in any capitals, with or without
    # chr, chrM by either name, as the SQL's _chromosome_match_key.
    assert _variant_overlaps_regions("X", 100, 100, [Region("x", 50, 150)])
    assert _variant_overlaps_regions("X", 100, 100, [Region("chrx", 50, 150)])
    assert _variant_overlaps_regions("M", 3243, 3243, [Region("chrMT", 1, 16_569)])
    assert _variant_overlaps_regions("MT", 3243, 3243, [Region("chrM", 1, 16_569)])
    assert _variant_overlaps_regions("11", 100, 100, [Region("chr11", 50, 150)])
    assert not _variant_overlaps_regions("1", 100, 100, [Region("11", 50, 150)])
    assert not _variant_overlaps_regions("X", 100, 100, [Region("x", 101, 150)])


def test_a_region_is_read_from_its_lower_coordinate_to_its_higher_as_the_sql_reads_it() -> None:
    # A region written end first keeps every variant in it, as the SQL does (CLIN-50).
    assert _variant_overlaps_regions("1", 100, 100, [Region("1", 150, 50)])
    assert _variant_overlaps_regions("1", 40, 60, [Region("1", 150, 50)])
    assert not _variant_overlaps_regions("1", 151, 160, [Region("1", 150, 50)])


def test_the_intervals_bind_the_sort_key_to_their_chromosomes() -> None:
    # Beside the overlap rule, one xpos range per chromosome of the intervals, from its first
    # position to the last end of its intervals: the sort key leaves out the other chromosomes.
    clauses, params = _small_query_filter_parts(
        _context(),
        _filters(),
        include_regions=[Region("chr11", 500, 900), Region("11", 100, 200), Region("x", 72_000_000, 72_000_105)],
    )
    bounds = (
        "(e.xpos BETWEEN %(include_region_xpos_start_0)s AND %(include_region_xpos_end_0)s"
        " OR e.xpos BETWEEN %(include_region_xpos_start_1)s AND %(include_region_xpos_end_1)s)"
    )
    assert bounds in clauses
    assert any(clause.startswith("arrayExists((region_chrom, region_start, region_end) -> ") for clause in clauses)
    assert (params["include_region_xpos_start_0"], params["include_region_xpos_end_0"]) == (_xpos("11", 0), _xpos("11", 900))
    assert (params["include_region_xpos_start_1"], params["include_region_xpos_end_1"]) == (
        _xpos("X", 0),
        _xpos("X", 72_000_105),
    )


def test_excluded_intervals_and_a_search_without_intervals_bind_no_sort_key_range() -> None:
    for scope in ({}, {"exclude_regions": [Region("11", 100, 200)]}):
        clauses, params = _small_query_filter_parts(_context(), _filters(), **scope)
        assert not any("e.xpos" in clause for clause in clauses)
        assert not any("xpos" in name for name in params)


# --- the location -----------------------------------------------------------------------


def test_an_overlapping_location_from_a_start_reads_the_variants_end() -> None:
    # With overlap and a start alone, the SQL reads the variant's end, not its start (nor the
    # xpos range from the start), so a deletion from 140 to 142 is in from 141.
    clauses, params = _where(chromosome="11", start=95_100_141, overlap=True)
    assert "(e.pos + length(e.ref) - 1) >= %(start)s" in clauses
    assert "e.pos >= %(start)s" not in clauses
    assert params["xpos_start"] == _xpos("11", 0)
    scope = _small_annotation_scope_clauses(_filters(chromosome="11", start=95_100_141, overlap=True), params=params)
    assert "(ai.pos + length(ai.ref) - 1) >= %(start)s" in scope


def test_the_location_reads_alike_with_and_without_overlap_otherwise() -> None:
    clauses, params = _where(chromosome="11", start=100, end=200)
    assert {"e.pos >= %(start)s", "e.pos <= %(end)s"} <= set(clauses)
    assert (params["xpos_start"], params["xpos_end"]) == (_xpos("11", 100), _xpos("11", 200))
    clauses, params = _where(chromosome="11", start=100, end=200, overlap=True)
    assert {"(e.pos + length(e.ref) - 1) >= %(start)s", "e.pos <= %(end)s"} <= set(clauses)
    assert (params["xpos_start"], params["xpos_end"]) == (_xpos("11", 0), _xpos("11", 200))


# --- the variant type -------------------------------------------------------------------


def test_the_sql_condition_of_each_variant_type() -> None:
    # INDEL is every variant that is no SNV, an MNV included; any capitals and spaces.
    assert "length(e.ref) = 1 AND length(e.alt) = 1" in _where(variant_type="SNV")[0]
    assert "length(e.ref) = 1 AND length(e.alt) = 1" in _where(variant_type="snv")[0]
    assert "NOT (length(e.ref) = 1 AND length(e.alt) = 1)" in _where(variant_type="INDEL")[0]
    assert "length(e.ref) = length(e.alt) AND length(e.ref) > 1" in _where(variant_type=" mnv ")[0]


def test_a_variant_type_that_names_none_asks_nothing() -> None:
    assert _where(variant_type="ins")[0] == _where()[0]


# --- the callset and the rsID: the text as typed, but for the spaces around it ---------


def test_the_sql_reads_a_callset_and_an_rsid_without_the_spaces_around_them() -> None:
    clauses, params = _where(source=" Clair3 ", rsid=" rs1001 ")
    # The callset named whole, in any case: never another whose name holds it.
    assert (params["source"], params["rsid"]) == ("clair3", "rs1001")
    assert "lowerUTF8(e.source) = %(source)s" in clauses


def test_a_blank_callset_or_rsid_asks_nothing() -> None:
    blank_clauses, blank_params = _small_variant_where_clauses(
        _context(), _filters(source="  ", rsid=" "), exclude_imputed=True
    )
    clauses, params = _small_variant_where_clauses(_context(), _filters(), exclude_imputed=True)
    # No condition on the text, and the imputed callsets stay hidden.
    assert (blank_clauses, blank_params) == (clauses, params)
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in blank_clauses


def test_the_rsid_filter_searches_the_entrys_and_the_indexs_rsid() -> None:
    clauses, _params = _where(rsid="rs1001")
    (condition,) = [clause for clause in clauses if "%(rsid)s" in clause]
    assert "positionCaseInsensitive(ifNull(e.rsid, ''), %(rsid)s) > 0" in condition
    assert "positionCaseInsensitive(ifNull(ai.rsid, ''), %(rsid)s) > 0" in condition


# --- genes: excluded, and also hit by an SV ---------------------------------------------


def test_an_excluded_gene_leaves_out_every_variant_annotated_with_it() -> None:
    # By the entry's genes or the gene index (symbol or Ensembl id, any capitals), besides
    # those in its loci.
    clauses, params = _parts(exclude_gene="SYNC", exclude_gene_terms=["SYNC"])
    (condition,) = [clause for clause in clauses if "entry_exclude_gene" in clause]
    assert condition.startswith("NOT (") and "gi.gene_term" in condition
    assert [value for name, value in params.items() if name.startswith("entry_exclude_gene")] == [("sync",)]


def test_also_hit_by_an_sv_keeps_a_variant_of_a_gene_an_sv_hits() -> None:
    clauses, params = _parts(require_sv_second_hit=True, sv_hit_genes=["synb"])
    assert any("sv_hit_gene" in clause for clause in clauses)
    # None resolved: nothing qualifies.
    clauses, _params = _parts(require_sv_second_hit=True, sv_hit_genes=[])
    assert "0" in clauses


# --- the callers' FILTER ("Pass variants only"; the owner's decision of 2026-11-03) -------


def test_the_sql_condition_of_pass_only() -> None:
    clauses, params = _where(pass_only=True)
    (condition,) = [clause for clause in clauses if "pass_only_filter_values" in clause]
    # Over the calls of the family's members alone (the owner's decision of 2026-11-06).
    assert condition.startswith(
        "if(arrayExists((sample_id, own) -> sample_id IN %(visible_sample_ids)s AND notEmpty(own), "
        "e.calls.sampleId, e.calls.filters), "
        "arrayAll((sample_id, gt, own) -> NOT (sample_id IN %(visible_sample_ids)s) OR NOT ("
    )
    # Each by its own FILTER, by the site's where it keeps none; the site's for a row without any.
    site = "arrayAll(value -> value IN %(pass_only_filter_values)s, e.filters)"
    assert condition.endswith(
        f"OR if(empty(own), {site}, arrayAll(value -> value IN %(pass_only_filter_values)s, own)), "
        f"e.calls.sampleId, e.calls.gt, e.calls.filters), {site})"
    )
    assert params["pass_only_filter_values"] == ("", ".", "PASS")
    # The genotypes that carry the ALT allele, as the genotype filters read them.
    assert "0/1" in params["pass_only_alt_genotypes"] and "0/0" not in params["pass_only_alt_genotypes"]
    assert _where()[0] == [clause for clause in clauses if clause != condition]


def test_the_sql_condition_of_the_phase_set_reads_the_family_members_calls() -> None:
    # A phase set only a member the family does not show holds keeps nothing (the owner's
    # decision of 2026-11-06).
    clauses, params = _where(phase_set=4321)
    (condition,) = [clause for clause in clauses if "phase_set" in clause]
    assert condition == (
        "arrayExists((sample_id, ps) -> sample_id IN %(visible_sample_ids)s AND ps = %(phase_set)s, "
        "e.calls.sampleId, e.calls.ps)"
    )
    assert params["phase_set"] == 4321 and params["visible_sample_ids"]


# --- the callset recurrence filter (the owner's decisions of 2026-11-28) -------------------


def _callset(alias: str) -> str:
    return f"replaceRegexpOne({alias}.source, %(pregnancy_source)s, %(pregnancy_source_base)s)"


def test_the_callset_recurrence_filter_counts_other_families_where_the_search_keeps_a_row() -> None:
    plain, _params = _parts(impact=["HIGH"])
    clauses, params = _parts(impact=["HIGH"], max_callset_families=2, uncounted_families=("control-uuid",))
    # The last clause: every other condition is the bound it reads the other families at.
    *others, recurrence = clauses
    assert others == plain
    assert recurrence.startswith(f"({_callset('e')}, e.key) NOT IN (")
    assert "SNV_INDEL/entries` AS o" in recurrence
    # Neither the family searched nor one that is no patient's counts.
    assert "o.family_guid NOT IN %(uncounted_families)s" in recurrence
    assert params["uncounted_families"] == ("family-uuid", "control-uuid")
    assert f"WHERE {' AND '.join(plain)}" in recurrence
    assert f"(o.xpos, o.key, {_callset('o')}) IN (" in recurrence
    # A family carries the allele with an alt call, in the row's own callset; a family under
    # two projects counts once.
    assert "arrayExists(gt -> " in recurrence and "o.calls.gt)" in recurrence
    assert "0/1" in params["recurrence_alt_genotypes"] and "0/0" not in params["recurrence_alt_genotypes"]
    assert f"GROUP BY {_callset('o')}, o.key" in recurrence
    assert "HAVING uniqExact(o.family_guid) > %(max_callset_families)s" in recurrence
    assert params["max_callset_families"] == 2
    # 0 is a threshold: any other family's carrier leaves the allele out.
    assert _parts(max_callset_families=0)[1]["max_callset_families"] == 0
    assert not any("max_callset_families" in clause for clause in _parts()[0])


def test_the_callset_of_a_pregnancy_is_the_one_it_is_kept_for() -> None:
    # The pattern a row's source is read with is the one a pregnancy's source is made and read
    # with (family_package_records), so the calls of every NIPT pregnancy are one callset.
    import re

    from backend.app.services.family_package_records import source_base, suffixed_source

    params = _parts(max_callset_families=1)[1]
    for source in (suffixed_source("nipt", "PREGNANCY1"), "nipt", "clair3", "haplotypecaller"):
        assert re.sub(params["pregnancy_source"], params["pregnancy_source_base"], source) == source_base(source)
    assert source_base(suffixed_source("nipt", "PREGNANCY1")) == "nipt"


def test_the_nipt_list_reads_the_callset_recurrence_as_the_family_search_does() -> None:
    from backend.app.services.nipt_query_filters import build_nipt_query_filters

    assert build_nipt_query_filters({"max_callset_families": 1}).max_callset_families == 1
    assert build_nipt_query_filters({}).max_callset_families is None


def test_the_clinvar_override_lifts_the_callset_recurrence_filter() -> None:
    release = date(2026, 11, 22)
    kept = f"({_callset('e')}, e.key) NOT IN ("
    plain = _parts(max_callset_families=1, clinvar_coga_release=release)[0][-1]
    assert plain.startswith(kept)
    clauses, params = _parts(max_callset_families=1, clinvar_pathogenic_override=True, clinvar_coga_release=release)
    lifted = clauses[-1]
    assert lifted.startswith(f"({kept}") and " OR " in lifted
    assert any(name.startswith("recurrence_override") for name in params)
    # Without a release no allele is pathogenic: nothing to lift.
    assert _parts(max_callset_families=1, clinvar_pathogenic_override=True)[0][-1].startswith(kept)


# --- the consequence --------------------------------------------------------------------


def test_a_consequence_value_joining_two_terms_is_read_as_its_terms() -> None:
    # The SQL splits a value as VEP joins terms (&, and , ; | /) and keeps a transcript
    # with any of them.
    for value in ("missense_variant&splice_region_variant", "splice_region_variant/missense_variant"):
        params: dict[str, Any] = {}
        _small_annotation_filter_condition(_filters(effect=[value]), params=params)
        assert sorted(params["detail_effect_terms"]) == ["missense_variant", "splice_region_variant"]


# --- thresholds at the precision a value is stored at -----------------------------------


def test_the_sql_compares_each_stored_float_with_its_threshold_at_32_bits() -> None:
    params: dict[str, Any] = {}
    condition = _small_annotation_filter_condition(
        _filters(
            max_gnomad_af=0.001,
            max_gnomad_exomes_af=0.001,
            max_gnomad_genomes_af=0.001,
            max_gnomad_popmax_af=0.001,
            max_topmed_af=0.001,
            max_gnomad_hom_count=1,
            min_cadd=25.3,
            min_revel=0.7,
            min_spliceai=0.35,
        ),
        params=params,
    )
    assert condition is not None
    for column in ("gnomad_af", "gnomad_exomes_af", "gnomad_genomes_af", "gnomad_popmax_af", "topmed_af"):
        assert f"ifNull(a.{column}, 0) <= toFloat32(%(detail_max_{column})s)" in condition
    # A count is stored as an integer, and compared as one.
    assert "ifNull(a.gnomad_hom_count, 0) <= %(detail_max_gnomad_hom_count)s" in condition
    # A score that is missing (or no number, stored as unknown) reads as -1, so a minimum of 0
    # keeps a score of 0 and a minimum below -1 keeps it too.
    assert "ifNull(a.cadd_phred, -1) >= toFloat32(%(detail_min_cadd)s)" in condition
    assert "ifNull(a.revel, -1) >= toFloat32(%(detail_min_revel)s)" in condition
    assert condition.count("ifNull(a.spliceai_max, -1) >= toFloat32(%(detail_min_spliceai)s)") == 2
    clauses, _params = _where(sample_filters=["PROBAND::::0.45"])
    assert any(
        "arrayMax(af) >= toFloat32(%(sample_filter_0_min_af)s)" in clause
        and "ab >= toFloat32(%(sample_filter_0_min_af)s)" in clause
        for clause in clauses
    )


def test_a_sample_filter_reads_only_the_call_columns_it_asks_of() -> None:
    # ClickHouse reads every array the lambda is given: a genotype alone reads the sample IDs
    # and the genotypes, and each minimum adds the columns it tests.
    def call_columns(sample_filter: str) -> tuple[str, str]:
        [clause] = [c for c in _where(sample_filters=[sample_filter])[0] if "sample_filter_0_samples" in c]
        return clause.removeprefix("arrayExists(").partition(" -> ")[0], clause[clause.index("e.calls.") :]

    assert call_columns("PROBAND:het") == ("(sample_id, gt)", "e.calls.sampleId, e.calls.gt)")
    assert call_columns("PROBAND::20") == ("(sample_id, gq)", "e.calls.sampleId, e.calls.gq)")
    assert call_columns("PROBAND:::25") == ("(sample_id, dp)", "e.calls.sampleId, e.calls.dp)")
    assert call_columns("PROBAND::::0.45") == (
        "(sample_id, ab, af)",
        "e.calls.sampleId, e.calls.ab, e.calls.af)",
    )
    assert call_columns("PROBAND:::::10") == ("(sample_id, ad)", "e.calls.sampleId, e.calls.ad)")
    assert call_columns("PROBAND:het:20:10:0.2:4") == (
        "(sample_id, gt, gq, dp, ab, af, ad)",
        "e.calls.sampleId, e.calls.gt, e.calls.gq, e.calls.dp, e.calls.ab, e.calls.af, e.calls.ad)",
    )


# --- the inheritance modes as the SQL's flags (One filter definition) -----------------------


# The single-variant modes, in the order a fetched row holds their flags.
_SINGLE_VARIANT_MODES = ("de_novo_dominant", "dominant_incomplete_penetrance", "recessive_homozygous", "x_linked")


def _trio_context() -> FamilyMetadataContext:
    names = {"SON": ("male", "affected"), "MOTHER": ("female", "unaffected"), "FATHER": ("male", "unaffected")}
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM_FLAGS",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": name, "sex": sex, "clinical_status": status} for name, (sex, status) in names.items()],
        sample_uuid_to_name={f"uuid-{name}": name for name in names},
        sample_name_to_uuid={name: f"uuid-{name}" for name in names},
        affected_sample_names=["SON"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
    )


def test_each_flag_is_the_inheritance_filters_own_sql() -> None:
    # One definition: the column that says a variant fits a mode is the WHERE the mode's
    # filter applies, its parameters named apart.
    from backend.app.services.small_variant_inheritance_conditions import (
        _small_native_inheritance_clauses,
        _small_segregation_flag_columns,
    )

    context = _trio_context()
    columns, params = _small_segregation_flag_columns(context)
    for mode, column in zip(_SINGLE_VARIANT_MODES, columns, strict=True):
        clauses, where_params = _small_native_inheritance_clauses(
            context, SmallVariantQueryFilters(page=1, page_size=100, inheritance=mode)
        )
        renamed = " AND ".join(f"({clause})" for clause in clauses).replace(
            "%(inheritance_", f"%(segregation_{mode}_"
        )
        assert column == f"max({renamed}) AS segregation_{mode}"
        assert {name.replace("inheritance_", f"segregation_{mode}_", 1): value for name, value in where_params.items()} == {
            name: value for name, value in params.items() if name.startswith(f"segregation_{mode}_")
        }


def test_x_linked_binds_the_sort_key_to_chromosome_x() -> None:
    from backend.app.services.small_variant_inheritance_conditions import _small_native_inheritance_clauses

    clauses, params = _small_native_inheritance_clauses(
        _trio_context(), SmallVariantQueryFilters(page=1, page_size=100, inheritance="x_linked")
    )
    assert "e.chrom IN %(inheritance_x_chromosomes)s" in clauses
    assert "e.xpos BETWEEN %(inheritance_x_xpos_start)s AND %(inheritance_x_xpos_end)s" in clauses
    # Every name the mode reads chromosome X by lies in the range, and no other chromosome.
    start, end = params["inheritance_x_xpos_start"], params["inheritance_x_xpos_end"]
    for name in params["inheritance_x_chromosomes"]:
        assert start <= _xpos(name, 1) <= _xpos(name, 156_040_895) <= end
    assert _xpos("22", 999_999_999) < start and end < _xpos("Y", 0)


def test_incomplete_penetrance_asks_of_the_affected_what_dominant_asks_and_nothing_of_the_unaffected() -> None:
    # Dominant with incomplete penetrance is de novo / dominant without its unaffected members'
    # clauses: the same one copy in every affected member (a son's hemizygous chrX call too),
    # whatever a parent who does not show the disorder carries.
    from backend.app.services.small_variant_inheritance_conditions import _small_native_inheritance_clauses

    context = _trio_context()
    dominant, dominant_params = _small_native_inheritance_clauses(
        context, SmallVariantQueryFilters(page=1, page_size=100, inheritance="de_novo_dominant")
    )
    penetrance, penetrance_params = _small_native_inheritance_clauses(
        context, SmallVariantQueryFilters(page=1, page_size=100, inheritance="dominant_incomplete_penetrance")
    )
    unaffected = [clause for clause in dominant if "unaffected" in clause]
    assert len(unaffected) == 2
    assert all(clause.startswith("NOT ") for clause in unaffected)
    assert penetrance == [clause for clause in dominant if clause not in unaffected]
    assert any("affected_hemizygous" in clause for clause in penetrance)
    assert penetrance_params == {name: value for name, value in dominant_params.items() if "unaffected" not in name}


def test_without_an_affected_member_no_variant_fits_a_mode() -> None:
    from dataclasses import replace

    from backend.app.services.small_variant_inheritance_conditions import _small_segregation_flag_columns

    columns, params = _small_segregation_flag_columns(replace(_trio_context(), affected_sample_names=[]))
    assert columns == [f"max(0) AS segregation_{mode}" for mode in _SINGLE_VARIANT_MODES]
    assert params == {}


def test_the_grouped_view_keeps_what_no_mode_keeps_with_or_without_an_affected_member() -> None:
    # "All, compound het grouped" lists every variant the other filters keep: it adds no
    # clause, and a family without an affected member keeps its variants, unlike every mode.
    from dataclasses import replace

    from backend.app.services.small_variant_inheritance_conditions import _small_native_inheritance_clauses

    grouped = SmallVariantQueryFilters(page=1, page_size=100, inheritance="all_compound_het_grouped")
    for context in (_trio_context(), replace(_trio_context(), affected_sample_names=[])):
        assert _small_native_inheritance_clauses(context, grouped) == ([], {})
    assert _small_native_inheritance_clauses(
        replace(_trio_context(), affected_sample_names=[]),
        SmallVariantQueryFilters(page=1, page_size=100, inheritance="compound_het"),
    ) == (["0"], {})


def test_the_flags_bind_no_parameter_the_search_binds() -> None:
    # A search with every part of the WHERE that binds parameters, an inheritance mode and
    # carrier screening among them: the flags' parameters are named apart from each.
    from backend.app.services.clickhouse_family_shared import _merge_params
    from backend.app.services.clickhouse_variant_queries import _small_query_filter_parts
    from backend.app.services.small_variant_inheritance_conditions import _small_segregation_flag_columns

    context = _trio_context()
    for mode in (*_SINGLE_VARIANT_MODES, "compound_het", "recessive"):
        filters = SmallVariantQueryFilters(
            page=1, page_size=100, inheritance=mode, expanded_carrier_screening=True, pass_only=True,
            phase_set=7, chromosome="X", start=1, end=2, source="clair3", rsid="rs1", gene="SYNA",
            impact=["HIGH"], max_gnomad_af=0.01, min_cadd=20.0, sift="deleterious",
            exclude_clinvar=["Benign"], sample_filters=["SON:het:20:10:0.2:4", "MOTHER:ref"],
            require_sv_second_hit=True, sv_hit_genes=["SYNA"],
        )
        where_clauses, params = _small_query_filter_parts(context, filters)
        _columns, flag_params = _small_segregation_flag_columns(context)
        assert not set(params) & set(flag_params), sorted(set(params) & set(flag_params))
        _merge_params(params, flag_params)


def test_a_parameter_bound_twice_or_a_flag_that_is_no_flag_is_refused() -> None:
    import pytest

    from backend.app.services.clickhouse_family_small_reads import (
        _merge_params,
        _segregation_flags_from_row,
    )

    params = {"a": 1}
    _merge_params(params, {"a": 1, "b": 2})
    assert params == {"a": 1, "b": 2}
    with pytest.raises(ValueError, match="bound twice"):
        _merge_params(params, {"a": 3})
    flags = _segregation_flags_from_row((0, 1, 0, 1))
    assert flags.dominant_incomplete_penetrance and flags.x_linked
    assert not flags.de_novo_dominant and not flags.recessive_homozygous
    for row in ((1, 0, 1), (1, 0, None, 0), (1, 2, 0, 0)):
        with pytest.raises(ValueError):
            _segregation_flags_from_row(row)
