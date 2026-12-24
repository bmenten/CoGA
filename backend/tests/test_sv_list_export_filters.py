"""The family SV list and its CSV export read one set of filters.

``GET /families/{family_id}/structural-variants`` and ``…/structural-variants/export`` read
their filters through one dependency, ``_family_structural_variant_filters``, which builds the
``StructuralVariantQueryFilters`` both searches take: a filter added to one route alone would
make the downloaded file differ from the list on screen.

The tests pin the declaration (each route takes every filter from that dependency and declares
none itself, under the same names, types and defaults on both), the wiring (a request that
sets every filter hands both searches the same filters, none dropped), the result (for each
filter the list and the CSV hold the same SVs, in the same order: the real SV search over
synthetic calls, with ClickHouse and the Postgres lookups stood in for) and when an unreadable
filter value is refused. The family, its calls and its reviews are synthetic.
"""

from __future__ import annotations

import csv
import io
import zlib
from dataclasses import fields
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Callable, Iterator

import pytest
from fastapi import HTTPException
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from backend.app import dependencies
from backend.app.core.config import settings
from backend.app.core.postgres import get_postgres_session
from backend.app.dependencies import create_access_token, get_current_user
from backend.app.main import app
from backend.app.middleware import request_logging
from backend.app.routers import families_structural_variants as sv_router
from backend.app.schemas import GeneNameNoteOut, VariantPage
from backend.app.services.access_control import CurrentUser
from backend.app.services.clickhouse_family_panels import StructuralGeneFilter
from backend.app.services.clickhouse_family_variants import VariantExport
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree
from backend.app.services.structural_variant_record_matching import (
    _StructuralPanelMatch,
    _structural_record_matches,
)
from backend.app.services.clickhouse_variant_records import (
    PanelFilterConstraints,
    Region,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
from backend.app.services.structural_variant_review_pg import list_matching_structural_variant_review_ids
from backend.app.schemas.variants import SvGeneLocationKind
from backend.app.services.sv_gene_location import SvGeneLocation
from backend.app.services.structural_variant_sql_filters import NO_RARITY_KEYS, SvRarityKeys
from backend.app.services.sv_known_cnv_regions import KnownCnvRegion
from backend.tests._sv_fakes import (
    above_population_af,
    annotation_columns_keep,
    count_embryos_of,
    place_svs_in_genes,
    serve_record_annotations,
)
from backend.tests._family_variant_patching import patch_family_variant_name

_LIST_ROUTE = "/{family_id}/structural-variants"
_EXPORT_ROUTE = "/{family_id}/structural-variants/export"
_LIST = "/api/families/FAM001/structural-variants"
_EXPORT = "/api/families/FAM001/structural-variants/export"
_USER = CurrentUser(
    id="u1",
    username="reviewer",
    email="reviewer@example.org",
    role="viewer",
    created_at=datetime(2026, 10, 14, tzinfo=timezone.utc),
)

# The filters both routes take, by their query names, with each one's JSON type.
_FILTERS = {
    "chr": "string",
    "start": "integer",
    "end": "integer",
    "length": "integer",
    "min_length": "integer",
    "type": "string",
    "source": "string",
    "sample_filter": "array",
    "sample": "array",
    "remote_chr": "string",
    "remote_start": "integer",
    "gene": "string",
    "panel_id": "string",
    "exonic_only": "boolean",
    "inheritance": "string",
    "phenotype": "string",
    "hpo": "string",
    "moi": "string",
    "gencc_support": "string",
    "region_flag": "array",
    "max_control_af": "number",
    "max_population_af": "number",
    "min_pli": "number",
    "max_other_families": "integer",
    "keep_known_cnvs": "boolean",
    "classification": "array",
    "review_tag": "array",
    "exclude_review_tag": "array",
    "has_notes": "boolean",
}
# Each route's own query parameters, none of them a filter: the project, the analysis read and
# the ranking on both, and the list's page and genome-track options (``overlap`` is the track's
# region rule: the SV page never sends it, and the export never took it).
_OWN = {
    _LIST_ROUTE: {
        "project_id", "prioritize", "rank_by", "page", "page_size", "overlap", "track_mode", "count_only", "analysis"
    },
    _EXPORT_ROUTE: {"project_id", "prioritize", "rank_by", "analysis"},
}


# The list's sort, which both routes read through one dependency of their own
# (``structural_variant_list_sort``), so the file is in the order of the list on screen.
_SORT = {"sort": "string", "order": "string"}


def _family() -> FamilyMetadataContext:
    roles = {
        "PROBAND": ("proband", True, "male"),
        "MOTHER": ("mother", False, "female"),
        "FATHER": ("father", False, "male"),
    }
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[
            {"sample_id": sample, "role": role, "affected": affected, "sex": sex}
            for sample, (role, affected, sex) in roles.items()
        ],
        sample_uuid_to_name={f"uuid-{sample}": sample for sample in roles},
        sample_name_to_uuid={sample: f"uuid-{sample}" for sample in roles},
        affected_sample_names=["PROBAND"],
        assembly_id="assembly-uuid",
        assembly_name="GRCh38",
        relationship_rows=[
            {
                "relationship_type": "parent_child",
                "sample_id_a": parent,
                "sample_id_b": "PROBAND",
                "role_a": parent.lower(),
                "role_b": "child",
            }
            for parent in ("MOTHER", "FATHER")
        ],
    )


@pytest.fixture()
def routes(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """The app with ``_USER`` signed in and the synthetic family; no Postgres session and no
    audit rows."""

    async def family_context(
        _session: Any,
        *,
        family_identifier: str,
        user: Any,
        project_id: Any = None,
        analysis: Any = None,
        variant_kind: str = "small_variants",
    ):
        assert family_identifier == "FAM001"
        return _family()

    async def no_session():
        yield None

    async def user() -> CurrentUser:
        return _USER

    async def no_audit_row(_payload: Any) -> None:
        return None

    monkeypatch.setattr(sv_router, "build_family_metadata_context", family_context)
    monkeypatch.setattr(request_logging, "write_audit_log_event", no_audit_row)
    monkeypatch.setitem(app.dependency_overrides, get_postgres_session, no_session)
    monkeypatch.setitem(app.dependency_overrides, get_current_user, user)
    monkeypatch.setattr(app.state, "skip_startup_tasks", True, raising=False)
    with TestClient(app) as client:
        yield client


# --------------------------------------------------------------------------- #
# The declaration
# --------------------------------------------------------------------------- #


def _route(path: str) -> APIRoute:
    (route,) = [
        route
        for route in sv_router.router.routes
        if isinstance(route, APIRoute) and route.path == path and "GET" in route.methods
    ]
    return route


def _query_parameters(path: str) -> dict[str, dict[str, Any]]:
    operation = app.openapi()["paths"][f"/api/families{path}"]["get"]
    return {parameter["name"]: parameter for parameter in operation["parameters"] if parameter["in"] == "query"}


def _json_type(schema: dict[str, Any]) -> str:
    """A parameter's JSON type: its own, or the one beside null of an optional one."""
    if "type" in schema:
        return schema["type"]
    (kind,) = [option["type"] for option in schema["anyOf"] if option["type"] != "null"]
    return kind


def test_each_route_reads_every_filter_through_the_one_dependency() -> None:
    # Neither route declares a filter itself, so neither can gain one the other lacks.
    # The dependency comes after the sign-in, which also holds the request's
    # values to the control-character rule, so no filter is read before either.
    for path, own in _OWN.items():
        dependant = _route(path).dependant
        calls = [dependency.call for dependency in dependant.dependencies]
        assert calls.count(sv_router._family_structural_variant_filters) == 1, path
        assert calls.index(get_current_user) < calls.index(sv_router._family_structural_variant_filters), path
        assert {parameter.alias for parameter in dependant.query_params} == own, path


def test_both_routes_take_the_same_filters_under_their_names_types_and_defaults() -> None:
    listed, exported = _query_parameters(_LIST_ROUTE), _query_parameters(_EXPORT_ROUTE)

    assert set(listed) == set(_FILTERS) | set(_SORT) | _OWN[_LIST_ROUTE]
    assert set(exported) == set(_FILTERS) | set(_SORT) | _OWN[_EXPORT_ROUTE]
    for name, kind in {
        **_FILTERS, **_SORT, "project_id": "string", "prioritize": "boolean", "rank_by": "string", "analysis": "string"
    }.items():
        # One declaration: the same name, type, default and title on both routes.
        assert listed[name] == exported[name], name
        assert _json_type(listed[name]["schema"]) == kind, name
        assert listed[name]["required"] is False, name
    assert listed["has_notes"]["schema"]["default"] is False
    assert listed["exonic_only"]["schema"]["default"] is False
    assert listed["prioritize"]["schema"]["default"] is False
    # The ranking's order: by the combined score unless the variant score is asked for.
    assert listed["rank_by"]["schema"]["enum"] == ["combined_score", "variant_score"]
    assert listed["rank_by"]["schema"]["default"] == "combined_score"


# --------------------------------------------------------------------------- #
# The wiring
# --------------------------------------------------------------------------- #

# A request that sets every filter, a list-valued one twice, as the SV page writes them.
_EVERY_FILTER: list[tuple[str, str]] = [
    ("chr", "1"),
    ("start", "1000"),
    ("end", "900000"),
    ("length", "5000"),
    ("min_length", "50"),
    ("type", "DEL,DUP"),
    ("source", "sniffles"),
    ("sample_filter", "MOTHER:het"),
    ("sample_filter", "FATHER:ref::5:PASS"),
    ("sample", "PROBAND"),
    ("sample", "MOTHER"),
    ("remote_chr", "5"),
    ("remote_start", "3000000"),
    ("gene", "GENEA"),
    ("panel_id", "panel-1"),
    ("exonic_only", "true"),
    ("inheritance", "maternal"),
    ("phenotype", "cardiomyopathy"),
    ("hpo", "HP:0001638"),
    ("moi", "AD"),
    ("gencc_support", "Definitive"),
    ("region_flag", "Segdup"),
    ("region_flag", "Repeat"),
    ("max_control_af", "0.01"),
    ("max_population_af", "0.02"),
    ("min_pli", "0.9"),
    ("max_other_families", "2"),
    ("keep_known_cnvs", "true"),
    ("classification", "pathogenic"),
    ("classification", "likely pathogenic"),
    ("review_tag", "report"),
    ("review_tag", "follow-up"),
    ("exclude_review_tag", "artefact"),
    ("exclude_review_tag", "benign-polymorphism"),
    ("has_notes", "true"),
]
# The filters that request names. The page is the search's to set; these hold its place.
_EVERY_FILTER_READ = StructuralVariantQueryFilters(
    page=1,
    page_size=0,
    chromosome="1",
    start=1000,
    end=900000,
    length=5000,
    min_length=50,
    variant_type="DEL,DUP",
    source="sniffles",
    sample_filters=["MOTHER:het", "FATHER:ref::5:PASS"],
    selected_samples=["PROBAND", "MOTHER"],
    remote_chr="5",
    remote_start=3000000,
    gene="GENEA",
    panel_id="panel-1",
    exonic_only=True,
    inheritance="maternal",
    phenotype="cardiomyopathy",
    hpo="HP:0001638",
    moi="AD",
    gencc_support="Definitive",
    region_flags=["Segdup", "Repeat"],
    max_control_af=0.01,
    max_population_af=0.02,
    min_pli=0.9,
    max_other_families=2,
    keep_known_cnvs=True,
    review_classifications=["pathogenic", "likely pathogenic"],
    review_tags=["report", "follow-up"],
    exclude_review_tags=["artefact", "benign-polymorphism"],
    has_notes=True,
)


def test_the_request_sets_every_filter_the_search_knows() -> None:
    # A filter field no query parameter sets is one neither route reads. Of the others, the
    # page is the search's to set, overlap is the list's own parameter (the track's), and the
    # sort is each route's sort dependency's.
    unset = StructuralVariantQueryFilters(page=1, page_size=0)
    assert [
        field.name
        for field in fields(StructuralVariantQueryFilters)
        if getattr(_EVERY_FILTER_READ, field.name) == getattr(unset, field.name)
    ] == ["page", "page_size", "overlap", "sort"]


def test_a_request_with_every_filter_hands_both_searches_the_same_filters(
    routes: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, dict[str, Any]] = {}

    async def list_search(_session: Any, **kwargs: Any) -> VariantPage:
        seen["list"] = kwargs
        return VariantPage(total=0, variants=[])

    async def export_search(_session: Any, **kwargs: Any) -> VariantExport:
        seen["export"] = kwargs
        return VariantExport(rows=[], truncated_reason=None, limit=50_000, gene_name_notes=[])

    monkeypatch.setattr(sv_router, "get_family_structural_variants_clickhouse", list_search)
    monkeypatch.setattr(sv_router, "export_family_structural_variants", export_search)
    query = [*_EVERY_FILTER, ("prioritize", "true"), ("rank_by", "variant_score")]

    assert routes.get(_LIST, params=query).status_code == 200
    assert routes.get(_EXPORT, params=query).status_code == 200

    # Each filter of the request, read once for both searches: neither lacks one the other has.
    assert seen["list"]["filters"] == _EVERY_FILTER_READ
    assert seen["export"]["filters"] == _EVERY_FILTER_READ
    assert seen["list"]["prioritize"] is True and seen["export"]["prioritize"] is True
    # The file is ranked in the order the list is.
    assert seen["list"]["rank_by"] == seen["export"]["rank_by"] == "variant_score"
    # The list alone asks for a page and takes the genome track's options.
    assert (seen["list"]["page"], seen["list"]["page_size"]) == (1, 100)
    assert set(seen["export"]) == {"context", "filters", "prioritize", "rank_by"}

    assert routes.get(_LIST, params=[("chr", "1"), ("overlap", "true")]).status_code == 200
    assert seen["list"]["filters"].overlap is True


# --------------------------------------------------------------------------- #
# The result: the same SVs on screen and in the file
# --------------------------------------------------------------------------- #


def _call(sample: str, gt: str) -> StructuralVariantCall:
    return StructuralVariantCall(sample=sample, gt=gt, qual=50.0, read_support=10, filter="PASS")


def _key(variant_id: str) -> int:
    """The SV's storage key, as the recurrence names it."""
    return zlib.crc32(variant_id.encode())


def _sv(
    variant_id: str,
    chrom: str,
    start: int,
    end: int,
    sv_type: str,
    source: str,
    *,
    sv_len: int | None,
    calls: list[StructuralVariantCall],
    genes: tuple[str, ...] = (),
    info: dict[str, str] | None = None,
    mate: tuple[str | None, int | None] = (None, None),
) -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=_key(variant_id),
        variant_id=variant_id,
        chr=chrom,
        start=start,
        end=end,
        sv_type=sv_type,
        source=source,
        remote_chr=mate[0],
        remote_start=mate[1],
        remote_end=None,
        sv_len=sv_len,
        filters=["PASS"],
        gene_symbols=list(genes),
        annotations=[{"info": dict(info or {})}],
        calls=calls,
    )


# The family's SVs as the search reads them back, each filter keeping some and not others.
_CALLSET = [
    _sv(
        "sv-del-a", "1", 10_000, 15_000, "DEL", "sniffles",
        sv_len=-5_000,
        genes=("GENEA",),
        info={
            "OMIM_phenotype": "cardiomyopathy",
            "HPO_terms": "HP:0001638",
            "OMIM_MOI": "AD",
            "GENCC_support": "Definitive",
            "Segdup": "1",
            "Allele_Freq_ALL_Control": "0.001",
            "Allele_Freq_ALL": "0.001",
            "pLI": "0.99",
        },
        calls=[_call("PROBAND", "0/1"), _call("MOTHER", "0/1"), _call("FATHER", "0/0")],
    ),
    _sv(
        "sv-del-b", "1", 20_000, 20_400, "DEL", "spectre",
        sv_len=-400,
        genes=("GENEB",),
        info={
            "OMIM_phenotype": "epilepsy",
            "HPO_terms": "HP:0001250",
            "OMIM_MOI": "AR",
            "GENCC_support": "Limited",
            "Allele_Freq_ALL_Control": "0.2",
            "Allele_Freq_ALL": "0.3",
            "pLI": "0.1",
        },
        calls=[_call("PROBAND", "1/1"), _call("MOTHER", "0/1"), _call("FATHER", "0/1")],
    ),
    _sv(
        "sv-dup-c", "1", 30_000, 34_000, "DUP", "sniffles",
        sv_len=4_000,
        genes=("GENEA",),
        calls=[_call("PROBAND", "0/1"), _call("FATHER", "0/1")],
    ),
    _sv("sv-ins-d", "2", 5_000, 5_000, "INS", "sniffles", sv_len=5_000, calls=[_call("PROBAND", "0/1")]),
    _sv(
        "sv-bnd-e", "1", 40_000, 40_000, "BND", "sniffles",
        sv_len=None,
        mate=("5", 3_000_000),
        calls=[_call("PROBAND", "0/1"), _call("FATHER", "0/1")],
    ),
    # Maternal: the proband's call and the mother's carry it.
    _sv(
        "sv-del-f", "1", 1_000, 6_000, "DEL", "needlr",
        sv_len=-5_000,
        calls=[_call("PROBAND", "0/1"), _call("MOTHER", "0/1")],
    ),
    _sv("sv-inv-g", "1", 150_000, 250_000, "INV", "sniffles", sv_len=100_000, calls=[_call("FATHER", "0/1")]),
]
# Each SV's review: its classification, its tags and its note.
_REVIEWS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "sv-del-a": ("pathogenic", ("report",), ""),
    "sv-del-b": ("", (), "Seen in a relative."),
    "sv-dup-c": ("benign", ("artefact",), ""),
}
_GENES = {"GENEA": PanelFilterConstraints(genes=("GENEA",), regions=(Region("1", 9_000, 35_000),))}
# How many other families carry each SV, which the in-house recurrence filter reads (none: 0).
_OTHER_FAMILIES = {"sv-del-a": 4, "sv-dup-c": 2, "sv-bnd-e": 1}
# The assembly's known CNV regions, and the SV that is one's gain over at least half of it.
_KNOWN_REGIONS = [
    KnownCnvRegion(
        id="region-1", label="REGION", chr="1", start=30_000, end=36_000, cytoband=None, recurrent=True, hi_score=None, ts_score=None
    )
]
_KNOWN_CNV = "sv-dup-c"
# Where each SV lies against the assembly's transcripts, which the exon filter reads (none: intergenic).
_GENE_LOCATIONS: dict[str, SvGeneLocationKind] = {
    "sv-del-a": "exonic",
    "sv-del-b": "intronic",
    "sv-dup-c": "exonic",
}
_PANELS = {"panel-1": PanelFilterConstraints(genes=("GENEB",), regions=(Region("1", 19_000, 21_000),))}

# One case per filter: the SV page's query for it.
_CASES: dict[str, list[tuple[str, str]]] = {
    "chr": [("chr", "2")],
    "start": [("start", "5000")],
    "end": [("end", "100000")],
    "length": [("length", "5000")],
    "min_length": [("min_length", "1000")],
    "type": [("type", "DEL")],
    "source": [("source", "spectre")],
    "sample_filter": [("sample_filter", "MOTHER:het")],
    "sample": [("sample", "MOTHER")],
    "remote_chr": [("remote_chr", "5")],
    "remote_start": [("remote_start", "1000000")],
    "gene": [("gene", "GENEA")],
    "panel_id": [("panel_id", "panel-1")],
    "exonic_only": [("exonic_only", "true")],
    "inheritance": [("inheritance", "maternal")],
    "phenotype": [("phenotype", "cardiomyopathy")],
    "hpo": [("hpo", "HP:0001638")],
    "moi": [("moi", "AR")],
    "gencc_support": [("gencc_support", "Definitive")],
    "region_flag": [("region_flag", "Segdup")],
    "max_control_af": [("max_control_af", "0.01")],
    "max_population_af": [("max_population_af", "0.01")],
    "min_pli": [("min_pli", "0.9")],
    "max_other_families": [("max_other_families", "1")],
    "keep_known_cnvs": [("keep_known_cnvs", "true"), ("max_other_families", "0"), ("max_population_af", "0.01")],
    "classification": [("classification", "pathogenic")],
    "review_tag": [("review_tag", "report")],
    "exclude_review_tag": [("exclude_review_tag", "artefact")],
    "has_notes": [("has_notes", "true")],
}

_Shown = list[tuple[str, int, int, str, str]]


@pytest.fixture()
def search(routes: TestClient, monkeypatch: pytest.MonkeyPatch) -> Callable[[list[tuple[str, str]]], tuple[_Shown, _Shown]]:
    """The SV list and its CSV for one query, each as the SVs it holds in order (chromosome,
    start, end, type, source). ClickHouse holds ``_CALLSET``; Postgres the reviews, the
    gene's loci and the panel, and no cytobands or phenotypes."""

    async def fetch_rows(
        context: FamilyMetadataContext,
        filters: StructuralVariantQueryFilters,
        *,
        limit: int | None = None,
        offset: int = 0,
        gene: PanelFilterConstraints | None = None,
        rarity: SvRarityKeys = NO_RARITY_KEYS,
        **_kwargs: Any,
    ) -> list[StructuralVariantRecord]:
        # ClickHouse narrows by what its SQL reads: here by the search's own rule, and by its
        # rarity filters, above which the known CNVs it read stay.
        pedigree = _family_pedigree(context)
        gene_match = _StructuralPanelMatch(gene) if gene is not None else None
        rows = [
            record
            for record in _CALLSET
            if _structural_record_matches(record, filters, [], pedigree=pedigree, gene=gene_match)
            and annotation_columns_keep(record, filters)
            and (
                record.variant_key in rarity.known_cnvs
                or not (above_population_af(record, filters) or record.variant_key in rarity.recurrent)
            )
        ]
        rows = rows[offset:]
        return rows if limit is None else rows[:limit]

    async def summary(
        context: Any, filters: StructuralVariantQueryFilters, rarity: SvRarityKeys = NO_RARITY_KEYS
    ) -> tuple[int, dict]:
        rows = await fetch_rows(context, filters, rarity=rarity)
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            by_source = counts.setdefault(row.sv_type, {})
            by_source[row.source or ""] = by_source.get(row.source or "", 0) + 1
        return len(rows), counts

    async def review_ids(
        _session: Any,
        *,
        family_uuid: str,
        scope: Any,
        classifications: list[str] | None = None,
        tags: list[str] | None = None,
        has_notes: bool = False,
    ) -> set[str]:
        # The review selection itself (list_matching_structural_variant_review_ids), over _REVIEWS.
        rows = [
            {"variant_id": variant_id, "classification": classification, "tags": list(review_tags), "note": note}
            for variant_id, (classification, review_tags, note) in _REVIEWS.items()
        ]

        class _ReviewRows:
            async def execute(self, _statement: Any, _params: Any = None) -> Any:
                return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: list(rows)))

        return await list_matching_structural_variant_review_ids(
            _ReviewRows(),
            family_uuid=family_uuid,
            scope=scope,
            classifications=classifications,
            tags=tags,
            has_notes=has_notes,
        )

    async def gene_filter(_session: Any, *, gene_query: str, assembly_id: Any) -> StructuralGeneFilter:
        return StructuralGeneFilter(_GENES.get(gene_query, PanelFilterConstraints()), notes=[])

    async def panel(_session: Any, panel_id: str, *, assembly_id: Any = None) -> PanelFilterConstraints:
        return _PANELS.get(panel_id, PanelFilterConstraints())

    async def nothing(*_args: Any, **_kwargs: Any) -> dict:
        return {}

    async def no_rows(*_args: Any, **_kwargs: Any) -> list:
        return []

    async def recurrent_keys(_session: Any, _context: Any, filters: StructuralVariantQueryFilters) -> frozenset[int]:
        # The SVs more other families carry than the search allows, read once per search.
        most = filters.max_other_families
        return frozenset(
            _key(variant_id) for variant_id, count in _OTHER_FAMILIES.items() if most is not None and count > most
        )

    async def known_regions(*_args: Any, **_kwargs: Any) -> list[KnownCnvRegion]:
        return _KNOWN_REGIONS

    async def known_cnv_keys(*_args: Any, **_kwargs: Any) -> frozenset[int]:
        return frozenset({_key(_KNOWN_CNV)})

    async def no_phenotypes(*_args: Any, **_kwargs: Any) -> tuple[list[str], dict[str, str]]:
        return [], {}

    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", fetch_rows)
    # No parent has a call of an SV under another ID.
    patch_family_variant_name(monkeypatch, "_execute_clickhouse", no_rows)
    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_summary", summary)
    patch_family_variant_name(monkeypatch, "list_matching_structural_variant_review_ids", review_ids)
    patch_family_variant_name(monkeypatch, "read_structural_gene_filter", gene_filter)
    patch_family_variant_name(monkeypatch, "_fetch_panel_constraints", panel)
    patch_family_variant_name(monkeypatch, "get_structural_variant_review_map", nothing)
    patch_family_variant_name(monkeypatch, "earlier_structural_variant_classifications", nothing)
    count_embryos_of(monkeypatch)
    patch_family_variant_name(monkeypatch, "_fetch_structural_cytoband_map", nothing)
    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map", nothing)
    patch_family_variant_name(monkeypatch, "_recurrent_structural_variant_keys", recurrent_keys)
    patch_family_variant_name(monkeypatch, "_affected_present_hpo", no_phenotypes)
    serve_record_annotations(monkeypatch)
    place_svs_in_genes(
        monkeypatch,
        {
            record.variant_id: SvGeneLocation(location=_GENE_LOCATIONS.get(record.variant_id, "intergenic"))
            for record in _CALLSET
        },
    )
    patch_family_variant_name(monkeypatch, "fetch_known_cnv_regions", known_regions)
    patch_family_variant_name(monkeypatch, "_common_known_cnv_keys", known_cnv_keys)

    def _run(query: list[tuple[str, str]]) -> tuple[_Shown, _Shown]:
        listed = routes.get(_LIST, params=[("page_size", "100"), *query])
        exported = routes.get(_EXPORT, params=query)
        assert listed.status_code == 200, listed.text
        assert exported.status_code == 200, exported.text
        shown = [
            (variant["chr"], variant["start"], variant["end"], variant["type"], variant["source"])
            for variant in listed.json()["variants"]
        ]
        rows = [
            (row["Chromosome"], int(row["Start"]), int(row["End"]), row["Type"], row["Source"])
            for row in csv.DictReader(io.StringIO(exported.text))
        ]
        return shown, rows

    return _run


def test_every_filter_has_a_case() -> None:
    assert set(_CASES) == set(_FILTERS)


@pytest.mark.parametrize("name", sorted(_CASES))
def test_the_list_and_its_csv_hold_the_same_svs_for_each_filter(search, name: str) -> None:
    shown, exported = search(_CASES[name])

    # A filter that reached one route alone left the other holding SVs the filter drops.
    assert exported == shown
    # The filter decides: it keeps some of the family's SVs and drops others.
    assert 0 < len(shown) < len(_CALLSET), shown


def test_the_known_cnv_switch_keeps_a_known_cnv_the_rarity_filters_leave_out(search) -> None:
    rare = [("max_other_families", "0"), ("max_population_af", "0.01")]
    without, _ = search(rare)
    kept, _ = search([*rare, ("keep_known_cnvs", "true")])
    # Two other families carry it; the switch adds it alone, and does nothing without a rarity filter.
    assert [row for row in kept if row not in without] == [("1", 30_000, 34_000, "DUP", "sniffles")]
    assert search([("keep_known_cnvs", "true")]) == search([])


def test_the_list_and_the_csv_say_which_sv_was_kept_as_a_known_cnv(search, routes: TestClient) -> None:
    query = [("max_other_families", "0"), ("keep_known_cnvs", "true")]
    listed = routes.get(_LIST, params=query).json()
    assert {variant["id"] for variant in listed["variants"] if variant["kept_as_known_cnv"]} == {_KNOWN_CNV}
    assert listed["known_cnvs_unavailable"] is False
    rows = list(csv.DictReader(io.StringIO(routes.get(_EXPORT, params=query).text)))
    assert [(row["Start"], row["Known CNV regions"]) for row in rows if row["Kept as known CNV"] == "yes"] == [
        ("30000", "REGION (66%)")
    ]


def test_the_csv_says_what_the_parents_show_of_an_sv(search, routes: TestClient) -> None:
    rows = csv.DictReader(io.StringIO(routes.get(_EXPORT, params=[("chr", "1")]).text))
    shown = {row["Start"]: (row["Inheritance"], row["Parents"]) for row in rows}

    assert shown["10000"] == (
        "maternal",
        "mother MOTHER: 1:10000-15000 (100% overlap); father FATHER: no matching call",
    )
    # NeedlR states the parents' calls with the SV; no child carries the father's own.
    assert shown["1000"] == ("maternal", "")
    assert shown["150000"] == ("", "")
    listed = routes.get(_LIST, params=[("chr", "2")]).json()["variants"]
    [insertion] = csv.DictReader(io.StringIO(routes.get(_EXPORT, params=[("chr", "2")]).text))
    assert insertion["Parents"] == "No matching call in the parents. This does not show it is de novo."
    assert [(parent["role"], parent["call"], parent["depth"]) for parent in listed[0]["sv_parents"]] == [
        ("mother", None, None),
        ("father", None, None),
    ]


def test_the_list_and_its_csv_say_what_a_gene_name_was_read_as(
    search, routes: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = GeneNameNoteOut(text="OLDA is a former name of GENEA: the search reads GENEA.", warning=False)

    async def gene_filter(_session: Any, *, gene_query: str, assembly_id: Any) -> StructuralGeneFilter:
        assert gene_query == "OLDA"
        return StructuralGeneFilter(_GENES["GENEA"], notes=[note])

    patch_family_variant_name(monkeypatch, "read_structural_gene_filter", gene_filter)
    query = [("gene", "OLDA")]
    listed = routes.get(_LIST, params=query).json()
    rows = list(csv.DictReader(io.StringIO(routes.get(_EXPORT, params=query).text)))

    assert listed["gene_name_notes"] == [note.model_dump()]
    assert len(rows) == len(listed["variants"]) > 0
    assert {row["Gene names read"] for row in rows} == {note.text}


def test_the_ranked_list_and_its_ranked_csv_hold_the_same_svs_in_the_same_order(search) -> None:
    shown, exported = search([("prioritize", "true"), ("type", "DEL")])

    assert exported == shown
    assert sorted(shown) == [
        ("1", 1_000, 6_000, "DEL", "needlr"),
        ("1", 10_000, 15_000, "DEL", "sniffles"),
        ("1", 20_000, 20_400, "DEL", "spectre"),
    ]


# --------------------------------------------------------------------------- #
# When an unreadable filter value is refused
# --------------------------------------------------------------------------- #

_UNREADABLE_QUAL = ("sample_filter", "MOTHER:het:abc")  # a QUAL minimum that is no number


class _FakeSession:
    async def rollback(self) -> None:
        return None


@pytest.fixture()
def signed_in(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """The app with the real sign-in (``get_current_user``, a signed bearer); the family lookup
    records what it is asked and knows no family."""
    monkeypatch.setattr(settings, "azure_client_id", None)
    monkeypatch.setattr(settings, "azure_tenant_id", None)
    # Long enough for HS256 (the test default is shorter); the bearer is signed below.
    monkeypatch.setattr(settings, "secret_key", "x" * 40)

    async def user_by_email(_session: Any, email: str) -> CurrentUser | None:
        return _USER if email == _USER.email else None

    lookups: list[str] = []

    async def unknown_family(_session: Any, *, family_identifier: str, **_kwargs: Any) -> Any:
        lookups.append(family_identifier)
        raise HTTPException(status_code=404, detail="Family not found")

    async def fake_session():
        yield _FakeSession()

    async def no_audit_row(_payload: Any) -> None:
        return None

    monkeypatch.setattr(dependencies, "get_current_user_by_email", user_by_email)
    monkeypatch.setattr(sv_router, "build_family_metadata_context", unknown_family)
    monkeypatch.setattr(request_logging, "write_audit_log_event", no_audit_row)
    monkeypatch.setitem(app.dependency_overrides, get_postgres_session, fake_session)
    monkeypatch.setattr(app.state, "skip_startup_tasks", True, raising=False)
    with TestClient(app) as client:
        yield {
            "client": client,
            "lookups": lookups,
            "headers": {"Authorization": "Bearer " + create_access_token({"sub": _USER.email})},
        }


@pytest.mark.parametrize("path", [_LIST, _EXPORT])
def test_an_unreadable_sample_filter_waits_for_the_sign_in(signed_in: dict[str, Any], path: str) -> None:
    response = signed_in["client"].get(path, params=[_UNREADABLE_QUAL])

    assert response.status_code == 401
    assert signed_in["lookups"] == []


@pytest.mark.parametrize("path", [_LIST, _EXPORT])
def test_a_control_character_is_refused_before_a_filter_is_read(signed_in: dict[str, Any], path: str) -> None:
    response = signed_in["client"].get(
        path, params=[("sample_filter", "MOTHER:het:abc\x00")], headers=signed_in["headers"]
    )

    assert response.status_code == 400
    assert signed_in["lookups"] == []


@pytest.mark.parametrize("path", [_LIST, _EXPORT])
@pytest.mark.parametrize("value", [("start", "abc"), _UNREADABLE_QUAL], ids=["start", "sample_filter"])
def test_an_unreadable_filter_value_is_refused_before_the_family_is_looked_up(
    signed_in: dict[str, Any], path: str, value: tuple[str, str]
) -> None:
    # A start that is no number is refused as FastAPI reads the query, before the route runs.
    # A sample filter's number is read with the other filters, by the dependency, before the
    # family lookup: a family the caller cannot see (or one nobody uses) does not answer 404
    # first.
    response = signed_in["client"].get(path, params=[value], headers=signed_in["headers"])

    assert response.status_code == 422
    assert signed_in["lookups"] == []
    if value == _UNREADABLE_QUAL:
        assert response.json() == {"detail": "Sample filter for MOTHER: QUAL 'abc' is not a number."}


def test_the_ranked_list_keeps_only_the_svs_over_an_exon(search) -> None:
    # The ranking reads the exon filter as the unranked list does, before it ranks.
    shown, exported = search([("prioritize", "true"), ("exonic_only", "true")])

    assert exported == shown
    assert sorted(shown) == [
        ("1", 10_000, 15_000, "DEL", "sniffles"),
        ("1", 30_000, 34_000, "DUP", "sniffles"),
    ]
