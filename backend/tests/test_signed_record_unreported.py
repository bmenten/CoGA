"""The class 4 and 5 variants the record names as not on the report (``signed_record_unreported``,
REQ-TRACE-031): which reviews count (``signout_reviews.pathogenic_reviews``), what each variant is
called, and, in a carrier screen, which put the couple's children at risk (REQ-CARR-002).
"""

from __future__ import annotations

import asyncio
import types
from typing import Any

import pytest

from backend.app.services import signed_record_unreported as sru
from backend.app.services.analysis_scope import AnalysisScope
from backend.app.services.clickhouse_variant_records import (
    SmallVariantCall,
    SmallVariantRecord,
    StructuralVariantCall,
    StructuralVariantRecord,
)
from backend.app.services.signed_record_variants import small_variant_name, structural_variant_name
from backend.app.services.signout_reviews import pathogenic_reviews

CLASS_5, CLASS_4 = "Pathogenic - class 5", "Likely pathogenic - class 4"
_COUPLE = [{"sample_id": "WOMAN", "role": "mother"}, {"sample_id": "MAN", "role": "father"}]


def _small(variant_id: str, gene: str, *, chrom: str = "1", woman: str = "0/0", man: str = "0/0") -> SmallVariantRecord:
    return SmallVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=50_000_000,
        end=50_000_000,
        ref="A",
        alt="G",
        source="clair3",
        rsid=None,
        filters=[],
        gene_symbols=[gene],
        annotations=[{"gene": gene, "hgvsc": "c.10A>G", "hgvsp": "p.(Arg4Gly)"}],
        calls=[
            SmallVariantCall(sample=sample, gt=gt, gq=None, dp=None, af=[], ad=[], ps=None)
            for sample, gt in (("WOMAN", woman), ("MAN", man))
        ],
    )


def _sv(variant_id: str, genes: list[str], *, chrom: str = "1", woman: str = "0/0", man: str = "0/0") -> StructuralVariantRecord:
    return StructuralVariantRecord(
        variant_key=None,
        variant_id=variant_id,
        chr=chrom,
        start=50_000_000,
        end=50_010_000,
        sv_type="DEL",
        source="sniffles",
        remote_chr=None,
        remote_start=None,
        remote_end=None,
        sv_len=10_000,
        filters=[],
        gene_symbols=genes,
        annotations=[],
        calls=[
            StructuralVariantCall(sample=sample, gt=gt, qual=None, read_support=None, filter=None)
            for sample, gt in (("WOMAN", woman), ("MAN", man))
        ],
    )


@pytest.fixture
def listed(monkeypatch: pytest.MonkeyPatch):
    """The variants listed of an analysis whose data hold ``records``, all class 5, by their ID."""

    def unreported(
        *records: SmallVariantRecord | StructuralVariantRecord,
        carrier_screen: bool = True,
        sample_rows: list[dict[str, Any]] = _COUPLE,
        gone: tuple[str, ...] = (),
        reported: tuple[str, ...] = (),
    ) -> dict[str, str]:
        small = [record for record in records if isinstance(record, SmallVariantRecord)]
        structural = [record for record in records if isinstance(record, StructuralVariantRecord)]

        def reads(held: list[Any]) -> Any:
            async def rows(_context: Any, _filters: Any, *, include_variant_ids: list[str]) -> list[Any]:
                return [record for record in held if record.variant_id in include_variant_ids]

            return rows

        monkeypatch.setattr(sru, "_fetch_small_variant_rows", reads(small))
        monkeypatch.setattr(sru, "_fetch_structural_variant_rows", reads(structural))
        context: Any = types.SimpleNamespace(
            assembly_name="GRCh38",
            sample_rows=sample_rows,
            relationship_rows=[],
            scope=AnalysisScope(),
        )
        section = asyncio.run(
            sru.unreported_pathogenic(
                context,
                small={key: CLASS_5 for key in (*(record.variant_id for record in small), *gone)},
                structural={record.variant_id: CLASS_5 for record in structural},
                reported_ids=reported,
                structural_ids=reported,
                carrier_screen=carrier_screen,
            )
        )
        assert all(item.class_shown == CLASS_5 for item in section.variants)
        # Each unreported variant is listed or, in a carrier screen, counted.
        assert len(section.variants) + section.one_partner_only == len(records) + len(gone) - len(reported)
        return {item.variant_id: item.name for item in section.variants}

    return unreported


def test_a_review_counts_by_the_class_it_shows() -> None:
    rows = [
        {"variant_id": "by-text", "classification": "Likely pathogenic", "tags": []},
        {"variant_id": "by-tag", "classification": None, "tags": ["acmg_class_5"]},
        {"variant_id": "vus", "classification": "VUS", "tags": ["report"]},
        {"variant_id": "noted", "classification": None, "tags": None},
    ]
    assert pathogenic_reviews(rows) == {"by-text": CLASS_4, "by-tag": CLASS_5}


def test_a_couple_without_an_analysis_is_a_carrier_screen_too() -> None:
    assert sru.is_carrier_screen("expanded_carrier_screening", "unknown")
    assert not sru.is_carrier_screen("long_read_wgs", "couple")
    assert sru.is_carrier_screen(None, "couple") and not sru.is_carrier_screen(None, "wgs")


def test_a_variant_is_named_by_its_gene_and_hgvs_and_an_sv_by_its_type_locus_and_genes() -> None:
    assert small_variant_name("1-5-A-G", "GENE1", "c.10A>G", None) == "GENE1 c.10A>G"
    assert small_variant_name("1-5-A-G", "GENE1", None, None) == "GENE1 1-5-A-G"
    assert small_variant_name("1-5-A-G", None, None, None) == "1-5-A-G"
    assert structural_variant_name("DEL", "1", 5, 9, []) == "DEL 1:5-9"
    assert structural_variant_name("DEL", "1", 5, 9, ["A", "B", "C", "D", "E"]) == "DEL 1:5-9 (A, B, C and 2 more)"


def test_every_class_4_or_5_variant_that_is_not_reported_is_listed(listed) -> None:
    records = [_small("s1", "GENE1", woman="0/1"), _small("s2", "GENE2", man="0/1"), _sv("v1", ["GENE3"], woman="0/1")]
    assert listed(*records, carrier_screen=False, reported=("s2",)) == {
        "s1": "GENE1 c.10A>G p.(Arg4Gly)",
        "v1": "DEL 1:50000000-50010000 (GENE3)",
    }
    assert listed(*records, carrier_screen=False, reported=("s1", "s2", "v1")) == {}


def test_a_variant_the_data_no_longer_hold_is_listed_by_its_id(listed) -> None:
    assert listed(carrier_screen=False, gone=("1-5-A-G",)) == {"1-5-A-G": "1-5-A-G"}


def test_a_variant_one_partner_carries_is_not_listed_in_a_carrier_screen(listed) -> None:
    assert listed(_small("s1", "GENE1", woman="0/1"), _sv("v1", ["GENE2"], man="0/1")) == {}


def test_a_gene_both_partners_carry_one_in_is_listed_whichever_kind_each_carries(listed) -> None:
    small, sv = _small("s1", "GENE1", woman="0/1"), _sv("v1", ["GENE0", "GENE1"], man="0/1")
    assert set(listed(small, sv)) == {"s1", "v1"}
    # The reported one still puts the couple at risk with the other.
    assert set(listed(small, sv, reported=("v1",))) == {"s1"}
    both = _small("s2", "GENE2", woman="0/1", man="0/1")
    assert set(listed(both, _small("s3", "GENE3", man="0/1"))) == {"s2"}


def test_an_x_linked_variant_of_one_partner_is_listed(listed) -> None:
    assert set(listed(_small("s1", "GENE1", chrom="X", woman="0/1"))) == {"s1"}
    assert set(listed(_sv("v1", ["GENE1"], chrom="X", woman="0/1"))) == {"v1"}


def test_what_the_couple_rule_cannot_judge_is_listed(listed) -> None:
    assert set(listed(_small("m1", "MT-TL1", chrom="M", woman="0/1"))) == {"m1"}  # from the mother alone
    assert set(listed(_sv("v1", [], woman="0/1"))) == {"v1"}
    assert set(listed(_sv("v1", ["GENE1"], woman="./.", man="./."))) == {"v1"}  # nobody's genotype called
    assert set(listed(gone=("1-5-A-G",))) == {"1-5-A-G"}
    assert set(listed(_small("s1", "GENE1", woman="0/1"), sample_rows=_COUPLE[:1])) == {"s1"}  # no two partners


def test_nothing_is_read_where_every_class_4_or_5_variant_is_reported(monkeypatch) -> None:
    async def never(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("no variant to name")

    monkeypatch.setattr(sru, "_fetch_small_variant_rows", never)
    monkeypatch.setattr(sru, "_fetch_structural_variant_rows", never)
    context: Any = types.SimpleNamespace()
    section = asyncio.run(
        sru.unreported_pathogenic(
            context,
            small={"s1": CLASS_5},
            structural={},
            reported_ids=["s1"],
            structural_ids=[],
            carrier_screen=False,
        )
    )
    assert (section.variants, section.one_partner_only) == ([], 0)
