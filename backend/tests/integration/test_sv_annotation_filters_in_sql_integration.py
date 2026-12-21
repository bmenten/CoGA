"""The SV search filters on its annotation in SQL and gives the rows, order and total it gave
when it decoded every candidate's annotation JSON to filter it.

The annotation filters (phenotype, HPO, mode of inheritance, GenCC support, region flags,
control and population frequency, pLI) read columns of ``SV/entries`` the writer fills from the
annotation (``sv_annotation_info``), the ranking reads its frequencies from them, and a page
decodes the annotation of its own SVs alone. The search before that is rebuilt here by patching
the SV search back to it (``_decoding_every_candidate``): no SQL for those filters, the search
non-native whenever one is set, every candidate read with its annotation, the filters in Python
on it and the ranking's frequencies from it. Both answer every combination of each annotation
filter with the filters that stay in Python (type, source, member, inheritance), the native
locus, the gene panel and the "In CoGA" recurrence filter, unranked and ranked by either score:
the whole page as served (rows, their order and content, the total, the summary,
the priorities) is the same.

The SVs are synthetic: a trio, ``PROBAND``, ``MOTHER`` and ``FATHER``, with annotations that
hold each field as a number, a list, absent, ``.``, zero and NaN, the terms in other capitals and
a term that case-folds to a longer one (``ß``), and a second family that carries some of them.
Skipped unless ``RUN_INTEGRATION=1`` (see conftest.py); the CI ``smoke`` job sets it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from itertools import product
from typing import Any
from uuid import UUID, uuid4

import pytest
from backend.tests._family_variant_patching import patch_family_variant_name
from backend.app.services import clickhouse_family_sv_annotations
from backend.app.services import clickhouse_family_sv_search
from backend.app.services import clickhouse_variant_queries
from backend.app.services import structural_variant_record_matching

pytestmark = pytest.mark.integration

_PANEL_ID = str(UUID(int=20261208))
_TRIO = ("PROBAND", "MOTHER", "FATHER")

# Each annotation filter: alone, with several terms, in other capitals, with values the
# annotation holds as zero, NaN or not at all.
_ANNOTATION_FILTERS: list[dict[str, Any]] = [
    {},
    {"phenotype": "cardiomyopathy"},
    {"phenotype": "STRASSE"},
    {"phenotype": "spinal atrophy"},
    {"hpo": "HP:0001250"},
    {"hpo": "hp:0001638, HP:0001250"},
    {"moi": "ad"},
    {"moi": "AR;XL"},
    {"gencc_support": "def"},
    {"gencc_support": "  "},
    {"region_flags": ["CDS"]},
    {"region_flags": ["segdup", "Repeat"]},
    {"region_flags": [" "]},
    {"max_control_af": 0.001},
    {"max_control_af": 0.0},
    {"max_population_af": 0.01},
    {"min_pli": 0.9},
    {"min_pli": 0.0},
    {"phenotype": "cardio", "max_population_af": 0.05, "min_pli": 0.1},
]
# The other filters: none, a locus, those that stay in Python, the gene panel and the "In CoGA"
# recurrence filter.
_OTHER_FILTERS: list[dict[str, Any]] = [
    {},
    {"chromosome": "1"},
    {"variant_type": "DEL,DUP"},
    {"source": "sniffles"},
    {"selected_samples": ["MOTHER"]},
    {"inheritance": "de_novo"},
    {"panel_id": _PANEL_ID},
    {"max_other_families": 0},
]
_SORTS = (("list", False), ("combined_score", True), ("variant_score", True))


def _pick(values: Sequence[Any], index: int, step: int) -> Any:
    return values[(index // step) % len(values)]


def _info(index: int) -> dict[str, Any]:
    """An SV's NeedLR-style INFO, each field cycling on its own period."""
    fields = {
        "OMIM_phenotype": _pick(["Spinal_muscular_atrophy", "Cardiomyopathy,_dilated|Long_QT", None, "."], index, 1),
        "GENCC_phenotype": _pick(["CARDIOMYOPATHY", None, "Straße_syndrome"], index, 2),
        "HPO_terms": _pick(["HP:0001250,HP:0001638", "HP:0001250", None, "hp:0001638"], index, 3),
        "OMIM_MOI": _pick(["AD", None, "AR"], index, 1),
        "GENCC_MOI": _pick([None, "XL", "ad"], index, 4),
        "GENCC_support": _pick(["Definitive", "Strong", None, "limited"], index, 2),
        "CDS": _pick(["TRUE", "0", None, "false", 1], index, 1),
        "Segdup": _pick([None, "1", "no"], index, 3),
        "Repeat": _pick(["yes", None], index, 5),
        "Allele_Freq_ALL_Control": _pick([None, 0.0, 0.0005, 0.02, "nan", "0.01,0.3", "."], index, 1),
        "Allele_Freq_ALL": _pick([None, 0.0, 0.001, 0.05], index, 2),
        "Pop_Freq_ALL": _pick([0.2, None, "0.004|0.5"], index, 3),
        "q": _pick([None, 0.03], index, 4),
        "pLI": _pick([None, 0.1, 0.95, "0.2|0.99", "nan", 0.0], index, 1),
    }
    return {key: value for key, value in fields.items() if value is not None}


def _records() -> list[Any]:
    from backend.app.services.clickhouse_variant_records import StructuralVariantCall, StructuralVariantRecord

    records = []
    for index in range(60):
        start = 1_000_000 + 10_000 * index
        calls = [StructuralVariantCall(sample="PROBAND", gt=_pick(["0/1", "1/1"], index, 2), qual=10.0 + index, read_support=index, filter="PASS")]
        if index % 3:
            calls.append(StructuralVariantCall(sample="MOTHER", gt="0/1", qual=30.0, read_support=5, filter="PASS"))
        if index % 4 == 1:
            calls.append(StructuralVariantCall(sample="FATHER", gt="0/1", qual=30.0, read_support=5, filter="PASS"))
        if index % 5 == 2:
            calls.append(StructuralVariantCall(sample="FATHER", gt="0/0", qual=30.0, read_support=5, filter="PASS"))
        sv_type = _pick(["DEL", "DUP", "INV", "INS"], index, 1)
        records.append(
            StructuralVariantRecord(
                variant_key=None,
                variant_id=f"sv-{index:02d}",
                chr=_pick(["1", "2", "X"], index, 7),
                start=start,
                end=start + 1_000 * (index % 5 + 1),
                sv_type=sv_type,
                source=_pick(["sniffles", "hificnv"], index, 3),
                remote_chr=None,
                remote_start=None,
                remote_end=None,
                sv_len=1_000 * (index % 5 + 1),
                filters=["PASS"],
                gene_symbols=[_pick(["GENEA", "geneb", "OTHER"], index, 1)],
                annotations=[{"info": _info(index)}],
                calls=calls,
            )
        )
    return records


def _context(family_uuid: str, project: str) -> Any:
    from backend.app.services.family_metadata_context import FamilyMetadataContext

    return FamilyMetadataContext(
        family_uuid=family_uuid,
        family_id="FAM-SV-ANNOTATION",
        project_ids=[project],
        sample_rows=[
            {"sample_id": "PROBAND", "sex": "female"},
            {"sample_id": "MOTHER", "sex": "female"},
            {"sample_id": "FATHER", "sex": "male"},
        ],
        sample_uuid_to_name={sample: sample for sample in _TRIO},
        sample_name_to_uuid={sample: sample for sample in _TRIO},
        affected_sample_names=["PROBAND"],
        assembly_id=str(uuid4()),
        assembly_name="GRCh38",
        relationship_rows=[
            {"relationship_type": "parent_child", "sample_id_a": parent, "sample_id_b": "PROBAND", "role_a": role, "role_b": "child"}
            for parent, role in (("MOTHER", "mother"), ("FATHER", "father"))
        ],
    )


def _decoding_every_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    """Patch the SV search back to deciding its annotation filters on the decoded annotation of
    every candidate it reads."""
    from backend.app.services import structural_variant_sql_filters as sql_filters
    from backend.app.services import variant_query_common as common
    from backend.app.services.clickhouse_variant_queries import _has_filter_values
    from backend.app.services.clickhouse_variant_records import (
        StructuralVariantRecord,
        _casefold,
        _coerce_float,
        _contains_casefold,
    )
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters
    from backend.app.services.sv_annotation_info import (
        _structural_annotation_extra,
        _structural_info_float,
        _structural_info_terms,
        _structural_info_text,
        _structural_pli,
        _structural_region_flags,
    )

    def contains(record: StructuralVariantRecord, query: str | None, *keys: str) -> bool:
        terms = common._split_gene_terms(query)
        haystack = " ".join(str(value) for key in keys for value in _structural_info_terms(record, key))
        return all(_contains_casefold(haystack, term) for term in terms)

    def annotation_matches(record: StructuralVariantRecord, filters: StructuralVariantQueryFilters) -> bool:
        if filters.phenotype and not contains(record, filters.phenotype, "OMIM_phenotype", "GENCC_phenotype"):
            return False
        if filters.hpo and not contains(record, filters.hpo, "HPO_terms"):
            return False
        if filters.moi and not contains(record, filters.moi, "OMIM_MOI", "GENCC_MOI"):
            return False
        if filters.gencc_support and not _contains_casefold(_structural_info_text(record, "GENCC_support"), filters.gencc_support):
            return False
        if filters.region_flags:
            present = {_casefold(flag) for flag in _structural_region_flags(record)}
            requested = {_casefold(flag) for flag in filters.region_flags if str(flag).strip()}
            if requested and not requested.intersection(present):
                return False
        if filters.max_control_af is not None:
            control_af = _structural_info_float(record, "Allele_Freq_ALL_Control")
            if control_af is not None and control_af > filters.max_control_af:
                return False
        if filters.max_population_af is not None:
            values = [
                value
                for value in (
                    _structural_info_float(record, key) for key in ("Allele_Freq_ALL", "Pop_Freq_ALL", "q", "Allele_Freq_ALL_Control")
                )
                if value is not None
            ]
            if values and max(values) > filters.max_population_af:
                return False
        if filters.min_pli is not None:
            pli = _structural_pli(record)
            if pli is None or pli < filters.min_pli:
                return False
        return True

    record_matches, can_use_native, read_rows = (
        structural_variant_record_matching._structural_record_matches,
        clickhouse_variant_queries._can_use_structural_native_page,
        clickhouse_family_sv_search._fetch_structural_variant_rows,
    )

    def old_record_matches(record: Any, filters: Any, *args: Any, **kwargs: Any) -> bool:
        return record_matches(record, filters, *args, **kwargs) and annotation_matches(record, filters)

    def old_can_use_native(filters: Any, *, track_mode: bool) -> bool:
        return can_use_native(filters, track_mode=track_mode) and not any(
            (
                filters.phenotype,
                filters.hpo,
                filters.moi,
                filters.gencc_support,
                _has_filter_values(filters.region_flags),
                filters.max_control_af is not None,
                filters.max_population_af is not None,
                filters.min_pli is not None,
            )
        )

    async def old_read_rows(context: Any, *args: Any, **kwargs: Any) -> Any:
        return await clickhouse_family_sv_annotations._with_structural_annotations(context, await read_rows(context, *args, **kwargs))

    async def old_rank_frequencies(_context: Any, records: Sequence[Any]) -> list[tuple[float | None, float | None]]:
        extras = [_structural_annotation_extra(record) for record in records]
        return [(_coerce_float(extra.get("control_af")), _coerce_float(extra.get("population_af"))) for extra in extras]

    monkeypatch.setattr(sql_filters, "_structural_annotation_filter_clauses", lambda _filters, *, params: [])
    patch_family_variant_name(monkeypatch, "_structural_record_matches", old_record_matches)
    patch_family_variant_name(monkeypatch, "_can_use_structural_native_page", old_can_use_native)
    patch_family_variant_name(monkeypatch, "_fetch_structural_variant_rows", old_read_rows)
    patch_family_variant_name(monkeypatch, "_structural_rank_frequencies", old_rank_frequencies)


def _searches() -> list[tuple[dict[str, Any], str, bool, int]]:
    """Every annotation filter alone, in every sort, on two pages; and every other filter with
    no annotation filter and with each kind of annotation filter (text, flags, frequency, pLI,
    all of them), in every sort, on the first page."""
    alone = product(_ANNOTATION_FILTERS, [{}], _SORTS, (1, 2))
    beside = product(
        [{}, *(_ANNOTATION_FILTERS[index] for index in (1, 11, 15, 16, -1))], _OTHER_FILTERS[1:], _SORTS, (1,)
    )
    return [
        ({**annotation, **other}, sort, prioritize, page)
        for annotation, other, (sort, prioritize), page in (*alone, *beside)
    ]


def _written_out(value: Any) -> Any:
    """``value`` with every mapping's items in key order and every float as written (a NaN as
    one): two pages that serve the same are written out alike, whatever order a summary was
    counted in."""
    if isinstance(value, dict):
        return [(key, _written_out(item)) for key, item in sorted(value.items())]
    if isinstance(value, (list, tuple)):
        return [_written_out(item) for item in value]
    if isinstance(value, float):
        return repr(value)
    return value


async def _answers(context: Any) -> list[tuple[str, int]]:
    """Each search's page as served, written out (``_written_out``), with its total."""
    from backend.app.services.clickhouse_family_variants import get_family_structural_variants_page
    from backend.app.services.family_variant_filters import StructuralVariantQueryFilters

    answers = []
    for filters, sort, prioritize, page in _searches():
        served = await get_family_structural_variants_page(
            None,  # type: ignore[arg-type]
            context=context,
            page=page,
            page_size=7,
            filters=StructuralVariantQueryFilters(page=page, page_size=7, **filters),
            prioritize=prioritize,
            rank_by=sort,
        )
        answers.append((repr(_written_out(served.model_dump())), served.total))
    return answers


def _first_difference(new: list[tuple[str, int]], old: list[tuple[str, int]], mismatched: list[int]) -> str:
    """Where the first page that differs differs: the text around its first differing character."""
    if not mismatched:
        return ""
    left, right = new[mismatched[0]][0], old[mismatched[0]][0]
    at = next((index for index, (a, b) in enumerate(zip(left, right)) if a != b), min(len(left), len(right)))
    return f"new: …{left[max(at - 300, 0) : at + 300]}…\nold: …{right[max(at - 300, 0) : at + 300]}…"


def test_the_sv_search_answers_every_filter_and_sort_as_it_did_decoding_every_candidate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.app.core.clickhouse import close_clickhouse_client
    from backend.app.services.clickhouse_variant_records import PanelFilterConstraints, Region
    from backend.app.services.clickhouse_variant_storage import (
        delete_family_structural_variants,
        ensure_clickhouse_variant_tables,
        insert_structural_variant_records,
    )
    from backend.tests._sv_fakes import stub_sv_postgres_lookups

    family_uuid, other_family, project = str(uuid4()), str(uuid4()), str(uuid4())
    context = _context(family_uuid, project)
    records = _records()
    panel = PanelFilterConstraints(genes=("GENEA",), regions=(Region(chr="2", start=1_000_000, end=1_300_000),))

    async def resolve(_session: Any, _panel_id: str, *, assembly_id: str | None = None) -> PanelFilterConstraints:
        return panel

    async def no_counts(_context: Any, _records: Any, _uncounted: Any) -> dict:
        return {}

    patch_family_variant_name(monkeypatch, "_fetch_panel_constraints", resolve)
    stub_sv_postgres_lookups(monkeypatch)
    # The page's own "In CoGA" counts read neither the annotation nor its columns; the filter
    # on them (``max_other_families``) is read as in the search.
    patch_family_variant_name(monkeypatch, "_fetch_structural_recurrence_map", no_counts)

    async def _run() -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
        try:
            await ensure_clickhouse_variant_tables("GRCh38")
            await insert_structural_variant_records("GRCh38", family_uuid, [project], records)
            # Another family carries every fourth SV: the "In CoGA" filter leaves those out.
            await insert_structural_variant_records("GRCh38", other_family, [project], records[::4])
            new = await _answers(context)
            with monkeypatch.context() as patched:
                _decoding_every_candidate(patched)
                old = await _answers(context)
            await delete_family_structural_variants("GRCh38", family_uuid)
            await delete_family_structural_variants("GRCh38", other_family)
            return new, old
        finally:
            await close_clickhouse_client()

    new, old = asyncio.run(_run())
    searches = _searches()
    mismatched = [index for index, (left, right) in enumerate(zip(new, old, strict=True)) if left != right]
    assert [searches[index] for index in mismatched] == [], _first_difference(new, old, mismatched)
    # Not a vacuous comparison: each annotation filter keeps some of the trio's SVs and leaves
    # some out, with no other filter, unranked, on its first page.
    totals = {
        tuple(sorted((key, str(value)) for key, value in filters.items())): total
        for (filters, sort, _prioritize, page), (_page, total) in zip(searches, new, strict=True)
        if sort == "list" and page == 1
    }
    for annotation in _ANNOTATION_FILTERS[1:]:
        if annotation in ({"gencc_support": "  "}, {"region_flags": [" "]}, {"min_pli": 0.0}):
            continue
        total = totals[tuple(sorted((key, str(value)) for key, value in annotation.items()))]
        assert 0 < total < len(records), annotation
    assert totals[()] == len(records)
