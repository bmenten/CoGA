"""The Variant Explorer's search across every family of the caller's projects
(``variant_explorer_service``).

Its helpers (the variant type, the most severe class, the term lists, the table names), the
WHERE it builds over the variant carrier summary's rows (each filter it shares with the family search the family
search's own clause, read on each row's own annotation: the location, type, callset, gene,
rsID and the per-transcript filters in one subquery; ClinVar's status, exclusion and the
rescue of the frequency ceilings in the scope's release of CoGA; imputed calls left out by
default; per-sample genotype classes, read by variant), the count cap, the cursor and its
fingerprint, the review-tag filter's cap, and the gene panel read as the family page reads it.
A variant's carriers (the row limit and its truncation flag), the annotation a row shows (one
transcript's consequence and HGVS, CLIN-50) and its ClinVar (its ALTs' in the scope's release).
"""

from __future__ import annotations

import asyncio
import types
from dataclasses import replace
from datetime import date
from typing import Any

import pytest
from clickhouse_connect.driver.binding import bind_query
from fastapi import HTTPException

from backend.app.services.clickhouse_variant_queries import _small_query_filter_parts
from backend.app.services.small_variant_annotation_filters import (
    _small_annotation_scope_clauses,
    _small_annotation_filter_condition,
    _small_native_sample_filter_clauses,
)
from backend.app.services.small_variant_locus_filters import (
    _small_panel_filter_condition,
    _small_region_filter_condition,
)
from backend.app.services.clickhouse_variant_ids import _small_table_name
from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region
from backend.app.services.clinvar_coga import ClinvarCogaRead
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import SmallVariantQueryFilters
from backend.app.services import variant_explorer_carriers as vec
from backend.app.services import variant_explorer_filters as vef
from backend.app.services import variant_explorer_service as ves
from backend.app.services.variant_explorer_filters import (
    _classification_rank,
    _IMPACT_RANK,
    ExplorerScope,
    GlobalVariantFilters,
    _classify_type,
    _carriers_where,
    _first_non_empty,
    _most_severe,
)


def test_classify_type() -> None:
    assert _classify_type("A", "G") == "SNV"
    assert _classify_type("AC", "GT") == "MNV"
    assert _classify_type("A", "AG") == "INDEL"
    assert _classify_type("ACG", "A") == "INDEL"


def test_most_severe_classification_and_impact() -> None:
    assert _most_severe(["acmg_class_2", "acmg_class_5", "acmg_class_3"], _classification_rank) == "acmg_class_5"
    assert _most_severe(["MODIFIER", "HIGH", "LOW"], _IMPACT_RANK) == "HIGH"
    assert _most_severe([], _IMPACT_RANK) is None


def test_first_non_empty() -> None:
    assert _first_non_empty(["", "  ", "BRCA1"]) == "BRCA1"
    assert _first_non_empty([]) is None


def test_small_table_name_normalizes_assembly() -> None:
    name = _small_table_name("GRCh38", "entries")
    assert name.endswith("`GRCh38/SNV_INDEL/entries`")
    # A messy name is normalized to a ClickHouse-safe dataset key (shared with
    # ingestion), not rejected — so e.g. T2T can be queried.
    normalized = _small_table_name("bad assembly!", "entries")
    assert normalized.endswith("`bad_assembly_/SNV_INDEL/entries`")


def test_the_explorer_reads_excluded_clinvar_statuses_and_the_rsid_as_the_family_search_does() -> None:
    # An API value with an underscore is read as the release's stored terms read, "likely
    # benign" (CLIN-50), in the scope's release. The rsID is trimmed, as the family search trims
    # it.
    _clauses, params = _explorer_where(
        scope=_RELEASED_SCOPE, exclude_clinvar=["Likely_benign", " Benign ", ""], rsid="  rs123 "
    )
    assert params["clinvar_excluded_terms"] == ["likely benign", "benign"]
    assert params["clinvar_excluded_release"] == _RELEASE
    assert params["rsid"] == "rs123"


def test_carriers_where_binds_as_valid_clickhouse_query() -> None:
    scope = ExplorerScope(
        assembly_id="a1",
        assembly_name="GRCh38",
        project_ids=["11111111-1111-1111-1111-111111111111"],
    )
    filters = GlobalVariantFilters(gene="BRCA1", variant_type="SNV", impacts=["high"])
    params: dict = {"gt_ref_missing": ("0/0",), "gt_hom": ("1/1",)}
    clauses = _carriers_where(scope, filters, params, tag_variant_ids=["1-100-A-T"], shown_members=_MEMBERS)
    where_sql = " AND ".join(clauses)

    # The families linked to a project in scope.
    assert "hasAny(e.projects, %(scope_projects)s)" in where_sql
    assert params["scope_projects"] == ["11111111-1111-1111-1111-111111111111"]
    assert "e.variantId IN %(tag_variant_ids)s" in where_sql
    # The gene and the impact: on the row's own annotation.
    assert "(e.key, e.annotationSetHash) IN (SELECT gi.key" in where_sql
    assert "(e.key, e.annotationSetHash) IN (SELECT a.key" in where_sql
    assert "length(e.ref) = 1 AND length(e.alt) = 1" in where_sql  # SNV type filter

    # The generated WHERE (with the genotype params) must bind cleanly via the
    # same clickhouse-connect path the service uses (%(name)s substitution).
    query = (
        f"SELECT uniqExact(key) FROM db.`t` WHERE {where_sql} "
        "AND arrayExists(g -> g NOT IN %(gt_ref_missing)s, `calls.gt`)"
    )
    rendered_query, _ = bind_query(query, params)
    assert "%(scope_projects)s" not in rendered_query
    assert "%(tag_variant_ids)s" not in rendered_query


def test_carriers_where_without_filters_has_no_annotation_subquery() -> None:
    scope = ExplorerScope(assembly_id="a1", assembly_name="GRCh38", project_ids=["p1"])
    params: dict = {}
    clauses = _carriers_where(scope, GlobalVariantFilters(), params, tag_variant_ids=None, shown_members=_MEMBERS)
    where_sql = " AND ".join(clauses)
    for table in ("annotation_index", "annotations", "gene_index"):
        assert f"variants/{table}`" not in where_sql
    assert "tag_variant_ids" not in params


def test_imputed_excluded_by_default_and_included_on_opt_in() -> None:
    scope = ExplorerScope(assembly_id="a1", assembly_name="GRCh38", project_ids=["p1"])

    default_params: dict = {}
    default_clauses = _carriers_where(
        scope, GlobalVariantFilters(), default_params, tag_variant_ids=None, shown_members=_MEMBERS
    )
    # The summary marks the rows of an imputed callset (GLIMPSE2, SHAPEIT).
    assert "NOT e.imputed" in default_clauses

    opt_in_params: dict = {}
    opt_in_clauses = _carriers_where(
        scope,
        GlobalVariantFilters(include_imputed=True),
        opt_in_params,
        tag_variant_ids=None,
        shown_members=_MEMBERS,
    )
    assert all("imputed" not in clause for clause in opt_in_clauses)


def test_sample_genotype_filters_build_per_sample_subqueries() -> None:
    scope = ExplorerScope(assembly_id="a1", assembly_name="GRCh38", project_ids=["p1"])
    params: dict = {}
    clauses = _carriers_where(
        scope,
        GlobalVariantFilters(sample_genotype_filters=[("S1", "hom"), ("S2", "het"), ("S3", "het_hom")]),
        params,
        tag_variant_ids=None,
        shown_members=_MEMBERS,
    )
    where_sql = " AND ".join(clauses)
    # One membership subquery per sample (AND-ed): a variant the sample carries in one of its
    # rows, imputed callsets left out, read by variant (the owner's decision of 2026-11-06).
    assert where_sql.count("e.key IN (SELECT gs.key FROM") == 3
    assert where_sql.count("lowerUTF8(gs.source) NOT IN %(imputed_sources)s") == 3
    # Each sample's calls, in the rows of the families that show it (the owner's decision of
    # 2026-11-06).
    assert where_sql.count("gs.family_guid IN %(explorer_sample_") == 3
    assert params["explorer_sample_0_samples"] == ("S1",)
    assert params["explorer_sample_1_samples"] == ("S2",)
    assert params["explorer_sample_2_samples"] == ("S3",)
    assert [params[f"explorer_sample_{index}_families"] for index in range(3)] == [("f1",), ("f1",), ("f2",)]
    # The family page's sample filter reads each sample's call, with its genotype classes:
    # hom includes a haploid "1", het a "1/2", het_hom both.
    family_params = _small_native_sample_filter_clauses(
        replace(_FAMILY, sample_name_to_uuid={"S1": "u1", "S2": "u2", "S3": "u3"}),
        SmallVariantQueryFilters(page=1, page_size=1, sample_filters=["S1:hom", "S2:het", "S3:het|hom"]),
    )[1]
    for index in range(3):
        assert params[f"explorer_sample_{index}_gts"] == family_params[f"sample_filter_{index}_gts"]
    assert "1" in params["explorer_sample_0_gts"] and "1/2" in params["explorer_sample_1_gts"]
    assert set(params["explorer_sample_0_gts"]) | set(params["explorer_sample_1_gts"]) <= set(
        params["explorer_sample_2_gts"]
    )

    rendered_query, _ = bind_query(f"SELECT key FROM db.`t` AS e WHERE {where_sql}", params)
    assert "%(explorer_sample_0_samples)s" not in rendered_query


def test_the_explorer_reads_the_calls_their_family_shows() -> None:
    # The owner's decision of 2026-11-06: in each family's rows, the calls of its active
    # members alone, as the family search reads them. The summary counts those calls when it
    # adds the family (``variant_carrier_summary``); the sample genotype filter and the
    # carriers read the pairs (family, sample) of each member in its own family.
    members = (*_MEMBERS, ves._ShownMember(family_uuid="f3", sample_id="S1", sample_uuid="u1"))
    assert vef._shown_calls(members) == (("f1", "S1"), ("f1", "S2"), ("f2", "S3"), ("f3", "S1"))
    params: dict[str, Any] = {}
    clauses = _carriers_where(_SCOPE, GlobalVariantFilters(), params, tag_variant_ids=None, shown_members=members)
    # No variant row of the summary has key 0 (its markers do), and a family counts when it is
    # linked to a project in scope.
    assert clauses == ["e.key != 0", "hasAny(e.projects, %(scope_projects)s)", "NOT e.imputed"]
    bind_query("SELECT 1 FROM t AS e WHERE " + " AND ".join(clauses), params)


def test_a_sample_no_family_shows_keeps_no_variant() -> None:
    # A member taken out of its family: its calls stay in the family's rows, but no family of
    # the scope shows it, so the genotype filter on it keeps nothing.
    params: dict[str, Any] = {}
    clauses = _carriers_where(
        _SCOPE,
        GlobalVariantFilters(sample_genotype_filters=[("S1", "het"), ("TAKEN-OUT", "het_hom")]),
        params,
        tag_variant_ids=None,
        shown_members=_MEMBERS,
    )
    assert "0" in clauses
    assert "explorer_sample_1_samples" not in params
    # A sample named by its UUID is read as by its ID.
    by_uuid: dict[str, Any] = {}
    _carriers_where(
        _SCOPE,
        GlobalVariantFilters(sample_genotype_filters=[("u3", "het")]),
        by_uuid,
        tag_variant_ids=None,
        shown_members=_MEMBERS,
    )
    assert (by_uuid["explorer_sample_0_samples"], by_uuid["explorer_sample_0_families"]) == (("S3",), ("f2",))


def test_a_variants_counts_net_the_summary_rows_in_their_order(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[str] = []

    async def fake_execute(query, params):
        queries.append(query)
        return []

    async def no_annotation(assembly_name, keys):
        return {}

    monkeypatch.setattr(ves, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(ves, "_fetch_annotation_display", no_annotation)
    asyncio.run(
        ves._fetch_variant_rows(_RecordingSession(), _search(), sort_expr="total_samples", direction="DESC", limit=10)
    )
    (ranked,) = queries
    # One summary row per variant, project set and class; grouped in the summary's order, so
    # one variant's sums at a time.
    assert "`GRCh38/SNV_INDEL/carriers` AS e" in ranked
    assert "GROUP BY e.xpos, e.key" in ranked
    assert "optimize_aggregation_in_order = 1" in ranked
    # Asked in one query, each set a filter gathers is held to its limit, and ClickHouse
    # refuses the query past it, never cutting the set.
    assert "max_rows_in_set = 2000000, set_overflow_mode = 'throw'" in ranked
    # An aggregate row adds its counts; a family's carrier rows are netted per sample.
    assert "sumIf(e.samples, NOT e.family_guid != '')" in ranked
    assert "groupArrayIf((e.family_guid, e.sample_id, e.samples, e.het, e.hom), e.family_guid != '')" in ranked
    assert "HAVING total_samples > 0" in ranked


def test_without_a_member_the_search_and_export_ask_clickhouse_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    queries: list[str] = []

    async def fake_scope(session, user, assembly_id):
        return _SCOPE

    async def no_members(session, project_ids):
        return []

    async def fake_clickhouse(query, params=None):
        queries.append(query)
        return [[1]]

    async def no_pending(session, scope):
        return []

    monkeypatch.setattr(ves, "resolve_scope", fake_scope)
    monkeypatch.setattr(ves, "_shown_members", no_members)
    monkeypatch.setattr(ves, "_pending_families", no_pending)
    monkeypatch.setattr(ves, "execute_clickhouse", fake_clickhouse)
    page = asyncio.run(ves.search_global_small_variants(None, user=None, filters=GlobalVariantFilters()))
    export = asyncio.run(ves.export_global_small_variants(None, user=None, filters=GlobalVariantFilters()))
    assert (page.total, page.variants, export.rows, queries) == (0, [], [], [])


def test_bounded_total_caps_count_and_flags_estimate() -> None:
    from backend.app.services.variant_explorer_service import _EXPLORER_COUNT_CAP, _bounded_total

    assert _bounded_total(0) == (0, False)
    assert _bounded_total(42) == (42, False)
    # Exactly the cap is still exact (the count query fetches cap+1 to disambiguate).
    assert _bounded_total(_EXPLORER_COUNT_CAP) == (_EXPLORER_COUNT_CAP, False)
    # Past the cap the true total is unknown -> report the cap, flagged as an estimate.
    assert _bounded_total(_EXPLORER_COUNT_CAP + 1) == (_EXPLORER_COUNT_CAP, True)
    assert _bounded_total(9_999_999) == (_EXPLORER_COUNT_CAP, True)


def test_cursor_roundtrips_and_rejects_stale_or_garbage() -> None:
    from backend.app.services.variant_explorer_service import _decode_cursor, _encode_cursor

    cursor = _encode_cursor("total_samples", "desc", "fp1", 5, 123456, 99)
    assert _decode_cursor(cursor, "total_samples", "desc", "fp1") == (5, 123456, 99)
    # Stale: the sort / order / filter-set it was issued for no longer matches -> None.
    assert _decode_cursor(cursor, "position", "desc", "fp1") is None
    assert _decode_cursor(cursor, "total_samples", "asc", "fp1") is None
    assert _decode_cursor(cursor, "total_samples", "desc", "fp2") is None  # filters changed
    # Garbage in -> None, never an exception.
    assert _decode_cursor("not-valid-base64!!", "total_samples", "desc", "fp1") is None
    assert _decode_cursor("", "total_samples", "desc", "fp1") is None


def test_filters_fingerprint_is_stable_and_sensitive() -> None:
    from backend.app.services.variant_explorer_service import (
        GlobalVariantFilters,
        _filters_fingerprint,
    )

    base = _filters_fingerprint(GlobalVariantFilters(), "asm1")
    assert base == _filters_fingerprint(GlobalVariantFilters(), "asm1")  # stable
    assert base != _filters_fingerprint(GlobalVariantFilters(gene="BRCA1"), "asm1")  # filter
    assert base != _filters_fingerprint(GlobalVariantFilters(include_imputed=True), "asm1")
    assert base != _filters_fingerprint(GlobalVariantFilters(), "asm2")  # assembly


def test_seek_having_is_direction_aware_and_degenerate_safe() -> None:
    from backend.app.services.variant_explorer_service import _seek_having

    desc = _seek_having("total_samples", "DESC")
    assert "total_samples < %(cur_sort)s" in desc  # DESC seeks strictly-less
    assert "xpos > %(cur_xpos)s" in desc
    assert "key > %(cur_key)s" in desc

    asc = _seek_having("total_samples", "ASC")
    assert "total_samples > %(cur_sort)s" in asc  # ASC seeks strictly-greater

    # When the sort column IS xpos the predicate still has a unique key tiebreaker.
    pos = _seek_having("xpos", "ASC")
    assert "xpos > %(cur_sort)s" in pos and "key > %(cur_key)s" in pos


_PROJECT = "11111111-1111-1111-1111-111111111111"
_SCOPE = ExplorerScope(assembly_id="a1", assembly_name="GRCh38", project_ids=[_PROJECT])
# The scope with CoGA's ClinVar release read: the only ClinVar its filters and rows read.
_RELEASE = date(2026, 11, 22)
_RELEASED_SCOPE = ExplorerScope(
    assembly_id="a1", assembly_name="GRCh38", project_ids=[_PROJECT], clinvar_coga=ClinvarCogaRead("GRCh38", _RELEASE, True)
)
# The samples the scope's families show: S1 and S2 in family f1, S3 in family f2.
_MEMBERS = (
    ves._ShownMember(family_uuid="f1", sample_id="S1", sample_uuid="u1"),
    ves._ShownMember(family_uuid="f1", sample_id="S2", sample_uuid="u2"),
    ves._ShownMember(family_uuid="f2", sample_id="S3", sample_uuid="u3"),
)
_ANNOTATIONS = _small_table_name("GRCh38", "variants/annotations")
_ANNOTATION_INDEX = _small_table_name("GRCh38", "variants/annotation_index")


def _search(filters: GlobalVariantFilters | None = None, **inputs: Any) -> Any:
    """A search of ``filters`` over the scope's families, every member shown, no review
    filter and no panel unless given."""
    return ves._Search(
        scope=inputs.pop("scope", _SCOPE),
        filters=filters or GlobalVariantFilters(),
        tag_variant_ids=inputs.pop("tag_variant_ids", None),
        shown_members=inputs.pop("shown_members", _MEMBERS),
        panel_constraints=inputs.pop("panel_constraints", None),
    )


def _explorer_where(scope: ExplorerScope = _SCOPE, **filters: Any) -> tuple[list[str], dict[str, Any]]:
    """The explorer's WHERE clauses and parameters for these filters, over ``scope``."""
    params: dict[str, Any] = {}
    clauses = _carriers_where(
        scope, GlobalVariantFilters(**filters), params, tag_variant_ids=None, shown_members=_MEMBERS
    )
    return clauses, params


def _transcript_subqueries(clauses: list[str]) -> list[str]:
    """The clauses that read the per-transcript ``annotations`` table."""
    return [clause for clause in clauses if f"FROM {_ANNOTATIONS} AS a " in clause]


def _transcript_subquery(condition: str, *, locus: str = "") -> str:
    """The clause "one transcript of the row's own annotation meets ``condition``", the
    family search's (``_small_annotation_row_membership_condition``)."""
    return (
        "(e.key, e.annotationSetHash) IN (SELECT a.key, a.annotationSetHash"
        f" FROM {_ANNOTATIONS} AS a WHERE {locus}({condition}))"
    )


def _index_subqueries(clauses: list[str]) -> list[str]:
    """The clauses that read the per-variant ``annotation_index``."""
    return [clause for clause in clauses if f"FROM {_ANNOTATION_INDEX} AS ai " in clause]


def _family_search_condition(**explorer_filters: Any) -> tuple[str, dict[str, Any]]:
    """The condition the family search puts on one transcript for the same filters, with
    its parameters. The explorer names the impact and consequence lists in the plural."""
    renamed = {"impacts": "impact", "effects": "effect"}
    family_filters = {renamed.get(name, name): value for name, value in explorer_filters.items()}
    params: dict[str, Any] = {}
    condition = _small_annotation_filter_condition(
        SmallVariantQueryFilters(page=1, page_size=100, **family_filters), params=params
    )
    assert condition is not None
    return condition, params


def test_clinvar_rescue_keeps_pathogenic_variants_past_the_frequency_ceilings() -> None:
    # The explorer page offers "ClinVar P/LP overrules the frequency filter", on by
    # default, and the service ignored it: a pathogenic variant above a cut-off was
    # dropped although the page said it was kept. The rescue is the family search's: an
    # allele CoGA's release of the scope holds (likely) pathogenic lifts the ceilings.
    clauses, params = _explorer_where(
        scope=_RELEASED_SCOPE, max_gnomad_af=0.01, max_gnomad_hom_count=2, clinvar_pathogenic_override=True
    )
    [transcript] = _transcript_subqueries(clauses)
    frequency = _transcript_subquery(
        "(ifNull(a.gnomad_af, 0) <= toFloat32(%(detail_max_gnomad_af)s)"
        " AND ifNull(a.gnomad_hom_count, 0) <= %(detail_max_gnomad_hom_count)s)"
    )
    assert transcript == (
        f"({frequency} OR arrayExists(k -> k IN (SELECT allele_key FROM coga.`GRCh38/SNV_INDEL/clinvar` "
        "WHERE release = %(clinvar_override_release)s AND hasAny(classification_terms, %(clinvar_override_terms)s)), "
        "e.allele_keys))"
    )
    # The frequency ceilings sit only once, beside the rescue.
    assert transcript.count("a.gnomad_af") == 1
    assert not _index_subqueries(clauses)
    # The family search's terms, in the scope's release.
    assert params["clinvar_override_terms"] == ["pathogenic", "likely pathogenic"]
    assert params["clinvar_override_release"] == _RELEASE
    # The query binds (the terms are an array parameter).
    bind_query("SELECT 1 FROM t WHERE " + " AND ".join(clauses), params)


def test_frequency_ceilings_apply_to_every_variant_without_the_rescue() -> None:
    clauses, params = _explorer_where(max_gnomad_af=0.01)
    assert _transcript_subqueries(clauses) == [
        _transcript_subquery("(ifNull(a.gnomad_af, 0) <= toFloat32(%(detail_max_gnomad_af)s))")
    ]
    assert "clinvar_override_terms" not in params
    # Without a release no allele is ClinVar pathogenic: the rescue lifts nothing.
    clauses, params = _explorer_where(max_gnomad_af=0.01, clinvar_pathogenic_override=True)
    assert _transcript_subqueries(clauses) == [
        _transcript_subquery("(ifNull(a.gnomad_af, 0) <= toFloat32(%(detail_max_gnomad_af)s))")
    ]
    assert "clinvar_override_terms" not in params
    # The rescue alone, with no ceiling to lift, adds nothing.
    clauses, params = _explorer_where(scope=_RELEASED_SCOPE, clinvar_pathogenic_override=True)
    assert not _transcript_subqueries(clauses) and not _index_subqueries(clauses)
    assert not [name for name in params if name.startswith(("detail_", "ann_"))]


@pytest.mark.parametrize(
    "filters",
    [
        pytest.param({"mane_only": True, "impacts": ["HIGH"]}, id="mane-only-and-high"),
        pytest.param({"canonical_only": True, "impacts": ["HIGH"]}, id="canonical-only-and-high"),
        pytest.param({"lof_only": True, "impacts": ["MODERATE"]}, id="lof-only-and-moderate"),
        pytest.param({"mane_only": True, "min_revel": 0.5}, id="mane-only-and-revel"),
    ],
)
def test_per_transcript_filters_hold_on_one_transcript_together(filters: dict[str, Any]) -> None:
    # The family search needs one transcript to meet every annotation filter: with
    # MANE only and impact HIGH it drops a variant whose HIGH transcript is not MANE and
    # whose MANE transcript is MODIFIER. So does the explorer: both filters sit in one
    # subquery over the transcript rows, and none on the annotation index, which pools the
    # transcripts and would keep that variant.
    clauses, _params = _explorer_where(**filters)
    condition, _family_params = _family_search_condition(**filters)
    assert _transcript_subqueries(clauses) == [_transcript_subquery(condition)]
    assert not _index_subqueries(clauses)


@pytest.mark.parametrize(
    "filters",
    [
        pytest.param({"impacts": ["HIGH", "MODERATE"]}, id="impact"),
        pytest.param({"effects": ["missense_variant", "stop_gained"]}, id="consequence"),
        pytest.param({"hgvsc": "c.100"}, id="hgvsc"),
        pytest.param({"hgvsp": "p.Arg34"}, id="hgvsp"),
        pytest.param({"canonical_only": True}, id="canonical-only"),
        pytest.param({"mane_only": True}, id="mane-only"),
        pytest.param({"lof_only": True}, id="lof-only"),
        pytest.param(
            {
                "max_gnomad_af": 0.01,
                "max_gnomad_exomes_af": 0.01,
                "max_gnomad_genomes_af": 0.02,
                "max_gnomad_popmax_af": 0.03,
                "max_topmed_af": 0.04,
                "max_gnomad_ac": 50,
                "max_gnomad_hom_count": 10,
                "max_gnomad_hemi_count": 10,
            },
            id="frequency",
        ),
        pytest.param({"max_gnomad_af": 0.01, "clinvar_pathogenic_override": True}, id="frequency-rescue"),
        pytest.param({"min_cadd": 20.0}, id="cadd"),
        pytest.param({"min_revel": 0.5}, id="revel"),
        pytest.param({"min_spliceai": 0.2}, id="spliceai"),
        pytest.param({"sift": "deleterious"}, id="sift"),
        pytest.param({"polyphen": "probably_damaging"}, id="polyphen"),
        pytest.param({"min_cadd": 25.0, "min_revel": 0.5}, id="any-in-silico-predictor"),
        pytest.param({"impacts": ["HIGH"], "min_spliceai": 0.5}, id="impact-or-spliceai"),
        pytest.param({"lof_only": True, "impacts": ["HIGH"]}, id="lof-only-and-high"),
        pytest.param(
            {
                "impacts": ["HIGH", "MODERATE"],
                "max_gnomad_exomes_af": 0.01,
                "max_gnomad_genomes_af": 0.01,
                "max_gnomad_popmax_af": 0.01,
                "max_gnomad_hom_count": 10,
                "max_gnomad_hemi_count": 10,
                "clinvar_pathogenic_override": True,
                "mane_only": True,
                "min_cadd": 20.0,
            },
            id="phenotype-priority-filters-with-mane",
        ),
    ],
)
def test_the_explorer_applies_the_family_search_annotation_condition(filters: dict[str, Any]) -> None:
    # One rule: for the same annotation filters the explorer's transcript
    # condition is the family search's, with the same parameters, so the two pages keep and
    # drop the same variants: one in-silico predictor at its minimum is enough, a SpliceAI
    # score at its minimum also meets the impact and consequence filter, and ClinVar terms
    # are read as the family search reads them ("Likely_pathogenic" = "Likely pathogenic").
    clauses, params = _explorer_where(**filters)
    condition, family_params = _family_search_condition(**filters)
    assert _transcript_subqueries(clauses) == [_transcript_subquery(condition)]
    assert {name: params.get(name) for name in family_params} == family_params
    bind_query("SELECT 1 FROM t WHERE " + " AND ".join(clauses), params)


def test_the_gene_and_rsid_read_the_rows_own_annotation_and_clinvar_its_alleles() -> None:
    # As on the family page, each row is read with its own annotation (its key and annotation
    # set): the gene in the row's symbols or its gene index, the rsID in the row's own or its
    # annotation index row. The explorer read the annotation index by key, so any family's
    # annotation of a variant let every family's rows through (the owner's decision of
    # 2026-11-06). The excluded ClinVar classes are its alleles' in CoGA's release: left out
    # where every allele has one.
    clauses, _params = _explorer_where(
        scope=_RELEASED_SCOPE, gene="BRCA1", rsid="rs80357", exclude_clinvar=["Benign"]
    )
    where_sql = " AND ".join(clauses)
    assert "arrayExists(gene -> lower(gene) IN %(entry_gene_terms)s, e.gene_symbols)" in where_sql
    assert "positionCaseInsensitive(ifNull(e.rsid, ''), %(rsid)s) > 0" in where_sql
    assert where_sql.count("(e.key, e.annotationSetHash) IN (") == 2
    assert "NOT IN (" not in where_sql
    assert "NOT (notEmpty(e.allele_keys) AND arrayAll(k -> k IN (SELECT allele_key FROM coga.`GRCh38/SNV_INDEL/clinvar`" in where_sql
    assert "SELECT DISTINCT ai.key" not in where_sql


def test_the_locus_narrows_the_transcript_scan() -> None:
    # As in the family search, the locus also bounds the per-transcript subquery, so a
    # regional search does not read every transcript row of the assembly. A variant's
    # position is the same in every table, so the result does not change.
    clauses, params = _explorer_where(chromosome="17", start=43_000_000, end=43_200_000, impacts=["HIGH"])
    condition, _family_params = _family_search_condition(impacts=["HIGH"])
    assert _transcript_subqueries(clauses) == [
        _transcript_subquery(
            condition, locus="a.chrom IN %(chromosomes)s AND a.pos >= %(start)s AND a.pos <= %(end)s AND "
        )
    ]
    assert clauses[3:7] == [
        "e.chrom IN %(chromosomes)s",
        "e.pos >= %(start)s",
        "e.pos <= %(end)s",
        "e.xpos BETWEEN %(xpos_start)s AND %(xpos_end)s",
    ]
    assert (params["chromosomes"], params["start"], params["end"]) == (("17", "chr17"), 43_000_000, 43_200_000)


@pytest.mark.parametrize(
    ("chromosome", "names"),
    [
        ("17", ("17", "chr17")),
        ("chr17", ("17", "chr17")),
        ("M", ("M", "chrM", "MT", "chrMT")),
        ("chrM", ("M", "chrM", "MT", "chrMT")),
        ("MT", ("MT", "chrMT", "M", "chrM")),
    ],
)
def test_the_chromosome_is_read_with_or_without_chr_and_chrm_by_any_name(
    chromosome: str, names: tuple[str, ...]
) -> None:
    # The explorer compared the chromosome as written: "chrM:1-16569" (sent as M) found
    # nothing of a family whose VCF names the mitochondrion MT, which its family page finds.
    clauses, params = _explorer_where(chromosome=chromosome)
    assert "e.chrom IN %(chromosomes)s" in clauses
    assert params["chromosomes"] == names


def _without_family_keys(clause: str) -> str:
    """A family search clause less what bounds its annotation subqueries to the family's own
    variants (``_small_family_key_condition``): the explorer reads every family's at once."""
    head = " AND identity("
    while (start := clause.find(head)) != -1:
        index = clause.index(" IN (SELECT fk.key FROM ", start) + len(" IN ")
        depth = 0
        while True:
            depth += {"(": 1, ")": -1}.get(clause[index], 0)
            index += 1
            if depth == 0:
                break
        clause = clause[:start] + clause[index:]
    return clause


def _on_the_shared_table(clause: str, scope: list[str]) -> str:
    """A family search clause with each condition it reads on the row's own transcripts
    (``arrayExists(a -> (…), e.transcripts)``, ``_small_own_transcripts_condition``) written as
    the subquery over the shared transcript table that keeps the same rows, the one the
    explorer reads (``_small_annotation_row_membership_condition``): its rows hold no
    transcripts. ``scope`` is the subquery's locus (``_small_annotation_scope_clauses``)."""
    head = "arrayExists(a -> ("
    while (start := clause.find(head)) != -1:
        negated = clause[max(start - 4, 0) : start] == "NOT "
        index = start + len(head)
        depth = 1
        while depth:
            depth += {"(": 1, ")": -1}.get(clause[index], 0)
            index += 1
        condition = clause[start + len(head) : index - 1]
        tail = ", e.transcripts)"
        assert clause[index:].startswith(tail)
        where = " AND ".join([*scope, f"({condition})"])
        subquery = (
            f"(e.key, e.annotationSetHash) {'NOT IN' if negated else 'IN'} (SELECT a.key, a.annotationSetHash "
            f"FROM coga.`GRCh38/SNV_INDEL/variants/annotations` AS a WHERE {where})"
        )
        clause = clause[: start - (4 if negated else 0)] + subquery + clause[index + len(tail) :]
    return clause


# The family search's clauses that are a family's alone.
_FAMILY_ONLY_CLAUSES = {"e.family_guid = %(family_guid)s", "e.sign = 1", "e.project_guid IN %(project_ids)s", "0"}


@pytest.mark.parametrize(
    ("explorer_filters", "family_filters"),
    [
        pytest.param({}, {}, id="imputed-callsets"),
        pytest.param({"chromosome": "chrM"}, {"chromosome": "chrM"}, id="chromosome"),
        pytest.param({"chromosome": "X", "start": 100, "end": 200}, {"chromosome": "X", "start": 100, "end": 200}, id="location"),
        pytest.param({"start": 43_000_000}, {"start": 43_000_000}, id="start-alone"),
        pytest.param({"variant_type": "mnv"}, {"variant_type": "mnv"}, id="type"),
        pytest.param({"gene": "BRCA1, ENSG0001"}, {"gene": "BRCA1, ENSG0001"}, id="gene"),
        pytest.param({"rsid": " rs123 "}, {"rsid": " rs123 "}, id="rsid"),
        pytest.param({"exclude_clinvar": ["Likely_benign"]}, {"exclude_clinvar": ["Likely_benign"]}, id="excluded-clinvar"),
        pytest.param(
            {"chromosome": "17", "start": 1, "end": 2, "impacts": ["HIGH"], "mane_only": True, "max_gnomad_af": 0.01},
            {"chromosome": "17", "start": 1, "end": 2, "impact": ["HIGH"], "mane_only": True, "max_gnomad_af": 0.01},
            id="per-transcript-at-a-locus",
        ),
        pytest.param(
            {"gene": "BRCA1", "rsid": "rs1", "exclude_clinvar": ["Benign"], "variant_type": "SNV", "chromosome": "1"},
            {"gene": "BRCA1", "rsid": "rs1", "exclude_clinvar": ["Benign"], "variant_type": "SNV", "chromosome": "1"},
            id="together",
        ),
    ],
)
def test_the_explorer_reads_each_shared_filter_with_the_family_search_clause(
    explorer_filters: dict[str, Any], family_filters: dict[str, Any]
) -> None:
    # One definition (the roadmap's *Variant Explorer filters*): every clause the explorer
    # puts on a row for a filter it shares with the family search is the clause the family
    # search puts on its rows, with the same parameters, less the bound of the family's own
    # variants, and with a condition the family search reads on its rows' own transcripts
    # read on the shared table, which keeps the same rows; and the family search puts no
    # other clause for these filters.
    _assert_the_family_search_clauses(_SCOPE, explorer_filters, family_filters)


@pytest.mark.parametrize(
    "filters",
    [
        pytest.param({"clinvar": ["Pathogenic", "Likely_pathogenic"]}, id="clinvar"),
        pytest.param({"exclude_clinvar": ["Likely_benign", "Benign"]}, id="excluded-clinvar"),
        pytest.param({"max_gnomad_af": 0.01, "clinvar_pathogenic_override": True}, id="frequency-rescue"),
        pytest.param(
            {"chromosome": "17", "start": 1, "end": 2, "max_gnomad_af": 0.01, "mane_only": True,
             "clinvar_pathogenic_override": True},
            id="rescue-with-a-filter-it-does-not-lift",
        ),
    ],
)
def test_the_explorer_reads_clinvar_in_the_scopes_release_as_the_family_search_does(filters: dict[str, Any]) -> None:
    # ClinVar is CoGA's release's: the explorer's ClinVar status, exclusion and P/LP rescue are
    # the family search's clauses on the same release.
    _assert_the_family_search_clauses(
        _RELEASED_SCOPE, filters, {**filters, "clinvar_coga_release": _RELEASE}
    )


def _assert_the_family_search_clauses(
    scope: ExplorerScope, explorer_filters: dict[str, Any], family_filters: dict[str, Any]
) -> None:
    clauses, params = _explorer_where(scope=scope, **explorer_filters)
    # The explorer's own: a variant row of the summary, its projects, and no imputed callset
    # (the summary's own column for the family search's callset clause).
    assert clauses[:3] == ["e.key != 0", "hasAny(e.projects, %(scope_projects)s)", "NOT e.imputed"]
    family_search_filters = SmallVariantQueryFilters(page=1, page_size=100, **family_filters)
    family_clauses, family_params = _small_query_filter_parts(
        _FAMILY, family_search_filters, exclude_imputed=True
    )
    assert "lowerUTF8(e.source) NOT IN %(imputed_sources)s" in family_clauses
    scope = _small_annotation_scope_clauses(family_search_filters, params=dict(family_params), alias="a")
    shared = [
        _on_the_shared_table(_without_family_keys(clause), scope)
        for clause in family_clauses
        if clause not in _FAMILY_ONLY_CLAUSES and clause != "lowerUTF8(e.source) NOT IN %(imputed_sources)s"
    ]
    assert clauses[3:] == shared
    assert shared or not explorer_filters
    explorer_params = {
        name: value for name, value in params.items() if name not in {"project_guids", "scope_projects"}
    }
    assert explorer_params == {name: family_params[name] for name in explorer_params}
    bind_query("SELECT 1 FROM t AS e WHERE " + " AND ".join(clauses), params)


class _RecordingSession:
    """Records each statement with its parameters and answers with ``rows``."""

    def __init__(self, rows=()) -> None:
        self.rows = list(rows)
        self.calls: list[tuple[object, dict]] = []

    async def execute(self, statement, params=None):
        self.calls.append((statement, dict(params or {})))
        rows = self.rows
        return types.SimpleNamespace(
            all=lambda: list(rows),
            mappings=lambda: types.SimpleNamespace(all=lambda: list(rows)),
        )


def test_review_filter_reads_one_id_past_its_cap_in_variant_id_order() -> None:
    # The tag / classification filter takes at most `limit` ids. Postgres returns them in
    # variant_id order with one more, so a capped list is the same on every request and the
    # caller knows more matched.
    from backend.app.services.variant_explorer_carriers import _variant_ids_matching_reviews

    session = _RecordingSession(rows=[("1-100-A-G",), ("1-200-A-G",), ("1-300-A-G",)])
    variant_ids, capped = asyncio.run(
        _variant_ids_matching_reviews(
            session, project_ids=[_PROJECT], classifications=[], tags=["report"], limit=2
        )
    )
    assert (variant_ids, capped) == (["1-100-A-G", "1-200-A-G"], True)
    statement, params = session.calls[0]
    assert "ORDER BY r.variant_id" in str(statement)
    assert "LIMIT :limit" in str(statement)
    assert params["limit"] == 3

    within = _RecordingSession(rows=[("1-100-A-G",), ("1-200-A-G",)])
    assert asyncio.run(
        _variant_ids_matching_reviews(
            within, project_ids=[_PROJECT], classifications=["pathogenic"], tags=[], limit=2
        )
    ) == (["1-100-A-G", "1-200-A-G"], False)


def test_the_classification_filter_matches_a_review_whatever_the_case_of_its_label() -> None:
    # The classification is free text: a review or a filter may hold "Likely Pathogenic - class
    # 4". Both sides are lowercased, as the family page compares them.
    from backend.app.services.variant_explorer_carriers import _variant_ids_matching_reviews

    session = _RecordingSession(rows=[("1-100-A-G",)])
    asyncio.run(
        _variant_ids_matching_reviews(
            session,
            project_ids=[_PROJECT],
            classifications=["Likely Pathogenic - class 4", " likely pathogenic - class 4", "VUS - class 3"],
            tags=[],
            limit=10,
        )
    )
    statement, params = session.calls[0]
    assert params["classifications"] == ["likely pathogenic - class 4", "vus - class 3"]
    assert "lower((CASE" in str(statement) and ") IN (__[POSTCOMPILE_classifications])" in str(statement)


def test_review_display_map_binds_any_number_of_variant_ids_as_one_parameter() -> None:
    # An export hydrates up to 50,001 rows. One bind parameter per id (an expanding IN) put
    # more parameters in the statement than the 32,767 asyncpg takes, so every export of a
    # result larger than that failed.
    from sqlalchemy.dialects.postgresql.asyncpg import dialect as asyncpg_dialect

    from backend.app.services.variant_explorer_service import _review_display_map

    session = _RecordingSession()
    variant_ids = [f"1-{100 + index}-A-G" for index in range(50_001)]
    asyncio.run(_review_display_map(session, project_ids=[_PROJECT], variant_ids=variant_ids))
    statement, params = session.calls[0]
    expanded = statement.compile(dialect=asyncpg_dialect()).construct_expanded_state(params)
    # One parameter for the project and one array holding every id.
    assert len(expanded.positiontup) == 2
    assert expanded.parameters["variant_ids"] == variant_ids


@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        # The labels the review dialog writes, ACMG and CNV alike.
        (
            ["Likely benign - class 2", "VUS - class 3", "Pathogenic - class 5", "Likely pathogenic - class 4"],
            "Pathogenic - class 5",
        ),
        # The same labels in any case.
        (["likely benign - class 2", "Likely pathogenic - class 4", "VUS - class 3"], "Likely pathogenic - class 4"),
        (["BENIGN - CLASS 1", "likely benign - class 2"], "likely benign - class 2"),
        # The ACMG and CNV class keys.
        (["acmg_class_3", "cnv_class_5", "acmg_class_4"], "cnv_class_5"),
        # The bare class words the review API also takes (free text), in any case or spelling;
        # a class word the family page reads as its class shows as the class label.
        (["VUS", "Likely_Pathogenic", "benign"], "Likely_Pathogenic"),
        (["uncertain significance", "likely benign", "Pathogenic"], "Pathogenic - class 5"),
        # Text that names no class loses to any class.
        (["Not a class", "Benign - class 1"], "Benign - class 1"),
    ],
)
def test_the_explorer_shows_the_most_severe_classification_whatever_form_it_is_stored_in(
    monkeypatch, stored, shown
) -> None:
    # each stored form ranks by the class it names. Were a label to rank 0, the first
    # review read would win, and a variant classified pathogenic in one family and likely benign
    # in another could show "Likely benign - class 2".
    # One review row per family; the labels alternate between the variant's own
    # classification and its compound-het pair's.
    review_rows = [
        _review_row(
            classification=None if index % 2 else label,
            compound_het_classification=label if index % 2 else None,
        )
        for index, label in enumerate(stored)
    ]
    assert _shown_row(monkeypatch, review_rows).classification == shown


def _review_row(**fields: Any) -> dict[str, Any]:
    """A review row as the Explorer's review lookup reads it: one family's review of the variant."""
    return {
        "variant_id": "1-100-A-G",
        "family_id": "00000000-0000-0000-0000-00000000000a",
        "classification": None,
        "tags": [],
        "compound_het_classification": None,
        "compound_het_tags": [],
        "updated_at": None,
        **fields,
    }


def _shown_row(
    monkeypatch: pytest.MonkeyPatch,
    review_rows: list[dict[str, Any]],
    session=None,
    classifications: tuple[str, ...] = (),
):
    """The Explorer row of variant 1-100-A-G, its reviews read as ``review_rows``, under the class
    filter ``classifications``."""

    async def fake_execute(query, params):
        if "row_gene_symbols" in query:
            # key, variant_id, chrom, pos, ref, alt, rsid, genes
            return [(7, "1-100-A-G", "1", 100, "A", "G", "", ["BRCA1"])]
        # key, xpos, families, hom, het, total
        return [(7, 1_000_000_100, 2, 0, 2, 2)]

    async def no_annotation(assembly_name, keys):
        return {}

    monkeypatch.setattr(ves, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(ves, "_fetch_annotation_display", no_annotation)
    rows, _cursors = asyncio.run(
        ves._fetch_variant_rows(
            session or _RecordingSession(rows=review_rows),
            _search(GlobalVariantFilters(classifications=list(classifications))),
            sort_expr="total_samples",
            direction="DESC",
            limit=10,
        )
    )
    return rows[0]


@pytest.mark.parametrize(
    ("reviews", "shown"),
    [
        # A review classified by its class tag alone, with no classification text: the quick
        # tag toggle and a client of the review API can store one. The family page shows its
        # class; the Explorer showed none.
        ([{"tags": ["acmg_class_4", "report"]}], "Likely pathogenic - class 4"),
        ([{"compound_het_tags": ["acmg_class_5"]}], "Pathogenic - class 5"),
        # A class tag outranks another family's classification text, and loses to a more
        # severe one.
        (
            [{"classification": "Likely benign - class 2"}, {"tags": ["acmg_class_4"]}],
            "Likely pathogenic - class 4",
        ),
        (
            [{"classification": "Pathogenic - class 5"}, {"tags": ["acmg_class_3"]}],
            "Pathogenic - class 5",
        ),
        # Text and tag together, as the family page reads them: a class tag before a class
        # label, a class word before a class tag (normalizeReviewClassification).
        ([{"classification": "VUS - class 3", "tags": ["acmg_class_4"]}], "Likely pathogenic - class 4"),
        ([{"classification": "VUS", "tags": ["acmg_class_4"]}], "VUS - class 3"),
        (
            [{"compound_het_classification": "Likely benign - class 2", "compound_het_tags": ["acmg_class_5"]}],
            "Pathogenic - class 5",
        ),
        # Of two class tags of one review, the more severe.
        ([{"tags": ["acmg_class_1", "acmg_class_4"]}], "Likely pathogenic - class 4"),
        # A VUS tier is no class tag.
        ([{"tags": ["acmg_vus_hot", "report"]}], None),
    ],
)
def test_the_explorer_shows_the_class_of_a_review_as_the_family_page_reads_it(
    monkeypatch, reviews, shown
) -> None:
    # The Explorer read a review's classification text alone. A review classified by
    # its class tag (no text) showed no class, though the family page shows one.
    review_rows = [
        _review_row(family_id=f"00000000-0000-0000-0000-00000000000{index}", **fields)
        for index, fields in enumerate(reviews)
    ]
    assert _shown_row(monkeypatch, review_rows).classification == shown


def test_the_shown_class_and_review_time_do_not_depend_on_the_order_the_reviews_are_read(monkeypatch) -> None:
    # The review lookup had no ORDER BY, and of two reviews of the same class the first
    # read was shown. Of two reviews of one class the one saved last is shown, then the one of
    # the lower family id; the review time is the latest, whatever the order.
    from datetime import datetime, timezone

    earlier = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc)
    later = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)
    by_key = _review_row(family_id="00000000-0000-0000-0000-00000000000a", classification="acmg_class_4", updated_at=earlier)
    by_label = _review_row(
        family_id="00000000-0000-0000-0000-00000000000b", classification="Likely pathogenic - class 4", updated_at=later
    )
    benign = _review_row(family_id="00000000-0000-0000-0000-00000000000c", classification="Benign - class 1", updated_at=later)
    for rows in ([by_key, by_label, benign], [benign, by_label, by_key]):
        row = _shown_row(monkeypatch, rows)
        assert row.classification == "Likely pathogenic - class 4"
        assert row.last_seen == later

    # The same with the later review classified by its class tag alone.
    by_tag = {**by_label, "classification": None, "tags": ["acmg_class_4"]}
    for rows in ([by_key, by_tag, benign], [benign, by_tag, by_key]):
        row = _shown_row(monkeypatch, rows)
        assert row.classification == "Likely pathogenic - class 4"
        assert row.last_seen == later

    # Saved at the same time: the review of the lower family id.
    same_time = {**by_key, "updated_at": later}
    for rows in ([same_time, by_tag], [by_tag, same_time]):
        assert _shown_row(monkeypatch, rows).classification == "acmg_class_4"

    # The text beside the class shown is that review's, as stored.
    assert _shown_row(monkeypatch, [by_key, by_label, benign]).classification_text == "Likely pathogenic - class 4"
    assert _shown_row(monkeypatch, [by_key, by_tag, benign]).classification_text is None

    # Postgres reads the reviews in that order too.
    session = _RecordingSession(rows=[by_key])
    _shown_row(monkeypatch, [], session=session)
    statement = " ".join(str(session.calls[0][0]).split())
    assert "r.family_id::text AS family_id" in statement
    assert "ORDER BY r.variant_id, r.updated_at DESC, r.family_id" in statement


@pytest.mark.parametrize(
    ("reviews", "shown", "text"),
    [
        # One review: its text as stored beside the class it shows, a class word or a class tag's.
        ([{"classification": "VUS", "tags": ["acmg_class_4"]}], "VUS - class 3", "VUS"),
        ([{"classification": "VUS - class 3", "tags": ["acmg_class_4"]}], "Likely pathogenic - class 4", "VUS - class 3"),
        ([{"classification": "  My own words  ", "tags": ["acmg_vus_hot"]}], "My own words", "  My own words  "),
        ([{"tags": ["acmg_class_4", "report"]}], "Likely pathogenic - class 4", None),
        # Two families: the text of the review whose class the row shows, not the other's.
        (
            [{"classification": "Likely benign - class 2"}, {"classification": "Some free text", "tags": ["acmg_class_5"]}],
            "Pathogenic - class 5",
            "Some free text",
        ),
        # A compound-het pair's class: the pair's text.
        (
            [{"classification": "benign", "compound_het_classification": "VUS", "compound_het_tags": ["acmg_class_5"]}],
            "VUS - class 3",
            "VUS",
        ),
        # No class and no text: neither.
        ([{"tags": ["acmg_vus_hot", "secondary_finding"]}], None, None),
    ],
)
def test_the_explorer_row_carries_the_text_of_the_review_whose_class_it_shows(monkeypatch, reviews, shown, text) -> None:
    # The owner's decision of 2026-11-10: the export's Classification column holds the
    # class shown and a Classification text column the classification as written. A row of the
    # Explorer stands for the reviews of every family: the text is that of the review whose class
    # the row shows (its own, or its compound-het pair's), as stored.
    review_rows = [
        _review_row(family_id=f"00000000-0000-0000-0000-00000000000{index}", **fields)
        for index, fields in enumerate(reviews)
    ]
    row = _shown_row(monkeypatch, review_rows)
    assert (row.classification, row.classification_text) == (shown, text)
    # Without a class filter the row shows the most severe class: no review shows a more severe one.
    assert row.more_severe_classification is None


_CLASS_5 = {"classification": "Pathogenic - class 5"}
_CLASS_4 = {"classification": "Likely pathogenic - class 4"}
_CLASS_3 = {"classification": "VUS"}
_CLASS_2 = {"classification": "Likely benign - class 2"}


@pytest.mark.parametrize(
    ("reviews", "asked", "shown", "text", "more_severe"),
    [
        ([_CLASS_5, _CLASS_3], ("VUS - class 3",), "VUS - class 3", "VUS", "Pathogenic - class 5"),
        # The filter's own reading of a class: a bare class word, in any case.
        ([_CLASS_5, _CLASS_3], ("vus",), "VUS - class 3", "VUS", "Pathogenic - class 5"),
        # Several classes: the most severe of those that match.
        (
            [_CLASS_5, _CLASS_4, _CLASS_2],
            ("Likely benign - class 2", "Likely pathogenic - class 4"),
            "Likely pathogenic - class 4",
            "Likely pathogenic - class 4",
            "Pathogenic - class 5",
        ),
        ([_CLASS_5, _CLASS_3], ("VUS - class 3", "Pathogenic - class 5"), "Pathogenic - class 5", "Pathogenic - class 5", None),
        # A milder class of another review is not named.
        ([_CLASS_3, _CLASS_2], ("VUS - class 3",), "VUS - class 3", "VUS", None),
        # A review that shows the class by its tag alone has no text.
        ([{"tags": ["acmg_class_3"]}, _CLASS_5], ("VUS - class 3",), "VUS - class 3", None, "Pathogenic - class 5"),
        # The variant's own class, and its compound-het pair's.
        (
            [{"classification": "VUS", "compound_het_classification": "Pathogenic - class 5"}],
            ("VUS - class 3",),
            "VUS - class 3",
            "VUS",
            "Pathogenic - class 5",
        ),
    ],
)
def test_under_a_class_filter_the_row_shows_the_class_that_matched_and_a_more_severe_one_beside_it(
    monkeypatch, reviews, asked, shown, text, more_severe
) -> None:
    # The owner's decision of 2026-12-24.
    review_rows = [
        _review_row(family_id=f"00000000-0000-0000-0000-00000000000{index}", **fields)
        for index, fields in enumerate(reviews)
    ]
    row = _shown_row(monkeypatch, review_rows, classifications=asked)
    assert (row.classification, row.classification_text) == (shown, text)
    assert row.more_severe_classification == more_severe


def test_the_classification_filter_keeps_a_review_by_the_class_it_shows_as_the_family_search_does() -> None:
    # The filter keeps a review, or its pair review, by the class it shows (the owner's decision
    # of 2026-11-10), so a review classified by its class tag is found by the class it is shown
    # with. It does so in SQL:
    # review_class_label_sql over the review's own text and tags and over the pair's, the rule of
    # the family search's filter (review_shows_class). A bare class word asks for its class.
    # integration/test_variant_explorer_export_integration.py evaluates the SQL on Postgres
    # beside the Python rule, and compares this filter with the family search's.
    from backend.app.services.review_pg_utils import review_class_label_sql
    from backend.app.services.variant_explorer_carriers import _variant_ids_matching_reviews

    session = _RecordingSession(rows=[("1-100-A-G",)])
    asyncio.run(
        _variant_ids_matching_reviews(
            session,
            project_ids=[_PROJECT],
            classifications=["Likely pathogenic - class 4", "VUS"],
            tags=[],
            limit=10,
        )
    )
    statement, params = session.calls[0]
    own, own_params = review_class_label_sql("r.classification", "r.tags")
    pair, pair_params = review_class_label_sql("r.compound_het_classification", "r.compound_het_tags")
    assert own_params == pair_params
    sql = str(statement)
    assert f"(lower({own}) IN (__[POSTCOMPILE_classifications])" in sql
    assert f"OR lower({pair}) IN (__[POSTCOMPILE_classifications]))" in sql
    assert params["classifications"] == ["likely pathogenic - class 4", "vus - class 3"]
    assert {name: params[name] for name in own_params} == own_params


def test_the_sql_class_rule_reads_the_python_rule_s_tables() -> None:
    # The SQL rule binds the class words, the class tags in their order and the labels from the
    # Python tables, and trims what str.strip() trims: the two cannot read a class apart.
    import sys

    from backend.app.services import acmg_points
    from backend.app.services.review_pg_utils import (
        CLASS_WORD_TAG_KEYS,
        _STRIPPED_CHARACTERS,
        review_class_label_sql,
    )

    sql, params = review_class_label_sql("r.classification", "r.tags")
    words = [params[f"rcl_word_{index}"] for index in range(len(CLASS_WORD_TAG_KEYS))]
    assert words == list(CLASS_WORD_TAG_KEYS)
    assert [params[f"rcl_word_label_{index}"] for index in range(len(words))] == [
        acmg_points.CLASS_LABELS[tag] for tag in CLASS_WORD_TAG_KEYS.values()
    ]
    tags = [params[f"rcl_tag_{index}"] for index in range(len(acmg_points.CLASS_LABELS))]
    assert tags == list(acmg_points.CLASS_LABELS)
    assert [params[f"rcl_tag_label_{index}"] for index in range(len(tags))] == list(
        acmg_points.CLASS_LABELS.values()
    )
    # The class words come first, then the tags, most severe first, then the text.
    assert sql.index("rcl_word_4") < sql.index("rcl_tag_0") < sql.index("rcl_tag_4") < sql.index("ELSE NULLIF")
    assert params["rcl_strip"] == _STRIPPED_CHARACTERS
    assert set(_STRIPPED_CHARACTERS) == {
        chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace()
    }
    # Only a column name goes into the SQL.
    for column in ("r.classification; DROP TABLE x", "lower(r.classification)", ""):
        with pytest.raises(ValueError):
            review_class_label_sql(column, "r.tags")
        with pytest.raises(ValueError):
            review_class_label_sql("r.classification", column)


def test_a_classification_ranks_by_the_class_it_names() -> None:
    rank = ves._classification_rank
    for label, expected in [
        ("Pathogenic - class 5", 5),
        ("Likely Pathogenic - class 4", 4),
        ("Likely pathogenic - class 4", 4),
        ("VUS - class 3", 3),
        ("Likely benign - class 2", 2),
        ("Benign - class 1", 1),
        ("acmg_class_5", 5),
        ("cnv_class_1", 1),
        ("PATHOGENIC", 5),
        ("likely_pathogenic", 4),
        ("Uncertain significance", 3),
        ("vus", 3),
        ("Likely Benign", 2),
        ("benign", 1),
    ]:
        assert rank(label) == expected, label
    # Text that names no class ranks below every class, so a class always wins over it.
    for label in ("", "   ", "Not a class", "Pathogenic variant", "class 6"):
        assert rank(label) == 0, label


def test_mane_only_keeps_a_mane_select_or_a_mane_plus_clinical_transcript() -> None:
    # The explorer's *MANE only* read has_mane_select alone, so a variant whose MANE
    # transcript is MANE Plus Clinical was dropped, while the family search keeps it. It
    # reads both flags of a transcript, the family search's condition.
    clauses, params = _explorer_where(mane_only=True)
    assert _transcript_subqueries(clauses) == [_transcript_subquery("((a.mane_select OR a.mane_plus_clinical))")]
    assert not [name for name in params if name.startswith(("detail_", "ann_"))]
    # Off, it adds nothing.
    clauses, _params = _explorer_where()
    assert not _transcript_subqueries(clauses) and not _index_subqueries(clauses)


# --- the gene panel, as the family page applies it ----------------------------------------

_FAMILY = FamilyMetadataContext(
    family_uuid="f1",
    family_id="F1",
    project_ids=[_PROJECT],
    sample_rows=[],
    sample_uuid_to_name={},
    sample_name_to_uuid={},
    affected_sample_names=[],
    assembly_id="a1",
    assembly_name="GRCh38",
)
_PANEL_ID = "00000000-0000-4000-8000-000000000048"


def _panel(genes: tuple[str, ...] = (), regions: tuple[tuple[str, int, int], ...] = ()) -> PanelFilterConstraints:
    return PanelFilterConstraints(
        genes=genes, regions=tuple(Region(chr=chrom, start=start, end=end) for chrom, start, end in regions)
    )


def _explorer_panel(panel: PanelFilterConstraints, **filters: Any) -> tuple[list[str], dict[str, Any]]:
    """The explorer's WHERE clauses and parameters for this panel, read as the family page
    reads it."""
    params: dict[str, Any] = {}
    clauses = _carriers_where(
        _SCOPE,
        GlobalVariantFilters(**filters),
        params,
        tag_variant_ids=None,
        shown_members=_MEMBERS,
        panel_constraints=panel,
    )
    return clauses, params


def _family_panel(panel: PanelFilterConstraints) -> tuple[str | None, dict[str, Any]]:
    """The family page's panel condition, with its parameters, for the same panel, less what
    narrows it to the family's own variants: the explorer reads every family's at once.

    The family page reads the gene index for the keys of the family's rows only
    (``_small_family_key_condition``); that bound, and its parameters, are taken out here
    after checking that the family page has it."""
    params: dict[str, Any] = {}
    condition = _small_panel_filter_condition(
        _FAMILY, SmallVariantQueryFilters(page=1, page_size=100), panel, params=params
    )
    if condition is not None and panel.genes:
        head = " AND identity(gi.key) IN (SELECT fk.key FROM "
        start = condition.index(head)
        depth, index = 1, start + len(head)
        while depth:
            depth += {"(": 1, ")": -1}.get(condition[index], 0)
            index += 1
        bound = condition[start:index]
        assert "fk.family_guid = %(annotation_family_guid)s" in bound
        condition = condition.replace(bound, "")
        assert params.pop("annotation_family_guid") == _FAMILY.family_uuid
        assert params.pop("annotation_project_ids") == tuple(_FAMILY.project_ids)
    return condition, params


def _region_join(panel: PanelFilterConstraints) -> str:
    from backend.app.services.variant_explorer_filters import _region_key_condition

    condition = _region_key_condition(
        _SCOPE, vef._family_search_filters(GlobalVariantFilters(), _SCOPE), panel.regions, prefix="panel_region", params={}
    )
    assert condition is not None
    return condition


def test_the_panel_is_the_family_page_condition_with_its_regions_joined() -> None:
    # The explorer's panel condition is the family page's own, with the same parameters: the
    # regions, the row's gene symbols, the gene index, so it keeps a variant in one of the
    # panel's regions (a PanelApp region, or a gene's locus in the gene reference) as the
    # family page does, not the panel's gene symbols alone. Only the regions are tested as a
    # join, which reads every family's variants at once with the same answer.
    panel = _panel(genes=("SYN48A",), regions=(("chr9", 137_101_312, 137_101_900), ("9", 100, 200)))
    clauses, params = _explorer_panel(panel)
    family_condition, family_params = _family_panel(panel)
    family_regions = _small_region_filter_condition(panel.regions, prefix="panel_region", params={})
    assert family_condition is not None and family_regions is not None
    assert family_regions in family_condition
    assert family_condition.replace(family_regions, _region_join(panel)) in clauses
    assert {name: params.get(name) for name in family_params} == family_params
    # The genes are read as the family page reads them: the row's own symbols and the gene
    # index (its symbols and gene ids), not the annotation index's symbols alone.
    assert params["panel_gene_terms"] == ("syn48a",)
    assert params["panel_annotation_gene_terms"] == ("syn48a",)
    assert not [clause for clause in clauses if "ai.gene_symbols" in clause]
    bind_query("SELECT 1 FROM t AS e WHERE " + " AND ".join(clauses), params)


def test_a_panel_of_regions_only_keeps_the_variants_in_its_regions() -> None:
    # A panel of PanelApp regions has no gene: the explorer applied no panel at all and
    # listed every variant. The family page keeps the variants in its regions.
    panel = _panel(regions=(("9", 137_101_312, 137_101_900),))
    clauses, params = _explorer_panel(panel)
    family_condition, family_params = _family_panel(panel)
    assert family_condition == f"({_small_region_filter_condition(panel.regions, prefix='panel_region', params={})})"
    assert f"({_region_join(panel)})" in clauses
    assert params == {**params, **family_params}
    assert "panel_gene_terms" not in params


def test_a_large_gene_panel_is_matched_by_its_genes_and_its_regions() -> None:
    # As on the family page: a panel of genes with more than 1,000 regions, such as the
    # Mendeliome, keeps the variants in its regions as well as its genes' (owner decision
    # 2026-10-14). It was matched on its genes' symbols alone, and its regions not read.
    regions = tuple(("2", 10_000 * index, 10_000 * index + 500) for index in range(1_001))
    panel = _panel(genes=("SYN48A", "SYN48B"), regions=regions)
    clauses, params = _explorer_panel(panel)
    family_condition, family_params = _family_panel(panel)
    family_regions = _small_region_filter_condition(panel.regions, prefix="panel_region", params={})
    assert family_condition is not None and family_regions is not None
    assert family_condition.replace(family_regions, _region_join(panel)) in clauses
    assert {name: params.get(name) for name in family_params} == family_params
    assert len(params["panel_region_chromosomes"]) == 1_001
    assert params["panel_gene_terms"] == ("syn48a", "syn48b")
    # The regions are joined to the annotation index once, not tested against each row.
    assert len([clause for clause in clauses if "variant_window" in clause]) == 1
    assert not [clause for clause in clauses if "arrayExists((region_chrom" in clause]
    bind_query("SELECT 1 FROM t AS e WHERE " + " AND ".join(clauses), params)


def test_the_region_join_reads_the_regions_as_the_family_page_does() -> None:
    # One reading of a region (_small_region_bounds): the chromosome by its match key ("chr"
    # dropped, M read as MT), start and end in order, each region once, one without a
    # chromosome left out.
    from backend.app.services.variant_explorer_filters import _region_key_condition

    panel = _panel(
        regions=(("chr1", 200, 100), ("1", 100, 200), ("chrM", 5, 10), ("", 1, 2), ("X", 7, 7))
    )
    explorer_params: dict[str, Any] = {}
    family_params: dict[str, Any] = {}
    unfiltered = vef._family_search_filters(GlobalVariantFilters(), _SCOPE)
    condition = _region_key_condition(_SCOPE, unfiltered, panel.regions, prefix="panel_region", params=explorer_params)
    _small_region_filter_condition(panel.regions, prefix="panel_region", params=family_params)
    assert explorer_params == family_params == {
        "panel_region_chromosomes": ["1", "MT", "X"],
        "panel_region_starts": [100, 5, 7],
        "panel_region_ends": [200, 10, 7],
    }
    assert condition is not None
    # The family page's overlap: the same chromosome, the REF's first base at or before the
    # region's end and its last base (pos + length(ref) - 1) at or after its start.
    assert "ai.pos + length(ai.ref) - 1 AS ref_end" in condition
    assert "WHERE v.pos <= r.region_end AND v.ref_end >= r.region_start" in condition
    assert "v.chrom_key = r.region_chrom" in condition
    # A REF is listed under the windows of its first and its last base, so a deletion that
    # starts before a region and ends in it meets the region in the region's window.
    assert "range(intDiv(least(toInt64(ai.pos), toInt64(ai.pos) + length(ai.ref) - 1), 65536)" in condition
    assert f"FROM {_ANNOTATION_INDEX} AS ai" in condition
    bind_query(f"SELECT 1 FROM t AS e WHERE {condition}", explorer_params)
    # No region: no condition.
    assert _region_key_condition(_SCOPE, unfiltered, (Region(chr="", start=1, end=2),), prefix="p", params={}) is None


def test_a_panel_with_neither_genes_nor_regions_keeps_nothing() -> None:
    # The family page answers an empty page for a panel with no genes and no regions for
    # its assembly (a PanelApp panel whose regions are stored for another assembly only).
    # The explorer listed every variant.
    clauses, _params = _explorer_panel(PanelFilterConstraints())
    assert "0" in clauses


def _explorer_search(monkeypatch: pytest.MonkeyPatch, panel: PanelFilterConstraints | Exception) -> dict[str, Any]:
    """Run the explorer's search and export with ``panel`` as the family page's reading of
    the panel; record what was asked."""
    import backend.app.services.variant_explorer_service as explorer

    seen: dict[str, Any] = {"panel_reads": [], "queries": []}

    async def fake_scope(session, user, assembly_id):
        return _SCOPE

    async def fake_panel(session, panel_id, *, assembly_id=None):
        seen["panel_reads"].append((panel_id, assembly_id))
        if isinstance(panel, Exception):
            raise panel
        return panel

    async def fake_clickhouse(query, params=None):
        seen["queries"].append(query)
        # The search's count finds nothing; the export's rows are none.
        return [[0]] if "SELECT count()" in query else []

    async def fake_members(session, project_ids):
        return list(_MEMBERS)

    async def no_pending(session, scope):
        return []

    monkeypatch.setattr(explorer, "resolve_scope", fake_scope)
    monkeypatch.setattr(explorer, "_pending_families", no_pending)
    monkeypatch.setattr(explorer, "_fetch_panel_constraints", fake_panel)
    monkeypatch.setattr(explorer, "_shown_members", fake_members)
    monkeypatch.setattr(explorer, "execute_clickhouse", fake_clickhouse)
    filters = GlobalVariantFilters(panel_id=_PANEL_ID)
    seen["page"] = asyncio.run(
        explorer.search_global_small_variants(None, user=None, filters=filters, assembly_id="a1")
    )
    seen["export"] = asyncio.run(
        explorer.export_global_small_variants(None, user=None, filters=filters, assembly_id="a1")
    )
    return seen


def test_the_panel_is_read_for_the_explorers_assembly(monkeypatch: pytest.MonkeyPatch) -> None:
    # The family page's reading of the panel, for the assembly the explorer searches: the
    # regions stored for that assembly and its genes' loci in that assembly.
    seen = _explorer_search(monkeypatch, _panel(genes=("SYN48A",), regions=(("9", 100, 200),)))
    assert seen["panel_reads"] == [(_PANEL_ID, _SCOPE.assembly_id), (_PANEL_ID, _SCOPE.assembly_id)]
    # The search's count and the export's rows apply it, on the summary's rows as alias "e".
    count, export = seen["queries"]
    for query in (count, export):
        assert "AS e" in query
        assert "variant_window" in query
        assert "e.gene_symbols" in query
        assert "(e.key, e.annotationSetHash) IN" in query


def test_a_panel_that_keeps_nothing_asks_clickhouse_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _explorer_search(monkeypatch, PanelFilterConstraints())
    assert seen["queries"] == []
    assert (seen["page"].total, seen["page"].variants) == (0, [])
    assert (seen["export"].rows, seen["export"].truncated_reason) == ([], None)


def test_a_panel_that_does_not_exist_is_answered_as_on_the_family_page(monkeypatch: pytest.MonkeyPatch) -> None:
    # The family page's lookup answers 404 for an unknown panel; the explorer listed every
    # variant instead.
    with pytest.raises(HTTPException) as missing:
        _explorer_search(monkeypatch, HTTPException(status_code=404, detail="Panel not found"))
    assert (missing.value.status_code, missing.value.detail) == (404, "Panel not found")


def test_the_cursor_belongs_to_the_panels_genes_and_regions() -> None:
    # A cursor issued before an edit of the panel restarts the list rather than paging on
    # with other genes or regions, as it did when the filters held the panel's genes.
    from backend.app.services.variant_explorer_service import _filters_fingerprint

    filters = GlobalVariantFilters(panel_id=_PANEL_ID)
    before = _panel(genes=("SYN48A",), regions=(("9", 100, 200),))
    assert _filters_fingerprint(filters, "a1", before) == _filters_fingerprint(filters, "a1", before)
    assert _filters_fingerprint(filters, "a1", before) != _filters_fingerprint(
        filters, "a1", _panel(genes=("SYN48A",), regions=(("9", 100, 300),))
    )
    assert _filters_fingerprint(filters, "a1", before) != _filters_fingerprint(filters, "a1")


# --- a variant's carriers, and the annotation a row shows ---------------------------------


def _patch_common(monkeypatch, *, rows, cap=2, links=()):
    monkeypatch.setattr(vec, "_VARIANT_CARRIER_ROW_LIMIT", cap)

    async def fake_scope(session, user, assembly_id):
        return types.SimpleNamespace(assembly_name="GRCh38", assembly_id="a1", project_ids=["p1"])

    captured: dict = {}

    async def fake_execute(query, params):
        if "variants/annotation_index" in query:
            # The variant's position, read first.
            captured["position_query"] = query
            return [("1", 100)]
        captured["query"] = query
        captured["params"] = params
        return rows

    async def fake_family_meta(session, project_ids, family_uuids):
        return {
            fam: {"family_name": fam.upper(), "project_id": "p1", "project_name": "Proj1"}
            for fam in family_uuids
        }

    async def fake_members(session, project_ids):
        return [
            vef._ShownMember(family_uuid="famA", sample_id="s1", sample_uuid="u1", role="proband"),
            vef._ShownMember(family_uuid="famA", sample_id="s2", sample_uuid="u2", role="mother"),
            vef._ShownMember(family_uuid="famB", sample_id="s3", sample_uuid="u3", role="proband"),
        ]

    monkeypatch.setattr(vec, "resolve_scope", fake_scope)
    monkeypatch.setattr(vec, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(vec, "_fetch_family_meta", fake_family_meta)
    async def fake_links(session, assembly_id):
        return list(links)

    monkeypatch.setattr(vec, "_shown_members", fake_members)
    monkeypatch.setattr(vec, "same_individual_links", fake_links)
    return captured


@pytest.mark.asyncio
async def test_get_variant_carriers_flags_truncation(monkeypatch) -> None:
    rows = [
        ("famA", "s1", "0/1", "vid"),
        ("famA", "s2", "0/1", "vid"),
        ("famB", "s3", "0/1", "vid"),  # beyond the cap of 2 -> truncated away
    ]
    captured = _patch_common(monkeypatch, rows=rows, cap=2)

    result = await ves.get_variant_carriers(None, user=types.SimpleNamespace(), variant_key=1)

    # The query is bounded with a LIMIT (fetching cap + 1), and finds the variant's rows by
    # its position in each family's rows, read from the annotation index by its key.
    assert "LIMIT %(carrier_limit)s" in captured["query"]
    assert "AND xpos IN %(xpos_values)s" in captured["query"]
    assert captured["params"]["xpos_values"] == (1_000_000_100,)
    assert "WHERE key = %(key)s" in captured["position_query"]
    assert captured["params"]["carrier_limit"] == 3
    # Truncated to the first 2 rows -> 2 carriers, both in famA.
    assert result.truncated is True
    assert result.total_samples == 2
    assert result.total_families == 1
    assert {group.family_uuid for group in result.families} == {"famA"}


@pytest.mark.asyncio
async def test_get_variant_carriers_exact_under_cap(monkeypatch) -> None:
    rows = [
        ("famA", "s1", "0/1", "vid"),
        ("famB", "s3", "1/1", "vid"),
    ]
    captured = _patch_common(monkeypatch, rows=rows, cap=2)

    result = await ves.get_variant_carriers(None, user=types.SimpleNamespace(), variant_key=1)

    assert result.truncated is False
    assert result.total_samples == 2
    assert result.het_samples == 1
    assert result.hom_samples == 1
    assert result.total_families == 2
    # Only the calls the families show are read, each member in its own family; a carrier
    # shows its name, role and phenotype in that family.
    assert "(family_guid, sample_id) IN %(shown_calls)s" in captured["query"]
    assert captured["params"]["shown_calls"] == (("famA", "s1"), ("famA", "s2"), ("famB", "s3"))
    assert [
        (sample.family_uuid, sample.sample_id, sample.individual_name, sample.role)
        for group in result.families
        for sample in group.samples
    ] == [("famA", "s1", "s1", "proband"), ("famB", "s3", "s3", "proband")]


@pytest.mark.asyncio
async def test_carrier_totals_count_a_person_shown_by_two_families_once(monkeypatch) -> None:
    # One sample shown by two families, het in one and hom in the other: one person, hom.
    rows = [("famA", "s1", "0/1", "vid"), ("famB", "s1", "1/1", "vid"), ("famA", "s2", "0/1", "vid")]
    _patch_common(monkeypatch, rows=rows, cap=10)

    async def members(session, project_ids):
        return [
            ves._ShownMember(family_uuid="famA", sample_id="s1", sample_uuid="u1", role="proband"),
            ves._ShownMember(family_uuid="famA", sample_id="s2", sample_uuid="u2", role="mother"),
            ves._ShownMember(family_uuid="famB", sample_id="s1", sample_uuid="u1", role="proband"),
        ]

    monkeypatch.setattr(ves, "_shown_members", members)
    result = await ves.get_variant_carriers(None, user=types.SimpleNamespace(), variant_key=1)

    assert (result.total_samples, result.het_samples, result.hom_samples) == (2, 1, 1)
    # The list keeps each family's own record.
    assert sum(len(group.samples) for group in result.families) == 3


@pytest.mark.asyncio
async def test_carrier_totals_count_two_linked_samples_once(monkeypatch) -> None:
    rows = [("famA", "s1", "0/1", "vid"), ("famB", "s3", "0/1", "vid")]
    _patch_common(monkeypatch, rows=rows, cap=10, links=[("s1", "s3")])

    result = await ves.get_variant_carriers(None, user=types.SimpleNamespace(), variant_key=1)

    assert (result.total_samples, result.het_samples, result.hom_samples) == (1, 1, 0)
    assert sum(len(group.samples) for group in result.families) == 2


@pytest.mark.asyncio
async def test_without_a_member_the_carriers_ask_clickhouse_nothing(monkeypatch) -> None:
    captured = _patch_common(monkeypatch, rows=[("famA", "s1", "0/1", "vid")])

    async def no_members(session, project_ids):
        return []

    monkeypatch.setattr(vec, "_shown_members", no_members)
    result = await ves.get_variant_carriers(None, user=types.SimpleNamespace(), variant_key=1)

    assert "query" not in captured
    assert (result.total_samples, result.families) == (0, [])


@pytest.mark.asyncio
async def test_fetch_annotation_display_maps_columns_without_gene_symbols(monkeypatch) -> None:
    captured: dict = {}

    async def fake_execute(query, params):
        if "FROM db.annotations" in query:
            return []
        captured["query"] = query
        # key, gene_ids, impacts, effects, hgvsc_values, hgvsp_values
        return [(1, ["ENSG1"], ["HIGH"], ["missense_variant"], ["c.1A>T"], ["p.Met1?"])]

    monkeypatch.setattr(vec, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(vec, "_small_table_name", lambda assembly, suffix: f"db.{suffix.rsplit('/', 1)[1]}")

    result = await vec._fetch_annotation_display("GRCh38", {1: ("1", 100)})

    # The gene_symbols aggregate, which nothing reads, is not selected, nor the annotation's
    # ClinVar, which no row shows, and the remaining columns map to their indices.
    assert "gene_symbols" not in captured["query"] and "clinvar" not in captured["query"]
    assert result[1] == {
        "gene_ids": ["ENSG1"],
        "impacts": ["HIGH"],
        "effects": ["missense_variant"],
        "hgvsc_values": ["c.1A>T"],
        "hgvsp_values": ["p.Met1?"],
    }


@pytest.mark.parametrize(
    "scope",
    [
        _RELEASED_SCOPE,
        ExplorerScope(
            assembly_id="a1", assembly_name="GRCh38", project_ids=[_PROJECT], clinvar_coga=ClinvarCogaRead("GRCh38", None, True)
        ),
    ],
    ids=["release", "no-release"],
)
def test_a_rows_clinvar_is_its_alts_classifications_in_the_scopes_release(
    monkeypatch: pytest.MonkeyPatch, scope: ExplorerScope
) -> None:
    # Each row shows its ALTs' values in CoGA's release of the scope, and as its ClinVar the
    # classifications of the ALTs the release holds, each once; a variant the release does not
    # hold has none. The annotation's ClinVar is not read (``_fetch_annotation_display``).
    from backend.tests._clinvar_release_fakes import wire_clinvar_alleles

    variants = {
        11: ("1-100-ATT-AT,ATTT", "1", 100, "ATT", "AT,ATTT"),
        12: ("2-200-G-A", "2", 200, "G", "A"),
        13: ("3-300-C-T,G", "3", 300, "C", "T,G"),
    }
    lookups = wire_clinvar_alleles(
        monkeypatch,
        {"1-100-ATT-AT": "Pathogenic", "1-100-ATT-ATTT": "Benign", "3-300-C-T": "Likely_pathogenic",
         "3-300-C-G": "Likely_pathogenic"},
    )

    async def ranked(_search: Any, **_kwargs: Any) -> list[tuple[int, ...]]:
        return [(key, key * 1_000, 1, 0, 1, 1) for key in variants]

    async def columns(_search: Any, rows: Any) -> dict[int, tuple[Any, ...]]:
        return {key: (key, *variants[key], "", []) for key, *_rest in rows}

    async def no_annotation(_assembly: str, keys: Any) -> dict[int, Any]:
        return {}

    async def no_reviews(_session: Any, **_kwargs: Any) -> dict[str, Any]:
        return {}

    monkeypatch.setattr(ves, "_ranked_variants", ranked)
    monkeypatch.setattr(ves, "_variant_columns", columns)
    monkeypatch.setattr(ves, "_fetch_annotation_display", no_annotation)
    monkeypatch.setattr(ves, "_review_display_map", no_reviews)

    rows, _cursors = asyncio.run(
        ves._fetch_variant_rows(None, _search(scope=scope), sort_expr="total_samples", direction="DESC", limit=3)  # type: ignore[arg-type]
    )

    shown = {row.variant_id: (row.clinvar, [(value.alt, value.status) for value in row.clinvar_coga]) for row in rows}
    if scope.clinvar_coga.release is None:
        assert shown == {
            "1-100-ATT-AT,ATTT": (None, [("AT", "no_release"), ("ATTT", "no_release")]),
            "2-200-G-A": (None, [("A", "no_release")]),
            "3-300-C-T,G": (None, [("T", "no_release"), ("G", "no_release")]),
        }
        assert lookups == []
        return
    assert shown == {
        "1-100-ATT-AT,ATTT": ("Pathogenic; Benign", [("AT", "in_release"), ("ATTT", "in_release")]),
        "2-200-G-A": (None, [("A", "not_in_release")]),
        "3-300-C-T,G": ("Likely_pathogenic", [("T", "in_release"), ("G", "in_release")]),
    }
    # One lookup for the page's alleles.
    assert len(lookups) == 1 and len(lookups[0]) == 5


@pytest.mark.asyncio
async def test_annotation_display_is_read_by_position_and_key_in_chunks(monkeypatch) -> None:
    # The annotation tables are sorted by chromosome and position: both reads bound the key by
    # the variants' loci, and an export's keys go a chunk at a time.
    queries: list[tuple[str, dict]] = []

    async def fake_execute(query, params):
        queries.append((query, params))
        return []

    monkeypatch.setattr(vec, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(vec, "_small_table_name", lambda assembly, suffix: f"db.{suffix.rsplit('/', 1)[1]}")
    monkeypatch.setattr(vec, "_COLUMN_KEYS_AT_ONCE", 2)

    await vec._fetch_annotation_display("GRCh38", {1: ("1", 100), 2: ("1", 100), 3: ("X", 7)})

    assert len(queries) == 4  # two chunks, the index and the transcripts of each
    for query, _params in queries:
        assert "(chrom, pos) IN %(loci)s AND key IN %(keys)s" in query
    assert [(p["keys"], p["loci"]) for _q, p in queries[::2]] == [
        ((1, 2), (("1", 100), ("chr1", 100))),
        ((3,), (("X", 7), ("chrX", 7))),
    ]
    assert await vec._fetch_annotation_display("GRCh38", {}) == {}
    assert len(queries) == 4


@pytest.mark.asyncio
async def test_a_rows_consequence_and_hgvs_come_from_the_transcript_whose_impact_it_shows(monkeypatch) -> None:
    # The row shows the consequence and HGVS of the transcript whose impact, the most severe,
    # it shows: never one transcript's consequence with another's HGVS (CLIN-50).
    async def fake_execute(query, params):
        if "FROM db.annotations" in query:
            # key, impact, effects, hgvsc, hgvsp, mane_select, canonical
            return [
                (1, "LOW", ["synonymous_variant"], "ENST1:c.3G>A", "ENSP1:p.Leu1=", True, True),
                (1, "HIGH", ["stop_gained"], "ENST2:c.7C>T", "ENSP2:p.Gln3*", False, False),
                (1, "HIGH", ["stop_gained"], "ENST3:c.9C>T", "ENSP3:p.Gln3*", False, True),
            ]
        return [
            (1, ["ENSG1"], ["LOW", "HIGH"], ["synonymous_variant", "stop_gained"],
             ["ENST1:c.3G>A", "ENST2:c.7C>T", "ENST3:c.9C>T"], ["ENSP1:p.Leu1=", "ENSP2:p.Gln3*", "ENSP3:p.Gln3*"])
        ]

    monkeypatch.setattr(vec, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(vec, "_small_table_name", lambda assembly, suffix: f"db.{suffix.rsplit('/', 1)[1]}")

    result = await vec._fetch_annotation_display("GRCh38", {1: ("1", 100)})

    # Of the two HIGH transcripts the canonical one, with its own consequence and HGVS.
    assert result[1]["shown"] == ["stop_gained", "ENST3:c.9C>T", "ENSP3:p.Gln3*"]


# --------------------------------------------------------------------------- #
# A broad filter, read one genomic window at a time                           #
# --------------------------------------------------------------------------- #

# The summary's extent as the windows query answers it: chromosome 1 over three windows, X in one.
_EXTENT = [(1, ["chr1", "1"], 10, 120_000_000), (23, ["chrX"], 5, 6)]


class _WindowedClickHouse:
    """A fake ClickHouse: a query asked in one (``max_rows_in_set``) is refused as a set past
    its limit would be, the windows query answers ``_EXTENT``, and a window's query
    ``answer(window's first xpos, query)``. Records every query and its parameters."""

    def __init__(self, answer: Any, *, refusal: str = "SET_SIZE_LIMIT_EXCEEDED") -> None:
        self.answer = answer
        self.refusal = refusal
        self.queries: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, query: str, params: Any = None, **_kwargs: Any) -> Any:
        from clickhouse_connect.driver.exceptions import DatabaseError

        self.queries.append((" ".join(query.split()), dict(params or {})))
        if "max_rows_in_set" in query:
            raise DatabaseError(f"Code: 191. DB::Exception: Limit for IN-set exceeded. ({self.refusal})")
        if "groupUniqArray(chrom)" in query:
            return _EXTENT
        return self.answer(int(params["xpos_start"]), query)

    def window_queries(self, marker: str) -> list[dict[str, Any]]:
        return [params for query, params in self.queries if marker in query and "xpos_start" in params]


_FIRST_XPOS = [1_000_000_000, 1_050_000_000, 1_100_000_000, 23_000_000_000]


def test_a_search_whose_set_passes_its_limit_reads_window_by_window(monkeypatch: pytest.MonkeyPatch) -> None:
    # Rare only keeps most of the cohort's variants: asked in one query, its set passes the
    # limit, and the search counts and ranks over the windows instead, without asking in one
    # query again.
    def answer(first_xpos: int, query: str) -> list[Any]:
        if "SELECT count()" in query:
            return [(_FIRST_XPOS.index(first_xpos) + 1,)]
        # key, xpos, families, hom, het, total: one variant a window, X's the most carried.
        return [(first_xpos + 7, first_xpos + 7, 1, 0, 1, 9 if first_xpos == _FIRST_XPOS[-1] else 1)]

    fake = _WindowedClickHouse(answer)
    monkeypatch.setattr(ves, "execute_clickhouse", fake.execute)
    search = _search(GlobalVariantFilters(max_gnomad_af=0.01))
    assert asyncio.run(ves._count_variants(search)) == 1 + 2 + 3 + 4
    ranked = asyncio.run(ves._ranked_variants(search, sort_expr="total_samples", direction="DESC", limit=2))
    assert [row[0] for row in ranked] == [23_000_000_007, 1_000_000_007]
    asked_in_one = [query for query, _params in fake.queries if "max_rows_in_set" in query]
    assert len(asked_in_one) == 1 and asked_in_one[0].startswith("SELECT count()")
    assert sum("groupUniqArray(chrom)" in query for query, _params in fake.queries) == 1
    assert [params["xpos_start"] for params in fake.window_queries("SELECT count()")] == _FIRST_XPOS
    # Each window's rows and its annotation subquery are read under every name of its chromosome.
    params = fake.window_queries("SELECT count()")[0]
    assert params["chromosomes"] == ("1", "chr1")
    assert (params["xpos_start"], params["xpos_end"], params["end"]) == (1_000_000_000, 1_049_999_999, 49_999_999)
    assert "start" not in params


def test_another_error_is_not_read_window_by_window(monkeypatch: pytest.MonkeyPatch) -> None:
    from clickhouse_connect.driver.exceptions import DatabaseError

    fake = _WindowedClickHouse(lambda _xpos, _query: [], refusal="MEMORY_LIMIT_EXCEEDED")
    monkeypatch.setattr(ves, "execute_clickhouse", fake.execute)
    with pytest.raises(DatabaseError):
        asyncio.run(ves._count_variants(_search(GlobalVariantFilters(max_gnomad_af=0.01))))
    assert len(fake.queries) == 1


def test_the_windows_count_stops_past_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(_first_xpos: int, _query: str) -> list[Any]:
        return [(ves._EXPLORER_COUNT_CAP // 2 + 1,)]

    fake = _WindowedClickHouse(answer)
    monkeypatch.setattr(ves, "WINDOWS_AT_ONCE", 2)
    monkeypatch.setattr(ves, "execute_clickhouse", fake.execute)
    total = asyncio.run(ves._count_variants(_search(GlobalVariantFilters(max_gnomad_af=0.01))))
    assert ves._bounded_total(total) == (ves._EXPLORER_COUNT_CAP, True)
    # Two windows at a time: the first two pass the cap, the others are not read.
    assert len(fake.window_queries("SELECT count()")) == 2


@pytest.mark.parametrize(
    ("direction", "cursor_xpos", "read", "keys"),
    [
        # From the start: the first window fills the page, the others are not read.
        ("ASC", None, _FIRST_XPOS[:1], [1_000_000_001, 1_000_000_002]),
        # From a cursor in the second window: the first is not read, the third fills the page.
        ("ASC", 1_050_000_001, _FIRST_XPOS[1:3], [1_050_000_002, 1_100_000_001]),
        # Descending: X first, then from a cursor in the third window down.
        ("DESC", None, _FIRST_XPOS[3:], [23_000_000_002, 23_000_000_001]),
        ("DESC", 1_100_000_002, [_FIRST_XPOS[2], _FIRST_XPOS[1]], [1_100_000_001, 1_050_000_002]),
    ],
)
def test_a_page_by_position_reads_the_windows_in_order_from_the_cursor(
    monkeypatch: pytest.MonkeyPatch, direction: str, cursor_xpos: int | None, read: list[int], keys: list[int]
) -> None:
    def answer(first_xpos: int, query: str) -> list[Any]:
        rows = [(first_xpos + offset, first_xpos + offset, 1, 0, 1, 1) for offset in (1, 2)]
        if cursor_xpos is not None:
            after = (lambda xpos: xpos > cursor_xpos) if direction == "ASC" else (lambda xpos: xpos < cursor_xpos)
            rows = [row for row in rows if after(row[1])]
        return rows if direction == "ASC" else rows[::-1]

    fake = _WindowedClickHouse(answer)
    monkeypatch.setattr(ves, "WINDOWS_AT_ONCE", 1)
    monkeypatch.setattr(ves, "execute_clickhouse", fake.execute)
    search = _search(GlobalVariantFilters(max_gnomad_af=0.01))
    seek = None
    if cursor_xpos is not None:
        seek = {"cur_sort": cursor_xpos, "cur_xpos": cursor_xpos, "cur_key": cursor_xpos}
    ranked = asyncio.run(
        ves._ranked_variants(
            search,
            sort_expr="xpos",
            direction=direction,
            limit=2,
            seek_having=ves._seek_having("xpos", direction) if seek else None,
            seek_params=seek,
        )
    )
    assert [row[0] for row in ranked] == keys
    assert [params["xpos_start"] for params in fake.window_queries("ORDER BY xpos")] == read


def test_a_page_by_a_count_keeps_the_first_rows_of_every_window_in_the_pages_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Ties are broken by position, then key, as one query orders them.
    def answer(first_xpos: int, _query: str) -> list[Any]:
        return [(first_xpos + 2, first_xpos + 2, 3, 1, 2, 5), (first_xpos + 1, first_xpos + 1, 1, 0, 1, 1)]

    fake = _WindowedClickHouse(answer)
    monkeypatch.setattr(ves, "execute_clickhouse", fake.execute)
    search = _search(GlobalVariantFilters(max_gnomad_af=0.01))
    ranked = asyncio.run(ves._ranked_variants(search, sort_expr="total_samples", direction="DESC", limit=5))
    assert [row[0] for row in ranked] == [
        1_000_000_002,
        1_050_000_002,
        1_100_000_002,
        23_000_000_002,
        1_000_000_001,
    ]
    ascending = asyncio.run(ves._ranked_variants(search, sort_expr="hom_samples", direction="ASC", limit=2))
    assert [row[0] for row in ascending] == [1_000_000_001, 1_050_000_001]
    assert len(fake.window_queries("ORDER BY total_samples DESC")) == 4


def test_a_pages_columns_gather_its_variants_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    # Every filter's subquery reads the page's variants alone: the annotation filters, the
    # gene index, the panel's regions, the rsID, a sample's genotype, the frequency class.
    queries: list[tuple[str, dict[str, Any]]] = []

    async def fake_execute(query: str, params: Any = None) -> list[Any]:
        queries.append((query, dict(params)))
        return []

    monkeypatch.setattr(ves, "execute_clickhouse", fake_execute)
    panel = _panel(genes=("SYN48A",), regions=(("9", 100, 200),))
    search = _search(
        GlobalVariantFilters(
            max_gnomad_af=0.01,
            impacts=["HIGH"],
            gene="SYN48A",
            rsid="rs1",
            exclude_clinvar=["benign"],
            gnomad_af_class="absent",
            sample_genotype_filters=[("S1", "het")],
        ),
        panel_constraints=panel,
    )
    rows = [(11, 1_000_000_100, 1, 0, 1, 1), (12, 1_000_000_200, 1, 0, 1, 1)]
    asyncio.run(ves._variant_columns(search, rows))
    ((query, params),) = queries
    assert params["annotation_keys"] == params["page_keys"] == (11, 12)
    # And at the page's positions, which the annotation tables and ``entries`` are sorted by.
    assert params["annotation_xpos"] == params["page_xpos"] == (1_000_000_100, 1_000_000_200)
    assert params["annotation_positions"] == (100, 200)
    for bound in ("a.pos IN %(annotation_positions)s AND a.key", "ai.pos IN %(annotation_positions)s AND ai.key",
                  "gi.pos IN %(annotation_positions)s AND gi.key", "gs.xpos IN %(annotation_xpos)s AND gs.key"):
        assert bound in query
    for bound in ("a.key IN %(annotation_keys)s", "ai.key IN %(annotation_keys)s", "gi.key IN %(annotation_keys)s",
                  "gs.key IN %(annotation_keys)s"):
        assert bound in query
    # Nothing gathers the cohort's variants: every subquery that reads an annotation table or
    # the sample's rows is bound to the page.
    import re

    read = re.findall(r"FROM \S*`GRCh38/SNV_INDEL/(?:variants/\w+|entries)` AS (\w+)", query)
    bound = re.findall(r"(\w+)\.key IN %\(annotation_keys\)s", query)
    assert len(read) >= 6 and sorted(read) == sorted(bound)
    assert "max_rows_in_set" not in query
    bind_query(query, params)


def test_a_window_reads_its_rows_and_annotations_under_every_name_of_its_chromosome() -> None:
    window = ves.ExplorerWindow(rank=1, chromosome="1", chromosomes=("1", "chr1"), start=50_000_000, end=None)
    params: dict[str, Any] = {}
    filters = GlobalVariantFilters(max_gnomad_af=0.01, rsid="rs1")
    clauses = _carriers_where(
        _SCOPE, window.filters(filters), params, tag_variant_ids=None, shown_members=_MEMBERS, window=window
    )
    where = " AND ".join(clauses)
    assert params["chromosomes"] == ("1", "chr1")
    assert (params["xpos_start"], params["xpos_end"], params["start"]) == (1_050_000_000, 1_999_999_999, 50_000_000)
    assert "end" not in params
    assert "e.chrom IN %(chromosomes)s" in where and "e.xpos BETWEEN %(xpos_start)s AND %(xpos_end)s" in where
    # The annotation subqueries read the window too, through the annotation tables' sort key.
    assert "a.chrom IN %(chromosomes)s AND a.pos >= %(start)s" in where
    assert "ai.chrom IN %(chromosomes)s AND ai.pos >= %(start)s" in where
    bind_query(f"SELECT 1 FROM t AS e WHERE {where}", params)


def test_an_exports_columns_are_read_a_few_thousand_variants_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tuple[int, ...]] = []

    async def fake_execute(query: str, params: Any = None) -> list[Any]:
        asked.append(params["page_keys"])
        return [(key, f"1-{key}-A-G", "1", key, "A", "G", "", []) for key in params["page_keys"]]

    monkeypatch.setattr(ves, "execute_clickhouse", fake_execute)
    monkeypatch.setattr(ves, "_COLUMN_KEYS_AT_ONCE", 2)
    rows = [(key, 1_000_000_000 + key, 1, 0, 1, 1) for key in (11, 12, 13, 14, 15)]
    columns = asyncio.run(ves._variant_columns(_search(GlobalVariantFilters(impacts=["HIGH"])), rows))
    assert asked == [(11, 12), (13, 14), (15,)]
    assert sorted(columns) == [11, 12, 13, 14, 15]
    assert asyncio.run(ves._variant_columns(_search(), [])) == {}


@pytest.mark.asyncio
async def test_resolve_scope_breaks_equal_project_count_ties_deterministically(monkeypatch) -> None:
    rows = [
        {"project_id": "p-z", "assembly_id": "a-z", "assembly_name": "T2T"},
        {"project_id": "p-a", "assembly_id": "a-a", "assembly_name": "GRCh38"},
    ]

    async def fake_accessible(_session, _user):
        return list(rows)

    async def fake_clinvar(_session, assembly):
        return ClinvarCogaRead(assembly_name=assembly, release=None, available=False)

    monkeypatch.setattr(vec, "_accessible_project_rows", fake_accessible)
    monkeypatch.setattr(vec, "clinvar_coga_read", fake_clinvar)

    first = await ves.resolve_scope(None, None, None)  # type: ignore[arg-type]
    rows.reverse()
    second = await ves.resolve_scope(None, None, None)  # type: ignore[arg-type]
    assert first is not None and second is not None
    assert first.assembly_name == second.assembly_name == "GRCh38"


@pytest.mark.asyncio
async def test_get_variant_carriers_falls_back_to_carriers_table_and_deduplicates_before_limit(monkeypatch) -> None:
    queries: list[str] = []
    scope = ves.ExplorerScope(assembly_id="a1", assembly_name="GRCh38", project_ids=["p1", "p2"])
    shown = [vef._ShownMember(family_uuid="f1", sample_id="PROBAND", sample_uuid="s1", role="proband")]

    async def fake_scope(*_args, **_kwargs):
        return scope

    async def fake_shown(*_args, **_kwargs):
        return shown

    async def fake_meta(*_args, **_kwargs):
        return {"f1": {"family_name": "FAM1", "project_id": "p1", "project_name": "P1"}}

    async def fake_links(*_args, **_kwargs):
        return []

    async def fake_execute(query: str, _params: dict):
        queries.append(query)
        if "annotation_index" in query:
            return []  # unannotated variant
        if "SELECT DISTINCT xpos" in query:
            return [(1_000_000_100,)]
        return [("f1", "PROBAND", "1/1", "1-100-A-G")]

    monkeypatch.setattr(vec, "resolve_scope", fake_scope)
    monkeypatch.setattr(vec, "_shown_members", fake_shown)
    monkeypatch.setattr(vec, "_fetch_family_meta", fake_meta)
    monkeypatch.setattr(vec, "same_individual_links", fake_links)
    monkeypatch.setattr(vec, "execute_clickhouse", fake_execute)

    out = await ves.get_variant_carriers(None, user=None, variant_key=42)  # type: ignore[arg-type]
    assert out.total_samples == 1 and out.hom_samples == 1
    assert any("SELECT DISTINCT xpos" in q for q in queries)
    entries_query = queries[-1]
    assert "GROUP BY family_guid, sample_id" in entries_query
    assert entries_query.index("GROUP BY family_guid, sample_id") < entries_query.index("LIMIT %(carrier_limit)s")


@pytest.mark.asyncio
async def test_list_explorer_samples_applies_escaped_prefix_and_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    captured: list[tuple[str, dict[str, Any]]] = []

    async def fake_projects(_session: Any, _user: Any) -> list[dict[str, str]]:
        return [{"project_id": "11111111-1111-1111-1111-111111111111", "assembly_id": "asm-38", "assembly_name": "GRCh38"}]

    class _Session:
        async def execute(self, stmt: Any, params: Any = None) -> Any:
            captured.append((str(stmt), dict(params or {})))
            return SimpleNamespace(
                mappings=lambda: SimpleNamespace(all=lambda: [{"sample_id": "PROB_1%A"}]),
            )

    monkeypatch.setattr(vec, "_accessible_project_rows", fake_projects)
    out = await ves.list_explorer_samples(
        _Session(),  # type: ignore[arg-type]
        user=None,  # type: ignore[arg-type]
        assembly_id="asm-38",
        q="Prob_1%",
        limit=25,
    )
    assert out == ["PROB_1%A"]
    ((sql, params),) = captured
    assert "LIKE :prefix ESCAPE" in sql
    assert "LIMIT :limit" in sql
    assert params["prefix"] == "prob\\_1\\%%"
    assert params["limit"] == 25
