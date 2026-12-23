"""Which SVs the parents' own calls and depth are read of, and what is made of them.

The reads sit in ``sv_parent_evidence``: one query for all of a page's SVs, or none. ClickHouse and
Postgres are stood in for here; ``test_sv_parent_evidence_integration.py`` runs the queries on the
real ones. All samples are synthetic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from backend.app.services import sv_parent_evidence as spe
from backend.app.services.clickhouse_variant_records import (
    RelativeSvCall,
    ParentSvDepth,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.family_metadata_context import FamilyMetadataContext
from backend.app.services.small_variant_inheritance_pairs import _family_pedigree

_NO_SESSION: Any = None
_NOT_MEASURED = ParentSvDepth()


def _family(child_role: str = "proband") -> FamilyMetadataContext:
    """PROBAND and her parents."""
    roles = {"PROBAND": child_role, "MOTHER": "mother", "FATHER": "father"}
    return FamilyMetadataContext(
        family_uuid="family-uuid",
        family_id="FAM001",
        project_ids=["project-uuid"],
        sample_rows=[{"sample_id": sample, "role": role} for sample, role in roles.items()],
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


def _cnv(key: int = 1, *carriers: str, **fields: Any) -> StructuralVariantRecord:
    """A WisecondorX loss of 100 kb on chromosome 7 in ``carriers``, PROBAND by default."""
    values: dict[str, Any] = {
        "variant_key": key,
        "variant_id": f"cnv{key}",
        "chr": "7",
        "start": 1_000_000,
        "end": 1_100_000,
        "sv_type": "DEL",
        "source": "wisecondorx",
        "remote_chr": None,
        "remote_start": None,
        "remote_end": None,
        "sv_len": None,
        "filters": [],
        "gene_symbols": [],
        "annotations": [],
        "calls": [
            StructuralVariantCall(sample=sample, gt="./1", qual=None, read_support=None, filter="PASS")
            for sample in carriers or ("PROBAND",)
        ],
    }
    return StructuralVariantRecord(**{**values, **fields})


class _ClickHouse:
    """Answers each query with ``rows`` and keeps the parameters it was sent."""

    def __init__(self, *rows: tuple[Any, ...]) -> None:
        self.rows, self.sent = rows, []

    async def __call__(self, _query: str, params: dict[str, Any]) -> list[tuple[Any, ...]]:
        self.sent.append(params)
        return list(self.rows)


def _serve(monkeypatch: pytest.MonkeyPatch, *rows: tuple[Any, ...]) -> _ClickHouse:
    clickhouse = _ClickHouse(*rows)
    monkeypatch.setattr(spe, "_execute_clickhouse", clickhouse)
    return clickhouse


# --- the parents' own calls -------------------------------------------------------------------


def _calls(context: FamilyMetadataContext, records: Sequence[StructuralVariantRecord]) -> list[tuple[RelativeSvCall, ...]]:
    read = asyncio.run(spe.with_parent_calls(context, records, _family_pedigree(context)))
    assert [record.variant_key for record in read] == [record.variant_key for record in records]
    return [record.relative_calls for record in read]


def test_the_calls_of_all_the_svs_are_read_in_one_query(monkeypatch) -> None:
    clickhouse = _serve(
        monkeypatch,
        (2, "7-1000100-1100000-DEL", 1_000_100, 1_100_000, None, ["MOTHER", "SISTER"]),
        (3, "7-1000200-1100000-DEL", 1_000_200, 1_100_000, None, ["SISTER"]),
    )
    calls = _calls(_family(), [_cnv(1), _cnv(2), _cnv(3)])

    # A relative who is no parent is not named, and an SV without a parent's call has none.
    assert calls == [
        (),
        (RelativeSvCall(sample="MOTHER", variant_id="7-1000100-1100000-DEL", start=1_000_100, end=1_100_000),),
        (),
    ]
    [params] = clickhouse.sent
    assert (params["family_guid"], params["sv_keys"]) == ("family-uuid", (1, 2, 3))


@pytest.mark.parametrize(
    "record",
    [
        # NeedlR states the parents' calls in the SV's own row.
        _cnv(source="needlr"),
        _cnv(source="ccnv"),
        # A type that does not say whether the call is a loss or a gain.
        _cnv(sv_type="CNV"),
        # The mother's own row: no child carries it there.
        _cnv(1, "MOTHER"),
    ],
)
def test_no_query_is_sent_for_an_sv_whose_parents_calls_are_not_read(monkeypatch, record) -> None:
    clickhouse = _serve(monkeypatch)

    assert _calls(_family(), [record]) == [()]
    assert clickhouse.sent == []


def test_no_query_is_sent_for_a_family_without_parents_or_an_assembly(monkeypatch) -> None:
    clickhouse = _serve(monkeypatch)

    assert _calls(replace(_family(), relationship_rows=[]), [_cnv()]) == [()]
    assert _calls(replace(_family(), assembly_name=None), [_cnv()]) == [()]
    assert clickhouse.sent == []


def test_a_parent_who_is_no_shown_member_of_the_family_is_not_read(monkeypatch) -> None:
    _serve(monkeypatch, (1, "other", 1_000_000, 1_100_000, None, ["MOTHER"]))
    family = _family()
    hidden = replace(
        family,
        sample_name_to_uuid={name: uuid for name, uuid in family.sample_name_to_uuid.items() if name != "MOTHER"},
    )

    assert _calls(hidden, [_cnv()]) == [()]


@pytest.mark.parametrize(
    ("child", "parent", "same"),
    [(100, 85, True), (-100, 100, True), (100, 79, False), (100, None, False), (None, 100, False), (None, None, False)],
)
def test_an_insertion_must_state_a_similar_length(
    monkeypatch, child: int | None, parent: int | None, same: bool
) -> None:
    _serve(monkeypatch, (1, "other", 1_000_010, 1_000_010, parent, ["MOTHER"]))

    [calls] = _calls(_family(), [_cnv(sv_type="INS", sv_len=child, source="sniffles")])
    assert bool(calls) is same


# --- the parents' depth ----------------------------------------------------------------------


def _depths(
    monkeypatch: pytest.MonkeyPatch,
    records: Sequence[StructuralVariantRecord],
    *,
    context: FamilyMetadataContext | None = None,
    normalizations: dict[str, dict[str, list[str]]] | None = None,
) -> list[dict[str, ParentSvDepth]]:
    async def table(_assembly_name: str) -> None:
        return None

    async def recorded(_session: Any, **asked: Any) -> dict[str, dict[str, list[str]]]:
        assert (asked["family_uuid"], asked["track_type"]) == ("family-uuid", "coverage")
        return normalizations or {}

    monkeypatch.setattr(spe, "ensure_clickhouse_interval_table", table)
    monkeypatch.setattr(spe, "interval_track_normalizations_by_sample", recorded)
    context = context or _family()
    read = asyncio.run(spe.with_parent_depths(_NO_SESSION, context, records, _family_pedigree(context)))
    return [dict(record.parent_depths) for record in read]


def test_the_depth_of_all_the_cnvs_is_read_in_one_query(monkeypatch) -> None:
    clickhouse = _serve(
        monkeypatch,
        (1, "uuid-MOTHER", 0.0249, 20, 100_000),
        (1, "uuid-FATHER", -0.0001, 10, 50_000),
        # Bins over less than half of the CNV: not measured.
        (2, "uuid-MOTHER", 0.01, 9, 49_999),
    )

    assert _depths(monkeypatch, [_cnv(1), _cnv(2)]) == [
        {"MOTHER": ParentSvDepth(0.02, 20), "FATHER": ParentSvDepth(0.0, 10)},
        {"MOTHER": _NOT_MEASURED, "FATHER": _NOT_MEASURED},
    ]
    [params] = clickhouse.sent
    assert (params["family_guid"], params["keys"], params["samples"]) == (
        "family-uuid",
        [1, 2],
        ("uuid-MOTHER", "uuid-FATHER"),
    )


def test_a_track_without_log2_ratios_is_not_measured(monkeypatch) -> None:
    # HiFiCNV's depth is a log2 ratio only after its import's transform; without a usable autosomal
    # median it is stored as read.
    _serve(monkeypatch, (1, "uuid-MOTHER", 0.02, 20, 100_000), (1, "uuid-FATHER", 31.0, 20, 100_000))
    recorded = {"MOTHER": {"hificnv": ["log2_ratio_to_autosomal_median"]}, "FATHER": {"hificnv": ["none"]}}

    [depths] = _depths(monkeypatch, [_cnv(source="hificnv")], normalizations=recorded)
    assert depths == {"MOTHER": ParentSvDepth(0.02, 20), "FATHER": _NOT_MEASURED}


def test_a_caller_without_bins_is_not_measured_and_asks_nothing(monkeypatch) -> None:
    clickhouse = _serve(monkeypatch)

    [depths] = _depths(monkeypatch, [_cnv(source="sniffles")])
    assert depths == {"MOTHER": _NOT_MEASURED, "FATHER": _NOT_MEASURED}
    assert clickhouse.sent == []


@pytest.mark.parametrize(
    "record",
    [
        _cnv(source="needlr"),
        # X's level differs by caller and sex; an inversion changes no copy number.
        _cnv(chr="X"),
        _cnv(sv_type="INV"),
        # A parent has the call: in the child's row, and under another ID.
        _cnv(1, "PROBAND", "MOTHER"),
        _cnv(relative_calls=(RelativeSvCall(sample="FATHER", variant_id="other", start=1_000_100, end=1_100_000),)),
    ],
)
def test_the_depth_is_not_read_where_it_says_nothing_more(monkeypatch, record) -> None:
    clickhouse = _serve(monkeypatch)

    assert _depths(monkeypatch, [record]) == [{}]
    assert clickhouse.sent == []


def test_the_depth_is_not_read_for_an_embryo(monkeypatch) -> None:
    # A parent without the CNV says nothing of how an embryo's aneuploidy arose.
    clickhouse = _serve(monkeypatch)

    assert _depths(monkeypatch, [_cnv()], context=_family(child_role="embryo")) == [{}]
    assert clickhouse.sent == []
